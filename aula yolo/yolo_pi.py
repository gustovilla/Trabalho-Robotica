from ultralytics import YOLO
from pupil_apriltags import Detector
import cv2 as cv
import numpy as np
import argparse
import os
import time

# Versão do yolo.py para o Raspberry Pi 3:
# - modelo NCNN em 320 px (~4 FPS) no lugar do yolo26n-seg.pt em PyTorch (~0,2 FPS)
# - AprilTag no frame original 640x480, que é a resolução da calibração (mtx)
# - YOLO roda a cada N frames; AprilTag roda em todos
# - sem janela quando não há monitor (ex.: rodando pelo SSH sem DISPLAY)

parser = argparse.ArgumentParser()
parser.add_argument("--fonte", default="0", help="índice da webcam, 'csi' (câmera do flat cable) ou caminho de imagem/vídeo")
parser.add_argument("--modelo", default="yolo26n_320_ncnn_model")
parser.add_argument("--imgsz", type=int, default=320)
parser.add_argument("--yolo-cada", type=int, default=2, help="rodar o YOLO a cada N frames")
parser.add_argument("--sem-janela", action="store_true")
parser.add_argument("--frames", type=int, default=0, help="parar após N frames (0 = infinito)")
args = parser.parse_args()

mostrar = not args.sem_janela and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

class CameraCSI:
    """Câmera CSI (flat cable) pelo rpicam-vid; o OpenCV não abre essa câmera direto.
    Uma thread lê os quadros YUV420 do pipe e guarda só o mais novo, para não acumular atraso."""

    def __init__(self, w=640, h=480, fps=15):
        import subprocess, threading
        self.w, self.h = w, h
        self.proc = subprocess.Popen(
            ["rpicam-vid", "-n", "-t", "0", "--codec", "yuv420", "--width", str(w), "--height", str(h),
             "--framerate", str(fps), "-o", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.frame = None
        self.novo = threading.Event()
        threading.Thread(target=self._ler, daemon=True).start()

    def _ler(self):
        tam = self.w * self.h * 3 // 2
        while True:
            dados = self.proc.stdout.read(tam)
            if len(dados) < tam:
                self.frame = None
                self.novo.set()
                return
            yuv = np.frombuffer(dados, np.uint8).reshape(self.h * 3 // 2, self.w)
            self.frame = cv.cvtColor(yuv, cv.COLOR_YUV2BGR_I420)
            self.novo.set()

    def read(self):
        self.novo.wait(5)
        self.novo.clear()
        return self.frame is not None, self.frame

    def release(self):
        self.proc.terminate()


fonte = int(args.fonte) if args.fonte.isdigit() else args.fonte
imagem_fixa = isinstance(fonte, str) and fonte.lower().endswith((".jpg", ".jpeg", ".png"))
if imagem_fixa:
    imagem = cv.imread(fonte)
elif fonte == "csi":
    camera = CameraCSI()
else:
    camera = cv.VideoCapture(fonte, cv.CAP_V4L2) if isinstance(fonte, int) else cv.VideoCapture(fonte)
    camera.set(cv.CAP_PROP_FRAME_WIDTH, 640)
    camera.set(cv.CAP_PROP_FRAME_HEIGHT, 480)
    camera.set(cv.CAP_PROP_BUFFERSIZE, 1)  # evita acumular frames atrasados

model = YOLO(args.modelo, task="detect")

tag_size = 0.04

# calibração da Pi Camera v2 do robô no vídeo 640x480 (visao/calibrar_camera.py, 11/11/2026)
mtx=np.array([[495.6677,   0,         339.691],
 [  0,         496.4814, 256.1663],
 [  0,           0,           1        ]])

at_detector = Detector(
   families="tag25h9",
   nthreads=4,  # o Pi 3 tem 4 núcleos
   quad_decimate=1.0,
   quad_sigma=0.0,
   refine_edges=1,
   decode_sharpening=0.25,
   debug=0
)

camera_params = (
    mtx[0,0],
    mtx[1,1],
    mtx[0,2],
    mtx[1,2]
)

dist_coeffs = np.array([[0.1932, -0.3182, 0.0107, 0.0141, 0.1336]])  # k1, k2, p1, p2, k3

n = 0
caixas = []
t_ant = time.time()
fps = 0.0

while True:
    if imagem_fixa:
        frame = imagem.copy()
    else:
        success, frame = camera.read()
        if not success:
            print("Sem imagem da câmera/fonte")
            break
    if frame.shape[:2] != (480, 640):
        frame = cv.resize(frame, (640, 480), interpolation=cv.INTER_AREA)

    frameU = cv.undistort(frame, mtx, dist_coeffs, None)

    # YOLO só em alguns frames; nos outros reaproveita as últimas caixas
    if n % args.yolo_cada == 0:
        results = model.predict(source=frameU, imgsz=args.imgsz, iou=0.5, conf=0.5, verbose=False)
        caixas = [(model.names[int(c)], float(p), b.astype(int))
                  for c, p, b in zip(results[0].boxes.cls, results[0].boxes.conf, results[0].boxes.xyxy.numpy())]

    gray = cv.cvtColor(frameU, cv.COLOR_BGR2GRAY)
    points = at_detector.detect(gray,estimate_tag_pose=True,camera_params=camera_params,tag_size=tag_size)

    for nome, conf, (x1, y1, x2, y2) in caixas:
        cv.rectangle(frameU, (x1, y1), (x2, y2), (255, 0, 0), 2)
        cv.putText(frameU, f"{nome} {conf:.2f}", (x1, y1 - 5), cv.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 0), 2)

    for point in points:
        p1 = (int(point.corners[0][0]), int(point.corners[0][1]))
        p2 = (int(point.corners[1][0]), int(point.corners[1][1]))
        cv.line(frameU, p1, p2, (0, 255, 0), 5)
        x, y, z = point.pose_t[0][0], point.pose_t[1][0], point.pose_t[2][0]
        dist = np.sqrt(x**2 + y**2 + z**2)
        cv.putText(frameU, f"ID {point.tag_id} Dist: {dist:.2f}m", (p1[0], p1[1] - 10),
                   cv.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

    agora = time.time()
    fps = 0.9 * fps + 0.1 * (1.0 / (agora - t_ant)) if n else 1.0 / (agora - t_ant)
    t_ant = agora
    cv.putText(frameU, f"FPS: {fps:.1f}", (10, 25), cv.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)

    if not mostrar and n % 10 == 0:
        tags = [f"ID{p.tag_id}:{np.linalg.norm(p.pose_t):.2f}m" for p in points]
        print(f"frame {n} | FPS {fps:.1f} | objetos {[c[0] for c in caixas]} | tags {tags}")

    if mostrar:
        cv.imshow('YOLO Webcam', frameU)
        # Pressione 'q' para sair
        if cv.waitKey(1) & 0xFF == ord('q'):
            break

    n += 1
    if args.frames and n >= args.frames:
        cv.imwrite("saida_yolo_pi.jpg", frameU)
        break

if not imagem_fixa:
    camera.release()
cv.destroyAllWindows()
# liberar o detector antes de sair: com o NCNN carregado, a finalização automática dá erro de malloc
del at_detector
