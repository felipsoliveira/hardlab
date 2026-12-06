"""Avaliador de políticas (C3): compara seleção de experimentos em mundos sintéticos onde a verdade é conhecida,
inclusive com o modelo de seleção mal especificado (custo real ≠ declarado, INCONCLUSIVO subestimado, θ correlacionados),
e audita o histórico real (empate entre políticas = sem evidência comparativa).

Mundo: tipos com θ verdadeiro (P(GO)); candidatos ligados a um tipo, com custo e P(INCONCLUSIVO) declarados.
A política vê só posteriors Beta por tipo e o declarado; o gasto e o ruído usam os valores reais.
Números aleatórios comuns: a k-ésima observação de um candidato é a mesma para todas as políticas (comparação pareada).
"""
import hashlib
import json
import math
import random
import statistics

from . import ativo, evidencia

POLITICAS = ("eig_por_hora", "menor_custo", "aleatoria", "maior_incerteza", "cobertura", "eig_mi_por_hora")
CENARIOS = ("bem_especificado", "custo_errado", "inconclusivo_subestimado", "theta_correlacionado")


def _u(*partes):
    return int.from_bytes(hashlib.sha256("|".join(map(str, partes)).encode()).digest()[:8], "big") / 2 ** 64


def _var(a, b):
    return a * b / ((a + b) ** 2 * (a + b + 1))


def _digama(x):
    r = 0.0
    while x < 6:
        r, x = r - 1 / x, x + 1
    f = 1 / (x * x)
    return r + math.log(x) - 0.5 / x - f * (1 / 12 - f * (1 / 120 - f * (1 / 252 - f * (1 / 240 - f / 132))))


def informacao_mutua(a, b):
    """I(Y; θ) em bits para Y ~ Bernoulli(θ), θ ~ Beta(a, b): entropia preditiva − entropia esperada dado θ.
    É o ganho de informação sobre θ; a entropia preditiva sozinha (ativo.eig_por_hora) não cai com observações em p≈0,5."""
    p = a / (a + b)
    esperada = _digama(a + b + 1) - p * _digama(a + 1) - (1 - p) * _digama(b + 1)
    return max(0.0, ativo.entropia_bernoulli(p) - esperada / math.log(2))


def pontuar(politica, cands, post, n_obs, semente, passo):
    """Pontuação de TODOS os candidatos antes da escolha (maior = escolhido); desempate por custo e id."""
    sc = {}
    for c in cands:
        a, b = post[c["tipo"]]
        if politica == "eig_por_hora":
            sc[c["id"]] = ativo.eig_por_hora(a / (a + b), c["p_inconclusivo"], c["custo_h"])
        elif politica == "eig_mi_por_hora":
            sc[c["id"]] = (1 - c["p_inconclusivo"]) * informacao_mutua(a, b) / c["custo_h"]
        elif politica == "menor_custo":
            sc[c["id"]] = -c["custo_h"]
        elif politica == "aleatoria":
            sc[c["id"]] = _u(semente, passo, c["id"])
        elif politica == "maior_incerteza":
            sc[c["id"]] = _var(a, b)
        elif politica == "cobertura":
            sc[c["id"]] = -n_obs[c["tipo"]]
        else:
            raise ValueError(f"política desconhecida: {politica}")
    return sc


def escolher(politica, cands, post, n_obs, semente=0, passo=0):
    sc = pontuar(politica, cands, post, n_obs, semente, passo)
    return min(cands, key=lambda c: (-sc[c["id"]], c["custo_h"], c["id"])), sc


def mundo(semente, cenario="bem_especificado", n_tipos=6):
    r = random.Random(semente)
    base = r.random()
    tipos = {f"t{i}": (min(0.98, max(0.02, base + r.gauss(0, 0.05))) if cenario == "theta_correlacionado" else r.random())
             for i in range(n_tipos)}
    cands = []
    for i, t in enumerate(tipos):
        for j in range(r.choice((1, 2))):
            custo = math.exp(r.uniform(math.log(0.01), math.log(0.1)))
            pinc = r.uniform(0, 0.3)
            real_c = custo * math.exp(r.gauss(0, 0.7)) if cenario == "custo_errado" else custo
            real_p = min(0.9, pinc + 0.5) if cenario == "inconclusivo_subestimado" and custo < 0.03 else pinc
            cands.append({"id": f"c{i}{j}", "tipo": t, "custo_h": custo, "p_inconclusivo": pinc, "custo_real": real_c, "pinc_real": real_p})
    return {"theta": tipos, "candidatos": cands, "cenario": cenario}


