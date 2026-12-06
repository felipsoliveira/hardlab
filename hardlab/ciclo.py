"""Ciclo demonstrável do M10: previsão selada, observação, atualização e recomendação."""
from . import ativo


def _posteriores(hist, candidatos):
    out = {}
    por_candidato = {}
    for c in candidatos:
        p = ativo.posterior_beta(hist, c["criterio"], c.get("tipo"))
        total = sum(1 for h in hist if h.get("criterio") == c["criterio"] and h.get("tipo") == c.get("tipo") and h.get("resultado") in ativo.RESULTADOS)
        inc = sum(1 for h in hist if h.get("criterio") == c["criterio"] and h.get("tipo") == c.get("tipo") and h.get("resultado") == "INCONCLUSIVO")
        valor = {**p, "p_inconclusivo": inc / total if total else 0.0}
        out.setdefault(c["criterio"], valor)
        por_candidato[c["id"]] = valor
    out["_por_candidato"] = por_candidato
    return out


def rodar_ciclo(hist, candidatos, previsao, observado, semente=20261123):
    if previsao.get("criada_em", "") >= observado.get("data", ""):
        raise ValueError("a previsão precisa ser selada antes do resultado")
    antes = [h for h in hist if h.get("data", "") < observado["data"] and h.get("id") != observado.get("id")]
    depois = antes + [observado]
    p_antes = _posteriores(antes, candidatos)
    p_depois = _posteriores(depois, candidatos)
    cands = []
    for c in candidatos:
        x = dict(c)
        x["p"] = p_depois["_por_candidato"][c["id"]]["media"]
        x["p_inconclusivo"] = p_depois["_por_candidato"][c["id"]]["p_inconclusivo"]
        cands.append(x)
    politicas = {p: ativo.ordenar(cands, p, semente) for p in ("eig_por_hora", "menor_custo", "aleatoria")}
    tipos_eixos = {}
    for candidato in candidatos:
        tipos_eixos.setdefault(candidato["criterio"], candidato.get("tipo"))
    return {"previsao_valida": True, "observado": observado["id"],
            "posteriors_eixos": ativo.posteriors_separados(depois, tipos_eixos),
            "tipos_eixos": tipos_eixos,
            "antes": {k: v for k, v in p_antes.items() if k != "_por_candidato"},
            "depois": {k: v for k, v in p_depois.items() if k != "_por_candidato"},
            "posteriors_candidatos_antes": p_antes["_por_candidato"],
            "posteriors_candidatos": p_depois["_por_candidato"],
            "candidatos_avaliados": {x["id"]: {"p": x["p"], "p_inconclusivo": x["p_inconclusivo"]} for x in cands},
            "politicas": {k: [x["id"] for x in v] for k, v in politicas.items()},
            "recomendacao": politicas["eig_por_hora"][0]["id"] if politicas["eig_por_hora"] else None,
            "criterios_inalterados": True,
            "suposicao": "posterior_beta_por_criterio; EIG idealizado; não é poder preditivo"}
