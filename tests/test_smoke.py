"""Teste smoke pentru risk_engine și prompt_generator (date sintetice, fără rețea)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pyperclip
import pytest

from i18n import format_value as fv  # formatul afișat (limba română în teste)
from prompt_generator import PromptConfig, PromptGenerator
from risk_engine import (
    InsufficientDataError,
    InvalidPriceDataError,
    RiskEngine,
    RiskEngineConfig,
    simulate_gbm_paths,
)


def make_prices(n: int = 800, seed: int = 1) -> pd.Series:
    rng = np.random.default_rng(seed)
    r = rng.standard_t(df=4, size=n) * 0.01 + 0.0004
    idx = pd.bdate_range("2023-01-02", periods=n)
    return pd.Series(100 * np.exp(np.cumsum(r)), index=idx, name="close")


@pytest.fixture(scope="module")
def report():
    engine = RiskEngine(RiskEngineConfig(mc_paths=2000, seed=7))
    return engine.analyze(make_prices(), start="2023-06-01", end="2025-06-30")


def test_report_is_sane(report):
    assert report.n_returns > 100
    assert report.drawdown.max_drawdown <= 0
    assert report.drawdown.peak_date <= report.drawdown.trough_date
    # misiunea 37 (E10): CVaR-ul principal e media cozii empirice, pe aceeași probă ca VaR-ul
    assert report.tail.cvar == report.tail.cvar_hist <= report.tail.var_hist + 1e-12
    assert math.isfinite(report.tail.excess_kurtosis)
    assert report.drawdown.longest_underwater_bars >= report.drawdown.current_underwater_bars
    assert [m.label for m in report.monte_carlo] == ["3m", "1y", "3y"]
    for mc in report.monte_carlo:
        p = mc.terminal_return
        assert p[5] < p[50] < p[95]
        assert 0.0 <= mc.prob_loss <= 1.0
        assert mc.tail_max_drawdown <= mc.median_max_drawdown <= 0
        assert mc.cvar_return <= p[5]


def test_longer_horizon_is_wider(report):
    spread = [m.terminal_return[95] - m.terminal_return[5] for m in report.monte_carlo]
    assert spread == sorted(spread)


def test_reproducible_with_seed():
    prices = make_prices()
    a = RiskEngine(RiskEngineConfig(mc_paths=500, seed=3)).analyze(prices)
    b = RiskEngine(RiskEngineConfig(mc_paths=500, seed=3)).analyze(prices)
    assert a.monte_carlo[1].terminal_return == b.monte_carlo[1].terminal_return


def test_gbm_zero_drift_is_martingale():
    rng = np.random.default_rng(0)
    sigma = 0.02
    terminal, mdd = simulate_gbm_paths(100.0, -0.5 * sigma**2, sigma, 252, 20_000, rng)
    assert abs(terminal.mean() / 100.0 - 1.0) < 0.02
    assert (mdd <= 0).all()


def test_analyze_at_uses_trailing_window():
    prices = make_prices()
    rep = RiskEngine(RiskEngineConfig(mc_paths=300)).analyze_at(prices, at=prices.index[400], lookback_bars=120)
    assert rep.end == prices.index[400]
    assert rep.n_returns == 120


def test_errors():
    engine = RiskEngine(RiskEngineConfig(mc_paths=300))
    prices = make_prices()
    with pytest.raises(InsufficientDataError):
        engine.analyze(prices, start=prices.index[10], end=prices.index[15])
    with pytest.raises(InvalidPriceDataError):
        engine.analyze(prices.reset_index(drop=True))
    with pytest.raises(ValueError):
        engine.analyze(prices, start="2025-01-01", end="2024-01-01")


def test_prompt_contains_key_numbers(report, monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(pyperclip, "copy", copied.append)
    result = PromptGenerator(PromptConfig(focus_horizon="1y")).generate_and_copy(report, "TEST.US", "Intrare la 105")
    assert result.copied and copied and copied[0] == result.text
    # misiunea 14 (A13-29): sarcina cere înțelegerea ipotezelor și a riscurilor, nu catalizatori / invalidare
    for needle in ("TEST.US", "CVaR", "Max drawdown", "Skewness", "Monte Carlo", "Ipotezele", "Ce nu conțin cifrele",
                   "Intrare la 105"):
        assert needle in result.text
    assert f"{fv(report.drawdown.max_drawdown * 100, '+.2f')}%" in result.text


def test_clipboard_failure_falls_back_to_file(report, monkeypatch, tmp_path):
    def boom(_: str) -> None:
        raise pyperclip.PyperclipException("no clipboard")

    monkeypatch.setattr(pyperclip, "copy", boom)
    target = tmp_path / "out" / "prompt.txt"
    result = PromptGenerator(fallback_path=target).generate_and_copy(report, "X")
    assert not result.copied and result.error
    assert result.fallback_path == target and target.read_text(encoding="utf-8") == result.text
