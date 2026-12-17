"""Misiunea 30 în aplicație (AppTest, date sintetice, fără rețea): tipul revine la „Automat” după o trimitere (I10),
aceeași precizie lângă „Analizează” în „Listă” și „Analiză” (I3), „Analiză” deschisă după „Analizează” din „Listă”
(I4), pragurile XTB precompletate în asistentul complet (B6 / I5), numele XTB tastat (DE40) în formular."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import instrument  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_m29_app  # noqa: E402
import test_m74_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from test_streamlit_app import FAST, click, run_app, settle  # noqa: E402
from num_fields import num_value  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env
first_run = test_m74_app.first_run


def _to_confirm_step():  # type: ignore[no-untyped-def]
    """Asistentul complet XTB până la „Confirmă din contul tău” (misiunea 44: copia ajutorului din
    test_m21_margins, care nu mai e în exportul public)."""
    at = test_m74_app.full_setup(run_app())
    for label in ("Aleg: XTB", "Continuă", "Continuă", "Continuă: confirmă din contul tău"):
        click(at, label)  # XTB, EUR, datele incluse, confirmarea
    return at


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setitem(services.SPEED_PATHS, "precis", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def test_the_type_goes_back_to_automatic_when_the_symbol_changes_after_a_submission(env: dict[str, Path]) -> None:
    """I10: „ETF” ales pentru ^GDAXI e refuzat (doar CFD); simbolul schimbat apoi nu mai moștenește „ETF”."""
    at = run_app()
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at.selectbox(key="add_kind").set_value("etf")
    test_m29_app.fill(at, "add", "^GDAXI", None, 30_000.0, 20_000.0)
    click(at, t("app.page_list.adauga_in_lista"))
    assert any("CFD" in e.value for e in at.error)  # refuzat: un indice e doar CFD
    assert at.selectbox(key="add_kind").value == "etf"  # aceeași trimitere: alegerea rămâne (se poate corecta)
    test_m29_app.fill(at, "add", "SAP.DE", None, p * 1.2, p * 0.9)
    assert at.selectbox(key="add_kind").value == instrument.AUTO_KIND
    click(at, t("app.page_list.adauga_in_lista"))
    (item,) = test_m29_app.store_at(env).list_items()
    assert item.symbol == "SAP.DE" and item.instrument_kind == "shares"  # nu ETF


def _seed_item(env: dict[str, Path]):  # type: ignore[no-untyped-def]
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    return test_m29_app.store_at(env).add_item("SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now", "market")


def test_the_precision_is_the_same_choice_in_list_and_analysis(env: dict[str, Path],
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """I3: înainte „Listă” folosea traiectoriile din Setări (precis, 2–3 min) fără să spună; acum aceeași alegere
    (implicit „rapid”), lângă butonul „Analizează”, în ambele pagini."""
    monkeypatch.setitem(services.SPEED_PATHS, "precis", FAST.n_paths + 20)
    item = _seed_item(env)
    at = run_app()
    assert at.radio(key="list_speed").value == "rapid" and at.radio(key="an_speed").value == "rapid"
    at.radio(key="list_speed").set_value("precis").run()
    assert at.radio(key="an_speed").value == "precis"
    at.button(key="list_analyze").click()
    at.run()
    settle(at)
    assert at.session_state["analyses"][item.id].result.simulation.config.n_paths == FAST.n_paths + 20
    at.radio(key="an_speed").set_value("rapid").run()
    assert at.radio(key="list_speed").value == "rapid"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_analyze_from_the_list_opens_the_analysis_tab_with_the_result(env: dict[str, Path],
                                                                     monkeypatch: pytest.MonkeyPatch,
                                                                     lang: str) -> None:
    """I4: după „Analizează” din „Listă”, tab-ul „Analiză” (starea tab-urilor, aleasă din program), cu rezultatul;
    fără mesajul „Rezultatul e în tab-ul «Analiză»” rămas în „Listă”."""
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    item = _seed_item(env)
    at = run_app()
    at.button(key="list_analyze").click()
    at.run()
    settle(at)
    with i18n.using(lang):
        assert at.session_state[f"main_tab_{lang}"] == t("app.tab.analysis")
        assert item.id in at.session_state["analyses"]
        assert not [s.value for s in at.success if "SAP.DE" in s.value and t("app.tab.analysis") in s.value]


def test_the_full_wizard_prefills_the_xtb_margin_levels(first_run: dict[str, Path]) -> None:
    """B6 / I5: „Confirmă din contul tău” la XTB pornește cu Margin Call și Stop Out văzute în xStation (din presetul
    XTB), cu nota că se verifică în cont; înainte câmpurile erau goale."""
    from repo_layout import has_preset

    if not has_preset():
        pytest.skip("fără presetul XTB")
    at = _to_confirm_step()
    levels = services.preset_margin_levels("xtb")
    call, stop = levels.margin_call_level * 100, levels.stop_out_level * 100
    assert num_value(at, "wz_warn") == call and num_value(at, "wz_close") == stop
    with i18n.using("ro"):
        assert any("xStation" in c.value and f"{call:.0f}%" in c.value for c in at.caption)


def test_the_xtb_name_typed_in_the_form_brings_the_yahoo_series(env: dict[str, Path]) -> None:
    """DE40 tastat în „Listă”: prețul seriei ^GDAXI, nota „DE40 e numele XTB …”, elementul salvat ca ^GDAXI, CFD."""
    from repo_layout import has_preset

    if not has_preset():
        pytest.skip("fără presetul XTB")
    p = test_streamlit_app.write_csv(env["csv"], "_GDAXI", 40)  # CsvProvider: „^” → „_” în numele fișierului
    at = run_app()
    test_m29_app.fill(at, "add", "DE40", None, p * 1.1, p * 0.95)
    with i18n.using("ro"):
        assert any("DE40 e numele XTB" in c.value and "^GDAXI" in c.value for c in at.caption)
    click(at, t("app.page_list.adauga_in_lista"))
    (item,) = test_m29_app.store_at(env).list_items()
    assert item.symbol == "^GDAXI" and item.instrument_kind == "cfd"
