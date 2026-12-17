"""errors.py — erorile ca mesaje în limbaj simplu, cu ce poate face utilizatorul (misiunea 7, 2.1).

Interfața nu arată niciodată un traceback: orice excepție dintr-o pagină trece prin :func:`friendly`, iar detaliile
tehnice merg doar în jurnalul programului (``logs/quant_risk.log``, curățat de sume, căi și simboluri).
"""

from __future__ import annotations

import errno
import socket
import tomllib
from dataclasses import dataclass

from basis import EntryChoiceError, LevelOrderError
from broker import BrokerError
from data_manager import DataManagerError, LocalFileError, ProviderError, SourceUnavailableError, SymbolNotFoundError
from risk_engine import InsufficientDataError, RiskEngineError
from i18n import all_templates, lazy_texts, t
from simulation import MemoryLimitError, SimulationError, memory_choice

#: Constantele de text, în limba curentă la fiecare citire (``errors.LOG_HINT``; vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {"LOG_HINT": "errors.log_hint"})


@dataclass(frozen=True)
class FriendlyError:
    """Ce s-a întâmplat (``title``), ce poate face utilizatorul (``action``) și mesajul original (``detail``)."""

    kind: str
    title: str
    action: str
    detail: str = ""

    def text(self, with_detail: bool = True) -> str:
        detail = t("errors.detail", detail=self.detail) if with_detail and self.detail else ""
        return f"{self.title} {self.action}{detail}" if self.action else f"{self.title}{detail}"


_NETWORK_WORDS = ("connection", "timed out", "timeout", "resolve", "network", "unreachable", "max retries", "ssl",
                  "proxy", "curl", "dns", "socket", "getaddrinfo")


def _markers(key: str) -> tuple[str, ...]:
    """Bucata unui mesaj al programului, în fiecare limbă (mesajul poate fi scris în altă limbă decât cea curentă)."""
    return tuple(m.lower() for m in all_templates(key))


def _is_network(exc: BaseException) -> bool:
    chain: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and cur not in chain:
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__
    for e in chain:
        if isinstance(e, (ConnectionError, TimeoutError, socket.timeout, socket.gaierror)):
            return True
        name = type(e).__name__.lower()
        if "connection" in name or "timeout" in name:
            return True
    text = str(exc).lower()
    words = _NETWORK_WORDS + _markers("errors.marker.no_response")
    return isinstance(exc, ProviderError) and any(w in text for w in words)


def _is_permission(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError) and exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return True
    text = str(exc).lower()
    return "readonly database" in text or "read-only" in text or "permission denied" in text \
        or "access is denied" in text


def _err(kind: str, detail: str, **params: object) -> FriendlyError:
    return FriendlyError(kind, t(f"errors.{kind}.title"), t(f"errors.{kind}.action", **params), detail)


def memory_error(exc: MemoryLimitError, choice: str | None = None) -> FriendlyError:
    """Analiza care nu încape în memorie (misiunea 19): cât ar trebui (≈ GB), cât e liber acum (altfel limita
    programului) și ce să alegi (``choice``; implicit „rapid” sau un orizont mai scurt, după traiectorii). Fără
    detaliul tehnic: cifrele lui sunt deja în mesaj (rămâne în jurnal)."""
    if exc.need_mb is None:  # excepția refăcută doar din mesaj (alt proces): mesajul ei, întreg
        return _err("memorie", "", need=str(exc), choice="")
    need_gb = exc.need_mb / 1024
    if exc.free_mb is not None and exc.limit_mb is not None and exc.free_mb <= exc.limit_mb + 1e-9:
        need = t("errors.memorie.need_free", need=need_gb, free=exc.free_mb / 1024)
    else:
        need = t("errors.memorie.need_limit", need=need_gb, limit=(exc.limit_mb or 0.0) / 1024)
    return _err("memorie", "", need=need, choice=choice if choice is not None else memory_choice(exc.n_paths))


def friendly(exc: BaseException) -> FriendlyError:
    """Traduce o excepție într-un mesaj pentru utilizator (fără traceback), în limba curentă."""
    detail = str(exc).strip()
    low = detail.lower()
    if isinstance(exc, MemoryLimitError):  # misiunea 19: înainte „O valoare nu e acceptată” (e un ValueError)
        return memory_error(exc)
    if isinstance(exc, LocalFileError) or isinstance(exc.__cause__, LocalFileError):  # revizuirea M40 E4: fișierul tău
        return _err("csv", detail)  # înaintea cuvintelor din text („dns”, „ssl” pot fi în numele simbolului)
    if _is_permission(exc) or (exc.__cause__ is not None and _is_permission(exc.__cause__)):
        return _err("permisiuni", detail)
    if isinstance(exc, tomllib.TOMLDecodeError) or any(m in low for m in _markers("errors.marker.toml_read")) \
            or (exc.__cause__ is not None and isinstance(exc.__cause__, tomllib.TOMLDecodeError)):
        return _err("configurare", detail)
    if isinstance(exc, BrokerError):
        return _err("profil", detail)
    if isinstance(exc, SourceUnavailableError) or isinstance(exc.__cause__, SourceUnavailableError):
        return _err("retea", detail)  # înaintea „simbolului negăsit” (misiunea 15, A13-08)
    if isinstance(exc, SymbolNotFoundError):
        return _err("simbol", detail)
    if _is_network(exc):
        return _err("retea", detail)
    if isinstance(exc, (InsufficientDataError, SimulationError)) and (
            any(m in low for m in _markers("errors.marker.too_few")) or "insuficient" in low or "insufficient" in low):
        return _err("istoric", detail)
    if isinstance(exc, DataManagerError):
        return _err("date", detail)
    if isinstance(exc, (RiskEngineError, SimulationError)):
        return _err("calcul", detail)
    if isinstance(exc, (EntryChoiceError, LevelOrderError)):
        # misiunea 29 (B1, I8): mesajul spune deja ce s-a întâmplat și ce poți alege, în limbaj simplu — fără
        # prefixul generic „O valoare nu e acceptată” și fără „Detaliu: …”
        return FriendlyError("intrare", detail, "")
    if isinstance(exc, ValueError):
        return _err("valoare", detail)
    return _err("necunoscut", f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__,
                log_hint=t("errors.log_hint"))


__all__ = ["FriendlyError", "friendly", "memory_error"]
