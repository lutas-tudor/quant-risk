"""Misiunea 7.4, etapele 2–3 în interfață (AppTest): asistentul de broker la prima pornire, contul non-EUR, profilul
primit de la altcineva, vârsta profilului, datele versiunii anterioare."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import pytest

import clock

pytest.importorskip("streamlit")

import services  # noqa: E402
import wizard  # noqa: E402
from store import Store  # noqa: E402
from tests.test_streamlit_app import FAST, click, run_app, texts, write_csv  # noqa: E402
from num_fields import num_value, set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def first_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Un folder de date gol, ca la prima pornire din START_AICI.bat (fără starea asistentului)."""
    csv = tmp_path / "csv"
    csv.mkdir()
    prices = {s: write_csv(csv, s, i) for i, s in enumerate(("SAP.DE", "ASML.AS"))}
    home = tmp_path / "quant_risk_0.9.2" / "data"
    import datahome

    env = {"QUANT_RISK_HOME": str(home), "QUANT_RISK_CSV_DIR": str(csv)}
    datahome.apply_env(env)  # aceleași variabile ca aplicația pornită din START_AICI.bat
    for var, value in env.items():
        monkeypatch.setenv(var, value)
    services.save_params(Store(home / "watchlist.sqlite"), FAST)
    return {"home": home, "brokers": home / "brokers", "prices": prices}  # type: ignore[dict-item]


def store_of(env: dict[str, Path]) -> Store:
    return Store(env["home"] / "watchlist.sqlite")


def subheaders(at) -> list[str]:  # type: ignore[no-untyped-def]
    return [s.value for s in at.subheader]


def full_setup(at):  # type: ignore[no-untyped-def]
    """Misiunea 29 (E2): cu presetul XTB livrat, primul ecran e „Început rapid”; testele configurării complete pornesc
    de la butonul „Configurare completă” (cardurile de mai jos)."""
    if any(b.key == "wz_q_full" for b in at.button):
        at.button(key="wz_q_full").click()
        at.run()
        assert not at.exception, [e.value for e in at.exception]
    return at


def test_first_start_shows_only_the_wizard_with_three_cards(first_run: dict[str, Path]) -> None:
    at = full_setup(run_app())
    assert "Asistentul de broker" in subheaders(at) and not at.tabs
    labels = [b.label for b in at.button]
    assert {"Aleg: XTB", "Aleg: Alt broker", "Aleg: Doar demo"} <= set(labels)
    body = texts(at)
    assert "documentele brokerului se importă automat" in body.lower() and "nu este sfat financiar" in body.lower()


def test_demo_only_runs_the_demo_and_opens_the_app(first_run: dict[str, Path]) -> None:
    import demo

    at = click(full_setup(run_app()), "Aleg: Doar demo")
    assert "Gata" in texts(at) and any(demo.DEMO_BANNER in w.value for w in at.warning)
    click(at, "Închide asistentul și deschide aplicația")
    assert at.tabs and "Asistentul de broker" not in subheaders(at)
    assert services.wizard_state(store_of(first_run)).completed


def test_a_non_eur_account_stops_real_analyses_and_leaves_the_demo(first_run: dict[str, Path]) -> None:
    at = click(full_setup(run_app()), "Aleg: XTB")
    at.radio(key="wz_cur").set_value("RON").run()
    # misiunea 29 (E3): mesajul apare la alegere, înainte de „Continuă” (care nu mai e oferit)
    assert any("doar conturi în EUR" in e.value and "RON" in e.value for e in at.error)
    assert not any(b.label == "Continuă" for b in at.button)
    click(at, "Continuă cu demo-ul")
    click(at, "Închide asistentul și deschide aplicația")
    assert any("doar conturi în EUR" in e.value for e in at.error)  # banda de sus, pe fiecare pagină
    store = store_of(first_run)
    item = services.add_item(store, "SAP.DE", "shares", None, first_run["prices"]["SAP.DE"] * 1.1,  # type: ignore[index]
                             first_run["prices"]["SAP.DE"] * 0.93, "", "watch")  # type: ignore[index]
    with pytest.raises(services.AccountCurrencyError, match="RON"):  # oprit înainte de orice calcul sau descărcare
        services.analyze_item(store, item, None, services.AppPaths.resolve([]), FAST)  # type: ignore[arg-type]
    at = click(run_app(), "Analizează elementul ales")
    assert any("doar conturi în EUR" in e.value for e in at.error)
    assert "analyses" not in at.session_state or not at.session_state["analyses"]  # nicio analiză reală


