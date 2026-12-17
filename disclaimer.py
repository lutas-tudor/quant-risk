"""disclaimer.py — textul unic „nu este sfat financiar”, afișat în aplicație, în fiecare raport HTML și în prompt.

Un singur loc pentru formulare, ca aplicația, rapoartele (analiză, scanare, calibrare, comparare de derive) și
promptul să spună același lucru. Textul e în catalog (``disclaimer.not_advice``), în limba curentă la fiecare citire:
``disclaimer.NOT_ADVICE`` / ``disclaimer.NOT_ADVICE_HTML`` (sau :func:`not_advice` / :func:`not_advice_html`).
"""

from __future__ import annotations

import html

from i18n import lazy_texts, t
from version import VERSION_TEXT


def not_advice() -> str:
    """„Acest program nu este sfat financiar …” în limba curentă."""
    return t("disclaimer.not_advice")


def not_advice_html() -> str:
    """Banda din capul fiecărui raport HTML (stil propriu, ca să nu depindă de CSS-ul raportului)."""
    return ('<div class="notadvice" style="border:1px solid #b45309;background:#fff7ed;color:#7c2d12;'
            'padding:6px 10px;margin:0 0 12px;border-radius:4px;font-size:13px">'
            f"<b>{html.escape(not_advice())}</b> <span style=\"font-weight:400\">· "
            f"{html.escape(VERSION_TEXT)}</span></div>")


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {"NOT_ADVICE": not_advice, "NOT_ADVICE_HTML": not_advice_html})

__all__ = ["not_advice", "not_advice_html"]
