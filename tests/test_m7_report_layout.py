"""Misiunea 7, 1.4: raportul începe cu rândul de cifre-cheie, apoi „Ce trebuie să fie adevărat”, apoi avertismentele
numerotate, apoi detaliile în secțiuni pliabile. Cifrele-cheie sunt EXACT cele din tabelele de mai jos și nu au
culori care depind de valoare (semafor „cumpără / nu cumpăra”)."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from data_manager import DataManager, DataManagerConfig
from expectancy import expectancy, expectancy_table, prob_with_se
from instrument import InstrumentConfig
from key_figures import key_figures
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels
from i18n import format_value as fv  # formatul afișat (limba română în teste)


class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2019-01-01", "2025-12-31")
        c = np.exp(np.cumsum(np.random.default_rng(11).normal(0, 0.012, len(idx))))
        c = c / c[-1] * 100.0
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]

    def fetch_dividends(self, symbol):  # type: ignore[no-untyped-def]
        return None


def _run(tmp_path: Path, levels: TradeLevels, instrument: InstrumentConfig):  # type: ignore[no-untyped-def]
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=1500, seed=6)
    return run_full_analysis("SAP.DE", dm, levels=levels, capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                             out_dir=tmp_path / "o", copy_prompt=False, sensitivity=False, replay=False,
                             instrument=instrument)


def test_key_figures_are_the_numbers_of_the_tables_below(tmp_path: Path) -> None:
    res = _run(tmp_path, TradeLevels(100.0, 112.0, 94.0), InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002))
    figs = {f.label: f for f in key_figures(res.simulation, res.execution, "1y")}
    first = "P(țintă înainte de stop) la 1y — reper geometric (derivă zero)"  # misiunea 14 (A13-01)
    assert list(figs) == [first, "Prag de echilibru", "EV net la 1y",
                          "P(închidere forțată) la 1y", "Marjă folosită"]
    exp = expectancy(res.simulation, res.execution)
    h = exp.get("1y")
    assert figs[first].value == prob_with_se(h.prob_target_first, exp.n_paths)
    head, rows = expectancy_table(exp)
    row = next(r for r in rows if r[0] == "1y")
    assert figs["EV net la 1y"].value.startswith(row[head.index("EV net (EUR)")] + " EUR ± ")
    page = res.html_path.read_text(encoding="utf-8")
    for f in figs.values():  # aceleași cifre și mai jos (prag, EV ± MC, închidere forțată)
        assert f.value in page
    plan = res.execution.plan
    margin = plan.notional / plan.instrument.effective_leverage
    assert figs["Marjă folosită"].value == f"{fv(margin / plan.capital * 100, '.1f')}% din capital"


def test_report_order_and_collapsible_details(tmp_path: Path) -> None:
    res = _run(tmp_path, TradeLevels(100.0, 112.0, 94.0), InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002))
    page = res.html_path.read_text(encoding="utf-8")
    keys, must, alerts = page.index('class="keyfigs"'), page.index("Ce trebuie să fie adevărat"), \
        page.index("<h2>Avertismente</h2>")
    first_details = page.index('<details class="sec"')  # „Ce înseamnă?” din „Pe scurt” e și el un <details>
    assert page.index('<section class="plain">') < keys < must < alerts < first_details
    assert page.index("<h2>Antet</h2>") > first_details  # antetul e o secțiune pliabilă
    assert page.count("<details") >= 8 and "<summary>" in page
    assert page.index("<h2>Valoarea așteptată și pragul de echilibru") > first_details


def test_key_figures_have_no_traffic_light_colors(tmp_path: Path) -> None:
    good = _run(tmp_path / "a", TradeLevels(100.0, 130.0, 98.0), InstrumentConfig("shares", spread_pct=0.0))
    bad = _run(tmp_path / "b", TradeLevels(100.0, 101.0, 80.0), InstrumentConfig("shares", spread_pct=0.02))

    def block(res) -> str:  # type: ignore[no-untyped-def]
        page = res.html_path.read_text(encoding="utf-8")
        start = page.index('class="keyfigs"')
        return page[start:page.index("</div></div></div>", start)]  # ultimul card închide și blocul

    tags = [re.findall(r'class="[^"]*"|style="[^"]*"', block(r)) for r in (good, bad)]
    assert tags[0] == tags[1]  # aceleași clase / stiluri, oricare ar fi cifrele
    assert not re.search(r"green|red|#2f855a|#c53030|#38a169", block(good) + block(bad), re.I)
    assert "fără levier" in block(good)  # acțiuni: fără marjă și fără închidere forțată, spus explicit
