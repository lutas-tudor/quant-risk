"""Misiunea 39 (E1): pragul de marjă egal cu levierul (levier 1 și 100%) sau peste el (avertizare 120% la levier 1).

Pragul e atins când N·k·r ≤ N − F (F = capital − costuri de intrare − swap − reținere, N = valoarea poziției, r = preț / preț
de start, k = 1 − prag / levier). La k = 0 nu depinde de preț, la k < 0 e o barieră de SUS; codul împărțea la k: analiza se
oprea cu „împărțire la zero”, iar scanarea dădea EV infinit și P(pierdere netă) 0. La k > 0 nimic nu se schimbă.
"""
from __future__ import annotations

import dataclasses
import html
import itertools
import math
import re
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import alerts
import i18n
import instrument
import pipeline
import scan
import services
import simulation
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from instrument import EXIT_CLOSEOUT, ExecutionPlan, InstrumentConfig, execute_paths, margin_levels, margin_lines
from sizing import TradeLevels
from store import Store

ROOT = Path(__file__).resolve().parents[1]
LEVERAGES = (1, 1.5, 2, 5, 20, 30)
LEVELS = (0.5, 0.55, 1.0, 1.2)

_rng = np.random.default_rng(39)
PATHS, STEPS = 200, 40
RATIO = np.exp(np.cumsum(_rng.normal(0, 0.02, (PATHS, STEPS)) - 0.0002, axis=1))
PREV = np.hstack([np.ones((PATHS, 1)), RATIO[:, :-1]])
U = _rng.random((PATHS, STEPS))
OPEN = PREV * np.exp(_rng.normal(0, 0.004, (PATHS, STEPS)))
LOW = np.minimum(OPEN, RATIO) * np.exp(-np.abs(_rng.normal(0, 0.006, (PATHS, STEPS))))
TOUCHES: dict[str, dict[str, Any] | None] = {
    "close": None,
    "bridge": {"target": None, "stop": None, "closeout_u": U, "var": 0.0004},
    "bar": {"target": None, "stop": None, "low": LOW, "open": OPEN},
    "bridge+levels": {"target": RATIO >= 1.1, "stop": RATIO <= 0.95, "closeout_u": U, "var": 0.0004},
    "grid": {"target": None, "stop": None, "closeout_u": U, "var": 0.0004, "close_levels": True},
}


TOUCHES["bar+levels"] = {"target": RATIO >= 1.02, "stop": LOW <= 0.98, "low": LOW, "open": OPEN, "high": np.maximum(OPEN, RATIO)}
TOUCHES["tight"] = {"target": RATIO >= 1.02, "stop": RATIO <= 0.98, "closeout_u": U, "var": 0.0004}


def plan(leverage: float, closeout: float = 0.5, warning: float | None = None, extra: float = 0.0, swap: float = 0.0,
         levels: bool = False, events: tuple[tuple[int, float], ...] = (), spread: float = 0.001) -> ExecutionPlan:
    """Poziție de 10.000 (100 × 100); capital = marja + jumătatea de spread + ``extra`` × valoarea."""
    cfg = InstrumentConfig("cfd", leverage=leverage, margin_closeout_level=closeout, financing_daily_rate=swap or None,
                           spread_pct=spread or None)
    return ExecutionPlan(instrument=cfg, capital=10_000.0 * (1 / leverage + spread / 2 + extra), units=100.0, spot=100.0,
                         target_ratio=1.1 if levels else None, stop_ratio=0.95 if levels else None, periods_per_year=252,
                         margin_warning_level=warning, dividend_events=events)


def run(p: ExecutionPlan, mode: str, ratio: np.ndarray = RATIO) -> dict[str, np.ndarray]:
    return execute_paths(ratio, p, {"H": ratio.shape[1]}, TOUCHES[mode])["H"]


# ------------------------------------------------------------------------- proprietatea
@pytest.mark.parametrize("leverage", LEVERAGES)
def test_no_combination_fails_or_gives_an_infinite_figure(leverage: float) -> None:
    """Levier × praguri × capital × swap × mod: nicio excepție, nicio cifră NaN / inf; textul nu le afișează nici el."""
    closeouts = [x for x in LEVELS if x <= 1.0]
    combos = itertools.product(closeouts, (None, *LEVELS), (0.0, 0.002, 0.3, 1.0), (0.0, 0.0003, -0.0001), (False, True))
    for closeout, warning, extra, swap, levels in combos:
        p = plan(leverage, closeout, warning, extra, swap, levels)
        where = (leverage, closeout, warning, extra, swap, levels)
        ml = margin_levels(p)
        assert ml is not None
        for x in (ml.closeout_price, ml.warning_price, ml.closeout_price_1y):
            assert x is None or (math.isfinite(x) and x > 0), where
        text = " ".join(margin_lines(p))
        assert not re.search(r"\b(inf|nan)\b", text), (where, text)
        for mode in TOUCHES:
            with np.errstate(divide="raise", invalid="raise"):
                out = run(p, mode)
            for name, arr in out.items():
                assert np.isfinite(np.asarray(arr, dtype=float)).all(), (where, mode, name)


def old_hit(touch: dict[str, Any], ratio: np.ndarray, notional: float, fixed: np.ndarray, leverage: float,
            level: float) -> tuple[np.ndarray, np.ndarray]:
    """Formula de dinainte (m39-start), pentru k > 0."""
    x = (notional - fixed) / (notional * (1.0 - level / leverage)) * np.ones_like(ratio)
    if touch.get("closeout_u") is None:
        return touch["low"] <= x, x
    log_r = np.log(ratio)
    prev = np.hstack([np.zeros((ratio.shape[0], 1)), log_r[:, :-1]])
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        b = np.log(np.maximum(x, 1e-300))
        a_d, c_d = prev - b, log_r - b
        p = np.where((a_d > 0) & (c_d > 0) & (x > 0), np.exp(-2.0 * a_d * c_d / touch["var"]), 0.0)
    return touch["closeout_u"] < p, x


