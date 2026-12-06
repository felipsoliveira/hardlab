"""M9: inteligência de dificuldade. 1PL (IRT) binomial com β previsto por características da task (estilo Agent
Psychometrics), baselines simples, folds por família e métricas de calibração. Só numpy. Não treina LLM.

ponytail: 1PL com Newton diagonal e L2; 2PL ou decomposição LLM×scaffold só se o 1PL vencer e houver dados.
"""
import math

import numpy as np

from . import semantica as se


def _sig(x):
    return 1 / (1 + np.exp(-np.clip(x, -30, 30)))


def ajustar_1pl(s, n, grupo=None, l2=0.01, iters=3000, tol=1e-7):
    """θ (agentes) e β (tasks, ou um β por grupo se `grupo` mapeia task→índice) maximizando a verossimilhança binomial."""
    s, n = np.asarray(s, float), np.asarray(n, float)
    A, T = s.shape
    g = np.arange(T) if grupo is None else np.asarray(grupo)
    G = g.max() + 1
    th, b = np.zeros(A), np.zeros(G)
    # Newton alternado em blocos (θ com β fixo, depois β com θ fixo): cada bloco é separável e côncavo, então o passo
    # diagonal é o Newton exato do bloco. O passo simultâneo nos dois blocos divergia (emenda 1 do X-M9).
    for _ in range(iters):
        p = _sig(th[:, None] - b[g][None, :])
        r, w = s - n * p, n * p * (1 - p)
        dth = (r.sum(1) - l2 * th) / (w.sum(1) + l2)
        th += dth
        p = _sig(th[:, None] - b[g][None, :])
        r, w = s - n * p, n * p * (1 - p)
        db = (-np.bincount(g, r.sum(0), G) - l2 * b) / (np.bincount(g, w.sum(0), G) + l2)
        b += db
        if max(np.abs(dth).max(), np.abs(db).max()) < tol:
            break
    return th, b


def folds_por_grupo(grupos, k):
    """Folds em que cada grupo (família) cai inteiro num fold. Guloso: grupos maiores primeiro, no fold com menos itens."""
    tam = {}
    for i, gr in enumerate(grupos):
        tam.setdefault(gr, []).append(i)
    fs = [[] for _ in range(k)]
    for gr in sorted(tam, key=lambda x: (-len(tam[x]), str(x))):
        min(fs, key=len).extend(tam[gr])
    return [sorted(f) for f in fs]


def ridge(X, y, lam=1.0):
    mu, sd = X.mean(0), X.std(0) + 1e-12
    Z = (X - mu) / sd
    w = np.linalg.solve(Z.T @ Z + lam * np.eye(Z.shape[1]), Z.T @ (y - y.mean()))
    return lambda Xn: ((Xn - mu) / sd) @ w + y.mean()


class Caracteristicas:
    """LSA (k) do enunciado + tags ajustada SÓ nas tasks de treino, one-hot do rótulo e log dos tamanhos."""
    ROTULOS = ("easy", "medium", "hard")

    def __init__(self, treino, k=20):
        self.idx = se.Indice([(i, t["problem_statement"], t.get("tags")) for i, t in enumerate(treino)], k=k)

    def __call__(self, tasks):
        out = []
        for t in tasks:
            v = self.idx._qlsa(f"{t['problem_statement']} {t.get('tags')}")
            oh = [float(t.get("difficulty") == r) for r in self.ROTULOS]
            tam = [math.log1p(len(t.get(c) or "")) for c in ("problem_statement", "patch", "tests")]
            out.append(np.concatenate([v, oh, tam]))
        return np.array(out)


def brier(s, n, p):
    return float(np.sum(s * (1 - p) ** 2 + (n - s) * p ** 2) / np.sum(n))


def logloss(s, n, p):
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return float(-np.sum(s * np.log(p) + (n - s) * np.log(1 - p)) / np.sum(n))


def auc(s, n, p):
    """AUC por tentativa com pesos (sucessos = positivos, falhas = negativos); empates valem 1/2."""
    pos, neg = np.asarray(s, float), np.asarray(n, float) - np.asarray(s, float)
    o = np.argsort(p, kind="stable")
    p, pos, neg = np.asarray(p)[o], pos[o], neg[o]
    tot, neg_abaixo, i = 0.0, 0.0, 0
    while i < len(p):
        j = i
        while j < len(p) and p[j] == p[i]:
            j += 1
        tot += pos[i:j].sum() * (neg_abaixo + neg[i:j].sum() / 2)
        neg_abaixo += neg[i:j].sum()
        i = j
    den = pos.sum() * neg.sum()
    return float(tot / den) if den else float("nan")


def ece(s, n, p, faixas=10):
    s, n, p = map(np.asarray, (s, n, p))
    b = np.minimum((p * faixas).astype(int), faixas - 1)
    tot = 0.0
    for k in range(faixas):
        m = b == k
        if n[m].sum():
            tot += n[m].sum() * abs(s[m].sum() / n[m].sum() - np.sum(n[m] * p[m]) / n[m].sum())
    return float(tot / n.sum())


def bootstrap_ic(perda_a, perda_b, n_task, n=2000, semente=0):
    """IC 95 % de [Σperda_a − Σperda_b]/Σn reamostrando tasks (perdas = somas de Brier por task)."""
    rng = np.random.default_rng(semente)
    T = len(perda_a)
    d = []
    for _ in range(n):
        i = rng.integers(0, T, T)
        d.append((perda_a[i].sum() - perda_b[i].sum()) / n_task[i].sum())
    return float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))
