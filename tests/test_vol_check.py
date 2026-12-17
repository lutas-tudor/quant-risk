"""Avertismentul de volatilitate: fereastra de risc față de calibrarea simulării (prag 25% relativ, ambele direcții)
și sensibilitatea doar-GBM cu volatilitatea recentă (rulare separată, setările implicite neschimbate)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels
from vol_check import VOL_TOLERANCE, vol_check, vol_warning

START, END = pd.Timestamp("2025-10-21"), pd.Timestamp("2026-10-20")


def fake(recent: float, calibration: float = 0.20, garch: float | None = 0.22):  # type: ignore[no-untyped-def]
    risk = SimpleNamespace(annualized_vol=recent, start=START, end=END)
    models = {} if garch is None else {"garch": SimpleNamespace(details={"garch_current_vol_period": garch / np.sqrt(252)})}
    sim = SimpleNamespace(calibration={"vol_annual": calibration}, models=models,
                          config=SimpleNamespace(periods_per_year=252, calibration_years=5.0))
    return vol_check(risk, sim)  # type: ignore[arg-type]


def test_threshold_is_respected_in_both_directions() -> None:
    assert VOL_TOLERANCE == 0.25
    assert not fake(0.25).flagged and not fake(0.15).flagged  # exact ±25%: fără avertisment
    up, down = fake(0.2501), fake(0.1499)
    assert up.flagged and up.effect == "subestimat"
    assert down.flagged and down.effect == "supraestimat"
    assert vol_warning(fake(0.24)) is None and vol_warning(None) is None


def test_warning_text_has_both_values_garch_and_effect() -> None:
    text = vol_warning(fake(0.41, 0.29, garch=0.281))
    assert "41,0% anualizat în fereastra de risc (21.10.2025 → 20.10.2026)" in text
    assert "față de 29,0% în fereastra de calibrare (5 ani)" in text and "+41% relativ" in text
    assert "volatilitatea condiționată curentă GJR-GARCH: 28,1%" in text
    assert "riscul simulat poate fi subestimat" in text and "Simularea folosește volatilitatea din calibrare" in text
    calm = vol_warning(fake(0.12, 0.29, garch=None))
    assert "supraestimat" in calm and "GJR-GARCH: " not in calm


class RegimeProvider:
    """5+ ani cu volatilitate 1%/zi, apoi ultimul an cu ``last_vol`` pe zi."""

    name = "regime"

    def __init__(self, last_vol: float) -> None:
        self.last_vol = last_vol

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(12)
        idx = pd.bdate_range("2017-01-02", periods=2400)
        vol = np.where(np.arange(len(idx)) >= len(idx) - 252, self.last_vol, 0.01)
        close = 100 * np.exp(np.cumsum(rng.normal(0, 1, len(idx)) * vol))
        df = pd.DataFrame({"Open": close, "High": close * 1.004, "Low": close * 0.996, "Close": close,
                           "Adj Close": close, "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.mark.parametrize("last_vol,flagged", [(0.025, True), (0.01, False)])
def test_end_to_end_warning_and_gbm_sensitivity(tmp_path: Path, last_vol: float, flagged: bool) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [RegimeProvider(last_vol)])
    p = float(manager.load("VOL.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300)
    res = run_full_analysis("VOL.DE", manager, levels=TradeLevels(p, p * 1.2, p * 0.9), capital=10_000,
                            sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path, copy_prompt=False,
                            sensitivity=False, replay=False, instrument=InstrumentConfig("cfd", spread_pct=0.002))
    has_warning = any("Volatilitatea recentă diferă mult" in n for n in res.notices)
    assert has_warning is flagged
    html = res.html_path.read_text(encoding="utf-8")
    assert ("Volatilitatea recentă diferă mult" in html) is flagged and ("Volatilitatea recentă diferă mult"
                                                                         in res.prompt) is flagged
    vs = res.vol_sensitivity
    if flagged:
        assert vs is not None and vs.horizon == "1y" and vs.sigma_recent > vs.sigma_standard * 1.25
        # aceeași sămânță și aceeași poziție; mai multă volatilitate → stopul mai des, deci P(țintă întâi) diferă
        assert vs.ptf_recent is not None and vs.ptf_standard == res.simulation.models["gbm"].horizons["1y"].prob_target_first
        assert vs.ev_eur_standard == pytest.approx(res.execution.stats["gbm"]["1y"].ev_eur)
        assert "Sensibilitate (doar GBM, aceeași sămânță" in html and "Sensibilitate (doar GBM" in res.prompt
        assert "setările simulării nu se schimbă" in res.prompt
    else:
        assert vs is None and "Sensibilitate (doar GBM" not in res.prompt
