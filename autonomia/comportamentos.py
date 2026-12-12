"""Controles reativos simples da autonomia, todos com saturação.

Convenções (as mesmas do contrato e da visão):
  - velocidade = (v, w): v em m/s (+ = frente), w em rad/s (+ = girar à esquerda);
  - ângulo de uma tag = rad, + = à DIREITA do eixo da câmera (atan2(x, z) da pose da AprilTag).
Por isso, para virar em direção a uma tag, w = -k * ângulo.
"""
import math


def saturar(x, limite):
    return max(-limite, min(limite, x))


def girar_procurando(w):
    """Gira no lugar com velocidade angular w (rad/s)."""
    return 0.0, w


def andar_trecho(tags, cfg_busca):
    """Plano B da BUSCA: anda reto devagar; para se houver uma tag perto à frente."""
    for t in tags:
        if t.dist_m < 0.30 and abs(t.angulo_rad) < math.radians(30):
            return 0.0, 0.0
    return cfg_busca["v_trecho_m_s"], 0.0


def ir_ate_tag(tag, obstaculos, c, dist_final):
    """NAVEGACAO: P no ângulo e velocidade que cai com a distância até dist_final.

    obstaculos: outras tags à vista (outros artefatos). As que estão no caminho, mais perto que o
    alvo, empurram o robô para o lado até a folga lateral desejada.
    """
    ang = tag.angulo_rad
    w = -c["k_ang"] * ang
    v = min(c["v_max_m_s"], max(c["v_min_m_s"], c["k_v"] * (tag.dist_m - dist_final)))
    if abs(ang) > math.radians(c["ang_parar_avanco_deg"]):
        v = 0.0  # muito torto: só gira
    else:
        v *= math.cos(ang)

    d = c["desvio"]
    for o in obstaculos:
        if o.dist_m > d["raio_m"] or o.dist_m >= tag.dist_m - 0.05:
            continue
        lateral = o.dist_m * math.sin(o.angulo_rad)  # + = obstáculo à direita
        if abs(lateral) >= d["folga_m"]:
            continue
        if abs(lateral) < 0.02:
            lado = 1.0 if ang <= 0 else -1.0  # bem à frente: passa pelo lado do alvo
        else:
            lado = 1.0 if lateral > 0 else -1.0  # obstáculo à direita -> gira à esquerda
        forca = (d["folga_m"] - abs(lateral)) / d["folga_m"] * (1.2 - o.dist_m / d["raio_m"])
        w += lado * d["k"] * forca
        v *= 0.6
    return v, saturar(w, c["w_max_rad_s"])


def reencontrar(ult_ang, c):
    """Tag sumiu há pouco: gira devagar para o lado em que ela foi vista pela última vez."""
    if abs(ult_ang) < math.radians(3):
        return 0.0, 0.0
    return 0.0, -math.copysign(c["giro_reencontrar_rad_s"], ult_ang)


def alinhar(ang, c):
    """BUSCA_ARTEFATO/ALINHANDO: só gira, devagar."""
    return 0.0, saturar(-2 * c["k_ang"] * ang, c["w_max_rad_s"])


def aproximar(erro_m, ang, c):
    """BUSCA_ARTEFATO/AVANCANDO: P na distância até a parada e P no ângulo, devagar."""
    v = min(c["v_max_m_s"], max(c["v_min_m_s"], c["k_d"] * erro_m))
    return v, saturar(-c["k_ang"] * ang, c["w_max_rad_s"])


def recuar(ang, c):
    """BUSCA_ARTEFATO/RECUANDO: perto demais, dá ré devagar mantendo o alinhamento."""
    return -c["v_recuo_m_s"], saturar(-c["k_ang"] * ang, c["w_max_rad_s"])


def seguir_tag(tag, c_nav, c_seguir):
    """Botão 'Seguir AprilTag': vira para o lado da tag (à direita -> w < 0, à esquerda -> w > 0) e
    anda reto até ela, parando a c_seguir["dist_parada_m"]. Usa o mesmo controle da NAVEGACAO, com
    as velocidades máximas de c_seguir (mais baixas)."""
    c = dict(c_nav, v_max_m_s=c_seguir["v_max_m_s"], w_max_rad_s=c_seguir["w_max_rad_s"],
             v_min_m_s=min(c_nav["v_min_m_s"], c_seguir["v_max_m_s"]))
    v, w = ir_ate_tag(tag, [], c, c_seguir["dist_parada_m"])
    if tag.dist_m <= c_seguir["dist_parada_m"]:
        v = 0.0  # chegou: só termina de alinhar
    if abs(tag.angulo_rad) < math.radians(c_seguir["ang_reto_deg"]):
        w = 0.0  # já está de frente: segue reto
    return v, w



class PID:
    """PID com integral limitada e derivada filtrada (o vídeo chega com atraso e ruído)."""

    def __init__(self, kp, ki=0.0, kd=0.0, i_max=1.0, d_alpha=0.5):
        self.kp, self.ki, self.kd, self.i_max, self.d_alpha = kp, ki, kd, i_max, d_alpha
        self.zerar()

    def zerar(self):
        self.i, self.d, self.e_ant = 0.0, 0.0, None

    def passo(self, erro, dt):
        if dt > 0:
            self.i = max(-self.i_max, min(self.i_max, self.i + erro * dt))
            if self.e_ant is not None:
                self.d = self.d_alpha * (erro - self.e_ant) / dt + (1 - self.d_alpha) * self.d
        self.e_ant = erro
        return self.kp * erro + self.ki * self.i + self.kd * self.d


