"""Teste pentru deriva de echilibru (breakeven_drift.py) și pentru consecvența textelor (prag real, R unic). Fără rețea."""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
import scan
import services
from breakeven_drift import (
    MONOTONE_TOL_R,
    OUT_HIGH,
    OUT_LOW,
    BreakevenDrift,
    DriftRoot,
    breakeven_lines,
    cagr,
    ev_at,
    solve_breakeven,
    typical_growth,
)
from data_manager import DataManager, DataManagerConfig
from expectancy import expectancy_lines, reward_risk
from instrument import InstrumentConfig, build_plan, make_path_hook
from pipeline import run_full_analysis
from sensitivity import sensitivity_lines
from simulation import SimulationConfig, Simulator
from sizing import TradeLevels
from i18n import format_value as fv  # formatul afișat (limba română în teste)

VOL = 0.015
STEPS = {"3m": 63, "1y": 252}


def gbm_paths(n: int = 3000, steps: int = 252, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.exp(np.cumsum(-0.5 * VOL**2 + rng.normal(0, VOL, (n, steps)), axis=1))


def plan_for(**costs: float):  # type: ignore[no-untyped-def]
    kind = "cfd" if "financing_annual_rate" in costs else "shares"
    plan, _ = build_plan(InstrumentConfig(kind, **costs), 100.0, TradeLevels(target=120, stop=90), 252, capital=10_000)
    assert plan is not None
    return plan


# ------------------------------- rezolvarea ------------------------------- #
def test_ev_is_monotone_in_drift_and_root_gives_zero_ev() -> None:
    ratio, plan = gbm_paths(), plan_for(spread_pct=0.004)
    roots = solve_breakeven(ratio, plan, STEPS, -0.5 * VOL**2, VOL**2, 252)
    unit = -plan.pnl_at(plan.stop_ratio)  # type: ignore[arg-type]
    for h, r in roots.items():
        evs = [ev for _, ev in r.grid]
        assert r.monotone and all(b >= a - MONOTONE_TOL_R * unit for a, b in zip(evs, evs[1:]))
        assert r.status == "ok" and r.rate is not None and -0.30 < r.rate < 0.60
        check = ev_at(ratio, plan, {h: STEPS[h]}, r.rate, -0.5 * VOL**2, VOL**2, 252)[h]
        assert abs(check) < 0.01 * unit  # EV recalculat la rădăcină ≈ 0 (sub 1% din R)
    # costuri mai mari → e nevoie de o creștere mai mare ca să ieși pe zero
    dearer = solve_breakeven(ratio, plan_for(spread_pct=0.02), STEPS, -0.5 * VOL**2, VOL**2, 252)
    assert dearer["1y"].rate > roots["1y"].rate  # type: ignore[operator]


def test_cfd_financing_needs_growth_and_no_root_is_reported() -> None:
    ratio = gbm_paths()
    cfd = solve_breakeven(ratio, plan_for(spread_pct=0.001, financing_annual_rate=0.07), STEPS, -0.5 * VOL**2,
                          VOL**2, 252)
    assert cfd["1y"].rate is not None and 0.03 < cfd["1y"].rate < 0.12  # finanțarea de 7%/an trebuie acoperită
    hopeless = solve_breakeven(ratio, plan_for(commission_fixed_eur=500.0), STEPS, -0.5 * VOL**2, VOL**2, 252)
    assert all(r.rate is None and r.status == OUT_HIGH for r in hopeless.values())
    be = BreakevenDrift({"gbm": hopeless}, ["1y"], 0.24, None, None)
    text = "\n".join(breakeven_lines(be, "1y"))
    assert "pierde după costuri chiar și cu o creștere medie de 60%/an" in text and "în afara intervalului" in text


def test_median_of_models_with_out_of_range_statuses() -> None:
    def roots(rate: float | None, status: str = "ok") -> dict[str, DriftRoot]:
        return {"1y": DriftRoot("1y", rate, status, True)}

    mixed = BreakevenDrift({"gbm": roots(0.05), "bootstrap": roots(None, OUT_HIGH), "garch": roots(None, OUT_HIGH)},
                           ["1y"], 0.2, 0.08, 0.1)
    assert mixed.median("1y") == (None, OUT_HIGH)
    low = BreakevenDrift({"gbm": roots(None, OUT_LOW), "bootstrap": roots(0.02), "garch": roots(0.03)}, ["1y"], 0.2,
                         None, None)
    assert low.median("1y") == (0.02, "ok")


def test_zero_drift_matches_the_previous_report_and_main_results_unchanged() -> None:
    rng = np.random.default_rng(3)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0002, 0.013, 1500))),
                      index=pd.bdate_range("2019-01-01", periods=1500))
    spot = float(close.iloc[-1])
    levels = TradeLevels(spot, spot * 1.2, spot * 0.9)
    plan, _ = build_plan(InstrumentConfig("shares", spread_pct=0.002), spot, levels, 252, capital=10_000)
    cfg = SimulationConfig(n_paths=600, chunk_size=250, horizons={"3m": 0.25, "1y": 1.0}, seed=5)

    def at_zero(ratio, steps, drift_step, var_step, ppy):  # type: ignore[no-untyped-def]
        return ev_at(ratio, plan, steps, 0.0, drift_step, var_step, ppy)  # derivă zero = cea a simulării

    with_an = Simulator(cfg).run(close, levels, path_hook=make_path_hook(plan), path_analyzer=at_zero)
    plain = Simulator(cfg).run(close, levels, path_hook=make_path_hook(plan))
    for name, m in with_an.models.items():
        for h in m.horizons:
            assert m.analysis[h] == pytest.approx(float(m.path_outputs[h]["pnl"].mean()), rel=1e-12, abs=1e-9)
            assert np.array_equal(m.horizons[h].returns, plain.models[name].horizons[h].returns)


