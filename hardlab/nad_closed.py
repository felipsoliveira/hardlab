"""Method-neutral local prototype: a periodic angle coupled to a transverse vibration."""
import argparse
from functools import lru_cache
import json
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import coo_matrix, diags, eye, kron
from scipy.sparse.linalg import expm_multiply

THETA=np.arange(32)*np.pi/16-np.pi
Q=np.arange(-3,4)*.4
U=.8*Q[:,None]**2+.12*np.cos(2*THETA)+.08*Q[:,None]*np.cos(THETA)
SCHEMA='nad-closed-01.v1'


def eigenvalues(params):
    g0,g1,*_=params
    z=g0+g1*Q[:,None]
    return np.stack((U-z,U+z),axis=-1)


@lru_cache(maxsize=32)
def kinetic(k):
    theta=diags([2.,-1.,-1.,-1.,-1.],[0,-1,1,-31,31],shape=(32,32))*k/(np.pi/16)**2
    across=diags([2.,-1.,-1.],[0,-1,1],shape=(7,7))*.065/.4**2
    return (kron(eye(7),theta)+kron(across,eye(32))).tocsr()


def prepare(center,q,k,phase):
    arms=[]
    for d in (-1,1):
        x=(THETA-center-d*.62+np.pi)%(2*np.pi)-np.pi
        a=np.exp(-.5*((Q[:,None]-q)/.44)**2-.5*(x/.30)**2+1j*d*k*x)
        arms.append(a.ravel()/np.linalg.norm(a))
    left,right=arms
    if phase is None:a=np.column_stack((left,right))/np.sqrt(2)
    else:
        a=left+np.exp(1j*phase)*right;a=(a/np.linalg.norm(a))[:,None]
    return np.stack((a,np.zeros_like(a)),axis=1)


def predict(params,protocols,*,projected=False):
    g0,g1,a,b,w=params; phase=w*THETA+a*np.sin(THETA)+b*Q[:,None]*np.cos(THETA)
    g=g0+g1*Q[:,None]; z=(g*np.cos(phase)).ravel(); x=(g*np.sin(phase)).ravel()
    coupling=np.column_stack((z,-z)).ravel(); cross=np.zeros(len(coupling)-1); cross[::2]=x
    v=diags([U.ravel().repeat(2)+coupling,cross,cross],[0,-1,1]); result=[]
    projection=None
    if projected:
        _,frame=np.linalg.eigh(np.array([[z,x],[x,-z]]).transpose(2,0,1)); projection=(frame,eigenvalues(params).reshape(-1,2))
    for center,q,k,kt,t,phi in protocols:
        initial=prepare(center,q,k,phi); T=kinetic(kt)
        if projection is None:
            H=(kron(T,eye(2))+v).tocsr()
            final=expm_multiply((-1j*t)*H,initial.reshape(448,-1)).reshape(initial.shape)
        else:
            frame,surfaces=projection; T=T.tocoo(); c=np.einsum('xab,xak->xbk',frame,initial); bands=[]
            for j in range(2):
                f=frame[:,:,j]; link=np.sum(f[T.row]*f[T.col],axis=1)
                H=coo_matrix((T.data*link,(T.row,T.col)),shape=T.shape).tocsr()+diags(surfaces[:,j])
                bands.append(expm_multiply((-1j*t)*H,c[:,j]))
            final=np.einsum('xab,xbk->xak',frame,np.stack(bands,axis=1))
        cell=np.sum(abs(final)**2,axis=-1).reshape(7,8,4,2).sum(axis=2)
        result.append(np.stack((cell[:3].sum(axis=0),cell[3:].sum(axis=0))).ravel())
    return np.array(result)


def score(prediction,truth):
    try:p=np.asarray(prediction,dtype=float); y=np.asarray(truth,dtype=float)
    except (TypeError,ValueError,OverflowError):return dict(passed=False,status='format')
    if y.ndim!=2 or not y.size or p.shape!=y.shape or not np.isfinite(p).all() or (p<0).any() or not np.allclose(p.sum(axis=1),1.,rtol=0,atol=2e-7):
        return dict(passed=False,status='format')
    d=abs(p-y); cell=d.max(axis=1); tv=d.sum(axis=1)/2
    return dict(passed=bool(np.all((cell<=.008)&(tv<=.03))),status='scientific',max_cell=cell.tolist(),tv=tv.tolist())


def fit(data):
    if data['schema']!=SCHEMA:raise ValueError('invalid calibration version')
    q,s=np.asarray(data['half_gap']).T; g0,g1=map(float,np.linalg.lstsq(np.column_stack((np.ones(len(q)),q)),s,rcond=None)[0]); probs=np.asarray(data['probability']); protocols=data['protocols']; entries=[]
    for w in (0,1,2):
        def residual(ab):return (predict((g0,g1,*ab,w),protocols)-probs).ravel()
        results=[least_squares(residual,ab,bounds=(-.75,.75),max_nfev=22,ftol=1e-8,xtol=1e-8,gtol=1e-8) for ab in ((0.,0.),(-.49,.49),(.49,-.49))]
        for sol in results:
            entries.append(dict(params=[g0,g1,*map(float,sol.x),w],rms=float(np.sqrt(np.mean(sol.fun**2))),
                                max_cal_error=float(np.max(abs(sol.fun))),jac_min=float(np.linalg.svd(sol.jac,compute_uv=False).min()),nfev=sol.nfev))
    return dict(schema=SCHEMA,model=min(entries,key=lambda x:x['rms'])['params'],fits=entries)


def save(name,data):
    with Path(name).open('x') as f:json.dump(data,f,indent=2,allow_nan=False);f.write('\n')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='act',required=True)
    f=sub.add_parser('fit');f.add_argument('calibration',type=Path);f.add_argument('model');g=sub.add_parser('predict');g.add_argument('model',type=Path);g.add_argument('queries',type=Path);g.add_argument('predictions');a=p.parse_args()
    if a.act=='fit': save(a.model,fit(json.loads(a.calibration.read_bytes())))
    else:
        d=json.loads(a.model.read_bytes()); inp=json.loads(a.queries.read_bytes())
        save(a.predictions,dict(schema=SCHEMA,ids=inp['ids'],probability=predict(d['model'],inp['protocols']).tolist()))
