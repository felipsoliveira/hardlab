"""Provenance-group splits for experimental mixture observations."""
def components(r):
    return tuple(sorted(x['smiles'] for x in r['substance']['components']))


def independent_records(train, validation):
    """Return eligible IDs and whether neither component was seen in training.

    A DOI is a conservative provenance cluster, not an assertion about laboratory
    independence between different papers. SMILES comparison is literal.
    """
    pairs={components(r) for r in train}; chemicals={x for pair in pairs for x in pair}
    pubs={r['source'].get('doi') for r in train}
    return {r['id']:not bool(set(components(r))&chemicals) for r in validation
            if r['source'].get('doi') and r['source']['doi'] not in pubs and components(r) not in pairs}


def lj_coulomb_cross(xyz, qse, split):
    """Cross interaction for two nonperiodic molecules with Lorentz–Berthelot."""
    import numpy as np
    xyz,qse=np.asarray(xyz),np.asarray(qse)
    if xyz.shape!=qse.shape or len(xyz)<=split or split<1:raise ValueError('invalid dimer arrays')
    q,s,e=qse.T
    r=np.linalg.norm(xyz[:split,None]-xyz[None,split:],axis=-1)
    if np.any(r<=0):raise ValueError('overlapping atoms')
    t=((s[:split,None]+s[None,split:])/(2*r))**6
    return float(np.sum(4*np.sqrt(e[:split,None]*e[None,split:])*(t*t-t)+138.93545764498225*q[:split,None]*q[None,split:]/r))
