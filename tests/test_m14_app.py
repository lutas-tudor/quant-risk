"""Misiunea 14 — corecțiile din audit (lotul A) văzute în aplicație (AppTest), în română și în engleză."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
import test_m74_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from test_streamlit_app import FAST, run_app, texts  # noqa: E402
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env  # fixtura (directoarele aplicației în tmp_path, date sintetice)
first_run = test_m74_app.first_run  # prima pornire (asistentul de broker), folderul de date gol

BUTTON = "app.page_analysis.analizeaza_elementul_ale"


def analysed(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, lang: str, kind: str = "shares",
             view: str = "detailed") -> tuple:
    """SAP.DE (sintetic) cu țintă +10% și stop −10%, analizat din pagina „Analiză” în limba dată."""
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, view=view))
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", kind, None, p * 1.1, p * 0.9, "", "now")
    at = run_app()
    with i18n.using(lang):
        label = t(BUTTON)
    next(b for b in at.button if b.label == label).click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    test_streamlit_app.settle(at)
    return at, at.session_state["analyses"][item.id]


# --------------------------------------------------------------------------- #
# A13-01 — reperul geometric și paragraful testului istoric
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_01_about_page_shows_the_validation_paragraph(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                          lang: str) -> None:
    import about

    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    body = texts(run_app())
    with i18n.using(lang):
        title = str(t("target_first_note.about_title")).strip().lstrip("#").strip()
        lines = about.TARGET_FIRST_LINES
    assert title in body
    for line in lines:
        assert line in body, line


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_01_analysis_page_card_and_metric_say_geometric_reference(env: dict[str, Path],
                                                                     monkeypatch: pytest.MonkeyPatch,
                                                                     lang: str) -> None:
    import target_first_note as tfn

    at, _ = analysed(env, monkeypatch, lang)
    body = texts(at)
    with i18n.using(lang):
        tag, note = tfn.card_tag("zero"), tfn.card_note("zero")
        metric = t("app.render_analysis.p_tinta_inainte")
        geometric = str(t("target_first_note.plain", n="{n}", horizon="{h}")).split("; ", 1)[1]  # partea fixă
    assert tag in body and note in body  # cardul de sus: eticheta și fraza
    labels = [m.label for m in at.metric]
    # misiunea 15: rândul de jos are varianta scurtă („reper geometric”), eticheta întreagă și fraza în tooltip
    with i18n.using(lang):
        short = tfn.card_tag_short("zero")
    assert f"{metric} — {short}" in labels
    helps = [m.proto.help for m in at.metric if m.label == f"{metric} — {short}"]
    assert helps and tag[1:] in helps[0] and note in helps[0]
    assert geometric in body  # „Pe scurt”
    # A13-16: P(pierdere) din rândul de jos e cea ținută până la orizont, fără țintă / stop — spus în etichetă
    with i18n.using(lang):
        assert t("app.render_analysis.p_pierdere_la", s="1y") in labels
    assert any({"ro": "ținut până la orizont", "en": "held to the horizon"}[lang] in x for x in labels)


# --------------------------------------------------------------------------- #
# A13-22 / A13-15 — avertismentele din aplicație numesc câmpurile; ce lipsește din setări = un avertisment
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_22_app_warnings_name_the_fields_not_command_line_options(env: dict[str, Path],
                                                                     monkeypatch: pytest.MonkeyPatch,
                                                                     lang: str) -> None:
    import re

    at, a = analysed(env, monkeypatch, lang)  # fără capital (Setări goale): contul exemplu
    alerts = a.summary["alerts"]
    texts_ = [str(x[2]) for x in alerts]
    assert not [x for x in texts_ if re.search(r"(?<![\w-])--[a-z]", x)], texts_
    with i18n.using(lang):
        rough = str(t("alerts.match.rough"))
    # capitalul lipsă: indicația numește locul din aplicație — misiunea 29 (I2): Setările, singurul loc al capitalului
    field = {"ro": "capitalul în Setări", "en": "the capital in Settings"}[lang]
    assert any(field in x for x in texts_), texts_
    assert next(x for x in alerts if str(x[2]).startswith(rough))[0] == "info"  # A13-15: „rapid” e informativ


# --------------------------------------------------------------------------- #
# Etapa 4 — A13-04 (nivelurile față de preț), A13-21 (procente cu „%”), A13-24 (demo-ul vizibil)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_04_adding_a_target_below_the_price_warns_in_the_list(env: dict[str, Path],
                                                                 monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    """Misiunea 29 (B1, I1): formularul arată prețul de acum, deci ținta sub el (la piață) e refuzată pe loc, în limbaj
    simplu, și nimic nu intră în listă (înainte: adăugat, cu un avertisment)."""
    from test_streamlit_app import click

    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    set_num(at, "add_entry", None)  # la piață, fără intrare scrisă
    set_num(at, "add_target", round(p * 0.9, 2))  # sub ultimul preț
    set_num(at, "add_stop", round(p * 0.8, 2))
    with i18n.using(lang):
        click(at, t("app.page_list.adauga_in_lista"))
        start = str(t("validation.check_levels.tinta_trebuie_sa", target="X", ref_name="Y", ref="Z")).split("(")[0]
    assert any(e.value.startswith(start) for e in at.error), [e.value for e in at.error]
    assert not Store(env["data"] / "watchlist.sqlite").list_items()


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_21_settings_percent_fields_save_fractions_at_the_limits(env: dict[str, Path],
                                                                    monkeypatch: pytest.MonkeyPatch,
                                                                    lang: str) -> None:
    """„0,13” în câmpul de comision = 0,13% (0.0013), nu 13%; maximul câmpului (9,9%) se salvează 0.099."""
    import tomllib

    from test_streamlit_app import click

    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    at = run_app()
    labels = {n.key: n.label for n in at.text_input}
    for key in ("set_shares_spread", "set_shares_cpct", "set_cfd_fin", "set_cfd_close", "set_etf_ter", "p_rf",
                "p_conf", "p_risk", "p_maxpos", "p_moderate"):
        assert "%" in labels[key], (key, labels[key])
    set_num(at, "set_shares_cpct", 0.13)
    set_num(at, "set_cfd_cpct", 9.9)  # maximul câmpului
    set_num(at, "set_cfd_close", 50.0)
    set_num(at, "set_etf_ter", 4.9)
    with i18n.using(lang):
        click(at, t("app.page_settings.salveaza_costurile"))
    saved = tomllib.loads(env["toml"].read_text(encoding="utf-8"))
    assert saved["shares"]["commission_pct"] == 0.0013 and saved["cfd"]["commission_pct"] == 0.099
    assert saved["cfd"]["margin_closeout_level"] == 0.5 and saved["etf"]["ter_annual"] == 0.049
    # limitele câmpurilor sunt în procente; misiunea 42: verificate în Python (câmp text), cu mesajul câmpului
    set_num(at, "set_cfd_cpct", 10.0)
    set_num(at, "set_cfd_close", 0.5).run()  # câmpurile costurilor nu sunt într-un formular: mesajul apare imediat
    errors = [e.value for e in at.error]
    assert any("9,9" in e or "9.9" in e for e in errors) and len(errors) >= 2, errors
    assert any(("între 1 și 100" in e) or ("between 1 and 100" in e) for e in errors), errors  # pragul de închidere


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_24_demo_only_shows_the_demo_report_open(first_run: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                     lang: str) -> None:
    """Defectul: „Doar demo” promitea „un raport complet pe date de probă”, dar îl arăta într-un expander închis."""
    from test_streamlit_app import click

    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    with i18n.using(lang):
        button = str(t("app.wizard_broker.pick", title=t("app.wizard_broker.doar_demo")))
        title = str(t("app.wizard_done.demo_pe_date"))
    at = click(test_m74_app.full_setup(run_app()), button)
    demo = [e for e in at.expander if e.label.startswith(title)]
    assert demo and demo[0].proto.expanded
