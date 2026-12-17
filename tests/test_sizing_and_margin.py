"""Misiunea 4, etapa C: dimensionarea fără stop, prețurile de avertizare / închidere forțată și închiderea forțată
verificată intraday (pod brownian în simulare, Low-ul barei în rejucare)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

import analyze
from history_replay import ReplaySetup, replay
from instrument import (EXIT_CLOSEOUT, NO_STOP_PREFIX, ExecutionPlan, InstrumentConfig, build_plan, execute_paths,
                        margin_levels, margin_lines, position_lines)
from sizing import TradeLevels

CFD = InstrumentConfig("cfd", leverage=5.0)
STEPS = {"1y": 252}


# --------------------------------------------------------------------------- #
# C1: fără stop, CFD-ul nu mai primește expunerea maximă
# --------------------------------------------------------------------------- #
def test_cfd_without_stop_is_sized_conservatively_with_a_visible_warning() -> None:
    plan, warnings = build_plan(CFD, 100.0, TradeLevels(None, 120.0, None), 252, capital=10_000.0)
    assert plan is not None and plan.sizing_basis == "conservative"
    assert plan.notional == pytest.approx(10_000.0, abs=100.0)  # 1× capitalul, nu 5× (50 000)
    assert plan.notional / CFD.effective_leverage / plan.capital == pytest.approx(0.2, abs=0.01)
    w = [x for x in warnings if x.startswith(NO_STOP_PREFIX)]
    assert len(w) == 1 and "50.000,00 EUR" in w[0] and "--notional" in w[0]
    assert "expunere conservatoare de 1× capitalul" in " ".join(
        position_lines(_report(plan)))


def test_explicit_notional_wins_and_is_not_flagged() -> None:
    plan, warnings = build_plan(CFD, 100.0, TradeLevels(), 252, capital=10_000.0, notional=25_000.0)
    assert plan is not None and plan.units == 250 and plan.sizing_basis == "explicit"
    assert not any(x.startswith(NO_STOP_PREFIX) for x in warnings)
    with pytest.raises(ValueError):
        build_plan(CFD, 100.0, TradeLevels(), 252, capital=10_000.0, notional=-1.0)


def test_shares_without_stop_and_cfd_with_stop_are_unchanged() -> None:
    shares = InstrumentConfig("shares")
    # misiunea 5 (2.4): acțiunile fără stop cer alocarea explicită (înainte: tot capitalul, „all_capital”)
    plan, warnings = build_plan(shares, 100.0, TradeLevels(), 252, capital=10_000.0)
    assert plan is None and warnings[0].startswith("Fără alocare")
    plan, warnings = build_plan(shares, 100.0, TradeLevels(), 252, capital=10_000.0, allocation=1.0)
    assert plan is not None and plan.units == 100 and plan.sizing_basis == "explicit" and not warnings
    plan, _ = build_plan(CFD, 100.0, TradeLevels(100.0, 120.0, 90.0), 252, capital=10_000.0)
    assert plan is not None and plan.units == 10 and plan.sizing_basis == "risk"  # 1% din 10 000 / 10 EUR


def test_cli_notional_and_margin() -> None:
    args = analyze.build_parser().parse_args(["SAP.DE", "--instrument", "cfd", "--leverage", "5", "--margin", "2000"])
    assert analyze.notional_from_args(args, 5.0) == pytest.approx(10_000.0)
    args = analyze.build_parser().parse_args(["SAP.DE", "--instrument", "cfd", "--notional", "7000"])
    assert analyze.notional_from_args(args, 5.0) == pytest.approx(7_000.0)
    with pytest.raises(SystemExit):
        analyze.build_parser().parse_args(["SAP.DE", "--notional", "1", "--margin", "1"])


# --------------------------------------------------------------------------- #
# C2: prețurile de avertizare și de închidere forțată, marja folosită
# --------------------------------------------------------------------------- #
def _plan(capital: float = 300.0, warning: float | None = 1.3) -> ExecutionPlan:
    return ExecutionPlan(instrument=CFD, capital=capital, units=10.0, spot=100.0, target_ratio=None, stop_ratio=None,
                         periods_per_year=252, margin_warning_level=warning)


def _report(plan: ExecutionPlan):  # type: ignore[no-untyped-def]
    from types import SimpleNamespace

    from instrument import summarize_execution
    ratio = np.ones((10, 252))
    return summarize_execution({"gbm": SimpleNamespace(path_outputs=execute_paths(ratio, plan, STEPS))}, plan, STEPS)


def test_margin_prices_by_hand() -> None:
    # valoare 1 000, capital 300, levier 5: equity(p) = 300 + 10 (p − 100), marja(p) = 10 p / 5 = 2 p
    ml = margin_levels(_plan())
    assert ml.margin == pytest.approx(200.0) and ml.margin_pct == pytest.approx(200 / 300)
    assert ml.closeout_price == pytest.approx(700 / 9)  # 300 + 10 (p − 100) = 0,5 × 2 p
    assert ml.warning_price == pytest.approx(700 / 7.4)  # 300 + 10 (p − 100) = 1,3 × 2 p
    assert ml.drop(ml.closeout_price) == pytest.approx(1 - 7 / 9)
    assert margin_levels(_plan(capital=2_000.0)).closeout_price is None  # capitalul acoperă pierderea totală
    assert margin_levels(ExecutionPlan(instrument=InstrumentConfig("shares"), capital=300.0, units=10.0, spot=100.0,
                                       target_ratio=None, stop_ratio=None, periods_per_year=252)) is None


def test_margin_prices_match_the_simulated_closeout() -> None:
    plan = _plan()
    p = margin_levels(plan).closeout_price / 100.0
    T = 5
    above = np.full((1, T), p * 1.001)
    below = np.full((1, T), p * 0.999)
    assert not (execute_paths(above, plan, {"1y": T})["1y"]["exit_code"] == EXIT_CLOSEOUT).any()
    assert (execute_paths(below, plan, {"1y": T})["1y"]["exit_code"] == EXIT_CLOSEOUT).all()


def test_margin_lines_text() -> None:
    text = " ".join(margin_lines(_plan()))
    assert "Marja folosită: 200,00 EUR = 66,7% din capital." in text
    assert "Avertizarea de marjă (equity ≤ 130% din marjă): la 94,59 EUR (o scădere de 5,4% față de prețul de start)" in text
    assert "Închiderea forțată (equity ≤ 50% din marjă): la 77,78 EUR (o scădere de 22,2% față de prețul de start)" in text
    pos = " ".join(position_lines(_report(_plan())))
    assert "Închiderea forțată (equity ≤ 50% din marjă): la 77,78 EUR" in pos and "Marjă inițială: 200,00 EUR" in pos
    assert "Marja folosită" not in pos  # marja e deja în linia „Marjă inițială”


# --------------------------------------------------------------------------- #
# C3: închiderea forțată între închideri
# --------------------------------------------------------------------------- #
def test_bridge_closeout_probability_and_exit_at_the_barrier() -> None:
    plan = _plan(warning=None)
    x = margin_levels(plan).closeout_price / 100.0  # 0,7778
    n, var = 200_000, 0.002
    ratio = np.full((n, 2), x * 1.02)  # ambele închideri peste barieră: doar podul o poate atinge
    u = np.random.default_rng(3).random((n, 2))
    out = execute_paths(ratio, plan, {"1y": 2}, {"target": None, "stop": None, "closeout_u": u, "var": var})["1y"]
    closed = out["exit_code"] == EXIT_CLOSEOUT
    a = math.log(x * 1.02) - math.log(x)
    p1 = math.exp(-2 * math.log(1 / x) * a / var)  # pasul 1 pornește de la 1 (prețul de start)
    p2 = math.exp(-2 * a * a / var)
    expected = 1 - (1 - p1) * (1 - p2)
    assert closed.mean() == pytest.approx(expected, abs=4 * math.sqrt(expected * (1 - expected) / n))
    assert np.allclose(out["exit_ratio"][closed], x)  # la barieră, nu la închiderea de după
    plain = execute_paths(ratio, plan, {"1y": 2})["1y"]
    assert not (plain["exit_code"] == EXIT_CLOSEOUT).any()  # pe închideri: nimic


def test_closeout_bridge_needs_no_levels_and_leaves_prices_unchanged() -> None:
    from simulation import SimulationConfig, Simulator
    from instrument import make_path_hook

    rng = np.random.default_rng(5)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 1500))), index=pd.bdate_range("2019-01-01", periods=1500))
    spot = float(close.iloc[-1])
    plan, _ = build_plan(CFD, spot, TradeLevels(), 252, capital=3_000.0, units=math.floor(15_000 / spot))
    reps = {}
    for mode in ("close", "intraday"):
        cfg = SimulationConfig(n_paths=2_000, chunk_size=1_000, seed=7, levels_mode=mode, horizons={"1y": 1.0})
        reps[mode] = Simulator(cfg).run(close, TradeLevels(), path_hook=make_path_hook(plan))
    for model in reps["close"].models:
        c, i = reps["close"].models[model], reps["intraday"].models[model]
        assert np.array_equal(c.horizons["1y"].returns, i.horizons["1y"].returns)  # aceleași prețuri
        pc = (c.path_outputs["1y"]["exit_code"] == EXIT_CLOSEOUT).mean()
        pi = (i.path_outputs["1y"]["exit_code"] == EXIT_CLOSEOUT).mean()
        assert pi > pc > 0  # intraday: în plus închiderile atinse între două închideri
        assert np.array_equal(i.close_path_outputs["1y"]["exit_code"], c.path_outputs["1y"]["exit_code"])


def test_replay_closeout_uses_the_bar_low() -> None:
    idx = pd.bdate_range("2020-01-01", periods=30)
    close = pd.Series(100.0, index=idx)
    frame = pd.DataFrame({"Open": 100.0, "High": 100.0, "Low": 100.0, "Close": 100.0, "Adj Close": 100.0}, index=idx)
    frame.loc[idx[15], "Low"] = 80.0  # închiderea rămâne 100; bariera e la ~77,8 → încă nu
    plan = _plan(warning=None)
    setup = ReplaySetup(target_pct=0.5, stop_pct=0.4, horizon_bars=10, step=1)
    r = replay(close, setup, ohlc=frame, levels_mode="intraday", plan=plan)
    assert r.full.net.p_closeout == 0.0
    frame.loc[idx[15], "Low"] = 75.0  # sub barieră
    r = replay(close, setup, ohlc=frame, levels_mode="intraday", plan=plan)
    c = replay(close, setup, ohlc=frame, levels_mode="close", plan=plan)
    assert r.full.net.p_closeout == pytest.approx(0.5) and c.full.net.p_closeout == 0.0
    frame.loc[idx[15], "Open"] = 70.0  # gap sub barieră → ieșirea la Open, nu la barieră
    g = replay(close, setup, ohlc=frame, levels_mode="intraday", plan=plan)
    assert g.full.net.mean < r.full.net.mean


def test_closeout_comparison_text() -> None:
    from level_modes import closeout_mode_lines

    text = " ".join(closeout_mode_lines({"1y": (0.031, 0.018)}, "1y", replay_probs=(0.05, 0.02)))
    assert "P(închidere forțată) la 1y: 3,1% intraday față de 1,8% doar pe închideri (+1,3 pp)" in text
    assert "5,0% cu Low-ul barei față de 2,0% pe închideri (+3,0 pp)" in text


def test_pipeline_no_stop_cfd_warning_first_and_margin_prices_in_report_and_prompt(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from data_manager import DataManager, DataManagerConfig
    from pipeline import build_configs, run_full_analysis

    class Provider:
        name = "p"

        def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
            idx = pd.bdate_range("2019-01-01", periods=1500)
            c = 120 * np.exp(np.cumsum(np.random.default_rng(5).normal(0.0, 0.02, len(idx))))
            return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=4)
    common = dict(capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg, copy_prompt=False, sensitivity=False,
                  replay=False, instrument=InstrumentConfig("cfd", leverage=5.0, spread_pct=0.001))
    res = run_full_analysis("SAP.DE", dm, out_dir=tmp_path / "a", **common)
    assert res.notices[0].startswith(NO_STOP_PREFIX)
    assert res.execution.plan.sizing_basis == "conservative"
    assert res.execution.plan.notional <= 10_000.0
    prompt = res.prompt
    html = res.html_path.read_text(encoding="utf-8")
    for text in (prompt, html):
        assert NO_STOP_PREFIX in text and "Închiderea forțată (equity ≤" in text and "Marjă inițială" in text
    res = run_full_analysis("SAP.DE", dm, out_dir=tmp_path / "b", notional=20_000.0, **common)
    assert not any(n.startswith(NO_STOP_PREFIX) for n in res.notices)
    assert res.execution.plan.sizing_basis == "explicit"
    assert res.execution.plan.notional == pytest.approx(20_000.0, rel=0.01)


def test_intraday_closeouts_are_always_warned_first() -> None:
    plan = _plan(warning=1.3)
    rng = np.random.default_rng(9)
    ratio = np.exp(np.cumsum(rng.normal(0, 0.02, (5_000, 120)), axis=1))
    touch = {"target": None, "stop": None, "closeout_u": rng.random((5_000, 120)), "var": 0.02 ** 2}
    out = execute_paths(ratio, plan, {"1y": 120}, touch)["1y"]
    closed = out["exit_code"] == EXIT_CLOSEOUT
    plain = execute_paths(ratio, plan, {"1y": 120})["1y"]
    assert closed.mean() > (plain["exit_code"] == EXIT_CLOSEOUT).mean()
    assert not (closed & ~out["margin_warned"]).any()
    assert out["margin_warned"].mean() >= plain["margin_warned"].mean()


def test_dividend_retention_lowers_the_equity_for_the_closeout() -> None:
    base = _plan(warning=None)
    taxed = ExecutionPlan(instrument=CFD, capital=300.0, units=10.0, spot=100.0, target_ratio=None, stop_ratio=None,
                          periods_per_year=252, dividend_tax_rate=2.0)  # extrem, ca să mute pragul vizibil
    ratio = np.full((1, 30), margin_levels(base).closeout_price / 100.0 * 1.01)
    assert not (execute_paths(ratio, base, {"1y": 30})["1y"]["exit_code"] == EXIT_CLOSEOUT).any()
    assert (execute_paths(ratio, taxed, {"1y": 30})["1y"]["exit_code"] == EXIT_CLOSEOUT).all()


def test_no_closeout_comparison_noise_when_both_are_zero() -> None:
    from level_modes import closeout_mode_lines

    assert closeout_mode_lines({"1y": (0.0, 0.0)}, "1y", replay_probs=(0.0, 0.0)) == []
    assert len(closeout_mode_lines({"1y": (0.001, 0.0)}, "1y")) == 1
    text = " ".join(margin_lines(_plan(capital=2_000.0)))
    assert "nu poate fi atins (capitalul acoperă pierderea totală)." in text and "calculate fără swap" not in text
