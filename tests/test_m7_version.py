"""Misiunea 7, etapa 3–4: versiunea unică peste tot, textele „Despre și limite”, șablonul de feedback A–H identic în
aplicație, documente și pachetul de feedback, ghidul testerului."""

from __future__ import annotations

import sys
from pathlib import Path

import about
import demo
import repo_layout
from disclaimer import NOT_ADVICE_HTML
from report_markdown import report_markdown
from version import BETA_LABEL, VERSION_TEXT, __version__

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import review_pack  # noqa: E402


def test_one_version_everywhere(tmp_path: Path) -> None:
    assert __version__ == "0.9.5" and BETA_LABEL == "Beta 0.9.5" and __version__ in VERSION_TEXT
    res = demo.run_demo(tmp_path, n_paths=300)
    assert VERSION_TEXT in res.html_path.read_text(encoding="utf-8")  # raport (antet + banda de sus)
    assert f"Program: {VERSION_TEXT}" in res.prompt  # prompt: rândul „Program” din antet
    assert VERSION_TEXT in report_markdown(res.prompt, "X")
    assert VERSION_TEXT in NOT_ADVICE_HTML  # toate rapoartele HTML (scanare, calibrare, derive)
    pack = review_pack.build_pack(tmp_path / "d", tmp_path / "r", tmp_path / "x.log", tmp_path / "b",
                                  tmp_path / "i.toml")
    assert VERSION_TEXT in pack
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## {__version__} — {BETA_LABEL}" in changelog


def test_about_texts_cover_the_required_points() -> None:
    assert about.LICENSE_TEXT.startswith("MIT License")  # licența aleasă de autor (misiunea 7.1)
    assert "yfinance" in about.DATA_SOURCE and "fără redistribuire" in about.DATA_SOURCE.replace("nu le redistribui",
                                                                                              "fără redistribuire")
    assert "XTB" in about.NOT_AFFILIATED and "TradingView" in about.NOT_AFFILIATED
    assert "nimic" in about.NO_TELEMETRY
    limits = " ".join(about.KNOWN_LIMITS).lower()
    for word in ("long", "un singur instrument", "eur", "valutar", "intraday", "dividendele", "spread"):
        assert word in limits, word
    # misiunea 33: o adresă în repo-ul privat (pilotul), GitHub Issues în repo-ul public (fără nicio adresă)
    assert about.FEEDBACK_CHANNEL.strip() and ("@" in about.FEEDBACK_CHANNEL or "GitHub" in about.FEEDBACK_CHANNEL)


def test_feedback_template_a_to_h_is_the_same_everywhere(tmp_path: Path) -> None:
    keys = [k for k, _ in about.FEEDBACK_TEMPLATE]
    assert keys == list("ABCDEFGH")
    lines = [f"- {k}. {text}:" for k, text in about.FEEDBACK_TEMPLATE]
    sablon = (ROOT / "SABLON_FEEDBACK.md").read_text(encoding="utf-8")
    # misiunea 23: README-ul pilotului (cu șablonul) nu e în exportul public; acolo rămân SABLON_FEEDBACK.md și pachetul
    readme = sablon if repo_layout.PUBLIC_LAYOUT else (ROOT / "README.md").read_text(encoding="utf-8")
    pack = review_pack.build_pack(tmp_path / "d", tmp_path / "r", tmp_path / "x.log", tmp_path / "b",
                                  tmp_path / "i.toml")
    for line in lines:
        assert line in sablon and line in readme and line in pack, line


def test_tester_guide_has_the_required_steps() -> None:
    guide = (ROOT / "GHID_TESTER.md").read_text(encoding="utf-8")
    # misiunea 7.4, 4.2: un dublu-click, SmartScreen, durata, asistentul, oprirea, timpii, --doctor; durata = „2–10
    # minute” ca README / CITESTE / START_AICI (misiunea 14, A13-34: „5–10” stătea lângă „circa 2 minute”)
    for needed in ("Extrage tot", "START_AICI.bat", "Mai multe informații", "Rulează oricum", "2–10 minute",
                   "Asistentul", "închizi fereastra de comandă", "40 de secunde", "2–3 minute", "--doctor",
                   "SABLON_FEEDBACK.md", "pachetul de feedback", "certutil -hashfile"):
        assert needed in guide, needed
    for gone in ("Add python.exe to PATH", "install.bat", "run_app.bat", "python.org"):  # nimic de instalat de mână
        assert gone not in guide, gone
    assert guide.count("\n") < 80  # o pagină
    for test in ("Un setup real", "Comparația cu platforma brokerului", "O intrare greșită"):
        assert test in guide
