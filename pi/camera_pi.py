"""Câmera do robô (Raspberry Pi Camera v2 / IMX219, CSI): vídeo para a base + fotos em resolução máxima.

Um único programa é dono da câmera (o libcamera só deixa um processo usá-la por vez):
  - vídeo: 640x480 a 30 fps, H.264 do encoder de hardware, MPEG-TS por UDP para a ground station
    (o mesmo formato do robo_video.py, então a interface recebe igual). O sensor trabalha no modo
    1640x1232 (campo de visão inteiro, 2x2 binning) e o ISP reduz para 640x480, ou seja, o vídeo e a
    foto enxergam a MESMA região; só muda a escala. Assim a calibração feita nas fotos vale para o vídeo.
  - foto: GET http://<pi>:8090/foto pausa o vídeo ~1 s, captura em 3280x2464 e devolve JPEG qualidade 85 (ou PNG).

Roda com o python3 do sistema (precisa do picamera2 do Raspberry Pi OS):
    python3 camera_pi.py --gs 192.168.1.118
"""
import argparse
import io
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import simplejpeg
from libcamera import Transform
from picamera2 import Picamera2
from picamera2.encoders import H264Encoder
from picamera2.outputs import FileOutput

ap = argparse.ArgumentParser()
ap.add_argument("--gs", required=True, help="IP da ground station (destino do vídeo)")
ap.add_argument("--porta", type=int, default=5000, help="porta UDP do vídeo na ground station")
ap.add_argument("--tamanho", default="640x480", help="resolução do vídeo")
ap.add_argument("--fps", type=int, default=30)
ap.add_argument("--kbps", type=int, default=1500)
ap.add_argument("--porta-foto", type=int, default=8090, help="porta HTTP das fotos")
ap.add_argument("--qualidade-foto", type=int, default=85,
                help="qualidade JPEG das fotos (85: ~metade do tamanho de 95, chega mais rápido pelo Wi-Fi do Pi 3)")
ap.add_argument("--rotacao", type=int, choices=[0, 180], default=0, help="girar a imagem (o sensor só aceita 0 ou 180)")
args = ap.parse_args()
largura, altura = (int(v) for v in args.tamanho.lower().split("x"))

picam2 = Picamera2()
SENSOR_MAX = picam2.sensor_resolution  # (3280, 2464) na Camera v2
transform = Transform(hflip=1, vflip=1) if args.rotacao == 180 else Transform()

# modo do sensor com o campo de visão inteiro e taxa alta: na Camera v2 é o 1640x1232 (binning 2x2)
modo_video = max((m for m in picam2.sensor_modes
                  if m["crop_limits"][2:] == SENSOR_MAX and m["fps"] >= args.fps),
                 key=lambda m: m["size"][0], default=None)
cfg_video = picam2.create_video_configuration(
    main={"size": (largura, altura), "format": "YUV420"},
    raw={"size": modo_video["size"]} if modo_video else None,
    controls={"FrameRate": args.fps},
    transform=transform,
)
cfg_foto = picam2.create_still_configuration(
    main={"size": SENSOR_MAX, "format": "RGB888"},  # RGB888 do picamera2 = bytes em ordem BGR
    buffer_count=1,
    transform=transform,
)
picam2.configure(cfg_video)

# o encoder entrega H.264 cru; o ffmpeg só empacota em MPEG-TS e manda por UDP (igual ao robo_video.py)
ffmpeg = subprocess.Popen(
    ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-fflags", "nobuffer",
     "-f", "h264", "-framerate", str(args.fps), "-i", "-", "-c:v", "copy", "-bsf:v", "dump_extra",
     "-f", "mpegts", "-mpegts_flags", "resend_headers", f"udp://{args.gs}:{args.porta}?pkt_size=1316"],
    stdin=subprocess.PIPE,
)
saida = FileOutput(ffmpeg.stdin)


def novo_encoder():
    # repeat=True repete SPS/PPS a cada keyframe: quem entra no meio (ou depois de uma foto) decodifica logo
    return H264Encoder(bitrate=args.kbps * 1000, repeat=True, iperiod=args.fps, profile="baseline")


trava = threading.Lock()
encoder = novo_encoder()
picam2.start_encoder(encoder, saida)
picam2.start()
modo_txt = f"{modo_video['size'][0]}x{modo_video['size'][1]}" if modo_video else "automático"
print(f"vídeo {largura}x{altura}@{args.fps} -> udp://{args.gs}:{args.porta} (sensor {modo_txt}) | "
      f"fotos {SENSOR_MAX[0]}x{SENSOR_MAX[1]} em http://0.0.0.0:{args.porta_foto}/foto", flush=True)


def capturar_foto():
    """Para o vídeo, captura no modo de resolução máxima e volta ao vídeo. Devolve a imagem BGR."""
    global encoder
    with trava:
        t0 = time.monotonic()
        picam2.stop_encoder()
        try:
            imagem = picam2.switch_mode_and_capture_array(cfg_foto, "main")  # volta ao modo de vídeo sozinho
        finally:
            encoder = novo_encoder()
            picam2.start_encoder(encoder, saida)
        return imagem, time.monotonic() - t0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def responder(self, status, tipo, corpo, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/status":
            info = {"video": f"{largura}x{altura}@{args.fps}", "sensor_video": modo_txt,
                    "foto": f"{SENSOR_MAX[0]}x{SENSOR_MAX[1]}", "rotacao": args.rotacao}
            return self.responder(200, "application/json", json.dumps(info).encode())
        if url.path != "/foto":
            return self.responder(404, "text/plain", b"use /foto ou /status")
        formato = parse_qs(url.query).get("formato", ["jpg"])[0]
        try:
            img, dt = capturar_foto()
            t1 = time.monotonic()
            if formato == "png":
                from PIL import Image  # PNG sem perda: mais lento no Pi 3 (~5 s) e ~15 MB
                buf = io.BytesIO()
                Image.fromarray(img[:, :, ::-1]).save(buf, format="PNG", compress_level=1)
                corpo, tipo = buf.getvalue(), "image/png"
            else:
                corpo, tipo = simplejpeg.encode_jpeg(img, quality=args.qualidade_foto, colorspace="BGR"), "image/jpeg"
        except Exception as e:  # a interface mostra o erro; o vídeo já foi religado em capturar_foto
            return self.responder(500, "text/plain; charset=utf-8", f"falha na foto: {e}".encode())
        print(f"foto {img.shape[1]}x{img.shape[0]} {formato}: captura {dt:.1f} s, "
              f"codificação {time.monotonic() - t1:.1f} s, {len(corpo) / 1e6:.1f} MB", flush=True)
        self.responder(200, tipo, corpo, {"X-Resolucao": f"{img.shape[1]}x{img.shape[0]}"})


servidor = ThreadingHTTPServer(("0.0.0.0", args.porta_foto), Handler)
servidor.daemon_threads = True
try:
    servidor.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    picam2.stop_encoder()
    picam2.stop()
    ffmpeg.stdin.close()
    ffmpeg.wait(timeout=5)
