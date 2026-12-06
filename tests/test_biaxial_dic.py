import numpy as np
import pytest


def test_piola_features_match_energy_gradient_and_superposed_rotation():
    from hardlab.biaxial_dic import energy, piola

    f = np.array([[1.19, .1], [-.031, .91]])
    q = np.array([[0, -1], [1, 0]])
    for i in range(2):
        for j in range(2):
            h = np.zeros((2, 2)); h[i, j] = 1e-6
            expected = (energy(f+h)-energy(f-h))/(2e-6)
            assert np.allclose(piola(f)[:, i, j], expected, atol=1e-8)
    assert np.allclose(energy(q@f), energy(f), atol=1e-12)
    assert np.allclose(piola(q@f), q@piola(f), atol=1e-12)
    with pytest.raises(ValueError):
        piola(np.diag([1., -1.]))


def test_identical_uniform_work_is_small_and_an_incomplete_region_cannot_pass():
    from hardlab.biaxial_dic import work_design

    x, y = np.meshgrid(np.linspace(-15,15,81), np.linspace(-20,20,101))
    table = np.column_stack([a.ravel() for a in (y, x, .08*x+.02*y, .06*y)])
    r, meta = work_design(table, 2)
    assert meta['supports'] == 18
    assert np.max(abs(r)) < 1e-3
    with pytest.raises(ValueError):
        work_design(table[::200], 1)


def test_selection_can_resolve_a_tie_without_altering_the_global_fit():
    from hardlab.biaxial_dic import choose

    w = np.linspace(0, 1, 11)
    global_losses = .04 + (w*.002)
    basis = np.array([[1., 0.], [1., 0.]])
    assert choose(global_losses, [basis]) == (0, 10)


def test_nominal_force_matches_independent_energy_derivative():
    from hardlab.biaxial_dic import energy, global_design

    travel = np.array([4.])
    lam = 1 + travel[0]/85
    h = 1e-6
    derivative = (energy(np.diag([lam+h, lam]))-energy(np.diag([lam-h, lam])))/(2*h)
    assert np.allclose(global_design(travel)[0], derivative, atol=1e-8)


def test_unlocated_observations_are_masked_and_missing_reference_is_not_zero():
    from hardlab.biaxial_dic import located

    a = np.array([[1, 2, .1, .2], [float('nan'), 3, .1, .1], [4, 2, float('nan'), .5]])
    b, missing = located(a)
    assert missing == 1
    assert np.array_equal(b, a[[0,2]], equal_nan=True)
    empty, missing = located(a[2:])
    assert empty is None and missing == 0
