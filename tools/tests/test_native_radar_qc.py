"""Regression coverage for display-only ice anomaly masking."""

import numpy as np
from native_radar_qc import horizontal_closure, ice_edge_mask
from render_yunnan_radar import composite_reflectivity


def test_horizontal_only_connectivity():
    candidates = np.zeros((2, 5, 7), dtype=bool)
    candidates[:, 2, 1:4] = True
    candidates[:, 2, 5] = True
    seeds = np.zeros_like(candidates)
    seeds[0, 2, 1] = True
    result = horizontal_closure(seeds, candidates)
    assert result.sum() == 3
    assert not result[1].any()
    assert not result[0, 2, 5]


def test_extreme_core_edge_and_normal_levels():
    raw = np.full((3, 7, 9), 20.0)
    raw[0, 3, 2:6] = [150, 70, 65, 44]
    q = np.full_like(raw, 1e-6)
    ice = 10 ** (raw / 10)
    factor = 1e-12 * (np.pi * 0.91 / 6) ** 2
    n = 1.1 * q**2 / (ice * factor)
    n[0, 3, 2] *= 1e6
    n[0, 3, 3] *= 1e-6
    original = raw.copy()
    mask = ice_edge_mask(raw, q, n, ice, np.ones_like(raw))
    assert mask.sum() == 2
    reduced, _ = composite_reflectivity(raw, mask)
    assert reduced[3, 2] == 20
    assert reduced[3, 3] == 20
    assert reduced[3, 4] == 65
    assert reduced[3, 5] == 44
    np.testing.assert_array_equal(original, raw)


def test_no_extreme_core_keeps_even_inconsistent_strong_values():
    raw = np.full((2, 5, 5), 70.0)
    q = np.full_like(raw, 1e-6)
    n = np.full_like(raw, 1e10)
    ice = 10 ** (raw / 10)
    assert not ice_edge_mask(raw, q, n, ice, np.ones_like(raw)).any()


def test_missing_auxiliary_or_rain_dominated_levels_not_masked():
    raw = np.full((2, 5, 5), 150.0)
    q = np.full_like(raw, 1e-6)
    n = np.full_like(raw, 1e10)
    ice = 10 ** (raw / 10) * 0.1
    assert not ice_edge_mask(raw, q, n, ice, np.ones_like(raw)).any()
    ice[:] = 10 ** (raw / 10)
    q[:] = np.nan
    assert not ice_edge_mask(raw, q, n, ice, np.ones_like(raw)).any()


def test_all_levels_removed_become_missing_not_zero():
    raw = np.full((3, 5, 5), 20.0)
    mask = np.zeros_like(raw, dtype=bool)
    mask[:, 2, 2] = True
    reduced, _ = composite_reflectivity(raw, mask)
    assert reduced.mask[2, 2]
    assert reduced[2, 1] == 20


if __name__ == "__main__":
    test_horizontal_only_connectivity()
    test_extreme_core_edge_and_normal_levels()
    test_no_extreme_core_keeps_even_inconsistent_strong_values()
    test_missing_auxiliary_or_rain_dominated_levels_not_masked()
    test_all_levels_removed_become_missing_not_zero()
    print("PASS: five production native-radar QC regressions")
