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
#   threads;1: o decodificador H.264 com várias threads segura um quadro por thread antes de entregar
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS",
                      "fflags;nobuffer|flags;low_delay|probesize;32768|analyzeduration;0|threads;1")

import argparse
import asyncio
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
ap.add_argument("--yolo", metavar="PESOS", help="reconhecer os artefatos com este modelo (ex.: weights_yolo_s.pt)")
ap.add_argument("--yolo-video", default="0", help="id do vídeo em que o YOLO roda")
ap.add_argument("--yolo-conf", type=float, default=0.5, help="confiança mínima das detecções")
ap.add_argument("--yolo-imgsz", type=int, default=640, help="tamanho de entrada do YOLO (o modelo foi treinado em 640)")
ap.add_argument("--competicao", metavar="HOST",
                help="enviar as detecções ao broker da competição (ex.: 192.168.1.154), no tópico rover/<id>/detection")
ap.add_argument("--equipe", default="rover01", help="ID da equipe no servidor da competição")
ap.add_argument("--publicar-video", metavar="ID",
                help="publicar no servidor da competição (WHIP, rover/<equipe>) o vídeo deste id COM as caixas "
                     "do YOLO; recodifica no padrão do contrato. Não rode o relay_whip.py junto (mesmo caminho)")
ap.add_argument("--envio-auto", action="store_true",
                help="mandar ao juiz sozinho quando a detecção se firmar; sem isso, só pelo botão Enviar "
                     "(em 18/11 o modelo viu 'anel_haste_base' 0,84 numa parede e isso foi ao juiz)")
ap.add_argument("--envio-conf", type=float, default=0.6, help="confiança mínima para mandar uma detecção ao juiz")
ap.add_argument("--envio-quadros", type=int, default=5,
                help="inferências seguidas com a mesma classe antes de mandar (evita mandar um falso positivo isolado)")
ap.add_argument("--calibracao", default=str(Path(__file__).parent.parent / "visao" / "calibracao_camera.json"),
                help="calibração da câmera (para o ângulo de cada artefato em relação ao robô)")
ap.add_argument("--pi-ws", metavar="URL", nargs="?", const="config",
                help="mandar os comandos do controle de Xbox ao Raspberry por WebSocket (pi/comandos_pi.py); "
                     "sem URL usa a de config/controle.json")
ap.add_argument("--serial", metavar="PORTA",
                help="TESTE: Arduino direto pela USB deste PC (ex.: /dev/ttyUSB0); troca o pad por sliders por roda")
ap.add_argument("--baud", type=int, default=115200, help="velocidade da serial do --serial")
ap.add_argument("--autonomia", choices=("sim", "real"),
                help="liga a máquina de estados (autonomia/fsm.py): 'sim' = arena simulada no mapa; 'real' = "
                     "AprilTags no vídeo --yolo-video, YOLO e comandos ao Pi (--pi-ws). Desligada por padrão")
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
                "fps": round(self.fps, 1), "resolucao": self.resolucao, "girar": self.girar}

    girar = False  # girar 180° no PC (câmera montada de cabeça para baixo); vale para YOLO e fotos do vídeo

    def publicar(self, frame):
        if self.girar:
            frame = cv.rotate(frame, cv.ROTATE_180)
        # as caixas do YOLO vão só na imagem do navegador; o quadro original (fotos, detector) fica limpo
        detector = getattr(self, "detector", None)
        visivel = detector.desenhar(frame) if detector is not None else frame
        tags = getattr(self, "tags", None)
        if tags is not None:
            visivel = tags.desenhar(visivel)
        ok, buf = cv.imencode(".jpg", visivel, [cv.IMWRITE_JPEG_QUALITY, args.qualidade])
        if not ok:
            return
        with self.novo:
            self.jpeg = buf.tobytes()
            self.frame = frame
            self.visivel = visivel  # com as caixas do YOLO (o que vai ao servidor com --publicar-video)
            self.quadro_n += 1
            self.novo.notify_all()

    def contar_quadro(self, frame):
        self.resolucao = f"{frame.shape[1]}x{frame.shape[0]}"
        self.publicar(frame)
        self._n += 1
        agora = time.monotonic()
        if agora - self._t_ant >= 1:
            self.fps, self._t_ant, self._n = self._n / (agora - self._t_ant), agora, 0

    def run(self):
        if self.fonte.startswith("teste"):
            self.rodar_teste()
            return
        if self.fonte.startswith("whep://"):
            self.rodar_whep()
            return
        if "://" in self.fonte:
            self.rodar_rede()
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

    def rodar_whep(self):
        """Vídeo WebRTC por WHEP (ex.: câmera da arena no servidor da competição, contrato §4.4).

        Fonte no formato whep://IP:8889/arena/whep (vira http://...). Reconecta sozinho.
        """
        import asyncio

        import aiohttp
        from aiortc import RTCPeerConnection, RTCSessionDescription

        url = "http://" + self.fonte[len("whep://"):]

        async def sessao():
            pc = RTCPeerConnection()
            pc.addTransceiver("video", direction="recvonly")
            recebendo = asyncio.Event()
            fim = asyncio.Event()

            @pc.on("track")
            def ao_receber(trilha):
                async def ler():
                    try:
                        while True:
                            q = await trilha.recv()
                            self.status = "ao vivo"
                            recebendo.set()
                            self.contar_quadro(q.to_ndarray(format="bgr24"))
                    except Exception:
                        fim.set()
                asyncio.ensure_future(ler())

            @pc.on("connectionstatechange")
            def ao_mudar():
                if pc.connectionState in ("failed", "closed", "disconnected"):
                    fim.set()

            local = None
            try:
                await pc.setLocalDescription(await pc.createOffer())
                async with aiohttp.ClientSession() as s:
                    async with s.post(url, data=pc.localDescription.sdp,
                                      headers={"Content-Type": "application/sdp"}) as r:
                        if r.status != 201:
                            raise RuntimeError(f"WHEP {r.status}")
                        resposta, local = await r.text(), r.headers.get("Location")
                await pc.setRemoteDescription(RTCSessionDescription(resposta, "answer"))
                self._t_ant, self._n = time.monotonic(), 0
                await asyncio.wait_for(recebendo.wait(), timeout=10)
                await fim.wait()
            finally:
                await pc.close()
                if local:  # libera a sessão no servidor
                    try:
                        base = url.split("/", 3)
                        async with aiohttp.ClientSession() as s:
                            await s.delete(f"{base[0]}//{base[2]}{local}" if local.startswith("/") else local)
                    except Exception:
                        pass

        while True:
            try:
                asyncio.run(sessao())
            except Exception:
                pass
            self.status = "sem sinal"
            self.fps = 0
            time.sleep(2)

    def rodar_rede(self):
        """Vídeo de rede (UDP/RTSP/HTTP) pelo PyAV, com o decodificador em uma thread só.

        O OpenCV decodifica H.264 com várias threads e cada uma segura um quadro: no vídeo do robô
        isso dava ~490 ms de atraso, contra ~90 ms aqui (medido com latencia/medir_atraso_video.py).
        """
        import av

        opcoes = {"fflags": "nobuffer", "flags": "low_delay", "probesize": "32768", "analyzeduration": "0"}
        url = self.fonte
        if url.startswith("udp://") and "?" not in url:
            url += "?overrun_nonfatal=1&fifo_size=5000000"
        while True:
            try:
                with av.open(url, options=opcoes, timeout=5) as conteiner:
                    fluxo = conteiner.streams.video[0]
                    fluxo.thread_type = "SLICE"
                    fluxo.thread_count = 1
                    fluxo.codec_context.flags |= av.codec.context.Flags.low_delay
                    self._t_ant, self._n = time.monotonic(), 0
                    for pacote in conteiner.demux(fluxo):
                        try:
                            quadros = pacote.decode()
                        except av.error.InvalidDataError:
                            continue  # pedaços antes do primeiro keyframe ou perdidos no Wi-Fi
                        for q in quadros:
                            self.status = "ao vivo"
                            self.contar_quadro(q.to_ndarray(format="bgr24"))
            except (av.error.FFmpegError, OSError):
                pass  # sem dados por 5 s ou erro de rede: tenta de novo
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


