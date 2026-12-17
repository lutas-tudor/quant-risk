"""M37 E9 (S4 din auditul M34): volatilitatea GARCH „curentă” afișată e prognoza la un pas — cea cu care pornește simularea —
nu σ_T, calculată fără ultimul randament. Simularea nu se schimbă; se schimbă doar cifra afișată."""
from __future__ import annotations

import math
import types

import numpy as np
import pandas as pd
import pytest

import i18n
import run_header
import vol_check as vc
from simulation import Simulator, SimulationConfig, _garch_shocks


def _returns(last: float, n: int = 900) -> np.ndarray:
    """O serie calmă, cu ultima zi ``last`` (log-randament) — un șoc de −10% face diferența vizibilă."""
    rng = np.random.default_rng(11)
    r = rng.standard_t(6, n) * 0.006
    r[-1] = last
    return r


def _details(last: float) -> tuple[dict, object]:
    draw, details, _ = _garch_shocks(_returns(last))
    draw(np.random.default_rng(0), 4, 2)
    return details, draw


@pytest.mark.parametrize("last", [-0.10, 0.08, 0.0001])
def test_the_displayed_current_volatility_is_the_one_the_simulation_starts_from(last: float) -> None:
    details, draw = _details(last)
    start = math.sqrt(float(draw.last_var[0, 0]))  # type: ignore[attr-defined]  # varianța primului pas
    assert details["garch_current_vol_period"] == pytest.approx(start, rel=1e-12)


def test_the_displayed_volatility_reacts_to_the_last_return() -> None:
    calm, _ = _details(0.0001)
    shock, _ = _details(-0.10)
    assert shock["garch_current_vol_period"] > 1.5 * calm["garch_current_vol_period"]


def test_the_simulated_paths_do_not_change() -> None:
    """Șocurile întoarse de ``draw`` sunt recursia GJR-GARCH cu aceleași extrageri (t standardizat) și aceeași varianță a
    primului pas ca înainte: recalculată independent, pas cu pas (toleranța virgulei mobile)."""
    r = _returns(-0.10)
    pct = r * 100
    draw, details, _ = _garch_shocks(r)
    n, steps = 6, 30
    out = draw(np.random.default_rng(5), n, steps)
    alpha, gamma, beta, nu = (details["garch_alpha"], details["garch_gamma"], details["garch_beta"], details["garch_nu"])
    long_run = float(np.var(pct, ddof=1))
    omega = long_run * (1.0 - details["garch_persistence"])
    var_t = long_run
    for x in pct[:-1]:
        var_t = omega + (alpha + (gamma if x < 0 else 0.0)) * x * x + beta * var_t
    nxt = omega + (alpha + (gamma if pct[-1] < 0 else 0.0)) * pct[-1] ** 2 + beta * var_t
    assert draw.last_var[0, 0] == pytest.approx(nxt / 1e4, rel=1e-12)  # type: ignore[attr-defined]
    assert details["garch_current_vol_period"] == pytest.approx(math.sqrt(nxt) / 100.0, rel=1e-12)
    rng, scale = np.random.default_rng(5), math.sqrt((nu - 2.0) / nu)
    var = np.full(n, nxt)
    expected = np.empty((n, steps))
    for step in range(steps):
        eps = np.sqrt(var) * rng.standard_t(nu, size=n) * scale
        expected[:, step] = eps / 100.0 - 0.5 * (var / 1e4 - long_run / 1e4)
        var = omega + (alpha + gamma * (eps < 0)) * eps**2 + beta * var
    assert np.allclose(out, expected, rtol=1e-9, atol=0.0)
    assert not np.allclose(out, 2 * expected)  # martorul: un alt drum pică


def _frame(last: float) -> pd.DataFrame:
    r = _returns(last)
    close = 100 * np.exp(np.cumsum(r))
    idx = pd.bdate_range(end="2026-10-30", periods=len(r))
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close, "Volume": 1e6},
                        index=idx)


def test_every_place_that_shows_it_uses_the_same_number() -> None:
    """Antetul, avertismentul de volatilitate, constatarea din raport și promptul: aceeași cifră, cea din simulare."""
    import report_builder
    from prompt_generator import PromptConfig, PromptGenerator

    frame = _frame(-0.10)
    sim = Simulator(SimulationConfig(n_paths=100, horizons={"1m": 1 / 12}, seed=3)).run(frame)
    current = sim.models["garch"].details["garch_current_vol_period"] * math.sqrt(252)
    long_run = sim.models["garch"].details["garch_long_run_vol_period"] * math.sqrt(252)
    assert current > 1.5 * long_run  # un șoc în ultima zi
    risk = types.SimpleNamespace(annualized_vol=0.2, start=frame.index[0], end=frame.index[-1])
    check = vc.vol_check(risk, sim)  # type: ignore[arg-type]
    assert check is not None and check.garch_current == pytest.approx(current)
    for lang in ("ro", "en"):
        with i18n.using(lang):
            assert i18n.pct(current, 1) in run_header.sigma_text(sim)
            assert i18n.pct(current, 0) in " ".join(str(x) for x in report_builder._findings(sim))
            assert i18n.pct(current, 1) in PromptGenerator(PromptConfig())._section_simulation(sim, None)
            warning = vc.vol_warning(vc.VolCheck(0.5, 0.2, current, 5.0, frame.index[0], frame.index[-1]))
            assert warning is not None and vc.fmt_pct(current) in str(warning)
