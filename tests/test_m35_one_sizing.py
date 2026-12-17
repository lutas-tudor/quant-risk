"""Misiunea 35, E6 (C1, C2, A4, A5 din auditul M34): un singur drum de dimensionare și de costuri.

- C1: scanarea cu stop nu dimensiona după risc (``allocation=1.0`` = tot capitalul): 99 de unități față de 20 în analiză.
- C2: ``--notional`` / ``--margin`` lângă ``--stop`` erau ignorate fără avertisment (ajutorul le spune prioritare).
- A4: „Comparare” pierdea răspunsul „Da, am depășit plafonul” (``broker_overrides`` fără profil) și pragurile de marjă
  generice din Setări.
- A5: „Comparare” pornea de la prețul de acum, ignorând intrarea / ordinul limită al elementului.

Prețuri sintetice, profilul EXEMPLU copiat (valori fictive), profilul neutru „generic”; fără rețea."""

from __future__ import annotations

import dataclasses
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import alerts
import i18n
import pipeline
import scan
import services
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from instrument import NOMINAL_CAPITAL, InstrumentConfig
from scan import ScanItem, ScanSettings, Skipped, analyze_scan_item
from sizing import TradeLevels
from store import Store

ROOT = Path(__file__).resolve().parents[1]
PRICES = {"SAP.DE": 200.0, "ZZQA.DE": 80.0, "ZZQB.DE": 40.0}


