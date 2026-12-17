"""Teste de fum pentru interfața Streamlit (app.py) cu streamlit.testing.v1.AppTest.

Rulează fără rețea: directoarele aplicației sunt mutate în ``tmp_path`` prin variabilele de mediu din
``services.ENV_VARS``, iar datele vin din CSV-uri sintetice (``QUANT_RISK_CSV_DIR``). Dacă streamlit nu e instalat
(ex. un mediu fără dependențele interfeței), testele sunt sărite.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

import services  # noqa: E402
from services import AnalysisParams  # noqa: E402
from store import Store  # noqa: E402
from i18n import format_value as fv  # formatul afișat (limba română în teste)
from num_fields import num_value, set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

APP = Path(__file__).resolve().parents[1] / "app.py"
TABS = ["Listă", "Analiză", "Comparare", "Istoric", "Calibrare", "Setări", "Feedback", "Despre și limite"]
FAST = AnalysisParams(horizons="3m,1y", focus="1y", n_paths=300, replay_step=10, view="detailed")


def write_csv(directory: Path, symbol: str, seed: int) -> float:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2017-01-02", periods=2400)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, len(idx))))
    pd.DataFrame({"Date": idx, "Open": close, "High": close, "Low": close, "Close": close}).to_csv(
        directory / f"{symbol}.csv", index=False)
    return float(close[-1])


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    csv = tmp_path / "csv"
    csv.mkdir()
    prices = {s: write_csv(csv, s, i) for i, s in enumerate(("SAP.DE", "ASML.AS", "EUNL.DE"))}
    dirs = {"data": tmp_path / "data", "reports": tmp_path / "reports", "toml": tmp_path / "instrument.toml",
            "csv": csv}
    monkeypatch.setenv("QUANT_RISK_DATA_DIR", str(dirs["data"]))
    monkeypatch.setenv("QUANT_RISK_REPORTS_DIR", str(dirs["reports"]))
    monkeypatch.setenv("QUANT_RISK_INSTRUMENT_TOML", str(dirs["toml"]))
    monkeypatch.setenv("QUANT_RISK_CSV_DIR", str(csv))
    monkeypatch.setenv("QUANT_RISK_BROKERS_DIR", str(tmp_path / "fara-brokeri"))  # niciun profil, nici cele locale
    store = Store(dirs["data"] / "watchlist.sqlite")
    services.save_params(store, FAST)
    # asistentul de broker (prima pornire, misiunea 7.4) e testat separat (test_m74_app.py): aici, deja terminat
    services.save_wizard_state(store, services.wizard_state(store).__class__(completed=True))
    dirs["prices"] = prices  # type: ignore[assignment]
    return dirs


@pytest.fixture()
def streamlit_deprecations() -> Iterator[list[str]]:
    """Avertismentele de depreciere scrise de Streamlit în timpul testului.

    Streamlit le scrie doar în jurnalul serverului, printr-un logger care nu se propagă la rădăcină (``caplog`` nu le
    vede), deci handler-ul se atașează direct acelui logger.
    """
    messages: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    logger = logging.getLogger("streamlit.deprecation_util")
    handler = Collect(logging.WARNING)
    logger.addHandler(handler)
    yield messages
    logger.removeHandler(handler)


def use_example_brokers(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> Path:
    """Doar profilul fictiv `example` (din repo), copiat într-un director temporar: testele nu văd profilele locale
    ignorate de git (ex. `brokers/xtb/`), care altfel ar apărea în alegerea brokerului sau ar deveni profilul
    implicit — rezultatul ar depinde de calculator."""
    brokers = env["data"].parent / "brokers"
    if not (brokers / "example").is_dir():
        shutil.copytree(Path(__file__).resolve().parents[1] / "brokers" / "example", brokers / "example")
    monkeypatch.setenv("QUANT_RISK_BROKERS_DIR", str(brokers))
    return brokers


def run_app() -> AppTest:
    at = AppTest.from_file(str(APP), default_timeout=240)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def settle(at: AppTest, timeout: float = 240.0) -> AppTest:
    """Analiza / demo-ul rulează în fundal (misiunea 15, A13-07): așteaptă firul, apoi încă o rulare a paginii, în
    care panoul preia rezultatul (calea reală a aplicației, fără o variantă sincronă doar pentru teste)."""
    for _ in range(3):
        job = at.session_state["analysis_job"] if "analysis_job" in at.session_state else None
        if job is None:
            break
        assert job.wait(timeout), "analiza din fundal nu s-a terminat"
        at.run()
        assert not at.exception, [e.value for e in at.exception]
    return at


def click(at: AppTest, label: str) -> AppTest:
    button = next(b for b in at.button if b.label == label)
    button.click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return settle(at)


def texts(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption] + [i.value for i in at.info]
    parts += [w.value for w in at.warning] + [s.value for s in at.success] + [e.value for e in at.error]
    return "\n".join(str(p) for p in parts)


def test_every_tab_renders_on_empty_data(env: dict[str, Path]) -> None:
    at = run_app()
    assert [t.label for t in at.tabs] == TABS
    subheaders = [s.value for s in at.subheader]
    assert subheaders == ["Lista de urmărire", "Analiză", "Comparare", "Istoric", "Calibrare", "Setări", "Feedback",
                          "Despre și limite"]
    body = texts(at)
    assert "Lista e goală" in body and "nu există" in body  # instrument.toml lipsă → mesaj clar despre costuri
    assert services.DISCLAIMER in body


@pytest.mark.slow
def test_full_flow_add_analyze_compare_history_calibration_settings(env: dict[str, Path],
                                                                   streamlit_deprecations: list[str]) -> None:
    at = run_app()
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    at.text_input(key="add_symbol").input("XETR:SAP")
    at.selectbox(key="add_kind").select("shares")
    at.selectbox(key="add_status").select("now")
    set_num(at, "add_entry", round(price, 2))
    set_num(at, "add_target", round(price * 1.2, 2))
    set_num(at, "add_stop", round(price * 0.9, 2))
    at.text_area(key="add_thesis").input("teză de test")
    click(at, "Adaugă în listă")
    assert "Adăugat: #1 SAP.DE (acțiuni reale)" in texts(at)
    at.text_input(key="add_symbol").input("EUNL.DE")
    at.selectbox(key="add_kind").select("etf")
    click(at, "Adaugă în listă")
    at.text_input(key="add_symbol").input("EURONEXT:ASML")  # ambiguu → refuzat cu mesaj
    click(at, "Adaugă în listă")
    assert "ambiguu" in texts(at)

    # analiză din tab-ul Listă → rezultat în tab-ul Analiză
    click(at, "Analizează")
    labels = [m.label for m in at.metric]
    # misiunea 14: P(pierdere) ținută până la orizont (A13-16), P(țintă) = reper geometric (A13-01)
    assert "P(pierdere) la 1y, ținut până la orizont" in labels and "Break-even fără finanțare pe orizont" in labels
    # misiunea 15: varianta scurtă în etichetă (st.metric o tăia pe cea lungă), eticheta întreagă în tooltip
    assert "P(țintă înainte de stop) — reper geometric" in labels
    assert any(b.label == "Copiază promptul" for b in at.button)
    assert list((env["reports"]).glob("SAP.DE_*.html"))
    sens = next(df.value for df in at.dataframe if "Scenariu de derivă" in df.value.columns)  # lângă metrici
    assert len(sens) == 3 and "P(țintă înainte de stop) %" in sens.columns
    assert any("Sensibilitate la derivă" in m.value for m in at.markdown)
    assert any("înșală: Capital nespecificat: cifrele nete sunt pentru un cont exemplu" in w.value for w in at.warning)
    assert any("pragul de echilibru" in m.value for m in at.markdown)  # P(țintă înainte de stop) vs prag + EV
    assert any("De ce creștere ai nevoie ca să ieși pe zero" in m.value for m in at.markdown)  # deriva de echilibru
    frames = [e.proto.srcdoc for e in at.get("iframe")]  # raportul complet, afișat în pagină
    assert any("Istoric: același setup rejucat pe date reale" in html for html in frames)

    # analiză din tab-ul Analiză, pe elementul ales acolo (EUNL.DE, fără niveluri)
    at.selectbox(key="analysis_item").select(2)
    at.run()
    click(at, "Analizează elementul ales")
    assert "P(pierdere) la 1y, ținut până la orizont" in [m.label for m in at.metric]  # misiunea 14 (A13-16)
    assert "**EUNL.DE** · date până la" in texts(at)
    assert at.selectbox(key="analysis_item").value == 2

    # analiza în lot a elementelor „acum” (doar SAP.DE e „acum”)
    click(at, "Analizează toate elementele „acum” (1)")
    assert any("analizat" in str(df.value.get("Rezultat", pd.Series()).tolist()) for df in at.dataframe)

    # comparare (aceeași logică ca scan.py)
    click(at, "Compară")
    frames = [df.value for df in at.dataframe if "CVaR %" in df.value.columns]  # doar tabelul comparării are CVaR
    assert frames and set(frames[0]["Simbol"]) == {"SAP.DE", "EUNL.DE"}

    # istoric: două rulări pentru SAP.DE
    at.selectbox(key="history_item").select(1)
    at.run()
    hist = [df.value for df in at.dataframe if "Rulat la" in df.value.columns]
    assert hist and len(hist[0]) == 2

    # calibrare: jurnalul există, dar niciun orizont n-a trecut
    click(at, "Evaluează: analize reale (jurnal)")
    assert "Nicio predicție nu are încă orizontul trecut" in texts(at)
    click(at, "Evaluează: backtest walk-forward")
    assert "run_python.bat backtest.py" in "\n".join(c.value for c in at.code)  # misiunea 40 (E6): lansatorul

    # setări: costurile se scriu în instrument.toml-ul din tmp; parametrii în baza listei
    set_num(at, "set_shares_spread", 0.1)  # procente (misiunea 14, A13-21): 0,1% = 0.001
    click(at, "Salvează costurile")
    assert "spread_pct = 0.001" in env["toml"].read_text(encoding="utf-8")
    at.text_input(key="p_horizons").input("6m,1y")
    click(at, "Salvează parametrii")
    params, _ = services.load_params(Store(env["data"] / "watchlist.sqlite"))
    assert params.horizons == "6m,1y" and params.n_paths == 300

    # ștergere doar cu confirmare
    at.selectbox(key="list_action_item").select(2)
    at.run()
    at.checkbox(key="list_confirm_delete").check()
    at.run()
    click(at, "Șterge")
    assert [i.symbol for i in Store(env["data"] / "watchlist.sqlite").list_items()] == ["SAP.DE"]

    # regresie: `components.v1.html` (marcat de Streamlit pentru eliminare) scria un avertisment la fiecare raport
    # afișat; o versiune viitoare l-ar elimina și raportul n-ar mai apărea
    assert not streamlit_deprecations, streamlit_deprecations


def test_deleted_report_does_not_break_the_page(env: dict[str, Path]) -> None:
    """Regresie: analiza rămâne în sesiune, dar raportul e recitit de pe disc la fiecare afișare; un fișier șters între
    timp arunca o excepție care oprea și afișarea tab-urilor de după „Analiză”."""
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    click(at, "Adaugă în listă")
    click(at, "Analizează")
    reports = list(env["reports"].glob("SAP.DE_*.html"))
    # misiunea 18: pagina arată copia rulării din arhivă (unică pe rulare), nu reports/<simbol>_<dată>
    copies = list(Path(os.environ["QUANT_RISK_RUNS_DIR"]).glob("*/report.html"))
    assert reports and copies and at.get("iframe")
    for report in reports + copies:
        report.unlink()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "Raportul nu mai există pe disc." in texts(at) and not at.get("iframe")
    assert [s.value for s in at.subheader][-1] == "Despre și limite"  # restul paginilor e afișat


def test_settings_require_confirmation_to_overwrite(env: dict[str, Path]) -> None:
    env["toml"].write_text("[shares]\ncommission_fixed_eur = 3.0\n", encoding="utf-8")
    at = run_app()
    save = next(b for b in at.button if b.label == "Salvează costurile")
    assert save.disabled  # fișierul există: butonul așteaptă confirmarea
    at.checkbox(key="set_confirm").check()
    at.run()
    click(at, "Salvează costurile")
    assert "commission_fixed_eur = 3.0" in env["toml"].read_text(encoding="utf-8")  # valorile încărcate, păstrate


def test_broken_watchlist_database_does_not_crash(env: dict[str, Path]) -> None:
    db = env["data"] / "watchlist.sqlite"
    db.unlink()
    db.mkdir()  # un director în locul bazei: orice operație eșuează
    at = run_app()
    assert [t.label for t in at.tabs] == TABS
    assert any("nu pot fi citite" in w.value for w in at.warning)
    assert any("nu poate fi citită" in e.value for e in at.error)


def _tabs_index(at: AppTest) -> int:
    return next(k for k, node in at.main.children.items() if getattr(node, "type", None) == "tab_container")


def test_tabs_keep_position_and_messages_stay_on_their_page(env: dict[str, Path]) -> None:
    """Regresie: salvarea costurilor făcea să dispară nota „instrument.toml nu există” de deasupra tab-urilor; tab-urile
    se mutau în arbore, Streamlit le recrea pe primul tab, iar mesajul de succes apărea în „Listă”."""
    at = run_app()
    before = _tabs_index(at)
    assert any("nu există" in i.value for i in at.info)  # nota e prezentă
    click(at, "Salvează costurile")
    assert not any("nu există" in i.value for i in at.info)  # nota a dispărut după salvare
    assert _tabs_index(at) == before  # ... dar tab-urile au rămas pe aceeași poziție
    settings, listing = at.tabs[TABS.index("Setări")], at.tabs[TABS.index("Listă")]
    assert any("Costurile au fost salvate" in s.value for s in settings.success)
    assert not any("Costurile au fost salvate" in s.value for s in listing.success)


@pytest.mark.slow
def test_calibration_drift_comparison_selectors(env: dict[str, Path], streamlit_deprecations: list[str]) -> None:
    """Caseta „Compararea derivelor”: pe un jurnal cu backtest pe trei derive, selectoarele filtrează tabelul."""
    from backtest import BacktestSettings, run_drift_backtest
    from drift_compare import HISTORICAL_WARNING
    from pipeline import build_data_manager

    dm = build_data_manager(str(env["data"] / "cache"), "1d", str(env["csv"]))
    settings = BacktestSettings(start=pd.Timestamp("2019-01-01"), calibration_years=2.0, horizons={"1m": 1 / 12},
                                n_paths=200, models=("gbm",))
    run = run_drift_backtest(["SAP.DE", "EUNL.DE"], dm, settings, ("zero", "risk_free", "historical"),
                             env["data"] / "journal.sqlite", out=lambda _: None)
    assert run.ok_symbols == ["SAP.DE", "EUNL.DE"]
    at = run_app()
    click(at, "Compară derivele")
    assert any(HISTORICAL_WARNING in w.value for w in at.warning)

    def drift_table() -> pd.DataFrame:
        return next(df.value for df in at.dataframe if "Derivă" in df.value.columns)

    assert list(drift_table()["Derivă"].unique()) == ["zero", "rata fără risc", "istorică"]
    at.selectbox(key="calib_drift").select("historical")
    at.run()
    assert list(drift_table()["Derivă"].unique()) == ["istorică"]
    at.selectbox(key="calib_category").select("castigatori")
    at.run()
    table = drift_table()
    assert list(table["Model"]) == ["GBM (normal)", "toate modelele"] and set(table["Stare"]) == {"ok"}
    assert at.selectbox(key="calib_horizon").options == ["1m"]
    assert any("Deriva istorică" in m.value for m in at.markdown)  # lista completă (în panoul extensibil)
    assert any(m.value.startswith("- Câștigători · 1m ") for m in at.markdown)  # constatarea selecției, deasupra
    assert not at.exception and not streamlit_deprecations, streamlit_deprecations


@pytest.mark.slow
def test_cfd_analysis_shows_floor_warning_and_shares_comparison(env: dict[str, Path],
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    use_example_brokers(env, monkeypatch)
    # regresie: un prag de actualitate salvat peste maximul câmpului din Setări (3650) făcea pagina să crape
    services.save_params(Store(env["data"] / "watchlist.sqlite"),
                         AnalysisParams(view="detailed", horizons="3m,1y", focus="1y", n_paths=300, replay_step=10, broker="example",
                                        broker_max_age_days=100_000))
    at = run_app()
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    at.text_input(key="add_symbol").input("SAP.DE")
    at.selectbox(key="add_kind").select("cfd")
    at.selectbox(key="add_status").select("now")
    set_num(at, "add_entry", round(price, 2))
    set_num(at, "add_target", round(price * 1.2, 2))
    set_num(at, "add_stop", round(price * 0.9, 2))
    click(at, "Adaugă în listă")
    click(at, "Analizează")
    assert any("MINIMUL brokerului" in w.value for w in at.warning)  # spread nedat → minimul, cu avertisment
    assert "Compară cu acțiuni reale (același setup, aceleași traiectorii)" in [e.label for e in at.expander]
    table = next(t.value for t in at.table if t.value.index.name == "Orizont")
    assert list(table.index) == ["3m", "1y"] and "Mai ieftin" in table.columns
    assert any("Mai ieftin (EV net mai mare" in m.value for m in at.markdown)


@pytest.mark.slow
def test_analysis_spread_field_profile_until_edited(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Câmpul de spread din „Analiză” pornește din profil (minimul brokerului) și NU devine „manual” cât timp nu e
    atins; după editare, proveniența e „manual (pagina Analiză)”, iar bannerul listează override-ul."""
    use_example_brokers(env, monkeypatch)
    services.save_params(Store(env["data"] / "watchlist.sqlite"),
                         AnalysisParams(view="detailed", horizons="3m", focus="3m", n_paths=200, replay_step=20, broker="example",
                                        broker_max_age_days=3650, compare_shares=False))
    at = run_app()
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    at.text_input(key="add_symbol").input("SAP.DE")
    at.selectbox(key="add_kind").select("cfd")
    at.selectbox(key="add_status").select("now")
    set_num(at, "add_entry", round(price, 2))
    set_num(at, "add_target", round(price * 1.2, 2))
    set_num(at, "add_stop", round(price * 0.9, 2))
    click(at, "Adaugă în listă")
    field = next(n for n in at.text_input if n.key.startswith("an_spread_"))
    assert num_value(at, field.key) == pytest.approx(0.15) and "minim broker — estimare optimistă" in field.label  # 0,15%
    click(at, "Analizează elementul ales")  # câmpul neatins

    def spread_row(app: AppTest) -> pd.Series:
        table = next(t.value for t in app.table if t.value.index.name == "Cost / specificație")
        return table.loc["Spread"]

    assert spread_row(at)["Proveniență"] == "estimat: minimul brokerului (optimist)"
    assert any(i.value.endswith("fără override-uri manuale.") for i in at.info)
    field = next(n for n in at.text_input if n.key.startswith("an_spread_"))
    set_num(at, field.key, 0.4)  # procente (misiunea 14, A13-21): 0,4%
    at.run()
    assert any("Proveniența spread-ului: manual (pagina Analiză)" in c.value for c in at.caption)
    click(at, "Analizează elementul ales")  # câmpul editat
    row = spread_row(at)
    assert (row["Proveniență"], row["Sursa"]) == ("introdus manual", "pagina Analiză")  # eticheta din misiunea 20
    assert any(i.value.startswith("Override-uri manuale active: spread 0,4% (pagina Analiză).") for i in at.info)


