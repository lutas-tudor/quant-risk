"""Misiunea 31 în aplicație (AppTest, date sintetice, fără rețea): numele tastat al unui CFD pe marfă care la Yahoo e
o acțiune rămâne simbolul Yahoo, cu nota „Pentru <marfă> folosește <futures>”; simbolul futures e CFD (contract
futures) și nu primește nota.

Misiunea 45: brokerul, marfa și legătura sunt inventate (un folder de adaptoare în ``tmp_path``), nu presetul real."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import broker  # noqa: E402
import i18n  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import symbol_links  # noqa: E402
import test_m29_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from test_streamlit_app import FAST, click, run_app  # noqa: E402

env = test_streamlit_app.env
#: Un broker inventat: CFD-ul pe marfă „QRGLD” (numele e la Yahoo o acțiune) legat de seria futures „QRG=F”.
NAME, FUTURES, WHAT = "QRGLD", "QRG=F", "Metal inventat"


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setitem(services.SPEED_PATHS, "precis", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    preset = tmp_path / "adapters" / "qrb" / broker.PRESET_DIRNAME
    preset.mkdir(parents=True)
    (preset / symbol_links.INSTRUMENTS_FILE).write_text(
        f"symbol,kind,currency,description,category\n{NAME},cfd,USD,{WHAT},mărfuri\n", encoding="utf-8")
    (preset / symbol_links.LINK_FILE).write_text(
        ",".join(symbol_links.LINK_COLUMNS) + "\n"
        + ",".join({"yahoo": FUTURES, "broker_symbol": NAME, "asset_class": "commodity", "basis": "futures",
                    "typed_alias": "no", "yahoo_currency": "USD", "notes": "inventat"}.get(c, "")
                   for c in symbol_links.LINK_COLUMNS) + "\n", encoding="utf-8")
    monkeypatch.setattr(broker, "ADAPTERS_DIR", tmp_path / "adapters")
    symbol_links.clear_cache()
    yield
    symbol_links.clear_cache()


def test_the_typed_commodity_name_keeps_the_yahoo_symbol_and_hints_the_futures(env: dict[str, Path]) -> None:
    assert symbol_links.shadowed_name(NAME) is not None  # legătura inventată e încărcată
    p = test_streamlit_app.write_csv(env["csv"], NAME, 41)
    at = run_app()
    test_m29_app.fill(at, "add", NAME, None, p * 1.1, p * 0.95)
    with i18n.using("ro"):
        assert any(f"Pentru {WHAT.lower()} folosește {FUTURES}" in c.value for c in at.caption)
        assert not any("e numele QRB" in c.value for c in at.caption)  # nu e un alias tastat
    click(at, t("app.page_list.adauga_in_lista"))
    (item,) = test_m29_app.store_at(env).list_items()
    assert item.symbol == NAME


def test_the_futures_symbol_in_the_form_is_a_cfd_without_the_hint(env: dict[str, Path]) -> None:
    p = test_streamlit_app.write_csv(env["csv"], FUTURES.replace("=", "_"), 42)  # CsvProvider: „=” → „_”
    at = run_app()
    test_m29_app.fill(at, "add", FUTURES, None, p * 1.1, p * 0.95)
    with i18n.using("ro"):
        assert not any(f"folosește {FUTURES}" in c.value for c in at.caption)
    click(at, t("app.page_list.adauga_in_lista"))
    (item,) = test_m29_app.store_at(env).list_items()
    assert item.symbol == FUTURES and item.instrument_kind == "cfd"
