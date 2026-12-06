def test_a_second_offset_resolves_observed_ambiguity_not_kernel_zeros():
    from hardlab.detector_identifiability import witness

    result = witness()
    assert result['aligned_gap'] < 1e-11
    assert result['second_offset_gap'] > 1
    assert result['held_offset_gap'] > 1
    assert result['four_pixel_kernel_zero_gap'] < 1e-11
    assert result['ranks_at_order_32'] == [64, 65]
