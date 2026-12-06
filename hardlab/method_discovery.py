"""Bounded text-to-operator induction for offline scientific research."""
import hashlib
import re

import numpy as np


def discover(sources):
    """Recognize one grounded constructor; text cannot supply executable code."""
    mentions, candidates = [], []
    for source, text in sorted(sources.items()):
        if re.search(r'\bbinning\b', text, re.I):
            mentions.append(source)
        # ponytail: notation-specific recognizer; abstain outside this dialect.
        eq = re.search(r'⟨I_\(μν;k\)⟩=ϵ_\(μν;k\)\+∑_\(i,j∈B_\(μν;k\)\)I_\(ij;k\)\^↑', text)
        phrases = ('contiguous block of fine pixels', 'detector-plane binning alone',
                   'is compact', 'equal to the object auto-correlation')
        if eq and all(p in text for p in phrases):
            candidates.append({'source': source, 'sha256': hashlib.sha256(text.encode()).hexdigest(),
                               'equation': eq.group(), 'witnesses': list(phrases)})
    if len(candidates) > 1:
        raise ValueError('ambiguous promotion: reconcile sources')
    op = None if not candidates else dict(id='integrate-detector-counts', input='native-fringe-counts',
        output='binned-fringe-counts', axes=['detector-plane'], sources=[candidates[0]['source']],
        checks=['sum-intensities-not-amplitudes', 'no-rocking-axis-integration', 'test-band-limit',
                'background-not-inferred', 'layout-rank-and-conditioning'], evidence=candidates[0])
    return dict(operator=op, mentions=mentions, dispatch=False)


def bin_counts(x, starts, width):
    """Sum along the detector axis only; other axes are kept intact."""
    x, starts = np.asarray(x), np.asarray(starts)
    if (type(width) is not int or width < 1 or starts.ndim != 1 or x.ndim < 1
            or starts.dtype.kind not in 'iu' or np.any(starts < 0) or np.any(starts > len(x)-width)):
        raise ValueError('invalid detector layout')
    return x[starts[:, None]+np.arange(width)].sum(axis=1)


def _basis(x, n, order):
    a = 2*np.pi*np.asarray(x)[:, None]*np.arange(1, order+1)/n
    return np.column_stack((np.ones(len(x)), np.cos(a), np.sin(a)))


def detector_fit(n, starts, width, counts, order, *, integrate):
    native = _basis(np.arange(n), n, order)
    # Density (not counts) on both sides of least squares.
    design = (bin_counts(native, starts, width)/width if integrate
              else _basis(starts+(width-1)/2, n, order))
    coef, _, rank, s = np.linalg.lstsq(design, counts/width, rcond=None)
    return (native@coef).clip(min=0), dict(rank=int(rank), columns=design.shape[1],
                                          condition=float(s[0]/s[-1]) if rank == design.shape[1] else None)


def check_compact_field():
    """Compare Fourier inverse to a separately summed linear autocorrelation."""
    rho = np.array([1+2j, -.5j, -2+.3j, .3-1j])
    n = 32
    got = np.fft.ifft(abs(np.fft.fft(rho, n=n))**2)
    expected = np.zeros(n, complex)
    for i, a in enumerate(rho):
        for j, b in enumerate(rho):
            expected[(i-j) % n] += a*b.conjugate()
    return float(np.max(abs(got-expected)))
