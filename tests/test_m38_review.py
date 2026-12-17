"""Misiunea 38, runda finală de revizuire (pe tot diff-ul misiunii): defectele găsite după etapele E1–E8."""
from __future__ import annotations

import datetime as dt
import json
import os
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
from test_m38_csv_source import Case, Clock, Csv, Net, _frame

#: Conținut care nu se poate folosi: cum arată fișierul rescris.
CONTENT: dict[str, bytes] = {
    "fara_coloana_de_data": b"fara,coloana\n1,2\n",
    "gol": b"",
    "doar_antet": b"Date,Open,High,Low,Close,Adj Close,Volume\n",
    "date_necitibile": b"Date,Open,High,Low,Close,Adj Close,Volume\n########,1,1,1,1,1,1\n########,2,2,2,2,2,2\n",
    "date_numerice": (b"Date,Open,High,Low,Close,Adj Close,Volume" + bytes([10]) + b"20250224,1,1,1,1,1,1" + bytes([10])
                      + b"20250225,2,2,2,2,2,2" + bytes([10])),
    "fara_inchidere": b"Date,Open\n2024-01-02,1\n2024-01-03,2\n",
    "preturi_text": b"Date,Open,High,Low,Close,Adj Close,Volume\n2024-01-02,x,x,x,x,x,x\n2024-01-03,y,y,y,y,y,y\n",
    "utf16": "Date,Open,High,Low,Close\n2024-01-02,1,1,1,1\n".encode("utf-16"),
}


def _break(case: Case, how: str) -> None:
    case.path.write_bytes(CONTENT[how])
    later = case.path.stat().st_mtime + 100
    os.utime(case.path, (later, later))


# --- 1. un CSV stricat: avertismentul numește fișierul, în raport și prompt (nu doar în jurnal) ---
@pytest.mark.parametrize("how", list(CONTENT))
def test_a_broken_csv_names_the_file_and_says_what_to_do(tmp_path: Path, how: str) -> None:
    case = Case(tmp_path)
    _break(case, how)
    got = case.dm.load("TST.DE")
    assert case.net.calls == 0 and got.stale and got.source == "cache" and got.frame.equals(case.before)
    assert got.local_file == "TST.DE.csv"
    text = str(got.warning)
    assert "TST.DE.csv" in text and "Reexportă" in text and "Zzprivat" not in text  # i18n: date
    assert not PATH_RE.search(text) and "nu există la această sursă" not in text  # i18n: date
    with pytest.raises(LocalFileError) as err:  # o re-descărcare cerută
        case.dm.load("TST.DE", force_refresh=True)
    low = str(err.value)
    assert "TST.DE.csv" in low and "Reexportă" in low and "Zzprivat" not in low and not PATH_RE.search(low)  # i18n: date
    assert errors.friendly(err.value).kind == "csv" and case.net.calls == 0  # misiunea 40 (revizuirea E4): sfatul fișierului
    assert "Yahoo" not in errors.friendly(err.value).text()


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_report_and_the_prompt_say_it_once_in_both_languages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 lang: str) -> None:
    import alerts
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = Case(tmp_path)
    _break(case, "fara_coloana_de_data")
    last = float(case.before["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=100, seed=5, calibration_years=1.0)
    other = "en" if lang == "ro" else "ro"
    with i18n.using(lang):
        res = run_full_analysis("TST.DE", case.dm, levels=TradeLevels(None, last * 1.2, last * 0.9), capital=10_000.0,
                                sim_config=sim, risk_config=risk, out_dir=tmp_path / "o", copy_prompt=False,
                                instrument=InstrumentConfig("shares", spread_pct=0.001), replay=False, sensitivity=False,
                                data_age=False, prompt_lang=other)
        found = [a for a in res.alerts.items if a.key == "data_local"]
        assert len(found) == 1 and found[0].severity == alerts.MISLEADS
        start = str(found[0].text)[:60]
        assert res.html_path.read_text(encoding="utf-8").count(start) == 1
        assert res.prompt.count(str(i18n.relang(found[0].text, other))[:60]) == 1
    assert "TST.DE.csv" in start and case.net.calls == 0


@pytest.mark.parametrize("how", ["fara_coloana_de_data", "doar_antet"])
def test_a_broken_candidate_is_not_replaced_by_another_market(tmp_path: Path, how: str) -> None:
    import scan

    case = Case(tmp_path)
    _break(case, how)
    item = scan.ScanItem("EURONEXT:TST", "TST.DE", "TST.DE", candidates=("TST.DE", "TST.AS"))
    row = scan.analyze_scan_item(item, case.dm, scan.ScanSettings(n_paths=100, horizons={"1y": 1.0}), force_refresh=True)
    assert isinstance(row, scan.Skipped) and "TST.DE.csv" in str(row.reason) and case.net.calls == 0


def test_a_broken_csv_of_the_currency_pair_is_told(tmp_path: Path) -> None:
    from currency import QuoteCurrency
    from fx import fx_for

    folder = tmp_path / "Zzprivat"
    folder.mkdir()
    path = folder / "USDEUR_X.csv"
    _frame(0.009, 295).rename_axis("Date").reset_index().to_csv(path, index=False)
    net, clock = Net(1.0), Clock()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder), net], clock)
    dm.load("USDEUR=X")
    clock.now += dt.timedelta(hours=13)
    path.write_bytes(CONTENT["doar_antet"])
    rate = fx_for("AAPL", dm, None, "EUR", currency=QuoteCurrency("USD"))
    assert net.calls == 0 and "USDEUR_X.csv" in str(rate.local_warning) and "Zzprivat" not in str(rate.local_warning)


