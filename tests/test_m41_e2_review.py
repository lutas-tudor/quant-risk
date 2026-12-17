"""Misiunea 41 (E2, revizuirea): (1) limba unei analize în fundal = limba de la CLIC — aplicația ține limba într-o
variabilă a procesului (``i18n.set_language``), pe care o schimbare de limbă în timpul analizei o muta sub firul
analizei (texte amestecate, ``lang`` = limba nouă, fără bandă); (2) în asistent, o rerulare eșuată din bandă rămânea
fără mesaj (``st.rerun`` îl ștergea) și fără „Deschide aplicația”; (3) indicatorul demo-ului rămânea setat; (4) în
detaliul proveniențelor, sursa veche în română apare exact ca înainte (rapoartele românești neschimbate).
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

import broker
import i18n
import jobs
from test_m41_e2_profile import _profile

ROOT = Path(__file__).resolve().parents[1]


def test_a_background_job_keeps_the_language_of_the_click() -> None:
    before = i18n.current()
    go = threading.Event()

    def work(job: jobs.Job) -> tuple[str, str]:
        first = i18n.current()
        go.wait(10)
        return first, i18n.current()

    try:
        i18n.set_language("ro")
        job = jobs.Job("analysis", "x").start(work)
        i18n.set_language("en")  # ce face comutatorul de limbă în timpul analizei
        go.set()
        job._done.wait(10)
        assert job.result == ("ro", "ro")
    finally:
        i18n.set_language(before)


@pytest.mark.parametrize("lang, expected", [
    ("ro", "platform.toml — confirmat de utilizator în contul propriu (asistentul de broker), 28.10.2026"),
    ("en", "platform.toml — confirmed by the user in their own account (the broker wizard), 2026-10-28")])
@pytest.mark.parametrize("written", ["confirmat de utilizator în contul propriu (asistentul de broker)",
                                     "app:account_wizard"])
def test_the_provenance_detail_keeps_the_old_wording(tmp_path: Path, lang: str, expected: str, written: str) -> None:
    brokers = _profile(tmp_path, written)
    with i18n.using(lang):
        assert str(broker.load_broker("demo_b", brokers).platform.describe()) == expected


def test_the_demo_again_flag_is_consumed_before_the_condition() -> None:
    """Cu „Doar demo” (fără profil), ``not profile_name`` scurtcircuita ``pop``: indicatorul rămânea și pornea mai
    târziu, singur, demo-ul unui profil (comportamentul scos în misiunea 29, C10)."""
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    body = src[src.index("def wizard_done("):]
    body = body[:body.index("\ndef ", 10)]
    pop = body.index('st.session_state.pop("wz_demo_again", False)')
    cond = body.index('if key not in st.session_state and')
    assert pop < cond


streamlit = pytest.importorskip("streamlit")
import services  # noqa: E402
import simulation  # noqa: E402
import test_m74_app  # noqa: E402
from i18n import t  # noqa: E402
from services import ItemFailure  # noqa: E402
from test_m29_app import fill  # noqa: E402
from test_streamlit_app import FAST, click, run_app  # noqa: E402

first_run = test_m74_app.first_run


@pytest.mark.slow
def test_a_failed_rerun_from_the_wizard_band_is_shown_and_the_wizard_can_be_left(
        first_run: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    at = run_app()
    click(at, t("app.wizard_quick.go"))
    p = first_run["prices"]["SAP.DE"]  # type: ignore[index]
    fill(at, "wz_f", "SAP.DE", None, p * 1.12, p * 0.94)
    click(at, t("app.wizard_done.adauga_si_analizeaza"))
    assert at.session_state["analyses"]
    at.session_state["ui_lang"] = "en"
    at.run()

    def fails(store, items, *a, **k):  # type: ignore[no-untyped-def]
        return [ItemFailure(items[0], "no network")]

    monkeypatch.setattr(services, "analyze_many", fails)
    at.button(key="lang_rerun_wz_first").click().run()
    assert any("no network" in e.value for e in at.error), [e.value for e in at.error]
    with i18n.using("en"):
        assert any(b.label == t("app.wizard_done.deschide_aplicatia") for b in at.button)
