import numpy as np


def test_sorted_assignment_keeps_identity_across_crossing_paths():
    from hardlab.trajectory_evidence import associate

    predicted = np.array([[3, 1, 2], [1, 3, 2]])
    obs = [[1, 3], [1, 2, 3, 99]]
    physical, wrong = associate(predicted, obs)
    assert physical == [((1, 0), (0, 1)), ((0, 0), (2, 1), (1, 2))]
    assert wrong == [((0, 0), (2, 1)), ((0, 0), (1, 1), (2, 2))]


def test_trajectory_evidence_is_scoped_to_shared_representation_risk():
    from hardlab.trajectory_evidence import risk_link

    trace = {'verified': False, 'receipt': 'sha256:x'}
    assert risk_link(trace) == []
    trace['verified'] = True
    assert risk_link(trace) == [dict(receipt='sha256:x', risk='sort-index-identity-loss',
                                     probe='permute-latent-ids-before-fixed-association-update')]
