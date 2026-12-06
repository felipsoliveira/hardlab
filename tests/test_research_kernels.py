from copy import deepcopy

import numpy as np
import pytest

from hardlab.research_kernels import design, kinetics, kinetic_data, vector, vibronic, vibronic_data


@pytest.mark.parametrize('family', ['kinetics','vibronic'])
def test_independent_references_and_physical_shortcut(family):
    info=design(family,[.61,.37,.62,.29],fine=True)
    assert info['eligible']
    assert info['disagreement']<info['tolerance']/4
    assert info['contrast']>4*info['tolerance']


def test_kinetic_rescaling_and_conservation():
    raw=kinetic_data([.8,.3,.7,.3]); changed=deepcopy(raw)
    changed['edges']=[[i,j,2*k,2*l] for i,j,k,l in raw['edges']]
    changed['times']=[t/2 for t in raw['times']]
    for a,b in zip(kinetics(raw),kinetics(changed),strict=True):
        assert a['rate']==pytest.approx(b['rate']/2)
        assert a['mfpt']==pytest.approx(b['mfpt']*2)
        assert a['reactive_population']==pytest.approx(b['reactive_population'])
        assert np.allclose(a['cdf'],b['cdf'],rtol=0,atol=1e-12)
        assert np.allclose(a['currents'],np.array(b['currents'])/2,rtol=0,atol=1e-12)
        assert np.all(np.diff(a['cdf'])>0)
        assert 0<a['reactive_population']<1


def test_vibronic_gauge_and_refinement():
    data=vibronic_data([.3,.5,.25,.62]); minus=dict(data,coupling=-data['coupling']); a=vector(vibronic(data,90)); b=vector(vibronic(minus,125)); c=vector(vibronic(data,170))
    assert np.max(abs(a-b))<1e-9
    assert np.max(abs(a-c))<1e-9
