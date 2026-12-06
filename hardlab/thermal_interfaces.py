"""Passive, finite-volume thermal transport, calibration and independent judges."""
import numpy as np
from scipy.linalg import eigh


def network(nx, ny, seed):
    rng = np.random.default_rng(seed)
    n = nx*ny
    k = .22*np.eye(n)
    x,y = np.arange(n)%nx,np.arange(n)//nx
    c = .75 + .20*x + rng.uniform(.10,.62,n)
    for i in range(n):
        for j in (i+1 if x[i]+1<nx else -1,i+nx if y[i]+1<ny else -1):
            if j >= 0:
                g = (.23+1.8*(x[i]/(nx-1))**2)*rng.uniform(.55,1.6)
                k[i,i]+=g
                k[j,j]+=g
                k[i,j]-=g
                k[j,i]-=g
    p = np.arange(n).reshape(ny,nx)[:,::-1].ravel()
    return (k,c), (k[np.ix_(p,p)],c[p])


def ports(n):
    # Unit heater at node zero; report the neighbouring local thermometer.
    b = np.zeros(n)
    b[0] = 1.
    return b,1


def pack(k,c,seed):
    val,v=eigh(k,np.diag(c))
    rng=np.random.default_rng(seed)
    transport=rng.permutation(len(c))
    raw=val[transport]
    fields={'modes':v[:,transport], 'monitor':rng.normal(size=len(c)),
            'calibration':rng.normal(size=(2,len(c))), 'units':np.ones(3)}
    return raw,np.sort(raw),fields


def direct(k,c,frequency):
    b,sensor=ports(len(c))
    field=np.array([np.linalg.solve(k+1j*w*np.diag(c),b) for w in frequency])
    return {'frequency':frequency,'field':field,'response':field[:,sensor]}


def modal(v,values,frequency):
    _,sensor=ports(len(values))
    return ((v[0]*v[sensor])/(values+1j*np.asarray(frequency)[:,None])).sum(axis=1)


def score(k,c,values,fields,action,gold):
    v=fields['modes']
    if action is not None and action['field']=='modes':
        v=np.take(v,action['order'],axis=action['axis'])
    f=np.asarray(gold['frequency'])
    b,_=ports(len(c))
    cprod=c[:,None]*v
    field=np.array([v@(v[0]/(values+1j*w)) for w in f])
    norms={
        'orthogonality':np.max(np.abs(v.T@cprod-np.eye(len(c)))),
        'eigen_residual':np.linalg.norm(k@v-cprod*values)/np.linalg.norm(k@v),
        'balance':max(np.linalg.norm((k+1j*w*np.diag(c))@t-b) for w,t in zip(f,field,strict=True)),
        'field_error':np.max(np.abs(field-gold['field']))/np.max(np.abs(gold['field'])),
        'local_error':np.max(np.abs(modal(v,values,f)-gold['response']))/abs(gold['response'][0]),
    }
    return {**{name:float(z) for name,z in norms.items()}, 'valid':bool(max(norms.values())<1e-9)}
