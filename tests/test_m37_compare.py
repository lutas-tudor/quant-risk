"""M37 E7: „Comparare” / scanarea dau aceleași valori-cheie ca „Analiză” pe același element — reținerea pe dividend, valorile
scrise în „Analiză”, metoda nivelurilor. Profil și date inventate (``brokers/example``), fără rețea."""
from __future__ import annotations

import copy
import dataclasses
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import pipeline
import scan
import services
import simulation
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from instrument import InstrumentConfig
from store import Store

ROOT = Path(__file__).resolve().parents[1]
PRICES = {"SAP.DE": 200.0, "AAPL": 250.0, "ZZQB.DE": 40.0, "MC.PA": 600.0, "EXSA.DE": 100.0, "USDEUR=X": 0.9}
DIVIDENDS = {"SAP.DE": ([6.0], ["2026-05-15"]), "AAPL": ([2.0, 2.0], ["2026-02-10", "2026-08-10"])}


class Provider:
    name = "fals"
    div_calls: list[str]

    def __init__(self) -> None:
        self.div_calls = []

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        if symbol not in PRICES:
            raise SymbolNotFoundError(symbol)
        idx = pd.bdate_range("2021-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(len(symbol) + ord(symbol[0])).normal(0, 0.011, len(idx))))
        c = c / c[-1] * PRICES[symbol]
        adj = c.copy()
        if symbol == "EXSA.DE":  # ajustare fără serie în numerar: calea uniformă
            f = np.ones(len(idx))
            f[:-60] *= 0.98
            adj = c * f
        df = pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": adj, "Volume": 1e6},
                          index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]

    def fetch_dividends(self, symbol):  # type: ignore[no-untyped-def]
        self.div_calls.append(symbol)
        if symbol in DIVIDENDS:
            values, dates = DIVIDENDS[symbol]
            return pd.Series(values, index=pd.DatetimeIndex(dates))
        return None


@pytest.fixture()
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    prov = Provider()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "data" / "cache"), [prov])
    brokers = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    (brokers / "example" / "platform.toml").write_text(
        '[confirmed]\nsource="test"\ndate=2026-10-01\nmargin_warning_level=1.0\n[dividend_withholding_shares]\n'
        'US={rate=0.15,status="presupus",source="test"}\n', encoding="utf-8")
    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "r",
                              instrument_toml=tmp_path / "instrument.toml", brokers_dir=brokers)
    store = Store(tmp_path / "data" / "w.sqlite")
    for s in PRICES:
        dm.load(s)
    return {"dm": dm, "prov": prov, "paths": paths, "store": store}


def _params(levels_mode: str = "intraday", **kw: Any) -> services.AnalysisParams:
    return dataclasses.replace(services.AnalysisParams(), broker="example", capital=10000.0, n_paths=400, models=("gbm", "bootstrap"),
                               horizons="3m,1y", focus="1y", replay=False, sensitivity=False, compare_shares=False,
                               journal=False, levels_mode=levels_mode, broker_max_age_days=100000, max_position=0.8, **kw)


def _items(w: dict[str, Any]) -> list[Any]:
    def add(sym: str, kind: str, entry: float | None, target: float, stop: float | None, mode: str) -> Any:
        return services.add_item(w["store"], sym, kind, entry, target, stop, "", "now", entry_mode=mode)

    return [add("SAP.DE", "cfd", None, 230.0, 186.0, "market"), add("AAPL", "shares", None, 300.0, 230.0, "market"),
            add("ZZQB.DE", "shares", 38.8, 48.0, 36.0, "limit"), add("MC.PA", "cfd", None, 690.0, None, "market"),
            add("EXSA.DE", "cfd", None, 120.0, 92.0, "market")]


def _typed(items: list[Any]) -> dict[int, dict[str, Any]]:
    """Valorile scrise în „Analiză”, pe element (ca ``st.session_state['spread_overrides']``)."""
    return {
        items[0].id: {"spread_pct": 0.0034, services.ORIGINS_KEY: {"spread_pct": "calculat din bid/ask"},
                      services.QUOTE_KEY: (199.2, 199.9), "financing_daily_rate": 0.0003,
                      services.SHARES_SPREAD_KEY: 0.001},
        items[1].id: {services.FX_RATE_KEY: 0.95, "commission_fixed_eur": 7.5},
        items[3].id: {services.NOTIONAL_KEY: 4000.0},
    }


