"""Misiunea 38 (E7): scanarea / „Comparare” verifică nivelurile absolute cu scara din rândul brokerului, ca „Analiză”.

În profilul ``example`` VOD.L (acțiuni) are ``price_scale`` 0,01: nivelurile se scriu în lire. Scanarea le citea cu scara
configurației de bază: lirele erau „Sărite”, pencele acceptate, iar un stop dat singur în lire dădea P(stop) 0 fără nicio notă.
"""
from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import scan
import services
import simulation
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from instrument import InstrumentConfig
from store import Store

ROOT = Path(__file__).resolve().parents[1]
PRICES = {"VOD.L": 120.0, "SAP.DE": 200.0, "GBPEUR=X": 1.15}


class Provider:
    name = "fals"

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        if symbol not in PRICES:
            raise SymbolNotFoundError(symbol)
        idx = pd.bdate_range("2021-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(len(symbol)).normal(0, 0.011, len(idx))))
        c = c / c[-1] * PRICES[symbol]
        if symbol.endswith("=X"):
            c = np.full(len(idx), PRICES[symbol])
        df = pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": c, "Volume": 1e6},
                          index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


@pytest.fixture()
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "data" / "cache"), [Provider()])
    brokers = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "r",
                              instrument_toml=tmp_path / "instrument.toml", brokers_dir=brokers)
    for s in PRICES:
        dm.load(s)
    return {"dm": dm, "paths": paths, "store": Store(tmp_path / "data" / "w.sqlite"), "tmp": tmp_path}


def _params(**kw: Any) -> services.AnalysisParams:
    base = dataclasses.replace(services.AnalysisParams(), broker="example", capital=10_000.0, n_paths=400,
                               models=("gbm", "bootstrap"), horizons="3m,1y", focus="1y", replay=False, sensitivity=False,
                               compare_shares=False, journal=False, broker_max_age_days=100000)
    return dataclasses.replace(base, **kw)


def _item(w: dict[str, Any], symbol: str, kind: str, target: float | None, stop: float | None, entry: float | None = None,
          mode: str = "market") -> Any:
    added = w["store"].add_item(symbol, kind, entry=entry, target=target, stop=stop, entry_mode=mode)
    return added if hasattr(added, "symbol") else w["store"].get_item(added)


def _compare(w: dict[str, Any], item: Any, configs: dict[str, InstrumentConfig] | None = None,
             params: services.AnalysisParams | None = None, overrides: Any = None) -> Any:
    out = services.compare_items([item], w["dm"], params or _params(), configs or {}, paths=w["paths"], overrides=overrides)
    return out


def _analysis(w: dict[str, Any], item: Any, cfg: InstrumentConfig | None = None, **kw: Any) -> Any:
    return services.analyze_item(w["store"], item, w["dm"], w["paths"], _params(), cfg, **kw)


CASES = {
    "la_piata": dict(target=1.40, stop=1.13),
    "limita": dict(target=1.40, stop=1.13, entry=1.18, mode="limit"),
    "doar_stop": dict(target=None, stop=1.13),
    "doar_tinta": dict(target=1.40, stop=None),
}


def _median(result: Any, attr: str) -> float:
    return float(np.median([getattr(m.horizons["1y"], attr) for m in result.simulation.models.values()]))


