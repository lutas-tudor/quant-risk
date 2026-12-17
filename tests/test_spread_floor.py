"""Spread-ul față de minimul brokerului (markup-ul inclus în spread): proveniență, avertismente și sensibilitatea
„cu spread-ul la minim” calculată pe aceleași traiectorii (fără o nouă simulare)."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
import services
from broker import load_broker, resolve_instrument_config, with_spread_floor
from cost_checks import spread_floor_lines
from data_manager import DataManager, DataManagerConfig
from instrument import EXIT_CLOSEOUT, InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)


@pytest.fixture()
def example():  # type: ignore[no-untyped-def]
    return load_broker("example", BROKERS)


def spread_row(res):  # type: ignore[no-untyped-def]
    return next(f for f in res.provenance if f.label == "Spread")


def test_manual_spread_below_floor_warns_and_keeps_the_value(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("SAP.DE", example, {"spread_pct": 0.001}, kind="cfd", today=TODAY,
                                    override_origin={"spread_pct": "instrument.toml"})
    assert res.config.spread_pct == 0.001  # NU e schimbată silențios
    assert res.spread_floor == 0.0015 and res.spread_below_floor
    warning = next(w for w in res.warnings if "SUB minimul brokerului" in w)
    assert "0,1%" in warning and "0,15%" in warning and "manual" in warning
    assert "SUB minimul brokerului (0,15%)" in spread_row(res).note and spread_row(res).origin == "manual"
    assert any("< minim broker 0,15%" in n for n in res.short_notes)
    floor_cfg = res.floor_config()
    assert floor_cfg is not None and floor_cfg.spread_pct == 0.0015 and floor_cfg.financing_daily_rate == \
        res.config.financing_daily_rate


def test_manual_spread_at_or_above_floor_has_no_warning(example) -> None:  # type: ignore[no-untyped-def]
    for spread in (0.0015, 0.004):  # exact la minim și peste
        res = resolve_instrument_config("SAP.DE", example, {"spread_pct": spread}, kind="cfd", today=TODAY)
        assert not res.spread_below_floor and res.floor_config() is None
        assert not any("SUB minimul" in w for w in res.warnings) and "SUB" not in spread_row(res).note


def test_missing_spread_uses_floor_with_optimistic_provenance(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    row = spread_row(res)
    assert res.config.spread_pct == 0.0015 and res.spread_is_floor and not res.spread_below_floor
    assert row.origin == "minim" and row.origin_label == "estimat: minimul brokerului (optimist)"
    assert row.origin_label != "tabelul instrumentelor" and "nu spread-ul real" in row.note


def test_instrument_without_floor_raises_no_error(example, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "b")
    with open(root / "b" / "instruments.csv", "a", encoding="utf-8") as fh:  # CFD pe indice: spread „Variabil”
        fh.write("QRX500,cfd,USD,EXEMPLU indice,indici,,,,,,,-0.00013,-0.00004,,,,,,swap,,,\n")
    broker = load_broker("b", root)
    res = resolve_instrument_config("QRX500", broker, kind="cfd", today=TODAY)
    # rândul există și nu are minim → NU se ia minimul profilului pentru acțiuni; spread necunoscut, fără eroare
    assert res.spread_floor is None and not res.spread_below_floor and res.config.spread_pct == 0
    assert spread_row(res).origin == "implicit" and res.floor_config() is None
    res = resolve_instrument_config("QRX500", broker, {"spread_pct": 0.0001}, kind="cfd", today=TODAY)
    assert not res.spread_below_floor  # fără minim nu există „sub minim”


def test_separate_spreads_are_checked_each(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("SAP.DE", example, {"spread_entry_pct": 0.003, "spread_exit_pct": 0.003,
                                                        "spread_stress_pct": 0.001}, kind="cfd", today=TODAY)
    assert res.spread_below_floor
    warning = next(w for w in res.warnings if "SUB minimul brokerului" in w)
    assert "stres 0,1%" in warning and "intrare" not in warning
    raised = with_spread_floor(res.config, 0.0015)
    assert (raised.spread_entry, raised.spread_exit, raised.spread_stress) == (0.003, 0.003, 0.0015)


class OhlcProvider:
    name = "ohlc"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(9)
        idx = pd.bdate_range("2018-01-01", periods=1600)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, len(idx))))
        df = pd.DataFrame({"Open": close, "High": close * 1.006, "Low": close * 0.994, "Close": close,
                           "Adj Close": close, "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [OhlcProvider()])


@pytest.mark.slow
def test_floor_sensitivity_on_the_same_paths(example, manager: DataManager, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    levels = TradeLevels(p, p * 1.15, p * 0.93)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=400)
    res = resolve_instrument_config("SAP.DE", example, {"spread_pct": 0.001}, kind="cfd", today=TODAY,
                                    max_age_days=100000)
    kw = dict(levels=levels, capital=10_000, sim_config=sim_cfg, risk_config=risk_cfg, copy_prompt=False,
              instrument=res.config, sensitivity=False, replay=False)
    with_check = run_full_analysis("SAP.DE", manager, out_dir=tmp_path / "a", cost_sources=res, **kw)
    plain = run_full_analysis("SAP.DE", manager, out_dir=tmp_path / "b", **kw)
    # 1) varianta „la minim” nu schimbă nimic din analiza principală
    for name, m in with_check.simulation.models.items():
        for h, arrays in m.path_outputs.items():
            for key, value in plain.simulation.models[name].path_outputs[h].items():
                assert np.array_equal(arrays[key], value), (name, h, key)
    # 2) aceleași traiectorii: diferența de P&L = exact diferența de spread (intrare + ieșire), fără închideri forțate
    plan = with_check.execution.plan
    for m in with_check.simulation.models.values():
        o = m.path_outputs["1y"]
        assert not (o["exit_code"] == EXIT_CLOSEOUT).any()
        expected = -plan.notional * (0.0015 - 0.001) / 2 * (1 + o["exit_ratio"])  # jumătate la intrare + la ieșire
        np.testing.assert_allclose(o["spread_floor:pnl"] - o["pnl"], expected, rtol=0, atol=1e-9)
        assert np.array_equal(o["spread_floor:exit_code"], o["exit_code"])
    check = with_check.spread_floor_check
    assert check is not None and check.floor == 0.0015 and check.horizon == "1y"
    assert check.break_even_floor > check.break_even_now and check.entry_cost_floor > check.entry_cost_now
    assert check.diff_eur < 0 and check.in_r(check.diff_eur) == pytest.approx(check.diff_eur / plan.pnl_at(
        plan.stop_ratio, stress=True) * -1)
    line = spread_floor_lines(check)[0]
    assert "Cu spread-ul la minimul brokerului (0,15%) în loc de 0,1%" in line and "în R-ul analizei" in line
    html = with_check.html_path.read_text(encoding="utf-8")
    assert "SUB minimul brokerului" in html and "Cu spread-ul la minimul brokerului" in html
    assert "AVERTISMENT: " in with_check.prompt and "Cu spread-ul la minimul brokerului" in with_check.prompt
    assert any("SUB minimul brokerului" in n for n in with_check.notices)  # și la început
    assert services.summarize_result(with_check, "1y")["spread_floor_lines"] == [line]
    assert plain.spread_floor_check is None and "Cu spread-ul la minimul brokerului" not in plain.prompt


def test_console_prints_floor_line(manager: DataManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                   capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    assert analyze.main(["SAP.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.15:.2f}", "--stop", f"{p * 0.93:.2f}",
                         "--capital", "10000", "--instrument", "cfd", "--broker", "example", "--brokers-dir",
                         str(BROKERS), "--spread-pct", "0.001", "--paths", "200", "--horizons", "1y", "--out-dir",
                         str(tmp_path), "--no-clipboard", "--no-journal", "--no-sensitivity", "--no-replay"]) == 0
    out = capsys.readouterr().out
    assert "SUB minimul brokerului" in out and "Spread la minimul brokerului: Cu spread-ul la minimul" in out
    without = InstrumentConfig("cfd", spread_pct=0.001)
    assert without.spread_pct == 0.001  # fără broker nu există minim și nicio verificare
