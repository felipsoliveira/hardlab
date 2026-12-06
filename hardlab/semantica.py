"""M8: recuperação semântica local. Usa só numpy + scipy do sistema; nenhum serviço externo e nenhum modelo baixado.

- `Indice(docs, k)`: matriz de termos (título + resumo), BM25 e LSA (TF-IDF sublinear → SVD truncada), mais o
  híbrido: RRF(BM25, LSA) e reranqueamento Rocchio no espaço LSA com os primeiros da fusão.
- `construir`/`carregar`: índice versionado pelo sha do corpus (tabela `fonte`, só metadados públicos), em .npz.
- Métricas (P@k, R@k, nDCG@k) e teste de aleatorização pareado, para comparar sistemas em consultas julgadas.
ponytail: LSA é a "embedding" disponível sem instalar nada. O encoder neural (ex.: SPECTER2/bge) entra como outro
`vetores_*` com a mesma interface quando for autorizado, e só fica se vencer na mesma avaliação.
"""
import hashlib
import json
import math
import random
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import svds

from .conhecimento import _tokens as tokens

VERSAO = 1
PARAMS = {"k1": 1.2, "b": 0.75, "k_lsa": 150, "k_rrf": 60, "rocchio_m": 5, "alfa": 1.0, "beta": 0.5, "candidatos": 100}


class Indice:
    def __init__(self, docs=None, k=PARAMS["k_lsa"], _estado=None):
        if _estado is not None:
            self.__dict__.update(_estado)
            return
        self.ids = [d[0] for d in docs]
        toks = [tokens(f"{t or ''} {r or ''}") for _, t, r in docs]
        self.vocab = {w: i for i, w in enumerate(sorted({w for ts in toks for w in ts}))}
        lin, col, val = [], [], []
        for i, ts in enumerate(toks):
            for w, n in _contar(ts).items():
                lin.append(i); col.append(self.vocab[w]); val.append(n)
        self.tf = sp.csr_matrix((val, (lin, col)), shape=(len(docs), len(self.vocab)), dtype=float)
        self._lsa(k)

    def _lsa(self, k):
        n = self.tf.shape[0]
        df = np.asarray((self.tf > 0).sum(axis=0)).ravel()
        self.idf = np.log((1 + n) / (1 + df)) + 1
        x = self.tf.copy(); x.data = 1 + np.log(x.data)
        x = sp.csr_matrix(x.multiply(self.idf))
        x = sp.csr_matrix(x.multiply(1 / np.maximum(np.sqrt(np.asarray(x.multiply(x).sum(axis=1)).ravel()), 1e-12)[:, None]))
        k = max(1, min(k, min(x.shape) - 1))
        u, s, vt = svds(x, k=k, v0=np.ones(min(x.shape)) / math.sqrt(min(x.shape)))  # v0 fixo: determinístico
        self.vt = vt
        self.dvec = _norm(u * s)

    def _q(self, texto):
        q = np.zeros(len(self.vocab))
        for w, c in _contar(tokens(texto)).items():
            if w in self.vocab:
                q[self.vocab[w]] = 1 + math.log(c)
        return q * self.idf

    def bm25(self, texto, n=None):
        p = PARAMS
        dl = np.asarray(self.tf.sum(axis=1)).ravel()
        media = dl.mean() if len(dl) else 1
        N = self.tf.shape[0]
        sc = np.zeros(N)
        tfc = self.tf.tocsc()
        for w in set(tokens(texto)):
            j = self.vocab.get(w)
            if j is None:
                continue
            col = tfc[:, j]
            rows, f = col.indices, col.data
            df = len(rows)
            idf = math.log(1 + (N - df + 0.5) / (df + 0.5))
            sc[rows] += idf * f * (p["k1"] + 1) / (f + p["k1"] * (1 - p["b"] + p["b"] * dl[rows] / media))
        return _top(self.ids, sc, n)

    def _qlsa(self, texto):
        return _norm(self._q(texto) @ self.vt.T)

    def lsa(self, texto, n=None):
        q = self._qlsa(texto)
        if not q.any():
            return []
        return _top(self.ids, self.dvec @ q, n)

    def hibrido(self, texto, n=None):
        p = PARAMS
        fus = rrf([self.bm25(texto, p["candidatos"]), self.lsa(texto, p["candidatos"])], p["k_rrf"])[: p["candidatos"]]
        if not fus:
            return []
        pos = {d: i for i, d in enumerate(self.ids)}
        topm = [pos[d] for d, _ in fus[: p["rocchio_m"]]]
        q2 = _norm(p["alfa"] * self._qlsa(texto) + p["beta"] * self.dvec[topm].mean(axis=0))
        roc = sorted(((d, float(self.dvec[pos[d]] @ q2)) for d, _ in fus), key=lambda x: -x[1])
        out = rrf([fus, roc], p["k_rrf"])
        return out[:n] if n else out

    def estado(self):
        return {"ids": np.array(self.ids), "vocab": np.array(sorted(self.vocab, key=self.vocab.get)), "idf": self.idf,
                "vt": self.vt, "dvec": self.dvec, "tf_data": self.tf.data, "tf_ind": self.tf.indices, "tf_ptr": self.tf.indptr,
                "tf_shape": np.array(self.tf.shape)}


