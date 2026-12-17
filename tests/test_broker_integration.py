"""Integrarea profilelor de broker: analyze.py, raport, prompt, scanare, servicii (fără rețea, profilul de exemplu
cu date fictive)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
import scan
import services
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import run_full_analysis
from services import AnalysisParams, AppPaths
from simulation import SimulationConfig
from sizing import TradeLevels
from store import Store

BROKERS = Path(__file__).resolve().parents[1] / "brokers"


class FakeProvider:
    name = "fake"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(abs(hash(symbol)) % 1000)
        idx = pd.bdate_range("2019-01-01", periods=1400)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, len(idx))))
        df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                           "Adj Close": close, "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


def last(manager: DataManager, symbol: str) -> float:
    return float(manager.load(symbol).frame["Adj Close"].iloc[-1])


@pytest.mark.slow
def test_analyze_cli_with_broker_lists_broker_dates_and_provenance(manager: DataManager, tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    p = last(manager, "SAP.DE")
    argv = ["SAP.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.2:.2f}", "--stop", f"{p * 0.9:.2f}", "--capital",
            "10000", "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(BROKERS), "--spread-pct",
            "0.004", "--broker-max-age-days", "1", "--paths", "200", "--horizons", "1y", "--out-dir", str(tmp_path),
            "--no-clipboard", "--no-journal", "--no-sensitivity", "--no-replay"]
    assert analyze.main(argv) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == ("Override-uri manuale active: spread 0,4% (linia de comandă). Restul costurilor: "
                                   "profil Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data) (documente din 15.01.2026).")  # bannerul, primul
    assert "zile (prag 1)" in out  # avertismentul de actualitate, în consolă
    html = next(tmp_path.glob("SAP.DE_*.html")).read_text(encoding="utf-8")
    prompt = next(tmp_path.glob("SAP.DE_*_prompt.txt")).read_text(encoding="utf-8")
    assert "<h2>Costuri: broker și proveniență</h2>" in html and "Data datelor de cost: 15.01.2026" in html
    assert "linia de comandă" in html and "tabelul instrumentelor" in html and "Nu constituie recomandare." in html
    assert "## Costuri: broker și proveniență" in prompt and "| Spread | 0,4% | introdus manual | linia de comandă |" in prompt
    assert "zile (prag 1)" in prompt.split("## Context")[0]  # între avertismentele de la început
    assert "Finanțare overnight: 0,03100% pe zi" in prompt  # swap-ul zilnic din tabel (-0.00031)


def test_broker_errors_are_clean_cli_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert analyze.main(["SAP.DE", "--broker", "nu_exista", "--brokers-dir", str(BROKERS), "--no-clipboard",
                         "--no-journal"]) == 1
    assert "profilul brokerului 'nu_exista' nu există" in capsys.readouterr().err


@pytest.mark.slow
def test_without_broker_nothing_changes_in_report(manager: DataManager, tmp_path: Path) -> None:
    p = last(manager, "SAP.DE")
    res = run_full_analysis("SAP.DE", manager, levels=TradeLevels(p, p * 1.2, p * 0.9), capital=10_000,
                            sim_config=SimulationConfig(n_paths=200, horizons={"1y": 1.0}), out_dir=tmp_path,
                            copy_prompt=False, instrument=InstrumentConfig("cfd", spread_pct=0.002,
                                                                           financing_annual_rate=0.07),
                            replay=False, sensitivity=False)
    assert res.cost_sources is None and "Costuri: broker" not in res.html_path.read_text(encoding="utf-8")
    assert "Costuri: broker" not in res.prompt
    assert services.summarize_result(res, "1y")["cost_source_rows"] == []


@pytest.mark.slow
def test_scan_with_broker_resolves_each_symbol(manager: DataManager, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(scan, "build_data_manager", lambda *a, **k: manager)
    argv = ["--symbols", "SAP.DE,AAPL.US,BMW.DE", "--target-pct", "0.2", "--stop-pct", "0.1", "--paths", "200",
            "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(BROKERS), "--broker-max-age-days",
            "100000", "--out-dir", str(tmp_path / "s"), "--cache-dir", str(tmp_path / "c")]
    assert scan.main(argv) == 0
    out = capsys.readouterr().out
    assert "Costuri din profilul Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data), rezolvate pe fiecare simbol" in out
    assert "Costurile instrumentului nu sunt configurate" not in out
    csv = pd.read_csv(next((tmp_path / "s").glob("scan_*.csv")))
    notes = dict(zip(csv["symbol"], csv["notes"].fillna("")))
    assert "spread = minim 0,15% (estimare optimistă)" in notes["SAP.DE"]
    assert "lipsă din tabelul instrumentelor" in notes["BMW.DE"] and "swap necunoscut (0)" in notes["BMW.DE"]
    assert csv.loc[csv.status == "ok", "ev_net_r"].notna().all() and "net_median" in csv.columns


@pytest.mark.slow
def test_services_resolve_analyze_and_compare_with_broker(manager: DataManager, tmp_path: Path) -> None:
    paths = AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "rep", instrument_toml=tmp_path / "i.toml",
                     brokers_dir=BROKERS)
    params = AnalysisParams(horizons="1y", focus="1y", n_paths=200, replay=False, sensitivity=False, journal=False,
                            broker="example", monthly_turnover=1000.0, broker_max_age_days=100000)
    assert "example" in services.available_brokers(paths)
    manual_cfg = InstrumentConfig("cfd", spread_pct=0.005)  # din instrument.toml / pagina Setări: are prioritate
    res = services.resolve_costs("SAP.DE", "cfd", manual_cfg, params, paths)
    assert res is not None and res.config.spread_pct == 0.005
    spread = next(f for f in res.provenance if f.label == "Spread")
    assert spread.origin == "manual" and spread.detail == f"{paths.instrument_toml.name} (pagina Setări)"  # M18: fără cale
    assert services.resolve_costs("SAP.DE", "cfd", None, AnalysisParams(), paths) is None
    store = Store(paths.watchlist_db)
    p = last(manager, "SAP.DE")
    item = services.add_item(store, "SAP.DE", "cfd", p, p * 1.2, p * 0.9)
    analysis = services.analyze_item(store, item, manager, paths, params, manual_cfg)
    s = analysis.summary
    assert s["broker"] == "Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data)" and s["cost_source_rows"]
    assert services.cost_source_frame(s["cost_source_rows"]).columns.tolist() == [
        "Cost / specificație", "Valoare", "Proveniență", "Sursa", "Observații"]
    assert analysis.result.cost_sources is not None
    cmp = services.compare_items([item], manager, params, {"cfd": manual_cfg}, paths=paths)
    assert len(cmp.rows) == 1 and cmp.rows[0][1].ev_r is not None
    with pytest.raises(services.BrokerError):
        services.compare_items([item], manager, AnalysisParams(broker="lipsa"), {}, paths=paths)
    with pytest.raises(ValueError, match="Rulajul lunar"):
        AnalysisParams(monthly_turnover=-1).validate()


def test_app_paths_brokers_dir_from_env_and_args() -> None:
    assert AppPaths.resolve([], env={}).brokers_dir == Path("brokers")
    assert AppPaths.resolve([], env={"QUANT_RISK_BROKERS_DIR": "x"}).brokers_dir == Path("x")
    assert AppPaths.resolve(["--brokers-dir", "y"], env={"QUANT_RISK_BROKERS_DIR": "x"}).brokers_dir == Path("y")
