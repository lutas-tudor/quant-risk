"""Misiunea 38 (E5): prețurile dintr-un CSV nu cad pe altă sursă când fișierul nu se poate citi acum.

Cu cache-ul scris dintr-un CSV și expirat (sau la o re-descărcare cerută), un fișier blocat de alt program sau un folder
inaccesibil făcea programul să ia prețurile de la Yahoo, fără avertisment; seria putea rămâne amestecată.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import errors
import i18n
import simulation
from data_manager import CsvProvider, DataManager, DataManagerConfig, LocalFileError, ProviderError
from sanitize import PATH_RE

IDX = pd.bdate_range("2024-01-02", periods=300)
CLOSE = np.linspace(100, 120, 300)


def _frame(factor: float, n: int = 300) -> pd.DataFrame:
    c = CLOSE[:n] * factor
    return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=IDX[:n])


class Net:
    """O sursă de „rețea” falsă; numără cererile."""

    name = "retea"

    def __init__(self, factor: float = 3.0) -> None:
        self.factor, self.calls = factor, 0

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        self.calls += 1
        f = _frame(self.factor)
        return f if start is None else f[f.index >= start]


class Clock:
    def __init__(self) -> None:
        self.now = dt.datetime.now(dt.timezone.utc)

    def __call__(self) -> dt.datetime:
        return self.now


class Csv(CsvProvider):
    reads = 0

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        self.reads += 1
        return super().fetch(symbol, start, end, interval)


class Case:
    """Cache scris din CSV (295 de bare), expirat; rețeaua are alte prețuri (3×) și bare mai noi."""

    def __init__(self, tmp_path: Path, factor: float = 3.0) -> None:
        self.folder = tmp_path / "Zzprivat"
        self.folder.mkdir()
        self.path = self.folder / "TST.DE.csv"
        _frame(1.0, 295).rename_axis("Date").reset_index().to_csv(self.path, index=False)
        self.net, self.clock, self.csv = Net(factor), Clock(), Csv(self.folder)
        self.dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [self.csv, self.net], self.clock)
        self.before = self.dm.load("TST.DE").frame
        self.clock.now += dt.timedelta(hours=13)
        self.csv.reads = 0

    def block(self, m: pytest.MonkeyPatch, how: str) -> None:
        def denied(*args: Any, **kwargs: Any) -> Any:
            raise PermissionError(13, "Permission denied", str(self.path))

        if how == "fisier":
            m.setattr(pd, "read_csv", denied)
        elif how == "folder":
            m.setattr(CsvProvider, "_find", denied)
        else:  # folderul întreg lipsește (unitate deconectată)
            self.folder.rename(self.folder.with_name("mutat"))

    def unblock(self) -> None:
        moved = self.folder.with_name("mutat")
        if moved.is_dir():
            moved.rename(self.folder)


BLOCKED = ("fisier", "folder", "lipsa")


@pytest.mark.parametrize("how", BLOCKED)
def test_a_csv_that_cannot_be_read_keeps_the_cached_prices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    case = Case(tmp_path)
    case.block(monkeypatch, how)
    got = case.dm.load("TST.DE")
    assert case.net.calls == 0, "prețurile din CSV au căzut pe rețea"
    assert got.stale and got.source == "cache" and got.frame.equals(case.before)
    assert case.dm.price_source("TST.DE") == "csv" and not case.dm.is_fresh("TST.DE")
    text = str(got.warning)
    assert "TST.DE.csv" in text and "Zzprivat" not in text and not PATH_RE.search(text)
    assert case.dm.load("TST.DE").warning == got.warning and case.csv.reads == 1  # memoria eșecului
    assert got.local_file == "TST.DE.csv"


def test_the_series_is_not_mixed_when_the_last_prices_agree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = Case(tmp_path, factor=1.0)  # aceleași prețuri în suprapunere: azi barele noi s-ar lipi la istoric
    case.block(monkeypatch, "fisier")
    assert len(case.dm.load("TST.DE").frame) == len(case.before) and case.net.calls == 0


@pytest.mark.parametrize("how", BLOCKED)
def test_a_requested_refresh_is_an_error_and_keeps_the_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    case = Case(tmp_path)
    raw = next(case.dm.config.cache_dir.glob("*.parquet")).read_bytes()
    with monkeypatch.context() as m:
        case.block(m, how)
        with pytest.raises(ProviderError) as err:
            case.dm.load("TST.DE", force_refresh=True)
    assert case.net.calls == 0 and next(case.dm.config.cache_dir.glob("*.parquet")).read_bytes() == raw
    text = str(err.value)
    assert "TST.DE.csv" in text and "Zzprivat" not in text and not PATH_RE.search(text)
    assert errors.friendly(err.value).kind != "permisiuni"  # nu „programul nu poate scrie într-un folder”
    case.unblock()
    assert case.dm.load("TST.DE").frame.equals(case.before)


def test_once_released_the_file_is_read_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = Case(tmp_path)
    with monkeypatch.context() as m:
        case.block(m, "fisier")
        case.dm.load("TST.DE")
    case.dm.forget_failures("TST.DE")
    got = case.dm.load("TST.DE")
    assert got.source == "csv" and not got.stale and got.warning is None and got.frame.equals(case.before)
    assert got.local_file is None and case.net.calls == 0


# --- neschimbate (martori) ---
def test_a_deleted_file_still_uses_the_other_source(tmp_path: Path) -> None:
    case = Case(tmp_path)
    case.path.unlink()
    got = case.dm.load("TST.DE")
    assert case.net.calls and got.source == "retea"


def test_a_changed_and_valid_file_is_read(tmp_path: Path) -> None:
    import os

    case = Case(tmp_path)
    _frame(2.0, 295).rename_axis("Date").reset_index().to_csv(case.path, index=False)
    later = case.path.stat().st_mtime + 100
    os.utime(case.path, (later, later))
    got = case.dm.load("TST.DE")
    assert got.source == "csv" and got.frame["Close"].iloc[0] == pytest.approx(200.0) and case.net.calls == 0


@pytest.mark.parametrize("cached", [False, True])
def test_a_network_symbol_is_not_stopped_by_the_csv_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cached: bool) -> None:
    case = Case(tmp_path)
    if cached:
        case.dm.load("YHO")
        case.clock.now += dt.timedelta(hours=13)
    case.block(monkeypatch, "folder")
    got = case.dm.load("YHO")
    assert got.source == "retea" and got.warning is None and getattr(got, "local_file", None) is None


@pytest.mark.parametrize("how", BLOCKED)
def test_a_first_load_without_a_cache_is_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    """Misiunea 40 (E4, F4): un fișier al tău care există, dar nu se poate citi, nu cade pe rețea nici la prima încărcare;
    folderul care nu se poate citi sau lipsește (nu se știe dacă fișierul există) — ca înainte, rețeaua."""
    case = Case(tmp_path)
    fresh = DataManager(DataManagerConfig(cache_dir=tmp_path / "c2"), [case.csv, case.net])
    case.block(monkeypatch, how)
    if how == "fisier":
        with pytest.raises(LocalFileError):
            fresh.load("TST.DE")
        return
    assert fresh.load("TST.DE").source == "retea"


def test_metadata_without_the_prices_are_not_a_local_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Misiunea 40 (E4, F4): metadatele singure nu fac din CSV „sursa prețurilor salvate”, dar fișierul tău existent e
    sursa locală a rulării: blocat, nu cade pe rețea."""
    case = Case(tmp_path)
    next(case.dm.config.cache_dir.glob("*.parquet")).unlink()
    case.block(monkeypatch, "fisier")
    with pytest.raises(LocalFileError):
        case.dm.load("TST.DE")
    assert case.net.calls == 0


