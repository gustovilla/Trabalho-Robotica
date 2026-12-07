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
