"""Misiunea 11: partea atingerilor independentă de nivel, calculată o dată (``_TouchBase``, ``touch_fn.prepare``),
dă EXACT atingerile vechi (implementarea veche copiată aici ca referință).

Poarta reală e hash-ul ieșirilor (``tools/bench.py``); testele de aici fixează echivalența pe intrări aleatoare și pe
cazuri-limită (egalitate exactă cu bariera, u = 0, varianță zero, varianță pe pas, niveluri absente).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from simulation import Simulator, _TouchBase


def old_bridge_touch(prev_log, log, barrier_log, var, u, below):  # type: ignore[no-untyped-def]
    a = prev_log - barrier_log
    c = log - barrier_log
    if not below:
        a, c = -a, -c
    crossed = c <= 0
    inside = (a > 0) & (c > 0)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        p = np.where(inside, np.exp(-2.0 * a * c / var), 0.0)
    return crossed | (u < p)


def old_touches(ratio, t_ratio, s_ratio, var, u_t, u_s, exc=None):  # type: ignore[no-untyped-def]
    if exc is not None:
        log = np.log(ratio)
        T = ratio.shape[1]
        lo = np.exp(log + exc["low"][:, :T])
        hi = np.exp(log + exc["high"][:, :T])
        op = np.exp(log + exc["open"][:, :T])
        out = {"target": None, "stop": None, "low": lo, "open": op}
        gap_s = op <= s_ratio if s_ratio else None
        gap_t = op >= t_ratio if t_ratio else None
        if s_ratio:
            stop = lo <= s_ratio
            out["stop"] = stop & ~gap_t if gap_t is not None else stop
            out["stop_exit"] = np.where(gap_s, op, s_ratio)
        if t_ratio:
            target = hi >= t_ratio
            out["target"] = target & ~gap_s if gap_s is not None else target
            out["target_exit"] = np.where(gap_t, op, t_ratio)
        return out
    log = np.log(ratio)
    prev = np.hstack([np.zeros((ratio.shape[0], 1)), log[:, :-1]])
    return {
        "target": None if t_ratio is None or u_t is None else old_bridge_touch(prev, log, math.log(t_ratio), var, u_t, False),
        "stop": None if s_ratio is None or u_s is None else old_bridge_touch(prev, log, math.log(s_ratio), var, u_s, True),
    }


def _paths(seed: int = 3, n: int = 400, T: int = 60, sigma: float = 0.02) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.exp(np.cumsum(sigma * rng.standard_normal((n, T)) - 0.5 * sigma**2, axis=1))


def _same(a, b) -> None:  # type: ignore[no-untyped-def]
    a, b = ({k: v for k, v in d.items() if k != "high"} for d in (a, b))  # High-ul zilei: adăugat la M39 (E1), doar dat mai departe
    assert a.keys() == b.keys()
    for k in a:
        if a[k] is None or b[k] is None:
            assert a[k] is None and b[k] is None, k
        else:
            assert a[k].dtype == b[k].dtype and np.array_equal(a[k], b[k], equal_nan=True), k


@pytest.mark.parametrize("with_exc", [False, True])
def test_touches_and_prepared_touches_are_the_old_ones(with_exc: bool) -> None:
    ratio = _paths(5)
    rng = np.random.default_rng(7)
    u_t, u_s = rng.random(ratio.shape), rng.random(ratio.shape)
    exc = ({"low": -rng.uniform(0, 0.03, ratio.shape), "high": rng.uniform(0, 0.03, ratio.shape),
            "open": rng.normal(0, 0.01, ratio.shape)} if with_exc else None)
    var = rng.uniform(1e-5, 1e-3, ratio.shape)
    for t, s in ((1.1, 0.92), (None, 0.95), (1.05, None), (None, None)):
        _same(Simulator._touches(ratio, t, s, var, u_t, u_s, exc), old_touches(ratio, t, s, var, u_t, u_s, exc))
    base = _TouchBase(ratio, exc)
    for t, s in ((1.1, 0.92), (None, 0.95), (1.2, 0.8)):  # aceeași bază pentru mai multe niveluri
        _same(Simulator._touches_at(base, t, s, var, u_t, u_s), old_touches(ratio, t, s, var, u_t, u_s, exc))
    if not with_exc:
        assert np.array_equal(base.prev, np.hstack([np.zeros((ratio.shape[0], 1)), np.log(ratio)[:, :-1]]))


@pytest.mark.parametrize("with_exc", [False, True])
def test_touch_fn_prepare_equals_touch_fn(with_exc: bool) -> None:
    """``touch_fn.prepare(ratio)(levels)`` = ``touch_fn(ratio, levels)`` = vechea cale, pentru traiectorii deplasate."""
    ratio = _paths(9)
    n, T = ratio.shape
    rng = np.random.default_rng(1)
    exc = ({"open": rng.normal(0, 0.01, (n, T)), "low": -rng.uniform(0, 0.03, (n, T)),
            "high": rng.uniform(0, 0.03, (n, T))} if with_exc else None)
    aux = [(rng.random((n // 2, T)), rng.random((n // 2, T)), rng.uniform(1e-5, 1e-3, (n // 2, T)),
            rng.random((n // 2, T)), None if exc is None else {k: a[: n // 2] for k, a in exc.items()}),
           (rng.random((n - n // 2, T)), rng.random((n - n // 2, T)), rng.uniform(1e-5, 1e-3, (n - n // 2, T)),
            rng.random((n - n // 2, T)), None if exc is None else {k: a[n // 2:] for k, a in exc.items()})]
    fn = Simulator()._touch_fn(aux, 1.15, 0.9)
    shifted = ratio * np.exp(0.0003 * np.arange(1, T + 1))
    at = fn.prepare(shifted[:, :40])
    for levels in (None, (None, 0.93), (1.08, 0.97), (None, None)):
        a = at(levels)
        b = fn(shifted[:, :40], levels=levels)
        _same(a, b)
        t, s = (1.15, 0.9) if levels is None else levels
        u_t = np.vstack([x[0] for x in aux])[:, :40]
        u_s = np.vstack([x[1] for x in aux])[:, :40]
        var = np.vstack([x[2] for x in aux])[:, :40]
        ex = None if exc is None else {k: v[:, :40] for k, v in exc.items()}
        ref = old_touches(shifted[:, :40], t, s, var, None if t is None else u_t, None if s is None else u_s, ex)
        _same({k: a[k] for k in ref}, ref)
        assert np.array_equal(a["closeout_u"], np.vstack([x[3] for x in aux])[:, :40])
