"""Misiunea 39 (E2): garda de clipboard a suitei (``tests/clipboard_guard.py``) și pentru testele validării.

``validation/tests`` se rulează separat (``pytest.ini``: ``testpaths = tests``), deci nu vede ``tests/conftest.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[2] / "tests"))

import clipboard_guard  # noqa: E402 - după calea spre tests/

clipboard_guard.install()  # la import, înaintea colectării


@pytest.fixture(autouse=True)
def _guard_clipboard():  # type: ignore[no-untyped-def]
    yield
    clipboard_guard.check()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    calls = clipboard_guard.take()
    if calls:
        print("\nclipboard-ul real atins în afara unui test:\n" + "\n".join(calls))
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
