"""Teste de latência do ciclo completo, lado da base (PC).

Recebe o vídeo H.264 do Pi por UDP, lê o número do quadro carimbado na imagem, roda o YOLO
(opcional) e publica o resultado por MQTT para o Pi. Sempre processa o quadro mais novo:
quadros que chegam enquanto o YOLO ainda está ocupado são descartados, como no robô real.

Uso (no PC, com o broker MQTT rodando):
    python base_latencia.py --modelo ..\\weights_yolo_s.pt
    python base_latencia.py                 # sem YOLO: mede só rede + vídeo + MQTT
"""
import os

# opções do ffmpeg do OpenCV para não acumular atraso no receptor
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "fflags;nobuffer|flags;low_delay|probesize;32768|analyzeduration;0"

import argparse
import json
import threading
import time

import cv2 as cv
import numpy as np
import paho.mqtt.client as mqtt

BLOCO = 32
ALT = 24
BITS = 16

ap = argparse.ArgumentParser()
ap.add_argument("--porta", type=int, default=5000)
ap.add_argument("--broker", default="127.0.0.1")
ap.add_argument("--topico", default="rover01/visao")
ap.add_argument("--modelo", help="pesos do YOLO (.pt); sem isso não roda detecção")
ap.add_argument("--imgsz", type=int, default=640)
ap.add_argument("--device", default="", help="'' = automático, 'cpu' ou '0' (GPU)")
ap.add_argument("--mostrar", action="store_true", help="abrir janela com o vídeo recebido")
args = ap.parse_args()


def ler_seq(frame):
    g = cv.cvtColor(frame[0:ALT, 0:(BITS + 2) * BLOCO], cv.COLOR_BGR2GRAY)
    m = [g[6:ALT - 6, i * BLOCO + 8:(i + 1) * BLOCO - 8].mean() for i in range(BITS + 2)]
    if m[0] < 170 or m[1] > 85:
        return None
    seq = 0
    for v in m[2:]:
        seq = (seq << 1) | int(v > 128)
    return seq


class Receptor(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.cap = cv.VideoCapture(f"udp://0.0.0.0:{args.porta}?overrun_nonfatal=1&fifo_size=5000000", cv.CAP_FFMPEG)
        self.trava = threading.Lock()
        self.novo = threading.Event()
        self.frame = None
        self.recebidos = 0

    def run(self):
        while True:
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.01)
                continue
            with self.trava:
                self.frame = frame
                self.recebidos += 1
            self.novo.set()

    def ultimo(self):
        self.novo.wait()
        with self.trava:
            self.novo.clear()
            return self.frame, self.recebidos


model = None
if args.modelo:
    from ultralytics import YOLO
    model = YOLO(args.modelo)
    model.predict(np.zeros((480, 640, 3), np.uint8), imgsz=args.imgsz, device=args.device, verbose=False)  # aquecimento
    print(f"YOLO carregado: {args.modelo} ({args.imgsz} px)")

cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="base-latencia")
cliente.connect(args.broker, 1883, keepalive=10)
cliente.loop_start()

receptor = Receptor()
receptor.start()
print(f"aguardando vídeo em udp://0.0.0.0:{args.porta} ...")

processados, invalidos, t_procs = 0, 0, []
rec_ant, ultimo_print = 0, time.monotonic()
try:
    while True:
        frame, recebidos = receptor.ultimo()
        seq = ler_seq(frame)
        if seq is None:
            invalidos += 1
            continue
        t = time.perf_counter()
        dets = []
        if model is not None:
            r = model.predict(frame, imgsz=args.imgsz, device=args.device, verbose=False)[0]
            hh, ww = frame.shape[:2]
            for c, p, (x1, y1, x2, y2) in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist(), r.boxes.xyxy.tolist()):
                dets.append({"classe": model.names[int(c)], "conf": round(p, 2),
                             "cx": round((x1 + x2) / 2 / ww, 3), "cy": round((y1 + y2) / 2 / hh, 3)})
        t_proc = (time.perf_counter() - t) * 1000
        cliente.publish(args.topico, json.dumps({"seq": seq, "t_proc_ms": round(t_proc, 1), "dets": dets}), qos=0)
        processados += 1
        t_procs.append(t_proc)

        if args.mostrar:
            cv.imshow("base", frame)
            if cv.waitKey(1) & 0xFF == ord("q"):
                break

        agora = time.monotonic()
        if agora - ultimo_print >= 2:
            dt = agora - ultimo_print
            print(f"recebidos {(recebidos - rec_ant) / dt:.1f} fps | processados {processados / dt:.1f} fps | "
                  f"descartados {recebidos - rec_ant - processados - invalidos} | carimbo inválido {invalidos} | "
                  f"proc. {np.mean(t_procs):.0f} ms | último seq {seq} | detecções {[d['classe'] for d in dets]}")
            rec_ant, processados, invalidos, t_procs, ultimo_print = recebidos, 0, 0, [], agora
except KeyboardInterrupt:
    pass
finally:
    cliente.loop_stop()
    cv.destroyAllWindows()
