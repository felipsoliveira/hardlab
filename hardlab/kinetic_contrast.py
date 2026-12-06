"""Counterexample: stationary observations do not determine dynamics under time reversal."""
import numpy as np
from scipy.linalg import expm
from scipy.stats import binom

from hardlab.research_kernels import kinetics, rate_matrix


def count_test(a,b):
    lo,hi=sorted((float(a),float(b)))
    # Check every integer n: the deterministic threshold has discrete jumps.
    if hi-lo <= 1e-10:return None
    prev=1.
    for start in range(1,100001,512):
        n=np.arange(start,min(start+512,100001)); k=binom.ppf(.95,n,lo)
        err=np.maximum(binom.sf(k,n,lo),binom.cdf(k,n,hi)); ok=np.flatnonzero(err<=.05)
        if ok.size:
            z=int(ok[0]);return dict(probabilities=[lo,hi],required_n=int(n[z]),reject_above=int(k[z]),worst_error_at_required_n=float(err[z]),worst_error_at_previous_n=float(err[z-1] if z else prev))
        prev=float(err[-1])
    return None


def direction_contrast(data):
    q = rate_matrix(data, {'directed': [], 'scale': 1})
    M = q.T.copy(); M[-1] = 1
    rhs = np.zeros(len(q)); rhs[-1] = 1
    pi = np.linalg.solve(M, rhs)
    adj = q.T * pi[None, :] / pi[:, None]
    flow, reverse = pi[:, None] * q, pi[:, None] * adj
    p = .2  # frozen lag, not optimized against the held-out first passage times
    forward_lag, reverse_lag = expm(p*q), expm(p*adj)
    lag_delta = abs(pi[:, None] * (forward_lag - reverse_lag))
    i,j = map(int,np.unravel_index(lag_delta.argmax(),lag_delta.shape))
    # With controlled starts, select the largest Bernoulli Hellinger separation.
    # This is a proxy for sample size, not a globally optimized experiment.
    F,G=np.clip(forward_lag,0,1),np.clip(reverse_lag,0,1)
    h=(np.sqrt(F)-np.sqrt(G))**2+(np.sqrt(1-F)-np.sqrt(1-G))**2
    u,v=map(int,np.unravel_index(h.argmax(),h.shape))
    event_test=count_test(F[i,j],G[i,j])
    controlled=count_test(F[u,v],G[u,v])
    base = dict(data, protocols=[{'directed': [], 'scale': 1}])
    paired = dict(base, edges=[[i,j,adj[i,j],adj[j,i]] for i,j,_,_ in data['edges']])
    a,b = kinetics(base)[0],kinetics(paired,'pathsum')[0]
    return dict(stationary_max_delta=float(max(abs(pi@adj))),
                undirected_max_delta=float(np.max(abs(flow+flow.T-reverse-reverse.T))),
                directed_lag_max_delta=float(lag_delta[i,j]), directed_lag_pair=[i,j], lag=p,
                heldout_cdf_max_delta=float(np.max(abs(np.array(a['cdf'])-b['cdf']))),
                heldout_mfpt_delta=abs(a['mfpt']-b['mfpt']), single_event_test=event_test,
                controlled_start_pair=[u,v], controlled_start_test=controlled)
