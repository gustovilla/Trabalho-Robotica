"""Máquina de estados (FSM) da autonomia do RoboCatch. Python puro.

Publica os 6 estados do contrato (IDLE, BUSCA, NAVEGACAO, BUSCA_ARTEFATO, ARTEFATO_ENCONTRADO,
COLETA), mas por dentro há só 3 comportamentos:
  - procurar ......................... BUSCA (subestados VARREDURA, ESCOLHER_ALVO, VOLTAR_AO_ALVO,
                                        REPOSICIONAR)
  - ir até a tag ..................... NAVEGACAO (SEGUINDO_TAG, REENCONTRAR) e BUSCA_ARTEFATO
                                        (ALINHANDO, AVANCANDO, RECUANDO, CONFIRMANDO)
  - parado esperando o operador ...... IDLE, ARTEFATO_ENCONTRADO e COLETA (muda só o que o Y faz)

Uso: fsm = MaquinaEstados(carregar_config()); a cada ciclo (20 Hz)
     saida = fsm.passo(Percepcao(...), Arena(...), Eventos(...), dt)
A FSM não tem relógio próprio: o tempo é a soma dos dt. Os subestados e o motivo de cada transição
vão só para a interface; ao MQTT vão estado, modo e a detecção.

Regras que valem em qualquer estado:
  - STOP (B) / emergência ou rodada != RUNNING: IDLE com velocidade zero. Depois de um STOP o pedido
    do operador vira MANUAL: para voltar à autonomia é preciso apertar Menu (AUTONOMO) de novo.
  - Operador pede MANUAL fora da COLETA: a FSM pausa e não comanda as rodas (modo reportado MANUAL,
    o juiz vê). Ao voltar a AUTONOMO recomeça em BUSCA com o mesmo alvo.
  - Exclusividade: em AUTONOMO só a FSM manda velocidade (o servidor ignora o joystick, menos o B);
    quando a saída traz vel=None, quem manda é o operador.
"""
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import comportamentos as comp
from .alvo import escolher_alvo

ESTADOS = ("IDLE", "BUSCA", "NAVEGACAO", "BUSCA_ARTEFATO", "ARTEFATO_ENCONTRADO", "COLETA")
IDLE, BUSCA, NAVEGACAO, BUSCA_ARTEFATO, ARTEFATO_ENCONTRADO, COLETA = ESTADOS
DESCARGA = "descarga"  # alvo especial: a tag da área de descarga
CONFIG_PADRAO = Path(__file__).resolve().parent.parent / "config" / "autonomia.json"


def _sem_comentarios(x):
    if isinstance(x, dict):
        return {k: _sem_comentarios(v) for k, v in x.items() if not k.startswith("_")}
    return x


def carregar_config(caminho=None):
    return _sem_comentarios(json.loads(Path(caminho or CONFIG_PADRAO).read_text(encoding="utf-8")))


# ------------------------------------------------------------------------------------------ tipos
@dataclass
class TagVista:
    id: int
    dist_m: float
    angulo_rad: float  # + = à direita do eixo da câmera


@dataclass
class ArtefatoVisto:
    classe: str
    conf: float
    angulo_rad: float
    larg: Optional[float] = None  # largura da caixa / largura da imagem (maior = mais perto)


@dataclass
class Percepcao:
    t: float = 0.0
    tags: list = field(default_factory=list)
    artefatos: list = field(default_factory=list)
    # espaço para a integração: tof_mm, pose... (campos novos não quebram a FSM)

    def tag(self, ident):
        return next((x for x in self.tags if x.id == ident), None)


