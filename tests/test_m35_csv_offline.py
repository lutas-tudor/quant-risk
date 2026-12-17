"""Misiunea 35, E3 (K22 din auditul M34): demo-ul „offline” din README (``--csv-dir samples``) cerea oricum dividendele
de la Yahoo: ``CsvProvider.fetch_dividends`` întoarce ``None`` fără ``<SIMBOL>_dividends.csv``, iar bucla trecea la
``YFinanceProvider`` (yfinance își deschide atunci un cache în ``%LOCALAPPDATA%``, în afara folderelor proiectului).
Acum dividendele vin DOAR de la sursa prețurilor din cache: cu prețurile din CSV, Yahoo nu e întrebat, iar raportul
spune „Dividende în modul CSV …”. Prețurile lipsă din CSV vin în continuare de la Yahoo (comportamentul documentat).

Date inventate (prețuri sintetice), fără rețea; o santinelă notează orice apel către Yahoo."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import alerts
import analyze
import data_manager
import dividends
import i18n
import pipeline
from data_manager import CsvProvider

ROOT = Path(__file__).resolve().parents[1]


def _prices(n: int = 400, seed: int = 5) -> pd.DataFrame:
    idx = pd.bdate_range("2025-01-01", periods=n)
    c = np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.01, n))) * 40.0
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Adj Close": c,
                         "Volume": 1e5}, index=idx)


def _write_csv(folder: Path, symbol: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    df = _prices().reset_index(names="Date")
    df.to_csv(folder / f"{symbol}.csv", index=False)


@pytest.fixture()
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Santinela: fiecare cerere către Yahoo (prețuri sau dividende) e notată; prețurile vin dintr-o serie inventată."""
    seen: list[tuple[str, str]] = []

    def fetch(self, symbol, start=None, end=None, interval="1d"):  # type: ignore[no-untyped-def]
        seen.append(("prices", symbol))
        return _prices(seed=7)

    def fetch_dividends(self, symbol):  # type: ignore[no-untyped-def]
        seen.append(("dividends", symbol))
        return pd.Series([0.5], index=pd.DatetimeIndex(["2025-06-02"]))

    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch", fetch)
    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch_dividends", fetch_dividends)
    return seen


def test_csv_prices_without_a_dividend_file_never_ask_yahoo(tmp_path: Path, calls: list) -> None:
    csv = tmp_path / "csv"
    _write_csv(csv, "ABC.DE")
    m = pipeline.build_data_manager(tmp_path / "cache", "1d", csv)
    assert m.load("ABC.DE").source == "csv"
    assert m.load_dividends("ABC.DE") is None
    assert calls == []


def test_a_broken_dividend_file_does_not_fall_back_to_yahoo(tmp_path: Path, calls: list) -> None:
    csv = tmp_path / "csv"
    _write_csv(csv, "ABC.DE")
    (csv / "ABC.DE_dividends.csv").write_text("Date,Altceva\n2025-06-02,1\n", encoding="utf-8")
    m = pipeline.build_data_manager(tmp_path / "cache", "1d", csv)
    m.load("ABC.DE")
    assert m.load_dividends("ABC.DE") is None
    assert calls == []


def test_a_dividend_file_next_to_the_prices_is_used(tmp_path: Path, calls: list) -> None:
    csv = tmp_path / "csv"
    _write_csv(csv, "ABC.DE")
    (csv / "ABC.DE_dividends.csv").write_text("Date,Dividends\n2025-06-02,0.4\n", encoding="utf-8")
    m = pipeline.build_data_manager(tmp_path / "cache", "1d", csv)
    m.load("ABC.DE")
    got = m.load_dividends("ABC.DE")
    assert got is not None and got.source == "csv" and calls == []


def test_a_symbol_missing_from_the_csv_folder_still_uses_yahoo(tmp_path: Path, calls: list) -> None:
    csv = tmp_path / "csv"
    _write_csv(csv, "ABC.DE")
    m = pipeline.build_data_manager(tmp_path / "cache", "1d", csv)
    assert m.load("XYZ.DE").source == "yfinance"  # prețurile: CSV întâi, apoi Yahoo (documentat)
    got = m.load_dividends("XYZ.DE")
    assert got is not None and got.source == "yfinance"
    assert ("prices", "XYZ.DE") in calls and ("dividends", "XYZ.DE") in calls


def test_no_dividend_series_gives_the_same_estimate_as_an_empty_one() -> None:
    frame = CsvProvider(ROOT / "samples").fetch("DEMO.DE", None, None, "1d")
    a = dividends.dividend_yield(frame, cash=pd.Series(dtype=float))
    b = dividends.dividend_yield(frame, cash=None)
    assert (a.value, a.source, a.known) == (b.value, b.source, b.known)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_csv_dividend_note_is_informative(lang: str) -> None:
    with i18n.using(lang):
        text = pipeline.csv_dividends_notice("DEMO.DE")
        assert alerts.classify(text) == ("dividends_csv", alerts.INFO)
        assert "DEMO.DE_dividends.csv" in text
        with i18n.using_surface("app"):
            app = pipeline.csv_dividends_notice("DEMO.DE")
        assert ".csv" not in app and "--" not in app
        assert alerts.classify(app) == ("dividends_csv", alerts.INFO)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_readme_demo_runs_offline_without_yahoo(tmp_path: Path, lang: str, calls: list,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Comanda din README (``analyze.py DEMO.DE --csv-dir samples … --fast``), cu rețeaua blocată: cod 0, niciun apel
    către Yahoo, nota „Dividende în modul CSV” o singură dată în raport și în prompt."""
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(analyze, "ROUGH_PATHS", 300)
    out = tmp_path / "out"
    code = analyze.main(["DEMO.DE", "--csv-dir", "samples", "--target", "95", "--stop", "80", "--instrument", "shares",
                         "--spread-pct", "0.001", "--fast", "--horizons", "3m,1y", "--no-replay", "--no-sensitivity",
                         "--cache-dir", str(tmp_path / "cache"), "--out-dir", str(out), "--no-clipboard",
                         "--no-journal", "--lang", lang])
    assert code == 0 and calls == []
    prefix = i18n.tr(lang, "alerts.match.dividends_csv")
    html = next(out.glob("*.html")).read_text(encoding="utf-8")
    prompt = next(out.glob("*_prompt.txt")).read_text(encoding="utf-8")
    assert html.count(prefix) == 1 and prompt.count(prefix) == 1
    assert not list((tmp_path / "cache").glob("DEMO.DE__dividends*"))


def test_a_csv_cache_read_without_the_csv_folder_keeps_the_old_rule(tmp_path: Path, calls: list) -> None:
    """Revizuirea M35: „doar sursa prețurilor” se aplică numai dacă acea sursă e în rularea de acum; altfel (cache din
    --csv-dir citit fără el) dividendele se cer ca înainte, iar nota „modul CSV” nu apare."""
    csv = tmp_path / "csv"
    _write_csv(csv, "ABC.DE")
    with_csv = pipeline.build_data_manager(tmp_path / "cache", "1d", csv)
    with_csv.load("ABC.DE")
    plain = data_manager.DataManager(data_manager.DataManagerConfig(cache_dir=tmp_path / "cache"),
                                     [data_manager.YFinanceProvider()])
    assert plain.price_source("ABC.DE") == "csv" and plain.dividend_source("ABC.DE") is None
    assert with_csv.dividend_source("ABC.DE") == "csv"
    got = plain.load_dividends("ABC.DE")
    assert got is not None and got.source == "yfinance" and ("dividends", "ABC.DE") in calls
