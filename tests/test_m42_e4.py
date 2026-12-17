"""Misiunea 42 (E4): contractul câmpurilor numerice, verificat în aplicație (AppTest), pe tabelul constatării din
28.11.2026 și pe un câmp de bani (Capital), unul procentual (Risc la stop) și unul întreg (Traiectorii), în RO și EN.

Câmpul e text: limba BROWSERULUI nu mai contează (AppTest nu are browser — exact asta e garanția: nimic nu trece prin
``<input type="number">``). Citirea, ecoul, limitele, „gol” vs „respins” și poarta butonului vin din aplicație.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import test_streamlit_app  # noqa: E402
from i18n import t  # noqa: E402
from num_fields import set_num  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app  # noqa: E402

env = test_streamlit_app.env

#: (limba, text, câmp, valoarea salvată; None = respins, nimic salvat)
CASES = [
    ("ro", "20.000,5", "p_capital", 20000.5), ("ro", "1,5", "p_capital", 1.5), ("ro", "20 000", "p_capital", 20000.0),
    ("ro", "20000,5", "p_capital", 20000.5), ("ro", "0,1", "p_capital", 0.1), ("ro", "0.1", "p_capital", 0.1),
    ("ro", "-100", "p_capital", None), ("ro", "1.500", "p_capital", None), ("ro", "abc", "p_capital", None),
    ("en", "20,000.5", "p_capital", 20000.5), ("en", "1.5", "p_capital", 1.5), ("en", "20 000", "p_capital", 20000.0),
    ("en", "20.000,5", "p_capital", 20000.5), ("en", "0.1", "p_capital", 0.1), ("en", "-100", "p_capital", None),
    ("en", "1,500", "p_capital", None),
    ("ro", "0,5", "p_risk", 0.005), ("ro", "0,5%", "p_risk", 0.005), ("en", "0.5 %", "p_risk", 0.005),
    ("ro", "0", "p_risk", None), ("en", "150", "p_risk", None),
    ("ro", "2000", "p_paths", 2000), ("ro", "2000,7", "p_paths", None), ("en", "1e3", "p_paths", None),
]
FIELD = {"p_capital": "capital", "p_risk": "risk_fraction", "p_paths": "n_paths"}


@pytest.mark.parametrize("lang, text, key, saved", CASES)
def test_the_contract_in_the_app(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, lang: str, text: str, key: str,
                                 saved: float | None) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = Store(env["data"] / "watchlist.sqlite")
    before = replace(FAST, capital=25_000.0)
    services.save_params(store, before)
    at = run_app()
    set_num(at, key, text)
    with i18n.using(lang):
        click(at, t("app.page_settings.salveaza_parametrii"))
        success = str(t("app.page_settings.parametrii_au_fost"))
    now = getattr(services.load_params(store)[0], FIELD[key])
    if saved is None:
        assert now == getattr(before, FIELD[key])  # nimic salvat, valoarea veche
        assert not any(success in s.value for s in at.success)
        assert at.text_input(key=key).value == text  # textul nu dispare
        assert at.error, "mesajul sub câmp și lângă buton"
    else:
        assert now == pytest.approx(saved), (text, now)
        assert any(success in s.value for s in at.success)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_empty_capital_keeps_its_meaning(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    """Gol = contul exemplu (sensul de azi), diferit de „respins”."""
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, capital=25_000.0))
    at = run_app()
    set_num(at, "p_capital", "")
    with i18n.using(lang):
        click(at, t("app.page_settings.salveaza_parametrii"))
    assert services.load_params(store)[0].capital is None
    assert not at.error