@pytest.mark.slow
def test_other_broker_from_costs_to_the_first_real_analysis(first_run: dict[str, Path]) -> None:
    at = click(full_setup(run_app()), "Aleg: Alt broker")
    click(at, "Continuă")  # EUR, preselectat
    at.text_input(key="wz_c_name").set_value("Brokerul Meu")
    set_num(at, "wz_c_commission_cfd_pct", 0.0)
    set_num(at, "wz_c_spread_floor_cfd_pct", 0.2)
    click(at, "Creează profilul")
    assert (first_run["brokers"] / "brokerul_meu" / "profile.toml").is_file()
    assert "Instrumente în tabel: 0" in texts(at)  # pasul „Verifică”: rezumatul profilului
    click(at, "Continuă: confirmă din contul tău")
    click(at, "Confirmă")  # nimic completat: toate problemele, nimic scris
    assert any("Levierul" in e.value and "Bifează" in e.value for e in at.error)
    assert not (first_run["brokers"] / "brokerul_meu" / "platform.toml").exists()
    at.radio(key="wz_lev_how").set_value("order").run()  # „îl calculez dintr-un ordin de test”
    set_num(at, "wz_lev_margin", 41.41)
    set_num(at, "wz_lev_value", 207.08).run()
    assert any("Levier calculat: 5" in s.value for s in at.success)
    set_num(at, "wz_warn", 130.0)
    set_num(at, "wz_close", 50.0)
    set_num(at, "wz_turnover", 0.0)
    at.checkbox(key="wz_checked").check()
    click(at, "Confirmă")
    prof = services.load_broker("brokerul_meu", first_run["brokers"])
    assert prof.platform is not None and prof.platform.leverage_cfd == pytest.approx(5.0, abs=0.01)
    body = texts(at)
    assert "Profilul e pregătit" in body and "confirmate la" in body  # pasul „Gata”, cu starea profilului
    # misiunea 29 (C10): cu un profil, demo-ul pornește la cerere (înainte „Confirmă” îl aștepta 25–50 s)
    assert not any("costurile din profilul tău Brokerul Meu" in w.value for w in at.warning)
    click(at, "Vezi un raport demo pe date de probă (circa 10 secunde)")
    assert any("costurile din profilul tău Brokerul Meu" in w.value for w in at.warning)  # demo pe profilul nou
    at.text_input(key="wz_f_symbol").set_value("SAP.DE")
    at.selectbox(key="wz_f_kind").set_value("cfd")
    price = first_run["prices"]["SAP.DE"]  # type: ignore[index]
    set_num(at, "wz_f_target", round(price * 1.12, 2))
    set_num(at, "wz_f_stop", round(price * 0.94, 2))
    click(at, "Adaugă și analizează (rapid; prima dată 1–2 minute)")
    # misiunea 29 (E2): rezultatul se arată în asistent; „Deschide aplicația” trece la tab-uri
    assert not at.tabs and any("Prima ta analiză (SAP.DE) e mai jos" in s.value for s in at.success)
    click(at, "Deschide aplicația")
    assert at.tabs and any("Prima ta analiză (SAP.DE)" in s.value for s in at.success)
    a = next(iter(at.session_state["analyses"].values()))
    assert a.result.simulation.config.n_paths == services.SPEED_PATHS["rapid"]
    assert "Brokerul Meu" in a.result.prompt and "confirmate la" in a.result.prompt  # starea profilului în antet


def test_a_received_profile_goes_straight_to_the_confirmation(first_run: dict[str, Path]) -> None:
    data = wizard.export_profile(ROOT / "brokers" / "example")
    name = wizard.import_profile_archive(data, first_run["brokers"])
    store = store_of(first_run)
    ws = wizard.WizardState(step="confirm", choice="other", profile=name, currency="EUR", received=True)
    services.save_wizard_state(store, ws)
    at = run_app()
    assert any("primit de la altcineva" in w.value for w in at.warning)
    assert num_value(at, "wz_warn") is None and num_value(at, "wz_close") is None
    assert not at.checkbox(key="wz_checked").value  # nimic precompletat


