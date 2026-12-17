"""Misiunea 36 (E1): testele nu scriu în folderele reale ale proiectului, nici din fixture-urile pe modul.

Constatarea (verificarea finală M35): ``tests/test_levels_grid.py`` și ``tests/test_levels_text.py`` au fixture-uri
``scope="module"`` care rulează analize ÎNAINTEA fixture-urilor autouse pe funcție din ``conftest.py``; fără
``QUANT_RISK_RUNS_DIR``, ``run_archive`` arhiva în ``out/runs`` relativ la folderul curent (din repo: arhiva reală).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
#: Fișierele cu fixture-uri pe modul care rulează analize complete (arhivate).
MODULE_FIXTURE_FILES = ("tests/test_levels_grid.py", "tests/test_levels_text.py")


@pytest.fixture(scope="module")
def module_scope_paths() -> dict[str, Path]:
    """Căile implicite văzute de un fixture pe modul (înaintea fixture-urilor pe funcție)."""
    import console
    import datahome
    import run_archive

    return {
        "runs": run_archive.runs_dir(),
        "logs": console.log_path().parent,
        "data": datahome.data_dir(),
        "cache": datahome.cache_dir(),
        "reports": datahome.reports_dir(),
        "feedback": Path(os.environ.get("QUANT_RISK_FEEDBACK_DIR") or "feedback"),
    }


@pytest.mark.parametrize("name", ["runs", "logs", "data", "cache", "reports", "feedback"])
def test_module_scope_fixtures_see_temporary_folders(module_scope_paths: dict[str, Path], name: str,
                                                     tmp_path_factory: pytest.TempPathFactory) -> None:
    """Un fixture pe modul nu are voie să vadă folderele implicite (relative la folderul curent = repo-ul): doar
    foldere din directorul temporar al sesiunii pytest (``--basetemp`` poate fi și el în repo, ca în worktree)."""
    path = module_scope_paths[name]
    base = tmp_path_factory.getbasetemp().resolve()
    assert path.is_absolute() and path.resolve().is_relative_to(base), f"{name}: {path}"


@pytest.fixture(scope="module")
def module_scope_network() -> tuple[str, str]:
    """Rețeaua și yfinance, văzute dintr-un fixture pe modul. Fără nicio cerere: se verifică doar ce funcții sunt
    instalate (blocarea din ``conftest.py`` sau cele reale), ca testul să nu iasă în rețea cât timp defectul există."""
    import socket

    fake = sys.modules.get("yfinance")
    yf = "blocked" if fake is not None and getattr(fake, "__file__", None) is None else "real"
    net = "blocked" if getattr(socket.socket.connect, "__module__", "") == "conftest" else "real"
    return yf, net


def test_module_scope_fixtures_have_no_network(module_scope_network: tuple[str, str]) -> None:
    assert module_scope_network == ("blocked", "blocked")


def _listing(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")) if folder.is_dir() else []


@pytest.mark.slow
def test_module_fixture_files_leave_out_runs_unchanged(tmp_path: Path) -> None:
    """Testul cerut de misiune: cele două fișiere, rulate într-un subproces, lasă ``out/runs`` neschimbat.

    Folderul curent al subprocesului e unul temporar (nu repo-ul): cât timp defectul există, scrierea ajunge acolo, nu
    în arhiva reală; ``out/runs`` al repo-ului e verificat și el (înainte / după)."""
    cwd = tmp_path / "cwd"
    (cwd / "out" / "runs").mkdir(parents=True)
    real_before = _listing(REPO / "out" / "runs")
    env = {k: v for k, v in os.environ.items() if not k.startswith("QUANT_RISK_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-m", "pytest", *[str(REPO / f) for f in MODULE_FIXTURE_FILES], "-q",
           "-p", "no:cacheprovider", "--rootdir", str(REPO), "-c", str(REPO / "pytest.ini"),
           "--basetemp", str(tmp_path / "bt")]
    done = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=900)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert _listing(cwd / "out" / "runs") == [], "arhivat în out/runs al folderului curent"
    assert not (cwd / "logs").exists() and not (cwd / "reports").exists() and not (cwd / "data").exists()
    assert _listing(REPO / "out" / "runs") == real_before


def test_r6_each_test_has_its_own_reports_and_feedback_folders(tmp_path: Path) -> None:
    """Revizuirea M36 (r6): fixture-ul pe funcție ștergea ``QUANT_RISK_REPORTS_DIR`` / ``QUANT_RISK_FEEDBACK_DIR``, deci
    în fiecare test rapoartele și pachetul de feedback mergeau implicit în ``reports/`` / ``feedback/`` ale repo-ului."""
    import datahome

    assert datahome.reports_dir().resolve().is_relative_to(tmp_path.resolve())
    assert Path(os.environ["QUANT_RISK_FEEDBACK_DIR"]).resolve().is_relative_to(tmp_path.resolve())
