"""Misiunea 41, runda globală 1: (1) testul E4 nu lasă un import nefolosit (pasul pyflakes din CI); (2) ``brokers.check``
afișează sursa confirmării ca text, nu codul stabil scris de asistent (F2); (3) N2: nota „sursa s-a schimbat” rămâne pe
toată rularea care a reconstruit (și lângă o actualizare eșuată, ca în misiunea 39 — testul M39 readus la forma lui),
nu doar 10 minute (o scanare lungă cu ``--report-top`` o pierdea în rapoartele ei).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pyflakes.api
import pyflakes.reporter

import broker
import i18n
from brokers.check import platform_lines
from test_m41_e2_profile import _profile

ROOT = Path(__file__).resolve().parents[1]


def test_the_mission_tests_pass_pyflakes() -> None:
    import io

    out = io.StringIO()
    rep = pyflakes.reporter.Reporter(out, out)
    for name in ("test_m41_e1.py", "test_m41_e2_lang.py", "test_m41_e2_profile.py", "test_m41_e2_review.py",
                 "test_m41_e3.py", "test_m41_e4.py", "test_m41_e5.py"):
        pyflakes.api.checkPath(str(ROOT / "tests" / name), rep)
    assert out.getvalue() == ""


def test_broker_check_shows_the_source_text_not_the_code(tmp_path: Path) -> None:
    brokers = _profile(tmp_path, "app:account_wizard")
    for lang in ("ro", "en"):
        with i18n.using(lang):
            line = " ".join(str(x) for x in platform_lines(broker.load_broker("demo_b", brokers), dt.date(2026, 11, 1), 90))
            assert "app:" not in line and str(i18n.t("wizard.confirm_source")) in line, line