@pytest.mark.parametrize("how", ["doar_antet", "date_necitibile", "date_numerice"])
def test_an_old_cache_without_a_stamp_does_not_hide_a_broken_csv(tmp_path: Path, how: str) -> None:
    """Runda 3: un cache scris înainte de M37 (fără amprentă) lua fișierul gol drept „nicio bară nouă”."""
    case = Case(tmp_path)
    meta_path = next(case.dm.config.cache_dir.glob("*.meta.json"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    stamp_key = next(k for k in meta if "stamp" in k)
    del meta[stamp_key]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    case.path.write_bytes(CONTENT[how])
    old = case.path.stat().st_mtime - 10 * 86400  # o copie din Explorer păstrează ora veche
    os.utime(case.path, (old, old))
    got = case.dm.load("TST.DE")
    assert got.stale and got.local_file == "TST.DE.csv" and case.net.calls == 0 and got.frame.equals(case.before)
    assert stamp_key not in json.loads(meta_path.read_text(encoding="utf-8"))  # fișierul stricat nu e „citit”


def test_an_old_cache_without_a_stamp_keeps_its_prices_next_to_a_shorter_csv(tmp_path: Path) -> None:
    """Martor: un fișier valid, dar mai scurt (toate barele înaintea ultimelor din cache) nu e „stricat” și nu mută datele."""
    case = Case(tmp_path)
    meta_path = next(case.dm.config.cache_dir.glob("*.meta.json"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    del meta[next(k for k in meta if "stamp" in k)]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    _frame(1.0, 250).rename_axis("Date").reset_index().to_csv(case.path, index=False)
    old = case.path.stat().st_mtime - 10 * 86400
    os.utime(case.path, (old, old))
    got = case.dm.load("TST.DE")
    assert not got.stale and got.local_file is None and got.frame.equals(case.before) and case.net.calls == 0


def test_a_cache_from_another_source_is_not_swapped_for_an_older_csv(tmp_path: Path) -> None:
    """Verificarea r3: recitirea CSV-ului înlocuia tăcut, la a doua expirare, istoricul luat din altă sursă."""
    folder = tmp_path / "Zzprivat"
    folder.mkdir()
    net, clock = Net(3.0), Clock()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder), net], clock)
    before = dm.load("TST.DE").frame
    assert net.calls == 1 and len(before) == 300
    _frame(1.0, 250).rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    for _ in range(3):
        clock.now += dt.timedelta(hours=13)
        got = dm.load("TST.DE")
        assert got.frame.equals(before) and not got.stale


def test_the_reason_of_a_parser_error_stays_on_one_line(tmp_path: Path) -> None:
    case = Case(tmp_path)
    lines = case.path.read_text(encoding="utf-8").splitlines()
    lines[2] += ",1,2,3"
    case.path.write_text("\n".join(lines), encoding="utf-8")
    later = case.path.stat().st_mtime + 100
    os.utime(case.path, (later, later))
    with pytest.raises(LocalFileError) as err:
        case.dm.load("TST.DE", force_refresh=True)
    text = str(err.value)
    assert "\n" not in text and "Reexportă" in text and " ." not in text  # i18n: date


@pytest.mark.parametrize("how", ["blocat", "stricat"])
def test_the_app_says_it_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    """Runda 3: pagina „Analiză” arăta și nota „închide-l; altfel reexportă”, și avertismentul cu cauza știută."""
    import services
    from instrument import InstrumentConfig
    from store import Store

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = Case(tmp_path)
    if how == "blocat":
        case.block(monkeypatch, "fisier")
    else:
        _break(case, "doar_antet")
    last = float(case.before["Close"].iloc[-1])
    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "rep", csv_dir=case.folder)
    store = Store(tmp_path / "w.sqlite")
    added = store.add_item("TST.DE", "shares", target=round(last * 1.2, 2), stop=round(last * 0.9, 2))
    item = added if hasattr(added, "symbol") else store.get_item(added)
    params = services.AnalysisParams(n_paths=100, horizons="3m", focus="3m", replay=False, sensitivity=False, journal=False,
                                     calibration_years=1.0, capital=10_000.0)
    out = services.analyze_item(store, item, case.dm, paths, params, InstrumentConfig("shares", spread_pct=0.001))
    shown = [str(n) for n in out.notes] + [str(a.text) for a in out.result.alerts.items]
    assert sum("TST.DE.csv" in s for s in shown) == 1, [s for s in shown if "TST.DE.csv" in s]


