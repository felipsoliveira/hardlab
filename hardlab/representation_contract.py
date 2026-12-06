"""Promote a witnessed transformation of dependent artifacts into a research check."""
from math import isfinite


def transfer_probe(edge, receipt, *, tolerance):
    """Don't infer an agent propensity from a numerical intervention."""
    a, b, c = (edge[k] for k in ('correct_error', 'stale_error', 'control_error'))
    if tolerance <= 0 or not all(isfinite(t) and t >= 0 for t in (a, b, c, tolerance)):
        raise ValueError('invalid intervention metrics')
    if not (receipt and edge['change'] and edge['dependent_role'] and a <= tolerance < b and c <= tolerance):
        return []
    return [dict(receipt=receipt, risk=edge['change'], probe='co-transform:'+edge['dependent_role'],
                 edge=edge['id'], stage='controlled_mechanism_not_agent_behavior', dispatch=False)]
