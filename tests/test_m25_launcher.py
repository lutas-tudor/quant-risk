"""Misiunea 25 — lansatorul „ca aplicație” (``tools/launcher.py``), cu regulile de siguranță din auditul proceselor.

Niciun test nu deschide ferestre reale, nu pornește browsere și nu arată mesaje: browserul, mesajele și deschiderea
adreselor sunt înlocuite (``System``); singurul test cu procese reale folosește scripturi Python false (stub) pentru
server și „browser”. Oprirea: doar PID-urile salvate de lansator, verificate (calea, ora de start), niciodată un
strămoș al procesului curent — demonstrat pe arbori falși de procese (inclusiv aleatori) și pe procese reale.
"""

from __future__ import annotations

import os
import random
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import installer  # noqa: E402
import launcher  # noqa: E402
from launcher import Proc  # noqa: E402

WINDOWS = pytest.mark.skipif(os.name != "nt", reason="procesele și mutexul Windows")


# --------------------------------------------------------------------------- #
# Arborele fals: explorer → Code → powershell → pythonw (venv) → pythonw (lansatorul = procesul curent) → …
# --------------------------------------------------------------------------- #
TREE = {
    4: Proc(4, 0, r"C:\Windows\explorer.exe", 100),
    10: Proc(10, 4, r"C:\Program Files\Microsoft VS Code\Code.exe", 200),
    20: Proc(20, 10, r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", 300),
    30: Proc(30, 20, r"D:\qr\program\.venv\Scripts\pythonw.exe", 400),
    31: Proc(31, 30, r"C:\Python312\pythonw.exe", 401),  # lansatorul
    40: Proc(40, 31, r"D:\qr\program\.venv\Scripts\python.exe", 500),  # serverul pornit de lansator
    41: Proc(41, 40, r"C:\Python312\python.exe", 501),  # copilul real al lansatorului venv
    50: Proc(50, 31, r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", 600),  # fereastra
    60: Proc(60, 4, r"C:\Python312\python.exe", 700),  # alt Python al utilizatorului
    70: Proc(70, 20, r"C:\Python312\python.exe", 450),  # un frate al lansatorului (terminalul l-a pornit)
}
SELF = 31


def test_ancestors_and_descendants_of_the_fake_tree() -> None:
    assert launcher.ancestors(TREE, SELF) == {30, 20, 10, 4}
    assert [p.pid for p in launcher.descendants(TREE, 40)] == [41]
    assert {p.pid for p in launcher.descendants(TREE, SELF)} == {40, 41, 50}
    assert launcher.ancestors(TREE, 999) == set()


def test_only_the_recorded_server_and_its_child_are_stopped_children_first() -> None:
    plan = launcher.stop_plan([TREE[40], TREE[41]], TREE, SELF)
    assert [p.pid for p in plan] == [41, 40]


def test_an_ancestor_can_never_be_the_target_even_if_the_pid_file_names_it() -> None:
    """Fișierul de PID-uri modificat (sau greșit) cu VS Code, terminalul, Explorer, lansatorul venv sau procesul curent,
    cu calea și ora de start EXACTE: niciunul nu intră în plan."""
    records = [TREE[p] for p in (4, 10, 20, 30, SELF)]
    assert launcher.stop_plan(records, TREE, SELF) == []
    assert [p.pid for p in launcher.stop_plan([*records, TREE[40]], TREE, SELF)] == [40]


@WINDOWS
def test_a_reused_pid_or_another_executable_is_left_alone() -> None:
    reused = Proc(40, 31, TREE[40].exe, 499)  # același PID, alt proces (pornit la altă oră)
    other_exe = Proc(41, 40, r"C:\Windows\notepad.exe", 501)
    unknown = Proc(40, 31, "", 0)
    gone = Proc(80, 31, r"C:\Python312\python.exe", 800)
    assert launcher.stop_plan([reused, other_exe, unknown, gone], TREE, SELF) == []
    assert launcher.same_process(TREE[40], Proc(40, 31, TREE[40].exe.upper(), 500))  # calea fără majuscule


def test_never_the_browser_window_nor_other_pythons_unless_recorded() -> None:
    """Fereastra (Edge) și alte procese Python nu sunt salvate de lansator: nu intră în plan."""
    plan = launcher.stop_plan([TREE[40], TREE[41]], TREE, SELF)
    assert not {50, 60, 70} & {p.pid for p in plan}


def test_terminate_refuses_self_and_ancestors_before_touching_any_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """A doua plasă din ``terminate_verified``: procesul curent și strămoșii lui sunt refuzați înainte de orice
    apel Windows (kernelul e fals: niciun proces real nu poate fi atins de acest test)."""
    calls: list[str] = []

    class FakeKernel:
        def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
            calls.append(name)
            raise AssertionError(f"apel Windows nepermis: {name}")

    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.setattr(launcher.os, "getpid", lambda: SELF)
    monkeypatch.setattr(launcher, "process_table", lambda: dict(TREE))
    monkeypatch.setattr(launcher, "_kernel32", lambda: FakeKernel())
    for pid in (SELF, 30, 20, 10, 4):  # lansatorul, venv, powershell, VS Code, Explorer — identitate exactă
        assert launcher.terminate_verified(TREE[pid]) is False
    assert calls == []
    with pytest.raises(AssertionError, match="apel Windows nepermis"):
        launcher.terminate_verified(TREE[40])  # serverul trece de plasă și ajunge la kernel (aici, fals)


def test_a_reused_parent_pid_is_not_an_ancestor() -> None:
    """Părintele cu PID refolosit (pornit DUPĂ copil) nu e strămoș: lanțul se oprește acolo."""
    tree = {1: Proc(1, 0, "a.exe", 10), 2: Proc(2, 9, "b.exe", 20), 9: Proc(9, 1, "c.exe", 30)}
    assert launcher.ancestors(tree, 2) == set()
    assert [p.pid for p in launcher.descendants(tree, 9)] == []  # „copilul” a pornit înaintea părintelui


@pytest.mark.parametrize("seed", range(40))
def test_random_trees_never_target_self_or_an_ancestor(seed: int) -> None:
    """Arbori aleatori, cu PID-uri refolosite și cicluri de părinți: oricare ar fi procesele salvate (chiar TOATE,
    cu identitatea exactă), planul nu conține niciodată procesul curent sau un strămoș al lui."""
    rng = random.Random(seed)
    table: dict[int, Proc] = {}
    for pid in range(1, 60):
        ppid = rng.choice([0, *table]) if table else 0
        if rng.random() < 0.1:
            ppid = rng.randrange(1, 70)  # părinte inexistent / mai nou (PID refolosit)
        table[pid] = Proc(pid, ppid, rf"C:\x\p{rng.randrange(5)}.exe", rng.randrange(1, 1000))
    for me in rng.sample(list(table), 10):
        forbidden = launcher.ancestors(table, me) | {me}
        plan = launcher.stop_plan(list(table.values()), table, me)
        assert not forbidden & {p.pid for p in plan}


# --------------------------------------------------------------------------- #
# Fluxul lansatorului, cu un sistem fals (fără procese, ferestre sau mesaje reale)
# --------------------------------------------------------------------------- #
class FakeProcess:
    def __init__(self, world: "World", pid: int, kind: str) -> None:
        self.world, self.pid, self.kind = world, pid, kind

    def poll(self) -> int | None:
        return None if self.pid in self.world.table else 0


class World:
    """Procesele „calculatorului” fals: arborele de mai sus (fără serverul și copilul lui, care apar la pornire)."""

    def __init__(self, places: installer.Places, *, ready: bool = True, browsers: bool = True,
                 window_closes_after: float = 5, ready_after: float = 1.0) -> None:
        self.places = places
        self.table = {p: v for p, v in TREE.items() if p not in (40, 41, 50)}
        self.next_pid, self.clock = 1000, 0.0
        self.ready, self.has_browsers, self.ready_after = ready, browsers, ready_after
        self.window_closes_after = window_closes_after
        self.window: FakeProcess | None = None
        self.calls: list[tuple] = []
        self.terminated: list[int] = []

    def popen(self, cmd, **kw) -> FakeProcess:  # type: ignore[no-untyped-def]
        self.next_pid += 10
        pid = self.next_pid
        kind = "browser" if "--app" in " ".join(map(str, cmd)) else "server"
        self.calls.append(("popen", kind, list(map(str, cmd)), kw.get("creationflags", 0)))
        self.table[pid] = Proc(pid, SELF, str(cmd[0]), int(self.clock * 1000) + pid)
        if kind == "server":  # copilul real al lansatorului venv
            self.table[pid + 1] = Proc(pid + 1, pid, r"C:\Python312\python.exe", int(self.clock * 1000) + pid + 1)
        else:
            self.window = FakeProcess(self, pid, kind)
            (launcher.Paths(self.places).profile / "lockfile").write_text("")
        return FakeProcess(self, pid, kind)

    def sleep(self, s: float) -> None:
        self.clock += s
        if self.window is not None and self.clock > self.window_closes_after:
            (launcher.Paths(self.places).profile / "lockfile").unlink(missing_ok=True)
            self.table.pop(self.window.pid, None)  # utilizatorul a închis fereastra

    def terminate(self, rec: Proc) -> bool:
        assert rec.pid not in launcher.ancestors(self.table, SELF) | {SELF}
        self.terminated.append(rec.pid)
        self.table.pop(rec.pid, None)
        return True

    def system(self) -> launcher.System:
        def no_message(text: str, flags: int) -> int:
            self.calls.append(("message", text, flags))
            return 0

        return launcher.System(
            popen=self.popen, message=no_message, open_url=lambda u: self.calls.append(("open_url", u)),
            start_file=lambda p: self.calls.append(("start_file", p)),
            browsers=lambda: [launcher.Browser("edge", Path("msedge.exe"))] if self.has_browsers else [],
            is_streamlit=lambda port: self.ready and self.clock > self.ready_after, port_busy=lambda port: False,
            sleep=self.sleep, monotonic=lambda: self.clock, screen=lambda: (1920, 1040),
            processes=lambda: dict(self.table), terminate=self.terminate, self_pid=lambda: SELF)


@pytest.fixture()
def places(tmp_path: Path) -> installer.Places:
    """Un program „instalat” fals (semnul instalării corespunde lock-ului), cu date în tmp."""
    app = tmp_path / "quant_risk 0.9.5 ăș" / "program"
    (app / ".venv" / "Scripts").mkdir(parents=True)
    (app / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    (app / "requirements-lock.txt").write_text("streamlit==1.66.0\n", encoding="utf-8")
    (app / "assets").mkdir()
    (app / "assets" / "quant_risk.png").write_bytes((ROOT / "assets" / "quant_risk.png").read_bytes())
    (app / ".streamlit").mkdir()
    (app / ".streamlit" / "config.toml").write_text("[server]\nport = 8599\n", encoding="utf-8")
    p = installer.Places(app.parent, app, app.parent / "data", None)
    installer.write_marker(p)
    return p


@WINDOWS
def test_normal_start_opens_an_app_window_and_stops_only_its_server(places: installer.Places) -> None:
    world = World(places)
    assert launcher.run(places, world.system(), lang="ro") == 0
    kinds = [c[1] for c in world.calls if c[0] == "popen"]
    assert kinds == ["browser", "server"]  # fereastra întâi (pagina de așteptare), apoi serverul
    browser_cmd = next(c[2] for c in world.calls if c[0] == "popen" and c[1] == "browser")
    profile = launcher.Paths(places).profile
    assert browser_cmd[1].startswith("--app=file:") and f"--user-data-dir={profile}" in browser_cmd
    assert "--no-first-run" in browser_cmd and any(a.startswith("--window-size=") for a in browser_cmd)
    server = next(c for c in world.calls if c[0] == "popen" and c[1] == "server")
    assert "--server.headless=true" in server[2] and server[3] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    server_pid = world.next_pid  # serverul e al doilea proces pornit
    assert world.terminated == [server_pid + 1, server_pid]  # copilul, apoi serverul — nimic altceva
    assert not [c for c in world.calls if c[0] in ("message", "open_url", "start_file")]
    assert not launcher.Paths(places).pids.exists() and not launcher.Paths(places).state.exists()


@WINDOWS
def test_without_edge_or_chrome_the_normal_browser_and_a_stop_message(places: installer.Places) -> None:
    world = World(places, browsers=False)
    assert launcher.run(places, world.system(), lang="en") == 0
    opened = [c for c in world.calls if c[0] == "open_url"]
    shown = [c for c in world.calls if c[0] == "message"]
    assert opened == [("open_url", "http://localhost:8599")]
    assert len(shown) == 1 and "press OK: the program stops" in shown[0][1]
    assert len(world.terminated) == 2  # serverul și copilul lui, după OK


@WINDOWS
def test_server_that_does_not_start_shows_an_error_and_never_touches_the_window(places: installer.Places) -> None:
    world = World(places, ready=False, window_closes_after=10_000)  # fereastra rămâne deschisă (pagina de așteptare)
    with pytest.raises(launcher.LaunchError) as err:
        launcher.run(places, world.system(), lang="ro")
    assert "Programul nu a pornit" in str(err.value) and "START_AICI.bat" in str(err.value)
    assert world.window is not None and world.window.pid not in world.terminated  # browserul nu se oprește din cod
    assert len(world.terminated) == 2


@WINDOWS
def test_window_closed_before_the_server_is_ready_just_stops_the_server(places: installer.Places) -> None:
    """Utilizatorul închide fereastra de așteptare: serverul pornit se oprește, fără browserul obișnuit și fără
    mesajul „rulează” (înainte de reparație ar fi fost luat drept „fereastra nu s-a deschis”)."""
    world = World(places, window_closes_after=3, ready_after=20)
    assert launcher.run(places, world.system(), lang="ro") == 0
    assert not [c for c in world.calls if c[0] in ("message", "open_url")]
    assert len(world.terminated) == 2 and world.clock < 20  # nu a așteptat serverul


def test_missing_installation_offers_start_aici_and_starts_nothing(places: installer.Places) -> None:
    places.marker.unlink()
    (places.root / "START_AICI.bat").write_text("@echo off\r\n", encoding="ascii")
    world = World(places)
    system = world.system()
    system.message = lambda text, flags: (world.calls.append(("message", text, flags)), launcher.IDYES)[1]
    assert launcher.run(places, system, lang="ro") == 1
    assert [c[0] for c in world.calls] == ["message", "start_file"]
    assert world.calls[1][1] == str(places.root / "START_AICI.bat") and not world.terminated


@WINDOWS
def test_second_start_only_opens_a_window_to_the_running_server(places: installer.Places) -> None:
    paths = launcher.Paths(places)
    paths.run.mkdir(parents=True)
    held = launcher.InstanceLock(places.app, paths.run)
    assert held.acquire()  # prima pornire „rulează”
    try:
        launcher.write_json(paths.state, {"url": "http://localhost:8599", "port": 8599})
        paths.loading.write_text("<html></html>", encoding="utf-8")
        world = World(places)
        assert launcher.run(places, world.system(), lang="ro") == 0
        assert [c[1] for c in world.calls if c[0] == "popen"] == ["browser"]  # niciun al doilea server
        assert world.terminated == []  # și nimic oprit
    finally:
        held.release()


@WINDOWS
def test_a_server_left_by_a_killed_launcher_is_stopped_only_if_verified(places: installer.Places) -> None:
    """La pornire: fișierul de PID-uri rămas (lansatorul oprit forțat) → oprit doar ce corespunde exact; VS Code din
    același fișier (identitate exactă!) rămâne, fiind strămoș."""
    paths = launcher.Paths(places)
    world = World(places)
    orphan = Proc(900, 1, r"D:\qr\program\.venv\Scripts\python.exe", 90)
    world.table[900] = orphan
    stale = Proc(901, 900, r"C:\Python312\python.exe", 91)  # nu mai există
    launcher.write_pids(paths.pids, None, [orphan, stale, TREE[10]])
    assert launcher.run(places, world.system(), lang="ro") == 0
    assert world.terminated[0] == 900 and 10 not in world.terminated and 10 in world.table


def test_loading_page_has_logo_title_and_the_health_check() -> None:
    page = launcher.loading_html("http://localhost:8599", None, b"\x89PNG", timeout_s=10)
    assert "<title>quant_risk</title>" in page and 'rel="icon" href="data:image/png;base64,' in page
    assert '"http://localhost:8599/_stcore/health"' in page and "location.replace(target)" in page
    assert "Se pornește programul" in page and "The program is starting" in page  # limba nealeasă: ambele
    assert "const started = Date.now(), limit = 10000;" in page
    only_en = launcher.loading_html("http://localhost:8599", "en", None)
    assert "The program is starting" in only_en and "Se pornește" not in only_en and "data:image" not in only_en


# --------------------------------------------------------------------------- #
# Browserul: găsit în registru / folderele standard, nimic presupus; profilul programului
# --------------------------------------------------------------------------- #
@WINDOWS
def test_browsers_found_in_the_registry_and_standard_folders(tmp_path: Path) -> None:
    edge = tmp_path / "Edge" / "msedge.exe"
    chrome = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    for exe in (edge, chrome):
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
    reg = {("HKLM", f"{launcher.APP_PATHS_KEY}\\msedge.exe", ""): str(edge)}
    env = {"LOCALAPPDATA": str(tmp_path)}  # Chrome instalat doar pentru utilizator
    found = launcher.find_browsers(lambda h, k, v: reg.get((h, k, v)), env)
    assert found == [launcher.Browser("edge", edge), launcher.Browser("chrome", chrome)]
    reg[("HKCU", launcher.USER_CHOICE_KEY, "ProgId")] = "ChromeHTML"  # browserul implicit: Chrome
    assert [b.kind for b in launcher.find_browsers(lambda h, k, v: reg.get((h, k, v)), env)] == ["chrome", "edge"]


def test_no_browser_when_nothing_is_installed_or_the_file_is_missing(tmp_path: Path) -> None:
    reg = {("HKLM", f"{launcher.APP_PATHS_KEY}\\msedge.exe", ""): str(tmp_path / "lipsa" / "msedge.exe")}
    assert launcher.find_browsers(lambda h, k, v: reg.get((h, k, v)), {}) == []


def test_browser_command_uses_the_program_profile_and_sizes_only_the_first_time(tmp_path: Path) -> None:
    b = launcher.Browser("edge", Path(r"C:\Edge\msedge.exe"))
    first = launcher.browser_command(b, "http://localhost:8501", tmp_path / "data ș" / "browser", True, (1366, 728))
    assert first[:2] == [r"C:\Edge\msedge.exe", "--app=http://localhost:8501"]
    assert f"--user-data-dir={tmp_path / 'data ș' / 'browser'}" in first and "--window-size=1229,655" in first
    later = launcher.browser_command(b, "http://localhost:8501", tmp_path, False)
    assert not any(a.startswith("--window-size") for a in later)


@WINDOWS
def test_instance_lock_is_per_installation(tmp_path: Path) -> None:
    a = launcher.InstanceLock(tmp_path / "program", tmp_path)
    b = launcher.InstanceLock(tmp_path / "program", tmp_path)
    c = launcher.InstanceLock(tmp_path / "alt program", tmp_path)
    try:
        assert a.acquire() and not b.acquire() and c.acquire()
    finally:
        for lock in (a, b, c):
            lock.release()
    d = launcher.InstanceLock(tmp_path / "program", tmp_path)
    assert d.acquire()  # eliberat → din nou liber
    d.release()


def test_product_code_has_no_forbidden_way_to_stop_processes() -> None:
    """Regula din audit: nicio oprire după nume / port / titlu de fereastră / grup de consolă și niciun job în codul
    programului; singurul loc care oprește un proces e ``launcher.terminate_verified`` (handle verificat)."""
    forbidden = re.compile(r"taskkill|Stop-Process|os\.kill\(|killpg|GenerateConsoleCtrlEvent|CTRL_C_EVENT|"
                           r"CTRL_BREAK_EVENT|PostMessage|SendMessage|WM_CLOSE|EnumWindows|TerminateJobObject|"
                           r"AssignProcessToJobObject|signal\.signal|atexit\.register|getppid|\.terminate\(\)|"
                           r"\.kill\(\)|psutil")
    product = [p for p in ROOT.glob("*.py")] + [ROOT / "tools" / n for n in ("launcher.py", "installer.py",
                                                                             "app_port.py", "health_check.py")]
    for path in product:
        hits = [m.group(0) for m in forbidden.finditer(path.read_text(encoding="utf-8"))]
        assert not hits, (path.name, hits)
    src = (ROOT / "tools" / "launcher.py").read_text(encoding="utf-8")
    assert src.count("k32.TerminateProcess(") == 1


# --------------------------------------------------------------------------- #
# Procese reale cu scripturi false (stub): fără ferestre, fără browser
# --------------------------------------------------------------------------- #
STUB_SERVER = """
import http.server, subprocess, sys
port = int(sys.argv[1])
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])  # un copil, ca la un server real
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a):
        pass
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
"""
STUB_BROWSER = """
import sys, time
from pathlib import Path
profile = Path(sys.argv[1])
lock = profile / "lockfile"
time.sleep(float(sys.argv[2]))  # o fereastră care pornește încet (calculator încărcat)
lock.write_text("")
end = time.time() + 600
while time.time() < end and not (profile / "close.request").exists():
    time.sleep(0.1)
lock.unlink()
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@WINDOWS
@pytest.mark.parametrize("window_delay", [0.0, 3.0])
def test_real_stub_processes_stop_exactly_the_recorded_tree(places: installer.Places, tmp_path: Path,
                                                            window_delay: float) -> None:
    """Serverul fals (cu un copil) și „fereastra” falsă sunt procese reale: la „închiderea ferestrei” lansatorul
    oprește serverul și copiii lui (verificați prin handle), iar un Python străin pornit de test, procesul testului
    și strămoșii lui (terminalul, VS Code) rămân neatinși.

    Misiunea 31 (testul pica sub încărcare): „fereastra” falsă pornea după ce serverul era gata, testul o „închidea”
    imediat, iar lansatorul nu-i vedea niciodată profilul folosit → calea fără Edge / Chrome (adresa în browserul
    obișnuit + mesaj). Acum serverul e „gata” doar după ce lansatorul a putut vedea fereastra deschisă (ca în realitate:
    pagina de așteptare apare înaintea serverului), iar termenele sunt largi; verificările sunt aceleași. Varianta
    ``window_delay = 3`` (fereastra pornește cu 3 s mai târziu) pica înainte cu exact eroarea din suita M30."""
    port = _free_port()
    (places.app / ".streamlit" / "config.toml").write_text(f"[server]\nport = {port}\n", encoding="utf-8")
    server_py, browser_py = tmp_path / "stub_server.py", tmp_path / "stub_browser.py"
    server_py.write_text(STUB_SERVER, encoding="utf-8")
    browser_py.write_text(STUB_BROWSER, encoding="utf-8")
    me = os.getpid()
    table = launcher.process_table()
    protected = launcher.ancestors(table, me) | {me}
    hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # nicio consolă vizibilă, nici pentru stub-uri
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], creationflags=hidden)
    spawned: list[subprocess.Popen] = []
    calls: list[tuple] = []

    def popen(cmd, **kw):  # type: ignore[no-untyped-def]
        kw["creationflags"] = kw.get("creationflags", 0) | hidden
        proc = subprocess.Popen(cmd, **kw)
        spawned.append(proc)
        return proc

    def terminate(rec: Proc) -> bool:
        assert rec.pid not in protected and rec.pid != decoy.pid
        return launcher.terminate_verified(rec)

    paths = launcher.Paths(places)
    window_seen = threading.Event()

    def is_streamlit(p: int) -> bool:
        # „gata” abia la a doua verificare după ce profilul ferestrei e folosit: între ele, wait_ready întreabă
        # WindowWatch (cancelled), care vede profilul — fereastra e deci „văzută” înainte de orice „închidere”
        if not window_seen.is_set():
            if launcher.profile_in_use(paths.profile):
                window_seen.set()
            return False
        return installer.is_streamlit(p)

    system = launcher.System(
        popen=popen, message=lambda text, flags: calls.append(("message", text)) or 0,
        open_url=lambda u: calls.append(("open_url", u)), start_file=lambda p: calls.append(("start_file", p)),
        browsers=lambda: [launcher.Browser("stub", Path(sys.executable))],
        browser_cmd=lambda browser, url, profile, first, screen: [sys.executable, str(browser_py), str(profile),
                                                                  str(window_delay)],
        server_cmd=lambda pl, p: [sys.executable, str(server_py), str(p)], terminate=terminate,
        is_streamlit=is_streamlit)
    result: dict[str, object] = {}
    runner = threading.Thread(target=lambda: result.setdefault("code", launcher.run(places, system, lang="ro")))
    try:
        runner.start()
        deadline = time.time() + 180  # sub încărcare (suita completă cu alte rulări) pornirea durează
        recorded: list[Proc] = []
        while time.time() < deadline:
            recorded = launcher.read_pids(paths.pids)
            if len(recorded) >= 3 and launcher.read_json(paths.state):  # serverul + copiii lui, după „gata”
                break
            time.sleep(0.2)
        assert len(recorded) >= 3, recorded
        assert all(launcher.is_alive(r) for r in recorded)
        assert not {r.pid for r in recorded} & (protected | {decoy.pid})
        assert window_seen.is_set()
        (paths.profile / "close.request").write_text("")  # utilizatorul închide fereastra
        runner.join(180)
        assert not runner.is_alive() and result.get("code") == 0
        assert not any(launcher.is_alive(r) for r in recorded)  # tot arborele serverului oprit
        assert decoy.poll() is None  # străinul trăiește
        assert calls == []  # niciun mesaj, nicio adresă deschisă
    finally:
        (paths.profile / "close.request").parent.mkdir(parents=True, exist_ok=True)
        (paths.profile / "close.request").write_text("")
        runner.join(30)
        for rec in launcher.read_pids(paths.pids):  # doar dacă testul a căzut la mijloc: tot verificat
            launcher.terminate_verified(rec)
        for proc in [decoy, *spawned]:  # procesele pornite de test, prin handle-ul propriu
            if proc.poll() is None:
                proc.kill()
                proc.wait(10)



def test_browser_profile_and_run_state_do_not_move_to_a_new_version(tmp_path: Path) -> None:
    """Profilul browserului ferestrei (cache Edge / Chrome) și PID-urile serverului rămân în versiunea veche."""
    import datahome
    from tests.test_datahome import _legacy_install

    v091 = tmp_path / "quant_risk"
    _legacy_install(v091)
    v092 = tmp_path / "quant_risk_0.9.2"
    (v092 / "program").mkdir(parents=True)
    (v092 / "program" / "version.py").write_text('__version__ = "0.9.2"\n', encoding="utf-8")
    datahome.copy_previous(datahome.find_previous(v092)[0], v092 / "data", confirmed=True)
    for rel in ("browser/Default/Preferences", "run/server_pids.json"):
        (v092 / "data" / rel).parent.mkdir(parents=True, exist_ok=True)
        (v092 / "data" / rel).write_text("{}", encoding="utf-8")
    v093 = tmp_path / "quant_risk_0.9.3"
    (v093 / "program").mkdir(parents=True)
    found = {d.version: d for d in datahome.find_previous(v093)}
    copied = datahome.copy_previous(found["0.9.2"], v093 / "data", confirmed=True)
    assert "browser" not in copied and "run" not in copied and "watchlist.sqlite" in copied
    assert not (v093 / "data" / "browser").exists() and not (v093 / "data" / "run").exists()
