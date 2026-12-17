"""Misiunea 36 (E2): ediția publică nu promite trimiterea pachetului de feedback; pilotul rămâne neschimbat.

Repo-ul public nu are un canal pentru pachet (decizia autorului): acolo, mesajele spun „deschide un issue și descrie ce
ai făcut, fără pachet de feedback”. Varianta de text e aleasă de un marcaj al ediției (``edition.toml``, doar în
exportul public, pus de ``tools/make_public.py`` din ``public/``), nu de înlocuiri de text la export.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import i18n
import repo_layout

ROOT = Path(__file__).resolve().parents[1]
#: Cheile care promiteau trimiterea pachetului (pilotul le păstrează așa).
PACK_KEYS = ("errors.calcul.action", "errors.necunoscut.action", "errors.log_hint", "about.no_telemetry",
             "about.tester_checklist.6", "app.page_feedback.trimite_notele_si", "app.page_settings.pachetul_de_feedback",
             "review_pack.main.pachetul_de_feedback", "review_pack.build_pack.generat_de_tools")
#: Ce spune ediția publică (RO / EN).
OPEN_ISSUE = {"ro": "deschide un issue", "en": "open an issue"}
PILOT_PROMISE = {"ro": "trimite pachetul de feedback", "en": "send the feedback pack"}


def _render(lang: str, key: str) -> str:
    params = {"feedback_channel": "GitHub → quant-risk → Issues", "log_hint": "", "now": "2026-11-01 10:00"}
    return str(i18n.tr(lang, key, **{p: params[p] for p in i18n.placeholders(i18n.template(key, lang))
                                     if p in params}))


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_pilot_keeps_its_feedback_texts(lang: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pilotul (fără marcaj): textele de azi, inclusiv promisiunea pachetului în mesajele de eroare."""
    monkeypatch.setattr(i18n, "_edition", "pilot")
    for key in ("errors.calcul.action", "errors.necunoscut.action"):
        assert PILOT_PROMISE[lang] in _render(lang, key), key
    for key in PACK_KEYS:
        assert i18n.template(key, lang) == i18n.catalog(lang)[key], key


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_public_edition_asks_for_an_issue_without_the_pack(lang: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_edition", "public")
    for key in ("errors.calcul.action", "errors.necunoscut.action"):
        text = _render(lang, key)
        assert OPEN_ISSUE[lang] in text and PILOT_PROMISE[lang] not in text, key
    for key in PACK_KEYS:
        text = _render(lang, key)
        assert PILOT_PROMISE[lang] not in text and "canal privat" not in text and "private channel" not in text, key


def test_the_edition_marker_is_read_from_edition_toml(tmp_path: Path) -> None:
    marker = tmp_path / "edition.toml"
    assert i18n.read_edition(marker) == "pilot"  # lipsă = pilotul
    marker.write_text('edition = "public"\n', encoding="utf-8")
    assert i18n.read_edition(marker) == "public"
    marker.write_text("edition = [\n", encoding="utf-8")  # stricat → pilotul (textele de azi), nu o eroare
    assert i18n.read_edition(marker) == "pilot"


def test_the_marker_exists_only_in_the_public_export() -> None:
    if repo_layout.PUBLIC_LAYOUT:
        assert i18n.read_edition(ROOT / "edition.toml") == "public"
    else:
        assert not (ROOT / "edition.toml").exists()
        assert i18n.read_edition(ROOT / "public" / "edition.toml") == "public"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_each_public_variant_has_a_pilot_key_and_the_same_languages(lang: str) -> None:
    cat = i18n.catalog(lang)
    variants = [k for k in cat if k.endswith(i18n.EDITION_SUFFIX)]
    assert set(PACK_KEYS) <= {k[: -len(i18n.EDITION_SUFFIX)] for k in variants}
    for key in variants:
        assert key[: -len(i18n.EDITION_SUFFIX)] in cat, key


# --------------------------------------------------------------------------- #
# Revizuirea M36 (r6)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r6_each_public_variant_uses_only_the_placeholders_of_its_pilot_key(lang: str) -> None:
    cat = i18n.catalog(lang)
    for key in [k for k in cat if k.endswith(i18n.EDITION_SUFFIX)]:
        base = key[: -len(i18n.EDITION_SUFFIX)]
        assert i18n.placeholders(cat[key]) <= i18n.placeholders(cat[base]), key


def test_r6_the_edition_marker_is_read_next_to_the_program() -> None:
    assert i18n.EDITION_FILE == ROOT / "edition.toml"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r6_public_installer_texts_do_not_send_doctor_txt_to_anyone(lang: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_edition", "public")
    for key in ("installer.install_packages.instalarea_pachetelor_a", "installer.sac.what_to_do"):
        text = str(i18n.tr(lang, key)).lower()
        assert OPEN_ISSUE[lang] in text and "persoan" not in text and "person who" not in text, key
        assert "trimite fișierul" not in text and "send the doctor" not in text, key

