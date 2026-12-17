"""Etapa B1 (misiunea 4): la derivă zero prețul MEDIU rămâne constant, E[S_T]/S0 ≈ 1 în ±3 erori standard, pentru
fiecare model, la 1m / 3m / 6m / 1y, cu 20 000 de traiectorii.

Cauza abaterii găsite în review (bootstrap pe SAP.DE: rezultat brut mediu −487 ± 73 EUR la 1y, z −6,7): corecția
Jensen scădea σ²/2 pe pas (corectă pentru pași independenți), dar bootstrap-ul pe blocuri păstrează autocorelația
negativă de pe termen scurt a randamentelor, deci varianța sumei pe n pași e mai mică decât n·σ² (0,88 pe SAP.DE la
1y) → prețul mediu scădea (−0,6%/an). Repararea: compensatorul bootstrap-ului folosește varianța efectivă a
procesului pe blocuri (autocovarianțele ponderate cu probabilitatea de a rămâne în același bloc), iar GARCH folosește
varianța condiționată a fiecărui pas în locul celei pe termen lung. Podul brownian (ținta/stopul intraday) folosește în
continuare varianța pe un pas."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from simulation import SimulationConfig, Simulator

N = 20_000
HORIZONS = {"1m": 1 / 12, "3m": 0.25, "6m": 0.5, "1y": 1.0}


def autocorrelated_prices(seed: int = 5) -> pd.Series:
    """Randamente cu autocorelație negativă (AR(1), φ = −0,25) și grupare a volatilității (ca SAP.DE, mai accentuat)."""
    rng = np.random.default_rng(seed)
    n = 1400
    vol = np.empty(n)
    r = np.empty(n)
    v, prev = 0.015**2, 0.0
    for t in range(n):
        v = 0.00002 + 0.06 * prev**2 + 0.85 * v
        vol[t] = math.sqrt(v)
        r[t] = -0.25 * prev + vol[t] * rng.standard_t(6) * math.sqrt(4 / 6)
        prev = r[t]
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range("2019-01-01", periods=n))


def terminal_means(model: str, prices: pd.Series) -> dict[str, tuple[float, float]]:
    """(media, eroarea standard) a lui S_T/S0 la fiecare orizont, din traiectoriile simulate (hook fără efecte)."""
    collected: dict[str, list[np.ndarray]] = {h: [] for h in HORIZONS}

    def hook(ratio, horizon_steps, touch=None):  # type: ignore[no-untyped-def]
        for h, steps in horizon_steps.items():
            collected[h].append(ratio[:, steps - 1].copy())
        return {h: {} for h in horizon_steps}

    cfg = SimulationConfig(n_paths=N, seed=21, models=(model,), horizons=HORIZONS)
    Simulator(cfg).run(prices, path_hook=hook)
    out = {}
    for h, parts in collected.items():
        x = np.concatenate(parts)
        out[h] = (float(x.mean()), float(x.std(ddof=1) / math.sqrt(x.size)))
    return out


@pytest.mark.parametrize("model", ["gbm", "bootstrap", "garch"])
def test_zero_drift_keeps_the_mean_price(model: str) -> None:
    for h, (mean, se) in terminal_means(model, autocorrelated_prices()).items():
        assert abs(mean - 1.0) < 3 * se, (model, h, mean, se, (mean - 1) / se)


def after_a_volatility_shock(seed: int = 5) -> pd.Series:
    """Aceeași serie, cu ultimele 20 de randamente de 3 ori mai mari: varianța condiționată GARCH de azi e mult peste
    cea pe termen lung (ca după un crah); compensatorul constant (σ² pe termen lung) nu mai ține prețul mediu."""
    p = autocorrelated_prices(seed)
    r = np.diff(np.log(p.to_numpy()))
    r[-20:] *= 3.0
    return pd.Series(100 * np.exp(np.concatenate([[0.0], np.cumsum(r)])), index=p.index)


@pytest.mark.parametrize("model", ["gbm", "bootstrap", "garch"])
def test_zero_drift_keeps_the_mean_price_after_a_volatility_shock(model: str) -> None:
    for h, (mean, se) in terminal_means(model, after_a_volatility_shock()).items():
        assert abs(mean - 1.0) < 3 * se, (model, h, mean, se, (mean - 1) / se)
