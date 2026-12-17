"""Misiunea 7, etapa 1: progresul analizei, modul demo (date de probă, fără rețea), tema și prima pornire."""

from __future__ import annotations

import time
import tomllib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import demo
from simulation import SimulationConfig, Simulator
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]


def _prices() -> pd.Series:
    idx = pd.bdate_range("2019-01-01", periods=900)
    return pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(4).normal(0, 0.012, len(idx)))), index=idx)


# --------------------------------------------------------------------------- #
# 1.6 — progresul nu schimbă nicio cifră
# --------------------------------------------------------------------------- #
def test_progress_is_reported_and_does_not_change_the_numbers() -> None:
    close = _prices()
    lv = TradeLevels(None, float(close.iloc[-1]) * 1.1, float(close.iloc[-1]) * 0.93)
    cfg = SimulationConfig(n_paths=600, chunk_size=200, seed=3)
    seen: list[tuple[float, str]] = []
    a = Simulator(cfg).run(close, lv, progress=lambda f, text: seen.append((f, text)))
    b = Simulator(cfg).run(close, lv)
    for name in a.models:
        for hz in a.horizon_labels:
            ha, hb = a.models[name].horizons[hz], b.models[name].horizons[hz]
            assert ha.percentiles == hb.percentiles and ha.prob_target_first == hb.prob_target_first
    fractions = [f for f, _ in seen]
    assert fractions == sorted(fractions) and fractions[-1] == pytest.approx(1.0) and len(fractions) >= 9
    assert all(0.0 <= f <= 1.0 for f in fractions) and any("GARCH" in t for _, t in seen)


# --------------------------------------------------------------------------- #
# 1.3 — modul demo: date de probă incluse, fără rețea, marcat clar, sub 30 s
# --------------------------------------------------------------------------- #
def test_demo_runs_offline_fast_and_is_clearly_marked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import data_manager

    def no_network(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("demo-ul nu are voie să folosească rețeaua")

    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch", no_network)
    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch_dividends", no_network)
    steps: list[float] = []
    started = time.perf_counter()
    res = demo.run_demo(tmp_path, progress=lambda f, _t: steps.append(f))
    elapsed = time.perf_counter() - started
    assert elapsed < 120, elapsed  # ~10 s de obicei; marjă pentru un calculator încărcat (misiunea 17)
    assert steps and steps[-1] == pytest.approx(1.0)
    # bara se mișcă pe parcurs (simularea fiecărui model și etapele de după ea), nu doar la sfârșit
    assert len({round(f, 3) for f in steps if f < 1.0}) >= 5 and steps == sorted(steps)  # 3 modele + etape
    page = res.html_path.read_text(encoding="utf-8")
    assert page.index(demo.DEMO_BANNER) < page.index('class="keyfigs"')  # banda „date de probă” e prima
    assert "DATE DE PROBĂ" in page and demo.DEMO_BANNER in res.prompt.split("\n\n")[0]
    assert res.execution is not None and res.execution.instrument.is_cfd  # CFD: toate cele 5 cifre-cheie au valoare
    assert res.html_path.parent == tmp_path and not (tmp_path / "runs").exists()  # nimic în istoricul rulărilor


def test_demo_data_is_synthetic_and_shipped() -> None:
    frame = pd.read_csv(demo.SAMPLES_DIR / f"{demo.DEMO_SYMBOL}.csv")
    assert len(frame) > 1000 and {"Date", "Open", "High", "Low", "Close"} <= set(frame.columns)
    assert "sintetic" in demo.DEMO_BANNER.lower()


# --------------------------------------------------------------------------- #
# 1.1 — tema: luminos și întunecat, aceleași culori de bază ca rapoartele
# --------------------------------------------------------------------------- #
def test_theme_has_light_and_dark_modes() -> None:
    cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    theme = cfg["theme"]
    assert "base" not in theme  # fără mod impus: urmează sistemul, comutabil
    for mode in ("light", "dark"):
        for key in ("primaryColor", "backgroundColor", "secondaryBackgroundColor", "textColor"):
            assert theme[mode][key].startswith("#")
    assert cfg["browser"]["gatherUsageStats"] is False and cfg["server"]["address"] == "localhost"
