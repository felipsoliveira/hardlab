"""Small Hermite-Galerkin baseline for the inert two-channel model.

Whole-line basis: use only when its truncation of the finite-box boundary
condition is validated against finite-box references.
"""
import numpy as np
from scipy.linalg import eigh
from scipy.special import roots_hermite


def oscillator_basis(data, n):
    k, shift = data['k'], data['shift']
    z, w = roots_hermite(2*n)
    phi = np.empty((z.size,n)); phi[:,0] = np.pi**(-.25); phi[:,1] = np.sqrt(2)*z*phi[:,0]
    for j in range(2,n):
        phi[:,j] = np.sqrt(2/j)*z*phi[:,j-1] - np.sqrt((j-1)/j)*phi[:,j-2]
    out = []
    for m, field in zip(data['masses'],data['fields'],strict=True):
        omega = np.sqrt(k/m); scale = 1/np.sqrt(m*omega)
        X = np.diag(scale*np.sqrt(np.arange(1,n)/2),1); X += X.T
        H0 = np.diag(omega*(np.arange(n)+.5)+.5*k*shift**2)
        C = phi.T @ ((w*data['coupling']*np.exp(-(scale*z)**2/5))[:,None]*phi)
        H = np.block([[H0+k*shift*X,C],[C,H0-k*shift*X+(data['bias']+field)*np.eye(n)]])
        vals,Y = eigh(H,subset_by_index=[0,5]); gaps = vals[1:]-vals[0]
        d0 = np.r_[X@Y[:n,0],X@Y[n:,0]+.7*Y[n:,0]]
        out.append(dict(gaps=gaps.tolist(),weights=(gaps*(Y[:,1:].T@d0)**2).tolist(),channel1=np.sum(Y[n:]**2,axis=0).tolist()))
    return out
