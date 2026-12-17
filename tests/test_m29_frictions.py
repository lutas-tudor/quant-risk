"""Misiunea 29, etapa 4: fricțiunile din testul cu utilizator nou (fără interfață).

* I6 — un avertisment fără regulă explicită e „informativ”; în aplicație, textele nu numesc fișiere, căi sau chei;
* I7 — „Pe scurt” spune DE CE nu sunt costuri (comision 0%, spread necunoscut …), nu „fără costuri în calcul”;
* I12 — la CFD, „Pe scurt” are mărimea poziției, marja folosită și levierul;
* C11 — spread-ul „acțiunii reale” nu se mai propune la indici / valute / cripto;
* C12 — eticheta stopului nu mai trece peste linia intrării; C13 — pagina de limbă fără „prompt pentru alte AI-uri”.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import alerts
import i18n
import plain_summary
from broker import FieldSource, load_broker, resolve_instrument_config
from i18n import t

ROOT = Path(__file__).resolve().parents[1]
FILE_WORDS = re.compile(r"instruments\.csv|platform\.toml|profile\.toml|instrument\.toml|\[defaults|\[commission|"
                        r"spread_floor_pct|brokers/")
APP_KEYS = ("shares_compare.unknown_shares",  # misiunea 30 (B4): profilul_nu_are e fără cale peste tot
            "instrument.scope_lines.costurile_nu_sunt_2", "instrument.scope_lines.dividendele_simularea_lu",
            "run_header.facts.src_local", "broker.resolve_instrument.defaults_spread_floor",
            "broker.resolve_instrument.profilul_nu_are_2")


# --------------------------------------------------------------------------- #
# I6
# --------------------------------------------------------------------------- #
def test_a_warning_without_an_explicit_rule_is_informational_and_explicit_rules_keep_their_severity() -> None:
    assert alerts.classify("un avertisment nou, fără regulă") == ("altele", alerts.INFO)
    # regulile explicite: neschimbate (ex. volatilitatea, bootstrap-ul, rata presupusă rămân „înșală”)
    severities = {key: sev for key, sev, *_ in alerts.RULES}
    assert severities["vol"] == severities["bootstrap_bias"] == severities["assumed_rate"] == alerts.MISLEADS
    assert severities["data_expired"] == alerts.BLOCKS


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_app_variants_name_no_files_and_the_command_line_keeps_them(lang: str) -> None:
    for key in APP_KEYS:
        cli = i18n.template(key, lang)  # linia de comandă: fișierul e util acolo (scris sau dat ca {p1})
        assert FILE_WORDS.search(cli) or "{p1}" in cli, key
        assert not FILE_WORDS.search(i18n.template(f"{key}_app", lang)), key
        params = set(re.findall(r"{(\w+)", i18n.template(f"{key}_app", lang)))
        assert params <= set(re.findall(r"{(\w+)", i18n.template(key, lang))), key  # aceiași parametri (sau mai puțini)
    with i18n.using(lang):
        with i18n.using_surface("app"):
            assert str(i18n.surface_text("run_header.facts.src_local")) == i18n.template("run_header.facts.src_local_app",
                                                                                          lang)
        assert str(i18n.surface_text("run_header.facts.src_local")) == i18n.template("run_header.facts.src_local", lang)


def test_the_instruments_file_warning_is_informational_and_pathless_in_the_app() -> None:
    """A3 din testul cu utilizator nou: „profilul nu are specificații … (brokers/xtb/instruments.csv)” — „înșală”, cu
    cale. Acum: fără cale în aplicație și „informativ” (fără regulă: nimic de făcut pentru utilizator)."""
    prof = load_broker("example", ROOT / "brokers")  # profilul exemplu nu are tabel pentru ETF-uri
    with i18n.using("ro"):
        with i18n.using_surface("app"):
            res = resolve_instrument_config("ZZZ.DE", prof, kind="etf")
        (app,) = [w for w in res.warnings if "specificații pe instrument" in w]
        assert not FILE_WORDS.search(app) and alerts.classify(app) == ("altele", alerts.INFO)
        cli = resolve_instrument_config("ZZZ.DE", prof, kind="etf")
        (line,) = [w for w in cli.warnings if "specificații pe instrument" in w]
        # misiunea 30 (B4): și în linia de comandă fără cale, ca „nu e în fișierul de specificații … din profil”
        assert not FILE_WORDS.search(line) and "fișierul de specificații al brokerului din profil" in line


# --------------------------------------------------------------------------- #
# I7
# --------------------------------------------------------------------------- #
def _sources(*fields: tuple[str, str]) -> SimpleNamespace:
    return SimpleNamespace(provenance=tuple(FieldSource("x", "0", origin, field=field) for field, origin in fields))


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_no_costs_phrase_says_why(lang: str) -> None:
    with i18n.using(lang):
        xtb_shares = _sources(("spread", "implicit"), ("section:commission.shares", "profil"))
        assert plain_summary.no_costs_phrase(xtb_shares) == t("plain.costs.commission_zero_spread_unknown")
        assert plain_summary.no_costs_phrase(_sources(("spread", "implicit"))) == t("plain.costs.spread_unknown")
        assert plain_summary.no_costs_phrase(None) == t("plain.costs.none_configured")
        assert plain_summary.no_costs_phrase(_sources(("spread", "manual"))) == t("plain.costs.zero")
    ro = i18n.template("plain.costs.commission_zero_spread_unknown", "ro")
    assert ro == "comision 0%, spread necunoscut"
    for key in ("plain.ev_zero_tautology", "plain.breakeven_no_costs", "plain.ev_loss_no_costs"):
        assert "fără costuri în calcul" not in i18n.template(key, "ro") and "{costs}" in i18n.template(key, "ro")


# --------------------------------------------------------------------------- #
# I12 — din instantaneele „Pe scurt” (date controlate, test_plain_summary)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", ["cfd_stop", "cfd_limit", "cfd_usd"])
def test_the_cfd_plain_summary_has_the_position_and_the_margin(name: str) -> None:
    for lang, start in (("ro", "Poziția CFD: "), ("en", "The CFD position: ")):
        text = (ROOT / "tests" / "data" / "plain" / f"{name}_{lang}.txt").read_text(encoding="utf-8")
        line = next(x for x in text.splitlines() if x.startswith(start))
        assert ("marja folosită" in line or "margin used" in line) and ":1" in line, line
    shares = (ROOT / "tests" / "data" / "plain" / "shares_stop_ro.txt").read_text(encoding="utf-8")
    assert "Poziția CFD" not in shares


# --------------------------------------------------------------------------- #
# C11, C12, C13
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("symbol", ["^GDAXI", "EURUSD=X", "BTC-USD"])
def test_no_real_share_spread_is_offered_for_index_forex_or_crypto(symbol: str, tmp_path: Path) -> None:
    import services
    from store import WatchItem

    item = WatchItem(1, symbol, "cfd", None, None, None, "", "now", "x", "x")
    params = services.AnalysisParams(broker="example")
    paths = services.AppPaths.resolve(["--data-dir", str(tmp_path)])
    assert services.shares_spread_default(item, params, paths, {}) is None


def test_the_stop_label_is_written_outward_of_its_line() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    import report_builder

    fig, ax = plt.subplots()
    sim = SimpleNamespace(levels=SimpleNamespace(stop=98.0, target=112.0), spot=100.0)
    report_builder._level_marks(ax, sim, -0.3, 0.3)
    align = {txt.get_text().strip(): txt.get_horizontalalignment() for txt in ax.texts}
    plt.close(fig)
    with i18n.using("ro"):
        assert align[t("report_builder.simple_chart.stop")] == "right"  # spre exterior, departe de intrare
        assert align[t("report_builder.simple_chart.entry")] == "left"
        assert align[t("report_builder.simple_chart.target")] == "left"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_language_page_does_not_say_prompt_for_other_ais(lang: str) -> None:
    text = i18n.template("app.language_page.intro", lang).lower()
    assert "prompt" not in text and ("claude" in text and "gemini" in text)
