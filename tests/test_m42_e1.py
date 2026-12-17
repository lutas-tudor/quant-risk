"""Misiunea 42 (E1): nucleul citirii unui număr tastat în aplicație (``services.read_number``).

Constatarea (reprodusă în browser, 28.11.2026): câmpurile erau ``<input type="number">`` — „20.000,5” devenea 20.0005,
„1,5” devenea 15, „-100” revenea în tăcere la valoarea veche. Nucleul primește TEXTUL, limba și limitele și întoarce
valoarea, „gol” sau „respins” (cu mesajul: numele câmpului, ce s-a scris, limitele) și ecoul „Citit: …”. Regulile sunt cele
ale parserului existent (``i18n.parse_number``, același din editorul „Listă”), extinse doar cu minusul tipografic, simbolurile
monetare și „%”; nicio valoare acceptată până acum nu se schimbă. Fără apelanți la E1.
"""

from __future__ import annotations

import math

import pytest

import i18n
import services
from services import read_number

NBSP, THIN = " ", " "

# (text, valoare) — aceeași în ambele limbi
BOTH = [("20000", 20000.0), ("20 000", 20000.0), (f"20{NBSP}000", 20000.0), (f"20{THIN}000", 20000.0),
        ("20.000,5", 20000.5), ("20,000.5", 20000.5), ("+5", 5.0), ("-5", -5.0), ("−5", -5.0), ("–5", -5.0),
        ("€ 20 000", 20000.0), ("20 000 EUR", 20000.0), ("$5", 5.0), ("5 USD", 5.0), ("0", 0.0)]
# revizuirea E1: „99999999999999999999” era citit 1e20 (rotunjit); acum refuzat (test_review_huge_numbers…)
RO = [("20000,5", 20000.5), ("1,5", 1.5), ("0,1", 0.1), ("0.1", 0.1), ("240.47", 240.47), ("1,500", 1.5),
      ("20.000", None)]  # „20.000” în română = ambiguu (mesaj), ca „1.500”
EN = [("20000.5", 20000.5), ("1.5", 1.5), ("0.1", 0.1), ("0,1", 0.1), ("240,47", 240.47), ("1.500", 1.5),
      ("20,000", None)]


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text, value", BOTH)
def test_the_same_reading_in_both_languages(lang: str, text: str, value: float) -> None:
    r = read_number(text, lang=lang, label="Capital")
    assert r.status == "value" and r.value == pytest.approx(value), (text, r)


@pytest.mark.parametrize("lang, cases", [("ro", RO), ("en", EN)])
def test_the_language_rule_and_the_ambiguous_strings(lang: str, cases: list) -> None:
    for text, value in cases:
        r = read_number(text, lang=lang, label="Capital")
        if value is None:
            assert r.status == "rejected" and r.value is None and text in str(r.message), (text, r)
        else:
            assert r.status == "value" and r.value == pytest.approx(value), (text, r)


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text", ["1.500" if True else "", "1,500"])
def test_1500_is_asked_in_the_language_that_groups_by_its_separator(lang: str, text: str) -> None:
    r = read_number(text, lang=lang, label="Capital")
    ambiguous = (lang == "ro" and text == "1.500") or (lang == "en" and text == "1,500")
    assert (r.status == "rejected") is ambiguous, (lang, text, r)
    if ambiguous:
        assert "1500" in str(r.message) and ("1,5" in str(r.message) or "1.5" in str(r.message))


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text", ["1e3", "NaN", "nan", "inf", "-inf", "1e309", "abc", "1/2", "0x10", "1..5", "--5", "5-"])
def test_unreadable_strings_are_rejected_with_the_field_and_the_text(lang: str, text: str) -> None:
    r = read_number(text, lang=lang, label="Capital")
    assert r.status == "rejected" and r.value is None
    assert str(r.message).startswith("Capital") and text in str(r.message)


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text", ["", "   ", NBSP, None])
def test_empty_is_not_rejected(lang: str, text: str | None) -> None:
    r = read_number(text, lang=lang, label="Capital")
    assert r.status == "empty" and r.value is None and r.message is None


@pytest.mark.parametrize("lang, text, expected", [
    ("ro", "-100", "Capital: ai scris -100; valoarea trebuie să fie mai mare decât 0"),
    ("en", "-100", "Capital: you wrote -100; the value must be greater than 0")])
