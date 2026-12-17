"""Misiunea 40 (E4): sursa prețurilor din CSV — F4, F5, F6, F8, F9 din verificarea independentă.

F4: un CSV al tău care există, dar nu se poate folosi, era înlocuit în tăcere de Yahoo la prima încărcare (și peste prețuri
salvate de la Yahoo). F5: un CSV șters (sau o rulare fără folderul CSV) se vedea abia după 12 ore. F6: o serie scurtă dădea
„lookback_bars trebuie să fie >= 20”. F8: raportul nu spunea de unde vin prețurile (și „prețuri ajustate” la un CSV fără Adj
Close). F9: un rând tăiat la finalul fișierului era ignorat în tăcere (sau păstrat cu o valoare greșită).
"""
from __future__ import annotations

import datetime as dt
import html
import re
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

import alerts
import data_manager as D
import errors
import i18n
import simulation
from pipeline import build_configs, run_full_analysis
from risk_engine import InsufficientDataError
from sanitize import PATH_RE
from sizing import TradeLevels
from test_m38_csv_source import Clock, Csv, Net, _frame
from test_m38_review import CONTENT
from test_m39_csv_deleted import mixed

HEADER = "Date,Open,High,Low,Close,Adj Close,Volume"
BROKEN = dict(CONTENT, camp_in_plus=(HEADER + "\n2024-01-02,1,1,1,1,1,1\n2024-01-03,1,1,1,1,1,1,9\n").encode())


def folder(tmp_path: Path, content: bytes | None) -> Path:
    f = tmp_path / "Zzprivat"
    f.mkdir(exist_ok=True)
    if content is not None:
        (f / "TST.DE.csv").write_bytes(content)
    return f


def csv_text(n: int = 300, adj: bool = True) -> str:
    frame = _frame(1.0, n).rename_axis("Date").reset_index()
    if not adj:
        frame = frame.drop(columns=["Adj Close"])
    return frame.to_csv(index=False, lineterminator="\n")


def flat(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"data:image[^\"']+", "", text))).split())


def analyse(dm: Any, tmp: Path, name: str, lang: str = "ro", replay: bool = False,
            levels: TradeLevels = TradeLevels(None, 130.0, 105.0)) -> Any:
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, models=("gbm",))
    with i18n.using(lang):
        return run_full_analysis("TST.DE", dm, levels=levels, capital=10_000.0, sim_config=sim_cfg,
                                 risk_config=risk_cfg, out_dir=tmp / name, copy_prompt=False, archive=False, replay=replay,
                                 sensitivity=False, prompt_lang=lang)


# ------------------------------------------------------------------------- F4
@pytest.mark.parametrize("name", sorted(BROKEN))
def test_your_unusable_csv_is_not_replaced_on_first_load(tmp_path: Path, name: str) -> None:
    net = Net()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, BROKEN[name])), net], Clock())
    with pytest.raises(D.LocalFileError) as exc:
        dm.load("TST.DE")
    text = str(exc.value)
    assert net.calls == 0, "fișierul tău a fost înlocuit de rețea"
    assert "TST.DE.csv" in text and "Zzprivat" not in text and not PATH_RE.search(text), text


def test_a_blocked_csv_is_not_replaced_on_first_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net = Net()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"),
                       [Csv(folder(tmp_path, csv_text().encode())), net], Clock())

    def denied(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(pd, "read_csv", denied)
    with pytest.raises(D.LocalFileError):
        dm.load("TST.DE")
    assert net.calls == 0


def test_your_broken_csv_over_saved_network_prices(tmp_path: Path) -> None:
    net, clock = Net(), Clock()
    cfg = D.DataManagerConfig(cache_dir=tmp_path / "c")
    D.DataManager(cfg, [net], clock).load("TST.DE")  # prețuri de la rețea, salvate
    dm = D.DataManager(cfg, [Csv(folder(tmp_path, BROKEN["camp_in_plus"])), net], clock)  # stricat la citire
    clock.now += dt.timedelta(hours=13)
    calls = net.calls
    got = dm.load("TST.DE")
    assert got.stale and got.local_file == "TST.DE.csv" and "TST.DE.csv" in str(got.warning) and net.calls == calls
    with pytest.raises(D.LocalFileError):
        dm.load("TST.DE", force_refresh=True)
    assert net.calls == calls


def test_without_your_file_the_network_is_used(tmp_path: Path) -> None:
    net = Net()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, None)), net], Clock())
    assert dm.load("TST.DE").source == "retea" and net.calls == 1


