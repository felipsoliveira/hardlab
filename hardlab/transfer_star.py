"""Spherical compact-star equilibrium and static tides in G=c=epsilon_surface=1."""
from math import log1p, pi
import numpy as np
from scipy.integrate import solve_ivp

K = 4*pi


def _eos(eos):
    pt, jump, low_speed, high_speed = eos
    low = lambda p: 1 + p/low_speed
    high = lambda p: low(pt) + jump + (p-pt)/high_speed
    return pt, jump, (low,1/low_speed), (high,1/high_speed)


def _lambda(c,y):
    b = 1 - 2*c
    a = 2 - y + 2*c*(y-1)
    return (16/15 * b*b*a / (2*c*(6-3*y+3*c*(5*y-8))
            +4*c**3*(13-11*y+c*(3*y-2)+2*c*c*(1+y)) + 3*b*b*a*log1p(-2*c)))


def star(eos, pc, mode):
    if mode not in ('matched','omitted','legacy'):
        raise ValueError('unknown interface method')
    pt, jump, low, high = _eos(eos)
    r = 1e-5
    e = (high if pc>pt else low)[0](pc)
    state = (pc - 2*pi*(e+pc)*(e/3+pc)*r*r, K*e*r**3/3, 2.)
    segments = [(pt, high, jump),(0.,low,1.)] if pc>pt else [(0.,low,1.)]
    for bound,(energy,slope),drop in segments:
        def fun(r,v):
            p,m,y = v
            eps = energy(p)
            b = 1 - 2*m/r
            grav = (m+K*r**3*p)/(r*r*b)
            f = (1 - K*r*r*(eps-p))/b
            q_r2 = (K*r*r*(5*eps+9*p+(eps+p)*slope)-6)/b - (2*r*grav)**2
            total = (p+eps)*grav
            return [-total,K*r*r*eps,-(y*y + f*y + q_r2)/r]
        def end(r,v):
            return v[0]-bound
        setattr(end, 'terminal', True)
        setattr(end, 'direction', -1)
        sol = solve_ivp(fun,(r,1.),state,events=end,rtol=2e-9,atol=2e-11,method='DOP853')
        if not sol.success or len(sol.t_events[0])!=1:
            raise ValueError('integration did not reach interface')
        r = sol.t_events[0][0]
        _,m,y = sol.y_events[0][0]
        # Surface jump is retained in every arm; only the internal rule varies.
        if bound == 0 or mode != 'omitted':
            y -= K*r**3*drop/(m + (K*r**3*bound if mode!='legacy' else 0.))
        state = (bound,m,y)
    _,m,y = state
    return float(m), float(r), _lambda(m/r,y)


def smooth_star(eos, pc, width):
    """Separate pressure-coordinate integrator, with a finite EOS layer and H, rH'."""
    pt, _, low, high = _eos(eos)
    e = (high if pc>pt else low)[0](pc)
    r0 = 2e-5
    p0 = pc - (e+pc)*(e+3*pc)*K*r0*r0/6
    v0 = [r0,K*e*r0**3/3,1.,2.]
    # Refuse cases centred in an unresolved transition layer.
    if pc >= pt-width:
        assert p0 > pt+width > pt-width > 0
        edges = [pt+width,pt-width,0.]
        e0,e1 = low[0](pt-width),high[0](pt+width)
        slope = (e1-e0)/(2*width)
        laws = [high,(lambda p:e0+slope*(p-(pt-width)), slope),low]
    else:
        edges,laws = [0.],[low]
    for p1,(energy,dedp) in zip(edges,laws,strict=True):
        def ode(p,v):
            r,m,H,k = v
            eps=energy(p)
            scale=r*(r-2*m)/(m+K*r**3*p)
            radial=-scale/(p+eps)
            b=r/(r-2*m)
            f=b*(1-K*r*r*(eps-p))
            z=K*r*r*b*(5*eps+9*p+(eps+p)*dedp) - 6*b - 4*(r/scale)**2
            return [radial,K*r*r*eps*radial,k/r*radial,(-f*k-z*H)/r*radial]
        s = solve_ivp(ode,(p0,p1),v0,method='RK45',atol=1e-12,rtol=2e-9)
        if not s.success:
            raise ValueError('regularized reference integration failed')
        v0 = s.y[:,-1]
        p0 = p1
    r,m,H,k = v0
    # Match metric perturbation to vacuum across the self-bound surface.
    y = k/H-K*r**3/m
    return float(m),float(r),_lambda(m/r,y)


def binary(left,right):
    m1,_,l1=left
    m2,_,l2=right
    return 16/13*((m1+12*m2)*m1**4*l1 +(m2+12*m1)*m2**4*l2)/(m1+m2)**5


EOS = {'continuous':(.12,0.,.42,.9), 'transition':(.12,.65,.42,.9), 'strong':(.22,1.05,.42,.9)}
PCS = (.38,.63)


def prediction(mode):
    return {key:[star(eos,p,mode) for p in PCS] for key,eos in EOS.items()}


def reference(width):
    return {key:[smooth_star(eos,p,width) for p in PCS] for key,eos in EOS.items()}


def star_errors(observed,expected):
    if observed.keys() != expected.keys():
        raise ValueError('case mismatch')
    lim=np.asarray((.001,.001,.005,.005))
    rows=[]
    for key,a in observed.items():
        b=expected[key]
        if np.shape(a) != (2,3) or not np.isfinite(a).all() or np.min(a)<=0:
            raise ValueError('invalid stellar artifact')
        x=np.r_[np.max(abs(np.array(a)/np.array(b)-1),axis=0),abs(binary(*a)/binary(*b)-1)]
        rows.append({'case':key,'relative_errors':x.tolist(),'pass':bool((x<=lim).all())})
    return rows
