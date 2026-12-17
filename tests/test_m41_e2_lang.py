"""Misiunea 41 (E2, F1): după schimbarea limbii, analiza ținută în sesiune rămânea în limba rulării („Pe scurt”, A1…An,
cardurile, raportul din pagină), amestecată cu etichetele în limba nouă, fără niciun semn.

Acum fiecare rezultat ține limba în care a fost făcut (``ItemAnalysis.lang``, ``CompareResult.lang``); în altă limbă,
în locul rezultatului apare banda „Rezultatul e în română. Rulează din nou ca să-l vezi în engleză.” cu un buton care
rulează aceeași analiză (aceiași parametri, aceeași sămânță → aceleași cifre). Același mecanism ca „Rezultatul e vechi”
(misiunea 35); amprenta parametrilor rămâne fără limbă. AppTest pe date sintetice, 300 de traiectorii, fără rețea.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app, settle  # noqa: E402

env = test_streamlit_app.env


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch, env: dict[str, Path]) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setitem(services.SPEED_PATHS, "precis", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)  # limba din fișier, schimbată din Setări (ca în aplicație)
    i18n.save_language("ro", env["data"])


def _setup(env: dict[str, Path]):  # type: ignore[no-untyped-def]
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, FAST)
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    return store, services.add_item(store, "SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now")


def _band(lang: str, run: str, now: str) -> str:
    with i18n.using(lang):
        return str(t("app.lang_band", run=t(f"app.lang_in.{run}"), now=t(f"app.lang_in.{now}")))


def _shown(at, item_id: int) -> bool:  # type: ignore[no-untyped-def]
    return any(str(w.key or "").startswith(f"view_mode_{item_id}_") for w in at.button_group)


def _figures(a) -> list[tuple]:  # type: ignore[no-untyped-def]
    return [(m, h, s.median, s.prob_loss, s.var) for m, r in a.result.simulation.models.items()
            for h, s in r.horizons.items()]


def _switch(at, frm: str, to: str):  # type: ignore[no-untyped-def]
    at.selectbox(key=f"set_ui_lang_{frm}").set_value(to)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_the_band_replaces_the_result_in_another_language_and_reruns_it(env: dict[str, Path]) -> None:
    _, item = _setup(env)
    at = run_app()
    at.button(key="analysis_run").click().run()
    settle(at)
    first = at.session_state["analyses"][item.id]
    assert first.lang == "ro" and _shown(at, item.id)
    _switch(at, "ro", "en")
    band = _band("en", "ro", "en")
    assert any(band in w.value for w in at.warning), [w.value for w in at.warning]
    assert not _shown(at, item.id)  # rezultatul în română nu mai e amestecat cu pagina engleză
    at.button(key=f"lang_rerun_{item.id}").click().run()
    settle(at)
    again = at.session_state["analyses"][item.id]
    assert again.lang == "en" and _shown(at, item.id)
    assert not any(band in w.value for w in at.warning)
    assert _figures(again) == _figures(first)  # aceeași analiză: aceleași cifre
    _switch(at, "en", "ro")  # și înapoi
    assert any(_band("ro", "en", "ro") in w.value for w in at.warning)


def test_the_batch_table_marks_another_language(env: dict[str, Path]) -> None:
    _setup(env)
    at = run_app()
    at.button(key="analysis_run_now").click().run()
    settle(at)
    _switch(at, "ro", "en")
    with i18n.using("en"):
        marker = str(t("app.page_analysis.batch_outdated_lang", run=t("app.lang_in.ro")))
    frames = [d.value for d in at.dataframe]
    assert any(marker in str(v) for f in frames for v in f.astype(str).to_numpy().ravel()), frames


def test_the_demo_in_another_language_shows_the_band(env: dict[str, Path]) -> None:
    at = run_app()
    at.button(key="demo_run").click().run()
    settle(at)
    assert at.session_state["demo_analysis"].lang == "ro"
    _switch(at, "ro", "en")
    assert any(_band("en", "ro", "en") in w.value for w in at.warning)
    assert not any(str(w.key or "").startswith("view_mode_") for w in at.button_group)
    assert at.button(key="lang_rerun_demo") is not None


def test_compare_in_another_language_shows_the_band(env: dict[str, Path]) -> None:
    _setup(env)
    at = run_app()
    click(at, "Compară")
    settle(at)
    assert at.session_state["compare"].lang == "ro"
    _switch(at, "ro", "en")
    assert any(_band("en", "ro", "en") in w.value for w in at.warning)
    at.button(key="lang_rerun_compare").click().run()
    settle(at)
    assert at.session_state["compare"].lang == "en"
    # verificarea reparațiilor E2: banda veche nu rămâne deasupra rezultatului nou
    assert not any(_band("en", "ro", "en") in w.value for w in at.warning)


def test_the_fingerprint_still_ignores_the_language(env: dict[str, Path]) -> None:
    """Testul M35 rămâne adevărat: limba nu e un parametru al cifrelor; banda vine din ``lang``, nu din amprentă."""
    store, item = _setup(env)
    params = services.load_params(store)[0]
    with i18n.using("en"):
        en = services.analysis_fingerprint(item, params, None, None, None, None)
    assert services.analysis_fingerprint(item, params, None, None, None, None) == en
