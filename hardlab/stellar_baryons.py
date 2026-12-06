"""Baryon normalization and two independent TOV volume integrations for CSS."""
from math import sqrt

import numpy as np
from scipy.integrate import solve_ivp

from .stellar_modes import Background
from .transfer_star import K


def densities(eos):
    pt,delta,s0,s1 = eos
    ht=1.+pt*(1.+1./s0)
    nt=ht**(1./(1.+s0))
    return (lambda p:(1.+p*(1.+1./s0))**(1./(1.+s0)),
            lambda p:nt*(1.+delta/ht)*(1.+(p-pt)*(1.+1./s1)/(ht+delta))**(1./(1.+s1)))


_X,_W=np.polynomial.legendre.leggauss(32)


def _shells(eos,bg):
    laws=densities(eos)
    seq=laws[::-1] if len(bg.layers)==2 else laws[:1]
    counts=[]
    for (a,b,sol,*_),law in zip(bg.layers,seq,strict=True):
        r=.5*(b-a)*_X + .5*(a+b)
        p,m=sol(r)
        counts.append(float(.5*(b-a)*np.dot(_W,K*r*r*law(p)/np.sqrt(1.-2.*m/r))))
    center=float(K*bg.center**3*seq[0](bg.layers[0][2](bg.center)[0])/3.)
    return counts,center


def inventory(eos,bg):
    counts,center=_shells(eos,bg)
    if eos[1]>0. and len(counts)==2:
        return counts[0]+center,counts[1]
    return 0.,sum(counts)+center


def baryons(eos,bg):
    counts,center=_shells(eos,bg)
    return sum(counts)+center


def pressure_baryons(eos,pc):
    pt,delta,s0,s1=eos
    def inner(p):
        return 1.+pt/s0+delta+(p-pt)/s1
    def outer(p):
        return 1.+p/s0
    # Same first law, integrated as a state rather than a pre-normalized density formula.
    # Pressure variable z=sqrt(pc-p) regularizes the leading central radius.
    pieces=[(pt,inner,s1),(0.,outer,s0)] if pc>pt else [(0.,outer,s0)]
    _,law,s=pieces[0]
    e=law(pc)
    n=1.  # Arbitrary central normalization; fix n(0 pressure)=1 at the end.
    r0=2e-5
    z0=r0*sqrt(K*(e+pc)*(e+3*pc)/6.)
    state=(r0,K*e*r0**3/3.,K*n*r0**3/3.,n)
    for idx,(end,law,s) in enumerate(pieces):
        def rhs(z,x):
            r,m,_,nj=x
            p=pc-z*z
            e=law(p)
            dr=2.*z*r*(r-2.*m)/((p+e)*(m+K*r**3*p))
            return (dr,K*r*r*e*dr,K*r*r*nj*dr/sqrt(1.-2.*m/r),-2.*z*nj/(s*(p+e)))
        zf=sqrt(pc-end)
        sol=solve_ivp(rhs,(z0,zf),state,rtol=4e-10,atol=4e-13,method='RK45')
        if not sol.success:
            raise ValueError('pressure-coordinate integration failed')
        r,m,num,n=map(float,sol.y[:,-1]);z0=zf
        if idx==0 and len(pieces)==2:
            n*= (outer(pt)+pt)/(inner(pt)+pt)
        state=(r,m,num,n)
    r,m,num,ns=state
    return num/ns,m,r


def first_law(eos,p):
    left,mid,right=(Background(eos,x) for x in (p-3e-5,p,p+3e-5))
    dN=baryons(eos,right)-baryons(eos,left)
    return abs((right.mass-left.mass)/dN/sqrt(1.-2.*mid.mass/mid.radius)-1.)