@pytest.mark.parametrize("leverage", LEVERAGES)
def test_below_the_leverage_nothing_changes(leverage: float) -> None:
    """Prag sub levier (k > 0): prețurile pragurilor și atingerile sunt bit cu bit cele de dinainte — în afara pragului
    atins deja la intrare, care nu mai are un preț (misiunea 40, E2)."""
    for level, extra, swap in itertools.product((0.5, 0.55, 1.0, 1.2), (0.0, 0.002, 0.3), (0.0, 0.0003)):
        if level >= leverage:
            continue
        p = plan(leverage, min(level, 1.0) if level <= 1.0 else 0.5, level, extra, swap)
        base = p.capital - p.entry_cost
        old = (p.notional - base) / (p.units * p.fx_rate * (1.0 - level / leverage))
        at_entry = base <= level * p.notional / leverage + instrument.MARGIN_REST * p.notional  # misiunea 40 (E2)
        assert margin_levels(p).warning_price == (None if at_entry else old if old > 0 else None)
        fixed = base - p.daily_financing * p.notional * np.cumsum(PREV, axis=1)
        for mode in ("bridge", "bar"):
            got = instrument._margin_barrier_touch(TOUCHES[mode], RATIO, p.notional, fixed, leverage)(level)
            want = old_hit(TOUCHES[mode], RATIO, p.notional, fixed, leverage, level)
            assert np.array_equal(got[0], want[0]) and np.array_equal(got[1], want[1]), (leverage, level, mode)


# ------------------------------------------------------------------------- k = 0: nu depinde de preț
@pytest.mark.parametrize("mode", ["close", "bridge", "bar", "grid"])
def test_at_the_leverage_only_the_costs_reach_the_threshold(mode: str) -> None:
    """Levier 1, închidere 100%: rezerva peste valoarea poziției o consumă reținerea, în aceeași bară pe orice traiectorie;
    ieșirea e un preț al pieței (Open / închiderea anterioară / închiderea barei), niciodată infinit."""
    p = plan(1, 1.0, extra=0.01, events=((10, 0.6), (20, 0.6)))  # rezerva 100 EUR; 60 + 60 EUR reținuți
    out = run(p, mode)
    assert (out["exit_code"] == EXIT_CLOSEOUT).all()
    assert (out["bars_held"] == 20).all()
    want = {"close": RATIO[:, 19], "bridge": PREV[:, 19], "grid": PREV[:, 19], "bar": OPEN[:, 19]}[mode]
    np.testing.assert_allclose(out["exit_ratio"], want, rtol=0, atol=1e-12)
    quiet = run(plan(1, 1.0, extra=0.02, events=((10, 0.6), (20, 0.6))), mode)  # rezerva 200 EUR: neconsumată
    assert not (quiet["exit_code"] == EXIT_CLOSEOUT).any()


@pytest.mark.parametrize("mode", ["close", "bridge", "bar", "grid"])
def test_all_the_capital_in_the_position_reaches_the_threshold_at_entry(mode: str) -> None:
    """Fără rezervă pragul de 100% e atins de la intrare: închisă în prima bară, avertizată pe toate traiectoriile."""
    out = run(plan(1, 1.0, warning=1.2, extra=0.0), mode)
    assert (out["exit_code"] == EXIT_CLOSEOUT).all() and (out["bars_held"] == 1).all()
    assert out["margin_warned"].all()
    if mode in ("bridge", "grid"):
        np.testing.assert_allclose(out["exit_ratio"], 1.0)
    warned = run(plan(1, 0.5, warning=1.0, extra=0.0, swap=-0.0001), mode)  # un swap încasat nu șterge avertizarea
    assert warned["margin_warned"].all()


def test_closing_out_never_looks_better_than_holding() -> None:
    """EV-ul cu închiderea forțată nu depășește EV-ul fără ea cu mai mult decât zgomotul (fără derivă, fără costuri noi)."""
    ratio = np.exp(np.cumsum(np.random.default_rng(7).normal(-0.5 * 0.02 ** 2, 0.02, (20_000, STEPS)), axis=1))
    u = np.random.default_rng(8).random(ratio.shape)
    p = plan(1, 1.0, extra=0.01, swap=0.0004)
    for touch in (None, {"target": None, "stop": None, "closeout_u": u, "var": 0.0004}):
        closed = execute_paths(ratio, p, {"H": STEPS}, touch)["H"]["pnl"]
        held = execute_paths(ratio, dataclasses.replace(p, instrument=dataclasses.replace(
            p.instrument, margin_closeout_level=0.5)), {"H": STEPS}, touch)["H"]["pnl"]
        se = float((closed - held).std(ddof=1) / np.sqrt(len(closed)))
        # ieșirea mai devreme evită swap-ul rămas: cel mult costul lui întreg
        most = p.daily_financing * p.notional * STEPS
        assert closed.mean() - held.mean() <= most + 4 * se


