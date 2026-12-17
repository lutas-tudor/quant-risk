"""Misiunea 30 (B5): căile lungi din Windows (MAX_PATH 260 fără căile lungi activate).

Măsurătoarea unei instalări reale (``path_budget.json``, scrisă de ``tools/measure_paths.py``): cele mai lungi căi sunt
în cache-ul uv (143 de caractere relativ la el: șabloanele streamlit), în mediul Python (133) și în Python-ul descărcat
de uv (134), nu în fișierele programului (58, cu datele). Mediul și cache-urile stau acum în ``%LOCALAPPDATA%\\qr``
(:mod:`envplace`), cu rezerva de dinainte (``program/.venv``), iar pragul mesajului „cale prea lungă” se calculează din
aceeași măsurătoare. Diacriticele din numele utilizatorului (un utilizator Windows „Ștefan”, în ``%LOCALAPPDATA%``) nu strică
descărcările: certificatele HTTPS primesc o cale ASCII (``certs.py``, misiunea 18).
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

import certs
import envplace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import installer  # noqa: E402
import make_dist  # noqa: E402

BUDGET = json.loads((ROOT / installer.BUDGET_FILE).read_text(encoding="utf-8"))
DIACRITICS_USER = "Ștefan ăîșțâ Popescu-Ionescu"


def _app(tmp: Path, *, env_id: str | None = "py312-abcdef12", inside: bool = False) -> Path:
    app = tmp / "quant_risk" / "program"
    app.mkdir(parents=True)
    if env_id is not None:
        (app / envplace.ENV_ID_FILE).write_text(env_id + "\r\n", encoding="ascii")
    if inside:
        (app / ".venv").mkdir()
        (app / ".venv" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    return app


# --------------------------------------------------------------------------- #
# Unde stă mediul
# --------------------------------------------------------------------------- #
def test_the_environment_goes_to_a_short_place_outside_the_package(tmp_path: Path) -> None:
    app = _app(tmp_path)
    local = Path("D:/profil/Maria/AppData/Local")  # doar regula (nimic nu se creează)
    where = envplace.places(app, {"LOCALAPPDATA": str(local)})
    assert where == {"venv": local / "qr" / "py312-abcdef12" / "venv", "python": local / "qr" / "python",
                     "uv_cache": local / "qr" / "uv-cache"}
    assert envplace.is_outside(app, {"LOCALAPPDATA": str(local)})


@pytest.mark.parametrize("case", ["no_env_id", "no_localappdata", "too_long", "already_inside"])
def test_the_fallback_is_the_old_place_in_program(tmp_path: Path, case: str) -> None:
    app = _app(tmp_path, env_id=None if case == "no_env_id" else "py312-abcdef12", inside=case == "already_inside")
    env = {} if case == "no_localappdata" else {"LOCALAPPDATA": str(tmp_path / ("x" * 90 if case == "too_long"
                                                                                  else "Local"))}
    assert envplace.places(app, env) == envplace.in_package(app)
    assert not envplace.is_outside(app, env)


def test_start_aici_passes_its_choice_and_the_python_side_follows_it(tmp_path: Path) -> None:
    app = _app(tmp_path)
    chosen = tmp_path / "Local" / "qr" / "py312-abcdef12" / "venv"
    assert envplace.venv_dir(app, {envplace.VENV_ENV: str(chosen)}) == chosen
    assert envplace.places(app, {envplace.VENV_ENV: str(app / ".venv")}) == envplace.in_package(app)


def test_a_user_name_with_diacritics_keeps_downloads_working(tmp_path: Path) -> None:
    """Numele utilizatorului cu „ăîșțâ” ajunge în calea mediului; certificatele HTTPS primesc o copie ASCII (calea
    scurtă 8.3 nu există pe un folder creat acum într-un test), deci curl_cffi le poate deschide."""
    app = _app(tmp_path)
    venv = envplace.venv_dir(app, {"LOCALAPPDATA": f"D:/profil/{DIACRITICS_USER}/AppData/Local"})
    assert DIACRITICS_USER in str(venv) and not str(venv).isascii() and envplace.is_outside(
        app, {"LOCALAPPDATA": f"D:/profil/{DIACRITICS_USER}/AppData/Local"})
    # fișierul certifi într-un mediu cu același nume de utilizator (în folderul temporar al testului)
    bundle = tmp_path / DIACRITICS_USER / "venv" / "Lib" / "site-packages" / "certifi" / "cacert.pem"
    bundle.parent.mkdir(parents=True)
    bundle.write_bytes(b"-----BEGIN CERTIFICATE-----\n")
    ascii_dir = tmp_path / "ascii_copy"
    chosen = certs.usable_bundle(str(bundle), short=lambda p: None, directories=[ascii_dir])
    assert chosen is not None and chosen.isascii() and Path(chosen).read_bytes() == bundle.read_bytes()


def test_the_batch_file_applies_the_same_rule() -> None:
    bat = (ROOT / "START_AICI.bat").read_text(encoding="ascii").lower()
    launcher = (ROOT / "run_python.bat").read_text(encoding="ascii").lower()  # misiunea 40 (E6): aceeași alegere
    for needed in ('set "qr_venv=%qr_app%\\.venv"', 'set "qr_base=%localappdata%\\qr"',
                   f'if not "%qr_base:~{envplace.MAX_BASE},1%"=="" goto env_chosen',
                   'set "qr_venv=%qr_base%\\%qr_env_id%\\venv"', "if defined qr_env_inside goto env_chosen"):
        assert needed in launcher, needed
    for needed in ('set "qr_venv=%qr_app%\\.venv"', 'if exist "%qr_app%\\.venv\\pyvenv.cfg" goto env_chosen',
                   'set /p qr_env_id=<"%qr_app%\\env_id.txt"', 'set "qr_base=%localappdata%\\qr"',
                   f'if not "%qr_base:~{envplace.MAX_BASE},1%"=="" goto env_chosen',
                   'set "qr_venv=%qr_base%\\%qr_env_id%\\venv"', 'set "uv_python_install_dir=%qr_base%\\python"',
                   'set "uv_cache_dir=%qr_base%\\uv-cache"', '"%qr_uv%" venv "%qr_venv%" --python 3.12',
                   'set "qr_py=%qr_venv%\\scripts\\python.exe"', "if defined qr_env_inside goto env_chosen"):
        assert needed in bat, needed
    assert envplace.BASE_DIRNAME == "qr" and envplace.ENV_ID_FILE == "env_id.txt"


# --------------------------------------------------------------------------- #
# Pragul căii, din măsurătoare
# --------------------------------------------------------------------------- #
def test_the_budget_is_the_measurement_of_this_lock() -> None:
    """Pachete noi (alt ``requirements-lock.txt``) = altă măsurătoare: ``tools/measure_paths.py`` pe o instalare."""
    # misiunea 44 (E2): suma e măsurată pe o instalare Windows (fișierul cu CRLF); un checkout Linux (LF, CI-ul public)
    # are aceleași pachete, deci se compară forma CRLF a textului, oricum l-a scris checkout-ul
    data = (ROOT / "requirements-lock.txt").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    lock = hashlib.sha256(data).hexdigest()
    assert BUDGET["lock_sha256"] == lock
    parts = {k: v["max"] for k, v in BUDGET["parts"].items()}
    assert set(parts) == {"package", "venv", "uv_cache", "python"}
    for name, part in BUDGET["parts"].items():
        assert part["max"] == max(item["len"] for item in part["top"]) == part["top"][0]["len"], name
        assert len(part["top"]) == 20 and all(not re.match(r"[A-Za-z]:\\", i["path"]) for i in part["top"])


def test_the_limits_are_computed_from_the_budget_not_written_by_hand() -> None:
    b = installer.path_budget()
    inside = 259 - 1 - max(b["package"], 14 + b["venv"], 18 + b["uv_cache"], 16 + b["python"])
    assert installer.max_root_len(False) == inside and installer.max_root_len(True) == 259 - 1 - b["package"]
    assert installer.MAX_APP_PATH == inside + len("\\program")
    iss = (ROOT / "tools" / "installer" / "quant_risk.iss").read_text(encoding="utf-8-sig")
    assert f"'\\program') > {installer.MAX_APP_PATH})" in iss  # aceeași limită în instalatorul opțional
    # %LOCALAPPDATA%\qr: cât de lung poate fi ca mediul să încapă (id-ul are 14 caractere: py312-<8 hex>)
    base_max = min(259 - 1 - len("\\py312-abcdef12\\venv") - b["venv"], 259 - 1 - len("\\uv-cache") - b["uv_cache"],
                   259 - 1 - len("\\python") - b["python"])
    assert envplace.MAX_BASE <= base_max, (envplace.MAX_BASE, base_max)


def _deep(tmp_path: Path, *parts: str) -> Path:
    path = tmp_path.joinpath(*parts)
    path.mkdir(parents=True)
    return path


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_worst_case_paths_onedrive_a_long_name_and_diacritics(tmp_path: Path, lang: str) -> None:
    """Cel mai rău caz, simulat cu foldere goale: OneDrive al unei firme pe Desktop, un nume de utilizator lung cu
    diacritice, zip-ul dezarhivat cu „Extrage tot” (folderul zip-ului + ``quant_risk``)."""
    import i18n

    root = _deep(tmp_path, DIACRITICS_USER, "OneDrive - Universitatea Națională de Științe Politice",
                 "Desktop", "Programe de încercat în noiembrie", "quant_risk_beta_0.9.5_pilot", "quant_risk")
    app = root / "program"
    inside, outside = installer.max_root_len(False), installer.max_root_len(True)
    assert inside < len(str(root)) <= outside or len(str(root)) > outside
    with i18n.using(lang):
        msg_in = installer.path_too_long(app, long_ok=False, outside=False)
        msg_out = installer.path_too_long(app, long_ok=False, outside=True)
    if len(str(root)) > inside:
        assert msg_in and "C:\\quant_risk" in msg_in and str(inside) in msg_in
        assert msg_in.index("C:\\quant_risk") < msg_in.index("START_AICI.bat")  # primul sfat
    assert (msg_out is None) == (len(str(root)) <= outside)
    assert installer.path_too_long(app, long_ok=True, outside=False) is None  # căile lungi activate: nimic
    assert installer.path_too_long(Path("C:/quant_risk/program"), long_ok=False, outside=False) is None


def test_the_longest_path_that_installs_now() -> None:
    """Lungimea maximă a folderului instalării: ~200 de caractere cu mediul în %LOCALAPPDATA%\\qr (înainte ~90:
    folderul ``program`` până la 98), 97 în rezervă."""
    assert installer.max_root_len(True) >= 195 and installer.max_root_len(False) >= 90


# --------------------------------------------------------------------------- #
# Pachetul
# --------------------------------------------------------------------------- #
def test_the_zip_top_folder_is_quant_risk_and_the_environment_id_follows_the_lock() -> None:
    assert make_dist.top_folder() == "quant_risk"
    laid = make_dist.package_layout({"START_AICI.bat": b"", "CITESTE_ma.txt": b"", "app.py": b""},
                                    make_dist.top_folder())
    assert set(laid) == {"quant_risk/START_AICI.bat", "quant_risk/CITESTE_ma.txt", "quant_risk/program/app.py"}
    lock = (ROOT / "requirements-lock.txt").read_bytes()
    ident = make_dist.env_id({"requirements-lock.txt": lock})
    assert re.fullmatch(r"py312-[0-9a-f]{8}", ident) and ident.endswith(hashlib.sha256(lock).hexdigest()[:8])
    assert "tools/measure_paths.py" in make_dist.DEV_ONLY
    read = (ROOT / "CITESTE_ma.txt").read_text(encoding="utf-8-sig")
    assert "C:\\quant_risk" in read and "%LOCALAPPDATA%\\qr" in read