# --- textele ---
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_warning_is_in_plain_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    case = Case(tmp_path)
    case.block(monkeypatch, "fisier")
    with i18n.using(lang):
        text = str(case.dm.load("TST.DE").warning)
        assert str(i18n.date(case.before.index[-1].date())) in text
    low = text.lower()
    assert not any(w in low for w in ("permission", "errno", "csv:", "cache"))
    assert ("închide" in low if lang == "ro" else "close" in low)  # ce să faci  # i18n: date


def test_the_report_the_prompt_and_the_app_say_it_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import alerts
    import services
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels
    from store import Store

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = Case(tmp_path)
    case.block(monkeypatch, "fisier")
    last = float(case.before["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=100, seed=5, calibration_years=1.0)
    res = run_full_analysis("TST.DE", case.dm, levels=TradeLevels(None, last * 1.2, last * 0.9), capital=10_000.0,
                            sim_config=sim, risk_config=risk, out_dir=tmp_path / "o", copy_prompt=False,
                            instrument=InstrumentConfig("shares", spread_pct=0.001), replay=False, sensitivity=False,
                            data_age=False)
    found = [a for a in res.alerts.items if a.key == "data_local"]
    assert len(found) == 1 and found[0].severity == alerts.MISLEADS
    start = str(found[0].text)[:60]
    assert res.prompt.count(start) == 1 and res.html_path.read_text(encoding="utf-8").count(start) == 1
    assert case.net.calls == 0
    # aplicația: avertismentul din analiză numește fișierul (o singură dată: fără o a doua notă; runda 3)
    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "rep", csv_dir=case.folder)
    store = Store(tmp_path / "w.sqlite")
    added = store.add_item("TST.DE", "shares", target=round(last * 1.2, 2), stop=round(last * 0.9, 2))
    item = added if hasattr(added, "symbol") else store.get_item(added)
    params = services.AnalysisParams(n_paths=100, horizons="3m", focus="3m", replay=False, sensitivity=False, journal=False,
                                     calibration_years=1.0, capital=10_000.0)
    out = services.analyze_item(store, item, case.dm, paths, params, InstrumentConfig("shares", spread_pct=0.001))
    said = [str(a.text) for a in out.result.alerts.items if "TST.DE.csv" in str(a.text)]
    said += [str(n) for n in out.notes if "TST.DE.csv" in str(n)]
    assert len(said) == 1 and "închide" in said[0].lower() and "Zzprivat" not in said[0]  # i18n: date


def test_the_scan_row_says_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scan

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = Case(tmp_path)
    case.block(monkeypatch, "folder")
    settings = scan.ScanSettings(n_paths=100, horizons={"1y": 1.0}, models=("gbm",), calibration_years=1.0)
    row = scan.analyze_scan_item(scan.ScanItem("TST.DE", "TST.DE", "TST.DE"), case.dm, settings)
    assert isinstance(row, scan.ScanRow), row
    assert sum("TST.DE.csv" in str(n) for n in row.notes) == 1 and case.net.calls == 0


# --------------------------------------------------------------------------- #
# Revizuirea E5
# --------------------------------------------------------------------------- #
def test_a_slow_csv_folder_is_the_same_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Un folder de rețea care nu răspunde (termenul de descărcare) = fișier care nu se poate citi acum."""
    from data_manager import SourceUnavailableError

    case = Case(tmp_path)

    def slow(*args: Any, **kwargs: Any) -> Any:
        raise SourceUnavailableError("prea lent")

    monkeypatch.setattr(Csv, "fetch", slow)
    got = case.dm.load("TST.DE")
    assert case.net.calls == 0 and got.stale and got.local_file == "TST.DE.csv" and "TST.DE.csv" in str(got.warning)
    with pytest.raises(ProviderError) as err:
        case.dm.load("TST.DE", force_refresh=True)
    assert "TST.DE.csv" in str(err.value) and "Yahoo" not in str(err.value)


def test_a_locked_candidate_of_an_ambiguous_symbol_is_not_replaced_by_another_market(tmp_path: Path,
                                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    import scan
    from data_manager import LocalFileError

    case = Case(tmp_path)
    case.block(monkeypatch, "fisier")
    item = scan.ScanItem("EURONEXT:TST", "TST.DE", "TST.DE", candidates=("TST.DE", "TST.AS"))
    assert item.ambiguous
    with pytest.raises(LocalFileError):
        scan.resolve_item(item, case.dm, 60, force_refresh=True)
    row = scan.analyze_scan_item(item, case.dm, scan.ScanSettings(n_paths=100, horizons={"1y": 1.0}), force_refresh=True)
    assert isinstance(row, scan.Skipped) and "TST.DE.csv" in str(row.reason)


def test_the_file_form_of_a_symbol_is_masked_too() -> None:
    import sanitize

    sanitize.register_symbols(["GC=F", "^GDAXI", "USDEUR=X"])
    names = sanitize.registered_symbols()
    assert {"GC_F", "_GDAXI", "USDEUR_X"} <= set(names)
    text = sanitize.Sanitizer(names)("GC_F.csv nu poate fi citit; _GDAXI.csv; USDEUR_X.csv")
    assert "GC_F" not in text and "_GDAXI" not in text and "USDEUR_X" not in text


def test_a_locked_csv_of_the_currency_pair_is_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from currency import QuoteCurrency
    from fx import fx_for

    folder = tmp_path / "Zzprivat"
    folder.mkdir()
    (_frame(0.009, 295)).rename_axis("Date").reset_index().to_csv(folder / "USDEUR_X.csv", index=False)
    net, clock = Net(1.0), Clock()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder), net], clock)
    dm.load("USDEUR=X")
    clock.now += dt.timedelta(hours=13)
    monkeypatch.setattr(pd, "read_csv", lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "x", "y")))
    rate = fx_for("AAPL", dm, None, "EUR", currency=QuoteCurrency("USD"))
    warning = getattr(rate, "local_warning", None)
    assert net.calls == 0 and warning and "USDEUR_X.csv" in str(warning)
    from pipeline import fx_local_notice

    assert fx_local_notice(rate) == rate.local_warning and "Zzprivat" not in str(rate.local_warning)


def test_a_corrupt_csv_and_a_requested_refresh_say_to_export_it_again(tmp_path: Path) -> None:
    """Conținut stricat: o re-descărcare cerută nu cade pe altă sursă și spune ce să faci."""
    import os

    case = Case(tmp_path)
    case.path.write_text("fara,coloana\n1,2\n", encoding="utf-8")
    later = case.path.stat().st_mtime + 100
    os.utime(case.path, (later, later))
    with pytest.raises(ProviderError) as err:
        case.dm.load("TST.DE", force_refresh=True)
    assert case.net.calls == 0 and "Reexportă" in str(err.value)  # i18n: date
    got = case.dm.load("TST.DE")
    assert got.stale and got.frame.equals(case.before)
