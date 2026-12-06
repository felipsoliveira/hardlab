"""M10 ativo: seleção de experimentos sob incerteza, sem alegar poder preditivo.

O módulo calcula priors Beta por critério, uma viabilidade composta sob a hipótese explícita de
independência condicional, EIG por hora como heurística de informação, baselines de seleção,
calibração prospectiva e pares de hipóteses potencialmente redundantes.
"""
from __future__ import annotations

import math
import random
import re
from itertools import combinations

RESULTADOS = ("GO", "NO-GO", "INCONCLUSIVO")
EIXOS = ("dados_disponiveis", "licenca", "metodologia_referencia", "oracle_viavel", "dificuldade_observada")


def _linhas(hist, criterio, tipo=None, antes_de=None, hipotese=None):
    return [h for h in hist if h.get("criterio") == criterio
            and (tipo is None or h.get("tipo") == tipo)
            and (hipotese is None or h.get("hipotese") == hipotese)
            and h.get("resultado") in ("GO", "NO-GO")
            and (antes_de is None or h.get("data", "") < antes_de)]


def posterior_beta(hist, criterio, tipo=None, antes_de=None, alpha=1.0, beta=1.0, hipotese=None):
    rows = _linhas(hist, criterio, tipo, antes_de, hipotese)
    sucessos = sum(h["resultado"] == "GO" for h in rows)
    falhas = len(rows) - sucessos
    return {"alpha": alpha + sucessos, "beta": beta + falhas, "n": len(rows),
            "sucessos": sucessos, "falhas": falhas,
            "media": (alpha + sucessos) / (alpha + beta + len(rows))}


def posteriors_separados(hist, tipos=None, antes_de=None, hipoteses=None):
    """Mantém os cinco eixos independentes; transferência exige modelo explícito fora desta função.
    Sem `hipoteses[eixo]`, o eixo agrega hipóteses diferentes (permutabilidade não modelada) e isso fica em
    `hipoteses_misturadas`, ex.: oracle_viavel com H1 e H2."""
    tipos, hipoteses = tipos or {}, hipoteses or {}
    out = {eixo: posterior_beta(hist, eixo, tipos.get(eixo), antes_de, hipotese=hipoteses.get(eixo)) for eixo in EIXOS}
    mist = {}
    for eixo in EIXOS:
        hs = sorted({h.get("hipotese") or "?" for h in _linhas(hist, eixo, tipos.get(eixo), antes_de, hipoteses.get(eixo))})
        if len(hs) > 1:
            mist[eixo] = hs
    return {**out, "transferencia": "proibida_por_padrao", "hipoteses_misturadas": mist}


def viabilidade(criterios, hist, tipo=None, antes_de=None):
    por = {c: posterior_beta(hist, c, tipo, antes_de) for c in criterios}
    p = math.prod(x["media"] for x in por.values()) if por else 1.0
    return {"p": p, "criterios": por, "assuncao": "independencia_condicional"}


def entropia_bernoulli(p):
    if p <= 0.0 or p >= 1.0:
        return 0.0
    return -p * math.log2(p) - (1 - p) * math.log2(1 - p)


def eig_por_hora(p, p_inconclusivo, custo_h):
    if custo_h <= 0:
        raise ValueError("custo_h precisa ser > 0")
    if not 0 <= p <= 1 or not 0 <= p_inconclusivo <= 1:
        raise ValueError("probabilidades fora de [0,1]")
    # Com teste conclusivo ideal: GO/NO-GO revela a variável; INCONCLUSIVO não reduz a entropia.
    return (1 - p_inconclusivo) * entropia_bernoulli(p) / custo_h


def ordenar(candidatos, politica="eig_por_hora", semente=0):
    if politica not in {"eig_por_hora", "menor_custo", "aleatoria"}:
        raise ValueError(f"política desconhecida: {politica}")
    out = []
    for c in candidatos:
        custo = c.get("custo_h")
        if not isinstance(custo, (int, float)) or custo <= 0:
            raise ValueError(f"{c.get('id')}: custo_h precisa ser > 0")
        x = dict(c)
        x["score"] = eig_por_hora(float(c.get("p", 0.5)), float(c.get("p_inconclusivo", 0.0)), custo)
        out.append(x)
    if politica == "aleatoria":
        random.Random(semente).shuffle(out)
        return out
    if politica == "menor_custo":
        return sorted(out, key=lambda x: (x["custo_h"], x["id"]))
    return sorted(out, key=lambda x: (-x["score"], x["custo_h"], x["id"]))


def calibracao(previsoes):
    if not previsoes:
        return {"n": 0, "brier": None, "log_loss": None}
    brier = 0.0
    log_loss = 0.0
    for x in previsoes:
        p = x["p"]
        y = x["resultado"]
        if y not in RESULTADOS or any(not 0 <= float(p[r]) <= 1 for r in RESULTADOS):
            raise ValueError("previsão inválida")
        brier += sum((float(p[r]) - (r == y)) ** 2 for r in RESULTADOS)
        log_loss += -math.log(max(float(p[y]), 1e-15))
    n = len(previsoes)
    return {"n": n, "brier": brier / n, "log_loss": log_loss / n}


def _tokens(text):
    return set(re.findall(r"[a-z0-9]+", str(text).lower()))


def _jaccard(a, b):
    return len(a & b) / len(a | b) if a | b else 1.0


def redundancias(hipoteses, limiar=0.8):
    out = []
    for a, b in combinations(hipoteses, 2):
        ea, eb = set(a.get("evidencias", [])), set(b.get("evidencias", []))
        ta, tb = _tokens(a.get("titulo", "")), _tokens(b.get("titulo", ""))
        if (ea and ea == eb) or _jaccard(ta, tb) >= limiar:
            out.append((a["id"], b["id"]))
    return out
