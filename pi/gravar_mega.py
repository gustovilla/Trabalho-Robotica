"""Grava um .hex no Arduino Mega 2560 pela USB, sem avrdude (só pyserial).

Fala o protocolo STK500v2 do bootloader do Mega: reinicia a placa pelo DTR, grava a flash em
páginas de 256 bytes e depois lê tudo de volta para conferir.

Uso no Raspberry (pare antes quem estiver usando a serial, ex.: comandos_pi.py):
    python3 gravar_mega.py rover_mega.ino.hex                  # porta: /dev/serial/by-id/* (a primeira)
    python3 gravar_mega.py rover_mega.ino.hex --porta /dev/ttyACM0

No PC: arduino-cli compile --fqbn arduino:avr:mega --output-dir build arduino/rover_mega
e mande build/rover_mega.ino.hex ao Pi.
"""
import argparse
import glob
import sys
import time

import serial

PAGINA = 256
ASSINATURA_MEGA2560 = bytes([0x1E, 0x98, 0x01])


def ler_hex(caminho):
    """Intel HEX -> bytes da flash (a partir do endereço 0)."""
    dados = {}
    base = 0
    with open(caminho) as f:
        for n, linha in enumerate(f, 1):
            linha = linha.strip()
            if not linha:
                continue
            if not linha.startswith(":"):
                raise SystemExit(f"{caminho}:{n}: não é Intel HEX")
            reg = bytes.fromhex(linha[1:])
            if sum(reg) & 0xFF:
                raise SystemExit(f"{caminho}:{n}: soma de verificação errada")
            tam, end, tipo = reg[0], (reg[1] << 8) | reg[2], reg[3]
            corpo = reg[4:4 + tam]
            if tipo == 0:
                for i, b in enumerate(corpo):
                    dados[base + end + i] = b
            elif tipo == 1:
                break
            elif tipo == 2:
                base = ((corpo[0] << 8) | corpo[1]) << 4
            elif tipo == 4:
                base = ((corpo[0] << 8) | corpo[1]) << 16
    if not dados:
        raise SystemExit(f"{caminho}: vazio")
    fim = max(dados) + 1
    fim = (fim + PAGINA - 1) // PAGINA * PAGINA
    img = bytearray(b"\xff" * fim)
    for a, b in dados.items():
        img[a] = b
    return img


class Stk500v2:
    def __init__(self, ser):
        self.ser = ser
        self.seq = 0

    def comando(self, corpo, espera=1.0):
        self.seq = (self.seq + 1) & 0xFF
        msg = bytes([0x1B, self.seq, len(corpo) >> 8, len(corpo) & 0xFF, 0x0E]) + bytes(corpo)
        soma = 0
        for b in msg:
            soma ^= b
        self.ser.write(msg + bytes([soma]))
        return self._resposta(espera)

    def _ler(self, n, limite):
        buf = b""
        while len(buf) < n:
            if time.monotonic() > limite:
                raise TimeoutError
            buf += self.ser.read(n - len(buf))
        return buf

    def _resposta(self, espera):
        limite = time.monotonic() + espera
        while True:  # procura o início da mensagem
            if self._ler(1, limite) == b"\x1b":
                break
        cab = self._ler(4, limite)
        seq, tam = cab[0], (cab[1] << 8) | cab[2]
        if cab[3] != 0x0E or seq != self.seq:
            raise IOError(f"resposta fora de ordem (seq {seq}, esperado {self.seq})")
        corpo = self._ler(tam, limite)
        soma_lida = self._ler(1, limite)[0]
        soma = 0
        for b in b"\x1b" + cab + corpo:
            soma ^= b
        if soma != soma_lida:
            raise IOError("soma de verificação da resposta errada")
        if len(corpo) < 2 or corpo[1] != 0x00:
            raise IOError(f"comando 0x{corpo[0]:02x} falhou (status 0x{corpo[1]:02x})")
        return corpo


def reiniciar(ser):
    """Abaixa e levanta o DTR: o Mega reinicia e fica ~1 s no bootloader."""
    ser.dtr = False
    ser.rts = False
    time.sleep(0.1)
    ser.dtr = True
    ser.rts = True
    time.sleep(0.05)
    ser.reset_input_buffer()


