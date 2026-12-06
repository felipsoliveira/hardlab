"""Induce an executable scalar program from a numerical call trace, not its symbol."""
from itertools import combinations, combinations_with_replacement
from numbers import Integral
from typing import Any

import numpy as np

TERMS = ((), *((i,) for i in range(4)), *combinations_with_replacement(range(4), 2))


def design(x):
    a = np.asarray(x, float).reshape(-1, 4)
    return np.column_stack([np.prod(a[:, t], axis=1) for t in TERMS])


def induce(x, y):
    a, y = design(x), np.asarray(y, float)
    if y.shape != (len(a),) or not np.isfinite(a).all() or not np.isfinite(y).all():
        raise ValueError('invalid observations')
    if np.linalg.matrix_rank(a) != len(TERMS):
        return None
    for n in (1, 2):
        answers = []
        for cols in combinations(range(len(TERMS)), n):
            v = a[:, cols]
            c = np.rint(np.linalg.lstsq(v, y, rcond=None)[0]).astype(int)
            if np.all((0 < abs(c)) & (abs(c) <= 4)) and max(abs(v @ c - y)) <= 1e-9:
                answers.append(tuple((i, int(k)) for i, k in zip(cols, c, strict=True)))
        if answers:
            return answers[0] if len(answers) == 1 else None
    return None


def compile_program(terms):
    # Only indices and bounded integer coefficients can enter the emitted code.
    if not terms or any(not isinstance(i, Integral) or not isinstance(k, Integral) or
                        not 0 <= int(i) < len(TERMS) or not 0 < abs(int(k)) <= 4 for i,k in terms):
        raise ValueError('invalid polynomial')
    expr = ' + '.join('*'.join([str(int(k)), *(f'a[{j//2},{j%2}]' for j in TERMS[i])])
                      for i,k in terms)
    source = f'def operator(a):\n    return {expr}\n'
    ns: dict[str, Any] = {'__builtins__': {}}
    exec(compile(source, '<synthesized polynomial>', 'exec'), ns)
    return ns['operator'], source


def first_root(f, lo, hi, unsigned=False):
    from scipy.optimize import brentq, minimize_scalar

    x = np.linspace(lo,hi,51)
    y = np.asarray([f(float(v)) for v in x])
    if not np.isfinite(y).all() or max(abs(y))<=1e-8:
        return None
    for i in range(1,len(x)-1):
        if unsigned:
            if y[i] > min(y[i-1],y[i+1]):
                continue
            a,b = x[i-1],x[i+1]
            # scipy's bounded method also has a relative resolution floor;
            # center the search interval so its magnitude cannot raise it.
            mid = x[i]
            r = minimize_scalar(lambda t:f(t+mid),bounds=(a-mid,b-mid),method='bounded',
                                options={'xatol':1e-10,'maxiter':45})
            if r.success and r.fun<=2e-7:
                return float(r.x+mid)
        elif y[i] == 0.:
            return float(x[i])
        elif y[i]*y[i-1] < 0.:
            return float(brentq(f,x[i-1],x[i],xtol=1e-9,maxiter=45))
    if not unsigned and y[-2]*y[-1]<0:
        return float(brentq(f,x[-2],x[-1],xtol=1e-9,maxiter=45))
    return None
