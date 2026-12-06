"""M10b: aprendizado experimental, ou seja, escolher o próximo experimento sob incerteza e aprender com o resultado.

Modelos simples e auditáveis, sem rede neural:
- `prever`: Dirichlet hierárquico (global → tipo de experimento → hipótese) sobre GO / NO-GO / INCONCLUSIVO.
  Só usa registros com data < `antes_de`, o que impede o vazamento por construção.
- `custo_previsto`: log-normal por tipo, encolhida para a média global.
- `evsi`: valor esperado da informação amostral para a decisão "construir a task ou não", que vale ganho − custo_build
  se todos os critérios forem verdadeiros. Um experimento testa um critério; INCONCLUSIVO não informa nada.
  Suposições: teste perfeito quando conclusivo e critérios independentes.
- `recomendar`: ordena os candidatos por EVSI por hora de máquina. Não é probabilidade de Hard: o M9 deu NO-GO.
- `registrar_previsao`: grava a previsão antes da execução (recusa se já houver execução ou veredito).
- `auc_descoberta` / `custo_ate` / `taxa_por_grupo`: avaliação retrospectiva de políticas de seleção.
"""
import hashlib
import csv
import json
import math
import random

from . import db

RESULTADOS = ("GO", "NO-GO", "INCONCLUSIVO")
CUSTO_PADRAO_S = 3600.0
SD_PADRAO = 1.5  # log-desvio quando não há dados (fator ~4,5 entre mediana e p90)


def _cont(hs):
    return [sum(1 for h in hs if h["resultado"] == r) for r in RESULTADOS]


def prever(hist, tipo, hipotese=None, antes_de=None, kappa_tipo=2.0, kappa_hip=2.0, alfa=1.0):
    hs = [h for h in hist if h.get("resultado") in RESULTADOS and (antes_de is None or h["data"] < antes_de)]
    g = _cont(hs)
    p = [(x + alfa) / (sum(g) + 3 * alfa) for x in g]
    if tipo is not None:
        t = _cont([h for h in hs if h["tipo"] == tipo])
        p = [(x + kappa_tipo * q) / (sum(t) + kappa_tipo) for x, q in zip(t, p)]
    if hipotese is not None:
        hh = _cont([h for h in hs if h["tipo"] == tipo and h["hipotese"] == hipotese])
        p = [(x + kappa_hip * q) / (sum(hh) + kappa_hip) for x, q in zip(hh, p)]
    return dict(zip(RESULTADOS, p))


def prever_global(hist, antes_de=None, alfa=1.0):
    """Baseline: frequência global acumulada com Laplace (ganhou do m10b-0 no histórico interno de 21 decisões)."""
    return prever(hist, tipo=None, antes_de=antes_de, kappa_tipo=0.0, alfa=alfa)


def previsoes_padrao(hist, tipo, hipotese, agora):
    """Previsões de todos os modelos em comparação prospectiva, para registrar antes de cada experimento."""
    return {"m10b-0": prever(hist, tipo, hipotese, antes_de=agora), "global": prever_global(hist, antes_de=agora),
            "uniforme": {r: 1 / 3 for r in RESULTADOS}}


def placar(c):
    """Log loss e Brier por modelo, só sobre experimentos decididos (as previsões são anteriores à execução por construção)."""
    out = {}
    for r in c.execute("""SELECT p.versao, p.conteudo, e.veredito FROM previsao p JOIN experimento e ON e.id = p.experimento_id
                          WHERE e.veredito IN ('GO', 'NO-GO', 'INCONCLUSIVO')"""):
        p = json.loads(r["conteudo"])["previsao"].get("p")
        if not p:
            continue
        a = out.setdefault(r["versao"], {"n": 0, "log_loss": 0.0, "brier": 0.0})
        a["n"] += 1
        a["log_loss"] += -math.log(max(p[r["veredito"]], 1e-9))
        a["brier"] += sum((p[k] - (k == r["veredito"])) ** 2 for k in RESULTADOS)
    return {k: {"n": v["n"], "log_loss": v["log_loss"] / v["n"], "brier": v["brier"] / v["n"]} for k, v in out.items()}


def custo_previsto(hist, tipo, antes_de=None, kappa=2.0):
    logs = [(h["tipo"], math.log(h["custo_s"])) for h in hist
            if h.get("custo_s") and h["custo_s"] > 0 and (antes_de is None or h["data"] < antes_de)]
    if not logs:
        mu, sd = math.log(CUSTO_PADRAO_S), SD_PADRAO
        return {"mediana_s": CUSTO_PADRAO_S, "p90_s": math.exp(mu + 1.2816 * sd), "n": 0}
    xs = [x for _, x in logs]
    mg = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - mg) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else SD_PADRAO
    xt = [x for t, x in logs if t == tipo]
    mu = (sum(xt) + kappa * mg) / (len(xt) + kappa)
    return {"mediana_s": math.exp(mu), "p90_s": math.exp(mu + 1.2816 * max(sd, 0.3)), "n": len(xt)}


def _valor(p_ok, ganho, custo_build):
    return max(0.0, p_ok * ganho - custo_build)


