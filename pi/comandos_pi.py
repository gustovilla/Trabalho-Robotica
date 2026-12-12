"""Comandos da ground station para o robô: WebSocket (do PC) -> serial (Arduino).

O servidor da interface (interface/servidor.py --pi-ws ...) conecta aqui e manda, 20x por segundo,
o estado inteiro do controle em JSON:
    {"vel": [linear, angular], "juntas": [base_deg, ombro_deg, cotovelo_deg], "garra": 0..100,
     "pa": graus, "ferramenta": "pinca_1"|"pinca_2"|"vassoura", "stop": false, "seq": n}
linear/angular em -1..1 (angular + = girar à esquerda, como no contrato). Também aceita
{"tipo": "posicao?"}, que pergunta ao Arduino os ângulos atuais das juntas.
Os ângulos são os dos próprios servos (0-180). O Arduino é quem sabe onde o braço está: ele informa
(JUNTAS, ao ligar e quando perguntado), o Pi guarda e repassa à ground station no status, e a
interface começa dali.

Protocolo serial com o Arduino (firmware arduino/rover_mega, 115200 baud, uma linha por comando):
    M <esq> <dir>               motores, -255..255
    S                           para os motores
    J <base> <ombro> <cotovelo> ângulos dos servos, 0-180 graus
    G <0..100>                  garra, 0 aberta / 100 fechada
    P <graus>                   pá
    F <0|1|2>                   ferramenta montada: pinça 1, pinça 2, vassoura
    Q                           pergunta; respostas: JUNTAS <base> <ombro> <cotovelo>
                                                     GARRA <0..100> FERRAMENTA <0|1|2>
                                                     PA <graus>
    V 0, R 200                  mandados ao abrir a serial: sem "OK ..." a cada comando e
                                encoders 5x por segundo
O Arduino também manda E <cont_esq> <cont_dir> <vel_esq> <vel_dir> (encoders), repassado no status.

Segurança: se nenhum comando chegar por 1 s (ou o PC desconectar), manda S.

Uso no Pi (python3 do sistema; precisa de pyserial e websockets):
    python3 comandos_pi.py                       # Arduino em /dev/serial/by-id/* (o primeiro)
    python3 comandos_pi.py --serial nenhuma      # sem Arduino: só mostra as linhas que mandaria
"""
import argparse
import asyncio
import glob
import json
import queue
import threading
import time

from websockets.asyncio.server import serve

ap = argparse.ArgumentParser()
ap.add_argument("--porta", type=int, default=8765, help="porta do WebSocket")
ap.add_argument("--serial", default="auto", help="porta serial do Arduino, 'auto' ou 'nenhuma'")
ap.add_argument("--baud", type=int, default=115200)
ap.add_argument("--timeout", type=float, default=1.0, help="segundos sem comando até parar os motores")
args = ap.parse_args()

FERRAMENTAS = ["pinca_1", "pinca_2", "vassoura"]


# ------------------------------------------------------------------------------------- serial
class Arduino(threading.Thread):
    """Escreve linhas no Arduino e guarda as respostas; reabre a porta se cair. Sem porta, só imprime."""

    def __init__(self, porta, baud):
        super().__init__(daemon=True)
        self.porta_pedida, self.baud = porta, baud
        self.ser = None
        self.porta = None
        self.trava = threading.Lock()
        self.respostas = queue.Queue()
        self.ultimo_tx = None
        # o que o Arduino informou por último (repassado à ground station no status)
        self.juntas = None
        self.garra = None
        self.pa = None
        self.encoders = None

    def _abrir(self):
        if self.porta_pedida == "nenhuma":
            return
        import serial

        porta = self.porta_pedida
        if porta == "auto":
            candidatas = sorted(glob.glob("/dev/serial/by-id/*"))
            if not candidatas:
                return
            porta = candidatas[0]
        try:
            self.ser = serial.Serial(porta, self.baud, timeout=0.2)
            self.porta = porta
            # Abrir a porta reinicia o Arduino (às vezes com atraso, às vezes não): a configuração vai
            # agora (vale se ele não reiniciou) e de novo a cada "Mega pronto" (ver run).
            time.sleep(2.5)
            self.configurar()
            print(f"serial: {porta} aberta", flush=True)
        except Exception as e:
            print(f"serial: não abriu {porta} ({e})", flush=True)
            self.ser = None

    def configurar(self):
        """Sem "OK ..." a cada comando (chegam 20 por segundo), encoders 5x por segundo e Q: onde o
        braço, a garra e a pá estão (vai para o status). Mandado ao abrir e sempre que o Arduino reinicia."""
        for linha in ("V 0", "R 200", "Q"):
            self.enviar(linha)

    def enviar(self, linha):
        self.ultimo_tx = linha
        with self.trava:
            if self.ser is None:
                # sem Arduino: registra o que mandaria (linhas iguais seguidas, como o M a 20 Hz, uma vez só)
                if linha != getattr(self, "_ultima_registrada", None):
                    print(f"[sem Arduino] {linha}", flush=True)
                    self._ultima_registrada = linha
                return False
            try:
                self.ser.write((linha + "\n").encode("ascii"))
                return True
            except Exception as e:
                print(f"serial: erro ao escrever ({e}); reabrindo", flush=True)
                self.ser = None
                return False

    def run(self):
        buf = b""
        while True:
            if self.ser is None:
                self._abrir()
                if self.ser is None:
                    time.sleep(2)
                    continue
            try:
                buf += self.ser.read(256)
            except Exception as e:
                print(f"serial: caiu ({e})", flush=True)
                with self.trava:
                    self.ser = None
                continue
            while b"\n" in buf:
                linha, buf = buf.split(b"\n", 1)
                texto = linha.decode("ascii", "replace").strip()
                partes = texto.split()
                try:
                    if texto.startswith("JUNTAS") and len(partes) == 4:
                        self.juntas = [int(v) for v in partes[1:]]
                        self.respostas.put(self.juntas)
                        continue
                    if texto.startswith("GARRA") and len(partes) == 4:
                        self.garra = {"pct": int(partes[1]), "ferramenta": int(partes[3])}
                        continue
                    if texto.startswith("PA ") and len(partes) == 2:
                        self.pa = int(partes[1])
                        continue
                    if texto.startswith("E ") and len(partes) == 5:  # encoders, chegam o tempo todo
                        self.encoders = [int(v) for v in partes[1:]]
                        continue
                except ValueError:
                    pass
                if texto:
                    print(f"arduino: {texto}", flush=True)
                if "Mega pronto" in texto:  # reiniciou (abertura da porta, queda de energia...)
                    self.configurar()

    def perguntar_posicao(self, espera=1.0):
        while not self.respostas.empty():
            self.respostas.get_nowait()
        if not self.enviar("Q"):
            return None
        try:
            return self.respostas.get(timeout=espera)
        except queue.Empty:
            return None


