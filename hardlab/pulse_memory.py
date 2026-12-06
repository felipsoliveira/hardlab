"""Inert, partially observed pulse-response system identification."""
from itertools import product

import numpy as np
from scipy.linalg import expm, logm
from scipy.stats import poisson


def forecast(row, one, channel, pulse, queries):
    out=[]
    for query in queries:
        belief=row.copy()
        for a,dt,obs in query['prefix']:
            belief=belief@pulse(a,dt)
            if obs is not None:belief=belief@channel[obs];belief/=belief@one
        for a,dt,read in query['future']:
            belief=belief@pulse(a,dt)
            if read:
                belief=belief@(np.eye(len(one))-channel[query['target']]);out.append(float(belief@one))
        out.append(float(belief@channel[query['terminal']]@one))
    return out


def instance(seed):
    rng=np.random.default_rng(seed); n=12; k=4; tau=.12
    base=rng.gamma(.8,.20,(n,n)); groups=np.repeat(np.arange(k),3)
    base+=.44*(groups[:,None]==groups); np.fill_diagonal(base,0)
    rates=[]
    for a in range(3):
        r=base.copy()
        if a:r*=np.exp(rng.normal(0,.85,(n,n)))
        r*=min(1,8./max(r.sum(1)));rates.append(r-np.diag(r.sum(1)))
    D=rng.dirichlet(np.ones(k)*.65,size=n)*.48
    D[np.arange(n),groups]+=.52
    alpha=rng.dirichlet(np.ones(n)*5); one=np.ones(n); diag=[np.diag(v) for v in D.T]
    T=[expm(tau*q) for q in rates]; A=[[p@e for e in diag] for p in T]
    words=[()]+[(i,) for i in range(k)]+list(product(range(k),repeat=2))+list(product(range(k),repeat=3))
    def word(x):
        m=np.eye(n)
        for i in x:m=m@A[0][i]
        return m
    L=np.array([alpha@word(w) for w in words]); R=np.column_stack([word(w)@one for w in words])
    queries=[]
    for j in range(24):
        actions=rng.integers(0,3,10); durations=rng.uniform(.06,.75,10).round(5)
        if j%2:
            actions[5:]=prior_actions[::-1];durations[5:]=prior_durations[::-1]
            prefix=queries[-1]['prefix']; target=queries[-1]['target']; terminal=queries[-1]['terminal']
        else:
            prior_actions=actions[5:].copy();prior_durations=durations[5:].copy()
            prefix=[[int(a),float(dt),int(rng.integers(k)) if i!=2 else None] for i,(a,dt) in enumerate(zip(actions[:5],durations[:5]))];target=int(rng.integers(k));terminal=int(rng.integers(k))
        future=[[int(a),float(dt),True] for a,dt in zip(actions[5:],durations[5:])]
        # Every third pair has a blank interval without a readout, plus a later read.
        if j%6 in (0,1):future.insert(2,[1,.26,False])
        queries.append(dict(prefix=prefix,future=future,target=target,terminal=terminal))
    def uniformization(a,t):
        q=rates[a]; lam=float(max(-q.diagonal())); P=np.eye(n)+q/lam
        K=max(1,int(poisson.isf(1e-15,lam*t))); power=np.eye(n); matrix=np.zeros_like(q)
        for w in poisson.pmf(np.arange(K+1),lam*t):matrix+=w*power;power=power@P
        return matrix
    # Private oracle: evolve separate alive and first-hit mass in physical coordinates.
    ans=[]
    for z in queries:
        belief=alpha.copy()
        for a,t,o in z['prefix']:
            belief=belief@uniformization(a,t)
            if o is not None:
                belief*=D[:,o];belief/=belief.sum()
        dead=0.
        for a,t,read in z['future']:
            belief=belief@uniformization(a,t)
            if read:
                hit=belief*D[:,z['target']]; dead+=hit.sum();belief-=hit;ans.append(float(1-dead))
        ans.append(float(belief@D[:,z['terminal']]))
    data=dict(tau=tau,anchor_action=0,words=words,H=(L@R).tolist(),inserts=[[((L@m)@R).tolist() for m in row] for row in A],queries=queries)
    return data,ans


def identify(data,*,coarse=False):
    H=np.asarray(data['H']); U,s,V=np.linalg.svd(H,full_matrices=False)
    rank=int(np.count_nonzero(s>1e-11*s[0])); r=min(rank,4) if coarse else rank
    P=U[:,:r].T/np.sqrt(s[:r])[:,None]; S=V[:r].T/np.sqrt(s[:r])[None,:]
    row=H[0,:]@S; one=P@H[:,0]
    B=np.array([[P@O@S for O in a] for a in np.array(data['inserts'])]); T=B.sum(1)
    channel=np.linalg.solve(T[0],B[0]); Q=np.array([logm(p).real/data['tau'] for p in T])
    predict=forecast(row,one,channel,lambda a,t:expm(t*Q[a]),data['queries'])
    return np.array(predict),dict(rank=rank,used_rank=r,singular_retained=float(s[r-1]),singular_next=float(s[r]),common_channel_residual=float(np.max(abs(B-T[:,None]@channel))))
