"""Interface web local da ground station do RoboCatch.

Serve a página de controle e faz a ponte entre o navegador e o robô:
  - vídeos: cada fonte (webcam, stream UDP do Pi, arquivo ou padrão de teste) é lida com OpenCV
    e reenviada ao navegador como MJPEG em /video/<id>.mjpg (o navegador não toca UDP/H.264 direto)
  - telemetria: eventos SSE em /api/telemetria, 10 por segundo (por enquanto SIMULADA)
  - comandos: POST /api/comando com JSON; ficam no log e, com --mqtt, são publicados no broker

Só usa a biblioteca padrão + OpenCV/numpy (+ paho-mqtt se usar --mqtt), todos no .venv-base.

Uso:
    python servidor.py                                   # dois vídeos de teste
    python servidor.py --video "Frontal=udp://0.0.0.0:5000" --video "Satélite=teste"
    python servidor.py --video "Webcam do PC=0" --mqtt 127.0.0.1
Depois abrir http://localhost:8080
"""
import os

# receptor de vídeo do OpenCV com o menor buffer possível (mesmas opções do teste de latência)
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS",
                      "fflags;nobuffer|flags;low_delay|probesize;32768|analyzeduration;0")

import argparse
import json
import math
import mimetypes
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2 as cv
import numpy as np

PASTA_WEB = Path(__file__).parent / "web"
PASTA_FOTOS = Path(__file__).parent.parent / "fotos"
CATEGORIAS_FOTO = ("calibracao", "artefatos")

ap = argparse.ArgumentParser()
ap.add_argument("--porta", type=int, default=8080)
ap.add_argument("--video", action="append", metavar="NOME=FONTE",
                help="fonte de vídeo: índice da webcam, URL (udp://, rtsp://, http://), arquivo ou 'teste'")
ap.add_argument("--mqtt", metavar="HOST", help="publicar os comandos no broker MQTT deste host")
ap.add_argument("--robo", default="rover01", help="prefixo dos tópicos MQTT")
ap.add_argument("--qualidade", type=int, default=75, help="qualidade JPEG do vídeo no navegador")
ap.add_argument("--xadrez", default="5x8", help="cantos internos do tabuleiro de calibração (colunas x linhas)")
ap.add_argument("--foto-remota", action="append", default=[], metavar="ID=URL",
                help="tirar a foto desse vídeo pela câmera de origem, em resolução máxima "
                     "(ex.: 0=http://192.168.1.159:8090/foto, servido pelo pi/camera_pi.py)")
ap.add_argument("--serial", metavar="PORTA",
                help="TESTE: Arduino direto pela USB deste PC (ex.: /dev/ttyUSB0); troca o pad por sliders por roda")
ap.add_argument("--baud", type=int, default=115200, help="velocidade da serial do --serial")
args = ap.parse_args()


