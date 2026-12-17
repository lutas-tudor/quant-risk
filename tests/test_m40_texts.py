"""Misiunea 40 (E7): două texte greșite.

F15: prețul închiderii forțate „după un an de swap”, ajuns peste prețul de start, era spus „o scădere de -21,0%” (o creștere).
F17: comentariul profilului exemplu spunea că reținerea pe dividend „NU intră în EV” (intră, din misiunea 4), iar motivul
„0% — neconfirmat” al unui CFD fără regulă spunea „rata CFD pentru această piață nu e în documentele brokerului” și când
regula pieței există, dar cere categoria instrumentului (lipsă din tabel) — sau fără niciun profil.
"""
from __future__ import annotations

import itertools
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import alerts
import i18n
import instrument
import pipeline
from instrument import InstrumentConfig, margin_levels, margin_lines
from test_m39_margin_thresholds import plan

ROOT = Path(__file__).resolve().parents[1]
FALL_MINUS = {"ro": r"scădere de -|scădere de −", "en": r"fall of -|fall of −"}  # i18n: date


@pytest.fixture(autouse=True)
def _memory(monkeypatch: pytest.MonkeyPatch) -> None:
    import simulation

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_threshold_price_above_the_start_is_never_a_fall(lang: str) -> None:
    seen_over = 0
    for lev, co, w, extra, swap in itertools.product((1.5, 2.0, 5.0, 20.0, 30.0), (0.5, 0.55, 1.0),
                                                     (None, 0.5, 0.55, 1.0, 1.2), (0.0, 0.002, 0.3), (0.0, 0.0003)):
        p = plan(lev, co, w, extra, swap)
        with i18n.using(lang):
            text = " ".join(str(x) for x in margin_lines(p))
        assert not re.search(FALL_MINUS[lang], text), ((lev, co, w, extra, swap), text)
        ml = margin_levels(p)
        if ml.closeout_price_1y is not None and ml.closeout_price_1y > ml.spot:
            seen_over += 1
            n = instrument._flat_closeout_bar(p)
            assert n is not None and (f"{n} " in text or ("prima bară" if lang == "ro" else "first bar") in text), text  # i18n: date
    assert seen_over > 10


def test_below_the_start_the_text_is_unchanged() -> None:
    """Prețurile sub S0: aceeași frază ca înainte (formula „la o scădere de x%”)."""
    p = plan(5.0, 0.5, None, 0.3, 0.0)
    ml = margin_levels(p)
    assert ml.closeout_price < ml.spot and ml.closeout_price_1y == ml.closeout_price
    with i18n.using("ro"):
        text = " ".join(str(x) for x in margin_lines(p))
        assert str(i18n.t("instrument.at.la_o_scadere", p1=ml.closeout_price, unit=p.price_label,
                          p2=ml.drop(ml.closeout_price) * 100)) in text


def test_the_example_profile_says_the_withholding_is_in_the_ev() -> None:
    text = (ROOT / "brokers" / "example" / "profile.toml").read_text(encoding="utf-8")
    assert "NU intră în EV" not in text and "INTRĂ în EV" in text  # i18n: date


