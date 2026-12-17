"""Misiunea 5, etapa 1.1: un simbol intră în listă / istoric doar dacă are date; mesaj „instrument negăsit” cu
formate de exemplu; istoricul arată doar elementele analizate cu succes; curățarea listei existente cu confirmare."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import services
from data_manager import DataManager, DataManagerConfig, ProviderError, SymbolNotFoundError, to_yahoo_symbol
from services import AnalysisParams, AppPaths
from store import Store

KNOWN = {"SAP.DE", "MC.PA"}
FAST = AnalysisParams(horizons="3m,1y", focus="1y", n_paths=300, replay_step=10)


class Provider:
    name = "fals"

    def __init__(self) -> None:
        self.offline = False
        self.calls: list[str] = []

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        self.calls.append(symbol)
        if self.offline:
            raise ProviderError("fără rețea")
        if to_yahoo_symbol(symbol) not in KNOWN:
            raise SymbolNotFoundError(f"{symbol} nu există")
        idx = pd.bdate_range("2019-01-01", periods=900)
        c = 100 * np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, len(idx))))
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


@pytest.fixture()
def env(tmp_path: Path):  # type: ignore[no-untyped-def]
    provider = Provider()
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [provider])
    paths = AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                     instrument_toml=tmp_path / "instrument.toml", brokers_dir=tmp_path / "fara-brokeri")
    return Store(tmp_path / "data" / "watchlist.sqlite"), manager, provider, paths


def test_unknown_symbol_is_refused_with_format_examples_and_not_added(env) -> None:  # type: ignore[no-untyped-def]
    store, manager, _, _ = env
    with pytest.raises(services.SymbolLookupError) as e:
        services.add_item(store, "nope.xx", manager=manager)
    msg = str(e.value)
    assert msg.startswith("instrument negăsit: NOPE.XX")
    assert "SAP.DE, MC.PA, VOD.L, AAPL" in msg
    assert store.list_items() == []


def test_known_symbol_is_checked_cached_and_added(env) -> None:  # type: ignore[no-untyped-def]
    store, manager, provider, _ = env
    item = services.add_item(store, "MC.FR", manager=manager)  # stil XTB → MC.PA la sursă
    assert item.symbol == "MC.FR" and manager.peek("MC.FR") is not None
    provider.calls.clear()
    services.add_item(store, "SAP.DE", manager=manager)
    check = services.check_symbol(manager, "SAP.DE")  # din cache: nicio descărcare nouă
    assert check.symbol == "SAP.DE" and check.bars == 900 and provider.calls == ["SAP.DE"]


def test_offline_check_is_not_reported_as_not_found_and_does_not_add(env) -> None:  # type: ignore[no-untyped-def]
    store, manager, provider, _ = env
    provider.offline = True
    with pytest.raises(services.SymbolLookupError) as e:
        services.add_item(store, "ASML.AS", manager=manager)
    assert "nu pot verifica" in str(e.value) and "negăsit" not in str(e.value)
    assert store.list_items() == []


def test_history_lists_only_successfully_analyzed_items(env) -> None:  # type: ignore[no-untyped-def]
    store, manager, _, paths = env
    a = services.add_item(store, "SAP.DE", manager=manager)
    store.add_item("GHOST.XX")  # element vechi, adăugat fără verificare (înainte de misiunea 5)
    assert services.analyzed_items(store) == []
    services.analyze_item(store, a, manager, paths, FAST)
    assert [i.id for i in services.analyzed_items(store)] == [a.id]


def test_items_without_data_are_found_and_deleted_only_on_request(env) -> None:  # type: ignore[no-untyped-def]
    store, manager, _, _ = env
    good = services.add_item(store, "SAP.DE", manager=manager)
    ghost = store.add_item("GHOST.XX")
    found = services.items_without_data(store, manager)
    assert [i.id for i in found] == [ghost.id]
    assert {i.id for i in store.list_items()} == {good.id, ghost.id}  # găsirea nu șterge nimic
    assert services.delete_items(store, [i.id for i in found]) == 1
    assert [i.id for i in store.list_items()] == [good.id]


def test_chart_search_reports_not_found_with_formats(tmp_path: Path) -> None:
    from controller import AnalysisController
    from main import ChartApp
    from risk_engine import RiskEngineConfig
    from test_app import FakeChart

    provider = Provider()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [provider])
    ctl = AnalysisController(dm, RiskEngineConfig(mc_paths=100, seed=1), lookback_bars=120)
    chart = FakeChart()
    app = ChartApp(ctl, chart)
    app.setup("SAP.DE")
    chart.events.search.handler(chart, "nope.xx")
    status = chart.topbar["status"].text
    assert ctl.symbol == "SAP.DE" and status.startswith("instrument negăsit: NOPE.XX") and "MC.PA" in status
    provider.offline = True
    chart.events.search.handler(chart, "ASML.AS")
    assert "negăsit" not in chart.topbar["status"].text and "Eroare" in chart.topbar["status"].text
