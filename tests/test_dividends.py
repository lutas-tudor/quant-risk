"""Randamentul din dividende estimat din prețul ajustat (etapa 6, misiunea 2) și reținerile pe dividende din profilul
brokerului: informativ, fără efect asupra valorii așteptate."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from broker import BrokerError, load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig
from dividends import MAX_YIELD, DividendYield, dividend_yield, dividends_from_prices, ttm_yield
from pipeline import build_configs, run_full_analysis
from shares_compare import DividendInfo, comparison_lines, dividend_lines, method_lines, shares_variant
from sizing import TradeLevels

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)


def series(days: int = 800, dividends: dict[int, float] | None = None, split_at: int | None = None,
           price: float = 100.0) -> pd.DataFrame:
    """Prețuri sintetice cu dividende CUNOSCUTE (sume pe acțiune, la poziția zilei ex-dividend) și, opțional, un split
    2:1 neajustat în ``Close`` (ca la un furnizor de prețuri brute); ``Adj Close`` e ajustat pentru ambele."""
    idx = pd.bdate_range("2023-01-02", periods=days)
    rng = np.random.default_rng(1)
    raw = price * np.exp(np.cumsum(rng.normal(0, 0.01, days)))
    close = raw.copy()
    if split_at is not None:
        close[split_at:] = close[split_at:] / 2  # prețul cotat se înjumătățește, valoarea nu
    adj = raw.copy()  # continuu peste split
    for day, amount in sorted((dividends or {}).items(), reverse=True):
        adj[:day] *= 1 - amount / close[day - 1]  # ajustarea înapoi, ca la Yahoo
    return pd.DataFrame({"Close": close, "Adj Close": adj}, index=idx)


def test_known_dividends_are_recovered() -> None:
    divs = {500: 0.8, 560: 0.8, 620: 0.8, 680: 0.8, 740: 0.8, 100: 5.0}  # ultimele 12 luni: 0,8 × 4 (+ unul vechi)
    frame = series(dividends=divs)
    got = dividends_from_prices(frame)
    assert list(got.index) == [frame.index[d] for d in sorted(divs)]
    assert got.to_numpy() == pytest.approx([divs[d] for d in sorted(divs)], rel=1e-9)
    y = ttm_yield(frame)
    last_year = [d for d in divs if frame.index[d] > frame.index[-1] - pd.Timedelta(days=365)]
    assert y.source == "estimat" and y.n_dividends == len(last_year) == 4
    assert y.value == pytest.approx(0.8 * 4 / frame["Close"].iloc[-1], rel=1e-9)
    assert y.label.endswith("pe an (estimat din preț ajustat, înainte de taxe)")  # misiunea 5: eticheta rezervei


def test_no_dividends_is_zero() -> None:
    y = ttm_yield(series())
    assert y.known and y.value == 0.0 and y.n_dividends == 0


def test_unadjusted_split_is_not_a_dividend() -> None:
    frame = series(split_at=600, dividends={700: 0.4, 760: 0.4})
    y = ttm_yield(frame)
    assert y.n_dividends == 2  # saltul de ×2 al raportului la split e ignorat
    assert y.value == pytest.approx(0.8 / frame["Close"].iloc[-1], rel=1e-9)


def test_out_of_range_and_short_history_are_unknown() -> None:
    huge = series(dividends={700: 9.0, 760: 9.0})  # ~18% pe an: peste limita de 15%
    y = ttm_yield(huge)
    assert not y.known and y.label.startswith("yield necunoscut") and MAX_YIELD == 0.15
    assert not ttm_yield(series(days=200)).known  # sub 12 luni de istoric
    assert not ttm_yield(series().drop(columns=["Adj Close"])).known


def test_prices_in_pence_give_no_estimate() -> None:
    y = ttm_yield(series(dividends={700: 0.8}), minor_unit=True)
    assert not y.known and "pence" in y.label
    assert dividend_yield(series(), manual=0.04, minor_unit=True).value == 0.04  # valoarea ta rămâne


def test_manual_yield_has_priority() -> None:
    y = dividend_yield(series(dividends={700: 0.8}), manual=0.031)
    assert (y.value, y.source) == (0.031, "manual") and y.label == "3,10% pe an (dat de tine)"


# --------------------------------------------------------------------------- #
# Reținerile din profilul brokerului și afișarea lor în comparație (fără efect asupra EV)
# --------------------------------------------------------------------------- #
def test_rules_match_by_market_category_currency_and_region(tmp_path: Path) -> None:
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "example")
    path = root / "example" / "profile.toml"
    path.write_text(path.read_text(encoding="utf-8") + """
[[dividend_tax]]
name = "UK local (inventat)"
categories = ["acțiuni"]
countries = ["UK"]
rate = 0.02
document = "tarife"

