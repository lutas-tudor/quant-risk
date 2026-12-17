"""Etapa A3 (misiunea 4): invarianți analitici ai simulării, verificați în toleranța Monte Carlo (20 000 traiectorii,
GBM, derivă zero, fără costuri):

* P(țintă înainte de stop) ≈ (S0 − stop) / (țintă − stop) — prețul e martingală, iar cu ieșirea exact la nivel
  (intraday) E[preț la ieșire] = S0 (oprire opțională), când aproape toate traiectoriile ating un nivel;
* P(stop atins până la T) față de formula continuă a GBM pentru bariera inferioară;
* EV = Σ P(rezultat) · P&L mediu(rezultat) și EV(p_BE) = 0 sunt în ``test_outcome_basis.py``."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from simulation import SimulationConfig, Simulator
from sizing import TradeLevels

N = 20_000


def prices(vol_daily: float = 0.015, seed: int = 3) -> pd.Series:
    idx = pd.bdate_range("2015-01-01", periods=1600)
    r = np.random.default_rng(seed).normal(0.0, vol_daily, len(idx))
    return pd.Series(100 * np.exp(np.cumsum(r)), index=idx)


def run(levels: TradeLevels, horizons: dict[str, float], mode: str = "intraday"):  # type: ignore[no-untyped-def]
    cfg = SimulationConfig(n_paths=N, seed=9, models=("gbm",), horizons=horizons, levels_mode=mode)
    return Simulator(cfg).run(prices(), levels)


def test_target_before_stop_matches_the_martingale_value() -> None:
    p = prices()
    s0 = float(p.iloc[-1])
    target, stop = s0 * 1.08, s0 * 0.94
    sim = run(TradeLevels(None, target, stop), {"3y": 3.0})
    h = sim.models["gbm"].horizons["3y"]
    expiry = 1 - h.prob_target_first - h.prob_stop_first
    assert expiry < 0.002  # aproape toate traiectoriile ating un nivel
    expected = (s0 - stop) / (target - stop)
    se = math.sqrt(expected * (1 - expected) / N)
    assert abs(h.prob_target_first - expected) < 3.5 * se + expiry


@pytest.mark.parametrize("label, years", [("1m", 1 / 12), ("3m", 0.25), ("1y", 1.0)])
def test_barrier_hit_probability_matches_the_continuous_gbm_formula(label: str, years: float) -> None:
    p = prices()
    s0 = float(p.iloc[-1])
    sim = run(TradeLevels(None, None, s0 * 0.9), {label: years})
    sigma = sim.calibration["vol_annual"]
    steps = round(years * 252)
    t = steps / 252
    nu = -0.5 * sigma**2  # derivă zero în preț: log-deriva = −σ²/2
    b = math.log(0.9)
    formula = norm.cdf((b - nu * t) / (sigma * math.sqrt(t))) + math.exp(2 * nu * b / sigma**2) * norm.cdf(
        (b + nu * t) / (sigma * math.sqrt(t)))
    got = sim.models["gbm"].horizons[label].prob_hit_stop
    se = math.sqrt(formula * (1 - formula) / N)
    assert abs(got - formula) < 3.5 * se + 0.002, (got, formula)
