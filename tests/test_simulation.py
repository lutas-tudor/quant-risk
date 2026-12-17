"""Teste pentru sizing.py și simulation.py (fără rețea)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from risk_engine import InvalidPriceDataError
from simulation import (
    ModelUnavailableError,
    SimulationConfig,
    SimulationError,
    Simulator,
    _garch_shocks,
)
from sizing import TradeLevels, size_position


def make_prices(n: int = 1500, vol: float = 0.012, drift: float = 0.0004, seed: int = 1) -> pd.Series:
    rng = np.random.default_rng(seed)
    r = rng.standard_t(5, n) * vol + drift
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range("2020-01-01", periods=n), name="Adj Close")


FAST = dict(n_paths=1000, chunk_size=500)


# ------------------------------- sizing -------------------------------------- #
def test_levels_validation() -> None:
    with pytest.raises(ValueError):
        TradeLevels(entry=100, target=120, stop=110)
    with pytest.raises(ValueError):
        TradeLevels(entry=100, target=90, stop=80)
    with pytest.raises(ValueError):
        TradeLevels(entry=-1)
    assert TradeLevels(100, 130, 90).reward_risk == pytest.approx(3.0)
    assert TradeLevels(100).reward_risk is None


def test_size_position_basic_and_cap() -> None:
    s = size_position(10_000, TradeLevels(100, 130, 90), risk_fraction=0.01)
    assert s.shares == 10 and s.risk_amount == pytest.approx(100) and not s.capped
    c = size_position(10_000, TradeLevels(100, None, 99), risk_fraction=0.05, max_position_fraction=0.2)
    assert c.shares == 20 and c.capped and c.position_fraction == pytest.approx(0.2)
    with pytest.raises(ValueError):
        size_position(10_000, TradeLevels(100))
    with pytest.raises(ValueError):
        size_position(0, TradeLevels(100, None, 90))


# ----------------------------- configurare ----------------------------------- #
@pytest.mark.parametrize(
    "kw",
    [dict(n_paths=10), dict(models=("x",)), dict(drift_mode="a"), dict(horizons={}), dict(confidence=1.0)],
)
def test_config_invalid(kw: dict) -> None:
    with pytest.raises(ValueError):
        SimulationConfig(**kw)


def test_horizon_steps_sorted() -> None:
    steps = SimulationConfig(horizons={"2y": 2, "1m": 1 / 12}).horizon_steps()
    assert list(steps) == ["1m", "2y"] and steps["2y"] == 504 and steps["1m"] == 21


# ------------------------------- simulare ------------------------------------ #
def test_run_structure_and_reproducibility() -> None:
    p = make_prices()
    lv = TradeLevels(p.iloc[-1], p.iloc[-1] * 1.3, p.iloc[-1] * 0.9)
    cfg = SimulationConfig(**FAST)
    a = Simulator(cfg).run(p, lv)
    b = Simulator(cfg).run(p, lv)
    assert set(a.models) == {"gbm", "bootstrap", "garch"}
    for name, m in a.models.items():
        assert set(m.horizons) == set(cfg.horizons)
        np.testing.assert_array_equal(m.horizons["1y"].returns, b.models[name].horizons["1y"].returns)
        h = m.horizons["1y"]
        assert h.returns.size == 1000
        assert h.percentiles[5] < h.percentiles[50] < h.percentiles[95]
        assert h.cvar <= h.var < 0 or h.cvar <= h.var
        assert -1 < h.mdd_p5 <= h.mdd_median <= 0
        assert m.fan.prices[50][0] == pytest.approx(a.spot)
        assert m.fan.steps[-1] == 504


def test_monotonic_in_time() -> None:
    p = make_prices()
    rep = Simulator(SimulationConfig(models=("gbm",), **FAST)).run(p, TradeLevels(None, p.iloc[-1] * 1.3, p.iloc[-1] * 0.9))
    hs = [rep.models["gbm"].horizons[k] for k in rep.horizon_labels]
    assert [h.steps for h in hs] == sorted(h.steps for h in hs)
    assert all(a.prob_hit_target <= b.prob_hit_target + 1e-12 for a, b in zip(hs, hs[1:]))
    assert all(a.prob_hit_stop <= b.prob_hit_stop + 1e-12 for a, b in zip(hs, hs[1:]))
    assert all(a.mdd_p5 >= b.mdd_p5 - 1e-12 for a, b in zip(hs, hs[1:]))
    assert hs[-1].prob_target_first <= hs[-1].prob_hit_target


def test_zero_drift_martingale_and_drift_modes() -> None:
    p = make_prices(vol=0.01, drift=0.0)
    cfg = SimulationConfig(models=("gbm",), n_paths=20000, chunk_size=5000, horizons={"1y": 1.0})
    mean_zero = Simulator(cfg).run(p).models["gbm"].horizons["1y"].mean
    assert abs(mean_zero) < 0.02  # E[S_T] ~ S_0
    rf = Simulator(SimulationConfig(models=("gbm",), n_paths=20000, chunk_size=5000, horizons={"1y": 1.0},
                                    drift_mode="risk_free", risk_free_rate=0.05)).run(p)
    assert rf.models["gbm"].horizons["1y"].mean > mean_zero + 0.02


def test_bootstrap_matches_volatility() -> None:
    p = make_prices()
    rep = Simulator(SimulationConfig(models=("gbm", "bootstrap"), n_paths=4000, chunk_size=2000, horizons={"1y": 1.0})).run(p)
    g, b = (np.std(rep.models[m].horizons["1y"].returns) for m in ("gbm", "bootstrap"))
    assert b == pytest.approx(g, rel=0.15)


def test_levels_edge_cases_and_warnings() -> None:
    p = make_prices()
    spot = p.iloc[-1]
    rep = Simulator(SimulationConfig(models=("gbm",), **FAST)).run(p, TradeLevels(target=spot * 0.5))
    assert any("țintă" in w for w in rep.warnings)
    far = Simulator(SimulationConfig(models=("gbm",), **FAST)).run(p, TradeLevels(target=spot * 100, stop=spot * 0.001))
    h = far.models["gbm"].horizons["1y"]
    assert h.prob_hit_target == 0 and h.prob_hit_stop == 0 and h.prob_target_first == 0
    none = Simulator(SimulationConfig(models=("gbm",), **FAST)).run(p)
    assert none.models["gbm"].horizons["1y"].prob_hit_target is None
    off = Simulator(SimulationConfig(models=("gbm",), **FAST)).run(p, TradeLevels(entry=spot * 1.2))
    assert any("intrare" in w for w in off.warnings)


def test_short_history_skips_garch_but_runs_others() -> None:
    p = make_prices(n=150)
    rep = Simulator(SimulationConfig(**FAST)).run(p)
    assert "garch" in rep.skipped and set(rep.models) == {"gbm", "bootstrap"}
    assert any("GARCH" in w for w in rep.warnings)
    with pytest.raises(ModelUnavailableError):
        _garch_shocks(np.zeros(100))


def test_errors() -> None:
    with pytest.raises(SimulationError):
        Simulator(SimulationConfig(**FAST)).run(make_prices(n=30))
    with pytest.raises(InvalidPriceDataError):
        Simulator(SimulationConfig(**FAST)).run(pd.Series([1.0, -1.0, 2.0]))
    with pytest.raises(SimulationError):
        Simulator(SimulationConfig(models=("garch",), **FAST)).run(make_prices(n=150))


def test_accepts_ohlcv_frame() -> None:
    p = make_prices()
    frame = pd.DataFrame({"Close": p, "Adj Close": p})
    rep = Simulator(SimulationConfig(models=("gbm",), **FAST)).run(frame)
    assert rep.spot == pytest.approx(p.iloc[-1])


# ------------------- regresii găsite pe date reale (oct. 2026) ------------------- #
def test_size_position_whole_shares_too_expensive_warns() -> None:
    """BTC-USD: buget de risc 100, risc pe unitate 8 230 → 0 unități întregi, cu explicație (nu „0 acțiuni” mut)."""
    s = size_position(10_000, TradeLevels(82_300, 98_760, 74_070), risk_fraction=0.01)
    assert s.shares == 0 and s.risk_amount == 0
    assert len(s.warnings) == 1 and "--lot-size" in s.warnings[0] and "8.230,00" in s.warnings[0]


def test_size_position_fractional_lot() -> None:
    s = size_position(10_000, TradeLevels(82_300, 98_760, 74_070), risk_fraction=0.01, lot_size=0.0001)
    assert s.shares == pytest.approx(0.0121) and s.risk_amount <= 100 and not s.warnings
    assert s.quantity_text == "0,0121 unități"
    assert size_position(10_000, TradeLevels(100, 130, 90)).quantity_text == "10 acțiuni"
    # 0.3 / 0.1 = 2.9999999999999996 în virgulă mobilă: nu trebuie pierdut un lot
    assert size_position(3, TradeLevels(2, None, 1), risk_fraction=0.1, lot_size=0.1).shares == pytest.approx(0.3)
    with pytest.raises(ValueError):
        size_position(10_000, TradeLevels(100, None, 90), lot_size=0)


def test_size_position_zero_because_of_exposure_cap_says_so() -> None:
    s = size_position(10_000, TradeLevels(82_300, None, 82_000), risk_fraction=0.5)
    assert s.shares == 0 and s.capped
    assert len(s.warnings) == 1 and "Plafonul de expunere" in s.warnings[0]


def test_garch_long_run_vol_targets_sample_variance() -> None:
    """Variance targeting: nivelul pe termen lung GARCH = vol. eșantionului (ca la GBM), nu ω/(1−persistență) liber.

    Pe BTC-USD MLE-ul liber dădea 78% anualizat vs 51% eșantion → GARCH la 2 ani era alt nivel de risc.
    """
    rng = np.random.default_rng(11)
    # regim volatil la început, liniștit apoi, șocuri t(3) — profil asemănător BTC 2021–2026
    vol = np.r_[np.full(700, 0.04), np.full(1125, 0.024)]
    log_ret = rng.standard_t(3, vol.size) * vol / np.sqrt(3)
    _, details, long_run_var = _garch_shocks(log_ret)
    sample_sd = float(np.std(log_ret, ddof=1))
    assert np.sqrt(long_run_var) == pytest.approx(sample_sd, rel=1e-9)
    assert details["garch_long_run_vol_period"] == pytest.approx(sample_sd, rel=1e-9)
    assert "garch_long_run_vol_mle_period" in details
    # volatilitatea curentă e refiltrată cu ω țintit și rămâne în intervalul plauzibil
    assert 0.2 * sample_sd < details["garch_current_vol_period"] < 3 * sample_sd


def test_garch_long_horizon_dispersion_comparable_to_gbm() -> None:
    prices = make_prices(n=1300, vol=0.02, seed=5)
    rep = Simulator(SimulationConfig(horizons={"2y": 2.0}, **FAST)).run(prices)
    sd = {m: float(np.std(np.log1p(r.horizons["2y"].returns))) for m, r in rep.models.items()}
    assert sd["garch"] == pytest.approx(sd["gbm"], rel=0.25)
