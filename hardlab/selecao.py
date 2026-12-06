"""M10: ordem dos próximos pilotos. Políticas: aleatoria e menor_custo (baselines) e info_por_custo (heurística).

info_por_custo = pontos / custo_h, em que pontos soma os critérios AINDA desconhecidos da hipótese que o experimento
resolve. oracle_viavel e dados_disponiveis pesam 2, porque um NO-GO neles descarta a hipótese cedo e economiza os
experimentos seguintes. Não é valor esperado da informação (que exigiria priors calibrados) e não foi mostrado melhor que
os baselines: isso exige histórico de pilotos com custo e resultado medidos.
ponytail: troca para EVI/BoTorch só quando houver histórico e a heurística perder num teste retrospectivo.
"""
import random

PESO = {"oracle_viavel": 2.0, "dados_disponiveis": 2.0}
POLITICAS = ("info_por_custo", "menor_custo", "aleatoria")


def ordenar(candidatos, desconhecidos, politica, semente=0):
    if politica not in POLITICAS:
        raise ValueError(f"política desconhecida: {politica}")
    out = []
    for c in candidatos:
        if not c.get("viavel", True):
            continue
        if not (isinstance(c.get("custo_h"), (int, float)) and c["custo_h"] > 0):
            raise ValueError(f"{c.get('id')}: custo_h precisa ser > 0 (horas)")
        uteis = [r for r in c.get("resolve") or [] if r in desconhecidos.get(c.get("hipotese"), set())]
        if politica == "info_por_custo" and not uteis:
            continue
        pts = sum(PESO.get(r, 1.0) for r in uteis)
        out.append({**c, "pontos": pts, "score": pts / c["custo_h"]})
    if politica == "aleatoria":
        random.Random(semente).shuffle(out)
        return out
    chave = (lambda x: (x["custo_h"], x["id"])) if politica == "menor_custo" else (lambda x: (-x["score"], x["custo_h"], x["id"]))
    return sorted(out, key=chave)


def ganho_binario(posterior, consultas, alvos, custo):
    """One-step scores on a discrete Bayesian grid, not a live dispatch policy.

    Matrices are P(pass | state) for candidate queries and reserved targets.
    Utility is reduction in posterior predictive Brier risk, not Hard yield.
    """
    import numpy as np

    q = np.asarray(consultas, float)
    w = np.asarray(posterior, float)
    t = np.asarray(alvos, float)
    c = np.asarray(custo, float)
    if (w.ndim != 1 or q.ndim != 2 or t.ndim != 2 or q.shape[0] != len(w)
            or t.shape[0] != len(w) or not t.shape[1] or c.shape != (q.shape[1],)
            or not all(np.isfinite(x).all() for x in (q, w, t, c)) or (c <= 0).any()
            or (w < 0).any() or not np.isclose(w.sum(), 1.)
            or any(((x < 0) | (x > 1)).any() for x in (q, t))):
        raise ValueError('invalid Bayesian grid or costs')
    def entropy(x):
        with np.errstate(divide='ignore', invalid='ignore'):
            return -np.where(x > 0, x*np.log(x), 0) - np.where(x < 1, (1-x)*np.log1p(-x), 0)
    pred = (w @ q).clip(0, 1)
    cov = (t.T*w) @ q - (w @ t)[:, None]*pred
    den = pred*(1-pred)*c
    return ((entropy(pred)-w @ entropy(q)).clip(0)/c,
            np.divide((cov**2).mean(0), den, out=np.zeros_like(den), where=den > 0))


def atualizar_assinatura(prior, esperado, observado, erro, *, binario=False):
    """Compare two views of the same hypothesized noisy component channel.

    Neither `erro` nor the discrete hypotheses are estimated by this update.
    Missing/operational observations supply no likelihood.
    """
    import numpy as np

    w, x = np.asarray(prior, float), np.asarray(esperado)
    if (w.ndim != 1 or x.ndim != 2 or x.shape[0] != len(w) or not x.shape[1]
            or not np.isin(x, [0, 1]).all() or not np.isfinite(w).all()
            or (w < 0).any() or not np.isclose(w.sum(), 1) or not 0 < erro < .5):
        raise ValueError('invalid signature channel')
    if observado is None:
        return w.copy()
    y = np.asarray(observado)
    if y.shape != (x.shape[1],) or not np.isin(y, [0, 1]).all():
        raise ValueError('invalid component observation')
    if binario:
        likelihood = np.where(x == 0, 1-erro, erro).prod(axis=1)
        if y.any():
            likelihood = 1-likelihood
    else:
        likelihood = np.where(x == y, 1-erro, erro).prod(axis=1)
    w = w*likelihood
    return w/w.sum()


def projection_profile(observation, targets, *, relative_tol=1e-10):
    """Linear row-space certificate; a nonzero residual alone ignores feasibility bounds."""
    import numpy as np

    a, t = np.asarray(observation, float), np.asarray(targets, float)
    if (a.ndim!=2 or t.ndim!=2 or a.shape[1]!=t.shape[1] or not a.size or not t.size
            or not np.isfinite(a).all() or not np.isfinite(t).all() or not 0<relative_tol<1):
        raise ValueError('invalid projection profile')
    row_norm=np.linalg.norm(a,axis=1,keepdims=True)
    a=a/np.where(row_norm>0,row_norm,1)
    _,s,v=np.linalg.svd(a,full_matrices=False); basis=v[s>s[0]*relative_tol]
    norm=np.linalg.norm(t,axis=1)
    residual=np.linalg.norm(t-(t@basis.T)@basis,axis=1)/np.where(norm>0,norm,1.)
    return dict(rank=len(basis),nullity=a.shape[1]-len(basis),relative_target_residual=residual.tolist(),
                linearly_identified=(residual<=relative_tol).tolist())


def frontier_options(options):
    """Compare diagnostic information with robust yield; never impute P(HARD)."""
    from math import isfinite

    ranked, abstain, information = {}, [], {}
    seen = set()
    for c in options:
        ident=c['id']; cost=c['cost_h']; info=c['information']; transfer=c['transfer']
        if ident in seen:
            raise ValueError('duplicate option')
        seen.add(ident)
        if not c['valid']:
            continue
        if not (isfinite(cost) and cost>0 and (info is None or isfinite(info) and info>=0)
                and (transfer is None or 0<=transfer<=1)):
            raise ValueError('invalid cost or information')
        if info is not None:
            information[ident]=info/cost
        if c['hard'] is None:
            abstain.append(ident)
            continue
        p,u=c['hard']
        if not (0<=p<=1 and 0<=u<=1):
            raise ValueError('invalid hard estimate or uncertainty')
        ranked[ident]=(max(0.,p-u)/cost, None if info is None or transfer is None else info*transfer/cost)
    complete={k:v for k,v in ranked.items() if v[1] is not None}
    def dominates(a,b):
        return a!=b and all(x>=y for x,y in zip(a,b))
    front=sorted(k for k,v in complete.items() if not any(dominates(other,v) for other in complete.values()))
    winners=sorted(k for k,v in ranked.items() if v[0]==max(x[0] for x in ranked.values()))
    return dict(yield_only=winners,joint_front=front,abstain_hard=sorted(abstain),
                information_only=sorted(information,key=lambda k:(-information[k],k)))
