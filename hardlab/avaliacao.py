"""Avaliação automatizada das conclusões do HardLab.

O HardLab não exige revisão humana por padrão. Uma conclusão é avaliada por:
1. o nível de evidência dos juízes. Duas passadas do mesmo modelo medem consistência, não correção, e nunca contam
   como independentes;
2. a concordância (α de Krippendorff, com IC por bootstrap nas unidades);
3. a estabilidade da decisão selada quando os rótulos são reamostrados pelo ruído de reteste do próprio juiz e as
   unidades (consultas, moléculas...) por bootstrap;
4. a fragilidade: o menor número de rótulos que, mudando um passo cada um, viram a decisão (cota superior, busca gulosa);
5. o encaminhamento: autônomo, escalar para outro método automático, ou humano só por exigência externa, risco alto ou
   ambiguidade que os métodos automáticos disponíveis não resolvem.

O código não chama modelos: julgamentos entram por pacotes cegos (`pacote_cego`) respondidos fora e importados.
"""
import hashlib
import json
import random
from collections import Counter

from . import db

NIVEIS = ("juiz-unico", "mesmo-juiz-repetido", "multi-familia", "humano", "verificador")
INDEPENDENTES = {"multi-familia", "humano", "verificador"}
LIMIARES = {"estabilidade": 0.90, "alfa": 0.667, "fragilidade": 2}  # α 0,667: limite inferior usual de Krippendorff


# ---------- nível de evidência ----------
def nivel_evidencia(julgamentos):
    tipos = {j["tipo"] for j in julgamentos}
    familias = sorted({j["familia"] for j in julgamentos if j["tipo"] == "modelo"})
    passadas = Counter()
    for j in julgamentos:
        if j["tipo"] == "modelo":
            passadas[j["familia"]] = max(passadas[j["familia"]], j.get("passada", 1))
    if "deterministico" in tipos:
        nivel = "verificador"
    elif "humano" in tipos:
        nivel = "humano"
    elif len(familias) >= 2:
        nivel = "multi-familia"
    elif familias and passadas[familias[0]] >= 2:
        nivel = "mesmo-juiz-repetido"
    else:
        nivel = "juiz-unico"
    return {"nivel": nivel, "independente": nivel in INDEPENDENTES, "familias": familias, "passadas": dict(passadas)}


def rotulo_conclusao(veredito, nivel):
    return {"juiz-unico": f"{veredito} provisório (juiz único)",
            "mesmo-juiz-repetido": f"{veredito} reproduzido sob o mesmo juiz automatizado (consistência do avaliador, não correção dos rótulos)",
            "multi-familia": f"{veredito} confirmado por juízes de famílias diferentes",
            "humano": f"{veredito} confirmado por revisão humana",
            "verificador": f"{veredito} verificado deterministicamente"}[nivel]


# ---------- concordância ----------
def _delta2(metrica, n):
    if metrica == "nominal":
        return lambda a, b: 0.0 if a == b else 1.0
    if metrica == "intervalar":
        return lambda a, b: float(a - b) ** 2
    if metrica == "ordinal":
        vs = sorted(n)
        def d(a, b):
            lo, hi = sorted((a, b))
            return (sum(n[g] for g in vs if lo <= g <= hi) - (n[a] + n[b]) / 2) ** 2
        return d
    raise ValueError(metrica)


def alfa(unidades, metrica="ordinal"):
    """α de Krippendorff. `unidades`: {unidade: [valores dos avaliadores]}; unidades com < 2 valores são ignoradas."""
    o = Counter()
    for vals in unidades.values():
        m = len(vals)
        if m < 2:
            continue
        for i, a in enumerate(vals):
            for j, b in enumerate(vals):
                if i != j:
                    o[(a, b)] += 1 / (m - 1)
    n = Counter()
    for (a, _), w in o.items():
        n[a] += w
    tot = sum(n.values())
    if tot <= 1:
        return None
    d = _delta2(metrica, n)
    do = sum(w * d(a, b) for (a, b), w in o.items())
    de = sum(n[a] * n[b] * d(a, b) for a in n for b in n)
    if de == 0:
        return 1.0 if do == 0 else None
    return 1 - (tot - 1) * do / de


def ic_alfa(unidades, metrica="ordinal", n=2000, semente=0, nivel=0.95):
    rng = random.Random(semente)
    ks = list(unidades)
    vs = []
    for _ in range(n):
        a = alfa({i: unidades[k] for i, k in enumerate(rng.choice(ks) for _ in ks)}, metrica)
        if a is not None:
            vs.append(a)
    vs.sort()
    c = (1 - nivel) / 2
    return vs[int(c * len(vs))], vs[min(len(vs) - 1, int((1 - c) * len(vs)))]