# ----------------------------------------------------------------------- reconhecimento (YOLO)
AUTONOMIA_CFG = json.loads((Path(__file__).resolve().parent.parent / "config" / "autonomia.json").read_text(encoding="utf-8"))
CAMERA_ROTACAO = AUTONOMIA_CFG.get("camera", {}).get("rotacao_deg", 0)  # a do camera_pi.py --rotacao, no Pi


def rotacao_efetiva(fonte):
    """Rotação da imagem deste vídeo em relação à da calibração: a do Pi + o ⟳ (girar no PC)."""
    return (CAMERA_ROTACAO + (180 if getattr(fonte, "girar", False) else 0)) % 360


PONTOS = {"anel_com_base": 3, "corpo_estreitado": 4, "anel_haste_base": 5,
          "pino_haste_base": 6, "placa_oval_furada": 8, "icosaedro_d20": 4}  # tabela das regras (icosaedro: 4 cada)
CORES = {"anel_com_base": (255, 170, 60), "corpo_estreitado": (60, 200, 255), "anel_haste_base": (255, 90, 200),
         "pino_haste_base": (80, 220, 120), "placa_oval_furada": (60, 120, 255), "icosaedro_d20": (230, 230, 60)}


class Detector(threading.Thread):
    """Roda o YOLO no quadro mais novo de uma fonte, sem segurar o vídeo (que segue a 30 fps).

    As caixas mais recentes são desenhadas em todos os quadros enviados ao navegador; o resultado
    (classe, confiança, posição e ângulo em relação ao eixo da câmera) vai para a telemetria da
    interface e, com --mqtt, para o tópico <robo>/visao, que o Raspberry usa na aproximação.
    """

    def __init__(self, fonte, pesos):
        super().__init__(daemon=True)
        from ultralytics import YOLO

        self.fonte = fonte
        self.modelo_nome = Path(pesos).name
        self.modelo_caminho = str(pesos)
        self.modelo = YOLO(pesos)
        self.modelo.predict(np.zeros((480, 640, 3), np.uint8), imgsz=args.yolo_imgsz, verbose=False)  # aquecimento
        # pesos que dá para escolher na interface sem reiniciar: pesos/*.pt e os .pt da raiz do projeto
        raiz = Path(__file__).resolve().parent.parent
        self.modelos = sorted(str(p.relative_to(raiz)).replace("\\", "/")
                              for p in [*raiz.glob("pesos/*.pt"), *raiz.glob("*.pt")])
        self.raiz = raiz
        self.mostrar = True
        self.conf = args.yolo_conf
        self.trava = threading.Lock()
        self.resultado = {"dets": [], "t": 0.0, "ms": 0.0, "fps": 0.0, "seq": 0}
        self.calib = None
        try:
            c = json.loads(Path(args.calibracao).read_text(encoding="utf-8"))["video"]
            self.calib = {"res": c["resolucao"], "fx": c["mtx"][0][0], "cx": c["mtx"][0][2]}
        except (OSError, KeyError, ValueError):
            print("YOLO: sem calibração; ângulo dos artefatos não será calculado")

    def trocar_modelo(self, relativo):
        """Carrega outro peso (um de self.modelos) e passa a usá-lo no próximo quadro."""
        from ultralytics import YOLO

        if relativo not in self.modelos:
            return False
        modelo = YOLO(str(self.raiz / relativo))
        modelo.predict(np.zeros((480, 640, 3), np.uint8), imgsz=args.yolo_imgsz, verbose=False)  # aquecimento
        with self.trava:
            self.modelo, self.modelo_nome, self.modelo_caminho = modelo, Path(relativo).name, relativo
            self.resultado = {"dets": [], "t": 0.0, "ms": 0.0, "fps": 0.0, "seq": self.resultado["seq"]}
        print(f"YOLO: modelo trocado para {relativo} (classes: {', '.join(modelo.names.values())})", flush=True)
        return True

    def angulo(self, u, largura):
        # ângulo horizontal do artefato em relação ao eixo da câmera (positivo = à direita)
        if self.calib is None:
            return None
        escala = largura / self.calib["res"][0]
        cx = self.calib["cx"]
        if rotacao_efetiva(self.fonte) == 180:  # imagem girada: o centro óptico da calibração espelha
            cx = self.calib["res"][0] - 1 - cx
        return round(math.degrees(math.atan((u - cx * escala) / (self.calib["fx"] * escala))), 1)

    def run(self):
        visto, t_ant, n = -1, time.monotonic(), 0
        while True:
            with self.fonte.novo:
                self.fonte.novo.wait_for(lambda: self.fonte.quadro_n != visto, timeout=2)
                frame, visto = self.fonte.frame, self.fonte.quadro_n
            if frame is None or not self.fonte.status.startswith("ao vivo"):
                time.sleep(0.2)
                continue
            t0 = time.perf_counter()
            modelo = self.modelo  # pode ser trocado pela interface no meio do ciclo
            r = modelo.predict(frame, imgsz=args.yolo_imgsz, conf=self.conf, verbose=False)[0]
            ms = (time.perf_counter() - t0) * 1000
            h, w = frame.shape[:2]
            dets = []
            for c, p, (x1, y1, x2, y2) in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist(), r.boxes.xyxy.tolist()):
                classe = modelo.names[int(c)]
                dets.append({"classe": classe, "conf": round(p, 2), "pontos": PONTOS.get(classe),
                             "caixa": [int(x1), int(y1), int(x2), int(y2)],
                             "cx": round((x1 + x2) / 2 / w, 3), "cy": round((y1 + y2) / 2 / h, 3),
                             "larg": round((x2 - x1) / w, 3), "base": round(y2 / h, 3),
                             "ang_deg": self.angulo((x1 + x2) / 2, w)})
            dets.sort(key=lambda d: -d["conf"])
            n += 1
            agora = time.monotonic()
            with self.trava:
                fps = self.resultado["fps"]
                if agora - t_ant >= 1:
                    fps, t_ant, n = n / (agora - t_ant), agora, 0
                self.resultado = {"dets": dets, "t": time.time(), "ms": round(ms), "fps": round(fps, 1),
                                  "seq": self.resultado["seq"] + 1}
            if envio_juiz is not None:
                envio_juiz.considerar(dets)
            if mqtt_cliente is not None and mqtt_cliente.is_connected():
                mqtt_cliente.publish(f"{args.robo}/visao", json.dumps(
                    {"seq": self.resultado["seq"], "t": self.resultado["t"], "modelo": self.modelo_nome,
                     "dets": [{k: v for k, v in d.items() if k != "caixa"} for d in dets]}), qos=0)

    def desenhar(self, frame):
        with self.trava:
            dets, t = self.resultado["dets"], self.resultado["t"]
        if not self.mostrar or not dets or time.time() - t > 1.0:  # caixa velha mais engana do que ajuda
            return frame
        img = frame.copy()
        for d in dets:
            x1, y1, x2, y2 = d["caixa"]
            cor = CORES.get(d["classe"], (255, 255, 255))
            cv.rectangle(img, (x1, y1), (x2, y2), cor, 2)
            rotulo = f"{d['classe']} {d['conf']:.2f}"
            (tw, th), _ = cv.getTextSize(rotulo, cv.FONT_HERSHEY_SIMPLEX, 0.5, 1)
            y_txt = max(th + 6, y1)
            cv.rectangle(img, (x1, y_txt - th - 6), (x1 + tw + 6, y_txt), cor, -1)
            cv.putText(img, rotulo, (x1 + 3, y_txt - 4), cv.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv.LINE_AA)
        return img

    def info(self):
        with self.trava:
            r = dict(self.resultado)
        return {"modelo": self.modelo_nome, "modelo_caminho": self.modelo_caminho, "modelos": self.modelos,
                "video": self.fonte.id_fonte, "mostrar": self.mostrar,
                "conf_min": self.conf, "ms": r["ms"], "fps": r["fps"],
                "idade_ms": round((time.time() - r["t"]) * 1000) if r["t"] else None,
                "dets": [{k: v for k, v in d.items() if k != "caixa"} for d in r["dets"]]}