# ------------------------------------------------------------------------------------------ vídeo
class FonteVideo(threading.Thread):
    """Lê uma fonte de vídeo continuamente e guarda só o quadro mais novo, já em JPEG."""

    def __init__(self, ident, nome, fonte):
        super().__init__(daemon=True)
        self.id_fonte, self.nome, self.fonte = ident, nome, fonte
        self.jpeg = None
        self.frame = None  # quadro original, sem a compressão JPEG do navegador (usado nas fotos)
        self.quadro_n = 0
        self.status = "conectando"
        self.fps = 0.0
        self.resolucao = None
        self.novo = threading.Condition()

    def info(self):
        return {"id": self.id_fonte, "nome": self.nome, "fonte": self.fonte, "status": self.status,
                "fps": round(self.fps, 1), "resolucao": self.resolucao}

    def publicar(self, frame):
        ok, buf = cv.imencode(".jpg", frame, [cv.IMWRITE_JPEG_QUALITY, args.qualidade])
        if not ok:
            return
        with self.novo:
            self.jpeg = buf.tobytes()
            self.frame = frame
            self.quadro_n += 1
            self.novo.notify_all()

    def run(self):
        if self.fonte.startswith("teste"):
            self.rodar_teste()
            return
        origem = int(self.fonte) if self.fonte.isdigit() else self.fonte
        while True:
            cap = cv.VideoCapture(origem, cv.CAP_DSHOW if isinstance(origem, int) else cv.CAP_FFMPEG)
            if not cap.isOpened():
                self.status = "sem sinal"
                time.sleep(2)
                continue
            self.status = "ao vivo"
            t_ant, n = time.monotonic(), 0
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                self.resolucao = f"{frame.shape[1]}x{frame.shape[0]}"
                self.publicar(frame)
                n += 1
                agora = time.monotonic()
                if agora - t_ant >= 1:
                    self.fps, t_ant, n = n / (agora - t_ant), agora, 0
            cap.release()
            self.status = "sem sinal"
            self.fps = 0
            time.sleep(1)

    def rodar_teste(self):
        """Padrão sintético para testar a interface sem câmera: barras, relógio e um alvo girando."""
        w, h = 640, 480
        cores = [(255, 255, 255), (0, 255, 255), (255, 255, 0), (0, 255, 0), (255, 0, 255), (0, 0, 255), (255, 0, 0)]
        base = np.zeros((h, w, 3), np.uint8)
        for i, c in enumerate(cores):
            base[:, i * w // len(cores):(i + 1) * w // len(cores)] = c
        base = (base * 0.35).astype(np.uint8)
        self.status, self.resolucao = "ao vivo (teste)", f"{w}x{h}"
        t0, t_ant, n = time.monotonic(), time.monotonic(), 0
        while True:
            t = time.monotonic() - t0
            f = base.copy()
            cx, cy = int(w / 2 + 180 * math.cos(t)), int(h / 2 + 120 * math.sin(1.3 * t))
            cv.circle(f, (cx, cy), 28, (40, 200, 255), -1)
            # texto no meio do quadro: em cima e embaixo ficam os rótulos da interface
            cv.putText(f, "SINAL DE TESTE", (w // 2 - 130, h // 2 - 10), cv.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
            cv.putText(f, time.strftime("%H:%M:%S") + f".{int(t * 10) % 10}", (w // 2 - 90, h // 2 + 30),
                       cv.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
            self.publicar(f)
            n += 1
            agora = time.monotonic()
            if agora - t_ant >= 1:
                self.fps, t_ant, n = n / (agora - t_ant), agora, 0
            time.sleep(1 / 30)


fontes = {}
for i, item in enumerate(args.video or ["Câmera frontal (teste)=teste", "Câmera satélite (teste)=teste2"]):
    nome, _, fonte = item.partition("=")
    if not fonte:
        nome, fonte = f"Vídeo {i + 1}", nome
    fontes[str(i)] = FonteVideo(str(i), nome.strip(), fonte.strip())
for f in fontes.values():
    f.start()


# ----------------------------------------------------------------------------- telemetria simulada
class Simulador(threading.Thread):
    """Gera telemetria plausível do rover até o robô real publicar a dele. Reage aos comandos."""

    def __init__(self):
        super().__init__(daemon=True)
        self.trava = threading.Lock()
        self.modo = "ESPERA"
        self.estado = "IDLE"
        self.estop = False
        self.bateria_v = 12.45
        self.x, self.y, self.yaw = 0.4, 0.4, 0.0
        self.v_cmd, self.w_cmd = 0.0, 0.0
        self.t_cmd = 0.0
        self.braco = {"base": 90.0, "ombro": 60.0, "cotovelo": 90.0, "garra": 0.0, "ferramenta": "pinca_1"}
        self.dados = {}

    def comando(self, c):
        with self.trava:
            tipo = c.get("tipo")
            if tipo == "estop":
                self.estop = bool(c.get("ativo", True))
                self.v_cmd = self.w_cmd = 0.0
            elif tipo == "modo" and not self.estop:
                self.modo = c["modo"]
            elif tipo == "conducao" and not self.estop:
                self.v_cmd, self.w_cmd, self.t_cmd = float(c.get("v", 0)), float(c.get("w", 0)), time.monotonic()
            elif tipo == "braco" and not self.estop:
                for k in ("base", "ombro", "cotovelo", "garra", "ferramenta"):
                    if k in c:
                        self.braco[k] = c[k]

    def run(self):
        dt, t0 = 0.1, time.monotonic()
        while True:
            t = time.monotonic() - t0
            with self.trava:
                if self.estop:
                    self.estado, v, w = "SAFE_STOP", 0.0, 0.0
                elif self.modo == "AUTONOMO":
                    fase = int(t / 6) % 3
                    self.estado = ("SEARCH", "ALIGN", "APPROACH")[fase]
                    v, w = (0.12, 0.35 * math.sin(t / 3)) if fase != 1 else (0.0, 0.6)
                elif self.modo == "MANUAL":
                    self.estado = "MANUAL_PICK"
                    if time.monotonic() - self.t_cmd > 0.5:  # watchdog: sem comando recente, para
                        self.v_cmd = self.w_cmd = 0.0
                    v, w = self.v_cmd, self.w_cmd
                elif self.modo == "TROCA_FERRAMENTA":
                    self.estado, v, w = "TOOL_CHANGE", 0.0, 0.0
                else:
                    self.estado, v, w = "IDLE", 0.0, 0.0

                self.yaw = (self.yaw + w * dt + math.pi) % (2 * math.pi) - math.pi
                self.x = min(1.9, max(0.1, self.x + v * math.cos(self.yaw) * dt))
                self.y = min(1.9, max(0.1, self.y + v * math.sin(self.yaw) * dt))
                b = 0.142  # bitola efetiva (m), só para a simulação
                v_esq, v_dir = v - w * b / 2, v + w * b / 2
                corrente = 0.9 + 4.5 * (abs(v_esq) + abs(v_dir)) + random.gauss(0, 0.08) + (0.6 if self.modo == "MANUAL" else 0)
                self.bateria_v = max(10.6, self.bateria_v - 0.00004 * corrente - 0.00002)
                pct = max(0, min(100, (self.bateria_v - 10.8) / (12.6 - 10.8) * 100))
                tof = max(40, 600 + 450 * math.sin(t / 4) + random.gauss(0, 12))
                self.dados = {
                    "simulado": True,
                    "t": time.time(),
                    "modo": self.modo,
                    "estado": self.estado,
                    "estop": self.estop,
                    "bateria": {"tensao_v": round(self.bateria_v + random.gauss(0, 0.01), 2),
                                "corrente_a": round(max(0, corrente), 2),
                                "percentual": round(pct, 1)},
                    "rodas": {"esq_cm_s": round(v_esq * 100 + random.gauss(0, 0.4), 1),
                              "dir_cm_s": round(v_dir * 100 + random.gauss(0, 0.4), 1)},
                    "pose": {"x_m": round(self.x, 3), "y_m": round(self.y, 3),
                             "yaw_deg": round(math.degrees(self.yaw), 1)},
                    "imu": {"giro_z_dps": round(math.degrees(w) + random.gauss(0, 0.5), 1)},
                    "tof_mm": round(tof),
                    "braco": dict(self.braco),
                    "link": {"latencia_ms": round(abs(random.gauss(38, 9)), 1),
                             "rssi_dbm": round(-52 + random.gauss(0, 2)),
                             "perda_pct": round(max(0, random.gauss(0.4, 0.3)), 1)},
                    "pi": {"cpu_pct": round(min(100, abs(random.gauss(46, 6))), 0),
                           "temp_c": round(58 + 4 * math.sin(t / 30) + random.gauss(0, 0.3), 1)},
                }
            time.sleep(dt)


simulador = Simulador()
simulador.start()

# ------------------------------------------------------------- TESTE: Arduino direto pela USB
ponte = None
if args.serial:
    from ponte_serial import PonteSerial

    ponte = PonteSerial(args.serial, args.baud)
    ponte.start()


def comando_serial(c):
    if ponte is None:
        return {"ok": False, "erro": "servidor sem --serial"}
    acao = c.get("acao")
    if acao == "parar":
        return {"ok": ponte.parar()}
    if acao == "zerar":
        return {"ok": ponte.zerar()}
    if acao == "motores":
        with simulador.trava:
            liberado = simulador.modo == "MANUAL" and not simulador.estop
        if not liberado:
            ponte.parar()
            return {"ok": False, "erro": "motores só no modo Manual e sem parada de emergência"}
        try:
            return {"ok": ponte.motores(c.get("esq", 0), c.get("dir", 0))}
        except (TypeError, ValueError):
            return {"ok": False, "erro": "esq/dir inválidos"}
    return {"ok": False, "erro": "ação desconhecida"}

# ------------------------------------------------------------------------------------------- MQTT
mqtt_cliente = None
if args.mqtt:
    import paho.mqtt.client as mqtt

    mqtt_cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="gs-interface")
    try:
        mqtt_cliente.connect(args.mqtt, 1883, keepalive=5)
        mqtt_cliente.loop_start()
        print(f"MQTT: publicando comandos em {args.robo}/cmd/<tipo> no broker {args.mqtt}")
    except OSError as e:
        print(f"MQTT: não conectou a {args.mqtt} ({e}); comandos só no log")
        mqtt_cliente = None


def tratar_comando(c):
    if c.get("tipo") not in ("estop", "modo", "conducao", "braco"):
        return {"ok": False, "erro": "tipo desconhecido"}
    simulador.comando(c)
    if ponte is not None and ((c["tipo"] == "estop" and c.get("ativo", True))
                              or (c["tipo"] == "modo" and c.get("modo") != "MANUAL")):
        ponte.parar()
    publicado = False
    if mqtt_cliente is not None and mqtt_cliente.is_connected():
        qos = 1 if c["tipo"] in ("estop", "modo") else 0  # comandos de estado não podem se perder
        mqtt_cliente.publish(f"{args.robo}/cmd/{c['tipo']}", json.dumps(c), qos=qos)
        publicado = True
    if c["tipo"] != "conducao" or c.get("v") or c.get("w"):
        print(f"comando: {json.dumps(c, ensure_ascii=False)}{'  -> MQTT' if publicado else ''}")
    return {"ok": True, "mqtt": publicado}


# ------------------------------------------------------------------------------------------ fotos
XADREZ = tuple(int(v) for v in args.xadrez.lower().split("x"))
FOTO_REMOTA = dict(item.split("=", 1) for item in args.foto_remota)  # id do vídeo -> URL da foto


def contar_fotos():
    return {c: sum(1 for f in (PASTA_FOTOS / c).glob("*") if f.suffix in (".png", ".jpg")) for c in CATEGORIAS_FOTO}


def buscar_foto_remota(url):
    """Pede a foto em resolução máxima à câmera de origem (ex.: camera_pi.py no Raspberry)."""
    from urllib.request import urlopen
    with urlopen(url, timeout=30) as r:
        dados = r.read()
        extensao = ".png" if "png" in r.headers.get("Content-Type", "") else ".jpg"
    frame = cv.imdecode(np.frombuffer(dados, np.uint8), cv.IMREAD_COLOR)
    if frame is None:
        raise ValueError("a câmera devolveu uma imagem inválida")
    return frame, dados, extensao


def tirar_foto(c):
    """Salva em PNG (sem perda) o quadro atual de uma fonte de vídeo, na pasta fotos/<categoria>/."""
    fonte = fontes.get(str(c.get("video")))
    categoria = c.get("categoria")
    if fonte is None or categoria not in CATEGORIAS_FOTO:
        return {"ok": False, "erro": "vídeo ou categoria inválidos"}
    url = FOTO_REMOTA.get(fonte.id_fonte)
    if url:
        # foto na resolução original da câmera, guardada como a câmera mandou (sem recompressão)
        try:
            frame, dados, extensao = buscar_foto_remota(url)
        except Exception as e:
            return {"ok": False, "erro": f"câmera não entregou a foto ({e})"}
    else:
        # sem câmera remota: usa o quadro do vídeo, em PNG
        with fonte.novo:
            frame = None if fonte.frame is None else fonte.frame.copy()
        if frame is None or not fonte.status.startswith("ao vivo"):
            return {"ok": False, "erro": f"'{fonte.nome}' está sem sinal"}
        ok, png = cv.imencode(".png", frame)
        if not ok:
            return {"ok": False, "erro": "falha ao codificar a imagem"}
        dados, extensao = png.tobytes(), ".png"

    # nome do arquivo: rótulo digitado (só letras, números, - e _) + data/hora
    rotulo = "".join(ch for ch in str(c.get("nome") or categoria) if ch.isalnum() or ch in "-_")[:40] or categoria
    pasta = PASTA_FOTOS / categoria
    pasta.mkdir(parents=True, exist_ok=True)
    agora = time.time()
    arquivo = pasta / f"{rotulo}_{time.strftime('%Y%m%d_%H%M%S', time.localtime(agora))}_{int(agora * 1000) % 1000:03d}{extensao}"
    # cv.imwrite falha em silêncio no Windows quando o caminho tem acento ("Robótica"); grava pelo Python
    arquivo.write_bytes(dados)

    resposta = {"ok": True, "arquivo": str(arquivo.relative_to(PASTA_FOTOS.parent)).replace("\\", "/"),
                "resolucao": f"{frame.shape[1]}x{frame.shape[0]}", "total": contar_fotos()}
    if categoria == "calibracao":
        # confere na hora se o tabuleiro aparece inteiro, para refazer a foto se não aparecer
        # (numa cópia reduzida: na resolução cheia a busca leva segundos e o arquivo salvo não muda)
        cinza = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
        if cinza.shape[1] > 1280:
            cinza = cv.resize(cinza, None, fx=1280 / cinza.shape[1], fy=1280 / cinza.shape[1], interpolation=cv.INTER_AREA)
        achou, _ = cv.findChessboardCorners(cinza, XADREZ, cv.CALIB_CB_ADAPTIVE_THRESH | cv.CALIB_CB_NORMALIZE_IMAGE
                                            | cv.CALIB_CB_FAST_CHECK)
        resposta["xadrez"] = bool(achou)
        resposta["xadrez_padrao"] = f"{XADREZ[0]}x{XADREZ[1]}"
    print(f"foto: {resposta['arquivo']}" + ("" if "xadrez" not in resposta else
                                           f"  (xadrez {'encontrado' if resposta['xadrez'] else 'NÃO encontrado'})"))
    return resposta


# ------------------------------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def enviar_json(self, obj, status=200):
        corpo = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        caminho = self.path.split("?")[0]
        if caminho == "/api/videos":
            return self.enviar_json([f.info() for f in fontes.values()])
        if caminho == "/api/fotos":
            return self.enviar_json(contar_fotos())
        if caminho == "/api/telemetria":
            return self.stream_telemetria()
        if caminho == "/api/serial":
            if ponte is None:
                return self.send_error(404)
            from urllib.parse import parse_qs, urlparse
            desde = parse_qs(urlparse(self.path).query).get("desde", ["0"])[0]
            return self.enviar_json(ponte.info(int(desde) if desde.isdigit() else 0))
        if caminho.startswith("/video/") and caminho.endswith(".mjpg"):
            fonte = fontes.get(caminho[len("/video/"):-len(".mjpg")])
            return self.stream_video(fonte) if fonte else self.send_error(404)
        arquivo = (PASTA_WEB / ("index.html" if caminho == "/" else caminho.lstrip("/"))).resolve()
        if PASTA_WEB.resolve() not in arquivo.parents or not arquivo.is_file():
            return self.send_error(404)
        corpo = arquivo.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(arquivo.name)[0] or "application/octet-stream")
                         + ("; charset=utf-8" if arquivo.suffix in (".html", ".js", ".css") else ""))
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def do_POST(self):
        if self.path not in ("/api/comando", "/api/foto", "/api/serial"):
            return self.send_error(404)
        try:
            c = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except (ValueError, TypeError):
            return self.enviar_json({"ok": False, "erro": "JSON inválido"}, 400)
        if self.path == "/api/serial":
            return self.enviar_json(comando_serial(c))
        self.enviar_json(tratar_comando(c) if self.path == "/api/comando" else tirar_foto(c))

    def stream_video(self, fonte):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=quadro")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        visto = -1
        try:
            while True:
                with fonte.novo:
                    fonte.novo.wait_for(lambda: fonte.quadro_n != visto, timeout=2)
                    jpeg, visto = fonte.jpeg, fonte.quadro_n
                if jpeg is None:
                    continue
                self.wfile.write(b"--quadro\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def stream_telemetria(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                with simulador.trava:
                    d = dict(simulador.dados)
                d["videos"] = [f.info() for f in fontes.values()]
                d["mqtt"] = bool(mqtt_cliente and mqtt_cliente.is_connected())
                d["serial"] = ponte is not None
                self.wfile.write(f"data: {json.dumps(d, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


if __name__ == "__main__":
    servidor = ThreadingHTTPServer(("127.0.0.1", args.porta), Handler)
    servidor.daemon_threads = True
    print(f"Interface em http://localhost:{args.porta}  |  vídeos: "
          + ", ".join(f"{f.nome} <- {f.fonte}" for f in fontes.values())
          + (f"  |  TESTE serial: {args.serial}" if ponte else ""))
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
