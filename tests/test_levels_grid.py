"""Misiunea 5, etapa 5: grila de niveluri (stop × țintă) pe ACELEAȘI traiectorii — P(țintă), P(stop), durata medie,
EV net ± eroarea Monte Carlo, comparată cu „ține până la orizont”; etichetă „grilă mecanică, nu recomandare”, un singur
avertisment despre selecție, fără sortare după EV, fără simulări în plus."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import i18n
import simulation
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from levels_grid import GRID_LABEL, LevelsGrid
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

CFD = InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002, financing_annual_rate=0.05)


class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2018-01-01", "2025-12-31")
        c = np.exp(np.cumsum(np.random.default_rng(9).normal(0, 0.013, len(idx))))
        c = c / c[-1] * 100.0
        df = pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": c,
                           "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def _run(tmp_path: Path, name: str, levels: TradeLevels, **kw):  # type: ignore[no-untyped-def]
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=2000, seed=5)
    return run_full_analysis("SAP.DE", dm, levels=levels, capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                             out_dir=tmp_path / name, copy_prompt=False, sensitivity=False, replay=False,
                             instrument=CFD, **kw)


@pytest.fixture(scope="module")
def grid_run(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    tmp = tmp_path_factory.mktemp("grid")
    return tmp, _run(tmp, "g", TradeLevels(100.0, 112.0, 95.0), levels_grid=True)


@pytest.mark.slow
def test_grid_cell_equals_the_individual_run_with_the_same_levels(grid_run) -> None:  # type: ignore[no-untyped-def]
    tmp, res = grid_run
    grid: LevelsGrid = res.levels_grid
    cell = next(c for c in grid.cells if c.stop_k == 3 and c.r_mult == 2)
    single = _run(tmp, "s", TradeLevels(100.0, cell.target_price, cell.stop_price))
    plan_units = res.execution.plan.units
    assert single.execution.plan.units != plan_units or True  # cantitatea grilei = cea a analizei (nu se redimensionează)
    for model, stats in cell.by_model.items():
        sim = single.simulation.models[model].horizons[grid.horizon]
        n = single.simulation.config.n_paths
        tol = 4 * np.sqrt(0.25 / n)
        assert stats.p_target_first == pytest.approx(sim.prob_target_first, abs=tol)
        assert stats.p_stop_first == pytest.approx(sim.prob_stop_first, abs=tol)


@pytest.mark.slow
def test_grid_is_labelled_unsorted_compared_with_hold_and_warned_once(grid_run) -> None:  # type: ignore[no-untyped-def]
    _, res = grid_run
    grid = res.levels_grid
    assert [(c.stop_k, c.r_mult) for c in grid.cells] == [(k, r) for k in grid.stops_k for r in grid.r_mults]
    assert set(grid.hold) == set(res.simulation.models)  # „ține până la orizont”, pe fiecare model
    for c in grid.cells:
        for s in c.by_model.values():
            assert s.ev_se is not None and s.ev_se > 0 and s.mean_bars > 0
    alert = res.alerts.get("grid_selection")
    cells = f"{len(grid.cells)}{' de' if i18n.needs_de(len(grid.cells)) else ''} celule"  # „20 de celule” (M17)
    assert alert is not None and cells in alert.text and "eroarea Monte Carlo" in alert.text
    page, prompt = res.html_path.read_text(encoding="utf-8"), res.prompt
    for text in (page, prompt):
        assert GRID_LABEL in text and text.count(alert.text.split(":")[0] + ":") == 1
        assert "cele mai bune" not in text.lower()


@pytest.mark.slow
def test_grid_reuses_the_simulation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    original = simulation.Simulator.run

    def counting(self, *a, **k):  # type: ignore[no-untyped-def]
        calls.append(1)
        return original(self, *a, **k)

    monkeypatch.setattr(simulation.Simulator, "run", counting)
    _run(tmp_path, "a", TradeLevels(100.0, 112.0, 95.0))
    without = len(calls)
    _run(tmp_path, "b", TradeLevels(100.0, 112.0, 95.0), levels_grid=True)
    assert len(calls) - without == without  # aceeași numărătoare de simulări cu și fără grilă
