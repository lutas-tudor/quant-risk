"""Misiunea 27, partea B: moneda în care se AFIȘEAZĂ sumele (moneda contului / moneda instrumentului).

Doar afișare: o singură funcție de conversie (``display_currency.to_instrument``, cu inversa ei, dus-întors), același
curs ca analiza, nicio cifră calculată din nou. Raportul în moneda instrumentului e comparat rând cu rând cu cel în
moneda contului, cu un curs ales ca orice sumă neconvertită să iasă în evidență (1 USD = 0,5 EUR: fiecare sumă în
USD e dublul celei în EUR); procentele, probabilitățile, prețurile și R-urile rămân aceleași.
"""

from __future__ import annotations

import datetime as dt
import difflib
import math
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path

import numpy as np
import pytest

import analyze
import display_currency as dcur
import i18n
from currency import detect_currency
from data_manager import DataManager, DataManagerConfig
from fx import FxRate
from test_pipeline import FakeProvider

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
RATE = 0.5  # 1 USD = 0,5 EUR


# --------------------------------------------------------------------------- #
# Funcția unică de conversie și alegerea monedei
# --------------------------------------------------------------------------- #
def test_the_single_conversion_round_trips_to_the_original_value() -> None:
    rng = np.random.default_rng(27)
    for amount, rate in zip(rng.normal(0, 5_000, 2_000), rng.uniform(0.005, 3.0, 2_000)):
        assert math.isclose(dcur.to_account(dcur.to_instrument(amount, rate), rate), amount, rel_tol=1e-12,
                            abs_tol=1e-9)
        # rotunjit la cenți în moneda instrumentului, înapoi: aceeași sumă până la rotunjire (o jumătate de cent × curs)
        shown = round(dcur.to_instrument(amount, rate), 2)
        assert abs(dcur.to_account(shown, rate) - amount) <= 0.005 * rate + 1e-9
    assert dcur.to_instrument(89.06, 0.8906) == pytest.approx(100.0)
    assert dcur.to_account(100.0, 0.8906) == pytest.approx(89.06)


def test_money_is_unchanged_in_the_account_currency_and_converted_in_the_display_context() -> None:
    x = dcur.Money(1234.5678)
    assert x == 1234.5678 and x * 2 == 2469.1356  # aceeași valoare în calcule
    with i18n.using("ro"):
        assert i18n.num(x, "+,.2f") == i18n.num(1234.5678, "+,.2f") == "+1.234,57"
        assert i18n.t("key_figures.ev_value", ev=x, cur=dcur.CUR) == "+1.234,57 EUR"
        text = i18n.t("key_figures.ev_value", ev=x, cur=dcur.CUR)
        with dcur.displaying(dcur.DisplayCurrency("USD", RATE)):
            assert i18n.num(x, "+,.2f") == "+2.469,14"
            assert i18n.t("key_figures.ev_value", ev=x, cur=dcur.CUR) == "+2.469,14 USD"
            assert i18n.relang(text, "ro") == "+2.469,14 USD"  # textul deja calculat, refăcut din rețetă
        assert dcur.current() == dcur.ACCOUNT_DISPLAY  # contextul se închide


def test_display_choice_uses_the_analysis_rate_and_says_why_when_it_cannot() -> None:
    fresh = FxRate("USD", "EUR", 0.8906, "Yahoo", as_of=dt.date(2026, 11, 6))
    ok = dcur.instrument_display(detect_currency("AAPL.US"), fresh)
    assert ok.display == dcur.DisplayCurrency("USD", 0.8906) and ok.reason is None
    manual = FxRate("USD", "EUR", 0.5, "introdus manual", manual=True)
    assert dcur.instrument_display(detect_currency("AAPL.US"), manual).display.rate == 0.5  # cursul tău, prioritar
    # pence: moneda afișată e lira (unitatea principală), cu cursul lirei, nu × 0,01
    gbp = dcur.instrument_display(detect_currency("VOD.L"), FxRate("GBP", "EUR", 1.15, "Yahoo"))
    assert gbp.display == dcur.DisplayCurrency("GBP", 1.15)
    assert dcur.instrument_display(detect_currency("SAP.DE"), None).reason == "same"
    assert dcur.instrument_display(detect_currency("^IXIC"), None).reason == "unknown"  # ^GSPC: USD (M30)
    assert dcur.instrument_display(detect_currency("AAPL.US"), None).reason == "no_rate"
    stale = FxRate("USD", "EUR", 0.89, "Yahoo", as_of=dt.date(2026, 10, 1), stale=True)
    choice = dcur.instrument_display(detect_currency("AAPL.US"), stale)
    assert choice.display is None and choice.reason == "stale" and "VECHI" in choice.rate_label
    with i18n.using("ro"):
        assert "VECHI" in dcur.reason_text(choice) and "nu se folosește" in dcur.reason_text(choice)
        assert dcur.status_text(choice, "instrument").startswith("Sume afișate în EUR: cursul e VECHI")
        assert dcur.status_text(ok, "instrument").startswith("Sume afișate în USD (moneda instrumentului)")
    assert dcur.DisplayChoice.from_dict(ok.to_dict()) == ok
    assert dcur.DisplayChoice.from_dict(choice.to_dict()).display is None


