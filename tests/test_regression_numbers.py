"""Regresie: cifrele cheie ale unei analize complete (date sintetice, seed fix) rămân identice cu cele produse înaintea
ramurii ``fix/consistency-and-shares`` (commit ``86ae7e3``). Textele, avertismentele și secțiunile noi pot apărea;
cifrele simulate, execuția CFD, pragurile, deriva de echilibru, sensibilitatea și rejucarea NU se schimbă.

Valorile din ``GOLDEN`` au fost calculate cu ``snapshot`` pe codul de dinainte (nu se recalculează la fiecare
modificare: dacă testul pică, o cifră existentă s-a schimbat).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels


class SeededProvider:
    """OHLC sintetic determinist (aceleași date la fiecare rulare)."""

    name = "seeded"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(11)
        idx = pd.bdate_range("2016-01-04", periods=2600)
        close = 100 * np.exp(np.cumsum(rng.standard_t(5, len(idx)) * 0.011 + 0.0002))
        prev = np.r_[close[0], close[:-1]]
        open_ = prev * np.exp(rng.normal(0, 0.003, len(idx)))
        high = np.maximum(np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.006, len(idx)))), close)
        low = np.minimum(np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.006, len(idx)))), close)
        df = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Adj Close": close,
                           "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


def snapshot(tmp_path: Path) -> dict[str, list[float | int | None]]:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SeededProvider()])
    spot = float(manager.load("REG.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=600, seed=7)
    res = run_full_analysis(
        "REG.DE", manager, levels=TradeLevels(spot, spot * 1.15, spot * 0.93), capital=10_000, risk_fraction=0.01,
        sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "out", copy_prompt=False,
        instrument=InstrumentConfig("cfd", spread_pct=0.002, financing_annual_rate=0.07, leverage=5.0),
    )
    sim, ex = res.simulation, res.execution
    out: dict[str, list[float | int | None]] = {}
    for name, m in sim.models.items():
        for h in ("3m", "1y"):
            s, st = m.horizons[h], ex.stats[name][h]
            out[f"{name}|{h}"] = [s.median, s.percentiles[5], s.prob_hit_target, s.prob_hit_stop, s.prob_target_first,
                                  st.ev_eur, st.ev_r, st.net_median, st.prob_net_loss, st.mean_financing]
    th = ex.threshold
    out["plan"] = [ex.plan.units, ex.plan.entry_cost, ex.break_even_pct, ex.planned_loss_at_stop, th.net, th.gross]
    rate, status = res.breakeven.median("1y")
    out["breakeven_1y"] = [rate]
    sens = res.sensitivity
    out["sens_1y"] = [sens.row(k, "1y").ev_r for k in sens.scenarios]
    full, alt = res.replay.full, res.replay_alt.full
    out["replay"] = [full.n, full.p_target, full.p_stop, full.p_expired, full.n_gap, alt.p_target, alt.p_stop,
                     full.net.mean]
    out["risk"] = [res.risk.drawdown.max_drawdown]
    return out


#: Calculate pe codul de dinainte de ramură (commit 86ae7e3).
#: Misiunea 4 (B1, MODEL_VERSION 2): intrările bootstrap / GARCH și medianele pe modele care le conțin au fost
#: regenerate (compensatorul de derivă zero: bootstrap −σ²_eff/2 cu autocovarianța blocurilor, GARCH −σ_t²/2
#: condiționat); GBM, planul, rejucarea și riscul istoric au rămas identice (verificat înainte de regenerare).
#: Misiunea 5 (6.3, MODEL_VERSION 3): intrările bootstrap regenerate — datele au High/Low reale, deci excursia
#: intraday a bootstrap-ului e eșantionată din aceeași zi (nu podul brownian); restul identic (verificat).
GOLDEN: dict[str, list[float | int | None]] = {
    'gbm|3m': [
        -0.006437719418809107, -0.17884730993634512, 0.22333333333333333, 0.5333333333333333, 0.20833333333333334,
        -11.424458676618684, -0.1388859996772207, -0.00842701055247689, 0.6433333333333333, 11.834972491178256
    ],
    'gbm|1y': [
        -0.025503293732346777, -0.3335390539890927, 0.5033333333333333, 0.8033333333333333, 0.31666666666666665,
        -18.01290969950131, -0.21898113875896913, -0.008660540780302897, 0.6833333333333333, 15.344934179024381
    ],
    'bootstrap|3m': [
        -0.010307474995808419, -0.17515801696345357, 0.18333333333333332, 0.5283333333333333, 0.175, -15.8834640065112,
        -0.19309368078824127, -0.008471208995680046, 0.6583333333333333, 12.660996348566016
    ],
    'bootstrap|1y': [
        -0.032083778795689966, -0.30755956336314766, 0.4716666666666667, 0.7966666666666666, 0.29333333333333333,
        -25.46298573949363, -0.3095509668597337, -0.008842341367809939, 0.7066666666666667, 17.322445230902286
    ],
    'garch|3m': [
        -0.0015308942265105374, -0.17109299377814505, 0.20333333333333334, 0.5216666666666666, 0.18833333333333332,
        -12.566992932342096, -0.15277567416975263, -0.008409322260562568, 0.6433333333333333, 12.177979211432103
    ],
    'garch|1y': [
        -0.02202087225240007, -0.31416770363716373, 0.495, 0.7716666666666666, 0.31833333333333336, -18.2544211496884,
        -0.2219171692652878, -0.008653852919885446, 0.68, 16.88952349766319
    ],
    'plan': [3.0, 1.14358144898299, 0.002002002002001957, 82.25781362534599, 0.32728182728182575, 0.3181818181818181],
    'breakeven_1y': [0.09644716563360686],
    'sens_1y': [-0.2219171692652878, -0.17512015049729404, -0.08047668963132976],
    'replay': [
        470, 0.43617021276595747, 0.5574468085106383, 0.006382978723404255, 10, 0.4595744680851064,
        0.5255319148936171, 0.0010619120344442787
    ],
    'risk': [-0.22420844934858386],
}


@pytest.mark.slow
def test_key_numbers_identical_to_previous_version(tmp_path: Path) -> None:
    got = snapshot(tmp_path)
    assert set(got) == set(GOLDEN)
    for key, expected in GOLDEN.items():
        assert got[key] == pytest.approx(expected, rel=1e-12, abs=1e-12), key
