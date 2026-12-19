"""Misiunea 29 în aplicație (AppTest): formularul de niveluri (B1), încercările refuzate (I1) și celelalte fricțiuni
din testul cu utilizator nou, verificate pe paginile reale (date sintetice, fără rețea)."""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import pytest

import repo_layout

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_m74_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app, texts  # noqa: E402
from num_fields import num_value, set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env
first_run = test_m74_app.first_run
DAY = pd.Timestamp("2026-01-02")


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    """„rapid” = traiectoriile testelor (garda de memorie nu depinde de memoria liberă a calculatorului)."""
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def store_at(env: dict[str, Path]) -> Store:
    return Store(env["data"] / "watchlist.sqlite")


def fill(at, prefix: str, symbol: str, entry: float | None, target: float, stop: float) -> None:  # type: ignore[no-untyped-def]
    at.text_input(key=f"{prefix}_symbol").input(symbol)
    at.run()  # ieșirea din câmp: prețul de acum apare, intrarea e precompletată
    if entry is not None:
        set_num(at, f"{prefix}_entry", round(entry, 4))
    set_num(at, f"{prefix}_target", round(target, 2))
    set_num(at, f"{prefix}_stop", round(stop, 2))


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_list_form_shows_the_price_now_and_prefills_the_market_entry(env: dict[str, Path],
                                                                        monkeypatch: pytest.MonkeyPatch,
                                                                        lang: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    with i18n.using(lang):
        assert t("app.levels.price_wait") in texts(at)
        at.text_input(key="add_symbol").input("SAP.DE")
        at.run()
        prefix = str(t("app.levels.price_now", price=p, u="", date=DAY)).split("**")[0]
        assert any(i18n.num(p, ",.2f") in m.value and m.value.startswith(prefix) for m in at.markdown)
        assert num_value(at, "add_entry") == pytest.approx(round(p, 4))
        assert at.radio(key="add_mode").value == "market"
        assert t("app.levels.long_only") in texts(at)


def test_an_entry_far_above_the_price_asks_and_saves_nothing_until_the_choice(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    fill(at, "add", "SAP.DE", p * 1.089, p * 1.25, p * 0.9)
    click(at, t("app.page_list.adauga_in_lista"))
    question = [w.value for w in at.warning if "%" in w.value]
    assert question and "8,9%" in question[0]
    assert not store_at(env).list_items()  # nimic salvat înainte de alegere
    labels = [b.label for b in at.button]
    assert t("app.levels.choice.market", price=p) in labels
    assert not any(lb.startswith(t("app.levels.choice.limit", entry=1.0).split("1")[0]) for lb in labels)
    assert t("app.levels.choice.no_limit") in texts(at)
    click(at, t("app.levels.choice.market", price=p))
    (item,) = store_at(env).list_items()
    assert item.entry is None and item.entry_mode == "market"
    assert not at.error


def test_an_entry_below_the_price_can_be_kept_as_a_limit_order(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    fill(at, "add", "SAP.DE", p * 0.95, p * 1.2, p * 0.9)
    click(at, t("app.page_list.adauga_in_lista"))
    click(at, t("app.levels.choice.limit", entry=round(p * 0.95, 4)))
    (item,) = store_at(env).list_items()
    assert item.entry_mode == "limit" and item.entry == pytest.approx(round(p * 0.95, 4))


def test_a_limit_order_above_the_price_is_refused_in_plain_words(env: dict[str, Path]) -> None:
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    at.text_input(key="add_symbol").input("SAP.DE")
    at.run()
    at.radio(key="add_mode").set_value("limit")
    set_num(at, "add_entry", round(p * 1.05, 2))
    set_num(at, "add_target", round(p * 1.2, 2))
    set_num(at, "add_stop", round(p * 0.9, 2))
    click(at, t("app.page_list.adauga_in_lista"))
    assert any("--" not in e.value and i18n.num(round(p * 1.05, 2), ",.2f") in e.value for e in at.error)
    assert not store_at(env).list_items()


@pytest.mark.slow
def test_a_limit_item_is_analysed_as_a_limit_order_from_the_list(env: dict[str, Path]) -> None:
    """Modul păstrat pe element: „Analizează” din Listă (fără nicio alegere în „Analiză”) pornește de la limită."""
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    store = store_at(env)
    services.add_item(store, "SAP.DE", "shares", round(p * 0.95, 2), round(p * 1.2, 2), round(p * 0.9, 2), "", "now",
                      entry_mode="limit")
    at = click(run_app(), t("app.page_list.analizeaza"))
    a = next(iter(at.session_state["analyses"].values()))
    assert a.result.start.mode == "limit" and a.result.start.price == pytest.approx(round(p * 0.95, 2))


def test_a_refused_analysis_after_adding_is_removed_from_the_list(first_run: dict[str, Path],
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """I1: analiza din asistent refuzată după adăugare (aici: o eroare a motorului) nu lasă elementul în listă."""
    import wizard

    store = Store(first_run["home"] / "watchlist.sqlite")
    services.save_params(store, FAST.__class__(**{**FAST.to_dict(), "models": tuple(FAST.models), "broker": "example"}))
    test_streamlit_app.use_example_brokers({"data": first_run["home"]}, monkeypatch)
    services.save_wizard_state(store, wizard.WizardState(step="done", choice="other", profile="example",
                                                         currency="EUR"))

    def refused(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise ValueError("refuzat în test")

    monkeypatch.setattr(services, "analyze_item", refused)
    p = first_run["prices"]["SAP.DE"]  # type: ignore[index]
    at = run_app()
    fill(at, "wz_f", "SAP.DE", None, p * 1.2, p * 0.9)
    click(at, t("app.wizard_done.adauga_si_analizeaza"))
    assert any("refuzat în test" in e.value for e in at.error)
    assert not store.list_items()


# --------------------------------------------------------------------------- #
# E2 — „Început rapid”; E3 — contul în altă monedă, spus de la început
# --------------------------------------------------------------------------- #
def quick_store(first_run: dict[str, Path]) -> Store:
    return Store(first_run["home"] / "watchlist.sqlite")


@repo_layout.needs_preset  # misiunea 33: „Început rapid” cu pragurile XTB; varianta generică: test_m32_public
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_first_screen_is_quick_start_with_the_defaults_marked(first_run: dict[str, Path],
                                                                   monkeypatch: pytest.MonkeyPatch,
                                                                   lang: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    at = run_app()
    assert not at.tabs
    with i18n.using(lang):
        labels = [b.label for b in at.button]
        assert t("app.wizard_quick.go") in labels and t("app.wizard_quick.full") in labels
        body = texts(at)
        assert t("app.wizard_currency.eur_only") in body  # E3: înainte de orice „Continuă”
        assert str(t("broker.origin_labels.generic")) in body and "100" in body and "50" in body
        # misiunea 30 (B6): pragurile XTB văzute în xStation (din presetul XTB), nu cele generice
        call = services.preset_margin_levels("xtb").margin_call_level
        assert "Margin Call" in body and f"{call * 100:.0f}" in body and "xStation" in body
        assert not [n for n in at.text_input if n.key in ("wz_q_warn", "wz_q_close")]
        assert at.radio(key="wz_q_cur").value == "EUR"


def test_a_non_eur_currency_is_flagged_at_once_and_offers_the_demo(first_run: dict[str, Path]) -> None:
    at = run_app()
    at.radio(key="wz_q_cur").set_value("RON").run()
    assert any("RON" in e.value for e in at.error)
    labels = [b.label for b in at.button]
    assert t("app.wizard_quick.go") not in labels and t("app.wizard_currency.continua_cu_demo") in labels
    click(at, t("app.wizard_currency.continua_cu_demo"))
    import wizard

    ws = wizard.load_state(quick_store(first_run))
    assert ws.choice == "demo" and ws.currency == "RON"


@repo_layout.needs_preset  # misiunea 33: profilul XTB din preset; varianta generică: test_m32_public
def test_quick_start_reaches_the_same_valid_state_without_confirming_anything(first_run: dict[str, Path]) -> None:
    import wizard

    at = run_app()
    set_num(at, "wz_q_capital", 20000.0)
    click(at, t("app.wizard_quick.go"))
    store = quick_store(first_run)
    ws = wizard.load_state(store)
    assert (ws.choice, ws.profile, ws.currency, ws.data_source, ws.step) == ("xtb", "xtb", "EUR", "preset", "done")
    params, _ = services.load_params(store)
    assert params.broker == "xtb" and params.capital == 20000.0
    assert (params.margin_warning_generic, params.margin_closeout_generic) == (1.0, 0.5)
    assert params.turnover_mode is None  # rulajul: neîntrebat = implicit, marcat în raport
    assert not (first_run["brokers"] / "xtb" / "platform.toml").exists()  # nimic „confirmat în platformă”
    assert any(b.label == t("app.wizard_done.adauga_si_analizeaza") for b in at.button)
    assert t("app.wizard_done.demo_button") in [b.label for b in at.button]  # C10: demo-ul doar la cerere


@pytest.mark.slow
def test_quick_start_first_analysis_is_shown_in_the_wizard_with_generic_provenance(first_run: dict[str, Path]) -> None:
    """Prima analiză după „Început rapid”, CFD: rezultatul în asistent (fără clic pe un tab), pragurile de marjă cu
    proveniența pragurilor XTB văzute în xStation (misiunea 30, B6; înainte „implicit generic — verifică la broker”) —
    nu „confirmat în platformă”. Fără presetul XTB (exportul public, misiunea 51): profilul neutru, pragurile generice."""
    at = run_app()
    click(at, t("app.wizard_quick.go"))
    p = first_run["prices"]["SAP.DE"]  # type: ignore[index]
    at.selectbox(key="wz_f_kind").set_value("cfd")
    fill(at, "wz_f", "SAP.DE", None, p * 1.12, p * 0.94)
    click(at, t("app.wizard_done.adauga_si_analizeaza"))
    assert not at.tabs and any("SAP.DE" in s.value for s in at.success)
    a = next(iter(at.session_state["analyses"].values()))
    rows = {f.field or f.label: f for f in a.result.cost_sources.provenance}
    origins = {f.origin for f in a.result.cost_sources.provenance}
    html = Path(a.result.html_path).read_text(encoding="utf-8")
    if repo_layout.has_preset():
        assert "xstation" in origins and "platforma" not in origins
        # Margin Call din presetul XTB, nu avertizarea generică
        assert a.result.cost_sources.margin_warning_level == services.preset_margin_levels("xtb").margin_call_level
        assert str(t("broker.origin_labels.xstation")) in html
    else:
        assert "generic" in origins and not origins & {"xstation", "platforma"}
        generic = services.load_params(quick_store(first_run))[0].margin_warning_generic
        assert a.result.cost_sources.margin_warning_level == generic == 1.0
        assert str(t("broker.origin_labels.generic")) in html and str(t("broker.origin_labels.xstation")) not in html
    assert rows  # proveniența există
    (item,) = quick_store(first_run).list_items()
    assert item.entry_mode == "market"
    click(at, t("app.wizard_done.deschide_aplicatia"))
    assert at.tabs


def test_settings_have_the_generic_margin_levels(env: dict[str, Path]) -> None:
    at = run_app()
    assert num_value(at, "p_margin_warn") == 100.0
    assert num_value(at, "p_margin_close") == 50.0
    set_num(at, "p_margin_warn", 90.0)
    set_num(at, "p_margin_close", 40.0)
    click(at, t("app.page_settings.salveaza_parametrii"))
    params, _ = services.load_params(store_at(env))
    assert (params.margin_warning_generic, params.margin_closeout_generic) == (0.9, 0.4)


def test_generic_levels_never_replace_confirmed_ones() -> None:
    """Pragurile generice doar în lipsa celor confirmate / din profil; linia de comandă (fără ``generic``) neschimbată."""
    import broker

    prof = broker.load_broker("example", Path(__file__).resolve().parents[1] / "brokers")
    plain = broker.resolve_instrument_config("SAP.DE", prof, kind="cfd")
    generic = broker.resolve_instrument_config("SAP.DE", prof, kind="cfd",
                                               generic={"margin_warning_level": 1.0, "margin_closeout_level": 0.5})
    assert plain.config == generic.config  # aceeași configurație de execuție (0,5 = valoarea generică de dinainte)
    assert plain.margin_warning_level is None and generic.margin_warning_level == 1.0


def test_the_eur_only_sentence_is_the_requested_one_and_in_the_readme_file() -> None:
    """E3: textul cerut, pe ecranul monedei (ambele variante ale asistentului) și în CITESTE_ma.txt."""
    root = Path(__file__).resolve().parents[1]
    ro = "Deocamdată calculele reale merg doar cu cont în EUR; în alte monede poți rula demo-ul."
    assert i18n.template("app.wizard_currency.eur_only", "ro") == ro
    text = (root / "CITESTE_ma.txt").read_text(encoding="utf-8-sig")
    assert ro in text and i18n.template("app.wizard_currency.eur_only", "en") in text


def test_the_full_setup_currency_step_says_eur_only_before_continue(first_run: dict[str, Path]) -> None:
    at = click(test_m74_app.full_setup(run_app()), "Aleg: XTB")
    assert t("app.wizard_currency.eur_only") in [c.value for c in at.caption]
    assert not at.error  # EUR preselectat: nimic blocat


# --------------------------------------------------------------------------- #
# E5 — scurtăturile legate de instalare (două instalări simulate, foldere temporare)
# --------------------------------------------------------------------------- #
WINDOWS = pytest.mark.skipif(os.name != "nt", reason="scurtăturile .lnk sunt doar pe Windows")


def two_installs(tmp_path: Path):  # type: ignore[no-untyped-def]
    import shortcuts
    from test_m25_aspect import fake_program, target_of

    old = target_of(fake_program(tmp_path / "quant_risk_0.9.5"))
    new = target_of(fake_program(tmp_path / "quant_risk_0.9.6 nou"))
    where = shortcuts.Folders(tmp_path / "Desktop", tmp_path / "Start" / "Programs")
    return shortcuts, old, new, where


@WINDOWS
def test_a_shortcut_belongs_to_its_own_installation_only(tmp_path: Path) -> None:
    shortcuts, old, new, where = two_installs(tmp_path)
    shortcuts.create(old, where)
    for info in shortcuts.read(list(where.links().values())):
        assert shortcuts.belongs_to(info, old) and not shortcuts.belongs_to(info, new)
        assert shortcuts.is_ours(info)  # tot o scurtătură quant_risk
        assert shortcuts.install_folder(info) == f"{tmp_path.name}\\quant_risk_0.9.5"  # părintele + instalarea


@WINDOWS
def test_create_never_redirects_another_installation_and_remove_keeps_it(tmp_path: Path) -> None:
    shortcuts, old, new, where = two_installs(tmp_path)
    shortcuts.create(old, where)
    states = shortcuts.status(where, new)
    other = f"{tmp_path.name}\\quant_risk_0.9.5"
    assert {k: (s.state, s.folder) for k, s in states.items()} == {"desktop": ("other", other),
                                                                  "start": ("other", other)}
    result = shortcuts.create(new, where)
    assert sorted(result.other) == sorted(where.links().values())
    assert sorted(p.name for p in result.created) == ["quant_risk (2).lnk", "quant_risk (2).lnk"]
    for info in shortcuts.read(list(where.links().values())):  # „quant_risk” duce tot la instalarea veche
        assert shortcuts.belongs_to(info, old)
    assert {s.state for s in shortcuts.status(where, new).values()} == {"this"}
    again = shortcuts.create(new, where)  # a doua oară: același nume alternativ, nu „(3)”
    assert sorted(p.name for p in again.created) == ["quant_risk (2).lnk", "quant_risk (2).lnk"]
    gone = shortcuts.remove(where, new)  # „Elimină” din instalarea nouă: doar ale ei
    assert sorted(p.name for p in gone.removed) == ["quant_risk (2).lnk", "quant_risk (2).lnk"]
    assert sorted(gone.other) == sorted(where.links().values()) and all(p.exists() for p in where.links().values())
    assert shortcuts.remove(where, new).removed == []


@WINDOWS
def test_replacing_the_other_installation_needs_the_explicit_choice(tmp_path: Path) -> None:
    shortcuts, old, new, where = two_installs(tmp_path)
    shortcuts.create(old, where)
    result = shortcuts.create(new, where, replace_other=True)
    assert sorted(result.created) == sorted(where.links().values()) and not result.other
    for info in shortcuts.read(list(where.links().values())):
        assert shortcuts.belongs_to(info, new)
    gone = shortcuts.remove(where, old)  # instalarea veche nu mai are nimic de scos
    assert gone.removed == [] and sorted(gone.other) == sorted(where.links().values())


@WINDOWS
def test_the_old_start_aici_shortcut_of_another_installation_stays(tmp_path: Path) -> None:
    shortcuts, old, new, where = two_installs(tmp_path)
    where.desktop.mkdir(parents=True)
    legacy = shortcuts.Target(old.workdir / "START_AICI.bat", old.workdir / "x", old.workdir, old.icon)
    shortcuts._write([(where.legacy(), legacy)])
    result = shortcuts.create(new, where)
    assert where.legacy().exists() and where.legacy() in result.other and not result.removed
    assert shortcuts.create(old, where).removed == [where.legacy()]  # a ei: scoasă, ca înainte


@WINDOWS
def test_settings_say_the_name_belongs_to_another_installation(env: dict[str, Path], tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    import shortcuts
    from test_m25_aspect import fake_program, target_of

    old = target_of(fake_program(tmp_path / "quant_risk_0.9.5"))
    app = fake_program(tmp_path / "pachet nou")
    monkeypatch.setenv(services.LAUNCHER_ENV, str(app / "START_AICI.bat"))
    monkeypatch.setattr(shortcuts, "launch_target", lambda a=app: target_of(app))
    where = shortcuts.folders()  # folderele temporare din conftest.py (niciodată Desktop-ul real)
    shortcuts.create(old, where)
    at = run_app()
    assert any("altă instalare (" in c.value and "quant_risk_0.9.5)" in c.value for c in at.caption)
    assert at.checkbox(key="set_lnk_replace_other").value is False
    click(at, t("app.shortcuts.create"))
    assert any("quant_risk (2)" in w.value and "quant_risk_0.9.5" in w.value for w in at.warning)
    for info in shortcuts.read(list(where.links().values())):
        assert shortcuts.belongs_to(info, old)  # neatinsă
