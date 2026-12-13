"""Teste de bancada: ponte direta entre a interface e o Arduino pela USB do PC (sem o Raspberry Pi).

Fala com o firmware arduino/rover_mega (115200 baud, uma linha por comando), só com os comandos das rodas:
  M <esq> <dir>  potência -255..255      S  para      Z  zera encoders      R <ms>  envia encoders
  resposta dos encoders: E <cont_esq> <cont_dir> <vel_esq> <vel_dir>  (contagens; 720 = 1 volta)

Usado pelo servidor.py quando ele roda com --serial <porta>. Guarda as últimas linhas trocadas
(TX/RX) para o painel da página e imprime no terminal (menos as linhas E, que chegam a 5 Hz).
Se a porta cair (cabo solto), tenta reabrir a cada 2 s.
"""
import collections
import threading
import time

import serial

RELATORIO_MS = 200  # pedido ao Arduino ao conectar: encoders a cada 200 ms


class PonteSerial(threading.Thread):
    def __init__(self, porta, baud=115200):
        super().__init__(daemon=True)
        self.porta, self.baud = porta, baud
        self.ser = None
        self.conectado = False
        self.erro = None
        self.encoders = None
        self.log = collections.deque(maxlen=200)
        self.n = 0
        self.trava_log = threading.Lock()
        self.trava_tx = threading.Lock()

    # ---------------------------------------------------------------------------------- log
    def registrar(self, direcao, texto):
        with self.trava_log:
            self.n += 1
            self.log.append({"n": self.n, "t": time.time(), "dir": direcao, "texto": texto})
        if not (direcao == "RX" and texto.startswith("E ")):
            print(f"serial {direcao}: {texto}", flush=True)

    # ---------------------------------------------------------------------------------- envio
    def enviar(self, linha):
        with self.trava_tx:
            if not self.conectado:
                return False
            try:
                self.ser.write((linha + "\n").encode("ascii"))
            except (serial.SerialException, OSError) as e:
                self.cair(e)
                return False
        self.registrar("TX", linha)
        return True

    def motores(self, esq, dir):
        esq = max(-255, min(255, int(esq)))
        dir = max(-255, min(255, int(dir)))
        return self.enviar(f"M {esq} {dir}")

    def parar(self):
        return self.enviar("S")

    def zerar(self):
        return self.enviar("Z")

    # ---------------------------------------------------------------------------------- conexão
    def cair(self, e):
        if self.conectado:
            self.registrar("--", f"porta caiu: {e}")
        self.conectado = False
        self.erro = str(e)
        try:
            self.ser.close()
        except Exception:
            pass

    def abrir(self):
        self.ser = serial.Serial(self.porta, self.baud, timeout=0.2)
        time.sleep(2.5)  # abrir a porta reinicia o Mega; espera ele subir
        self.conectado, self.erro = True, None
        self.registrar("--", f"conectado em {self.porta} a {self.baud} baud")
        self.enviar(f"R {RELATORIO_MS}")

    def run(self):
        buf = b""
        while True:
            if not self.conectado:
                try:
                    self.abrir()
                    buf = b""
                except (serial.SerialException, OSError) as e:
                    msg = str(e)
                    if "Permission denied" in msg or "Permissão negada" in msg:
                        msg += "  (adicione seu usuário ao grupo dialout e faça logout/login)"
                    if msg != self.erro:
                        print(f"serial: não abriu {self.porta}: {msg}", flush=True)
                    self.erro = msg
                    time.sleep(2)
                    continue
            try:
                buf += self.ser.read(self.ser.in_waiting or 1)
            except (serial.SerialException, OSError) as e:
                self.cair(e)
                continue
            while b"\n" in buf:
                bruta, buf = buf.split(b"\n", 1)
                linha = bruta.decode("ascii", "replace").strip()
                if linha:
                    self.tratar_linha(linha)

    def tratar_linha(self, linha):
        if linha.startswith("E "):
            partes = linha.split()
            if len(partes) == 5:
                try:
                    ce, cd, ve, vd = (int(p) for p in partes[1:])
                    self.encoders = {"cont_esq": ce, "cont_dir": cd, "vel_esq": ve, "vel_dir": vd, "t": time.time()}
                except ValueError:
                    pass
        self.registrar("RX", linha)

    # ---------------------------------------------------------------------------------- estado
    def info(self, desde=0):
        with self.trava_log:
            linhas = [l for l in self.log if l["n"] > desde]
        return {"conectado": self.conectado, "porta": self.porta, "erro": self.erro,
                "encoders": self.encoders, "log": linhas}
