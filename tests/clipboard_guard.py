"""Misiunea 38 (E1): clipboard-ul real al calculatorului nu poate fi atins din teste.

Un agent a suprascris clipboard-ul utilizatorului cu ``main.py --headless`` (misiunea 37). În teste, funcțiile pyperclip
sunt înlocuite la importul ``conftest.py`` (colectarea rulează înaintea oricărui fixture). Un apel neașteptat e scris
întâi într-un jurnal, apoi refuzat cu :class:`RealClipboardTouched`; excepția singură nu ajunge (``jobs.Job`` și firul
AppTest o înghit, iar produsul prinde erorile clipboard-ului), de aceea :func:`check` pică testul pe baza jurnalului.
Un test care verifică legitim copierea își pune propria dublură (``monkeypatch.setattr(pyperclip, "copy", …)``), care
acoperă garda până la sfârșitul lui.
"""

from __future__ import annotations

import os
import threading
import traceback

import pyperclip
import pytest

#: ``determine_clipboard`` acoperă și ``from pyperclip import copy`` luat înaintea gărzii (funcția leneșă îl apelează).
GUARDED: tuple[str, ...] = ("copy", "paste", "determine_clipboard", "set_clipboard")

_calls: list[str] = []
_lock = threading.Lock()


class RealClipboardTouched(BaseException):
    """Un apel neașteptat la clipboard-ul real (nu ``Exception``: codul produsului le prinde)."""


def _refuse(name: str):  # type: ignore[no-untyped-def]
    def guard(*args: object, **kwargs: object) -> None:
        where = os.environ.get("PYTEST_CURRENT_TEST", "colectare / în afara unui test")
        stack = "".join(traceback.format_stack(limit=6)[:-1])  # fără textul copiat
        with _lock:
            _calls.append(f"pyperclip.{name} — {where} (firul {threading.current_thread().name})\n{stack}")
        raise RealClipboardTouched(f"clipboard-ul real e blocat în teste: pyperclip.{name}")

    guard.qr_clipboard_guard = True  # type: ignore[attr-defined]
    return guard


def install() -> None:
    """Pune garda pe modulul pyperclip (idempotent)."""
    for name in GUARDED:
        if not getattr(getattr(pyperclip, name), "qr_clipboard_guard", False):
            setattr(pyperclip, name, _refuse(name))


def take() -> list[str]:
    """Apelurile de la ultima verificare (și le golește)."""
    with _lock:
        calls = _calls[:]
        _calls.clear()
    return calls


def check() -> None:
    """Pică testul dacă, de la ultima verificare, ceva a încercat să atingă clipboard-ul real."""
    calls = take()
    if calls:
        pytest.fail("ceva a încercat să atingă clipboard-ul real (pune o dublură cu monkeypatch, copy_prompt=False sau "
                    "--no-clipboard):\n" + "\n".join(calls), pytrace=False)