def test_the_age_warning_shows_until_acknowledged(first_run: dict[str, Path]) -> None:
    shutil.copytree(ROOT / "brokers" / "example", first_run["brokers"] / "vechi")
    toml = first_run["brokers"] / "vechi" / "profile.toml"
    old = (clock.today() - dt.timedelta(days=120)).isoformat()  # ziua fixată a testelor (misiunea 17)
    text = toml.read_text(encoding="utf-8").replace('name = "example"', 'name = "vechi"')
    import re

    text = re.sub(r"^retrieved_at = .*$", f"retrieved_at = {old}", text, count=1, flags=re.M)
    toml.write_text(text, encoding="utf-8")
    store = store_of(first_run)
    services.save_params(store, FAST.__class__(**{**FAST.to_dict(), "broker": "vechi"}))
    services.save_wizard_state(store, wizard.WizardState(completed=True))
    at = run_app()
    assert any("120 de zile" in w.value and "înainte de decizii" in w.value and "Date de cost vechi" in w.value
               for w in at.warning)
    click(at, "Am înțeles")
    assert not any("120 de zile" in w.value for w in at.warning)
    assert not any("120 de zile" in w.value for w in run_app().warning)  # o singură dată


def test_data_from_the_previous_version_is_offered_and_copied(first_run: dict[str, Path],
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    root = first_run["home"].parent
    (root / "START_AICI.bat").write_text("@echo off\r\n", encoding="ascii")
    monkeypatch.setenv("QUANT_RISK_LAUNCHER", str(root / "START_AICI.bat"))
    old = root.parent / "quant_risk"  # 0.9.1: datele lângă cod
    (old / "data").mkdir(parents=True)
    (old / "app.py").write_text("", encoding="utf-8")
    (old / "version.py").write_text('__version__ = "0.9.1"\n', encoding="utf-8")
    Store(old / "data" / "watchlist.sqlite").add_item("ASML.AS", "shares", None, 900.0, 700.0, "", "watch")
    shutil.copytree(ROOT / "brokers" / "example", old / "brokers" / "brokerul_vechi")
    at = run_app()
    assert any("Folosește datele din versiunea anterioară" in m.value for m in at.markdown)
    assert next(b for b in at.button if b.label == "Copiază datele").disabled  # fără confirmare, nimic
    at.checkbox(key="wz_prev_ok").check().run()
    click(at, "Copiază datele")
    assert (first_run["brokers"] / "brokerul_vechi" / "profile.toml").is_file()
    assert [i.symbol for i in store_of(first_run).list_items()] == ["ASML.AS"]
    assert (old / "data" / "watchlist.sqlite").is_file()  # versiunea veche rămâne neatinsă


def test_an_existing_xtb_profile_without_uploaded_documents_is_checked_as_it_is(first_run: dict[str, Path]) -> None:
    """Un profil XTB copiat dintr-o versiune veche (fără documentele încărcate în asistent) nu cere un import
    imposibil: pasul „Verifică” arată rezumatul lui."""
    target = first_run["brokers"] / "xtb"
    shutil.copytree(ROOT / "brokers" / "example", target)
    toml = target / "profile.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('name = "example"', 'name = "xtb"'), encoding="utf-8")
    services.save_wizard_state(store_of(first_run), wizard.WizardState(step="check", choice="xtb", profile="xtb",
                                                                      currency="EUR"))
    at = run_app()
    assert "Instrumente în tabel:" in texts(at) and not at.error
    assert any(b.label == "Continuă: confirmă din contul tău" for b in at.button)


def test_package_mode_shows_no_technical_note_and_the_pilot_label(first_run: dict[str, Path],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Pornit din pachet (folderul de date): lipsa lui instrument.toml e starea normală, nu o notă cu o cale completă
    pe fiecare pagină; pachetul de pilot are „PILOT” și în eticheta de sus (găsite în parcursul din browser)."""
    import version

    monkeypatch.setattr(version, "PILOT", True)
    at = run_app()
    body = texts(at)
    assert "instrument.toml" not in body and str(first_run["home"]) not in body
    assert any("PILOT" in m.value and "badge" in m.value for m in at.markdown)
