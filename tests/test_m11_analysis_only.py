"""Misiunea 11: ``Simulator.run(analysis_only=True)`` dă analizorului EXACT aceleași traiectorii și atingeri ca rularea
completă (aceleași extrageri din generatori), doar fără statisticile aplicației."""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd
import pytest

from simulation import SimulationConfig, Simulator
from sizing import TradeLevels


def _ohlc(n: int = 600, seed: int = 4) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(0.018 * rng.standard_t(4, n) / np.sqrt(2.0)))
    spread = np.abs(rng.normal(0.0, 0.01, (3, n)))
    idx = pd.bdate_range("2018-01-01", periods=n)
    return pd.DataFrame({"Open": close * (1 + spread[0] - spread[1]), "High": close * (1 + spread[0] + spread[2]),
                         "Low": close * (1 - spread[1] - spread[2]), "Close": close, "Adj Close": close}, index=idx)


def _digest(*arrays: np.ndarray | None) -> str:
    h = hashlib.sha256()
    for a in arrays:
        h.update(b"none" if a is None else np.ascontiguousarray(a).tobytes())
    return h.hexdigest()


def _analyzer(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
    """Amprenta a tot ce primește analizorul: traiectoriile, parametrii și atingerile pe mai multe niveluri."""
    out = {"paths": _digest(ratio), "params": (dict(horizon_steps), drift_step, var_step, ppy)}
    if touch_fn is not None:
        at = touch_fn.prepare(ratio)
        for levels in ((None, 0.9), (None, 0.75), (1.2, None), (1.1, 0.95), None):
            res = at(levels)
            out[str(levels)] = _digest(*(res.get(k) for k in ("target", "stop", "low", "open")))
    return out


@pytest.mark.parametrize("levels_mode", ["intraday", "close"])
@pytest.mark.parametrize("excursion", ["sampled", "bridge"])
def test_analysis_only_gives_the_analyzer_exactly_the_same_inputs(levels_mode: str, excursion: str) -> None:
    frame = _ohlc()
    cfg = SimulationConfig(n_paths=1100, chunk_size=1000, seed=17, horizons={"1m": 21 / 252, "3m": 63 / 252},
                           calibration_years=2.0, levels_mode=levels_mode, bootstrap_excursion=excursion)
    s0 = float(frame["Close"].iloc[-1])
    levels = TradeLevels(entry=s0, target=s0 * 10.0, stop=s0 * 0.97)
    full = Simulator(cfg).run(frame, levels, start_price=s0, path_analyzer=_analyzer)
    only = Simulator(cfg).run(frame, levels, start_price=s0, path_analyzer=_analyzer, analysis_only=True)
    assert set(full.models) == set(only.models) == {"gbm", "bootstrap", "garch"}
    for name, m in full.models.items():
        assert only.models[name].analysis == m.analysis
        assert only.models[name].details == m.details
        assert only.models[name].horizons == {} and m.horizons
    if levels_mode == "intraday":
        assert len(full.models["gbm"].analysis) > 2  # atingerile chiar au fost comparate


def test_analysis_only_refuses_what_it_would_ignore() -> None:
    frame = _ohlc(400)
    sim = Simulator(SimulationConfig(n_paths=100, seed=1))
    with pytest.raises(ValueError):
        sim.run(frame, analysis_only=True)
    with pytest.raises(ValueError):
        sim.run(frame, path_analyzer=_analyzer, path_hook=lambda r, h: {}, analysis_only=True)
    with pytest.raises(ValueError):
        sim.run(frame, path_analyzer=_analyzer, scenarios={"zero": 0.0}, analysis_only=True)
