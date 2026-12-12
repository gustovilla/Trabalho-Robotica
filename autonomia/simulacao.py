"""Arena simulada de 2 x 2 m para testar a FSM sem robô (pytest e interface com --autonomia sim).

  - 8 artefatos, cada um com uma AprilTag (ids 1..8), e a tag da descarga num canto (id do config);
  - robô com cinemática de uniciclo (com um pequeno atraso de resposta), preso dentro da arena;
  - câmera falsa na frente do robô: campo de visão ~62° (Pi Camera v2), alcance 1,5 m, ruído e
    quadros perdidos;
  - YOLO falso: a classe certa do artefato à frente, com confiança ruidosa;
  - manifest gerado (tag -> artefato, status) e marcar_descarga() para o status unloaded;
  - conta os artefatos "derrubados": a frente do robô a menos de 5 cm de um deles.

Coordenadas: x para a direita, y para cima, yaw em rad a partir do eixo x (mesmas do mapa da
interface). O robô começa no canto (0, 0), na pose do "inicio" do config (o mesmo referencial que a
FSM usa para a pose estimada); a descarga fica no canto (2, 0). com_manifest=False simula um
arena/state sem a lista tag -> artefato (a FSM tem de descobrir a classe pelo YOLO).
"""
import math
import random
from dataclasses import dataclass

from .fsm import Arena, ArtefatoVisto, Percepcao, TagVista

LADO = 2.0
FOV = math.radians(62.2)
ALCANCE = 1.5
ALCANCE_YOLO = 0.9
L_CAMERA = 0.08  # câmera na frente do robô, a 8 cm do centro
DIST_DERRUBA = 0.05
MARGEM_PAREDE = 0.10

# (tag, classe, x, y): espaçados >= 0,45 m para o robô passar entre eles
LAYOUT_PADRAO = (
    (1, "placa_oval_furada", 0.45, 0.95),
    (2, "pino_haste_base", 0.45, 1.55),
    (3, "anel_haste_base", 0.95, 0.65),
    (4, "corpo_estreitado", 0.95, 1.25),
    (5, "icosaedro_d20", 1.00, 1.75),
    (6, "anel_com_base", 1.50, 0.40),
    (7, "pino_haste_base", 1.50, 1.00),
    (8, "anel_com_base", 1.55, 1.60),
)


@dataclass
class ArtefatoSim:
    tag: int
    classe: str
    x: float
    y: float
    status: str = "no_chao"  # no_chao | carregado | descarregado | derrubado


