"""Misiunile 23 și 33: CI-ul gratuit al repo-ului public (``.github/workflows/ci.yml``, doar în export:
``public/.github`` în repo-ul privat) — fără secrete, fără publicare, permisiuni de citire; Windows întâi (pachetele
fixate din lock, ruff, pyflakes, scanarea de scurgeri, suita rapidă), Linux experimental; nicio dependență de fișierele
excluse din export. Misiunea 33: sintaxa YAML verificată și la rulare (cu PyYAML, dacă e instalat)."""

from __future__ import annotations

import re

import pytest

import repo_layout

WORKFLOW = ".github/workflows/ci.yml"
#: Fișierele care nu există în export: CI-ul nu are voie să depindă de ele.
EXCLUDED = ("CLAUDE.md", "PROGRESS.md", "RAPORT_LUCRU.md", "README.en.md", "preset_ro", "tools/preset",
            "make_public", "docs_sursa_m20", "public/")


def text(name: str = WORKFLOW) -> str:
    return repo_layout.public_doc(name).read_text(encoding="utf-8")


def _job(body: str, name: str) -> str:
    """Textul unui job: de la rândul ``  name:`` până la următorul rând de același nivel (alt job)."""
    lines = body.splitlines()
    start = lines.index(f"  {name}:")
    end = next((i for i in range(start + 1, len(lines)) if re.fullmatch(r"  [A-Za-z][\w-]*:", lines[i])), len(lines))
    return "\n".join(lines[start:end])


def test_one_workflow_with_no_secrets_no_publishing_and_no_excluded_file() -> None:
    assert not repo_layout.public_doc(".github/workflows/tests.yml").exists()  # misiunea 33: un singur workflow
    assert not repo_layout.public_doc(".github/workflows/lint.yml").exists()
    body = text()
    assert "secrets." not in body and "GITHUB_TOKEN" not in body
    for publish in ("pypi-publish", "twine", "gh release", "docker push", "upload-artifact", "git push"):
        assert publish not in body.lower(), publish
    assert "permissions:\n  contents: read" in body
    for path in EXCLUDED:
        assert path not in body, path


def test_windows_runs_the_lock_install_ruff_pyflakes_the_leak_scan_and_the_fast_suite() -> None:
    body = text()
    win = _job(body, "windows")
    assert "runs-on: windows-latest" in win and "continue-on-error" not in win
    assert "shell: bash" in win  # pyflakes *.py: PowerShell nu expandează modelul
    steps = ("pip install -r requirements-dev.txt", "ruff check .", "pyflakes *.py tests brokers tools validation",
             "tools/leak_scan.py . --quiet --no-history-terms --public-strings",
             'pytest -m "not slow" --skip-medium')
    where = [win.index(s) for s in steps]
    assert where == sorted(where), steps  # instalarea întâi, apoi verificările, suita la final
    assert 'python-version: "3.12"' in win and "cache: pip" in win
    dev = repo_layout.ROOT.joinpath("requirements-dev.txt").read_text(encoding="utf-8")
    assert "-r requirements-lock.txt" in dev and "ruff==" in dev and "pyflakes==" in dev  # versiunile fixate


def test_linux_is_an_experimental_job_with_the_same_suite() -> None:
    lin = _job(text(), "linux")
    assert "runs-on: ubuntu-latest" in lin and "continue-on-error: true" in lin
    assert "pip install -r requirements-dev.txt" in lin and 'pytest -m "not slow" --skip-medium' in lin


def test_the_workflow_is_valid_yaml_with_the_expected_jobs() -> None:
    yaml = pytest.importorskip("yaml", reason="PyYAML nu e instalat (nu e o dependență a programului)")
    data = yaml.safe_load(text())
    triggers = data.get("on", data.get(True))  # PyYAML citește cheia „on” ca True
    assert set(triggers) == {"push", "pull_request", "workflow_dispatch"}
    assert set(data["jobs"]) == {"windows", "linux"}
    for job in data["jobs"].values():
        assert all("run" in step or "uses" in step for step in job["steps"])