# ------------------------------------------------------------------------- k < 0: barieră de sus (avertizarea)
def test_a_warning_above_the_leverage_is_reached_by_a_rise_not_by_a_fall() -> None:
    p = plan(1, 0.5, warning=1.2, extra=0.4)  # equity 1,4 N: avertizare la r ≥ 2
    falling = np.exp(np.cumsum(np.full((50, 30), -0.01), axis=1))
    touch = {"target": None, "stop": None, "low": falling * 0.99, "open": falling * 1.001}
    assert not execute_paths(falling, p, {"H": 30}, touch)["H"]["margin_warned"].any()
    rising = np.exp(np.cumsum(np.full((50, 30), 0.03), axis=1))  # trece de 2 la bara 24
    for t in (None, {"target": None, "stop": None, "low": rising * 0.99, "open": rising * 0.995}):
        out = execute_paths(rising, p, {"H": 30, "h": 20}, t)
        assert out["H"]["margin_warned"].all() and not out["h"]["margin_warned"].any()


def test_the_rise_between_two_closes_is_counted_with_the_same_bridge() -> None:
    """Bariera de sus între închideri: P = exp(−2·a·c / σ²), ca la stop, cu aceeași uniformă."""
    p = plan(1, 0.5, warning=1.2, extra=0.4)
    level = 2.0
    n = 4000
    ratio = np.full((n, 1), 1.98)
    var = 0.01
    prob = math.exp(-2 * math.log(level / 1.0) * math.log(level / 1.98) / var)
    u = (np.arange(n)[:, None] + 0.5) / n
    out = execute_paths(ratio, p, {"H": 1}, {"target": None, "stop": None, "closeout_u": u, "var": var})["H"]
    assert out["margin_warned"].mean() == pytest.approx(prob, abs=1.5 / n + 1e-9)


# ------------------------------------------------------------------------- textul spune ce fac cifrele
@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("extra,swap,word", [(0.0, 0.0, "entry"), (0.05, 0.0003, "costs"), (0.4, 0.0, "up")])
def test_the_text_says_how_the_threshold_is_reached(lang: str, extra: float, swap: float, word: str) -> None:
    warning = 1.2 if word == "up" else 1.0
    p = plan(1, 0.5, warning=warning, extra=extra, swap=swap)
    with i18n.using(lang):
        text = " ".join(margin_lines(p, with_margin=False))
        never = str(i18n.t("instrument.at.nu_poate_fi"))
        label = str(i18n.t("instrument.margin_lines.avertizarea_de_marja", p1=warning * 100, warning_price="@@")).split("@@")[0]
    expect = {"entry": {"ro": "atins deja la intrare", "en": "already reached on entry"},  # i18n: date
              "costs": {"ro": "nu depinde de preț", "en": "does not depend on the price"},  # i18n: date
              "up": {"ro": "creștere", "en": "rise"}}[word][lang]  # i18n: date
    warn_text = text[text.index(label):].split(".", 3)  # fraza avertizării
    assert expect in " ".join(warn_text).lower(), text
    assert never not in text[text.index(label):text.index(label) + len(label) + len(never)], text
    assert not re.search(r"(scădere de|fall of) -", text), text  # i18n: date
    warned = run(p, "bridge")["margin_warned"].mean()
    assert bool(warned == 1.0) == (word == "entry")


def test_the_threshold_that_no_price_reaches_has_no_price() -> None:
    ml = margin_levels(plan(1, 0.5, warning=1.0, extra=-0.1))
    assert ml.warning_price is None and ml.closeout_price is not None  # 50%: barieră de jos, ca înainte


# ------------------------------------------------------------------------- capăt la capăt
class Provider:
    name = "fals"

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        if symbol != "TST.DE":
            raise SymbolNotFoundError(symbol)
        idx = pd.bdate_range("2021-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.011, len(idx))))
        c = c / c[-1] * 100.0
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
    dm.load("TST.DE")
    return {"dm": dm, "paths": paths, "store": Store(tmp_path / "data" / "w.sqlite"), "tmp": tmp_path}


CFG = InstrumentConfig("cfd", leverage=1, margin_closeout_level=1.0, financing_daily_rate=0.0003, spread_pct=0.002)


def finite(x: Any) -> bool:
    return x is None or (math.isfinite(x) if isinstance(x, (int, float)) else True)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_whole_analysis_runs_at_leverage_one_and_100(world: dict[str, Any], lang: str) -> None:
    with i18n.using(lang):
        sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300,
                                                   models=("gbm", "bootstrap"), levels_mode="intraday")
        res = pipeline.run_full_analysis("TST.DE", world["dm"], levels=TradeLevels(None, 115.0, 92.0), capital=10_000.0,
                                         sim_config=sim_cfg, risk_config=risk_cfg, out_dir=world["tmp"] / "rep",
                                         instrument=CFG, copy_prompt=False, levels_grid=True, archive=False)
        page = res.html_path.read_text(encoding="utf-8")
        want = "nu depinde de preț" if lang == "ro" else "does not depend on the price"  # i18n: date
        assert want in page and want in res.prompt
    for by_h in res.execution.stats.values():
        for s in by_h.values():
            for f in dataclasses.fields(s):
                assert finite(getattr(s, f.name)), f.name
    body = re.sub(r"data:image[^\"']+", "", page)
    assert not re.search(r"[^a-z](inf|nan)[^a-z]", body.lower()), re.findall(r".{30}[^a-z](?:inf|nan)[^a-z].{10}", body)


