"""Misiunea 27, partea A: un grafic și în „Simplu”.

În „Simplu” apare UN singur grafic: distribuția randamentului final la orizontul principal (graficul existent al
distribuțiilor, desenat pentru un singur orizont), cu intrarea (S0), stopul și ținta — fără niveluri doar intrarea —
și eticheta „reper fără avantaj, nu o prognoză” dedesubt. Același PNG în raport și în aplicație; în „Detaliat” rămân
exact graficele de dinainte (7 cu niveluri, 5 fără); promptul nu are grafice.
"""

from __future__ import annotations

import base64
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import matplotlib.pyplot as plt
import pytest

import i18n
import report_builder
from data_manager import DataManager, DataManagerConfig
from pipeline import run_full_analysis
from report_inventory import Inventory
from simulation import SimulationConfig
from sizing import TradeLevels
from test_pipeline import FakeProvider

SIM = SimulationConfig(n_paths=400, chunk_size=200, horizons={"3m": 0.25, "1y": 1.0})


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


def analysis(manager: DataManager, out: Path, levels: bool, drift: str = "zero") -> object:
    last = manager.load("X").frame["Adj Close"].iloc[-1]
    lv = TradeLevels(last, last * 1.2, last * 0.9) if levels else None
    cfg = replace(SIM, drift_mode=drift)
    return run_full_analysis("X", manager, levels=lv, capital=10_000, sim_config=cfg, out_dir=out,
                             copy_prompt=False, view="simple")


@pytest.mark.parametrize("levels", [True, False], ids=["cu_niveluri", "fara_niveluri"])
def test_simple_view_shows_one_chart_and_detailed_keeps_the_others(manager: DataManager, tmp_path: Path,
                                                                  levels: bool) -> None:
    res = analysis(manager, tmp_path, levels)
    page = res.html_path.read_text(encoding="utf-8")
    inv = Inventory(page)
    assert inv.simple_charts == 1
    assert inv.visible("simple")[1] == 1  # „Simplu”: un singur grafic
    assert inv.visible("detailed")[1] == inv.charts - 1 == inv.hidden_charts  # „Detaliat”: doar cele de dinainte
    # același PNG în raport și în rezultat (aplicația îl arată din rezultat)
    assert res.simple_chart and f"base64,{res.simple_chart}" in page
    assert page.count(res.simple_chart) == 1
    # ascuns în „Detaliat”, la tipărire și fără JavaScript (fără clasa „simple” pe body)
    assert "body:not(.simple) .simple-only{display:none}" in page
    assert ".simple-only{display:none}}" in page  # în @media print
    # eticheta obligatorie, sub grafic
    figure = page[page.index('<figure class="simple-only">'):page.index("</figure>")]
    assert "<figcaption>Reper fără avantaj, nu o prognoză.</figcaption>" in figure
    # promptul nu are grafice
    assert "base64" not in res.prompt and "simple-only" not in res.prompt


def test_the_simple_chart_marks_entry_stop_and_target(manager: DataManager) -> None:
    """Liniile verticale: intrarea la 0% (S0), stopul și ținta la randamentul lor față de S0; fără niveluri doar
    intrarea. Axa se lărgește cât să le cuprindă."""
    sim = SimpleNamespace(spot=100.0, levels=SimpleNamespace(stop=88.0, target=125.0))
    fig, ax = plt.subplots()
    report_builder._level_marks(ax, sim, -0.05, 0.1)
    xs = sorted(round(line.get_xdata()[0], 6) for line in ax.lines)
    assert xs == [-12.0, 0.0, 25.0]
    texts = [x.get_text().strip() for x in ax.texts]
    assert texts == ["intrare (S0)", "stop", "țintă"]
    lo, hi = ax.get_xlim()
    assert lo < -12.0 and hi > 25.0
    plt.close(fig)

    sim = SimpleNamespace(spot=100.0, levels=SimpleNamespace(stop=None, target=None))
    fig, ax = plt.subplots()
    report_builder._level_marks(ax, sim, -0.05, 0.1)
    assert [round(line.get_xdata()[0], 6) for line in ax.lines] == [0.0]
    assert [x.get_text().strip() for x in ax.texts] == ["intrare (S0)"]
    plt.close(fig)


def test_caption_is_the_required_text_in_both_languages_and_honest_with_another_drift() -> None:
    assert "reper fără avantaj, nu o prognoză" in report_builder.simple_chart_caption("zero").lower()
    with i18n.using("en"):
        assert "no-edge baseline, not a forecast" in report_builder.simple_chart_caption("zero").lower()
    for drift in ("historical", "risk_free"):  # o simulare cu derivă nu e „fără avantaj”
        for lang in ("ro", "en"):
            with i18n.using(lang):
                text = report_builder.simple_chart_caption(drift).lower()
            assert "fără avantaj" not in text and "no-edge" not in text
            assert "prognoz" in text or "forecast" in text


def test_historical_drift_report_uses_its_own_caption(manager: DataManager, tmp_path: Path) -> None:
    res = analysis(manager, tmp_path, levels=True, drift="historical")
    page = res.html_path.read_text(encoding="utf-8")
    assert f"<figcaption>{report_builder.simple_chart_caption('historical')}</figcaption>" in page


def test_detailed_distribution_chart_is_the_same_function_as_before(manager: DataManager, tmp_path: Path) -> None:
    """„Detaliat” păstrează graficul complet (toate orizonturile, fără linii); graficul din „Simplu” e același grafic
    desenat pentru orizontul principal, cu liniile nivelurilor."""
    res = analysis(manager, tmp_path, levels=True)
    sim = res.simulation
    page = res.html_path.read_text(encoding="utf-8")
    assert report_builder.chart_distributions(sim) in page
    assert report_builder.simple_horizon(sim, "1y") == "1y"
    assert report_builder.simple_horizon(sim, "6m") == "1y"  # orizontul principal lipsă: ultimul (ca cifrele-cheie)
    png = base64.b64decode(res.simple_chart)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
