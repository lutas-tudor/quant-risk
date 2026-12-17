"""Misiunea 27 în aplicație (AppTest, fără browser): comutatorul „Sume afișate în” din antet și graficul din „Simplu”.

Date sintetice: prețurile din CSV-uri, cursurile (``USDEUR=X``, ``GBPEUR=X``) constante, ca sumele convertite să se
poată verifica exact: suma în moneda instrumentului = suma în EUR / curs.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("streamlit")

import display_currency as dcur  # noqa: E402
import report_builder  # noqa: E402
import services  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
import test_streamlit_app  # noqa: E402
from test_m26_view import analyze, frames, toggle  # noqa: E402
from test_streamlit_app import FAST, click, run_app, write_csv  # noqa: E402
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env


@pytest.fixture(autouse=True)
def light_rapid(monkeypatch: pytest.MonkeyPatch) -> None:
    """„Rapid” (opțiunea implicită din „Analiză”) cu traiectoriile din Setări ale testelor (300): testele verifică
    afișarea, nu precizia, și nu depind de memoria liberă a calculatorului (garda de memorie e testată separat, în
    testele M15 / M19; aici memoria liberă estimată e fixă, ca în ``test_m19_pre_pilot``)."""
    import simulation

    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def write_fx(directory: Path, pair: str, rate: float, missing_days: int = 0) -> None:
    """Cursul constant ``rate`` pe aceleași zile ca prețurile (``write_csv``), fără ultimele ``missing_days`` zile
    lucrătoare (un curs „VECHI”)."""
    idx = pd.bdate_range("2017-01-02", periods=2400 - missing_days)
    close = np.full(len(idx), rate)
    pd.DataFrame({"Date": idx, "Open": close, "High": close, "Low": close, "Close": close}).to_csv(
        directory / f"{pair}.csv", index=False)


def store_with(env: dict[str, Path], **params: Any) -> Store:
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, **params))
    return store


def add(store: Store, env: dict[str, Path], symbol: str, seed: int, levels: bool = True, kind: str = "cfd") -> Any:
    price = write_csv(env["csv"], symbol, seed)
    return services.add_item(store, symbol, kind, None, price * 1.13 if levels else None,
                             price * 0.94 if levels else None, "", "now")


def switch(at: Any) -> Any:
    found = [w for w in at.button_group if str(w.key or "").startswith("currency_switch_")]
    assert len(found) == 1, [w.key for w in at.button_group]
    return found[0]


def open_item(at: Any, item: Any) -> Any:
    at.selectbox(key="analysis_item").set_value(item.id).run()
    return analyze(at, None)


def ev_card(at: Any) -> str:
    """Valoarea cardului EV (cifrele-cheie din „Detaliat”), ex. „-6 USD ± 1”."""
    ev = [m.value for m in at.markdown if re.fullmatch(r"\*\*[+\-−]?[\d.,]+ (EUR|USD|GBP)( ± [\d.,]+)?\*\*", m.value)]
    assert len(ev) == 1, ev
    return ev[0].strip("*")


def number(text: str) -> float:
    m = re.search(r"[+\-−]?[\d.]*\d(?:,\d+)?", text)
    assert m is not None, text
    return float(m.group(0).replace("−", "-").replace(".", "").replace(",", "."))


def summary_ev(s: dict[str, Any]) -> str:
    [value] = [v for label, v, _ in s["key_figures"] if label.startswith("EV")]
    return str(value)


def captions(at: Any) -> list[str]:
    return [c.value for c in at.caption]


def test_usd_both_positions_the_session_choice_and_the_report(env: dict[str, Path]) -> None:
    store = store_with(env)
    write_fx(env["csv"], "USDEUR_X", 0.9)
    item = add(store, env, "AAPL.US", 7)
    at = open_item(run_app(), item)
    a = at.session_state["analyses"][item.id]
    assert a.display.display == dcur.DisplayCurrency("USD", 0.9) and a.display_summary is not None

    # implicit: moneda contului; comutatorul activ (instrument în USD)
    sw = switch(at)
    assert sw.value == "account" and not sw.proto.disabled
    eur = ev_card(at)
    assert eur.endswith(("EUR", "EUR ± " + eur.split("± ")[-1])) and "USD" not in eur
    assert not any(c.startswith("Sume afișate în USD") for c in captions(at))

    # moneda instrumentului: aceleași cifre-cheie / 0,9, eticheta USD, rândul cu cursul, raportul din pagină în USD
    switch(at).set_value("instrument").run()
    assert not at.exception, [e.value for e in at.exception]
    usd = ev_card(at)
    assert " USD" in usd and number(usd) == pytest.approx(number(eur) / 0.9, abs=1.0)
    assert summary_ev(a.display_summary).startswith(usd.split(" ±")[0])
    assert any(c.startswith("Sume afișate în USD (moneda instrumentului)") and "1 USD = 0,9000 EUR" in c
               for c in captions(at))
    [page] = frames(at)
    assert "Sume afișate în USD (moneda instrumentului)" in page and a.display_html_path.name.endswith("_USD.html")
    assert page == report_builder.embedded(a.display_html_path.read_text(encoding="utf-8"), "detailed")

    # alegerea rămâne: o rulare nouă a paginii și analiza următoare
    at.run()
    assert switch(at).value == "instrument" and " USD" in ev_card(at)
    analyze(at, None)
    assert switch(at).value == "instrument" and " USD" in ev_card(at)
    # înapoi la moneda contului
    switch(at).set_value("account").run()
    assert switch(at).value == "account" and ev_card(at).split(" ±")[0].endswith("EUR")
    # promptul rămâne în moneda contului în ambele poziții
    a = at.session_state["analyses"][item.id]
    assert "Sume afișate în" not in a.prompt


def test_a_manual_rate_has_priority_for_the_display_too(env: dict[str, Path]) -> None:
    store = store_with(env)
    write_fx(env["csv"], "USDEUR_X", 0.9)
    item = add(store, env, "AAPL.US", 7)
    at = run_app()
    at.selectbox(key="analysis_item").set_value(item.id).run()
    set_num(at, f"an_live_fx_{item.id}", 0.5).run()
    analyze(at, None)
    a = at.session_state["analyses"][item.id]
    assert a.display.display == dcur.DisplayCurrency("USD", 0.5)  # același curs ca analiza: cel introdus
    eur = number(summary_ev(a.summary))
    switch(at).set_value("instrument").run()
    assert number(ev_card(at)) == pytest.approx(eur / 0.5, abs=1.0)
    assert any("1 USD = 0,5000 EUR" in c and "introdus manual" in c for c in captions(at))


def test_a_stale_rate_keeps_the_account_currency_and_says_why(env: dict[str, Path]) -> None:
    store = store_with(env, display_currency="instrument")  # implicitul din Setări: moneda instrumentului
    write_fx(env["csv"], "USDEUR_X", 0.9, missing_days=30)  # cursul se oprește cu 30 de zile lucrătoare mai devreme
    item = add(store, env, "AAPL.US", 7)
    at = open_item(run_app(), item)
    a = at.session_state["analyses"][item.id]
    assert a.display.display is None and a.display.reason == "stale" and a.display_summary is None
    sw = switch(at)
    assert sw.value == "account" and sw.proto.disabled and "VECHI" in sw.proto.help
    assert any(c.startswith("Sume afișate în EUR: cursul e VECHI") for c in captions(at))
    assert ev_card(at).split(" ±")[0].endswith("EUR")
    [page] = frames(at)
    assert "Sume afișate în" not in page  # raportul în moneda contului


def test_an_eur_instrument_disables_the_switch_with_the_reason(env: dict[str, Path]) -> None:
    store = store_with(env, display_currency="instrument")
    sap = add(store, env, "SAP.DE", 0)
    at = open_item(run_app(), sap)
    a = at.session_state["analyses"][sap.id]
    assert a.display.reason == "same" and a.display_summary is None
    sw = switch(at)
    assert sw.value == "account" and sw.proto.disabled
    assert "SAP.DE" in sw.proto.help and "cotat în EUR, ca și contul" in sw.proto.help
    assert any(c.startswith("Sume afișate în EUR: instrumentul e cotat în EUR") for c in captions(at))
    # alt element, în USD: comutatorul revine la preferința din Setări
    write_fx(env["csv"], "USDEUR_X", 0.9)
    usd = add(store, env, "AAPL.US", 7)
    at = run_app()
    open_item(at, usd)
    assert switch(at).value == "instrument" and not switch(at).proto.disabled and " USD" in ev_card(at)


def test_pence_prices_show_the_amounts_in_pounds(env: dict[str, Path]) -> None:
    store = store_with(env)
    write_fx(env["csv"], "GBPEUR_X", 1.15)
    item = add(store, env, "VOD.L", 11)  # prețurile din CSV sunt în pence (GBp)
    at = open_item(run_app(), item)
    a = at.session_state["analyses"][item.id]
    assert a.display.display == dcur.DisplayCurrency("GBP", 1.15)  # lira, nu pence; cursul lirei, nu × 0,01
    assert a.result.execution.plan.fx_rate == pytest.approx(0.0115)  # analiza: EUR pentru 1 penny (neschimbat)
    eur = number(ev_card(at))
    switch(at).set_value("instrument").run()
    gbp = ev_card(at)
    assert " GBP" in gbp and number(gbp) == pytest.approx(eur / 1.15, abs=1.0)
    assert any("1 GBP = 1,1500 EUR" in c for c in captions(at))


def test_the_settings_default_and_the_session_choice(env: dict[str, Path]) -> None:
    store = store_with(env)
    write_fx(env["csv"], "USDEUR_X", 0.9)
    item = add(store, env, "AAPL.US", 7)
    at = open_item(run_app(), item)
    save = str(t("app.page_settings.salveaza_parametrii"))
    # Setări → implicitul „moneda instrumentului”: înlocuiește alegerea din sesiune
    at.selectbox(key="p_display_currency").set_value("instrument")
    click(at, save)
    assert services.load_params(store)[0].display_currency == "instrument"
    assert switch(at).value == "instrument" and " USD" in ev_card(at)
    # comutatorul câștigă pentru restul sesiunii; salvarea altor câmpuri din Setări nu-l atinge
    switch(at).set_value("account").run()
    set_num(at, "p_capital", 5000.0)
    click(at, save)
    assert switch(at).value == "account"
    # după repornire (sesiune nouă): implicitul salvat
    at = open_item(run_app(), item)
    assert switch(at).value == "instrument"
    with pytest.raises(ValueError):
        replace(FAST, display_currency="usd").validate()


@pytest.mark.parametrize("levels", [True, False], ids=["cu_niveluri", "fara_niveluri"])
def test_the_simple_chart_in_both_currency_positions(env: dict[str, Path], levels: bool) -> None:
    store = store_with(env, view="simple")
    write_fx(env["csv"], "USDEUR_X", 0.9)
    item = add(store, env, "AAPL.US", 7, levels=levels)
    at = open_item(run_app(), item)
    a = at.session_state["analyses"][item.id]
    assert toggle(at, item.id).value == "simple" and frames(at) == []
    caption = str(report_builder.simple_chart_caption("zero"))
    for mode in ("account", "instrument"):
        switch(at).set_value(mode).run()
        [image] = at.get("image")
        assert [img.caption for img in image.proto.imgs] == [caption]
    # același grafic în ambele rapoarte (EUR și USD): graficul nu are sume
    for path in (a.html_path, a.display_html_path):
        assert f"base64,{a.result.simple_chart}" in path.read_text(encoding="utf-8")