# ------------------------------------------------------------------------- F5
def test_a_deleted_csv_is_seen_at_the_next_read(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)  # cache proaspăt
    case.path.unlink()
    assert not case.dm.is_fresh("TST.DE")
    got = case.dm.load("TST.DE")
    assert case.net.calls >= 1 and got.frame["Close"].iloc[0] == pytest.approx(200.0)
    assert "CSV" in str(got.source_note) and alerts.classify(str(got.source_note))[0] == "data_source"


def test_a_run_without_the_csv_folder_keeps_the_saved_csv_prices_within_12h(tmp_path: Path) -> None:
    """Runda globală (r1): o rulare fără niciun folder CSV (aplicația, journal.py evaluate) nu reconstruiește imediat din
    rețea — altfel rularea următoare CU fișierul tău ar analiza 12 ore prețurile rețelei („ping-pong”); la expirare,
    regula M39 (reconstruirea din sursa rulării). Antetul spune că sursa nu e în rulare."""
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)  # cache proaspăt
    dm = D.DataManager(case.dm.config, [case.net], case.clock)
    assert dm.is_fresh("TST.DE")
    got = dm.load("TST.DE")
    assert case.net.calls == 0 and got.source == "cache" and got.frame["Close"].iloc[0] == pytest.approx(100.0)
    assert dm.saved_source("TST.DE")[0] == "csv" and dm.saved_source("TST.DE")[2] is False
    again = case.dm.load("TST.DE")  # rularea următoare, cu fișierul tău, neschimbat
    assert again.source == "cache" and case.net.calls == 0 and again.frame["Close"].iloc[0] == pytest.approx(100.0)
    case.clock.now += dt.timedelta(hours=13)  # expirat, tot fără folder: regula M39
    later = dm.load("TST.DE")
    assert case.net.calls >= 1 and later.frame["Close"].iloc[0] == pytest.approx(200.0) and "CSV" in str(later.source_note)


def test_the_file_present_and_unchanged_is_not_reread(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    got = case.dm.load("TST.DE")
    assert got.source == "cache" and case.csv.reads == 0 and case.net.calls == 0 and case.dm.is_fresh("TST.DE")


@pytest.mark.parametrize("how", ["folder", "lipsa"])
def test_a_folder_that_cannot_be_read_within_12h_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 how: str) -> None:
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    case.block(monkeypatch, how)
    got = case.dm.load("TST.DE")
    assert got.source == "cache" and got.warning is None and case.net.calls == 0


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_failed_rebuild_is_in_the_report_and_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    case.path.unlink()

    def down(*args: Any, **kwargs: Any) -> Any:
        case.net.calls += 1
        raise D.SourceUnavailableError("retea: fara legatura")

    case.net.fetch = down  # type: ignore[method-assign]
    res = analyse(case.dm, tmp_path, "r", lang)
    assert [a.key for a in res.alerts.items].count("data_csv_gone") == 1, [a.key for a in res.alerts.items]
    page = flat(res.html_path.read_text(encoding="utf-8"))
    with i18n.using(lang):
        match = str(i18n.t("alerts.match.data_csv_gone"))
    for text in (page, " ".join(res.prompt.split())):
        assert "TST.DE.csv" in text and match in text, text[:300]


