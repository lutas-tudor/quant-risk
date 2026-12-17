"""M37 E5: închiderea forțată e o mecanică (o regulă simulată a brokerului), nu un cost. Textele costurilor nu o mai listează
printre costuri, iar linia ei spune ce e. Nicio cifră (rulările de referință)."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pytest

import i18n
from broker import ManualOverride, cost_banner, cost_banner_lines, override_labels
from instrument import InstrumentConfig, scope_lines

CLOSE = {"ro": re.compile(r"\bînchider\w* forțat\w*", re.I), "en": re.compile(r"\b(?:forced )?close-?outs?\b", re.I)}  # i18n: date
COST = {
    "ro": re.compile(r"\b(spread\w*|comision\w*|finanțar\w*|swap\w*|tax[ăe]\w*|conversi\w*|reținer\w* pe dividend\w*)\b", re.I),  # i18n: date
    "en": re.compile(r"\b(spread\w*|commission\w*|financing|swap\w*|tax(?:es)?|conversion|withholding)\b", re.I),
}
COST_WORD = {"ro": re.compile(r"\bcost\w*", re.I), "en": re.compile(r"\bcost\w*", re.I)}
LISTED = re.compile(r"(^|[,/+]|\b(?:și|sau|and|or)\b)\s*$", re.I)  # i18n: date
PAREN = re.compile(r"\(([^()]*)\)")


def segments(text: str) -> list[str]:
    """Bucățile în care o propoziție poate enumera costuri: parantezele (cu cuvântul de dinainte) și clauzele rămase."""
    out = []
    for m in PAREN.finditer(text):
        out.append(text[max(0, m.start() - 60):m.start()] + " " + m.group(1))
    rest = PAREN.sub(" ", text)
    out += [c for c in re.split(r"[.;:\n!?]+", rest)]
    return out


def violations(text: str, lang: str) -> list[str]:
    """Segmentele care listează închiderea forțată ca element al unei enumerări de costuri."""
    found = []
    for seg in segments(text):
        m = CLOSE[lang].search(seg)
        if m is None:
            continue
        costs = len(set(COST[lang].findall(seg)))
        if costs >= 2 or (costs == 1 and COST_WORD[lang].search(seg)):
            if LISTED.search(seg[:m.start()]) or seg[:m.start()].strip() == "":
                found.append(seg.strip())
    return found


CONFIGS = {
    "empty": {}, "spread": {"spread_pct": 0.001}, "financing": {"spread_pct": 0.001, "financing_annual_rate": 0.07},
    "daily_fx": {"spread_pct": 0.001, "financing_daily_rate": 0.0002, "fx_fee_pct": 0.004},
    "commission": {"commission_pct": 0.001, "commission_min_eur": 5.0},
    "stress": {"spread_pct": 0.001, "spread_stress_pct": 0.01, "spread_entry_pct": 0.001},
    "margin100": {"spread_pct": 0.001, "leverage": 1.0},
}


# --------------------------------------------------------------------------- #
# Detectorul (martorii lui)
# --------------------------------------------------------------------------- #
def test_the_detector_finds_the_old_sentence_and_not_the_neighbours() -> None:
    old = "Costurile instrumentului (CFD: spread, finanțare overnight și închidere forțată, taxa de conversie) sunt incluse."
    assert violations(old, "ro")
    for text in ("Acțiunile reale nu au finanțare overnight, levier sau închidere forțată.",
                 "EV = Σ P·P&L pe ieșiri: țintă / stop / închidere forțată.",
                 "Închiderea forțată la equity ≤ 50% din marjă e simulată; nu e un cost, ci o regulă a brokerului."):
        assert not violations(text, "ro")
    assert violations("Costs (CFD: spread, overnight financing and forced close-out): included.", "en")
    assert not violations("The forced close-out is simulated; it is not a cost but a broker rule.", "en")


# --------------------------------------------------------------------------- #
# Metodologia și lista de costuri
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_the_methodology_has_the_close_out_on_its_own_line(name: str, lang: str) -> None:
    cfg = InstrumentConfig("cfd", **CONFIGS[name])
    with i18n.using(lang):
        lines = [str(x) for x in scope_lines(cfg)]
        mechanic = str(i18n.t("instrument.scope_lines.closeout_mechanic", p1=50.0))
        assert not CLOSE[lang].search(lines[0])  # prima linie: costurile, fără închidere forțată
        assert [x for x in lines if CLOSE[lang].search(x)] == [mechanic]
        assert "nu e un cost" in mechanic or "not a cost" in mechanic
        for text in lines:
            assert not violations(text, lang)


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_the_cost_bullets_do_not_contain_the_close_out(name: str, lang: str) -> None:
    cfg = InstrumentConfig("cfd", **CONFIGS[name])
    with i18n.using(lang):
        lines = [str(x) for x in cfg.cost_lines()]
        mech = [str(x) for x in cfg.mechanic_lines()]
        # „spread la ieșirile stresate (stop, închidere forțată)” spune la ce ieșiri se aplică un cost, nu listează mecanica
        assert not any(CLOSE[lang].match(x) for x in lines)
        assert len(mech) == 1 and "50" in mech[0] and ("nu e un cost" in mech[0] or "not a cost" in mech[0])
        assert InstrumentConfig("shares").mechanic_lines() == [] and InstrumentConfig("etf").mechanic_lines() == []
        for x in lines:
            assert not violations(x, lang)


def test_the_financing_line_is_still_right_and_a_cfd_without_costs_says_so() -> None:
    cfg = InstrumentConfig("cfd", spread_pct=0.001, financing_annual_rate=0.07)
    with i18n.using("ro"):
        assert "finanțare overnight" in scope_lines(cfg)[0]
        none = str(scope_lines(InstrumentConfig("cfd"))[0])
        assert "0" in none and "închider" not in none.lower()


# --------------------------------------------------------------------------- #
# Cataloagele: nicio listă de costuri (compusă sau scrisă) cu închiderea forțată
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_no_catalog_sentence_enumerates_costs_with_the_close_out(lang: str) -> None:
    catalog = i18n.catalog(lang)
    assert not [k for k, v in catalog.items() if violations(re.sub(r"<[^>]+>|\{[^}]+\}", " ", v), lang)]
    gone = {"instrument.scope_lines.finantare_overnight_si", "instrument.scope_lines.inchidere_fortata",
            "instrument.cost_lines.inchidere_fortata_la"}
    assert not gone & set(catalog)


# --------------------------------------------------------------------------- #
# Bannerul costurilor și nota scanării
# --------------------------------------------------------------------------- #
class _Res:
    """Dublura unui ResolvedInstrument: doar ce citește bannerul."""

    def __init__(self, overrides: tuple[ManualOverride, ...]) -> None:
        self.overrides, self.broker_label, self.data_date = overrides, "Profil", dt.date(2026, 9, 16)


def test_a_manual_close_out_override_is_not_called_a_cost() -> None:
    labels = override_labels()
    both = _Res((ManualOverride("spread_pct", 0.0025, "manual", False), ManualOverride("margin_closeout_level", 0.4, "manual", False)))
    assert labels["margin_closeout_level"]
    with i18n.using("ro"):
        banner, lines = str(cost_banner(both)), [str(x) for x in cost_banner_lines(both)]
        assert not CLOSE["ro"].search(banner) and "0,0025" not in banner.split("spread")[0]
        mech = [x for x in lines if CLOSE["ro"].search(x)]
        assert len(mech) == 1 and "nu e un cost" in mech[0] and lines[-1] == mech[0]
    alone = _Res((ManualOverride("margin_closeout_level", 0.4, "manual", False),))
    with i18n.using("en"):
        banner = str(cost_banner(alone))
        assert not CLOSE["en"].search(banner) and "no manual overrides" in banner
        assert "not a cost" in str(cost_banner_lines(alone)[-1])


def test_the_scan_note_keeps_the_close_out_out_of_the_cost_sentence() -> None:
    import scan

    settings = scan.ScanSettings(horizons={"3m": 0.25}, focus="3m", n_paths=200,
                                 instrument=InstrumentConfig("cfd", spread_pct=0.001, financing_annual_rate=0.07))
    with i18n.using("ro"):
        note = str(scan._instrument_note(settings))
    costs = note.split("După costuri (")[1].split("</p>")[0]
    assert not CLOSE["ro"].search(costs)
    assert CLOSE["ro"].search(note.replace(costs, ""))  # regula brokerului, în paragraful ei


# --------------------------------------------------------------------------- #
# Consola
# --------------------------------------------------------------------------- #
def test_the_console_shows_the_close_out_on_the_margin_line() -> None:
    src = (Path(__file__).resolve().parents[1] / "analyze.py").read_text(encoding="utf-8")
    assert "analyze.main.margin_rules" in src
    with i18n.using("ro"):
        text = str(i18n.t("analyze.main.margin_rules", p1=1.0, p2=2.0, level=55.0))
        assert "nu costuri" in text
    with i18n.using("en"):
        assert "not costs" in str(i18n.t("analyze.main.margin_rules", p1=1.0, p2=2.0, level=55.0))
