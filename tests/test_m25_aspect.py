"""Misiunea 25 — aspectul programului: sigla, titlul și iconița paginii, scurtăturile (Desktop + meniul Start)."""

from __future__ import annotations

import io
import os
import re
import sys
from pathlib import Path

import pytest

import shortcuts

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import make_icon  # noqa: E402
from tests.test_streamlit_app import click, env, run_app  # noqa: E402,F401 - fixtura env (AppTest)

env = env  # fixtura folosită ca parametru (pyflakes: altfel „importat, nefolosit”)

WINDOWS = pytest.mark.skipif(os.name != "nt", reason="scurtăturile .lnk sunt doar pe Windows")


# --------------------------------------------------------------------------- #
# Sigla
# --------------------------------------------------------------------------- #
def test_logo_files_match_the_generator() -> None:
    """SVG-ul, .ico și PNG-ul versionate sunt exact ce desenează ``tools/make_icon.py`` (pixeli, nu octeți)."""
    pytest.importorskip("PIL")
    assert make_icon.check() == []


def test_ico_has_every_size_windows_uses() -> None:
    PIL = pytest.importorskip("PIL.Image")
    im = PIL.open(make_icon.ICO_FILE)
    assert sorted(im.info["sizes"]) == [(s, s) for s in (16, 32, 48, 64, 128, 256)]
    for s in (16, 32, 48, 64, 128, 256):
        im.size = (s, s)
        frame = im.convert("RGBA")
        assert frame.size == (s, s)
        colors = {frame.getpixel((x, y))[:3] for x in range(s) for y in range(s) if frame.getpixel((x, y))[3] == 255}
        # fundalul albastru, curba albă și coada portocalie se văd la orice dimensiune, inclusiv 16 px
        assert any(b > 150 and r < 80 for r, g, b in colors), s
        assert (255, 255, 255) in colors, s
        assert any(r > 200 and 100 < g < 180 and b < 100 for r, g, b in colors), s


def test_svg_is_simple_shapes_without_letters() -> None:
    """Sigla nu conține text (litere) și nici imagini încorporate: doar un dreptunghi rotunjit și două poligoane."""
    svg = make_icon.SVG_FILE.read_text(encoding="utf-8")
    tags = re.findall(r"<([a-z]+)\b", svg)
    assert sorted(set(tags)) == ["polygon", "rect", "svg", "title"]
    assert tags.count("polygon") == 2 and "<text" not in svg and "<image" not in svg and "href" not in svg
    assert "<title>quant_risk</title>" in svg


def test_tail_and_body_meet_exactly_and_end_on_the_baseline() -> None:
    for g in (make_icon.GEOMETRY, make_icon.SMALL):
        tail, body = make_icon.shapes(g)
        assert tail[-2] == body[1] and tail[-1] == body[0]  # aceeași muchie verticală
        assert tail[0][1] == g.base and body[-1][1] == g.base
        ys = [y for _, y in make_icon.curve_points(g)]
        assert ys[0] == g.base and ys[-1] == g.base and min(ys) == pytest.approx(g.base - g.peak, abs=0.5)


def test_png_is_the_page_icon_size() -> None:
    PIL = pytest.importorskip("PIL.Image")
    im = PIL.open(io.BytesIO(make_icon.PNG_FILE.read_bytes()))
    assert im.size == (256, 256) and im.mode == "RGBA"
    assert not im.info.get("text") and "exif" not in im.info  # fără metadate


# --------------------------------------------------------------------------- #
# Titlul și iconița paginii
# --------------------------------------------------------------------------- #
def test_page_title_and_icon_come_first_in_app() -> None:
    """``set_page_config`` cu „quant_risk” și sigla, o singură dată, înaintea mesajului de încărcare."""
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    calls = re.findall(r"st\.set_page_config\((.*)\)", src)
    assert calls == ["page_title=APP_TITLE, page_icon=page_icon(), layout=\"wide\""]
    assert 'APP_TITLE = "quant_risk"' in src
    assert src.index("st.set_page_config(") < src.index("_LOADING.info(")
    assert re.search(r'APP_ICON = .*"assets", "quant_risk\.png"', src)
    assert make_icon.PNG_FILE == ROOT / "assets" / "quant_risk.png"


