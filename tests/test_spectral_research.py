import numpy as np


def test_one_particle_hubbard_limit_is_exact_open_chain():
    from hardlab.spectral_research import sector

    h, states = sector(4, 1, 0, 6., [1., 1., 1.])
    assert len(states) == 4
    assert np.allclose(np.linalg.eigvalsh(h), sorted(-2*np.cos(np.arange(1, 5)*np.pi/5)))


def test_integer_fermion_phase_in_single_creation_is_preserved():
    from hardlab.spectral_research import insert_particle

    assert np.array_equal(insert_particle([1], [3], np.array([1.]), 1), [-1.])


def test_projection_matches_dense_moments_and_transports_probe():
    from hardlab.spectral_research import control

    out = control(4, 6.0, [.57, 1.26, .83], 11)
    assert out['order'] == 8
    assert out['normalized_moment_error'] < 3e-12
    assert out['particle_sum_rule_error'] < 1e-12
    assert out['equivariant_resolvent_error'] < 1e-10
    assert out['stale_probe_resolvent_error'] > 1e-3
    assert out['positive_weights']
    assert out['basis_free_energy_error'] < 1e-9
