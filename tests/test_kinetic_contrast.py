import numpy as np

from hardlab.research_kernels import kinetic_data


def test_stationary_and_undirected_data_hide_direction_but_lag_resolves_it():
    from hardlab.kinetic_contrast import direction_contrast

    result = direction_contrast(kinetic_data([.97,.52,.97,.03]))
    assert result['stationary_max_delta'] < 1e-12
    assert result['undirected_max_delta'] < 1e-12
    assert result['directed_lag_max_delta'] > 1e-3
    assert result['heldout_cdf_max_delta'] > 1e-4
    obs = result['single_event_test']
    assert obs['required_n'] > 100
    assert obs['worst_error_at_required_n'] <= .05
    assert obs['worst_error_at_previous_n'] > .05
    better = result['controlled_start_test']
    assert better['required_n'] < obs['required_n']
    assert better['worst_error_at_required_n'] <= .05


def test_equilibrium_control_has_no_false_diagnostic():
    from hardlab.kinetic_contrast import direction_contrast

    d=kinetic_data([.8,.2,.6,.5]); d['edges']=[[i,j,k,k] for i,j,k,_ in d['edges']]
    result=direction_contrast(d)
    assert np.isclose(result['directed_lag_max_delta'],0,atol=1e-12)
    assert np.isclose(result['heldout_cdf_max_delta'],0,atol=1e-12)