# ------------------------------------------------------------------------- F6
@pytest.mark.parametrize("rows", [5, 20, 21, 60])
def test_too_short_a_csv_says_how_many_bars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: int) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text(rows).encode()))])
    with pytest.raises(InsufficientDataError) as exc:
        analyse(dm, tmp_path, "s")
    text = str(exc.value)
    assert f" {rows} " in text and "61" in text and "TST.DE.csv" in text and "lookback_bars" not in text, text
    assert errors.friendly(exc.value).kind == "istoric"


def test_61_bars_are_enough(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text(61).encode()))])
    assert analyse(dm, tmp_path, "s", levels=TradeLevels(None, 115.0, 95.0)).simulation.models


# ------------------------------------------------------------------------- F8
def source_row(res: Any, lang: str) -> str:
    with i18n.using(lang):
        label = str(i18n.t("run_header.label.price_source"))
    rows = [str(h.value) for h in res.header if str(h.label) == label]
    assert len(rows) == 1, [str(h.label) for h in res.header]
    page, prompt = flat(res.html_path.read_text(encoding="utf-8")), res.prompt
    assert page.count(label) == 1 and prompt.count(label) == 1 and not PATH_RE.search(rows[0])
    return rows[0]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_price_source_is_in_the_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    net, clock = Net(1.0), Clock()
    online = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "n"), [net], clock)
    assert "retea" in source_row(analyse(online, tmp_path, "n", lang), lang)
    cached = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "n", max_age_hours=1e9), [Net(1.0)], clock)
    cached.providers[0].name = "altceva"  # sursa prețurilor salvate nu e în rulare
    assert ("cache din" if lang == "ro" else "cache of") in source_row(analyse(cached, tmp_path, "m", lang), lang)  # i18n: date
    csv = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text().encode()))])
    row = source_row(analyse(csv, tmp_path, "c", lang), lang)
    assert "TST.DE.csv" in row and ("neajustate" if lang == "ro" else "unadjusted") not in row  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_csv_without_adj_close_is_called_unadjusted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text(adj=False).encode()))])
    res = analyse(dm, tmp_path, "u", lang, replay=True)
    word, adjusted = (("neajustate", "bare, prețuri ajustate") if lang == "ro"  # i18n: date
                      else ("unadjusted", "bars, adjusted prices"))
    assert word in source_row(res, lang)
    with i18n.using(lang):
        from history_replay import replay_lines

        lines = " ".join(str(x) for x in replay_lines(res.replay))
    assert word in lines and adjusted not in lines, lines


def test_a_csv_with_adj_close_keeps_the_replay_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text().encode()))])
    res = analyse(dm, tmp_path, "a", "ro", replay=True)
    from history_replay import replay_lines

    assert "prețuri ajustate" in " ".join(str(x) for x in replay_lines(res.replay))  # i18n: date


# ------------------------------------------------------------------------- F9
def cut(text: str, how: str) -> str:
    lines = text.rstrip("\n").split("\n")
    last = lines[-1].split(",")
    if how == "dupa_high":
        lines[-1] = ",".join(last[:3])
    elif how == "in_close":
        lines[-1] = ",".join(last[:4] + [last[4][:3]])
    elif how == "mijloc":
        mid = lines[150].split(",")
        mid[4] = ""
        lines[150] = ",".join(mid)
        return "\n".join(lines) + "\n"
    return "\n".join(lines)  # fără sfârșit de rând: fișierul copiat pe jumătate


@pytest.mark.parametrize("how", ["dupa_high", "in_close"])
def test_a_cut_last_row_is_ignored_and_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    text = csv_text()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, cut(text, how).encode()))])
    got = dm.load("TST.DE")
    assert len(got.frame) == 299 and got.incomplete_last and len(got.incomplete) == 1
    assert got.frame["Close"].iloc[-1] == pytest.approx(_frame(1.0)["Close"].iloc[-2])  # nu „21.” → 21,00
    res = analyse(dm, tmp_path, "t")
    found = [a for a in res.alerts.items if a.key == "data_dropped"]
    assert len(found) == 1 and "TST.DE.csv" in found[0].text and "ultimul rând" in found[0].text, found  # i18n: date


