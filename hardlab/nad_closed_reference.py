"""Independent dense assembly and propagation for the reduced annular problem."""
from math import cos, pi, sin

import numpy as np
from scipy.linalg import eigh


def dense_predict(params,protocols,*,rotate=0.):
    g0,g1,a,b,w=params; c,s=cos(rotate),sin(rotate); r=np.array([[c,-s],[s,c]])
    theta=np.linspace(-pi,pi,32,endpoint=False); q=np.linspace(-1.2,1.2,7); y=[]
    for center,transverse,momentum,k,time,phase in protocols:
        h=np.zeros((448,448)); az=k/(pi/16)**2; tr=.065/.16
        for m,v in enumerate(q):
            for n,t in enumerate(theta):
                i=(32*m+n)*2; lab=w*t+a*sin(t)+b*v*cos(t); f=g0+g1*v
                z,x=f*cos(lab),f*sin(lab); u=.8*v*v+.12*cos(2*t)+.08*v*cos(t)
                h[i:i+2,i:i+2]=r@np.array([[z,x],[x,-z]])@r.T+np.eye(2)*(u+2*az+2*tr)
                for spin in (0,1):
                    for j in ((n+1)%32,(n-1)%32):h[i+spin,(32*m+j)*2+spin]=-az
                    for j in (m-1,m+1):
                        if 0<=j<7:h[i+spin,(32*j+n)*2+spin]=-tr
        def packet(d):
            t=np.angle(np.exp(1j*(theta-center-d*.62)))
            a=np.outer(np.exp(-((q-transverse)/.44)**2/2),np.exp(-(t/.30)**2/2+1j*d*momentum*t))
            return (a[:,:,None]*r[:,0]).ravel()/np.linalg.norm(a)
        left,right=packet(-1),packet(1)
        if phase is None:start=np.column_stack([left,right])/np.sqrt(2)
        else:
            p=left+np.exp(1j*phase)*right;start=(p/np.linalg.norm(p))[:,None]
        e,u=eigh(h); fin=(u@(np.exp(-1j*time*e)[:,None]*(u.T@start))).reshape(7,32,2,-1)
        lab=np.einsum('qnsk,sa->qnak',fin,r); dens=np.sum(abs(lab)**2,axis=-1)
        y.append([float(dens[lo:hi,4*j:4*j+4,spin].sum()) for lo,hi in ((0,3),(3,7)) for j in range(8) for spin in (0,1)])
    return np.array(y)
