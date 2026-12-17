"""Teste calculate de mână — ancora de corectitudine a costurilor (etapa 2, misiunea 2).

Trei scenarii deterministe pe un instrument sintetic (preț de start 200 EUR, 7 unități, țintă +20%, stop −7%):
ținta atinsă la bara 10, stopul la bara 5, expirare la bara 252 — pentru CFD și pentru acțiuni reale. Formulele sunt
rescrise AICI, independent de motor (din ``instrument.py`` se importă doar configurația, planul și ``execute_paths``,
care dau cifrele de verificat; nicio funcție de calcul a costurilor), după metodologia documentată:

* spread-ul complet împărțit egal: jumătate la intrare (prețul de execuție = mid × (1 + s/2)), jumătate la ieșire
  (mid × (1 − s/2)); exemplu: un spread de 0,12% = 0,06% pe parte;
* ieșirea: pe închideri, la prima închidere dincolo de țintă/stop (gap-ul inclus); intraday, exact la nivel;
  la expirare, la închiderea ultimei bare;
* finanțarea CFD: rata zilnică × zilele calendaristice taxate (365 pe an; cu bare zilnice, 365/252 zile pe bară) ×
  valoarea poziției la închiderea dinaintea fiecărei nopți (prima noapte: la prețul de intrare);
* comisionul acțiunilor reale (valori EXEMPLU, inventate): 0% sub un plafon lunar de 50 000 EUR, peste plafon 0,15%
  cu minim 7,50 EUR, doar pe partea de peste plafon (ieșirea în aceeași lună, după intrare); taxa pe cumpărare (o taxă
  de test de 0,4%) pe valoarea
  de cumpărare; conversia valutară 0 (instrument și cont în EUR).

Motorul trebuie să dea același P&L la 0,01 EUR.
"""

from __future__ import annotations

import numpy as np
import pytest

from instrument import (
    EXIT_HORIZON,
    EXIT_STOP,
    EXIT_TARGET,
    ExecutionPlan,
    InstrumentConfig,
    TaxCharge,
    execute_paths,
)

SPOT, UNITS, CAPITAL, PPY = 200.0, 7.0, 10_000.0, 252
TARGET, STOP = 1.20, 0.93
SPREAD_CFD, SPREAD_SHARES = 0.0012, 0.001  # complet (dus-întors); valori EXEMPLU
SWAP_DAILY = 0.00015  # costul long pe zi (EXEMPLU)
CAP, PCT_ABOVE, MIN_ABOVE = 50_000.0, 0.0015, 7.5  # plafonul lunar și comisionul de peste el (EXEMPLU)
DAYS_PER_BAR = 365 / 252
TOLERANCE = 0.01  # EUR


# --------------------------------------------------------------------------- #
# Traiectoriile (prețul / prețul de start la închiderile 1..N)
# --------------------------------------------------------------------------- #
def path_target_at(bar: int, n: int = 252) -> np.ndarray:
    closes = np.linspace(1.002, 1.19, bar - 1).tolist() + [1.205]  # sub țintă, apoi închide peste ea (gap)
    closes += [1.21] * (n - bar)
    return np.array(closes)


def path_stop_at(bar: int, n: int = 252) -> np.ndarray:
    closes = np.linspace(0.995, 0.94, bar - 1).tolist() + [0.92]  # deasupra stopului, apoi închide sub el (gap)
    closes += [0.91] * (n - bar)
    return np.array(closes)


def path_expiry(n: int = 252) -> np.ndarray:
    k = np.arange(1, n + 1)
    return 1.05 + 0.08 * np.sin(k / 9.0)  # între 0,97 și 1,13: nu atinge nici ținta, nici stopul


SCENARIOS = {"țintă la bara 10": (path_target_at(10), 10), "stop la bara 5": (path_stop_at(5), 5),
             "expirare la bara 252": (path_expiry(), 252)}


# --------------------------------------------------------------------------- #
# Formulele, scrise de mână
# --------------------------------------------------------------------------- #
def hand_cfd(closes: np.ndarray, exit_bar: int, exit_mid: float | None = None) -> tuple[float, float]:
    """``(P&L net, finanțarea)`` la CFD: spread la intrare și la ieșire + finanțarea pe nopțile 1..exit_bar."""
    entry_value = UNITS * SPOT * (1 + SPREAD_CFD / 2)
    mid = closes[exit_bar - 1] if exit_mid is None else exit_mid
    exit_value = UNITS * SPOT * mid * (1 - SPREAD_CFD / 2)
    prior_closes = [1.0] + list(closes[:exit_bar - 1])  # valoarea poziției înaintea fiecărei nopți
    financing = sum(UNITS * SPOT * c * SWAP_DAILY * DAYS_PER_BAR for c in prior_closes)
    return exit_value - entry_value - financing, financing


def omi_commission(value: float, turnover_before: float) -> float:
    """Comisionul acțiunilor reale: 0% sub plafonul lunar CAP; peste, PCT_ABOVE cu minimul MIN_ABOVE, pe partea de
    peste."""
    above = min(value, max(0.0, turnover_before + value - CAP))
    return 0.0 if above <= 0 else max(PCT_ABOVE * above, MIN_ABOVE)