# --------------------------------------------------------------------------- #
# Raportul în moneda instrumentului față de cel în moneda contului
# --------------------------------------------------------------------------- #
BLOCK = {"p", "li", "tr", "h1", "h2", "h3", "div", "td", "th", "dd", "dt", "figcaption", "summary", "b"}
NUMBER = re.compile(r"(?<![\w])[+\-−]?\d+(?:\.\d{3})*(?:,\d+)?(?![\w])")
CODE = re.compile(r"(?<![A-Za-z])(EUR|USD)(?![A-Za-z])")
#: Unde rămâne „EUR” lângă o sumă și în raportul în USD: cursul, regulile brokerului (comisioane, plafoane, rulaj),
#: sensibilitatea la curs (despre moneda contului) și rândul monedei de afișare.
KEPT_EUR = re.compile(r"1 USD = |EURUSD|[Cc]omision|[Pp]lafon|rulaj|Sume afișate în USD|cont în EUR|"
                      r"Conversie automată|instrument în USD")


class Blocks(HTMLParser):
    """Textul vizibil pe blocuri (fără script / style) și tabelele (antet + rânduri)."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.lines: list[str] = []
        self.tables: list[tuple[list[str], list[list[str]]]] = []
        self._cur: list[str] = []
        self._skip = 0
        self._cell: list[str] | None = None
        self._row: list[str] | None = None
        self.feed(page)
        self._flush()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "table":
            self.tables.append(([], []))
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []
        if tag in BLOCK:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip -= 1
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self.tables:
            head, rows = self.tables[-1]
            if not head:
                head.extend(self._row)
            else:
                rows.append(self._row)
            self._row = None
        if tag in BLOCK:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self._cur.append(data)
        if self._cell is not None:
            self._cell.append(data)

    def _flush(self) -> None:
        text = " ".join("".join(self._cur).split())
        if text:
            self.lines.append(text)
        self._cur = []


def _value(token: str) -> tuple[float, int]:
    raw = token.replace("−", "-").replace(".", "").replace(",", ".")
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    return float(raw), decimals


def _converted(a: str, b: str) -> bool:
    """``b`` = ``a`` / curs, până la rotunjirea afișată a fiecăruia."""
    (x, da), (y, db) = _value(a), _value(b)
    return abs(y - x / RATE) <= 0.5 * 10 ** -da / RATE + 0.5 * 10 ** -db + 1e-9


def _pair_problems(a: str, b: str) -> list[str]:
    """Două rânduri care diferă: același text, doar sumele convertite și eticheta EUR → USD."""
    if " (= " in a and " (= " not in b:  # prețul de start: paranteza în EUR lipsește când prețul e deja în USD
        a = re.sub(r" \(= [\d.,]+ EUR\)", "", a)
    if NUMBER.sub("#", CODE.sub("¤", a)) != NUMBER.sub("#", CODE.sub("¤", b)):
        return [f"alt text:\n  EUR: {a}\n  USD: {b}"]
    out = []
    for x, y in zip(NUMBER.findall(a), NUMBER.findall(b)):
        if x != y and not _converted(x, y):
            out.append(f"{x} → {y} nu e conversia (curs {RATE}): {b}")
    for m_a, m_b in zip(re.finditer(rf"({NUMBER.pattern})\s*(EUR|USD)", a), re.finditer(rf"({NUMBER.pattern})\s*(EUR|USD)", b)):
        (xa, ca), (xb, cb) = m_a.group(1, 2), m_b.group(1, 2)
        if ca == "EUR" and cb == "USD" and xa == xb and _value(xa)[0] != 0:
            out.append(f"eticheta schimbată, suma nu: {xa} {cb}: {b}")
    return out


def report_problems(eur_page: str, usd_page: str) -> list[str]:
    a, b = Blocks(eur_page), Blocks(usd_page)
    problems: list[str] = []
    sm = difflib.SequenceMatcher(a=a.lines, b=b.lines, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        if op == "insert" and all(x.startswith("Sume afișate în USD") for x in b.lines[j1:j2]):
            continue  # rândul monedei de afișare, doar în raportul convertit
        if op != "replace" or i2 - i1 != j2 - j1:
            problems.append(f"{op}: {a.lines[i1:i2]} → {b.lines[j1:j2]}")
            continue
        for x, y in zip(a.lines[i1:i2], b.lines[j1:j2]):
            problems += _pair_problems(x, y)
    # tabelele: o coloană cu moneda în antet are fiecare sumă nenulă convertită (și cele ale rândurilor neschimbate)
    assert len(a.tables) == len(b.tables)
    for (ha, ra), (hb, rb) in zip(a.tables, b.tables):
        cols = [k for k, h in enumerate(hb) if CODE.search(h)]
        for k in cols:
            if "USD" not in hb[k]:
                continue
            for row_a, row_b in zip(ra, rb):
                for x, y in zip(NUMBER.findall(row_a[k]), NUMBER.findall(row_b[k])):
                    if _value(x)[0] != 0 and not _converted(x, y):
                        problems.append(f"tabel „{hb[k]}”: {x} → {y}")
    # „EUR” rămas lângă o sumă: doar unde trebuie să rămână
    for line in b.lines:
        if re.search(rf"{NUMBER.pattern}\s*EUR", line) and not KEPT_EUR.search(line):
            problems.append(f"EUR rămas: {line}")
    return problems


@pytest.fixture()
def usd_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    """Un CFD pe AAPL.US (profilul fictiv „example”, cu comparația cu acțiunile reale și grila de niveluri), cursul
    introdus 0,5, cu raportul și în moneda instrumentului: (raport EUR, raport USD, prompt)."""
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    brokers = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", brokers / "example")
    p = float(manager.load("AAPL.US").frame["Adj Close"].iloc[-1])
    out = tmp_path / "out"
    argv = ["AAPL.US", "--entry", f"{p:.2f}", "--target", f"{p * 1.2:.2f}", "--stop", f"{p * 0.9:.2f}", "--capital",
            "10000", "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(brokers), "--compare-shares",
            "--fx-rate", str(RATE), "--display-currency", "instrument", "--paths", "300", "--horizons", "3m,1y",
            "--levels-grid", "--out-dir", str(out), "--no-clipboard", "--no-journal", "--lang", "ro"]
    assert analyze.main(argv) == 0
    eur = next(p for p in out.glob("AAPL.US_*.html") if not p.stem.endswith("_USD"))
    return eur, out / f"{eur.stem}_USD.html", out / f"{eur.stem}_prompt.txt"


@pytest.mark.slow
def test_every_amount_of_the_report_is_converted_and_nothing_else_changes(usd_run: tuple[Path, Path, Path]) -> None:
    eur, usd, prompt = usd_run
    eur_page, usd_page = eur.read_text(encoding="utf-8"), usd.read_text(encoding="utf-8")
    assert report_problems(eur_page, usd_page) == []
    assert "Sume afișate în USD (moneda instrumentului)" in usd_page and "1 USD = 0,5000 EUR" in usd_page
    assert "Sume afișate în" not in eur_page
    # promptul rămâne în moneda contului (aceleași sume ca raportul în EUR), cu eticheta fiecărei coloane de sume
    text = prompt.read_text(encoding="utf-8")
    assert "Sume afișate în" not in text
    heads = re.findall(r"(?:P&L mediu la țintă|EV net|Finanțare medie) \((EUR|USD)\)", text)
    assert heads and set(heads) == {"EUR"}
    ev = re.search(r"Valoarea așteptată netă per tranzacție la 1y: ([^ ]+) EUR", text)
    assert ev is not None and f"Valoarea așteptată netă per tranzacție la 1y: {ev.group(1)} EUR" in eur_page


def test_the_account_report_is_the_same_with_or_without_the_instrument_report(tmp_path: Path) -> None:
    """Scrierea raportului în moneda instrumentului nu atinge raportul în moneda contului și nici promptul."""
    from pipeline import build_configs, run_full_analysis
    from instrument import InstrumentConfig
    from sizing import TradeLevels

    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])
    p = float(manager.load("AAPL.US").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=3)
    fx = FxRate("USD", "EUR", RATE, "introdus manual", manual=True)
    pages = []
    for flag in (False, True):
        res = run_full_analysis("AAPL.US", manager, levels=TradeLevels(p, p * 1.2, p * 0.9), capital=10_000.0,
                                sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / f"o{flag}",
                                copy_prompt=False, instrument=InstrumentConfig("cfd", leverage=5.0, spread_pct=0.002),
                                fx=fx, display_report=flag, runs_dir=tmp_path / f"r{flag}")
        stamp = re.compile(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}")
        pages.append((stamp.sub("", res.html_path.read_text(encoding="utf-8")), stamp.sub("", res.prompt),
                      res.display_html_path))
    (page0, prompt0, none), (page1, prompt1, extra) = pages
    assert none is None and extra is not None and extra.name.endswith("_USD.html")
    assert page0 == page1 and prompt0 == prompt1
    assert (tmp_path / "rTrue").is_dir() and any((tmp_path / "rTrue").glob("*/report_USD.html"))