@dataclass
class Arena:
    rodando: bool = True
    manifest: dict = field(default_factory=dict)  # {tag: {"artefato": nome, "status": ...}}
    restante_s: Optional[float] = None

    @staticmethod
    def de_mensagem(dados):
        """Lê o arena/state do servidor da competição. PROVISÓRIO: o formato exato não está no
        repositório, então aceita as variações mais prováveis:
          {"state"|"status"|"phase": "RUNNING", "time_left"|"remaining_s"|...: s,
           "manifest": {"3": "cilindro"} | {"3": {"artifact": .., "status": ..}} | [{"tag": 3, ...}]}
        """
        if not isinstance(dados, dict):
            return Arena(rodando=False)
        fase = next((dados[k] for k in ("state", "status", "phase", "round_state") if k in dados), "")
        restante = next((dados[k] for k in ("time_left", "remaining_s", "remaining", "restante_s",
                                            "time_left_s") if k in dados), None)
        bruto = dados.get("manifest") or dados.get("tags") or {}
        itens = bruto.items() if isinstance(bruto, dict) else (
            ((i.get("tag", i.get("id")), i) for i in bruto if isinstance(i, dict)))
        manifest = {}
        for tag, info in itens:
            try:
                tag = int(tag)
            except (TypeError, ValueError):
                continue
            if isinstance(info, dict):
                nome = info.get("artifact") or info.get("artefato") or info.get("type")
                status = str(info.get("status", "pending")).lower()
            else:
                nome, status = info, "pending"
            manifest[tag] = {"artefato": nome, "status": status}
        return Arena(rodando=str(fase).upper() == "RUNNING", manifest=manifest,
                     restante_s=float(restante) if isinstance(restante, (int, float)) else None)


@dataclass
class Eventos:
    modo_pedido: Optional[str] = None  # pedido do operador NESTE passo: AUTONOMO|MANUAL|ESPERA
    stop: bool = False  # nível: parada de emergência ativa
    y: bool = False  # borda: Y apertado neste passo


@dataclass
class Saida:
    vel: Optional[tuple]  # (v m/s, w rad/s); None = a FSM não comanda (operador dirige)
    braco: Optional[str]  # "recolher" no passo em que o braço deve ser recolhido
    estado: str
    modo: str  # do contrato: MANUAL | AUTONOMO
    deteccao: Optional[dict]  # {"classe", "conf", "tag"}: publicar UMA vez
    aviso: Optional[str]  # aviso novo ao operador (vibra o controle)
    motivo: str  # motivo da última transição
    sub: str = ""
    alvo: object = None
    carregando: bool = False
    acao: Optional[tuple] = None  # ("pegou", tag) | ("descarregou", tag)
    modo_interface: str = "ESPERA"  # o que a interface mostra (inclui ESPERA)
    inventario: dict = field(default_factory=dict)