def test_page_icon_falls_back_without_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    import ast

    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "page_icon")
    ns: dict = {"os": __import__("os"), "APP_ICON": str(make_icon.PNG_FILE)}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "app.py", "exec"), ns)
    assert ns["page_icon"]() == str(make_icon.PNG_FILE)
    ns["APP_ICON"] = str(ROOT / "assets" / "lipsa.png")
    assert ns["page_icon"]() == ":material/query_stats:"


def test_logo_tool_stays_out_of_the_package_but_assets_ship() -> None:
    import make_dist

    assert make_dist.allowed_path("tools/make_icon.py") is not None
    for name in ("assets/quant_risk.svg", "assets/quant_risk.ico", "assets/quant_risk.png", "shortcuts.py"):
        assert make_dist.allowed_path(name) is None, name


# --------------------------------------------------------------------------- #
# Scurtăturile (Desktop + meniul Start)
# --------------------------------------------------------------------------- #
def fake_program(base: Path) -> Path:
    """Un folder de program instalat (fișiere mici în locul mediului .venv și al lansatorului)."""
    app = base / "program"
    for rel in (".venv/Scripts/pythonw.exe", "tools/launcher.py", "START_AICI.bat"):
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        (app / rel).write_bytes(b"x")
    (app / "assets").mkdir()
    (app / "assets" / "quant_risk.ico").write_bytes(make_icon.ICO_FILE.read_bytes())
    return app


def target_of(app: Path) -> shortcuts.Target:
    return shortcuts.Target(app / ".venv" / "Scripts" / "pythonw.exe", app / "tools" / "launcher.py", app,
                            app / "assets" / "quant_risk.ico")


def test_tests_never_use_the_real_desktop(tmp_path: Path) -> None:
    """Plasa din conftest.py: folderele scurtăturilor sunt în folderul temporar al testului."""
    where = shortcuts.folders()
    assert tmp_path in where.desktop.parents and tmp_path in where.start_menu.parents


def test_launch_target_needs_pythonw_launcher_and_icon(tmp_path: Path) -> None:
    app = fake_program(tmp_path)
    target = shortcuts.launch_target(app)
    assert target == target_of(app) and target.arguments == f'"{target.script}"'
    assert target.icon_location.endswith("quant_risk.ico,0") and target.workdir == app
    for rel in (".venv/Scripts/pythonw.exe", "tools/launcher.py", "assets/quant_risk.ico"):
        other = fake_program(tmp_path / rel.replace("/", "_"))
        (other / rel).unlink()
        assert shortcuts.launch_target(other) is None, rel


def test_only_quant_risk_shortcuts_count_as_ours() -> None:
    def info(target: str, args: str = "") -> shortcuts.LinkInfo:
        return shortcuts.LinkInfo(Path("x.lnk"), True, target, args)

    assert shortcuts.is_ours(info(r"D:\q r\program\.venv\Scripts\pythonw.exe", r'"D:\q r\program\tools\launcher.py"'))
    assert shortcuts.is_ours(info(r"D:\quant_risk_0.9.2\START_AICI.bat"))  # cea veche (misiunea 7.4)
    assert not shortcuts.is_ours(info(r"C:\Windows\notepad.exe"))
    assert not shortcuts.is_ours(info(r"C:\Python\pythonw.exe", r'"D:\alt\script.py"'))
    assert not shortcuts.is_ours(shortcuts.LinkInfo(Path("x.lnk"), False))
    assert not shortcuts.is_ours(shortcuts.LinkInfo(Path("x.lnk"), True))  # fișier care nu se poate citi


def test_folders_outside_windows_need_explicit_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shortcuts, "supported", lambda: False)
    with pytest.raises(shortcuts.ShortcutError):
        shortcuts.folders({})
    assert shortcuts.folders({shortcuts.DESKTOP_ENV: "d", shortcuts.START_ENV: "s"}).desktop == Path("d")


