"""Original inert-model scientific workflows: no external simulator or agent calls."""
import numpy as np
from scipy.linalg import eigh, expm
from scipy.fft import dst
from scipy.stats import poisson


def kinetic_data(g):
    a,b,c,d=np.asarray(g)
    rng=np.random.default_rng(7129)
    n=16
    edges=[]
    for i in range(n):
        for j in range(i+1,n):
            if (j-i)%n not in (1,2,n-1,n-2) and (i+j)%7!=0:continue
            k=np.exp(-2.8*c*rng.random())
            drive=3*a*np.sin(.9*i-.75*j)+.3*(i-j)/n
            edges.append([i,j,float(k*np.exp(drive)),float(k*np.exp(-drive))])
    return dict(n=n,edges=edges,source=[0,1],target=[8,9],times=[.11,.6,2.4],protocols=[{'scale':float(s),'directed':x} for s,x in [(1,[]),(.05+.5*b,[[3,5],[5,3],[7,9]]),(.05+.4*d,[[1,3],[14,0],[12,14]])]])


def rate_matrix(data, protocol):
    q=np.zeros((data['n'],data['n']))
    for i,j,k,l in data['edges']:q[i,j]=k;q[j,i]=l
    for i,j in protocol['directed']:q[i,j]*=protocol['scale']
    q-=np.diag(q.sum(1));return q


def series(P, b):
    # Sum the absorbing-chain series by doubling: b+Pb+...+P^(2^k-1)b.
    for _ in range(32):
        inc=P@b;b=b+inc;P=P@P
        if np.max(abs(inc))<2e-14:return b
    raise ArithmeticError('absorbing series failed to converge')


def kinetics(data, mode='direct'):
    a=data['source'];b=data['target'];n=data['n']; u=sorted(set(range(n))-set(a+b)); v=sorted(set(range(n))-set(b)); ts=data['times']; rows=[]
    for p in data['protocols']:
        q=rate_matrix(data,p); lam=1.01*max(-q.diagonal()); E=np.eye(n)+q/lam
        if mode=='pathsum':
            # Eigenvector of the uniformized chain (as opposed to replacing a balance equation).
            values,V=np.linalg.eig(E.T); pi=V[:,np.argmin(abs(values-1))].real;pi/=pi.sum()
        else:
            M=q.T.copy();M[-1]=1; rhs=np.zeros(n);rhs[-1]=1;pi=np.linalg.solve(M,rhs)
        rev=q.T*pi[None,:]/pi[:,None]
        plus=np.zeros(n);minus=np.zeros(n);plus[b]=1;minus[a]=1
        P=E[np.ix_(v,v)]
        if mode=='pathsum':
            plus[u]=series(E[np.ix_(u,u)],E[np.ix_(u,b)].sum(1)); R=np.eye(n)+rev/lam;minus[u]=series(R[np.ix_(u,u)],R[np.ix_(u,a)].sum(1))
            m=series(P,np.ones(len(v)))/lam
        else:
            K=q[np.ix_(u,u)]; plus[u]=np.linalg.solve(-K,q[np.ix_(u,b)].sum(1));minus[u]=np.linalg.solve(-rev[np.ix_(u,u)],rev[np.ix_(u,a)].sum(1));m=np.linalg.solve(-q[np.ix_(v,v)],np.ones(len(v)))
            if mode=='reversible':minus=1-plus
        assert np.max(abs(pi@q))<1e-10
        F=pi[:,None]*minus[:,None]*q*plus[None,:];np.fill_diagonal(F,0); current=F-F.T
        if mode!='reversible':assert np.max(abs(current.sum(1)[u]))<1e-10
        cdf=[]; ix=[v.index(x) for x in a]; start=np.zeros(len(v));start[ix]=1/len(ix)
        for t in ts:
            if mode=='pathsum':
                K=np.arange(int(poisson.isf(1e-14,lam*t))+1);weights=poisson.pmf(K,lam*t);s=0.;f=start.copy()
                for w in weights:s+=w*f.sum();f=f@P
            else:s=start@expm(q[np.ix_(v,v)]*t)@np.ones(len(v))
            cdf.append(1-s)
        rows.append(dict(rate=float(F[a,:].sum()),reactive_population=float(np.dot(pi,plus*minus)),mfpt=float(start@m),cdf=cdf,currents=[float(current[i,j]) for i,j,_,_ in data['edges']]))
    return rows


