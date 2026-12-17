"""Misiunea 38 (E8): grila unei analize FĂRĂ niveluri verifică închiderea forțată ca analiza (și între închideri).

Rândul „ține până la orizont” al grilei era doar pe închideri, deci avea alt EV și altă P(orizont) decât analiza aceleiași
poziții. Nivelurile celulelor rămân pe închideri (textul o spune); la acțiuni și la un CFD fără risc de închidere forțată
nimic nu se schimbă, bit cu bit.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import simulation
from data_manager import DataManager, DataManagerConfig
from instrument import EXIT_CLOSEOUT, EXIT_STOP, EXIT_TARGET, InstrumentConfig, build_plan, execute_paths
from pipeline import build_configs, run_full_analysis
from shares_compare import SharesVariant
from sizing import TradeLevels

CFD = InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002, financing_annual_rate=0.05)
ATTR = {"ev_eur": "ev_eur", "ev_se": "ev_se", "p_horizon": "prob_exit_horizon", "mean_bars": "mean_bars_held"}
N = 300


class Source:
    name = "p"

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        idx = pd.bdate_range("2018-01-01", "2025-12-31")
        c = np.exp(np.cumsum(np.random.default_rng(9).normal(0, 0.013, len(idx))))
        c = c / c[-1] * 100.0
        df = pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": c, "Volume": 1e6},
                          index=idx)
        return df if start is None else df[df.index >= start]


@pytest.fixture(scope="module")
def manager(tmp_path_factory: pytest.TempPathFactory) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path_factory.mktemp("c")), [Source()])


@pytest.fixture(scope="module", autouse=True)
def _memory() -> Any:
    mp = pytest.MonkeyPatch()
    mp.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    yield
    mp.undo()


_DONE: dict[str, Any] = {}


def _run(manager: DataManager, out: Path, tag: str, levels: TradeLevels | None = None, *, mode: str = "intraday",
         grid: bool = True, notional: float | None = 40_000.0, cfg: InstrumentConfig = CFD, exc: str = "sampled",
         **kw: Any) -> Any:
    if tag not in _DONE:
        sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=N, seed=5,
                                  levels_mode=mode, bootstrap_excursion=exc)
        _DONE[tag] = run_full_analysis("SAP.DE", manager, levels=levels or TradeLevels(100.0, None, None), capital=10_000.0,
                                       sim_config=sim, risk_config=risk, out_dir=out / tag, copy_prompt=False,
                                       sensitivity=False, replay=False, instrument=cfg, notional=notional,
                                       levels_grid=grid, data_age=False, **kw)
    return _DONE[tag]


def _same_as_the_analysis(res: Any) -> None:
    g = res.levels_grid
    for model, s in g.hold.items():
        st = res.execution.stats[model][g.horizon]
        for a, b in ATTR.items():
            assert getattr(s, a) == getattr(st, b), (model, a)


# --- rândul „ține până la orizont” = analiza ---
@pytest.mark.parametrize("exc", ["sampled", "bridge"])
def test_the_hold_row_equals_the_analysis(manager: DataManager, tmp_path: Path, exc: str) -> None:
    res = _run(manager, tmp_path, f"none_{exc}", exc=exc)
    assert res.execution.stats["gbm"]["1y"].prob_closeout > 0.05  # există risc de închidere forțată
    assert res.execution.stats["gbm"]["1y"].prob_closeout != res.execution_close.stats["gbm"]["1y"].prob_closeout
    _same_as_the_analysis(res)


def test_the_hold_row_is_the_one_of_an_analysis_with_levels(manager: DataManager, tmp_path: Path) -> None:
    """Grila cu niveluri era deja aliniată: același rând, aceleași uniforme ale închiderii forțate."""
    none, both = _run(manager, tmp_path, "none_sampled"), _run(manager, tmp_path, "both", TradeLevels(100.0, 112.0, 94.0))
    assert {m: s.ev_eur for m, s in none.levels_grid.hold.items()} == {m: s.ev_eur for m, s in both.levels_grid.hold.items()}


def test_the_close_mode_is_unchanged_and_equal(manager: DataManager, tmp_path: Path) -> None:
    _same_as_the_analysis(_run(manager, tmp_path, "none_close", mode="close"))


# --- celulele: nivelurile pe închideri, închiderea forțată ca în analiză ---
def test_the_cells_move_only_through_the_forced_closeout(manager: DataManager, tmp_path: Path) -> None:
    """Aceleași traiectorii, nivelurile pe închideri: o celulă fără nicio închidere forțată rămâne cea din modul „close”."""
    none, close = _run(manager, tmp_path, "none_sampled"), _run(manager, tmp_path, "none_close", mode="close")
    assert not none.levels_grid.intraday  # textul „nivelurile verificate doar pe închideri” rămâne adevărat
    moved = 0
    for a, b in zip(none.levels_grid.cells, close.levels_grid.cells):
        for model in a.by_model:
            x, y = a.by_model[model], b.by_model[model]
            moved += x != y
            assert x.p_target_first <= y.p_target_first + 1e-12  # o închidere forțată în plus poate doar să scoată ieșiri
            assert x.p_stop_first <= y.p_stop_first + 1e-12 and x.p_horizon <= y.p_horizon + 1e-12
    assert moved > 0


@pytest.mark.parametrize("what", ["cfd_mic", "actiuni"])
def test_without_a_closeout_risk_nothing_moves(manager: DataManager, tmp_path: Path, what: str) -> None:
    cfg = CFD if what == "cfd_mic" else InstrumentConfig("shares", spread_pct=0.001)
    kw = dict(cfg=cfg, notional=2_000.0)
    intraday, close = (_run(manager, tmp_path, f"{what}_{m}", mode=m, **kw) for m in ("intraday", "close"))
    assert intraday.execution.stats["gbm"]["1y"].prob_closeout in (0.0, None)
    for a, b in zip(intraday.levels_grid.cells, close.levels_grid.cells):
        assert a.by_model == b.by_model
    assert intraday.levels_grid.hold == close.levels_grid.hold


def test_the_grid_does_not_change_anything_else(manager: DataManager, tmp_path: Path) -> None:
    """Simularea, execuția și grila spread-ului nu depind de grila de niveluri (nici la o analiză fără niveluri)."""
    variant = SharesVariant(InstrumentConfig("shares"), "test", "test")
    with_grid = _run(manager, tmp_path, "var_grid", shares_variant=variant)
    without = _run(manager, tmp_path, "var_no", grid=False, shares_variant=variant)
    for m, model in with_grid.simulation.models.items():
        other = without.simulation.models[m]
        assert model.analysis["spread_grid"] == other.analysis["spread_grid"]
        assert model.horizons == other.horizons
        for h, cols in model.path_outputs.items():
            for name, values in cols.items():
                assert np.array_equal(values, other.path_outputs[h][name]), (m, h, name)
    assert with_grid.execution.stats == without.execution.stats


@pytest.mark.parametrize("exc", ["sampled", "bridge"])
def test_analysis_only_gives_a_marked_analyzer_the_same_inputs(manager: DataManager, exc: str) -> None:
    """Revizuirea E8: fără niveluri, ``analysis_only`` pierdea Low-ul eșantionat (contractul: aceleași intrări)."""
    from simulation import SimulationConfig, Simulator

    frame = manager.load("SAP.DE").frame

    def marked(ratio: Any, *_: Any, touch_fn: Any = None) -> dict[str, Any]:
        at = touch_fn(ratio, levels=(None, None))
        return {k: None if at.get(k) is None else np.asarray(at[k]).copy() for k in ("target", "stop", "low", "open")}

    marked.touch_without_levels = True  # type: ignore[attr-defined]
    cfg = SimulationConfig(n_paths=220, chunk_size=100, seed=5, horizons={"3m": 0.25}, levels_mode="intraday",
                           bootstrap_excursion=exc)
    args = dict(start_price=100.0, path_analyzer=marked)
    full = Simulator(cfg).run(frame, TradeLevels(100.0, None, None), **args)
    only = Simulator(cfg).run(frame, TradeLevels(100.0, None, None), analysis_only=True, **args)
    assert (full.models["bootstrap"].analysis["low"] is not None) == (exc == "sampled")
    for name, model in full.models.items():
        for k, v in model.analysis.items():
            w = only.models[name].analysis[k]
            assert (v is None) == (w is None) and (v is None or np.array_equal(v, w)), (name, k)


# --- execute_paths: nivelurile pe închideri + închiderea forțată între închideri ---
def _plan() -> Any:
    plan, _ = build_plan(InstrumentConfig("cfd", leverage=5.0), 100.0, TradeLevels(None, 130.0, 75.0), 252,
                         capital=10_000.0, units=450.0)
    return plan


def _one(closes: list[float], lows: list[float], opens: list[float]) -> tuple[int, float]:
    touch = {"target": None, "stop": None, "low": np.array([lows]), "open": np.array([opens]), "close_levels": True}
    out = execute_paths(np.array([closes]), _plan(), {"h": len(closes)}, touch)["h"]
    return int(out["exit_code"][0]), float(out["exit_ratio"][0])


def test_levels_on_closes_with_the_closeout_between_closes() -> None:
    code, exit_ratio = _one([0.95, 1.0], [0.80, 0.99], [0.97, 0.99])
    assert code == EXIT_CLOSEOUT and 0.85 < exit_ratio < 0.88  # pragul, între închideri
    assert _one([0.95, 1.0], [0.79, 0.99], [0.80, 0.99]) == (EXIT_CLOSEOUT, 0.80)  # bara deschide sub prag
    assert _one([1.31, 1.0], [1.20, 0.99], [1.0, 1.0]) == (EXIT_TARGET, 1.31)  # nivelul: la închidere, gap plătit
    assert _one([1.31, 1.0], [0.80, 0.99], [1.0, 1.0])[0] == EXIT_CLOSEOUT  # întâi (în timpul barei) închiderea forțată
    assert _one([0.99, 1.0], [0.90, 0.99], [1.0, 1.0])[0] not in (EXIT_STOP, EXIT_TARGET, EXIT_CLOSEOUT)


def test_without_the_flag_the_function_is_unchanged() -> None:
    ratio = np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.03, (200, 40)), axis=1))
    plain = execute_paths(ratio, _plan(), {"h": 40})["h"]
    nothing = execute_paths(ratio, _plan(), {"h": 40}, {"target": None, "stop": None, "close_levels": True})["h"]
    for k, v in plain.items():
        assert np.array_equal(v, nothing[k]), k