# ------------------------------------------------------------------------------------------ FSM
class MaquinaEstados:
    def __init__(self, cfg):
        self.cfg = cfg
        self.id_descarga = cfg["tags"]["id_descarga"]
        self.t = 0.0
        self.estado, self.sub = IDLE, ""
        self.t_estado = self.t_sub = 0.0
        self.pedido = "ESPERA"
        self.pausado = False
        self.stop_antes = False
        self.ocioso_por = None  # IDLE por falta de alvo: só sai com novo pedido AUTONOMO
        self.alvo = None  # tag (int) ou DESCARGA
        self.carregando, self.tag_carregada = False, None
        self.inventario = {}  # tag -> {"dist_m", "angulo_rad", "t"}
        self.concluidos, self.falhas, self.detectados = set(), {}, set()
        self.votos = {}  # classe -> (inferências seguidas, maior conf)
        self.giro_acum = self.andado = 0.0
        self.t_varredura = 0.0
        self.t_visto_alvo, self.ult_ang_alvo = -1e9, 0.0
        self.ult_vel = (0.0, 0.0)
        self.aviso_volta_dado = False
        self.motivo = "início"
        self.historico = []  # [(t, estado, sub, motivo)]
        self._limpar_saidas()

    # ------------------------------------------------------------------ utilidades
    def _limpar_saidas(self):
        self._aviso = self._deteccao = self._acao = self._braco = None

    def _registrar(self, motivo):
        self.motivo = motivo
        self.historico.append((round(self.t, 2), self.estado, self.sub, motivo))
        del self.historico[:-30]

    def _ir(self, estado, sub, motivo):
        self.estado, self.sub = estado, sub
        self.t_estado = self.t_sub = self.t
        if sub == "VARREDURA":
            self.t_varredura = self.t
        self.giro_acum = self.andado = 0.0
        self.votos = {}
        self._registrar(motivo)

    def _mudar_sub(self, sub, motivo):
        self.sub, self.t_sub = sub, self.t
        if sub == "VARREDURA":
            self.t_varredura = self.t
        self.giro_acum = self.andado = 0.0
        self._registrar(motivo)

    def _avisar(self, texto):
        self._aviso = texto

    def _tag_alvo(self):
        return self.id_descarga if self.alvo == DESCARGA else self.alvo

    def _excluidos(self):
        ex = set(self.concluidos) | {t for t, n in self.falhas.items() if n >= self.cfg["busca"]["max_falhas"]}
        if self.carregando:
            ex.add(self.tag_carregada)
        return ex

    @property
    def modo(self):
        return "AUTONOMO" if self.pedido == "AUTONOMO" and self.estado != COLETA and not self.pausado else "MANUAL"

    def _saida(self, vel):
        self.ult_vel = vel if vel is not None else (0.0, 0.0)
        s = Saida(vel=vel, braco=self._braco, estado=self.estado, modo=self.modo, deteccao=self._deteccao,
                  aviso=self._aviso, motivo=self.motivo, sub=self.sub, alvo=self.alvo,
                  carregando=self.carregando, acao=self._acao,
                  modo_interface="ESPERA" if self.pedido == "ESPERA" else self.modo,
                  inventario={k: dict(v) for k, v in self.inventario.items()})
        self._limpar_saidas()
        return s

    def _atualizar_inventario(self, p):
        for tag in p.tags:
            self.inventario[tag.id] = {"dist_m": tag.dist_m, "angulo_rad": tag.angulo_rad, "t": self.t}
            if self.alvo is not None and tag.id == self._tag_alvo():
                self.t_visto_alvo, self.ult_ang_alvo = self.t, tag.angulo_rad

    def _pedir(self, m):
        if m not in ("AUTONOMO", "MANUAL", "ESPERA"):
            self._avisar(f"modo {m} não existe na autonomia (não há troca de ferramenta)")
            return
        if self.estado == COLETA and m != "ESPERA":
            if m == "AUTONOMO":
                self._avisar("Na coleta: aperte Y para encerrar")
            return
        if m == "AUTONOMO":
            self.ocioso_por = None
        self.pedido = m

    # ------------------------------------------------------------------ passo
    def passo(self, p, arena, ev, dt):
        self.t += dt
        self._atualizar_inventario(p)
        if ev.modo_pedido:
            self._pedir(ev.modo_pedido)

        if ev.stop:
            if not self.stop_antes:
                self.pedido, self.pausado = "MANUAL", False
            self.stop_antes = True
            if self.estado != IDLE:
                self._ir(IDLE, "", "parada (B / emergência)")
            return self._saida((0.0, 0.0))
        self.stop_antes = False

        if not arena.rodando:
            if self.estado != IDLE:
                self._ir(IDLE, "", "rodada fora de RUNNING")
            return self._saida((0.0, 0.0) if self.pedido == "AUTONOMO" else None)

        if self.pedido == "ESPERA":
            if self.estado != IDLE:
                self._ir(IDLE, "", "operador pôs em espera")
            self.pausado = False
            return self._saida((0.0, 0.0))

        if self.pedido == "MANUAL" and self.estado not in (COLETA, IDLE):
            if not self.pausado:
                self.pausado = True
                self._registrar("operador pediu MANUAL: FSM pausada, não comanda as rodas")
            return self._saida(None)
        if self.pausado:
            self.pausado = False
            if self.pedido == "AUTONOMO":
                sub = "VOLTAR_AO_ALVO" if self.alvo is not None else "VARREDURA"
                self._ir(BUSCA, sub, "volta ao AUTONOMO: recomeça a BUSCA com o mesmo alvo")

        tratar = {IDLE: self._idle, BUSCA: self._busca, NAVEGACAO: self._navegacao,
                  BUSCA_ARTEFATO: self._busca_artefato, ARTEFATO_ENCONTRADO: self._artefato_encontrado,
                  COLETA: self._coleta}[self.estado]
        return self._saida(tratar(p, arena, ev, dt))

    # ------------------------------------------------------------------ parado esperando
    def _idle(self, p, arena, ev, dt):
        if self.pedido != "AUTONOMO":
            return None  # MANUAL: o operador dirige
        if self.ocioso_por is None:
            if self.carregando:
                self.alvo = DESCARGA
            sub = "VOLTAR_AO_ALVO" if self.alvo is not None else "VARREDURA"
            self._ir(BUSCA, sub, "modo AUTONOMO e rodada RUNNING")
        return 0.0, 0.0

    # ------------------------------------------------------------------ procurar
    def _volta_rad(self):
        return math.radians(self.cfg["busca"]["volta_deg"])

    def _busca(self, p, arena, ev, dt):
        cb = self.cfg["busca"]
        if self.carregando:
            self.alvo = DESCARGA

        if self.sub == "VARREDURA":
            if self.carregando and p.tag(self.id_descarga):
                self._ir(NAVEGACAO, "SEGUINDO_TAG", "tag da descarga à vista")
                return 0.0, 0.0
            w = cb["giro_rad_s"]
            self.giro_acum += abs(w) * dt
            if self.giro_acum < self._volta_rad():
                return comp.girar_procurando(w)
            if self.carregando:
                if cb["andar_se_nada_visto"]:
                    self._mudar_sub("REPOSICIONAR", "deu uma volta sem ver a descarga: anda um trecho (plano B)")
                else:
                    self._mudar_sub("VARREDURA", "deu uma volta sem ver a descarga: gira de novo")
                    if not self.aviso_volta_dado:
                        self._avisar("Descarga não encontrada: confira o ID da tag no config")
                        self.aviso_volta_dado = True
                return 0.0, 0.0
            self._mudar_sub("ESCOLHER_ALVO", f"deu uma volta anotando {len(self.inventario)} tag(s)")

        if self.sub == "ESCOLHER_ALVO":
            excluidos = self._excluidos()
            # só volta ao que viu NESTA varredura: uma tag vista lá longe num ciclo anterior pode
            # estar fora do alcance daqui (o inventário antigo continua valendo para "ainda resta?")
            recentes = {k: v for k, v in self.inventario.items() if v["t"] >= self.t_varredura}
            alvo, nota = escolher_alvo(arena.manifest, self.cfg["pontos"], recentes, excluidos,
                                       self.cfg, so_vistas=True)
            if alvo is not None:
                self.alvo = alvo
                if p.tag(alvo):
                    self._ir(NAVEGACAO, "SEGUINDO_TAG", f"alvo tag {alvo} (nota {nota:.1f}) já à vista")
                else:
                    self._mudar_sub("VOLTAR_AO_ALVO", f"alvo escolhido: tag {alvo} (nota {nota:.1f})")
                return 0.0, 0.0
            resta, _ = escolher_alvo(arena.manifest, self.cfg["pontos"], self.inventario, excluidos,
                                     self.cfg, so_vistas=False)
            if resta is None and arena.manifest:
                self.ocioso_por = "nenhum alvo restante"
                self._ir(IDLE, "", "nenhum alvo restante")
                self._avisar("Nenhum alvo restante")
            elif cb["andar_se_nada_visto"]:
                self._mudar_sub("REPOSICIONAR", "nenhuma tag elegível vista: anda um trecho (plano B)")
            else:
                self.ocioso_por = "nenhuma tag elegível vista"
                self._ir(IDLE, "", "nenhuma tag elegível vista e plano B desligado")
                self._avisar("Nenhuma tag elegível vista: reposicione o robô e aperte Menu (Autônomo)")
            return 0.0, 0.0

        if self.sub == "VOLTAR_AO_ALVO":
            if p.tag(self._tag_alvo()):
                self._ir(NAVEGACAO, "SEGUINDO_TAG", "tag do alvo à vista")
                return 0.0, 0.0
            recente = self.t - self.t_visto_alvo < cb["memoria_lado_s"]
            sentido = -1.0 if recente and self.ult_ang_alvo > 0 else 1.0  # sem IMU: gira até rever
            w = sentido * cb["giro_rad_s"]
            self.giro_acum += abs(w) * dt
            if self.giro_acum >= self._volta_rad():
                if self.carregando:
                    self._mudar_sub("VARREDURA", "girou uma volta e não reviu a descarga")
                else:
                    n = self.falhas[self.alvo] = self.falhas.get(self.alvo, 0) + 1
                    motivo = f"girou mais uma volta e não reviu a tag {self.alvo} (falha {n})"
                    self.alvo = None
                    self._mudar_sub("VARREDURA", motivo)
                return 0.0, 0.0
            return comp.girar_procurando(w)

        if self.sub == "REPOSICIONAR":
            v, w = comp.andar_trecho(p.tags, cb)
            self.andado += abs(v) * dt
            if self.andado >= cb["trecho_m"] or v == 0.0:
                self._mudar_sub("VARREDURA", "andou um trecho (plano B)" if v else "tag perto à frente: parou o trecho")
                return 0.0, 0.0
            return v, w

        self._mudar_sub("VARREDURA", "início da BUSCA")
        return 0.0, 0.0

    # ------------------------------------------------------------------ ir até a tag
    def _navegacao(self, p, arena, ev, dt):
        cn, cd = self.cfg["navegacao"], self.cfg["distancias"]
        tid = self._tag_alvo()
        tag = p.tag(tid)
        if tag is not None:
            if self.sub != "SEGUINDO_TAG":
                self._mudar_sub("SEGUINDO_TAG", "tag voltou")
            if self.alvo == DESCARGA and tag.dist_m < cd["dist_descarga_m"]:
                self._ir(COLETA, "DESCARGA", f"chegou na tag da descarga ({tag.dist_m * 100:.0f} cm): MANUAL, operador solta")
                self._avisar("Na descarga: solte o objeto e aperte Y")
                return 0.0, 0.0
            if self.alvo != DESCARGA and tag.dist_m < cd["dist_busca_artefato_m"]:
                self._ir(BUSCA_ARTEFATO, "ALINHANDO", f"tag do alvo a {tag.dist_m * 100:.0f} cm")
                return 0.0, 0.0
            obst = [o for o in p.tags if o.id not in (tid, self.id_descarga)]
            final = cd["dist_descarga_m"] if self.alvo == DESCARGA else cd["dist_parada_m"]
            return comp.ir_ate_tag(tag, obst, cn, final)

        perdida = self.t - self.t_visto_alvo
        if perdida > cn["tempo_perdida_s"]:
            self._ir(BUSCA, "VOLTAR_AO_ALVO", f"tag do alvo sumiu por mais de {cn['tempo_perdida_s']:.0f} s")
            return 0.0, 0.0
        if perdida <= cn["carencia_s"]:
            return self.ult_vel  # uma falha isolada da câmera: segue o último comando
        if self.sub != "REENCONTRAR":
            self._mudar_sub("REENCONTRAR", "tag sumiu")
        return comp.reencontrar(self.ult_ang_alvo, cn)

    def _busca_artefato(self, p, arena, ev, dt):
        ca, cd = self.cfg["aproximacao"], self.cfg["distancias"]
        tag = p.tag(self._tag_alvo())
        if tag is None:
            if self.t - self.t_visto_alvo > ca["tempo_perdida_s"]:
                self._ir(NAVEGACAO, "REENCONTRAR", "tag perdida por mais de 1 s (nunca avança às cegas)")
            return 0.0, 0.0
        erro = tag.dist_m - cd["dist_parada_m"]
        tol = cd["tolerancia_parada_m"]
        ang = tag.angulo_rad
        alinhado, desalinhado = math.radians(ca["ang_alinhado_deg"]), math.radians(ca["ang_desalinhado_deg"])

        if self.sub == "CONFIRMANDO":
            if abs(erro) > 1.5 * tol or abs(ang) > desalinhado:  # histerese: o ruído não tira da faixa
                self._mudar_sub("AVANCANDO", "saiu da faixa")
            elif self.t - self.t_sub >= ca["tempo_confirmar_s"]:
                self._ir(ARTEFATO_ENCONTRADO, "AGUARDANDO_YOLO",
                         f"parado {ca['tempo_confirmar_s']} s a {tag.dist_m * 100:.0f} cm do artefato")
                return 0.0, 0.0
            else:
                return 0.0, 0.0
        if self.sub != "ALINHANDO" and abs(ang) > desalinhado:
            self._mudar_sub("ALINHANDO", f"desalinhou ({math.degrees(ang):+.0f}°)")
        if self.sub == "ALINHANDO":
            if abs(ang) >= alinhado:
                return comp.alinhar(ang, ca)
            self._mudar_sub("AVANCANDO", "ângulo menor que 5°")
        if self.sub == "RECUANDO":
            if erro >= -tol / 2:
                self._mudar_sub("AVANCANDO", "voltou à faixa")
            else:
                return comp.recuar(ang, ca)
        # AVANCANDO
        if erro < -tol:
            self._mudar_sub("RECUANDO", "perto demais")
            return comp.recuar(ang, ca)
        if abs(erro) <= tol:
            self._mudar_sub("CONFIRMANDO", f"a {cd['dist_parada_m'] * 100:.0f} cm, ±{tol * 100:.0f} cm")
            return 0.0, 0.0
        return comp.aproximar(erro, ang, ca)

    # ------------------------------------------------------------------ parado esperando o operador
    def _artefato_encontrado(self, p, arena, ev, dt):
        cy = self.cfg["yolo"]
        ang_max = math.radians(cy["ang_max_deg"])
        # em cada quadro vota só a detecção do artefato à frente: a maior caixa (o alvo está a
        # ~18 cm) ou, sem largura, a mais alinhada com a tag do alvo; outro artefato logo atrás pode
        # aparecer no mesmo campo de visão
        tag_alvo = p.tag(self._tag_alvo())
        ref = tag_alvo.angulo_rad if tag_alvo is not None else 0.0
        validos = [a for a in p.artefatos if a.conf >= cy["conf_min"] and abs(a.angulo_rad - ref) <= ang_max]
        melhores = {}
        if validos:
            a = min(validos, key=lambda x: (-(x.larg or 0.0), abs(x.angulo_rad - ref)))
            melhores[a.classe] = a.conf
        # classe que sumiu zera a contagem (como no envio ao juiz do servidor)
        self.votos = {c: (self.votos.get(c, (0, 0.0))[0] + 1, max(self.votos.get(c, (0, 0.0))[1], conf))
                      for c, conf in melhores.items()}
        confirmada = max(((n, conf, c) for c, (n, conf) in self.votos.items() if n >= cy["n_quadros"]), default=None)
        if confirmada is not None:
            _, conf, classe = confirmada
            tag = self.alvo
            if tag not in self.detectados:
                self.detectados.add(tag)
                self._deteccao = {"classe": classe, "conf": round(conf, 2), "tag": tag}
            esperado = arena.manifest.get(tag, {}).get("artefato")
            nota = "" if not esperado or esperado == classe else f" (manifest diz {esperado})"
            self._ir(COLETA, "COLETA", f"YOLO confirmou {classe} {conf:.2f}{nota}: MANUAL, pegue com o braço")
            self._avisar(f"Artefato encontrado ({classe}): pegue com o braço e aperte Y")
            return 0.0, 0.0
        if self.t - self.t_estado >= cy["tempo_max_s"]:
            self._ir(COLETA, "COLETA", "tempo esgotado sem confirmação do YOLO: MANUAL, pegue com o braço")
            self._avisar("Artefato à frente (YOLO não confirmou): pegue com o braço e aperte Y")
        return 0.0, 0.0

    def _coleta(self, p, arena, ev, dt):
        if not ev.y:
            return None  # o operador comanda braço e rodas
        self._braco = "recolher"
        self.t_visto_alvo = -1e9  # o alvo muda: a memória de onde ele estava não vale mais
        if self.carregando:
            tag = self.tag_carregada
            self.concluidos.add(tag)
            self._acao = ("descarregou", tag)
            self.carregando, self.tag_carregada, self.alvo = False, None, None
            self._ir(BUSCA, "VARREDURA", f"Y depois da descarga (tag {tag}): próximo alvo")
        else:
            self.carregando, self.tag_carregada = True, self.alvo
            self._acao = ("pegou", self.alvo)
            self.alvo = DESCARGA
            sub = "VOLTAR_AO_ALVO" if self.id_descarga in self.inventario else "VARREDURA"
            self._ir(BUSCA, sub, f"Y = objeto preso (tag {self.tag_carregada}): vai à descarga")
        return 0.0, 0.0
