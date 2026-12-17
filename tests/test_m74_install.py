"""Misiunea 7.4, etapa 1: instalarea dintr-un dublu-click (START_AICI.bat + uv), pachetul și valorile de pilot."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import installer  # noqa: E402
import make_dist  # noqa: E402

BAT = ROOT / "START_AICI.bat"


# --------------------------------------------------------------------------- #
# START_AICI.bat și aliasurile
# --------------------------------------------------------------------------- #
def test_start_bat_is_ascii_with_crlf_and_needs_no_admin_path_or_registry() -> None:
    raw = BAT.read_bytes()
    assert all(b < 128 for b in raw), "fără diacritice: cmd.exe citește fișierul în pagina de cod a consolei"
    assert not re.search(rb"(?<!\r)\n", raw), "CRLF: cmd.exe greșește etichetele în fișierele cu LF"
    text = raw.decode("ascii").lower()
    for forbidden in ("setx", "reg add", "runas", "set \"path=", "set path=", "python.org", "pip install"):
        assert forbidden not in text, forbidden
    for needed in ("uv_python_install_dir=%qr_app%\\.python", "uv_cache_dir=%qr_app%\\.uv-cache", "--python 3.12",
                   "--managed-python", "--doctor", "installer.py", "quant_risk_home", "not_extracted", "qr_no_pause"):
        assert needed in text, needed


def test_the_old_install_bat_and_run_app_bat_lead_to_start_aici() -> None:
    install = (ROOT / "install.bat").read_text(encoding="ascii")
    assert "START_AICI.bat" in install and "pip" not in install
    run = (ROOT / "run_app.bat").read_text(encoding="ascii")
    assert "..\\START_AICI.bat" in run  # în pachet: alias; în repo: pornirea directă de dezvoltare rămâne
    attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in attrs and "CITESTE_ma.txt text eol=crlf" in attrs


def test_streamlit_never_asks_for_an_email_on_a_new_computer() -> None:
    cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert cfg["server"]["showEmailPrompt"] is False and cfg["browser"]["gatherUsageStats"] is False
    env = installer.app_env(installer.Places(ROOT, ROOT, ROOT / "data", None), {})
    assert env["STREAMLIT_SERVER_SHOW_EMAIL_PROMPT"] == "false"


# --------------------------------------------------------------------------- #
# Instalatorul (biblioteca standard)
# --------------------------------------------------------------------------- #
UV_OUTPUT = """Using Python 3.12.15 environment at: .venv
Resolved 75 packages in 9.12s
Downloading scipy (35.0MiB)
Downloading numpy (12.0MiB)
Downloading fonttools (2.4MiB)
   Building proxy-tools==0.1.0
 Downloaded fonttools
 Downloaded numpy
      Built proxy-tools==0.1.0
 Downloaded scipy
