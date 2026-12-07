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
