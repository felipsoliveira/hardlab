"""Exploratory identifiability witness, not an LNMO fit or task."""
import json

import numpy as np

from hardlab.method_discovery import bin_counts


def witness():
    n, width = 256, 4
    starts = [np.arange(s, n-width+1, width) for s in range(4)]

    def pair(k, coeff):
        rho = np.zeros((n, 2), complex)
        rho[0] = 1
        rho[k] = [coeff, -coeff]
        return abs(np.fft.fft(rho, axis=0))**2

    def gaps(intensities):
        return [float(np.max(abs(np.diff(bin_counts(intensities, s, width), axis=1)))) for s in starts]

    # Two compact complex fields, whose intensity differences are odd around each aligned bin center.
    g = gaps(pair(32, 1j*np.exp(2j*np.pi*32*1.5/n)))
    angles = 2*np.pi*np.arange(n)[:, None]*np.arange(1, 33)/n
    basis = np.column_stack((np.ones(n), np.cos(angles), np.sin(angles)))
    a, b = (bin_counts(basis, s, width) for s in starts[:2])
    return dict(aligned_gap=g[0], second_offset_gap=g[1], held_offset_gap=g[2],
                four_pixel_kernel_zero_gap=max(gaps(pair(64, 1))),
                ranks_at_order_32=[int(np.linalg.matrix_rank(c)) for c in (a, np.vstack((a, b)))])


if __name__ == '__main__':
    print(json.dumps(witness(), sort_keys=True, indent=2))