def test_cagr_on_constructed_growth() -> None:
    idx = pd.bdate_range("2012-01-02", "2024-12-31")
    years = (idx - idx[0]).days / 365.25
    close = pd.Series(100 * 1.10 ** years, index=idx)
    assert cagr(close, 5) == pytest.approx(0.10, abs=1e-6) and cagr(close, 10) == pytest.approx(0.10, abs=1e-6)
    assert cagr(close.iloc[-500:], 5) is None  # mai puțin de 5 ani de istoric
    assert typical_growth(0.10, 0.2) == pytest.approx(math.exp(math.log(1.1) - 0.02) - 1)


# ------------------------------- integrare și consecvență ------------------------------- #
class FakeProvider:
    name = "fake"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(sum(map(ord, symbol)))
        idx = pd.bdate_range("2014-01-01", periods=3200)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, idx.size)))
        df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close / 1.01, "Close": close,
                           "Adj Close": close, "Volume": 1.0}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


SIM = SimulationConfig(n_paths=400, horizons={"3m": 0.25, "1y": 1.0})
FIXED_THRESHOLD = re.compile(r"(?<![\d.,])40%")


@pytest.mark.slow
def test_report_prompt_have_breakeven_section_and_consistent_r(manager: DataManager, tmp_path: Path) -> None:
    last = float(manager.load("AAA.DE").frame["Adj Close"].iloc[-1])
    entry = round(last * 0.98, 2)  # ordin limită sub piață: totul (simulare, R, prag, EV) pornește de la limită
    levels = TradeLevels(entry, round(last * 1.2, 2), round(last * 0.9, 2))
    res = run_full_analysis("AAA.DE", manager, levels=levels, capital=10_000, sim_config=SIM, out_dir=tmp_path,
                            copy_prompt=False, instrument=InstrumentConfig("shares", spread_pct=0.002),
                            entry_mode="limit")
    html = res.html_path.read_text(encoding="utf-8")
    be = res.breakeven
    assert be is not None and be.horizons == ["3m", "1y"] and set(be.by_model) == set(res.simulation.models)
    assert "De ce creștere ai nevoie ca să ieși pe zero" in html and "Mediana modelelor" in html  # titlul corectat (M17)
    assert "## Deriva de echilibru" in res.prompt and "CAGR-ul prețului ajustat al simbolului: " in html
    assert "/an în ultimii 5 ani și " in html and "/an în ultimii 10 ani" in html
    assert "trecutul nu garantează viitorul" in html
    # R: un singur preț de start (misiunea 4), același în card, în prag, în baza calculului și în prompt
    assert res.simulation.spot == pytest.approx(entry)
    rr = reward_risk(res.simulation.levels.target, res.simulation.levels.stop, res.simulation.spot,
                     res.simulation.levels.entry)
    assert rr is not None and rr.from_entry is None  # intrarea = prețul de start: nicio a doua valoare R
    assert res.execution is not None and res.execution.threshold is not None
    assert res.execution.threshold.reward_risk == pytest.approx(rr.from_spot)
    card = f"{fv(rr.from_spot, '.2f')} față de prețul de start"
    assert f'<div class="v">{fv(rr.from_spot, ".2f")}</div>' in html and "față de intrarea ta" not in html
    assert f"R = {fv(rr.from_spot, '.2f')})" in html and f"R = {card}" in res.prompt
    assert f"R = {fv(rr.from_spot, '.2f')})" in res.prompt
    assert "Raport recompensă/risc" not in html and "valoare la intrarea ta" in html
    assert "la prețul de start" in html and "(= 1 R)" in html
    # fără praguri fixe în textul generat
    texts = sensitivity_lines(res.sensitivity, "1y") + expectancy_lines(  # type: ignore[arg-type]
        __import__("expectancy").expectancy(res.simulation, res.execution), "1y") + breakeven_lines(be, "1y")
    assert texts and not any(FIXED_THRESHOLD.search(x) for x in texts)
    assert "pragul de echilibru după costuri este" in "\n".join(texts)