def test_a_middle_row_without_close_is_told(tmp_path: Path) -> None:
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"),
                       [Csv(folder(tmp_path, cut(csv_text(), "mijloc").encode()))])
    got = dm.load("TST.DE")
    assert len(got.frame) == 299 and len(got.incomplete) == 1 and not got.incomplete_last


def test_a_whole_file_and_a_network_series_have_no_note(tmp_path: Path) -> None:
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text().encode()))])
    got = dm.load("TST.DE")
    assert got.incomplete == () and not got.incomplete_last

    class Holes(Net):
        def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
            f = _frame(1.0)
            f.iloc[10, f.columns.get_loc("Close")] = float("nan")
            return f

    other = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "n"), [Holes()])
    assert other.load("TST.DE").incomplete == ()


# ------------------------------------------------------------------------- din revizuirea E4
def down(case: Any) -> None:
    def fetch(*args: Any, **kwargs: Any) -> Any:
        case.net.calls += 1
        raise D.SourceUnavailableError("retea: fara legatura")

    case.net.fetch = fetch  # type: ignore[method-assign]


def test_a_header_only_csv_over_saved_network_prices(tmp_path: Path) -> None:
    """Un CSV doar cu antet peste prețuri salvate de la rețea era ocolit în tăcere la actualizare (rețeaua le actualiza)."""
    net, clock = Net(), Clock()
    cfg = D.DataManagerConfig(cache_dir=tmp_path / "c")
    D.DataManager(cfg, [net], clock).load("TST.DE")
    dm = D.DataManager(cfg, [Csv(folder(tmp_path, (HEADER + "\n").encode())), net], clock)
    clock.now += dt.timedelta(hours=13)
    calls = net.calls
    got = dm.load("TST.DE")
    assert got.stale and got.local_file == "TST.DE.csv" and net.calls == calls, (got.source, got.warning)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_broken_csv_over_network_prices_names_where_the_saved_prices_come_from(tmp_path: Path, lang: str) -> None:
    net, clock = Net(), Clock()
    cfg = D.DataManagerConfig(cache_dir=tmp_path / "c")
    D.DataManager(cfg, [net], clock).load("TST.DE")
    dm = D.DataManager(cfg, [Csv(folder(tmp_path, BROKEN["camp_in_plus"])), net], clock)
    clock.now += dt.timedelta(hours=13)
    with i18n.using(lang):
        text = str(dm.load("TST.DE").warning)
    assert "retea" in text and ("nu altă sursă" if lang == "ro" else "not another source") not in text, text  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_deleted_csv_offline_is_told_once_and_in_the_prompt_language(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                       lang: str) -> None:
    """Antetul nu mai spune „citit la” lângă „nu e în această rulare”; cauza brută (în limba raportului) nu intră în text."""
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    case.path.unlink()
    down(case)
    other = "en" if lang == "ro" else "ro"
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, models=("gbm",))
    with i18n.using(lang):
        res = run_full_analysis("TST.DE", case.dm, levels=TradeLevels(None, 130.0, 105.0), capital=10_000.0,
                                sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "r", copy_prompt=False,
                                archive=False, replay=False, sensitivity=False, prompt_lang=other)
    with i18n.using(lang):
        label = str(i18n.t("run_header.label.price_source"))
    row = next(str(h.value) for h in res.header if str(h.label) == label)
    assert ("nu e în această rulare" if lang == "ro" else "is not in this run") in row, row  # i18n: date
    with i18n.using(other):
        match = str(i18n.t("alerts.match.data_csv_gone"))
    prompt = " ".join(res.prompt.split())
    assert match in prompt and "fara legatura" not in prompt and "Nu există" not in prompt, prompt[:400]  # i18n: date


