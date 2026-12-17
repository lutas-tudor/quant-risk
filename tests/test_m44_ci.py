"""Misiunea 44 (E2): CI-ul rulat local ca pe GitHub, pe exportul public, în două clone — `core.autocrlf=true` (rulerele
Windows) și `core.autocrlf=false` (Linux). În clona LF un singur test a picat: suma `requirements-lock.txt` din
`path_budget.json` e măsurată pe o instalare Windows (fișierul cu CRLF), iar testul compara octeții fișierului așa cum
i-a scris checkout-ul — pe Linux (LF) altă sumă, deși pachetele sunt aceleași.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import test_m30_paths

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("eol", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_the_budget_check_does_not_depend_on_the_line_endings_of_the_checkout(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, eol: bytes) -> None:
    text = (ROOT / "requirements-lock.txt").read_bytes().replace(b"\r\n", b"\n")
    (tmp_path / "requirements-lock.txt").write_bytes(text.replace(b"\n", eol))
    monkeypatch.setattr(test_m30_paths, "ROOT", tmp_path)  # același fișier, scris de un checkout LF / CRLF
    test_m30_paths.test_the_budget_is_the_measurement_of_this_lock()
