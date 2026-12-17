"""Misiunea 5, etapa 3: dividendele în numerar din sursa de date (cu datele ex-dividend), reținerea la datele proiectate
(nu uniform pe an), tratamentul simetric CFD / acțiuni reale cu starea fiecărei rate și impozitele spuse o dată."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from broker import BrokerError, load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig, ProviderError
from dividends import (CASH_SOURCE, ESTIMATE_LABEL, DividendEvent, cash_dividend_yield, dividend_yield,
                       project_events)
from instrument import ExecutionPlan, InstrumentConfig, execute_paths
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels
from test_platform_confirmations import PLATFORM, PROFILE, make

IDX = pd.bdate_range("2021-01-04", "2025-12-31")
PRICE = 100.0


def frame(price: float = PRICE) -> pd.DataFrame:
    c = np.exp(np.cumsum(np.random.default_rng(7).normal(0, 0.01, len(IDX))))
    c = c / c[-1] * price  # ultima închidere exact ``price``
    return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=IDX)


DIVS = pd.Series([1.5, 1.0, 2.0, 1.2], index=pd.to_datetime(["2024-05-15", "2024-11-14", "2025-05-15", "2025-11-14"]))


class Provider:
    name = "fals"

    def __init__(self, divs: pd.Series | None = DIVS) -> None:
        self.divs, self.offline, self.div_calls = divs, False, 0

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        f = frame()
        return f if start is None else f[f.index >= pd.Timestamp(start)]

    def fetch_dividends(self, symbol):  # type: ignore[no-untyped-def]
        self.div_calls += 1
        if self.offline:
            raise ProviderError("fără rețea")
        return self.divs


# --------------------------------------------------------------------------- #
# 3.1 — seria de dividende în numerar, cache, fallback, unități
# --------------------------------------------------------------------------- #
def test_cash_series_is_read_cached_and_used_for_the_yield(tmp_path: Path) -> None:
    provider = Provider()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [provider])
    got = dm.load_dividends("SAP.DE")
    assert got is not None and list(got.series) == list(DIVS) and provider.div_calls == 1
    provider.offline = True
    again = dm.load_dividends("SAP.DE")  # din cache, fără rețea
    assert again is not None and list(again.series) == list(DIVS)
    y = cash_dividend_yield(again.series, frame())
    assert y.source == CASH_SOURCE and y.value == pytest.approx((2.0 + 1.2) / PRICE)  # ultimele 12 luni / preț
    assert [e.ex_date for e in y.events] == [pd.Timestamp("2025-05-15"), pd.Timestamp("2025-11-14")]
    assert "numerar" in y.label and "estimat" not in y.label


def test_fallback_is_marked_estimated_from_adjusted_price() -> None:
    y = dividend_yield(frame(), None, cash=None)  # fără serie în numerar → estimarea din prețul ajustat
    assert y.source == "estimat" and "estimat din preț ajustat" in ESTIMATE_LABEL and ESTIMATE_LABEL in y.label


def test_pence_listing_with_dividends_in_pounds_is_converted_and_the_unit_is_written() -> None:
    gbp = pd.Series([0.02, 0.025], index=pd.to_datetime(["2025-06-05", "2025-11-20"]))  # lire, prețul în pence
    y = cash_dividend_yield(gbp, frame(70.0), minor_unit=True)
    assert y.value == pytest.approx(4.5 / 70.0)
    assert [e.amount for e in y.events] == pytest.approx([2.0, 2.5]) and "× 100" in y.note and "pence" in y.unit
    pence = pd.Series([2.0, 2.5], index=gbp.index)  # deja în pence
    assert cash_dividend_yield(pence, frame(70.0), minor_unit=True).value == pytest.approx(4.5 / 70.0)


# --------------------------------------------------------------------------- #
# 3.2 — datele ex-dividend proiectate; reținerea la acele date
# --------------------------------------------------------------------------- #
def test_projection_same_month_and_day_and_bars_in_the_horizon() -> None:
    events = (DividendEvent(pd.Timestamp("2025-05-15"), 2.0), DividendEvent(pd.Timestamp("2025-11-14"), 1.2))
    proj = project_events(events, pd.Timestamp("2025-12-31"), horizon_years=1.0, periods_per_year=252)
    assert [(p.ex_date.date(), p.amount) for p in proj] == [(dt.date(2026, 5, 15), 2.0), (dt.date(2026, 11, 14), 1.2)]
    assert proj[0].bar == np.busday_count("2026-01-01", "2026-05-16")  # zile lucrătoare din (as_of, ex-date]
    two = project_events(events, pd.Timestamp("2025-12-31"), horizon_years=2.0, periods_per_year=252)
    assert len(two) == 4 and two[-1].ex_date.date() == dt.date(2027, 11, 14)


def test_retention_is_charged_at_the_ex_date_not_uniformly() -> None:
    cfd = InstrumentConfig("cfd", leverage=5.0)
    plan = ExecutionPlan(instrument=cfd, capital=10_000.0, units=10.0, spot=100.0, target_ratio=None, stop_ratio=None,
                         periods_per_year=252, dividend_events=((50, 0.5),))  # 0,50 EUR reținut pe acțiune la bara 50
    ratio = np.ones((3, 100))
    before = execute_paths(ratio, plan, {"h": 49})["h"]["dividend_tax"]
    after = execute_paths(ratio, plan, {"h": 50})["h"]["dividend_tax"]
    assert np.all(before == 0) and np.allclose(after, 5.0)


# --------------------------------------------------------------------------- #
# 3.3 / 3.4 — reținerea la acțiuni reale din platform.toml, cu stare; asimetria spusă o dată
# --------------------------------------------------------------------------- #
DIV_PROFILE = PROFILE + """
[[documents]]
key = "fees"
title = "Tarife"
valid_from = 2026-08-03
retrieved_at = 2026-08-10