def test_the_capital_message_of_the_mission(lang: str, text: str, expected: str) -> None:
    with i18n.using(lang):
        r = read_number(text, lang=lang, lo=0.0, lo_open=True, label="Capital")
    assert r.status == "rejected" and str(r.message) == expected


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_limits_messages(lang: str) -> None:
    with i18n.using(lang):
        between = read_number("150", lang=lang, lo=0.0, hi=100.0, label="Alocare")
        above = read_number("-1", lang=lang, lo=0.0, label="Spread")
        below = read_number("5", lang=lang, hi=1.0, label="X")
        whole = read_number("2,5" if lang == "ro" else "2.5", lang=lang, lo=1, hi=10, integer=True, label="Pași")
        edge = read_number("100", lang=lang, lo=0.0, hi=100.0, label="Alocare")
        zero = read_number("0", lang=lang, lo=0.0, label="Spread")
    for r, label in ((between, "Alocare"), (above, "Spread"), (below, "X"), (whole, "Pași")):
        assert r.status == "rejected" and str(r.message).startswith(label + ":"), r
    assert "100" in str(between.message) and "0" in str(between.message)
    assert edge.status == "value" and edge.value == 100.0 and zero.status == "value"  # limitele sunt incluse


def test_integer_fields_return_int_and_never_truncate() -> None:
    r = read_number("20000", lang="ro", integer=True, lo=100, hi=100000, label="Traiectorii")
    assert r.status == "value" and r.value == 20000 and isinstance(r.value, int)
    assert read_number("2000,7", lang="ro", integer=True, label="Traiectorii").status == "rejected"  # nu 2000


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_percent_fields_accept_the_percent_sign(lang: str) -> None:
    r = read_number("0,25%" if lang == "ro" else "0.25%", lang=lang, percent=True, label="Spread")
    assert r.status == "value" and r.value == pytest.approx(0.25)
    assert read_number("0,25%", lang=lang, percent=False, label="Capital").status == "rejected"


@pytest.mark.parametrize("lang, text, echo", [("ro", "20.000,5", "Citit: 20.000,50"), ("en", "20,000.5", "Read: 20,000.50"),
                                              ("ro", "0,1", "Citit: 0,10"), ("en", "0.1", "Read: 0.10")])
def test_the_echo_is_in_the_language_format(lang: str, text: str, echo: str) -> None:
    with i18n.using(lang):
        r = read_number(text, lang=lang, decimals=2, label="Capital")
    assert str(r.echo) == echo


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("value, decimals, integer", [(20000.0, 2, False), (1500.0, 0, True), (1500.0, 2, False),
                                                      (0.1, 4, False), (12.3456, 4, False), (1234567.0, 0, True),
                                                      (100000, 0, True), (0.0, 2, False), (-5.25, 2, False)])
def test_the_shown_value_reads_back_to_itself(lang: str, value: float, decimals: int, integer: bool) -> None:
    """Formatul afișat e mereu acceptat la citire, cu aceeași valoare (un „1.500” afișat în română ar fi ambiguu)."""
    shown = services.format_number(value, lang=lang, decimals=decimals, integer=integer)
    r = read_number(shown, lang=lang, integer=integer, label="X")
    assert r.status == "value" and math.isclose(r.value, value), (shown, r)


def test_the_shown_value_uses_the_language_format() -> None:
    assert services.format_number(20000.0, lang="ro", decimals=2) == "20.000,00"
    assert services.format_number(20000.0, lang="en", decimals=2) == "20,000.00"


# --------------------------------------------------------------------------- revizuirea E1
@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("value", [1000.0, 1500.0, 20000.0, -1000.0, 1e-7, 0.0001234, 1.23456789, 1234.5, 0.1 + 0.2])
def test_review_the_shown_value_without_decimals_reads_back_exactly(lang: str, value: float) -> None:
    shown = services.format_number(value, lang=lang)
    r = read_number(shown, lang=lang, label="X")
    assert r.status == "value" and math.isclose(r.value, value, rel_tol=1e-12, abs_tol=0.0), (shown, r)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_review_decimals_never_hide_a_saved_value(lang: str) -> None:
    shown = services.format_number(0.0001234, lang=lang, decimals=2)
    assert math.isclose(read_number(shown, lang=lang, label="X").value, 0.0001234), shown
    assert services.format_number(-0.0, lang=lang, decimals=2) in ("0,00", "0.00")


