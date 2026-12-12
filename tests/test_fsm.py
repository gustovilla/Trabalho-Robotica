"""Testes da máquina de estados da autonomia, na arena simulada (sem rede, sem câmera).

Rodar da raiz do projeto:  .venv-base\\Scripts\\python.exe -m pytest tests -q
"""
import math

import pytest

from autonomia.alvo import escolher_alvo
from autonomia.fsm import (ARTEFATO_ENCONTRADO, BUSCA, BUSCA_ARTEFATO, COLETA, DESCARGA, IDLE, NAVEGACAO,
                           Arena, ArtefatoVisto, Eventos, MaquinaEstados, Percepcao, TagVista, carregar_config)
from autonomia.simulacao import MundoSimulado

DT = 0.05


@pytest.fixture
def cfg():
    return carregar_config()


class Rodada:
    """Liga FSM e mundo simulado; um operador falso aperta Y depois de `espera_y` s na COLETA."""

    def __init__(self, cfg, semente=0, espera_y=1.0, **kw_mundo):
        self.cfg = cfg
        self.mundo = MundoSimulado(cfg, semente=semente, **kw_mundo)
        # a FSM começa sabendo a pose verdadeira (no robô real, a do "inicio" do config)
        self.fsm = MaquinaEstados(cfg, pose_inicial=(self.mundo.x, self.mundo.y, self.mundo.yaw))
        self.espera_y = espera_y
        self.saidas = []
        self.estados = []  # sequência de estados sem repetição
        self.t_coleta = None
        self.pedido = "AUTONOMO"
        self.stop = False
        self.joystick = None

    def passo(self, y=False, modo=None):
        ev = Eventos(modo_pedido=modo or self.pedido, stop=self.stop, y=y)
        self.pedido = None
        s = self.fsm.passo(self.mundo.perceber(), self.mundo.arena(), ev, DT)
        self.mundo.aplicar(s)
        self.mundo.passo(s.vel if s.vel is not None else self.joystick, DT)
        self.saidas.append(s)
        if not self.estados or self.estados[-1] != s.estado:
            self.estados.append(s.estado)
        return s

    def rodar(self, segundos, ate=None, operador=True):
        for _ in range(int(segundos / DT)):
            y = False
            if operador and self.fsm.estado == COLETA:
                self.t_coleta = self.t_coleta if self.t_coleta is not None else self.mundo.t
                if self.mundo.t - self.t_coleta >= self.espera_y:
                    y, self.t_coleta = True, None
            else:
                self.t_coleta = None
            s = self.passo(y=y)
            if ate is not None and ate(s):
                return s
        return self.saidas[-1]


def sub_sequencia(seq, sub):
    it = iter(seq)
    return all(x in it for x in sub)


# ------------------------------------------------------------------------- 1. ciclo completo
def test_ciclo_completo_ate_a_descarga_e_volta_a_busca(cfg):
    r = Rodada(cfg)
    r.rodar(150, ate=lambda s: s.acao is not None and s.acao[0] == "descarregou")
    assert r.saidas[-1].acao is not None and r.saidas[-1].acao[0] == "descarregou", r.fsm.historico[-8:]
    assert r.saidas[-1].estado == BUSCA
    assert r.fsm.historico[0][3] == "modo AUTONOMO e rodada RUNNING"  # IDLE -> BUSCA no primeiro passo
    assert sub_sequencia(r.estados, [BUSCA, NAVEGACAO, BUSCA_ARTEFATO, ARTEFATO_ENCONTRADO, COLETA,
                                     BUSCA, NAVEGACAO, COLETA, BUSCA])
    assert r.mundo.derrubados == []
    assert len(r.mundo.descarregados()) == 1
    assert r.mundo.manifest()[r.mundo.descarregados()[0]]["status"] == "unloaded"
    assert sum(1 for s in r.saidas if s.deteccao) == 1
    assert sum(1 for s in r.saidas if s.braco == "recolher") == 2