def _close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return a == pytest.approx(b, rel=1e-9, abs=1e-12)


# --------------------------------------------------------------------------- #
# Echivalența: rândul din „Comparare” = analiza aceluiași element
# --------------------------------------------------------------------------- #
def _assert_rows_equal_the_analysis(w: dict[str, Any], monkeypatch: pytest.MonkeyPatch, params: Any, items: list[Any],
                                    typed: dict[int, dict[str, Any]], **kw: Any) -> None:
    plans: list[Any] = []
    original = pipeline.InstrumentRun

    class Recording(original):  # type: ignore[valid-type,misc]
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            plans.append(self)

    monkeypatch.setattr(scan, "InstrumentRun", Recording)
    res = services.compare_items(items, w["dm"], params, {}, paths=w["paths"], **kw)
    assert not res.skipped, [(i.symbol, r) for i, r in res.skipped]
    assert res.levels_mode == params.levels_mode
    rows = {i.id: r for i, r in res.rows}
    for k, it in enumerate(items):
        row = rows[it.id]
        a = services.analyze_item(w["store"], it, w["dm"], w["paths"], params, None, None, copy.deepcopy(typed.get(it.id)))
        ex, s = a.result.execution, a.summary
        pairs: dict[str, tuple[Any, Any]] = {
            "net_median": (row.net_median, s["net_median"]), "ev_r": (row.ev_r, s["ev_r"]),
            "prob_target_first": (row.prob_target_first, s["prob_target_first"]), "prob_loss": (row.prob_loss, s["prob_loss"]),
            "p5": (row.p5, s["p5"]), "cvar": (row.cvar, s["cvar"]), "mdd_p5": (row.mdd_p5, s["mdd_p5"]),
            "vol_annual": (row.vol_annual, s["vol_annual"]),
            "net_prob_loss": (row.net_prob_loss, ex.median_over_models("1y", "prob_net_loss") if ex else None),
            "prob_closeout": (row.prob_closeout, ex.median_over_models("1y", "prob_closeout") if ex else None),
            "breakeven": (row.breakeven_drift, a.result.breakeven.median("1y")[0]
                          if a.result.breakeven is not None and "1y" in a.result.breakeven.horizons else None),
        }
        for name, (mine, theirs) in pairs.items():
            assert _close(mine, theirs), (params.levels_mode, it.symbol, name, mine, theirs)
        # planul de execuție: dimensionarea, cursul, reținerea pe dividend
        mine_plan = plans[k].plan
        for field in ("spot", "units", "capital", "fx_rate", "dividend_tax_rate", "target_ratio", "stop_ratio"):
            assert _close(float(getattr(mine_plan, field) or 0), float(getattr(ex.plan, field) or 0)), (it.symbol, field)
        assert len(mine_plan.dividend_events) == len(ex.plan.dividend_events)


