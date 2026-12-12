"""Escolha do próximo alvo: pontos por tempo.

nota = pontos do tipo - custo_m * distância
Ignora a tag da descarga, os artefatos já descarregados (unloaded) ou removidos (removed) e os
excluídos pela FSM (concluídos, o que está sendo carregado, os que falharam duas vezes). Não há
troca de ferramenta: a ferramenta é única.
"""
import math

STATUS_FORA = ("unloaded", "removed")


def obstaculos_no_caminho(pose, alvo, outras, corredor_m):
    """Quantas das `outras` posições (x, y) ficam a menos de corredor_m do segmento robô -> alvo,
    entre o robô e o alvo (o próprio objeto do alvo e o que está colado nele não contam)."""
    x0, y0 = pose[0], pose[1]
    dx, dy = alvo[0] - x0, alvo[1] - y0
    comp = math.hypot(dx, dy)
    if comp < 1e-6:
        return 0
    ux, uy = dx / comp, dy / comp
    n = 0
    for ox, oy in outras:
        s = (ox - x0) * ux + (oy - y0) * uy  # ao longo do caminho
        lateral = abs(-(ox - x0) * uy + (oy - y0) * ux)
        if 0.10 < s < comp - 0.15 and lateral < corredor_m:
            n += 1
    return n


def escolher_alvo(manifest, pontos, tags_vistas, excluidos, cfg, so_vistas=False, classes=None, pose=None):
    """Devolve (tag, nota) do melhor alvo, ou (None, None) se nenhum for elegível.

    manifest: {tag: {"artefato": nome, "status": ...}} (vazio = ainda sem arena/state: vale toda
              tag vista que não seja a da descarga, com pontos_padrao);
    tags_vistas: inventário {tag: {"dist_m": ..., ...}} da BUSCA;
    so_vistas: True = só tags já vistas (a BUSCA só volta ao que viu); False = também as nunca
               vistas, com a distância padrão (para saber se ainda resta algum alvo);
    classes: {tag: classe} vista pelo YOLO na varredura (vale quando o manifest não diz);
    pose: (x, y, yaw) estimada; com ela e com "x"/"y" nas tags vistas, penaliza o alvo que tem outras
          tags no caminho (cfg["bloqueio"]).
    """
    id_descarga = cfg["tags"]["id_descarga"]
    candidatos = set(manifest) if manifest else set(tags_vistas)
    melhor = (None, None)
    for tag in sorted(candidatos):
        if tag == id_descarga or tag in excluidos:
            continue
        info = manifest.get(tag, {})
        if info.get("status") in STATUS_FORA:
            continue
        vista = tags_vistas.get(tag)
        if vista is None and so_vistas:
            continue
        dist = vista["dist_m"] if vista is not None else cfg["distancias"]["dist_padrao_m"]
        nome = info.get("artefato") or (classes or {}).get(tag)
        nota = pontos.get(nome, cfg["pontos_padrao"]) - cfg["custo_m"] * dist
        cb = cfg.get("bloqueio")
        if pose is not None and cb and vista is not None and "x" in vista:
            outras = [(v["x"], v["y"]) for k, v in tags_vistas.items()
                      if k not in (tag, id_descarga) and "x" in v and v["dist_m"] > 0.15]  # > 15 cm: não a do braço
            nota -= cb["custo"] * obstaculos_no_caminho(pose, (vista["x"], vista["y"]), outras, cb["corredor_m"])
        if melhor[1] is None or nota > melhor[1]:
            melhor = (tag, nota)
    return melhor