@pytest.mark.parametrize("semente", [1, 2, 3])
def test_varios_ciclos_sem_derrubar(cfg, semente):
    r = Rodada(cfg, semente=semente)
    r.rodar(240)
    assert len(r.mundo.descarregados()) >= 3, r.fsm.historico[-10:]
    assert r.mundo.derrubados == []


def test_para_na_distancia_certa_do_artefato(cfg):
    r = Rodada(cfg, ruido=False)
    r.rodar(120, ate=lambda s: s.estado == ARTEFATO_ENCONTRADO)
    alvo = r.fsm.alvo
    art = next(a for a in r.mundo.artefatos if a.tag == alvo)
    fx, fy = r.mundo.frente()
    d = math.hypot(art.x - fx, art.y - fy)
    assert abs(d - cfg["distancias"]["dist_parada_m"]) <= cfg["distancias"]["tolerancia_parada_m"] + 0.01
    assert r.saidas[-1].vel == (0.0, 0.0)


# ------------------------------------------------------------------------- 2. alvo perdido
def test_alvo_perdido_volta_a_procurar(cfg):
    r = Rodada(cfg, ruido=False)
    r.rodar(60, ate=lambda s: s.estado == NAVEGACAO)
    assert r.fsm.estado == NAVEGACAO
    alvo = r.fsm.alvo
    # o alvo some do mundo (alguém tirou da arena): a câmera não o vê mais
    next(a for a in r.mundo.artefatos if a.tag == alvo).status = "carregado"
    r.rodar(10, ate=lambda s: s.estado == BUSCA)
    assert r.fsm.estado == BUSCA and r.fsm.sub == "VOLTAR_AO_ALVO"
    assert "sumiu" in r.fsm.motivo
    # depois de mais uma volta sem rever, conta uma falha e volta à VARREDURA
    r.rodar(15, ate=lambda s: s.sub == "VARREDURA")
    assert r.fsm.falhas.get(alvo) == 1 and r.fsm.alvo is None


def test_busca_artefato_tag_perdida_volta_a_navegacao(cfg):
    r = Rodada(cfg, ruido=False)
    r.rodar(120, ate=lambda s: s.estado == BUSCA_ARTEFATO)
    alvo = r.fsm.alvo
    next(a for a in r.mundo.artefatos if a.tag == alvo).status = "carregado"
    vels = []
    for _ in range(int(1.5 / DT)):
        vels.append(r.passo().vel)
        if r.fsm.estado == NAVEGACAO:
            break
    assert r.fsm.estado == NAVEGACAO
    assert all(v[0] <= 0 for v in vels if v)  # nunca avança às cegas


# ------------------------------------------------------------------------- 3 e 4. STOP e rodada
@pytest.mark.parametrize("estado_alvo", [BUSCA, NAVEGACAO, BUSCA_ARTEFATO, ARTEFATO_ENCONTRADO, COLETA])
def test_stop_em_qualquer_estado_vai_para_idle(cfg, estado_alvo):
    r = Rodada(cfg, espera_y=1e9)
    r.rodar(150, ate=lambda s: s.estado == estado_alvo)
    assert r.fsm.estado == estado_alvo
    r.stop = True
    s = r.passo()
    assert s.estado == IDLE and s.vel == (0.0, 0.0)
    for _ in range(20):
        s = r.passo()
        assert s.estado == IDLE and s.vel == (0.0, 0.0)
    # liberou a emergência: fica parado até o operador pedir AUTONOMO de novo
    r.stop = False
    for _ in range(10):
        assert r.passo().estado == IDLE
    assert r.passo(modo="AUTONOMO").estado == BUSCA


def test_rodada_fora_de_running_vai_para_idle(cfg):
    r = Rodada(cfg)
    r.rodar(60, ate=lambda s: s.estado == NAVEGACAO)
    r.mundo.rodando = False
    s = r.passo()
    assert s.estado == IDLE and s.vel == (0.0, 0.0)
    r.mundo.rodando = True
    assert r.passo().estado == BUSCA  # pedido AUTONOMO continua valendo


