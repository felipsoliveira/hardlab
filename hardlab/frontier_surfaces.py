"""Sign-invariant local two-root response and a geometry-conditioned reference model."""
from hashlib import sha256

import numpy as np
from scipy.spatial import cKDTree


def branching_tensor(g, h):
    g, h = np.asarray(g, float), np.asarray(h, float)
    if g.shape != h.shape or not (np.isfinite(g).all() and np.isfinite(h).all()):
        raise ValueError('gradient and coupling must be finite in the same coordinates')
    return g[..., :, None] * g[..., None, :] + 4 * h[..., :, None] * h[..., None, :]


def local_coordinates(x):
    x = np.asarray(x, float)
    if x.ndim != 3 or x.shape[1:] != (6,3) or not np.isfinite(x).all():
        raise ValueError('expected finite labelled ethene geometry')
    def unit(z):
        n=np.linalg.norm(z,axis=1,keepdims=True)
        if np.any(n<1e-8):raise ValueError('undefined molecular frame')
        return z/n
    a=unit(x[:,1]-x[:,0]); h=x[:,2]-x[:,0]
    b=unit(h-(a*h).sum(axis=1,keepdims=True)*a)
    e=np.stack((a,b,np.cross(a,b)),axis=-1)
    i,j=np.triu_indices(6,1)
    return np.linalg.norm(x[:,i]-x[:,j],axis=-1),e


def predict(x, tensors, q, k):
    """At most two local response modes; return nearest geometry distance as a diagnostic."""
    if not 1<=k<=len(x):raise ValueError('invalid neighbor count')
    d,i=cKDTree(x).query(q,k=list(range(1,k+1)))
    weights=(np.maximum(d,1e-12))**-2
    ties=d<=1e-12; exact=np.any(ties,axis=1); weights[exact]=ties[exact]
    weights/=weights.sum(axis=1,keepdims=True)
    mean=np.einsum('nk,nkij->nij',weights,tensors[i]); val,vec=np.linalg.eigh(mean)
    v=vec[:,:,-2:]; w=np.maximum(val[:,-2:],0.)
    return (v*w[:,None,:])@v.swapaxes(-2,-1),d[:,0]


def response_label_mask(forces, coupling, *, documented_complete=None):
    """Conservative completeness screen, not a physical zero test.

    A source mask can attest to evaluated zero derivatives. Without one, a whole
    identically zero vector is unverified, and never becomes a regression label.
    """
    f,c=np.asarray(forces),np.asarray(coupling)
    if f.shape!=(len(c),2,*c.shape[1:]) or c.ndim<2:
        raise ValueError('expected two state gradients and one pair coupling')
    f=f.reshape(len(c),2,-1); c=c.reshape(len(c),-1)
    finite=np.isfinite(f).all(axis=(1,2))&np.isfinite(c).all(axis=1)
    if documented_complete is not None:
        declared=np.asarray(documented_complete)
        if declared.dtype!=bool or declared.shape!=finite.shape:raise ValueError('invalid source label mask')
        return finite&declared
    return finite&(f!=0).any(axis=2).all(axis=1)&(c!=0).any(axis=1)


def trajectory_partition(ids):
    tags={int(i):('held','dev','fit','fit','fit')[int.from_bytes(sha256(f'HL-A01-1/{int(i)}'.encode()).digest()[:8],'big')%5] for i in set(ids)}
    return np.asarray([tags[int(i)] for i in ids])
