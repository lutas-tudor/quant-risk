"""Baza taxei de conversie valutară, verificată cu un calcul de mână (regula din documentele brokerului; rata de aici, 0,32%, e inventată):

* CFD (``fx_fee_on = "pnl"``): 0,32% din REZULTATUL tranzacției — |valoarea la ieșire − valoarea la intrare| la prețurile
  de execuție (cu spread-ul) —, la închidere; swap-ul (finanțarea) se convertește la cursul mediu, fără markup,
  deci NU intră în bază (înainte de etapa 1 a misiunii 2 intra);
* acțiuni reale (``fx_fee_on = "value"``): 0,32% din valoarea fiecărei tranzacții, la cumpărare ȘI la vânzare.
"""

from __future__ import annotations

import numpy as np
import pytest

from instrument import EXIT_TARGET, ExecutionPlan, InstrumentConfig, execute_paths

UNITS, SPOT, CAPITAL, PPY = 10.0, 100.0, 10_000.0, 252
#: Prețul relativ la închiderile 1..12: urcă încet, apoi închide peste țintă (1.20) la a 10-a închidere (indexul 9).
PATH = np.array([[1.01, 1.02, 1.03, 1.04, 1.05, 1.06, 1.07, 1.08, 1.09, 1.21, 1.22, 1.23]])


def plan(cfg: InstrumentConfig) -> ExecutionPlan:
    return ExecutionPlan(instrument=cfg, capital=CAPITAL, units=UNITS, spot=SPOT, target_ratio=1.20, stop_ratio=0.90,
                         periods_per_year=PPY)


def test_cfd_fee_is_on_the_trade_result_without_financing() -> None:
    cfg = InstrumentConfig("cfd", spread_pct=0.003, financing_daily_rate=0.0002, swap_days_per_year=365, leverage=5.0,
                           fx_fee_pct=0.0032, fx_fee_on="pnl")
    out = execute_paths(PATH, plan(cfg), {"1m": 12})["1m"]
    assert out["exit_code"][0] == EXIT_TARGET and out["bars_held"][0] == 10
    notional = UNITS * SPOT
    entry_value = notional * (1 + 0.0015)  # jumătate de spread la intrare (0,15%)
    exit_value = notional * 1.21 * (1 - 0.0015)  # ieșire la închiderea de peste țintă, jumătate de spread
    per_bar = 0.0002 * 365 / PPY  # rata zilnică × zile calendaristice pe bară
    nights = 1 + PATH[0, :9].sum()  # nopțile 1..10, fiecare pe valoarea închiderii precedente (prima: la intrare)
    financing = per_bar * notional * nights
    result = exit_value - entry_value
    fee = 0.0032 * abs(result)  # fără finanțare în bază
    assert out["financing"][0] == pytest.approx(financing, rel=1e-12)
    assert out["pnl"][0] == pytest.approx(result - financing - fee, abs=1e-9)
    old_rule = result - financing - 0.0032 * abs(result - financing)  # formula de dinainte (finanțarea în bază)
    assert abs(out["pnl"][0] - old_rule) > 1e-4  # diferența e reală: 0,32% × finanțarea


def test_cfd_fee_on_a_loss_uses_the_absolute_result() -> None:
    cfg = InstrumentConfig("cfd", spread_pct=0.003, financing_daily_rate=0.0002, swap_days_per_year=365, leverage=5.0,
                           fx_fee_pct=0.0032, fx_fee_on="pnl")
    p = plan(cfg)
    exit_value = UNITS * SPOT * 0.9 * (1 - 0.0015)
    result = exit_value - p.entry_value
    financing = 0.0002 * 365 / PPY * UNITS * SPOT * 5  # 5 bare la preț constant (pnl_at: prețul de start)
    assert p.pnl_at(0.9, bars_held=5) == pytest.approx(result - financing - 0.0032 * abs(result), abs=1e-9)


def test_shares_fee_is_on_both_trade_values() -> None:
    cfg = InstrumentConfig("shares", spread_pct=0.001, fx_fee_pct=0.0032, fx_fee_on="value")
    out = execute_paths(PATH, plan(cfg), {"1m": 12})["1m"]
    notional = UNITS * SPOT
    entry_value = notional * (1 + 0.0005)
    exit_value = notional * 1.21 * (1 - 0.0005)
    fee = 0.0032 * (entry_value + exit_value)  # la cumpărare și la vânzare
    assert out["pnl"][0] == pytest.approx(exit_value - entry_value - fee, abs=1e-9)


def test_no_fee_without_fx_fee() -> None:
    cfg = InstrumentConfig("cfd", spread_pct=0.003, financing_daily_rate=0.0002, swap_days_per_year=365, leverage=5.0)
    out = execute_paths(PATH, plan(cfg), {"1m": 12})["1m"]
    notional = UNITS * SPOT
    financing = 0.0002 * 365 / PPY * notional * (1 + PATH[0, :9].sum())
    expected = notional * 1.21 * (1 - 0.0015) - notional * (1 + 0.0015) - financing
    assert out["pnl"][0] == pytest.approx(expected, abs=1e-9)