def test_the_app_runs_with_the_generic_warning_of_100_percent(world: dict[str, Any]) -> None:
    """Profil fără praguri confirmate, instrument cu levier 1, avertizarea generică 100%: azi „eroare neașteptată”."""
    params = dataclasses.replace(services.AnalysisParams(), broker="", capital=10_000.0, n_paths=300, models=("gbm", "bootstrap"),
                                 horizons="3m,1y", focus="1y", replay=False, sensitivity=False, compare_shares=False,
                                 journal=False)
    services.add_item(world["store"], "TST.DE", "cfd", None, 115.0, 92.0)
    item = world["store"].list_items()[0]
    cfg = InstrumentConfig("cfd", leverage=1, spread_pct=0.002)
    a = services.analyze_item(world["store"], item, world["dm"], world["paths"],
                              dataclasses.replace(params, broker="example"), instrument=cfg)
    assert a.result.execution.plan.margin_warning_level is not None
    assert finite(a.result.execution.median_over_models("1y", "ev_eur"))


def test_the_scan_gives_finite_figures_that_do_not_look_safe(world: dict[str, Any]) -> None:
    s = scan.ScanSettings(horizons={"3m": 0.25, "1y": 1.0}, focus="1y", n_paths=400, seed=1, target_pct=0.15, stop_pct=0.07,
                          instrument=CFG, models=("gbm", "bootstrap"))
    row = scan.analyze_scan_item(scan.ScanItem("TST.DE", "TST.DE", "TST.DE", ("TST.DE",)), world["dm"], s)
    for f in dataclasses.fields(row):
        assert finite(getattr(row, f.name)), (f.name, getattr(row, f.name))
    plain = scan.analyze_scan_item(scan.ScanItem("TST.DE", "TST.DE", "TST.DE", ("TST.DE",)), world["dm"], dataclasses.replace(
        s, target_pct=None, stop_pct=None))
    for f in dataclasses.fields(plain):
        assert finite(getattr(plain, f.name)), (f.name, getattr(plain, f.name))
    assert plain.prob_closeout == 1.0 and plain.net_prob_loss > 0.3  # tot capitalul, swap: închisă, nu „0% pierdere”


# ------------------------------------------------------------------------- textele din jur
@pytest.mark.parametrize("lang,small,exit_there", [("ro", "o mișcare mică a prețului", "ieșirea e la acel preț"),  # i18n: date
                                                  ("en", "a small price move", "the exit is at that price")])
def test_the_other_texts_do_not_blame_the_price(lang: str, small: str, exit_there: str) -> None:
    from types import SimpleNamespace

    import level_modes

    with i18n.using(lang):
        # prag sub levier, neatins la intrare: textul de dinainte (misiunea 40, E2: cu nivelul de la intrare 110%)
        assert small in str(instrument.margin_use_notice(plan(5, 0.5, warning=1.0, extra=0.02)))
        for warning in (1.0, 1.2):
            text = str(instrument.margin_use_notice(plan(1, 0.5, warning=warning)))
            assert small not in text and text.startswith(str(i18n.t("alerts.match.margin_use"))), text

        def lines(p: ExecutionPlan) -> str:
            def report(value: float) -> Any:
                return SimpleNamespace(stats={"gbm": {"1y": None}}, plan=p, instrument=p.instrument,
                                       median_over_models=lambda h, name: value)
            return " ".join(str(x) for x in level_modes.closeout_lines_for(report(0.4), report(0.3), None, None, "1y", None))

        assert exit_there in lines(plan(5, 0.5))
        assert exit_there not in lines(plan(1, 1.0, extra=0.01)) and lines(plan(1, 1.0, extra=0.01))


# ------------------------------------------------------------------------- din revizuirea E1
TIGHT = ("tight", "bar+levels")


@pytest.mark.parametrize("mode", TIGHT)
def test_the_costs_come_before_the_level_of_the_same_bar(mode: str) -> None:
    """La prag = levier închiderea forțată e la ÎNCEPUTUL barei: ținta sau stopul atinse mai târziu în aceeași bară nu se numără
    (altfel P(închidere forțată) era mai mică intraday decât pe închideri și poziția închisă „câștiga” ținta)."""
    p = plan(1, 1.0, warning=1.0, extra=0.0, levels=True)
    p = dataclasses.replace(p, target_ratio=1.02, stop_ratio=0.98)
    out = run(p, mode)
    assert (out["exit_code"] == EXIT_CLOSEOUT).all() and (out["bars_held"] == 1).all() and out["margin_warned"].all()
    later = dataclasses.replace(plan(1, 1.0, warning=1.0, extra=0.005, events=((2, 0.6),), levels=True), target_ratio=1.02,
                                stop_ratio=0.98)
    out = run(later, mode)
    assert (out["bars_held"] <= 2).all() and ((out["exit_code"] == EXIT_CLOSEOUT) == (out["bars_held"] == 2)).all()
    warned = dataclasses.replace(later, instrument=dataclasses.replace(later.instrument, margin_closeout_level=0.5))
    out = run(warned, mode)  # avertizarea de la începutul barei 2 e numărată și când nivelul e atins în ea
    assert (out["margin_warned"] == (out["bars_held"] >= 2)).all() and (out["bars_held"] == 2).any()


def test_below_the_leverage_the_level_still_comes_first() -> None:
    p = dataclasses.replace(plan(5, 1.0, extra=0.005, levels=True), target_ratio=1.02, stop_ratio=0.98)
    out = run(p, "tight")
    assert ((out["exit_code"] != EXIT_CLOSEOUT) & (out["bars_held"] >= 1)).any()


def test_a_rise_inside_the_bar_is_seen_on_the_high() -> None:
    p = plan(1, 0.5, warning=1.2, extra=0.4)  # avertizare la raportul 2
    close = np.full((3, 2), 1.01)
    touch = {"target": None, "stop": None, "low": close * 0.99, "open": close, "high": np.array([[2.1, 1.1], [1.1, 2.1], [1.1, 1.1]])}
    out = execute_paths(close, p, {"H": 2, "h": 1}, touch)
    assert list(out["H"]["margin_warned"]) == [True, True, False] and list(out["h"]["margin_warned"]) == [True, False, False]


