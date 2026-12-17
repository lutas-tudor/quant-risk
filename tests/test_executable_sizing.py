"""Misiunea 5, etapa 2: dimensionarea executabilă — ce plătește contul la intrare nu depășește capitalul.

Acțiuni / ETF: valoarea (cu jumătatea de spread) + comision + taxe locale (FTT) + conversia valutară pe valoare;
CFD: marja + costurile de intrare. Cantitatea e rotunjită în jos la pasul permis; o limitare de capital e spusă
(„Limitat de capital”, cu riscul efectiv în EUR și în % din cont); fără stop, acțiunile cer o alocare explicită."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from alerts import BLOCKS
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig, TaxCharge, build_plan, entry_cash, max_affordable_units
from pipeline import build_configs, executable_sizing, run_full_analysis
from sizing import TradeLevels

FTT_FR = TaxCharge(name="FTT Franța", side="buy", pct=0.004)
SHARES_FR = InstrumentConfig("shares", taxes=(FTT_FR,))


# --------------------------------------------------------------------------- #
# 2.1 / 2.2 — cazul MC.FR: capital / preț + FTT depășea contul
# --------------------------------------------------------------------------- #
def test_mc_fr_case_full_allocation_fits_the_account_with_ftt() -> None:
    # înainte: 21 acțiuni × 476 = 9 996 + FTT 39,98 = 10 035,98 EUR plătiți dintr-un cont de 10 000 EUR
    plan, warnings = build_plan(SHARES_FR, 476.0, TradeLevels(None, 560.0, None), 252, capital=10_000.0,
                                notional=10_000.0)
    assert plan is not None and plan.units == 20
    assert entry_cash(plan) <= 10_000.0 and entry_cash(plan) == pytest.approx(20 * 476 * 1.004)
    limited = [w for w in warnings if w.startswith("Limitat de capital")]
    assert len(limited) == 1 and "taxe locale" in limited[0] and "10.035,98 EUR" in limited[0]


def test_max_affordable_units_solves_the_inequality_with_commission_minimum_and_fx() -> None:
    cfg = InstrumentConfig("shares", spread_pct=0.002, commission_pct=0.001, commission_min_eur=5.0,
                           fx_fee_pct=0.0032, fx_fee_on="value", taxes=(FTT_FR,))
    units = max_affordable_units(cfg, 37.3, 1_000.0, lot=1.0)
    cash = lambda u: entry_cash(cfg=cfg, units=u, spot_eur=37.3)  # noqa: E731
    assert cash(units) <= 1_000.0 < cash(units + 1)
    frac = max_affordable_units(cfg, 37.3, 1_000.0, lot=0.0001)
    assert cash(frac) <= 1_000.0 < cash(frac + 0.0001) and abs(frac / 0.0001 - round(frac / 0.0001)) < 1e-6


def test_risk_sizing_beyond_capital_is_limited_and_says_the_effective_risk(tmp_path: Path) -> None:
    class Provider:
        name = "p"

        def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
            idx = pd.bdate_range("2019-01-01", periods=1500)
            c = 400 * np.exp(np.cumsum(np.random.default_rng(2).normal(0, 0.012, len(idx))))
            return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(dm.load("MC.FR").frame["Adj Close"].iloc[-1])
    capital = 20 * p  # 20 acțiuni încap exact ca valoare; cu FTT 0,4% nu mai încap (ca la MC.PA la 476 EUR)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=4)
    res = run_full_analysis("MC.FR", dm, levels=TradeLevels(p, p * 1.15, p * 0.995), capital=capital,
                            sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                            sensitivity=False, replay=False, instrument=SHARES_FR)
    plan = res.execution.plan
    assert entry_cash(plan) <= capital and plan.units == 19
    assert res.sizing.shares == plan.units  # dimensionarea afișată = cantitatea simulată
    note = res.alerts.get("capital_limited")
    assert note is not None and "Riscul efectiv asumat la stop" in note.text and "% din cont" in note.text
    assert "dimensionarea cerea 20 de acțiuni" in note.text  # 40 după risc, 20 după valoare, 19 după costuri
    html = res.html_path.read_text(encoding="utf-8")
    assert html.count("20 de acțiuni") == 1  # cantitatea neexecutabilă apare doar în avertisment, nu ca rezultat


def test_cfd_margin_plus_entry_costs_fit_the_account() -> None:
    cfd = InstrumentConfig("cfd", leverage=5.0, spread_pct=0.004, commission_fixed_eur=3.0)
    plan, warnings = build_plan(cfd, 100.0, TradeLevels(100.0, 110.0, 99.9), 252, capital=1_000.0)
    margin = plan.notional / cfd.effective_leverage
    assert margin + plan.entry_cost <= 1_000.0 + 1e-9 and entry_cash(plan) == pytest.approx(margin + plan.entry_cost)
    assert any(w.startswith("Limitat de capital") for w in warnings)


def test_shares_without_stop_need_an_explicit_allocation() -> None:
    plan, warnings = build_plan(SHARES_FR, 476.0, TradeLevels(None, 560.0, None), 252, capital=10_000.0)
    assert plan is None and any(w.startswith("Fără alocare") for w in warnings)
    plan, _ = build_plan(SHARES_FR, 476.0, TradeLevels(None, 560.0, None), 252, capital=10_000.0,
                         allocation=0.25)
    assert plan is not None and plan.sizing_basis == "explicit" and plan.notional <= 2_500.0
    etf, w = build_plan(InstrumentConfig("etf"), 50.0, TradeLevels(), 252, capital=10_000.0)
    assert etf is None and any(x.startswith("Fără alocare") for x in w)
    cfd, w = build_plan(InstrumentConfig("cfd", leverage=5.0), 100.0, TradeLevels(), 252, capital=10_000.0)
    assert cfd is not None and cfd.sizing_basis == "conservative"  # CFD: 1× capitalul, ca în misiunea 4


@pytest.mark.slow
def test_pipeline_shares_without_stop_and_allocation_shows_no_net_figures(tmp_path: Path) -> None:
    class Provider:
        name = "p"

        def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
            idx = pd.bdate_range("2019-01-01", periods=1500)
            c = 50 * np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.01, len(idx))))
            return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=4)
    res = run_full_analysis("SAP.DE", dm, capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                            out_dir=tmp_path / "o", copy_prompt=False, sensitivity=False, replay=False,
                            instrument=InstrumentConfig("shares", spread_pct=0.001))
    assert res.execution is None
    first = res.alerts.items[0]
    assert first.key == "allocation" and first.severity == BLOCKS and "--allocation-pct" in first.text
    res = run_full_analysis("SAP.DE", dm, capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                            out_dir=tmp_path / "o2", copy_prompt=False, sensitivity=False, replay=False,
                            instrument=InstrumentConfig("shares", spread_pct=0.001), allocation=0.3)
    assert res.execution is not None and res.execution.plan.notional <= 3_000.0


# --------------------------------------------------------------------------- #
# 2.5 — proprietatea: totalul plătit la intrare ≤ capitalul, pentru orice combinație
# --------------------------------------------------------------------------- #
def _random_config(rng: np.random.Generator) -> InstrumentConfig:
    kind = rng.choice(["shares", "etf", "cfd"])
    kw: dict = {"spread_pct": float(rng.choice([0.0, rng.uniform(0, 0.01)]))}
    if rng.random() < 0.6:
        kw.update(commission_pct=float(rng.uniform(0, 0.005)), commission_min_eur=float(rng.choice([0.0, 1.0, 5.0, 10.0])))
    if rng.random() < 0.3:
        kw["commission_fixed_eur"] = float(rng.uniform(0, 8))
    if rng.random() < 0.4:
        kw.update(fx_fee_pct=float(rng.uniform(0, 0.01)), fx_fee_on=str(rng.choice(["value", "pnl"])))
    if rng.random() < 0.4:
        kw["taxes"] = (TaxCharge(name="taxă", side=str(rng.choice(["buy", "both"])), pct=float(rng.uniform(0, 0.01))),)
    if rng.random() < 0.3:
        kw["fractional_shares"] = True
    if kind == "cfd":
        kw["leverage"] = float(rng.choice([1.0, 2.0, 5.0, 10.0, 20.0]))
    return InstrumentConfig(str(kind), **kw)


def test_property_total_paid_at_entry_never_exceeds_capital() -> None:
    rng = np.random.default_rng(20261023)
    checked = 0
    for _ in range(3000):
        cfg = _random_config(rng)
        price = float(np.exp(rng.uniform(np.log(0.05), np.log(5000))))
        capital = float(np.exp(rng.uniform(np.log(50), np.log(1e6))))
        fx = float(rng.choice([1.0, rng.uniform(0.005, 2.0)]))
        stop = price * float(rng.uniform(0.5, 0.999)) if rng.random() < 0.7 else None
        risk = float(rng.uniform(0.001, 0.2))
        max_pos = float(rng.choice([1.0, rng.uniform(0.05, 1.0)]))
        mode = rng.integers(0, 3)
        kw: dict = {}
        if mode == 1:
            kw["notional"] = float(capital * rng.uniform(0.1, 3.0))
        elif mode == 2:
            kw["allocation"] = float(rng.uniform(0.01, 1.0))
        plan, _ = build_plan(cfg, price, TradeLevels(price if stop else None, None, stop), 252, capital=capital,
                             risk_fraction=risk, max_position_fraction=max_pos, fx_rate=fx, **kw)
        if plan is not None:
            assert entry_cash(plan) <= capital + 1e-6, (cfg, price, capital, fx, stop, kw)
            checked += 1
        if stop is not None:  # aceeași proprietate pe calea pipeline-ului (dimensionarea afișată în raport)
            s = executable_sizing(cfg, TradeLevels(price, None, stop), capital, risk, max_pos, cfg.lot_size, fx)
            if s.shares > 0:
                cash = entry_cash(cfg=cfg, units=s.shares, spot_eur=price * fx)
                assert cash <= capital + 1e-6, (cfg, price, capital, fx, stop)
                assert s.shares * (price - stop) * fx <= capital * risk + 1e-6  # nu riscă peste buget
    assert checked > 1500


@pytest.mark.slow
def test_shares_comparison_is_not_shown_when_the_same_quantity_is_not_payable(tmp_path: Path) -> None:
    # CFD dimensionat după risc la levier 5 → aceeași cantitate ca acțiuni reale ar cere mai mult decât contul
    from shares_compare import SharesVariant

    class Provider:
        name = "p"

        def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
            idx = pd.bdate_range("2019-01-01", periods=1500)
            c = 100 * np.exp(np.cumsum(np.random.default_rng(5).normal(0, 0.01, len(idx))))
            return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(dm.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=4)
    variant = SharesVariant(InstrumentConfig("shares", taxes=(FTT_FR,)), "test", "test")
    res = run_full_analysis("SAP.DE", dm, levels=TradeLevels(p, p * 1.1, p * 0.99), capital=10_000.0, risk_fraction=0.03,
                            sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                            sensitivity=False, replay=False, instrument=InstrumentConfig("cfd", leverage=5.0),
                            shares_variant=variant)
    assert res.execution.plan.notional > 10_000.0  # CFD: executabil (marja ≤ capital)
    assert entry_cash(res.execution.plan) <= 10_000.0
    assert res.shares_comparison is None
    note = res.alerts.get("shares_not_payable")
    assert note is not None and "nu e afișată" in note.text
    html = res.html_path.read_text(encoding="utf-8")
    assert "CFD sau acțiuni reale?" not in html and "NEEXECUTABIL" not in html
