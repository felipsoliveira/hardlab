"""Electronic transport on prescribed paths; energies in eV, times in fs."""
import numpy as np
from scipy.integrate import solve_ivp
from scipy.linalg import eigh
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import expm_multiply
from scipy.spatial.transform import Rotation

HBAR = 0.6582119569


def overlap(mo_cross, left, right):
    """Three singlet roots in CAS(2,2), including doubly occupied core."""
    m=np.asarray(mo_cross); n=len(m)-2
    idx=np.column_stack((np.tile(np.arange(n),(2,1)), (n,n+1)))
    d=np.linalg.det(m[idx[:,None,:,None],idx[None,:,None,:]])
    return np.einsum('aij,ik,jl,bkl->ab',left,d,d,right,optimize=True)


def frames(links):
    u,_,v=np.linalg.svd(links)
    q=[np.eye(links.shape[-1])]
    for step in u@v:q.append(q[-1]@step)
    return np.array(q)


def evolve(e, q, reference=False):
    h=(q*(e-e[:, :1])[:,None,:])@q.conj().swapaxes(-1,-2)
    p=q[0].astype(complex); out=[abs(q[0].conj().T@p)**2]
    dt=.5/HBAR
    for i,(a,b) in enumerate(zip(h,h[1:])):
        if reference:
            s=solve_ivp(lambda t,y:(-1j*dt*((1-t)*a+t*b)@y.reshape(p.shape)).ravel(),(0.,1.),p.ravel(),method='DOP853',rtol=1e-11,atol=1e-12)
            if not s.success:raise RuntimeError(s.message)
            p=s.y[:,-1].reshape(p.shape)
        else:
            for j in range(32):
                f=(j+.5)/32; w,v=eigh((1-f)*a+f*b);p=(v*np.exp(-1j*dt*w/32))@v.conj().T@p
        out.append(abs(q[i+1].conj().T@p)**2)
    return np.array(out)[::2]


def transport(energies, links, reference=False):
    return evolve(energies,frames(links),reference)


def endpoint_model(energies, links):
    """Adiabatic phases integrated by Simpson, with symmetric endpoint mixing."""
    e=energies-energies[:, :1]; u,_,v=np.linalg.svd(links); p=np.eye(e.shape[1],dtype=complex); out=[abs(p)**2]
    for i,s in enumerate(u@v):
        a,b,c=e[2*i:2*i+3]; left=(5*a+8*b-c)/12; right=(-a+8*b+5*c)/12
        p=np.exp(-.5j*right/HBAR)[:,None]*(s.T@(np.exp(-.5j*left/HBAR)[:,None]*p))
        out.append(abs(p)**2)
    return np.array(out)


def anchored_model(energies, anchor_links, mode, *, return_frames=False):
    q=frames(anchor_links); e=energies; dense=[q[0]]
    for i,(a,b) in enumerate(zip(q,q[1:])):
        if mode=='geodesic':
            # Choose matching signs before interpolating SO(3); the final anchor
            # remains in its original convention. Populations are sign invariant.
            link=a.T@b; sign=np.where(np.diag(link)<0,-1.,1.)
            if np.linalg.det(link*sign)<0:sign[np.argmin(abs(np.diag(link)))]*=-1
            mid=a@Rotation.from_rotvec(Rotation.from_matrix(link*sign).as_rotvec()/2).as_matrix()
        elif mode=='matrix':
            h=(a*e[2*i])@a.T+(b*e[2*i+2])@b.T
            _,mid=eigh(h)
        else:raise ValueError('unknown artifact')
        dense.extend((mid,b))
    q=np.array(dense); p=evolve(e,q)
    return (p,q) if return_frames else p


def predict_file(source, out, mode):
    with np.load(source,allow_pickle=False) as f:
        e,s,t=(f[k] for k in ('energy_eV','links','time_fs'))
    if e.shape!=(7,3) or s.shape!=(3,3,3) or any(not np.isfinite(x).all() for x in (e,s)):
        raise ValueError('expected seven finite three-root spectra and three overlaps')
    if t.shape!=(7,) or not np.allclose(np.diff(t),.5,rtol=0,atol=1e-9):
        raise ValueError('expected 0.5 fs spacing')
    p,q=anchored_model(e,s,mode,return_frames=True)
    with open(out,'xb') as f:
        np.savez(f,population=p,frame=q,hamiltonian_eV=(q*e[:,None,:])@q.swapaxes(-1,-2),time_fs=t)


def score_model(e,h,q,reference):
    if any(x.shape!=(7,3,3) or not np.isfinite(x).all() for x in (q,h)):
        raise ValueError('invalid matrix model')
    adj=q.conj().swapaxes(-1,-2)
    if not np.allclose(adj@q,np.eye(3),atol=1e-8,rtol=0):raise ValueError('frame is not orthonormal')
    if not np.allclose(h,(q*e[:,None,:])@adj,atol=1e-8,rtol=0):raise ValueError('model does not reproduce the spectrum in its declared frame')
    return float(np.max(abs(evolve(e,q,reference=True)-reference)))


def ring(n, *, kinetic_scale=.08, coupling=1.):
    """Isospectral vibronic controls: identical radial energies, different transport."""
    x=np.arange(n)*(2*np.pi/n); x=x-np.pi; dx=2*np.pi/n
    eye=np.eye(n); kinetic=kinetic_scale*(2*eye-np.roll(eye,1,axis=0)-np.roll(eye,-1,axis=0))/dx**2
    obs=[]; mixed=[]; hol=[]; spectra=[]; error=[]
    for y in (np.sin(x),abs(np.sin(x))):
        z=coupling*np.cos(x); y=coupling*y; v=np.array([[z,y],[y,-z]]).transpose(2,0,1); e,u=np.linalg.eigh(v); spectra.append(e)
        low=u[:,:,0]; hol.append(int(np.prod(np.sign(np.sum(low*np.roll(low,1,axis=0),axis=1)))))
        h=np.kron(kinetic,np.eye(2)); ii=np.arange(n)*2; h[ii,ii]+=z;h[ii+1,ii+1]-=z;h[ii,ii+1]+=y;h[ii+1,ii]+=y
        # Two coherent arms initiated with the same low-band phase near x=0.
        low*=np.where(low[:,1:]<0,-1,1)
        left=np.exp(-((x+.65)/.22)**2/2-1j*6*(x+.65)); right=np.exp(-((x-.65)/.22)**2/2+1j*6*(x-.65))
        p=(np.column_stack((left+right,left,right))[:,None,:]*low[:,:,None]).reshape(-1,3)
        p/=np.linalg.norm(p,axis=0)
        t=(np.pi-.65)/(12*kinetic_scale); end=expm_multiply((-1j*t)*csr_matrix(h),p); w,vec=eigh(h)
        second=vec@(np.exp(-1j*t*w)[:,None]*(vec.T@p)); error.append(float(np.max(abs(end-second))))
        numbers=np.sum(abs(end.reshape(n,2,3)[abs(x)>np.pi-.35])**2,axis=(0,1))
        obs.append(float(numbers[0])); mixed.append(float(np.mean(numbers[1:])))
    return dict(n=n,holonomy=hol,detector_probability=obs,detector_contrast=abs(obs[0]-obs[1]),
                incoherent_probability=mixed,interference_interaction=(obs[0]-obs[1])-(mixed[0]-mixed[1]),
                spectrum_max_delta=float(np.max(abs(spectra[0]-spectra[1]))),method_max_delta=max(error))


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input');p.add_argument('output');p.add_argument('--mode',choices=('geodesic','matrix'),required=True)
    a=p.parse_args();predict_file(a.input,a.output,a.mode)
