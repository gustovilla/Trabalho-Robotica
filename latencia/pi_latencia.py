"""Teste de latência do ciclo completo, lado do Raspberry Pi.

Webcam -> carimbo do número do quadro na imagem -> ffmpeg H.264 (mesmas opções do robo_video.py)
-> UDP para a base -> base detecta e publica o resultado por MQTT -> este script recebe e mede.

A latência é medida só com o relógio do Pi: hora da captura do quadro N até a chegada do
resultado do quadro N. Não precisa sincronizar relógios entre Pi e PC.

Uso (no Pi, com a câmera livre):
    ~/yolo/.venv/bin/python pi_latencia.py --pc 192.168.1.118
"""
import argparse
import json
import subprocess
import threading
import time

import cv2 as cv
import numpy as np
import paho.mqtt.client as mqtt

# carimbo: faixa no topo da imagem com 2 blocos de sincronismo (branco, preto) + 16 bits do seq
BLOCO = 32
ALT = 24
BITS = 16

ap = argparse.ArgumentParser()
ap.add_argument("--pc", required=True, help="IP do PC da base (destino do vídeo)")
ap.add_argument("--broker", help="IP do broker MQTT (padrão: o mesmo do --pc)")
ap.add_argument("--porta", type=int, default=5000)
ap.add_argument("--topico", default="rover01/visao")
ap.add_argument("--dispositivo", default="/dev/video0")
ap.add_argument("--tamanho", default="640x480")
ap.add_argument("--fps", type=int, default=30)
ap.add_argument("--kbps", type=int, default=1500)
ap.add_argument("--encoder", choices=["hw", "sw"], default="hw", help="hw = h264_v4l2m2m; sw = libx264")
ap.add_argument("--duracao", type=float, default=60, help="segundos de teste")
ap.add_argument("--limite-ms", type=float, default=300, help="idade máxima aceitável de um resultado")
args = ap.parse_args()
broker = args.broker or args.pc
w, h = (int(v) for v in args.tamanho.split("x"))


def carimbar(frame, seq):
    bits = [1, 0] + [(seq >> (BITS - 1 - i)) & 1 for i in range(BITS)]
    for i, b in enumerate(bits):
        frame[0:ALT, i * BLOCO:(i + 1) * BLOCO] = 255 if b else 0


camera = cv.VideoCapture(args.dispositivo, cv.CAP_V4L2)
camera.set(cv.CAP_PROP_FOURCC, cv.VideoWriter_fourcc(*"MJPG"))
camera.set(cv.CAP_PROP_FRAME_WIDTH, w)
camera.set(cv.CAP_PROP_FRAME_HEIGHT, h)
camera.set(cv.CAP_PROP_FPS, args.fps)
camera.set(cv.CAP_PROP_BUFFERSIZE, 1)
if not camera.isOpened():
    raise SystemExit(f"não abriu {args.dispositivo} (outro programa usando a câmera?)")

if args.encoder == "hw":
    enc = ["-pix_fmt", "yuv420p", "-c:v", "h264_v4l2m2m", "-profile:v", "66", "-b:v", f"{args.kbps}k",
           "-g", str(args.fps), "-bsf:v", "dump_extra"]
else:
    enc = ["-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
           "-b:v", f"{args.kbps}k", "-maxrate", f"{args.kbps}k", "-bufsize", f"{args.kbps // 2}k",
           "-g", str(args.fps), "-threads", "2"]
ff = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-fflags", "nobuffer",
      "-f", "rawvideo", "-pix_fmt", "bgr24", "-video_size", f"{w}x{h}", "-framerate", str(args.fps), "-i", "-",
      "-an", *enc, "-flush_packets", "1", "-f", "mpegts", "-mpegts_flags", "resend_headers",
      f"udp://{args.pc}:{args.porta}?pkt_size=1316"]
ffmpeg = subprocess.Popen(ff, stdin=subprocess.PIPE)

trava = threading.Lock()
t_captura = {}   # seq -> hora da captura (monotonic)
latencias = []   # (ms, t_proc_ms do PC)
enviados = 0


def ao_conectar(cliente, userdata, flags, rc, props=None):
    print(f"MQTT conectado a {broker} (rc={rc}); assinando {args.topico}")
    cliente.subscribe(args.topico, qos=0)


def ao_receber(cliente, userdata, msg):
    agora = time.monotonic()
    try:
        r = json.loads(msg.payload)
        seq = int(r["seq"])
    except (ValueError, KeyError):
        return
    with trava:
        t0 = t_captura.pop(seq, None)
        if t0 is not None:
            latencias.append(((agora - t0) * 1000, float(r.get("t_proc_ms", 0))))


cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="rover01-latencia")
cliente.on_connect = ao_conectar
cliente.on_message = ao_receber
cliente.connect(broker, 1883, keepalive=10)
cliente.loop_start()


def resumo(lat, enviados, dt, titulo):
    if not lat:
        print(f"{titulo}: {enviados} quadros enviados, nenhum resultado recebido")
        return
    ms = np.array([l[0] for l in lat])
    proc = np.array([l[1] for l in lat])
    print(f"{titulo}: enviados {enviados} ({enviados / dt:.1f} fps) | resultados {len(ms)} "
          f"({100 * len(ms) / max(enviados, 1):.0f}%) | latência média {ms.mean():.0f} ms, "
          f"p50 {np.percentile(ms, 50):.0f}, p95 {np.percentile(ms, 95):.0f}, máx {ms.max():.0f} | "
          f"> {args.limite_ms:.0f} ms: {100 * (ms > args.limite_ms).mean():.0f}% | proc. PC {proc.mean():.0f} ms")


inicio = time.monotonic()
ultimo_print = inicio
lat_janela, env_janela = [], 0
seq = 0
try:
    while time.monotonic() - inicio < args.duracao:
        ok, frame = camera.read()
        if not ok:
            print("sem imagem da câmera")
            break
        t = time.monotonic()
        if frame.shape[1] != w or frame.shape[0] != h:
            frame = cv.resize(frame, (w, h))
        carimbar(frame, seq)
        with trava:
            t_captura[seq] = t
            if len(t_captura) > 2000:  # quadros sem resposta não ficam acumulando
                for k in list(t_captura)[:1000]:
                    del t_captura[k]
        ffmpeg.stdin.write(frame.tobytes())
        enviados += 1
        env_janela += 1
        seq = (seq + 1) % (1 << BITS)

        if t - ultimo_print >= 2:
            with trava:
                novos = latencias[len(lat_janela):]
                lat_janela = list(latencias)
            resumo(novos, env_janela, t - ultimo_print, "2 s")
            env_janela, ultimo_print = 0, t
except (KeyboardInterrupt, BrokenPipeError):
    pass
finally:
    time.sleep(1)  # dá tempo para os últimos resultados chegarem
    with trava:
        total = list(latencias)
    print()
    resumo(total, enviados, time.monotonic() - inicio - 1, "TOTAL")
    cliente.loop_stop()
    ffmpeg.stdin.close()
    ffmpeg.wait(timeout=5)
    camera.release()
