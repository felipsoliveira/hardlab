"""One-dimensional boundary eigenproblems and independent Ritz references."""
from math import atan2, cos, exp, log1p, sin, sqrt
import numpy as np
from scipy.integrate import solve_ivp
from scipy.linalg import eigh
from scipy.optimize import brentq

from .transfer_star import K, _eos


def string_lines(case, w, loaded, _unused=0.):
    x,t0,t1,d0,d1,m = case
    def end(t,d,l):
        k = sqrt(w*d/t)
        return np.array([sin(k*l)/k if k else l, t*cos(k*l)])
    a,b = end(t0,d0,x),end(t1,d1,1-x)
    b[1] *= -1
    a[1] -= w*m*a[0] if loaded else 0.
    return np.column_stack((a,b))


def _assemble(grid, coefficients, k, m):
    # Gauss quadrature of P1 stiffness, potential and weighted mass matrices.
    h = np.diff(grid)
    grad = np.array([-1.,1.])
    for t in (.5-sqrt(1/12),.5+sqrt(1/12)):
        a,b,c = coefficients(grid[:-1]+t*h)
        v = np.array([1-t,t])
        for i in range(2):
            for j in range(2):
                row = np.arange(i,len(grid)-1+i)
                col = np.arange(j,len(grid)-1+j)
                k[row,col] += .5*(a/h*grad[i]*grad[j]+b*h*v[i]*v[j])
                m[row,col] += .5*c*h*v[i]*v[j]


def _eig(k,m,n=1):
    scale = 1/np.sqrt(m.diagonal())
    factor = scale[:,None]*scale
    return eigh(factor*k,factor*m,subset_by_index=(0,n-1),eigvals_only=True)


def string_ritz(case, loaded, n):
    x,t0,t1,d0,d1,point = case
    k,m = np.zeros((2,2*n+1,2*n+1))
    _assemble(np.linspace(0,x,n+1),lambda _:(t0,0.,d0),k[:n+1,:n+1],m[:n+1,:n+1])
    _assemble(np.linspace(x,1,n+1),lambda _:(t1,0.,d1),k[n:,n:],m[n:,n:])
    if loaded:
        m[n,n] += point
    return float(_eig(k[1:-1,1:-1],m[1:-1,1:-1])[0])


class Background:
    """Dense, piecewise TOV background; metric normalized at the surface."""
    def __init__(self, eos, pc, tol=2e-10):
        self.pt,self.jump,low,high = _eos(eos)
        self.layers = []
        self.center = 1e-5
        r = self.center
        law = high if pc>self.pt else low
        self.hc = pc+law[0](pc)
        self.gc = 1/law[1]
        e = self.hc-pc
        v = (pc-K*self.hc*(e+3*pc)*r*r/6,K*e*r**3/3)
        h0 = (low[0](self.pt)+self.pt)
        ht = np.log(h0)/(1+low[1])
        layers = [(self.pt,high,ht),(0.,low,0.)] if pc>self.pt else [(0.,low,0.)]
        for p1,(energy,slope),off in layers:
            def rhs(rad,y):
                p,m = y
                eps = energy(p)
                return [-(eps+p)*(m+K*rad**3*p)/(rad*(rad-2*m)), K*rad**2*eps]
            def edge(rad,y):
                return y[0]-p1
            setattr(edge,'terminal',True)
            setattr(edge,'direction',-1)
            sol = solve_ivp(rhs,(r,1.),v,events=edge,dense_output=True,method='DOP853',rtol=tol,atol=tol*.01)
            if not sol.success or len(sol.t_events[0])!=1 or sol.sol is None:
                raise ValueError('TOV background did not reach pressure event')
            r1 = sol.t_events[0][0]
            self.layers.append((r,r1,sol.sol,energy,slope,off,energy(p1)+p1))
            r,v = r1,sol.y_events[0][0]
        self.radius, self.mass = r,float(v[1])
        self.surface_nu = log1p(-2*self.mass/r)

    def fields(self, i, r):
        _,_,sol,energy,slope,off,ht = self.layers[i]
        p,m = sol(r)
        h = energy(p)+p
        el = r/(r-2*m)
        grav = (m+K*r**3*p)*el/r**2
        nu = self.surface_nu-2*(off+np.log(h/ht)/(1+slope))
        return p,h,el,grav,nu,1/slope

    def jump_coefficient(self):
        if len(self.layers)==1 or not self.jump:
            return 0.
        r=self.layers[0][1]
        _,hi,_,g,_,_ = self.fields(0,r)
        _,ho,_,_,_,_ = self.fields(1,r)
        # Δp is continuous; ξ − Δp/(r p') is continuous in the rapid limit.
        return float((1/hi-1/ho)/(r*g))


def star_lines(bg,w,rapid,cut=0.):
    a,b = star_endpoints(bg,w,cut)
    if rapid:
        a = a + np.array([bg.jump_coefficient()*a[1],0.])
    return np.column_stack((a,b))


