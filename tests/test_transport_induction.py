import pytest


def test_infer_needs_each_joint_dependency_and_rejects_spurious_hints():
    from hardlab.transport_induction import infer

    def error(case, selected):
        return 0 if {'components', 'alignment'} <= selected else 1

    r = infer(['components', 'alignment', 'unused'], [0,1], error, tolerance=1e-10)
    assert r['required'] == ['alignment', 'components']
    assert r['state'] == 'induced'
    assert len(r['interventions']) == 8


def test_ambiguous_or_unobserved_dependencies_do_not_gain_a_requirement():
    from hardlab.transport_induction import infer

    r = infer(['a', 'b'], [0], lambda _, s: 0 if s else 1, tolerance=1e-10)
    assert r['state'] == 'non_unique' and r['required'] is None
    r = infer(['a', 'b'], [0], lambda *_: 0, tolerance=1e-10)
    assert r['state'] == 'not_needed' and r['required'] == []
    with pytest.raises(ValueError):
        infer(['a'], [0], lambda *_: float('nan'), tolerance=1e-10)
