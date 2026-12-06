"""Author-side gate for a nonlinear interferometric design, not a solver package."""
from itertools import combinations, product

import numpy as np


def distribution(offsets, method, *, fourfold=False):
    """Likelihood of each binary word after marginalizing uniform shot-block phase.

    The alternative phase law is uniform over the four cardinal phases.
    """
    x = np.asarray(offsets, float)
    words = np.array(list(product((-1, 1), repeat=len(x))))
    if method == 'quadrature':
        n = 4 if fourfold else 2*len(x)+1
        theta = 2*np.pi*np.arange(n)/n
        p = ((1+words[:, None, :]*np.cos(theta[:,None]+x))/2).prod(axis=-1).mean(axis=1)
    elif method == 'fourier':
        p = []
        for w in words:
            polynomial = np.ones(1, dtype=complex)
            for z, sign in zip(x, w, strict=True):
                polynomial = np.convolve(polynomial, [sign*np.exp(-1j*z)/4, .5, sign*np.exp(1j*z)/4])
            order = len(x)
            p.append(polynomial[order % 4::4].sum().real if fourfold else polynomial[order].real)
        p = np.array(p)
    else:
        raise ValueError('unknown integral')
    if not np.all(p >= -1e-14) or not np.isclose(sum(p), 1):
        raise ValueError('invalid predictive likelihood')
    return p


BASE = (.1,-.15,.2,-.24)
SETTINGS = {'same_arm': [0,0,0,0], 'short_path': [0,0,0,.35],
            'two_arms': [0,0,1.6,1.6], 'delay_ladder': [0,0,np.pi,np.pi]}


def design(method):
    # Same cost and count; only optical path settings change.
    def risk(shift):
        return float(np.minimum(distribution(BASE,method),distribution(np.add(BASE,shift),method)).sum()/2)
    return dict(ranking=sorted(((name,risk(s)) for name,s in SETTINGS.items()),key=lambda x:(x[1],x[0])),
                independent_error=.5)


def pairwise_gate():
    """Author-side certificate of decision sufficiency of pairwise features."""
    from scipy.optimize import linprog

    w = np.array(list(product((-1,1),repeat=4)))
    X = np.stack([np.ones(len(w)),*(w[:,i]*w[:,j] for i,j in combinations(range(4),2))],axis=1)
    a = distribution(BASE,'fourier'); b = distribution(np.add(BASE,SETTINGS['delay_ladder']),'fourier')
    keep = abs(b-a)>1e-12
    fit = linprog(np.zeros(X.shape[1]), A_ub=-X[keep]*np.sign(b[keep]-a[keep])[:,None],
                  b_ub=-np.ones(keep.sum()), bounds=[(None,None)]*X.shape[1], method='highs')
    if not fit.success or fit.x is None:
        raise ValueError('no pairwise decision certificate')
    return dict(pairwise_error=float(np.where(X@fit.x>0,a,b).sum()/2),bayes_error=float(np.minimum(a,b).sum()/2))


def harmonic_gate():
    """Check a distinction in the phase law, not just a different path offset."""
    from scipy.special import comb
    from scipy.stats import binom

    def error(a,b):return float(np.minimum(a,b).sum()/2)
    x = [0.]*4
    words = np.array(list(product((-1,1),repeat=4)))
    diff = max(float(np.max(abs(distribution(x, 'fourier', fourfold=k)-distribution(x, 'quadrature', fourfold=k)))) for k in (False, True))
    lower = max(float(np.max(abs(distribution([x[i] for i in ix], 'fourier')-distribution([x[i] for i in ix], 'fourier', fourfold=True))))
                for k in (1,2,3) for ix in combinations(range(4),k))
    base,alt = (distribution(x,'fourier',fourfold=k) for k in (False,True))
    blind = [0.,0.,0.,np.pi/2]
    # Conventional shortcut: fourth parity alone is sufficient for this special pair.
    q, r = [float(d[words.prod(axis=1)>0].sum()) for d in (base,alt)]
    same_offsets = [(1+comb(4,2)/16)/2, (1+(comb(4,2)+2)/16)/2]
    assert np.allclose([q,r],same_offsets)
    n = 256
    return dict(lower_order_max_delta=lower, reference_delta=diff, joint_error=error(base,alt),
                quadrature_setting_error=error(distribution(blind,'fourier'),distribution(blind,'fourier',fourfold=True)),
                parity_error=error([q,1-q],[r,1-r]), repeated_blocks=n,
                repeated_parity_error=error(binom.pmf(np.arange(n+1),n,q),binom.pmf(np.arange(n+1),n,r)))


if __name__ == '__main__':
    import json
    print(json.dumps({m:design(m) for m in ('quadrature','fourier')},indent=2))
