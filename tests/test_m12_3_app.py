"""Misiunea 12.3, în aplicație (AppTest): un CFD fără țintă și fără stop (decizia blocată) are „Pe scurt” și
comutatorul „Simplu / Detaliat”; în ambele moduri rezumatul spune de ce e blocată decizia; în „Detaliat”,
break-even-ul spune că e fără finanțare pe orizont, iar lângă el e mișcarea care acoperă toate costurile medii."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
import test_streamlit_app  # noqa: E402
from test_streamlit_app import run_app, texts  # noqa: E402

env = test_streamlit_app.env  # fixtura (directoarele aplicației în tmp_path, date sintetice)

BUTTON = "app.page_analysis.analizeaza_elementul_ale"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_blocked_cfd_has_the_summary_in_both_views(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                   lang: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = Store(env["data"] / "watchlist.sqlite")
    item = services.add_item(store, "SAP.DE", "cfd", status="now")
    at = run_app()
    with i18n.using(lang):
        label, title = t(BUTTON), t("plain.title")
        blocked_start = str(t("plain.blocked", ref="A1", reason=t("plain.blocked_reason.no_stop")))
        metric = t("app.render_analysis.break_even_dupa")
        move_start = str(t("app.render_analysis.cost_move", horizon="1y", pct="")).strip()
    next(b for b in at.button if b.label == label).click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    test_streamlit_app.settle(at)
    toggle = [w for w in at.get("button_group") if str(w.key).startswith(f"view_mode_{item.id}_")]
    assert len(toggle) == 1  # comutatorul există și când decizia e blocată
    seen = {}
    for view in ("detailed", "simple"):
        toggle[0].set_value(view)
        at.run()
        assert not at.exception, [e.value for e in at.exception]
        toggle = [w for w in at.get("button_group") if str(w.key).startswith(f"view_mode_{item.id}_")]
        body = texts(at)
        assert f"**{title}**" in body and blocked_start in body, view
        seen[view] = ([m.label for m in at.metric], body)
    labels, body = seen["detailed"]
    assert metric in labels and move_start in body
    assert metric not in seen["simple"][0]  # „Simplu”: fără cifrele detaliate
