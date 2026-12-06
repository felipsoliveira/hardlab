"""Interior weak equilibrium for incompressible isotropic plane stress."""

import numpy as np

WEIGHTS = np.linspace(0., 1., 11)


def global_design(travel):
    lam = 1 + np.asarray(travel, dtype=float)/85
    return 2*np.stack((lam - lam**-5, lam**3 - lam**-3), axis=-1)


def local_losses(basis):
    mixture = np.stack((1 - WEIGHTS, WEIGHTS))
    return np.mean([np.mean((b@mixture)**2, axis=0) for b in basis], axis=0)**.5


def choose(global_losses, basis):
    a = int(np.argmin(global_losses))
    eligible = np.flatnonzero(global_losses <= global_losses[a] + .01)
    return a, int(eligible[np.argmin(local_losses(basis)[eligible])])


def _invariants(f):
    f = np.asarray(f, dtype=float)
    j = np.linalg.det(f)
    if not np.isfinite(j).all() or np.any(j <= 0):
        raise ValueError('invalid in-plane Jacobian')
    a = (f*f).sum(axis=(-2, -1))
    return f, j, a


def energy(f):
    _, j, a = _invariants(f)
    return np.stack((a + j**-2 - 3, j**2 + a*j**-2 - 3), axis=-1)


def piola(f):
    f, j, a = _invariants(f)
    inv_t = np.linalg.inv(f).swapaxes(-1, -2)
    j = j[..., None, None]
    a = a[..., None, None]
    return np.stack((2*(f - j**-2*inv_t),
                     2*(j**2*inv_t + j**-2*(f - a*inv_t))), axis=-3)


def _hat(z, halfwidth):
    s = z / halfwidth
    base = np.maximum(1 - s*s, 0)
    return base**2, -4*s*base/halfwidth


def located(table):
    """Separate absent positions from an unmeasured displacement field."""
    known = np.isfinite(table[:, :2]).all(axis=1)
    rows = table[known]
    return (rows if np.isfinite(rows[:, 2:]).all(axis=1).any() else None), int((~known).sum())


def work_design(table, step):
    """Return work / integrated |grad v| for each support and virtual axis.

    Input y,x,u,v (reference coordinates and physical displacements in mm).
    Rows with missing displacement are masked; coordinate keys must be unique.
    """
    y, x, u, v = np.asarray(table, float).T
    if step not in (1, 2) or not np.isfinite([x, y]).all():
        raise ValueError('invalid step or coordinates')
    xx, i = np.unique(x, return_inverse=True)
    yy, j = np.unique(y, return_inverse=True)
    if len(xx)*len(yy) > 6*len(x) or len(set(zip(i, j))) != len(x):
        raise ValueError('not a sparse rectilinear grid with unique keys')
    if min(len(xx), len(yy)) <= 2*step + 1:
        raise ValueError('insufficient grid')
    d = np.full((len(yy), len(xx), 2), np.nan)
    d[j, i] = np.stack((u, v), axis=-1)
    s = step
    fy = (d[2*s:, s:-s] - d[:-2*s, s:-s])/(yy[2*s:] - yy[:-2*s])[:, None, None]
    fx = (d[s:-s, 2*s:] - d[s:-s, :-2*s])/(xx[2*s:] - xx[:-2*s])[None, :, None]
    f = np.stack((fx, fy), axis=-1) + np.eye(2)
    good = np.isfinite(f).all(axis=(-1, -2)) & np.isfinite(d[s:-s, s:-s]).all(axis=-1)
    stresses = np.zeros((*good.shape, 2, 2, 2))
    stresses[good] = piola(f[good])
    xg, yg = np.meshgrid(xx[s:-s], yy[s:-s])
    area = (yy[s+1:len(yy)-s+1] - yy[s-1:len(yy)-s-1])[:, None]*(xx[s+1:len(xx)-s+1] - xx[s-1:len(xx)-s-1])[None, :]/4
    cs = [.2, .5, .8]
    rows = []
    for cx in xx[0] + (xx[-1] - xx[0])*np.asarray(cs):
        for cy in yy[0] + (yy[-1] - yy[0])*np.asarray(cs):
            for h in (3., 5.):
                if not (xg.min() <= cx-h < cx+h <= xg.max() and yg.min() <= cy-h < cy+h <= yg.max()):
                    continue
                support = (abs(xg-cx)<h) & (abs(yg-cy)<h)
                if not support.any() or not good[support].all():
                    continue
                wx, dx = _hat(xg[support]-cx, h)
                wy, dy = _hat(yg[support]-cy, h)
                g = np.stack((dx*wy, wx*dy), axis=-1)
                w = area[support]
                norm = np.sum(w*np.linalg.norm(g, axis=-1))
                if norm > 0:
                    rows.append(np.einsum('n,nkij,nj->ik', w, stresses[support], g)/norm)
    if not rows:
        raise ValueError('no complete virtual supports')
    return np.concatenate(rows), {'supports': len(rows), 'active_rows': int(good.sum()),
                                  'grid': [len(xx), len(yy)],
                                  'min_jacobian': float(np.min(np.linalg.det(f[good])))}