def star_endpoints(bg, w, cut=0.):
    cut=max(cut,bg.center)
    def at(i,lo,hi,initial):
        def rhs(r,y):
            p,h,el,g,nu,cs = bg.fields(i,r)
            xi,dp=y
            return [(-3/r+g)*xi-dp/(r*h*cs),
                    h*(w*el*np.exp(-nu)*r+4*g+r*g*g-2*K*el*p*r)*xi + (-g-K*h*r*el)*dp]
        sol=solve_ivp(rhs,(lo,hi),initial,rtol=1e-8,atol=1e-10,method='DOP853')
        if not sol.success:
            raise ValueError('mode shooting failed')
        return sol.y[:,-1]
    join=bg.layers[0][1] if len(bg.layers)==2 else .5*bg.radius
    a=at(0,cut,join,(1.,-3*bg.hc*bg.gc))
    b=at(len(bg.layers)-1,bg.radius,join,(1.,0.))
    return a,b


def star_ritz(bg,rapid,n,nev=1):
    # ζ = r³e^(−ν/2) ξ. Its flux is −e^(λ/2+ν) Δp.
    split = rapid and len(bg.layers)==2 and bg.jump>0
    size = len(bg.layers)*n+1+int(split)
    k,m=np.zeros((2,size,size))
    for i,(lo,hi,*_) in enumerate(bg.layers):
        def coefficients(r):
            p,h,el,g,nu,cs=bg.fields(i,r)
            f=np.exp(1.5*nu)*np.sqrt(el)/r**2
            return f*h*cs, -f*h*(g*g+4*g/r-2*K*el*p), f*h*el*np.exp(-nu)
        if i==0:
            lo = max(lo,.001*bg.radius)
        begin=i*(n+int(split))
        sl=slice(begin,begin+n+1)
        _assemble(np.linspace(lo,hi,n+1),coefficients,k[sl,sl],m[sl,sl])
    if split:
        r=bg.layers[0][1]
        _, hi, el, g, nu, _ = bg.fields(0,r)
        compliance=r*r*np.exp(-1.5*nu)*bg.jump/(np.sqrt(el)*g*hi*(hi-bg.jump))
        if compliance<=0:
            raise ValueError('nonpositive interface compliance')
        k[n:n+2,n:n+2]+=np.array([[1.,-1.],[-1.,1.]])/compliance
    return _eig(k[1:,1:],m[1:,1:],nev)


def surface_residual(bg,w,rapid):
    """Outward shooting without the synthesized matching determinant."""
    r0=bg.center
    _,h,el,_,nu,c=bg.fields(0,r0)
    v=(r0**3*np.exp(-nu/2),3*h*c*np.sqrt(el)*np.exp(nu))
    for i,(lo,hi,*_) in enumerate(bg.layers):
        def rhs(r,y):
            p,h,el,g,nu,cs=bg.fields(i,r)
            scale=np.exp(1.5*nu)*np.sqrt(el)/r**2
            z,f=y
            return (f/(h*cs*scale),-h*scale*(g*g+4*g/r-2*K*el*p+w*el*np.exp(-nu))*z)
        sol=solve_ivp(rhs,(lo,hi),v,rtol=2e-9,atol=(1e-15,1e-11),method='DOP853')
        if not sol.success:
            raise ValueError('outward radial integration failed')
        z,f=sol.y[:,-1]
        if rapid and i==0 and len(bg.layers)==2 and bg.jump:
            _,ht,el,g,nu,_=bg.fields(i,hi)
            z+=f*hi*hi*np.exp(-1.5*nu)*bg.jump/(np.sqrt(el)*g*ht*(ht-bg.jump))
        v=(z,f)
    return float(v[1])


def level_crossings(f, grid, value):
    """All sampled sign brackets; not a guarantee against unseen extrema."""
    d = [f(float(t))-value for t in grid]
    out=[]
    for i,(a,b) in enumerate(zip(grid[:-1],grid[1:],strict=True)):
        if d[i]==0.:
            out.append((float(a),float(a),float(a)))
        if d[i]*d[i+1]<0:
            out.append((float(brentq(lambda x:f(x)-value,a,b,xtol=1e-11)),float(a),float(b)))
    if d[-1]==0.:
        out.append((float(grid[-1]),)*3)
    return out


def zero_angle(bg,rapid,cut,rtol):
    """Continuous Prüfer angle from the regular center at ω²=0."""
    unit=bg.radius**3
    _,h,el,_,nu,c=bg.fields(0,cut)
    theta=atan2(cut**3*exp(-nu/2)/unit,3*h*c*sqrt(el)*exp(nu))
    for i,(lo,hi,*_) in enumerate(bg.layers):
        def rhs(r,y):
            p,h,el,g,nu,cs=bg.fields(i,r)
            a=exp(1.5*nu)*sqrt(el)*h/r**2
            # For λ=0 the squared angle weights multiply positive coefficients.
            return [cos(y[0])**2/(unit*cs*a) + unit*a*(g*g+4*g/r-2*K*el*p)*sin(y[0])**2]
        sol=solve_ivp(rhs,(max(lo,cut),hi),[theta],rtol=rtol,atol=rtol*.01,method='DOP853')
        theta1=float(sol.y[0,-1])
        if not sol.success or theta1<theta:
            raise ValueError('non-monotone zero-energy phase')
        theta=theta1
        if rapid and i==0 and len(bg.layers)==2 and bg.jump:
            _,ht,el,g,nu,_=bg.fields(i,hi)
            eff=hi**2*exp(-1.5*nu)*bg.jump/(unit*sqrt(el)*g*ht*(ht-bg.jump))
            theta+=atan2(eff*cos(theta)**2,1+eff*sin(theta)*cos(theta))
    return theta