@WINDOWS
def test_shortcuts_with_spaces_and_romanian_diacritics(tmp_path: Path) -> None:
    """Căi cu spații și „ș ț ă î â” în program, pe Desktop și în meniul Start (WScript.Shell ar fi refuzat „ș ț ă”):
    scurtăturile se creează, se citesc înapoi exact și se șterg."""
    app = fake_program(tmp_path / "Program Files ăîșțâ" / "quant_risk 0.9.5")
    where = shortcuts.Folders(tmp_path / "Desktop Ștefan" / "Birou ț", tmp_path / "Meniu Start ăș" / "Programs")
    where.desktop.mkdir(parents=True)  # meniul Start lipsește: se creează
    target = shortcuts.launch_target(app)
    assert target is not None
    result = shortcuts.create(target, where)
    assert sorted(result.created) == sorted(where.links().values()) and not result.foreign and not result.removed
    for info in shortcuts.read(list(where.links().values())):
        assert info.exists and info.target == str(target.pythonw) and info.arguments == f'"{target.script}"'
        assert info.workdir == str(app) and info.icon == f"{target.icon},0"
        # verificare independentă de API: textul Unicode e în fișier (UTF-16), nu o variantă ANSI stricată
        raw = info.path.read_bytes()
        assert str(target.script).encode("utf-16-le") in raw and str(app).encode("utf-16-le") in raw
    # misiunea 29 (I9): starea și ștergerea sunt față de instalarea dată
    assert {k: s.state for k, s in shortcuts.status(where, target).items()} == {"desktop": "this", "start": "this"}
    gone = shortcuts.remove(where, target)
    assert sorted(gone.removed) == sorted(where.links().values()) and not any(p.exists() for p in gone.removed)
    assert {k: s.state for k, s in shortcuts.status(where, target).items()} == {"desktop": "none", "start": "none"}
    assert shortcuts.remove(where, target).removed == []  # a doua oară: nimic de scos


@WINDOWS
def test_create_replaces_the_old_shortcut_and_never_touches_foreign_ones(tmp_path: Path) -> None:
    app = fake_program(tmp_path / "quant_risk")
    where = shortcuts.Folders(tmp_path / "Desktop", tmp_path / "Start")
    where.desktop.mkdir()
    where.start_menu.mkdir()
    icon = app / "assets" / "quant_risk.ico"
    # „Quant Risk.lnk” spre START_AICI.bat (misiunea 7.4) și un fișier străin cu numele scurtăturii noi
    shortcuts._write([(where.legacy(), shortcuts.Target(app / "START_AICI.bat", app / "x", app, icon))])
    foreign = where.links()["start"]
    shortcuts._write([(foreign, shortcuts.Target(Path(r"C:\Windows\notepad.exe"), tmp_path / "n.txt", tmp_path,
                                                 icon))])
    result = shortcuts.create(target_of(app), where)
    assert result.created == [where.links()["desktop"]] and result.foreign == [foreign]
    assert result.removed == [where.legacy()] and not where.legacy().exists()
    assert shortcuts.read([foreign])[0].target.lower().endswith("notepad.exe")  # neatins
    gone = shortcuts.remove(where, target_of(app))
    assert gone.removed == [where.links()["desktop"]] and gone.foreign == [foreign] and foreign.exists()


