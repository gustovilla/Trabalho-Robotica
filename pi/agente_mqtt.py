"""Agente MQTT do robô no servidor da competição (roda no Raspberry Pi, chamado pelo robo.sh).

Mantém o robô "presente" no broker do contrato:
  - ao conectar publica rover/<id>/status = online (QoS 1, retido);
  - deixa registrado o Last Will rover/<id>/status = offline: se o Pi desligar ou cair da rede,
    o próprio broker avisa que o robô saiu;
  - reconecta sozinho (de 1 a 5 s) se a rede cair.
Modo, estado, detecções e vídeo são publicados pela estação de controle (interface/servidor.py).

Precisa de comunicacao/competicao_mqtt.py na mesma pasta e de paho-mqtt. A senha da equipe vem de
/home/puc/senha_mqtt.txt (ou da variável MQTT_SENHA), nunca do código.

Uso:
    python agente_mqtt.py --host 192.168.50.3 --id rover01
"""
import argparse
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from competicao_mqtt import ClienteCompeticao, ler_senha  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--host", required=True, help="IP do servidor da competição (broker MQTT)")
ap.add_argument("--id", default="rover01", help="ID da equipe no contrato")
ap.add_argument("--porta", type=int, default=1883, help="porta do broker")
args = ap.parse_args()

senha = ler_senha()
if not senha:
    print("aviso: sem senha (senha_mqtt.txt ou MQTT_SENHA); o broker pode recusar", flush=True)
cliente = ClienteCompeticao(args.host, args.id, senha, porta=args.porta, client_id=args.id)


def sair(*_):
    cliente.encerrar()  # publica offline antes de desconectar
    sys.exit(0)


signal.signal(signal.SIGTERM, sair)
signal.signal(signal.SIGINT, sair)

conectado = None
while True:
    agora = cliente.conectado.is_set()
    if agora != conectado:
        print(("conectado a " if agora else "sem conexão com ") + f"{args.host} como {args.id}", flush=True)
        conectado = agora
    time.sleep(1)
