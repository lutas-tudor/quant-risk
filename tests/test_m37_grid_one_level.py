"""M37 E8 (S1 din auditul M34): grila de niveluri în modul intraday, cu o analiză care are DOAR stop (sau doar țintă).

La GBM și GARCH atingerile dintre închideri au nevoie de uniforme pentru fiecare nivel; pentru nivelul pe care analiza nu
îl avea, grila nu le avea, deci P(țintă întâi) = 0 în fiecare celulă. Acum nivelul lipsă primește un flux separat: cifrele
analizei nu se mută, iar celulele cu ambele niveluri rămân cele de dinainte."""
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from data_manager import CsvProvider, DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from simulation import Simulator
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]
N = 800
CFG = InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002)


@pytest.fixture(scope="module")
def manager(tmp_path_factory: pytest.TempPathFactory) -> DataManager:
    cache = tmp_path_factory.mktemp("grid_cache")
    return DataManager(DataManagerConfig(cache_dir=cache), [CsvProvider(ROOT / "samples")])


def _run(manager: DataManager, tmp: Path, tag: str, levels_fn: Any, excursion: str = "sampled",
         levels_grid: bool = True, models: tuple[str, ...] = ("gbm", "bootstrap", "garch")) -> Any:
    last = float(manager.load("DEMO.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"6m": 0.5}, n_paths=N, seed=42, models=models,
                                      bootstrap_excursion=excursion)
    levels = levels_fn(last)
    return run_full_analysis("DEMO.DE", manager, levels=levels, capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                             out_dir=tmp / tag, copy_prompt=False, sensitivity=False, replay=False, instrument=CFG,
                             levels_grid=levels_grid, data_age=False)


def _stop_only(last: float) -> TradeLevels:
    return TradeLevels(last, None, last * 0.94)


def _target_only(last: float) -> TradeLevels:
    return TradeLevels(last, last * 1.12, None)


def _both(last: float) -> TradeLevels:
    return TradeLevels(last, last * 1.12, last * 0.94)


def _cells(res: Any) -> list[Any]:
    grid = res.levels_grid
    assert grid is not None and grid.intraday
    return list(grid.cells)


# --------------------------------------------------------------------------- #
# Constatarea S1: nivelul lipsă
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("excursion", ["sampled", "bridge"])
def test_with_only_a_stop_every_model_can_reach_the_target(manager: DataManager, tmp_path: Path, excursion: str) -> None:
    res = _run(manager, tmp_path, "s", _stop_only, excursion)
    for cell in _cells(res):
        if cell.stop_k * cell.r_mult > 6:  # ținte la peste 6σ zilnic: pot rămâne neatinse în 6 luni (800 de traiectorii)
            continue
        for model, stats in cell.by_model.items():
            assert stats.p_target_first > 0, (excursion, model, cell.stop_k, cell.r_mult)


def test_with_only_a_stop_the_reward_multiple_changes_the_target_probability(manager: DataManager, tmp_path: Path) -> None:
    res = _run(manager, tmp_path, "s", _stop_only)
    by = {(c.stop_k, c.r_mult): c for c in _cells(res)}
    for model in ("gbm", "garch"):
        near, far = by[(2.0, 1.0)].by_model[model], by[(2.0, 3.0)].by_model[model]
        assert near.p_target_first > far.p_target_first > 0


def test_with_only_a_target_the_stop_can_be_reached(manager: DataManager, tmp_path: Path) -> None:
    res = _run(manager, tmp_path, "t", _target_only)
    for cell in _cells(res):
        for model in ("gbm", "garch"):
            assert cell.by_model[model].p_stop_first > 0, (model, cell.stop_k)


def test_the_one_level_grid_agrees_with_the_two_level_grid(manager: DataManager, tmp_path: Path) -> None:
    one, two = _run(manager, tmp_path, "s", _stop_only), _run(manager, tmp_path, "b", _both)
    tol = 4 * (0.25 / N) ** 0.5
    a = {(c.stop_k, c.r_mult): c for c in _cells(one)}
    for c in _cells(two):
        mine = a[(c.stop_k, c.r_mult)]
        for model in ("gbm", "garch"):
            assert abs(mine.by_model[model].p_target_first - c.by_model[model].p_target_first) < tol, (model, c.stop_k, c.r_mult)
            assert abs(mine.by_model[model].p_stop_first - c.by_model[model].p_stop_first) < tol


# --------------------------------------------------------------------------- #
# Proprietăți
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("levels_fn", [_stop_only, _target_only, _both])
def test_the_outcomes_of_every_cell_add_up_to_one(manager: DataManager, tmp_path: Path, levels_fn: Any) -> None:
    res = _run(manager, tmp_path, "p", levels_fn)
    for cell in _cells(res):
        for stats in cell.by_model.values():
            total = stats.p_target_first + stats.p_stop_first + stats.p_horizon
            assert total == pytest.approx(1.0, abs=1e-12)
            for p in (stats.p_target_first, stats.p_stop_first, stats.p_horizon):
                assert 0.0 <= p <= 1.0


@pytest.mark.parametrize("levels_fn", [_stop_only, _both])
def test_a_farther_target_is_hit_first_less_often(manager: DataManager, tmp_path: Path, levels_fn: Any) -> None:
    res = _run(manager, tmp_path, "m", levels_fn)
    by = {(c.stop_k, c.r_mult): c for c in _cells(res)}
    ks = sorted({k for k, _ in by})
    rs = sorted({r for _, r in by})
    for model in ("gbm", "garch", "bootstrap"):
        for k in ks:
            probs = [by[(k, r)].by_model[model].p_target_first for r in rs]
            assert all(x >= y for x, y in zip(probs, probs[1:])), (model, k, probs)


# --------------------------------------------------------------------------- #
# Ce NU se mișcă
# --------------------------------------------------------------------------- #
def _numbers(res: Any) -> dict[str, Any]:
    """Cifrele analizei (nu grila): pe model, pe orizont, atingerile pe bare și detaliile."""
    out: dict[str, Any] = {}
    for name, m in res.simulation.models.items():
        for h, st in m.horizons.items():
            out[f"{name}.{h}"] = {k: v for k, v in dataclasses.asdict(st).items() if isinstance(v, (int, float))}
        out[f"{name}.hits"] = {k: dict(v) for k, v in m.first_hit_by_bars.items()}
        out[f"{name}.details"] = {k: v for k, v in m.details.items() if isinstance(v, (int, float))}
    if res.execution is not None:
        out["ev"] = {h: res.execution.median_over_models(h, "ev_eur") for h in ("6m",)}
    return out


@pytest.mark.parametrize("levels_fn", [_stop_only, _target_only])
def test_the_analysis_itself_does_not_change_when_the_grid_is_asked(manager: DataManager, tmp_path: Path,
                                                                    levels_fn: Any) -> None:
    with_grid = _run(manager, tmp_path, "g", levels_fn)
    without = _run(manager, tmp_path, "n", levels_fn, levels_grid=False)
    assert _numbers(with_grid) == _numbers(without)


def test_a_direct_call_without_the_bridge_index_still_works() -> None:
    """Apelanții vechi (teste, validarea): ``_touch_fn(aux, t, s)`` fără indexul podului."""
    rng = np.random.default_rng(1)
    ratio = np.exp(np.cumsum(rng.normal(0, 0.01, (50, 20)), axis=1))
    aux = [(rng.random((50, 20)), None, 1e-4, None)]
    fn = Simulator()._touch_fn(aux, 1.05, None)
    out = fn(ratio, levels=(1.05, 0.95))
    assert out["target"] is not None and out["stop"] is not None  # stopul lipsă primește uniforme proprii
    assert fn(ratio)["stop"] is None  # levels=None = doar nivelurile analizei, ca înainte
    assert fn(ratio, levels=(None, None))["target"] is None
    again = Simulator()._touch_fn(aux, 1.05, None)(ratio, levels=(1.05, 0.95))
    assert np.array_equal(out["stop"], again["stop"])  # reproductibil