[[dividend_tax]]
name = "Acțiuni CFD Germania"
kinds = ["cfd"]
countries = ["DE"]
rate = 0.17125
document = "fees"

[dividends]
shares_note = "reținere la sursă după piața de listare (exemplu inventat)"
shares_examples = { AT = 0.31 }
document = "fees"
"""
WITHHOLDING = PLATFORM + """
[dividend_withholding_shares]
DE = { rate = 0.17125, status = "presupus", source = "sursă oficială (valoare de test)" }
"""


def test_platform_withholding_rates_have_status_and_cannot_duplicate_documents(tmp_path: Path) -> None:
    root = make(tmp_path / "a", platform=WITHHOLDING, profile=DIV_PROFILE)
    res = resolve_instrument_config("SAP.DE", load_broker("mini", root), kind="cfd")
    de = res.shares_withholding["DE"]
    assert (de.rate, de.status) == (0.17125, "presupus") and "sursă oficială" in de.source
    assert res.shares_withholding["AT"].status == "documentat"  # din documentele brokerului
    bad = make(tmp_path / "b", platform=WITHHOLDING.replace("DE = {", "AT = {"), profile=DIV_PROFILE)
    with pytest.raises(BrokerError, match=r"\bAT\b"):
        load_broker("mini", bad)
    wrong = make(tmp_path / "c", platform=WITHHOLDING.replace('"presupus"', '"sigur"'), profile=DIV_PROFILE)
    with pytest.raises(BrokerError, match="status"):
        load_broker("mini", wrong)


def _analysis(tmp_path: Path, platform: str, divs: pd.Series | None = DIVS):  # type: ignore[no-untyped-def]
    from shares_compare import shares_variant

    root = make(tmp_path / "b", platform=platform, profile=DIV_PROFILE)
    broker = load_broker("mini", root)
    res = resolve_instrument_config("SAP.DE", broker, kind="cfd")
    variant = shares_variant("SAP.DE", res.config, res, broker, {}, {})
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider(divs)])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=4)
    return run_full_analysis("SAP.DE", dm, levels=TradeLevels(PRICE, PRICE * 1.2, PRICE * 0.9), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                             sensitivity=False, replay=False, instrument=res.config, cost_sources=res,
                             shares_variant=variant)


def test_symmetric_treatment_and_header_with_projected_ex_dates(tmp_path: Path) -> None:
    res = _analysis(tmp_path, WITHHOLDING)
    head = {h.label: h for h in res.header}
    div = head["Dividende în orizont"]
    assert "15.05.2026: 2,00" in div.value and "14.11.2026: 1,20" in div.value and div.kind == "presupus"
    cmp = res.shares_comparison
    lines = [x for x in cmp_lines(cmp) if x.startswith("Reținerea dividendului")]
    assert len(lines) == 2
    assert "CFD: 17,125% — documentat" in lines[0] and "acțiuni reale: 17,125% — presupus (sursă oficială" in lines[1]
    assert res.alerts.get("dividend_asymmetry") is None  # aceeași rată pe ambele părți
    # EV: reținerea e la datele ex-dividend, pe aceleași traiectorii, pentru ambele părți
    plan = res.execution.plan
    assert plan.dividend_events and plan.dividend_tax_rate == 0.0
    page = res.html_path.read_text(encoding="utf-8")
    assert page.count("Impozitele personale ale rezidentului") == 1 and res.prompt.count(
        "Impozitele personale ale rezidentului") == 1  # 3.5: o singură dată, pentru ambele părți


def cmp_lines(cmp):  # type: ignore[no-untyped-def]
    from shares_compare import comparison_lines
    return comparison_lines(cmp)


@pytest.mark.slow
def test_unconfirmed_shares_withholding_is_zero_and_the_bias_is_said_once(tmp_path: Path) -> None:
    res = _analysis(tmp_path, PLATFORM)  # nicio rată pentru DE la acțiuni reale
    lines = [x for x in cmp_lines(res.shares_comparison) if x.startswith("Reținerea dividendului")]
    assert "acțiuni reale: 0% — neconfirmat" in lines[1]
    alert = res.alerts.get("dividend_asymmetry")
    assert alert is not None and "ACȚIUNILE REALE NU AU REȚINERE INCLUSĂ" in alert.text
    assert "avantajează acțiunile reale" in alert.text
    page = res.html_path.read_text(encoding="utf-8")
    assert page.count("ACȚIUNILE REALE NU AU REȚINERE INCLUSĂ") == 1 and res.prompt.count(
        "ACȚIUNILE REALE NU AU REȚINERE INCLUSĂ") == 1


@pytest.mark.slow
def test_without_cash_series_falls_back_to_uniform_and_says_so(tmp_path: Path) -> None:
    res = _analysis(tmp_path, WITHHOLDING, divs=None)
    head = {h.label: h for h in res.header}
    assert "fără date ex-dividend" in head["Dividende în orizont"].value
    assert not res.execution.plan.dividend_events
    _ = SimpleNamespace  # păstrat pentru tipuri


def test_withholding_notice_wording_by_status() -> None:
    from broker import WithholdingRate
    from dividends import DividendYield
    from pipeline import withholding_notice

    shares, y = InstrumentConfig("shares"), DividendYield(0.03, "numerar")
    unknown = withholding_notice(WithholdingRate(0.0, "neconfirmat", "x"), shares, "SAP.DE", y)
    assert "NU e inclusă" in unknown and "de confirmat" in unknown
    uk = withholding_notice(WithholdingRate(0.0, "presupus", "HMRC"), shares, "VOD.L", y)
    assert "NU e inclusă" not in uk and "nicio reținere (rata presupusă e 0)" in uk
    assert withholding_notice(WithholdingRate(0.31, "documentat", "fees"), shares, "X.AT", y) is None


def test_cached_series_is_used_with_a_huge_max_age(tmp_path: Path) -> None:
    # regresie: max_age_hours=1e9 (tools/snapshot_run, offline) → pd.Timedelta depășea limita și cache-ul era ignorat
    DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Provider()]).load_dividends("SAP.DE")

    class Offline:
        name = "offline"

        def fetch(self, *a, **k):  # type: ignore[no-untyped-def]
            raise ProviderError("offline")

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", max_age_hours=1e9), [Offline()])
    got = dm.load_dividends("SAP.DE")
    assert got is not None and got.source == "cache" and list(got.series) == list(DIVS)
