"""Teste pentru pipeline.py, report_builder.py, analyze.py și secțiunea de simulare din prompt."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
from data_manager import DataManager, DataManagerConfig
from pipeline import run_full_analysis
from report_builder import ReportInputs, build_report_html
from risk_engine import RiskEngine
from simulation import SimulationConfig, Simulator
from sizing import TradeLevels


class FakeProvider:
    name = "fake"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(3)
        idx = pd.bdate_range("2019-01-01", periods=1400)
        close = 100 * np.exp(np.cumsum(rng.standard_t(5, len(idx)) * 0.012 + 0.0003))
        df = pd.DataFrame(
            {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Adj Close": close,
             "Volume": 1_000_000.0},
            index=idx,
        )
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


SIM = SimulationConfig(n_paths=500, chunk_size=250)


@pytest.mark.slow
def test_full_pipeline_writes_report_and_prompt(manager: DataManager, tmp_path: Path) -> None:
    last = manager.load("X").frame["Adj Close"].iloc[-1]
    res = run_full_analysis(
        "X", manager, levels=TradeLevels(last, last * 1.25, last * 0.9), capital=10_000, risk_fraction=0.01,
        sim_config=SIM, out_dir=tmp_path / "out", notes="teza <b>test</b>", copy_prompt=False,
    )
    html = res.html_path.read_text(encoding="utf-8")
    assert res.html_path.exists() and res.prompt_path.exists()
    # 4 de simulare + 2 ale sensibilității la derivă (cu niveluri) + rejucarea + graficul din „Simplu” (misiunea 27)
    assert html.count("data:image/png;base64,") == 8
    assert "teza &lt;b&gt;test&lt;/b&gt;" in html and "<b>test</b>" not in html
    assert "Dimensionarea poziției" in html and "Țintă înainte de stop" in html
    assert res.sizing is not None and res.sizing.shares > 0
    assert "Simulări multi-model" in res.prompt and "GBM (normal)" in res.prompt and "GJR-GARCH" in res.prompt
    assert "Simulare Monte Carlo (GBM" not in res.prompt
    assert "Poziție calculată" in res.prompt


def test_pipeline_without_levels_has_no_target_columns(manager: DataManager, tmp_path: Path) -> None:
    res = run_full_analysis("X", manager, sim_config=SIM, out_dir=tmp_path, copy_prompt=False)
    html = res.html_path.read_text(encoding="utf-8")
    assert "P(țintă)" not in html and "Dimensionarea poziției" not in html and res.sizing is None
    assert res.html_path.name.startswith("X_")


def test_report_html_is_self_contained(manager: DataManager) -> None:
    frame = manager.load("X").frame
    sim = Simulator(SIM).run(frame)
    risk = RiskEngine().analyze_at(frame, at=frame.index[-1], lookback_bars=252)
    html = build_report_html(ReportInputs("X", frame["Adj Close"], sim, risk))
    assert "http://" not in html and "https://" not in html
    assert html.startswith("<!doctype html>") and "</html>" in html
    for label in sim.horizon_labels:
        assert f"<th rowspan=\"3\" class=\"hz\">{label}</th>" in html


def test_parse_horizons() -> None:
    assert analyze.parse_horizons("3m, 1y,18m") == {"3m": 0.25, "1y": 1.0, "18m": 1.5}
    assert analyze.parse_horizons("120d") == {"120d": 120 / 252}  # zile de tranzacționare (misiunea 12.4)
    for bad in ("", "x", "0y", "3w", "2.5d"):
        with pytest.raises(ValueError):
            analyze.parse_horizons(bad)


def test_cli_main_returns_error_code_on_bad_input(capsys: pytest.CaptureFixture[str]) -> None:
    assert analyze.main(["X", "--horizons", "bad"]) == 1
    assert "Eroare" in capsys.readouterr().err
    assert analyze.main(["X", "--models", "nope"]) == 1


# ------------------- regresii găsite pe date reale (oct. 2026) ------------------- #
def _write_csv(directory: Path, symbol: str, n: int = 2000, daily: bool = False) -> pd.Series:
    rng = np.random.default_rng(8)
    idx = pd.date_range("2020-01-01", periods=n, freq="D") if daily else pd.bdate_range("2019-01-01", periods=n)
    close = 50_000 * np.exp(np.cumsum(rng.standard_t(4, n) * 0.025))
    df = pd.DataFrame({"Date": idx, "Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                       "Volume": 1.0})
    directory.mkdir(parents=True, exist_ok=True)
    df.to_csv(directory / f"{symbol}.csv", index=False)
    return pd.Series(close, index=idx)


def _cli(tmp_path: Path, *extra: str) -> list[str]:
    return ["--csv-dir", str(tmp_path / "csv"), "--cache-dir", str(tmp_path / "cache"), "--out-dir",
            str(tmp_path / "out"), "--paths", "500", "--no-clipboard", "--journal-db", str(tmp_path / "j.sqlite"),
            "--fx-rate", "0.92", *extra]  # cursul dat: înainte se descărca USDEUR=X din Yahoo (misiunea 17, A13-38)


@pytest.mark.slow
def test_risk_window_defaults_to_one_year_of_bars(tmp_path: Path) -> None:
    """Crypto (365 bare/an): fereastra de risc era fixă 252 bare = ~8 luni („2026-02 → 2026-10”)."""
    close = _write_csv(tmp_path / "csv", "COIN-USD", daily=True)
    args = analyze.build_parser().parse_args(["COIN-USD", "--periods", "365", *_cli(tmp_path)])
    res = analyze.run(args)
    assert res.risk.n_returns == 365 and res.risk.end == close.index[-1]


@pytest.mark.slow
def test_cli_uses_one_confidence_for_historical_and_simulated_cvar(tmp_path: Path) -> None:
    """CVaR 99% pe 252 bare are 2–3 observații în coadă → avertisment la fiecare rulare + nepotrivire cu tabelul (95%)."""
    _write_csv(tmp_path / "csv", "AAA")
    res = analyze.run(analyze.build_parser().parse_args(["AAA", *_cli(tmp_path)]))
    assert res.risk.tail.confidence == res.simulation.config.confidence == 0.95
    assert res.risk.tail.cvar_reliable  # 13 observații în coadă: nici marcaj, nici avertisment (misiunea 37, E10)
    assert not [w for w in res.risk.warnings if str(w).startswith("CVaR")]


@pytest.mark.slow
def test_cli_btc_like_sizing_warns_then_fractional_lot_works(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    close = _write_csv(tmp_path / "csv", "COIN-USD", daily=True)
    spot = round(float(close.iloc[-1]), -1)
    lv = ["--entry", f"{spot}", "--target", f"{spot * 1.2:.0f}", "--stop", f"{spot * 0.9:.0f}", "--capital", "10000"]
    assert analyze.main(["COIN-USD", "--periods", "365", *lv, *_cli(tmp_path)]) == 0
    out = capsys.readouterr().out
    # misiunea 31: un cripto se numără în unități, nu în „acțiuni” (și la pasul 1)
    assert "Poziție: 0 unități" in out and "Atenție [blochează decizia] A1. Bugetul de risc" in out and "--lot-size" in out
    html = next((tmp_path / "out").glob("*.html")).read_text(encoding="utf-8")
    assert '<b>A1 · blochează decizia:</b> Bugetul de risc' in html and html.count("Bugetul de risc (") == 1

    assert analyze.main(["COIN-USD", "--periods", "365", "--lot-size", "0.0001", *lv, *_cli(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "unități" in out and "Bugetul de risc" not in out
    prompt = next((tmp_path / "out").glob("*_prompt.txt")).read_text(encoding="utf-8")
    assert re.search(r"Poziție calculată: [0-9.]+,[0-9]{4} unități", prompt)


@pytest.mark.slow
def test_report_labels_risk_window_not_full_history(manager: DataManager, tmp_path: Path) -> None:
    """Cardul spunea „Max drawdown istoric” pentru ultimul an, deși graficul „Istoric” arăta un drawdown mai adânc."""
    res = run_full_analysis("X", manager, sim_config=SIM, out_dir=tmp_path, copy_prompt=False)
    html = res.html_path.read_text(encoding="utf-8")
    assert "Max drawdown istoric" not in html and "Max drawdown (fereastră)" in html
    assert "+0,0%" not in html.split("Max drawdown (fereastră)")[1].split("</div></div>")[0]
    assert "Istoric (ultimii 3 ani)" in html and "calibrare 5 ani" in html
    for w in res.risk.warnings:
        assert f"Fereastra de risc {res.risk.start:%d.%m.%Y}" in html and html.count(w) >= 1


def test_cli_help_survives_non_utf8_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pe Windows, cu ieșirea redirecționată (cp1252), `--help` crăpa cu UnicodeEncodeError la „ă/ș/ț”."""
    import io
    import sys

    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    with pytest.raises(SystemExit) as exc:
        analyze.main(["--help"])
    assert exc.value.code == 0
    sys.stdout.flush()
    assert "fracția din capital" in raw.getvalue().decode("utf-8")
