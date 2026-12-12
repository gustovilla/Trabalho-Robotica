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
ap.add_argument("--kbps", type=int, default=1200,
                help="taxa do encoder; o contrato limita o vídeo a 1500 kbps e em cenas com muito detalhe "
                     "o encoder passa da meta (com 1500 chegou a ~2 Mbps), então fica uma folga")
ap.add_argument("--porta-foto", type=int, default=8090, help="porta HTTP das fotos")
ap.add_argument("--qualidade-foto", type=int, default=85,
                help="qualidade JPEG das fotos (85: ~metade do tamanho de 95, chega mais rápido pelo Wi-Fi do Pi 3)")
ap.add_argument("--rotacao", type=int, choices=[0, 180], default=0, help="girar a imagem (o sensor só aceita 0 ou 180)")
ap.add_argument("--saida", choices=["pyav", "ffmpeg"], default="pyav",
                help="quem empacota o H.264 em MPEG-TS: pyav (dentro do picamera2) ou um processo ffmpeg")
ap.add_argument("--mux-buffer", action="store_true",
                help="deixar o buffer padrão do MPEG-TS do ffmpeg (~0,7 s de muxdelay); só para comparação")
ap.add_argument("--carimbo", action="store_true",
                help="diagnóstico: grava a hora do Pi (ms) como faixa de blocos no topo do vídeo, "
                     "para latencia/medir_atraso_video.py medir o atraso câmera -> interface")
ap.add_argument("--awb", choices=["auto", "incandescent", "tungsten", "fluorescent", "indoor", "daylight", "cloudy"],
                default="auto", help="modo do balanço de branco automático (no escuro o auto puxa para o roxo)")
ap.add_argument("--ganhos-cor", default="", metavar="R,B",
                help="desliga o balanço automático e fixa os ganhos de vermelho e azul (ex.: 1.6,1.4); menos azul tira o roxo")
ap.add_argument("--saturacao", type=float, default=None,
                help="saturação da cor (1 = normal, 0 = imagem em tons de cinza)")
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


def controles_cor():
    """Controles de cor das opções --awb / --ganhos-cor / --saturacao (valem no vídeo e nas fotos)."""
    from libcamera import controls as lc

    c = {}
    if args.ganhos_cor:
        r, b = (float(x) for x in args.ganhos_cor.split(","))
        c.update(AwbEnable=False, ColourGains=(r, b))
    elif args.awb != "auto":
        modos = {"incandescent": lc.AwbModeEnum.Incandescent, "tungsten": lc.AwbModeEnum.Tungsten,
                 "fluorescent": lc.AwbModeEnum.Fluorescent, "indoor": lc.AwbModeEnum.Indoor,
                 "daylight": lc.AwbModeEnum.Daylight, "cloudy": lc.AwbModeEnum.Cloudy}
        c.update(AwbEnable=True, AwbMode=modos[args.awb])
    if args.saturacao is not None:
        c["Saturation"] = args.saturacao
    return c


COR = controles_cor()
if COR:
    cfg_video["controls"].update(COR)
    cfg_foto.setdefault("controls", {}).update(COR)
    picam2.configure(cfg_video)
    print(f"cor: {COR}", flush=True)

if args.carimbo:
    from picamera2 import MappedArray

    BLOCO, BITS = 16, 32  # blocos alinhados aos macroblocos do H.264: sobrevivem à compressão

    import collections
    t_quadros = collections.deque(maxlen=120)  # hora do carimbo de cada quadro, na ordem em que entram no encoder

    def carimbar(request):
        # hora do Pi em ms (32 bits, volta a zero a cada ~49 dias) no plano Y do YUV420
        t_quadros.append(time.monotonic())
        ms = int(time.time() * 1000) & 0xFFFFFFFF
        bits = [1, 0] + [(ms >> (BITS - 1 - i)) & 1 for i in range(BITS)]
        with MappedArray(request, "main") as m:
            y = m.array  # YUV420: as primeiras `altura` linhas são a luminância
            for i, b in enumerate(bits):
                y[0:BLOCO, i * BLOCO:(i + 1) * BLOCO] = 235 if b else 16

    picam2.pre_callback = carimbar

