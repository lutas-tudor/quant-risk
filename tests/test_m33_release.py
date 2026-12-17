"""Misiunea 33 — candidatul de lansare publică: datele demo și licențele (E2), fișierele repo-ului public (E3).

Rulează și în repo-ul privat, și în exportul public (după așezare, ``tests/repo_layout.py``): ce verifică aici e
adevărat în ambele.
"""

from __future__ import annotations

import csv
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "samples" / "DEMO.DE.csv"
#: Zilele în care bursele europene sunt închise: o serie reală de pe o bursă nu are rânduri în ele.
EXCHANGE_HOLIDAYS = ("2019-12-25", "2020-01-01", "2020-04-10", "2020-05-01", "2021-12-24")
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "out", "data", "dist", "public_export",
             "node_modules", "validation/data", "validation/work"}


def _demo_rows() -> list[dict[str, str]]:
    with DEMO.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def test_the_demo_prices_are_synthetic() -> None:
    """E2: ``samples/DEMO.DE.csv`` nu e o serie de piață — are rânduri (cu prețuri care se mișcă) în zilele în care
    bursa e închisă, volumul e constant și seria pornește de la ~100. Așa poate fi publicată."""
    rows = _demo_rows()
    assert len(rows) > 1000
    by_date = {r["Date"]: r for r in rows}
    for day in EXCHANGE_HOLIDAYS:
        row = by_date[day]
        assert float(row["High"]) > float(row["Low"]), day  # o zi „închisă” cu prețuri care se mișcă
    assert {r["Volume"] for r in rows} == {"1000000"}
    assert 95.0 <= float(rows[0]["Close"]) <= 105.0
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["Date"]) for r in rows)


def _text_files(suffix: str) -> list[Path]:
    out = []
    for path in ROOT.rglob(f"*{suffix}"):
        rel = path.relative_to(ROOT).as_posix()
        if any(rel == d or rel.startswith(d + "/") or f"/{d}/" in f"/{rel}" for d in SKIP_DIRS):
            continue
        out.append(path)
    return out


def test_no_market_data_file_in_the_repository() -> None:
    """E2: singurul tabel OHLC din repo = datele demo sintetice (prețurile reale stau doar în cache-ul local)."""
    header = re.compile(r"(?i)^\W*(?:date|datetime)?\W*.*\bopen\b.*\bhigh\b.*\blow\b.*\bclose\b")
    ohlc = []
    for path in _text_files(".csv"):
        first = path.read_text(encoding="utf-8-sig", errors="replace").split("\n", 1)[0]
        if header.search(first):
            ohlc.append(path.relative_to(ROOT).as_posix())
    assert ohlc == ["samples/DEMO.DE.csv"], ohlc
    assert not _text_files(".parquet")


def test_the_third_party_file_states_the_data_sources_and_the_copyleft_check() -> None:
    body = (ROOT / "docs" / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert "samples/DEMO.DE.csv` is a synthetic series" in body
    assert "Market data:** none in the repository" in body and "never" in body and "redistributed" in body
    assert "No package is under a GPL, LGPL or AGPL licence." in body
    assert "certifi" in body.split("## Copyleft", 1)[1].split("\n## ", 1)[0]  # MPL-2.0, semnalat


def test_the_streamlit_config_keeps_the_app_local_and_without_usage_statistics() -> None:
    """Afirmațiile „fără telemetrie, doar local” din README / SECURITY: configurarea Streamlit și lansatorul."""
    cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert cfg["browser"]["gatherUsageStats"] is False
    assert cfg["server"]["address"] == "localhost"
    for name in ("tools/launcher.py", "tools/installer.py"):
        assert "--browser.gatherUsageStats=false" in (ROOT / name).read_text(encoding="utf-8"), name


# --------------------------------------------------------------------------- #
# E3 — fișierele repo-ului public (în repo-ul privat: public/X; în export: X)
# --------------------------------------------------------------------------- #
def _public(name: str) -> str:
    import repo_layout

    return repo_layout.public_doc(name).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_readme_says_what_it_is_what_it_is_not_and_the_project_status() -> None:
    en = _flat(_public("README.md"))
    for piece in ("## What it is", "## What it is not", "Project status:** a personal project",
                  "answers come when there is time", "## Limitations", "One instrument, one position, long only",
                  "Real (net) calculations only with an account in EUR", "Windows first", "## For developers",
                  "START_AICI.bat", "reference without an edge", "AUC 0.49", "no warranty"):
        assert piece in en, piece
    ro = _flat(_public("README.ro.md"))
    for piece in ("Starea proiectului:** un proiect personal", "doar long", "doar cu un cont în EUR", "Windows întâi",
                  "fără avantaj", "AUC 0,49", "nicio garanție"):
        assert piece in ro, piece


def test_the_readme_states_the_data_source_and_only_verified_privacy_claims() -> None:
    en = _flat(_public("README.md"))
    assert "Market data come from Yahoo Finance through the `yfinance` library" in en
    assert "for your personal use" in en and "terms of their source" in en
    assert "contains no market data and does not redistribute any" in en
    assert "No telemetry" in en and "`localhost` only" in en
    # afirmațiile de mai sus au acoperire în cod (testul de configurare de mai sus și SECURITY.md)
    assert "never calls an AI model" in en


def test_brokers_doc_and_readme_disclaim_any_affiliation_with_xtb() -> None:
    brokers = _flat(_public("docs/BROKERS.md"))
    assert "not affiliated with, endorsed by or sponsored by XTB" in brokers
    assert "trademarks of their owners" in brokers
    assert "no XTB documents, no tables and no values" in brokers
    # M45: verificarea spune ce compară și ce rămâne citirii (nu „orice valoare”)
    assert "compares the public version with those documents" in brokers
    assert "values written out in words or shown in images are checked by reading" in brokers
    assert "refuses a public version that would contain any value" not in brokers
    assert "the regulatory limits (the leverage caps and the 50% margin close-out level)" in brokers
    en = _flat(_public("README.md"))
    assert "not affiliated with, endorsed or sponsored by XTB" in en and "docs/BROKERS.md" in en


def test_security_reporting_goes_through_github_without_any_address() -> None:
    sec = _flat(_public("SECURITY.md"))
    assert "Security** tab → **Report a vulnerability**" in sec and "There is no e-mail address" in sec
    assert "best-effort" in sec and "## Supported versions" in sec
    assert "@" not in sec
    conduct = _public("CODE_OF_CONDUCT.md")
    assert "@" not in conduct and "Report content" in conduct


def test_issue_templates_have_the_personal_data_checkbox() -> None:
    for name in (".github/ISSUE_TEMPLATE/bug_report.md", ".github/ISSUE_TEMPLATE/question.md"):
        body = _flat(_public(name))
        assert "- [ ] I removed personal data" in body and "Am scos datele personale" in body, name
    contrib = _flat(_public("CONTRIBUTING.md"))
    assert "personal project maintained in spare time" in contrib and "pytest" in contrib and "ruff" in contrib


def test_the_screenshots_are_small_and_carry_no_text_metadata() -> None:
    import repo_layout

    for name in ("wizard", "simple", "detailed"):
        path = repo_layout.public_doc(f"docs/img/{name}.png")
        data = path.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) < 300 * 1024, (name, len(data))
        assert b"tEXt" not in data and b"iTXt" not in data and b"zTXt" not in data, name