class EnvioJuiz:
    """Manda as detecções ao servidor da competição (contrato §3.1: rover/<id>/detection, QoS 1).

    O contrato proíbe publicar detecções em massa/repetidas ("vale a primeira válida"), então cada tipo
    de artefato só vai uma vez, e só depois de aparecer com confiança >= --envio-conf em --envio-quadros
    inferências seguidas. Para mandar de novo o mesmo tipo (outro artefato igual, nova rodada), o
    operador libera pela interface. Também dá para mandar à mão uma classe que esteja na tela.
    """

    def __init__(self, host, equipe):
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "comunicacao"))
        from competicao_mqtt import ClienteCompeticao, ler_senha

        mapa = json.loads((Path(__file__).resolve().parent.parent / "config" / "artefatos_contrato.json")
                          .read_text(encoding="utf-8"))
        self.mapa = {k: v for k, v in mapa.items() if not k.startswith("_")}
        self.host = host
        # id próprio e sem status: quem diz online/offline é o robô, não este envio da GS
        # com --autonomia este cliente também publica state/mode e ouve o arena/state (manifest e tempo)
        self.cliente = ClienteCompeticao(host, equipe, ler_senha(), client_id=f"{equipe}-gs-visao",
                                         anunciar_status=False, ouvir_arena=args.autonomia is not None)
        self.trava = threading.Lock()
        self.seguidas = {}  # classe -> (inferências seguidas, maior confiança)
        self.enviadas = []  # [{"classe", "artifact", "conf", "hora", "modo"}]

    def _enviar(self, classe, conf, modo):
        artefato = self.mapa.get(classe)
        if not artefato or not self.cliente.conectado.is_set():
            return False
        if not self.cliente.publicar_deteccao(artefato, conf):
            return False  # esse tipo já foi enviado
        self.enviadas.append({"classe": classe, "artifact": artefato, "conf": round(conf, 2),
                              "hora": time.strftime("%H:%M:%S"), "modo": modo})
        print(f"juiz: detection {artefato} conf {conf:.2f} ({modo}, classe {classe})", flush=True)
        return True

    def considerar(self, dets):
        with self.trava:
            melhores = {}
            for d in dets:
                if d["conf"] >= args.envio_conf and self.mapa.get(d["classe"]):
                    melhores[d["classe"]] = max(melhores.get(d["classe"], 0), d["conf"])
            self.seguidas = {c: (self.seguidas.get(c, (0, 0))[0] + 1, max(self.seguidas.get(c, (0, 0))[1], p))
                             for c, p in melhores.items()}  # classe que sumiu zera a contagem
            if args.envio_auto:
                for classe, (n, p) in self.seguidas.items():
                    if n >= args.envio_quadros:
                        self._enviar(classe, p, "automático")

    def enviar_manual(self, classe, conf):
        with self.trava:
            return self._enviar(classe, conf, "manual")

    def enviar_autonomia(self, classe, conf, tag):
        """Detecção decidida pela FSM (ARTEFATO_ENCONTRADO): uma por artefato, com a tag."""
        with self.trava:
            artefato = self.mapa.get(classe)
            if not artefato or not self.cliente.conectado.is_set():
                print(f"juiz: detecção da autonomia NÃO enviada ({classe}, tag {tag}): "
                      f"{'sem nome no contrato' if not artefato else 'desconectado'}", flush=True)
                return False
            if not self.cliente.publicar_deteccao(artefato, conf, tag=tag):
                return False
            self.enviadas.append({"classe": classe, "artifact": artefato, "conf": round(conf, 2),
                                  "hora": time.strftime("%H:%M:%S"), "modo": f"autonomia, tag {tag}"})
            print(f"juiz: detection {artefato} conf {conf:.2f} tag {tag} (autonomia)", flush=True)
            return True

    def liberar(self):
        with self.trava:
            self.cliente.liberar_deteccoes()
            self.enviadas.clear()

    def info(self):
        with self.trava:
            ja = {e["artifact"] for e in self.enviadas}
            return {"host": self.host, "conectado": self.cliente.conectado.is_set(), "mapa": self.mapa,
                    "enviadas": list(self.enviadas), "ja_enviados": sorted(ja),
                    "progresso": {c: n for c, (n, _) in self.seguidas.items()}, "auto": args.envio_auto,
                    "conf_envio": args.envio_conf, "quadros_envio": args.envio_quadros}


envio_juiz = None  # criado só depois que a porta HTTP for reservada (ver __main__)


class TelemetriaJuiz(threading.Thread):
    """Mantém o professor informado do modo e do estado do robô (contrato §3: rover/<id>/mode e /state,
    retidos), sem a FSM (--autonomia). O modo vem dos botões da interface; o estado, do Seguir AprilTag:
      Autônomo sem tag à vista -> BUSCA · indo a uma tag -> NAVEGACAO · parou diante dela -> ARTEFATO_ENCONTRADO
      Manual depois de achar um artefato -> COLETA (até o "Artefato coletado") · resto -> IDLE
    Só publica quando muda (e de novo a cada reconexão, pelo próprio cliente)."""

    daemon = True

    def __init__(self, cliente):
        super().__init__(name="telemetria-juiz")
        self.cliente = cliente
        self.estado = "IDLE"

    def _calcular(self):
        with simulador.trava:
            modo = simulador.modo
        s = seguidor
        if modo == "AUTONOMO":
            if s is None or not s.seguir:
                return "AUTONOMO", "IDLE"
            if s.chegou:
                return "AUTONOMO", "IDLE" if s.retorno else "ARTEFATO_ENCONTRADO"
            return "AUTONOMO", "NAVEGACAO" if s.alvo is not None else "BUSCA"
        if s is not None and s.retorno:  # "Artefato coletado" já apertado: a coleta acabou
            return "MANUAL", "IDLE"
        if self.estado in ("ARTEFATO_ENCONTRADO", "COLETA"):
            return "MANUAL", "COLETA"
        return "MANUAL", "IDLE"

    def run(self):
        while True:
            try:
                modo, self.estado = self._calcular()
                self.cliente.publicar_modo(modo)
                self.cliente.publicar_estado(self.estado)
            except Exception as e:
                print(f"telemetria: erro ({e!r})", flush=True)
            time.sleep(0.5)


