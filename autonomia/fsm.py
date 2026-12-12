"""Máquina de estados (FSM) da autonomia do RoboCatch. Python puro.

Publica os 6 estados do contrato (IDLE, BUSCA, NAVEGACAO, BUSCA_ARTEFATO, ARTEFATO_ENCONTRADO,
COLETA), mas por dentro há só 3 comportamentos:
  - procurar ......................... BUSCA (subestados VARREDURA, ESCOLHER_ALVO, VOLTAR_AO_ALVO,
                                        REPOSICIONAR)
    VARREDURA gira anotando as tags (e a classe que o YOLO vê junto de cada uma): uma volta inteira
    ou, num canto, só o arco voltado para o centro. ESCOLHER_ALVO dá nota a cada tag (pontos,
    distância e outras tags no caminho). Sem alvo, REPOSICIONAR vai ao próximo ponto de observação
    da arena e varre de novo lá. A posição na arena é estimada somando os comandos (sem encoders).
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
    odom: Optional[tuple] = None  # (v m/s, w rad/s) medidos (encoders/IMU); None = usa o comando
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
    def __init__(self, cfg, pose_inicial=None):
        self.cfg = cfg
        ci = cfg.get("inicio", {})
        self.lado = ci.get("lado_arena_m", 2.0)
        self.pose0 = tuple(pose_inicial) if pose_inicial is not None else (
            ci.get("x_m", 0.25), ci.get("y_m", 0.25), math.radians(ci.get("yaw_deg", 45.0)))
        self.pose = list(self.pose0)  # (x, y, yaw) estimada, no referencial do "inicio"
        self.varredura = None  # None = volta inteira; {"h1", "fase"} = arco do canto
        self.obs_alvo, self.i_obs = None, 0  # ponto de observação do REPOSICIONAR
        self.contorno = None  # ponto intermediário para passar ao lado de um objeto
        self.votos_classe = {}  # tag -> {classe: votos} (YOLO junto da tag)
        self.sentido_voltar = 1.0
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
            self.varredura = self._plano_varredura()
        self.giro_acum = self.andado = 0.0
        self.votos = {}
        self._registrar(motivo)

    def _mudar_sub(self, sub, motivo):
        self.sub, self.t_sub = sub, self.t
        if sub == "VARREDURA":
            self.t_varredura = self.t
            self.varredura = self._plano_varredura()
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
        x, y, yaw = self.pose
        for tag in p.tags:
            rumo = yaw - tag.angulo_rad  # ângulo + = à direita
            self.inventario[tag.id] = {"dist_m": tag.dist_m, "angulo_rad": tag.angulo_rad, "t": self.t,
                                       "x": x + tag.dist_m * math.cos(rumo), "y": y + tag.dist_m * math.sin(rumo)}
            if self.alvo is not None and tag.id == self._tag_alvo():
                self.t_visto_alvo, self.ult_ang_alvo = self.t, tag.angulo_rad
        # classe de cada tag pelo YOLO: a detecção vota na única tag que está no mesmo ângulo
        cy = self.cfg["yolo"]
        tol = math.radians(cy.get("ang_assoc_deg", 8))
        for a in p.artefatos:
            if a.conf < cy["conf_min"]:
                continue
            perto = [t for t in p.tags if t.id != self.id_descarga and t.dist_m <= cy.get("dist_assoc_m", 1.0)
                     and abs(t.angulo_rad - a.angulo_rad) <= tol]
            if len(perto) == 1:
                v = self.votos_classe.setdefault(perto[0].id, {})
                v[a.classe] = v.get(a.classe, 0) + 1

    def classes_vistas(self):
        """{tag: classe} com pelo menos n_assoc votos do YOLO."""
        n = self.cfg["yolo"].get("n_assoc", 3)
        out = {}
        for tag, v in self.votos_classe.items():
            classe, votos = max(v.items(), key=lambda kv: kv[1])
            if votos >= n:
                out[tag] = classe
        return out

    def _plano_varredura(self):
        """Num canto (perto de duas paredes), varre só o arco voltado para o centro da arena."""
        cb, ci = self.cfg["busca"], self.cfg.get("inicio", {})
        arco = math.radians(cb.get("arco_canto_deg", 0))
        r = ci.get("raio_canto_m", 0.45)
        x, y, _ = self.pose
        if not arco or arco >= self._volta_rad() or min(x, self.lado - x) >= r or min(y, self.lado - y) >= r:
            return None
        centro = math.atan2(self.lado / 2 - y, self.lado / 2 - x)
        return {"h1": centro - arco / 2, "arco": arco, "fase": 1}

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
    def _integrar_pose(self, p, dt):
        v, w = p.odom if p.odom is not None else self.ult_vel
        x, y, yaw = self.pose
        yaw = (yaw + w * dt + math.pi) % (2 * math.pi) - math.pi
        m = 0.08
        self.pose = [min(self.lado - m, max(m, x + v * math.cos(yaw) * dt)),
                     min(self.lado - m, max(m, y + v * math.sin(yaw) * dt)), yaw]

    def passo(self, p, arena, ev, dt):
        self.t += dt
        self._integrar_pose(p, dt)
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
            vel = self._girar_varredura(dt)
            if vel is not None:
                return vel
            if self.carregando:
                if cb["andar_se_nada_visto"]:
                    self._mudar_sub("REPOSICIONAR", "varreu sem ver a descarga: muda de lugar (plano B)")
                else:
                    self._mudar_sub("VARREDURA", "deu uma volta sem ver a descarga: gira de novo")
                    if not self.aviso_volta_dado:
                        self._avisar("Descarga não encontrada: confira o ID da tag no config")
                        self.aviso_volta_dado = True
                return 0.0, 0.0
            n = sum(1 for v in self.inventario.values() if v["t"] >= self.t_varredura)
            volta = "varreu o arco do canto" if self.varredura else "deu uma volta"
            self._mudar_sub("ESCOLHER_ALVO", f"{volta} vendo {n} tag(s)")

        if self.sub == "ESCOLHER_ALVO":
            excluidos = self._excluidos()
            # só volta ao que viu NESTA varredura: uma tag vista lá longe num ciclo anterior pode
            # estar fora do alcance daqui (o inventário antigo continua valendo para "ainda resta?")
            recentes = {k: v for k, v in self.inventario.items() if v["t"] >= self.t_varredura}
            alvo, nota = escolher_alvo(arena.manifest, self.cfg["pontos"], recentes, excluidos,
                                       self.cfg, so_vistas=True, classes=self.classes_vistas(), pose=self.pose)
            if alvo is not None:
                self.alvo = alvo
                if p.tag(alvo):
                    self._ir(NAVEGACAO, "SEGUINDO_TAG", f"alvo tag {alvo} (nota {nota:.1f}) já à vista")
                else:
                    self._mudar_sub("VOLTAR_AO_ALVO", f"alvo escolhido: tag {alvo} (nota {nota:.1f})")
                return 0.0, 0.0
            resta, _ = escolher_alvo(arena.manifest, self.cfg["pontos"], self.inventario, excluidos,
                                     self.cfg, so_vistas=False, classes=self.classes_vistas())
            if resta is None and arena.manifest:
                self.ocioso_por = "nenhum alvo restante"
                self._ir(IDLE, "", "nenhum alvo restante")
                self._avisar("Nenhum alvo restante")
            elif cb["andar_se_nada_visto"]:
                self._mudar_sub("REPOSICIONAR", "nenhuma tag elegível vista: muda de lugar (plano B)")
            else:
                self.ocioso_por = "nenhuma tag elegível vista"
                self._ir(IDLE, "", "nenhuma tag elegível vista e plano B desligado")
                self._avisar("Nenhuma tag elegível vista: reposicione o robô e aperte Menu (Autônomo)")
            return 0.0, 0.0

        if self.sub == "VOLTAR_AO_ALVO":
            if p.tag(self._tag_alvo()):
                self._ir(NAVEGACAO, "SEGUINDO_TAG", "tag do alvo à vista")
                return 0.0, 0.0
            if self.giro_acum == 0.0:  # o sentido é decidido uma vez: recalcular faria o robô oscilar
                recente = self.t - self.t_visto_alvo < cb["memoria_lado_s"]
                self.sentido_voltar = -1.0 if recente and self.ult_ang_alvo > 0 else 1.0
                onde = self.inventario.get(self._tag_alvo())
                if not recente and onde is not None and "x" in onde:  # lado mais curto até onde foi vista
                    x, y, yaw = self.pose
                    rel = (math.atan2(onde["y"] - y, onde["x"] - x) - yaw + math.pi) % (2 * math.pi) - math.pi
                    self.sentido_voltar = 1.0 if rel >= 0 else -1.0  # + = à esquerda
            w = self.sentido_voltar * cb["giro_rad_s"]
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

        if self.sub == "REPOSICIONAR" and cb.get("pontos_observacao"):
            return self._reposicionar(p, cb)

        if self.sub == "REPOSICIONAR":
            v, w = comp.andar_trecho(p.tags, cb)
            self.andado += abs(v) * dt
            if self.andado >= cb["trecho_m"] or v == 0.0:
                self._mudar_sub("VARREDURA", "andou um trecho (plano B)" if v else "tag perto à frente: parou o trecho")
                return 0.0, 0.0
            return v, w

        self._mudar_sub("VARREDURA", "início da BUSCA")
        return 0.0, 0.0

    def _girar_varredura(self, dt):
        """Velocidade da VARREDURA, ou None quando terminou (volta inteira ou arco do canto)."""
        cb = self.cfg["busca"]
        g = cb["giro_rad_s"]
        vz = self.varredura
        if vz is None:
            self.giro_acum += g * dt
            return comp.girar_procurando(g) if self.giro_acum < self._volta_rad() else None
        if vz["fase"] == 1:  # vira até a borda direita do arco
            erro = (vz["h1"] - self.pose[2] + math.pi) % (2 * math.pi) - math.pi
            if abs(erro) > 0.05:
                return comp.girar_procurando(math.copysign(g, erro))
            vz["fase"], self.giro_acum = 2, 0.0
        self.giro_acum += g * dt  # varre o arco da direita para a esquerda
        return comp.girar_procurando(g) if self.giro_acum < vz["arco"] else None

    def _reposicionar(self, p, cb):
        """Plano B: vai ao próximo ponto de observação (pose estimada), desviando das tags à frente,
        e varre de novo lá. Carregando, para assim que vê a descarga."""
        if self.carregando and p.tag(self.id_descarga):
            self.obs_alvo = None
            self._ir(NAVEGACAO, "SEGUINDO_TAG", "tag da descarga à vista")
            return 0.0, 0.0
        x, y, yaw = self.pose
        pontos = cb["pontos_observacao"]
        if self.obs_alvo is None:
            for k in range(len(pontos)):
                px, py = pontos[(self.i_obs + k) % len(pontos)]
                if math.hypot(px - x, py - y) > 0.3:
                    self.obs_alvo, self.i_obs = (px, py), (self.i_obs + k + 1) % len(pontos)
                    break
            else:
                self.obs_alvo, self.i_obs = tuple(pontos[self.i_obs]), (self.i_obs + 1) % len(pontos)
            self._registrar(f"indo ao ponto de observação ({self.obs_alvo[0]:.2f}, {self.obs_alvo[1]:.2f})")
        gx, gy = self.obs_alvo
        d = math.hypot(gx - x, gy - y)
        chegou = cb.get("chegou_m", 0.12)
        if d < chegou or self.t - self.t_sub > cb.get("tempo_max_reposicionar_s", 20):
            motivo = "chegou ao ponto de observação" if d < chegou else "tempo esgotado indo ao ponto"
            self.obs_alvo = self.contorno = None
            self._mudar_sub("VARREDURA", f"{motivo}: varre de novo")
            return 0.0, 0.0
        obst = self._obstaculos_xy(p)
        vistos_xy = self._obstaculos_xy(p, so_vistos=True)  # a memória erra com a pose: só o que está à vista
        # contorno: um objeto perto e no caminho vira um ponto intermediário ao lado dele; o lado
        # escolhido vale até chegar lá (decidir a cada passo faria o robô oscilar parado)
        if self.contorno is not None and math.hypot(self.contorno[0] - x, self.contorno[1] - y) < 0.10:
            self.contorno = None
        if self.contorno is None:
            ux, uy = (gx - x) / d, (gy - y) / d
            perto = []
            for ox, oy in vistos_xy:
                ao_longo = (ox - x) * ux + (oy - y) * uy
                lat = -(ox - x) * uy + (oy - y) * ux  # + = à esquerda do caminho
                if 0.0 < ao_longo < min(d, 0.6) and abs(lat) < 0.22:
                    perto.append((ao_longo, lat, ox, oy))
            if perto:
                _, lat, ox, oy = min(perto)
                lado = -1.0 if lat > 0 else 1.0  # objeto à esquerda do caminho: passa pela direita
                m = self.lado
                cx, cy = ox - lado * uy * 0.32, oy + lado * ux * 0.32
                if not (0.15 < cx < m - 0.15 and 0.15 < cy < m - 0.15):  # do outro lado se cair na parede
                    cx, cy = ox + lado * uy * 0.32, oy - lado * ux * 0.32
                self.contorno = (cx, cy)
                self._registrar(f"objeto no caminho: contorna por ({cx:.2f}, {cy:.2f})")
        alvo = self.contorno or (gx, gy)
        da = math.hypot(alvo[0] - x, alvo[1] - y)
        ang = -((math.atan2(alvo[1] - y, alvo[0] - x) - yaw + math.pi) % (2 * math.pi) - math.pi)  # + = à direita
        vistas = [t for t in p.tags if t.id != self.id_descarga]
        v, w = comp.ir_ate_tag(TagVista(-1, da, ang), vistas, self.cfg["navegacao"], 0.0)
        for ox, oy in obst:  # nunca empurra um objeto: colado à frente, só gira para longe dele
            do = math.hypot(ox - x, oy - y)
            ao = -((math.atan2(oy - y, ox - x) - yaw + math.pi) % (2 * math.pi) - math.pi)
            if do < 0.20 and abs(ao) < math.radians(30):
                v = 0.0
                w = math.copysign(max(abs(w), 0.5), -ao if ao else w or 1.0)
        return v, w

    def _obstaculos_xy(self, p, so_vistos=False):
        """(x, y) dos objetos à vista e dos vistos há pouco (até 30 s), pela pose estimada. Concluídos e o
        carregado não estão mais onde foram vistos; os que falharam continuam lá."""
        x, y, yaw = self.pose
        out, vistos = [], set()
        for t in p.tags:
            if t.id == self.id_descarga:
                continue
            vistos.add(t.id)
            r = yaw - t.angulo_rad
            out.append((x + t.dist_m * math.cos(r), y + t.dist_m * math.sin(r)))
        if so_vistos:
            return out
        fora = self._excluidos() - set(self.falhas)
        for tid, inf in self.inventario.items():
            if tid in vistos or tid in fora or tid == self.id_descarga or "x" not in inf or self.t - inf["t"] > 30:
                continue
            out.append((inf["x"], inf["y"]))
        return out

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
