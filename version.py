"""version.py — versiunea unică a programului (aplicație, rapoarte, prompt, pachetul de feedback, pachetul de distribuție).

Se schimbă DOAR aici; istoricul schimbărilor pentru testeri e în ``CHANGELOG.md``. Un pachet de pilot
(``tools/make_dist.py --pilot``) are lângă cod ``build_info.json`` cu ``"pilot": true``: eticheta versiunii primește
atunci „PILOT” (aplicația, rapoartele, promptul). În repo fișierul nu există.
"""

from __future__ import annotations

import json
from pathlib import Path

__version__ = "0.9.5"
#: Eticheta afișată (antetul aplicației, numele pachetului de distribuție).
BETA_LABEL = "Beta 0.9.5"


def _build_info() -> dict:
    try:
        data = json.loads((Path(__file__).resolve().parent / "build_info.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


#: Datele construirii (doar în pachet): ``{"pilot": true, "version": …, "built": …}``.
BUILD_INFO = _build_info()
PILOT = bool(BUILD_INFO.get("pilot"))
#: Textul scurt pentru rapoarte și prompt: „quant_risk 0.9.5 (Beta 0.9.5)” (pachetul de pilot: „…, PILOT)”).
#: La fel în orice limbă (numele programului, versiunea și „PILOT” nu se traduc).
VERSION_TEXT = f"quant_risk {__version__} ({BETA_LABEL}{', PILOT' if PILOT else ''})"


def version_text() -> str:
    """:data:`VERSION_TEXT` (funcție, ca antetul să citească mereu valoarea modulului)."""
    return VERSION_TEXT


__all__ = ["BETA_LABEL", "BUILD_INFO", "PILOT", "VERSION_TEXT", "__version__", "version_text"]