@pytest.mark.slow
def test_shares_spread_field_derives_the_cfd_spread_and_shows_the_grid(env: dict[str, Path],
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Doar spread-ul acțiunii scris → CFD = acțiune + markup (proveniența „derivat”), bannerul îl listează, iar
    caseta comparației arată grila spread-ului de piață."""
    use_example_brokers(env, monkeypatch)
    services.save_params(Store(env["data"] / "watchlist.sqlite"),
                         AnalysisParams(view="detailed", horizons="3m,1y", focus="1y", n_paths=200, replay_step=20, broker="example",
                                        broker_max_age_days=3650, compare_shares=True))
    at = run_app()
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    at.text_input(key="add_symbol").input("SAP.DE")
    at.selectbox(key="add_kind").select("cfd")
    at.selectbox(key="add_status").select("now")
    set_num(at, "add_entry", round(price, 2))
    set_num(at, "add_target", round(price * 1.2, 2))
    set_num(at, "add_stop", round(price * 0.9, 2))
    click(at, "Adaugă în listă")
    field = next(n for n in at.text_input if n.key.startswith("an_shares_spread_"))
    assert num_value(at, field.key) == 0.0 and "estimare optimistă (spread de piață necunoscut)" in field.label
    set_num(at, field.key, 0.05)  # procente: 0,05%
    at.run()
    assert any(c.value == "Proveniența spread-ului: estimat: derivat (spread acțiune + markup broker) = 0,2%"
               for c in at.caption)  # eticheta din misiunea 20
    click(at, "Analizează elementul ales")
    table = next(t.value for t in at.table if t.value.index.name == "Cost / specificație")
    assert table.loc["Spread"]["Proveniență"] == "estimat: derivat (spread acțiune + markup broker)"
    assert table.loc["Spread"]["Valoare"] == "0,2%"  # 0,05% + markup-ul example (0,15%)
    assert any("spread acțiune reală (CFD = acțiune + markup) 0,05% (pagina Analiză)" in i.value for i in at.info)
    assert any("Proveniența spread-ului acțiunii: manual (pagina Analiză)" in c.value for c in at.caption)
    assert any("Sensibilitate la spreadul de piață" in m.value for m in at.markdown)
    grid = next(t.value for t in at.table if t.value.index.name == "Spread de piață (dus-întors)")
    assert list(grid.index) == ["0%", "0,05%", "0,1%", "0,2%", "0,4%"]
    shares = next(t.value for t in at.table if t.value.index.name == "Orizont")
    assert "Rata de echilibru a capitalului liber" in shares.columns


@pytest.mark.slow
def test_close_only_instrument_shows_red_warning_first(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    use_example_brokers(env, monkeypatch)
    services.save_params(Store(env["data"] / "watchlist.sqlite"),
                         AnalysisParams(view="detailed", horizons="3m", focus="3m", n_paths=200, replay_step=20, broker="example",
                                        broker_max_age_days=3650, compare_shares=False))
    price = write_csv(env["csv"], "QRCO.DE", 7)  # „close only” în profilul example (simbol inventat)
    at = run_app()
    at.text_input(key="add_symbol").input("QRCO.DE")
    at.selectbox(key="add_kind").select("cfd")
    at.selectbox(key="add_status").select("now")
    set_num(at, "add_entry", round(price, 2))
    set_num(at, "add_target", round(price * 1.2, 2))
    set_num(at, "add_stop", round(price * 0.9, 2))
    click(at, "Adaugă în listă")
    click(at, "Analizează")
    errors = [e.value for e in at.error]
    assert errors and errors[0].startswith("A1 · blochează decizia: DOAR ÎNCHIDERE: nu se pot deschide poziții noi")
    assert not any("DOAR ÎNCHIDERE" in w.value for w in at.warning)  # roșu (eroare), nu galben


def test_settings_broker_selector_and_provenance(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    use_example_brokers(env, monkeypatch)
    at = run_app()
    box = next(s for s in at.selectbox if s.label == "Broker")
    assert "example" in box.options and box.value == ""
    box.set_value("example")
    next(b for b in at.button if b.label == "Salvează brokerul").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    store = Store(env["data"] / "watchlist.sqlite")
    params, _ = services.load_params(store)
    assert params.broker == "example"
    text = "\n".join(m.value for m in at.markdown)
    assert "Broker: Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data)" in text and "Data datelor de cost" in text
    assert any("MINIMUL brokerului" in w.value for w in at.warning)  # spread-ul din profil e doar un minim


# --------------------------------------------------------------------------- #
# Câmpurile numerice: toate paginile, cu întregi și valori în afara limitelor (misiunea 3, etapa 1)
# --------------------------------------------------------------------------- #
#: Toate cheile numerice ca întregi (TOML le citește ca int).
TOML_INTS = """
[cfd]
spread_pct = 0
commission_pct = 0
commission_min_eur = 0
commission_fixed_eur = 0
price_scale = 1
leverage = 5
financing_annual_rate = 0
margin_closeout_level = 1

[shares]
spread_pct = 0
commission_pct = 0
commission_min_eur = 0
commission_fixed_eur = 0
price_scale = 1

[etf]
spread_pct = 0
commission_pct = 0
commission_min_eur = 0
commission_fixed_eur = 0
price_scale = 1
ter_annual = 0
"""
#: Ca instrument.toml-ul utilizatorului (21.10.2026, fără linia invalidă): `leverage = 5` (int) a făcut Setări să crape.
TOML_LIKE_USER = """
[cfd]
# spread_pct = 0.001
leverage = 5                    # EXEMPLU: 5:1
# financing_annual_rate = 0.07
margin_closeout_level = 0.5     # EXEMPLU: închidere la 50% din marjă

[shares]
fractional_shares = false

[etf]
ter_annual = 0.0007
"""
#: Valori acceptate de InstrumentConfig, dar în afara limitelor câmpurilor din Setări.
TOML_EDGES = """
[cfd]
spread_pct = 0.195
commission_pct = 0.0995
financing_annual_rate = 0.995
margin_closeout_level = 0.005
price_scale = 0.00001

[etf]
ter_annual = 0.0495
"""
#: Invalid pentru InstrumentConfig (finanțare 700%/an): secțiunea e ignorată, cu mesaj.
TOML_INVALID = "[cfd]\nleverage = 5\nfinancing_annual_rate = 7\n"
#: Setări salvate direct în SQLite: întregi la câmpuri float și valori valide, dar în afara limitelor câmpurilor.
RAW_PARAMS = {"horizons": "3m,1y", "focus": "1y", "n_paths": 300, "capital": 10000, "risk_free_rate": 0,
              "moderate_drift": 0.8, "max_position": 1, "calibration_years": 40, "confidence": 0.995, "seed": -5,
              "risk_fraction": 1, "replay_step": 100, "broker_max_age_days": 100_000, "monthly_turnover": 0,
              "broker": "example"}


@pytest.fixture()
def example_brokers(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> Path:
    return use_example_brokers(env, monkeypatch)


@pytest.mark.parametrize("toml", ["", TOML_INTS, TOML_LIKE_USER, TOML_EDGES, TOML_INVALID],
                         ids=["gol", "intregi", "ca-utilizatorul", "limite", "invalid"])
def test_every_page_renders_with_integer_and_out_of_range_numbers(env: dict[str, Path], example_brokers: Path,
                                                                   toml: str) -> None:
    env["toml"].write_text(toml, encoding="utf-8")
    store = Store(env["data"] / "watchlist.sqlite")
    store.set_setting(services.PARAMS_KEY, RAW_PARAMS)
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "cfd", round(price, 2), round(price * 1.2, 2), round(price * 0.9, 2), "", "now")
    at = run_app()  # fără excepții
    assert [s.value for s in at.subheader] == ["Lista de urmărire", "Analiză", "Comparare", "Istoric", "Calibrare",
                                              "Setări", "Feedback", "Despre și limite"]
    assert not any("invalide" in w.value for w in at.warning)  # setările cu întregi se citesc
    fields = {n.key: n for n in at.text_input}
    assert {"add_entry", "set_cfd_lev", "set_cfd_close", "set_etf_ter", "p_paths", "p_capital", "b_max_age"} <= set(fields)
    assert any(k.startswith("an_spread_") for k in fields)  # câmpul de spread din „Analiză” (profilul example)
    # misiunea 42: valorile salvate în afara limitelor NU mai sunt aduse în interval în tăcere — câmpul arată valoarea
    # salvată, iar mesajul de sub el spune limitele (salvarea e oprită până la corectare)
    errors = " ".join(e.value for e in at.error)
    assert num_value(at, "p_replay_step") == 100 and num_value(at, "b_max_age") == 100000 and num_value(at, "p_seed") == -5
    assert num_value(at, "p_capital") == 10000.0 and num_value(at, "p_cal") == 40.0
    for typed in ("100000", "-5"):
        assert typed in errors, (typed, errors)
    if toml in (TOML_INTS, TOML_LIKE_USER):
        assert num_value(at, "set_cfd_lev") == 5.0
    # câmpurile procentuale arată procente (misiunea 14, A13-21): 0,5 din instrument.toml = 50%
    if toml == TOML_LIKE_USER:
        assert num_value(at, "set_cfd_close") == 50.0
    if toml == TOML_EDGES:
        assert num_value(at, "set_cfd_cpct") == pytest.approx(9.95) and num_value(at, "set_etf_ter") == pytest.approx(4.95)
        assert num_value(at, "set_cfd_close") == pytest.approx(0.5) and num_value(at, "set_cfd_spread") == pytest.approx(19.5)
    if toml == TOML_INVALID:
        assert any("Secțiunea [cfd]" in i.value and "invalidă" in i.value for i in at.info)


def test_app_creates_numeric_fields_only_through_num_input() -> None:
    """Orice câmp numeric trece prin `num_input`: niciun `number_input` sau `slider` (misiunea 42: nici în
    `num_input`, care creează un câmp text citit prin `services.read_number`)."""
    source = APP.read_text(encoding="utf-8")
    assert not re.findall(r"\.number_input\(", source) and not re.search(r"\.slider\(", source)
    assert "raw = where.text_input(label, key=key" in source and "services.read_number(raw" in source


# --------------------------------------------------------------------------- #
# Profilul brokerului în aplicație, pentru toate tipurile (misiunea 3, etapa 2)
# --------------------------------------------------------------------------- #
def demo_profile(brokers: Path) -> None:
    """O copie a profilului fictiv `example` sub alt nume (`demo`): un profil „real” pentru aplicație."""
    shutil.copytree(Path(__file__).resolve().parents[1] / "brokers" / "example", brokers / "demo")
    profile = brokers / "demo" / "profile.toml"
    text = profile.read_text(encoding="utf-8").replace('name = "example"', 'name = "demo"')
    profile.write_text(text.replace("Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data)", "Broker DEMO (date fictive)"), encoding="utf-8")


@pytest.mark.slow
@pytest.mark.parametrize("kind", ["cfd", "shares", "etf"])
def test_single_real_profile_is_the_default_and_covers_every_kind(env: dict[str, Path], example_brokers: Path,
                                                                  kind: str) -> None:
    """Regresie: SAP.DE ca ETF arăta „Costurile pentru ETF nu sunt configurate: rezultatele nete sunt brute”, deși
    exista profilul brokerului (niciun broker ales, iar Setările crăpau). Singurul profil real (fără `example`) e
    folosit implicit, cu bannerul costurilor, pentru CFD, acțiuni și ETF."""
    demo_profile(example_brokers)  # example + demo → implicit: demo
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, AnalysisParams(view="detailed", horizons="3m", focus="3m", n_paths=200, replay_step=20,
                                               sensitivity=False, compare_shares=False, broker_max_age_days=3650))
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", kind, round(price, 2), round(price * 1.2, 2), round(price * 0.9, 2), "", "now")
    at = run_app()
    assert any("Profilul de broker 'demo' e folosit implicit" in i.value for i in at.info)
    assert not any("rezultatele nete sunt brute" in i.value for i in at.info)  # instrument.toml lipsă ≠ brute
    assert any(c.value.startswith(f"Tip: {services.KIND_HINTS[kind]} · broker: demo") for c in at.caption)
    assert any(c.value.startswith("Capital: nespecificat") for c in at.caption)  # misiunea 29: din Setări (gol)
    click(at, "Analizează elementul ales")
    body = texts(at)
    assert "nete sunt brute" not in body
    assert any(i.value.startswith("Costuri: profil Broker DEMO (date fictive)") for i in at.info)  # bannerul, ca în CLI
    assert f"Broker: **Broker DEMO (date fictive)** · Tip: **{services.KIND_HINTS[kind]}**" in body
    if kind != "cfd":
        assert "acțiuni/ETF reale, nu CFD" in body


@pytest.mark.slow
def test_the_capital_from_settings_is_used_by_analysis_and_list(env: dict[str, Path], example_brokers: Path) -> None:
    """Misiunea 29 (I2): capitalul are un singur loc, Setările; „Analiză” și „Listă” îl arată și îl folosesc (înainte
    „Analiză” avea un câmp doar pentru sesiune, ignorat de „Analizează” din Listă)."""
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, AnalysisParams(view="detailed", horizons="3m", focus="3m", n_paths=200, replay_step=20, capital=5000.0,
                                               sensitivity=False, compare_shares=False))
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", round(price, 2), round(price * 1.2, 2), round(price * 0.9, 2), "",
                      "now")
    at = run_app()
    assert not [n for n in at.text_input if n.key.startswith("an_capital")]
    assert sum(c.value.startswith("Capital: 5.000,00 EUR") for c in at.caption) == 2  # Listă + Analiză
    click(at, "Analizează")  # din Listă
    a = next(iter(at.session_state["analyses"].values()))
    assert a.result.sizing is not None and not a.result.sizing_example  # capitalul din Setări, nu contul exemplu


def test_explicit_no_profile_and_example_only_are_respected(env: dict[str, Path], example_brokers: Path) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    at = run_app()  # doar `example` (fictiv): nu e ales automat
    assert not any("folosit implicit" in i.value for i in at.info)
    assert any("nu există: costurile nu sunt configurate" in i.value for i in at.info)
    demo_profile(example_brokers)
    services.save_params(store, AnalysisParams(view="detailed", horizons="3m", focus="3m", n_paths=200, broker=""))  # „fără profil”
    at = run_app()
    assert not any("folosit implicit" in i.value for i in at.info)
    assert next(s for s in at.selectbox if s.label == "Broker").value == ""


# --------------------------------------------------------------------------- #
# Cotația bid/ask din platformă în pagina „Analiză” (misiunea 3, etapa 4)
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_bid_ask_fields_set_the_spread_and_the_entry(env: dict[str, Path], example_brokers: Path) -> None:
    from quotes import Quote

    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, AnalysisParams(view="detailed", horizons="3m", focus="3m", n_paths=200, replay_step=20, broker="example",
                                               broker_max_age_days=3650, compare_shares=False, sensitivity=False))
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", "cfd", None, round(price * 1.2, 2), round(price * 0.9, 2), "", "now")
    at = run_app()
    set_num(at, f"an_bid_{item.id}", round(price * 1.002, 2))  # inversată: nu se folosește
    set_num(at, f"an_ask_{item.id}", round(price * 0.998, 2))
    at.run()
    assert any(w.value.startswith("Cotația nu e folosită:") and "ask > bid > 0" in w.value for w in at.warning)
    bid, ask = round(price * 0.998, 2), round(price * 1.002, 2)
    set_num(at, f"an_bid_{item.id}", bid)
    set_num(at, f"an_ask_{item.id}", ask)
    at.run()
    quote = Quote(bid, ask)
    origin = f"calculat din bid/ask {fv(bid, 'g')} / {fv(ask, 'g')}, pagina Analiză"
    assert any(c.value.startswith(f"Proveniența spread-ului: manual ({origin})") for c in at.caption)
    click(at, "Analizează elementul ales")
    table = next(t.value for t in at.table if t.value.index.name == "Cost / specificație")
    assert (table.loc["Spread"]["Proveniență"], table.loc["Spread"]["Sursa"]) == ("introdus manual", origin)
    assert any(i.value.startswith("Override-uri manuale active: spread") and origin in i.value for i in at.info)
    html = next(e.proto.srcdoc for e in at.get("iframe"))
    assert f"la intrarea ta ({fv(quote.mid, ',.2f')})" in html  # elementul nu avea intrare: prețul mediu al cotației


def test_unknown_symbol_is_refused_and_old_items_without_data_are_cleaned_on_confirmation(
        env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    # misiunea 5 (1.1): fără rețea în teste — sursa Yahoo „nu cunoaște” simbolul, ca un simbol scris greșit
    import data_manager

    def unknown(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        raise data_manager.SymbolNotFoundError(f"{symbol}: necunoscut")

    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch", unknown)
    Store(env["data"] / "watchlist.sqlite").add_item("GHOST.XX")  # element vechi, adăugat fără verificare
    at = run_app()
    at.text_input(key="add_symbol").input("NOPE.FR")
    click(at, "Adaugă în listă")
    body = texts(at)
    assert "instrument negăsit: NOPE.FR (căutat ca NOPE.PA)" in body and "SAP.DE, MC.PA, VOD.L, AAPL" in body
    assert [i.symbol for i in Store(env["data"] / "watchlist.sqlite").list_items()] == ["GHOST.XX"]
    assert "Nicio analiză reușită încă" in texts(at)  # istoricul nu arată elementul fără date
    click(at, "Caută elemente fără date")
    assert "Fără date: #1 GHOST.XX" in texts(at)
    assert next(b for b in at.button if b.label == "Șterge elementele fără date").disabled  # fără confirmare
    at.checkbox(key="cleanup_confirm").check()
    at.run()
    click(at, "Șterge elementele fără date")
    assert Store(env["data"] / "watchlist.sqlite").list_items() == []


@pytest.mark.slow
def test_allocation_without_stop_and_levels_grid_toggle(env: dict[str, Path]) -> None:
    # misiunea 5 (2.4, 5.1): acțiuni fără stop → „Alocare fără stop” cerută; grila de niveluri din Setări
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, AnalysisParams(view="detailed", horizons="3m", focus="3m", n_paths=200, replay=False, sensitivity=False))
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", "shares", None, round(price * 1.2, 2), None, "", "now")
    at = run_app()
    assert any("Fără stop și fără alocare" in w.value for w in at.warning)
    click(at, "Analizează elementul ales")
    assert any("blochează decizia: Fără alocare" in e.value for e in at.error)
    set_num(at, f"an_allocation_{item.id}", 25.0)
    at.run()
    assert not any("Fără stop și fără alocare" in w.value for w in at.warning)
    click(at, "Analizează elementul ales")
    assert not any("Fără alocare" in e.value for e in at.error)
    assert "Break-even fără finanțare pe orizont" in [m.label for m in at.metric]
    at.toggle(key="p_levels_grid").set_value(True)
    click(at, "Salvează parametrii")
    assert services.load_params(store)[0].levels_grid is True


# --------------------------------------------------------------------------- #
# Misiunea 6: asistentul de profil de broker în Setări
# --------------------------------------------------------------------------- #
def test_profile_wizard_in_settings_creates_a_valid_profile(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
                                                            ) -> None:
    brokers = env["data"].parent / "brokers-tester"
    monkeypatch.setenv("QUANT_RISK_BROKERS_DIR", str(brokers))
    at = run_app()
    at.text_input(key="w_name").set_value("brokerul_meu")
    at.text_input(key="w_currency").set_value("eur")
    set_num(at, "w_leverage_cfd", 5.0)
    set_num(at, "w_closeout_level", 50.0)  # procente (misiunea 14, A13-21)
    set_num(at, "w_margin_warning_level", 40.0)  # sub închiderea forțată → refuzat
    click(at, "Creează profilul")
    assert any("avertizarea de marjă" in e.value for e in at.error) and not brokers.exists()
    set_num(at, "w_margin_warning_level", 130.0)
    click(at, "Creează profilul")
    assert (brokers / "brokerul_meu" / "profile.toml").is_file()
    broker = services.load_broker("brokerul_meu", brokers)
    assert broker.account_currency == "EUR"
    res = services.broker.resolve_instrument_config("SAP.DE", broker, kind="cfd")
    assert res.config.margin_closeout_level == 0.5 and res.margin_warning_level == 1.3  # 50% / 130%
    success = "\n".join(s.value for s in at.success)
    assert "brokerul_meu" in success and "Necompletat" in success and "comision" in success.lower()
    assert "brokerul_meu" in next(s for s in at.selectbox if s.label == "Broker").options


def test_feedback_pack_is_shown_before_it_is_saved(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(env["data"].parent)  # feedback/ se scrie în folderul curent
    monkeypatch.delenv("QUANT_RISK_FEEDBACK_DIR", raising=False)  # conftest îl pune; aici se verifică rezerva
    at = run_app()
    assert not [c for c in at.code if "## Versiuni" in c.value]  # Setări / Feedback au și alte blocuri de cod
    click(at, "Generează pachetul de feedback")
    shown = "\n".join(c.value for c in at.code if "## Versiuni" in c.value)
    assert "## Versiuni" in shown and "## Note de la tester" in shown and str(env["data"]) not in shown
    assert not (env["data"].parent / "feedback").exists()  # doar arătat, nesalvat
    click(at, "Salvează în feedback/")
    saved = list((env["data"].parent / "feedback").glob("feedback_*.md"))
    assert len(saved) == 1 and saved[0].read_text(encoding="utf-8").strip() == shown.strip()


# --------------------------------------------------------------------------- #
# Misiunea 7, etapa 1: primii pași, demo, rapid / precis, descărcări, antet
# --------------------------------------------------------------------------- #
def test_demo_from_the_analysis_page_and_reopening_the_wizard_from_settings(env: dict[str, Path]) -> None:
    import demo

    at = run_app()
    assert any("Beta 0.9" in m.value and "badge" in m.value for m in at.markdown)  # st.badge = markdown
    click(at, "Rulează demo-ul")
    body = texts(at)
    assert demo.DEMO_BANNER in body  # banda „date de probă” în pagina „Analiză”
    captions = [c.value for c in at.caption]
    assert "Prag de echilibru" in captions and "Marjă folosită" in captions  # rândul de cifre-cheie
    a = at.session_state["demo_analysis"]
    ev = next(v for k, v, _ in a.summary["key_figures"] if k.startswith("EV net"))
    assert f"**{ev}**" in [m.value for m in at.markdown]  # valoarea întreagă, netăiată
    assert any(b.label == "Descarcă raportul (Markdown)" for b in at.get("download_button"))
    at = run_app()  # o nouă sesiune: asistentul rămâne închis
    assert "Asistentul de broker" not in [s.value for s in at.subheader]
    click(at, "Deschide asistentul de broker")
    assert "Asistentul de broker" in [s.value for s in at.subheader] and not at.tabs


def test_speed_switch_sets_the_number_of_paths(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.set_onboarding_done(store)
    item = services.add_item(store, "SAP.DE", "shares", None, env["prices"]["SAP.DE"] * 1.1,  # type: ignore[index]
                             env["prices"]["SAP.DE"] * 0.93, "", "watch")  # type: ignore[index]
    at = run_app()
    radio = next(r for r in at.radio if r.label == "Precizie")
    assert radio.options[0].startswith("rapid") and "estimare grosieră" in radio.options[0]
    assert radio.value == "rapid"  # prima analiză pornește pe „rapid”
    click(at, "Analizează elementul ales")
    a = at.session_state["analyses"][item.id]
    assert a.result.simulation.config.n_paths == services.SPEED_PATHS["rapid"]
    assert any("Estimare grosieră" in i.value for i in at.info)  # misiunea 14 (A13-15): notă informativă
    assert services.PRECISE_HINT in [i.value for i in at.info]  # „pentru decizii, rulează «precis»”
    radio = next(r for r in at.radio if r.label == "Precizie")
    radio.set_value("precis").run()
    assert not at.exception


# --------------------------------------------------------------------------- #
# Misiunea 7, etapa 2: niciun traceback în interfață, mesaje în limbaj simplu, validarea intrărilor
# --------------------------------------------------------------------------- #
def _no_traceback(at: AppTest) -> None:
    assert not at.exception, [e.value for e in at.exception]
    body = texts(at)
    assert "Traceback" not in body and 'File "' not in body


def _item(env: dict[str, Path], symbol: str, kind: str = "shares") -> Any:
    store = Store(env["data"] / "watchlist.sqlite")
    services.set_onboarding_done(store)
    return services.add_item(store, symbol, kind, None, 120.0, 80.0, "", "watch")


def test_network_down_and_unknown_symbol_give_plain_messages(env: dict[str, Path],
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    import data_manager

    def offline(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise ConnectionError("Failed to establish a new connection: [Errno 11001] getaddrinfo failed")

    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch", offline)
    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch_dividends", offline)
    _item(env, "NETX.DE")
    at = click(run_app(), "Analizează elementul ales")
    _no_traceback(at)
    assert any("Sursa de date nu răspunde" in e.value for e in at.error)

    def missing(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise data_manager.SymbolNotFoundError("not found")

    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch", missing)
    at = click(run_app(), "Analizează elementul ales")
    _no_traceback(at)
    assert any("Nu există date pentru acest simbol" in e.value for e in at.error)


def test_broken_profile_invalid_config_and_unwritable_folder(env: dict[str, Path],
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    brokers = env["data"].parent / "brokers-rupt"
    (brokers / "rupt").mkdir(parents=True)
    (brokers / "rupt" / "profile.toml").write_text('[profile]\nname = "rupt"\n', encoding="utf-8")  # câmpuri lipsă
    monkeypatch.setenv("QUANT_RISK_BROKERS_DIR", str(brokers))
    env["toml"].write_text("[cfd\nspread_pct = = 1\n", encoding="utf-8")  # instrument.toml invalid
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, broker="rupt"))
    _item(env, "SAP.DE")
    at = run_app()
    _no_traceback(at)
    assert "instrument.toml" in texts(at)  # fișierul invalid: notă, aplicația merge mai departe
    at = click(at, "Analizează elementul ales")
    _no_traceback(at)
    assert any("Profilul de broker are o problemă" in e.value for e in at.error)
    services.save_params(store, replace(FAST, broker=""))  # „fără profil” ales explicit
    import pipeline

    def no_write(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise PermissionError(13, "Permission denied", str(env["reports"]))

    monkeypatch.setattr(pipeline, "build_report_html", no_write)
    at = click(run_app(), "Analizează elementul ales")
    _no_traceback(at)
    assert any("nu poate scrie" in e.value for e in at.error), [e.value for e in at.error]


def test_wrong_inputs_get_clear_messages(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    services.set_onboarding_done(store)
    at = run_app()
    at.text_input(key="add_symbol").set_value("SAP.DE")
    set_num(at, "add_entry", 100.0)
    set_num(at, "add_target", 120.0)
    set_num(at, "add_stop", 105.0)  # stop peste intrare la long
    click(at, "Adaugă în listă")
    _no_traceback(at)
    assert any("Stopul" in e.value and "SUB intrare" in e.value for e in at.error), [e.value for e in at.error]
    assert not store.list_items()
    set_num(at, "add_stop", 90.0)
    set_num(at, "add_target", 95.0)  # țintă sub intrare
    click(at, "Adaugă în listă")
    assert any("PESTE intrare" in e.value for e in at.error) and not store.list_items()
    _item(env, "SAP.DE")
    at = run_app()  # misiunea 29 (I2): capitalul se scrie doar în Setări; 0 e refuzat acolo, cu același mesaj
    set_num(at, "p_capital", 0.0)
    click(at, "Salvează parametrii")
    assert any("mai mare decât 0" in e.value for e in at.error)


def test_an_unexpected_error_in_a_page_is_a_message_not_a_traceback(env: dict[str, Path],
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    _item(env, "SAP.DE")

    def boom(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("defect intern")

    monkeypatch.setattr(services, "list_frame", boom)
    at = run_app()
    _no_traceback(at)
    assert any("A apărut o eroare neașteptată" in e.value for e in at.error)
    assert "Analiză" in [t.label for t in at.tabs]  # celelalte pagini merg


# --------------------------------------------------------------------------- #
# Misiunea 7, etapa 3: paginile „Despre și limite” și „Feedback”
# --------------------------------------------------------------------------- #
def test_about_and_feedback_pages(env: dict[str, Path]) -> None:
    import about
    from version import VERSION_TEXT

    at = run_app()
    body = texts(at)
    assert VERSION_TEXT in body and about.NOT_AFFILIATED in body and about.NO_TELEMETRY in body
    assert about.DATA_SOURCE in body
    assert about.LICENSE_TEXT.strip() in [c.value.strip() for c in at.code]  # licența MIT, cuvânt cu cuvânt
    for limit in about.KNOWN_LIMITS:
        assert limit in body, limit
    labels = [c.label for c in at.checkbox]
    assert all(item in labels for item in about.TESTER_CHECKLIST)
    assert any(about.FEEDBACK_CHANNEL in i.value for i in at.info)
    assert any(b.label == "Generează pachetul de feedback" for b in at.button)
    template = "\n".join(c.value for c in at.code if c.language == "markdown")
    assert all(f"- {k}. {text}:" in template for k, text in about.FEEDBACK_TEMPLATE)


# --------------------------------------------------------------------------- #
# Misiunea 12: nota despre probabilitățile mici („Detaliat”: nota; „Simplu”: doar propoziția din „Pe scurt”)
# --------------------------------------------------------------------------- #
def _tail_analysis(env: dict[str, Path], view: str) -> tuple[AppTest, Any]:
    store = Store(env["data"] / "watchlist.sqlite")
    services.set_onboarding_done(store)
    services.save_params(store, replace(FAST, view=view))
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", "shares", None, p * 1.1, p * 0.9, "", "watch")
    at = click(run_app(), "Analizează elementul ales")
    return at, at.session_state["analyses"][item.id]


def test_small_probability_note_in_the_detailed_view(env: dict[str, Path]) -> None:
    import tail_note
    from i18n import t

    at, a = _tail_analysis(env, "detailed")
    tail = tail_note.Assessment.from_dict(a.summary["tail"])
    assert tail, "stopul la −10%: P(stop) în primele bare sub 5%"
    note = f"**{t('tail_note.title')}.** " + " ".join(tail_note.block_sentences(tail))
    assert [i.value for i in at.info].count(note) == 1  # „Detaliat”: nota, o dată
    assert tail_note.plain_sentence(tail) in texts(at)  # și propoziția din „Pe scurt”
    if "levels" in tail.sections:  # trimiterea potrivită: la nota cu cifre sau la fraza fără cifre
        assert tail_note.ref_text(tail.sections["levels"]) in [c.value for c in at.caption]


def test_small_probability_short_mention_in_the_simple_view(env: dict[str, Path]) -> None:
    import tail_note
    from i18n import t

    at, a = _tail_analysis(env, "simple")
    tail = tail_note.Assessment.from_dict(a.summary["tail"])
    assert tail
    assert not any(i.value.startswith(f"**{t('tail_note.title')}.**") for i in at.info)  # fără nota completă
    assert tail_note.plain_sentence(tail) in texts(at)  # doar mențiunea scurtă din „Pe scurt”


def test_about_page_explains_the_calibration_with_its_source(env: dict[str, Path]) -> None:
    import about
    import tail_note

    body = texts(run_app())
    for line in about.CALIBRATION_LINES:
        assert line in body, line
    # misiunea 17 (A13-42): sursa fără calea validation/out/BARIERE.md (fișierul nu e în pachet)
    assert tail_note.source_text() in body and tail_note.SOURCE not in body and "4,6%" in body and "×4,70" in body