class PublicadorVideo(threading.Thread):
    """Publica no servidor da competição o vídeo de uma fonte com as caixas do YOLO desenhadas.

    Como as caixas mudam a imagem, o vídeo é recodificado (comunicacao/whip.py, padrão §4.1) em vez de
    repassado como faz o relay_whip.py. Cada quadro novo da fonte vira um pacote H.264 na hora.
    """

    def __init__(self, fonte, host, equipe):
        super().__init__(daemon=True)
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "comunicacao"))
        from competicao_mqtt import ler_senha
        from whip import CodificadorContrato, TrilhaPacotes, publicar_whip

        self.fonte, self.equipe, self.senha = fonte, equipe, ler_senha()
        self.url = f"http://{host}:8889/rover/{equipe}/whip"
        self.CodificadorContrato, self.TrilhaPacotes, self.publicar_whip = CodificadorContrato, TrilhaPacotes, publicar_whip
        self.trilha = None
        self.estado = "conectando"

    def _criar_trilha(self):
        self.trilha = self.TrilhaPacotes()
        self.codificador = self.CodificadorContrato()  # recomeça com keyframe a cada sessão
        self.t0 = time.monotonic()
        return self.trilha

    def _avisar(self, msg):
        self.estado = msg
        print(msg, flush=True)

    def _codificar(self):
        visto = -1
        while True:
            with self.fonte.novo:
                self.fonte.novo.wait_for(lambda: self.fonte.quadro_n != visto, timeout=2)
                img, visto = getattr(self.fonte, "visivel", None), self.fonte.quadro_n
            trilha = self.trilha
            if img is None or trilha is None or trilha.readyState != "live":
                continue
            try:
                for p in self.codificador.codificar(img, int((time.monotonic() - self.t0) * 90000)):
                    trilha.colocar(p)
            except Exception as e:
                print(f"WHIP: erro ao codificar ({e})", flush=True)

    def run(self):
        import asyncio

        threading.Thread(target=self._codificar, daemon=True).start()
        asyncio.run(self.publicar_whip(self._criar_trilha, self.url, self.equipe, self.senha, self._avisar))


publicador_video = None


# ------------------------------------------------------------------- controle de Xbox -> Raspberry
CONTROLE_CFG = json.loads((Path(__file__).resolve().parent.parent / "config" / "controle.json").read_text(encoding="utf-8"))


class LigacaoPi(threading.Thread):
    """Leva ao Raspberry (pi/comandos_pi.py, WebSocket) o estado do controle que o navegador manda.

    O navegador lê o controle e faz POST /api/controle; aqui o estado mais novo vai ao Pi 20x por
    segundo. Se o navegador parar de mandar (aba fechada, controle desconectado) ou a parada de
    emergência estiver ativa, vai um pedido de parada; o Pi também para sozinho após 0,5 s sem nada.
    Ao conectar, pergunta ao Pi (e ele ao Arduino) os ângulos atuais das juntas do braço.
    """

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url = url
        self.trava = threading.Lock()
        self.comando = None  # último estado vindo do navegador
        self.t_comando = 0.0
        self.conectado = False
        self.status_pi = None
        self.posicao = None  # {"ponta": [...], "erro": ...} da última pergunta
        self.enviados = 0
        self.parado_por = None

    def receber(self, c):
        with self.trava:
            self.comando, self.t_comando = c, time.monotonic()

    def info(self):
        with self.trava:
            return {"url": self.url, "conectado": self.conectado, "status_pi": self.status_pi,
                    "posicao": self.posicao, "enviados": self.enviados, "parado_por": self.parado_por}

    def _mensagem(self):
        with self.trava:
            c, idade = self.comando, time.monotonic() - self.t_comando
        if simulador.estop:
            return {"stop": True}, "parada de emergência"
        if c is None or idade > 0.3:
            return None, "sem comando do navegador"
        if c.get("stop"):
            return {"stop": True}, "parada pedida no controle"
        m = {k: c.get(k) for k in ("vel", "juntas", "garra", "pa", "ferramenta")} | {"stop": False}
        if m["vel"]:  # teto de velocidade das rodas (config velocidade_max), para controle e autonomia
            vmax = CONTROLE_CFG.get("velocidade_max", {}).get("autonomo" if c.get("auto") else "manual", {})
            tetos = (vmax.get("linear", 1.0), vmax.get("angular", 1.0))
            if c.get("auto"):  # autônomo: o comando já vem na escala certa; só não passa do teto
                m["vel"] = [round(max(-t, min(t, float(v))), 3) for v, t in zip(m["vel"], tetos)]
            else:  # manual: o gatilho no fundo vira o teto
                m["vel"] = [round(max(-1.0, min(1.0, float(v))) * t, 3) for v, t in zip(m["vel"], tetos)]
        return m, None

    async def _sessao(self):
        from websockets.asyncio.client import connect

        async with connect(self.url, open_timeout=5, ping_interval=2, ping_timeout=15) as ws:  # Wi-Fi do Pi fraco: não derruba por atraso
            self.conectado = True
            print(f"controle: conectado ao Pi em {self.url}", flush=True)
            await ws.send(json.dumps({"tipo": "posicao?"}))

            async def ouvir():
                async for bruto in ws:
                    m = json.loads(bruto)
                    if m.get("tipo") == "status":
                        self.status_pi = m
                    elif m.get("tipo") == "posicao":
                        self.posicao = m

            tarefa = asyncio.create_task(ouvir())
            seq, parada_enviada = 0, False
            try:
                while not tarefa.done():
                    msg, motivo = self._mensagem()
                    self.parado_por = motivo
                    if msg is not None and (not msg["stop"] or not parada_enviada):
                        seq += 1
                        await ws.send(json.dumps(msg | {"seq": seq, "t": time.time()}))
                        self.enviados += 1
                        parada_enviada = msg["stop"]
                    elif msg is None and not parada_enviada:
                        await ws.send(json.dumps({"stop": True, "seq": seq}))  # uma vez; o Pi para sozinho depois
                        parada_enviada = True
                    await asyncio.sleep(1 / CONTROLE_CFG["frequencia_hz"])
            finally:
                tarefa.cancel()

    def run(self):
        while True:
            try:
                asyncio.run(self._sessao())
            except Exception as e:
                if self.conectado:
                    print(f"controle: conexão com o Pi caiu ({e})", flush=True)
            self.conectado = False
            time.sleep(1)


ligacao_pi = None
autonomia = None  # criada só com --autonomia (ver mais abaixo)
if args.pi_ws:
    ligacao_pi = LigacaoPi(CONTROLE_CFG["pi_ws"] if args.pi_ws == "config" else args.pi_ws)  # inicia no __main__

fontes = {}
for i, item in enumerate(args.video or ["Câmera frontal (teste)=teste", "Câmera satélite (teste)=teste2"]):
    nome, _, fonte = item.partition("=")
    if not fonte:
        nome, fonte = f"Vídeo {i + 1}", nome
    fontes[str(i)] = FonteVideo(str(i), nome.strip(), fonte.strip())
detector = None
seguidor = None  # SeguidorTags (AprilTags + botão Seguir); criado mais abaixo, sem --autonomia
if args.yolo:
    if args.yolo_video not in fontes:
        raise SystemExit(f"--yolo-video {args.yolo_video}: não existe (vídeos: {', '.join(fontes)})")
    print(f"YOLO: carregando {args.yolo} ...", flush=True)
    detector = Detector(fontes[args.yolo_video], args.yolo)
    fontes[args.yolo_video].detector = detector