def _run(tmp_path: Path, symbol: str, extra: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    import shutil

    import analyze

    csv = tmp_path / "csv"
    csv.mkdir(exist_ok=True)
    shutil.copy(ROOT / "samples" / "DEMO.DE.csv", csv / f"{symbol}.csv")
    args = [symbol, "--csv-dir", str(csv), "--cache-dir", str(tmp_path / "cache"), "--out-dir", str(tmp_path / "o"),
            "--no-journal", "--no-clipboard", "--fast", "--no-replay", "--no-sensitivity", "--target-pct", "0.1",
            "--stop-pct", "0.05", "--instrument", "cfd", "--leverage", "5", "--capital", "10000",
            "--dividend-yield-pct", "0.03", "--horizons", "6m", "--no-bootstrap-check", *extra]
    assert analyze.main(args) == 0
    return capsys.readouterr().out


OLD_REASON = "rata CFD pentru această piață nu e în documentele brokerului"  # i18n: date


@pytest.mark.parametrize("broker_args", [[], ["--broker", "example"]], ids=["fara_profil", "fara_rand"])
def test_the_reason_of_an_unknown_cfd_withholding_is_the_real_one(tmp_path: Path, broker_args: list[str],
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """Misiunea 40 (E7, F17 b): DEMO.DE ca CFD, cu dividende — fără profil, motivul nu mai spune „rata CFD pentru această
    piață nu e în documentele brokerului”; cu profilul exemplu (regula pentru Germania cere categoria „acțiuni”, iar
    DEMO.DE nu are un rând CFD în tabel), motivul spune că rândul lipsește și că regula cere categoria."""
    out = _run(tmp_path, "DEMO.DE", broker_args, capsys)
    assert OLD_REASON not in out, out
    if broker_args:
        assert "DEMO.DE nu are un rând CFD în fișierul de specificații" in out, out  # i18n: date
    else:
        assert "fără un profil de broker" in out, out  # i18n: date


def test_a_row_without_a_category_is_not_called_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Revizuirea E7: rândul există, dar fără categorie — motivul nu spune „nu e în fișierul de specificații”."""
    import shutil

    brokers = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    table = brokers / "example" / "instruments.csv"
    row = ("DEMO.DE,cfd,EUR,EXEMPLU fictiv / fictitious EXAMPLE,,,25,0.002,,,,-0.00043,-0.00014,,08:15 - 16:45 Lu - Vi,"
           "true,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values")
    raw = table.read_bytes()
    nl = b"\r\n" if b"\r\n" in raw else b"\n"
    table.write_bytes(raw.rstrip(b"\r\n") + nl + row.encode("utf-8") + nl)
    out = _run(tmp_path, "DEMO.DE", ["--broker", "example", "--brokers-dir", str(brokers)], capsys)
    assert "nu e în fișierul de specificații" not in out and "nu are un rând CFD" not in out, out  # i18n: date
    assert "nu are categorie" in out, out  # i18n: date


def test_a_market_without_a_rule_does_not_blame_the_category(tmp_path: Path,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    """Revizuirea E7: Toronto — piața nu se recunoaște după simbol, deci regulile pe țară / regiune ale profilului
    exemplu nu se pot aplica (verificarea reparațiilor: nu „profilul nu are o regulă pentru această piață”)."""
    out = _run(tmp_path, "ZZ.TO", ["--broker", "example", "--quote-currency", "EUR"], capsys)
    assert OLD_REASON not in out and "fără categoria lui" not in out, out  # i18n: date
    assert "piața instrumentului nu se recunoaște după simbol" in out, out  # i18n: date
    assert "nu are o regulă de reținere CFD pentru această piață" not in out, out  # i18n: date


def test_the_profile_says_why_no_dividend_rule_applies() -> None:
    import dataclasses

    from broker import load_broker, resolve_instrument_config

    example = load_broker("example", ROOT / "brokers")
    assert example.dividend_gap("DEMO.DE", "cfd", None, "EUR") == "category"
    assert example.dividend_gap("ZZ.TO", "cfd", None, "EUR") == "unknown_market"
    from broker import DividendRule

    only_fr = dataclasses.replace(example, dividend_tax=[DividendRule("FR", 0.3, countries=("FR",))])
    assert only_fr.dividend_gap("DEMO.DE", "cfd", None, "EUR") == "market"  # țara cunoscută, fără regulă
    assert dataclasses.replace(example, dividend_tax=[]).dividend_gap("DEMO.DE", "cfd", None, "EUR") == "none"
    assert resolve_instrument_config("DEMO.DE", example, {}, kind="cfd").dividend_gap == "category"
    assert resolve_instrument_config("SAP.DE", example, {}, kind="cfd").dividend_gap == ""  # regula se aplică


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_general_reason_of_the_comparison_is_not_the_old_one(lang: str) -> None:
    from shares_compare import unknown_cfd

    old = {"ro": OLD_REASON, "en": "the CFD rate for this market is not in the broker's documents"}[lang]
    with i18n.using(lang):
        assert old not in unknown_cfd().source and unknown_cfd().source


def test_the_closeout_line_does_not_say_unreachable_and_closed_without_the_condition() -> None:
    """Revizuirea E7: „nu poate fi atins (capitalul acoperă pierderea totală)” lângă „swap-ul consumă rezerva … se închide
    forțat” — fraza spune că prima parte e fără swap."""
    seen = 0
    for lev, co, extra, swap in itertools.product((1.0, 1.5, 2.0), (0.55, 0.95, 1.0), (0.0005, 0.001, 0.01, 0.05),
                                                  (0.0002, 0.0003)):
        p = plan(lev, co, None, extra, swap)
        ml = margin_levels(p)
        if ml.closeout_price is not None or ml.closeout_price_1y is None or ml.closeout_price_1y <= ml.spot:
            continue
        seen += 1
        # i18n: date — fragmentele frazei în ambele limbi
        for lang, unreachable, without in (("ro", "nu poate fi atins", "calculate fără swap"),
                                           ("en", "cannot be reached", "computed without")):
            with i18n.using(lang):
                text = " ".join(str(x) for x in margin_lines(p))
            assert unreachable not in text or without in text, ((lev, co, extra, swap), text)
    assert seen


def div_yield() -> object:
    return SimpleNamespace(known=True, value=0.03)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_each_reason_of_an_unknown_cfd_withholding(lang: str) -> None:
    cfd = InstrumentConfig("cfd", leverage=5)
    cases = {"no_row": SimpleNamespace(spec=None, symbol="KO.US", dividend_gap="category"),
             "no_category": SimpleNamespace(spec=SimpleNamespace(category=""), symbol="KO.US", dividend_gap="category"),
             "other": SimpleNamespace(spec=SimpleNamespace(category="etf"), symbol="KO.US", dividend_gap="category"),
             "market": SimpleNamespace(spec=None, symbol="KO.US", dividend_gap="market"),
             "no_rules": SimpleNamespace(spec=None, symbol="KO.US", dividend_gap="none"),
             "unknown_market": SimpleNamespace(spec=None, symbol="CEZ1.CZ", dividend_gap="unknown_market")}
    old = {"ro": OLD_REASON, "en": "the CFD rate for this market is not in the broker's documents"}[lang]
    # i18n: date — fragmentele motivelor în ambele limbi
    expected = {"ro": {"none": "fără un profil de broker", "no_row": "nu are un rând CFD", "no_category": "nu are categorie",
                       "other": "etf", "market": "pentru această piață", "no_rules": "nicio regulă de reținere CFD",
                       "unknown_market": "nu se recunoaște după simbol"},
                "en": {"none": "without a broker profile", "no_row": "has no CFD row", "no_category": "has no category",
                       "other": "etf", "market": "for this market", "no_rules": "no CFD withholding rule",
                       "unknown_market": "not recognised from the symbol"}}[lang]
    with i18n.using(lang):
        texts = {name: str(pipeline.withholding_notice(None, cfd, "KO.US", div_yield(), cs))
                 for name, cs in (("none", None), *cases.items())}
        for name, text in texts.items():
            assert old not in text, (name, text)
            assert alerts.classify(text)[1] == alerts.MISLEADS, text
            assert expected[name] in text, (name, text)
        assert "KO.US" in texts["no_row"] and "KO.US" in texts["no_category"]
