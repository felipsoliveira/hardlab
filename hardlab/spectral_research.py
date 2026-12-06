"""Finite correlated-chain spectral control, inspired by spectral quadrature, not DMFT."""
from itertools import combinations
import json

import numpy as np


def _flip(state, orbital):
    mask = 1 << orbital
    return state ^ mask, 1-2*((state & (mask-1)).bit_count() % 2)


def sector(n, up, down, interaction, hopping):
    """Open Hubbard chain, spin-up and then spin-down orbitals in the Fock convention."""
    if not (2 <= n <= 6 and 0 <= min(up, down) <= max(up, down) <= n and len(hopping) == n-1):
        raise ValueError('unsupported sector')
    occupations = lambda k: [sum(1 << i for i in c) for c in combinations(range(n), k)]
    states = [u+(d << n) for d in occupations(down) for u in occupations(up)]
    idx = {s: i for i, s in enumerate(states)}
    h = np.zeros((len(states), len(states)))
    for j, s in enumerate(states):
        h[j, j] = interaction*(s & (s >> n)).bit_count()
        for offset in (0, n):
            for i, t in enumerate(hopping):
                a, b = offset+i, offset+i+1
                if ((s >> a) ^ (s >> b)) & 1:
                    occupied, empty = (a, b) if (s >> a) & 1 else (b, a)
                    v, sign1 = _flip(s, occupied)
                    w, sign2 = _flip(v, empty)
                    h[idx[w], j] -= t*sign1*sign2
    return h, states


def insert_particle(old, new, state, orb):
    idx = {s: i for i, s in enumerate(new)}
    out = np.zeros(len(new))
    for s, amplitude in zip(old, state, strict=True):
        if not (s >> orb) & 1:
            k, sign = _flip(s, orb)
            out[idx[k]] = sign*amplitude
    return out


def spectral_quadrature(h, probe, order):
    """Gauss rule via an orthonormal Krylov basis; positive discrete weights."""
    mass = float(probe @ probe)
    if mass <= 0 or not 1 <= order <= min(32, len(h)):
        raise ValueError('invalid Krylov order or zero probe')
    v = probe/np.sqrt(mass)
    q = []
    basis = np.empty((0, len(v)))
    for _ in range(order):
        q.append(v)
        w = h @ v
        basis = np.asarray(q)
        for _ in range(2):
            w -= basis.T @ (basis @ w)
        norm = np.linalg.norm(w)
        if norm < 1e-13:
            break
        v = w/norm
    ev, u = np.linalg.eigh(basis @ h @ basis.T)
    return ev, mass*u[0]**2


def covariance(observe, data, state, transform_data, transform_state):
    """Check commuting diagram and ablate transport of the dependent artifact."""
    ref = observe(data, state)
    changed = transform_data(data)
    correct = observe(changed, transform_state(state))
    stale = observe(changed, state)
    return float(np.max(abs(correct-ref))), float(np.max(abs(stale-ref)))


def control(n, interaction, hopping, seed):
    k = n//2
    h0, gstates = sector(n, k, k, interaction, hopping)
    e0, v0 = np.linalg.eigh(h0)
    h1, estates = sector(n, k+1, k, interaction, hopping)
    probe = insert_particle(gstates, estates, v0[:, 0], 0)
    occupation = sum(v0[i, 0]**2 for i, s in enumerate(gstates) if s & 1)
    a = h1-e0[0]*np.eye(len(h1))
    eig, v = np.linalg.eigh(a)
    mass = (v.T@probe)**2
    denom = float(np.max(abs(eig)))
    x, w = spectral_quadrature(a, probe, min(8, len(a)))
    j = np.arange(2*len(x))
    moment = (eig[:, None]/denom)**j
    delta = float(np.max(abs(mass @ moment - w @ (x[:, None]/denom)**j)))
    frequencies = np.linspace(eig[0], eig[-1], 101)

    def measure(e, weight, eta):
        return np.sum(weight/(frequencies[:, None] + 1j*eta - e), axis=1)

    errors = {str(eta): float(np.max(abs(measure(eig, mass, eta)-measure(x, w, eta))))
              for eta in (.05, .2, 1.)}
    rng = np.random.default_rng(seed)
    p = rng.permutation(len(a))
    g = rng.normal(size=len(a)); g /= np.linalg.norm(g)
    q = np.eye(len(a))[p] @ (np.eye(len(a))-2*np.outer(g, g))
    def observe(h, v):
        e, w = spectral_quadrature(h, v, min(8, len(h)))
        return measure(e, w, .2)
    correct, stale = covariance(observe, a, probe, lambda h: q@h@q.T, lambda v: q@v)
    spec_correct, spec_stale = covariance(lambda h, _: np.linalg.eigvalsh(h), a, probe,
                                         lambda h: q@h@q.T, lambda v: q@v)
    # Direct linear-system reference with no eigenvectors or projected quadrature.
    zz = complex(float(np.median(eig)), .2)
    direct = probe @ np.linalg.solve(zz*np.eye(len(a))-a, probe)
    exact_delta = float(abs(direct-np.sum(mass/(zz-eig))))
    return dict(sites=n, interaction=interaction, dim=[len(gstates), len(estates)], order=len(x),
                normalized_moment_error=delta, particle_sum_rule_error=float(abs(mass.sum()-(1-occupation))),
                basis_free_energy_error=max(spec_correct, spec_stale), direct_resolvent_error=exact_delta,
                positive_weights=bool(np.all(w>=0)), broadening_max_resolvent_errors=errors,
                equivariant_resolvent_error=correct, stale_probe_resolvent_error=stale,
                transfer_kind='controlled_mechanism_not_agent_behavior', dispatch=False)


if __name__ == '__main__':
    print(json.dumps([control(4, 6., [.57, 1.26, .83], 11),
                      control(6, 9., [1.18, .66, 1.42, .8, 1.07], 57)], indent=2, allow_nan=False))
