"""Calibração da câmera do robô com as fotos do tabuleiro de xadrez (fotos/calibracao/).

Mesmo método do "aula yolo/calibracamera (1).py" (findChessboardCorners + cornerSubPix + calibrateCamera),
mas sem janelas, lendo arquivos em caminhos com acento e salvando o resultado em JSON.

As fotos são da resolução cheia do sensor (3280x2464) e enxergam o mesmo campo de visão do vídeo
(640x480, ver pi/camera_pi.py). Por isso a matriz do vídeo é a da foto multiplicada pela escala.

Uso:
    python visao/calibrar_camera.py                       # tabuleiro 6x9 cantos internos
    python visao/calibrar_camera.py --xadrez 6x9 --casa-mm 25
"""
import argparse
import glob
import json
from pathlib import Path

import cv2 as cv
import numpy as np

RAIZ = Path(__file__).resolve().parent.parent

ap = argparse.ArgumentParser()
ap.add_argument("--fotos", default=str(RAIZ / "fotos" / "calibracao"))
ap.add_argument("--xadrez", default="5x8",
                help="cantos INTERNOS (colunas x linhas); o tabuleiro de 6x9 casas tem 5x8 cantos internos")
ap.add_argument("--casa-mm", type=float, default=1.0,
                help="lado da casa em mm (não muda a matriz; só a escala das poses salvas)")
ap.add_argument("--video", default="640x480", help="resolução do vídeo para converter a matriz")
ap.add_argument("--saida", default=str(RAIZ / "visao" / "calibracao_camera.json"))
args = ap.parse_args()
cols, linhas = (int(v) for v in args.xadrez.lower().split("x"))
vw, vh = (int(v) for v in args.video.lower().split("x"))

criteria = (cv.TERM_CRITERIA_EPS + cv.TERM_CRITERIA_MAX_ITER, 30, 0.001)
objp = np.zeros((cols * linhas, 3), np.float32)
objp[:, :2] = np.mgrid[0:cols, 0:linhas].T.reshape(-1, 2) * args.casa_mm

objpoints, imgpoints, usadas, recusadas = [], [], [], []
tamanho = None
arquivos = sorted(glob.glob(str(Path(args.fotos) / "*.jpg")) + glob.glob(str(Path(args.fotos) / "*.png")))
print(f"{len(arquivos)} fotos em {args.fotos}")
for f in arquivos:
    img = cv.imdecode(np.fromfile(f, np.uint8), cv.IMREAD_COLOR)  # cv.imread falha com acento no caminho
    gray = cv.cvtColor(img, cv.COLOR_BGR2GRAY)
    if tamanho is None:
        tamanho = gray.shape[::-1]
    elif gray.shape[::-1] != tamanho:
        recusadas.append((Path(f).name, f"resolução {gray.shape[1]}x{gray.shape[0]} diferente"))
        continue
    # detector "SB" (mais robusto a desfoque e iluminação, já com precisão subpixel); se falhar,
    # o detector clássico da aula + cornerSubPix
    ret, corners2 = cv.findChessboardCornersSB(gray, (cols, linhas), cv.CALIB_CB_EXHAUSTIVE | cv.CALIB_CB_ACCURACY)
    if not ret:
        ret, corners = cv.findChessboardCorners(gray, (cols, linhas),
                                                cv.CALIB_CB_ADAPTIVE_THRESH | cv.CALIB_CB_NORMALIZE_IMAGE)
        if not ret:
            recusadas.append((Path(f).name, "xadrez não encontrado"))
            continue
        corners2 = cv.cornerSubPix(gray, corners, (11, 11), (-1, -1), criteria)
    corners2 = corners2.astype(np.float32).reshape(-1, 1, 2)
    objpoints.append(objp)
    imgpoints.append(corners2)
    usadas.append(Path(f).name)

for nome, motivo in recusadas:
    print(f"  ignorada: {nome} ({motivo})")
if len(usadas) < 5:
    raise SystemExit(f"só {len(usadas)} fotos com o tabuleiro; tire pelo menos 10-15")

rms, mtx, dist, rvecs, tvecs = cv.calibrateCamera(objpoints, imgpoints, tamanho, None, None)

# erro de reprojeção por foto: fotos ruins (borradas, tabuleiro curvo) aparecem com erro alto
erros = []
for op, ip, rv, tv in zip(objpoints, imgpoints, rvecs, tvecs):
    proj, _ = cv.projectPoints(op, rv, tv, mtx, dist)
    erros.append(float(np.sqrt(np.mean(np.sum((ip.reshape(-1, 2) - proj.reshape(-1, 2)) ** 2, axis=1)))))

# a mesma câmera no vídeo: mesma região do sensor, só reduzida
sx, sy = vw / tamanho[0], vh / tamanho[1]
mtx_video = mtx.copy()
mtx_video[0, 0] *= sx
mtx_video[0, 2] = (mtx[0, 2] + 0.5) * sx - 0.5
mtx_video[1, 1] *= sy
mtx_video[1, 2] = (mtx[1, 2] + 0.5) * sy - 0.5

np.set_printoptions(suppress=True, precision=4)
print(f"\nfotos usadas: {len(usadas)} de {len(arquivos)} | resolução {tamanho[0]}x{tamanho[1]}")
print(f"erro RMS de reprojeção: {rms:.3f} px (bom: < 1 px)")
print("pior foto: {} ({:.2f} px)".format(usadas[int(np.argmax(erros))], max(erros)))
print(f"\nmtx (fotos {tamanho[0]}x{tamanho[1]}):\n{mtx}")
print(f"\nmtx (vídeo {vw}x{vh}):\n{mtx_video}")
print(f"\ndist (k1, k2, p1, p2, k3): {dist.ravel()}")
fov_x = 2 * np.degrees(np.arctan(tamanho[0] / (2 * mtx[0, 0])))
fov_y = 2 * np.degrees(np.arctan(tamanho[1] / (2 * mtx[1, 1])))
print(f"campo de visão: {fov_x:.1f}° x {fov_y:.1f}°")

resultado = {
    "xadrez_cantos_internos": [cols, linhas],
    "fotos_usadas": usadas,
    "fotos_ignoradas": [{"arquivo": n, "motivo": m} for n, m in recusadas],
    "erro_rms_px": rms,
    "erro_por_foto_px": dict(zip(usadas, erros)),
    "foto": {"resolucao": list(tamanho), "mtx": mtx.tolist()},
    "video": {"resolucao": [vw, vh], "mtx": mtx_video.tolist()},
    "dist": dist.ravel().tolist(),
    "camera_params_apriltag_video": [mtx_video[0, 0], mtx_video[1, 1], mtx_video[0, 2], mtx_video[1, 2]],
    "fov_graus": [fov_x, fov_y],
}
Path(args.saida).write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"\nsalvo em {args.saida}")
