"""console.py — ieșire în consolă robustă la diacritice (Windows).

Când stdout/stderr sunt redirecționate (``> log.txt``, pipe, task scheduler), Python pe Windows
folosește codificarea ANSI (cp1252), care nu are „ă/ș/ț” → ``UnicodeEncodeError`` chiar și la
``--help``. Trecem fluxurile pe UTF-8 la pornirea CLI-urilor.
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def ensure_utf8_stdio() -> None:
    """Reconfigurează ``sys.stdout``/``sys.stderr`` pe UTF-8 dacă au altă codificare."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


#: Jurnalul programului (avertismente și erori), citit de ``tools/review_pack.py``.
LOG_ENV = "QUANT_RISK_LOG_DIR"
DEFAULT_LOG_DIR = Path("logs")
LOG_NAME = "quant_risk.log"
_FILE_HANDLER_ATTR = "_quant_risk_file_log"


class _CleanFormatter(logging.Formatter):
    """Jurnalul fără sume, căi absolute, emailuri și simboluri (``sanitize.clean``), inclusiv în traceback-uri."""

    def format(self, record: logging.LogRecord) -> str:
        from sanitize import clean

        return clean(super().format(record))


def log_path(directory: Path | str | None = None) -> Path:
    """``directory`` / variabila ``QUANT_RISK_LOG_DIR`` / ``logs/`` (relativ la folderul curent) + ``quant_risk.log``."""
    base = Path(directory) if directory is not None else Path(os.environ.get(LOG_ENV) or DEFAULT_LOG_DIR)
    return base / LOG_NAME


def log_error_to_file(name: str, message: str) -> None:
    """O eroare DOAR în jurnalul de fișier (:func:`setup_file_log`): consola o arată deja o dată, ca „Eroare: …”
    (misiunea 17, A13-47: înainte apărea și ca „ERROR analyze: ValueError: …”, adică de două ori)."""
    root = logging.getLogger()
    record = logging.getLogger(name).makeRecord(name, logging.ERROR, __file__, 0, message, (), None)
    for handler in root.handlers:
        if getattr(handler, _FILE_HANDLER_ATTR, False):
            handler.handle(record)


def setup_file_log(directory: Path | str | None = None, level: int = logging.WARNING) -> Path | None:
    """Scrie avertismentele și erorile (``level`` și peste) și în :func:`log_path` (rotativ, 3 × 1 MB), o singură dată
    pe proces. Un eșec (folder fără drept de scriere) nu oprește programul: întoarce ``None``."""
    root = logging.getLogger()
    for h in root.handlers:
        if getattr(h, _FILE_HANDLER_ATTR, False):
            return Path(h.baseFilename)  # type: ignore[attr-defined]
    path = log_path(directory)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        return None
    handler.setLevel(level)
    handler.setFormatter(_CleanFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    setattr(handler, _FILE_HANDLER_ATTR, True)
    if root.level > level:  # consola își păstrează pragul (ex. scan: doar erori), fișierul primește și avertismentele
        for h in root.handlers:
            if h.level == logging.NOTSET:
                h.setLevel(root.level)
        root.setLevel(level)
    root.addHandler(handler)
    return path
