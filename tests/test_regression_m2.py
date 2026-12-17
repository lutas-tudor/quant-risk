"""Regresie M2 (ramura ``fix/broker-truth``): cifrele unei analize CFD cu profilul de broker ``example`` (date FICTIVE,
în repo) și ale comparației cu acțiunile reale rămân identice cu cele de la începutul ramurii (tag ``m2-start``).

Acoperă calea cu broker fără nicio valoare manuală: spread = minimul din rândul instrumentului, finanțare = swap-ul long
din tabel, comision cu plafon lunar și taxe pentru acțiunile reale; un simbol în moneda contului (SAP.DE, EUR) și unul
în altă monedă (AAPL.US, USD: taxa de conversie pe rezultat la CFD, pe valoare la acțiuni, taxa SEC la vânzare).
Textele, avertismentele și secțiunile noi pot apărea; cifrele de mai jos NU se schimbă. Valorile din ``GOLDEN`` au fost
calculate cu ``snapshot`` pe codul de la ``m2-start`` (nu se recalculează: dacă testul pică, o cifră existentă s-a
schimbat); misiunea 45 le-a recalculat o singură dată, pentru profilul exemplu nou (vezi comentariul lui ``GOLDEN``).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from broker import load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig
from pipeline import build_configs, run_full_analysis
from shares_compare import shares_variant
from sizing import TradeLevels

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)


class SeededProvider:
    """OHLC sintetic determinist (aceleași date pentru orice simbol, la fiecare rulare)."""

    name = "seeded"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(29)
        idx = pd.bdate_range("2016-01-04", periods=2400)
        close = 80 * np.exp(np.cumsum(rng.standard_t(5, len(idx)) * 0.012 + 0.0001))
        prev = np.r_[close[0], close[:-1]]
        open_ = prev * np.exp(rng.normal(0, 0.003, len(idx)))
        high = np.maximum(np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.006, len(idx)))), close)
        low = np.minimum(np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.006, len(idx)))), close)
        df = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Adj Close": close,
                           "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


def snapshot(tmp_path: Path, symbol: str) -> dict[str, list[float | int | None]]:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SeededProvider()])
    spot = float(manager.load(symbol).frame["Adj Close"].iloc[-1])
    broker = load_broker("example", BROKERS)
    res = resolve_instrument_config(symbol, broker, {}, kind="cfd", today=TODAY)
    variant = shares_variant(symbol, res.config, res, broker, {}, {}, today=TODAY)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=500, seed=5)
    out_dir = tmp_path / "out"
    result = run_full_analysis(
        symbol, manager, levels=TradeLevels(spot, spot * 1.16, spot * 0.93), capital=10_000, risk_fraction=0.01,
        sim_config=sim_cfg, risk_config=risk_cfg, out_dir=out_dir, copy_prompt=False, sensitivity=False, replay=False,
        instrument=res.config, cost_sources=res, shares_variant=variant,
    )
    ex, cmp = result.execution, result.shares_comparison
    out: dict[str, list[float | int | None]] = {}
    for name, per_h in ex.stats.items():
        for h, st in per_h.items():
            out[f"{name}|{h}"] = [st.ev_eur, st.ev_r, st.net_median, st.prob_net_loss, st.mean_financing,
                                  st.prob_exit_target, st.prob_exit_stop]
    th = ex.threshold
    out["plan"] = [ex.plan.units, ex.plan.entry_cost, ex.break_even_pct, ex.planned_loss_at_stop, th.net, th.gross]
    out["breakeven_1y"] = [result.breakeven.median("1y")[0]]
    for row in cmp.rows:
        out[f"shares|{row.horizon}"] = [row.cfd.ev_eur, row.shares.ev_eur, row.diff_eur, row.cfd.net_median,
                                        row.shares.net_median, row.shares.prob_net_loss]
    out["shares|plan"] = [cmp.committed_cfd, cmp.committed_shares, cmp.shares_plan.entry_cost, cmp.loss_at_stop_shares,
                          cmp.break_even_shares, cmp.cost_cfd_fixed, cmp.cost_shares_fixed, cmp.financing_per_bar,
                          cmp.crossing_bars]
    return out


#: Lanțul valorilor: calculate pe codul de la tag-ul ``m2-start`` (commit 5166f5e), regenerate în misiunile 4 și 5
#: (MODEL_VERSION 2 și 3, bootstrap / GARCH; restul verificat identic) — vezi istoricul fișierului.
#: Misiunea 45: profilul ``example`` avea valori ale unui broker real și a primit valori inventate (spread minim 0,15%,
#: swap long SAP.DE −0,031% / AAPL.US −0,058% pe zi, levier 1,4, comision 30.000 / 0,12% / 3, conversie 0,35%), deci
#: cifrele de intrare s-au schimbat. Valorile de mai jos au fost calculate cu ``snapshot`` pe codul de la ``m45-start``
#: (care dădea exact cifrele vechi, din istoricul fișierului, pe profilul vechi; codul programului e identic AST la
#: ``m45-final``), pe
#: fișierele noi ale exemplului. Verificate independent, din formulă: break-even = (1 + 0,00075) / (1 − 0,00075) − 1 =
#: 0,0015011258…; costul la intrare = valoarea × 0,00075; finanțarea pe bară = valoarea × 0,00031 × 365 / 252 (SAP.DE),
#: × 0,00058 (AAPL.US); marja angajată = valoarea / 1,4.
#: Regenerare (baza: tag-ul ``m45-start``, commit 90aadf9 — codul de dinaintea misiunii 45, cu fișierele noi ale
#: exemplului; dintr-un folder gol, cu variabilele din ``conftest.py``: QUANT_RISK_TODAY=2026-11-01,
#: QUANT_RISK_DATA_AGE=off):
#:     git -C <repo> archive m45-start | tar -x
#:     git -C <repo> archive <commit-ul exemplului nou> brokers/example | tar -x
#:     python -c "import json, tempfile, pathlib, tests.test_regression_m2 as t; print(json.dumps({s: t.snapshot(
#:         pathlib.Path(tempfile.mkdtemp()), s) for s in ('SAP.DE', 'AAPL.US')}))"
#: Verificat în misiunea 45: rezultatul e identic bit cu bit cu tabelul de mai jos.
GOLDEN: dict[str, dict[str, list[float | int | None]]] = {
    'SAP.DE': {
        'gbm|3m': [
            -24.143219589531785, -0.24450131238810466, -0.010359029346051343, 0.686, 22.13577532818982, 0.21, 0.574
        ],
        'gbm|1y': [
            -27.399202644639768, -0.2774750476074334, -0.010656531402312971, 0.692, 27.14108707775657, 0.308, 0.686
        ],
        'bootstrap|3m': [
            -14.009099436848029, -0.14187184873926037, -0.010148610123556712, 0.634, 23.474167267531403, 0.214, 0.526
        ],
        'bootstrap|1y': [
            -15.676259078193201, -0.15875537658681044, -0.010599636995340899, 0.644, 30.38625805931871, 0.356, 0.64
        ],
        'garch|3m': [
            -22.319823344246135, -0.22603555750721102, -0.010299552077894722, 0.678, 23.119355408629904, 0.198, 0.556
        ],
        'garch|1y': [
            -33.4944473107081, -0.33920232944959816, -0.010729393163816709, 0.698, 31.41551500331513, 0.302, 0.694
        ],
        'plan': [
            19.0, 1.0365451314096674, 0.001501125844383333, 98.74474436852302, 0.31087446019297105, 0.3043478260869568
        ],
        'breakeven_1y': [
            0.09071459393338704
        ],
        'shares|3m': [
            -22.319823344246135, 2.874778411011322, 25.19460175525746, -0.010299552077894722, -0.009674421226490244,
            0.61
        ],
        'shares|1y': [
            -27.399202644639768, 1.816336948647561, 29.21553959328733, -0.010656531402312971, -0.009674421226490244,
            0.688
        ],
        'shares|plan': [
            987.1858394377786, 1382.0601752128898, 0.0, 96.74421226490244, 0.0, 2.073090262819278, -0.0,
            0.6205559874021368, 0.0
        ],
    },
    'AAPL.US': {
        'gbm|3m': [
            -43.83238409219288, -0.44234765203099047, -0.0109329779049672, 0.722, 41.415321581774506, 0.21, 0.574
        ],
        'gbm|1y': [
            -51.51196552254187, -0.5198484516030751, -0.011387965906876577, 0.692, 50.78009840354454, 0.308, 0.686
        ],
        'bootstrap|3m': [
            -34.86939626801477, -0.35189497186491847, -0.01070101102727978, 0.67, 43.91940972634909, 0.214, 0.526
        ],
        'bootstrap|1y': [
            -42.636018975605666, -0.4302741745951967, -0.011265790851972851, 0.648, 56.85170862711243, 0.356, 0.64
        ],
        'garch|3m': [
            -42.85637887693604, -0.4324980026386417, -0.010805776956248264, 0.718, 43.255568183888215, 0.198, 0.556
        ],
        'garch|1y': [
            -61.3287731799522, -0.6189177107280597, -0.011516801629431538, 0.71, 58.777415167492826, 0.302, 0.694
        ],
        'plan': [
            19.0, 1.0365451314096674, 0.001501125844383333, 99.09035097381285, 0.3123760688521577, 0.3043478260869568
        ],
        'breakeven_1y': [
            0.20125495888150777
        ],
        'shares|3m': [
            -42.85637887693604, -6.837403238989929, 36.01897563794611, -0.010805776956248264, -0.010610573506772449,
            0.626
        ],
        'shares|1y': [
            -51.51196552254187, -7.8921189874061675, 43.61984653513571, -0.011387965906876577, -0.010610573506772449,
            0.688
        ],
        'shares|plan': [
            987.1858394377786, 1386.897385826135, 0.0, 106.10573506772448, 0.0070447976878613705, 2.0803460787391455,
            9.702062429994486, 1.1610402344943205, 6.56455833726977
        ],
    },
}


@pytest.mark.slow
@pytest.mark.parametrize("symbol", ["SAP.DE", "AAPL.US"])
def test_broker_path_numbers_unchanged(tmp_path: Path, symbol: str) -> None:
    got = snapshot(tmp_path, symbol)
    want = GOLDEN[symbol]
    assert got.keys() == want.keys()
    for key, values in want.items():
        assert got[key] == pytest.approx(values, rel=1e-12, abs=1e-12), key
