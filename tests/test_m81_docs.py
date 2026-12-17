"""Misiunea 8.1: ce spun documentele despre sistemele testate (Windows 10 și 11) și ce rămâne neverificat.

Numele autorului nu apare în fișierele pachetului (bariera ``make_dist`` îl refuză în afara rândului de copyright),
deci textul spune „autor” / “the author”.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import i18n
import repo_layout

ROOT = Path(__file__).resolve().parents[1]
TESTED = {"ro": "testat de autor pe Windows 10 și 11", "en": "tested by the author on Windows 10 and 11"}
UNVERIFIED = {"ro": ("antivirus", "proxy", "SmartScreen", "neverificat"),
              "en": ("antivirus", "proxy", "SmartScreen", "not verified")}
STALE = ("se verifică în pilot", "being checked in the pilot", "verificat de autor pe Windows 11)",
         "checked by the author on Windows 11)")


@pytest.mark.parametrize("name, lang", [*repo_layout.READMES, ("GHID_TESTER.md", "ro"),  # misiunea 23: după așezare
                                        ("GHID_TESTER.en.md", "en")])
def test_documents_say_windows_10_and_11_were_tested_and_what_stays_unverified(name: str, lang: str) -> None:
    text = " ".join((ROOT / name).read_text(encoding="utf-8").split())  # rândurile rupte se lipesc
    assert TESTED[lang].lower() in text.lower(), name
    for word in UNVERIFIED[lang]:
        assert word.lower() in text.lower(), (name, word)
    for old in STALE:
        assert old not in text, (name, old)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_about_page_limits_say_the_same(lang: str) -> None:
    with i18n.using(lang):
        limit = " ".join(i18n.template(k, lang) for k in i18n.catalog(lang) if k.startswith("about.known_limits."))
    assert TESTED[lang].lower() in limit.lower()
    for word in UNVERIFIED[lang]:
        assert word.lower() in limit.lower(), word
    for old in STALE:
        assert old not in limit