# ---------- ruído de reteste e estabilidade ----------
def _contagens(pares, valores):
    k = {a: {b: 0.0 for b in valores} for a in valores}
    for a, b in pares:  # as passadas são permutáveis: conta nos dois sentidos
        k[a][b] += 1
        k[b][a] += 1
    return k


def matriz_reteste(pares, valores=(0, 1, 2), suav=0.5):
    """P(rótulo na outra passada | rótulo nesta), simétrica e suavizada."""
    k = _contagens(pares, valores)
    return {a: {b: (k[a][b] + suav) / (sum(k[a].values()) + suav * len(valores)) for b in valores} for a in valores}


def _dirichlet(pares, valores, rng, suav=0.5):
    k = _contagens(pares, valores)
    P = {}
    for a in valores:
        g = {b: rng.gammavariate(k[a][b] + suav, 1.0) for b in valores}
        s = sum(g.values())
        P[a] = {b: x / s for b, x in g.items()}
    return P


def _sorteia(dist, rng):
    r, acc = rng.random(), 0.0
    for v, p in dist.items():
        acc += p
        if r < acc:
            return v
    return list(dist)[-1]  # arredondamento: r ≥ soma acumulada


def reamostrar(base, segunda, P, rng):
    """Itens com duas passadas: um dos rótulos observados. Itens com uma: sorteio pela matriz de reteste."""
    return {i: (rng.choice((r, segunda[i])) if i in segunda else _sorteia(P[r], rng)) for i, r in base.items()}


def estabilidade(decidir, base, segunda, pares, unidades, n=1000, semente=0, valores=(0, 1, 2), independente=False):
    """Fração de reamostragens em que `decidir(rotulos, unidades)` repete a decisão de referência.

    Fontes: só rótulos (ruído de reteste, matriz sorteada de uma Dirichlet), só unidades (bootstrap) e as duas juntas."""
    ref = decidir(base, list(unidades))
    rng = random.Random(semente)
    fr, dist = {}, Counter()
    for fonte in ("rotulos", "unidades", "ambos"):
        iguais = 0
        for _ in range(n):
            rot = reamostrar(base, segunda, _dirichlet(pares, valores, rng), rng) if fonte != "unidades" else base
            us = [rng.choice(unidades) for _ in unidades] if fonte != "rotulos" else list(unidades)
            v = decidir(rot, us)
            iguais += v == ref
            if fonte == "ambos":
                dist[v] += 1
        fr[fonte] = iguais / n
    nao = ["unidades_de_outra_origem"] + ([] if independente else ["vies_sistematico_do_juiz"])
    return {"referencia": ref, "frac_igual": fr["ambos"], "por_fonte": {k: fr[k] for k in ("rotulos", "unidades")},
            "distribuicao": dict(dist), "n": n, "semente": semente,
            "cobre": ["inconsistencia_do_juiz_no_reteste", "amostragem_das_unidades"], "nao_cobre": nao}


def fragilidade(decidir, efeito, rotulos, candidatos, direcao, valores=(0, 1, 2), max_k=30, unidades=None):
    """Menor nº de trocas que vira a decisão (cota superior, gulosa). Cada item muda no máximo uma vez, um passo,
    escolhendo a troca que mais move `efeito` na `direcao` (+1 ou -1). Devolve (k ou None, trocas)."""
    us = list(unidades) if unidades is not None else list(rotulos)
    ref = decidir(rotulos, us)
    cur, usados, trocas = dict(rotulos), set(), []
    for _ in range(max_k):
        e0, melhor = efeito(cur), None
        for i in candidatos:
            if i in usados:
                continue
            for nv in (cur[i] - 1, cur[i] + 1):
                if nv in valores:
                    d = direcao * (efeito(cur | {i: nv}) - e0)
                    if melhor is None or d > melhor[0]:
                        melhor = (d, i, nv)
        if melhor is None or melhor[0] <= 0:
            return None, trocas
        _, i, nv = melhor
        trocas.append((i, cur[i], nv))
        cur[i] = nv
        usados.add(i)
        if decidir(cur, us) != ref:
            return len(trocas), trocas
    return None, trocas


