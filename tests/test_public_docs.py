"""Misiunea 23, etapa 3: documentele repo-ului public.

Rulează în ambele așezări: în repo-ul privat citește ``public/<fișier>`` (sursa suprapusă de ``tools/make_public.py``),
în export fișierul de la rădăcină (``repo_layout.public_doc``). Verifică: documentele există, nu au text neterminat
(aceleași reguli ca documentele pachetului), legăturile relative duc la fișiere care există în export, avertismentele
(„nu e sfat financiar”, „nu e afiliat”, „nu atașa date personale”) sunt la locul lor, cifrele validării citate sunt cele
din cod. Metadatele (pyproject, licențele terților): ``test_m23_project.py``; CI-ul: ``test_m23_ci.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import repo_layout
import tail_note
import target_first_note
from test_m71_final import _strip_markdown_code, unfinished

ROOT = repo_layout.ROOT
DOCS = ("README.md", "README.ro.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md",
        "docs/METHODOLOGY.md", "docs/LIMITATIONS.md", "docs/ARCHITECTURE.md", "docs/PRESET_SCHEMA.md", "docs/BROKERS.md",
        ".github/ISSUE_TEMPLATE/bug_report.md", ".github/ISSUE_TEMPLATE/question.md",
        ".github/pull_request_template.md")
#: Misiunea 33: trei capturi (asistentul, „Simple” cu graficul, „Detailed”), pe datele demo sintetice.
IMAGES = ("docs/img/wizard.png", "docs/img/simple.png", "docs/img/detailed.png")
#: Fișierele private sau excluse din export: niciun document public nu are voie să trimită la ele.
NOT_PUBLIC = ("CLAUDE.md", "PROGRESS.md", "RAPORT_LUCRU.md", "README.en.md", "CHANGELOG.en.md", "docs/preset_xtb.md",
              "brokers/adapters/xtb/preset_ro", "tools/preset", "tools/make_public.py", "docs_sursa_m20", "out/",
              "public/")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


def text(name: str) -> str:
    return repo_layout.public_doc(name).read_text(encoding="utf-8")


def exists_in_export(rel: str) -> bool:
    """Un fișier al exportului: suprapus din ``public/`` sau exportat de la rădăcină (în export: doar rădăcina)."""
    rel = rel.rstrip("/")
    return (ROOT / "public" / rel).exists() or (ROOT / rel).exists()


@pytest.mark.parametrize("name", [*DOCS, *IMAGES])
def test_every_public_file_exists(name: str) -> None:
    assert repo_layout.public_doc(name).is_file(), name


@pytest.mark.parametrize("name", DOCS)
def test_no_unfinished_text_and_no_repeated_lines(name: str) -> None:
    raw = text(name)
    problems = unfinished(_strip_markdown_code(raw), name)
    lines = [x.strip() for x in raw.splitlines()]
    problems += [f"{name}: rând repetat: {a}" for a, b in zip(lines, lines[1:])
                 if a and a == b and not set(a) <= set("-=`|# ")]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("name", DOCS)
def test_relative_links_point_to_files_of_the_export(name: str) -> None:
    base = Path(name).parent
    bad = []
    for target in LINK_RE.findall(text(name)):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            continue  # adrese externe, ancore
        rel = (base / target.split("#", 1)[0]).as_posix()
        rel = re.sub(r"(^|/)\./", r"\1", rel)
        while "/../" in f"/{rel}":
            rel = re.sub(r"[^/]+/\.\./", "", rel, count=1)
        if not exists_in_export(rel) or any(rel == p.rstrip("/") or rel.startswith(p) for p in NOT_PUBLIC):
            bad.append(target)
    assert not bad, (name, bad)


def test_the_readmes_carry_the_risk_warning_and_the_non_affiliation() -> None:
    en, ro = text("README.md"), text("README.ro.md")
    assert "Not financial advice" in en and "Not affiliated" in en and "XTB" in en
    assert "Nu e sfat financiar" in ro and "nu e afiliat" in ro
    assert "README.md" in ro  # trimiterea la documentația completă
    assert "Copyright (c)" not in en  # licența: o singură sursă (LICENSE), fără titular copiat în README


def test_the_quoted_validation_figures_are_the_ones_in_the_code() -> None:
    """Cifrele din README vin din aceleași constante ca aplicația (testate față de validation/out)."""
    en = " ".join(text("README.md").split())
    small = tail_note.CALIBRATION[("all", 0.0)]
    assert f"{small.observed:.1%}" in en and f"{small.predicted:.1%}" in en
    lo, hi = tail_note.DOMAIN_DEPTH
    assert f"{lo:.0%}"[:-1] + "–" + f"{hi:.0%}" in en  # „10–25%”
    assert f"{tail_note.DOMAIN_BARS[0]}–{tail_note.DOMAIN_BARS[1]}" in en
    assert f"{target_first_note.N_EVENTS:,}" in en and f"{target_first_note.N_INSTRUMENTS}" in en
    assert target_first_note.TEST_FROM.isoformat() in en


def test_issue_templates_ask_for_no_personal_data() -> None:
    for name in (".github/ISSUE_TEMPLATE/bug_report.md", ".github/ISSUE_TEMPLATE/question.md"):
        body = text(name)
        assert "Do not attach personal data" in body and "Nu atașa date personale" in body, name
    security = text("SECURITY.md")
    assert "Do not include personal data" in security and "privately" in security
