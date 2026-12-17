"""Misiunea 8: interfața în română și în engleză (AppTest).

Ecranul de alegere a limbii la prima pornire (înaintea asistentului de broker), fiecare pagină în ambele limbi, fără
cuvinte românești în pagina engleză, schimbarea limbii din Setări și limba promptului.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

import i18n  # noqa: E402
import services  # noqa: E402
from store import Store  # noqa: E402
from test_i18n import romanian_lines  # noqa: E402
import test_streamlit_app as base  # noqa: E402
from test_streamlit_app import APP, click  # noqa: E402

env = base.env  # aceeași fixtură: directoare temporare, CSV-uri sintetice, asistentul terminat

TABS = {"ro": ["Listă", "Analiză", "Comparare", "Istoric", "Calibrare", "Setări", "Feedback", "Despre și limite"],
        "en": ["List", "Analysis", "Compare", "History", "Calibration", "Settings", "Feedback", "About and limits"]}


def run(lang: str | None, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    if lang is None:
        monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    else:
        monkeypatch.setenv(i18n.LANG_ENV, lang)
    at = AppTest.from_file(str(APP), default_timeout=240)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def not_interface(env: dict[str, Path]) -> list[str]:
    """Ce nu e text de interfață: folderele temporare ale testului și numele limbii române din comutator."""
    return [str(env["data"].parent), "fara-brokeri", i18n.lang_name("ro")]


def visible_text(at: AppTest) -> str:
    """Tot textul vizibil: mesaje, titluri, etichetele și opțiunile câmpurilor, butoanele, tab-urile, tabelele."""
    parts: list[Any] = []
    for kind in ("markdown", "caption", "info", "warning", "success", "error", "title", "header", "subheader"):
        parts += [e.value for e in getattr(at, kind)]
    for kind in ("button", "checkbox", "toggle", "text_input", "number_input", "text_area", "date_input"):
        parts += [e.label for e in getattr(at, kind)] + [getattr(e, "help", None) or "" for e in getattr(at, kind)]
    for kind in ("selectbox", "radio", "multiselect"):
        for e in getattr(at, kind):
            parts += [e.label, getattr(e, "help", None) or ""]
            parts += [str(o) for o in e.options]
    parts += [t.label for t in at.tabs] + [e.label for e in at.expander]
    parts += [f"{m.label} {m.value}" for m in at.metric]
    for table in [*at.dataframe, *at.table]:
        frame = table.value
        parts += [str(c) for c in frame.columns] + [str(frame.index.name or "")]
    return "\n".join(str(p) for p in parts)


def test_first_start_asks_for_the_language_before_the_broker_wizard(env: dict[str, Path],
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_wizard_state(store, services.wizard_state(store).__class__(completed=False))
    at = run(None, monkeypatch)
    labels = [b.label for b in at.button]
    assert labels == ["Continuă în română", "Continue in English"]
    assert not at.tabs  # nimic altceva înainte de alegere: nici asistentul, nici tab-urile
    click(at, "Continue in English")
    assert (env["data"] / "language.txt").read_text(encoding="ascii").strip() == "en"
    text = visible_text(at)
    assert not romanian_lines(text, not_interface(env)), romanian_lines(text, not_interface(env))[:10]
    assert any("Which broker do you use" in m.value for m in at.markdown)  # asistentul, în engleză


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_every_page_loads_in_both_languages(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                            lang: str) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.add_item(store, "SAP.DE", "cfd", entry=None, target=env["prices"]["SAP.DE"] * 1.2,  # type: ignore[index]
                      stop=env["prices"]["SAP.DE"] * 0.92, thesis="")  # type: ignore[index]
    at = run(lang, monkeypatch)
    assert [t.label for t in at.tabs] == TABS[lang]
    text = visible_text(at)
    if lang == "en":
        assert not romanian_lines(text, not_interface(env)), romanian_lines(text, not_interface(env))[:15]
        assert "not financial advice" in text.lower()
    else:
        assert "nu este sfat financiar" in text.lower()


def test_language_can_be_changed_from_settings(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    i18n.save_language("ro", env["data"])
    at = AppTest.from_file(str(APP), default_timeout=240)
    at.run()
    assert [t.label for t in at.tabs] == TABS["ro"]
    at.selectbox(key="set_ui_lang_ro").set_value("en")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert [t.label for t in at.tabs] == TABS["en"]
    assert i18n.saved_language(env["data"]) == "en"


def test_prompt_language_is_a_saved_setting(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    at = run("en", monkeypatch)
    at.selectbox(key="set_prompt_lang").set_value("ro")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    params, _ = services.load_params(Store(env["data"] / "watchlist.sqlite"))
    assert params.prompt_lang == "ro"


@pytest.mark.slow
def test_english_analysis_page_has_no_romanian_words(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", entry=None, target=price * 1.2, stop=price * 0.92, thesis="")
    at = run("en", monkeypatch)
    click(at, "Analyse the chosen item")
    text = visible_text(at)
    assert "Copy the prompt" in [b.label for b in at.button], "analiza nu s-a afișat"  # rezultatul e pe pagină
    assert not romanian_lines(text, not_interface(env)), romanian_lines(text, not_interface(env))[:15]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_item_type_status_and_dates_are_shown_in_the_interface_language(env: dict[str, Path],
                                                                          monkeypatch: pytest.MonkeyPatch,
                                                                          lang: str) -> None:
    """Tipul elementului și starea apar în limba interfeței (nu identificatorii interni „shares” / „now”)."""
    store = Store(env["data"] / "watchlist.sqlite")
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", entry=None, target=price * 1.2, stop=price * 0.92, thesis="")
    at = run(lang, monkeypatch)
    with i18n.using(lang):
        kind, status = i18n.t("instrument.kind.shares"), i18n.t("store.status_labels.now")
    picker = [o for s in at.selectbox if s.label == i18n.template("app.common.item", lang) for o in s.options]
    assert picker and all(f"({kind})" in o and "(shares)" not in o for o in picker), picker
    # tabelul editabil al listei: opțiunile coloanelor Tip / Stare au etichete în limba interfeței
    config = [json.loads(e.proto.columns) for e in at.dataframe if getattr(e.proto, "editing_mode", 0)]
    assert len(config) == 1
    with i18n.using(lang):
        options = {col: {o["value"]: o.get("label") for o in config[0][i18n.t(col)]["type_config"]["options"]}
                   for col in ("col.type", "col.status")}
    assert options["col.type"]["shares"] == kind and options["col.status"]["now"] == status, options
    with i18n.using(lang):
        assert config[0][i18n.t("col.type")].get("width") == "medium"  # eticheta tradusă e mai lungă decât id-ul


def _display_values(element: Any) -> Any:
    """Textul afișat de un tabel construit dintr-un ``pandas.Styler`` (valorile de dedesubt rămân numerice)."""
    import pyarrow as pa

    arrow = element.proto.arrow_data
    assert arrow.HasField("styler"), "tabelul nu are formatarea limbii (Styler)"
    return pa.ipc.open_stream(arrow.styler.display_values).read_all().to_pandas()


@pytest.mark.parametrize("lang, level, price_sep", [("ro", "1.234,50", ","), ("en", "1,234.50", ".")])
def test_list_table_shows_numbers_in_the_interface_language(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                            lang: str, level: str, price_sep: str) -> None:
    """Misiunea 8.1: nivelurile (editabile) ca text în formatul limbii, prețul și distanțele afișate prin Styler —
    dedesubt rămân numere, deci sortarea pe coloană e numerică."""
    from data_manager import CsvProvider, DataManager, DataManagerConfig

    DataManager(DataManagerConfig(cache_dir=env["data"] / "cache"), [CsvProvider(env["csv"])]).load("SAP.DE")
    store = Store(env["data"] / "watchlist.sqlite")
    services.add_item(store, "SAP.DE", "shares", entry=1234.5, target=1500.25, stop=1100.0, thesis="")
    at = run(lang, monkeypatch)
    editors = [e for e in at.dataframe if getattr(e.proto, "editing_mode", 0)]
    assert len(editors) == 1
    with i18n.using(lang):
        entry, to_target, price = i18n.t("col.entry"), i18n.t("col.to_target"), i18n.t("col.last_price")
    data = editors[0].value
    assert data.loc[0, entry] == level  # textul editabil, în formatul limbii
    assert data[to_target].dtype.kind == "f" and data[price].dtype.kind == "f"  # numere dedesubt → sortare numerică
    shown = _display_values(editors[0])
    columns = list(data.columns)
    cell = shown.iloc[0, columns.index(to_target)]
    assert cell.endswith("%") and price_sep in cell, cell
    assert price_sep in shown.iloc[0, columns.index(price)]


@pytest.mark.slow
def test_batch_table_result_is_in_the_interface_language(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Misiunea 8.1: tabelul analizei în lot scria „analizat” (literal românesc fără diacritice) și în engleză."""
    store = Store(env["data"] / "watchlist.sqlite")
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", entry=None, target=price * 1.2, stop=price * 0.92, thesis="",
                      status="now")
    at = run("en", monkeypatch)
    click(at, i18n.template("app.page_analysis.analizeaza_toate_element", "en").format(now_items=1))
    results = [df.value["Result"].tolist() for df in at.dataframe if "Result" in df.value.columns]
    assert results == [["analysed"]], results
