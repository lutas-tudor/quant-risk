"""Misiunea 35, E2 (X1 din auditul M34): pachetul de feedback promitea „fără prețuri”, dar ascundea un preț doar după
un cuvânt-cheie („S0: 84.67”): „intrarea ta 83,10”, ask-ul din „Bid / Ask: 84,20 / 84,70”, „(83.10)” și „la 86.20”
treceau. Acum orice număr din antetul, avertismentele și erorile din pachet devine ``<valoare>``, cu excepția
procentelor, a pp, a multiplilor R, a factorilor ×, a datelor / orelor / versiunii și a numărătorilor cu unitate
(traiectorii, bare, zile …). Șabloanele de issue și documentele nu mai trimit pachetul într-un loc public.

Valori-santinelă cu 3 cifre semnificative (83,1 / 84,2 / 86,3; prețul pieței 85,4): niciuna nu e o valoare de broker
(``tools/preset/xtb_content.py`` cere cel puțin 4). Doar teste publice, fără rețea."""

from __future__ import annotations

import re
import string
import sys
from datetime import datetime
from pathlib import Path

import pytest

import i18n
import repo_layout
import sanitize
from sanitize import Sanitizer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import review_pack  # noqa: E402 - unealta din tools/

SENTINELS = (83.1, 84.2, 86.3)
MARKET = 85.4
#: Formele santinelelor care NU au voie să rămână în pachet (punct sau virgulă zecimală, 1–2 zecimale).
LEAK = re.compile(r"(?<![\w.,])[-+−]?8[3456](?:[.,]\d{1,2})(?![\d])")
NOW = datetime(2026, 11, 23, 10, 0)


def _run(runs: Path, name: str, lang: str, header: list[str], warnings: list[str]) -> None:
    d = runs / name
    d.mkdir(parents=True)
    with i18n.using(lang):
        text = [i18n.t(review_pack.HEADER_KEY), *[f"- {x}" for x in header], "",
                i18n.t(review_pack.ALERTS_KEY), *[f"- {x}" for x in warnings], "", "## ALTCEVA", "- 83,10"]
    (d / "prompt.txt").write_text("\n".join(text) + "\n", encoding="utf-8")


def _header_and_warnings(lang: str) -> tuple[list[str], list[str]]:
    tr = lambda key, **p: str(i18n.tr(lang, key, **p))  # noqa: E731
    entry = tr("run_header.your_entry", entry=SENTINELS[0], unit="")
    unknown = tr("run_header.your_entry", entry=SENTINELS[0], unit=" (?)")
    start = tr("run_header.start_value", price=MARKET, unit="", eur="", mode="m", source="s", entry=entry)
    header = [tr("run_header.item_text", label="S0", value=start, kind="date"),
              tr("run_header.item_text", label="S0", value=start.replace(entry, unknown), kind="date"),
              tr("run_header.item_text", label="Bid / Ask",
                 value=tr("run_header.bid_ask", bid=SENTINELS[1], ask=SENTINELS[2], unit=""), kind="date")]
    texts = [tr("basis.notice.intrare_la_piata_intrarea_data", entry=SENTINELS[0], price=MARKET, u="", source="s"),
             tr("sizing.size_position.bugetul_de_risc", risk_budget=SENTINELS[1], lot_size=1, p1=SENTINELS[2]),
             tr("instrument.build_plan.valoarea_pozitiei_e", p1=SENTINELS[0], min_trade_value=SENTINELS[2]),
             tr("quotes.describe.bid_ask_din", bid=SENTINELS[1], ask=SENTINELS[2], spread_pct="1,3%", mid=MARKET)]
    warnings = [tr("alerts.line", severity="x", ref=f"A{i}", text=x) for i, x in enumerate(texts, start=1)]
    return header, warnings


