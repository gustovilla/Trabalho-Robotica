"""Teste da serial Pi <-> Arduino com o firmware de eco (eco_serial.c).

1. Ida e volta: N mensagens de tamanho variado, com sequência e CRC; confere se o eco
   volta idêntico e mede o tempo de cada uma.
2. Rajada: um bloco grande de bytes aleatórios de uma vez; confere byte a byte.

Uso (no Pi):
    python3 teste_eco.py --baud 115200 --n 500
"""
import argparse
import os
import random
import time
import zlib

import serial

ap = argparse.ArgumentParser()
ap.add_argument("--porta", default="/dev/serial/by-id/usb-1a86_USB2.0-Serial-if00-port0")
ap.add_argument("--baud", type=int, default=115200)
ap.add_argument("--n", type=int, default=500, help="mensagens no teste de ida e volta")
ap.add_argument("--rajada", type=int, default=20000, help="bytes no teste de rajada")
args = ap.parse_args()

s = serial.Serial(args.porta, args.baud, timeout=0.5)
time.sleep(2.5)  # abrir a porta reinicia o Arduino
banner = s.read(s.in_waiting or 64).decode("ascii", "replace").strip()
print(f"porta {args.porta} a {args.baud} baud | Arduino disse: {banner!r}")
if "ECO PRONTO" not in banner:
    raise SystemExit("o firmware de eco não respondeu (velocidade errada ou outro programa gravado?)")

# 1) ida e volta
ok, errados, perdidos, tempos = 0, 0, 0, []
for seq in range(args.n):
    carga = os.urandom(random.randint(4, 48)).hex()
    corpo = f"{seq},{carga}"
    msg = f"{corpo},{zlib.crc32(corpo.encode()) & 0xFFFFFFFF:08x}\n".encode()
    s.reset_input_buffer()
    t = time.perf_counter()
    s.write(msg)
    resp = s.read_until(b"\n", size=len(msg) + 8)
    dt = (time.perf_counter() - t) * 1000
    if not resp.endswith(b"\n"):
        perdidos += 1
    elif resp != msg:
        errados += 1
    else:
        ok += 1
        tempos.append(dt)

tempos.sort()
print(f"\nida e volta: {ok}/{args.n} idênticas | corrompidas {errados} | sem resposta {perdidos}")
if tempos:
    media = sum(tempos) / len(tempos)
    p95 = tempos[int(0.95 * (len(tempos) - 1))]
    print(f"tempo por mensagem (~{len(msg)} bytes): média {media:.1f} ms | p95 {p95:.1f} ms | máx {tempos[-1]:.1f} ms")

# 2) rajada
dados = os.urandom(args.rajada)
s.reset_input_buffer()
t = time.perf_counter()
recebido = bytearray()
for i in range(0, len(dados), 256):  # escreve em pedaços e já vai lendo, para não estourar o buffer do CH340
    s.write(dados[i:i + 256])
    recebido += s.read(s.in_waiting)
fim = time.time() + 3
while len(recebido) < len(dados) and time.time() < fim:
    recebido += s.read(s.in_waiting or 1)
dt = time.perf_counter() - t
erros = sum(a != b for a, b in zip(dados, recebido)) + abs(len(dados) - len(recebido))
print(f"rajada: {len(recebido)}/{len(dados)} bytes de volta | bytes errados {erros} | "
      f"{len(recebido) * 10 / dt / 1000:.1f} kbit/s efetivos (máx. teórico {args.baud / 1000:.1f})")
s.close()
