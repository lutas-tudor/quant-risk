"""Misiunea 38 (E6): graficul (``main.py`` / ``AnalysisController``) folosește 95% la VaR / CVaR, ca restul programului; 99%
rămâne opțional (``--confidence 0.99``), cu marcajul „nesigur” unde coada are prea puține observații.

Clipboard-ul e o dublură în fiecare test (``conftest`` refuză orice alt apel).
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
import pyperclip
import pytest

import i18n
import main as app_main
from controller import AnalysisController
from data_manager import DataManager, DataManagerConfig
from main import build_controller, build_parser
from risk_engine import RiskEngineConfig, _tail_metrics
from simulation import SimulationConfig

WINDOWS = (63, 126, 252, 504, 756)


def _frame(n: int = 900, seed: int = 8) -> pd.DataFrame:
    r = np.random.default_rng(seed).standard_t(4, n) * 0.011
    c = 100 * np.exp(np.cumsum(r))
    return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6},
                        index=pd.bdate_range("2020-01-01", periods=n))


class Source:
    name = "s"

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        df = _frame()
        return df if start is None else df[df.index >= pd.Timestamp(start)]


@pytest.fixture
def clip(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    box: list[str] = []
    monkeypatch.setattr(pyperclip, "copy", box.append)
    return box


@pytest.fixture
def chart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clip: list[str]) -> Callable[..., AnalysisController]:
    monkeypatch.setattr(app_main, "YFinanceProvider", Source)

    def make(*extra: str) -> AnalysisController:
        args = build_parser().parse_args(["SYN.DE", "--cache-dir", str(tmp_path / "c"), "--paths", "300",
                                          "--fallback-file", str(tmp_path / "p.txt"), *extra])
        ctl = build_controller(args)
        ctl.load_symbol("SYN.DE")
        return ctl

    return make


def test_the_chart_default_is_95_like_the_other_tools(chart: Callable[..., AnalysisController], tmp_path: Path) -> None:
    assert chart().engine_config.confidence == 0.95 == SimulationConfig().confidence
    bare = AnalysisController(DataManager(DataManagerConfig(cache_dir=tmp_path / "x"), [Source()]))
    assert bare.engine_config.confidence == 0.95
    assert RiskEngineConfig().confidence == 0.99  # implicitul bibliotecii, neschimbat


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_click_shows_95_without_the_small_tail_mark(chart: Callable[..., AnalysisController], clip: list[str],
                                                      lang: str) -> None:
    ctl = chart()
    with i18n.using(lang):
        out = ctl.analyze_at(_frame().index[-1])
    assert "CVaR 95%" in out.message and "CVaR 99%" not in out.message
    assert ("nesigur" if lang == "ro" else "unreliable") not in out.message  # i18n: date
    assert out.report.tail.n_tail_obs == 13 and out.report.tail.cvar_reliable
    prompt = clip[-1]
    assert "- VaR 95%" in prompt and ("CVaR 95% final" in prompt or "Final CVaR 95%" in prompt)
    assert "VaR 99%" not in prompt and "Expected Shortfall 99%" not in prompt


def test_99_stays_available_and_is_the_old_behaviour(chart: Callable[..., AnalysisController], clip: list[str]) -> None:
    out = chart("--confidence", "0.99").analyze_at(_frame().index[-1])
    old = _tail_metrics(_frame()["Adj Close"].iloc[-253:].pct_change().dropna(), 0.99)
    assert out.report.tail == old and "CVaR 99%" in out.message and "nesigur" in out.message


def test_the_mark_stays_where_the_tail_is_small(chart: Callable[..., AnalysisController], clip: list[str]) -> None:
    """La 95% marcajul dispare la ferestrele lungi, nu la cele scurte; la 99% e la toate ferestrele oferite."""
    few = {}
    for level in ("0.95", "0.99"):
        ctl = chart("--confidence", level)
        for n in WINDOWS:
            ctl.set_lookback(n)
            few[level, n] = not ctl.analyze_at(_frame().index[-1]).report.tail.cvar_reliable
    assert [n for n in WINDOWS if few["0.95", n]] == [63, 126]
    assert all(few["0.99", n] for n in WINDOWS)


def test_only_the_declared_fields_move(chart: Callable[..., AnalysisController], clip: list[str]) -> None:
    a = chart("--confidence", "0.95").analyze_at(_frame().index[-1]).report
    b = chart("--confidence", "0.99").analyze_at(_frame().index[-1]).report
    same = [f.name for f in dataclasses.fields(a) if f.name not in ("tail", "monte_carlo", "warnings")]
    assert all(getattr(a, n) == getattr(b, n) for n in same)
    for x, y in zip(a.monte_carlo, b.monte_carlo):
        assert dataclasses.replace(x, cvar_return=0.0) == dataclasses.replace(y, cvar_return=0.0)
        assert x.cvar_return > y.cvar_return  # cifra e mai blândă: altă întrebare (cele mai rele 5%, nu 1%)
    assert (a.tail.skewness, a.tail.excess_kurtosis) == (b.tail.skewness, b.tail.excess_kurtosis)


def test_an_invalid_level_is_a_message(capsys: pytest.CaptureFixture[str]) -> None:
    assert app_main.main(["X", "--confidence", "95", "--headless"]) == 2  # oprit la configurare, nimic nu se copiază
    assert "confidence" in capsys.readouterr().err