def test_idle_espera_running(cfg):
    r = Rodada(cfg)
    r.mundo.rodando = False
    for _ in range(20):
        assert r.passo().estado == IDLE
    r.mundo.rodando = True
    assert r.passo().estado == BUSCA


# ------------------------------------------------------------------------- 5. invariante do modo
def test_nunca_manual_em_navegacao_sem_pedido(cfg):
    r = Rodada(cfg)
    r.rodar(240)
    for s in r.saidas:
        if s.estado in (NAVEGACAO, BUSCA_ARTEFATO):
            assert s.modo == "AUTONOMO"
        if s.estado == COLETA:
            assert s.modo == "MANUAL"


def test_manual_pedido_pausa_e_volta_com_mesmo_alvo(cfg):
    r = Rodada(cfg)
    r.rodar(60, ate=lambda s: s.estado == NAVEGACAO)
    alvo = r.fsm.alvo
    s = r.passo(modo="MANUAL")
    assert s.modo == "MANUAL" and s.vel is None and s.estado == NAVEGACAO  # reporta com fidelidade
    for _ in range(10):
        assert r.passo().vel is None
    s = r.passo(modo="AUTONOMO")
    assert s.modo == "AUTONOMO" and s.estado in (BUSCA, NAVEGACAO) and r.fsm.alvo == alvo


# ------------------------------------------------------------------------- 6. detection
def test_detection_uma_vez_e_acima_de_conf_min(cfg):
    r = Rodada(cfg)
    r.rodar(240)
    dets = [s.deteccao for s in r.saidas if s.deteccao]
    assert dets
    assert len({d["tag"] for d in dets}) == len(dets)
    assert all(d["conf"] >= cfg["yolo"]["conf_min"] for d in dets)
    # a classe publicada é a do artefato daquela tag
    classes = {a.tag: a.classe for a in r.mundo.artefatos}
    assert all(classes[d["tag"]] == d["classe"] for d in dets)


def test_detection_nao_sai_com_conf_baixa(cfg):
    fsm = MaquinaEstados(cfg)
    fsm.estado, fsm.alvo, fsm.pedido = ARTEFATO_ENCONTRADO, 3, "AUTONOMO"
    baixa = Percepcao(tags=[TagVista(3, 0.18, 0.0)], artefatos=[ArtefatoVisto("anel_haste_base", 0.5, 0.0)])
    saidas = [fsm.passo(baixa, Arena(), Eventos(), DT) for _ in range(int(5 / DT))]
    assert not any(s.deteccao for s in saidas)
    assert fsm.estado == COLETA and "tempo esgotado" in fsm.motivo


# ------------------------------------------------------------------------- 7. escolha do alvo
def test_escolha_pula_removidos_e_descarregados(cfg):
    manifest = {1: {"artefato": "placa_oval_furada", "status": "unloaded"},
                2: {"artefato": "pino_haste_base", "status": "removed"},
                3: {"artefato": "anel_com_base", "status": "pending"},
                4: {"artefato": "anel_haste_base", "status": "pending"}}
    vistas = {t: {"dist_m": 0.5} for t in (0, 1, 2, 3, 4)}
    alvo, _ = escolher_alvo(manifest, cfg["pontos"], vistas, set(), cfg, so_vistas=True)
    assert alvo == 4  # 5 pontos > 3 pontos, mesma distância
    alvo, _ = escolher_alvo(manifest, cfg["pontos"], vistas, {4}, cfg, so_vistas=True)
    assert alvo == 3
    alvo, _ = escolher_alvo(manifest, cfg["pontos"], vistas, {3, 4}, cfg, so_vistas=True)
    assert alvo is None


