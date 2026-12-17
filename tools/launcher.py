"""tools/launcher.py — pornirea quant_risk „ca aplicație”, fără fereastra de consolă (ținta scurtăturilor).

Rulat de ``pythonw.exe`` din mediul programului (scurtătura „quant_risk” de pe Desktop / din meniul Start, creată din
Setări sau din asistent). ``START_AICI.bat`` rămâne varianta de rezervă (cu fereastra neagră) și singurul drum
pentru instalare.

1. O singură pornire per instalare (un mutex Windows): o a doua pornire doar deschide încă o fereastră spre serverul
   existent — nu pornește un al doilea server pe aceleași date.
2. Fereastra: Microsoft Edge sau Google Chrome cu ``--app=`` (fără bara de adrese și file) și un profil SEPARAT al
   programului (``<date>/browser``), nu profilul personal al utilizatorului. Browserul se găsește în registru (cheile
   „App Paths” ale utilizatorului și ale calculatorului) și în folderele lui standard; fișierul trebuie să existe.
   Ordinea: browserul implicit dacă e unul dintre ele, altfel Edge, altfel Chrome.
3. Fereastra se deschide imediat pe o pagină locală „Se pornește…” (sigla), care trece singură la aplicație când
   serverul răspunde.
4. Serverul Streamlit pornește fără fereastră (``CREATE_NO_WINDOW``), cu ieșirea în ``<date>/logs/app_server.log``.
5. Închiderea ferestrei (profilul browserului eliberat: fișierul ``lockfile`` al Chromium dispare, procesul pornit se
   termină) → serverul e oprit.
6. Fără Edge / Chrome (sau dacă fereastra nu se deschide): browserul obișnuit + o fereastră mică „quant_risk rulează”
   al cărei OK oprește programul (altfel serverul ar rămâne pornit, nevăzut).
7. Orice eroare de pornire → o fereastră de mesaj cu ce s-a întâmplat și ce faci (nu dispare totul în tăcere);
   jurnalul lansatorului în ``<date>/logs/launcher.log``.

**Oprirea proceselor — regulile (misiunea 25, după auditul ``out/m25_audit_procese.md``):**

* se opresc DOAR procesele pornite de lansator (serverul și copiii lui), salvate la pornire în
  ``<date>/run/server_pids.json`` cu calea executabilului și ora de start;
* la oprire, fiecare PID e reverificat prin handle-ul deschis pentru oprire (aceeași cale, aceeași oră de start);
  orice nepotrivire → nu face nimic;
* un strămoș al procesului curent (terminalul, VS Code, Explorer…) nu poate fi ținta, nici dacă fișierul ar fi
  modificat (:func:`stop_plan`);
* niciodată după nume, după port, după titlul ferestrei sau pe grupul de consolă; browserul nu se oprește niciodată
  din cod (se închide doar de utilizator);
* un server rămas după o oprire forțată a lansatorului e oprit la pornirea următoare, prin același fișier și aceeași
  verificare.

Doar biblioteca standard; locurile, mediul aplicației, porturile și semnul instalării vin din ``installer.py``.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import traceback
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

APP = Path(__file__).resolve().parents[1]
TOOLS = APP / "tools"
for _p in (str(APP), str(TOOLS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import i18n  # noqa: E402 - doar biblioteca standard
import installer  # noqa: E402 - doar biblioteca standard

LOG_NAME = "launcher.log"
SERVER_LOG = "app_server.log"
#: Folderele din folderul de date: profilul browserului (separat de cel personal) și starea pornirii curente.
BROWSER_DIR = "browser"
RUN_DIR = "run"
STATE_FILE = "server.json"
PIDS_FILE = "server_pids.json"
LOADING_FILE = "loading.html"
#: Cât așteaptă serverul (prima pornire după o instalare: ~1 minut cât Windows și antivirusul verifică fișierele).
READY_TIMEOUT = 240.0
#: Cât așteaptă profilul browserului să fie folosit (fișierul ``lockfile``) după pornirea ferestrei.
WINDOW_TIMEOUT = 30.0
#: Cât așteaptă oprirea unui proces după ``TerminateProcess``.
STOP_WAIT_MS = 5000
#: Jurnalul lansatorului se rotește peste această dimensiune (păstrează o copie ``.1``).
LOG_MAX_BYTES = 1_000_000
#: Dimensiunea ferestrei la prima pornire (apoi browserul o ține minte în profil), cel mult 90% din ecran.
FIRST_WINDOW = (1440, 920)

# MessageBox (user32)
MB_OK, MB_YESNO = 0x0, 0x4
MB_ICONERROR, MB_ICONWARNING, MB_ICONINFORMATION = 0x10, 0x30, 0x40
MB_SETFOREGROUND, MB_TOPMOST = 0x10000, 0x40000
IDYES = 6

#: Browserele cu modul ``--app`` (Chromium): tipul, numele executabilului, folderele standard, ProgID-urile implicite.
BROWSERS: tuple[tuple[str, str, tuple[tuple[str, str], ...], tuple[str, ...]], ...] = (
    ("edge", "msedge.exe",
     (("ProgramFiles(x86)", r"Microsoft\Edge\Application"), ("ProgramFiles", r"Microsoft\Edge\Application"),
      ("LOCALAPPDATA", r"Microsoft\Edge\Application")), ("MSEdgeHTM", "MSEdgeBHTML")),
    ("chrome", "chrome.exe",
     (("ProgramFiles", r"Google\Chrome\Application"), ("ProgramFiles(x86)", r"Google\Chrome\Application"),
      ("LOCALAPPDATA", r"Google\Chrome\Application")), ("ChromeHTML", "ChromeBHTML")),
)
APP_PATHS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
USER_CHOICE_KEY = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"


# --------------------------------------------------------------------------- #
# Procesele: identitatea și planul de oprire (logică pură, testată pe arbori falși)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Proc:
    """Un proces: PID-ul, părintele, calea executabilului și ora de start (FILETIME, intervale de 100 ns).

    PID-ul singur nu identifică un proces (Windows îl refolosește); perechea (cale, oră de start) da."""

    pid: int
    ppid: int
    exe: str
    created: int


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)) if path else ""


def same_process(record: Proc, live: Proc | None) -> bool:
    """``live`` e exact procesul salvat în ``record``: aceeași cale a executabilului și aceeași oră de start (și
    ambele cunoscute — un proces pe care nu-l putem citi nu e niciodată „al nostru”)."""
    return (live is not None and bool(record.exe) and record.created > 0 and live.pid == record.pid
            and live.created == record.created and _norm(live.exe) == _norm(record.exe))


def ancestors(table: Mapping[int, Proc], pid: int) -> set[int]:
    """Strămoșii lui ``pid`` (părinte, bunic, …). Un părinte e luat în seamă doar dacă a pornit înaintea copilului
    (altfel PID-ul părintelui a fost refolosit de un proces mai nou, care nu e strămoș)."""
    out: set[int] = set()
    cur = table.get(pid)
    while cur is not None:
        parent = table.get(cur.ppid)
        if parent is None or parent.pid in out or parent.pid == cur.pid or parent.created > cur.created:
            break
        out.add(parent.pid)
        cur = parent
    return out


def descendants(table: Mapping[int, Proc], pid: int) -> list[Proc]:
    """Urmașii lui ``pid`` (copii, nepoți, …), fiecare pornit după părintele lui; în ordinea lățimii."""
    root = table.get(pid)
    if root is None:
        return []
    out: list[Proc] = []
    queue = [root]
    seen = {root.pid}
    while queue:
        parent = queue.pop(0)
        for p in table.values():
            if p.ppid == parent.pid and p.pid not in seen and p.created >= parent.created:
                seen.add(p.pid)
                out.append(p)
                queue.append(p)
    return out


def stop_plan(records: Sequence[Proc], table: Mapping[int, Proc], self_pid: int) -> list[Proc]:
    """Ce se poate opri, în ordine (copiii înaintea părinților): DOAR procesele salvate care există încă exact așa
    (:func:`same_process`) și care NU sunt procesul curent sau un strămoș al lui."""
    forbidden = ancestors(table, self_pid) | {self_pid}
    ok = [r for r in records if r.pid not in forbidden and same_process(r, table.get(r.pid))]
    depth = {r.pid: len(ancestors(table, r.pid)) for r in ok}
    return sorted(ok, key=lambda r: -depth[r.pid])


# --------------------------------------------------------------------------- #
# Procesele: Windows (citire și oprire prin handle)
# --------------------------------------------------------------------------- #
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000


def _kernel32() -> Any:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    return k32


def _identity(k32: Any, handle: Any) -> tuple[str, int] | None:
    """(calea executabilului, ora de start) citite prin handle; ``None`` = nu se poate citi."""
    import ctypes
    from ctypes import wintypes

    buf = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(32768)
    if not k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
        return None
    times = [wintypes.FILETIME() for _ in range(4)]
    if not k32.GetProcessTimes(handle, *[ctypes.byref(x) for x in times]):
        return None
    created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    return buf.value, created


def process_table() -> dict[int, Proc]:
    """Toate procesele vizibile (PID, părinte, cale, oră de start). Doar citire."""
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    k32 = _kernel32()
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return {}
    table: dict[int, Proc] = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            pid, ppid = int(entry.th32ProcessID), int(entry.th32ParentProcessID)
            exe, created = "", 0
            handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
            if handle:
                try:
                    ident = _identity(k32, handle)
                    if ident is not None:
                        exe, created = ident
                finally:
                    k32.CloseHandle(handle)
            table[pid] = Proc(pid, ppid, exe, created)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return table


def terminate_verified(record: Proc) -> bool:
    """Oprește procesul ``record`` DOAR dacă handle-ul deschis acum pentru oprire arată exact aceeași cale și aceeași
    oră de start (verificarea și oprirea pe același handle: PID-ul nu poate fi refolosit între ele)."""
    if os.name != "nt" or not record.exe or record.created <= 0:
        return False
    me = os.getpid()
    if record.pid == me or record.pid in ancestors(process_table(), me):  # a doua plasă, după stop_plan
        return False
    k32 = _kernel32()
    handle = k32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, record.pid)
    if not handle:
        return False
    try:
        ident = _identity(k32, handle)
        if ident is None or not same_process(record, Proc(record.pid, record.ppid, ident[0], ident[1])):
            return False
        if not k32.TerminateProcess(handle, 1):
            return False
        k32.WaitForSingleObject(handle, STOP_WAIT_MS)
        return True
    finally:
        k32.CloseHandle(handle)


def is_alive(record: Proc) -> bool:
    """Procesul salvat încă rulează (același PID, aceeași cale, aceeași oră de start)."""
    return same_process(record, process_table().get(record.pid))


# --------------------------------------------------------------------------- #
# Browserul
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Browser:
    kind: str  # "edge" / "chrome"
    exe: Path


def _read_registry(hive: str, key: str, value: str = "") -> str | None:
    """O valoare din registru (``hive`` = ``HKCU`` / ``HKLM``), în ambele vederi (64 și 32 de biți). Doar citire."""
    try:
        import winreg
    except ImportError:
        return None
    root = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}[hive]
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as k:
                data, _ = winreg.QueryValueEx(k, value)
                if isinstance(data, str) and data.strip():
                    return data.strip()
        except OSError:
            continue
    return None


def find_browsers(read_registry: Callable[[str, str, str], str | None] = _read_registry,
                  env: Mapping[str, str] | None = None) -> list[Browser]:
    """Edge și Chrome instalate (fișierul verificat), în ordinea preferată: întâi browserul implicit al utilizatorului
    dacă e unul dintre ele, apoi Edge, apoi Chrome. Nimic presupus: doar ce arată registrul sau folderele standard."""
    e = os.environ if env is None else env
    found: list[Browser] = []
    for kind, exe, folders, _ in BROWSERS:
        candidates = [read_registry(h, f"{APP_PATHS_KEY}\\{exe}", "") for h in ("HKCU", "HKLM")]
        candidates += [str(Path(e[var]) / sub / exe) for var, sub in folders if e.get(var)]
        for c in candidates:
            if c and Path(c.strip('"')).is_file():
                found.append(Browser(kind, Path(c.strip('"'))))
                break
    prog_id = read_registry("HKCU", USER_CHOICE_KEY, "ProgId") or ""
    default = next((kind for kind, _, _, ids in BROWSERS if prog_id in ids), None)
    return sorted(found, key=lambda b: b.kind != default)


def window_size(screen: tuple[int, int] | None) -> tuple[int, int]:
    w, h = FIRST_WINDOW
    if screen and screen[0] > 0 and screen[1] > 0:
        w, h = min(w, int(screen[0] * 0.9)), min(h, int(screen[1] * 0.9))
    return w, h


def screen_size() -> tuple[int, int] | None:
    try:
        import ctypes

        user32 = ctypes.windll.user32
        return user32.GetSystemMetrics(16), user32.GetSystemMetrics(17)  # zona de lucru (fără bara de activități)
    except (AttributeError, OSError):
        return None


def browser_command(browser: Browser, url: str, profile: Path, first: bool,
                    screen: tuple[int, int] | None = None) -> list[str]:
    """Fereastra de aplicație: ``--app`` (fără bară de adrese și file), profilul programului, fără ecranele de
    primă rulare; dimensiunea doar la prima pornire (apoi o ține minte browserul)."""
    cmd = [str(browser.exe), f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
           "--no-default-browser-check"]
    if first:
        w, h = window_size(screen)
        cmd.append(f"--window-size={w},{h}")
    return cmd


def profile_in_use(profile: Path) -> bool:
    """Chromium ține ``lockfile`` deschis în profil cât rulează (îl șterge la ieșire, și după o cădere)."""
    return (profile / "lockfile").exists()


# --------------------------------------------------------------------------- #
# O singură pornire per instalare
# --------------------------------------------------------------------------- #
class InstanceLock:
    """Un mutex Windows cu numele derivat din folderul programului (eliberat de sistem la ieșire, oricum ar ieși
    lansatorul); în afara Windows, un fișier blocat cu ``fcntl``. Nu oprește nimic."""

    def __init__(self, app: Path, run_dir: Path) -> None:
        digest = hashlib.sha256(str(app).lower().encode("utf-8")).hexdigest()[:16]
        self.name = f"Local\\quant_risk_launcher_{digest}"
        self.lock_file = run_dir / "launcher.lock"
        self.handle: Any = None

    def acquire(self) -> bool:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.restype = wintypes.HANDLE
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.c_wchar_p]
            self.handle = k32.CreateMutexW(None, False, self.name)
            return bool(self.handle) and ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
        import fcntl

        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.lock_file, "a+")  # noqa: SIM115 - ținut deschis cât rulează lansatorul
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def release(self) -> None:
        if self.handle is None:
            return
        if os.name == "nt":
            import ctypes

            ctypes.windll.kernel32.CloseHandle(self.handle)
        else:
            self.handle.close()
        self.handle = None


# --------------------------------------------------------------------------- #
# Texte, jurnal, mesaje
# --------------------------------------------------------------------------- #
def texts(key: str, lang: str | None, **params: Any) -> str:
    """Textul în limba aleasă; limba încă nealeasă (prima pornire) → ambele limbi."""
    langs = [lang] if lang in i18n.LANGS else list(i18n.LANGS)
    return "\n\n".join(str(i18n.tr(x, key, **params)) for x in langs)


class Log:
    """Jurnalul lansatorului (fără consolă: totul în fișier, cu ora)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file() and path.stat().st_size > LOG_MAX_BYTES:
                path.replace(path.with_name(path.name + ".1"))
        except OSError:
            pass

    def __call__(self, text: str) -> None:
        try:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
        except OSError:
            pass