def _contar(ts):
    out = {}
    for w in ts:
        out[w] = out.get(w, 0) + 1
    return out


def _norm(m):
    if m.ndim == 1:
        n = np.linalg.norm(m)
        return m / n if n > 0 else m
    return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)


def _top(ids, sc, n):
    o = np.argsort(-sc, kind="stable")
    out = [(ids[i], float(sc[i])) for i in o if sc[i] > 1e-9]
    return out[:n] if n else out


def rrf(listas, k=PARAMS["k_rrf"]):
    sc = {}
    for lst in listas:
        for r, (d, _) in enumerate(lst, 1):
            sc[d] = sc.get(d, 0.0) + 1.0 / (k + r)
    return sorted(sc.items(), key=lambda x: (-x[1], str(x[0])))


def corpus(c):
    """Só a tabela `fonte` (metadados públicos). Evidências internas e notas nunca entram no índice."""
    docs = [(r[0], r[1], r[2]) for r in c.execute("SELECT id, titulo, resumo FROM fonte WHERE titulo IS NOT NULL ORDER BY id")]
    return docs, hashlib.sha256(json.dumps(docs, ensure_ascii=False).encode()).hexdigest()


def construir(c, pasta, k=PARAMS["k_lsa"]):
    pasta = Path(pasta); pasta.mkdir(parents=True, exist_ok=True)
    docs, sha = corpus(c)
    meta_f = pasta / f"lsa-{sha[:12]}.json"
    if meta_f.exists() and json.loads(meta_f.read_text())["k"] == k:
        return {**json.loads(meta_f.read_text()), "reutilizado": True}
    idx = Indice(docs, k)
    np.savez_compressed(pasta / f"lsa-{sha[:12]}.npz", **idx.estado())
    meta = {"versao": VERSAO, "corpus_sha": sha, "n_docs": len(docs), "n_termos": len(idx.vocab), "k": int(idx.vt.shape[0]),
            "params": PARAMS, "arquivo": f"lsa-{sha[:12]}.npz"}
    meta_f.write_text(json.dumps(meta, indent=1))
    (pasta / "atual.json").write_text(json.dumps(meta, indent=1))
    return {**meta, "reutilizado": False}


def carregar(c, pasta, exigir_atual=False):
    pasta = Path(pasta)
    meta = json.loads((pasta / "atual.json").read_text())
    if exigir_atual and corpus(c)[1] != meta["corpus_sha"]:
        raise ValueError("índice desatualizado: o corpus mudou desde a construção (rode construir)")
    z = np.load(pasta / meta["arquivo"])
    tf = sp.csr_matrix((z["tf_data"], z["tf_ind"], z["tf_ptr"]), shape=tuple(z["tf_shape"]))
    return Indice(_estado={"ids": [int(i) for i in z["ids"]], "vocab": {w: i for i, w in enumerate(z["vocab"].tolist())},
                           "idf": z["idf"], "vt": z["vt"], "dvec": z["dvec"], "tf": tf, "corpus_sha": meta["corpus_sha"]})


# ---------- avaliação ----------
def precisao(rank, qrels, k):
    return sum(qrels.get(d, 0) > 0 for d in rank[:k]) / k


def revocacao(rank, qrels, k):
    rel = sum(g > 0 for g in qrels.values())
    return sum(qrels.get(d, 0) > 0 for d in rank[:k]) / rel if rel else 0.0


def ndcg(rank, qrels, k):
    dcg = sum((2 ** qrels.get(d, 0) - 1) / math.log2(i + 2) for i, d in enumerate(rank[:k]))
    ideal = sorted(qrels.values(), reverse=True)[:k]
    idcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg if idcg > 0 else 0.0


def aleatorizacao(a, b, n=10000, semente=0):
    """p bilateral do teste de aleatorização pareado (troca de sinal das diferenças) para média(a) − média(b)."""
    d = [x - y for x, y in zip(a, b)]
    obs = abs(sum(d))
    if obs == 0:
        return 1.0
    rnd = random.Random(semente)
    maior = sum(abs(sum(x if rnd.random() < 0.5 else -x for x in d)) >= obs - 1e-12 for _ in range(n))
    return (maior + 1) / (n + 1)