def test_the_simulation_and_the_replay_give_the_high(monkeypatch: pytest.MonkeyPatch) -> None:
    from history_replay import ReplaySetup, _touch_from_ratios

    hi = OPEN * 1.01
    touch, _, _ = _touch_from_ratios(OPEN, hi, LOW, ReplaySetup(target_pct=0.1, stop_pct=0.1, horizon_bars=20))
    assert np.array_equal(touch["high"], hi)
    exc = {"open": OPEN * 0, "low": OPEN * 0 - 0.01, "high": OPEN * 0 + 0.01}
    got = simulation.Simulator._touches(RATIO, 1.1, 0.9, 0.0004, U, U, exc)
    assert (got["high"] >= got["low"]).all()


def test_without_the_open_the_exit_is_the_previous_close() -> None:
    out = execute_paths(RATIO, plan(1, 1.0, extra=0.0), {"H": STEPS}, {"target": None, "stop": None, "low": LOW})["H"]
    assert np.isfinite(out["pnl"]).all() and (out["exit_ratio"] == 1.0).all()


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_margin_alert_names_what_really_reaches_the_threshold(lang: str) -> None:
    words = {"ro": {"old": "o mișcare mică a prețului", "entry": "atins deja la intrare", "costs": "costurile (swap-ul",  # i18n: date
                    "warn_entry": "atinsă deja la intrare", "up": "o creștere a prețului", "fall": "o scădere a prețului",  # i18n: date
                    "closed": "se închide forțat în prima bară", "closeout": "închiderea forțată", "any": "la orice preț"},  # i18n: date
             "en": {"old": "a small price move", "entry": "level is already reached on entry", "costs": "the costs (financing",
                    "warn_entry": "warning is already reached on entry", "up": "a rise in the price",
                    "fall": "a fall in the price", "closed": "force-closed in the first bar", "closeout": "the forced close-out",
                    "any": "at any price"}}[lang]
    cases = [(plan(1.2, 1.0, warning=1.2, extra=0.02), {"warn_entry", "fall", "closeout"}),  # închiderea: barieră de jos
             (plan(1.5, 1.0, warning=1.5, extra=0.02), {"warn_entry", "fall", "closeout"}),
             (plan(1.2, 1.0, extra=0.02), {"old", "closeout"}),
             (plan(5, 0.5, warning=1.0), {"warn_entry", "fall", "closeout"}),  # misiunea 40 (E2): atinsă la intrare
             (plan(5, 0.5, warning=1.0, extra=0.02), {"old", "closeout"}),
             (plan(1, 0.5, warning=1.0, extra=0.0), {"warn_entry"}),  # doar informativă: nu același text cu o închidere
             (plan(1, 0.5, warning=1.2, extra=0.1), {"warn_entry"}),  # peste levier: ține de preț, deci nu „la orice preț”
             (plan(1, 1.0, extra=0.0), {"entry", "closed", "any"}),
             (plan(1, 1.0, warning=1.2, extra=0.0), {"entry", "closed", "any"}),
             (plan(1, 1.0, warning=1.2, extra=0.01), {"warn_entry", "costs", "closeout"}),
             (plan(2, 0.5, warning=2.0, extra=0.0), {"warn_entry", "fall", "closeout"}),
             (plan(1, 1.0, extra=0.3), {"costs", "closeout"}),
             (plan(1, 0.5, warning=1.0, extra=0.3), {"costs"}),
             (plan(1, 0.5, warning=1.2, extra=0.4), {"up"}),
             (plan(1, 1.0, warning=1.2, extra=0.4), {"costs", "up", "closeout"})]
    with i18n.using(lang):
        for p, want in cases:
            text = str(instrument.margin_use_notice(p))
            got = {k for k, w in words.items() if w in text} - ({"closeout"} if "closed" in want else set())  # „… close-out level”
            assert got == want, (p.instrument.leverage, p.margin_warning_level, text)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_margin_line_says_how_long_the_reserve_lasts(lang: str) -> None:
    with i18n.using(lang):
        for extra, bars in ((0.0004, 1), (0.009, 21), (0.039, 90)):
            p = plan(1, 1.0, extra=extra, swap=0.0003)
            fin = p.daily_financing * p.notional
            n = math.ceil((p.capital - p.entry_cost - p.notional) / fin)
            assert n == bars, (extra, n)
            flat = execute_paths(np.ones((2, 120)), p, {"H": 120}, None)["H"]
            assert (flat["bars_held"] == bars).all() and (flat["exit_code"] == EXIT_CLOSEOUT).all()  # cifra simulării
            text = " ".join(margin_lines(p))
            first = "prima bară" if lang == "ro" else "first bar"  # i18n: date
            assert (first in text) if bars == 1 else (re.search(rf"\b{bars}( de)? ba", text) is not None), text
            assert "mai devreme de un an" not in text and "in under a year" not in text  # i18n: date
            for suffix in ("calculate fără swap", "computed without financing"):  # i18n: date
                assert suffix not in text
        both = " ".join(margin_lines(plan(1, 1.0, warning=1.2, extra=0.4)))
        close_part = both[both.rindex("100%"):]
        assert "fără swap" not in close_part and "without financing" not in close_part, both  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("held", ["fara", "ex", "uniform", "doar_ex"])