def test_escolha_pesa_a_distancia(cfg):
    manifest = {1: {"artefato": "placa_oval_furada", "status": "pending"},  # 8 pontos
                2: {"artefato": "anel_com_base", "status": "pending"}}  # 3 pontos
    alvo, _ = escolher_alvo(manifest, cfg["pontos"], {1: {"dist_m": 1.6}, 2: {"dist_m": 0.2}}, set(), cfg)
    assert alvo == 1  # 8 - 3.2 = 4.8 > 3 - 0.4 = 2.6
    alvo, _ = escolher_alvo(manifest, cfg["pontos"], {1: {"dist_m": 2.8}, 2: {"dist_m": 0.2}}, set(), cfg)
    assert alvo == 2  # 8 - 5.6 = 2.4 < 2.6


def test_falhou_duas_vezes_fica_de_fora(cfg):
    fsm = MaquinaEstados(cfg)
    fsm.falhas = {3: 2, 4: 1}
    assert 3 in fsm._excluidos() and 4 not in fsm._excluidos()


# ------------------------------------------------------------------------- 8. joystick em AUTONOMO
def test_joystick_ignorado_em_autonomo(cfg):
    r = Rodada(cfg)
    r.joystick = (0.3, 1.5)  # operador segurando o analógico
    for s in [r.passo() for _ in range(int(20 / DT))]:
        if s.modo == "AUTONOMO":
            assert s.vel is not None  # a FSM sempre manda; o joystick nunca chega às rodas
    r.rodar(150, ate=lambda s: s.estado == COLETA, operador=False)
    s = r.passo()
    assert s.estado == COLETA and s.modo == "MANUAL" and s.vel is None  # só aqui o joystick vale


# ------------------------------------------------------------------------- BUSCA
def test_busca_da_uma_volta_antes_de_escolher(cfg):
    r = Rodada(cfg, ruido=False, pose=(0.70, 0.20, math.pi / 2))  # longe de canto: volta inteira
    r.rodar(30, ate=lambda s: s.sub == "ESCOLHER_ALVO" or s.estado == NAVEGACAO)
    giro = sum(abs(s.vel[1]) * DT for s in r.saidas if s.estado == BUSCA and s.vel)
    assert giro >= 2 * math.pi - 0.1
    assert r.fsm.alvo is not None


def test_busca_nao_anda_se_viu_tag_elegivel(cfg):
    r = Rodada(cfg)
    r.rodar(30, ate=lambda s: s.estado == NAVEGACAO)
    assert r.fsm.estado == NAVEGACAO
    assert all(s.vel[0] == 0 for s in r.saidas if s.estado == BUSCA and s.vel)
    assert not any(s.sub == "REPOSICIONAR" for s in r.saidas)


def test_sem_plano_b_e_nada_visto_vai_para_idle_com_aviso(cfg):
    cfg["busca"]["andar_se_nada_visto"] = False
    # arena com um artefato só, atrás de uma parede de alcance (longe demais para a câmera)
    r = Rodada(cfg, layout=((1, "anel_com_base", 1.9, 1.9),), pose=(0.15, 0.15, 0.0), descarga=(1.9, 0.1))
    r.mundo.descarga = (5.0, 5.0)  # descarga fora de alcance também
    r.rodar(20, ate=lambda s: s.estado == IDLE and r.fsm.ocioso_por)
    assert r.fsm.estado == IDLE and r.fsm.ocioso_por
    assert any(s.aviso for s in r.saidas)
    for _ in range(20):
        assert r.passo().estado == IDLE  # não fica em laço IDLE <-> BUSCA


def test_com_plano_b_anda_um_trecho(cfg):
    r = Rodada(cfg, layout=((1, "anel_com_base", 1.9, 1.9),), pose=(0.15, 0.15, 0.0))
    r.mundo.descarga = (5.0, 5.0)
    r.rodar(30, ate=lambda s: s.sub == "REPOSICIONAR")
    assert r.fsm.sub == "REPOSICIONAR"
    r.rodar(5)
    assert any(s.vel and s.vel[0] > 0 for s in r.saidas if s.sub == "REPOSICIONAR")


