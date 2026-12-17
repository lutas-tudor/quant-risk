"""certs.py — fișierul de certificate HTTPS pentru descărcările Yahoo, pe o cale pe care libcurl o poate deschide.

Misiunea 18 (blocant găsit pe pachetul pilot): yfinance descarcă prin curl_cffi, care dă lui libcurl calea
certificatelor (``certifi.where()``, în ``program\\.venv``) codată în codul ANSI al Windows-ului
(``locale.getpreferredencoding(False)``, de obicei cp1252). O cale cu „ț”, „ș”, „ă” (folderul în care e dezarhivat
programul sau numele utilizatorului Windows, ex. „Ștefan” în calea folderului Descărcări) nu se poate coda: setarea eșuează,
yfinance înghite eroarea („possibly delisted”) și orice simbol pare „negăsit”. Nicio descărcare nu merge.

:func:`ensure_ca_bundle` (apelată la importul ``data_manager``, înaintea oricărui import al lui curl_cffi) pune în
``SSL_CERT_FILE`` (prima variabilă citită de curl_cffi) o cale echivalentă cu nume ASCII: calea scurtă 8.3 a
aceluiași fișier sau, dacă ea nu există, o copie a fișierului într-un folder cu nume ASCII (``%ProgramData%``,
``%PUBLIC%``, folderul temporar). Criteriul e „calea nu e ASCII”, nu „nu se poate coda”: cu ``PYTHONUTF8=1`` calea se
codează (UTF-8), dar libcurl tot n-o poate deschide (eroarea 77). Cale ASCII, fără Windows sau cu o variabilă de
certificate deja setată de utilizator: nimic nu se schimbă. Doar stdlib (+ certifi, deja instalat cu yfinance).
"""

from __future__ import annotations

import ctypes
import hashlib
import locale
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Callable, Iterable

logger = logging.getLogger(__name__)

#: Variabilele citite de curl_cffi (în ordine) pentru fișierul de certificate; una setată de utilizator rămâne.
CERT_ENV_VARS: tuple[str, ...] = ("SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE")
#: Subfolderul copiei (într-un folder cu nume ASCII).
COPY_DIR = "quant_risk_certs"


def encodable(path: str, encoding: str | None = None) -> bool:
    """Calea se poate coda în codul ANSI al procesului (ce cere libcurl pe Windows)?"""
    try:
        path.encode(encoding or locale.getpreferredencoding(False), errors="strict")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def short_path(path: str) -> str | None:
    """Calea scurtă 8.3 (``GetShortPathNameW``); ``None`` dacă nu există (8.3 dezactivat) sau în afara Windows."""
    if sys.platform != "win32":
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return None
    return buf.value if 0 < n < len(buf) and buf.value else None


def copy_dirs() -> list[Path]:
    """Folderele candidate pentru copie, în ordine: ``%ProgramData%``, ``%PUBLIC%``, folderul temporar."""
    out = [Path(os.environ[v]) / COPY_DIR for v in ("PROGRAMDATA", "PUBLIC") if os.environ.get(v)]
    out.append(Path(tempfile.gettempdir()) / COPY_DIR)
    return out


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_into(directory: Path, source: Path) -> str | None:
    target = directory / source.name
    if not str(target).isascii():
        return None
    try:
        if not (target.is_file() and _digest(target) == _digest(source)):
            directory.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return str(target)
    except OSError:
        return None


def usable_bundle(path: str, short: Callable[[str], str | None] | None = None,
                  directories: Iterable[Path] | None = None) -> str | None:
    """Calea de dat lui libcurl pentru fișierul ``path``: ea însăși dacă e ASCII; altfel calea scurtă 8.3 sau o copie
    într-un folder cu nume ASCII; ``None`` dacă niciuna nu merge."""
    if path.isascii():
        return path
    alt = (short or short_path)(path)
    if alt and alt.isascii() and os.path.isfile(alt):
        return alt
    for directory in (copy_dirs() if directories is None else directories):
        copied = _copy_into(Path(directory), Path(path))
        if copied:
            return copied
    return None


def ensure_ca_bundle(environ: dict | None = None) -> str | None:
    """Pe Windows, cu fișierul certifi pe o cale care nu se poate coda: pune o cale bună în ``SSL_CERT_FILE`` (și în
    ``curl_cffi.curl.DEFAULT_CACERT``, dacă modulul e deja importat). Întoarce calea pusă sau ``None`` (nimic de
    făcut / nimic posibil — atunci un avertisment în jurnal)."""
    env = os.environ if environ is None else environ
    if sys.platform != "win32" or any(env.get(v) for v in CERT_ENV_VARS):
        return None
    try:
        import certifi
    except ImportError:
        return None
    original = certifi.where()
    if original.isascii():  # nu ``encodable``: în modul UTF-8 se codează, dar libcurl tot n-o deschide (M18)
        return None
    chosen = usable_bundle(original)
    if chosen is None:
        logger.warning("HTTPS certificates: the path of the certificate file cannot be passed to libcurl "
                       "(non-ANSI characters) and no usable copy could be made; downloads will fail")
        return None
    env["SSL_CERT_FILE"] = chosen
    loaded = sys.modules.get("curl_cffi.curl")
    if loaded is not None and hasattr(loaded, "DEFAULT_CACERT"):  # importat deja: și valoarea lui implicită
        loaded.DEFAULT_CACERT = chosen
    return chosen


__all__ = ["CERT_ENV_VARS", "COPY_DIR", "copy_dirs", "encodable", "ensure_ca_bundle", "short_path", "usable_bundle"]
