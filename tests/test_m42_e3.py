"""Misiunea 42 (E3): porțile butoanelor. Un câmp numeric respins (ilizibil, ambiguu, în afara limitelor) rămâne cu textul
și mesajul sub el; butonul care îl citește nu mai salvează nimic și nu mai arată mesajul de succes (înainte, cu
``number_input``, butonul rula cu valoarea veche și spunea „salvat”). Poarta = ``app.gate(...)`` (registrul rulării,
``fields_ok``) înaintea fiecărui buton care citește câmpuri numerice; test pe sursă pentru toate. AppTest, fără rețea.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from num_fields import set_num  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app  # noqa: E402

env = test_streamlit_app.env
APP = Path(__file__).resolve().parents[1] / "app.py"

#: Butoanele (cheia sau formularul) care citesc câmpuri numerice: fiecare trece prin ``gate(``.
GATED_BUTTONS = {"f'{prefix}_go'", "f'{prefix}_ch_market'", "f'{prefix}_ch_limit'", "analysis_run", "analysis_run_now",
                 "archive_save", "set_save_costs", "wz_confirm_go", "wz_q_go"}
GATED_FORMS = {"profile_wizard_form", "broker_settings", "page_settings", "wizard_costs"}


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def _key(call: ast.Call) -> str | None:
    for k in call.keywords:
        if k.arg == "key":
            return k.value.value if isinstance(k.value, ast.Constant) else ast.unparse(k.value)
    return None


def test_every_button_that_reads_numeric_fields_has_the_gate() -> None:
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        expr = node.test if isinstance(node, ast.If) else node.value if isinstance(node, ast.Assign) else None
        if expr is None:
            continue
        for call in ast.walk(expr):
            if isinstance(call, ast.Call) and getattr(call.func, "attr", None) == "button":
                key = _key(call)
                if key in GATED_BUTTONS:
                    assert "gate(" in ast.unparse(expr), (key, ast.unparse(expr)[:200])
                    found.add(key)
    assert found == GATED_BUTTONS, GATED_BUTTONS - found
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for name in GATED_FORMS:
        src = ast.unparse(funcs[name])
        assert "form_submit_button(" in src and "gate(" in src, name


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_rejected_capital_gives_no_success_and_saves_nothing(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                               lang: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, capital=25_000.0))
    at = run_app()
    set_num(at, "p_capital", "-100")
    set_num(at, "p_risk", 2.0)  # un câmp bun în același formular: nici el nu se salvează
    with i18n.using(lang):
        click(at, t("app.page_settings.salveaza_parametrii"))
        success = str(t("app.page_settings.parametrii_au_fost"))
    assert not any(success in s.value for s in at.success)
    saved = services.load_params(store)[0]
    assert saved.capital == 25_000.0 and saved.risk_fraction == FAST.risk_fraction


def test_rejected_costs_are_not_written(env: dict[str, Path]) -> None:
    at = run_app()
    set_num(at, "set_cfd_cpct", 10.0)  # peste maximul de 9,9%
    at.run()
    click(at, t("app.page_settings.salveaza_costurile"))
    assert not env["toml"].exists()
    assert not any("Costurile au fost salvate" in s.value for s in at.success)


def test_the_level_form_adds_nothing_with_a_rejected_level(env: dict[str, Path]) -> None:
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    at.run()
    set_num(at, "add_target", "1.500")  # ambiguu în română
    set_num(at, "add_stop", 50.0)
    at.run()
    click(at, "Adaugă în listă")
    assert not Store(env["data"] / "watchlist.sqlite").list_items()
    assert not any(b.key == "add_ch_market" for b in at.button)


def test_the_archive_limit_is_not_saved_when_rejected(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    before = services.runs_keep(store)
    at = run_app()
    set_num(at, "archive_keep", "0")
    at.run()
    click(at, t("app.archive.save_keep"))
    assert not any("Limita arhivei a fost salvată" in s.value for s in at.success)
    assert services.runs_keep(store) == before


def test_an_analysis_does_not_start_with_a_rejected_live_field(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now")
    at = run_app()
    field = f"an_bid_{item.id}"  # cotația bid / ask din „Analiză” (orice tip, fără profil)
    assert field in [n.key for n in at.text_input], [n.key for n in at.text_input]
    set_num(at, field, "abc")
    at.run()
    at.button(key="analysis_run").click().run()
    assert item.id not in (at.session_state["analyses"] if "analyses" in at.session_state else {})
    assert not (at.session_state["analysis_job"] if "analysis_job" in at.session_state else None)


# --------------------------------------------------------------------------- revizuirea E3
def _bid_rejected(env: dict[str, Path]):  # type: ignore[no-untyped-def]
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now")
    at = run_app()
    set_num(at, f"an_bid_{item.id}", "abc")
    at.run()
    return at, item


def _job(at):  # type: ignore[no-untyped-def]
    return at.session_state["analysis_job"] if "analysis_job" in at.session_state else None


def test_review_the_list_analyse_button_does_not_start_with_a_rejected_analysis_field(env: dict[str, Path]) -> None:
    at, item = _bid_rejected(env)
    at.button(key="list_analyze").click().run()
    assert _job(at) is None
    assert any("SAP.DE" in e.value for e in at.error), [e.value for e in at.error]


def test_review_compare_does_not_run_with_a_rejected_analysis_field(env: dict[str, Path]) -> None:
    at, item = _bid_rejected(env)
    click(at, "Compară")
    assert "compare" not in at.session_state or at.session_state["compare"] is None
    assert any("SAP.DE" in e.value for e in at.error), [e.value for e in at.error]


def test_review_any_rejected_settings_field_blocks_the_form(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, FAST)
    at = run_app()
    set_num(at, "p_risk", "abc")
    set_num(at, "p_capital", 30_000.0)
    click(at, t("app.page_settings.salveaza_parametrii"))
    assert services.load_params(store)[0].capital == FAST.capital
    assert not any("Parametrii au fost salvați." in s.value for s in at.success)


def test_review_the_gate_message_names_the_rejected_field(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, FAST)
    at = run_app()
    set_num(at, "p_capital", "-1")
    click(at, t("app.page_settings.salveaza_parametrii"))
    assert any(e.value.startswith("Nimic nu s-a salvat") and "Capital" in e.value for e in at.error), \
        [e.value for e in at.error]


def test_verify_a_stale_rejection_does_not_block_after_another_item_is_shown(env: dict[str, Path]) -> None:
    """Verificarea reparațiilor E3: după trecerea „Analiză” la alt element, Streamlit aruncă textul respins al primului;
    o intrare rămasă l-ar fi blocat fără niciun câmp de corectat."""
    at, item = _bid_rejected(env)
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["ASML.AS"]  # type: ignore[index]
    other = services.add_item(store, "ASML.AS", "shares", None, p * 1.2, p * 0.9, "", "now")
    at.run()
    at.selectbox(key="analysis_item").set_value(other.id).run()
    held = at.session_state["_rejected_inputs"]
    assert item.id not in held or not held[item.id], held
