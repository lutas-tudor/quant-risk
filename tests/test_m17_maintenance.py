"""Misiunea 17 — întreținerea (lotul C din auditul M13): pachetul fără teste (A13-35), documentația de dezvoltare
(A13-36 / A13-37), testele robuste (A13-38), duplicările și codul mort (A13-39 / A13-40).
"""

from __future__ import annotations

import datetime as dt
import os
import socket
import sys
from pathlib import Path

import pytest

import clock
import data_quality
import i18n
import repo_layout

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import make_dist  # noqa: E402


# --------------------------------------------------------------------------- #
# A13-35 — pachetul pentru testeri fără teste și unelte de dezvoltare
# --------------------------------------------------------------------------- #
def test_a13_35_package_has_no_tests_or_dev_files() -> None:
    """Defectul: pachetul avea tests/ (103 fișiere), run_fast_tests.bat, requirements-dev.txt; ~7 teste citeau
    validation/ sau START_AICI.bat din rădăcină, iar mediul instalat de uv nu are pip / pytest."""
    files = {p.relative_to(ROOT).as_posix(): b"" for p in (ROOT / "tests").rglob("*.py")}
    files.update({name: b"" for name in ("pytest.ini", "run_fast_tests.bat", "run_fast_tests.ps1",
                                         "requirements-dev.txt", "tools/bench.py", "tools/smoke_streamlit.py")})
    kept = [p for p in files if make_dist.allowed_path(p) is None]
    assert not kept, kept[:5]


def test_a13_35_docs_in_the_package_do_not_point_to_tests() -> None:
    """``docs/importator.md`` (în pachet) arăta spre ``tests/data/other_broker``: exemplul stă acum în ``samples/``."""
    doc = (ROOT / "docs" / "importator.md").read_text(encoding="utf-8")
    assert "tests/data/other_broker" not in doc and "samples/other_broker/mapping.toml" in doc
    assert (ROOT / "samples" / "other_broker" / "mapping.toml").is_file()
    for name, _ in repo_layout.READMES:  # misiunea 23: README-urile după așezare (privat / export public)
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "pip install -r\nrequirements-dev.txt" not in text and "docs/TEHNIC.md" in text


# --------------------------------------------------------------------------- #
# A13-36 / A13-37 — documentația și instrucțiunile de dezvoltare
# --------------------------------------------------------------------------- #
def test_a13_37_dev_requirements_have_psutil_and_pytest() -> None:
    req = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "psutil==" in req and "pytest==" in req and "pyflakes==" in req and "-r requirements-lock.txt" in req


def test_a13_37_tehnic_dev_steps_work_in_a_fresh_clone() -> None:
    tehnic = (ROOT / "docs" / "TEHNIC.md").read_text(encoding="utf-8")
    assert "pip install -r requirements-lock.txt -r requirements-dev.txt" in tehnic
    assert "pip install -r requirements.txt\npytest" not in tehnic and "~8 min" not in tehnic
    assert "--skip-medium" in tehnic and "streamlit run app.py" in tehnic


def test_a13_36_claude_md_has_no_contradicted_statements() -> None:
    path = ROOT / "CLAUDE.md"
    if not path.is_file():  # jurnalul de dezvoltare nu pleacă în pachet
        pytest.skip("CLAUDE.md lipsește")
    text = path.read_text(encoding="utf-8")
    assert "`TARGET_FIRST_THRESHOLD` 40%" not in text and "aplicație (NU în scanare)" not in text
    assert "`mean_over_models` rămâne doar pentru compatibilitate" not in text


# --------------------------------------------------------------------------- #
# A13-38 — testele robuste: ziua fixată, fără rețea, profilele temporare, documentele XTB complete
# --------------------------------------------------------------------------- #
def test_a13_38_the_day_is_fixed_and_price_age_is_off() -> None:
    assert clock.today() == dt.date(2026, 11, 1)
    assert data_quality.today() is None  # vârsta prețurilor oprită (datele sintetice au date fixe)


def test_a13_38_clock_follows_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(clock.TODAY_ENV, "2027-03-05")
    assert clock.today() == dt.date(2027, 3, 5)
    for value in ("off", "nu-e-o-data", ""):
        monkeypatch.setenv(clock.TODAY_ENV, value)
        assert clock.today() == dt.date.today()
    monkeypatch.setenv(clock.TODAY_ENV, "2027-03-05")
    monkeypatch.delenv(data_quality.DATA_AGE_ENV)
    assert data_quality.today() == dt.date(2027, 3, 5)


def test_a13_38_profile_age_uses_the_fixed_day() -> None:
    """Defectul: instantaneele „Pe scurt” depindeau de ziua rulării (90 de zile față de 15.01.2026 al exemplului)."""
    import broker

    res = broker.resolve_instrument_config("SAP.DE", broker.load_broker("example", ROOT / "brokers"), kind="cfd")
    assert any("290 de zile" in w for w in res.warnings)  # 01.11.2026 − 15.01.2026, oricând rulează suita


def test_a13_38_network_is_blocked_but_loopback_works() -> None:
    with pytest.raises(OSError, match="blocked"):
        socket.create_connection(("query2.finance.yahoo.com", 443), timeout=1)
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        client = socket.create_connection(server.getsockname(), timeout=2)
        client.close()
    finally:
        server.close()
    import yfinance

    with pytest.raises(RuntimeError, match="blocked"):
        yfinance.Ticker("SAP.DE").history(period="1mo")


def test_a13_38_default_brokers_are_a_temporary_copy_of_the_example() -> None:
    import broker

    default = Path(os.environ["QUANT_RISK_BROKERS_DIR"])
    assert default != ROOT / "brokers" and broker.list_brokers(default) == ["example"]


def test_a13_38_partial_xtb_folder_is_not_complete(tmp_path: Path) -> None:
    import json

    import wizard

    source = tmp_path / "xtb" / "source"
    source.mkdir(parents=True)
    (source / "fees.pdf").write_bytes(b"%PDF")
    (source / "index.json").write_text(json.dumps({"fees": {"file": "fees.pdf"}}), encoding="utf-8")
    assert wizard.missing_documents(wizard.documents_found(tmp_path / "xtb"))  # testele cu cifre exacte se sar


def test_a13_38_timing_limits_have_room() -> None:
    robust = (ROOT / "tests" / "test_m7_robust.py").read_text(encoding="utf-8")
    beta = (ROOT / "tests" / "test_m7_beta.py").read_text(encoding="utf-8")
    assert "started < 5" not in robust and "elapsed < 30" not in beta


# --------------------------------------------------------------------------- #
# A13-39 / A13-40 — duplicările și codul mort
# --------------------------------------------------------------------------- #
def test_a13_39_one_median_and_one_percent_formatter() -> None:
    import prompt_generator

    scan_src = (ROOT / "scan.py").read_text(encoding="utf-8")
    assert "def mean_or_none" not in scan_src and "expectancy.model_median" in scan_src
    with i18n.using("ro"):
        for x in (0.1234, -0.00001, None, float("nan")):
            assert prompt_generator._pct(x) == i18n.pct(x, 2, True)


def test_a13_40_dead_code_is_gone_and_the_module_name_no_longer_collides() -> None:
    import instrument
    import services

    assert not hasattr(i18n, "reload") and not hasattr(services, "onboarding_needed")
    assert not hasattr(instrument.ExecutionReport, "mean_over_models")
    assert not (ROOT / "validation.py").exists() and (ROOT / "input_checks.py").is_file()
    import input_checks

    with i18n.using("ro"):
        assert input_checks.check_capital(0.0)
