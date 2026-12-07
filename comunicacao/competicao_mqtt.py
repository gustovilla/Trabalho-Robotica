"""Cliente MQTT do contrato de interface da competição (Rover · Mars 2020), seção 3.

Publica o que o contrato exige em rover/<id>/... e assina os comandos rover/<id>/cmd/#:
  status   online/offline (offline como Last Will)      QoS 1, retain
  state    IDLE|BUSCA|NAVEGACAO|BUSCA_ARTEFATO|ARTEFATO_ENCONTRADO|COLETA   QoS 1, retain
  mode     MANUAL|AUTONOMO                               QoS 1, retain
  battery  {"v", "pct", "i"}                             QoS 0, 1-2 Hz
  detection {"artifact", "conf"[, "tag"]}                QoS 1, uma por identificação
  mission  {"tags": [{"id", "status"}]} (opcional)        QoS 1, retain
Todas as mensagens JSON levam "ts" (epoch em ms). Usuário do broker = ID da equipe.

A senha NÃO fica no código: vem da variável de ambiente MQTT_SENHA ou do arquivo senha_mqtt.txt
na raiz do projeto (ignorado pelo git).

Teste (publica uma sequência de estados, bateria e uma detecção, e mostra o que o broker devolve):
    python comunicacao/competicao_mqtt.py --host 127.0.0.1 --teste
    python comunicacao/competicao_mqtt.py --host IP_DO_SERVIDOR --teste
"""
import argparse
import json
import os
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

ESTADOS = ("IDLE", "BUSCA", "NAVEGACAO", "BUSCA_ARTEFATO", "ARTEFATO_ENCONTRADO", "COLETA")
MODOS = ("MANUAL", "AUTONOMO")
ARTEFATOS = ("hiperboloide", "argola_pequena", "argola_grande", "cilindro", "exotico")
RAIZ = Path(__file__).resolve().parent.parent


def ler_senha():
    senha = os.environ.get("MQTT_SENHA")
    arquivo = RAIZ / "senha_mqtt.txt"
    if not senha and arquivo.exists():
        senha = arquivo.read_text(encoding="utf-8").strip()
    return senha or None


def agora_ms():
    return int(time.time() * 1000)


class ClienteCompeticao:
    """client_id: cada conexão precisa de um próprio (o broker derruba a anterior com o mesmo id), então
    a ground station usa algo como "rover01-gs" enquanto o agente do robô usa "rover01".
    anunciar_status: só quem representa o robô publica status/Last Will; um cliente auxiliar (ex.: o que
    manda as detecções da GS) deve usar False para não marcar o robô como offline ao sair."""

    def __init__(self, host, equipe, senha=None, porta=1883, ao_comando=None, client_id=None, anunciar_status=True,
                 ouvir_arena=False):
        self.equipe = equipe
        self.base = f"rover/{equipe}"
        self.ao_comando = ao_comando
        self.anunciar_status = anunciar_status
        # ouvir_arena: assina arena/state e guarda a última mensagem (manifest e tempo da rodada, usados
        # pela autonomia); arena_t = time.time() de quando chegou
        self.ouvir_arena = ouvir_arena
        self.arena_state, self.arena_t = None, 0.0
        self.conectado = threading.Event()
        self.estado = self.modo = None
        self.detectados = set()  # o contrato proíbe repetir detecção para "tentar" classes
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id or equipe)
        if senha:
            self.c.username_pw_set(equipe, senha)
        else:
            self.c.username_pw_set(equipe)
        if anunciar_status:
            self.c.will_set(f"{self.base}/status", "offline", qos=1, retain=True)
        self.c.on_connect = self._ao_conectar
        self.c.on_disconnect = lambda *a: self.conectado.clear()
        self.c.on_message = self._ao_receber
        self.c.reconnect_delay_set(1, 5)
        self.c.connect_async(host, porta, keepalive=5)
        self.c.loop_start()

    def _ao_conectar(self, c, u, flags, rc, props=None):
        if rc != 0:
            print(f"broker recusou a conexão: {rc}")
            return
        if self.anunciar_status:
            c.publish(f"{self.base}/status", "online", qos=1, retain=True)
        if self.ao_comando:
            c.subscribe(f"{self.base}/cmd/#", qos=1)
        if self.ouvir_arena:
            c.subscribe("arena/state", qos=1)
        # ao reconectar, o servidor volta a saber o estado e o modo atuais
        if self.estado:
            self._pub("state", {"state": self.estado}, qos=1, retain=True)
        if self.modo:
            self._pub("mode", {"mode": self.modo}, qos=1, retain=True)
        self.conectado.set()

    def _ao_receber(self, c, u, msg):
        if msg.topic == "arena/state":
            try:
                self.arena_state, self.arena_t = json.loads(msg.payload), time.time()
            except ValueError:
                print("arena/state com JSON inválido; ignorado", flush=True)
            return
        if self.ao_comando:
            try:
                dados = json.loads(msg.payload)
            except ValueError:
                dados = msg.payload.decode(errors="replace")
            self.ao_comando(msg.topic[len(self.base) + 5:], dados)  # tira "rover/<id>/cmd/"

    def _pub(self, sub, dados, qos=0, retain=False):
        return self.c.publish(f"{self.base}/{sub}", json.dumps({"ts": agora_ms(), **dados}), qos=qos, retain=retain)

    def publicar_estado(self, estado):
        assert estado in ESTADOS, estado
        if estado != self.estado:
            self.estado = estado
            self._pub("state", {"state": estado}, qos=1, retain=True)

    def publicar_modo(self, modo):
        assert modo in MODOS, modo
        if modo != self.modo:
            self.modo = modo
            self._pub("mode", {"mode": modo}, qos=1, retain=True)

    def publicar_bateria(self, v, pct, i):
        self._pub("battery", {"v": round(v, 2), "pct": round(pct, 1), "i": round(i, 2)}, qos=0)

    def publicar_deteccao(self, artefato, conf, tag=None):
        """Uma mensagem por identificação; repetir o mesmo (artefato, tag) é ignorado."""
        chave = (artefato, tag)
        if chave in self.detectados:
            return False
        if artefato not in ARTEFATOS:
            # a equipe optou por mandar os nomes do próprio modelo; o contrato lista outros nomes
            print(f"aviso: '{artefato}' não está na lista do contrato ({', '.join(ARTEFATOS)})", flush=True)
        self.detectados.add(chave)
        dados = {"artifact": artefato, "conf": round(conf, 2)}
        if tag is not None:
            dados["tag"] = tag
        self._pub("detection", dados, qos=1)
        return True

    def publicar_missao(self, tags):
        self._pub("mission", {"tags": tags}, qos=1, retain=True)

    def liberar_deteccoes(self):
        """Permite enviar de novo artefatos já enviados (ex.: outro artefato do mesmo tipo, nova rodada)."""
        self.detectados.clear()

    def encerrar(self):
        if self.anunciar_status:
            self.c.publish(f"{self.base}/status", "offline", qos=1, retain=True).wait_for_publish(2)
        self.c.loop_stop()
        self.c.disconnect()


