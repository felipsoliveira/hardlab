"""PNIPAM model adequacy diagnostic on the 1-bar specimen only."""
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

import numpy as np
from scipy.optimize import least_squares

from hardlab.reflectometry import abeles, parratt, smear

DRY = .9*234.3
GRID = (.75, 1, 1.25, 1.5, 2)
TEMPS = (20, 22.5, 25, 27.5, 30, 32.5, 35, 40)


def training_rows(manifest):
    return sorted((r for r in manifest['files'] if r['conditions'][0] == 1
                   and r['conditions'][2] == 'confined'), key=lambda r: r['conditions'][1])


def predict(q, fwhm, z, mult, oxide, kernel):
    d, width, hole, scale, background = z
    lo, hi = d-width*np.sqrt(2), d+width*np.sqrt(2)
    if lo < DRY or width < 0:
        raise ValueError('polymer fraction outside [0,1]')

    def slab(q, d, last):
        rho = -.54 + (0.8+.54)*DRY/d
        return kernel(q, [2.07, 3.0, rho, last], [oxide, d], [3, 3, 3])

    def mixture(q):
        x = slab(q, d, 2.6)
        if width:
            x = .5*x + .25*(slab(q, lo, 2.6)+slab(q, hi, 2.6))
        return (1-hole)*x + hole*slab(q, 1.5*DRY, -.54)

    return scale*(smear(q, fwhm*mult, mixture) if mult else mixture(q)) + background


def fit(q, y, err, fwhm, mult, oxide, hetero):
    def decode(z):
        d, hole, scale, bg = z[:4]
        return [d, min(90, (d-DRY)/np.sqrt(2))*z[4] if hetero else 0, hole, scale, bg*1e-6]

    def residual(z):
        return (predict(q, fwhm, decode(z), mult, oxide, parratt)-y)/err

    a = [DRY+1, 0, .7, 0]+([0] if hetero else [])
    b = [650, .45, 1.35, 30]+([.99] if hetero else [])
    r = min((least_squares(residual, [d, .1, 1, .3]+([w] if hetero else []),
                           bounds=(a, b), x_scale='jac', max_nfev=100, ftol=1e-7)
             for d, w in [(265, .35), (360, .55)]), key=lambda x: x.cost)
    params = decode(r.x)
    p = predict(q, fwhm, params, mult, oxide, parratt)
    v = predict(q, fwhm, params, mult, oxide, abeles)
    delta = float(np.max(abs(p-v)))
    if delta > 1e-10:
        raise ValueError('slab kernels disagree')
    return dict(weighted_rmse=float(np.linalg.norm(r.fun)/np.sqrt(len(y))), params=params,
                converged=bool(r.success), nfev=r.nfev, kernel_max_delta=delta)


def analyze(inventory, data):
    rows = training_rows(json.loads(inventory.read_text()))
    if tuple(r['conditions'][1] for r in rows) != TEMPS:
        raise ValueError('bad split')
    readings = {}
    for r in rows:
        path = data/r['file']
        if path.resolve().parent != data.resolve() or not path.name.startswith('1bar '):
            raise ValueError('not a training path')
        blob = path.read_bytes()
        if sha256(blob).hexdigest() != r['sha256']:
            raise ValueError('training bytes mismatch')
        x = np.loadtxt(io.BytesIO(blob), ndmin=2)
        if x.shape[1] != 4 or not np.isfinite(x).all() or np.any(x[:, 2:] <= 0) or np.any(np.diff(x[:, 0]) <= 0):
            raise ValueError('invalid numeric data')
        x = x[(x[:, 0] >= .004) & (x[:, 0] <= .13)]
        readings[r['conditions'][1]] = x.T
    prof = {}
    for h in (False, True):
        for s in ((0, *GRID) if not h else GRID):
            k = f'{"mixture" if h else "slab"}:{s}'
            prof[k] = {t: fit(*x, s, 15, h) for t, x in readings.items()}
    med = {k: float(np.median([x['weighted_rmse'] for x in v.values()])) for k, v in prof.items()}
    slab, mix = (min((k for k in med if k.startswith(arm) and k!='slab:0'), key=med.__getitem__)
                 for arm in ('slab:', 'mixture:'))
    n = sum(prof[mix][t]['weighted_rmse'] <= .9*prof[slab][t]['weighted_rmse'] for t in readings)
    refit = {f'{ox}:{k}': {t: fit(*x, float(k.split(':')[1]), ox, k == mix) for t, x in readings.items()}
             for ox in (10, 20) for k in (slab, mix)}
    return dict(read_pressure_bar=[1], reserve_pressure_bar=[5], reserve_scored=False, dispatch=False,
                n_q={t: x.shape[1] for t, x in readings.items()}, sha256={r['file']: r['sha256'] for r in rows},
                profiles=prof, medians=med, oxide_sensitivity=refit, best=[slab, mix],
                curves_with_10pct_advance=int(n), converged_selected=all(x['converged'] for k in (slab, mix)
                    for x in prof[k].values()), distinguish_conditional=bool(n>=6 and med[mix]<=2 and
                    all(x['converged'] for k in (slab, mix) for x in prof[k].values())))


if __name__ == '__main__':
    inventory, data, out = map(Path, sys.argv[1:])
    result = analyze(inventory, data)
    with out.open('x') as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write('\n')
    print(json.dumps({k: result[k] for k in ('medians', 'best', 'curves_with_10pct_advance',
                                            'converged_selected', 'distinguish_conditional')}, indent=2))
