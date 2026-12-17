"""Misiunea 43 (E1): ambiguitatea „separatorul de mii al limbii + exact 3 cifre” nu se aplică unui număr care nu poate fi
o grupă de mii (prima grupă are 1–3 cifre și nu începe cu 0): „0.825”, „0.250”, „00.500”, „1234.567” în română (și
„0,825”, „1234,567” în engleză) sunt zecimale; „1.500”, „10.000”, „20.000”, „100.000” (RO) și „1,500” (EN) rămân întrebări,
cu un mesaj care spune ce înseamnă fiecare variantă; „20.000” în engleză rămâne 20 (decizia autorului). Ecoul „Citit: …”
apare după orice editare (și la „0,825”), nu la încărcarea paginii. Nicio valoare acceptată până acum nu se schimbă.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import replace
from pathlib import Path

import pytest

import i18n
import services
from i18n import t
from services import read_number

NEW_DECIMALS = {"ro": ["0.825", "0.250", "0.100", "00.500", "1234.567", "-0.825", "+0.250", "0.000"],
                "en": ["0,825", "0,250", "1234,567", "00,500", "-0,825"]}
STILL_ASKED = {"ro": ["1.500", "10.000", "20.000", "100.000", "-1.500", "+10.000"], "en": ["1,500", "20,000", "-1,500"]}


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_number_that_cannot_be_a_thousands_group_is_decimal(lang: str) -> None:
    for text in NEW_DECIMALS[lang]:
        r = read_number(text, lang=lang, label="X")
        expected = float(text.replace(",", "."))
        assert r.status == "value" and r.value == pytest.approx(expected), (text, r)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_real_thousands_groups_are_still_asked(lang: str) -> None:
    for text in STILL_ASKED[lang]:
        assert read_number(text, lang=lang, label="X").status == "rejected", text
    assert read_number("20.000", lang="en", label="X").value == 20.0  # decizia autorului: în engleză, 20


@pytest.mark.parametrize("lang, text", [("ro", "10.000"), ("ro", "1.500"), ("ro", "1.234"), ("en", "1,500"),
                                        ("en", "10,000")])
def test_the_ambiguous_message_says_both_meanings_and_both_read_back(lang: str, text: str) -> None:
    sep = "." if lang == "ro" else ","
    whole_value = float(text.replace(sep, ""))
    decimal_value = float(text.replace(sep, "."))
    with i18n.using(lang):
        msg = str(read_number(text, lang=lang, label="X").message)
    nums = re.findall(r"[0-9][0-9.,]*", msg.split("”", 1)[1])
    values = set()
    for n in nums:
        r = read_number(n.rstrip(".,"), lang=lang, label="X")
        if r.status == "value":
            values.add(r.value)
    assert whole_value in values and decimal_value in values, (msg, values)
    assert ("poate fi" in msg) if lang == "ro" else ("can be" in msg), msg  # ce înseamnă fiecare variantă


def _old_parse(text: str, lang: str) -> float | None:
    """``i18n.parse_number`` de la ``m43-start`` (înghețat aici): regula ambiguității pe orice parte întreagă."""
    s = re.sub(r"[\s   ']", "", text)
    if not s:
        return None
    dot, comma = s.count("."), s.count(",")
    if dot and comma:
        last = "." if s.rfind(".") > s.rfind(",") else ","
        other = "," if last == "." else "."
        if s.count(last) > 1 or not i18n._grouped(s[:s.rfind(last)], other):
            raise ValueError("invalid")
        s = s.replace(other, "").replace(last, ".")
    elif dot > 1 or comma > 1:
        if not i18n._grouped(s, "." if dot else ","):
            raise ValueError("invalid")
        s = s.replace(".", "").replace(",", "")
    elif dot or comma:
        sep = "." if dot else ","
        thousands = "." if lang == "ro" else ","
        if sep == thousands and re.fullmatch(r"[+-]?\d+[.,]\d{3}", s):
            raise ValueError("ambiguous")
        s = s.replace(sep, ".")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", s):
        raise ValueError("invalid")
    return float(s)


def _new_class(text: str, lang: str) -> bool:
    """Singurele șiruri care pot trece din „refuzat” în „acceptat”: separatorul de mii al limbii, exact 3 cifre după el,
    iar partea întreagă nu poate fi o grupă de mii (începe cu 0 sau are peste 3 cifre)."""
    sep = "." if lang == "ro" else ","
    m = re.fullmatch(r"[+-]?(\d+)" + re.escape(sep) + r"\d{3}", text)
    return bool(m) and (m.group(1).startswith("0") or len(m.group(1)) > 3)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_no_previously_accepted_value_changes(lang: str) -> None:
    alphabet = "0159.,-"
    changed, newly = [], []
    for n in range(1, 8):
        for chars in itertools.product(alphabet, repeat=n):
            s = "".join(chars)
            try:
                old = _old_parse(s, lang)
            except ValueError:
                old = "rej"
            try:
                new = i18n.parse_number(s, lang)
            except ValueError:
                new = "rej"
            if old != "rej" and new != old:
                changed.append((s, old, new))
            if old == "rej" and new != "rej":
                newly.append(s)
    assert not changed, changed[:10]
    assert all(_new_class(s, lang) for s in newly), [s for s in newly if not _new_class(s, lang)][:10]
    assert newly, "clasa nouă există"


# --------------------------------------------------------------------------- ecoul după orice editare
streamlit = pytest.importorskip("streamlit")
import test_m74_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from num_fields import set_num  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, run_app  # noqa: E402

env = test_streamlit_app.env
first_run = test_m74_app.first_run


def test_the_echo_appears_after_an_edit_even_in_the_canonical_form(first_run: dict[str, Path]) -> None:
    at = run_app()
    set_num(at, "wz_q_capital", "0,825")
    at.run()
    assert any("Citit: 0,825" in c.value for c in at.caption), [c.value for c in at.caption]


def test_no_echo_at_page_load_for_saved_values(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, capital=25_000.0))
    at = run_app()
    with i18n.using("ro"):
        echo = str(t("services.read_number.echo", value="")).strip()
    assert not any(c.value.startswith(echo) for c in at.caption), [c.value for c in at.caption if "Citit" in c.value]


# --------------------------------------------------------------------------- revizuirea E1
@pytest.mark.parametrize("lang, text", [("ro", "1 500.000"), ("ro", "12 345.678"), ("ro", "1\u00a0234.567"),
                                        ("en", "1 500,000"), ("en", "1'234,567")])
def test_review_a_space_grouped_integer_part_keeps_the_question(lang: str, text: str) -> None:
    assert read_number(text, lang=lang, label="X").status == "rejected", text


def test_review_no_echo_under_the_market_prefill(env: dict[str, Path]) -> None:
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    at.run()
    assert not any(c.value.startswith("Citit:") for c in at.caption), [c.value for c in at.caption if "Citit" in c.value]


def test_review_typing_back_the_prefill_text_after_an_edit_echoes(env: dict[str, Path]) -> None:
    """Verificatorul E1: textul scris de program (precompletarea „La piață”) rămânea ținut după o editare a
    utilizatorului → același text scris înapoi DE UTILIZATOR (nu de program) nu primea ecou."""
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    at.run()
    prefill = at.text_input(key="add_entry").value
    assert prefill
    set_num(at, "add_entry", "123,5")
    at.run()
    set_num(at, "add_entry", prefill)
    at.run()
    assert any(c.value.startswith("Citit:") for c in at.caption), [c.value for c in at.caption if "Citit" in c.value]