def test_the_number_of_bars_is_the_one_of_the_simulation(lang: str, held: str) -> None:
    """Revizuirea globală: N din text = bara închiderii forțate la preț constant (și restul de 0,01%, și reținerea pe dividend)."""
    what = {"ro": {"swap": "swap-ul", "div": "reținerea pe dividend"},  # i18n: date
            "en": {"swap": "financing", "div": "dividend withholding"}}[lang]
    events = ((10, 0.6), (50, 0.4)) if held in ("ex", "doar_ex") else ()
    seen = 0
    for swap, extra in itertools.product((0.0,) if held == "doar_ex" else (0.0001, 0.000219, 0.0003), np.linspace(0.0002, 0.03, 12)):
        p = plan(1, 1.0, extra=float(extra), swap=swap, events=events)
        if held == "uniform":
            p = dataclasses.replace(p, dividend_tax_rate=0.01)
        flat = execute_paths(np.ones((1, 252)), p, {"1y": 252}, None)["1y"]
        n = int(flat["bars_held"][0]) if flat["exit_code"][0] == EXIT_CLOSEOUT else None
        with i18n.using(lang):
            text = " ".join(margin_lines(p))
            tail = text[text.index("—"):] if "—" in text else ""
            first = "prima bară" if lang == "ro" else "first bar"  # i18n: date
        where = (swap, extra, n, tail)
        if n is None:
            assert not tail, where
            continue
        seen += 1
        assert (first in tail) if n == 1 else (re.search(rf"\b{n}( de)? ba", tail) is not None), where
        paid = [bar for bar, _ in events if bar <= n] if events else [1] if held == "uniform" else []
        assert (what["div"] in tail) is bool(paid) and (what["swap"] in tail) is (swap > 0), where
    assert seen


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("notional,kind", [(10_000.0, "entry"), (9_800.0, "costs")])
def test_in_plain_words_says_the_forced_close_out(world: dict[str, Any], lang: str, notional: float, kind: str) -> None:
    """Revizuirea globală: „Pe scurt” tăia închiderea forțată (sigură de la intrare sau din costuri) și păstra pragul."""
    with i18n.using(lang):
        sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300,
                                                   models=("gbm", "bootstrap"), levels_mode="intraday")
        res = pipeline.run_full_analysis("TST.DE", world["dm"], levels=TradeLevels(None, 115.0, 92.0), capital=10_000.0,
                                         notional=notional, sim_config=sim_cfg, risk_config=risk_cfg,
                                         out_dir=world["tmp"] / "rep",
                                         instrument=dataclasses.replace(CFG, spread_pct=0.0 if kind == "entry" else 0.0002),
                                         copy_prompt=False, archive=False, replay=False, sensitivity=False, bootstrap_check=True)
        page = html.unescape(res.html_path.read_text(encoding="utf-8"))
        said = str(i18n.t("plain.closeout", n="@@")).split("@@")[1]
    assert instrument.closeout_kind(res.execution.plan) == kind
    p = res.execution.median_over_models("1y", "prob_closeout")
    assert p > 0.5
    assert any(said in str(s) for s in res.plain_summary.sentences), res.plain_summary.ids
    assert len(res.plain_summary.sentences) <= 8
    # nicio ieșire la niveluri = niciun prag de spus; misiunea 40 (E1): nici când închiderea forțată vine înaintea stopului
    assert "breakeven" not in res.plain_summary.ids
    assert said in page
    old, at_open = {"ro": ("revenirea după scăderi", "Open-ul primelor bare"),  # i18n: date
                    "en": ("the rebound after falls", "the Open of the first sampled bars")}[lang]
    assert (old in page) is (kind != "entry") and (at_open in page) is (kind == "entry")


def test_the_warning_of_a_whole_analysis_names_the_open(world: dict[str, Any], tmp_path: Path) -> None:
    """Analiză întreagă cu gap la Open: avertismentul (nu doar „Martor GBM”) primește simularea și spune Open-ul, în raport și
    în promptul englez."""
    class Gaps(Provider):
        def fetch(self, *args: Any) -> pd.DataFrame:
            df = super().fetch(*args)
            df["Open"] = df["Close"].shift(1).fillna(df["Close"]) * np.exp(0.003)
            df["High"], df["Low"] = df[["Open", "Close"]].max(axis=1) * 1.001, df[["Open", "Close"]].min(axis=1) * 0.999
            return df

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c2"), [Gaps()])
    sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=400,
                                               models=("gbm", "bootstrap"), levels_mode="intraday")
    res = pipeline.run_full_analysis("TST.DE", dm, levels=TradeLevels(None, 115.0, 92.0), capital=10_000.0, notional=10_000.0,
                                     sim_config=sim_cfg, risk_config=risk_cfg, out_dir=world["tmp"] / "rep", prompt_lang="en",
                                     instrument=dataclasses.replace(CFG, spread_pct=0.0), copy_prompt=False, archive=False,
                                     replay=False, sensitivity=False)
    text = str(next(a.text for a in res.alerts.items if a.key == "bootstrap_bias"))
    assert "Open" in text and "revenirea după scăderi" not in text, text  # i18n: date
    assert "exits at the Open of the bar" in res.prompt and "the rebound after falls" not in res.prompt


