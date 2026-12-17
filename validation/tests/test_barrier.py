"""Testele misiunii 10 (barierele în jos): rezultatul real, probabilitățile din traiectorii și formula podului."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import barrier_events as be  # noqa: E402
import barrier_predict as bp  # noqa: E402
from events import Bars  # noqa: E402


def _bars(low: list[float], close: list[float]) -> Bars:
    n = len(close)
    idx = pd.bdate_range("2020-01-01", periods=n)
    return Bars(idx, np.full(n, 100.0), np.full(n, 110.0), np.array(low, float), np.array(close, float),
                pd.DataFrame(index=idx))


def test_real_outcome_uses_the_low_intraday_and_the_close_otherwise() -> None:
    n = 300
    low = [99.0] * n
    close = [100.0] * n
    low[10], close[10] = 89.0, 94.0  # Low −11%, închiderea −6%
    out = be.barrier_outcomes(_bars(low, close), 0, 100.0)
    assert out[be.hit_column("intraday", "H60", 0.10)] == 1.0
    assert out[be.hit_column("close", "H60", 0.10)] == 0.0
    assert out[be.hit_column("close", "H60", 0.05)] == 1.0
    assert out[be.hit_column("intraday", "H60", 0.125)] == 0.0
    assert not out["censored_H250"]


def test_real_outcome_counts_only_bars_inside_the_horizon_and_censors_at_the_end() -> None:
    n = 200
    low, close = [99.0] * n, [100.0] * n
    low[60] = 80.0  # a 61-a bară: în afara lui H60 (bara de intrare inclusă), în H120
    out = be.barrier_outcomes(_bars(low, close), 0, 100.0)
    assert out[be.hit_column("intraday", "H60", 0.15)] == 0.0
    assert out[be.hit_column("intraday", "H120", 0.15)] == 1.0
    assert out["censored_H250"] and np.isnan(out[be.hit_column("intraday", "H250", 0.15)])


def test_probabilities_from_paths_close_and_touch() -> None:
    ratio = np.array([[1.0, 0.96, 0.99], [1.0, 1.01, 1.02], [0.98, 0.94, 0.97]])

    def touch_fn(r, levels):  # Low = închiderea − 2%
        return {"stop": r * 0.98 <= levels[1]}

    out = bp.barrier_probabilities(ratio, {"H2": 2, "H3": 3}, touch_fn, depths=(0.03, 0.05))
    assert out[("H2", 0.03)][1] == 2 / 3  # pe închideri: 0,96 și 0,94
    assert out[("H2", 0.05)][1] == 1 / 3
    assert out[("H2", 0.05)][0] == 2 / 3  # intraday: 0,96 × 0,98 ≤ 0,95
    assert out[("H3", 0.03)][0] >= out[("H3", 0.03)][1]


def test_bridge_touch_matches_the_continuous_barrier_formula() -> None:
    """Mecanismul aplicației (``simulation.bridge_touch``) pe GBM cu derivă zero în preț: P(min ≤ b) pe T pași trebuie să
    fie formula închisă a mișcării browniene cu derivă (reflecția), nu doar probabilitatea pe închideri."""
    from simulation import bridge_touch

    rng = np.random.default_rng(7)
    n, steps, sigma = 40_000, 60, 0.02
    mu = -0.5 * sigma**2  # deriva log-ului pentru un preț fără tendință
    log = np.cumsum(mu + sigma * rng.standard_normal((n, steps)), axis=1)
    prev = np.hstack([np.zeros((n, 1)), log[:, :-1]])
    b = math.log(0.90)
    hit = bridge_touch(prev, log, b, sigma**2, rng.random((n, steps)), below=True).any(axis=1)
    T = steps
    exact = (norm.cdf((b - mu * T) / (sigma * math.sqrt(T)))
             + math.exp(2 * mu * b / sigma**2) * norm.cdf((b + mu * T) / (sigma * math.sqrt(T))))
    se = math.sqrt(exact * (1 - exact) / n)
    assert abs(hit.mean() - exact) < 4 * se
    close_only = (log <= b).any(axis=1).mean()
    assert close_only < exact - 4 * se  # închiderile singure subestimează atingerea


def test_select_events_keeps_family_a_and_dedups_the_rest() -> None:
    ev = pd.DataFrame({"event_id": ["a1", "b1", "c1", "b2"], "family": ["A", "B", "C", "B"],
                       "symbol": ["X", "X", "X", "X"],
                       "entry_date": pd.to_datetime(["2020-01-02", "2020-01-02", "2020-02-03", "2020-02-03"])})
    out = be.select_events(ev).set_index("event_id")
    # b1 = aceeași zi ca a1 (scos); în 03.02 rămâne B înaintea lui C
    assert out.set.to_dict() == {"a1": "principal", "b2": "secundar"}