Prepared 75 packages in 17.32s
Installed 75 packages in 10.72s"""


def test_download_progress_is_read_from_the_uv_output() -> None:
    p = installer.DownloadProgress()
    for line in UV_OUTPUT.splitlines()[:6]:
        p.feed(line)
    assert p.packages == 75 and p.total_mb == pytest.approx(49.4) and p.done_mb == 0
    p.feed(" Downloaded numpy")
    assert p.done_mb == pytest.approx(12.0) and "12 / 49 MB" in p.text() and "1/3 pachete mari" in p.text()
    for line in UV_OUTPUT.splitlines()[6:]:
        p.feed(line)
    assert p.done_mb == pytest.approx(p.total_mb) and "100%" in p.text()


def test_the_package_layout_and_the_repo_layout_are_both_detected(tmp_path: Path) -> None:
    app = tmp_path / "quant_risk_0.9.2" / "program"
    app.mkdir(parents=True)
    places = installer.Places.detect({}, app)
    assert places.root == app.parent and places.home == app.parent / "data" and places.uv is None
    repo = installer.Places.detect({"QUANT_RISK_HOME": str(tmp_path / "d")}, tmp_path)
    assert repo.root == tmp_path and repo.home == tmp_path / "d"
    assert places.uv_env["UV_PYTHON_INSTALL_DIR"] == str(app / ".python")
    assert places.uv_env["UV_CACHE_DIR"] == str(app / ".uv-cache")


def test_the_install_marker_follows_the_lock_file(tmp_path: Path) -> None:
    app = tmp_path / "program"
    (app / ".venv" / "Scripts").mkdir(parents=True)
    (app / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    (app / ".venv" / "bin").mkdir()
    (app / ".venv" / "bin" / "python").write_bytes(b"")
    (app / "requirements-lock.txt").write_text("numpy==2.0\n", encoding="utf-8")
    (app / "version.py").write_text('__version__ = "0.9.2"\n', encoding="utf-8")
    places = installer.Places(tmp_path, app, tmp_path / "data", None)
    assert not installer.is_installed(places)
    installer.write_marker(places)
    assert installer.is_installed(places)
    (app / "requirements-lock.txt").write_text("numpy==2.1\n", encoding="utf-8")  # o versiune nouă a pachetelor
    assert not installer.is_installed(places)


def test_a_too_deep_folder_is_refused_before_downloading_with_a_plain_message() -> None:
    deep = Path("C:/" + "x" * 120)
    msg = installer.path_too_long(deep, long_ok=False)
    assert msg and "260" in msg and "C:\\quant_risk" in msg
    assert installer.path_too_long(deep, long_ok=True) is None
    assert installer.path_too_long(Path("C:/quant_risk/program"), long_ok=False) is None


def test_network_failures_get_a_plain_message_and_name_the_proxy() -> None:
    assert installer.NETWORK_ERROR_RE.search("error: Failed to fetch: `https://pypi.org/simple/altair/`")
    hint = installer.network_hint({"HTTPS_PROXY": "http://127.0.0.1:9"})
    assert "HTTPS_PROXY" in hint and "127.0.0.1" not in hint and "--doctor" in hint
    assert "proxy" not in installer.network_hint({}).split("(")[0]


@pytest.mark.skipif(sys.platform != "win32", reason="raportul doctor e al instalării Windows (pe Linux textul platformei conține „@”)")
def test_doctor_report_has_no_paths_user_name_or_email(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user = "Ana" + "Popescu"  # compus: sursa testului nu trebuie să conțină un nume întreg
    root = tmp_path / user / "quant_risk_0.9.2"
    app = root / "program"
    app.mkdir(parents=True)
    (app / "requirements-lock.txt").write_text("numpy==2.0\n", encoding="utf-8")
    (app / "version.py").write_text('__version__ = "0.9.2"\n', encoding="utf-8")
    home = root / "data"
    (home / "logs").mkdir(parents=True)
    (home / "logs" / "install.log").write_text(f"eroare în {app}\\.venv; C:\\Users\\{user}\\x; ana@{user}.ro\n",
                                               encoding="utf-8")
    places = installer.Places(root, app, home, None)
    env = {"USERNAME": user, "USERPROFILE": f"C:\\Users\\{user}", "HTTPS_PROXY": "http://user:pw@proxy:8080"}
    text = installer.doctor_report(places, env, url_check=lambda url: "răspunde (HTTP 200)")
    assert user not in text and str(tmp_path) not in text and "@" not in text and "pw" not in text
    assert "pytest-" not in text  # calea aplicației înlocuită întreagă, nu doar începutul ei (C:\Users\…)
    for needed in ("Python", "uv: LIPSEȘTE", "Pachete", "liber:", "PyPI", "GitHub", "Yahoo", "HTTPS_PROXY",
                   "Folderul de date", "install.log"):
        assert needed in text, needed


# --------------------------------------------------------------------------- #
# make_dist: uv fixat, verificat; așezarea; pilot
# --------------------------------------------------------------------------- #
def _fake_uv_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("uv.exe", b"MZ fake uv")
        z.writestr("uvx.exe", b"MZ")
    return buf.getvalue()


def _pin(archive: bytes, lic: bytes) -> dict:
    return {"version": "9.9.9", "archive": {"url": "https://x/uv.zip", "sha256": make_dist.sha256_bytes(archive),
                                            "member": "uv.exe"},
            "licenses": [{"name": "LICENSE-MIT", "url": "https://x/LICENSE-MIT", "sha256": make_dist.sha256_bytes(lic)}]}


def test_uv_is_pinned_with_checksums_and_never_committed() -> None:
    pin = make_dist.load_pin()
    assert re.fullmatch(r"\d+\.\d+\.\d+", pin["version"])
    for item in [pin["archive"], *pin["licenses"]]:
        assert re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) and pin["version"] in item["url"]
    assert {x["name"] for x in pin["licenses"]} == {"LICENSE-MIT", "LICENSE-APACHE"}
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "uv.exe" in ignored


def test_uv_with_the_right_checksum_goes_in_the_package_with_its_licenses(tmp_path: Path) -> None:
    archive, lic = _fake_uv_zip(), b"MIT License\n"
    calls = []

    def download(url: str) -> bytes:
        calls.append(url)
        return archive if url.endswith(".zip") else lic

    files = make_dist.uv_files(_pin(archive, lic), tmp_path, download)
    assert files["uv/uv.exe"] == b"MZ fake uv" and files["uv/LICENSE-MIT"] == lic
    assert "9.9.9" in files["uv/SURSA.txt"].decode() and make_dist.sha256_bytes(b"MZ fake uv") in \
        files["uv/SURSA.txt"].decode()
    make_dist.uv_files(_pin(archive, lic), tmp_path, download)  # a doua oară: din cache, fără descărcare
    assert len(calls) == 2


def test_a_checksum_mismatch_stops_the_build(tmp_path: Path) -> None:
    archive, lic = _fake_uv_zip(), b"MIT License\n"
    pin = _pin(archive, lic)

    def tampered(url: str) -> bytes:
        return archive + b"x" if url.endswith(".zip") else lic

    with pytest.raises(make_dist.DistError, match="SHA-256 nepotrivit"):
        make_dist.uv_files(pin, tmp_path, tampered)
    assert not any(tmp_path.rglob("*.zip"))  # nimic nepotrivit în cache
    pin["archive"]["member"] = "lipsa.exe"
    with pytest.raises(make_dist.DistError, match="nu conține"):
        make_dist.uv_files(pin, tmp_path, lambda url: archive if url.endswith(".zip") else lic)


def test_the_package_shows_only_start_and_readme_at_the_top() -> None:
    files = {"START_AICI.bat": b"x\r\n", "CITESTE_ma.txt": b"x", "app.py": b"", "uv/uv.exe": b"MZ",
             "brokers/_template/profile.toml": b""}
    laid = make_dist.package_layout(files, "quant_risk_0.9.2")
    assert set(laid) == {"quant_risk_0.9.2/START_AICI.bat", "quant_risk_0.9.2/CITESTE_ma.txt",
                         "quant_risk_0.9.2/program/app.py", "quant_risk_0.9.2/program/uv/uv.exe",
                         "quant_risk_0.9.2/program/brokers/_template/profile.toml"}
    assert make_dist.layout_problems(laid) == []
    assert make_dist.layout_problems({"quant_risk_0.9.2/program/app.py": b""})  # lipsesc fișierele de la vedere
    assert make_dist.crlf_problems({"a.bat": b"@echo off\nexit\n"}) and not make_dist.crlf_problems({"a.bat": b"x\r\n"})


def test_a_written_package_with_the_new_layout_passes_the_barrier(tmp_path: Path) -> None:
    files = {"START_AICI.bat": b"@echo off\r\n", "CITESTE_ma.txt": b"quant_risk\r\n", "app.py": b"print(1)\n",
             "brokers/xtb/instruments.csv": b"real"}
    out = make_dist.write_zip(make_dist.package_layout(files, "quant_risk_0.9.2"), tmp_path / "p.zip")
    found = make_dist.verify_zip(out, [], require_layout=True)
    assert [f.kind for f in found] == ["broker", "file"]  # datele XTB sunt prinse și în noua așezare
    del files["brokers/xtb/instruments.csv"]
    out = make_dist.write_zip(make_dist.package_layout(files, "quant_risk_0.9.2"), tmp_path / "q.zip")
    assert make_dist.verify_zip(out, [], require_layout=True) == []


ABOUT_EMPTY = b'FEEDBACK_CHANNEL = ""\nLICENSE_TEXT = """\n"""\n'


def test_missing_public_values_fail_the_build_without_pilot() -> None:
    files = {"about.py": ABOUT_EMPTY, "LICENSE": b"", "version.py": b'__version__ = "0.9.2"\n'}
    with pytest.raises(make_dist.DistError, match="--pilot"):
        make_dist.apply_public_values(files, pilot=False)


def test_pilot_fills_safe_values_and_marks_the_package(tmp_path: Path) -> None:
    files = {"about.py": ABOUT_EMPTY, "LICENSE": b"", "version.py": b'__version__ = "0.9.2"\n'}
    out, filled = make_dist.apply_public_values(files, pilot=True)
    about = out["about.py"].decode()
    assert make_dist.PILOT_CHANNEL in about and make_dist.PILOT_LICENSE in about and len(filled) == 2
    assert out["LICENSE"].decode().strip() == make_dist.PILOT_LICENSE
    assert json.loads(out[make_dist.BUILD_INFO])["pilot"] is True
    assert make_dist.public_values(out) == (make_dist.PILOT_CHANNEL, make_dist.PILOT_LICENSE)
    assert make_dist.dist_name(pilot=True).endswith("_pilot")
    # valorile reale ale autorului rămân neatinse; doar marcajul se adaugă
    real = {"about.py": (ROOT / "about.py").read_bytes(), "LICENSE": (ROOT / "LICENSE").read_bytes(),
            "version.py": (ROOT / "version.py").read_bytes()}
    kept, filled = make_dist.apply_public_values(real, pilot=True)
    assert kept["about.py"] == real["about.py"] and filled == [] and make_dist.BUILD_INFO in kept


def test_the_pilot_marker_reaches_the_version_text(tmp_path: Path) -> None:
    (tmp_path / "version.py").write_bytes((ROOT / "version.py").read_bytes())
    (tmp_path / "build_info.json").write_text('{"pilot": true}', encoding="utf-8")
    spec = importlib.util.spec_from_file_location("version_pilot", tmp_path / "version.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    assert mod.PILOT and mod.VERSION_TEXT.endswith(", PILOT)")
    import version

    assert not version.PILOT and "PILOT" not in version.VERSION_TEXT  # în repo nu există build_info.json


# --------------------------------------------------------------------------- #
# Scurtătura de pe Desktop (doar cu acordul utilizatorului, din aplicație)
# --------------------------------------------------------------------------- #
def test_launcher_path_comes_only_from_start_aici(tmp_path: Path) -> None:
    """Misiunea 25: scurtăturile (Desktop + meniul Start, spre lansatorul fără consolă) sunt testate în
    test_m25_aspect.py; aici rămâne regula: oferta apare doar când programul a pornit din START_AICI.bat."""
    import services

    launcher = tmp_path / "quant_risk_0.9.2" / "START_AICI.bat"
    launcher.parent.mkdir()
    launcher.write_text("@echo off\r\n", encoding="ascii")
    assert services.launcher_path({"QUANT_RISK_LAUNCHER": str(launcher)}) == launcher
    assert services.launcher_path({}) is None  # pornit altfel decât din START_AICI.bat: nicio întrebare


def test_windows_commands_in_start_bat_use_their_full_path() -> None:
    """Regresie (5.1): cu Git for Windows / Cygwin în PATH, „find /i” devenea find-ul GNU („find: '/i': No such file”)."""
    lines = [x for x in BAT.read_text(encoding="ascii").splitlines() if not x.strip().lower().startswith("rem")]
    for line in lines:
        # „uv python find” e o subcomandă uv, nu find.exe
        for m in re.finditer(r"(?i)(?<![\w\\.])(?<!python )(find|findstr|curl|where|timeout|choice)(\.exe)?(?=\s)",
                             line):
            assert "%SystemRoot%\\System32\\" + m.group(0) in line, line