def message_box(text: str, flags: int) -> int:
    """O fereastră de mesaj Windows (lansatorul n-are consolă); în afara Windows, textul pe stderr."""
    try:
        import ctypes

        return int(ctypes.windll.user32.MessageBoxW(None, text, "quant_risk", flags | MB_SETFOREGROUND | MB_TOPMOST))
    except (AttributeError, OSError):
        print(text, file=sys.stderr)
        return 0


# --------------------------------------------------------------------------- #
# Pagina de așteptare, starea, PID-urile
# --------------------------------------------------------------------------- #
def loading_html(url: str, lang: str | None, icon_png: bytes | None, timeout_s: float = READY_TIMEOUT) -> str:
    """Pagina locală de așteptare: sigla și „Se pornește…”; trece singură la ``url`` când serverul răspunde; după
    ``timeout_s`` spune că programul nu a pornit (lansatorul arată atunci și mesajul cu detaliile)."""
    import html as _html

    langs = [lang] if lang in i18n.LANGS else list(i18n.LANGS)
    icon = f"data:image/png;base64,{base64.b64encode(icon_png).decode('ascii')}" if icon_png else ""

    def paras(key: str) -> str:
        return "".join(f"<p>{_html.escape(str(i18n.tr(x, key)))}</p>" for x in langs)

    favicon = f'<link rel="icon" href="{icon}">' if icon else ""
    logo = f'<img src="{icon}" alt="" width="96" height="96">' if icon else ""
    return f"""<!doctype html>
<html lang="{langs[0]}"><head><meta charset="utf-8"><title>quant_risk</title>{favicon}
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root {{ --bg: #fcfcfb; --fg: #1a1a1a; --muted: #5f6368; --accent: #1f5fae; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #15171b; --fg: #e8e8e6; --muted: #a0a4ab; --accent: #6aa6ff; }} }}
html, body {{ height: 100%; margin: 0; background: var(--bg); color: var(--fg);
  font-family: "Segoe UI", system-ui, sans-serif; }}
main {{ height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 8px; padding: 0 16px; text-align: center; }}
h1 {{ font-size: 22px; font-weight: 600; margin: 8px 0 0; }}
p {{ margin: 0; }}
.note {{ color: var(--muted); font-size: 14px; max-width: 520px; display: none; }}
.bar {{ width: 180px; height: 4px; border-radius: 2px; background: color-mix(in srgb, var(--accent) 20%, transparent);
  overflow: hidden; margin-top: 8px; }}
.bar::after {{ content: ""; display: block; width: 40%; height: 100%; background: var(--accent);
  animation: run 1.2s ease-in-out infinite; }}
@keyframes run {{ from {{ transform: translateX(-100%); }} to {{ transform: translateX(250%); }} }}
</style></head>
<body><main>{logo}<h1>quant_risk</h1><div id="wait">{paras("launcher.loading.text")}</div>
<div class="bar" id="bar"></div><div class="note" id="slow">{paras("launcher.loading.slow")}</div>
<div class="note" id="failed">{paras("launcher.loading.failed")}</div></main>
<script>
const health = {json.dumps(url.rstrip("/") + "/_stcore/health")}, target = {json.dumps(url)};
const started = Date.now(), limit = {int(timeout_s * 1000)};
async function tick() {{
  try {{ await fetch(health, {{mode: "no-cors", cache: "no-store"}}); location.replace(target); return; }}
  catch (e) {{ /* the server is not listening yet */ }}
  const waited = Date.now() - started;
  if (waited > 8000) document.getElementById("slow").style.display = "block";
  if (waited > limit) {{
    for (const id of ["wait", "bar", "slow"]) document.getElementById(id).style.display = "none";
    document.getElementById("failed").style.display = "block";
    return;
  }}
  setTimeout(tick, 500);
}}
tick();
</script></body></html>
"""


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_pids(path: Path) -> list[Proc]:
    """Procesele salvate la pornire (lista goală dacă fișierul lipsește sau e stricat)."""
    data = read_json(path)
    out = []
    for item in (data or {}).get("processes", []) if isinstance(data, dict) else []:
        try:
            out.append(Proc(int(item["pid"]), int(item["ppid"]), str(item["exe"]), int(item["created"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def write_pids(path: Path, launcher: Proc | None, processes: Sequence[Proc]) -> None:
    write_json(path, {"launcher": asdict(launcher) if launcher else None,
                      "processes": [asdict(p) for p in processes]})


# --------------------------------------------------------------------------- #
# Sistemul (înlocuit în teste)
# --------------------------------------------------------------------------- #
@dataclass
class System:
    """Tot ce atinge calculatorul (procese, browser, mesaje, timp) — un singur loc de înlocuit în teste."""

    popen: Callable[..., Any] = subprocess.Popen
    message: Callable[[str, int], int] = message_box
    open_url: Callable[[str], Any] = webbrowser.open
    start_file: Callable[[str], Any] = getattr(os, "startfile", lambda p: None)
    browsers: Callable[[], list[Browser]] = find_browsers
    browser_cmd: Callable[..., list[str]] = browser_command
    server_cmd: Callable[[installer.Places, int], list[str]] | None = None
    is_streamlit: Callable[[int], bool] = installer.is_streamlit
    port_busy: Callable[[int], bool] = installer.port_busy
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    screen: Callable[[], tuple[int, int] | None] = screen_size
    processes: Callable[[], dict[int, Proc]] = process_table
    terminate: Callable[[Proc], bool] = terminate_verified
    self_pid: Callable[[], int] = os.getpid
    #: cine a fost oprit (pentru teste și jurnal)
    stopped: list[Proc] = field(default_factory=list)


@dataclass
class Paths:
    places: installer.Places

    @property
    def logs(self) -> Path:
        return self.places.home / "logs"

    @property
    def run(self) -> Path:
        return self.places.home / RUN_DIR

    @property
    def state(self) -> Path:
        return self.run / STATE_FILE

    @property
    def pids(self) -> Path:
        return self.run / PIDS_FILE

    @property
    def loading(self) -> Path:
        return self.run / LOADING_FILE

    @property
    def profile(self) -> Path:
        return self.places.home / BROWSER_DIR

    @property
    def icon(self) -> Path:
        return self.places.app / "assets" / "quant_risk.png"


# --------------------------------------------------------------------------- #
# Pașii
# --------------------------------------------------------------------------- #
class LaunchError(Exception):
    """O eroare de pornire cu mesajul pentru utilizator (deja tradus)."""


def server_command(places: installer.Places, port: int) -> list[str]:
    return [str(places.python), "-m", "streamlit", "run", "app.py", "--server.headless=true",
            f"--server.port={port}", "--server.showEmailPrompt=false", "--browser.gatherUsageStats=false"]


def start_server(places: installer.Places, paths: Paths, port: int, system: System, log: Log) -> Any:
    """Serverul fără fereastră, cu ieșirea în ``app_server.log``; PID-ul lui (cu calea și ora de start) se salvează
    imediat în :data:`PIDS_FILE`."""
    env = installer.app_env(places)
    import datahome

    datahome.apply_env(env)  # folderul de date (schema, subfolderele), ca la START_AICI.bat
    server_log = paths.logs / SERVER_LOG
    server_log.parent.mkdir(parents=True, exist_ok=True)
    if server_log.is_file():
        server_log.replace(server_log.with_name(SERVER_LOG + ".1"))
    cmd = (system.server_cmd or server_command)(places, port)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with server_log.open("wb") as out:
        proc = system.popen(cmd, cwd=str(places.app), env=env, stdout=out, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, creationflags=flags)
    record_started(paths, proc.pid, system, log)
    log(f"server pid={proc.pid} port={port}")
    return proc


def record_started(paths: Paths, server_pid: int, system: System, log: Log) -> list[Proc]:
    """Salvează serverul și urmașii lui de acum (cu cale și oră de start) — singurele procese pe care lansatorul le
    va putea opri. Apelat la pornire și când serverul e gata (copilul real al lansatorului venv apare după)."""
    table = system.processes()
    server = table.get(server_pid)
    if server is None or not server.exe or server.created <= 0:
        log(f"server pid={server_pid}: identity not readable (nothing recorded)")
        return read_pids(paths.pids)
    me = table.get(system.self_pid())
    processes = [server, *descendants(table, server_pid)]
    known = {(p.pid, p.created) for p in processes}
    processes += [p for p in read_pids(paths.pids) if (p.pid, p.created) not in known]
    try:
        write_pids(paths.pids, me, processes)
    except OSError as exc:  # fără fișier, nimic nu se poate opri (regula): doar notat
        log(f"pid file not written: {exc}")
    return processes


def stop_recorded(paths: Paths, system: System, log: Log) -> list[Proc]:
    """Oprește DOAR procesele din :data:`PIDS_FILE` care există încă exact așa și nu sunt strămoși ai procesului
    curent (:func:`stop_plan`); apoi șterge fișierul. Întoarce ce s-a oprit."""
    records = read_pids(paths.pids)
    if not records:
        return []
    plan = stop_plan(records, system.processes(), system.self_pid())
    stopped = []
    for rec in plan:
        if system.terminate(rec):
            stopped.append(rec)
            system.stopped.append(rec)
    skipped = len(records) - len(stopped)
    log(f"stopped {[p.pid for p in stopped]}; not stopped (gone or not verified): {skipped}")
    try:
        paths.pids.unlink()
    except OSError:
        pass
    return stopped


def wait_ready(port: int, proc: Any, system: System, timeout: float = READY_TIMEOUT,
               cancelled: Callable[[], bool] = lambda: False) -> str:
    """``ready`` (serverul răspunde), ``failed`` (s-a oprit sau nu răspunde la timp) sau ``cancelled`` (utilizatorul
    a închis fereastra între timp)."""
    end = system.monotonic() + timeout
    while system.monotonic() < end:
        if system.is_streamlit(port):
            return "ready"
        if proc is not None and proc.poll() is not None:
            return "failed"
        if cancelled():
            return "cancelled"
        system.sleep(0.5)
    return "failed"


class WindowWatch:
    """Fereastra de aplicație văzută deschisă (profilul folosit) și apoi închisă — de utilizator."""

    def __init__(self, paths: Paths, window: Any) -> None:
        self.paths, self.window, self.seen = paths, window, False

    def closed(self) -> bool:
        if self.window is None:
            return False
        if profile_in_use(self.paths.profile):
            self.seen = True
            return False
        return self.seen and self.window.poll() is not None


def choose_port(places: installer.Places, system: System) -> int:
    port = installer.configured_port(places.app)
    if not system.port_busy(port):
        return port
    other = next((p for p in range(port + 1, port + 21) if not system.port_busy(p)), None)
    if other is None:
        raise LaunchError(texts("launcher.error.port", None, port=port))
    return other


def open_window(paths: Paths, url: str, system: System, log: Log) -> Any | None:
    """Fereastra de aplicație (Edge / Chrome, profilul programului); ``None`` = niciun browser potrivit. Browserul nu
    e oprit niciodată de lansator."""
    browsers = system.browsers()
    if not browsers:
        log("no Edge / Chrome found")
        return None
    browser = browsers[0]
    first = not paths.profile.is_dir()
    paths.profile.mkdir(parents=True, exist_ok=True)
    cmd = system.browser_cmd(browser, url, paths.profile, first, system.screen())
    log(f"window: {browser.kind} first={first}")
    return system.popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_window_closed(paths: Paths, browser: Any, system: System, log: Log, seen: bool = False) -> bool:
    """Așteaptă închiderea ferestrei (de către utilizator). ``False`` = fereastra nu s-a deschis deloc (profilul n-a
    fost folosit niciodată și procesul s-a terminat): lansatorul trece la browserul obișnuit. ``seen`` = profilul a
    fost deja văzut folosit (cât se pornea serverul)."""
    end = system.monotonic() + WINDOW_TIMEOUT
    while not seen and system.monotonic() < end:
        seen = profile_in_use(paths.profile)
        if seen or browser.poll() is not None:
            break
        system.sleep(0.2)
    if not seen and browser.poll() is not None:
        log(f"window did not open (exit {browser.poll()})")
        return False
    while profile_in_use(paths.profile) or browser.poll() is None:
        system.sleep(0.5)
    log("window closed")
    return True


def second_start(paths: Paths, lang: str | None, system: System, log: Log) -> int:
    """O altă pornire a acestei instalări rulează deja: doar încă o fereastră spre ea (nu pornește și nu oprește
    nimic)."""
    end = system.monotonic() + READY_TIMEOUT
    state = read_json(paths.state) or {}
    while not state.get("url") and system.monotonic() < end:
        system.sleep(0.5)
        state = read_json(paths.state) or {}
    url = state.get("url")
    if not url:
        raise LaunchError(texts("launcher.error.server", lang, seconds=int(READY_TIMEOUT),
                                log=installer.display_path(paths.logs / LOG_NAME, paths.places)))
    log(f"second start: {url}")
    target = paths.loading.as_uri() if paths.loading.is_file() else url
    if open_window(paths, target, system, log) is None:
        system.open_url(url)
    return 0


def run(places: installer.Places, system: System | None = None, lang: str | None = None) -> int:
    """Pornirea completă; întoarce codul de ieșire. Erorile pentru utilizator ies ca :class:`LaunchError`."""
    system = system or System()
    paths = Paths(places)
    log = Log(paths.logs / LOG_NAME)
    log(f"start: app={places.app.name} python={sys.version.split()[0]}")
    if not installer.is_installed(places):
        log("not installed / lock changed")
        if system.message(texts("launcher.error.not_installed", lang), MB_YESNO | MB_ICONWARNING) == IDYES:
            bat = places.root / "START_AICI.bat"
            if bat.is_file():
                system.start_file(str(bat))
        return 1
    paths.run.mkdir(parents=True, exist_ok=True)
    lock = InstanceLock(places.app, paths.run)
    if not lock.acquire():
        lock.release()
        return second_start(paths, lang, system, log)
    started = False
    try:
        # un server rămas de la o pornire oprită forțat: doar procesele salvate și verificate (calea, ora de start)
        if paths.pids.is_file():
            log("previous run left a pid file")
            stop_recorded(paths, system, log)
        port = installer.configured_port(places.app)
        if system.port_busy(port) and system.is_streamlit(port):
            # pornit din START_AICI.bat (fereastra neagră): îl folosim, nu pornim încă un server pe aceleași date
            log(f"already running on {port} (not started by the launcher)")
            url = f"http://localhost:{port}"
            if open_window(paths, url, system, log) is None:
                system.open_url(url)
            return 0
        port = choose_port(places, system)
        url = f"http://localhost:{port}"
        icon = paths.icon.read_bytes() if paths.icon.is_file() else None
        paths.loading.write_text(loading_html(url, lang, icon), encoding="utf-8")
        write_json(paths.state, {"url": url, "port": port, "launcher": system.self_pid(),
                                 "started": dt.datetime.now().isoformat()})
        window = open_window(paths, paths.loading.as_uri(), system, log)
        watch = WindowWatch(paths, window)
        started = True  # de aici, la ieșire: oprirea proceselor salvate (fără fișier: nimic)
        proc = start_server(places, paths, port, system, log)
        status = wait_ready(port, proc, system, cancelled=watch.closed)
        if status == "cancelled":
            log("window closed before the server was ready")
            return 0
        if status != "ready":
            log(f"server not ready (exit {proc.poll()})")
            raise LaunchError(texts("launcher.error.server", lang, seconds=int(READY_TIMEOUT),
                                    log=installer.display_path(paths.logs / SERVER_LOG, places)))
        record_started(paths, proc.pid, system, log)
        log(f"ready: {url}")
        if window is None or not wait_window_closed(paths, window, system, log, seen=watch.seen):
            system.open_url(url)
            system.message(texts("launcher.running_fallback", lang, url=url), MB_OK | MB_ICONINFORMATION)
        return 0
    finally:
        if started:
            stop_recorded(paths, system, log)
        try:
            paths.state.unlink()
        except OSError:
            pass
        lock.release()


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    from console import ensure_utf8_stdio  # doar biblioteca standard; sub pythonw (fără consolă) nu face nimic

    ensure_utf8_stdio()
    places = installer.Places.detect()
    lang = installer.installer_language()
    i18n.set_language(lang or i18n.DEFAULT_LANG)
    log = Log(Paths(places).logs / LOG_NAME)
    try:
        return run(places, lang=lang)
    except LaunchError as exc:
        log(f"error: {exc}")
        message_box(str(exc), MB_OK | MB_ICONERROR)
        return 1
    except Exception as exc:  # noqa: BLE001 - fără consolă: orice eroare devine un mesaj vizibil
        log("unexpected error:\n" + traceback.format_exc())
        message_box(texts("launcher.error.unexpected", lang, error=f"{type(exc).__name__}: {exc}",
                          log=installer.display_path(Paths(places).logs / LOG_NAME, places)), MB_OK | MB_ICONERROR)
        return 1


if __name__ == "__main__":
    sys.exit(main())
