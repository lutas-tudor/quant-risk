"""Misiunea 23: programul fără presetul XTB livrat (exportul public îl exclude) — fluxul „importă PDF-urile tale”.

- o stare a asistentului salvată cu „datele XTB incluse” (``data_source = "preset"``, pasul „Datele XTB”), deschisă de
  un program fără preset, revine la importul documentelor (altfel „Verifică” sărea importul și se oprea la „profilul
  nu există”);
- legenda „Avansat: date live din xStation” pomenește „datele incluse” / „preset <dată>” doar când presetul există;
- ``START_AICI.bat`` dintr-o clonă git (fără ``uv\\uv.exe``) folosește uv-ul din PATH și, fără el, spune ce să faci.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

import i18n
import repo_layout
import services
import wizard

ROOT = Path(__file__).resolve().parents[1]


def test_a_saved_state_with_the_bundled_data_falls_back_to_the_pdf_import(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_PRESETS", "off")
    ws = wizard.WizardState.from_dict({"choice": "xtb", "step": "source", "data_source": "preset", "currency": "EUR"})
    assert (ws.step, ws.data_source) == ("documents", None)
    assert "source" not in ws.flow and "documents" in ws.flow
    later = wizard.WizardState.from_dict({"choice": "xtb", "step": "check", "data_source": "preset"})
    assert (later.step, later.data_source) == ("check", None)  # „Verifică” importă din nou documentele
    other = wizard.WizardState.from_dict({"choice": "other", "step": "costs", "data_source": "preset"})
    assert (other.step, other.data_source) == ("costs", "preset")  # doar XTB are preset: restul neatins


@repo_layout.needs_preset
def test_with_the_preset_the_saved_state_is_kept() -> None:
    ws = wizard.WizardState.from_dict({"choice": "xtb", "step": "source", "data_source": "preset"})
    assert (ws.step, ws.data_source) == ("source", "preset")


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_caption_without_the_preset_claims_no_bundled_data(lang: str) -> None:
    text = i18n.template("app.live.caption_no_preset", lang)
    for claim in ("incluse", "bundled", "preset"):
        assert claim not in text.lower(), claim
    assert "preset" in i18n.template("app.live.caption", lang)  # varianta cu preset rămâne neschimbată


@pytest.mark.parametrize("presets", ["on", "off"])
def test_the_live_data_caption_follows_the_preset(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                  presets: str) -> None:
    if presets == "off":
        monkeypatch.setenv("QUANT_RISK_PRESETS", "off")
    elif not repo_layout.has_preset():
        pytest.skip(repo_layout.PRESET_REASON)
    store = services.Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(FAST, broker="example"))
    price = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "cfd", None, price * 1.1, price * 0.93, "", "watch")
    at = run_app()
    assert not at.exception
    box = next(e for e in at.expander if e.label == "Avansat: date live din xStation (opțional)")
    captions = [c.value for c in box.caption]
    key = "app.live.caption" if presets == "on" else "app.live.caption_no_preset"
    assert i18n.template(key, "ro") in captions


def test_start_bat_from_a_git_clone_uses_uv_from_path_and_says_what_to_do() -> None:
    text = (ROOT / "START_AICI.bat").read_bytes().decode("ascii")
    assert "where.exe uv.exe" in text and 'set "QR_UV=%QR_UV_PATH%"' in text
    assert "From the source (git clone): install uv" in text and "Din sursa (git clone): instaleaza uv" in text
    # căutarea în PATH vine după uv-ul din pachet: pachetul de pilot se comportă exact ca înainte
    assert text.index('set "QR_UV=%QR_APP%\\uv\\uv.exe"') < text.index("where.exe uv.exe")


pytest.importorskip("streamlit")

from tests.test_streamlit_app import FAST, env, run_app  # noqa: E402,F401 - fixtura

env = env  # fixtura importată (pyflakes)
