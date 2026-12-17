"""Misiunea 5, etapa 1.2: avertismentele apar o singură dată, cu gravitate, ordonate după ea; secțiunile fac doar
trimitere („vezi A3”). Verificare generală: nicio frază lungă nu apare de două ori în raport sau în prompt (în afara
tabelelor, unde rândurile pot repeta legitim aceeași sursă)."""

from __future__ import annotations

import html
import re
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from alerts import BLOCKS, INFO, MISLEADS, SEVERITY_ORDER, build_alerts, classify
from data_manager import DataManager, DataManagerConfig
from broker import CLOSE_ONLY_PREFIX
from instrument import NO_STOP_PREFIX, InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels


class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2016-01-01", periods=2600)
        rng = np.random.default_rng(3)
        c = 120 * np.exp(np.cumsum(rng.normal(0.0002, 0.015, len(idx))))
        c[-250:] = c[-251] * np.exp(np.cumsum(rng.normal(0, 0.035, 250)))  # volatilitate recentă mult mai mare
        return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Adj Close": c,
                             "Volume": 1e6}, index=idx)


def test_classification_dedup_order_and_numbering() -> None:
    texts = ["Volatilitatea recentă diferă mult de cea folosită de simulare: …",
             f"{CLOSE_ONLY_PREFIX}: instrumentul e doar pe închidere …",
             "Capital nespecificat: cifrele nete sunt pentru un cont exemplu …",
             "Modelul GJR-GARCH(1,1)-t sărit: nu converge",
             f"{CLOSE_ONLY_PREFIX}: instrumentul e doar pe închidere …",  # repetat → o singură dată
             f"{NO_STOP_PREFIX}: un CFD nu se poate dimensiona după risc …"]
    a = build_alerts(texts)
    assert [x.severity for x in a.items] == [BLOCKS, BLOCKS, MISLEADS, MISLEADS, INFO]
    assert [x.ref for x in a.items] == ["A1", "A2", "A3", "A4", "A5"]
    assert len({x.text for x in a.items}) == len(a.items) == 5
    assert a.see("close_only") == "vezi avertismentul A1" and a.see("rough") == ""
    assert SEVERITY_ORDER == (BLOCKS, MISLEADS, INFO)
    assert classify("Estimare grosieră: 5,000 traiectorii/model …") == ("rough", INFO)  # misiunea 14, A13-15
    # misiunea 29 (I6): un text fără regulă explicită e „informativ” (înainte „înșală” automat)
    assert classify("ceva nou, necunoscut") == ("altele", INFO)
    assert classify("CFD: un gap peste pragul de marjă poate duce …") == ("cfd_gap", INFO)
    assert classify("VOD.L: prețurile de pe Londra sunt în pence; setează --price-scale 0.01 …") == ("pence", MISLEADS)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?;])\s+|\n+", text)
    return [p.strip(" -•") for p in parts if len(p.strip(" -•")) >= 50]


def _html_body_text(page: str) -> str:
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S)
    t = re.sub(r"<table.*?</table>", " ", t, flags=re.S)  # rândurile tabelelor pot repeta legitim aceeași sursă
    t = re.sub(r"<img[^>]*>", " ", t)
    t = re.sub(r"<(li|p|div|h\d|br)[^>]*>", "\n", t)
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def _prompt_text(prompt: str) -> str:
    return "\n".join(ln for ln in prompt.splitlines() if not ln.lstrip().startswith("|"))


def _repeated(text: str) -> dict[str, int]:
    return {s: n for s, n in Counter(_sentences(text)).items() if n > 1}


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])


@pytest.mark.slow
@pytest.mark.parametrize("case", ["cfd_no_stop_pence", "shares_levels", "lot_too_big"])
def test_each_warning_once_ordered_and_no_repeated_sentences(manager: DataManager, tmp_path: Path, case: str) -> None:
    symbol = "VOD.L" if case == "cfd_no_stop_pence" else "SAP.DE"
    p = float(manager.load(symbol).frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=400, seed=3)
    if case == "cfd_no_stop_pence":
        kw = dict(levels=TradeLevels(None, p * 1.3, None), instrument=InstrumentConfig("cfd", spread_pct=0.002))
    elif case == "shares_levels":
        kw = dict(levels=TradeLevels(p, p * 1.2, p * 0.9), capital=10_000.0,
                  instrument=InstrumentConfig("shares", spread_pct=0.001, commission_pct=0.001))
    else:  # lotul cere mai mult risc decât bugetul → avertismentele dimensionării (și poziția 0)
        kw = dict(levels=TradeLevels(p, p * 1.2, p * 0.9), capital=10_000.0, lot_size=1000.0,
                  instrument=InstrumentConfig("shares", spread_pct=0.001))
    res = run_full_analysis(symbol, manager, sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / case,
                            copy_prompt=False, **kw)
    alerts = res.alerts
    assert alerts.items and list(res.notices) == [a.text for a in alerts.items]
    ranks = [SEVERITY_ORDER.index(a.severity) for a in alerts.items]
    assert ranks == sorted(ranks)
    page = res.html_path.read_text(encoding="utf-8")
    for a in alerts.items:
        assert page.count(html.escape(a.text)) == 1, a.text
        assert res.prompt.count(a.text) == 1, a.text
    assert _repeated(_html_body_text(page)) == {}
    assert _repeated(_prompt_text(res.prompt)) == {}
    if case == "lot_too_big":
        assert alerts.items[0].key == "zero_position" and alerts.items[0].severity == BLOCKS
    if case == "cfd_no_stop_pence":
        keys = {a.key for a in alerts.items}
        assert {"no_stop", "capital_example", "rough", "currency", "pence"} <= keys
        assert alerts.items[0].key == "no_stop" and alerts.items[0].severity == BLOCKS
        assert "estimare grosieră" not in page.split("Antet", 1)[1].split("</table>", 1)[0]  # antetul trimite la A#
        assert f"vezi avertismentul {alerts.ref('rough')}" in page
    # gravitatea e scrisă lângă fiecare avertisment, în raport și în prompt
    for a in alerts.items:
        assert f"[{a.label}] {a.ref}." in res.prompt
