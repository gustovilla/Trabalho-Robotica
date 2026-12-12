"""DetectorTags (visao/apriltags.py) numa cena sintética: uma tag tag25h9 gerada pelo OpenCV e
projetada com as intrínsecas da calibração numa pose conhecida. Confere distância e sinal do ângulo."""
import json
import math

import pytest

cv = pytest.importorskip("cv2")
pytest.importorskip("pupil_apriltags")
np = pytest.importorskip("numpy")

from visao.apriltags import RAIZ, DetectorTags  # noqa: E402


def cena(k, tamanho, x, z, w=640, h=480, ident=7):
    dic = cv.aruco.getPredefinedDictionary(cv.aruco.DICT_APRILTAG_25h9)
    tag = cv.aruco.generateImageMarker(dic, ident, 280, borderBits=1)  # 7x7 células, borda preta inclusa
    s = tamanho / 2
    pts3 = np.array([[x - s, -s, z], [x + s, -s, z], [x + s, s, z], [x - s, s, z]])
    proj = (k @ pts3.T).T
    proj = (proj[:, :2] / proj[:, 2:]).astype(np.float32)
    origem = np.float32([[0, 0], [279, 0], [279, 279], [0, 279]])
    hmat = cv.getPerspectiveTransform(origem, proj)
    img = cv.warpPerspective(tag, hmat, (w, h), borderValue=255)
    return cv.cvtColor(img, cv.COLOR_GRAY2BGR)


@pytest.fixture
def detector(tmp_path):
    c = json.loads((RAIZ / "visao" / "calibracao_camera.json").read_text(encoding="utf-8"))
    c["dist"] = [0, 0, 0, 0, 0]  # a cena sintética não tem distorção
    arq = tmp_path / "calib.json"
    arq.write_text(json.dumps(c), encoding="utf-8")
    return DetectorTags(tamanho_m=0.04, calibracao=arq), np.array(c["video"]["mtx"])


@pytest.mark.parametrize("x", [-0.08, 0.0, 0.08])
def test_distancia_e_angulo(detector, x):
    det, k = detector
    tags = det.detectar(cena(k, 0.04, x, 0.5))
    assert [t.id for t in tags] == [7]
    t = tags[0]
    assert abs(t.dist_m - math.hypot(x, 0.5)) < 0.02  # erro < 2 cm a 50 cm
    assert abs(t.angulo_rad - math.atan2(x, 0.5)) < math.radians(1)
    if x:
        assert math.copysign(1, t.angulo_rad) == math.copysign(1, x)  # + = à direita


def test_camera_girada_180_espelha_o_centro():
    from visao.apriltags import intrinsecas_giradas

    mtx = np.array([[495.7, 0, 339.7], [0, 496.5, 256.2], [0, 0, 1]])
    dist = np.array([0.19, -0.32, 0.011, 0.014, 0.13])
    m2, d2 = intrinsecas_giradas(mtx, dist, (640, 480), 180)
    assert m2[0, 2] == pytest.approx(639 - 339.7) and m2[1, 2] == pytest.approx(479 - 256.2)
    assert list(d2) == pytest.approx([0.19, -0.32, -0.011, -0.014, 0.13])
    assert intrinsecas_giradas(mtx, dist, (640, 480), 0)[0] is mtx


def test_tag_girada_180_mede_o_angulo_certo(tmp_path):
    # imagem girada no Pi: a mesma cena projetada com as intrínsecas espelhadas
    import json

    from visao.apriltags import intrinsecas_giradas

    c = json.loads((RAIZ / "visao" / "calibracao_camera.json").read_text(encoding="utf-8"))
    c["dist"] = [0, 0, 0, 0, 0]
    arq = tmp_path / "calib.json"
    arq.write_text(json.dumps(c), encoding="utf-8")
    k_girada, _ = intrinsecas_giradas(np.array(c["video"]["mtx"]), np.zeros(5), c["video"]["resolucao"], 180)
    img = cena(k_girada, 0.04, 0.0, 0.6)  # tag bem à frente
    certo = DetectorTags(tamanho_m=0.04, calibracao=arq, rotacao_deg=180).detectar(img)[0]
    errado = DetectorTags(tamanho_m=0.04, calibracao=arq, rotacao_deg=0).detectar(img)[0]
    assert abs(math.degrees(certo.angulo_rad)) < 0.5
    assert abs(math.degrees(errado.angulo_rad)) > 3  # sem a correção, erra ~4°
