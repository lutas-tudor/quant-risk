"""Swap-urile din tabelul brokerului: long și short în proveniență (zilnic + echivalent anual × 365), avertismentul când
finanțarea manuală diferă cu peste 10% de tabel, finanțarea din tabel folosită efectiv în execuție."""

from __future__ import annotations

import datetime as dt
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

from broker import (
    FINANCING_TOLERANCE,
    daily_and_annual,
    load_broker,
    provenance_lines,
    relative_difference,
    resolve_instrument_config,
)
from instrument import ExecutionPlan, InstrumentConfig, execute_paths, scope_lines

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)
USED = "Finanțare overnight folosită (long)"


@pytest.fixture()
def example():  # type: ignore[no-untyped-def]
    return load_broker("example", BROKERS)


def row(res, label):  # type: ignore[no-untyped-def]
    return next(f for f in res.provenance if f.label == label)


def test_daily_to_annual_conversion() -> None:
    assert daily_and_annual(-0.0001234) == "-0,01234% pe zi ≈ -4,50% pe an"  # exemplu, long
    assert daily_and_annual(-0.0000456) == "-0,00456% pe zi ≈ -1,66% pe an"
    assert daily_and_annual(0.0) == "+0,00000% pe zi ≈ +0,00% pe an"
    assert relative_difference(0.09, 0.0912) == pytest.approx(0.0131579, rel=1e-4)  # 0,0012 / 0,0912 (inventat)
    assert relative_difference(0.0, 0.0) == 0 and relative_difference(0.01, 0.0) == math.inf


def test_table_swaps_long_and_short_are_shown_even_with_manual_financing(example) -> None:  # type: ignore[no-untyped-def]
    for manual in ({}, {"financing_annual_rate": 0.07}):
        res = resolve_instrument_config("SAP.DE", example, manual, kind="cfd", today=TODAY)
        long, short = row(res, "Swap long (tabel)"), row(res, "Swap short (tabel)")
        assert long.value == "-0,03100% pe zi ≈ -11,31% pe an" and long.origin == "csv"
        assert short.value == "-0,00900% pe zi ≈ -3,29% pe an" and "doar long" in short.note
    assert row(res, USED).value == "cost 7% pe an" and row(res, USED).origin == "manual"


def test_manual_financing_far_from_table_warns_and_is_kept(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("SAP.DE", example, {"financing_annual_rate": 0.05}, kind="cfd", today=TODAY,
                                    override_origin={"financing_annual_rate": "instrument.toml"})
    assert res.config.financing_annual_rate == 0.05 and res.config.financing_daily_rate is None  # păstrată
    warning = next(w for w in res.warnings if "finanțarea long setată manual" in w)
    assert "cost 5,00% pe an" in warning and "-0,03100% pe zi ≈ cost 11,31% pe an" in warning and "56%" in warning
    assert "diferă cu 56% de tabelul brokerului" in row(res, USED).note
    assert any("finanțare manuală ≠ tabel" in n for n in res.short_notes)
    # rată zilnică manuală: aceeași comparație (zilnic × 365)
    res = resolve_instrument_config("SAP.DE", example, {"financing_daily_rate": 0.000465}, kind="cfd", today=TODAY)
    assert any("diferă cu 50%" in w for w in res.warnings) and res.config.financing_daily_rate == 0.000465


def test_small_difference_has_no_warning(example) -> None:  # type: ignore[no-untyped-def]
    # tabel: 0,031%/zi × 365 = 11,315%/an; 11% e la 2,8% distanță, 12,4% la 9,6% (< 10%)
    for manual in ({"financing_annual_rate": 0.11}, {"financing_annual_rate": 0.124}, {"financing_daily_rate": 0.00031}):
        res = resolve_instrument_config("SAP.DE", example, manual, kind="cfd", today=TODAY)
        assert not any("setată manual" in w for w in res.warnings), manual
        assert row(res, USED).note == ""
    assert relative_difference(0.124, 0.11315) < FINANCING_TOLERANCE < relative_difference(0.125, 0.11315)
    res = resolve_instrument_config("SAP.DE", example, {"financing_annual_rate": 0.125}, kind="cfd", today=TODAY)
    assert any("setată manual" in w for w in res.warnings)  # 10,5% > 10%


def test_zero_table_swap_with_manual_cost_warns(example, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "b")
    text = (root / "b" / "instruments.csv").read_text(encoding="utf-8")
    (root / "b" / "instruments.csv").write_text(text.replace(",-0.00031,-0.00009,,08:15 - 16:45 Lu - Vi,true,,,swap,,,"
                                                             "EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL",
                                                             ",0,0,,08:15 - 16:45 Lu - Vi,true,,,swap,,,"
                                                             "EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL"), encoding="utf-8")
    res = resolve_instrument_config("SAP.DE", load_broker("b", root), {"financing_annual_rate": 0.07}, kind="cfd",
                                    today=TODAY)
    assert any("diferă cu mult" in w for w in res.warnings)


def test_table_financing_is_used_in_execution_without_override(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    cfg = res.config
    assert cfg.financing_daily_rate == pytest.approx(0.00031) and cfg.swap_days_per_year == 365
    assert row(res, USED).value == "cost 0,03100% pe zi ≈ 11,31% pe an" and row(res, USED).origin == "csv"
    plan = ExecutionPlan(cfg, capital=10_000, units=10, spot=100.0, target_ratio=None, stop_ratio=None,
                         periods_per_year=252)
    assert plan.daily_financing == pytest.approx(0.00031 * 365 / 252)  # pe zile calendaristice, inclusiv weekendul
    out = execute_paths(np.ones((1, 252)), plan, {"1y": 252})["1y"]
    assert out["financing"][0] == pytest.approx(1_000 * 0.00031 * 365)  # un an de calendar la preț constant
    lines = provenance_lines(res)
    assert any(line.startswith("Swap: rata zilnică se aplică pe 365 de zile taxate pe an (zile calendaristice") and
               "aproximare" in line for line in lines)
    conv = row(res, "Convenția swap")
    assert "inclusiv weekendul" in conv.value and "swap triplu" in conv.note


def test_methodology_and_cost_lines_state_the_financing_convention() -> None:
    daily = InstrumentConfig("cfd", financing_daily_rate=0.0001234)
    assert "rata zilnică × 365 de zile taxate pe an (zile calendaristice, inclusiv weekendul)" in scope_lines(daily)[1]
    business = InstrumentConfig("cfd", financing_daily_rate=0.0002, swap_days_per_year=260)
    assert "260 de zile taxate pe an (zile lucrătoare)" in scope_lines(business)[1]
    annual = InstrumentConfig("cfd", financing_annual_rate=0.07)
    assert "rata anuală / 365 pe fiecare zi calendaristică" in scope_lines(annual)[1]
    assert "nu e configurată" in scope_lines(InstrumentConfig("cfd"))[1]
    assert not any("Finanțarea" in x for x in scope_lines(InstrumentConfig("shares", spread_pct=0.001)))
    # regresie: cu rata zilnică din tabelul brokerului, linia închiderii forțate lipsea (misiunea 37: mecanică, nu cost)
    for cfg in (daily, annual):
        assert any("închidere forțată la equity ≤ 50% din marjă" in x for x in cfg.mechanic_lines())
        assert not any("închider" in x.lower() for x in cfg.cost_lines())