for f in fontes.values():
    f.start()
if detector is not None:
    detector.start()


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
                elif self.modo == "AUTONOMO" and seguidor is not None and seguidor.ativo:
                    self.estado, (v, w) = "SEGUIR_TAG", seguidor.cmd  # o mapa anda com o que vai ao Pi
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

                pose = None
                if autonomia is not None:
                    # com --autonomia o estado é o da FSM (não os SEARCH/ALIGN/APPROACH inventados acima);
                    # na simulação a pose é a do mundo simulado, no robô real a pose segue o comando
                    est, (v, w), pose = autonomia.para_simulador()
                    if not self.estop:
                        self.estado = est
                if pose is not None:
                    self.x, self.y, self.yaw = pose
                else:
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


# ------------------------------------------------------------------------- autonomia (--autonomia)
class Autonomia(threading.Thread):
    """Roda a máquina de estados (autonomia/fsm.py) a 20 Hz.

    Percepção: no modo 'sim', a arena simulada (autonomia/simulacao.py); no 'real', as AprilTags
    (visao/apriltags.py) nos quadros do vídeo --yolo-video e as detecções do YOLO desse vídeo.
    Arena: a simulada, ou o arena/state da competição (com --competicao); no real sem ele, considera
    a rodada em andamento. Eventos: Menu/botões de modo, B/emergência e o Y (POST /api/controle).
    Saída: velocidade e braço ao Pi (só no modo real), state/mode/detection ao juiz, telemetria.
    """

    def __init__(self, modo):
        super().__init__(daemon=True)
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from autonomia import fsm

        self.f = fsm
        self.modo = modo
        self.cfg = fsm.carregar_config()
        self.maquina = fsm.MaquinaEstados(self.cfg)
        self.trava = threading.Lock()
        self.pedido, self.y = None, False
        self.saida = None
        self.percepcao = fsm.Percepcao()
        self.aviso, self.aviso_seq, self.braco_seq = None, 0, 0
        self.juntas_auto = None  # juntas mandadas ao Pi pela FSM (Recolher) enquanto ela comanda
        self.arena_fonte = "simulação"
        self.mundo = self.tags = self.fonte = None
        if modo == "sim":
            from autonomia.simulacao import MundoSimulado

            self.mundo = MundoSimulado(self.cfg, semente=int(time.time()))
        else:
            from visao.apriltags import DetectorTags

            ct = self.cfg["tags"]
            self.tags = DetectorTags(tamanho_m=ct["tamanho_m"], familia=ct["familia"], calibracao=args.calibracao,
                                     margem_min=ct["margem_decisao_min"])  # rotação: a cada quadro
            if args.yolo_video not in fontes:
                raise SystemExit(f"--autonomia real: vídeo {args.yolo_video} não existe")
            self.fonte = fontes[args.yolo_video]
            self.visto = -1
            self.tags_ultimas = []

    # chamados pelo HTTP
    def pedir_modo(self, m):
        with self.trava:
            self.pedido = m

    def apertar_y(self):
        with self.trava:
            self.y = True

    def aceita_joystick(self):
        """O joystick só move o robô quando a FSM não está comandando (COLETA, pausa, IDLE manual)."""
        s = self.saida
        return s is None or s.vel is None

    def para_simulador(self):
        s = self.saida
        if s is None:
            return "IDLE", (0.0, 0.0), None
        if self.mundo is not None:
            return s.estado, (self.mundo.v, self.mundo.w), (self.mundo.x, self.mundo.y, self.mundo.yaw)
        return s.estado, (s.vel or (0.0, 0.0)), None

    # percepção e arena
    def _perceber(self, t):
        if self.mundo is not None:
            return self.mundo.perceber()
        with self.fonte.novo:
            frame, n = self.fonte.frame, self.fonte.quadro_n
        if frame is not None and n != self.visto and self.fonte.status.startswith("ao vivo"):
            self.visto = n
            self.tags_ultimas = self.tags.detectar(frame, rotacao_deg=rotacao_efetiva(self.fonte))
        artefatos = []
        if detector is not None:
            with detector.trava:
                r = dict(detector.resultado)
            if r["t"] and time.time() - r["t"] < 0.5:
                artefatos = [self.f.ArtefatoVisto(d["classe"], d["conf"], math.radians(d["ang_deg"] or 0.0), d["larg"])
                             for d in r["dets"]]
        return self.f.Percepcao(t=t, tags=list(self.tags_ultimas), artefatos=artefatos)

    def _arena(self):
        if self.mundo is not None:
            return self.mundo.arena()
        cli = envio_juiz.cliente if envio_juiz is not None else None
        if cli is not None and cli.arena_state is not None:
            self.arena_fonte = f"arena/state há {time.time() - cli.arena_t:.0f} s"
            return self.f.Arena.de_mensagem(cli.arena_state)
        self.arena_fonte = "sem arena/state: rodada considerada em andamento"
        return self.f.Arena(rodando=True)

    # efeitos da saída
    def _agir(self, s):
        with simulador.trava:
            simulador.modo = s.modo_interface
        if s.aviso:
            self.aviso, self.aviso_seq = s.aviso, self.aviso_seq + 1
            print(f"autonomia: AVISO {s.aviso}", flush=True)
        if s.braco == "recolher":
            r = CONTROLE_CFG["recolher"]
            self.juntas_auto = [r["base_deg"], r["ombro_deg"], r["cotovelo_deg"]]
            self.braco_seq += 1
        if s.vel is None:
            self.juntas_auto = None  # o operador volta a mandar no braço
        elif ligacao_pi is not None and self.modo == "real":
            c = self.cfg["comando"]
            lin = max(-1.0, min(1.0, s.vel[0] / c["v_max_m_s"]))
            ang = max(-1.0, min(1.0, s.vel[1] / c["w_max_rad_s"]))
            ligacao_pi.receber({"auto": True, "vel": [round(lin, 3), round(ang, 3)], "juntas": self.juntas_auto,
                                "garra": None, "ferramenta": None, "stop": False})
        if envio_juiz is not None:
            envio_juiz.cliente.publicar_estado(s.estado)
            envio_juiz.cliente.publicar_modo(s.modo)
            if s.deteccao:
                envio_juiz.enviar_autonomia(s.deteccao["classe"], s.deteccao["conf"], s.deteccao["tag"])
        elif s.deteccao:
            print(f"autonomia: detecção {s.deteccao} (sem --competicao, não vai ao juiz)", flush=True)

    def run(self):
        dt_alvo = 1 / self.cfg["frequencia_hz"]
        t0 = t_ant = time.monotonic()
        estado_ant = None
        while True:
            agora = time.monotonic()
            dt, t_ant = min(0.2, agora - t_ant), agora
            with self.trava:
                pedido, y = self.pedido, self.y
                self.pedido, self.y = None, False
            with simulador.trava:
                stop = simulador.estop
                manual = (simulador.v_cmd, simulador.w_cmd) if agora - simulador.t_cmd < 0.5 else (0.0, 0.0)
            try:
                p = self._perceber(agora - t0)
                s = self.maquina.passo(p, self._arena(), self.f.Eventos(modo_pedido=pedido, stop=stop, y=y), dt)
                if self.mundo is not None:
                    self.mundo.aplicar(s)
                    self.mundo.passo(s.vel if s.vel is not None else manual, dt)
                self.percepcao, self.saida = p, s
                self._agir(s)
                if (s.estado, s.sub) != estado_ant:
                    estado_ant = (s.estado, s.sub)
                    print(f"autonomia: {s.estado}/{s.sub} [{s.modo}] {s.motivo}", flush=True)
            except Exception as e:  # um erro num ciclo não pode matar a thread (o Pi para sozinho)
                print(f"autonomia: erro no ciclo ({e!r})", flush=True)
            time.sleep(max(0.0, dt_alvo - (time.monotonic() - agora)))

    def info(self):
        s, p, m = self.saida, self.percepcao, self.maquina
        if s is None:
            return {"modo": self.modo}
        return {
            "modo": self.modo, "estado": s.estado, "sub": s.sub, "modo_contrato": s.modo, "pedido": m.pedido,
            "alvo": s.alvo, "carregando": s.carregando, "motivo": s.motivo,
            "aviso": self.aviso, "aviso_seq": self.aviso_seq, "braco_seq": self.braco_seq,
            "recolher": CONTROLE_CFG["recolher"], "arena_fonte": self.arena_fonte,
            "id_descarga": self.cfg["tags"]["id_descarga"],
            "tags": [{"id": t.id, "dist_m": round(t.dist_m, 3), "ang_deg": round(math.degrees(t.angulo_rad), 1)}
                     for t in p.tags],
            "inventario": [{"id": k, "dist_m": round(v["dist_m"], 2), "idade_s": round(m.t - v["t"], 1)}
                           for k, v in sorted(s.inventario.items())],
            "concluidos": sorted(m.concluidos), "falhas": m.falhas,
            "historico": [{"t": h[0], "estado": h[1], "sub": h[2], "motivo": h[3]} for h in m.historico[-6:]],
            "mundo": self.mundo.estado() if self.mundo is not None else None,
            "pose_estimada": {"x_m": round(m.pose[0], 3), "y_m": round(m.pose[1], 3),
                              "yaw_deg": round(math.degrees(m.pose[2]), 1)},
            "classes_yolo": m.classes_vistas(),
            "ponto_observacao": m.obs_alvo,
        }