@pytest.mark.parametrize("mode,real", [("close", True), ("intraday", False)])
def test_without_an_open_the_control_does_not_name_it(world: dict[str, Any], tmp_path: Path, mode: str, real: bool) -> None:
    """Verificarea r1: „Martor GBM” dădea Open-ul drept cauză și pe închideri, și la bootstrap-ul fără High/Low reale."""
    dm = world["dm"]
    if not real:
        class Closes(Provider):
            def fetch(self, *args: Any) -> pd.DataFrame:
                df = super().fetch(*args)
                for name in ("Open", "High", "Low"):
                    df[name] = df["Close"]
                return df
        dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c2"), [Closes()])
    sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300,
                                               models=("gbm", "bootstrap"), levels_mode=mode)
    res = pipeline.run_full_analysis("TST.DE", dm, levels=TradeLevels(None, 115.0, 92.0), capital=10_000.0, notional=10_000.0,
                                     sim_config=sim_cfg, risk_config=risk_cfg, out_dir=world["tmp"] / "rep",
                                     instrument=dataclasses.replace(CFG, spread_pct=0.0), copy_prompt=False, archive=False,
                                     replay=False, sensitivity=False, bootstrap_check=True)
    assert instrument.closeout_kind(res.execution.plan) == "entry"
    assert "revenirea după scăderi" in res.prompt and "Open-ul primelor bare" not in res.prompt  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_bootstrap_bias_names_the_open_when_every_exit_is_there(lang: str) -> None:
    from types import SimpleNamespace

    def report(p: Any, co: float, bars: float) -> Any:
        def s(gross: float, co: float, bars: float) -> Any:
            return SimpleNamespace(mean_gross=gross, gross_se=1.0, prob_closeout=co, mean_bars_held=bars)
        return SimpleNamespace(plan=p, stats={"gbm": {"1y": s(0.0, 1.0 - co, 99.0 - bars)}, "bootstrap": {"1y": s(-9.0, co, bars)}})

    def sim(mode: str = "intraday", excursion: float = 1.0) -> Any:
        return SimpleNamespace(config=SimpleNamespace(levels_mode=mode),
                               models={"bootstrap": SimpleNamespace(details={"excursion": excursion})})

    at, args = plan(1, 1.0, extra=0.0), ("1y", "zero")
    with i18n.using(lang):
        rebound = "revenirea după scăderi" if lang == "ro" else "the rebound after falls"  # i18n: date
        for p, co, bars, s, is_open in (
                (at, 1.0, 1.0, sim(), True), (plan(1, 1.0, extra=0.0002), 1.0, 2.0, sim(), True), (at, 0.99, 2.0, sim(), True),
                (at, 0.98, 1.0, sim(), False), (at, 1.0, 2.1, sim(), False), (plan(1, 1.0, extra=0.03), 1.0, 47.0, sim(), False),
                (plan(5, 0.5), 1.0, 1.0, sim(), False),
                # fără Open în simulare: pe închideri, sau bootstrap-ul pe podul brownian
                (at, 1.0, 1.0, sim("close"), False), (at, 1.0, 1.0, sim(excursion=0.0), False), (at, 1.0, 1.0, None, False)):
            text = str(pipeline.bootstrap_bias_notice(report(p, co, bars), *args, s))
            assert (rebound in text) is (not is_open) and ("Open" in text) is is_open, text
            assert text.startswith(str(i18n.t("alerts.match.bootstrap_bias")))
            assert alerts.classify(text)[0] == "bootstrap_bias"


# ------------------------------------------------------------------------- acoperirea cerută de revizuirea globală
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_price_of_a_warning_above_the_leverage(lang: str) -> None:
    p = plan(1, 0.5, warning=1.2, extra=0.4)
    assert margin_levels(p).warning_at.price == pytest.approx(200.0)
    equity = p.capital - p.entry_cost + p.notional * (2.0 - 1.0)
    assert equity == pytest.approx(1.2 * p.notional * 2.0)  # acolo equity = 120% din marja de atunci
    with i18n.using(lang):
        assert ("200,00" if lang == "ro" else "200.00") in " ".join(margin_lines(p))


@pytest.mark.parametrize("swap", [-0.0004, -0.00015])  # valori inventate (M45)
@pytest.mark.parametrize("mode", TOUCHES)
def test_reached_on_entry_stays_reached_when_the_financing_is_received(mode: str, swap: float) -> None:
    out = run(plan(1, 1.0, extra=0.0, swap=swap), mode)
    assert (out["exit_code"] == EXIT_CLOSEOUT).all() and (out["bars_held"] == 1).all()


@pytest.mark.parametrize("mode", ["bar", "bridge"])
@pytest.mark.parametrize("level_there", [False, True])
def test_a_night_cost_below_the_previous_close_is_warned(mode: str, level_there: bool) -> None:
    """Avertizare peste levier: închiderea anterioară era sub barieră, dar swap-ul nopții coboară bariera sub ea, deci pragul e
    atins la începutul barei, deși prețul barei e mult sub barieră (și chiar dacă în bara aceea e atinsă ținta)."""
    p = plan(1, 0.5, warning=1.2, extra=0.4, swap=0.0005, levels=True)
    night = p.daily_financing

    def barrier(nights: float) -> float:  # raportul la care equity = 120% din marjă, după atâtea nopți (la prețul de start)
        return (p.capital - p.entry_cost - night * p.notional * nights - p.notional) / (0.2 * p.notional)

    prev = barrier(2.0) - 0.4 * night / 0.2  # sub bariera ei, dar peste cea de după încă o noapte (la prețul ei)
    assert barrier(2.0 + prev) < prev < barrier(2.0)
    ratio = np.array([[1.0, prev, 1.3, 1.3]])
    target = np.array([[False, False, level_there, False]])
    touch = {"target": target, "stop": np.zeros((1, 4), bool)} | (
        {"low": np.full((1, 4), 0.99), "open": np.array([[1.0, 1.0, 1.35, 1.3]]), "high": np.array([[1.0, prev, 1.4, 1.35]])}
        if mode == "bar" else {"closeout_u": np.ones((1, 4)), "var": 0.0004})
    assert execute_paths(ratio, p, {"H": 4}, touch)["H"]["margin_warned"][0]
    two = {k: v[:, :2] if isinstance(v, np.ndarray) else v for k, v in touch.items()}
    assert not execute_paths(ratio[:, :2], p, {"H": 2}, two)["H"]["margin_warned"][0]  # până la acea închidere: nu


