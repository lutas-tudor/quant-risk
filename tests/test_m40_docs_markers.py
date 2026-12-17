"""Misiunea 40 (E6): comenzile din documente și marcajele autorului.

F7: comanda `.venv\\Scripts\\python …` din README, importator, șablon și pagina „Calibrare” nu mergea într-o instalare nouă
(mediul e în %LOCALAPPDATA%\\qr din misiunea 30) — acum `.\\run_python.bat`, care alege mediul ca START_AICI.bat.
F12: marcajul `TODO_<autor>_xStation_cale` din ghid trecea de make_dist printr-o excepție; acum e permis doar în
brokers/adapters/*/help.toml (unde ajutorul cu marcaj nu se afișează), oriunde altundeva pachetul e refuzat.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import i18n
import repo_layout

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import make_dist  # noqa: E402

OLD = re.compile(r"^\s*`?\.venv\\Scripts\\python\b", re.M)
NEW = ".\\run_python.bat "
MARK = "TODO_" + "AUTOR_xStation_cale"


def package_docs() -> list[Path]:
    files = [ROOT / "docs" / "importator.md", ROOT / "brokers" / "_template" / "profile.toml"]
    if not repo_layout.PUBLIC_LAYOUT:  # exportul public are README-ul lui (clona: mediul .venv din folderul repo-ului)
        files += [ROOT / "README.md", ROOT / "README.en.md"]
    return [f for f in files if f.is_file()]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_package_commands_use_the_program_environment(lang: str) -> None:
    for f in package_docs():
        text = f.read_text(encoding="utf-8")
        assert not OLD.search(text), (f.name, OLD.search(text))
    with i18n.using(lang):
        for key in ("app.page_calibration.python_backtest_py", "app.drift_comparison.python_backtest_py"):
            assert str(i18n.t(key, journal_db="j", cache_dir="c")).startswith(NEW + "backtest.py "), key


def test_run_python_bat_applies_the_start_aici_rule() -> None:
    raw = (ROOT / "run_python.bat").read_bytes()
    assert raw.isascii() and b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    bat, start = raw.decode("ascii").lower(), (ROOT / "START_AICI.bat").read_text(encoding="ascii").lower()
    for needed in ('set "qr_venv=%qr_app%\\.venv"', 'if exist "%qr_app%\\.venv\\pyvenv.cfg" goto env_chosen',
                   'set /p qr_env_id=<"%qr_app%\\env_id.txt"', 'set "qr_base=%localappdata%\\qr"',
                   'set "qr_venv=%qr_base%\\%qr_env_id%\\venv"', 'set "qr_py=%qr_venv%\\scripts\\python.exe"',
                   "if defined qr_env_inside goto env_chosen"):
        assert needed in bat and needed in start, needed
    assert "uv" not in re.sub(r"^rem .*$", "", bat, flags=re.M).split(), "lansatorul nu instalează nimic"


@pytest.mark.skipif(os.name != "nt", reason="fișier .bat")
def test_run_python_bat_without_an_environment_says_what_to_do(tmp_path: Path) -> None:
    pkg = tmp_path / "pk"
    pkg.mkdir()
    (pkg / "run_python.bat").write_bytes((ROOT / "run_python.bat").read_bytes())
    (pkg / "env_id.txt").write_text("py312-test\n", encoding="ascii")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("QR_ENV_INSIDE", "QR_DRY")}
    env["LOCALAPPDATA"] = str(tmp_path / "local")
    comspec = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
    got = subprocess.run([comspec, "/c", str(pkg / "run_python.bat"), "probe.py"], capture_output=True, env=env,
                         timeout=60)
    out = got.stdout.decode("ascii", errors="replace")
    assert got.returncode == 1 and "START_AICI.bat" in out, out
    venv = pkg / ".venv" / "Scripts"  # mediul din pachet (rezerva: calea temporară e prea lungă pentru LOCALAPPDATA)
    venv.mkdir(parents=True)
    (pkg / ".venv" / "pyvenv.cfg").write_bytes(b"home = x" + bytes([10]))
    (venv / "python.exe").write_bytes(b"")
    env["QR_DRY"] = "1"
    got = subprocess.run([comspec, "/c", str(pkg / "run_python.bat"), "probe.py", "X"], capture_output=True, env=env,
                         timeout=60)
    out = got.stdout.decode("ascii", errors="replace")
    assert got.returncode == 0 and str(venv / "python.exe").lower() in out.lower() and "probe.py X" in out, out


def test_the_docs_say_where_the_environment_is() -> None:
    names = ["GHID_TESTER.md", "GHID_TESTER.en.md"] + ([] if repo_layout.PUBLIC_LAYOUT else ["README.md", "README.en.md"])
    for name in names:
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "totul în folderul lui" not in text and "all inside its own folder" not in text, name  # i18n: date
        assert "mediul `program\\.venv`" not in text and "`program\\.venv` environment" not in text, name  # i18n: date
        if not repo_layout.PUBLIC_LAYOUT:
            assert "%LOCALAPPDATA%\\qr" in text, name


def test_make_dist_refuses_a_marker_outside_a_broker_help() -> None:
    marker = f"calea: {MARK}\n".encode()
    files = {"GHID_TESTER.md": b"x\n" + marker, "brokers/adapters/xtb/help.toml": marker, "docs/x.md": marker}
    _, findings, _ = make_dist.check(files, [])
    found = sorted({f.path for f in findings if f.kind == "marker"})
    assert found == ["GHID_TESTER.md", "docs/x.md"], [(f.path, f.kind) for f in findings]


def test_the_guides_have_no_marker() -> None:
    for name in ("GHID_TESTER.md", "GHID_TESTER.en.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"TODO_[A-Z]+_xStation_cale", text), name


# --------------------------------------------------------------------------- #
# Revizuirea E6
# --------------------------------------------------------------------------- #
def _bat(pkg: Path, *args: str, env: dict[str, str], cwd: Path | None = None) -> tuple[int, str]:
    comspec = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
    got = subprocess.run([comspec, "/d", "/c", str(pkg / "run_python.bat"), *args], capture_output=True, env=env,
                         timeout=60, cwd=str(cwd or pkg))
    return got.returncode, (got.stdout + got.stderr).decode("ascii", errors="replace")


def _pkg(root: Path, venv: bool = True) -> Path:
    pkg = root / "program"
    pkg.mkdir(parents=True)
    (pkg / "run_python.bat").write_bytes((ROOT / "run_python.bat").read_bytes())
    (pkg / "env_id.txt").write_text("py312-test\n", encoding="ascii")
    if venv:
        (pkg / ".venv" / "Scripts").mkdir(parents=True)
        (pkg / ".venv" / "pyvenv.cfg").write_bytes(b"home = x" + bytes([10]))
        (pkg / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    return pkg


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("QR_ENV_INSIDE", "QR_DRY")}
    env.update(extra)
    return env


@pytest.mark.skipif(os.name != "nt", reason="fișier .bat")
def test_run_python_bat_works_with_parentheses_in_the_path_and_in_an_argument(tmp_path: Path) -> None:
    """Revizuirea E6: „quant_risk (1)” (a doua dezarhivare) sau un argument cu „)” — cmd nu mai închide blocul înainte."""
    pkg = _pkg(tmp_path / "quant_risk (1)")
    rc, out = _bat(pkg, "probe.py", "a)b", env=_env(QR_DRY="1", LOCALAPPDATA=str(tmp_path / "local")))
    assert rc == 0 and "quant_risk (1)" in out and "a)b" in out, out


@pytest.mark.skipif(os.name != "nt", reason="fișier .bat")
def test_run_python_bat_clears_the_python_variables(tmp_path: Path) -> None:
    pkg = _pkg(tmp_path / "pk")
    rc, out = _bat(pkg, "x.py", env=_env(QR_DRY="1", LOCALAPPDATA=str(tmp_path / "local"), PYTHONHOME="H",
                                         PYTHONPATH="P", VIRTUAL_ENV="V"))
    assert rc == 0 and "PYTHONHOME=;PYTHONPATH=;VIRTUAL_ENV=" in out, out


@pytest.mark.skipif(os.name != "nt", reason="fișier .bat")
def test_run_python_bat_uses_the_environment_under_localappdata_only_when_it_exists(tmp_path: Path) -> None:
    """Baza scurtă (relativă la folderul curent, ca să rămână sub 80 de caractere): mediul de acolo, dacă folderul
    ``<id>`` există; altfel rezerva ``.venv`` (sau mesajul)."""
    pkg = _pkg(tmp_path / "pk", venv=False)
    venv = tmp_path / "L" / "qr" / "py312-test" / "venv" / "Scripts"
    rc, out = _bat(pkg, "x.py", env=_env(QR_DRY="1", LOCALAPPDATA="L"), cwd=tmp_path)
    assert rc == 1 and "START_AICI.bat" in out, out  # folderul <id> lipsește, iar .venv nu există
    venv.mkdir(parents=True)
    (venv / "python.exe").write_bytes(b"")
    rc, out = _bat(pkg, "x.py", env=_env(QR_DRY="1", LOCALAPPDATA="L"), cwd=tmp_path)
    assert rc == 0 and r"QR_PY=L\qr\py312-test\venv\Scripts\python.exe" in out, out


@pytest.mark.parametrize("name", ["Ion", "ion", "ION2", "AUTOR", "ANA-MARIA", "A.B"])
def test_make_dist_refuses_a_marker_with_any_name_and_any_encoding(name: str) -> None:
    marker = "TODO_" + name + "_xStation_cale"
    files = {"docs/a.md": f"{marker}\n".encode(), "docs/b.md": f"{marker}\n".encode("utf-16"),
             "brokers/adapters/xtb/help.toml": f'[where.ro]\nspread = "{marker}_spread"\n'.encode(),
             "brokers/adapters/xtb/sub/help.toml": f"{marker}\n".encode(),
             "brokers/adapters/help.toml": f"{marker}\n".encode()}
    _, findings, _ = make_dist.check(files, [])
    found = sorted({f.path for f in findings if f.kind == "marker"})
    assert found == ["brokers/adapters/help.toml", "brokers/adapters/xtb/sub/help.toml", "docs/a.md", "docs/b.md"], found


def test_a_file_that_only_looks_like_utf16_does_not_stop_the_check() -> None:
    """Verificarea reparațiilor E6: un BOM UTF-16 urmat de octeți invalizi = fișier binar, sărit ca înainte."""
    files = {"assets/x.bin": b"\xff\xfe\x00\xd8", "assets/y.bin": b"\xfe\xff\x41"}
    keep, findings, _ = make_dist.check(files, [])
    assert set(keep) == set(files) and not findings


@pytest.mark.parametrize("name", ["Ion", "ANA-MARIA"])
def test_a_marker_with_another_name_is_hidden_in_the_app(tmp_path: Path, name: str) -> None:
    import where_help

    root = tmp_path / "adapters"
    (root / "bb").mkdir(parents=True)
    marker = "TODO_" + name + "_xStation_cale_spread"
    (root / "bb" / "help.toml").write_text(f'display_name = "BB"\n[where.ro]\nspread = "{marker}"\n', encoding="utf-8")
    with i18n.using("ro"):
        assert where_help.broker_text("spread", "bb", adapters_dir=root) is None


def test_the_pilot_readme_has_no_plain_python_command() -> None:
    if repo_layout.PUBLIC_LAYOUT:
        pytest.skip("README-ul public descrie clona (mediul .venv din folderul repo-ului)")
    for name in ("README.md", "README.en.md"):  # `python tools/make_dist.py` = secțiunea clonei (dezvoltare): rămâne
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"`python\s+(?:-m\s|profile_wizard|analyze|backtest|scan)", text), name


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_calibration_page_says_where_and_how_to_run_the_command(lang: str) -> None:
    """Revizuirea E6: din PowerShell, un argument fără spații cu „&” ajunge la cmd fără ghilimele (limita fișierelor
    .bat) → comanda cu căi se rulează din Command Prompt (cmd); ediția publică (clona) nu are folderul program."""
    condition = {"ro": "fără spații", "en": "no spaces"}[lang]  # i18n: date — verificarea reparațiilor E6: condiția
    with i18n.using(lang):
        for key in ("app.page_calibration.nu_exista_inca_2", "app.drift_comparison.nu_exista_inca"):
            assert "cmd" in str(i18n.t(key)) and condition in str(i18n.t(key)), key
            if not repo_layout.PUBLIC_LAYOUT:
                old = i18n._edition
                try:
                    i18n._edition = "public"
                    public = str(i18n.t(key))
                finally:
                    i18n._edition = old
                assert "folderul program" not in public and "program folder" not in public and "cmd" in public, public
                assert condition in public, public
    if lang == "ro" and (ROOT / "docs" / "TEHNIC.md").is_file():
        tehnic = " ".join((ROOT / "docs" / "TEHNIC.md").read_text(encoding="utf-8").split())
        assert "„^” dispare" in tehnic  # i18n: date