class Provider:
    name = "fals"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        if symbol not in PRICES:
            raise SymbolNotFoundError(symbol)
        idx = pd.bdate_range("2020-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(len(symbol)).normal(0, 0.011, len(idx))))
        c = c / c[-1] * PRICES[symbol]
        df = pd.DataFrame({"Open": c, "High": c * 1.005, "Low": c * 0.995, "Close": c, "Adj Close": c,
                           "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


@pytest.fixture()
def dm(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])


@pytest.fixture()
def runs(monkeypatch: pytest.MonkeyPatch) -> list:
    """Fiecare ``InstrumentRun`` construit de scanare (deci și de „Comparare”), cu planul lui după simulare."""
    seen: list = []

    class Recording(pipeline.InstrumentRun):
        def __init__(self, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
            super().__init__(*args, **kwargs)
            seen.append(self)

    monkeypatch.setattr(scan, "InstrumentRun", Recording)
    return seen


def _last(dm: DataManager, symbol: str) -> float:
    return float(dm.load(symbol).frame["Adj Close"].iloc[-1])


SHARES = InstrumentConfig("shares", spread_pct=0.002, commission_pct=0.001, commission_min_eur=2.0)


# --------------------------------------------------------------------------- #
# C1 — scanarea cu stop: după risc, ca analiza
# --------------------------------------------------------------------------- #
def test_scan_with_a_stop_sizes_by_risk_like_the_analysis(dm: DataManager, runs: list) -> None:
    settings = ScanSettings(horizons={"1y": 1.0}, focus="1y", n_paths=200, instrument=SHARES,
                            target_pct=0.15, stop_pct=0.05)
    row = analyze_scan_item(ScanItem("SAP.DE", "SAP.DE", "SAP.DE", ("SAP.DE",)), dm, settings)
    assert not isinstance(row, Skipped), row
    plan = runs[-1].plan
    s0 = plan.spot
    expected = pipeline.executable_sizing(SHARES, TradeLevels(s0, s0 * 1.15, s0 * 0.95), NOMINAL_CAPITAL, 0.01, 1.0,
                                          SHARES.lot_size)
    assert plan.sizing_basis == "risk" and plan.units == expected.shares  # înainte: „explicit”, ~capital / preț
    assert plan.units * (s0 - s0 * 0.95) <= 0.01 * NOMINAL_CAPITAL + 1e-9


def test_scan_without_a_stop_keeps_the_whole_example_account(dm: DataManager, runs: list) -> None:
    settings = ScanSettings(horizons={"1y": 1.0}, focus="1y", n_paths=200, instrument=SHARES, target_pct=0.15)
    analyze_scan_item(ScanItem("SAP.DE", "SAP.DE", "SAP.DE", ("SAP.DE",)), dm, settings)
    plan = runs[-1].plan
    assert plan.sizing_basis == "explicit" and plan.units * plan.spot > 0.9 * NOMINAL_CAPITAL  # neschimbat


# --------------------------------------------------------------------------- #
# C2 — expunerea dată explicit, lângă un stop
# --------------------------------------------------------------------------- #
def _analysis(dm: DataManager, tmp_path: Path, **kw):  # type: ignore[no-untyped-def]
    s0 = _last(dm, "SAP.DE")
    sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=200, seed=3)
    with i18n.using("ro"):
        return pipeline.run_full_analysis("SAP.DE", dm, levels=TradeLevels(None, s0 * 1.15, s0 * 0.95),
                                          capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                                          out_dir=tmp_path / "o", copy_prompt=False, sensitivity=False, replay=False,
                                          instrument=SHARES, archive=False, **kw), s0


def test_an_explicit_notional_next_to_a_stop_has_priority(dm: DataManager, tmp_path: Path) -> None:
    res, s0 = _analysis(dm, tmp_path, notional=5000.0)
    plan = res.execution.plan
    assert plan.sizing_basis == "explicit"  # înainte: „risk” (expunerea ignorată)
    assert plan.units == math.floor(5000.0 / s0) and res.sizing.shares == plan.units
    risk = plan.units * (s0 - s0 * 0.95)
    assert res.sizing.risk_amount == pytest.approx(risk) and res.sizing.risk_fraction_actual == pytest.approx(risk / 1e4)
    a = res.alerts.get("explicit_over_budget")  # 2,5% din capital > bugetul de 1%
    assert a is not None and a.severity == alerts.MISLEADS
    html = res.html_path.read_text(encoding="utf-8")
    assert "expunerea dată de tine" in html and "risc la stop 1,00%" not in html


def test_an_explicit_notional_within_the_budget_has_no_warning(dm: DataManager, tmp_path: Path) -> None:
    res, _ = _analysis(dm, tmp_path, notional=1500.0)  # 0,75% din capital la stop
    assert res.execution.plan.sizing_basis == "explicit" and res.alerts.get("explicit_over_budget") is None


def test_without_an_explicit_exposure_the_analysis_still_sizes_by_risk(dm: DataManager, tmp_path: Path) -> None:
    res, s0 = _analysis(dm, tmp_path)
    plan = res.execution.plan
    expected = pipeline.executable_sizing(SHARES, TradeLevels(s0, s0 * 1.15, s0 * 0.95), 10_000.0, 0.01, 1.0,
                                          SHARES.lot_size)
    assert plan.sizing_basis == "risk" and plan.units == expected.shares


def test_the_cli_help_says_what_the_exposure_does() -> None:
    import analyze

    with i18n.using("ro"):
        text = analyze.build_parser().format_help()
    flat = " ".join(text.split())
    assert "--notional" in flat and "riscul efectiv" in flat


# --------------------------------------------------------------------------- #
# A4 / A5 — „Comparare”: același profil, răspunsul la plafon, pragurile generice, intrarea și modul
# --------------------------------------------------------------------------- #
def _paths(tmp_path: Path, generic: bool = False) -> services.AppPaths:
    brokers = tmp_path / "brokers"
    if not (brokers / "example").is_dir():
        shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                              instrument_toml=tmp_path / "instrument.toml", brokers_dir=brokers)
    if generic:
        services.ensure_generic_profile(paths, "EUR")
    return paths


def _items(store: Store, dm: DataManager) -> list:
    p = {s: _last(dm, s) for s in PRICES}
    return [services.add_item(store, "SAP.DE", "shares", None, p["SAP.DE"] * 1.15, p["SAP.DE"] * 0.95, "", "now",
                              entry_mode="market"),
            services.add_item(store, "ZZQA.DE", "cfd", None, p["ZZQA.DE"] * 1.2, p["ZZQA.DE"] * 0.93, "", "now",
                              entry_mode="market"),
            services.add_item(store, "ZZQB.DE", "shares", round(p["ZZQB.DE"] * 0.97, 2), p["ZZQB.DE"] * 1.2,
                              p["ZZQB.DE"] * 0.9, "", "now", entry_mode="limit")]


def test_comparare_resolves_costs_like_the_analysis(dm: DataManager, tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[tuple[str, ScanSettings]] = []

    def capture(item, manager, settings, force_refresh=False):  # type: ignore[no-untyped-def]
        captured.append((item.symbol, settings))
        return Skipped(item.symbol, "capturat")

    monkeypatch.setattr(services, "analyze_scan_item", capture)
    store = Store(tmp_path / "w.sqlite")
    items = _items(store, dm)
    for name, generic in (("example", False), ("generic", True)):
        paths = _paths(tmp_path, generic)
        params = dataclasses.replace(services.AnalysisParams(), broker=name, turnover_mode="yes", capital=10_000.0,
                                     n_paths=200, horizons="1y", focus="1y", margin_closeout_generic=0.3,
                                     margin_warning_generic=0.9)
        captured.clear()
        services.compare_items(items, dm, params, {}, paths=paths)
        for item, (symbol, settings) in zip(items, captured):
            cfg = InstrumentConfig(item.instrument_kind)
            mine, _ = settings.instrument_for(symbol)
            ref = services.resolve_costs(symbol, item.instrument_kind, cfg, params, paths)
            assert mine == ref.config, (name, symbol)  # înainte: rulajul „Da” pierdut, pragurile generice ignorate


def test_comparare_and_the_analysis_size_the_same_position(dm: DataManager, tmp_path: Path, runs: list) -> None:
    """Echivalența: unitățile, prețul de start (deci valoarea), riscul la stop și costurile (configurația) ale fiecărui
    rând din „Comparare” = ale analizei individuale a aceluiași element (aceiași parametri, același profil)."""
    store = Store(tmp_path / "w.sqlite")
    items = _items(store, dm)
    paths = _paths(tmp_path)
    params = dataclasses.replace(services.AnalysisParams(), broker="example", turnover_mode="yes", capital=10_000.0,
                                 n_paths=200, horizons="1y", focus="1y", replay=False, sensitivity=False,
                                 compare_shares=False, journal=False)
    with i18n.using("ro"):
        services.compare_items(items, dm, params, {}, paths=paths)
    plans = {r.plan.spot: r.plan for r in runs if r.plan is not None}
    assert len(plans) == len(items)
    for item in items:
        with i18n.using("ro"):
            a = services.analyze_item(store, item, dm, paths, params)
        ref = a.result.execution.plan
        mine = plans[ref.spot]  # A5: același preț de start (la ordinul limită = intrarea)
        assert (mine.units, mine.spot, mine.stop_ratio, mine.capital) == (ref.units, ref.spot, ref.stop_ratio,
                                                                       ref.capital), item.symbol
        assert mine.instrument == ref.instrument, item.symbol  # aceleași costuri
        assert mine.sizing_basis == ref.sizing_basis == "risk"


def test_a_limit_item_in_comparare_starts_from_its_entry(dm: DataManager, tmp_path: Path, runs: list) -> None:
    store = Store(tmp_path / "w.sqlite")
    item = _items(store, dm)[2]  # ordin limită sub prețul de acum
    params = dataclasses.replace(services.AnalysisParams(), capital=10_000.0, n_paths=200, horizons="1y", focus="1y")
    with i18n.using("ro"):
        res = services.compare_items([item], dm, params, {"shares": SHARES})
    assert res.rows, res.skipped
    assert runs[-1].plan.spot == pytest.approx(item.entry)  # înainte: ultima închidere


def test_the_over_budget_warning_compares_the_shown_percentages() -> None:
    """Revizuirea M35: 1,003% din capital se afișează „1,00%” — nu „peste bugetul de 1%”."""
    levels = TradeLevels(100.0, None, 90.0)  # 10 pe unitate la stop; expunerea ~1.000, mult sub capital
    assert not pipeline.explicit_sizing(SHARES, levels, 10_000.0, 1003.0, 0.01, 1.0, 0.01).warnings  # 1,003%
    warned = pipeline.explicit_sizing(SHARES, levels, 10_000.0, 1006.0, 0.01, 1.0, 0.01).warnings  # 1,006% → 1,01%
    assert any(alerts.classify(w)[0] == "explicit_over_budget" for w in warned)


def test_plain_words_say_the_exposure_was_capped_not_the_risk(dm: DataManager, tmp_path: Path) -> None:
    res, _ = _analysis(dm, tmp_path, notional=50_000.0)  # mai mult decât capitalul de 10.000
    assert res.alerts.get("capital_limited") is not None
    with i18n.using("ro"):
        texts = [str(x) for x in res.plain_summary.sentences]
        assert str(i18n.t("plain.capital_limited")) not in texts
