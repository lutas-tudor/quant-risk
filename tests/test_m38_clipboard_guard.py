"""Misiunea 38 (E1): clipboard-ul real nu poate fi atins din teste (``tests/clipboard_guard.py``).

Niciun test de aici nu apelează clipboard-ul: garda e verificată prin identitate, iar cazurile „un apel înghițit” rulează
pytest în alt proces, cu funcțiile pyperclip făcute inerte ÎNAINTE de orice (regula M8.1: un test roșu nu face acțiunea
periculoasă nici cât timp garda lipsește).
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pyperclip
import pytest

import services

ROOT = Path(__file__).resolve().parents[1]
GUARDED = ("copy", "paste", "determine_clipboard", "set_clipboard")


def _guarded() -> dict[str, bool]:
    return {n: bool(getattr(getattr(pyperclip, n), "qr_clipboard_guard", False)) for n in GUARDED}


@pytest.fixture(scope="module")
def module_state() -> dict[str, bool]:
    return _guarded()  # fixture-urile pe modul rulează înaintea celor pe funcție


def test_the_clipboard_functions_are_guarded_also_in_module_fixtures(module_state: dict[str, bool]) -> None:
    assert _guarded() == dict.fromkeys(GUARDED, True)
    assert module_state == dict.fromkeys(GUARDED, True)


def test_a_legitimate_double_still_works_and_the_guard_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    box: list[str] = []
    with monkeypatch.context() as m:
        m.setattr(pyperclip, "copy", box.append)
        assert services.copy_to_clipboard("a") == (True, None) and box == ["a"]
    assert _guarded()["copy"]


_PRELUDE = """
import sys
import pyperclip
for name in ("copy", "paste", "determine_clipboard", "set_clipboard"):
    setattr(pyperclip, name, lambda *a, **k: None)  # inert: clipboard-ul real nu e atins nici fara garda