if args.autonomia:
    autonomia = Autonomia(args.autonomia)  # inicia no __main__, depois do envio ao juiz
    if autonomia.tags is not None:
        autonomia.fonte.tags = autonomia.tags  # contornos das tags no vídeo do navegador


# ------------------------------------------------------------- AprilTags e botão "Seguir AprilTag"
class SeguidorTags(threading.Thread):
    """Detecta as AprilTags em cada quadro novo do vídeo --yolo-video (contornos no vídeo e lista na
    interface). Com o botão 'Seguir AprilTag' ligado e o modo em Autônomo, manda ao Pi (pela
    LigacaoPi) a velocidade de autonomia/comportamentos.seguir_tag: tag à direita -> vira à direita,
    à esquerda -> vira à esquerda, de frente -> anda reto até dist_parada_m. Sem a tag, para.
    Enquanto segue, o joystick não move o robô (POST /api/controle é ignorado), como na autonomia.
    """

    def __init__(self, fonte):
        super().__init__(daemon=True)
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from autonomia.comportamentos import PID, Busca, aproximar_pid, forca_rodas
        from visao.apriltags import DetectorTags

        self.cfg = AUTONOMIA_CFG
        ct = self.cfg["tags"]
        self.det = DetectorTags(tamanho_m=ct["tamanho_m"], familia=ct["familia"], calibracao=args.calibracao,
                                margem_min=ct["margem_decisao_min"])
        self.aproximar_pid, self.forca_rodas = aproximar_pid, forca_rodas
        cs = self.cfg["seguir_tag"]
        self.pid_ang = PID(**cs["pid_angulo"])
        self.pid_dist = PID(**cs["pid_distancia"])
        self.busca = Busca(cs["busca"])
        self.busca_ret = Busca(cs["retorno"]["busca"])
        self.retorno = False  # botão "Artefato coletado": indo à base de descarga
        self.saida = (0.0, 0.0)  # último comando mandado (para a rampa)
        self.t_saida = None
        self.t_pid = None  # instante da detecção usada no último passo do PID
        self.w_pid = 0.0  # giro do PID mantido entre detecções (o controle roda a 20 Hz)
        self.fonte = fonte
        fonte.tags = self.det  # publicar() desenha os contornos
        self.trava = threading.Lock()
        self.tags, self.t_tags, self.ms, self.fps = [], 0.0, 0.0, 0.0
        self.seguir = False  # botão da interface
        self.cmd = (0.0, 0.0)  # m/s, rad/s (o que vai ao Pi, antes de normalizar)
        self.alvo, self.motivo, self.ativo = None, "desligado", False
        self.cmd_pi = (0.0, 0.0)  # frações de PWM que vão ao Pi (linear, angular)
        self.chegou = False  # parou diante do alvo: fica parado até sair do Autônomo / desligar
        self.lado = 1.0  # lado da procura: +1 esquerda, -1 direita (para onde a tag sumiu)
        self.ultima_dist = None
        self.t_sem_tag = None  # quando o alvo sumiu (início da procura)

    def ligar(self, seguir):
        with self.trava:
            self.seguir = bool(seguir)
        self._zerar()

    def voltar_base(self):
        """Botão 'Artefato coletado': liga o seguidor em modo retorno (o chamador passa para o Autônomo)."""
        with self.trava:
            self.seguir, self.retorno = True, True
        self._zerar()

    def _zerar(self):
        self.chegou, self.alvo, self.ultima_dist, self.t_sem_tag = False, None, None, None
        self.pid_ang.zerar()
        self.pid_dist.zerar()
        self.busca.zerar()
        self.busca_ret.zerar()
        self.t_pid, self.w_pid = None, 0.0

    def _obstaculos(self):
        """Artefatos que o YOLO vê agora: [(cx 0..1, base 0..1)] (base = onde a caixa encosta no chão)."""
        if detector is None:
            return []
        with detector.trava:
            r = detector.resultado
        if not r["t"] or time.time() - r["t"] > 1.0:
            return []
        return [(d["cx"], d.get("base", d["cy"])) for d in r["dets"]]

    def controla(self):
        """True quando o seguidor está mandando nas rodas (o joystick fica de fora)."""
        return self.ativo

    def _detectar(self, visto):
        with self.fonte.novo:
            frame, n = self.fonte.frame, self.fonte.quadro_n
        if frame is None or n == visto or not self.fonte.status.startswith("ao vivo"):
            return visto
        t0 = time.perf_counter()
        tags = self.det.detectar(frame, rotacao_deg=rotacao_efetiva(self.fonte))
        ms = (time.perf_counter() - t0) * 1000
        agora = time.monotonic()
        with self.trava:
            if self.t_tags:
                self.fps = 0.8 * self.fps + 0.2 / max(1e-3, agora - self.t_tags) if self.fps else 1 / max(1e-3, agora - self.t_tags)
            self.tags, self.t_tags, self.ms = tags, agora, ms
        return n

    def _controlar(self):
        cs = self.cfg["seguir_tag"]
        with simulador.trava:
            autonomo, estop = simulador.modo == "AUTONOMO", simulador.estop
        with self.trava:
            seguir, tags, idade = self.seguir, list(self.tags), time.monotonic() - self.t_tags
        if not seguir:
            self.retorno = False
            self._zerar()
            return None, "desligado"
        if estop:
            return None, "parada de emergência"
        if not autonomo:
            if self.retorno and self.chegou:
                self.retorno = False  # descarregou: no próximo Autônomo volta a procurar artefatos
            self._zerar()  # na próxima entrada no Autônomo, procura de novo
            return None, "esperando o modo Autônomo" + (" (volta à base pendente)" if self.retorno else "")
        tetos = CONTROLE_CFG.get("velocidade_max", {}).get("autonomo", {})
        teto_lin, teto_ang = tetos.get("linear", 0.3), tetos.get("angular", 0.3)
        retorno = self.retorno
        if retorno:  # mais devagar: os valores do retorno substituem os de cima
            r = cs["retorno"]
            cs = {**cs, **{k: v for k, v in r.items() if k not in ("busca", "teto_linear", "teto_angular")}}
            teto_lin, teto_ang = min(teto_lin, r["teto_linear"]), min(teto_ang, r["teto_angular"])
        busca = self.busca_ret if retorno else self.busca

        def rodas(lin_n, ang_n):
            return self.forca_rodas(lin_n, ang_n, teto_lin, teto_ang, cs["pwm_min"])

        descarga = self.cfg["tags"]["id_descarga"]
        if self.chegou:
            if retorno:
                return (0.0, 0.0), f"chegou à base de descarga (tag {descarga}): passe para o Manual para descarregar"
            return (0.0, 0.0), f"chegou à tag {self.alvo}: passe para o Manual para coletar"
        if retorno:
            vistas = [t for t in tags if t.id == descarga] if idade <= cs["carencia_s"] else []
        else:
            vistas = [t for t in tags if (t.id == cs["id"] if cs["id"] is not None else t.id != descarga)] \
                if idade <= cs["carencia_s"] else []
        # fica no mesmo alvo enquanto ele aparece; senão, a mais próxima
        t = next((x for x in vistas if x.id == self.alvo), None) or (min(vistas, key=lambda x: x.dist_m) if vistas else None)
        agora = time.monotonic()
        if t is None:
            # sumiu bem perto (a câmera perde a tag embaixo do braço): considera que chegou
            if self.alvo is not None and self.ultima_dist is not None and self.ultima_dist <= cs["dist_parada_m"] + 0.15:
                self.chegou = True
                return (0.0, 0.0), f"chegou à tag {self.alvo} (saiu da vista de perto): passe para o Manual"
            self.pid_ang.zerar()
            self.pid_dist.zerar()
            self.t_pid, self.w_pid = None, 0.0
            lin_n, ang_n, motivo = busca.passo(agora, self.lado, self._obstaculos())
            return rodas(lin_n, ang_n), ("voltando à base · " if retorno else "") + motivo
        busca.zerar()  # se perder a tag de novo, a busca recomeça pela volta girando
        if t.id != self.alvo:
            self.pid_ang.zerar()
            self.pid_dist.zerar()
            self.t_pid = None
        self.alvo, self.ultima_dist = t.id, t.dist_m
        self.lado = 1.0 if t.angulo_rad < 0 else -1.0  # se sumir, procura para o lado onde estava
        with self.trava:
            t_det = self.t_tags
        if t_det != self.t_pid:  # detecção nova: um passo do PID (entre detecções, mantém o giro)
            dt = t_det - self.t_pid if self.t_pid is not None else 0.0
            v, self.w_pid, chegou = self.aproximar_pid(t, self.pid_ang, self.pid_dist, cs, dt)
            self.t_pid, self.v_pid = t_det, v
            if chegou:
                self.chegou = True
                if retorno:
                    return (0.0, 0.0), f"chegou à base de descarga ({t.dist_m * 100:.0f} cm): passe para o Manual para descarregar"
                return (0.0, 0.0), f"chegou à tag {t.id} ({t.dist_m * 100:.0f} cm): passe para o Manual para coletar"
        v, w = getattr(self, "v_pid", 0.0), self.w_pid
        if t_det is not None and time.monotonic() - t_det > cs.get("segurar_giro_s", 1.0):
            w = 0.0  # sem imagem nova: não continua girando "no escuro" (passaria da tag)
        ang = math.degrees(t.angulo_rad)
        motivo = (f"voltando à base (tag {t.id})" if retorno else f"indo à tag {t.id}") + \
            f": {t.dist_m * 100:.0f} cm, {abs(ang):.0f}° à {'direita' if ang > 0 else 'esquerda'}"
        return rodas(v / cs["v_max_m_s"], w / cs["w_max_rad_s"]), motivo

    def run(self):
        visto, periodo = -1, 1 / self.cfg["frequencia_hz"]
        while True:
            t0 = time.monotonic()
            try:
                visto = self._detectar(visto)
                cmd, motivo = self._controlar()
                era_ativo = self.ativo
                self.ativo, self.motivo = cmd is not None, motivo
                agora = time.monotonic()
                if cmd is not None:  # rampa: o comando muda devagar (arranca e freia suave)
                    cs = self.cfg["seguir_tag"]
                    taxa = cs["retorno"]["rampa_por_s"] if self.retorno else cs["rampa_por_s"]
                    dt = min(0.2, agora - self.t_saida) if self.t_saida is not None else 0.0
                    passo = taxa * dt
                    cmd = tuple(a + max(-passo, min(passo, b - a)) for a, b in zip(self.saida, cmd))
                    self.saida, self.t_saida = cmd, agora
                else:
                    self.saida, self.t_saida = (0.0, 0.0), None  # parada/desligado: na hora
                self.cmd = self.cmd_pi = cmd or (0.0, 0.0)  # já em frações de PWM
                if cmd is None:
                    self.alvo = None
                if ligacao_pi is not None and (cmd is not None or era_ativo):
                    lin, ang = self.cmd_pi
                    # ao desligar, um último comando parado (o navegador volta a mandar em seguida)
                    ligacao_pi.receber({"auto": True, "vel": [round(lin, 3), round(ang, 3)], "juntas": None,
                                        "garra": None, "ferramenta": None, "stop": False})
            except Exception as e:  # um erro num quadro não pode matar a thread (o Pi para sozinho)
                print(f"apriltags: erro ({e!r})", flush=True)
            time.sleep(max(0.005, periodo / 2 - (time.monotonic() - t0)))

    def info(self):
        with self.trava:
            tags, idade = list(self.tags), time.monotonic() - self.t_tags
            ms, fps, seguir = self.ms, self.fps, self.seguir
        c = self.cfg["comando"]
        return {
            "tags": [{"id": t.id, "dist_m": round(t.dist_m, 3), "ang_deg": round(math.degrees(t.angulo_rad), 1)}
                     for t in sorted(tags, key=lambda t: t.dist_m)] if idade < 0.5 else [],
            "ms": round(ms, 1), "fps": round(fps, 1) if idade < 1.0 else 0.0,
            "seguir": seguir, "ativo": self.ativo, "alvo": self.alvo, "motivo": self.motivo, "retorno": self.retorno,
            "cmd": [round(self.cmd[0], 3), round(self.cmd[1], 3)],
            "cmd_pi": [round(self.cmd_pi[0], 2), round(self.cmd_pi[1], 2)],
            "familia": self.cfg["tags"]["familia"], "rotacao": rotacao_efetiva(self.fonte),
            "pi": ligacao_pi is not None and ligacao_pi.conectado,
        }


