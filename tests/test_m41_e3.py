"""Misiunea 41 (E3): formularul de niveluri după schimbarea simbolului (F3), „instrument negăsit” o singură dată (F7) și
tabelul „Comparare” (F8: eticheta scurtă a coloanei P(țintă înainte de stop), coloana „Moneda” lângă „Ultimul preț”).

F3, mai grav decât descris: propunerea „Cum analizez?” păstra simbolul și nivelurile de la trimitere — după ce câmpul
arăta alt simbol, „Analizează la piață” adăuga SIMBOLUL VECHI cu nivelurile vechi. Acum propunerea dispare când simbolul,
tipul, modul sau nivelurile diferă de cele trimise, iar o notă spune că nivelurile au fost scrise pentru alt simbol
(valorile scrise nu se șterg). AppTest pe date sintetice, fără rețea.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
from test_m29_app import fill  # noqa: E402
from test_streamlit_app import FAST, click, run_app, settle  # noqa: E402
from num_fields import num_value, set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def _note(old: str, new: str, price: float) -> str:
    return str(t("app.levels.levels_for_other", old=old, new=new, price=price, u=" EUR"))


# --------------------------------------------------------------------------- #
# F3 — propunerea și nivelurile după schimbarea simbolului
# --------------------------------------------------------------------------- #
def test_f3_the_old_proposal_disappears_and_never_adds_the_old_symbol(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    q = env["prices"]["ASML.AS"]  # type: ignore[index]
    at = run_app()
    fill(at, "add", "SAP.DE", p * 1.089, p * 1.25, p * 0.9)
    click(at, t("app.page_list.adauga_in_lista"))
    assert any(b.key == "add_ch_market" for b in at.button)  # propunerea pentru SAP.DE
    at.text_input(key="add_symbol").input("ASML.AS")
    at.run()
    assert not any(b.key in ("add_ch_market", "add_ch_limit") for b in at.button)  # propunerea veche a dispărut
    assert any(_note("SAP.DE", "ASML.AS", q) in w.value for w in at.warning), [w.value for w in at.warning]
    assert num_value(at, "add_target") == pytest.approx(round(p * 1.25, 2))  # nimic șters
    assert not Store(env["data"] / "watchlist.sqlite").list_items()


def test_f3_the_note_goes_away_once_the_levels_are_edited(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    q = env["prices"]["ASML.AS"]  # type: ignore[index]
    at = run_app()
    fill(at, "add", "SAP.DE", None, p * 1.25, p * 0.9)
    at.run()
    at.text_input(key="add_symbol").input("ASML.AS")
    at.run()
    assert any(_note("SAP.DE", "ASML.AS", q) in w.value for w in at.warning)
    set_num(at, "add_stop", round(q * 0.9, 2))
    at.run()
    assert not any("SAP.DE" in w.value for w in at.warning)


def test_f3_a_changed_level_also_drops_the_proposal(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    fill(at, "add", "SAP.DE", p * 1.089, p * 1.25, p * 0.9)
    click(at, t("app.page_list.adauga_in_lista"))
    set_num(at, "add_target", round(p * 1.3, 2))
    at.run()
    assert not any(b.key == "add_ch_market" for b in at.button)


# --------------------------------------------------------------------------- #
# F7 — „instrument negăsit” o singură dată
# --------------------------------------------------------------------------- #
def test_f7_not_found_is_shown_once(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    import data_manager

    def unknown(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        raise data_manager.SymbolNotFoundError(f"{symbol}: necunoscut")

    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch", unknown)
    at = run_app()
    at.text_input(key="add_symbol").input("NOPE.FR")
    at.run()
    set_num(at, "add_target", 10.0)
    set_num(at, "add_stop", 5.0)
    click(at, "Adaugă în listă")
    found = [e.value for e in at.error if "instrument negăsit: NOPE.FR" in e.value]
    assert len(found) == 1, found


# --------------------------------------------------------------------------- #
# F8 — „Comparare”
# --------------------------------------------------------------------------- #
def _row(**kw):  # type: ignore[no-untyped-def]
    base = dict(symbol="VOD.L", price=100.0, price_scale=1.0, vol_annual=0.2, mdd_window=-0.1, p5=-0.2, median=0.01,
                p95=0.2, prob_loss=0.45, cvar=-0.3, mdd_p5=-0.3, p5_model_spread=0.02, prob_target_first=0.3,
                net_median=None, net_prob_loss=None, prob_closeout=None, notes=[], price_unit="GBp")
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_f8_currency_column_right_after_the_last_price(lang: str) -> None:
    item = SimpleNamespace(instrument_kind="shares", status="now")
    res = services.CompareResult(rows=[(item, _row())], skipped=[], focus="1y")
    with i18n.using(lang):
        frame = services.compare_frame(res)
        cols = list(frame.columns)
        cur = str(t("col.currency"))
        assert cols[cols.index(str(t("col.last_price"))) + 1] == cur
    assert frame[cur].tolist() == ["GBp"]


def test_f8_compare_page_short_label_and_resolved_currency(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now")
    at = run_app()
    click(at, "Compară")
    settle(at)
    (_, row), = at.session_state["compare"].rows
    assert row.price_unit == "EUR"
    import json

    proto = next(d for d in at.dataframe if "CVaR %" in d.value.columns)
    config = json.loads(proto.proto.columns) if proto.proto.columns else {}
    col = str(t("col.target_first_pct"))
    entry = next(v for k, v in config.items() if col in k)
    assert entry["label"].startswith(str(t("col.target_first_short")))
    assert col in entry["help"]  # numele întreg în tooltip


# --------------------------------------------------------------------------- revizuirea E3
def test_f3_review_thesis_and_status_written_after_the_proposal_are_kept(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    fill(at, "add", "SAP.DE", p * 1.089, p * 1.25, p * 0.9)
    click(at, t("app.page_list.adauga_in_lista"))
    at.text_area(key="add_thesis").input("teza scrisa dupa propunere")
    at.selectbox(key="add_status").set_value("watch")
    at.run()
    at.button(key="add_ch_market").click().run()
    (item,) = Store(env["data"] / "watchlist.sqlite").list_items()
    assert item.symbol == "SAP.DE" and item.thesis == "teza scrisa dupa propunere" and item.status == "watch"


def test_f3_review_a_limit_entry_alone_is_noted(env: dict[str, Path]) -> None:
    q = env["prices"]["ASML.AS"]  # type: ignore[index]
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    at.run()  # intrarea precompletată la piață
    at.radio(key="add_mode").set_value("limit")
    at.run()
    at.text_input(key="add_symbol").input("ASML.AS")
    at.run()
    assert any(_note("SAP.DE", "ASML.AS", q) in w.value for w in at.warning), [w.value for w in at.warning]


def test_f7_review_an_invalid_symbol_is_shown_once(env: dict[str, Path]) -> None:
    at = run_app()
    at.text_input(key="add_symbol").input("EURONEXT:ASML")
    at.run()
    set_num(at, "add_target", 10.0)
    set_num(at, "add_stop", 5.0)
    click(at, "Adaugă în listă")
    found = [e.value for e in at.error if "EURONEXT:ASML" in e.value]
    assert len(found) == 1, found