def aproximar_pid(tag, pid_ang, pid_dist, c, dt):
    """Aproximação com dois PIDs: um no ângulo da tag (giro w) e um na distância que falta (avanço v).
    Muito torto (ang_parar_avanco_deg), não avança: só alinha. Devolve (v m/s, w rad/s, chegou)."""
    ang = tag.angulo_rad  # + = tag à direita -> girar à direita (w < 0)
    falta = tag.dist_m - c["dist_parada_m"]
    if falta <= 0:
        return 0.0, 0.0, True
    if abs(ang) < math.radians(c.get("ang_morto_deg", 0.0)):
        pid_ang.zerar()
        w = 0.0  # praticamente de frente: só anda (evita o zigue-zague com o atraso do vídeo)
    else:
        w = max(-c["w_max_rad_s"], min(c["w_max_rad_s"], pid_ang.passo(-ang, dt)))
    v = max(0.0, min(c["v_max_m_s"], pid_dist.passo(falta, dt)))
    v *= max(0.0, 1.0 - abs(ang) / math.radians(c["ang_parar_avanco_deg"]))
    return v, w, False


def forca_rodas(lin_n, ang_n, teto_lin, teto_ang, pwm_min):
    """Frações normalizadas (-1..1) -> frações de PWM para o Pi (linear, angular).

    linear vai até teto_lin e angular até teto_ang. Cada RODA que deve girar recebe pelo menos
    pwm_min (abaixo disso o motor não vence o atrito); o Pi faz esq = lin - ang, dir = lin + ang.
    """
    lin = max(-1.0, min(1.0, lin_n)) * teto_lin
    ang = max(-1.0, min(1.0, ang_n)) * teto_ang
    rodas = []
    for x in (lin - ang, lin + ang):
        if abs(x) < 1e-3:
            rodas.append(0.0)
        else:
            rodas.append(math.copysign(max(abs(x), pwm_min), x))
    esq, dir_ = rodas
    return (esq + dir_) / 2, (dir_ - esq) / 2


class Busca:
    """Procura de tags, sem ficar parado à toa:
      1. primeira volta: gira girar_s e para só parar_s (o tempo de a câmera pegar um quadro nítido),
         passos_volta vezes;
      2. nada? anda andar_s em curva suave (curva_frac, o lado alterna a cada trecho), desviando dos
         artefatos que o YOLO vê perto;
      3. olha em volta com uma volta parcial (passos_parcial passos, alternando o lado) e volta ao 2.
    passo() devolve frações normalizadas (linear, angular, motivo)."""

    def __init__(self, c):
        self.c = c
        self.zerar()

    def zerar(self):
        self.fase, self.t0, self.passos, self.trechos = "girar", None, 0, 0

    def passo(self, agora, lado, obstaculos):
        """lado: +1 gira à esquerda, -1 à direita. obstaculos: [(cx 0..1, base 0..1)] do YOLO."""
        c = self.c
        if self.t0 is None:
            self.t0 = agora
        t = agora - self.t0
        if self.fase == "girar":
            total = c["passos_volta"] if self.trechos == 0 else c["passos_parcial"]
            lado_giro = lado if self.trechos % 2 == 0 else -lado  # voltas parciais alternam o lado
            ciclo = c["girar_s"] + c["parar_s"]
            if t >= ciclo:
                self.t0, self.passos, t = agora, self.passos + 1, 0.0
                if self.passos >= total:
                    self.fase, self.passos = "andar", 0
                    return c["andar_frac"], 0.0, "busca: nada à vista; andando"
            if t < c["girar_s"]:
                return 0.0, lado_giro * c["giro_frac"], f"busca: girando ({self.passos + 1}/{total})"
            return 0.0, 0.0, f"busca: olhando ({self.passos + 1}/{total})"
        # andar (em curva suave)
        if t >= c["andar_s"]:
            self.fase, self.t0, self.trechos = "girar", agora, self.trechos + 1
            return 0.0, 0.0, "busca: trecho andado; olhando em volta"
        perto = [(cx, b) for cx, b in obstaculos if b >= c["perto_base"] and abs(cx - 0.5) < c["faixa_cx"]]
        if perto:
            cx = sum(o[0] for o in perto) / len(perto)
            # artefato logo à frente: gira para o lado oposto, sem avançar
            return 0.0, (c["giro_frac"] if cx >= 0.5 else -c["giro_frac"]), "busca: artefato à frente, desviando"
        ang = c.get("curva_frac", 0.0) * (1 if self.trechos % 2 == 0 else -1)
        quase = [(cx, b) for cx, b in obstaculos if b >= c["perto_base"] * 0.75 and abs(cx - 0.5) < c["faixa_cx"] * 1.5]
        if quase:
            cx = sum(o[0] for o in quase) / len(quase)
            ang = c["desvio_frac"] if cx >= 0.5 else -c["desvio_frac"]  # à direita -> puxa à esquerda
        return c["andar_frac"], ang, "busca: andando" + (" (desviando de artefato)" if quase else "")
