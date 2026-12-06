"""Depth/transport replay of the one-dimensional shallow-water equations (g=1)."""
import numpy as np


def simulate(x, z, h, q, final, mode):
    if mode not in ('reconstruct','centered','flat'):
        raise ValueError('unknown flux')
    h, q = h.copy(), q.copy()
    dx = x[1] - x[0]
    t = 0.
    adj = np.pad(z, 1, mode='edge')
    slope = (adj[2:]-adj[:-2])/(2*dx)
    for _ in range(10000):
        if t >= final:
            return h, q
        if not np.isfinite(h).all() or not np.isfinite(q).all() or min(h) < -1e-12:
            raise ValueError('inadmissible depth/momentum')
        velocity = np.divide(q,h,out=np.zeros_like(q),where=h>1e-9)
        dt = min(final-t, .42*dx/max(1e-9, max(abs(velocity)+np.sqrt(h))))
        hh, u = np.pad(h,1,mode='edge'), np.r_[-velocity[0],velocity,-velocity[-1]]
        if mode == 'reconstruct':
            top = np.maximum(adj[:-1],adj[1:])
            l = np.maximum(hh[:-1] + adj[:-1]-top,0.)
            r = np.maximum(hh[1:] + adj[1:]-top,0.)
        else:
            l,r = hh[:-1],hh[1:]
        vl,vr = u[:-1],u[1:]
        speed = np.maximum(abs(vl)+np.sqrt(l),abs(vr)+np.sqrt(r))
        f0 = .5*(l*vl+r*vr-speed*(r-l))
        f1 = .5*(l*(vl*vl+.5*l)+r*(vr*vr+.5*r)-speed*(r*vr-l*vl))
        if mode == 'reconstruct':
            difference = f1[1:] + .5*(h*h-l[1:]**2) - f1[:-1] - .5*(h*h-r[:-1]**2)
        else:
            difference = np.diff(f1) + (dx*h*slope if mode=='centered' else 0.)
        h -= (dt/dx)*np.diff(f0)
        q -= (dt/dx)*difference
        if min(h) < -1e-12:
            raise ValueError('negative depth')
        h = np.maximum(h,0.)
        q[h<=1e-9] = 0.
        t += dt
    raise ValueError('CFL step limit')


def exact(x, amplitude, phase, t):
    # Quadratic bed. A translated parabolic column of radius .6 has X''=-X.
    # Integral of clipped depth over each actual finite-volume cell.
    x0 = amplitude*np.cos(t+phase)
    half_dx = .5*(x[1]-x[0])
    l = np.clip(x-half_dx-x0,-.6,.6)
    r = np.clip(x+half_dx-x0,-.6,.6)
    h = (.18*(r-l)-(r**3-l**3)/6)/(2*half_dx)
    return h, (-amplitude*np.sin(t+phase))*h


def water_cases(cells):
    x = -2. + (np.arange(cells)+.5)*4/cells
    bed = x*x/2

    for key,a,p,t in [('lake',0.,0.,2.), ('moving-1',.28,.15,1.3), ('moving-2',.52,-.4,2.1)]:
        h,q = exact(x,a,p,0.)
        # Discrete lake-at-rest pins the point-centred bed representation.
        if not a:
            h = np.maximum(.18-bed,0.)
        yield key, a, p, t, x, bed, h, q


def predict(mode, cells):
    out = {}
    for key, _, _, t, x, bed, h, q in water_cases(cells):
        try:
            pred, _ = simulate(x,bed,h,q,t,mode)
        except ValueError as e:
            out[key] = {'error':str(e)}
        else:
            out[key] = pred.tolist()
    return out


def reference(cells):
    return {key: (exact(x,a,p,t)[0] if a else h).tolist()
            for key,a,p,t,x,_,h,_ in water_cases(cells)}


def score(observed, expected, cells):
    out = []
    if observed.keys() != expected.keys():
        raise ValueError('case mismatch')
    for key,a,_,_,x,_,h,_ in water_cases(cells):
        if isinstance(observed[key], dict):
            out.append({'case':key, **observed[key], 'pass':False})
            continue
        pred, ref = np.asarray(observed[key]), np.asarray(expected[key])
        if pred.shape != x.shape or not np.isfinite(pred).all():
            raise ValueError('invalid depth artifact')
        w, wet = x[pred>=.008], x[ref>=.008]
        front = float(max(abs(w[0]-wet[0]),abs(w[-1]-wet[-1]))) if len(w) else None
        loss=float(np.sum(abs(pred-ref))/sum(ref))
        mass=float(abs(sum(pred)/sum(h)-1))
        linf=float(max(abs(pred-ref)))
        out.append({'case':key, 'l1':loss, 'linf':linf, 'mass':mass,'front':front,
                    'pass':mass<=1e-8 and min(pred)>=0 and (bool(linf<=1e-9) if not a
                                              else loss<=.10 and front is not None and front<=.10)})
    return out
