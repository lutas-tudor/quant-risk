"""Misiunea 28: tabelul „Antet” din raportul HTML.

Defectul: antetul folosea funcția tabelelor numerice (valori aliniate la dreapta, fără frângere), deci o singură
valoare lungă (profilul brokerului, lista dividendelor) lățea tot tabelul și valorile scurte ieșeau din zona vizibilă
(măsurat în Chromium headless: la 1280 px toate cele 13 valori în afara zonei). Acum: un tabel propriu, cu lățimi pe
coloane, aliniat la stânga, cu textul frânt; lista dividendelor condensată (primele 3, „+ X ulterioare”, numărul și
totalul, lista completă la cerere) doar în HTML — promptul și consola păstrează textul complet.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest

import i18n
import report_builder
from pipeline import HEADER_DIVIDENDS_SHOWN, dividend_header
from instrument import InstrumentConfig
from run_header import HeaderItem

SNAPSHOTS = Path(__file__).parent / "data" / "m28"
LONG = ("XTB: documents in force from 2026-02-02 – 2026-04-14, retrieved on 2026-05-04; leverage confirmed on "
        "2026-05-04 (confirmed by the user in their own account), taking priority over the margin table")


def projected(n: int) -> list[SimpleNamespace]:
    """``n`` date ex-dividend trimestriale de câte 0,26 pe acțiune."""
    start = dt.date(2026, 11, 10)
    return [SimpleNamespace(ex_date=start + dt.timedelta(days=91 * i), amount=0.26) for i in range(n)]


def items(lang: str) -> list[HeaderItem]:
    with i18n.using(lang):
        div = dividend_header(InstrumentConfig("cfd"), SimpleNamespace(events=True, known=True), projected(8),
                              None, "USD")
    return [HeaderItem("Instrument", "CFD (leverage 5×, long)", "date"),
            HeaderItem("Broker profile", LONG, "date"), *div,
            HeaderItem("Paths / seed", "5,000 per model; seed 42", "date")]


class Cells(HTMLParser):
    """Tabelul ca listă de rânduri: (eticheta, atributele celulelor, textul fiecărei celule)."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.table_class: str | None = None
        self.rows: list[list[tuple[str, dict[str, str | None], str]]] = []
        self.cols: list[str] = []
        self._cell: tuple[str, dict[str, str | None], list[str]] | None = None
        self.feed(page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "table":
            self.table_class = a.get("class")
        elif tag == "col":
            self.cols.append(a.get("class") or "")
        elif tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self._cell = (tag, a, [])

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            name, attrs, text = self._cell
            self.rows[-1].append((name, attrs, " ".join("".join(text).split())))
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell[2].append(data)


def test_header_table_is_its_own_left_aligned_wrapping_table() -> None:
    page = report_builder.header_table(items("en"))
    t = Cells(page)
    assert t.table_class == "kv" and t.cols == ["k", "", "t"]  # lățimi fixe: eticheta, valoarea, tipul
    head, *body = t.rows
    assert [c[0] for c in head] == ["th", "th", "th"]
    for row in body:
        assert [c[0] for c in row] == ["th", "td", "td"]  # eticheta = antet de rând, valoarea și tipul = celule
        value = row[1][1]
        assert "class" not in value and "style" not in value  # nicio clasă care să oprească frângerea
    css = report_builder.CSS
    assert "table.kv{table-layout:fixed;width:100%;min-width:0}" in css
    assert "table.kv th,table.kv td{white-space:normal;text-align:left;vertical-align:top;overflow-wrap:anywhere}" in css
    # nicio regulă care să pună „nowrap” sau alinierea la dreapta pe celulele tabelului „Antet”
    assert not re.search(r"table\.kv[^{]*\{[^}]*(nowrap|text-align:right)", css)
    # tabelele numerice rămân cum erau (fără frângere, aliniate la dreapta), cu prima coloană fixă la derulare
    assert "th,td{padding:5px 6px;text-align:right;border-bottom:1px solid var(--grid);white-space:nowrap}" in css
    assert ".scroll table:not(.kv) tbody td:first-child" in css


def test_the_report_uses_the_header_table() -> None:
    import numpy as np
    import pandas as pd
    from simulation import SimulationConfig, Simulator

    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2019-01-01", periods=600)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, len(idx))))
    frame = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close}, index=idx)
    sim = Simulator(SimulationConfig(n_paths=200, chunk_size=200, horizons={"1y": 1.0})).run(frame)
    with i18n.using("en"):
        html = report_builder.build_report_html(report_builder.ReportInputs("X", frame["Adj Close"], sim,
                                                                            header=tuple(items("en"))))
    seg = html[html.index("<h2>Header</h2>"):]
    seg = seg[:seg.index("</table>")]
    assert '<table class="kv">' in seg and " class=r" not in seg  # nu mai e tabelul numeric (valori la dreapta)
    assert LONG in seg


