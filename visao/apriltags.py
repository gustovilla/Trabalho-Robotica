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


class DetectorTags:
    def __init__(self, tamanho_m=0.04, familia="tag25h9", calibracao=RAIZ / "visao" / "calibracao_camera.json",
                 chave="video", margem_min=20, nthreads=2):
        from pupil_apriltags import Detector

        c = json.loads(Path(calibracao).read_text(encoding="utf-8"))
        self.res = c[chave]["resolucao"]
        self.mtx = np.array(c[chave]["mtx"], dtype=np.float64)
        self.dist = np.array(c.get("dist", [0, 0, 0, 0, 0]), dtype=np.float64)
        self.tamanho_m = tamanho_m
        self.margem_min = margem_min
        self.det = Detector(families=familia, nthreads=nthreads, quad_decimate=1.0, quad_sigma=0.0,
                            refine_edges=1, decode_sharpening=0.25, debug=0)
        self._mapas = {}
        self.ultimas = []  # detecções brutas do último quadro (para desenhar)

    def _preparar(self, w, h):
        if (w, h) not in self._mapas:
            k = self.mtx.copy()
            k[0] *= w / self.res[0]
            k[1] *= h / self.res[1]
            m1, m2 = cv.initUndistortRectifyMap(k, self.dist, None, k, (w, h), cv.CV_16SC2)
            self._mapas[(w, h)] = (m1, m2, (k[0, 0], k[1, 1], k[0, 2], k[1, 2]))
        return self._mapas[(w, h)]

    def detectar(self, frame):
        h, w = frame.shape[:2]
        m1, m2, params = self._preparar(w, h)
        cinza = cv.cvtColor(frame, cv.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        cinza = cv.remap(cinza, m1, m2, cv.INTER_LINEAR)
        dets = self.det.detect(cinza, estimate_tag_pose=True, camera_params=params, tag_size=self.tamanho_m)
        self.ultimas = [d for d in dets if d.hamming == 0 and d.decision_margin >= self.margem_min]
        tags = []
        for d in self.ultimas:
            x, y, z = (float(v) for v in d.pose_t.ravel())
            tags.append(TagVista(int(d.tag_id), math.sqrt(x * x + y * y + z * z), math.atan2(x, z)))
        return tags

    def desenhar(self, frame):
        """Contorno e id das tags do último detectar() (no quadro desdistorcido; serve para conferir)."""
        img = frame.copy()
        for d in self.ultimas:
            c = d.corners.astype(int)
            cv.polylines(img, [c.reshape(-1, 1, 2)], True, (0, 255, 0), 2)
            cv.putText(img, str(d.tag_id), tuple(c[0]), cv.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
        return img


def main():
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--fonte", default="0", help="índice da webcam ou URL do vídeo")
    ap.add_argument("--imagem", help="detectar numa imagem (caminho pode ter acento)")
    ap.add_argument("--tamanho", type=float, help="lado da tag em m (padrão: config/autonomia.json)")
    a = ap.parse_args()
    cfg = json.loads((RAIZ / "config" / "autonomia.json").read_text(encoding="utf-8"))["tags"]
    det = DetectorTags(tamanho_m=a.tamanho or cfg["tamanho_m"], familia=cfg["familia"],
                       margem_min=cfg["margem_decisao_min"])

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