@pytest.mark.parametrize("lang, text, value", [("ro", "0,123456", 0.123456), ("en", "0.123456", 0.123456),
                                               ("ro", "0,00000001", 1e-8)])
def test_review_the_echo_shows_the_value_read_not_a_rounded_one(lang: str, text: str, value: float) -> None:
    with i18n.using(lang):
        r = read_number(text, lang=lang, decimals=2, label="X")
    assert r.value == pytest.approx(value)
    assert read_number(str(r.echo).split(": ", 1)[1], lang=lang, label="X").value == pytest.approx(value), r.echo


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text", ["1 5", "2 0000", "1 0 0", "1'2'3", " 1 5 ", "12 34"])
def test_review_spaces_must_be_thousands_groups(lang: str, text: str) -> None:
    assert read_number(text, lang=lang, label="X").status == "rejected", text


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text, value", [("1 234 567", 1234567.0), ("20 000,5", 20000.5), ("1'234", 1234.0)])
def test_review_real_thousands_groups_with_spaces_still_work(lang: str, text: str, value: float) -> None:
    if lang == "en" and "," in text:
        text = text.replace(",", ".")
    r = read_number(text, lang=lang, label="X")
    assert r.status == "value" and r.value == pytest.approx(value), (text, r)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_review_limits_and_integer_echo_are_in_a_form_the_field_accepts(lang: str) -> None:
    with i18n.using(lang):
        r = read_number("5", lang=lang, lo=1000, hi=100000, label="X")
        echo = read_number("1500", lang=lang, integer=True, label="X").echo
    for limit in ("1000", "100000"):
        assert limit in str(r.message), r.message
    assert str(echo).endswith(": 1500"), echo


def test_review_huge_numbers_are_refused_not_rounded() -> None:
    assert read_number("20000000000000001", lang="ro", integer=True, label="X").status == "rejected"
    assert read_number("99999999999999999999", lang="ro", label="X").status == "rejected"


def test_review_half_rounds_up_when_shown_without_decimals() -> None:
    assert services.format_number(123456.5, lang="ro", integer=True) == "123457"
    assert services.format_number(-2.5, lang="ro", integer=True) == "-2"  # de la jumătate în sus: floor(x + 0,5)


# --------------------------------------------------------------------------- verificarea reparațiilor E1
@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("value", [2.4, 2.5, 2.6, -2.5, 0.825, 82.5])
def test_verify_decimals_zero_never_rounds_a_fractional_value(lang: str, value: float) -> None:
    shown = services.format_number(value, lang=lang, decimals=0)
    assert read_number(shown, lang=lang, label="X").value == value, shown
    with i18n.using(lang):
        echo = str(read_number(shown, lang=lang, decimals=0, label="X").echo)
    assert read_number(echo.split(": ", 1)[1], lang=lang, label="X").value == value, echo


def test_verify_extreme_saved_values_do_not_crash() -> None:
    for v in (1e28, 1e30, float("nan"), float("inf"), -float("inf")):
        for kw in ({"integer": True}, {"decimals": 0}, {"decimals": 2}, {}):
            services.format_number(v, lang="ro", **kw)  # fără excepție
    assert services.format_number(float("nan"), lang="ro") == ""


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text", ["1	5", "1 5", "1　5"])
def test_verify_any_whitespace_must_be_a_thousands_group(lang: str, text: str) -> None:
    assert read_number(text, lang=lang, label="X").status == "rejected", repr(text)


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("text, value", [("- 20 000", -20000.0), ("- 5", -5.0), ("+ 5", 5.0)])
def test_verify_a_space_after_the_sign_is_accepted(lang: str, text: str, value: float) -> None:
    r = read_number(text, lang=lang, label="X")
    assert r.status == "value" and r.value == value, r


@pytest.mark.parametrize("lang, text", [("ro", "€ e"), ("ro", "EUR u"), ("en", "€ a")])
def test_verify_the_quoted_text_does_not_garble_the_message(lang: str, text: str) -> None:
    with i18n.using(lang):
        msg = str(read_number(text, lang=lang, label="X").message)
        expected = str(i18n.t("services.read_number.prefix", label="X", why=i18n.t("i18n.parse_number.invalid", text=text)))
    assert msg == expected, msg


def test_review_the_message_quotes_what_was_typed() -> None:
    with i18n.using("ro"):
        r = read_number("EUR 1.000,5 %", lang="ro", label="X")
    assert "EUR 1.000,5 %" in str(r.message), r.message
