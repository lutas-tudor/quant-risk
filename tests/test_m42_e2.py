"""Misiunea 42 (E2): ``num_input`` / ``pct_input`` sunt câmpuri TEXT citite prin nucleu (``services.read_number``).

Înainte (``st.number_input`` = ``<input type="number">``): în Setări → Capital, „20.000,5” se salva 20,00 EUR, „1,5” devenea
15, „-100” revenea la valoarea veche cu „Parametrii au fost salvați.”. Acum câmpul ține textul în formatul limbii aplicației
(„25.000,00” / „25,000.00”), îl citește indiferent de limba browserului, arată ce a înțeles („Citit: …”) și un text
respins rămâne în câmp, cu mesajul sub el (valoarea salvată nu se schimbă). AppTest, date sintetice, fără rețea.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app  # noqa: E402

env = test_streamlit_app.env


def _store(env: dict[str, Path], capital: float | None = 25_000.0) -> Store:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, capital=capital))
    return store


def _save(at, lang: str) -> None:  # type: ignore[no-untyped-def]
    with i18n.using(lang):
        click(at, t("app.page_settings.salveaza_parametrii"))


@pytest.mark.parametrize("lang, shown", [("ro", "25.000,00"), ("en", "25,000.00")])
def test_the_saved_capital_is_shown_in_the_language_format(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                           lang: str, shown: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    _store(env)
    at = run_app()
    assert at.text_input(key="p_capital").value == shown


@pytest.mark.parametrize("lang, typed, saved", [("ro", "20.000,5", 20000.5), ("ro", "1,5", 1.5), ("ro", "20 000", 20000.0),
                                                ("ro", "20000,5", 20000.5), ("en", "20,000.5", 20000.5),
                                                ("en", "1.5", 1.5), ("en", "20.000,5", 20000.5)])
def test_the_capital_is_read_as_written(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, lang: str, typed: str,
                                        saved: float) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = _store(env)
    at = run_app()
    at.text_input(key="p_capital").set_value(typed)
    _save(at, lang)
    assert services.load_params(store)[0].capital == pytest.approx(saved)


@pytest.mark.parametrize("lang, msg", [("ro", "Capital: ai scris -100; valoarea trebuie să fie mai mare decât 0"),
                                       ("en", "Capital: you wrote -100; the value must be greater than 0")])
def test_a_rejected_capital_keeps_the_text_shows_the_message_and_saves_nothing(
        env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, lang: str, msg: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = _store(env)
    at = run_app()
    at.text_input(key="p_capital").set_value("-100")
    _save(at, lang)
    assert any(msg in e.value for e in at.error), [e.value for e in at.error]
    assert at.text_input(key="p_capital").value == "-100"  # nu dispare
    assert services.load_params(store)[0].capital == 25_000.0  # nimic salvat


def test_an_integer_field_is_not_truncated(env: dict[str, Path]) -> None:
    store = _store(env)
    at = run_app()
    at.text_input(key="p_paths").set_value("20000,7")
    _save(at, "ro")
    assert any("număr întreg" in e.value for e in at.error)
    assert services.load_params(store)[0].n_paths == FAST.n_paths


def test_the_echo_says_what_was_read(env: dict[str, Path]) -> None:
    _store(env)
    at = run_app()
    at.text_input(key="p_capital").set_value("20 000,5")
    _save(at, "ro")
    assert any("Citit: 20.000,50" in c.value for c in at.caption), [c.value for c in at.caption]


def test_the_text_follows_a_language_switch(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    i18n.save_language("ro", env["data"])
    _store(env, capital=1500.0)
    at = run_app()
    assert at.text_input(key="p_capital").value == "1.500,00"
    at.selectbox(key="set_ui_lang_ro").set_value("en")
    at.run()
    assert at.text_input(key="p_capital").value == "1,500.00"  # nu „1.500,00” recitit în engleză


def test_the_level_form_prefill_is_text_in_the_language_format(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    at.run()
    assert at.text_input(key="add_entry").value == services.format_number(round(p, 4), lang="ro", decimals=4)


# --------------------------------------------------------------------------- revizuirea E2
from num_fields import set_num  # noqa: E402


@pytest.mark.parametrize("typed", ["0", "-100"])
def test_review_a_zero_capital_is_still_refused_in_settings(env: dict[str, Path], typed: str) -> None:
    store = _store(env, capital=None)
    at = run_app()
    set_num(at, "p_capital", typed)
    set_num(at, "p_risk", 2.0)
    _save(at, "ro")
    assert not any("Parametrii au fost salvați." in s.value for s in at.success)
    assert services.load_params(store)[0].risk_fraction == FAST.risk_fraction  # nimic salvat


import test_m74_app  # noqa: E402

first_run = test_m74_app.first_run


def test_review_quick_start_go_is_disabled_with_a_zero_capital(first_run: dict[str, Path]) -> None:
    at = run_app()
    set_num(at, "wz_q_capital", "0")
    at.run()
    assert next(b for b in at.button if b.key == "wz_q_go").disabled


def test_review_the_market_prefill_does_not_replace_a_rejected_entry(env: dict[str, Path]) -> None:
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    at.run()
    set_num(at, "add_entry", "1.500")  # ambiguu în română
    at.run()
    assert at.text_input(key="add_entry").value == "1.500"
    assert any("1.500" in e.value for e in at.error)


def test_review_a_rejected_ambiguous_text_stays_rejected_after_a_language_switch(env: dict[str, Path],
                                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    i18n.save_language("ro", env["data"])
    at = run_app()
    set_num(at, "set_shares_cmin", "1.500")  # ambiguu în română (1500 sau 1,5?)
    at.run()
    assert any("1.500" in e.value for e in at.error)
    at.selectbox(key="set_ui_lang_ro").set_value("en")
    at.run()
    assert any("1.500" in e.value for e in at.error), "în engleză nu devine 1,50 în tăcere"


@pytest.mark.parametrize("key_part, typed, value", [("an_allocation_", "50%", 50.0)])
def test_review_percent_labelled_fields_accept_the_percent_sign(env: dict[str, Path], key_part: str, typed: str,
                                                                value: float) -> None:
    from num_fields import num_value

    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, FAST)
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", None, p * 1.2, None, "", "now")  # fără stop: alocarea
    at = run_app()
    key = next(n.key for n in at.text_input if n.key.startswith(key_part))
    set_num(at, key, typed)
    at.run()
    assert num_value(at, key) is None or not any(typed in e.value for e in at.error)
    assert not any(typed in e.value for e in at.error), [e.value for e in at.error]


def test_verify_a_new_text_after_the_switch_is_read_in_the_new_language(env: dict[str, Path],
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Verificarea reparațiilor E2: după „1.500” respins în română și trecerea în engleză, un text NOU („0.125”) scris în
    engleză e citit ca 0,125, fără mesajul „scris în altă limbă”."""
    from num_fields import num_value

    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    i18n.save_language("ro", env["data"])
    at = run_app()
    set_num(at, "set_shares_cmin", "1.500")
    at.run()
    at.selectbox(key="set_ui_lang_ro").set_value("en")
    at.run()
    set_num(at, "set_shares_cmin", "0.125")
    at.run()
    assert not any("0.125" in e.value for e in at.error), [e.value for e in at.error]
    assert num_value(at, "set_shares_cmin") == 0.125
