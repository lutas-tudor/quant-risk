"""Misiunea 5, etapa 6: bootstrap și stopuri — martorul GBM pentru rezultatul brut, sensibilitatea la lățimea
blocului, excursia intraday eșantionată din aceeași zi (Open/High/Low) și secvența „V”."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from data_manager import DataManager, DataManagerConfig
from instrument import EXIT_STOP, ExecutionPlan, InstrumentConfig, execute_paths
from pipeline import build_configs, run_full_analysis
from simulation import SimulationConfig, Simulator, bootstrap_excursions
from sizing import TradeLevels


def ohlc(n: int = 1600, seed: int = 4, phi: float = -0.25) -> pd.DataFrame:
    """Randamente cu revenire (φ < 0) și bare cu Open / High / Low reale."""
    rng = np.random.default_rng(seed)
    e = rng.standard_t(5, n) * 0.012
    r = np.empty(n)
    r[0] = e[0]
    for t in range(1, n):
        r[t] = phi * r[t - 1] + e[t]
    close = 100 * np.exp(np.cumsum(r))
    prev = np.r_[close[0], close[:-1]]
    open_ = prev * np.exp(rng.normal(0, 0.004, n))
    high = np.maximum(np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.008, n))), close)
    low = np.minimum(np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.008, n))), close)
    idx = pd.bdate_range("2019-01-01", periods=n)
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Adj Close": close, "Volume": 1e6},
                        index=idx)


class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        f = ohlc()
        return f if start is None else f[f.index >= pd.Timestamp(start)]


def _analysis(tmp_path: Path, **kw):  # type: ignore[no-untyped-def]
    kw.setdefault("bootstrap_check", True)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(dm.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=6000, seed=2)
    return run_full_analysis("SAP.DE", dm, levels=TradeLevels(p, p * 1.12, p * 0.92), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                             sensitivity=False, replay=True,
                             instrument=InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002), **kw)


# --------------------------------------------------------------------------- #
# 6.1 / 6.2 — martorul GBM și lățimea blocului, în aceeași secțiune
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_gbm_control_gross_is_zero_and_block_widths_are_reported(tmp_path: Path) -> None:
    res = _analysis(tmp_path)
    chk = res.bootstrap_check
    assert chk is not None
    assert abs(chk.gbm_gross) <= 3 * chk.gbm_gross_se  # martingal: brutul ≈ 0 în eroarea Monte Carlo
    widths = [w.block_length for w in chk.widths]
    assert widths[:3] == [5, 10, 20] and chk.widths[-1].auto and chk.widths[-1].block_length >= 1
    for w in chk.widths:
        assert 0 <= w.p_target <= 1 and 0 <= w.p_stop <= 1 and w.ev_se > 0 and w.p_closeout is not None
    page, prompt = res.html_path.read_text(encoding="utf-8"), res.prompt
    for text in (page, prompt):
        assert "Bootstrap: martorul GBM și lățimea blocului" in text
        assert "Martor GBM" in text and "lățimea automată" in text and "instabil" in text


# --------------------------------------------------------------------------- #
# 6.3 — excursia intraday eșantionată din aceeași zi
# --------------------------------------------------------------------------- #
def test_sampled_excursions_keep_prices_and_use_the_same_day_high_low() -> None:
    f = ohlc()
    exc = bootstrap_excursions(f)
    assert exc is not None and (exc.low <= 0).all() and (exc.high >= 0).all()
    spot = float(f["Close"].iloc[-1])
    lv = TradeLevels(spot, spot * 1.1, spot * 0.94)
    runs = {}
    for mode in ("bridge", "sampled"):
        cfg = SimulationConfig(n_paths=3000, seed=8, models=("bootstrap",), levels_mode="intraday",
                               horizons={"3m": 0.25}, bootstrap_excursion=mode)
        runs[mode] = Simulator(cfg).run(f, lv)
    a, b = runs["bridge"].models["bootstrap"], runs["sampled"].models["bootstrap"]
    assert np.array_equal(a.horizons["3m"].returns, b.horizons["3m"].returns)  # aceleași prețuri
    assert b.details.get("excursion") == 1.0 and a.details.get("excursion", 0.0) == 0.0
    assert b.horizons["3m"].prob_hit_stop >= b.horizons["3m"].close_levels[1] - 1e-12  # intraday ≥ pe închideri
    no_hl = f.assign(High=f["Close"], Low=f["Close"], Open=f["Close"])
    assert bootstrap_excursions(no_hl) is None  # fără High/Low reale → podul brownian, ca înainte


@pytest.mark.slow
def test_stop_touches_compared_with_the_replay_in_the_report(tmp_path: Path) -> None:
    res = _analysis(tmp_path)
    cmp = res.bootstrap_check.stop_touch
    assert cmp is not None and set(cmp) == {"sampled", "bridge", "history"}
    text = " ".join(res.bootstrap_check.lines)
    assert "Efectul intraday asupra P(stop întâi)" in text and "Nivelurile absolute nu se compară" in text
    assert "subestimarea față de istoric" not in text  # nivelurile depind de trend: se compară creșterile intraday


# --------------------------------------------------------------------------- #
# 6.4 — secvența „V”: stopul se execută doar dacă bariera e atinsă intraday
# --------------------------------------------------------------------------- #
def test_v_shaped_capitulation_executes_the_stop_only_if_touched_intraday() -> None:
    plan = ExecutionPlan(instrument=InstrumentConfig("shares"), capital=10_000.0, units=10.0, spot=100.0,
                         target_ratio=1.2, stop_ratio=0.95, periods_per_year=252)
    closes = np.array([[0.98, 0.97, 1.02]])  # capitulare, apoi revenire în 3 zile; închiderile rămân peste stop
    touched = execute_paths(closes, plan, {"h": 3}, {"target": np.zeros((1, 3), bool),
                                                     "stop": np.array([[False, True, False]])})["h"]
    assert touched["exit_code"][0] == EXIT_STOP and touched["exit_ratio"][0] == pytest.approx(0.95)
    untouched = execute_paths(closes, plan, {"h": 3}, {"target": np.zeros((1, 3), bool),
                                                       "stop": np.zeros((1, 3), bool)})["h"]
    assert untouched["exit_code"][0] != EXIT_STOP and untouched["exit_ratio"][0] == pytest.approx(1.02)
    # executat în groapă, revenirea e pierdută: comportamentul corect al unui stop (documentat), nu un bug
    assert touched["pnl"][0] < untouched["pnl"][0]


@pytest.mark.slow
def test_v_behaviour_is_documented_in_the_report(tmp_path: Path) -> None:
    from levels_text import STOP_IN_THE_DIP

    res = _analysis(tmp_path, bootstrap_check=False)
    assert res.prompt.count(STOP_IN_THE_DIP) == 1 and STOP_IN_THE_DIP in res.html_path.read_text(encoding="utf-8")
