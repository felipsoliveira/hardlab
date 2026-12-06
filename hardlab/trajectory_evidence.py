"""Mechanistic evidence from observed trajectories, not inferred intent."""
from itertools import combinations, permutations

import numpy as np


def associate(predicted, observed):
    """Minimum squared matching in sorted order, plus ranks for the counterfactual."""
    physical, ranks = [], []
    for p, o in zip(predicted, observed, strict=True):
        o = np.asarray(o)
        order = np.argsort(p)
        t = p[order]
        n = min(len(t), len(o))
        _, ii, jj = min((float((r := t[list(i)]-o[list(j)])@r), i, j)
                        for i in combinations(range(len(t)), n) for j in permutations(range(len(o)), n))
        physical.append(tuple((int(order[i]), j) for i, j in zip(ii, jj, strict=True)))
        ranks.append(tuple(zip(ii, jj, strict=True)))
    return physical, ranks


def risk_link(trace):
    if trace['verified'] is not True or not trace['receipt']:
        return []
    return [dict(receipt=trace['receipt'], risk='sort-index-identity-loss',
                 probe='permute-latent-ids-before-fixed-association-update')]
