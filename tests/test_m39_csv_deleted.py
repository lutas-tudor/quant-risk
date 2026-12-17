"""Misiunea 39 (E4): sursa prețurilor se schimbă (CSV șters, CSV apărut, rulare fără folderul CSV) — seria nu se amestecă.

``meta["provider"]`` = sursa TUTUROR rândurilor. Înainte, barele noi ale altei surse se lipeau la istoric când ultimele
prețuri coincideau, iar o sursă fără nimic recent își punea numele peste prețurile celeilalte (și le marca proaspete).
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest

import alerts
import data_manager as D
import i18n
import simulation
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels
from test_m38_csv_source import Case, Clock, Csv, Net, _frame


def mixed(tmp_path: Path) -> Case:
    """CSV șters mai târziu; rețeaua are aceleași ultime prețuri, dar alt istoric (×2 în prima jumătate)."""
    case = Case(tmp_path, factor=1.0)

    def fetch(symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        case.net.calls += 1
        f = _frame(1.0)
        f.iloc[:150, :5] *= 2.0
        return f if start is None else f[f.index >= start]

    case.net.fetch = fetch  # type: ignore[method-assign]
    return case


def meta(dm: Any) -> dict[str, Any]:
    return json.loads(next(dm.config.cache_dir.glob("TST*__1d.meta.json")).read_text(encoding="utf-8"))


# ------------------------------------------------------------------------- CSV șters
def test_a_deleted_csv_is_not_mixed_with_the_other_source(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    case.path.unlink()
    got = case.dm.load("TST.DE")
    assert got.frame["Close"].iloc[0] == pytest.approx(200.0)  # istoricul rețelei, nu al CSV-ului
    assert len(got.frame) == 300 and got.source == "retea" and not got.stale and meta(case.dm)["provider"] == "retea"


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("how", ["amestec", "alte_preturi", "cerut"])
def test_the_change_of_source_is_told(tmp_path: Path, lang: str, how: str) -> None:
    case = Case(tmp_path) if how == "alte_preturi" else mixed(tmp_path)
    case.path.unlink()
    with i18n.using(lang):
        got = case.dm.load("TST.DE", force_refresh=how == "cerut")
        text = str(got.warning)
        assert "TST.DE" in text and "CSV" in text and "retea" in text
        assert ("s-a schimbat" in text) if lang == "ro" else ("changed from" in text)
        assert got.source_note == got.warning
        assert alerts.classify(text) == ("data_source", alerts.MISLEADS)
        assert str(case.dm.load("TST.DE").warning) == text  # o a doua încărcare (analiza după preîncărcare): tot spus
        assert str(case.dm.load("TST.DE", force_refresh=True).warning) == text  # două descărcări la rând (scan --refresh)
        case.clock.now += dt.timedelta(minutes=30)
        assert case.dm.load("TST.DE", force_refresh=True).warning is None  # o re-descărcare mai târziu e o actualizare
    case.clock.now += dt.timedelta(hours=13)
    assert case.dm.load("TST.DE").warning is None  # și la actualizarea următoare, nu mai e o schimbare


def test_a_source_without_the_symbol_does_not_take_over_the_csv_prices(tmp_path: Path) -> None:
    """Simbolul nu există la Yahoo: prețurile CSV deveneau „yfinance, proaspete”, fără un cuvânt."""
    case = Case(tmp_path)
    case.net.fetch = lambda *a, **k: pd.DataFrame()  # type: ignore[method-assign]  # ca YFinanceProvider la „negăsit”
    case.path.unlink()
    got = case.dm.load("TST.DE")
    assert got.stale and got.frame.equals(case.before) and "TST.DE.csv" in str(got.warning)
    assert meta(case.dm)["provider"] == "csv" and not case.dm.is_fresh("TST.DE")


def test_offline_the_csv_prices_stay_then_the_series_is_rebuilt(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    good = case.net.fetch

    def down(*a: Any, **k: Any) -> Any:
        raise D.SourceUnavailableError("fara internet")

    case.net.fetch = down  # type: ignore[method-assign]
    case.path.unlink()
    got = case.dm.load("TST.DE")
    assert got.stale and got.frame.equals(case.before) and meta(case.dm)["provider"] == "csv"
    case.net.fetch = good  # type: ignore[method-assign]
    case.dm.forget_failures("TST.DE")
    assert case.dm.load("TST.DE").frame["Close"].iloc[0] == pytest.approx(200.0)


def test_an_unreadable_csv_stays_as_in_m38(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = mixed(tmp_path)
    case.block(monkeypatch, "fisier")
    got = case.dm.load("TST.DE")
    assert got.stale and got.frame.equals(case.before) and got.local_file == "TST.DE.csv" and getattr(got, "source_note", None) is None
    assert case.net.calls == 0


# ------------------------------------------------------------------------- celelalte schimbări de sursă
def test_network_prices_are_not_relabelled_csv_by_an_older_file(tmp_path: Path) -> None:
    folder = tmp_path / "Zz"
    folder.mkdir()
    net, clock = Net(3.0), Clock()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder), net], clock)
    before = dm.load("TST.DE").frame
    _frame(1.0, 250).rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    clock.now += dt.timedelta(hours=13)
    got = dm.load("TST.DE")
    assert got.frame.equals(before) and meta(dm)["provider"] == "retea" and net.calls == 2  # actualizat de la rețea
    assert got.warning is None


def test_a_new_csv_replaces_the_network_series_as_a_whole(tmp_path: Path) -> None:
    folder = tmp_path / "Zz"
    folder.mkdir()
    net, clock = Net(1.0), Clock()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder), net], clock)
    dm.load("TST.DE")
    f = _frame(1.0)
    f.iloc[:150, :5] *= 2.0
    f.rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    clock.now += dt.timedelta(hours=13)
    got = dm.load("TST.DE")
    assert got.frame["Close"].iloc[0] == pytest.approx(200.0) and got.warning and "CSV" in str(got.warning)
    assert meta(dm)["provider"] == "csv"
    f.iloc[:10, :5] *= 1.5  # fișierul reexportat a doua zi (recitit întreg): nu mai e o schimbare de sursă
    f.rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    clock.now += dt.timedelta(hours=13)
    assert dm.load("TST.DE").warning is None


def _older_csv(tmp_path: Path, n: int, factor: float = 1.0) -> tuple[Any, Net, Clock, Path]:
    """Cache de rețea (300 de bare), apoi un CSV al simbolului cu primele ``n`` bare."""
    folder = tmp_path / "Zz"
    folder.mkdir()
    net, clock = Net(factor), Clock()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder), net], clock)
    dm.load("TST.DE")
    _frame(1.0, n).rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    clock.now += dt.timedelta(hours=13)
    return dm, net, clock, folder


def test_an_older_csv_does_not_take_the_series_at_the_first_dividend(tmp_path: Path) -> None:
    """Revizuirea E4: ajustarea detectată la Yahoo re-descărca „de la oricine”, deci din CSV-ul mai vechi (barele dispăreau)."""
    dm, net, clock, _ = _older_csv(tmp_path, 250)
    good = net.fetch

    def adjusted(symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        f = good(symbol, None, end, interval)
        f["Adj Close"] = f["Adj Close"] * 0.99  # dividend la rețea: tot istoricul rescalat
        f.iloc[-1, f.columns.get_loc("Adj Close")] = f["Close"].iloc[-1]
        return f if start is None else f[f.index >= start]

    net.fetch = adjusted  # type: ignore[method-assign]
    got = dm.load("TST.DE")
    assert len(got.frame) == 300 and meta(dm)["provider"] == "retea" and got.warning is None
    assert got.frame["Adj Close"].iloc[0] == pytest.approx(99.0)


@pytest.mark.parametrize("missing", [1, 3])
def test_a_source_that_ends_before_the_saved_bars_does_not_take_over(tmp_path: Path, missing: int) -> None:
    dm, net, _, _ = _older_csv(tmp_path, 300 - missing)
    got = dm.load("TST.DE")
    assert len(got.frame) == 300 and meta(dm)["provider"] == "retea" and got.warning is None


def test_the_note_does_not_stay_for_days(tmp_path: Path) -> None:
    """Un CSV reexportat la câteva ore după schimbare e o actualizare: nota nu se mai prelungește."""
    dm, net, clock, folder = _older_csv(tmp_path, 300)
    assert dm.load("TST.DE").source_note
    for k in range(3):
        clock.now += dt.timedelta(hours=8)
        _frame(1.0 + 0.01 * (k + 1)).rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
        assert dm.load("TST.DE").source_note is None


def test_a_failed_update_does_not_hide_the_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import main as app_main

    case = mixed(tmp_path)
    case.path.unlink()
    case.dm.load("TST.DE")

    def down(*a: Any, **k: Any) -> Any:
        raise D.SourceUnavailableError("fara internet")

    case.net.fetch = down  # type: ignore[method-assign]
    case.clock.now += dt.timedelta(hours=13)
    got = case.dm.load("TST.DE")
    notes = D.load_notes(got)
    assert got.stale and len(notes) == 2 and "s-a schimbat" in notes[1]
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    import scan

    s = scan.ScanSettings(n_paths=200, horizons={"3m": 0.25}, focus="3m", models=("gbm",))
    row = scan.analyze_scan_item(scan.ScanItem("TST.DE", "TST.DE", "TST.DE", ("TST.DE",)), case.dm, s)
    text = " ".join(str(n) for n in row.notes)
    assert text.count("s-a schimbat") == 1 and "fara internet" in text
    said: list[str] = []
    fake = SimpleNamespace(load_symbol=lambda s: got, analyze_at=lambda at: SimpleNamespace(message="m", report=None))
    assert app_main.run_headless(fake, "TST.DE", out=said.append) == 1  # consola: ambele note
    assert sum("s-a schimbat" in x for x in said) == 1 and sum("fara internet" in x for x in said) == 1
    status: list[str] = []
    chart = SimpleNamespace(controller=SimpleNamespace(load_symbol=lambda s: got, chart_frame=lambda n: got.frame), chart_bars=9,
                            _status=status.append, _clear_overlays=lambda: None, chart=MagicMock())
    app_main.ChartApp.load(chart, "TST.DE")
    assert "s-a schimbat" in status[-1] and "fara internet" in status[-1]  # graficul


def test_your_own_dividend_file_stays_in_use(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    (case.folder / "TST.DE_dividends.csv").write_text("Date,Dividends\n2024-05-15,9.0\n", encoding="utf-8")
    case.dm.load_dividends("TST.DE")
    case.path.unlink()
    case.dm.load("TST.DE")
    got = case.dm.load_dividends("TST.DE")  # fișierul e încă lângă: ca înainte, din cache, fără recitiri la fiecare apel
    assert list(got.series) == [9.0] and got.source == "cache"


def test_a_csv_cache_in_a_run_without_the_folder_is_rebuilt(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    plain = D.DataManager(case.dm.config, [case.net], case.clock)
    got = plain.load("TST.DE")
    assert got.frame["Close"].iloc[0] == pytest.approx(200.0) and "CSV" in str(got.warning)


def test_a_csv_cache_whose_symbol_the_other_source_does_not_have_keeps_its_label(tmp_path: Path) -> None:
    case = Case(tmp_path)
    case.net.fetch = lambda *a, **k: pd.DataFrame()  # type: ignore[method-assign]
    plain = D.DataManager(case.dm.config, [case.net], case.clock)  # rulare fără folderul CSV
    got = plain.load("TST.DE")
    assert got.stale and got.frame.equals(case.before) and meta(case.dm)["provider"] == "csv"


def _short(case: Any, n: int = 30) -> None:
    """Rețeaua are doar ultimele ``n`` bare ale simbolului (nou listat)."""
    case.net.fetch = lambda s, start, end, i: (lambda f: f if start is None else f[f.index >= start])(  # type: ignore[method-assign]
        _frame(1.0).iloc[-n:])


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("folder", [True, False])
def test_a_source_too_short_for_an_analysis_does_not_take_over(tmp_path: Path, folder: bool, lang: str) -> None:
    """Revizuirea globală: 295 de bare salvate din CSV erau suprascrise de 30 de la rețea, iar analiza nu mai mergea."""
    case = Case(tmp_path, factor=1.0)
    _short(case)
    case.path.unlink()
    dm = case.dm if folder else D.DataManager(case.dm.config, [case.net], case.clock)
    with i18n.using(lang):
        got = dm.load("TST.DE")
        assert got.stale and got.frame.equals(case.before) and meta(dm)["provider"] == "csv" and got.source_note is None
        text = str(got.warning)
        if folder:
            assert "TST.DE.csv" in text
        else:  # spune ce are sursa nouă și de ce nu preia
            assert "30" in text and "295" in text and "retea" in text and "CSV" in text, text
            assert "nu există la această sursă" not in text and "not exist at this source" not in text, text  # i18n: date
    assert D.MIN_SERIES_BARS == simulation.MIN_OBS + 1  # minimul analizei


@pytest.mark.parametrize("saved,new,takes", [(295, 60, False), (295, 61, True), (295, 200, True), (40, 45, True), (40, 40, True),
                                             (40, 30, False)])
def test_the_limit_is_the_minimum_of_an_analysis(tmp_path: Path, saved: int, new: int, takes: bool) -> None:
    case = Case(tmp_path, factor=1.0)
    _frame(1.0, 300).iloc[-saved:].rename_axis("Date").reset_index().to_csv(case.path, index=False)
    case.dm.load("TST.DE", force_refresh=True)
    case.clock.now += dt.timedelta(hours=13)
    _short(case, new)
    plain = D.DataManager(case.dm.config, [case.net], case.clock)
    got = plain.load("TST.DE")
    assert len(got.frame) == (new if takes else saved) and meta(plain)["provider"] == ("retea" if takes else "csv")
    assert got.stale is (not takes) and (got.source_note is not None) is takes
    if not takes:
        why = i18n.t("data_manager.not_taken_over.short", symbol="TST.DE", old="CSV", new="retea", bars=new, saved=saved)
        assert str(why) in str(got.warning)


@pytest.mark.parametrize("bars", [1, 30, 300])
def test_a_csv_of_yours_is_used_whatever_its_length(tmp_path: Path, bars: int) -> None:
    """Verificarea r1: regula „prea scurtă” ignora tăcut un CSV la zi, dar scurt, al tău (la m39-start și la E4 era folosit)."""
    dm, net, _, folder = _older_csv(tmp_path, 300)
    _frame(1.0).iloc[-bars:].rename_axis("Date").reset_index().to_csv(folder / "TST.DE.csv", index=False)
    got = dm.load("TST.DE")
    assert len(got.frame) == bars and meta(dm)["provider"] == "csv" and got.source_note and not got.stale


@pytest.mark.parametrize("bars", [1, 40, 300])
def test_a_short_csv_of_the_pair_gives_the_rate(tmp_path: Path, bars: int) -> None:
    from currency import QuoteCurrency
    from fx import fx_for

    dm, _, path = _pair(tmp_path, csv=False)
    _frame(0.0076).iloc[-bars:].rename_axis("Date").reset_index().to_csv(path, index=False)
    rate = fx_for("AAPL", dm, None, "EUR", currency=QuoteCurrency("USD"))
    assert rate.rate == pytest.approx(0.912) and str(rate.source).startswith("CSV USDEUR=X") and rate.local_warning


def test_a_short_network_pair_still_gives_the_rate(tmp_path: Path) -> None:
    """Pentru curs e nevoie doar de ultima închidere a perechii."""
    from currency import QuoteCurrency
    from fx import fx_for

    dm, _, _ = _pair(tmp_path, csv=True)
    net = dm.providers[-1]
    good = net.fetch
    net.fetch = lambda s, start, end, i: good(s, start, end, i).iloc[-20:]
    rate = fx_for("AAPL", dm, None, "EUR", currency=QuoteCurrency("USD"))
    assert rate.rate == pytest.approx(0.90) and not rate.stale


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("behind", [1, 5, 30, None])
def test_a_source_behind_is_not_called_unknown(tmp_path: Path, lang: str, behind: int | None) -> None:
    """Sursa ARE simbolul, dar se oprește înaintea prețurilor salvate (``None`` = nu îl are deloc): textul nu afirmă că simbolul
    nu există acolo — la 5 bare sau mai mult, răspunsul de la ultimele bare salvate e gol și nu se poate deosebi."""
    case = Case(tmp_path, factor=1.0)
    last = case.before.index[-1]
    case.net.fetch = lambda s, start, end, i: (lambda f: f if start is None else f[f.index >= start])(  # type: ignore[method-assign]
        _frame(1.0, 0 if behind is None else 295 - behind))
    plain = D.DataManager(case.dm.config, [case.net], case.clock)
    with i18n.using(lang):
        got = plain.load("TST.DE")
        text = str(got.warning)
        assert got.stale and got.frame.equals(case.before) and meta(plain)["provider"] == "csv"
        assert "nu există la această sursă" not in text and "not exist at this source" not in text, text  # i18n: date
        since = case.before.index[-2 if behind == 1 else -5]  # ultima bară a sursei, respectiv de unde a fost întrebată
        key = "behind" if behind == 1 else "nothing"
        when = {"last": since} if behind == 1 else {"since": since}
        assert str(i18n.t(f"data_manager.not_taken_over.{key}", symbol="TST.DE", old="CSV", new="retea", saved=last, **when)) in text


def _pair(tmp_path: Path, csv: bool) -> tuple[Any, Any, Path]:
    """Perechea USDEUR=X: cache de la Yahoo (0,90), apoi un CSV al ei (0,91), sau invers."""
    folder = tmp_path / "Zz"
    folder.mkdir()
    net, clock = Net(1.0), Clock()
    net.name = "yfinance"
    net.fetch = lambda s, start, end, i: (lambda f: f if start is None else f[f.index >= start])(  # type: ignore[method-assign]
        _frame(0.0075 if s == "USDEUR=X" else 1.0))
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder), net], clock)
    path = folder / "USDEUR_X.csv"
    if not csv:  # întâi rețeaua
        dm.load("USDEUR=X")
    _frame(0.0076).rename_axis("Date").reset_index().to_csv(path, index=False)
    if csv:
        dm.load("USDEUR=X")
        path.unlink()
    clock.now += dt.timedelta(hours=13)
    return dm, clock, path


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("csv", [False, True])
def test_the_rate_of_a_pair_with_a_new_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str, csv: bool) -> None:
    """Perechea trecută pe CSV (sau de pe el): eticheta cursului spune sursa reală, schimbarea apare în analiză și în scanare."""
    import scan
    from currency import QuoteCurrency
    from fx import fx_for
    from pipeline import fx_local_notice

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    dm, _, _ = _pair(tmp_path, csv)
    with i18n.using(lang):
        rate = fx_for("AAPL", dm, None, "EUR", currency=QuoteCurrency("USD"))
        assert rate.rate == pytest.approx(0.90 if csv else 0.912)
        assert str(rate.source).startswith("Yahoo USDEUR=X" if csv else "CSV USDEUR=X"), rate.source
        note = str(fx_local_notice(rate))
        assert "USDEUR=X" in note and alerts.classify(note) == ("data_source", alerts.MISLEADS)
        s = scan.ScanSettings(n_paths=200, horizons={"3m": 0.25}, focus="3m", models=("gbm",))
        row = scan.analyze_scan_item(scan.ScanItem("AAPL", "AAPL", "AAPL", ("AAPL",)), dm, s)
        assert isinstance(row, scan.ScanRow), row
        assert sum(note in str(n) for n in row.notes) == 1, row.notes


def test_dividends_of_the_old_source_are_not_used(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    (case.folder / "TST.DE_dividends.csv").write_text("Date,Dividends\n2024-05-15,9.0\n", encoding="utf-8")
    assert list(case.dm.load_dividends("TST.DE").series) == [9.0]

    def divs(symbol: str) -> pd.Series:
        s = pd.Series([0.7], index=pd.DatetimeIndex(["2024-05-15"]))
        s.attrs[D.DIVIDENDS_ANSWERED] = True
        return s

    case.net.fetch_dividends = divs  # type: ignore[attr-defined]
    case.path.unlink()
    (case.folder / "TST.DE_dividends.csv").unlink()
    case.dm.load("TST.DE")
    assert list(case.dm.load_dividends("TST.DE").series) == [0.7]


def test_the_new_source_failing_does_not_bring_the_old_dividends_back(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    (case.folder / "TST.DE_dividends.csv").write_text("Date,Dividends\n2024-05-15,9.0\n", encoding="utf-8")
    case.dm.load_dividends("TST.DE")

    def down(symbol: str) -> pd.Series:
        raise D.SourceUnavailableError("fara internet")

    case.net.fetch_dividends = down  # type: ignore[attr-defined]
    case.path.unlink()
    (case.folder / "TST.DE_dividends.csv").unlink()
    case.dm.load("TST.DE")
    assert case.dm.load_dividends("TST.DE") is None  # estimarea din preț, nu dividendele altei surse


# ------------------------------------------------------------------------- martori (aceiași azi și după)
def test_a_deleted_csv_with_a_fresh_cache_changes_nothing(tmp_path: Path) -> None:
    """Misiunea 40 (E4, F5): un CSV șters se vede la citirea următoare, nu după 12 ore (înainte: nimic nu se schimba)."""
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    case.path.unlink()
    got = case.dm.load("TST.DE")
    assert got.source == "retea" and case.net.calls >= 1 and "CSV" in str(got.source_note)


def test_metadata_without_the_source_are_unchanged(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    path = next(case.dm.config.cache_dir.glob("*__1d.meta.json"))
    m = json.loads(path.read_text(encoding="utf-8"))
    del m["provider"]
    path.write_text(json.dumps(m), encoding="utf-8")
    case.path.unlink()
    got = case.dm.load("TST.DE")
    assert got.frame["Close"].iloc[0] == pytest.approx(100.0) and got.warning is None  # ca înainte (nu se știe sursa)


def test_the_same_source_updates_as_before(tmp_path: Path) -> None:
    case = Case(tmp_path)
    got = case.dm.load("TST.DE")
    assert got.source == "csv" and got.warning is None and case.net.calls == 0
    assert "source_changed_from" not in meta(case.dm)


def test_the_first_load_says_nothing(tmp_path: Path) -> None:
    net = Net(1.0)
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [net], Clock())
    got = dm.load("TST.DE")
    assert got.warning is None and getattr(got, "source_note", None) is None and "source_changed_from" not in meta(dm)


# ------------------------------------------------------------------------- capăt la capăt
@pytest.mark.parametrize("prompt_lang", ["ro", "en"])
def test_the_analysis_says_it_once_and_uses_one_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prompt_lang: str) -> None:
    """Raport + prompt (și în altă limbă): avertismentul o dată, cifrele = cele ale unei analize numai din rețea."""
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = mixed(tmp_path)
    case.path.unlink()
    case.dm.load("TST.DE")  # preîncărcarea (linia de comandă, aplicația)
    clean = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "curat"), [case.net], case.clock)

    def analyse(dm: Any, name: str) -> Any:
        sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, models=("gbm",))
        return run_full_analysis("TST.DE", dm, levels=TradeLevels(None, 130.0, 110.0), capital=10_000.0, sim_config=sim_cfg,
                                 risk_config=risk_cfg, out_dir=tmp_path / name, copy_prompt=False, archive=False, replay=False,
                                 prompt_lang=prompt_lang)

    got, want = analyse(case.dm, "a"), analyse(clean, "b")
    assert got.simulation.models["gbm"].details == want.simulation.models["gbm"].details
    assert got.simulation.models["gbm"].horizons["3m"] == want.simulation.models["gbm"].horizons["3m"]
    keys = [a.key for a in got.alerts.items]
    assert keys.count("data_source") == 1 and "data_source" not in [a.key for a in want.alerts.items]
    phrase = "s-a schimbat din CSV în retea" if prompt_lang == "ro" else "changed from CSV to retea"  # i18n: date
    assert got.prompt.count(phrase) == 1
    page = got.html_path.read_text(encoding="utf-8")
    assert page.count("s-a schimbat din CSV în retea") == 1  # i18n: date