def test_nenhum_alvo_restante_vai_para_idle(cfg):
    r = Rodada(cfg, layout=((1, "anel_com_base", 1.0, 1.0),))
    r.mundo.artefatos[0].status = "derrubado"  # manifest: removed
    r.rodar(20, ate=lambda s: s.estado == IDLE and r.fsm.ocioso_por)
    assert r.fsm.ocioso_por == "nenhum alvo restante"


def test_carregando_o_alvo_e_a_descarga(cfg):
    r = Rodada(cfg, espera_y=0.5)
    r.rodar(150, ate=lambda s: s.acao is not None and s.acao[0] == "pegou")
    assert r.fsm.carregando and r.fsm.alvo == DESCARGA
    r.rodar(60, ate=lambda s: s.estado == COLETA)
    assert r.fsm.sub == "DESCARGA"


# ------------------------------------------------------------------------- arena/state
def test_arena_de_mensagem_tolerante():
    a = Arena.de_mensagem({"state": "RUNNING", "time_left": 120,
                           "manifest": {"3": "cilindro", "4": {"artifact": "exotico", "status": "UNLOADED"}}})
    assert a.rodando and a.restante_s == 120
    assert a.manifest == {3: {"artefato": "cilindro", "status": "pending"},
                          4: {"artefato": "exotico", "status": "unloaded"}}
    b = Arena.de_mensagem({"phase": "PAUSED", "manifest": [{"tag": 5, "artifact": "cilindro", "status": "removed"}]})
    assert not b.rodando and b.manifest[5]["status"] == "removed"


# ------------------------------------------------------------------------- arena: canto, pontos de observação
def test_no_canto_varre_so_o_arco_para_o_centro(cfg):
    r = Rodada(cfg, ruido=False)  # começa no canto (pose do "inicio")
    r.rodar(30, ate=lambda s: s.sub != "VARREDURA")  # ESCOLHER_ALVO dura um passo só
    giro = sum(abs(s.vel[1]) * DT for s in r.saidas if s.sub == "VARREDURA" and s.vel)
    arco = math.radians(cfg["busca"]["arco_canto_deg"])
    assert arco <= giro <= 1.6 * arco  # vira até a borda do arco e varre o arco, não 360°
    assert any("arco do canto" in h[3] for h in r.fsm.historico)
    # termina olhando para o lado esquerdo do arco, ainda voltado para dentro da arena
    assert r.mundo.yaw == pytest.approx(math.radians(45) + arco / 2, abs=0.15)


def test_longe_do_canto_da_volta_inteira(cfg):
    fsm = MaquinaEstados(cfg, pose_inicial=(1.0, 1.0, 0.0))
    assert fsm._plano_varredura() is None


def test_nada_visto_do_canto_vai_ao_centro_e_varre_la(cfg):
    r = Rodada(cfg, layout=((1, "anel_com_base", 1.85, 1.85),), ruido=False)  # longe demais do canto
    r.mundo.descarga = (5.0, 5.0)
    r.rodar(60, ate=lambda s: s.estado == NAVEGACAO)
    assert r.fsm.estado == NAVEGACAO and r.fsm.alvo == 1
    motivos = [h[3] for h in r.fsm.historico]
    assert any("ponto de observação (1.00, 1.00)" in m for m in motivos)
    assert any(m.startswith("chegou ao ponto de observação") for m in motivos)
    assert r.mundo.derrubados == []


def test_reposicionar_desvia_e_nao_empurra_objeto(cfg):
    # um objeto bem no caminho do canto até o centro, e o alvo atrás dele, fora do alcance do canto
    layout = ((1, "anel_com_base", 0.62, 0.62), (2, "placa_oval_furada", 1.85, 1.85))
    r = Rodada(cfg, layout=layout, ruido=False)
    r.fsm.falhas = {1: cfg["busca"]["max_falhas"]}  # o do meio nunca é alvo: só obstáculo
    r.mundo.descarga = (5.0, 5.0)
    r.rodar(60, ate=lambda s: s.estado == NAVEGACAO and r.fsm.alvo == 2)
    assert r.fsm.alvo == 2
    assert r.mundo.derrubados == []


