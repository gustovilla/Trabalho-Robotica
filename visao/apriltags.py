"""AprilTags na câmera do robô (pupil_apriltags, família tag25h9, como no código da aula
"aula yolo/pupila (1).py"), com as intrínsecas de visao/calibracao_camera.json.

DetectorTags.detectar(frame_bgr) devolve [TagVista(id, dist_m, angulo_rad)]:
  - dist_m = |pose_t| (distância da câmera ao centro da tag, como na aula);
  - angulo_rad = atan2(x, z): + = tag à DIREITA do eixo da câmera (mesma convenção da FSM).
As intrínsecas da calibração são escaladas para o tamanho do quadro recebido, e a imagem é
desdistorcida antes da detecção (mapas calculados uma vez por resolução).

Teste com uma tag impressa (confira a distância com uma trena e o sinal do ângulo):
    .venv-base\\Scripts\\python.exe visao\\apriltags.py --fonte 0                    (webcam)
    .venv-base\\Scripts\\python.exe visao\\apriltags.py --fonte udp://0.0.0.0:5000   (vídeo do Pi)
    .venv-base\\Scripts\\python.exe visao\\apriltags.py --imagem foto.jpg
"""
import json
import math
import sys
from pathlib import Path

import cv2 as cv
import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from autonomia.fsm import TagVista  # noqa: E402


def intrinsecas_giradas(mtx, dist, res, rotacao_deg):
    """Intrínsecas da imagem girada no Pi (camera_pi.py --rotacao 180 = hflip + vflip do sensor).

    A calibração foi feita sem rotação. Girar 180° troca x -> W-1-x e y -> H-1-y: o centro óptico é
    espelhado e os coeficientes tangenciais (p1, p2) trocam de sinal; os radiais não mudam. Sem isso,
    com o cx da calibração a 20 px do centro, o ângulo das tags erra ~4° sempre para o mesmo lado.
    """
    if rotacao_deg % 360 == 0:
        return mtx, dist
    if rotacao_deg % 360 != 180:
        raise ValueError("a câmera só gira 0 ou 180°")
    mtx, dist = mtx.copy(), dist.copy().ravel()
    mtx[0, 2] = res[0] - 1 - mtx[0, 2]
    mtx[1, 2] = res[1] - 1 - mtx[1, 2]
    dist[2:4] *= -1
    return mtx, dist


