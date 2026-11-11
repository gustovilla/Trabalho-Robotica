"""Teste do broker MQTT da ground station, simulando o Pi e a base no mesmo PC.

Dois clientes ligados ao broker: "pi_sim" (o robô) e "base_sim" (a ground station).
  1. Ida e volta: base publica em rover01/visao, pi_sim devolve em rover01/eco; mede o tempo (QoS 0 e 1).
  2. Fluxo da visão: 30 mensagens/s com 5 detecções cada, por alguns segundos; confere perdas e ordem.
  3. Status retido + last will: pi_sim publica "online" retido; ao cair sem desconectar,
     o broker publica "offline" sozinho. Mede quanto tempo a base leva para saber.

Uso (com o broker rodando: amqtt -c broker.yaml):
    python teste_broker_local.py
"""
import argparse
import json
import socket
import threading
import time

import numpy as np
import paho.mqtt.client as mqtt

ap = argparse.ArgumentParser()
ap.add_argument("--broker", default="127.0.0.1")
ap.add_argument("--n", type=int, default=500, help="mensagens no teste de ida e volta")
ap.add_argument("--hz", type=int, default=30, help="taxa do fluxo da visão")
ap.add_argument("--segundos", type=float, default=5)
ap.add_argument("--keepalive", type=int, default=2, help="keepalive do pi_sim (s): define a detecção de queda")
args = ap.parse_args()

V2 = mqtt.CallbackAPIVersion.VERSION2


def conectar(nome, keepalive=10, will=None):
    c = mqtt.Client(V2, client_id=nome)
    if will:
        c.will_set(*will)
    pronto = threading.Event()
    c.on_connect = lambda *a: pronto.set()
    c.connect(args.broker, 1883, keepalive=keepalive)
    c.loop_start()
    if not pronto.wait(5):
        raise SystemExit(f"{nome}: não conectou ao broker {args.broker}:1883")
    return c


# ---------------------------------------------------------------- 1. ida e volta
pi = conectar("pi_sim")
base = conectar("base_sim")
pi.on_message = lambda c, u, m: c.publish("rover01/eco", m.payload, qos=m.qos)
pi.subscribe("rover01/visao", qos=1)

chegou = threading.Event()
base.on_message = lambda *a: chegou.set()
base.subscribe("rover01/eco", qos=1)
time.sleep(0.5)

print(f"broker {args.broker}:1883\n\n1) ida e volta base -> pi -> base ({args.n} mensagens)")
for qos in (0, 1):
    tempos, perdidas = [], 0
    for seq in range(args.n):
        chegou.clear()
        t = time.perf_counter()
        base.publish("rover01/visao", json.dumps({"seq": seq}), qos=qos)
        if chegou.wait(1):
            tempos.append((time.perf_counter() - t) * 1000)
        else:
            perdidas += 1
    ms = np.array(tempos)
    print(f"   QoS {qos}: média {ms.mean():.2f} ms | p50 {np.percentile(ms, 50):.2f} | "
          f"p95 {np.percentile(ms, 95):.2f} | máx {ms.max():.2f} | perdidas {perdidas}")

# ---------------------------------------------------------------- 2. fluxo da visão
recebidas = []
pi.on_message = lambda c, u, m: recebidas.append((time.perf_counter(), json.loads(m.payload)))
dets = [{"classe": "icosaedro_d20", "conf": 0.87, "cx": 0.512, "cy": 0.634, "ang_deg": 2.4}] * 5
total = int(args.hz * args.segundos)
print(f"\n2) fluxo da visão: {args.hz} msg/s por {args.segundos:.0f} s, QoS 0, "
      f"{len(json.dumps({'seq': 0, 't': 0.0, 'dets': dets}))} bytes cada")
t0 = time.perf_counter()
for seq in range(total):
    alvo = t0 + seq / args.hz
    while time.perf_counter() < alvo:
        time.sleep(0.0005)
    base.publish("rover01/visao", json.dumps({"seq": seq, "t": time.perf_counter(), "dets": dets}), qos=0)
time.sleep(0.5)
seqs = [m["seq"] for _, m in recebidas]
atrasos = np.array([(t - m["t"]) * 1000 for t, m in recebidas])
fora_de_ordem = sum(b < a for a, b in zip(seqs, seqs[1:]))
print(f"   recebidas {len(recebidas)}/{total} | fora de ordem {fora_de_ordem} | "
      f"atraso base -> pi: média {atrasos.mean():.2f} ms, p95 {np.percentile(atrasos, 95):.2f}, máx {atrasos.max():.2f}")
pi.loop_stop()
pi.disconnect()

# ---------------------------------------------------------------- 3. status retido + last will
print(f"\n3) status do robô (retido) e queda sem aviso (keepalive {args.keepalive} s)")
eventos = []
base.on_message = lambda c, u, m: eventos.append((time.perf_counter(), m.payload.decode(), m.retain))
base.subscribe("rover01/status", qos=1)
time.sleep(0.3)

robo = conectar("rover01_sim", keepalive=args.keepalive, will=("rover01/status", "offline", 1, True))
robo.publish("rover01/status", "online", qos=1, retain=True)
time.sleep(0.5)

# um cliente que chega depois recebe o último status guardado no broker
tardio = []
atrasado = conectar("painel_tardio")
atrasado.on_message = lambda c, u, m: tardio.append((m.payload.decode(), m.retain))
atrasado.subscribe("rover01/status", qos=1)
time.sleep(0.5)
print(f"   cliente que conectou depois recebeu: {tardio}")

# queda: para o loop de rede e fecha o socket sem mandar DISCONNECT (como Wi-Fi caindo ou Pi travando)
robo.loop_stop()
t_queda = time.perf_counter()
robo.socket().shutdown(socket.SHUT_RDWR)
robo.socket().close()
limite = time.perf_counter() + args.keepalive * 3 + 5
while time.perf_counter() < limite and not any(p == "offline" for _, p, _ in eventos):
    time.sleep(0.05)
offline = [t for t, p, _ in eventos if p == "offline"]
if offline:
    print(f"   socket fechado sem aviso: 'offline' chegou à base em {(offline[0] - t_queda) * 1000:.0f} ms")
else:
    print("   'offline' NÃO chegou")

# queda silenciosa: o robô some sem fechar o socket (rede caiu); só o keepalive detecta
eventos.clear()
robo2 = conectar("rover01_sim", keepalive=args.keepalive, will=("rover01/status", "offline", 1, True))
robo2.publish("rover01/status", "online", qos=1, retain=True)
time.sleep(0.5)
eventos.clear()
robo2.loop_stop()  # para de mandar PINGREQ, mas o socket continua aberto
t_queda = time.perf_counter()
limite = time.perf_counter() + args.keepalive * 3 + 5
while time.perf_counter() < limite and not any(p == "offline" for _, p, _ in eventos):
    time.sleep(0.05)
offline = [t for t, p, _ in eventos if p == "offline"]
if offline:
    print(f"   robô mudo (socket aberto): 'offline' chegou em {(offline[0] - t_queda) * 1000:.0f} ms "
          f"(esperado ~1,5 x keepalive = {1.5 * args.keepalive * 1000:.0f} ms)")
else:
    print(f"   robô mudo: 'offline' NÃO chegou em {args.keepalive * 3 + 5} s (broker não aplica o keepalive?)")
robo2.socket().close()

# limpa o status retido para não confundir testes futuros
base.publish("rover01/status", b"", qos=1, retain=True)
time.sleep(0.3)
for c in (base, atrasado):
    c.loop_stop()
    c.disconnect()
