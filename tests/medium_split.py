"""Lista testelor „medium” (misiunea 12), separat de ``conftest.py``: o sesiune comună cu ``validation/tests`` are două
module numite ``conftest`` (misiunea 39, E2)."""
from __future__ import annotations

from pathlib import Path

#: Misiunea 12: testele „medium” (în suita completă, nu în cea rapidă) — ID-urile din ``tests/medium_tests.txt``, alese
#: după duratele măsurate; markerul se adaugă la colectare, deci niciun fișier de test nu se schimbă. Suita rapidă:
#: ``-m "not slow" --skip-medium`` (``run_fast_tests``) sau, echivalent, ``-m "not slow and not medium"``.
MEDIUM_TESTS = Path(__file__).with_name("medium_tests.txt")


def medium_ids() -> set[str]:
    lines = MEDIUM_TESTS.read_text(encoding="utf-8").splitlines() if MEDIUM_TESTS.is_file() else []
    return {x.strip() for x in lines if x.strip() and not x.lstrip().startswith("#")}
