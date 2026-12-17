"""M37 E4: „Re-descarcă datele” (același drum ca --refresh, doar la apăsare), textul pentru CSV și „Actualizarea a eșuat”
vizibilă în „Analiză”. Sursa e înlocuită; nicio cerere de rețea."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("streamlit")

import data_manager  # noqa: E402
import data_quality  # noqa: E402
import i18n  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_streamlit_app  # noqa: E402
from data_manager import (  # noqa: E402
    CsvProvider, DataManager, DataManagerConfig, SourceUnavailableError, YFinanceProvider,
)
from instrument import InstrumentConfig  # noqa: E402
from store import Store  # noqa: E402
from test_data_manager import Clock, FakeProvider  # noqa: E402
from test_m36_split import YEARS, series  # noqa: E402
from test_streamlit_app import FAST, run_app, settle  # noqa: E402

env = test_streamlit_app.env
REDOWNLOAD = "Re-descarcă datele"


def _prices() -> pd.DataFrame:
    rng = np.random.default_rng(9)
    idx = pd.bdate_range(end="2026-10-30", periods=900)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx))))
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Adj Close": close,
                         "Volume": 1e6}, index=idx)


PRICES = _prices()


# --------------------------------------------------------------------------- #
# Indicația avertismentului de split
# --------------------------------------------------------------------------- #
def _split_hint(source: str | None, surface: str) -> str:
    frame = series(event=0.5, volume_after=2.0)
    with i18n.using_surface(surface):
        notes = data_quality.quality_notices("TST.XX", frame, YEARS, source=source)
    head = str(i18n.t("alerts.match.data_split")).split("\\")[0]
    return next(n for n in notes if n.startswith(head))


def test_the_split_warning_names_the_button_in_the_app_and_the_option_in_the_command_line() -> None:
    assert REDOWNLOAD in _split_hint(None, "app") and "--refresh" not in _split_hint(None, "app")
    assert "--refresh" in _split_hint(None, "cli") and REDOWNLOAD not in _split_hint(None, "cli")
    assert "fișierele" not in _split_hint(None, "app")  # nu mai cere ștergerea fișierelor din cache


@pytest.mark.parametrize("surface", ["app", "cli"])
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_for_a_csv_source_the_warning_says_to_export_the_file_again(surface: str, lang: str) -> None:
    with i18n.using(lang):
        text = _split_hint(CsvProvider.name, surface)
    assert ("reexportă" if lang == "ro" else "export the CSV file again") in text.lower() or "CSV" in text
    assert REDOWNLOAD not in text and "--refresh" not in text


# --------------------------------------------------------------------------- #
# Ce e „vechi” după o re-descărcare
# --------------------------------------------------------------------------- #
def test_a_forced_download_is_recorded_and_an_ordinary_load_is_not(tmp_path: Path) -> None:
    prov, clock = FakeProvider(), Clock()
    paths = services.AppPaths(data_dir=tmp_path)
    dm = DataManager(DataManagerConfig(cache_dir=paths.cache_dir, history_start="2000-01-01"), [prov], clock)
    dm.load("TEST.DE")
    assert services.data_stamp("TEST.DE", paths) is None  # o descărcare obișnuită nu e o re-descărcare cerută
    clock.now += pd.Timedelta(hours=13).to_pytimedelta()
    dm.load("TEST.DE")  # actualizare incrementală
    prov.adj = 0.9  # ajustare de dividend: re-descărcare automată
    clock.now += pd.Timedelta(hours=13).to_pytimedelta()
    dm.load("TEST.DE")
    assert services.data_stamp("TEST.DE", paths) is None
    services.redownload(dm, "TEST.DE")
    first = services.data_stamp("TEST.DE", paths)
    assert first is not None
    clock.now += pd.Timedelta(hours=13).to_pytimedelta()
    dm.load("TEST.DE")  # actualizarea păstrează marca, nu o schimbă
    assert services.data_stamp("TEST.DE", paths) == first
    clock.now += pd.Timedelta(minutes=5).to_pytimedelta()
    services.redownload(dm, "TEST.DE")
    assert services.data_stamp("TEST.DE", paths) != first


def test_a_failed_redownload_keeps_the_old_data_and_the_error(tmp_path: Path) -> None:
    prov, clock = FakeProvider(), Clock()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", history_start="2000-01-01"), [prov], clock)
    old = dm.load("TEST.DE").frame
    before = (tmp_path / "c").glob("*.parquet").__next__().read_bytes()
    prov.fail = True
    with pytest.raises(data_manager.DataManagerError):
        services.redownload(dm, "TEST.DE")
    assert (tmp_path / "c").glob("*.parquet").__next__().read_bytes() == before
    assert dm.load("TEST.DE").frame.equals(old)


def test_the_data_source_decides_between_the_button_and_the_csv_text(tmp_path: Path) -> None:
    csv = tmp_path / "csv"
    csv.mkdir()
    test_streamlit_app.write_csv(csv, "SAP.DE", 1)
    with_csv = DataManager(DataManagerConfig(cache_dir=tmp_path / "c1"), [CsvProvider(csv), YFinanceProvider(retries=1)])
    with_csv.load("SAP.DE")
    assert services.reads_csv(with_csv, "SAP.DE")
    # același cache, dar fără CSV în rularea curentă: re-descărcarea merge la sursa de rețea
    network = DataManager(DataManagerConfig(cache_dir=tmp_path / "c1"), [YFinanceProvider(retries=1)])
    assert not services.reads_csv(network, "SAP.DE")


# --------------------------------------------------------------------------- #
# „Actualizarea a eșuat” e vizibilă în „Analiză” (înainte doar în jurnal)
# --------------------------------------------------------------------------- #
def _stale_manager(tmp_path: Path, paths: Any, symbol: str) -> DataManager:
    prov, clock = FakeProvider(900), Clock()
    cfg = DataManagerConfig(cache_dir=paths.cache_dir, history_start="2000-01-01")
    DataManager(cfg, [prov], clock).load(symbol)
    clock.now += pd.Timedelta(hours=13).to_pytimedelta()
    prov.fail = True
    return DataManager(cfg, [prov], clock)


def test_a_failed_update_is_told_in_the_analysis_of_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    paths = services.AppPaths(data_dir=tmp_path / "d", reports_dir=tmp_path / "r",
                              instrument_toml=tmp_path / "i.toml", brokers_dir=tmp_path / "b")
    store = Store(tmp_path / "d" / "w.sqlite")
    dm = _stale_manager(tmp_path, paths, "TEST.DE")
    p = float(dm.load("TEST.DE").frame["Close"].iloc[-1])
    dm.forget_failures()
    item = store.add_item("TEST.DE", "shares", None, round(p * 1.15, 2), round(p * 0.93, 2), "", "now")
    a = services.analyze_item(store, item, dm, paths, FAST, InstrumentConfig("shares", spread_pct=0.001))
    told = [n for n in a.notes if REDOWNLOAD in n]
    assert len(told) == 1 and "eșuat" in told[0]
    assert "serviciu indisponibil" not in " ".join(a.notes)  # fără textul brut al erorii (poate conține căi)


def test_a_fresh_cache_gives_no_such_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    paths = services.AppPaths(data_dir=tmp_path / "d", reports_dir=tmp_path / "r",
                              instrument_toml=tmp_path / "i.toml", brokers_dir=tmp_path / "b")
    store = Store(tmp_path / "d" / "w.sqlite")
    prov, clock = FakeProvider(900), Clock()
    dm = DataManager(DataManagerConfig(cache_dir=paths.cache_dir, history_start="2000-01-01"), [prov], clock)
    p = float(dm.load("TEST.DE").frame["Close"].iloc[-1])
    item = store.add_item("TEST.DE", "shares", None, round(p * 1.15, 2), round(p * 0.93, 2), "", "now")
    a = services.analyze_item(store, item, dm, paths, FAST, InstrumentConfig("shares", spread_pct=0.001))
    assert not [n for n in a.notes if REDOWNLOAD in n]


# --------------------------------------------------------------------------- #
# AppTest: butonul
# --------------------------------------------------------------------------- #
@pytest.fixture()
def network_env(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Aceeași aplicație, cu prețurile dintr-o sursă de rețea (falsă) în loc de CSV."""
    monkeypatch.delenv("QUANT_RISK_CSV_DIR", raising=False)
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setitem(services.SPEED_PATHS, "precis", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    box: dict[str, Any] = {"starts": [], "fail": False}

    def fetch(self: Any, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        box["starts"].append(start)
        if box["fail"]:
            raise SourceUnavailableError("sursa de date indisponibilă (fără internet?)")
        return PRICES if start is None else PRICES[PRICES.index >= pd.Timestamp(start)]

    monkeypatch.setattr(YFinanceProvider, "fetch", fetch)
    monkeypatch.setattr(YFinanceProvider, "fetch_dividends", lambda self, symbol: pd.Series(dtype=float))
    box["env"] = env
    return box


def _add(env: dict[str, Any]) -> Any:
    store = Store(env["data"] / "watchlist.sqlite")
    services.set_onboarding_done(store)
    p = float(PRICES["Close"].iloc[-1])
    item = services.add_item(store, "SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now")
    return store, item


def _keys(at: Any) -> list[str]:
    return [str(b.key) for b in at.button]


def test_the_button_is_only_for_a_network_source(network_env: dict[str, Any], env: dict[str, Path]) -> None:
    store, item = _add(network_env["env"])
    at = run_app()
    assert f"an_redownload_{item.id}" in _keys(at)
    assert any(b.label == REDOWNLOAD for b in at.button)


def test_a_csv_source_has_no_button_but_a_text(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.set_onboarding_done(store)
    item = services.add_item(store, "SAP.DE", "shares", None, 1e6, 1.0, "", "now")  # niveluri largi (nu contează)
    at = run_app()
    assert f"an_redownload_{item.id}" not in _keys(at)
    assert any("CSV" in c.value for c in at.caption)


def test_pressing_the_button_downloads_everything_and_marks_the_analysis_old(network_env: dict[str, Any]) -> None:
    store, item = _add(network_env["env"])
    at = run_app()
    at.button(key="analysis_run").click().run()
    settle(at)
    assert any(str(w.key or "").startswith(f"view_mode_{item.id}_") for w in at.button_group)
    n = len(network_env["starts"])
    at.button(key=f"an_redownload_{item.id}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert network_env["starts"][-1] is not None and network_env["starts"][-1].year == 1990  # tot istoricul
    assert len(network_env["starts"]) == n + 1
    assert not any(str(w.key or "").startswith(f"view_mode_{item.id}_") for w in at.button_group)  # rezultatul e vechi
    assert any("datele" in w.value.lower() for w in at.warning)
    at.button(key="analysis_run").click().run()  # rulată din nou: rezultatul nou, fără banner
    settle(at)
    assert any(str(w.key or "").startswith(f"view_mode_{item.id}_") for w in at.button_group)


def test_a_dead_network_shows_the_error_without_an_exception(network_env: dict[str, Any]) -> None:
    store, item = _add(network_env["env"])
    at = run_app()
    at.button(key="analysis_run").click().run()
    settle(at)
    network_env["fail"] = True
    at.button(key=f"an_redownload_{item.id}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("sursa de date" in e.value.lower() or "fără internet" in e.value.lower() for e in at.error)
    body = test_streamlit_app.texts(at)
    assert "Traceback" not in body
    # rezultatul vechi rămâne afișat (nu s-a schimbat nimic)
    assert any(str(w.key or "").startswith(f"view_mode_{item.id}_") for w in at.button_group)
