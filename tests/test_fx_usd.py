"""Misiunea 5, etapa 4: monedă și USD — cursul automat cu dată și marcaj „vechi”, acțiuni americane într-un cont în
EUR (prețuri în ambele monede, conversie la cumpărare și la vânzare, taxa SEC), sensibilitatea la ±10% a cursului
(„sensibilitate, nu simulare”) și conversia în scanare."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from fx import FX_STALE_DAYS, fx_for, fx_sensitivity, fx_sensitivity_lines
from instrument import InstrumentConfig, TaxCharge, entry_cash
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

RATE = 0.92
SEC = TaxCharge(name="Taxa SEC (SUA)", side="sell", pct=0.0000191)  # valori EXEMPLU (inventate)
US_SHARES = InstrumentConfig("shares", fx_fee_pct=0.004, fx_fee_on="value", taxes=(SEC,), fractional_shares=True)


class Provider:
    name = "fals"

    def __init__(self, fx_end: str = "2025-12-31") -> None:
        self.fx_end = fx_end

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        if symbol == "USDEUR=X":
            idx = pd.bdate_range("2024-01-01", self.fx_end)
            c = np.full(len(idx), RATE)
        elif symbol in ("AAPL.US", "AAPL", "SAP.DE"):
            idx = pd.bdate_range("2019-01-01", "2025-12-31")
            c = np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.012, len(idx))))
            c = c / c[-1] * 230.0
        else:
            raise SymbolNotFoundError(symbol)
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def manager(tmp_path: Path, fx_end: str = "2025-12-31") -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider(fx_end)])


# --------------------------------------------------------------------------- #
# 4.1 — cursul automat: data, „vechi” peste limită, --fx-rate prioritar
# --------------------------------------------------------------------------- #
def test_rate_has_its_date_and_is_marked_stale_beyond_the_limit(tmp_path: Path) -> None:
    fresh = fx_for("AAPL.US", manager(tmp_path / "a"), as_of=pd.Timestamp("2025-12-31"))
    assert fresh.rate == RATE and fresh.as_of == dt.date(2025, 12, 31) and not fresh.stale
    old = fx_for("AAPL.US", manager(tmp_path / "b", fx_end="2025-12-10"), as_of=pd.Timestamp("2025-12-31"))
    assert old.stale and old.age_days == 21 > FX_STALE_DAYS and "VECHI" in old.label_with_date
    manual = fx_for("AAPL.US", manager(tmp_path / "c"), manual=0.9, as_of=pd.Timestamp("2025-12-31"))
    assert manual.rate == 0.9 and manual.as_of is None and not manual.stale and "introdus manual" in manual.source


def _us(tmp_path: Path, fx_end: str = "2025-12-31", instrument: InstrumentConfig = US_SHARES):  # type: ignore[no-untyped-def]
    dm = manager(tmp_path, fx_end)
    fx = fx_for("AAPL.US", dm, as_of=pd.Timestamp("2025-12-31"))
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=400, seed=3)
    return run_full_analysis("AAPL.US", dm, levels=TradeLevels(230.0, 270.0, 210.0), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                             sensitivity=False, replay=False, instrument=instrument, fx=fx)


# --------------------------------------------------------------------------- #
# 4.2 — acțiuni americane, cont în EUR
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_us_shares_prices_in_both_currencies_fx_both_ways_and_sec_fee(tmp_path: Path) -> None:
    res = _us(tmp_path)
    plan = res.execution.plan
    assert plan.fx_rate == RATE and plan.price_label == "USD"
    value_eur = plan.units * 230.0 * RATE
    assert entry_cash(plan) == pytest.approx(value_eur * 1.004)  # conversia 0,4% pe valoare la cumpărare
    assert float(plan.exit_costs(value_eur)) == pytest.approx(value_eur * (0.004 + 0.0000191) + 0.004 * value_eur)
    head = {h.label: h for h in res.header}
    assert "230,00 USD (= 211,60 EUR)" in head["Preț de start S0"].value
    cur = head["Monedă"]
    assert cur.value.startswith("instrument în USD, cont în EUR: 1 USD = 0,9200 EUR") and "31.12.2025" in cur.value
    assert "VECHI" not in cur.value and res.alerts.get("fx_stale") is None


def test_stale_rate_is_marked_in_the_header_and_warned_once(tmp_path: Path) -> None:
    res = _us(tmp_path, fx_end="2025-12-10")
    assert "VECHI" in {h.label: h for h in res.header}["Monedă"].value
    alert = res.alerts.get("fx_stale")
    assert alert is not None and "21 de zile" in alert.text
    page = res.html_path.read_text(encoding="utf-8")
    assert page.count(alert.text.split(":")[0] + ":") == 1


# --------------------------------------------------------------------------- #
# 4.3 — sensibilitatea la ±10% a cursului, separat de riscul instrumentului
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_fx_sensitivity_shares_whole_value_cfd_only_the_result(tmp_path: Path) -> None:
    res = _us(tmp_path)
    s = fx_sensitivity(res.execution, "1y", res.fx)
    assert s is not None and s.label == "sensibilitate, nu simulare"
    stats = [by_h["1y"] for by_h in res.execution.stats.values()]
    exit_value = float(np.median([x.mean_exit_value for x in stats]))
    assert s.up == pytest.approx(exit_value * (1 / 1.1 - 1)) and s.down == pytest.approx(exit_value * (1 / 0.9 - 1))
    page, prompt = res.html_path.read_text(encoding="utf-8"), res.prompt
    for text in (page, prompt):
        assert "Risc valutar (sensibilitate, nu simulare)" in text and "EURUSD +10%" in text
    cfd = _us(tmp_path / "cfd", instrument=InstrumentConfig("cfd", leverage=5.0, fx_fee_pct=0.004, fx_fee_on="pnl"))
    sc = fx_sensitivity(cfd.execution, "1y", cfd.fx)
    gross = float(np.median([by_h["1y"].mean_gross for by_h in cfd.execution.stats.values()]))
    assert sc.basis == "rezultatul tranzacției" and sc.up == pytest.approx(gross * (1 / 1.1 - 1))
    text = " ".join(fx_sensitivity_lines(sc))
    assert "-0.00" not in text and "la țintă (" in text and "la stop (" in text  # efectul pe rezultatele concrete


# --------------------------------------------------------------------------- #
# 4.4 — scanarea convertește în EUR
# --------------------------------------------------------------------------- #
def test_scan_converts_to_eur_for_sizing_and_comparison(tmp_path: Path) -> None:
    import scan

    dm = manager(tmp_path)
    settings = scan.ScanSettings(focus="1y", horizons={"1y": 1.0}, n_paths=200, target_pct=0.15, stop_pct=0.08,
                                 instrument=US_SHARES)
    row = scan.analyze_scan_item(scan.ScanItem("AAPL.US", "AAPL.US", "AAPL"), dm, settings)
    assert isinstance(row, scan.ScanRow)
    assert row.fx_rate == RATE and any("1 USD = 0,9200 EUR" in n for n in row.notes)
    assert not any("conversia în EUR nu e modelată" in n for n in row.notes)
