"""Botão 'Seguir AprilTag': para que lado o carrinho vira e quando anda/para."""
import math

import pytest

from autonomia.comportamentos import seguir_tag
from autonomia.fsm import TagVista, carregar_config


@pytest.fixture
def cfg():
    c = carregar_config()
    return c["navegacao"], c["seguir_tag"]


def test_tag_a_direita_vira_para_a_direita(cfg):
    v, w = seguir_tag(TagVista(1, 1.0, math.radians(15)), *cfg)
    assert w < 0  # contrato: angular + = girar à esquerda


def test_tag_a_esquerda_vira_para_a_esquerda(cfg):
    v, w = seguir_tag(TagVista(1, 1.0, math.radians(-15)), *cfg)
    assert w > 0


def test_tag_de_frente_anda_reto(cfg):
    v, w = seguir_tag(TagVista(1, 1.0, math.radians(1)), *cfg)
    assert v > 0 and w == 0


def test_tag_muito_torta_gira_sem_andar(cfg):
    v, w = seguir_tag(TagVista(1, 1.0, math.radians(40)), *cfg)
    assert v == 0 and w < 0


def test_para_na_distancia(cfg):
    nav, seg = cfg
    v, w = seguir_tag(TagVista(1, seg["dist_parada_m"] - 0.01, 0.0), nav, seg)
    assert v == 0 and w == 0


def test_respeita_velocidades_maximas(cfg):
    nav, seg = cfg
    v, w = seguir_tag(TagVista(1, 3.0, math.radians(20)), nav, seg)
    assert 0 <= v <= seg["v_max_m_s"] and abs(w) <= seg["w_max_rad_s"]



def test_pid_gira_para_o_lado_da_tag_e_suave(cfg):
    from autonomia.comportamentos import PID, aproximar_pid
    _, seg = cfg
    pa, pd = PID(**seg["pid_angulo"]), PID(**seg["pid_distancia"])
    v, w, chegou = aproximar_pid(TagVista(1, 1.0, math.radians(10)), pa, pd, seg, 0.05)
    assert w < 0 and v > 0 and not chegou  # tag à direita: gira à direita e ainda anda
    pa.zerar(); pd.zerar()
    v2, w2, _ = aproximar_pid(TagVista(1, 1.0, math.radians(2)), pa, pd, seg, 0.05)
    assert abs(w2) < abs(w)  # erro menor -> giro menor (contínuo, não liga/desliga)
    pa.zerar(); pd.zerar()
    v3, _, _ = aproximar_pid(TagVista(1, 1.0, math.radians(29)), pa, pd, seg, 0.05)
    assert 0 <= v3 < v2  # mais torto -> anda menos


def test_pid_para_na_distancia(cfg):
    from autonomia.comportamentos import PID, aproximar_pid
    _, seg = cfg
    v, w, chegou = aproximar_pid(TagVista(1, seg["dist_parada_m"] - 0.01, 0.1),
                                 PID(**seg["pid_angulo"]), PID(**seg["pid_distancia"]), seg, 0.05)
    assert chegou and v == 0 and w == 0


def test_forca_rodas_minimo_por_roda_e_tetos():
    from autonomia.comportamentos import forca_rodas
    lin, ang = forca_rodas(0.01, 0.0, 0.3, 0.45, 0.18)  # quase parado: as duas rodas no mínimo
    assert abs(lin - 0.18) < 1e-9 and abs(ang) < 1e-9
    lin, ang = forca_rodas(1.0, 0.0, 0.3, 0.45, 0.18)  # reto no máximo: teto linear
    assert abs(lin - 0.3) < 1e-9
    lin, ang = forca_rodas(0.0, 1.0, 0.3, 0.45, 0.18)  # giro no lugar no máximo: teto angular
    assert abs(lin) < 1e-9 and abs(ang - 0.45) < 1e-9
    assert forca_rodas(0.0, 0.0, 0.3, 0.45, 0.18) == (0.0, 0.0)


def test_busca_gira_em_passos_depois_anda_e_desvia(cfg):
    from autonomia.comportamentos import Busca
    _, seg = cfg
    b = seg["busca"]
    busca = Busca(b)
    lin, ang, _ = busca.passo(0.0, 1.0, [])
    assert lin == 0 and ang > 0  # começa girando para o lado pedido
    lin, ang, _ = busca.passo(b["girar_s"] + 0.01, 1.0, [])
    assert lin == 0 and ang == 0  # pausa para olhar
    t = 0.0
    for _ in range(b["passos_volta"]):  # completa a volta
        t += b["girar_s"] + b["parar_s"] + 0.001
        busca.passo(t, 1.0, [])
    lin, ang, _ = busca.passo(t + 0.1, 1.0, [])
    assert busca.fase == "andar" and lin > 0 and abs(ang) <= b["curva_frac"] + 1e-9  # anda em curva suave
    lin, ang, _ = busca.passo(t + 0.2, 1.0, [(0.55, 0.95)])  # artefato logo à frente, um pouco à direita
    assert lin == 0 and ang > 0  # não avança: gira para a esquerda
    lin, ang, _ = busca.passo(t + 0.3, 1.0, [(0.40, 0.65)])  # artefato chegando, à esquerda
    assert lin > 0 and ang < 0  # segue andando e puxa para a direita



def test_busca_depois_de_andar_olha_em_volta_mais_curto(cfg):
    from autonomia.comportamentos import Busca
    _, seg = cfg
    b = seg["busca"]
    busca = Busca(b)
    busca.fase, busca.t0 = "andar", 0.0
    busca.passo(b["andar_s"] + 0.01, 1.0, [])  # fim do trecho
    assert busca.fase == "girar" and busca.trechos == 1
    _, ang, motivo = busca.passo(b["andar_s"] + 0.02, 1.0, [])
    assert ang < 0 and f"/{b['passos_parcial']}" in motivo  # volta parcial, para o outro lado
    assert b["girar_s"] * b["passos_volta"] < 10  # a primeira volta não demora (passos pequenos e rápidos)



def test_pid_distancia_anda_mais_longe_mais_rapido(cfg):
    from autonomia.comportamentos import PID, aproximar_pid
    _, seg = cfg
    v_perto, _, _ = aproximar_pid(TagVista(1, seg["dist_parada_m"] + 0.05, 0.0),
                                  PID(**seg["pid_angulo"]), PID(**seg["pid_distancia"]), seg, 0.05)
    v_longe, _, _ = aproximar_pid(TagVista(1, 1.5, 0.0), PID(**seg["pid_angulo"]), PID(**seg["pid_distancia"]), seg, 0.05)
    assert 0 < v_perto < v_longe <= seg["v_max_m_s"]


def test_pid_quase_de_frente_nao_gira(cfg):
    from autonomia.comportamentos import PID, aproximar_pid
    _, seg = cfg
    v, w, _ = aproximar_pid(TagVista(1, 1.0, math.radians(seg["ang_morto_deg"] - 1)),
                            PID(**seg["pid_angulo"]), PID(**seg["pid_distancia"]), seg, 0.05)
    assert w == 0 and v > 0  # dentro da faixa morta: só anda reto