def test_the_app_note_does_not_contradict_the_deleted_csv_warning(tmp_path: Path) -> None:
    import services

    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    case.path.unlink()
    down(case)
    got = case.dm.load("TST.DE")
    assert got.stale and services.stale_update_note(case.dm, "TST.DE", got) is None


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_cut_row_note_names_the_last_bar_used_not_the_start_price(tmp_path: Path, lang: str) -> None:
    text = csv_text()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, cut(text, "in_close").encode()))])
    got = dm.load("TST.DE")
    import data_quality

    with i18n.using(lang):
        note = " ".join(str(x) for x in data_quality.notices("TST.DE", got.frame, 5.0, (), check_age=False,
                                                             incomplete=got.incomplete,
                                                             incomplete_last=got.incomplete_last, file="TST.DE.csv"))
        last, cut_day = str(i18n.date(got.frame.index[-1].date())), str(i18n.date(_frame(1.0).index[-1].date()))
    assert ("prețul de start" if lang == "ro" else "starting price") not in note, note  # i18n: date
    assert last in note and cut_day in note, note


def test_a_row_cut_inside_its_date_has_no_invented_date(tmp_path: Path) -> None:
    lines = csv_text().rstrip("\n").split("\n")
    lines[-1] = lines[-1][:9]  # „2025-02-2” — data tăiată (se citește 02.02.2025), fără nicio virgulă
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, "\n".join(lines).encode()))])
    got = dm.load("TST.DE")
    assert got.incomplete == ("?",) and got.incomplete_last, got.incomplete