class MundoSimulado:
    def __init__(self, cfg, semente=0, layout=LAYOUT_PADRAO, pose=None,
                 descarga=(1.90, 0.10), ruido=True, duracao_s=240.0, com_manifest=True,
                 escala_cmd=(1.0, 1.0)):
        if pose is None:
            ci = cfg.get("inicio", {})
            pose = (ci.get("x_m", 0.25), ci.get("y_m", 0.25), math.radians(ci.get("yaw_deg", 45.0)))
        self.com_manifest = com_manifest
        self.escala_cmd = escala_cmd  # robô real: anda/gira só uma fração do comando (erro da pose estimada)
        self.rng = random.Random(semente)
        self.id_descarga = cfg["tags"]["id_descarga"]
        self.artefatos = [ArtefatoSim(*a) for a in layout]
        self.descarga = descarga
        self.x, self.y, self.yaw = pose
        self.v = self.w = 0.0
        self.t = 0.0
        self.duracao_s = duracao_s
        self.ruido = ruido
        self.prob_perda = 0.05 if ruido else 0.0
        self.derrubados = []
        self.rodando = True

    # ------------------------------------------------------------------ geometria
    def frente(self):
        return self.x + L_CAMERA * math.cos(self.yaw), self.y + L_CAMERA * math.sin(self.yaw)

    def _relativo(self, px, py):
        """Distância e ângulo (+ = à direita) de um ponto visto pela câmera."""
        cx, cy = self.frente()
        dx, dy = px - cx, py - cy
        f = dx * math.cos(self.yaw) + dy * math.sin(self.yaw)
        e = -dx * math.sin(self.yaw) + dy * math.cos(self.yaw)  # + = à esquerda
        return math.hypot(dx, dy), math.atan2(-e, f), f

    def _pontos_com_tag(self):
        yield self.id_descarga, self.descarga
        for a in self.artefatos:
            if a.status == "no_chao":
                yield a.tag, (a.x, a.y)

    # ------------------------------------------------------------------ sensores
    def perceber(self):
        g = self.rng.gauss if self.ruido else (lambda m, s: m)
        tags, arts = [], []
        for ident, (px, py) in self._pontos_com_tag():
            d, ang, f = self._relativo(px, py)
            if f <= 0 or abs(ang) > FOV / 2 or d > ALCANCE or d < 0.04:
                continue
            if self.rng.random() < self.prob_perda:
                continue
            tags.append(TagVista(ident, max(0.03, d * (1 + g(0, 0.01)) + g(0, 0.003)), ang + g(0, math.radians(0.5))))
        for a in self.artefatos:
            if a.status != "no_chao":
                continue
            d, ang, f = self._relativo(a.x, a.y)
            if f <= 0 or abs(ang) > FOV / 2 or d > ALCANCE_YOLO or self.rng.random() < 2 * self.prob_perda:
                continue
            conf = min(0.99, max(0.2, g(0.80, 0.08)))
            larg = min(1.0, 0.06 / max(d, 0.03) * 0.8)  # artefato de ~6 cm numa imagem de ~62°
            arts.append(ArtefatoVisto(a.classe, round(conf, 2), ang + g(0, math.radians(1)), round(larg, 3)))
        return Percepcao(t=self.t, tags=tags, artefatos=arts)

    def manifest(self):
        status = {"no_chao": "pending", "carregado": "pending", "descarregado": "unloaded", "derrubado": "removed"}
        return {a.tag: {"artefato": a.classe, "status": status[a.status]} for a in self.artefatos}

    def arena(self):
        return Arena(rodando=self.rodando and self.t < self.duracao_s,
                     manifest=self.manifest() if self.com_manifest else {},
                     restante_s=max(0.0, self.duracao_s - self.t))

    # ------------------------------------------------------------------ dinâmica
    def passo(self, vel, dt):
        """Avança dt segundos com o comando vel = (v m/s, w rad/s) (None = parado)."""
        v_cmd, w_cmd = vel if vel is not None else (0.0, 0.0)
        v_cmd, w_cmd = v_cmd * self.escala_cmd[0], w_cmd * self.escala_cmd[1]
        a = min(1.0, dt / 0.1)  # resposta de primeira ordem, ~0,1 s
        self.v += (v_cmd - self.v) * a
        self.w += (w_cmd - self.w) * a
        self.yaw = (self.yaw + self.w * dt + math.pi) % (2 * math.pi) - math.pi
        self.x = min(LADO - MARGEM_PAREDE, max(MARGEM_PAREDE, self.x + self.v * math.cos(self.yaw) * dt))
        self.y = min(LADO - MARGEM_PAREDE, max(MARGEM_PAREDE, self.y + self.v * math.sin(self.yaw) * dt))
        self.t += dt
        fx, fy = self.frente()
        for art in self.artefatos:
            if art.status == "no_chao" and math.hypot(art.x - fx, art.y - fy) < DIST_DERRUBA:
                art.status = "derrubado"
                self.derrubados.append(art.tag)

    def aplicar(self, saida):
        """Efeitos no mundo do que a FSM decidiu (pegar o artefato, descarregar)."""
        if saida.acao is None:
            return
        acao, tag = saida.acao
        art = next((a for a in self.artefatos if a.tag == tag), None)
        if art is None:
            return
        if acao == "pegou" and art.status == "no_chao":
            art.status = "carregado"
        elif acao == "descarregou":
            self.marcar_descarga(tag)

    def marcar_descarga(self, tag):
        for a in self.artefatos:
            if a.tag == tag:
                a.status = "descarregado"
                a.x, a.y = self.descarga[0] - 0.15 - 0.03 * len(self.descarregados()), self.descarga[1] + 0.05

    def descarregados(self):
        return [a.tag for a in self.artefatos if a.status == "descarregado"]

    # ------------------------------------------------------------------ interface
    def estado(self):
        return {"pose": {"x_m": round(self.x, 3), "y_m": round(self.y, 3), "yaw_deg": round(math.degrees(self.yaw), 1)},
                "artefatos": [{"tag": a.tag, "classe": a.classe, "x": round(a.x, 3), "y": round(a.y, 3),
                               "status": a.status} for a in self.artefatos],
                "descarga": {"tag": self.id_descarga, "x": self.descarga[0], "y": self.descarga[1]},
                "derrubados": list(self.derrubados), "t": round(self.t, 1),
                "restante_s": round(max(0.0, self.duracao_s - self.t), 1)}
