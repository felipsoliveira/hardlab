"""Specular neutron reflectivity for stratified samples, no fitted data bundled."""
import numpy as np
from scipy.special import roots_hermitenorm

_NODES, _WEIGHTS = roots_hermitenorm(31)
_WEIGHTS /= _WEIGHTS.sum()


def _wave(q, sld):
    q = np.asarray(q)
    rho = np.asarray(sld)
    return np.sqrt((q[..., None]/2)**2 - 4e-6*np.pi*(rho-rho[0]) + 0j)


def parratt(q, sld, thickness, roughness):
    """Recursive reflection amplitude, with Nevot–Croce roughness."""
    k = _wave(q, sld)
    r = np.zeros(k.shape[:-1], dtype=complex)
    for j in range(len(sld)-2, -1, -1):
        a, b = k[..., j], k[..., j+1]
        f = np.divide(a-b, a+b, out=np.zeros_like(a), where=a+b!=0)
        f *= np.exp(-2*a*b*roughness[j]**2)
        if j < len(thickness):
            r *= np.exp(2j*b*thickness[j])
        r = (f+r)/(1+f*r)
    return abs(r)**2


def abeles(q, sld, thickness, roughness):
    """Product of interface and propagation matrices for the same slab model."""
    q = np.asarray(q)
    r = np.asarray(sld)*1e-6
    wave = np.sqrt(.25*q[..., None]**2 + 4*np.pi*(r[0]-r) + 0j)
    m = np.broadcast_to(np.eye(2, dtype=complex), q.shape+(2,2)).copy()
    for j, sigma in enumerate(roughness):
        a, b = wave[..., j], wave[..., j+1]
        rho = np.divide(a-b, a+b, out=np.zeros_like(a), where=a+b!=0)*np.exp(-2*sigma*sigma*a*b)
        interface = np.ones_like(m)
        interface[..., 0, 1] = interface[..., 1, 0] = rho
        m = m @ interface
        if j < len(thickness):
            m[..., :, 1] *= np.exp(2j*thickness[j]*b)[..., None]
    return abs(m[..., 1, 0]/m[..., 0, 0])**2


def smear(q, fwhm, kernel):
    """Instrument convolution with normalized pointwise Gaussian resolution."""
    x = np.asarray(q)[..., None] + np.asarray(fwhm)[..., None]*_NODES/np.sqrt(8*np.log(2))
    return np.sum(kernel(x)*_WEIGHTS, axis=-1)