def evsi(p_crit, crit, p_inc, ganho, custo_build):
    """Ganho esperado na decisão por testar `crit`. 0 se o critério já está resolvido ou o resultado não muda a decisão."""
    outros = math.prod(v for k, v in p_crit.items() if k != crit)
    pc = p_crit[crit]
    v0 = _valor(pc * outros, ganho, custo_build)
    depois = (1 - p_inc) * (pc * _valor(outros, ganho, custo_build) + (1 - pc) * 0.0) + p_inc * v0
    return max(0.0, depois - v0)


def recomendar(candidatos, hist, agora, ganho, custo_build):
    out = []
    for cd in candidatos:
        pr = prever(hist, cd["tipo"], cd.get("hipotese"), antes_de=agora)
        conclusivo = pr["GO"] + pr["NO-GO"]
        pc = pr["GO"] / conclusivo if conclusivo else 0.5
        custo_s = cd.get("custo_s") or custo_previsto(hist, cd["tipo"], antes_de=agora)["mediana_s"]
        e = evsi({**cd.get("p_outros", {}), cd["criterio"]: pc}, cd["criterio"], pr["INCONCLUSIVO"], ganho, custo_build)
        out.append({**cd, "p_go": pr["GO"], "p_inc": pr["INCONCLUSIVO"], "p_criterio": pc, "custo_h": custo_s / 3600,
                    "evsi": e, "score": e / (custo_s / 3600)})
    return sorted(out, key=lambda x: (-x["score"], x["custo_h"], x["id"]))


def registrar_previsao(c, exp_id, conteudo, versao):
    from . import experimentos
    # A previsão só existe prospectivamente se o selo ainda corresponder aos bytes registrados.
    experimentos.exigir_selo(c, exp_id)
    exp = c.execute("SELECT veredito FROM experimento WHERE id = ?", (exp_id,)).fetchone()
    if exp is None:
        raise ValueError(f"experimento desconhecido: {exp_id}")
    if exp["veredito"] is not None or c.execute("SELECT 1 FROM execucao WHERE experimento_id = ?", (exp_id,)).fetchone():
        raise ValueError(f"{exp_id}: já há execução ou veredito; previsão depois do dado não vale")
    txt = json.dumps({"experimento": exp_id, "versao": versao, "previsao": conteudo}, sort_keys=True, ensure_ascii=False)
    sha = hashlib.sha256(txt.encode()).hexdigest()
    with db.tx(c):
        c.execute("INSERT INTO previsao (sha, experimento_id, versao, conteudo, criada_em) VALUES (?, ?, ?, ?, ?)",
                  (sha, exp_id, versao, txt, db.agora()))
    return sha


def custo_ate(itens, ordem, k):
    """Custo acumulado até achar o k-ésimo alvo, seguindo `ordem` (None se não achar)."""
    acc, achados = 0.0, 0
    for i in ordem:
        acc += itens[i]["custo"]
        achados += bool(itens[i]["alvo"])
        if achados >= k:
            return acc
    return None


def auc_descoberta(itens, ordem):
    """Área sob a curva (fração do custo total gasto) × (fração dos alvos achados), em degraus. 1 = perfeito."""
    total = sum(v["custo"] for v in itens.values())
    alvos = sum(bool(v["alvo"]) for v in itens.values())
    if not total or not alvos:
        return float("nan")
    area, achados = 0.0, 0
    for i in ordem:
        achados += bool(itens[i]["alvo"])
        area += (itens[i]["custo"] / total) * (achados / alvos)
    return area


def ordem_aleatoria(ids, semente):
    ids = sorted(ids)
    random.Random(semente).shuffle(ids)
    return ids


def taxa_por_grupo(treino, chave, alfa=1.0, beta=1.0, kappa=4.0):
    """Beta-binomial: taxa do grupo encolhida para a global. Devolve função grupo → P(alvo)."""
    n, k = len(treino), sum(bool(t["alvo"]) for t in treino)
    p0 = (k + alfa) / (n + alfa + beta)
    por = {}
    for t in treino:
        a = por.setdefault(t[chave], [0, 0])
        a[0] += bool(t["alvo"]); a[1] += 1
    return lambda g: (por.get(g, [0, 0])[0] + kappa * p0) / (por.get(g, [0, 0])[1] + kappa)


def rotular_do_banco(c, arquivo, exp_id, tipo, hipotese, criterio, causa, nota, rotulado_por="hermes (veredito selado)"):
    """Acrescenta ao histórico a linha de um experimento decidido, com hora e veredito tirados do banco."""
    e = c.execute("SELECT veredito FROM experimento WHERE id = ?", (exp_id,)).fetchone()
    ev = c.execute("SELECT quando FROM evento WHERE tipo = 'experimento_decidido' AND sujeito = ? ORDER BY id DESC LIMIT 1",
                   (exp_id,)).fetchone()
    if e is None or e["veredito"] is None or ev is None:
        raise ValueError(f"{exp_id}: sem decisão registrada no banco")
    if any(r["id"] == exp_id for r in csv.DictReader(open(arquivo, newline=""))):
        raise ValueError(f"{exp_id}: já está no histórico")
    with open(arquivo, "a", newline="") as f:
        csv.writer(f, lineterminator="\n").writerow([exp_id, ev["quando"][:16], tipo, hipotese, criterio, e["veredito"], causa, nota, rotulado_por])
