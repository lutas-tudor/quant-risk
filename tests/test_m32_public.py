"""Misiunea 32 (B1) — versiunea fără presetul XTB (exportul public): „Început rapid” pe profilul neutru „generic”
(doar moneda contului), pragurile de marjă generice și configurabile, costurile introduse manual, raportul cu
etichetele „implicit generic — verifică la broker”, fără trimiteri la presetul lipsă și fără căi de fișiere."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import i18n
import sanitize
import wizard
from i18n import t


def test_the_wizard_always_starts_with_the_quick_start(monkeypatch: pytest.MonkeyPatch) -> None:
    from repo_layout import has_preset

    ws = wizard.initial_state()
    assert ws.quick and ws.step == "quick" and ws.flow == wizard.QUICK_FLOW
    assert wizard.quick_profile() == (wizard.XTB_PROFILE if has_preset() else wizard.GENERIC_PROFILE)
    monkeypatch.setenv("QUANT_RISK_PRESETS", "off")
    assert wizard.initial_state().quick and wizard.quick_profile() == wizard.GENERIC_PROFILE


st = pytest.importorskip("streamlit")

import services  # noqa: E402
import simulation  # noqa: E402
import test_m74_app  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app, texts  # noqa: E402
from num_fields import num_value, set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

first_run = test_m74_app.first_run


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


MANUAL_CFD = """[cfd]
spread_pct = 0.0021
financing_daily_rate = 0.00012
leverage = 5.0
"""


def test_quick_start_without_the_preset_runs_on_the_generic_profile(first_run: dict[str, Path],
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_PRESETS", "off")
    at = run_app()
    body = texts(at)
    with i18n.using("ro"):
        assert t("app.wizard_quick.intro_generic") in body and "XTB România" not in body
    # pragurile de marjă: configurabile (implicit 100% / 50%), cu „Unde găsesc asta?”
    assert num_value(at, "wz_q_warn") == 100.0 and num_value(at, "wz_q_close") == 50.0
    set_num(at, "wz_q_warn", 90.0)
    set_num(at, "wz_q_close", 40.0)
    set_num(at, "wz_q_capital", 10_000.0)
    click(at, t("app.wizard_quick.go"))
    assert not [e.value for e in at.error]
    home = first_run["home"]
    profile = services.load_broker(wizard.GENERIC_PROFILE, first_run["brokers"])
    assert profile.account_currency == "EUR" and profile.preset is None and not profile.instruments
    params = services.load_params(Store(home / "watchlist.sqlite"))[0]
    assert params.broker == wizard.GENERIC_PROFILE and params.capital == 10_000.0
    assert (params.margin_warning_generic, params.margin_closeout_generic) == (0.9, 0.4)
    # costurile introduse manual (Setări → Costuri per tip de instrument = instrument.toml)
    (home / "instrument.toml").write_text(MANUAL_CFD, encoding="utf-8")
    price = first_run["prices"]["SAP.DE"]  # type: ignore[index]
    at.text_input(key="wz_f_symbol").set_value("SAP.DE")
    at.selectbox(key="wz_f_kind").set_value("cfd")
    set_num(at, "wz_f_target", round(price * 1.12, 2))
    set_num(at, "wz_f_stop", round(price * 0.94, 2))
    click(at, t("app.wizard_done.adauga_si_analizeaza"))
    assert not at.exception and not [e.value for e in at.error]
    a = next(iter(at.session_state["analyses"].values()))
    res = a.result
    cfg = res.cost_sources.config
    assert (cfg.spread_pct, cfg.financing_daily_rate, cfg.leverage) == (0.0021, 0.00012, 5.0)
    assert cfg.margin_closeout_level == 0.4  # pragul generic ales în „Început rapid”
    with i18n.using("ro"):
        generic = t("broker.origin_labels.generic")
        manual = t("broker.origin_labels.manual")
        rows = {f.label: f for f in res.cost_sources.provenance}
        assert rows["Spread"].origin_label == manual
        assert [f for f in res.cost_sources.provenance if f.origin == "generic"]
        assert all(f.origin_label == generic for f in res.cost_sources.provenance if f.origin == "generic")
    html = Path(a.html_path).read_text(encoding="utf-8")
    prompt = Path(services.run_files(res)[1]).read_text(encoding="utf-8")
    for text in (html, prompt, "\n".join(res.notices)):
        assert "implicit generic — verifică la broker" in text or text is not html
        assert "preset_ro" not in text and "symbol_map" not in text and "instruments.csv" not in text
        assert not sanitize.PATH_RE.search(text), sanitize.PATH_RE.search(text)
    words = re.sub(r"data:image/[^\"')]+", "", html)  # fără imaginile base64 (litere întâmplătoare)
    assert "implicit generic — verifică la broker" in html and not re.search(r"XTB", words)


def test_quick_start_with_a_non_eur_account_still_leads_to_the_demo(first_run: dict[str, Path],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_PRESETS", "off")
    at = run_app()
    at.radio(key="wz_q_cur").set_value("RON").run()
    assert any("RON" in e.value for e in at.error) and not any(b.key == "wz_q_go" for b in at.button)
    assert any(b.key == "wz_q_demo" for b in at.button)
    assert not (first_run["brokers"] / wizard.GENERIC_PROFILE).exists()
