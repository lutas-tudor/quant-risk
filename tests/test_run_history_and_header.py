"""Misiunea 4, etapa D: istoricul rulărilor (out/runs + index), antetul obligatoriu, blocul de fapte fixe din prompt,
deriva de echilibru la începutul raportului, verificarea portului aplicației și markerul ``slow``."""

from __future__ import annotations

import socket
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import run_archive
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from run_header import KIND_ASSUMED, KIND_CALC, KIND_DATA, ZERO_DRIFT_TAG
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]


class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2016-01-01", periods=2600)
        c = 120 * np.exp(np.cumsum(np.random.default_rng(5).normal(0.0002, 0.015, len(idx))))
        return pd.DataFrame({"Open": c, "High": c * 1.005, "Low": c * 0.995, "Close": c, "Adj Close": c,
                             "Volume": 1e6}, index=idx)


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])


def _run(manager: DataManager, out: Path, runs: Path, **kw):  # type: ignore[no-untyped-def]
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=400, seed=3)
    base = dict(levels=TradeLevels(p, p * 1.2, p * 0.93), capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                copy_prompt=False, sensitivity=False, replay=False,
                instrument=InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002, financing_annual_rate=0.07),
                runs_dir=runs)
    base.update(kw)
    return run_full_analysis("SAP.DE", manager, out_dir=out, **base)