def test_a_first_load_with_a_broken_csv_is_unchanged(tmp_path: Path) -> None:
    """Misiunea 40 (E4, F4): și fără cache, fișierul tău stricat nu e înlocuit de rețea (înainte: „se caută mai departe”)."""
    case = Case(tmp_path)
    _break(case, "fara_coloana_de_data")
    fresh = DataManager(DataManagerConfig(cache_dir=tmp_path / "c2"), [case.csv, case.net])
    calls = case.net.calls
    with pytest.raises(LocalFileError):
        fresh.load("TST.DE")
    assert case.net.calls == calls


# --- 2. dividendele ---
def _dividend_world(tmp_path: Path) -> tuple[DataManager, Path]:
    folder = tmp_path / "Zzprivat"
    folder.mkdir()
    _frame(1.0, 295).rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", max_age_hours=0.0), [CsvProvider(folder)])
    dm.load("TST.DE")
    return dm, folder


def test_a_saved_row_without_a_date_is_cleaned_when_read_back(tmp_path: Path) -> None:
    """Un cache scris de M37 putea avea un rând fără dată („total”): seria părea mereu completă, iar nota scria „NaT”."""
    dm, folder = _dividend_world(tmp_path)
    (folder / "TST.DE_dividends.csv").write_text("altceva\n1\n", encoding="utf-8")  # sursa eșuează
    idx = pd.DatetimeIndex([pd.Timestamp("2023-05-15"), pd.Timestamp("2024-05-15"), pd.NaT])
    path = dm.config.cache_dir / "TST.DE__dividends.parquet"
    pd.DataFrame({"Dividends": pd.Series([1.0, 1.1, 9.9], index=idx)}).to_parquet(path)
    path.with_suffix(".meta.json").write_text(json.dumps({"symbol": "TST.DE", "provider": "csv",
                                                          "fetched_at": "2024-06-01T00:00:00+00:00"}), encoding="utf-8")
    got = dm.load_dividends("TST.DE")
    assert got is not None and got.stale
    assert list(got.series.index.strftime("%Y-%m-%d")) == ["2023-05-15", "2024-05-15"]