class DetectorTags:
    def __init__(self, tamanho_m=0.04, familia="tag25h9", calibracao=RAIZ / "visao" / "calibracao_camera.json",
                 chave="video", margem_min=20, nthreads=2, rotacao_deg=0):
        from pupil_apriltags import Detector

        c = json.loads(Path(calibracao).read_text(encoding="utf-8"))
        self.res = c[chave]["resolucao"]
        self.mtx0 = np.array(c[chave]["mtx"], dtype=np.float64)  # como calibrado (câmera sem rotação)
        self.dist0 = np.array(c.get("dist", [0, 0, 0, 0, 0]), dtype=np.float64)
        self.rotacao_deg = rotacao_deg  # rotação da imagem recebida (pode mudar a cada chamada)
        self.tamanho_m = tamanho_m
        self.margem_min = margem_min
        self.det = Detector(families=familia, nthreads=nthreads, quad_decimate=1.0, quad_sigma=0.0,
                            refine_edges=1, decode_sharpening=0.25, debug=0)
        self._mapas = {}
        self.ultimas = []  # [(id, cantos na imagem recebida, TagVista)] do último quadro (para desenhar)

    def _preparar(self, w, h, rot):
        if (w, h, rot) not in self._mapas:
            mtx, dist = intrinsecas_giradas(self.mtx0, self.dist0, self.res, rot)
            k = mtx.copy()
            k[0] *= w / self.res[0]
            k[1] *= h / self.res[1]
            m1, m2 = cv.initUndistortRectifyMap(k, dist, None, k, (w, h), cv.CV_16SC2)
            self._mapas[(w, h, rot)] = (m1, m2, (k[0, 0], k[1, 1], k[0, 2], k[1, 2]), k, dist)
        return self._mapas[(w, h, rot)]

    def detectar(self, frame, rotacao_deg=None):
        """rotacao_deg: rotação da imagem em relação à da calibração (None = a do construtor)."""
        rot = (self.rotacao_deg if rotacao_deg is None else rotacao_deg) % 360
        h, w = frame.shape[:2]
        m1, m2, params, k, dist = self._preparar(w, h, rot)
        cinza = cv.cvtColor(frame, cv.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        cinza = cv.remap(cinza, m1, m2, cv.INTER_LINEAR)
        dets = self.det.detect(cinza, estimate_tag_pose=True, camera_params=params, tag_size=self.tamanho_m)
        tags, ultimas = [], []
        for d in dets:
            if d.hamming != 0 or d.decision_margin < self.margem_min:
                continue
            x, y, z = (float(v) for v in d.pose_t.ravel())
            t = TagVista(int(d.tag_id), math.sqrt(x * x + y * y + z * z), math.atan2(x, z))
            tags.append(t)
            # cantos de volta para a imagem recebida (com distorção), para o contorno cair em cima da tag
            raio = np.linalg.inv(k) @ np.vstack([d.corners.T, np.ones(4)])
            cantos, _ = cv.projectPoints(raio.T.reshape(-1, 1, 3), np.zeros(3), np.zeros(3), k, dist)
            ultimas.append((t.id, cantos.reshape(-1, 2), t))
        self.ultimas = ultimas
        return tags

    def desenhar(self, frame, ultimas=None):
        """Contorno, id, distância e ângulo das tags do último detectar(), na imagem recebida."""
        img = frame.copy()
        for ident, cantos, t in (self.ultimas if ultimas is None else ultimas):
            c = cantos.astype(int)
            cv.polylines(img, [c.reshape(-1, 1, 2)], True, (0, 255, 0), 2)
            centro = c.mean(axis=0).astype(int)
            cv.circle(img, tuple(centro), 3, (0, 255, 0), -1)
            rotulo = f"tag {ident} {t.dist_m * 100:.0f}cm {math.degrees(t.angulo_rad):+.0f}"
            (tw, th), _ = cv.getTextSize(rotulo, cv.FONT_HERSHEY_SIMPLEX, 0.5, 1)
            x0, y0 = int(c[:, 0].min()), max(th + 6, int(c[:, 1].min()) - 4)
            cv.rectangle(img, (x0, y0 - th - 6), (x0 + tw + 6, y0), (0, 255, 0), -1)
            cv.putText(img, rotulo, (x0 + 3, y0 - 4), cv.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv.LINE_AA)
        return img


def main():
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--fonte", default="0", help="índice da webcam ou URL do vídeo")
    ap.add_argument("--imagem", help="detectar numa imagem (caminho pode ter acento)")
    ap.add_argument("--tamanho", type=float, help="lado da tag em m (padrão: config/autonomia.json)")
    a = ap.parse_args()
    cfg = json.loads((RAIZ / "config" / "autonomia.json").read_text(encoding="utf-8"))["tags"]
    rot = json.loads((RAIZ / "config" / "autonomia.json").read_text(encoding="utf-8")).get("camera", {}).get("rotacao_deg", 0)
    det = DetectorTags(tamanho_m=a.tamanho or cfg["tamanho_m"], familia=cfg["familia"],
                       margem_min=cfg["margem_decisao_min"], rotacao_deg=rot)

    def mostrar(tags):
        for t in tags:
            print(f"tag {t.id:3d}  dist {t.dist_m * 100:6.1f} cm  ângulo {math.degrees(t.angulo_rad):+6.1f}°")

    if a.imagem:
        # cv.imread falha com acento no caminho ("Robótica"): lê pelo Python e decodifica
        frame = cv.imdecode(np.fromfile(a.imagem, np.uint8), cv.IMREAD_COLOR)
        mostrar(det.detectar(frame))
        return
    cap = cv.VideoCapture(int(a.fonte) if a.fonte.isdigit() else a.fonte)
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        tags = det.detectar(frame)
        mostrar(tags)
        cv.imshow("apriltags (q sai)", det.desenhar(frame))
        if cv.waitKey(1) & 0xFF == ord("q"):
            break
    cap.release()
    cv.destroyAllWindows()


if __name__ == "__main__":
    main()