[[dividend_tax]]
name = "UK în USD (inventat)"
categories = ["acțiuni"]
countries = ["UK"]
currencies = ["USD"]
rate = 0.12
document = "tarife"
""", encoding="utf-8")
    b = load_broker("example", root)
    assert b.dividend_rule("VOD.L", "cfd", "acțiuni", "GBP").name == "UK local (inventat)"
    assert b.dividend_rule("XYZ.UK", "cfd", "acțiuni", "USD").name == "UK în USD (inventat)"  # cea mai specifică
    assert b.dividend_rule("EXSA.DE", "cfd", "etf", "EUR").rate == 0.08  # regiunea „europe” (rata inventată a exemplului)
    assert b.dividend_rule("SPY", "cfd", "etf", "USD") is None  # ETF din SUA: nicio regulă în exemplu
    assert b.dividend_rule("SAP.DE", "shares", "acțiuni", "EUR") is None  # regulile sunt pentru CFD
    bad = path.read_text(encoding="utf-8").replace("rate = 0.12", "rate = 12").replace(
        'name = "UK local (inventat)"\n', 'name = "UK local (inventat)"\nregion = "asia"\n')
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(BrokerError, match="region|rate"):
        load_broker("example", root)


def test_resolution_carries_the_rule_and_the_shares_policy() -> None:
    example = load_broker("example", BROKERS)
    res = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    assert res.dividend_rule.name == "Acțiuni CFD Germania (EXEMPLU) / German share CFDs (EXAMPLE)" and res.dividend_rule.rate == 0.25
    assert res.dividend_policy.examples == {"DE": 0.26}


class _Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):
        frame = series(days=1500, dividends={1300: 1.0, 1430: 1.0})
        frame["Open"] = frame["High"] = frame["Low"] = frame["Close"]
        frame["Volume"] = 1e6
        return frame


def _analysis(tmp_path: Path, symbol: str, dividend: float | None):  # type: ignore[no-untyped-def]
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [_Provider()])
    p = float(manager.load(symbol).frame["Adj Close"].iloc[-1])
    example = load_broker("example", BROKERS)
    res = resolve_instrument_config(symbol, example, kind="cfd", today=TODAY)
    variant = shares_variant(symbol, res.config, res, example, {}, {}, today=TODAY)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=4)
    return run_full_analysis(symbol, manager, levels=TradeLevels(p, p * 1.15, p * 0.93), capital=10_000,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "out", copy_prompt=False,
                             sensitivity=False, replay=False, instrument=res.config, cost_sources=res,
                             shares_variant=variant, dividend_yield_pct=dividend)


@pytest.mark.slow
def test_dividend_retention_is_deducted_from_the_ev(tmp_path: Path) -> None:
    # misiunea 4 (B3): înainte EV-ul nu depindea de randamentul din dividende (test „do_not_change_the_ev”); acum
    # reținerea brokerului (CFD: 25% × randament, acțiuni: rata țării) se scade zilnic din P&L, deci EV-ul scade exact cu
    # media reținerii pe aceleași traiectorii (ieșirile nu se schimbă)
    res_given = _analysis(tmp_path / "a", "SAP.DE", 0.02)
    res_zero = _analysis(tmp_path / "z", "SAP.DE", 0.0)
    for model, by_h in res_given.execution.stats.items():
        g, z = by_h["1y"], res_zero.execution.stats[model]["1y"]
        assert g.mean_dividend_tax > 0 and z.mean_dividend_tax == 0
        assert g.ev_eur == pytest.approx(z.ev_eur - g.mean_dividend_tax, abs=1e-6)
    given = res_given.shares_comparison
    info = given.dividends
    assert info.dividend_yield.source == "manual" and info.position_value == pytest.approx(given.shares_plan.notional)
    head, cfd, shares = dividend_lines(info)
    # misiunea 5 (3.4): rânduri separate pe fiecare parte, cu starea și sursa ratei
    assert head == "Dividende: randament 2,00% pe an (dat de tine); fără date ex-dividend: reținerea se scade uniform pe an."
    assert cfd.startswith("Reținerea dividendului · CFD: 25% — documentat (") and "Acțiuni CFD Germania (EXEMPLU) / German share CFDs (EXAMPLE)" in cfd
    assert shares.startswith("Reținerea dividendului · acțiuni reale: 26% — documentat (")
    estimated = _analysis(tmp_path / "b", "SAP.DE", None).shares_comparison
    assert estimated.dividends.dividend_yield.source == "estimat"  # din prețul ajustat (dividende sintetice)
    assert [head, cfd, shares] == comparison_lines(given)[-3:]  # aceleași fraze în raport, prompt și aplicație
    assert any("Prețurile ajustate includ dividendele brute" in x for x in method_lines(given))


def test_unknown_yield_and_no_broker() -> None:
    unknown = DividendInfo(DividendYield(None, "necunoscut", note="x"), None, None, "DE", 1000.0)
    lines = dividend_lines(unknown)
    assert lines[0] == "Dividende: yield necunoscut (x); nicio reținere scăzută (randament necunoscut)."
    assert "CFD: 0% — neconfirmat" in lines[1] and "acțiuni reale: 0% — neconfirmat" in lines[2]
    none = DividendInfo(DividendYield(0.03, "manual"), None, None, "DE", 1000.0, broker_known=False)
    assert dividend_lines(none) == ["Dividende: randament 3,00% pe an (dat de tine); ratele reținute pe dividende nu "
                                    "sunt cunoscute fără un profil de broker: nicio reținere scăzută."]
