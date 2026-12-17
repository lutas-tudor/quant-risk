"""Misiunea 15 — corecțiile din audit (lotul B) văzute în aplicație (AppTest), în română și în engleză.

A13-07 (analiza în fundal, „Anulează”, butoanele dezactivate), A13-08 (fără internet la adăugare), A13-23 (tipul din
simbol), A13-26 (orizonturile din Setări), A13-25 (mesajul paginii de încărcare).
"""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
import test_streamlit_app  # noqa: E402
from test_streamlit_app import FAST, click, run_app, settle, texts  # noqa: E402

env = test_streamlit_app.env  # fixtura (directoarele aplicației în tmp_path, date sintetice)
ROOT = Path(__file__).resolve().parents[1]
BUTTON = "app.page_analysis.analizeaza_elementul_ale"


def _item(env: dict[str, Path], kind: str = "shares") -> tuple[Store, object]:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, view="detailed"))
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    return store, services.add_item(store, "SAP.DE", kind, None, p * 1.1, p * 0.9, "", "now")


def _held_analysis(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Analiza din fundal așteaptă un semnal înainte să înceapă (starea „în curs” devine deterministă în test)."""
    gate = threading.Event()
    original = services.analyze_many

    def held(*args, **kwargs):  # type: ignore[no-untyped-def]
        sim_progress = kwargs.get("sim_progress")
        while not gate.wait(0.02):
            if sim_progress is not None:
                sim_progress(0.0, "")  # punctul de progres: aici se vede o anulare
        return original(*args, **kwargs)

    monkeypatch.setattr(services, "analyze_many", held)
    return gate


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_07_a_click_during_the_analysis_no_longer_loses_it(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                               lang: str) -> None:
    """Defectul: analiză „precis” pornită, apoi un clic pe alt buton → „Elementul nu a fost analizat”, fără mesaj."""
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    _, item = _item(env)
    gate = _held_analysis(monkeypatch)
    at = run_app()
    with i18n.using(lang):
        label, cancel = t(BUTTON), t("app.job.cancel")
        title = str(t("app.job.title", label="SAP.DE", elapsed=0)).split("(")[0].strip("* ")
        busy = t("app.job.busy_hint")
        demo = t("app.demo_section.ruleaza_demo_ul")
    next(b for b in at.button if b.label == label).click()
    at.run()
    job = at.session_state["analysis_job"]
    assert job.running
    assert title in texts(at) and any(b.label == cancel for b in at.button)  # panoul de sus, cu „Anulează”
    assert next(b for b in at.button if b.label == label).disabled  # nicio a doua analiză
    assert next(b for b in at.button if b.label == demo).disabled and busy in texts(at)
    at.radio(key="an_speed").set_value("precis").run()  # un clic pe un câmp repornește scriptul: analiza continuă
    assert at.session_state["analysis_job"] is job and job.running
    gate.set()
    settle(at)
    assert item.id in at.session_state["analyses"]
    assert "analysis_job" not in at.session_state


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_07_cancel_stops_the_analysis_with_a_message(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                         lang: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    _, item = _item(env)
    _held_analysis(monkeypatch)  # semnalul nu vine: doar anularea o oprește
    at = run_app()
    with i18n.using(lang):
        label, cancel = t(BUTTON), t("app.job.cancel")
        cancelled = str(t("app.job.cancelled", label="SAP.DE"))
    next(b for b in at.button if b.label == label).click()
    at.run()
    job = at.session_state["analysis_job"]
    next(b for b in at.button if b.label == cancel).click()
    at.run()
    assert job.wait(30) and job.cancelled
    settle(at)  # panoul preia anularea: mesajul (afișat o dată), fără rezultat
    assert cancelled in texts(at)
    assert item.id not in at.session_state.get("analyses", {}) if "analyses" in at.session_state else True


def test_a13_07_the_page_source_starts_analyses_only_in_the_background() -> None:
    """Nicio pagină nu mai rulează ``analyze_many`` în firul scriptului (în afara primei analize din asistent)."""
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    calls = [line.strip() for line in source.splitlines() if "services.analyze_many(" in line]
    assert len(calls) == 2  # start_analysis (fundal) și run_one_now (asistentul, „rapid”)
    # definiția, prima analiză din asistent și rerularea ei din banda limbii (misiunea 41, F1) — tot în asistent
    assert "run_one_now(store, item" in source and source.count("run_one_now(") == 3
    assert source.count("run_one_now(store, first.item") == 1


# --------------------------------------------------------------------------- #
# A13-08 — fără internet: mesajul la adăugarea în listă
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_08_adding_a_new_symbol_offline_says_the_source_is_unavailable(env: dict[str, Path],
                                                                           monkeypatch: pytest.MonkeyPatch,
                                                                           lang: str) -> None:
    from test_m15_data import block_sockets, fake_yfinance

    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    fake_yfinance(monkeypatch, "empty")
    block_sockets(monkeypatch)
    at = run_app()
    at.text_input(key="add_symbol").input("ADS.DE")
    with i18n.using(lang):
        click(at, t("app.page_list.adauga_in_lista"))
        expected = str(t("services.check_symbol.sursa_indisponibila", symbol="ADS.DE"))
        not_found = str(t("data_manager.not_found_message.instrument_negasit_nicio", sym="", alias="", t=""))[:12]
    errors = [e.value for e in at.error]
    assert expected in errors and not any(not_found in e for e in errors)


# --------------------------------------------------------------------------- #
# A13-23 — tipul din simbol la adăugare
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_23_index_added_with_the_default_type_becomes_a_cfd(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                                lang: str) -> None:
    """Defectul: ^GSPC și EURUSD=X intrau cu tipul implicit „acțiuni reale”."""
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    monkeypatch.setattr(services, "check_symbol",  # fără date reale pentru ^GSPC: verificarea simbolului e ocolită
                        lambda manager, raw: services.SymbolCheck(services.parse_symbol(raw), 300, None, None))
    at = run_app()
    with i18n.using(lang):
        assert at.selectbox(key="add_kind").value == "auto"
        at.text_input(key="add_symbol").input("^GSPC")
        click(at, t("app.page_list.adauga_in_lista"))
        store = Store(env["data"] / "watchlist.sqlite")
        assert [i.instrument_kind for i in store.list_items() if i.symbol == "^GSPC"] == ["cfd"]
        at.text_input(key="add_symbol").input("EURUSD=X")
        at.selectbox(key="add_kind").set_value("shares")
        click(at, t("app.page_list.adauga_in_lista"))
        expected = str(t("instrument.market.forex"))
    assert any("EURUSD=X" in e.value and expected in e.value for e in at.error)
    assert not [i for i in store.list_items() if i.symbol == "EURUSD=X"]


# --------------------------------------------------------------------------- #
# A13-26 — orizonturile din Setări
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("value, key", [("1m,30y", "too_long"), ("1d,1y", "too_short"), ("-1m,1y", "not_positive")])
def test_a13_26_settings_refuse_horizons_outside_the_limits(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                            lang: str, value: str, key: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    at = run_app()
    field = at.text_input(key="p_horizons")
    with i18n.using(lang):
        assert str(services.horizons_help()) in str(field.help)
        field.set_value(value)
        at.text_input(key="p_focus").set_value("1y")
        click(at, t("app.page_settings.salveaza_parametrii"))
        token = value.split(",")[0] if key != "too_long" else "30y"
        expected = str(t(f"analyze.parse_horizons.{key}", token=token, bars=5, years=5.0))
    assert expected in [e.value for e in at.error]
    assert services.load_params(Store(env["data"] / "watchlist.sqlite"))[0].horizons == FAST.horizons


# --------------------------------------------------------------------------- #
# A13-25 — mesajul paginii de încărcare
# --------------------------------------------------------------------------- #
def test_a13_25_loading_message_comes_before_the_heavy_imports() -> None:
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert source.index("_LOADING.info(") < source.index("import services") < source.index("_LOADING.empty()")


@pytest.mark.parametrize("lang, expected", [("ro", ["ro"]), ("en", ["en"]), (None, ["ro", "en"])])
def test_a13_25_loading_message_is_in_the_chosen_language_or_both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                  lang: str | None, expected: list[str]) -> None:
    import importlib.util
    import sys

    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    monkeypatch.setenv("QUANT_RISK_DATA_DIR", str(tmp_path))
    if lang:
        i18n.save_language(lang, tmp_path)
    spec = importlib.util.spec_from_file_location("app_loading_probe", ROOT / "app.py")
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    head = source[: source.index("_LOADING = st.empty()")]  # doar funcția, fără interfață
    namespace: dict = {"__name__": "app_loading_probe"}
    exec(compile(head, str(spec.origin), "exec"), namespace)  # noqa: S102 - cod din repo
    text = namespace["_loading_text"]()
    for x in ("ro", "en"):
        assert (str(i18n.tr(x, "app.loading")) in text) == (x in expected)
    assert "app_loading_probe" not in sys.modules
