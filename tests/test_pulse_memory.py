import numpy as np


def test_infer_switched_pulse_first_hit_from_public_moments():
    from hardlab.pulse_memory import instance, identify

    data, reference = instance(17031)
    predicted, diag = identify(data)
    assert diag['rank'] == 12
    assert len(reference) == 144
    assert np.max(np.abs(np.asarray(reference)-predicted)) < 1e-7
    assert np.max(np.abs(np.asarray(reference)-identify(data, coarse=True)[0])) > .02