# ---------- encaminhamento ----------
def encaminhar(nivel, alfa=None, estabilidade=None, fragilidade=None, exigencia_externa=False, risco_alto=False,
               alternativas=(), itens_criticos=(), veredito=None):
    limite = {"mesmo-juiz-repetido": "consistência do mesmo avaliador; não demonstra correção dos rótulos",
              "juiz-unico": "um único julgamento; sem medida de consistência"}.get(nivel)
    base = {"limite": limite, "itens_criticos": list(itens_criticos)}
    if exigencia_externa:
        return base | {"destino": "humano", "motivos": ["exigência externa"], "proximo_passo": "revisão humana exigida"}
    if risco_alto and nivel not in ("verificador", "humano"):
        return base | {"destino": "humano", "motivos": ["risco alto sem verificador determinístico"],
                       "proximo_passo": "revisão humana dos itens críticos"}
    motivos = ["veredito inconclusivo: a regra selada não resolveu a pergunta"] if veredito == "INCONCLUSIVO" else []
    if estabilidade is not None and estabilidade < LIMIARES["estabilidade"]:
        motivos.append(f"estabilidade {estabilidade:.2f} < {LIMIARES['estabilidade']:.2f}")
    if alfa is not None and alfa < LIMIARES["alfa"]:
        motivos.append(f"α {alfa:.2f} < {LIMIARES['alfa']:.3f}")
    if fragilidade is not None and fragilidade <= LIMIARES["fragilidade"]:
        motivos.append(f"fragilidade {fragilidade} ≤ {LIMIARES['fragilidade']}")
    if not motivos:
        return base | {"destino": "autonomo", "motivos": [], "proximo_passo": "nenhum"}
    if alternativas:
        return base | {"destino": "escalar", "motivos": motivos, "proximo_passo": alternativas[0]}
    return base | {"destino": "humano", "motivos": motivos + ["sem método automático restante"],
                   "proximo_passo": "revisão humana só dos itens críticos"}


# ---------- julgamentos cegos e juízes ----------
def pacote_cego(itens, campos, semente):
    """Lista cega (IDs novos aleatórios, ordem embaralhada, só `campos`) e o mapa ID novo → chave original."""
    rng = random.Random(semente)
    ks = sorted(itens)
    rng.shuffle(ks)
    ids = set()
    while len(ids) < len(ks):
        ids.add(f"c{rng.getrandbits(32):08x}")
    ids = sorted(ids, key=lambda _: rng.random())
    pac = [{"id": i} | {c: itens[k][c] for c in campos} for i, k in zip(ids, ks)]
    return pac, dict(zip(ids, ks))


def planejar_juizes(juizes, familia_atual):
    outros = [j for j in juizes if j["tipo"] == "modelo" and j["familia"] != familia_atual]
    return {"executaveis": [j["id"] for j in outros if j.get("autorizado")],
            "pendentes_autorizacao": [j["id"] for j in outros if not j.get("autorizado")]}


# ---------- conclusões ----------
def registrar_conclusao(c, experimento_id, veredito, enunciado, avaliacao):
    """Grava (append-only, idempotente) uma conclusão. Nunca contradiz o veredito selado do experimento."""
    e = c.execute("SELECT veredito FROM experimento WHERE id = ?", (experimento_id,)).fetchone()
    if e is None or e["veredito"] != veredito:
        raise ValueError(f"veredito {veredito!r} diferente do selado ({None if e is None else e['veredito']!r})")
    corpo = json.dumps({"experimento": experimento_id, "veredito": veredito, "enunciado": enunciado, "avaliacao": avaliacao},
                       sort_keys=True, ensure_ascii=False)
    sha = hashlib.sha256(corpo.encode()).hexdigest()
    with db.tx(c):
        cur = c.execute("INSERT OR IGNORE INTO conclusao (sha, experimento_id, veredito, enunciado, nivel, avaliacao, criada_em) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (sha, experimento_id, veredito, enunciado, avaliacao.get("nivel"),
                                                         json.dumps(avaliacao, ensure_ascii=False), db.agora()))
        if cur.rowcount:
            db.evento(c, "conclusao_registrada", experimento_id, sha=sha[:12], nivel=avaliacao.get("nivel"),
                      destino=(avaliacao.get("encaminhamento") or {}).get("destino"))
    return sha


def conclusoes(c, experimento_id=None):
    q = "SELECT * FROM conclusao" + (" WHERE experimento_id = ?" if experimento_id else "") + " ORDER BY criada_em DESC"
    return [dict(r) | {"avaliacao": json.loads(r["avaliacao"])} for r in c.execute(q, (experimento_id,) if experimento_id else ())]
