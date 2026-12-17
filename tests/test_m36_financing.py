"""Misiunea 36 (E3): K1 / K2 din auditul M34 — un CFD fără finanțare (rata 0, neconfigurată) e prezentat „după
costuri” fără rezervă.

K1: fără profil de broker niciun avertisment A#, iar „Pe scurt”, cifrele-cheie, promptul și notele scanării spun „după
costuri” fără să spună că finanțarea lipsește (pe calea profilului există deja avertismentul „swap necunoscut”). K2:
metodologia listează „finanțare overnight” printre costurile incluse lângă „Finanțarea ... nu e configurată (0)”.
Cifrele nu se schimbă: doar textul. Valori inventate, date sintetice.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import i18n
import instrument
import run_header
from broker import load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from key_figures import key_figures
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]
NO_FIN = InstrumentConfig("cfd", spread_pct=0.001)
WITH_FIN = InstrumentConfig("cfd", spread_pct=0.001, financing_annual_rate=0.07)


class Provider:
    name = "synthetic"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2019-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(11).normal(0.0002, 0.014, len(idx))))
        c = c / c[-1] * 100.0
        df = pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": c,
                           "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def _run(tmp: Path, name: str, cfg: InstrumentConfig, cost_sources=None):  # type: ignore[no-untyped-def]
    dm = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [Provider()])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=400, seed=5)
    return run_full_analysis("TST.DE", dm, levels=TradeLevels(100.0, 115.0, 93.0), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp / name, copy_prompt=False,
                             sensitivity=False, replay=False, instrument=cfg, cost_sources=cost_sources)


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    tmp = tmp_path_factory.mktemp("financing")
    return {"no": _run(tmp, "no", NO_FIN), "fin": _run(tmp, "fin", WITH_FIN)}


def _swap_alerts(res) -> list:  # type: ignore[no-untyped-def]
    return [a for a in res.alerts.items if a.key == "swap_unknown"]


def test_k1_cfd_without_financing_has_a_misleading_alert(runs) -> None:  # type: ignore[no-untyped-def]
    found = _swap_alerts(runs["no"])
    assert len(found) == 1 and found[0].severity == "misleads"
    assert "finanțare" in str(found[0].text).lower() and "optimist" in str(found[0].text)
    assert not _swap_alerts(runs["fin"])


def test_k1_plain_summary_reserves_after_costs(runs) -> None:  # type: ignore[no-untyped-def]
    no, fin = runs["no"].plain_summary, runs["fin"].plain_summary
    assert "no_financing" in no.ids
    text = no.sentences[no.ids.index("no_financing")]
    assert "fără finanțare overnight" in text.lower() and "optimist" in text
    assert "no_financing" not in fin.ids


def test_k1_key_figures_reserve_ev_and_threshold(runs) -> None:  # type: ignore[no-untyped-def]
    for name, expected in (("no", True), ("fin", False)):
        res = runs[name]
        figs = key_figures(res.simulation, res.execution, "1y", res.cost_sources)
        notes = " ".join(str(f.note) for f in figs)
        assert ("fără finanțare overnight" in notes) is expected, name


def test_k1_prompt_facts_say_financing_is_missing(runs) -> None:  # type: ignore[no-untyped-def]
    line = i18n.t("run_header.facts.no_financing")
    assert str(line) in runs["no"].prompt
    assert str(line) not in runs["fin"].prompt


def test_k2_methodology_does_not_list_financing_when_it_is_zero() -> None:
    costs_no = str(instrument.scope_lines(NO_FIN)[0])
    costs_fin = str(instrument.scope_lines(WITH_FIN)[0])
    assert "finanțare overnight" not in costs_no and "finanțare overnight" in costs_fin
    # misiunea 37 (E5): închiderea forțată nu mai e în lista costurilor, ci pe linia ei
    assert "închider" not in costs_no and "închider" not in costs_fin


def test_k1_the_profile_path_keeps_one_swap_alert(tmp_path: Path) -> None:
    """Pe calea profilului (swap necunoscut în tabel) avertismentul există deja: textul nou nu îl dublează."""
    example = load_broker("example", ROOT / "brokers")
    res_cost = resolve_instrument_config("BMW.DE", example, kind="cfd", today=dt.date(2026, 11, 1))
    assert res_cost.config.financing_rate == 0
    assert instrument.financing_unknown(res_cost.config, res_cost)
    res = _run(tmp_path, "profile", res_cost.config, res_cost)
    assert len(_swap_alerts(res)) == 1
    assert "no_financing" in res.plain_summary.ids  # rezerva din „Pe scurt” și pe calea profilului


def test_k1_financing_unknown_needs_a_cfd_with_zero_financing() -> None:
    assert instrument.financing_unknown(NO_FIN, None)
    assert not instrument.financing_unknown(WITH_FIN, None)
    assert not instrument.financing_unknown(InstrumentConfig("shares", spread_pct=0.001), None)
    assert not instrument.financing_unknown(None, None)


def test_k1_scan_rows_carry_the_reservation(tmp_path: Path) -> None:
    import scan

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    item = scan.ScanItem("TST.DE", "TST.DE", "TST.DE", ("TST.DE",))
    rows = {}
    for name, cfg in (("no", NO_FIN), ("fin", WITH_FIN)):
        settings = scan.ScanSettings(horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, target_pct=0.15, stop_pct=0.07,
                                     instrument=cfg)
        rows[name] = scan.analyze_scan_item(item, dm, settings)
    note = str(i18n.t("scan.analyze_one.no_financing"))
    assert note in rows["no"].notes and note not in rows["fin"].notes


def test_facts_block_line_only_for_missing_financing() -> None:
    assert i18n.t("run_header.facts.no_financing") in run_header.facts_block(NO_FIN, None, "zero")
    assert i18n.t("run_header.facts.no_financing") not in run_header.facts_block(WITH_FIN, None, "zero")
