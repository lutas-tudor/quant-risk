"""Misiunea 12.1: nota cu cifre doar în domeniul tabelului „Probabilitățile mici” (``tail_note.section_values``).

Domeniul (``out/m12_1_domeniu.md``): barieră fixă la 10–25% sub S0, 60–250 de bare, mediana celor trei modele,
fereastra de 5 ani, deriva zero, intraday (252 de bare pe an, excursiile bootstrap eșantionate). Testele la limită: în
interior, în exterior, la graniță, altă derivă, altă fereastră, pe închideri, un model lipsă, valori pe model; la CFD
pragul de marjă e fix doar fără finanțare.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import tail_note as tn
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from simulation import Simulator
from sizing import TradeLevels

#: Orizonturile la graniță (în bare, cu 252 de bare pe an).
EDGE_HORIZONS = {"b59": 59 / 252, "b60": 60 / 252, "b250": 250 / 252, "b252": 252 / 252, "b253": 253 / 252}
IN_BARS = {"b60", "b250", "b252"}  # misiunea 12.2: 60–252 (252 = un an)


def _frame(vol: float = 0.006, n: int = 2600, seed: int = 5) -> pd.DataFrame:
    idx = pd.bdate_range("2016-01-01", periods=n)
    rng = np.random.default_rng(seed)
    c = 120 * np.exp(np.cumsum(rng.normal(0.0001, vol, len(idx))))
    return pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": c,
                         "Volume": 1e6}, index=idx)


@pytest.fixture(scope="module")
def sim():  # type: ignore[no-untyped-def]
    """O simulare reală (setările implicite ale aplicației), stopul la exact 10% sub S0."""
    frame = _frame()
    cfg, _ = build_configs(periods_per_year=252, horizons=EDGE_HORIZONS, n_paths=200, seed=7)
    spot = float(frame["Adj Close"].iloc[-1])
    return Simulator(cfg).run(frame, TradeLevels(spot, spot * 3.0, spot * 0.9))


def _with_stop(sim, depth: float):  # type: ignore[no-untyped-def]
    lv = dataclasses.replace(sim.levels, stop=sim.spot * (1.0 - depth))
    return dataclasses.replace(sim, levels=lv)


def _with_config(sim, **changes):  # type: ignore[no-untyped-def]
    return dataclasses.replace(sim, config=dataclasses.replace(sim.config, **changes))


def _flags(sim) -> dict[str, set[bool]]:  # type: ignore[no-untyped-def]
    """``{secțiune: verdictele valorilor ei}``."""
    return {k: {v.covered for v in vals} for k, vals in tn.section_values(sim).items()}


def _covered_bars(sim) -> set[str]:  # type: ignore[no-untyped-def]
    """Orizonturile ale căror valori „intraday vs pe închideri” (mediana, intraday) sunt în domeniu."""
    steps = sim.config.horizon_steps()
    vals = tn.section_values(sim)["levels_modes"]
    labels = [h for h in steps]  # mode_rows: un rând pe orizont, (pe închideri, intraday) în ordine
    assert len(vals) == 2 * len(labels)
    return {h for h, (close, intr) in zip(labels, zip(vals[::2], vals[1::2])) if intr.covered and not close.covered}


# --------------------------------------------------------------------------- #
# Regula pe valori (fără simulare)
# --------------------------------------------------------------------------- #
def test_in_domain_at_the_edges() -> None:
    assert tn.in_domain(0.10, 60) and tn.in_domain(0.25, 250) and tn.in_domain(0.15, 252) and tn.in_domain(1 - 0.9, 120)  # 0,0999…98 = 10%
    assert tn.in_domain(0.175, 126)  # între pragurile măsurate
    for depth, bars in ((0.0999, 120), (0.2501, 120), (0.15, 59), (0.15, 253), (0.15, 504), (0.15, 21),
                        (None, 120), (0.15, None), (float("nan"), 120)):
        assert not tn.in_domain(depth, bars), (depth, bars)
    assert tn.covered((), 0.15, 120)
    assert not tn.covered(("drift",), 0.15, 120) and not tn.covered((), 0.15, 120, aggregate="model")
    assert not tn.covered((), 0.15, 120, mode="close") and not tn.covered((), 0.15, 120, aggregate="mean")


# --------------------------------------------------------------------------- #
# Pe o simulare reală
# --------------------------------------------------------------------------- #
def test_default_settings_have_no_gaps(sim) -> None:  # type: ignore[no-untyped-def]
    assert tn.setting_gaps(sim) == ()
    assert sim.models["bootstrap"].details.get("excursion") == 1.0  # excursiile eșantionate, ca în misiunea 10


def test_horizon_edges_inside_and_outside(sim) -> None:  # type: ignore[no-untyped-def]
    assert _covered_bars(sim) == IN_BARS  # 60, 250 și 252 de bare da, 59 și 253 nu


@pytest.mark.parametrize("depth, inside", [(0.10, True), (0.25, True), (0.0999, False), (0.2501, False),
                                           (0.05, False), (0.40, False)])
def test_barrier_distance_edges(sim, depth: float, inside: bool) -> None:  # type: ignore[no-untyped-def]
    assert _covered_bars(_with_stop(sim, depth)) == (IN_BARS if inside else set())


@pytest.mark.parametrize("changes, gap", [({"drift_mode": "historical"}, "drift"), ({"drift_mode": "risk_free"}, "drift"),
                                          ({"calibration_years": 3.0}, "window"),
                                          ({"calibration_years": 1.0}, "window"),
                                          ({"periods_per_year": 365}, "bars_per_year")])
def test_other_settings_give_no_figures(sim, changes: dict, gap: str) -> None:  # type: ignore[no-untyped-def]
    other = _with_config(sim, **changes)
    assert gap in tn.setting_gaps(other)
    assert not any(v.covered for vals in tn.section_values(other).values() for v in vals)


def test_closes_missing_model_and_sampled_excursion(sim) -> None:  # type: ignore[no-untyped-def]
    close = _with_config(sim, levels_mode="close")
    assert "levels_mode" in tn.setting_gaps(close)
    assert not any(v.covered for vals in tn.section_values(close).values() for v in vals)
    two = dataclasses.replace(sim, models={k: v for k, v in sim.models.items() if k != "garch"})
    assert "models" in tn.setting_gaps(two) and _flags(two)["levels_modes"] == {False}
    boot = sim.models["bootstrap"]
    bridge = dataclasses.replace(boot, details={k: v for k, v in boot.details.items() if k != "excursion"})
    assert tn.setting_gaps(dataclasses.replace(sim, models={**sim.models, "bootstrap": bridge})) == ("excursion",)


def test_values_of_a_single_model_are_never_covered(sim) -> None:  # type: ignore[no-untyped-def]
    flags = _flags(sim)
    assert flags["charts"] == {False} and flags["table"] == {False}  # pe model, chiar în domeniu
    assert flags["levels_modes"] == {True, False}  # mediana: doar intraday și orizonturile din domeniu


def test_assessment_names_only_the_mechanisms_shown() -> None:
    values = {"basis": (tn.Shown(0.02, "stop", True), tn.Shown(0.3, "closeout", True)),
              "costs": (tn.Shown(0.01, "margin_warning", False), tn.Shown(0.051, "stop", False)),
              "levels": (tn.Shown(0.06, "stop", True),)}
    a = tn.assess(values)
    assert a.sections == {"basis": True, "costs": False}  # „levels” are doar 6% → fără notă
    assert a.inside == ("stop",) and a.outside == ("margin_warning",) and a.in_domain
    assert tn.Assessment.from_dict(a.to_dict()) == a
    assert not tn.assess({"basis": (tn.Shown(0.05, "stop", True),)})  # 5,0% nu e sub prag


# --------------------------------------------------------------------------- #
# CFD: pragul de marjă e o barieră fixă doar fără finanțare
# --------------------------------------------------------------------------- #
class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        return _frame(vol=0.005)


@pytest.mark.slow
def test_cfd_closeout_covered_only_without_financing(tmp_path: Path) -> None:
    """Contul = marja (5× levier, închiderea la 50%): bariera de închidere forțată e la ~11% sub S0, în domeniu doar
    fără swap; cu swap pragul se mută în timp → fără cifre. Acțiunile reale nu au închidere forțată."""
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1m": 1 / 12, "3m": 0.25, "6m": 0.5},
                                      n_paths=300, seed=2)
    out = {}
    for name, extra in (("fixed", {}), ("swap", {"financing_annual_rate": 0.07})):
        res = run_full_analysis("SAP.DE", manager, sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / name,
                                copy_prompt=False, replay=False, sensitivity=False,
                                levels=TradeLevels(p, p * 1.3, None), capital=10_000.0, notional=50_000.0,
                                instrument=InstrumentConfig("cfd", spread_pct=0.001, leverage=5.0,
                                                            margin_closeout_level=0.5, **extra))
        vals = tn.section_values(res.simulation, res.execution, res.execution_close, focus="6m")
        out[name] = [v for k in ("basis", "key_figures") for v in vals.get(k, ()) if v.mechanism == "closeout"]
    assert out["fixed"] and out["swap"]
    steps = sim_cfg.horizon_steps()
    basis_fixed = out["fixed"][:len(steps)]
    assert [v.covered for v in basis_fixed] == [steps[h] >= 60 for h in steps]  # 1m afară, 3m și 6m în domeniu
    assert not any(v.covered for v in out["swap"])
