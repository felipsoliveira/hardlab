"""Finite-count controlled CT-HMM on an inert synthetic conformational ring."""
from itertools import product
import numpy as np
from scipy.special import expit
from scipy.stats import poisson
from scipy.optimize import minimize

WORDS=np.array(list(product(range(2),repeat=3)))
PREPS=np.array([[.72,.10,.10,.08],[.10,.72,.08,.10],[.08,.10,.72,.10],[.10,.08,.10,.72]])
I=np.repeat(np.arange(4),2); J=(I+np.tile([1,-1],4))%4
LOAD=np.sin(np.arange(8)*1.11+.35)
NOMINAL=np.r_[np.full(8,-.55),.6,.65,.35]


def physical(x):
    q=np.zeros((3,4,4)); q[:,I,J]=np.exp(x[:8]+np.r_[0,x[8:10]][:,None]*LOAD)
    q-=q.sum(-1)[...,None]*np.eye(4)
    p=.5+.47*expit(x[10])*np.array([1,1,-1,-1])
    return q,np.stack((p,1-p),axis=1)


def uniform(q,t):
    rate=max(-q.diagonal()); mu=rate*t; P=np.eye(len(q))+q/rate; v=np.eye(len(q)); out=np.zeros_like(q)
    for w in poisson.pmf(np.arange(int(poisson.isf(1e-15,mu))+1),mu):out+=w*v;v=v@P
    return out


def oracle(x, protocols, *, target=False):
    q,e=physical(x); out=[]
    for prep,actions,times in protocols:
        mats=[uniform(q[a],t) for a,t in zip(actions,times,strict=True)]
        if target:
            r=PREPS[prep]@mats[0]*e[:,0];r/=r.sum(); out.append([])
            for j,M in enumerate(mats[1:],1):
                r=r@M
                if j != 2:r*=e[:,0];out[-1].append(r.sum())
        else:
            r=np.broadcast_to(PREPS[prep],(8,4)).copy(); seen=0
            for j,M in enumerate(mats):
                r=r@M
                if j!=1:r*=e[:,WORDS[:,seen]].T;seen+=1
            out.append(r.sum(1))
    return np.asarray(out)


def torch_predict(x, protocols, target=False):
    import torch as t
    f=lambda a:t.as_tensor(a,dtype=x.dtype,device=x.device)
    prep,act,dt=protocols
    r=t.exp(x[:8]+t.cat((x.new_zeros(1),x[8:10]))[:,None]*f(LOAD))
    basis=np.zeros((8,4,4));basis[np.arange(8),I,J]=1;basis[np.arange(8),I,I]=-1
    q=t.einsum('ai,ijk->ajk',r,f(basis)); p=.5+.47*t.sigmoid(x[10])*f([1,1,-1,-1]); e=t.stack((p,1-p),dim=1)
    T=t.matrix_exp(q[np.asarray(act)]*f(dt)[:,:,None,None]); state=f(PREPS[np.asarray(prep)])
    if target:
        s=t.einsum('bi,bij->bj',state,T[:,0])*p; s=s/s.sum(1,keepdim=True); out=[]
        for j in range(1,T.shape[1]):
            s=t.einsum('bi,bij->bj',s,T[:,j]);
            if j!=2:s=s*p;out.append(s.sum(1))
        return t.stack(out,1)
    s=state[:,None,:].expand(-1,8,-1); seen=0
    for j in range(T.shape[1]):
        s=s@T[:,j]
        if j!=1:s=s*e[:,WORDS[:,seen]].T;seen+=1
    return s.sum(2)


def arrays(protocols):
    return tuple(np.asarray(z) for z in zip(*protocols,strict=True))


def value_gradient(x, proto, counts, penalty):
    import torch as t
    z=t.tensor(x,dtype=t.float64,requires_grad=True); p=torch_predict(z,proto)
    loss=-(t.as_tensor(counts)*p.log()).sum()/counts.sum()+penalty*((z-t.as_tensor(NOMINAL))**2).mean()
    loss.backward();return float(loss.detach()),z.grad.numpy()


BOUNDS=[(-3,1.6)]*8+[(-1.5,2.0)]*2+[(-2,3)]


def fit(public,starts=2,penalty=.0002,homogeneous=False):
    import torch
    torch.set_num_threads(1)
    C=np.asarray(public['counts']);proto=arrays(public['calibration']); rng=np.random.default_rng(73)
    bounds=BOUNDS[:8]+[(0,0)]*2+BOUNDS[10:] if homogeneous else BOUNDS
    opt=[minimize(value_gradient,NOMINAL+(rng.normal(0,.45,11) if i else 0),args=(proto,C,penalty),jac=True,method='L-BFGS-B',bounds=bounds,options={'maxiter':180,'ftol':2e-12,'gtol':2e-7}) for i in range(starts)]
    best=min(opt,key=lambda a:a.fun);return best.x,dict(objectives=[float(o.fun) for o in opt],converged=[bool(o.success) for o in opt],iterations=[int(o.nit) for o in opt])


def jacobian(x,proto,target=False):
    # Independent central differences with the uniformization evaluator.
    h=2e-4; D=np.eye(11)*h
    return np.stack([(oracle(x+b,proto,target=target)-oracle(x-b,proto,target=target))/(2*h) for b in D],axis=-1)


def information(x, protocols):
    p=oracle(x,protocols); d=jacobian(x,protocols);return np.einsum('bki,bkj,bk->bij',d,d,1/p)


def interval(x,public):
    d=jacobian(x,public['queries'],True); p=oracle(x,public['queries'],target=True); obs=np.asarray(public['counts']).sum(1)
    F=np.einsum('b,bij->ij',obs,information(x,public['calibration'])); s,U=np.linalg.eigh(F); C=(U/np.maximum(s,1e-8))@U.T
    half=1.645*np.sqrt(np.einsum('...i,ij,...j->...',d,C,d))
    return p, np.maximum(0,p-half),np.minimum(1,p+half),s


def protocols():
    rng=np.random.default_rng(557); pool=[]; queries=[]
    for j in range(28):
        pool.append((j%4,rng.integers(0,3,4).tolist(),rng.choice([.12,.35,.65,1.2],4).tolist()))
    for j in range(16):
        act=rng.integers(0,3,6).tolist();dt=rng.uniform(.18,1.1,6).round(3).tolist();queries.append((j%4,act,dt))
    return pool,queries


def acquire(pool,queries,mode):
    if mode=='uniform':return np.random.default_rng(829).choice(len(pool),12,replace=False).tolist()
    I=information(NOMINAL,pool); J=jacobian(NOMINAL,queries,True).reshape(-1,11); F=np.eye(11)*.003; out=[]
    for _ in range(12):
        ids=sorted(set(range(len(pool)))-set(out)); C=np.linalg.inv(F+I[ids]); loss=np.linalg.slogdet(C).logabsdet if mode=='fisher' else np.einsum('ni,bij,nj->b',J,C,J)
        i=ids[int(np.argmin(loss))];out.append(i);F+=I[i]
    return out


def dataset(world, seed, budget, mode, *, prepared=None):
    pool,queries=protocols(); ids=acquire(pool,queries,mode) if prepared is None else prepared
    train=[pool[i] for i in ids]; p=oracle(world,train);rng=np.random.default_rng(seed)
    return dict(calibration=train,queries=queries,counts=[rng.multinomial(budget,r/r.sum()).tolist() for r in p])
