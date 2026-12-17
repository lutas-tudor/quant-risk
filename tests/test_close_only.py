"""Instrumente „close only” (XTB: asterisc în tabelul de specificații, nota 4): coloana ``close_only`` din
``instruments.csv`` și avertismentul mare, primul, în raport, prompt și consolă (aplicația: ``test_streamlit_app``)."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
from broker import CLOSE_ONLY_PREFIX, BrokerError, load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)


class OhlcProvider:
    name = "ohlc"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(8)
        idx = pd.bdate_range("2018-01-01", periods=1500)
        close = 60 * np.exp(np.cumsum(rng.normal(0.0001, 0.012, len(idx))))
        return pd.DataFrame({"Open": close, "High": close * 1.006, "Low": close * 0.994, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


def test_resolved_close_only_warning_comes_first() -> None:
    example = load_broker("example", BROKERS)
    res = resolve_instrument_config("QRCO.DE", example, kind="cfd", today=TODAY)
    assert res.close_only and res.warnings[0].startswith(CLOSE_ONLY_PREFIX)
    assert ("DOAR ÎNCHIDERE: nu se pot deschide poziții noi la Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data) pentru QRCO.DE"
            in res.warnings[0])
    assert res.short_notes[0] == "DOAR ÎNCHIDERE (close only)"
    sap = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    assert not sap.close_only and not any(w.startswith(CLOSE_ONLY_PREFIX) for w in sap.warnings)


def test_old_csv_without_column_loads_and_bad_value_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "example")
    path = root / "example" / "instruments.csv"
    header = ("symbol,kind,currency,description,category,lot_size,min_trade_value,spread_floor_pct,spread_entry_pct,"
              "spread_exit_pct,spread_stress_pct,swap_long_daily_pct,swap_short_daily_pct,fx_fee_pct,hours,shortable,"
              "price_scale,source,valid_from,retrieved_at,notes\n")
    path.write_text(header + "SAP.DE,cfd,EUR,vechi,acțiuni,,25,0.002,,,,-0.00043,-0.00014,,,true,,swap,,,\n",
                    encoding="utf-8")
    old = load_broker("example", root)
    assert old.lookup("SAP.DE", "cfd").close_only is None  # formatul vechi: fără coloană, fără marcaj
    text = path.read_text(encoding="utf-8").replace("price_scale,", "close_only,price_scale,", 1)
    path.write_text(text.replace(",true,,swap", ",true,poate,,swap"), encoding="utf-8")
    with pytest.raises(BrokerError, match="coloana close_only"):
        load_broker("example", root)


@pytest.mark.slow
def test_report_prompt_and_console_show_close_only_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [OhlcProvider()])
    p = float(manager.load("QRCO.DE").frame["Adj Close"].iloc[-1])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    base = ["--entry", f"{p:.4f}", "--target", f"{p * 1.15:.4f}", "--stop", f"{p * 0.93:.4f}", "--capital", "10000",
            "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(BROKERS), "--broker-max-age-days",
            "100000", "--paths", "200", "--horizons", "3m", "--no-replay", "--no-sensitivity", "--no-journal",
            "--no-clipboard"]
    out = tmp_path / "qrco"
    assert analyze.main(["QRCO.DE", *base, "--out-dir", str(out)]) == 0
    console = capsys.readouterr().out
    first = next(line for line in console.splitlines() if line.startswith("Atenție"))
    assert first.startswith(f"Atenție [blochează decizia] A1. {CLOSE_ONLY_PREFIX}: nu se pot deschide poziții noi")
    prompt = next(out.glob("*_prompt.txt")).read_text(encoding="utf-8")
    section = prompt.split("## AVERTISMENTE", 1)[1].split("\n", 1)[1]
    assert section.startswith(f"- [blochează decizia] A1. {CLOSE_ONLY_PREFIX}: nu se pot deschide poziții noi la "
                              "Broker EXEMPLU")
    html = next(out.glob("*.html")).read_text(encoding="utf-8")
    assert f'<div class="warn big stop"><b>A1 · blochează decizia:</b> {CLOSE_ONLY_PREFIX}: nu se pot deschide' in html
    assert html.index('class="warn big stop"') == html.index('class="warn big')  # primul dintre avertismentele mari
    # un instrument normal: niciun avertisment „close only”
    normal = tmp_path / "sap"
    assert analyze.main(["SAP.DE", *base, "--out-dir", str(normal)]) == 0
    assert CLOSE_ONLY_PREFIX not in capsys.readouterr().out
    assert CLOSE_ONLY_PREFIX not in next(normal.glob("*_prompt.txt")).read_text(encoding="utf-8")
    assert "warn big stop" not in next(normal.glob("*.html")).read_text(encoding="utf-8")
