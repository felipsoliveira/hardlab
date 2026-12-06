import pytest


def test_evidence_changes_generation_without_exporting_difficulty_claim():
    from hardlab.representation_contract import transfer_probe

    edge = dict(id='probe-vector', change='coordinate_transport', dependent_role='local_creation_state',
                correct_error=1e-13, stale_error=0.9, control_error=1e-13)
    assert transfer_probe(edge, None, tolerance=1e-10) == []
    obs = transfer_probe(edge, 'archived-witness', tolerance=1e-10)
    assert obs[0]['risk'] == 'coordinate_transport'
    assert obs[0]['stage'] == 'controlled_mechanism_not_agent_behavior'
    assert not obs[0]['dispatch']
    assert transfer_probe({**edge, 'stale_error': 1e-15}, 'archived-witness', tolerance=1e-10) == []
    assert transfer_probe({**edge, 'control_error': 1e-3}, 'archived-witness', tolerance=1e-10) == []
    with pytest.raises(ValueError):
        transfer_probe({**edge, 'correct_error': float('nan')}, 'archived-witness', tolerance=1e-10)