def _log(path: Path) -> None:
    lines = []
    for lang in ("ro", "en"):
        for key in ("basis.resolve_start.un_ordin_limita_de_cumparare_app",
                    "basis.resolve_start.intrarea_difera_cu_de_pretul_app",
                    "basis.resolve_start.intrarea_difera_cu_de_pretul"):
            text = i18n.tr(lang, key, entry=SENTINELS[2], market=MARKET, p1=1.1, source="s")
            lines.append(f"2026-10-25 10:15:01 ERROR app: EntryChoiceError: {text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# roșu înaintea reparației: prețurile din antet, avertismente și jurnal ajung în pachet
# --------------------------------------------------------------------------- #
def test_the_audit_samples_lose_their_prices(tmp_path: Path) -> None:
    samples = ["Preț de start S0: 85,40 EUR (limit; Yahoo); intrarea ta 83,10", "Bid / Ask: 84,20 / 84,70",
               "the entry you gave (83.10) is not used", "A buy limit order at 86.20 above the market price 85.40"]
    runs = tmp_path / "runs"
    _run(runs, "20261120_101500_x", "ro", samples, [])
    out = "\n".join(review_pack.recent_runs(runs, Sanitizer([])))
    assert not LEAK.search(out), out
    assert "<valoare>" in out


def test_the_pack_hides_prices_in_header_warnings_and_log(tmp_path: Path) -> None:
    runs, log = tmp_path / "runs", tmp_path / "quant_risk.log"
    for lang, name in (("ro", "20261120_101500_a"), ("en", "20261121_101500_b")):
        _run(runs, name, lang, *_header_and_warnings(lang))
    _log(log)
    for lang in ("ro", "en"):
        with i18n.using(lang):
            pack = review_pack.build_pack(tmp_path / "data", runs, log, tmp_path / "brokers",
                                          tmp_path / "instrument.toml", NOW)
        found = LEAK.findall(pack)
        assert not found, (lang, found)
        assert "2026-10-25 10:15:01" in pack and "Bid / Ask" in pack
        assert i18n.tr(lang, "review_pack.build_pack.not_public") in pack


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_every_number_slot_of_the_catalog_is_masked(tmp_path: Path, lang: str) -> None:
    """Fiecare șablon din catalog cu un număr zecimal (sau un câmp numit ca un preț): santinele în câmpurile
    NEMARCATE, restul goale (cazul cel mai rău: fără monedă după preț). Un câmp e marcat — primește o valoare neutră —
    doar dacă textul șablonului de după el începe cu %, pp, R, ×, dacă e lipit de o literă dinaintea lui (P{lo:g}) sau,
    pentru un câmp care nu e un preț, dacă îl urmează o unitate de numărare din lista TESTULUI (nu din ``sanitize``).
    Orice santinelă rămasă în pachet = un preț scăpat."""
    fmt = string.Formatter()
    keys, lines = [], []
    for key, tpl in sorted(i18n.catalog(lang).items()):
        try:
            parsed = list(fmt.parse(tpl))
        except ValueError:
            continue
        params: dict = {}
        n = 0
        for i, (literal, name, spec, _conv) in enumerate(parsed):
            if name is None:
                continue
            base = re.split(r"[.\[]", name)[0]
            if not base or base.isdigit():
                params = {}
                break
            spec = spec or ""
            for inner in re.findall(r"\{(\w+)\}", spec):  # {shares:,.{lot_size}f}: câmpul din specificație
                params.setdefault(inner, 2)
            decimal = (spec.endswith(tuple("fFgGeEn")) or spec[-1:].isdigit()) and "%" not in spec                 and not spec.endswith("|de")
            if not (decimal or (not spec and PRICE_NAME.fullmatch(base))):
                params.setdefault(base, Blank())
                continue
            after = parsed[i + 1][0] if i + 1 < len(parsed) else ""
            marked = bool(re.search(r"[A-Za-z]$", literal)) or bool(_MARK_AFTER.match(after)) or (
                not PRICE_NAME.fullmatch(base) and bool(_COUNT_AFTER.match(after)))
            if marked:
                params.setdefault(base, NEUTRAL)
            else:
                params[base] = SENTINELS[n % 3]
                n += 1
        if not n:
            continue
        try:
            text = str(i18n.tr(lang, key, **params)).replace("\n", " ")
        except (KeyError, IndexError, ValueError, TypeError, AttributeError):
            continue
        keys.append(key)
        lines.append(text)
    runs = tmp_path / "runs"
    _run(runs, "20261120_101500_c", lang, lines, [])
    with i18n.using(lang):
        out = review_pack.recent_runs(runs, Sanitizer([]))
        start = out.index(i18n.t("review_pack.recent_runs.header")) + 1
    masked = out[start:start + len(lines)]
    assert len(keys) > 150 and len(masked) == len(lines)
    bad = [f"{key}: {text[:160]}" for key, text in zip(keys, masked) if LEAK.search(text)]
    assert not bad, f"{len(bad)} șabloane lasă un preț în pachet ({lang}):\n" + "\n".join(bad[:40])


#: Câmpurile numite ca un preț (în afara celor cu format zecimal).
PRICE_NAME = re.compile(r"(?i)(price|entry|stop|target|bid|ask|mid|spot|market|level|ref|close|open|limit)\w*")
#: Unitățile de numărare acceptate de TEST după un câmp care nu e preț (o listă proprie, nu ``sanitize.COUNT_UNITS``).
TEST_COUNT_WORDS = ("traiectorii", "traiectorie", "randamente", "bare", "bară", "zile", "luni", "săptămâni", "ani",
                    "rulări", "modele", "pe model", "din 100", "paths", "returns", "bars", "bar", "days", "day",
                    "months", "weeks", "years", "runs", "models", "per model", "in 100", "out of 100")
_MARK_AFTER = re.compile(r"^\s?(?:%|pp\b|R\b|×)")
_COUNT_AFTER = re.compile(r"^\s(?:de\s)?(?:" + "|".join(map(re.escape, TEST_COUNT_WORDS)) + r")(?![\w-])")
NEUTRAL = 12.5  # valoarea câmpurilor marcate (procente, R, numărători): nu seamănă cu o santinelă


class Blank:
    """Un parametru gol: cazul cel mai rău (fără monedă sau unitate după un preț)."""

    def __format__(self, spec: str) -> str:
        return ""

    def __str__(self) -> str:
        return ""

    __repr__ = __str__


# --------------------------------------------------------------------------- #
# ce rămâne în pachet (gardă: verde înainte și după)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_pack_keeps_counts_dates_versions_percentages_and_r(tmp_path: Path, lang: str) -> None:
    import datetime as dt

    from version import VERSION_TEXT

    tr = lambda key, **p: str(i18n.tr(lang, key, **p))  # noqa: E731
    with i18n.using(lang):
        keep = [tr("run_header.window", years=5, n=1250,
                   span=tr("run_header.window_span", first=dt.date(2021, 11, 22), last=dt.date(2026, 11, 20))),
                tr("run_header.cfd_leverage", leverage=5.0), VERSION_TEXT, i18n.pct(0.125), "-0,20 R",
                "± 0,8 pp", "GJR-GARCH(1,1)-t", "seed 42", "60–252 de zile" if lang == "ro" else "60–252 days"]
    runs = tmp_path / "runs"
    _run(runs, "20261120_101500_d", lang, keep, [])
    out = "\n".join(review_pack.recent_runs(runs, Sanitizer([])))
    for piece in keep:
        assert piece in out, (piece, out)


def test_quantities_and_short_words_are_not_count_units(tmp_path: Path) -> None:
    for word in ("acțiuni", "acțiune", "shares", "share", "unități", "unitate", "units", "unit", "loturi", "lot",
                 "lots", "CFD", "s", "an", "zi", "puncte", "points", "EUR", "USD", "GBp"):
        assert word not in sanitize.COUNT_UNITS
    assert set(sanitize.COUNT_UNITS) <= set(TEST_COUNT_WORDS) | {"de traiectorii"}
    runs = tmp_path / "runs"
    _run(runs, "20261120_101500_e", "ro", ["12 acțiuni", "0,5 units", "1.23457e+06", "la 83,10 s-ar executa"], [])
    out = "\n".join(review_pack.recent_runs(runs, Sanitizer([])))
    assert "12 acțiuni" not in out and "0,5 units" not in out and "e+06" not in out and "83,10" not in out


# --------------------------------------------------------------------------- #
# textele: pachetul nu merge într-un loc public
# --------------------------------------------------------------------------- #
def _flat(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def test_the_issue_templates_and_security_say_not_to_paste_the_pack() -> None:
    tpl = repo_layout.public_doc(".github/ISSUE_TEMPLATE")
    for name in ("bug_report.md", "question.md"):
        text = _flat(tpl / name)
        assert "Do not paste the feedback pack" in text and "Nu lipi aici pachetul de feedback" in text, name
    bug = _flat(tpl / "bug_report.md")
    assert "pasting it here" not in bug and "prices" in bug
    security = _flat(repo_layout.public_doc("SECURITY.md"))
    assert "designed to be shared" not in security and "never paste it into an issue" in security
    assert "@" not in security


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_feedback_texts_keep_the_pack_out_of_public_places(lang: str) -> None:
    channel = i18n.tr(lang, "app.page_feedback.trimite_notele_si", feedback_channel="GitHub → x → Issues")
    assert ("niciodată într-un loc public" if lang == "ro" else "never in a public place") in channel
    value = "<valoare>" if lang == "ro" else "<value>"
    assert value in i18n.tr(lang, "review_pack.build_pack.generat_de_tools")
    assert value in i18n.tr(lang, "app.feedback_section.versiunile_antetul_si")
    guide = (ROOT / ("GHID_TESTER.md" if lang == "ro" else "GHID_TESTER.en.md"))
    if guide.is_file():  # ghidul pilotului (în exportul public e înlocuit cu o trimitere spre README)
        text = guide.read_text(encoding="utf-8")
        assert ("loc public" if lang == "ro" else "public place") in text
        assert len(text.splitlines()) < 80


def test_the_feedback_template_never_sends_the_pack_to_the_channel() -> None:
    """Revizuirea M35: în exportul public canalul devine „GitHub → … → Issues”; șablonul nu mai spune să atașezi
    pachetul notelor trimise acolo."""
    text = " ".join((Path(__file__).resolve().parents[1] / "SABLON_FEEDBACK.md").read_text(encoding="utf-8").split())
    assert "Atașează pachetul" not in text and "Attach the feedback pack" not in text
    assert "niciodată într-un loc public" in text and "never in a public place" in text
