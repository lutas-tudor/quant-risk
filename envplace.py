"""envplace.py — unde stau mediul Python al aplicației și cache-urile uv (misiunea 30, B5: căile lungi).

Windows fără căile lungi activate refuză căile peste 259 de caractere. Cele mai lungi căi ale unei instalări sunt în
mediul Python (``Lib/site-packages/…``) și în cache-ul uv, nu în fișierele programului. În pachet (``program/
env_id.txt`` există), mediul și cache-urile stau într-un loc scurt și stabil, în afara folderului programului:

    %LOCALAPPDATA%\\qr\\<id>\\venv     mediul (``<id>`` = Python + amprenta ``requirements-lock.txt``)
    %LOCALAPPDATA%\\qr\\python         Python-ul descărcat de uv (dacă pe calculator nu e unul)
    %LOCALAPPDATA%\\qr\\uv-cache       cache-ul uv (pachetele descărcate)

Același ``<id>`` pentru aceleași pachete: o versiune nouă a programului cu aceleași pachete refolosește mediul, iar
mutarea folderului programului nu-l mai strică (căile mediului nu depind de el).

Rezerva (comportamentul de dinainte, ``program/.venv``, ``program/.python``, ``program/.uv-cache``): un mediu deja
creat acolo (o instalare mai veche), din sursă (fără ``env_id.txt``), fără ``%LOCALAPPDATA%``, sau cu
``%LOCALAPPDATA%`` prea lung (:data:`MAX_BASE`). ``START_AICI.bat`` aplică aceeași regulă și o transmite prin
``QR_VENV`` (citită întâi aici), ca toate părțile să folosească același mediu.

Diacriticele (un utilizator Windows „Ștefan”): calea mediului le poate conține; certificatele HTTPS au deja o cale
ASCII (``certs.py``, misiunea 18), iar uv și Python lucrează cu căi Unicode (verificat la misiunea 18 în foldere cu
„ț / ș / ă”). Doar biblioteca standard (rulează înainte ca pachetele să fie instalate).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

ENV_ID_FILE = "env_id.txt"
BASE_DIRNAME = "qr"
#: Lungimea maximă a folderului de bază (``%LOCALAPPDATA%\qr``) pentru care locul scurt are sens; peste ea, rezerva.
MAX_BASE = 80
VENV_ENV = "QR_VENV"


def env_id(app: Path) -> str | None:
    """Identificatorul mediului din pachet (``program/env_id.txt``); ``None`` din sursă."""
    path = app / ENV_ID_FILE
    try:
        value = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return value if value and value.replace("-", "").replace("_", "").isalnum() else None


def short_base(environ: Mapping[str, str] | None = None) -> Path | None:
    """``%LOCALAPPDATA%\\qr`` sau ``None`` (variabila lipsește / e prea lungă)."""
    env = os.environ if environ is None else environ
    local = (env.get("LOCALAPPDATA") or "").strip()
    if not local:
        return None
    base = Path(local) / BASE_DIRNAME
    return base if len(str(base)) <= MAX_BASE else None


def in_package(app: Path) -> dict[str, Path]:
    return {"venv": app / ".venv", "python": app / ".python", "uv_cache": app / ".uv-cache"}


def places(app: Path, environ: Mapping[str, str] | None = None) -> dict[str, Path]:
    """``{"venv", "python", "uv_cache"}`` pentru programul din ``app`` (vezi docstring-ul modulului)."""
    env = os.environ if environ is None else environ
    inside = in_package(app)
    if env.get(VENV_ENV):
        venv = Path(env[VENV_ENV])
        if venv == inside["venv"]:
            return inside
        return {"venv": venv, "python": venv.parent.parent / "python", "uv_cache": venv.parent.parent / "uv-cache"}
    if (inside["venv"] / "pyvenv.cfg").is_file():  # o instalare deja făcută în program/ rămâne acolo
        return inside
    ident, base = env_id(app), short_base(env)
    if ident is None or base is None:
        return inside
    return {"venv": base / ident / "venv", "python": base / "python", "uv_cache": base / "uv-cache"}


def venv_dir(app: Path, environ: Mapping[str, str] | None = None) -> Path:
    return places(app, environ)["venv"]


def is_outside(app: Path, environ: Mapping[str, str] | None = None) -> bool:
    return places(app, environ)["venv"] != in_package(app)["venv"]


__all__ = ["BASE_DIRNAME", "ENV_ID_FILE", "MAX_BASE", "VENV_ENV", "env_id", "in_package", "is_outside", "places",
           "short_base", "venv_dir"]
