"""Misiunea 42, runda globală 1: (1) un text respins rămâne respins și după două schimbări de limbă; (2) tabelul „Listă”
citește nivelurile cu ACELAȘI nucleu ca câmpurile („24 0,5” nu mai e 240,5 în tăcere); (3) un spread golit în „Analiză”
înseamnă „din profil” (sensul golului), nu „respins”; (4) LIMITATIONS nu mai spune „punct zecimal în câmpuri”; (5) mesajul
porții numește întreg câmpul și când eticheta conține „:”.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import repo_layout  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from num_fields import set_num  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app, use_example_brokers  # noqa: E402

env = test_streamlit_app.env


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def test_a_rejected_text_stays_rejected_after_two_switches(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    i18n.save_language("ro", env["data"])
    at = run_app()
    set_num(at, "set_shares_cmin", "1.500")
    at.run()
    at.selectbox(key="set_ui_lang_ro").set_value("en").run()
    at.selectbox(key="set_ui_lang_en").set_value("ro").run()
    set_num(at, "set_shares_cmin", "2.500")  # ambiguu în română
    at.run()
    assert any("2.500" in e.value for e in at.error)
    at.selectbox(key="set_ui_lang_ro").set_value("en").run()
    assert any("2.500" in e.value for e in at.error), "în engleză nu devine 2,5 în tăcere"


@pytest.mark.parametrize("text", ["24 0,5", "1 5", "1'5", "2\t40"])
def test_the_list_table_rejects_what_the_fields_reject(env: dict[str, Path], text: str) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", None, round(p * 1.2, 2), round(p * 0.9, 2), "", "now")
    from test_m12_missing_cells import _NoData

    original = services.list_editor_frame(services.list_frame(store.list_items(), _NoData(), {}))
    edited = original.copy()
    col = str(t("col.target"))
    edited[col] = pd.Series([text], dtype=object)
    updated, errors = services.apply_list_edits(store, original, edited)
    assert not updated and errors, (text, updated)
    assert store.list_items()[0].target == pytest.approx(round(p * 1.2, 2))


def test_an_emptied_spread_means_from_the_profile(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    use_example_brokers(env, monkeypatch)
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, broker="example"))
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", "cfd", None, p * 1.2, p * 0.9, "", "now")
    at = run_app()
    key = next(n.key for n in at.text_input if n.key.startswith(f"an_spread_{item.id}_"))
    set_num(at, key, "")
    at.run()
    rejected = at.session_state["_num_rejected"]
    assert key not in rejected, rejected


def test_limitations_no_longer_say_decimal_point_in_fields() -> None:
    text = repo_layout.public_doc("docs/LIMITATIONS.md").read_text(encoding="utf-8")
    assert "Numeric input fields in the app show a decimal point" not in text


def test_the_gate_message_names_a_label_with_a_colon(env: dict[str, Path]) -> None:
    at = run_app()
    set_num(at, "p_fx_fresh", "0")
    click(at, t("app.page_settings.salveaza_parametrii"))
    full = str(t("app.settings.fx_fresh_days"))
    assert any(e.value.startswith("Nimic nu s-a salvat") and full in e.value for e in at.error), [e.value for e in at.error]


@pytest.mark.parametrize("first, new, start", [("1.500", "2,500", "ro"), ("1,500", "2.500", "en")])
def test_round2_a_new_ambiguous_text_after_the_switch_is_refused_in_the_new_language(
        env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, first: str, new: str, start: str) -> None:
    other = "en" if start == "ro" else "ro"
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    i18n.save_language(start, env["data"])
    at = run_app()
    set_num(at, "set_shares_cmin", first)
    at.run()
    at.selectbox(key=f"set_ui_lang_{start}").set_value(other).run()
    set_num(at, "set_shares_cmin", new)  # ambiguu în limba nouă, valid în cea veche
    at.run()
    assert at.text_input(key="set_shares_cmin").value == new  # nu rescris
    assert any(new in e.value for e in at.error), [e.value for e in at.error]