def vibronic_data(g):
    a,b,c,d=np.asarray(g)
    return dict(half_width=9.,k=float(.65+.65*a),shift=float(.7+1.1*b),coupling=float(.045+.38*c),bias=float(-.3+.6*d),masses=[.85,1.5,2.1],fields=[-.31,0,.19])


def vibronic(data,n,mode='sine'):
    L=data['half_width'];h=2*L/(n+1);x=-L+h*np.arange(1,n+1);k=data['k'];q=data['shift'];v0=.5*k*(x+q)**2;v1=.5*k*(x-q)**2+data['bias']; w=data['coupling']*np.exp(-x*x/5)
    rows=[]
    for m,field in zip(data['masses'],data['fields'],strict=True):
        v=v1+field
        if mode=='fd':
            # Fourth-order centered stencil, odd reflection about Dirichlet endpoints.
            T=np.diag(np.full(n,30.))+np.diag(np.full(n-1,-16.),1)+np.diag(np.full(n-1,-16.),-1)+np.diag(np.ones(n-2),2)+np.diag(np.ones(n-2),-2)
            T[0,0]-=1;T[-1,-1]-=1;T/=24*m*h*h
        else:
            U=dst(np.eye(n),type=1,norm='ortho'); T=(U*((np.pi*np.arange(1,n+1)/(2*L))**2/(2*m)))@U.T
        if mode=='adiabatic':
            low=(v0+v)/2-np.sqrt((v0-v)**2/4+w*w);vals,Y=eigh(T+np.diag(low),subset_by_index=[0,5]);p=(1+(v0-v)/np.sqrt((v0-v)**2+4*w*w))/2;Y=np.concatenate([Y*np.sqrt(1-p[:,None]),Y*np.sqrt(p[:,None])])
        else:
            H=np.block([[T+np.diag(v0),np.diag(w)],[np.diag(w),T+np.diag(v)]]);vals,Y=eigh(H,subset_by_index=[0,5]);
        assert np.max(abs(Y.T@Y-np.eye(6)))<1e-9
        gaps=vals[1:]-vals[0]; dip=np.r_[x,x+.7];osc=gaps*((Y[:,1:].T@(dip*Y[:,0]))**2)
        rows.append(dict(gaps=gaps.tolist(),weights=osc.tolist(),channel1=np.sum(Y[n:,:]**2,axis=0).tolist()))
    return rows


def vector(rows):
    return np.array([v for row in rows for value in row.values() for v in (value if isinstance(value,list) else [value])])


def design(family,g,*,fine=False):
    if family=='kinetics':
        d=kinetic_data(g); a=kinetics(d); b=kinetics(d,'pathsum'); c=kinetics(d,'reversible');tol=1e-8
        # Relative sensitivity of reactive population plus signed current under drive.
        gap=np.median([abs(x['reactive_population']-y['reactive_population'])/x['reactive_population'] for x,y in zip(a,c)]); measure=[float(min(1,np.ptp([x['rate'] for x in a])/max(x['rate'] for x in a))),float(max(x['reactive_population'] for x in a))]
    else:
        d=vibronic_data(g);a=vibronic(d,100 if fine else 54); b=vibronic(d,220 if fine else 104,'fd');c=vibronic(d,100 if fine else 54,'adiabatic');tol=0.001
        gap=np.median([np.linalg.norm(np.array(x['gaps'])-y['gaps'])/np.linalg.norm(x['gaps']) for x,y in zip(a,c)]); measure=[float(np.mean(a[0]['channel1'])),float(min(.999,np.min(a[0]['gaps']))) ]
    delta=float(np.max(abs(vector(a)-vector(b)))); contrast=float(np.max(abs(vector(a)-vector(c))))
    return dict(data=d,reference=a,alternative=b,shortcut=c,margin=float(gap),measures=measure,disagreement=delta,contrast=contrast,tolerance=tol,eligible=bool(delta<tol/4 and contrast>4*tol))
