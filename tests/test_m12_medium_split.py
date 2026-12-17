"""Misiunea 12, etapa 5: lista testelor „medium” (``tests/medium_tests.txt``) e validă — fiecare ID numește un test
existent, nicio dublură, niciun test deja „slow”; markerul e declarat și scripturile suitei rapide îl sar."""

from __future__ import annotations

import re
from pathlib import Path

from medium_split import MEDIUM_TESTS, medium_ids

ROOT = Path(__file__).resolve().parents[1]


def test_every_medium_id_names_an_existing_test_that_is_not_already_slow() -> None:
    lines = [x.strip() for x in MEDIUM_TESTS.read_text(encoding="utf-8").splitlines()
             if x.strip() and not x.lstrip().startswith("#")]
    ids = medium_ids()
    assert ids and len(lines) == len(ids)  # fără dubluri
    for node in ids:
        path, _, name = node.partition("::")
        func = name.split("[")[0]
        source = (ROOT / path).read_text(encoding="utf-8")
        m = re.search(rf"((?:^@.*\n)*)^def {re.escape(func)}\(", source, re.M)
        assert m, node  # testul există
        assert "pytest.mark.slow" not in m.group(1), node  # „slow” e deja în afara suitei rapide


def test_marker_is_declared_and_fast_scripts_skip_it() -> None:
    ini = (ROOT / "pytest.ini").read_text(encoding="utf-8")
    assert re.search(r"^\s+medium:", ini, re.M) and re.search(r"^\s+slow:", ini, re.M)
    for script in ("run_fast_tests.bat", "run_fast_tests.ps1"):
        assert '-m "not slow" --skip-medium' in (ROOT / script).read_text(encoding="utf-8"), script