def test_a_cut_bar_saved_before_the_check_is_dropped_at_the_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cache scris dintr-un CSV cu ultimul rând tăiat înainte de verificare: la actualizare bara tăiată nu rămâne."""
    clock = Clock()
    path = folder(tmp_path, cut(csv_text(), "in_close").encode())
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(path)], clock)
    with monkeypatch.context() as m:  # ca înainte de M40: rândul tăiat citit cu valoarea lui
        m.setattr(D, "_incomplete_rows", lambda df, p: (__import__("numpy").zeros(len(df), dtype=bool), False))
        before = dm.load("TST.DE")
    assert len(before.frame) == 300
    clock.now += dt.timedelta(hours=13)
    got = dm.load("TST.DE")
    assert len(got.frame) == 299 and got.incomplete_last, (len(got.frame), got.incomplete)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_header_row_variants_are_exact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    clock = Clock()
    online = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "n"), [Net(1.0)], clock)
    row = source_row(analyse(online, tmp_path, "n", lang), lang)
    assert row.startswith("retea (descărcate la " if lang == "ro" else "retea (downloaded on "), row  # i18n: date
    csv = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text().encode()))])
    row = source_row(analyse(csv, tmp_path, "c", lang), lang)
    assert row.startswith("fișierul CSV TST.DE.csv (citit la " if lang == "ro"  # i18n: date
                          else "the CSV file TST.DE.csv (read on "), row


def test_a_local_file_error_has_its_own_advice() -> None:
    import errors

    with i18n.using("ro"):
        got = errors.friendly(D.LocalFileError("TST.DE.csv nu se poate folosi", "TST.DE.csv", True))
    assert got.kind == "csv" and "șterge simbolul" not in str(got.action), got  # i18n: date


# ------------------------------------------------------------------------- verificarea reparațiilor E4
def behind(case: Any, kind: str) -> None:
    def fetch(symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        case.net.calls += 1
        if kind == "error":
            raise D.ProviderError("retea: raspuns stricat")
        f = _frame(1.0)
        return f[f.index <= f.index[-10]] if kind == "behind" else f.iloc[:0]

    case.net.fetch = fetch  # type: ignore[method-assign]


@pytest.mark.parametrize("kind", ["behind", "empty"])
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_gone_csv_reason_is_exact_with_the_folder_in_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                  kind: str, lang: str) -> None:
    """CSV șters, folderul în rulare, rețeaua în urmă / fără bare: motivul fără „CSV nu e printre sursele rulării”, în limba
    promptului."""
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    case.path.unlink()
    behind(case, kind)
    other = "en" if lang == "ro" else "ro"
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, models=("gbm",))
    with i18n.using(lang):
        res = run_full_analysis("TST.DE", case.dm, levels=TradeLevels(None, 130.0, 105.0), capital=10_000.0,
                                sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "r", copy_prompt=False,
                                archive=False, replay=False, sensitivity=False, prompt_lang=other)
    gone = [a for a in res.alerts.items if a.key == "data_csv_gone"]
    assert len(gone) == 1, [a.key for a in res.alerts.items]
    for text, tl in ((gone[0].text, lang), (" ".join(res.prompt.split()), other)):
        bad = "nu e printre sursele" if tl == "ro" else "not among the sources"  # i18n: date
        reason = {"behind": ("are prețuri doar până la", "has prices only up to"),  # i18n: date
                  "empty": ("nu are nicio bară din", "has no bar since")}[kind][0 if tl == "ro" else 1]  # i18n: date
        assert bad not in text and reason in text, (tl, text[:600])


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_generic_gone_text_does_not_list_false_causes(tmp_path: Path, lang: str) -> None:
    case = mixed(tmp_path)
    case.clock.now -= dt.timedelta(hours=13)
    case.path.unlink()
    behind(case, "error")
    with i18n.using(lang):
        text = str(case.dm.load("TST.DE").warning)
    assert ("în urmă" if lang == "ro" else "behind") not in text, text  # i18n: date
    assert ("fără legătură" if lang == "ro" else "no connection") not in text, text  # i18n: date
    assert ("jurnal" if lang == "ro" else "log") in text, text  # i18n: date


@pytest.mark.parametrize("symbol", ["TST.DE", "CDNS.US", "SSL.US"])
def test_a_local_file_error_is_csv_whatever_the_symbol(symbol: str) -> None:
    import errors

    with i18n.using("ro"):
        got = errors.friendly(D.LocalFileError(f"{symbol}.csv nu se poate folosi: conținut stricat sau gol", f"{symbol}.csv",
                                               True))
    assert got.kind == "csv", (symbol, got)


def test_an_old_cache_of_an_unadjusted_csv_is_marked_at_the_update(tmp_path: Path) -> None:
    """Cache scris înainte de M40 dintr-un CSV fără Adj Close (fără cheia „unadjusted”): la actualizare cheia apare."""
    import json

    clock = Clock()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text(adj=False).encode()))],
                       clock)
    dm.load("TST.DE")
    meta_path = next((tmp_path / "c").glob("*.meta.json"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta.pop("unadjusted", None)
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert not dm.saved_source("TST.DE")[3]
    clock.now += dt.timedelta(hours=13)
    dm.load("TST.DE")
    assert dm.saved_source("TST.DE")[3]


# ------------------------------------------------------------------------- runda globală (r1)
class NetUsd(Net):
    """Rețeaua care raportează o monedă (USD) pentru simbol, ca Yahoo."""

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        f = super().fetch(symbol, start, end, interval)
        f.attrs[D.CURRENCY_ATTR] = "USD"
        return f


def test_the_network_currency_does_not_stay_with_your_csv_prices(tmp_path: Path) -> None:
    """Runda globală (r1): după ce CSV-ul tău preia prețurile (aici prin „Re-descarcă datele”), moneda raportată de
    rețea nu mai rămâne în metadate (altfel „moneda prețurilor e incertă … sursa datelor (USD)” lângă fișierul tău)."""
    cache = D.DataManagerConfig(cache_dir=tmp_path / "c")
    D.DataManager(cache, [NetUsd(1.0)], Clock()).load("TST.DE")
    assert D.DataManager(cache, [NetUsd(1.0)], Clock()).cached_currency("TST.DE") == "USD"
    dm = D.DataManager(cache, [Csv(folder(tmp_path, csv_text().encode())), NetUsd(1.0)], Clock())
    got = dm.load("TST.DE", force_refresh=True)
    assert dm.saved_source("TST.DE")[0] == "csv" and got.source_currency is None
    assert dm.cached_currency("TST.DE") is None


def test_an_empty_adj_close_column_is_unadjusted(tmp_path: Path) -> None:
    """Runda globală (r1): coloana „Adj Close” prezentă, dar fără nicio valoare = prețuri neajustate (ca fără coloană)."""
    text = csv_text().splitlines()
    head = text[0].split(",")
    i = head.index("Adj Close")
    rows = [",".join("" if k == i else v for k, v in enumerate(line.split(","))) for line in text[1:]]
    content = "\n".join([text[0], *rows]) + "\n"
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, content.encode()))])
    dm.load("TST.DE")
    assert dm.saved_source("TST.DE")[3] is True


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_one_bar_is_not_called_bars(lang: str) -> None:
    """Runda globală (r1): „doar 1 bare” / „only 1 bars”."""
    with i18n.using(lang):
        texts = [str(i18n.t("pipeline.require_history.csv", symbol="X", n=1, need=61, returns=60, file="X.csv")),
                 str(i18n.t("pipeline.require_history.online", symbol="X", n=1, need=61, returns=60, source="Y")),
                 str(i18n.t("data_manager.not_taken_over.short_gone", symbol="X", new="Y", old="Z", bars=1, saved=300)),
                 str(i18n.t("data_manager.not_taken_over.short", symbol="X", new="Y", old="Z", bars=1, saved=300))]
    for text in texts:
        assert not re.search(r"\b1 (?:de )?bare\b|\b1 bars\b", text), text


# ------------------------------------------------------------------------- verificarea reparațiilor r1 (r2)
def test_an_adj_close_empty_only_in_the_last_rows_stays_adjusted_at_the_update(tmp_path: Path) -> None:
    """r2: Adj Close goală doar pe ultimele rânduri (adăugate de mână) — la actualizarea incrementală felia citită are numai
    goluri, dar seria nu devine „neajustată”; doar o coloană goală în TOT fișierul o face."""
    frame = _frame(1.0).rename_axis("Date").reset_index()
    frame.loc[:199, "Adj Close"] = frame.loc[:199, "Close"] * 0.95
    frame["Adj Close"] = frame["Adj Close"].astype(object)
    frame.loc[len(frame) - 8:, "Adj Close"] = ""
    clock = Clock()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"),
                       [Csv(folder(tmp_path, frame.to_csv(index=False, lineterminator="\n").encode()))], clock)
    dm.load("TST.DE")
    assert dm.saved_source("TST.DE")[3] is False
    clock.now += dt.timedelta(hours=13)  # același fișier, expirat: actualizarea incrementală
    dm.load("TST.DE")
    assert dm.saved_source("TST.DE")[3] is False


def test_a_currency_inherited_by_an_old_csv_cache_goes_at_the_next_write(tmp_path: Path) -> None:
    """r2: un cache CSV scris înainte de r1 cu moneda rețelei moștenită o pierde la scrierea următoare (CSV-ul nu raportează
    nicio monedă)."""
    import json as _json

    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, csv_text().encode()))])
    dm.load("TST.DE")
    meta_file = next((tmp_path / "c").glob("TST*__1d.meta.json"))
    meta = _json.loads(meta_file.read_text(encoding="utf-8"))
    meta["currency"] = "USD"  # moștenită de la rețea (codul de dinainte de r1)
    meta_file.write_text(_json.dumps(meta), encoding="utf-8")
    assert dm.cached_currency("TST.DE") == "USD"
    dm.load("TST.DE", force_refresh=True)
    assert dm.cached_currency("TST.DE") is None


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_unadjusted_texts_are_true_for_an_empty_column_too(lang: str) -> None:
    with i18n.using(lang):
        texts = [str(i18n.t("pipeline.price_source.unadjusted")),
                 str(i18n.t("history_replay.replay_lines.date_bare_neajustate", data_start=dt.date(2020, 1, 2),
                            data_end=dt.date(2021, 1, 4), n_bars=300, horizon_bars=126))]
    for text in texts:
        assert ("coloana Adj Close" if lang == "ro" else "Adj Close column") not in text, text  # i18n: date


def test_a_run_without_the_csv_folder_offline_at_expiry_tells_it_once(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """r2: fără niciun folder CSV, la expirare, fără rețea — textul CSV-ului plecat, o singură dată (și nu nota aplicației)."""
    import services

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    case = mixed(tmp_path)  # cache din CSV, expirat
    down(case)
    dm = D.DataManager(case.dm.config, [case.net], case.clock)
    got = dm.load("TST.DE")
    with i18n.using("ro"):
        match = str(i18n.t("alerts.match.data_csv_gone"))
    assert got.stale and match in str(got.warning), got.warning
    assert dm.source_gone("TST.DE") and services.stale_update_note(dm, "TST.DE", got) is None
    res = analyse(dm, tmp_path, "r")
    assert [a.key for a in res.alerts.items].count("data_csv_gone") == 1, [a.key for a in res.alerts.items]


def test_the_documents_say_the_rule_of_now() -> None:
    """r2: TEHNIC și nota M39 din CHANGELOG nu mai spun că o rulare fără folderul CSV reconstruiește la citire."""
    root = Path(__file__).resolve().parents[1]
    for name in ("docs/TEHNIC.md", "CHANGELOG.md", "CHANGELOG.en.md"):
        path = root / name
        if not path.is_file():
            continue
        flat = " ".join(path.read_text(encoding="utf-8").split())
        assert "sau rularea fără folderul CSV, `_csv_gone`" not in flat, name  # i18n: date
        assert "un CSV plecat se vede de la rularea următoare" not in flat, name  # i18n: date
        assert "a missing CSV is seen from the next run" not in flat, name


# ------------------------------------------------------------------------- verificarea reparațiilor r2 (r3)
def _empty_adj_csv(empty_from: int, cut_last: bool = False) -> bytes:
    frame = _frame(1.0).rename_axis("Date").reset_index()
    frame["Adj Close"] = frame["Adj Close"].astype(object)
    frame.loc[empty_from:, "Adj Close"] = ""
    text = frame.to_csv(index=False, lineterminator="\n")
    if cut_last:  # ultimul rând tăiat (fișier copiat pe jumătate): mai puține câmpuri, fără sfârșit de rând
        lines = text.rstrip("\n").split("\n")
        text = "\n".join(lines[:-1] + [",".join(lines[-1].split(",")[:4])])
    return text.encode()


def test_an_old_cache_of_a_csv_with_an_empty_adj_close_column_is_marked_at_the_update(tmp_path: Path) -> None:
    """r3: un cache scris înainte de M40 (fără cheia „unadjusted”) al unui CSV cu Adj Close goală în TOT fișierul — la
    actualizare se citește o dată tot fișierul și seria e marcată „neajustată” (ca la coloana lipsă)."""
    import json

    clock = Clock()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(folder(tmp_path, _empty_adj_csv(0)))], clock)
    dm.load("TST.DE")
    meta_path = next((tmp_path / "c").glob("*.meta.json"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta.pop("unadjusted", None)  # cache-ul de dinainte de M40
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert not dm.saved_source("TST.DE")[3]
    clock.now += dt.timedelta(hours=13)
    dm.load("TST.DE")
    assert dm.saved_source("TST.DE")[3]


def test_an_empty_adj_close_tail_with_a_cut_last_row_stays_adjusted_at_the_update(tmp_path: Path) -> None:
    """r3: felia actualizării are Adj Close goală ȘI rânduri incomplete (ramura care scrie cheile de acum) — seria rămâne
    „ajustată”, iar rândul tăiat rămâne spus."""
    clock = Clock()
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"),
                       [Csv(folder(tmp_path, _empty_adj_csv(290, cut_last=True)))], clock)
    first = dm.load("TST.DE")
    assert dm.saved_source("TST.DE")[3] is False and first.incomplete
    clock.now += dt.timedelta(hours=13)
    again = dm.load("TST.DE")
    assert dm.saved_source("TST.DE")[3] is False and again.incomplete