# o encoder entrega H.264 cru, que é empacotado em MPEG-TS e mandado por UDP (o formato do robo_video.py)
destino = f"udp://{args.gs}:{args.porta}?pkt_size=1316"
ffmpeg = None
saida_falhou = threading.Event()
if args.saida == "pyav":
    from picamera2.outputs import PyavOutput
    saida = PyavOutput(destino, format="mpegts")
    # se um envio falha (ex.: "Connection refused" com a interface do PC fechada), o PyavOutput fecha
    # a saída e não reabre mais: o vídeo some sem erro. O vigia abaixo religa quando isso acontece.
    saida.error_callback = lambda e: (print(f"saída de vídeo falhou: {e}", flush=True), saida_falhou.set())
else:
    # Sem -muxdelay/-muxpreload 0 o muxer MPEG-TS segura ~0,7 s de vídeo antes de mandar.
    sem_buffer = [] if args.mux_buffer else ["-muxdelay", "0", "-muxpreload", "0", "-flush_packets", "1"]
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-fflags", "nobuffer",
         "-f", "h264", "-framerate", str(args.fps), "-i", "-", "-c:v", "copy", "-bsf:v", "dump_extra",
         *sem_buffer, "-f", "mpegts", "-mpegts_flags", "resend_headers", destino],
        stdin=subprocess.PIPE,
    )
    saida = FileOutput(ffmpeg.stdin)

if args.carimbo:
    # diagnóstico: tempo entre o quadro sair da câmera (carimbo) e sair do encoder H.264, no log a cada 5 s
    _saida_original = saida.outputframe
    _medidas, _ultimo_log = [], [time.monotonic()]

    def outputframe_medido(*a, **k):
        agora = time.monotonic()
        if t_quadros:
            _medidas.append((agora - t_quadros.popleft()) * 1000)
        if agora - _ultimo_log[0] >= 5 and _medidas:
            m = sorted(_medidas)
            print(f"encoder: câmera -> H.264 pronto p50 {m[len(m) // 2]:.0f} ms, máx {m[-1]:.0f} ms, "
                  f"{len(t_quadros)} quadros na fila", flush=True)
            _medidas.clear()
            _ultimo_log[0] = agora
        return _saida_original(*a, **k)

    saida.outputframe = outputframe_medido

# hora do último quadro entregue à saída, para o vigia abaixo
ultimo_quadro = [time.monotonic()]
_outputframe_anterior = saida.outputframe


def outputframe_vigiado(*a, **k):
    ultimo_quadro[0] = time.monotonic()
    return _outputframe_anterior(*a, **k)


saida.outputframe = outputframe_vigiado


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
            ultimo_quadro[0] = time.monotonic()
        return imagem, time.monotonic() - t0


def vigiar_video():
    """Religa o encoder (e com ele a saída de rede) se a saída falhar ou nenhum quadro sair por 3 s.

    Visto em 11/11: depois que a interface do PC fechou e reabriu (porta UDP fechada por um tempo),
    o vídeo parou e só voltou reiniciando o encoder.
    """
    global encoder
    while True:
        time.sleep(1)
        with trava:  # não briga com uma foto em andamento
            parado = time.monotonic() - ultimo_quadro[0]
            if parado < 3 and not saida_falhou.is_set():
                continue
            saida_falhou.clear()
            print(f"vídeo parado (último quadro há {parado:.1f} s): reiniciando o encoder e a saída", flush=True)
            try:
                picam2.stop_encoder()
            except Exception as e:
                print(f"  stop_encoder: {e}", flush=True)
            encoder = novo_encoder()
            picam2.start_encoder(encoder, saida)
            ultimo_quadro[0] = time.monotonic()


threading.Thread(target=vigiar_video, daemon=True).start()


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
    if ffmpeg is not None:
        ffmpeg.stdin.close()
        ffmpeg.wait(timeout=5)