@pytest.mark.parametrize("escala", [(0.85, 0.8), (1.15, 1.2)])
def test_rodada_com_erro_de_comando_nao_derruba(cfg, escala):
    # o robô real anda/gira diferente do comandado: a pose estimada erra, mas as tags corrigem a ida
    r = Rodada(cfg, semente=1, escala_cmd=escala)
    r.rodar(240)
    assert len(r.mundo.descarregados()) >= 4, r.fsm.historico[-10:]
    assert r.mundo.derrubados == []


# ------------------------------------------------------------------------- escolha: caminho bloqueado e classe pelo YOLO
def test_alvo_com_caminho_bloqueado_perde_para_o_livre(cfg):
    manifest = {1: {"artefato": "placa_oval_furada", "status": "pending"},  # 8 pontos, à frente
                2: {"artefato": "placa_oval_furada", "status": "pending"},  # 8 pontos, à esquerda, mais longe
                3: {"artefato": "anel_com_base", "status": "pending"}}
    vistas = {1: {"dist_m": 1.0, "x": 1.0, "y": 0.0}, 2: {"dist_m": 1.1, "x": 0.0, "y": 1.1}}
    pose = (0.0, 0.0, 0.0)
    assert escolher_alvo(manifest, cfg["pontos"], vistas, set(), cfg, so_vistas=True, pose=pose)[0] == 1
    vistas[3] = {"dist_m": 0.5, "x": 0.5, "y": 0.05}  # objeto no meio do caminho até a 1
    assert escolher_alvo(manifest, cfg["pontos"], vistas, {3}, cfg, so_vistas=True, pose=pose)[0] == 2


def test_sem_manifest_usa_a_classe_do_yolo(cfg):
    fsm = MaquinaEstados(cfg, pose_inicial=(1.0, 1.0, 0.0))
    for _ in range(cfg["yolo"]["n_assoc"]):
        fsm.passo(Percepcao(tags=[TagVista(1, 0.6, math.radians(-20)), TagVista(2, 0.7, math.radians(15))],
                            artefatos=[ArtefatoVisto("placa_oval_furada", 0.8, math.radians(14)),
                                       ArtefatoVisto("anel_com_base", 0.8, math.radians(-19))]),
                  Arena(), Eventos(), DT)
    assert fsm.classes_vistas() == {1: "anel_com_base", 2: "placa_oval_furada"}
    alvo, _ = escolher_alvo({}, cfg["pontos"], {1: {"dist_m": 0.6}, 2: {"dist_m": 0.7}}, set(), cfg,
                            so_vistas=True, classes=fsm.classes_vistas())
    assert alvo == 2  # 8 pontos um pouco mais longe vale mais que 3 pontos


def test_yolo_ambiguo_nao_vota(cfg):
    fsm = MaquinaEstados(cfg, pose_inicial=(1.0, 1.0, 0.0))
    for _ in range(5):  # duas tags no mesmo ângulo: não dá para saber de qual é o objeto
        fsm.passo(Percepcao(tags=[TagVista(1, 0.5, 0.0), TagVista(2, 0.9, math.radians(2))],
                            artefatos=[ArtefatoVisto("placa_oval_furada", 0.9, 0.0)]), Arena(), Eventos(), DT)
    assert fsm.classes_vistas() == {}


def test_rodada_sem_manifest(cfg):
    r = Rodada(cfg, semente=2, com_manifest=False)
    r.rodar(240)
    assert len(r.mundo.descarregados()) >= 4, r.fsm.historico[-10:]
    assert r.mundo.derrubados == []
    certas = {a.tag: a.classe for a in r.mundo.artefatos}
    assert all(certas[t] == c for t, c in r.fsm.classes_vistas().items())
