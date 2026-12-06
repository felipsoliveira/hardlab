"""Induce a minimal transport dependency by finite interventions."""
from itertools import combinations
from math import isfinite


def infer(roles, cases, error, *, tolerance):
    """`error(case, subset)` measures invariance when only that subset follows."""
    names = sorted(roles)
    cases = tuple(cases)
    if not (cases and len(names) == len(set(names)) <= 4 and isfinite(tolerance) and tolerance > 0):
        raise ValueError('invalid bounded intervention')
    rows = []
    minimal = []
    for size in range(len(names)+1):
        for selected in combinations(names, size):
            subset = frozenset(selected)
            err = [error(case, subset) for case in cases]
            if not all(isfinite(e) and e >= 0 for e in err):
                raise ValueError('unmeasurable intervention')
            rows.append(dict(transport=list(selected), errors=err))
            if max(err) <= tolerance and not any(m <= subset for m in minimal):
                minimal.append(subset)
    if max(rows[-1]['errors']) > tolerance:
        state, needed = 'full_transport_failed', None
    elif len(minimal) != 1:
        state, needed = 'non_unique', None
    else:
        needed = sorted(minimal[0])
        state = 'induced' if needed else 'not_needed'
    return dict(state=state, required=needed, interventions=rows)
