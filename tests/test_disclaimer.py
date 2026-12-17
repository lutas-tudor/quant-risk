"""Misiunea 6, etapa 2.4: „nu este sfat financiar” vizibil în aplicație, în fiecare raport HTML și în prompt."""

from __future__ import annotations

import numpy as np
import pandas as pd

import services
from disclaimer import NOT_ADVICE, NOT_ADVICE_HTML
from prompt_generator import PromptGenerator
from report_builder import ReportInputs, build_report_html
from risk_engine import RiskEngine
from scan import ScanSettings, build_scan_html
from simulation import SimulationConfig, Simulator


def _frame() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2019-01-01", periods=900)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, len(idx))))
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                         "Adj Close": close, "Volume": 1e6}, index=idx)


def test_text_says_not_financial_advice() -> None:
    assert "nu este sfat financiar" in NOT_ADVICE.lower()
    assert NOT_ADVICE in services.DISCLAIMER  # aplicația: sus și jos pe fiecare pagină
    assert NOT_ADVICE in NOT_ADVICE_HTML


def test_analysis_report_and_prompt_show_it_at_the_top() -> None:
    frame = _frame()
    sim = Simulator(SimulationConfig(n_paths=300, chunk_size=300)).run(frame)
    risk = RiskEngine().analyze_at(frame, at=frame.index[-1], lookback_bars=252)
    html = build_report_html(ReportInputs("X", frame["Adj Close"], sim, risk))
    assert html.index(NOT_ADVICE_HTML) < html.index("<h2>")  # înaintea oricărei secțiuni
    prompt = PromptGenerator().build(risk, "X", simulation=sim)
    assert NOT_ADVICE in prompt


def test_scan_report_shows_it() -> None:
    assert NOT_ADVICE_HTML in build_scan_html([], [], ScanSettings(n_paths=300))
