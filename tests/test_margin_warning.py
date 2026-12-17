"""Avertizarea de marjă (misiunea 3, etapa 5b): P(nivel de marjă ≤ pragul de avertizare al platformei, pe parcurs)
lângă P(închidere forțată), pe equity-ul contului = capitalul analizei. Toate ieșirile existente (inclusiv închiderile
forțate) rămân identice; o marjă inițială peste 30% din capital produce un avertisment."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from instrument import (EXIT_CLOSEOUT, MARGIN_CAPITAL_NOTE, ExecutionPlan, InstrumentConfig, execute_paths,
                        execution_table, margin_use_notice, position_lines, summarize_execution)

CFD = InstrumentConfig("cfd", spread_pct=0.003, leverage=5.0, financing_daily_rate=0.0002, swap_days_per_year=365)
STEPS = {"3m": 63, "1y": 252}


def paths(seed: int) -> np.ndarray:
    return np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.02, (2000, 252)), axis=1))


def plan(capital: float, warning: float | None = None, cfg: InstrumentConfig = CFD) -> ExecutionPlan:
    return ExecutionPlan(instrument=cfg, capital=capital, units=10.0, spot=100.0, target_ratio=1.5, stop_ratio=0.5,
                         periods_per_year=252, margin_warning_level=warning)


def test_warning_level_changes_no_other_output() -> None:
    ratio = paths(1)
    a = execute_paths(ratio, plan(300.0), STEPS)
    b = execute_paths(ratio, plan(300.0, 1.3), STEPS)
    for h in STEPS:
        assert set(b[h]) == set(a[h]) | {"margin_warned"}
        for key in a[h]:
            assert np.array_equal(a[h][key], b[h][key]), key  # inclusiv codurile de închidere forțată
    touch = {"target": ratio >= 1.5, "stop": ratio <= 0.5}  # modul intraday: aceeași regulă
    a, b = execute_paths(ratio, plan(300.0), STEPS, touch), execute_paths(ratio, plan(300.0, 1.3), STEPS, touch)
    assert all(np.array_equal(a[h][k], b[h][k]) for h in STEPS for k in a[h])


def test_every_closeout_was_warned_first_and_big_accounts_are_not_warned() -> None:
    out = execute_paths(paths(2), plan(300.0, 1.3), STEPS)["1y"]  # marja 200 EUR pe 300 EUR capital
    warned, closed = out["margin_warned"], out["exit_code"] == EXIT_CLOSEOUT
    assert closed.any() and warned.mean() > closed.mean() and not (closed & ~warned).any()
    assert not execute_paths(paths(2), plan(100_000.0, 1.3), STEPS)["1y"]["margin_warned"].any()
    shares = InstrumentConfig("shares", spread_pct=0.001)
    assert "margin_warned" not in execute_paths(paths(2), plan(300.0, None, shares), STEPS)["1y"]


def test_statistics_and_table() -> None:
    ratio = paths(3)
    with_warning = SimpleNamespace(path_outputs=execute_paths(ratio, plan(300.0, 1.3), STEPS))
    rep = summarize_execution({"gbm": with_warning}, plan(300.0, 1.3), STEPS)
    s = rep.stats["gbm"]["1y"]
    assert s.prob_margin_warning == pytest.approx(with_warning.path_outputs["1y"]["margin_warned"].mean())
    head, rows = execution_table(rep, ["1y"], {"gbm": "GBM"})
    i = head.index("P(avertizare de marjă)")
    assert head[i - 1] == "P(închidere forțată)" and len(rows[0]) == len(head)
    plain = summarize_execution({"gbm": SimpleNamespace(path_outputs=execute_paths(ratio, plan(300.0), STEPS))},
                                plan(300.0), STEPS)
    assert plain.stats["gbm"]["1y"].prob_margin_warning is None
    assert plain.stats["gbm"]["1y"].prob_closeout == s.prob_closeout  # regresie
    assert "P(avertizare de marjă)" not in execution_table(plain, ["1y"], {"gbm": "GBM"})[0]
    text = " ".join(position_lines(rep))
    assert "avertizarea de marjă a platformei la equity ≤ 130% din marjă" in text and MARGIN_CAPITAL_NOTE in text


def test_margin_use_above_thirty_percent_of_capital_warns() -> None:
    assert margin_use_notice(plan(10_000.0)) is None  # marja 200 EUR = 2%
    assert margin_use_notice(plan(667.0)) is None  # 29,99%
    note = margin_use_notice(plan(500.0))
    assert note.startswith("Marja inițială (200,00 EUR) e 40% din capitalul analizei (500,00 EUR), peste 30%")
    assert margin_use_notice(plan(500.0, None, InstrumentConfig("shares"))) is None
    assert margin_use_notice(None) is None


@pytest.mark.slow
def test_pipeline_uses_the_platform_warning_level_without_changing_closeouts(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import pandas as pd

    from broker import load_broker, resolve_instrument_config
    from data_manager import DataManager, DataManagerConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels
    from test_platform_confirmations import PLATFORM, make

    class Provider:
        name = "p"

        def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
            idx = pd.bdate_range("2019-01-01", periods=1500)
            close = 120 * np.exp(np.cumsum(np.random.default_rng(5).normal(0.0, 0.02, len(idx))))
            return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                                 "Volume": 1e6}, index=idx)

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(dm.load("SAP.DE").frame["Adj Close"].iloc[-1])
    out = {}
    for name, platform in (("with", PLATFORM), ("without", None)):
        res = resolve_instrument_config("SAP.DE", load_broker("mini", make(tmp_path / name, platform=platform)),
                                        {"spread_pct": 0.003}, kind="cfd")
        sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=4)
        out[name] = run_full_analysis("SAP.DE", dm, levels=TradeLevels(p, p * 1.5, p * 0.6), capital=300.0,
                                      sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / name / "o",
                                      copy_prompt=False, sensitivity=False, replay=False, instrument=res.config,
                                      cost_sources=res, lot_size=res.config.lot_size)
    with_p, without = out["with"].execution, out["without"].execution
    # avertizarea confirmată din fixture (test_platform_confirmations.PLATFORM, 0.7 din misiunea 32)
    assert with_p.plan.margin_warning_level == 0.7 and without.plan.margin_warning_level is None
    for model, by_h in with_p.stats.items():
        assert by_h["1y"].prob_closeout == without.stats[model]["1y"].prob_closeout  # regresie
        assert by_h["1y"].prob_margin_warning >= by_h["1y"].prob_closeout
    assert "P(avertizare de marjă)" in out["with"].html_path.read_text(encoding="utf-8")
    assert "P(avertizare de marjă)" in out["with"].prompt