if autonomia is None and args.yolo_video in fontes:
    try:
        seguidor = SeguidorTags(fontes[args.yolo_video])  # inicia no __main__
    except (ImportError, OSError, KeyError) as e:
        print(f"apriltags: desligado ({e!r})", flush=True)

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
    if autonomia is not None and c["tipo"] == "modo":
        autonomia.pedir_modo(c.get("modo"))  # quem decide o modo mostrado é a FSM (ex.: COLETA = MANUAL)
    else:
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


def ajustar_visao(c):
    """Liga/desliga as caixas no vídeo e muda a confiança mínima do YOLO (pela interface)."""
    if detector is None:
        return {"ok": False, "erro": "servidor iniciado sem --yolo"}
    if c.get("liberar") or c.get("enviar"):
        if envio_juiz is None:
            return {"ok": False, "erro": "servidor iniciado sem --competicao"}
        if c.get("liberar"):
            envio_juiz.liberar()
            return {"ok": True}
        enviado = envio_juiz.enviar_manual(str(c["enviar"]), float(c.get("conf", 0)))
        return {"ok": enviado, "erro": None if enviado else "já enviado, sem nome no contrato ou desconectado"}
    if "modelo" in c:
        if not detector.trocar_modelo(str(c["modelo"])):
            return {"ok": False, "erro": f"modelo {c['modelo']} não está em pesos/ nem na raiz"}
    if "mostrar" in c:
        detector.mostrar = bool(c["mostrar"])
    if "conf" in c:
        detector.conf = min(0.95, max(0.05, float(c["conf"])))
    return {"ok": True, "mostrar": detector.mostrar, "conf_min": detector.conf}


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
        if caminho == "/api/controle":
            return self.enviar_json({"config": CONTROLE_CFG,
                                     "pi": ligacao_pi.info() if ligacao_pi is not None else None})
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
        if self.path not in ("/api/comando", "/api/foto", "/api/visao", "/api/serial", "/api/controle"):
            return self.send_error(404)
        try:
            c = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except (ValueError, TypeError):
            return self.enviar_json({"ok": False, "erro": "JSON inválido"}, 400)
        if self.path == "/api/visao":
            if "girar_video" in c:  # {"girar_video": id}: alterna o giro de 180° desse vídeo
                fonte = fontes.get(str(c["girar_video"]))
                if fonte is None:
                    return self.enviar_json({"ok": False, "erro": "vídeo inexistente"})
                fonte.girar = not fonte.girar
                return self.enviar_json({"ok": True, "girar": fonte.girar})
            if c.get("coletado"):  # botão "Artefato coletado": Autônomo + ir devagar até a base de descarga
                if seguidor is None:
                    return self.enviar_json({"ok": False, "erro": "AprilTags desligadas"})
                if simulador.estop:
                    return self.enviar_json({"ok": False, "erro": "libere a parada de emergência antes"})
                seguidor.voltar_base()
                tratar_comando({"tipo": "modo", "modo": "AUTONOMO"})
                return self.enviar_json({"ok": True, "retorno": True})
            if "seguir_tag" in c:  # {"seguir_tag": true/false}: botão "Seguir AprilTag"
                if seguidor is None:
                    return self.enviar_json({"ok": False, "erro": "AprilTags desligadas (com --autonomia, quem segue é a FSM)"})
                seguidor.ligar(c["seguir_tag"])
                return self.enviar_json({"ok": True, "seguir": seguidor.seguir})
            return self.enviar_json(ajustar_visao(c))
        if self.path == "/api/controle":
            if c.get("evento") == "y":  # Y: encerra a coleta / a descarga (autonomia)
                if autonomia is None:
                    return self.enviar_json({"ok": False, "erro": "servidor iniciado sem --autonomia"})
                autonomia.apertar_y()
                return self.enviar_json({"ok": True})
            if seguidor is not None and seguidor.controla():
                return self.enviar_json({"ok": True, "ignorado": "seguindo a AprilTag: o joystick não move o robô"})
            if autonomia is not None and not autonomia.aceita_joystick():
                # exclusividade: em AUTONOMO só a FSM manda nas rodas (o B vai por /api/comando)
                return self.enviar_json({"ok": True, "ignorado": "autônomo: o joystick não move o robô"})
            # o mapa da arena (telemetria simulada) anda com o mesmo comando, com ou sem o Pi
            sim = CONTROLE_CFG["arena_simulada"]
            lin, ang = (c.get("vel") or [0, 0]) if not c.get("stop") else (0, 0)
            simulador.comando({"tipo": "conducao", "v": lin * sim["v_max_m_s"], "w": ang * sim["w_max_rad_s"]})
            if "juntas" in c:
                base, ombro, cotovelo = c["juntas"]
                simulador.comando({"tipo": "braco", "base": base, "ombro": ombro, "cotovelo": cotovelo,
                                   "garra": c.get("garra"),
                                   "ferramenta": c.get("ferramenta")})
            if ligacao_pi is None:
                return self.enviar_json({"ok": False, "erro": "servidor iniciado sem --pi-ws (só o mapa simulado se move)"})
            ligacao_pi.receber(c)
            return self.enviar_json({"ok": True})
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
                d["visao"] = detector.info() if detector is not None else None
                d["juiz"] = envio_juiz.info() if envio_juiz is not None else None
                d["serial"] = ponte is not None
                d["controle"] = ligacao_pi.info() if ligacao_pi is not None else None
                if autonomia is not None:
                    d["autonomia"] = autonomia.info()
                d["apriltags"] = seguidor.info() if seguidor is not None else None
                self.wfile.write(f"data: {json.dumps(d, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


if __name__ == "__main__":
    servidor = ThreadingHTTPServer(("127.0.0.1", args.porta), Handler)
    servidor.daemon_threads = True
    # só agora (porta reservada) liga o envio ao juiz: uma segunda instância que falhe ao abrir a
    # porta não chega a mandar detecções
    if args.competicao:
        envio_juiz = EnvioJuiz(args.competicao, args.equipe)
        print(f"juiz: detecções para {args.competicao} ({'automático' if args.envio_auto else 'só pelo botão Enviar'})")
        if args.autonomia is None:  # com a FSM, é ela quem publica modo e estado
            TelemetriaJuiz(envio_juiz.cliente).start()
            print("juiz: modo e estado do robô -> rover/" + args.equipe + "/mode e /state")
    if ligacao_pi is not None:
        ligacao_pi.start()
        print(f"controle de Xbox -> Pi em {ligacao_pi.url}")
    if seguidor is not None:
        seguidor.start()
        print(f"AprilTags ({AUTONOMIA_CFG['tags']['familia']}) no vídeo {args.yolo_video}; rotação da câmera "
              f"{CAMERA_ROTACAO}° · botão 'Seguir AprilTag' age no modo Autônomo", flush=True)
    if autonomia is not None:
        autonomia.start()
        print(f"autonomia: {args.autonomia} · Menu (ou o botão Autônomo) inicia · Y encerra coleta/descarga"
              + ("" if args.autonomia == "sim" or ligacao_pi else "  |  ATENÇÃO: sem --pi-ws o robô não recebe nada"))
    if args.publicar_video:
        if not args.competicao or args.publicar_video not in fontes:
            raise SystemExit("--publicar-video precisa de --competicao e de um id de vídeo existente")
        publicador_video = PublicadorVideo(fontes[args.publicar_video], args.competicao, args.equipe)
        publicador_video.start()
        print(f"vídeo '{fontes[args.publicar_video].nome}' com as caixas do YOLO -> servidor da competição")
    print(f"Interface em http://localhost:{args.porta}  |  vídeos: "
          + ", ".join(f"{f.nome} <- {f.fonte}" for f in fontes.values())
          + (f"  |  TESTE serial: {args.serial}" if ponte else ""))
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