# --------------------------------------------------------------------------- #
# D1
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_each_run_is_archived_without_overwriting(manager: DataManager, tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    a = _run(manager, tmp_path / "r", runs)
    b = _run(manager, tmp_path / "r", runs)  # aceleași argumente, același raport „ultima rulare”
    c = _run(manager, tmp_path / "r", runs, capital=20_000.0)
    assert a.html_path == b.html_path  # raportul curent rămâne „ultima rulare”
    dirs = sorted(p for p in runs.iterdir() if p.is_dir())
    assert len(dirs) == 3 and len({d.name for d in dirs}) == 3  # niciun director suprascris
    for d in dirs:
        assert {f.name for f in d.iterdir()} == {"report.html", "prompt.txt", "args.json"}
        assert "SAP.DE" in d.name
    index = run_archive.read_index(runs)
    assert [r["dir"] for r in index] == [a.archive.directory.name, b.archive.directory.name, c.archive.directory.name]
    assert index[0]["args_hash"] == index[1]["args_hash"] != index[2]["args_hash"]
    assert index[0]["symbol"] == "SAP.DE" and float(index[0]["n_paths"]) == 400 and index[0]["ev_eur"]


def test_archive_names_and_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    html, prompt = tmp_path / "r.html", tmp_path / "p.txt"
    html.write_text("x", encoding="utf-8")
    prompt.write_text("y", encoding="utf-8")
    monkeypatch.setenv(run_archive.ENV_VAR, str(tmp_path / "env_runs"))
    now = datetime(2026, 10, 22, 9, 30, 5)
    one = run_archive.archive_run("BTC/USD", html, prompt, {"a": 1}, now=now)
    two = run_archive.archive_run("BTC/USD", html, prompt, {"a": 1}, now=now)
    assert one.directory.parent == tmp_path / "env_runs"
    assert one.directory.name == f"20261022_093005_BTC_USD_{run_archive.args_hash({'a': 1})}"
    assert two.directory.name == one.directory.name + "_2"
    assert run_archive.args_hash({"b": 2, "a": 1}) == run_archive.args_hash({"a": 1, "b": 2})


# --------------------------------------------------------------------------- #
# D2 / D5
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_mandatory_header_in_report_and_prompt(manager: DataManager, tmp_path: Path) -> None:
    res = _run(manager, tmp_path / "r", tmp_path / "runs")
    labels = [h.label for h in res.header]
    assert labels == ["Instrument", "Preț de start S0", "Bid / Ask", "Monedă", "Derivă", "Volatilitate (σ) pe model",
                      "Fereastra de calibrare", "Sursa prețurilor", "Spread", "Swap efectiv (long)",
                      "Dividende în orizont",
                      "Traiectorii / seed", "Program"]  # „Program” = versiunea (misiunea 7)
    kinds = {h.label: h.kind for h in res.header}
    assert kinds["Derivă"] == KIND_ASSUMED and kinds["Volatilitate (σ) pe model"] == KIND_CALC
    assert kinds["Preț de start S0"] == KIND_DATA
    swap = next(h for h in res.header if h.label == "Swap efectiv (long)")
    assert swap.value.startswith("7,00% pe an")
    html = res.html_path.read_text(encoding="utf-8")
    for h in res.header:
        assert h.value.replace("&", "&amp;") in html or h.value in html
        assert h.text() in res.prompt
    assert "seed 3" in res.prompt and f"400 pe model (vezi avertismentul {res.alerts.ref('rough')})" in res.prompt
    assert html.index("Antet") < html.index("Ce spun simulările")
    assert res.prompt.index("## ANTET") < res.prompt.index("## Simulări multi-model")


@pytest.mark.slow
def test_prompt_facts_block_and_zero_drift_label(manager: DataManager, tmp_path: Path) -> None:
    res = _run(manager, tmp_path / "r", tmp_path / "runs")
    p = res.prompt
    assert "## FAPTE PE CARE NU AI VOIE SĂ LE GHICEȘTI" in p
    block = p[p.index("## FAPTE"):p.index("\n## ", p.index("## FAPTE") + 5)]
    assert "CFD long (nu acțiuni reale, nu ETF)" in block and "Nu inventa un TER" in block
    assert "[date]" in block and "[calculat]" in block and "[presupus]" in block
    assert ZERO_DRIFT_TAG in p  # rezultatele cu derivă zero sunt etichetate
    html = res.html_path.read_text(encoding="utf-8")
    assert ZERO_DRIFT_TAG in html


@pytest.mark.slow
def test_report_starts_with_breakeven_drift_and_what_must_be_true(manager: DataManager, tmp_path: Path) -> None:
    res = _run(manager, tmp_path / "r", tmp_path / "runs")
    html = res.html_path.read_text(encoding="utf-8")
    i = html.index("Ce trebuie să fie adevărat")
    assert i < html.index("Ce spun simulările") and i < html.index("Baza calculului")
    section = html[i:html.index("</section>", i)]
    assert "prețul ar trebui să crească în medie cu" in section or "deriva de echilibru" in section
    assert "P(țintă înainte de stop)" in section
    p = res.prompt
    assert p.index("## CE TREBUIE SĂ FIE ADEVĂRAT") < p.index("## Simulări multi-model")


# --------------------------------------------------------------------------- #
# D3 / D4
# --------------------------------------------------------------------------- #
def test_app_port_check() -> None:
    from tools import app_port

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen(16)  # coada încape ambele sonde (nu le acceptăm)
        port = s.getsockname()[1]
        assert app_port.port_in_use(port)
        assert app_port.main([str(port)]) == 1
    assert not app_port.port_in_use(port)
    assert app_port.main([str(port)]) == 0
    assert app_port.configured_port(ROOT / "nu_exista.toml") == app_port.DEFAULT_PORT
    assert app_port.port_from_args(["--server.port", "8502", "--", "--data-dir", "D"]) == 8502
    assert app_port.port_from_args(["--server.port=8503"]) == 8503 and app_port.port_from_args(["--", "x"]) is None
    bat = (ROOT / "run_app.bat").read_text(encoding="utf-8")
    assert bat.index("tools\\app_port.py") < bat.index("-m streamlit run")


def test_slow_marker_is_registered_and_fast_script_exists() -> None:
    ini = (ROOT / "pytest.ini").read_text(encoding="utf-8")
    assert "slow:" in ini
    for name in ("run_fast_tests.bat", "run_fast_tests.ps1"):
        assert '-m "not slow"' in (ROOT / name).read_text(encoding="utf-8")