def test_services_offer_shortcuts_only_when_started_from_the_package(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    import services

    app = fake_program(tmp_path / "pachet")
    monkeypatch.setattr(shortcuts, "launch_target", lambda a=app: target_of(a))
    monkeypatch.setattr(shortcuts, "supported", lambda: True)
    assert services.shortcut_target() is None  # din repo / fără START_AICI.bat: nicio ofertă
    monkeypatch.setenv(services.LAUNCHER_ENV, str(app / "START_AICI.bat"))
    assert services.shortcut_target() == target_of(app)
    monkeypatch.setattr(shortcuts, "supported", lambda: False)
    assert services.shortcut_target() is None


@WINDOWS
def test_settings_page_creates_and_removes_the_shortcuts(env: dict[str, Path], tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Setări → Scurtături (AppTest): nimic fără clic; „Creează” pune ambele scurtături, „Elimină” le scoate."""
    import services

    app = fake_program(tmp_path / "pachet ș")
    monkeypatch.setenv(services.LAUNCHER_ENV, str(app / "START_AICI.bat"))
    monkeypatch.setattr(shortcuts, "launch_target", lambda a=app: target_of(app))
    where = shortcuts.folders()
    at = run_app()
    assert not any(p.exists() for p in where.links().values())  # deschiderea paginii nu creează nimic
    assert any("Desktop — nu, meniul Start — nu" in c.value for c in at.caption)
    click(at, "Creează scurtăturile")
    assert all(p.exists() for p in where.links().values())
    assert any("sunt pe Desktop și în meniul Start" in s.value for s in at.success)
    assert any("Desktop — da, meniul Start — da" in c.value for c in at.caption)
    click(at, "Elimină scurtăturile")
    assert not any(p.exists() for p in where.links().values())
    assert any("Am scos scurtăturile quant_risk (2)" in s.value for s in at.success)


# --------------------------------------------------------------------------- #
# START_AICI.bat rămâne varianta de rezervă, cu mesajul „cale prea lungă”
# --------------------------------------------------------------------------- #
def test_start_aici_stays_the_fallback_with_the_long_path_message(tmp_path: Path) -> None:
    import installer

    bat = (ROOT / "START_AICI.bat").read_text(encoding="ascii")
    assert '"%QR_PY%" "%QR_APP%\\tools\\installer.py" %*' in bat  # pornirea de rezervă, neschimbată
    src = (ROOT / "tools" / "installer.py").read_text(encoding="utf-8")
    body = src[src.index("def install(places"):src.index("def app_env(")]
    assert "too_long = path_too_long(places.app)" in body and "con.say(too_long)" in body
    deep = tmp_path / ("x" * 120) / "program"
    for lang in ("ro", "en"):
        import i18n

        with i18n.using(lang):
            msg = installer.path_too_long(deep, long_ok=False)
        # misiunea 30 (B5): pragul folderului instalării, calculat din path_budget.json (aici mediul în program/)
        assert msg and str(installer.max_root_len(False)) in msg and "C:\\quant_risk" in msg, lang
    # scurtătura nu ocolește instalarea: lansatorul cere START_AICI.bat când semnul instalării lipsește
    assert "installer.is_installed(places)" in (ROOT / "tools" / "launcher.py").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Instalatorul Inno Setup (opțional, necompilat)
# --------------------------------------------------------------------------- #
def test_inno_setup_script_is_per_user_keeps_data_and_matches_the_app_shortcuts() -> None:
    import installer
    import make_dist

    raw = (ROOT / "tools" / "installer" / "quant_risk.iss").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # Inno Setup 6 citește UTF-8 doar cu BOM (altfel ANSI)
    iss = raw[3:].decode("utf-8")
    assert "PrivilegesRequired=lowest" in iss and "DefaultDirName={userpf}\\" in iss  # fără administrator
    code = "\n".join(x for x in iss.splitlines() if not x.lstrip().startswith(";"))  # fără comentarii
    assert "{commonprograms}" not in code and "{commondesktop}" not in code and "HKLM" not in code
    targets = re.findall(r'Filename: "\{app\}\\program\\\.venv\\Scripts\\pythonw\.exe";\s*(?:\\\s*)?Parameters: '
                         r'"""\{app\}\\program\\tools\\launcher\.py"""', iss)
    assert len(targets) == 3  # meniul Start, Desktop (doar bifat) și „Pornește” după instalare
    assert 'Tasks: desktopicon' in iss and 'Flags: unchecked' in iss  # Desktop: implicit nu
    # aceeași instalare ca dublu-click-ul; misiunea 30: cu mediul în {app}\\program\\.venv (ținta scurtăturilor)
    assert '""{app}\\START_AICI.bat"" --install-only' in iss and "set QR_ENV_INSIDE=1&&" in iss
    deleted = re.findall(r'Name: "\{app\}\\([^"]+)"', iss.split("[UninstallDelete]")[1].split("[Code]")[0])
    assert not any(d == "data" or d.startswith("data\\") for d in deleted)  # datele utilizatorului rămân
    assert f"> {installer.MAX_APP_PATH})" in iss  # aceeași limită de cale ca START_AICI.bat
    assert make_dist.allowed_path("tools/installer/quant_risk.iss")[0] == "dev"  # nu pleacă la testeri
    assert make_dist.allowed_path("tools/installer.py") is None  # instalatorul obișnuit pleacă