def simular(m, politica, orcamento_h=0.5, semente=0, max_passos=500):
    post = {t: (1.0, 1.0) for t in m["theta"]}
    n_obs, k_cand, gasto, trilha, inc = {t: 0 for t in m["theta"]}, {c["id"]: 0 for c in m["candidatos"]}, 0.0, [], 0
    for passo in range(max_passos):
        cabe = [c for c in m["candidatos"] if gasto + c["custo_h"] <= orcamento_h]
        if not cabe:
            break
        c, _ = escolher(politica, cabe, post, n_obs, semente, passo)
        gasto += c["custo_real"]
        k = k_cand[c["id"]] = k_cand[c["id"]] + 1
        trilha.append(c["id"])
        if _u(semente, "inc", c["id"], k) < c["pinc_real"]:
            inc += 1
            continue
        a, b = post[c["tipo"]]
        post[c["tipo"]] = (a + 1, b) if _u(semente, "go", c["id"], k) < m["theta"][c["tipo"]] else (a, b + 1)
        n_obs[c["tipo"]] += 1
        if gasto > orcamento_h:
            break
    th = m["theta"]
    return {"trilha": trilha, "gasto_h": gasto, "inconclusivos": inc,
            "var_total": sum(_var(*post[t]) for t in th),
            "erro_decisao": sum((post[t][0] / sum(post[t]) > 0.5) != (th[t] > 0.5) for t in th) / len(th),
            "mae": sum(abs(post[t][0] / sum(post[t]) - th[t]) for t in th) / len(th),
            "tipos_observados": sum(n > 0 for n in n_obs.values())}


def _ic(xs, semente, n_boot=2000):
    r = random.Random(semente)
    medias = sorted(statistics.fmean(r.choices(xs, k=len(xs))) for _ in range(n_boot))
    return medias[int(0.025 * n_boot)], medias[int(0.975 * n_boot) - 1]


def veredito_par(diffs, semente=0):
    """diffs = métrica(política) − métrica(EIG), métrica menor = melhor. Só afirma diferença se o IC 95% exclui 0."""
    if all(d == 0 for d in diffs):
        return {"veredito": "empate", "ic95": (0.0, 0.0), "n": len(diffs)}
    lo, hi = _ic(diffs, semente)
    v = "EIG melhor" if lo > 0 else "EIG pior" if hi < 0 else "sem diferença detectável"
    return {"veredito": v, "ic95": (round(lo, 5), round(hi, 5)), "n": len(diffs)}


def comparar(cenario="bem_especificado", n_mundos=300, orcamento_h=0.5, semente=0, metrica="mae"):
    res = {p: [] for p in POLITICAS}
    trilhas = {p: [] for p in POLITICAS}
    for w in range(n_mundos):
        m = mundo(semente * 100003 + w, cenario)
        for p in POLITICAS:
            s = simular(m, p, orcamento_h, semente * 100003 + w)
            res[p].append(s)
            trilhas[p].append(s["trilha"])
    out = {"cenario": cenario, "n_mundos": n_mundos, "orcamento_h": orcamento_h, "metrica": metrica, "politicas": {}}
    for p in POLITICAS:
        ms = [s[metrica] for s in res[p]]
        out["politicas"][p] = {"media": round(statistics.fmean(ms), 5),
                               "erro_decisao": round(statistics.fmean(s["erro_decisao"] for s in res[p]), 4),
                               "tipos_observados": round(statistics.fmean(s["tipos_observados"] for s in res[p]), 2),
                               "empate_com_eig": sum(a == b for a, b in zip(trilhas[p], trilhas["eig_por_hora"])) / n_mundos}
        if p != "eig_por_hora":
            out["politicas"][p]["vs_eig"] = veredito_par([a[metrica] - b[metrica] for a, b in zip(res[p], res["eig_por_hora"])], semente)
    return out


def historico(c):
    """Ciclos reais com previsão selada que registraram ordenações de várias políticas."""
    out = []
    for r in c.execute("SELECT experimento_id, conteudo, criada_em FROM previsao ORDER BY criada_em"):
        pol = (json.loads(r["conteudo"])["previsao"] or {}).get("politicas")
        if not isinstance(pol, dict) or len(pol) < 2:
            continue
        primeiras = {k: (v[0]["id"] if isinstance(v[0], dict) else v[0]) for k, v in pol.items() if v}
        cr = evidencia.cronologia(c, r["experimento_id"])
        empate = len(set(primeiras.values())) == 1
        out.append({"experimento": r["experimento_id"], "cronologia": cr, "primeira_escolha": primeiras, "empate": empate,
                    "comparavel": cr == "prospectivo" and not empate})
    return {"ciclos": out, "comparaveis": sum(x["comparavel"] for x in out),
            "conclusao": "sem evidência comparativa real" if not any(x["comparavel"] for x in out) else "há ciclos comparáveis"}