@pytest.mark.slow
def test_cli_app_and_scan_show_breakeven(manager: DataManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    last = float(manager.load("AAA.DE").frame["Adj Close"].iloc[-1])
    assert analyze.main(["AAA.DE", "--entry", f"{last:.2f}", "--target", f"{last * 1.2:.2f}", "--stop",
                         f"{last * 0.9:.2f}", "--paths", "200", "--horizons", "1y", "--out-dir", str(tmp_path / "o"),
                         "--no-clipboard", "--no-journal"]) == 0
    assert "Deriva de echilibru: " in capsys.readouterr().out
    res = run_full_analysis("AAA.DE", manager, levels=TradeLevels(last, last * 1.2, last * 0.9), sim_config=SIM,
                            out_dir=tmp_path / "a", copy_prompt=False, instrument=InstrumentConfig("shares"))
    assert services.summarize_result(res, "1y")["breakeven_lines"]
    monkeypatch.setattr(scan, "build_data_manager", lambda *a, **k: manager)
    assert scan.main(["--symbols", "AAA.DE,BBB.DE", "--target-pct", "0.2", "--stop-pct", "0.1", "--paths", "300",
                      "--out-dir", str(tmp_path / "s"), "--cache-dir", str(tmp_path / "c")]) == 0
    csv = pd.read_csv(next((tmp_path / "s").glob("scan_*.csv")))
    assert "breakeven_drift" in csv.columns and csv.loc[csv.status == "ok", "breakeven_drift"].notna().all()
    html = next((tmp_path / "s").glob("scan_*.html")).read_text(encoding="utf-8")
    assert "Deriva de echilibru 1y" in html
    plain = run_full_analysis("AAA.DE", manager, sim_config=SIM, out_dir=tmp_path / "p", copy_prompt=False,
                              instrument=InstrumentConfig("shares"))
    assert plain.breakeven is None and "ce creștere ai nevoie" not in plain.html_path.read_text(encoding="utf-8")


@pytest.mark.slow
def test_same_probability_everywhere(manager: DataManager, tmp_path: Path) -> None:
    """Regresie: secțiunea de valoare așteptată folosea media modelelor, sensibilitatea mediana → cifre diferite."""
    from expectancy import expectancy

    last = float(manager.load("AAA.DE").frame["Adj Close"].iloc[-1])
    res = run_full_analysis("AAA.DE", manager, levels=TradeLevels(last, last * 1.2, last * 0.9), capital=10_000,
                            sim_config=SIM, out_dir=tmp_path, copy_prompt=False,
                            instrument=InstrumentConfig("shares", spread_pct=0.002))
    exp = expectancy(res.simulation, res.execution)
    ev_h = exp.get("1y") if exp is not None else None
    zero = res.sensitivity.row("zero", "1y") if res.sensitivity is not None else None
    summary = services.summarize_result(res, "1y")
    assert ev_h is not None and zero is not None and res.replay_comparison is not None
    values = {ev_h.prob_target_first, zero.prob_target_first, summary["prob_target_first"],
              res.replay_comparison.sim_mean[0]}
    assert len(values) == 1, values
    assert summary["prob_loss"] == zero.prob_loss