@pytest.mark.parametrize("case", list(CASES))
def test_the_compare_row_equals_the_analysis_with_the_scale_of_the_broker_row(world: dict[str, Any], case: str,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline

    plans: list[Any] = []
    original = pipeline.InstrumentRun

    class Recording(original):  # type: ignore[valid-type,misc]
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            plans.append(self)

    item = _item(world, "VOD.L", "shares", **CASES[case])
    monkeypatch.setattr(scan, "InstrumentRun", Recording)
    compared = _compare(world, item)
    assert not compared.skipped, [str(r) for _, r in compared.skipped]
    row = compared.rows[0][1]
    analysis = _analysis(world, item)
    result, s = analysis.result, analysis.summary
    for attr, name in (("prob_target", "prob_hit_target"), ("prob_stop", "prob_hit_stop"),
                       ("prob_target_first", "prob_target_first")):
        got = getattr(row, attr)
        if getattr(result.simulation.models["gbm"].horizons["1y"], name) is None:
            assert got is None
        else:
            assert got == pytest.approx(_median(result, name), rel=1e-9), attr
    if CASES[case]["stop"] is not None:  # fără stop, acțiunile n-au cifre nete în „Analiză” (fără alocare)
        assert row.ev_r == pytest.approx(s["ev_r"], rel=1e-9)
        assert row.net_median == pytest.approx(s["net_median"], rel=1e-9)
        plan, theirs = plans[0].plan, result.execution.plan
        for field in ("spot", "units", "capital", "fx_rate", "target_ratio", "stop_ratio"):
            assert float(getattr(plan, field) or 0) == pytest.approx(float(getattr(theirs, field) or 0), rel=1e-9), field
        assert row.prob_stop > 0.3  # nu 0: stopul în lire era citit în pence


def test_pence_levels_are_refused_by_both(world: dict[str, Any]) -> None:
    item = _item(world, "VOD.L", "shares", 140.0, 113.0)
    with pytest.raises(Exception) as err:
        _analysis(world, item)
    assert "113" in str(err.value)
    compared = _compare(world, item)
    assert not compared.rows and len(compared.skipped) == 1 and "113" in str(compared.skipped[0][1])


def test_the_scan_csv_levels_use_the_row_scale_and_the_report_gets_them(world: dict[str, Any],
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    from broker import load_broker

    settings = scan.ScanSettings(n_paths=300, horizons={"1y": 1.0}, models=("gbm",), capital=10_000.0,
                                 broker=load_broker("example", world["paths"].brokers_dir),
                                 instrument=InstrumentConfig("shares"))
    row = scan.analyze_scan_item(scan.ScanItem("VOD.L", "VOD.L", "VOD.L", stop=1.13), world["dm"], settings)
    assert isinstance(row, scan.ScanRow), row
    assert row.stop_level == pytest.approx(113.0) and row.prob_stop > 0.3
    # nivelul din CSV împreună cu unul relativ (înainte: „stop trebuie să fie sub țintă”)
    mixed = dataclasses.replace(settings, stop_pct=0.0583)
    row = scan.analyze_scan_item(scan.ScanItem("VOD.L", "VOD.L", "VOD.L", target=1.40), world["dm"], mixed)
    assert isinstance(row, scan.ScanRow), row
    assert row.target_level == pytest.approx(140.0) and row.stop_level == pytest.approx(120.0 * (1 - 0.0583))


# --- neschimbate (martori) ---
@pytest.mark.parametrize("what", ["procente", "fara_niveluri", "fara_profil", "manual", "sap"])
def test_other_rows_are_unchanged(world: dict[str, Any], what: str) -> None:
    """Rândul din „Comparare” / scanare = analiza, ca înainte, acolo unde scara rândului nu intervine."""
    from broker import load_broker

    if what == "sap":
        item = _item(world, "SAP.DE", "shares", 230.0, 186.0)
        row = _compare(world, item).rows
        assert len(row) == 1
        return
    if what in ("fara_profil", "manual"):
        scale, levels = (0.01, (1.40, 1.13)) if what == "fara_profil" else (1.0, (140.0, 113.0))
        cfg = InstrumentConfig("shares", price_scale=scale, spread_pct=0.001)
        item = _item(world, "VOD.L", "shares", *levels)
        params = _params(broker="" if what == "fara_profil" else "example")
        compared = services.compare_items([item], world["dm"], params, {"shares": cfg}, paths=world["paths"])
        assert len(compared.rows) == (1 if what == "fara_profil" or cfg.price_scale == 1.0 else 0)
        return
    settings = scan.ScanSettings(n_paths=300, horizons={"1y": 1.0}, models=("gbm",),
                                 broker=load_broker("example", world["paths"].brokers_dir),
                                 instrument=InstrumentConfig("shares"),
                                 **({"target_pct": 0.1667, "stop_pct": 0.0583} if what == "procente" else {}))
    row = scan.analyze_scan_item(scan.ScanItem("VOD.L", "VOD.L", "VOD.L"), world["dm"], settings)
    assert isinstance(row, scan.ScanRow)
    if what == "procente":
        assert row.stop_level == pytest.approx(120.0 * (1 - 0.0583))


# --- aplicația: aceeași scară ca „Analiză” ---
def test_the_list_and_its_warning_use_the_row_scale(world: dict[str, Any]) -> None:
    import i18n

    item = _item(world, "VOD.L", "shares", 1.40, 1.13)
    scale_for = services.scale_lookup(_params(), world["paths"], {})
    assert scale_for("VOD.L", "shares") == pytest.approx(0.01) and scale_for("VOD.L", "cfd") == 1.0
    assert scale_for("SAP.DE", "shares") == 1.0
    frame = services.list_frame([item], world["dm"], {}, scale_for=scale_for)
    assert float(frame[i18n.t("col.last_price")].iloc[0]) == pytest.approx(1.20)
    assert float(frame[i18n.t("col.to_target")].iloc[0]) == pytest.approx(100 * (1.40 / 1.20 - 1), abs=0.01)
    assert services.level_warnings(item, world["dm"], {}, scale_for) == []
    wrong = _item(world, "VOD.L", "shares", 140.0, 113.0)
    assert services.level_warnings(wrong, world["dm"], {}, scale_for)


def test_a_manual_scale_has_priority_and_no_profile_uses_the_base(world: dict[str, Any]) -> None:
    configs = {"shares": InstrumentConfig("shares", price_scale=0.5, spread_pct=0.001)}
    assert services.scale_lookup(_params(), world["paths"], configs)("VOD.L", "shares") == 0.5
    assert services.scale_lookup(_params(broker=""), world["paths"], configs)("VOD.L", "shares") == 0.5
    assert services.scale_lookup(_params(broker="nu_exista"), world["paths"], {})("VOD.L", "shares") == 1.0


@pytest.mark.parametrize("what", ["rand", "manual", "cfd", "sap"])
def test_the_list_and_compare_show_the_same_last_price(world: dict[str, Any], what: str) -> None:
    """Revizuirea globală: „Lista” arăta 1,20 (lire), „Comparare” 120,00 (pence) pentru același element."""
    import i18n

    symbol, kind, price = {"rand": ("VOD.L", "shares", 1.20), "manual": ("VOD.L", "shares", 1.20),
                           "cfd": ("VOD.L", "cfd", 120.0), "sap": ("SAP.DE", "shares", 200.0)}[what]
    configs = {"shares": InstrumentConfig("shares", price_scale=0.01, spread_pct=0.001)} if what == "manual" else {}
    params = _params(broker="" if what == "manual" else "example")
    item = _item(world, symbol, kind, None, None)
    result = _compare(world, item, configs, params)
    col = i18n.t("col.last_price")
    shown = float(services.compare_frame(result)[col].iloc[0])
    listed = float(services.list_frame([item], world["dm"], configs,
                                       scale_for=services.scale_lookup(params, world["paths"], configs))[col].iloc[0])
    assert shown == pytest.approx(listed) == pytest.approx(price)
    assert result.rows[0][1].price == pytest.approx({"rand": 120.0, "manual": 120.0}.get(what, price))  # scanarea: neschimbat


@pytest.mark.parametrize("descending", [False, True])
def test_compare_sorted_by_price_follows_the_shown_column(world: dict[str, Any], descending: bool) -> None:
    """Runda 3: coloana „Ultimul preț” era în lire, dar ordinea rămăsese după pence."""
    import i18n

    items = [_item(world, "SAP.DE", "shares", None, None), _item(world, "VOD.L", "shares", None, None),
             _item(world, "VOD.L", "cfd", None, None)]
    result = services.compare_items(items, world["dm"], _params(), {}, "price", descending, paths=world["paths"])
    shown = list(services.compare_frame(result)[i18n.t("col.last_price")])
    assert len(shown) == 3 and shown == sorted(shown, reverse=descending), shown
    assert {r.symbol: r.price for _, r in result.rows}["VOD.L"] == pytest.approx(120.0)  # rândul rămâne în unitatea datelor


def test_a_failed_read_of_the_profile_is_not_remembered(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Revizuirea E7: un fișier blocat o clipă (aceeași amprentă) lăsa lista cu scara de bază cât rula aplicația."""
    from broker import BrokerError

    calls: list[str] = []
    original = services.load_broker

    def flaky(name: str, *a: Any, **k: Any) -> Any:
        calls.append(name)
        if len(calls) == 1:
            raise BrokerError(name, ["blocat"])
        return original(name, *a, **k)

    monkeypatch.setattr(services, "_SCALED_PROFILES", {})
    monkeypatch.setattr(services, "load_broker", flaky)
    assert services.scale_lookup(_params(), world["paths"], {})("VOD.L", "shares") == 1.0  # acum nu se poate citi
    assert services.scale_lookup(_params(), world["paths"], {})("VOD.L", "shares") == pytest.approx(0.01)
    n = len(calls)
    assert services.scale_lookup(_params(), world["paths"], {})("VOD.L", "shares") == pytest.approx(0.01)
    assert len(calls) == n  # o citire reușită se păstrează cât fișierele nu se schimbă
