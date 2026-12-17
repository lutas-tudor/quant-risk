"""Misiunea 43 (E3): (1) profilul creat de asistentul de costuri primește un cod stabil ca sursă (nu propoziția tradusă,
ca F2 din M41); propozițiile vechi (ro / en) sunt recunoscute la citire, fișierele existente nu se rescriu; (2) o valoare
SALVATĂ în afara limitelor nu e prezentată ca „ai scris …”; (3) un expander care conține un câmp respins se deschide.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import broker
import i18n
import services

ROOT = Path(__file__).resolve().parents[1]
OLD = {"ro": "introdus de utilizator în asistentul de broker", "en": "entered by the user in the broker wizard"}


def test_the_costs_wizard_writes_a_stable_code() -> None:
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'source=t("app.wizard_costs.introdus_de_utilizator")' not in src
    assert '"app:wizard_costs"' in src and "app:wizard_costs" in broker.SOURCE_CODES


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("written", [OLD["ro"], OLD["en"], "app:wizard_costs"])
def test_old_sentences_of_the_costs_wizard_are_shown_in_the_current_language(lang: str, written: str) -> None:
    with i18n.using(lang):
        assert str(broker.source_text(written)) == OLD[lang]


pytest.importorskip("streamlit")
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from num_fields import set_num  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app  # noqa: E402

env = test_streamlit_app.env


def test_a_saved_value_out_of_range_is_not_called_typed(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    store.set_setting(services.PARAMS_KEY, {**services.AnalysisParams().__dict__, **FAST.__dict__, "replay_step": 100})
    at = run_app()
    name = str(t("app.page_settings.pasul_rejucarii_bare")).split(" (")[0]
    msg = next(e.value for e in at.error if e.value.startswith(name))
    assert "ai scris" not in msg and "valoarea salvată" in msg, msg


def _expander(at, label: str):  # type: ignore[no-untyped-def]
    return next(e for e in at.expander if e.label == label)


def test_the_advanced_expander_opens_with_a_rejected_field(env: dict[str, Path]) -> None:
    at = run_app()
    set_num(at, "p_cal", "99")
    click(at, t("app.page_settings.salveaza_parametrii"))
    advanced = str(t("app.page_settings.advanced"))
    # mesajul porții spune și unde e câmpul (expanderul), fiindcă în rularea „Salvează” formularul e deja desenat
    assert any(f"„{advanced.split(' (')[0]}” → " in e.value for e in at.error), [e.value for e in at.error]
    at.run()  # într-un formular câmpul e respins în rularea butonului: expanderul se deschide la rularea următoare
    assert _expander(at, advanced).proto.expanded


def test_the_costs_expander_opens_with_a_rejected_field(env: dict[str, Path]) -> None:
    import instrument

    at = run_app()
    set_num(at, "set_cfd_cpct", 10.0)
    at.run()
    at.run()
    assert _expander(at, f"{instrument.KIND_LABELS['cfd']} [cfd]").proto.expanded


# --------------------------------------------------------------------------- revizuirea E3
@pytest.mark.parametrize("key, text", [("p_fx_fresh", "99"), ("p_margin_warn", "5000"), ("p_margin_close", "500")])
def test_review_the_advanced_expander_opens_for_every_field_inside(env: dict[str, Path], key: str, text: str) -> None:
    at = run_app()
    set_num(at, key, text)
    click(at, t("app.page_settings.salveaza_parametrii"))
    at.run()
    assert _expander(at, str(t("app.page_settings.advanced"))).proto.expanded, key


def test_review_a_typed_value_stays_typed_after_a_language_switch(env: dict[str, Path],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    i18n.save_language("ro", env["data"])
    at = run_app()
    set_num(at, "p_cal", "99")
    click(at, t("app.page_settings.salveaza_parametrii"))
    assert any("ai scris 99" in e.value for e in at.error), [e.value for e in at.error]
    at.selectbox(key="set_ui_lang_ro").set_value("en").run()
    msgs = [e.value for e in at.error if "99" in e.value]
    assert any("you wrote 99" in m for m in msgs) and not any("saved value" in m for m in msgs), msgs


def test_review_an_expander_opened_for_a_rejected_field_does_not_close_by_itself(env: dict[str, Path]) -> None:
    """Un expander fără cheie urmează proprietatea ``expanded`` (Streamlit 1.66): True → False l-ar închide sub
    utilizator, după corectare. Deschiderea forțată rămâne pentru sesiune."""
    at = run_app()
    advanced = str(t("app.page_settings.advanced"))
    seq = [_expander(at, advanced).proto.expanded]
    set_num(at, "p_cal", "99")
    click(at, t("app.page_settings.salveaza_parametrii"))
    at.run()
    seq.append(_expander(at, advanced).proto.expanded)
    set_num(at, "p_cal", "10")
    click(at, t("app.page_settings.salveaza_parametrii"))
    seq.append(_expander(at, advanced).proto.expanded)
    at.run()
    seq.append(_expander(at, advanced).proto.expanded)
    assert seq == [False, True, True, True], seq


def test_review_a_saved_value_out_of_range_opens_its_expander_at_load(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    store.set_setting(services.PARAMS_KEY, {**services.AnalysisParams().__dict__, **FAST.__dict__, "replay_step": 100})
    at = run_app()
    assert _expander(at, str(t("app.page_settings.advanced"))).proto.expanded


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_review_the_gate_names_the_section_short_and_quoted(env: dict[str, Path], lang: str,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(i18n.LANG_ENV, lang)
    at = run_app()
    set_num(at, "p_cal", "99")
    click(at, t("app.page_settings.salveaza_parametrii"))
    with i18n.using(lang):
        short = str(t("app.page_settings.advanced")).split(" (")[0]
        quoted = {"ro": f"„{short}” → ", "en": f"“{short}” → "}[lang]
    gate = [e.value for e in at.error if " → " in e.value]
    assert gate and all(quoted in g for g in gate), gate


# --------------------------------------------------------------------------- verificarea reparațiilor E3
def test_verification_a_click_after_an_interrupted_first_run_keeps_its_message(env: dict[str, Path],
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """Verificatorul: „prima rulare” era hotărâtă la SFÂRȘITUL rulării → după o primă rulare întreruptă (un clic în timpul
    ei, fastReruns; o eroare la pornire) următoarea rulare terminată, chiar a unui clic, trecea drept prima și se încheia
    cu ``st.rerun()``: mesajele ei directe dispăreau. Acum prima rulare se marchează la început."""
    import datahome

    store = Store(env["data"] / "watchlist.sqlite")
    store.set_setting(services.PARAMS_KEY, {**services.AnalysisParams().__dict__, **FAST.__dict__, "replay_step": 100})
    real = datahome.apply_env
    calls = {"n": 0}

    def interrupted_once() -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("prima rulare întreruptă")
        real()

    monkeypatch.setattr(datahome, "apply_env", interrupted_once)
    at = run_app()  # prima rulare: întreruptă (mesaj de pornire + st.stop)
    assert at.session_state["_num_loaded"] is True  # deja „încărcată”: nicio rulare ulterioară nu mai e „prima”
    at.run()
    at.run()
    click(at, t("app.page_settings.salveaza_parametrii"))
    prefix = str(t("app.fields.fix_first", fields="")).split(":")[0]
    assert any(e.value.startswith(prefix) for e in at.error), [e.value for e in at.error]


def test_verification_the_profile_wizard_expander_names_its_section(env: dict[str, Path]) -> None:
    import profile_wizard as pw

    at = run_app()
    field = next(f for f, _label, b in pw.questions() if b is not None and f not in pw.PERCENT_FIELDS)
    set_num(at, f"w_{field}", "999999999")
    click(at, t("app.profile_wizard_form.creeaza_profilul"))
    short = str(t("app.profile_wizard_form.profil_de_broker")).split(" (")[0]
    assert any(f"„{short}” → " in e.value for e in at.error), [e.value for e in at.error]