def sincronizar(ser, tempo=1.5):
    """Logo após o reset o bootloader leva um tempo para escutar: repete o CMD_SIGN_ON (seq 1)
    a cada 50 ms até vir a resposta, depois descarta as respostas repetidas."""
    msg = bytes([0x1B, 1, 0, 1, 0x0E, 0x01])
    soma = 0
    for b in msg:
        soma ^= b
    msg += bytes([soma])
    recebido = b""
    limite = time.monotonic() + tempo
    while time.monotonic() < limite:
        ser.write(msg)
        time.sleep(0.05)
        recebido += ser.read(256)
        if b"AVRISP" in recebido:
            time.sleep(0.1)
            ser.reset_input_buffer()
            return True
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("hex")
    ap.add_argument("--porta", default="auto")
    ap.add_argument("--sem-conferir", action="store_true", help="não lê a flash de volta")
    args = ap.parse_args()

    img = ler_hex(args.hex)
    porta = args.porta
    if porta == "auto":
        candidatas = sorted(glob.glob("/dev/serial/by-id/*")) or sorted(glob.glob("/dev/ttyACM*"))
        if not candidatas:
            raise SystemExit("nenhuma porta serial encontrada")
        porta = candidatas[0]
    print(f"{args.hex}: {len(img)} bytes ({len(img) // PAGINA} páginas) -> {porta}")

    ser = serial.Serial(porta, 115200, timeout=0.05)
    stk = Stk500v2(ser)
    for tentativa in range(3):
        reiniciar(ser)
        if sincronizar(ser):
            break
    else:
        raise SystemExit("o bootloader não respondeu (porta ocupada? placa certa?)")
    stk.seq = 1
    r = stk.comando([0x01])  # CMD_SIGN_ON, agora com a conversa limpa
    print(f"bootloader: {r[3:3 + r[2]].decode(errors='replace')}")

    stk.comando([0x10, 200, 100, 25, 32, 0, 0x53, 3, 0xAC, 0x53, 0, 0])  # CMD_ENTER_PROGMODE_ISP
    assin = bytes(stk.comando([0x1B, 4, 0x30, 0, i, 0])[2] for i in range(3))  # CMD_READ_SIGNATURE_ISP
    print(f"assinatura: {assin.hex(' ')}")
    if assin != ASSINATURA_MEGA2560:
        stk.comando([0x11, 1, 1])
        raise SystemExit("não é um ATmega2560: nada foi gravado")

    def endereco(byte_addr):
        w = byte_addr >> 1  # o bootloader conta em palavras de 16 bits
        stk.comando([0x06, (w >> 24) & 0xFF | 0x80, (w >> 16) & 0xFF, (w >> 8) & 0xFF, w & 0xFF])

    t0 = time.monotonic()
    endereco(0)
    for a in range(0, len(img), PAGINA):
        pag = img[a:a + PAGINA]
        stk.comando([0x13, PAGINA >> 8, PAGINA & 0xFF, 0xC1, 10, 0x40, 0x4C, 0x20, 0, 0] + list(pag))
        print(f"\rgravando {a + PAGINA}/{len(img)}", end="", flush=True)
    print(f"  ({time.monotonic() - t0:.1f} s)")

    if not args.sem_conferir:
        endereco(0)
        lido = bytearray()
        for a in range(0, len(img), PAGINA):
            r = stk.comando([0x14, PAGINA >> 8, PAGINA & 0xFF, 0x20])
            lido += r[2:2 + PAGINA]
            print(f"\rconferindo {a + PAGINA}/{len(img)}", end="", flush=True)
        print()
        if lido != img:
            dif = next(i for i in range(len(img)) if lido[i] != img[i])
            stk.comando([0x11, 1, 1])
            raise SystemExit(f"ERRO: a flash lida difere no byte {dif}")
        print("conferido: igual ao .hex")

    stk.comando([0x11, 1, 1])  # CMD_LEAVE_PROGMODE_ISP: o programa novo começa
    ser.close()
    print("pronto")


if __name__ == "__main__":
    sys.exit(main())
