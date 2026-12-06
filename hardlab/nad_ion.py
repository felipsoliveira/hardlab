"""Valahu et al. two-mode JT analog; times in ms, Hamiltonian in rad/ms."""
import numpy as np
from scipy.linalg import eigh
from scipy.sparse import diags, eye, kron
from scipy.sparse.linalg import expm_multiply
from scipy.special import eval_hermite, gammaln


def marginal(n,x,t,*,coupling=2*np.pi,dense=False,interaction=False):
    j=np.arange(n); eye_n=eye(n); clock=(j[:,None]+j).ravel().repeat(2)*2*np.pi/1.5
    q=diags([np.sqrt(j[1:]/2)]*2,[-1,1]); sx=np.array([[0,1],[1,0]]); sz=np.diag([1.,-1.]);
    v=kron(kron(q,eye_n),sz)+kron(kron(eye_n,q),sx)
    h=(diags(clock)+coupling*v).tocsr()
    c=np.zeros((n,n,2),dtype=complex); alpha=-1.5/np.sqrt(2)
    c[:,0,0]=alpha**j*np.exp(-.5*(alpha**2+gammaln(j+1))); c=c.ravel();c/=np.linalg.norm(c)
    if dense:
        w,u=eigh(h.toarray()); states=[u@(np.exp(-1j*w*s)*(u.T@c)) for s in t]
    else:states=[c if s==0 else expm_multiply(-1j*s*h,c) for s in t]
    if interaction:states=[p*np.exp(1j*s*clock) for p,s in zip(states,t,strict=True)]
    phi=eval_hermite(j[:,None],x)*np.exp(-.5*(x*x+j[:,None]*np.log(2)+gammaln(j[:,None]+1)))/np.pi**.25
    return np.sum(abs(np.einsum('taib,ix->tabx',np.array(states).reshape(-1,n,n,2),phi))**2,axis=(1,2))
