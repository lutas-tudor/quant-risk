"""Misiunea 22 în interfață (AppTest): pasul 2 al asistentului, moneda în Setări, pragul „curs proaspăt”, câmpul
„Curs valutar” din „Analiză” și mesajul de curs lipsă fără linia de comandă."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import services  # noqa: E402
import wizard  # noqa: E402
from store import Store  # noqa: E402
from tests.test_m22_currency import NOTE_EN, NOTE_RO  # noqa: E402
from tests.test_m74_app import first_run, full_setup, store_of  # noqa: E402,F401 - fixtura
from tests.test_streamlit_app import click, env, run_app, texts  # noqa: E402,F401 - fixtura
from wizard import WizardState  # noqa: E402
from num_fields import num_value, set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

first_run = first_run  # fixturile importate (pyflakes)
env = env


# --------------------------------------------------------------------------- #
# E1 — pasul 2 și Setări
# --------------------------------------------------------------------------- #
def test_step_two_shows_the_sentence_and_blocks_only_after_a_non_eur_choice(first_run: dict[str, Path]) -> None:
    at = click(full_setup(run_app()), "Aleg: XTB")
    assert any(i.value == NOTE_RO for i in at.info)  # sub întrebare, înainte de orice alegere
    assert not at.error
    at.radio(key="wz_cur").set_value("USD").run()
    # misiunea 29 (E3): mesajul apare la alegere, înainte de „Continuă” (înainte: abia după el)
    assert any("doar conturi în EUR" in e.value and "convertite automat" in e.value for e in at.error)
    click(at, "Continuă cu demo-ul")
    assert wizard.load_state(store_of(first_run)).currency == "USD"


def test_step_two_in_english(first_run: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", "en")
    at = click(full_setup(run_app()), "Choose: XTB")
    assert any(i.value == NOTE_EN for i in at.info)


def test_settings_broker_shows_the_currency_and_the_same_sentence(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_wizard_state(store, WizardState(choice="xtb", currency="EUR", completed=True))
    at = run_app()
    assert "**Moneda contului:** EUR." in texts(at)
    assert any(c.value.endswith(wizard.account_note(None)) for c in at.caption)  # fără profil ales: fără nume


# --------------------------------------------------------------------------- #
# E2 — pragul „curs proaspăt” în Setări → Avansat (configurare, nu cod)
# --------------------------------------------------------------------------- #
def test_the_fresh_rate_limit_is_a_saved_setting(env: dict[str, Path]) -> None:
    at = run_app()
    assert num_value(at, "p_fx_fresh") == 3
    set_num(at, "p_fx_fresh", 5)
    click(at, "Salvează parametrii")
    params, warning = services.load_params(Store(env["data"] / "watchlist.sqlite"))
    assert warning is None and params.fx_fresh_days == 5
    with pytest.raises(ValueError, match="cel puțin 1"):
        services.AnalysisParams(fx_fresh_days=0).validate()


# --------------------------------------------------------------------------- #
# E4 — câmpul „Curs valutar” din „Analiză → Avansat”
# --------------------------------------------------------------------------- #
def test_the_exchange_rate_field_appears_only_for_another_currency_and_reaches_the_analysis(
        env: dict[str, Path]) -> None:
    from tests.test_streamlit_app import write_csv

    store = Store(env["data"] / "watchlist.sqlite")
    price = write_csv(env["csv"], "AAPL.US", 7)
    usd = services.add_item(store, "AAPL.US", "shares", None, price * 1.2, price * 0.9, "", "now")
    at = run_app()
    key = f"an_live_fx_{usd.id}"
    field = next(n for n in at.text_input if n.key == key)
    assert field.label == "Curs valutar (1 USD = ? EUR)" and "Niciun curs în cache încă." in field.help
    set_num(at, key, 0.0).run()
    assert any("trebuie să fie pozitiv" in w.value for w in at.warning)
    assert services.FX_RATE_KEY not in at.session_state["spread_overrides"][usd.id]
    set_num(at, key, 0.9).run()
    assert at.session_state["spread_overrides"][usd.id][services.FX_RATE_KEY] == 0.9
    eur = services.add_item(store, "SAP.DE", "shares", None, 1e6, 1.0, "", "now")
    at = run_app()
    at.selectbox(key="analysis_item").set_value(eur.id).run()
    assert not any(n.key == f"an_live_fx_{eur.id}" for n in at.text_input)  # instrument în EUR: fără câmp