def teste(args):
    """Sequência de homologação (itens 1, 2 e 5 do contrato) com um observador no mesmo broker."""
    recebidas = []
    obs = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{args.id}-observador")
    if args.senha:
        obs.username_pw_set(args.id, args.senha)
    obs.on_connect = lambda c, *a: (c.subscribe(f"rover/{args.id}/#", qos=1), c.subscribe("arena/state", qos=1))
    obs.on_message = lambda c, u, m: recebidas.append((time.strftime("%H:%M:%S"), m.topic, m.payload.decode(errors="replace"), m.retain))
    obs.connect(args.host, args.porta, keepalive=10)
    obs.loop_start()

    cmds = []
    rov = ClienteCompeticao(args.host, args.id, args.senha, args.porta, ao_comando=lambda t, d: cmds.append((t, d)))
    if not rov.conectado.wait(8):
        raise SystemExit(f"não conectou em {args.host}:{args.porta}")
    print(f"conectado em {args.host}:{args.porta} como {args.id}")

    rov.publicar_modo("AUTONOMO")
    v = 12.45
    for estado in ("IDLE", "BUSCA", "NAVEGACAO", "BUSCA_ARTEFATO", "ARTEFATO_ENCONTRADO"):
        rov.publicar_estado(estado)
        v -= 0.01
        rov.publicar_bateria(v, (v - 10.8) / 1.8 * 100, 1.3)
        time.sleep(0.6)
    rov.publicar_deteccao("cilindro", 0.87, tag=4)
    rov.publicar_deteccao("cilindro", 0.91, tag=4)  # repetida: não sai (proibido pelo contrato)
    rov.publicar_estado("COLETA")
    rov.publicar_missao([{"id": 4, "status": "COLETADA"}])
    time.sleep(0.6)
    # comando como a ground station mandaria: o robô deve receber em cmd/#
    obs.publish(f"rover/{args.id}/cmd/mode", json.dumps({"ts": agora_ms(), "mode": "MANUAL"}), qos=1)
    time.sleep(0.6)
    rov.publicar_estado("IDLE")
    time.sleep(0.5)
    rov.encerrar()
    time.sleep(0.8)
    obs.loop_stop()

    print(f"\n{len(recebidas)} mensagens vistas pelo observador em rover/{args.id}/# e arena/state:")
    for hora, topico, payload, retain in recebidas:
        print(f"  {hora} {topico:<28} {'[retain] ' if retain else ''}{payload}")
    print(f"\ncomandos recebidos pelo robô: {cmds}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True, help="IP do servidor da competição (ou 127.0.0.1 para testar)")
    ap.add_argument("--porta", type=int, default=1883)
    ap.add_argument("--id", default="rover01", help="ID da equipe (usuário do MQTT)")
    ap.add_argument("--teste", action="store_true", help="publicar a sequência de teste")
    args = ap.parse_args()
    args.senha = ler_senha()
    if args.teste:
        teste(args)
