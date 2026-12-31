"""Display-only QC for the audited IAP-LACS ice-moment anomaly.

The source transfer() relation is n*z/q**2 * 1e-12 * (pi*0.91/6)**2
= 1+1/alpha, with alpha in [2.5, 165]. This is not a universal radar QC rule.
Only strong, ice-dominated, inconsistent levels connected to >100 dBZ columns
are masked. The 5% moment margin, 45 dBZ floor and 80% dominance are pragmatic
display safeguards, not observational validation or a correction of model physics.
"""

from __future__ import annotations

import numpy as np

QC_VERSION = "iap_ice_connected_moments_v1"
REQUIRED_FIELDS = ("QICE", "NI", "z_ice", "P", "PB", "T", "QVAPOR")


def horizontal_closure(seeds: np.ndarray, candidates: np.ndarray) -> np.ndarray:
    """Return 8-connected candidate cells on each independent vertical level."""
    if seeds.shape != candidates.shape or seeds.ndim != 3:
        raise ValueError("Connectivity arrays must share (level, y, x) shape")
    result = np.asarray(seeds, dtype=bool).copy() & candidates
    for k in range(result.shape[0]):
        active = result[k]
        if not active.any():
            continue
        for _ in range(int(candidates[k].sum()) + 1):
            padded = np.pad(active, 1)
            grown = np.zeros_like(active)
            for dy in range(3):
                for dx in range(3):
                    grown |= padded[
                        dy : dy + active.shape[0], dx : dx + active.shape[1]
                    ]
            grown &= candidates[k]
            if np.array_equal(grown, active):
                break
            active[:] = grown
        else:
            raise RuntimeError("Connected radar mask did not converge")
    return result


def ice_edge_mask(
    dbz: np.ndarray,
    q: np.ndarray,
    n: np.ndarray,
    ice: np.ndarray,
    rho: np.ndarray,
) -> np.ndarray:
    """Mask anomalous levels; q kg/kg, n /kg, ice mm6/kg, rho kg/m3.

    Inputs have (level, y, x) shape. Density is a thermodynamic approximation
    used only for a loose dominance test, not to reconstruct replacement DBZ.
    """
    if dbz.ndim != 3 or any(a.shape != dbz.shape for a in (q, n, ice, rho)):
        raise ValueError("Radar moments must share (level, y, x) shape")
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        ratio = n * ice / np.square(q) * 1e-12 * (np.pi * 0.91 / 6) ** 2
        ice_dbz = 10 * np.log10(ice * rho)
    finite = (
        np.isfinite(dbz)
        & np.isfinite(q)
        & np.isfinite(n)
        & np.isfinite(ice)
        & np.isfinite(rho)
        & (rho > 0)
    )
    inconsistent = (
        (q <= 0) | (n <= 0) | (ratio > 1.4 * 1.05) | (ratio < (1 + 1 / 165) / 1.05)
    ) & (ice > 0)
    candidates = finite & inconsistent & (dbz >= 45) & (ice_dbz >= dbz - 0.9691)
    cores = np.isfinite(dbz) & (dbz > 100)
    seeds = candidates & cores.any(axis=0)[None, :, :]
    return horizontal_closure(seeds, candidates)


def dataset_ice_mask(dataset, index: int, raw: np.ndarray) -> tuple[np.ndarray, dict]:
    """Read one time of audited microphysics fields, or retain basic QC if absent."""
    empty = np.zeros(raw.shape, dtype=bool)
    if not np.any(np.isfinite(raw) & (raw > 100)):
        return empty, {"ice_edge_status": "no_extreme_core"}
    missing = [name for name in REQUIRED_FIELDS if name not in dataset.variables]
    if missing:
        return empty, {
            "ice_edge_status": "fields_unavailable",
            "missing_fields": missing,
        }

    def read(name: str) -> np.ndarray:
        variable = dataset[name]
        if variable.dimensions != dataset["DBZ"].dimensions:
            raise ValueError(f"{name} dimensions differ from DBZ")
        field = np.ma.asarray(variable[index], dtype=float).filled(np.nan)
        if field.shape != raw.shape:
            raise ValueError(f"{name} shape differs from DBZ")
        return field

    q, n, ice = (read(name) for name in ("QICE", "NI", "z_ice"))
    pressure = read("P") + read("PB")
    theta = read("T") + 300
    vapor = read("QVAPOR")
    valid = (
        np.isfinite(pressure)
        & (pressure > 0)
        & np.isfinite(theta)
        & (theta > 0)
        & np.isfinite(vapor)
        & (vapor >= 0)
    )
    rho = np.full(raw.shape, np.nan)
    temp = theta[valid] * (pressure[valid] / 1e5) ** (287 / 1004)
    rho[valid] = pressure[valid] / (287 * temp * (1 + 0.61 * vapor[valid]))
    mask = ice_edge_mask(raw, q, n, ice, rho)
    return mask, {
        "ice_edge_status": "applied",
        "ice_edge_rule": QC_VERSION,
        "ice_edge_removed_cells": int(mask.sum()),
        "ice_edge_removed_le100_cells": int((mask & (raw <= 100)).sum()),
    }