def test_an_unreachable_dividends_folder_shows_no_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pe Python 3.12, ``Path.is_dir`` ridică erorile de acces ale unei unități de rețea, cu calea în text."""
    dm, folder = _dividend_world(tmp_path)
    (folder / "TST.DE_dividends.csv").write_text("Date,Dividends\n2024-05-15,1.0\n", encoding="utf-8")
    assert dm.load_dividends("TST.DE", force_refresh=True) is not None
    original = Path.is_dir

    def refused(self: Path, *a: Any, **k: Any) -> bool:
        if self == folder:
            raise PermissionError(13, "Access is denied", str(folder))
        return original(self, *a, **k)

    monkeypatch.setattr(Path, "is_dir", refused)
    got = dm.load_dividends("TST.DE", force_refresh=True)
    assert got is not None and got.stale
    assert "Zzprivat" not in str(got.warning) and not PATH_RE.search(str(got.warning))
    with pytest.raises(ProviderError) as err:
        CsvProvider(folder).fetch_dividends("TST.DE")
    assert "Zzprivat" not in str(err.value)


# --- 3. limba promptului ---
def test_a_fractional_confidence_is_formatted_in_the_language_of_the_prompt() -> None:
    from risk_engine import RiskEngine, RiskEngineConfig

    idx = pd.bdate_range("2024-01-02", periods=200)
    close = 100 * np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.01, 200)))
    df = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close, "Volume": 1e6},
                      index=idx)
    with i18n.using("ro"):
        report = RiskEngine(RiskEngineConfig(confidence=0.975)).analyze(df, idx[0], idx[-1])
        text = next(w for w in report.warnings if "97,5%" in str(w))
        english = str(i18n.relang(text, "en"))
    assert "97.5%" in english and "97,5" not in english


# --- 4. textul grilei fără niveluri ---
@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("what", ["cfd", "actiuni", "pe_inchideri", "cu_niveluri"])
def test_the_grid_text_says_how_the_closeout_is_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str,
                                                        what: str) -> None:
    """Metodologia spune „se numără stopul sau ținta”; celulele grilei fără niveluri numără întâi închiderea forțată."""
    import levels_grid as lg
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    folder = tmp_path / "csv"
    folder.mkdir()
    frame = _frame(1.0)
    noise = np.exp(np.cumsum(np.random.default_rng(2).normal(0, 0.012, len(frame))))
    frame = frame.mul(noise / noise[-1], axis=0).assign(Volume=1e6)
    frame["High"], frame["Low"] = frame["Close"] * 1.005, frame["Close"] * 0.995
    frame.rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [CsvProvider(folder)])
    cfg = InstrumentConfig("shares", spread_pct=0.001) if what == "actiuni" else InstrumentConfig("cfd", leverage=5.0)
    s0 = float(frame["Close"].iloc[-1])
    levels = TradeLevels(s0, s0 * 1.1, s0 * 0.95) if what == "cu_niveluri" else TradeLevels(s0, None, None)
    mode = "close" if what == "pe_inchideri" else "intraday"
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=100, seed=5, calibration_years=1.0,
                              levels_mode=mode, models=("gbm",))
    with i18n.using(lang):
        res = run_full_analysis("TST.DE", dm, levels=levels, capital=10_000.0, sim_config=sim, risk_config=risk,
                                out_dir=tmp_path / "o", copy_prompt=False, instrument=cfg, notional=5_000.0, replay=False,
                                sensitivity=False, data_age=False, levels_grid=True)
        line = str(lg.grid_lines(res.levels_grid, {})[0])
    word = "închiderea forțată" if lang == "ro" else "forced close-out"  # i18n: date
    assert (word in line) == (what == "cfd"), line
    if what != "cu_niveluri":
        assert ("doar pe închideri" if lang == "ro" else "on closes only") in line  # i18n: date