def hand_shares(closes: np.ndarray, exit_bar: int, turnover: float = 0.0, buy_tax: float = 0.0) -> float:
    entry_value = UNITS * SPOT * (1 + SPREAD_SHARES / 2)
    exit_value = UNITS * SPOT * closes[exit_bar - 1] * (1 - SPREAD_SHARES / 2)
    commission_in = omi_commission(entry_value, turnover)
    commission_out = omi_commission(exit_value, turnover + entry_value)
    return exit_value - entry_value - commission_in - commission_out - buy_tax * entry_value


# --------------------------------------------------------------------------- #
# Motorul
# --------------------------------------------------------------------------- #
def cfd_config() -> InstrumentConfig:
    return InstrumentConfig("cfd", spread_pct=SPREAD_CFD, financing_daily_rate=SWAP_DAILY, swap_days_per_year=365,
                            leverage=5.0, margin_closeout_level=0.5, commission_pct=0.0, commission_min_eur=0.0)


def shares_config(turnover: float = 0.0, taxes: tuple[TaxCharge, ...] = ()) -> InstrumentConfig:
    return InstrumentConfig("shares", spread_pct=SPREAD_SHARES, commission_pct=0.0, commission_min_eur=0.0,
                            commission_threshold_eur=CAP, commission_pct_above=PCT_ABOVE,
                            commission_min_above_eur=MIN_ABOVE, monthly_turnover_eur=turnover, taxes=taxes)


def run(cfg: InstrumentConfig, closes: np.ndarray, touch: dict | None = None) -> dict[str, float]:
    plan = ExecutionPlan(instrument=cfg, capital=CAPITAL, units=UNITS, spot=SPOT, target_ratio=TARGET,
                         stop_ratio=STOP, periods_per_year=PPY)
    out = execute_paths(closes[None, :], plan, {"1y": len(closes)}, touch)["1y"]
    return {k: float(v[0]) for k, v in out.items()}


EXPECTED_CODE = {"țintă la bara 10": EXIT_TARGET, "stop la bara 5": EXIT_STOP, "expirare la bara 252": EXIT_HORIZON}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_cfd_matches_hand_calculation(name: str) -> None:
    closes, bar = SCENARIOS[name]
    got = run(cfd_config(), closes)
    want, financing = hand_cfd(closes, bar)
    assert got["exit_code"] == EXPECTED_CODE[name] and got["bars_held"] == bar
    assert abs(got["financing"] - financing) <= TOLERANCE
    assert abs(got["pnl"] - want) <= TOLERANCE, (got["pnl"], want)
    assert abs(got["net_return"] - want / CAPITAL) <= TOLERANCE / CAPITAL


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_shares_match_hand_calculation(name: str) -> None:
    closes, bar = SCENARIOS[name]
    got = run(shares_config(), closes)
    assert got["exit_code"] == EXPECTED_CODE[name] and got["bars_held"] == bar
    assert got["financing"] == 0.0  # acțiunile reale nu au finanțare
    assert abs(got["pnl"] - hand_shares(closes, bar)) <= TOLERANCE


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_shares_above_monthly_cap_with_buy_tax(name: str) -> None:
    """Rulaj lunar 49 500 EUR: intrarea trece de plafon (minimul de 7,50 EUR), ieșirea e integral peste plafon; plus o
    taxă de test de 0,4% la cumpărare."""
    closes, bar = SCENARIOS[name]
    tax = (TaxCharge("FTT test", "buy", 0.004),)
    got = run(shares_config(turnover=49_500.0, taxes=tax), closes)
    want = hand_shares(closes, bar, turnover=49_500.0, buy_tax=0.004)
    assert abs(got["pnl"] - want) <= TOLERANCE, (got["pnl"], want)
    assert omi_commission(UNITS * SPOT * (1 + SPREAD_SHARES / 2), 49_500.0) == 7.5  # 900,70 EUR peste plafon → minimul


def test_cfd_intraday_exit_is_exactly_at_the_level() -> None:
    """Intraday: nivelul atins în pasul 10 → ieșire exact la țintă (fără gap), nu la închiderea de 1,205."""
    closes, bar = SCENARIOS["țintă la bara 10"]
    hit = np.zeros((1, len(closes)), dtype=bool)
    hit[0, bar - 1] = True
    got = run(cfd_config(), closes, {"target": hit, "stop": np.zeros_like(hit)})
    want, _ = hand_cfd(closes, bar, exit_mid=TARGET)
    assert got["exit_code"] == EXIT_TARGET and got["exit_ratio"] == pytest.approx(TARGET)
    assert abs(got["pnl"] - want) <= TOLERANCE


def test_numbers_in_plain_euros() -> None:
    """Cifrele scenariului „țintă la bara 10” scrise explicit (verificare de ordin de mărime, în EUR)."""
    closes, bar = SCENARIOS["țintă la bara 10"]
    want, financing = hand_cfd(closes, bar)
    # intrare 1 401,75; ieșire 7 × 200 × 1,205 × 0,99875 = 1 684,89; finanțare ≈ 10 nopți × ~1 470 × 0,0217% ≈ 3,3 EUR
    assert UNITS * SPOT * (1 + SPREAD_CFD / 2) == pytest.approx(1400.84)  # 1 400 × 1,0006
    assert UNITS * SPOT * 1.205 * (1 - SPREAD_CFD / 2) == pytest.approx(1685.9878)  # 1 687 × 0,9994
    assert 2.8 < financing < 3.8 and want == pytest.approx(1685.9878 - 1400.84 - financing)