def test_dividends_are_condensed_in_html_and_complete_in_the_prompt() -> None:
    for lang, more, total in (("ro", "+ 5 ulterioare", "în total 8 date ex-dividend, 2,08 USD/acțiune"),
                              ("en", "+ 5 later", "in all 8 ex-dividend dates, 2.08 USD/share")):
        [div] = [h for h in items(lang) if h.short]
        dates = [f"{p.ex_date:%Y-%m-%d}" for p in projected(8)]
        with i18n.using(lang):
            shown = [i18n.date(d) for d in (p.ex_date for p in projected(8))]
            full_text = div.text()
        assert more in div.short and total in div.short
        assert all(d in div.short for d in shown[:HEADER_DIVIDENDS_SHOWN])
        assert not any(d in div.short for d in shown[HEADER_DIVIDENDS_SHOWN:])
        assert all(d in div.value for d in shown) and all(d in full_text for d in shown)  # prompt / consolă: tot
        assert len(div.short) < len(div.value)
        with i18n.using(lang):
            html = report_builder.header_table([div])
        assert html.count("<details") == 1 and html.index(div.short.split(";")[0]) < html.index("<details")
        full = html[html.index("</summary>") + len("</summary>"):html.index("</details>")]
        assert all(d in full for d in shown) and len(dates) == 8
    # cel mult 3 date: textul complet, fără formă condensată
    with i18n.using("ro"):
        [few] = dividend_header(InstrumentConfig("cfd"), SimpleNamespace(events=True, known=True), projected(3),
                                None, "USD")
    assert few.short is None and "<details" not in report_builder.header_table([few])


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_header_table_snapshot(lang: str) -> None:
    """Instantaneul HTML al tabelului (``QUANT_RISK_UPDATE_SNAPSHOTS=1`` îl rescrie, ca la „Pe scurt”)."""
    with i18n.using(lang):
        page = report_builder.header_table(items(lang))
    path = SNAPSHOTS / f"header_table_{lang}.html"
    if os.environ.get("QUANT_RISK_UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(page + "\n", encoding="utf-8")
    assert page + "\n" == path.read_text(encoding="utf-8")


def test_a2_names_the_specification_file_without_an_internal_path(tmp_path: Path) -> None:
    import shutil

    import broker

    shutil.copytree(Path(__file__).resolve().parents[1] / "brokers" / "example", tmp_path / "example")
    profile = broker.load_broker("example", tmp_path)
    for lang, phrase in (("ro", "nu e în fișierul de specificații al brokerului din profil"),
                         ("en", "is not in the broker's specification file in the profile")):
        with i18n.using(lang):
            res = broker.resolve_instrument_config("DEMO.US", profile, {}, kind="cfd")
        found = [w for w in res.warnings if phrase in w]
        assert len(found) == 1 and "DEMO.US" in found[0]
        assert not any("instruments.csv" in w or "brokers/" in w for w in res.warnings)