arduino = Arduino(args.serial, args.baud)
arduino.start()


# --------------------------------------------------------------------------------- comandos
class Estado:
    def __init__(self):
        self.ultimo_msg = 0.0
        self.parado = True
        self.juntas = self.garra = self.pa = self.ferramenta = None

    def aplicar(self, m):
        self.ultimo_msg = time.monotonic()
        if m.get("stop"):
            self.parar("pedido de parada")
            return
        lin, ang = (max(-1.0, min(1.0, float(v))) for v in m.get("vel", [0, 0]))
        esq = int(max(-255, min(255, round(255 * (lin - ang)))))
        dir_ = int(max(-255, min(255, round(255 * (lin + ang)))))
        arduino.enviar(f"M {esq} {dir_}")  # todo ciclo: o Arduino recebe sinal de vida a 20 Hz
        self.parado = esq == 0 and dir_ == 0

        if m.get("juntas") is not None:
            j = [float(v) for v in m["juntas"]]
            if self.juntas is None or any(abs(a - b) > 0.5 for a, b in zip(j, self.juntas)):
                self.juntas = j
                arduino.enviar(f"J {j[0]:.0f} {j[1]:.0f} {j[2]:.0f}")
        if m.get("garra") is not None:
            g = int(max(0, min(100, round(float(m["garra"])))))
            if g != self.garra:
                self.garra = g
                arduino.enviar(f"G {g}")
        if m.get("pa") is not None:
            p = float(m["pa"])
            if self.pa is None or abs(p - self.pa) > 0.5:
                self.pa = p
                arduino.enviar(f"P {p:.0f}")
        if m.get("ferramenta") in FERRAMENTAS and m["ferramenta"] != self.ferramenta:
            self.ferramenta = m["ferramenta"]
            arduino.enviar(f"F {FERRAMENTAS.index(self.ferramenta)}")

    def parar(self, motivo):
        if not self.parado:
            print(f"parando: {motivo}", flush=True)
        arduino.enviar("S")
        self.parado = True


estado = Estado()


async def vigia():
    """Sem comando há mais de --timeout s: para os motores (uma vez)."""
    while True:
        await asyncio.sleep(0.05)
        if not estado.parado and time.monotonic() - estado.ultimo_msg > args.timeout:
            estado.parar(f"{args.timeout} s sem comando")


async def atender(ws):
    print(f"ground station conectada: {ws.remote_address}", flush=True)
    async def status():
        while True:
            await ws.send(json.dumps({"tipo": "status", "serial": arduino.ser is not None,
                                      "porta": arduino.porta, "ultimo_tx": arduino.ultimo_tx,
                                      "parado": estado.parado, "juntas_arduino": arduino.juntas,
                                      "garra_arduino": arduino.garra, "pa_arduino": arduino.pa,
                                      "encoders": arduino.encoders}))
            await asyncio.sleep(1)
    tarefa = asyncio.create_task(status())
    try:
        async for bruto in ws:
            try:
                m = json.loads(bruto)
            except ValueError:
                continue
            if m.get("tipo") == "posicao?":
                juntas = await asyncio.to_thread(arduino.perguntar_posicao)
                await ws.send(json.dumps({"tipo": "posicao", "juntas": juntas,
                                          "erro": None if juntas else "Arduino não respondeu ao Q"}))
            else:
                estado.aplicar(m)
    except Exception as e:
        print(f"conexão caiu ({e})", flush=True)
    finally:
        tarefa.cancel()
        estado.parar("ground station desconectou")
        print("ground station desconectada", flush=True)


async def principal():
    asyncio.create_task(vigia())
    async with serve(atender, "0.0.0.0", args.porta, ping_interval=2, ping_timeout=15):  # Wi-Fi fraco: tolera atrasos; a parada dos motores é o --timeout
        print(f"comandos: ws://0.0.0.0:{args.porta} -> serial {args.serial} (parada após {args.timeout} s sem comando)",
              flush=True)
        await asyncio.Future()


try:
    asyncio.run(principal())
except KeyboardInterrupt:
    arduino.enviar("S")
