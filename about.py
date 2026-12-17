"""about.py — textul paginilor „Despre și limite” și „Feedback” (misiunea 7, 3.2–3.3) și șablonul de feedback A–H.

Un singur loc pentru aceste texte: aplicația, README-ul, GHID_TESTER.md, SABLON_FEEDBACK.md și pachetul de feedback
spun același lucru (testele verifică).
"""

from __future__ import annotations

from version import VERSION_TEXT
from i18n import lazy_texts, t

#: Licența (aceeași în fișierul LICENSE, în README și în pagina „Despre și limite”; testul le compară).
# i18n: date — textul licenței (în repo-ul public titularul are diacritice, misiunea 33)
LICENSE_TEXT = """MIT License

Copyright (c) 2026 Tudor-Alexandru Luțaș

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

#: Unde trimit testerii notele și pachetul de feedback (pagina „Feedback”, GHID_TESTER.md, README).
FEEDBACK_CHANNEL = "GitHub → quant-risk → Issues"

#: Șablonul de feedback A–H (SABLON_FEEDBACK.md, pachetul de feedback, README).
FEEDBACK_KEYS: tuple[str, ...] = ("A", "B", "C", "D", "E", "F", "G", "H")


def feedback_template() -> tuple[tuple[str, str], ...]:
    """Șablonul de feedback A–H (SABLON_FEEDBACK.md, pachetul de feedback, README), în limba curentă."""
    return tuple((k, t(f"about.feedback_template.{k.lower()}", version=VERSION_TEXT)) for k in FEEDBACK_KEYS)


def feedback_template_markdown(title: str | None = None) -> str:
    title = title or t("about.feedback_template_title")
    return "\n".join([title] + [f"- {k}. {text}:" for k, text in feedback_template()]) + "\n"


def what_it_computes() -> tuple[str, ...]:
    """WHAT_IT_COMPUTES (în limba curentă)."""
    return (
        t("about.what_it_computes.0"),
        t("about.what_it_computes.1"),
        t("about.what_it_computes.2"),
        t("about.what_it_computes.3"),
        t("about.what_it_computes.4"),
    )


def what_it_does_not() -> tuple[str, ...]:
    """WHAT_IT_DOES_NOT (în limba curentă)."""
    return (
        t("about.what_it_does_not.0"),
        t("about.what_it_does_not.1"),
        t("about.what_it_does_not.2"),
        t("about.what_it_does_not.3"),
    )


def known_limits() -> tuple[str, ...]:
    """KNOWN_LIMITS (în limba curentă)."""
    return (
        t("about.known_limits.0"),
        t("about.known_limits.1"),
        t("about.known_limits.2"),
        t("about.known_limits.3"),
        t("about.known_limits.4"),
        t("about.known_limits.5"),
        t("about.known_limits.6"),
        t("about.known_limits.7"),
        t("about.known_limits.8"),
        t("about.known_limits.9"),
        t("about.known_limits.10"),
        t("about.known_limits.11"),
    )


def target_first_lines() -> tuple[str, ...]:
    """„Cât de bine prezice motorul „ținta înainte de stop”” (misiunea 14: paragraful din VALIDARE.md, aplicat):
    ``target_first_note.about_lines``."""
    import target_first_note

    return target_first_note.about_lines()


def calibration_lines() -> tuple[str, ...]:
    """„Cât de bine au ieșit probabilitățile de atingere în testul istoric” (misiunea 12): ``tail_note.about_lines``."""
    import tail_note

    return tail_note.about_lines()


def tester_checklist() -> tuple[str, ...]:
    """Lista de verificare a testerului (pagina „Feedback” și GHID_TESTER.md) (în limba curentă)."""
    return (
        t("about.tester_checklist.0"),
        t("about.tester_checklist.lang"),
        t("about.tester_checklist.1"),
        t("about.tester_checklist.2"),
        t("about.tester_checklist.3"),
        t("about.tester_checklist.4"),
        t("about.tester_checklist.5"),
        t("about.tester_checklist.6"),
    )


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "FEEDBACK_TEMPLATE": feedback_template,
    "WHAT_IT_COMPUTES": what_it_computes,
    "WHAT_IT_DOES_NOT": what_it_does_not,
    "DATA_SOURCE": "about.data_source",
    "NOT_AFFILIATED": "about.not_affiliated",
    "NO_TELEMETRY": "about.no_telemetry",
    "KNOWN_LIMITS": known_limits,
    "CALIBRATION_LINES": calibration_lines,
    "TARGET_FIRST_LINES": target_first_lines,
    "TESTER_CHECKLIST": tester_checklist,
})


__all__ = ["calibration_lines", "FEEDBACK_CHANNEL", "feedback_template", "feedback_template_markdown", "known_limits",
           "LICENSE_TEXT", "target_first_lines", "tester_checklist", "VERSION_TEXT", "what_it_computes",
           "what_it_does_not"]
