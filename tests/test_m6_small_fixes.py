"""Misiunea 6, etapa 1: EV-ul net pe fiecare model lângă mediană + avertismentul de înclinare a bootstrap-ului,
markup-ul CFD-urilor americane și spread-ul necunoscut la acțiunile reale (cifre nete optimiste), stopul mai aproape
decât dividendul următoarei date ex-dividend."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import pipeline
from broker import load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels
from i18n import format_value as fv  # formatul afișat (limba română în teste)

BROKERS = Path(__file__).resolve().parents[1] / "brokers"


class Provider:
    name = "p"

    def __init__(self, divs: pd.Series | None = None) -> None:
        self.divs = divs

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2019-01-01", "2025-12-31")
        c = np.exp(np.cumsum(np.random.default_rng(11).normal(0, 0.012, len(idx))))
        c = c / c[-1] * 100.0
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]

    def fetch_dividends(self, symbol):  # type: ignore[no-untyped-def]
        return self.divs


def _run(tmp_path: Path, levels: TradeLevels, instrument: InstrumentConfig, divs: pd.Series | None = None, **kw):  # type: ignore[no-untyped-def]
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider(divs)])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=1500, seed=6)
    return run_full_analysis("SAP.DE", dm, levels=levels, capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                             out_dir=tmp_path / "o", copy_prompt=False, sensitivity=False, replay=False,
                             instrument=instrument, **kw)


# --------------------------------------------------------------------------- #
# 1.2 — EV net pe model, lângă mediană; înclinarea bootstrap-ului
# --------------------------------------------------------------------------- #
def test_ev_per_model_next_to_the_median_in_report_and_prompt(tmp_path: Path) -> None:
    res = _run(tmp_path, TradeLevels(100.0, 112.0, 94.0), InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002))
    from expectancy import expectancy, expectancy_table

    head, rows = expectancy_table(expectancy(res.simulation, res.execution))
    assert "EV net pe model (EUR)" in head
    i = head.index("EV net pe model (EUR)")
    row_1y = next(r for r in rows if r[0] == "1y")
    se = next(h for h in expectancy(res.simulation, res.execution).horizons if h.horizon == "1y").ev_se
    d = 0 if se >= 1 else 2  # misiunea 14 (A13-01): fără cenți când eroarea Monte Carlo e de cel puțin 1 EUR
    for name, by_h in res.execution.stats.items():
        assert fv(by_h['1y'].ev_eur, f"+,.{d}f") in row_1y[i]
    page = res.html_path.read_text(encoding="utf-8")
    assert "EV net pe model (EUR)" in page and "EV net pe model (EUR)" in res.prompt


def test_bootstrap_bias_notice_rule_and_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stats = {"gbm": {"1y": SimpleNamespace(mean_gross=0.5, gross_se=2.0)},
             "bootstrap": {"1y": SimpleNamespace(mean_gross=-12.0, gross_se=2.0)}}
    ex = SimpleNamespace(stats=stats)
    text = pipeline.bootstrap_bias_notice(ex, "1y", "zero", None)
    assert text is not None and "bootstrap-ul are o înclinare dependentă de traiectorie" in text
    assert pipeline.bootstrap_bias_notice(ex, "1y", "historical", None) is None  # doar la derivă zero
    stats["bootstrap"]["1y"] = SimpleNamespace(mean_gross=-7.0, gross_se=2.0)  # 7,5 / 2,83 = 2,65 SE < 3
    assert pipeline.bootstrap_bias_notice(ex, "1y", "zero", None) is None
    monkeypatch.setattr(pipeline, "BOOTSTRAP_BIAS_SE", 0.0)  # declanșat mereu: apare o singură dată
    res = _run(tmp_path, TradeLevels(100.0, 112.0, 94.0), InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002))
    alert = res.alerts.get("bootstrap_bias")
    assert alert is not None
    page = res.html_path.read_text(encoding="utf-8")
    assert page.count("bootstrap-ul are o înclinare dependentă de traiectorie") == 1
    assert res.prompt.count("bootstrap-ul are o înclinare dependentă de traiectorie") == 1


# --------------------------------------------------------------------------- #
# 1.3 — markup la CFD american; spread necunoscut la acțiuni reale americane
# --------------------------------------------------------------------------- #
def test_us_cfd_gets_the_broker_minimum_and_us_shares_without_spread_are_marked_optimistic(tmp_path: Path) -> None:
    broker = load_broker("example", BROKERS)
    cfd = resolve_instrument_config("AAPL.US", broker, kind="cfd", max_age_days=36500)
    spread = next(f for f in cfd.provenance if f.label == "Spread")
    assert spread.origin == "minim" and cfd.config.spread_entry == pytest.approx(0.0015)  # markup-ul din rândul US
    shares = resolve_instrument_config("AAPL.US", broker, kind="shares", max_age_days=36500)
    assert next(f for f in shares.provenance if f.label == "Spread").origin == "implicit"
    res = _run(tmp_path, TradeLevels(100.0, 112.0, 94.0), shares.config, cost_sources=shares)
    page = res.html_path.read_text(encoding="utf-8")
    assert pipeline.OPTIMISTIC_NET in page and pipeline.OPTIMISTIC_NET in res.prompt
    assert "--spread-pct" in page and "bid" in page.lower()
    with_spread = _run(tmp_path / "b", TradeLevels(100.0, 112.0, 94.0), shares.config.__class__(
        **{**shares.config.__dict__, "spread_pct": 0.001}))
    assert pipeline.OPTIMISTIC_NET not in with_spread.html_path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# 1.4 — stopul mai aproape decât dividendul următoarei date ex-dividend
# --------------------------------------------------------------------------- #
def test_stop_closer_than_the_next_dividend_is_warned_once(tmp_path: Path) -> None:
    divs = pd.Series([1.5, 2.0], index=pd.to_datetime(["2024-05-15", "2025-05-15"]))
    shares = InstrumentConfig("shares", spread_pct=0.001)
    near = _run(tmp_path / "a", TradeLevels(100.0, 105.0, 99.0), shares, divs)
    alert = near.alerts.get("stop_vs_dividend")
    assert alert is not None and "15.05.2026" in alert.text and "2,00" in alert.text and "1,00" in alert.text
    assert near.html_path.read_text(encoding="utf-8").count(alert.text.split(":")[0] + ":") == 1
    far = _run(tmp_path / "b", TradeLevels(100.0, 112.0, 94.0), shares, divs)
    assert far.alerts.get("stop_vs_dividend") is None


def test_analyze_cli_keeps_yfinance_noise_out_of_the_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Instalare curată (2.6): demo-ul offline (`--csv-dir samples`) afișa „ERROR yfinance: HTTP Error 404 … DEMO.DE”
    (dividendele se cer și de la Yahoo); motivul real apare deja în avertismente, ca la scan.py."""
    import logging

    import analyze

    def fail(args: object) -> None:
        raise ValueError("oprit în test")

    yf = logging.getLogger("yfinance")
    old = yf.level
    monkeypatch.setattr(analyze, "run", fail)
    try:
        yf.setLevel(logging.NOTSET)
        assert analyze.main(["DEMO.DE"]) == 1
        assert yf.level == logging.CRITICAL
        yf.setLevel(logging.NOTSET)
        assert analyze.main(["DEMO.DE", "-v"]) == 1
        assert yf.level == logging.NOTSET  # cu -v rămâne vizibil
    finally:
        yf.setLevel(old)
