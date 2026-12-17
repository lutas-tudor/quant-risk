"""Misiunea 35, E5 (A1 din auditul M34): după editarea nivelurilor / tipului în „Listă” sau a capitalului în „Setări”,
„Analiză” arăta analiza VECHE, fără niciun semn. Acum fiecare analiză păstrează amprenta parametrilor care schimbă
cifrele (``services.analysis_fingerprint``); dacă parametrii de acum diferă, în locul rezultatului apare „Parametrii
s-au schimbat după această analiză. Rulează din nou.” Afișarea (Simplu / Detaliat) nu contează.

AppTest pe date sintetice, 300 de traiectorii, fără rețea."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import services  # noqa: E402
import simulation  # noqa: E402
import test_streamlit_app  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app, settle  # noqa: E402
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env
BANNER = "Parametrii s-au schimbat după această analiză. Rulează din nou."


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setitem(services.SPEED_PATHS, "precis", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def _setup(env: dict[str, Path]):  # type: ignore[no-untyped-def]
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    return store, services.add_item(store, "SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now"), p


def _banner(at) -> bool:  # type: ignore[no-untyped-def]
    return any(BANNER in w.value for w in at.warning)


def _shown(at, item_id: int) -> bool:  # type: ignore[no-untyped-def]
    """Rezultatul e afișat: comutatorul „Simplu / Detaliat” al analizei elementului."""
    return any(str(w.key or "").startswith(f"view_mode_{item_id}_") for w in at.button_group)


def _analyze(at):  # type: ignore[no-untyped-def]
    at.button(key="analysis_run").click().run()
    settle(at)
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_editing_the_levels_in_the_list_hides_the_old_analysis(env: dict[str, Path]) -> None:
    store, item, p = _setup(env)
    at = _analyze(run_app())
    assert _shown(at, item.id) and not _banner(at)
    store.update_item(item.id, target=round(p * 1.3, 2))  # ce scrie „Salvează modificările” din „Listă”
    at.run()
    assert _banner(at) and not _shown(at, item.id)
    _analyze(at)  # rulată din nou: rezultatul nou, fără banner
    assert _shown(at, item.id) and not _banner(at)


def test_changing_the_type_in_the_list_hides_the_old_analysis(env: dict[str, Path]) -> None:
    store, item, _ = _setup(env)
    at = _analyze(run_app())
    store.update_item(item.id, instrument_kind="etf")
    at.run()
    assert _banner(at) and not _shown(at, item.id)


def test_changing_the_capital_in_settings_hides_the_old_analysis(env: dict[str, Path]) -> None:
    _, item, _ = _setup(env)
    at = _analyze(run_app())
    set_num(at, "p_capital", 5000.0)
    click(at, "Salvează parametrii")
    assert _banner(at) and not _shown(at, item.id)


def test_the_view_switch_and_a_plain_rerun_keep_the_result(env: dict[str, Path]) -> None:
    _, item, _ = _setup(env)
    at = _analyze(run_app())
    at.run()
    assert _shown(at, item.id) and not _banner(at)
    toggle = next(w for w in at.button_group if str(w.key or "").startswith(f"view_mode_{item.id}_"))
    toggle.set_value("detailed" if toggle.value == "simple" else "simple").run()
    assert _shown(at, item.id) and not _banner(at)


def test_an_analysis_started_from_the_list_is_current_on_the_analysis_page(env: dict[str, Path]) -> None:
    _, item, _ = _setup(env)
    at = run_app()
    at.button(key="list_analyze").click()
    at.run()
    settle(at)
    assert item.id in at.session_state["analyses"]
    assert _shown(at, item.id) and not _banner(at)


# --------------------------------------------------------------------------- #
# amprenta, fără interfață: ce o schimbă și ce nu
# --------------------------------------------------------------------------- #
def test_the_fingerprint_follows_the_figures_not_the_display(tmp_path: Path) -> None:
    from dataclasses import fields, replace

    import i18n
    from instrument import InstrumentConfig
    from services import AnalysisParams
    from store import WatchItem

    item = WatchItem(1, "SAP.DE", "shares", None, 240.0, 188.0, "teza", "now", "2026-11-01", "2026-11-01",
                     entry_mode="market")
    params = replace(FAST, capital=10_000.0)
    fp = services.analysis_fingerprint
    base = fp(item, params)
    with i18n.using("en"):
        assert fp(item, params) == base  # fără limbă
    for change in (dict(view="simple"), dict(display_currency="instrument"), dict(prompt_lang="en"),
                   dict(journal=False), dict(reports_dir="x")):
        assert fp(item, replace(params, **change)) == base, change
    assert fp(replace(item, thesis="alta", status="watch", last_report_path="r.html"), params) == base
    assert fp(item, replace(params, turnover_mode="no")) == fp(item, replace(params, turnover_mode=None))
    for change in (dict(capital=5000.0), dict(risk_fraction=0.02), dict(n_paths=400), dict(broker="example"),
                   dict(horizons="6m,1y"), dict(turnover_mode="yes"), dict(margin_closeout_generic=0.3)):
        assert fp(item, replace(params, **change)) != base, change
    for change in (dict(target=250.0), dict(stop=180.0), dict(instrument_kind="etf"), dict(entry=200.0)):
        assert fp(replace(item, **change), params) != base, change
    # valorile scrise în pagina „Analiză” nu intră (Streamlit le golește la schimbarea elementului: revizuirea M35)
    assert fp(item, params, {"spread_pct": 0.004, services.FX_RATE_KEY: 0.9}) == base
    limit_item = replace(item, entry=200.0, entry_mode="market")
    assert fp(limit_item, params, {services.MODE_KEY: "limit"}) != fp(limit_item, params)  # modul de intrare: da
    assert fp(item, params, {services.ORIGINS_KEY: {"spread_pct": "x"}}) == base  # doar textul sursei
    assert fp(item, params, instrument_cfg=InstrumentConfig("shares", commission_fixed_eur=1.0)) != base
    assert fp(item, params, stamp=(("platform.toml", 1, 2),)) != base
    assert services.FINGERPRINT_IGNORED_PARAMS <= {f.name for f in fields(AnalysisParams)}
    assert services.FINGERPRINT_IGNORED_ITEM <= {f.name for f in fields(WatchItem)}


def test_a_broker_file_change_marks_the_analysis_outdated(tmp_path: Path) -> None:
    import shutil

    root = Path(__file__).resolve().parents[1]
    brokers = tmp_path / "brokers"
    shutil.copytree(root / "brokers" / "example", brokers / "example")
    paths = services.AppPaths(data_dir=tmp_path / "data", brokers_dir=brokers)
    before = services.broker_stamp(paths, "example")
    assert before and services.broker_stamp(paths, None) == ()
    (brokers / "example" / "platform.toml").write_text("[confirmed]\n", encoding="utf-8")  # o confirmare din asistent
    assert services.broker_stamp(paths, "example") != before