def test_an_open_above_the_warning_barrier_is_warned() -> None:
    """Pe bare: Open-ul e peste barieră în bara în care e atinsă ținta."""
    p = plan(1, 0.5, warning=1.2, extra=0.4, levels=True)  # bariera: raport 2,0
    ratio, opens = np.array([[1.0, 1.0]]), np.array([[1.0, 2.1]])  # țintă și Open peste barieră în aceeași bară
    touch = {"target": np.array([[False, True]]), "stop": np.zeros((1, 2), bool), "low": np.full((1, 2), 0.99), "open": opens,
             "high": np.array([[1.0, 2.1]])}
    assert execute_paths(ratio, p, {"H": 2}, touch)["H"]["margin_warned"][0]


def test_the_small_probabilities_note_skips_a_threshold_without_a_price(world: dict[str, Any]) -> None:
    import tail_note

    sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, models=("gbm",))
    res = pipeline.run_full_analysis("TST.DE", world["dm"], levels=TradeLevels(), capital=20_000.0, notional=5_000.0,
                                     sim_config=sim_cfg, risk_config=risk_cfg, out_dir=world["tmp"] / "rep",
                                     instrument=dataclasses.replace(CFG, financing_daily_rate=None), copy_prompt=False,
                                     archive=False, replay=False, sensitivity=False)
    assert instrument.closeout_kind(res.execution.plan) == "costs"
    assert res.execution.median_over_models("1y", "prob_closeout") == 0.0
    shown = tail_note.section_values(res.simulation, res.execution, focus="1y")
    assert not [x for xs in shown.values() for x in xs if "close" in str(x.mechanism)], shown


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_comparison_line_names_only_what_was_run(lang: str) -> None:
    from types import SimpleNamespace

    import level_modes

    def lines(p: ExecutionPlan, models: dict[str, float]) -> str:
        sim = SimpleNamespace(models={m: SimpleNamespace(details={"excursion": x}) for m, x in models.items()})

        def report(value: float) -> Any:
            return SimpleNamespace(stats={"gbm": {"1y": None}}, plan=p, instrument=p.instrument,
                                   median_over_models=lambda h, name: value)
        return " ".join(str(x) for x in level_modes.closeout_lines_for(report(0.4), report(0.3), None, None, "1y", sim))

    with i18n.using(lang):
        costs = plan(1, 1.0, extra=0.01)
        for models, boot in (({"gbm": 0.0}, False), ({"gbm": 0.0, "bootstrap": 0.0}, False), ({"gbm": 0.0, "bootstrap": 1.0}, True),
                             ({"bootstrap": 1.0}, True)):
            text = lines(costs, models)
            assert ("bootstrap" in text) is boot and ("Open" in text) is boot, (models, text)
            assert (("anterioară" in text) or ("previous close" in text)) is (set(models) != {"bootstrap"}), text  # i18n: date
        at_entry = lines(plan(1, 1.0, extra=0.0), {"gbm": 0.0})
        assert ("atins deja la intrare" if lang == "ro" else "already reached on entry") in at_entry  # i18n: date
        assert "costuri" not in at_entry and "costs" not in at_entry, at_entry


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_methodology_has_the_exception(world: dict[str, Any], lang: str) -> None:
    with i18n.using(lang):
        for cfg, has in ((CFG, True), (dataclasses.replace(CFG, leverage=5), False)):
            sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, models=("gbm",))
            res = pipeline.run_full_analysis("TST.DE", world["dm"], levels=TradeLevels(None, 115.0, 92.0), capital=10_000.0,
                                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=world["tmp"] / f"m{has}",
                                             instrument=cfg, copy_prompt=False, archive=False, replay=False, sensitivity=False)
            page = res.html_path.read_text(encoding="utf-8")
            want = "nu există un astfel de preț" if lang == "ro" else "there is no such price"  # i18n: date
            assert (want in page) is has


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_rounding_remainder_is_not_room_to_the_threshold(lang: str) -> None:
    """Rezerva de 0,5 EUR la o poziție de 10.000 (restul rotunjirii cantității): platforma arată 100,0%, deci pragul de 100% e
    atins de la intrare, nu „P = 0%” pentru că lipsește un cent."""
    rest = plan(1, 0.5, warning=1.0, extra=0.00005)
    for mode in TOUCHES:
        assert run(rest, mode)["margin_warned"].all(), mode
        out = run(plan(1, 1.0, extra=0.00005), mode)
        assert (out["exit_code"] == EXIT_CLOSEOUT).all() and (out["bars_held"] == 1).all(), mode
    assert not run(plan(1, 0.5, warning=1.0, extra=0.001), "bridge")["margin_warned"].any()  # 10 EUR: rezervă adevărată
    with i18n.using(lang):
        text = " ".join(margin_lines(rest, with_margin=False))
        assert ("practic de la intrare" if lang == "ro" else "practically reached on entry") in text, text  # i18n: date
        assert ("deja la intrare" if lang == "ro" else "already reached on entry") in str(instrument.margin_use_notice(rest))  # i18n: date
