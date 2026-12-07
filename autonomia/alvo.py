"""Escolha do próximo alvo: pontos por tempo.

nota = pontos do tipo - custo_m * distância
Ignora a tag da descarga, os artefatos já descarregados (unloaded) ou removidos (removed) e os
excluídos pela FSM (concluídos, o que está sendo carregado, os que falharam duas vezes). Não há
troca de ferramenta: a ferramenta é única.
"""

STATUS_FORA = ("unloaded", "removed")


def escolher_alvo(manifest, pontos, tags_vistas, excluidos, cfg, so_vistas=False):
    """Devolve (tag, nota) do melhor alvo, ou (None, None) se nenhum for elegível.

    manifest: {tag: {"artefato": nome, "status": ...}} (vazio = ainda sem arena/state: vale toda
              tag vista que não seja a da descarga, com pontos_padrao);
    tags_vistas: inventário {tag: {"dist_m": ..., ...}} da BUSCA;
    so_vistas: True = só tags já vistas (a BUSCA só volta ao que viu); False = também as nunca
               vistas, com a distância padrão (para saber se ainda resta algum alvo).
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
        nota = pontos.get(info.get("artefato"), cfg["pontos_padrao"]) - cfg["custo_m"] * dist
        if melhor[1] is None or nota > melhor[1]:
            melhor = (tag, nota)
    return melhor