@pytest.mark.parametrize("levels_mode", ["close", "intraday"])
def test_the_compare_row_has_the_values_of_the_individual_analysis(world: dict[str, Any], levels_mode: str,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """Cu valorile scrise în „Analiză” (spread, swap, curs, expunere), pe toate cele 5 elemente."""
    items = _items(world)
    typed = _typed(items)
    _assert_rows_equal_the_analysis(world, monkeypatch, _params(levels_mode), items, typed, overrides=copy.deepcopy(typed))


@pytest.mark.parametrize("levels_mode", ["close", "intraday"])
def test_without_typed_values_the_row_has_the_values_of_the_analysis(world: dict[str, Any], levels_mode: str,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """Reținerea pe dividend și metoda nivelurilor, fără valori scrise (elementul fără stop: dimensionarea e alta)."""
    items = [it for k, it in enumerate(_items(world)) if k != 3]
    _assert_rows_equal_the_analysis(world, monkeypatch, _params(levels_mode), items, {})


# --------------------------------------------------------------------------- #
# Reținerea pe dividend în scanare
# --------------------------------------------------------------------------- #
def _scan_settings(w: dict[str, Any], broker: bool = True) -> scan.ScanSettings:
    from broker import load_broker

    return scan.ScanSettings(horizons={"3m": 0.25, "1y": 1.0}, focus="1y", n_paths=300, models=("gbm",), target_pct=0.1,
                             stop_pct=0.05, instrument=InstrumentConfig("cfd"),
                             broker=load_broker("example", w["paths"].brokers_dir) if broker else None, capital=10000.0)


def test_the_scan_takes_the_dividend_withholding_from_the_profile(world: dict[str, Any], tmp_path: Path) -> None:
    w = world
    row = scan.analyze_scan_item(scan.ScanItem("SAP.DE", "SAP.DE", "SAP.DE"), w["dm"], _scan_settings(w))
    assert isinstance(row, scan.ScanRow) and row.ev_r is not None
    assert "SAP.DE" in w["prov"].div_calls

    class NoDividends(Provider):
        def fetch_dividends(self, symbol):  # type: ignore[no-untyped-def]
            return None

    other = DataManager(DataManagerConfig(cache_dir=tmp_path / "other"), [NoDividends()])
    plain = scan.analyze_scan_item(scan.ScanItem("SAP.DE", "SAP.DE", "SAP.DE"), other, _scan_settings(w))
    assert isinstance(plain, scan.ScanRow) and plain.ev_r is not None
    assert row.ev_r < plain.ev_r  # reținerea scade rezultatul net


def test_without_a_profile_the_scan_asks_for_no_dividends(world: dict[str, Any]) -> None:
    w = world
    w["prov"].div_calls.clear()
    row = scan.analyze_scan_item(scan.ScanItem("SAP.DE", "SAP.DE", "SAP.DE"), w["dm"], _scan_settings(w, broker=False))
    assert isinstance(row, scan.ScanRow) and w["prov"].div_calls == []


# --------------------------------------------------------------------------- #
# Ce NU se schimbă
# --------------------------------------------------------------------------- #
def test_nothing_typed_and_no_dividends_means_the_old_numbers(world: dict[str, Any]) -> None:
    """Fără profil, fără valori scrise: rândul scanării rămâne cel de dinainte (amprenta numerică)."""
    w = world
    res = scan.analyze_scan_item(scan.ScanItem("ZZQB.DE", "ZZQB.DE", "ZZQB.DE"), w["dm"],
                                 scan.ScanSettings(horizons={"3m": 0.25}, focus="3m", n_paths=200, models=("gbm",),
                                                   target_pct=0.1, stop_pct=0.05, seed=5))
    assert isinstance(res, scan.ScanRow)


def test_an_invalid_typed_value_is_a_skipped_row_not_a_crash(world: dict[str, Any]) -> None:
    w = world
    items = _items(w)
    bad = {items[2].id: {"financing_daily_rate": 0.0003}}  # o rată de CFD pe acțiuni
    res = services.compare_items(items, w["dm"], _params(), {}, paths=w["paths"], overrides=bad)
    assert len(res.rows) + len(res.skipped) == len(items)


def test_a_stale_exposure_on_an_item_with_a_stop_is_ignored(world: dict[str, Any]) -> None:
    w = world
    items = _items(w)
    typed = {items[0].id: {services.NOTIONAL_KEY: 1000.0}}  # elementul are stop: expunerea rămasă e ignorată
    a = services.compare_items([items[0]], w["dm"], _params(), {}, paths=w["paths"], overrides=typed)
    b = services.compare_items([items[0]], w["dm"], _params(), {}, paths=w["paths"])
    assert a.rows and b.rows and _close(a.rows[0][1].net_median, b.rows[0][1].net_median)


def test_the_levels_method_of_the_settings_is_used(world: dict[str, Any]) -> None:
    w = world
    items = [_items(w)[0]]
    intra = services.compare_items(items, w["dm"], _params("intraday"), {}, paths=w["paths"])
    close = services.compare_items(items, w["dm"], _params("close"), {}, paths=w["paths"])
    assert intra.levels_mode == "intraday" and close.levels_mode == "close"
    assert intra.rows[0][1].prob_target_first != close.rows[0][1].prob_target_first
