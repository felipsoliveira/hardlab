"""Reweighting and replica uncertainty for sampled thermodynamic windows."""
import numpy as np
from scipy.optimize import root
from scipy.special import logsumexp, softmax

R=.00831446261815324


def estimate(u, counts, target, events, method='likelihood'):
    u,n=np.asarray(u,float),np.asarray(counts,int)
    if (not np.isfinite(u).all() or np.any(n<=0) or u.shape!=(len(n),sum(n))):
        raise ValueError('inconsistent sampled windows')
    if method=='mbar':
        from pymbar import MBAR
        f=MBAR(u,n,verbose=False).f_k
    elif method=='likelihood':
        def score(x):
            p=softmax(np.log(n)[:,None]+np.r_[0.,x][:,None]-u,axis=0)
            return ((p.sum(axis=1)-n)/n)[1:]
        fit=root(score,np.zeros(len(n)-1)) if len(n)>1 else None
        if fit is not None and np.max(abs(score(fit.x)))>1e-8:raise RuntimeError('normalization equations did not converge')
        f=np.r_[0.,fit.x] if fit is not None else np.zeros(1)
    else:raise ValueError('unknown estimator')
    a=f[:,None]-u; den=logsumexp(np.log(n)[:,None]+a,axis=0)
    w=softmax(-np.asarray(target)-den); W=np.exp(a-den)
    return np.asarray(events)@w,w,(W@W.T)*n


def resample(traces, rng):
    return traces[np.arange(traces.shape[0])[:,None],rng.integers(0,traces.shape[1],size=traces.shape[:2])]


def features(x,event,angle):
    q=abs(x[:,1:]); bound=np.deg2rad(angle)
    if event=='central':return q[:,1]<bound
    if event=='three_nonanti':return (q<bound).all(axis=1)
    if event=='edge_pair':return (q[:,[0,2]]<bound).all(axis=1)
    raise ValueError('unknown molecular event')


def analyze(traces, centers, force, sample_T, target_T, targets, method='likelihood'):
    k,j,n,_=traces.shape; x=traces.reshape(-1,4); E=x[:,0]
    # Common energy cancels within sample-temperature normalization; restore it for transfer.
    u=force*(1-np.cos(x[:,2]-np.asarray(centers)[:,None]))/(R*sample_T)
    t=E*(1/target_T-1/sample_T)/R
    h=np.stack([features(x,*p) for p in targets]); p,w,overlap=estimate(u,[j*n]*k,t,h,method)
    return p,w,overlap,h


def uncertainty(full, draws):
    """Balanced delete-one-trajectory jackknife (equal replica counts)."""
    arr=np.asarray(draws); n=len(arr)
    if n<3 or arr.shape[1:]!=np.asarray(full).shape:raise ValueError('invalid deletions')
    return np.sqrt((n-1)/n*np.square(arr-arr.mean(0)).sum(0))


def window_panel(traces, centers, force, sample_T, target_T, targets, bootstrap=64):
    k,j,n,_=traces.shape
    if j<3 or bootstrap<2:raise ValueError('replication is required')
    x=traces.reshape(-1,4)
    u=(force*(1-np.cos(x[:,2]-np.asarray(centers)[:,None]))/(R*sample_T)).reshape(k,k,j,n)
    t=(x[:,0]*(1/target_T-1/sample_T)/R).reshape(k,j,n)
    h=np.stack([features(x,*p) for p in targets]).reshape(len(targets),k,j,n)
    def fit(keep,method='likelihood'):
        mask=keep.ravel()
        return estimate(u.reshape(k,-1)[:,mask],keep.sum(axis=(1,2)),t.ravel()[mask],h.reshape(len(h),-1)[:,mask],method)
    all_frames=np.ones((k,j,n),bool)
    p,w,overlap=fit(all_frames); cuts=[]
    for a in range(k):
        row=[]
        for b in range(j):
            keep=all_frames.copy();keep[a,b]=False;row.append(fit(keep)[0])
        cuts.append(uncertainty(p,row)**2)
    jack=np.sqrt(np.sum(cuts,axis=0)); draws=[]; rng=np.random.default_rng(32351)
    for _ in range(bootstrap):
        ix=(np.arange(k)[:,None],rng.integers(j,size=(k,j)))
        draws.append(estimate(u[:,ix[0],ix[1]].reshape(k,-1),[j*n]*k,t[ix].ravel(),h[:,ix[0],ix[1]].reshape(len(h),-1))[0])
    z=w*(h.reshape(len(h),-1)-p[:,None]); w_event=w*h.reshape(len(h),-1)
    # IID snapshot comparator with fixed fitted weights; not MBAR covariance.
    iid=np.linalg.norm(z,axis=1)
    spectral_gap=float(1-np.sort(np.linalg.eigvals(overlap).real)[-2])
    event_replicates=(h.any(axis=-1)).sum(axis=(1,2))
    support=(w_event.sum(1)**2/np.maximum((w_event**2).sum(1),np.finfo(float).tiny))
    half_a=all_frames.copy();half_a[:,:,n//2:]=False
    half_b=~half_a
    return dict(mean=p,jackknife_se=jack,bootstrap_se=np.std(draws,axis=0,ddof=1),iid_se=iid,
                event_replicates=event_replicates,event_frame_ess=support,weight_ess=1/(w@w),
                spectral_gap=spectral_gap,half_shift=np.abs(fit(half_a)[0]-fit(half_b)[0]),
                no_temperature_transfer=estimate(u.reshape(k,-1),[j*n]*k,np.zeros(k*j*n),h.reshape(len(h),-1))[0])


def decide(rows, *, adaptive):
    """Same feasible pool; rank by observed overlap or by validated failure of a shortcut."""
    ok=[r for r in rows if r['supported'] and (not adaptive or r['contrast']>0)]
    if not ok:return None
    k='contrast' if adaptive else 'overlap'
    return max(ok,key=lambda r:(r[k],r['id']))['id']
