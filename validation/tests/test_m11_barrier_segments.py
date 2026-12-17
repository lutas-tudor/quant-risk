"""Misiunea 11: probabilitățile de barieră citite pe intervale de coloane dau exact valorile vechi (acumulate)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import barrier_predict as bp  # noqa: E402
from simulation import Simulator  # noqa: E402


def _old_barrier_probabilities(ratio, horizon_steps, touch_fn=None, depths=bp.DEPTHS):  # type: ignore[no-untyped-def]
    run_min = np.minimum.accumulate(ratio, axis=1)
    out = {}
    for d in depths:
        b = 1.0 - d
        touched = None
        if touch_fn is not None:
            touched = np.logical_or.accumulate(touch_fn(ratio, levels=(None, b))["stop"], axis=1)
        for h, steps in horizon_steps.items():
            p_close = float((run_min[:, steps - 1] <= b).mean())
            p_intra = float(touched[:, steps - 1].mean()) if touched is not None else np.nan
            out[(h, d)] = (p_intra, p_close)
    return out


def test_barrier_probabilities_by_segments_equal_the_accumulated_ones() -> None:
    rng = np.random.default_rng(8)
    n, T = 600, 250
    ratio = np.exp(np.cumsum(0.02 * rng.standard_normal((n, T)) - 0.0002, axis=1))
    aux = [(rng.random((n, T)), rng.random((n, T)), 0.0004, None)]
    fn = Simulator()._touch_fn(aux, 10.0, 0.97)  # cu ``prepare``, ca în predicții
    plain = lambda r, levels=None: fn(r, levels=levels)  # noqa: E731 - fără ``prepare``: calea generică
    steps = {"H120": 120, "H60": 60, "H250": 250}  # ordinea dicționarului nu contează
    old = _old_barrier_probabilities(ratio, steps, fn)
    assert bp.barrier_probabilities(ratio, steps, fn) == old
    assert bp.barrier_probabilities(ratio, steps, plain) == old
    closes_only = bp.barrier_probabilities(ratio, steps)
    assert all(np.isnan(v[0]) and v[1] == old[k][1] for k, v in closes_only.items())


def test_barrier_probabilities_by_row_blocks_equal_the_whole_matrix() -> None:
    """Blocurile de rânduri (uniformele, varianța pe pas și excursiile aceluiași bloc) dau exact matricea întreagă,
    inclusiv cu blocuri care nu împart exact numărul de rânduri și cu două blocuri de simulare în ``aux``."""
    rng = np.random.default_rng(21)
    n, T = 700, 250
    ratio = np.exp(np.cumsum(0.02 * rng.standard_normal((n, T)) - 0.0002, axis=1))
    var = rng.uniform(1e-4, 9e-4, (n, T))
    exc = {k: -np.abs(rng.normal(0.0, 0.01, (n, T))) if k == "low" else rng.normal(0.0, 0.005, (n, T))
           for k in ("open", "low", "high")}
    exc["high"] = np.abs(exc["high"])
    halves = (slice(0, 400), slice(400, n))  # ca două blocuri de simulare (``chunk_size``)
    u_t, u_s = rng.random((n, T)), rng.random((n, T))
    steps = {"H60": 60, "H120": 120, "H250": 250}
    for with_exc in (False, True):
        aux = [(u_t[h], u_s[h], var[h], None, {k: a[h] for k, a in exc.items()} if with_exc else None) for h in halves]
        fn = Simulator()._touch_fn(aux, 10.0, 0.97)
        old = _old_barrier_probabilities(ratio, steps, fn)
        for block in (1, 7, 256, 699, 700, 5000):
            new = bp.barrier_probabilities(ratio, steps, fn, block_rows=block)
            assert new == old and list(new) == list(bp.barrier_probabilities(ratio, steps, fn))