import pytest
sys.exit(pytest.main(sys.argv[1:]))
"""

_SWALLOWED = '''
import threading

import pytest

import services


@pytest.fixture(scope="module")
def from_a_module_fixture():
    try:
        services.copy_to_clipboard("x")
    except BaseException:
        pass


def test_direct():
    try:
        services.copy_to_clipboard("x")
    except BaseException:
        pass


def test_job():
    import jobs

    jobs.Job("analysis", "x").start(lambda job: services.copy_to_clipboard("x"))._thread.join()


def test_module_fixture(from_a_module_fixture):
    pass


def test_clean():
    pass
'''

_AT_IMPORT = '''
import services

try:
    services.copy_to_clipboard("x")
except BaseException:
    pass


def test_clean():
    pass
'''


def _nested(tmp_path: Path, source: str) -> subprocess.CompletedProcess[str]:
    file = tmp_path / "test_nested.py"
    file.write_text(source, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "tests"), str(ROOT)]), "PYTHONIOENCODING": "utf-8",
           "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-c", _PRELUDE, str(file), "-q", "-p", "conftest", "-p", "no:cacheprovider",
                           "--rootdir", str(tmp_path), "--basetemp", str(tmp_path / "bt"), "-rfE"],
                          cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=300)


def test_a_swallowed_clipboard_call_fails_the_test_that_made_it(tmp_path: Path) -> None:
    done = _nested(tmp_path, _SWALLOWED)
    out = done.stdout + done.stderr
    assert done.returncode == 1, out
    for name in ("test_direct", "test_job", "test_module_fixture"):
        assert any(line.startswith(("FAILED", "ERROR")) and name in line for line in out.splitlines()), (name, out)
    assert not any(line.startswith(("FAILED", "ERROR")) and "test_clean" in line for line in out.splitlines()), out
    assert "clipboard" in out


def test_a_clipboard_call_while_collecting_fails_the_run(tmp_path: Path) -> None:
    done = _nested(tmp_path, _AT_IMPORT)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "clipboard" in done.stdout + done.stderr


def test_check_fails_with_the_recorded_call() -> None:
    import clipboard_guard

    assert _guarded()["copy"]  # nu se apelează nimic decât dacă e chiar garda
    with pytest.raises(clipboard_guard.RealClipboardTouched):
        pyperclip.copy("x")
    with pytest.raises(pytest.fail.Exception, match="pyperclip.copy"):
        clipboard_guard.check()
    clipboard_guard.check()  # raportat o singură dată


#: Orice alt drum spre clipboard în codul produsului (garda nu le-ar vedea).
_ROUTES = (".to_clipboard(", ".read_clipboard(", "clip.exe", "Set-Clipboard", "win32clipboard", "SetClipboardData",
           "OpenClipboard", "clipboard_append", "execCommand", "navigator.clipboard")


def test_the_product_reaches_the_clipboard_only_through_pyperclip() -> None:
    sources = [p for p in ROOT.glob("*.py")] + [p for d in ("brokers", "tools") for p in (ROOT / d).rglob("*.py")]
    users = []
    for path in sources:
        text = path.read_text(encoding="utf-8")
        assert not [r for r in _ROUTES if r in text], path
        if "pyperclip" in text and "import pyperclip" in text:
            users.append(path.name)
    assert sorted(users) == ["prompt_generator.py", "services.py"]


def _literals(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def test_no_test_starts_a_process_that_could_copy() -> None:
    """Procesele-copil nu moștenesc garda: niciun test nu pornește graficul / aplicația, iar ``analyze.py`` rulat ca proces
    are ``--no-clipboard``. Misiunea 39 (E2): și în ``validation/tests``, cu toate textele funcției care pornește procesul
    (comanda poate fi într-o variabilă)."""
    started = []
    for path in [*(ROOT / "tests").glob("*.py"), *(ROOT / "validation" / "tests").glob("*.py")]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        scopes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr in ("run", "Popen", "call", "check_call", "check_output")
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == "subprocess"):
                continue
            inside = [f for f in scopes if f.lineno <= call.lineno <= (f.end_lineno or f.lineno)]
            words = _literals(min(inside, key=lambda f: (f.end_lineno or 0) - f.lineno) if inside else call)
            # comanda poate fi într-o variabilă a funcției (incidentul M37: main.py --headless)
            scripts = [w for w in words if len(w) < 200]  # nu docstring-uri / texte lungi
            assert not any(w == "streamlit" or w.endswith(("main.py", "app.py")) for w in scripts), (path.name, call.lineno)
            if any(w.endswith("analyze.py") for w in scripts) or any("analyze.py" in w for w in _literals(call)):
                started.append(path.name)
                assert "--no-clipboard" in words, (path.name, call.lineno)
    assert started  # verificarea chiar vede un proces ``analyze.py`` (altfel e vidă)


def test_every_test_folder_installs_the_guard() -> None:
    """Misiunea 39 (E2): fiecare folder cu teste are un conftest care pune garda (``validation/tests`` se rulează separat)."""
    folders = {p.parent for d in ("tests", "validation") for p in (ROOT / d).rglob("test_*.py")}
    assert ROOT / "validation" / "tests" in folders
    for folder in folders:
        conftest = folder / "conftest.py"
        assert conftest.is_file() and "clipboard_guard.install()" in conftest.read_text(encoding="utf-8"), folder


_VALIDATION = """
import services


def test_swallowed():
    try:
        services.copy_to_clipboard("x")
    except BaseException:
        pass


def test_clean():
    pass
"""


def test_a_swallowed_call_fails_the_validation_tests_too(tmp_path: Path) -> None:
    import shutil

    (tmp_path / "validation" / "tests").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    shutil.copy(ROOT / "tests" / "clipboard_guard.py", tmp_path / "tests")
    conftest = ROOT / "validation" / "tests" / "conftest.py"
    if conftest.is_file():
        shutil.copy(conftest, tmp_path / "validation" / "tests")
    nested = tmp_path / "validation" / "tests" / "test_nested.py"
    nested.write_text(_VALIDATION, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("QUANT_RISK_CLIPBOARD", None)
    done = subprocess.run([sys.executable, "-c", _PRELUDE, str(nested), "-q", "-p", "no:cacheprovider", "--rootdir",
                           str(tmp_path), "--basetemp", str(tmp_path / "bt"), "-rfE"], cwd=tmp_path, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    assert done.returncode == 1, done.stdout + done.stderr
    bad = [x for x in done.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))]
    assert any("test_swallowed" in x for x in bad) and not any("test_clean" in x for x in bad), done.stdout
