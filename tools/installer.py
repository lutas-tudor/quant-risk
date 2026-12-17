"""tools/installer.py — instalarea, pornirea și verificarea quant_risk (apelat de ``START_AICI.bat``).

Doar biblioteca standard: rulează cu Python-ul mediului ``.venv`` înainte ca pachetele să fie instalate.
``START_AICI.bat`` pregătește întâi Python 3.12 și mediul cu ``uv`` (găsește Python 3.12 pe calculator sau îl
descarcă în folderul aplicației), apoi cheamă acest script:

* ``start`` (implicit): instalează pachetele dacă lipsesc sau s-a schimbat ``requirements-lock.txt``, rulează testul
  de sănătate, apoi pornește interfața în browser. Rulările următoare pornesc direct.
* ``--install-only``: doar instalarea (verificări automate, teste de instalare).
* ``--doctor``: verifică Python, uv, pachetele, spațiul pe disc, accesul la PyPI, la GitHub și la sursa de date și scrie
  ``doctor.txt`` lângă ``START_AICI.bat`` — fără căi absolute și fără numele utilizatorului.

Totul se notează în ``<folderul de date>/logs/install.log``. Mediul Python, Python-ul descărcat și cache-ul ``uv`` stau
într-o cale scurtă (``%LOCALAPPDATA%\\qr``, misiunea 30: căile lungi din Windows) sau, ca rezervă, în folderul
aplicației (:mod:`envplace`); fără drepturi de administrator, fără PATH sau registru.
"""

from __future__ import annotations

import datetime as dt
import getpass
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence, TextIO

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import datahome  # noqa: E402 - doar biblioteca standard
import envplace  # noqa: E402 - doar biblioteca standard
import i18n  # noqa: E402 - doar biblioteca standard
from i18n import concat, t as _t  # noqa: E402

LOCK_FILE = "requirements-lock.txt"
MARKER = "quant_risk_install.json"
LOG_NAME = "install.log"
DOCTOR_FILE = "doctor.txt"
#: Spațiul liber cerut la prima instalare (pachete ~550 MB în cache + Python + rezervă).
MIN_FREE_GB = 1.5
#: Misiunea 30 (B5): cea mai lungă cale vizibilă acceptată de Windows fără căile lungi (MAX_PATH 260 cu terminatorul).
MAX_PATH = 259
#: Măsurătoarea unei instalări reale (``tools/measure_paths.py``): cea mai lungă cale relativă a fiecărei părți
#: (pachetul cu datele, mediul Python, cache-ul uv, Python-ul descărcat de uv). Pragurile de mai jos se calculează din ea.
BUDGET_FILE = "path_budget.json"
#: Unde stă fiecare parte în rezervă (mediul în folderul ``program``), relativ la folderul de sus al instalării.
INSIDE_PREFIX: dict[str, str] = {"venv": "program\\.venv\\", "uv_cache": "program\\.uv-cache\\",
                                 "python": "program\\.python\\"}


def path_budget(app: Path = APP) -> dict[str, int]:
    """``{parte: cea mai lungă cale relativă}`` din :data:`BUDGET_FILE` (lipsă = ``{}``: nicio verificare)."""
    try:
        data = json.loads((app / BUDGET_FILE).read_text(encoding="utf-8"))
        return {name: int(part["max"]) for name, part in data["parts"].items()}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def max_root_len(outside: bool, budget: Mapping[str, int] | None = None) -> int | None:
    """Lungimea maximă a folderului instalării (cel cu ``START_AICI.bat``): ``MAX_PATH − 1 −`` cea mai lungă cale
    relativă la el — doar pachetul cu datele când mediul stă în afara lui (``outside``), altfel și mediul, cache-ul uv
    și Python-ul descărcat, cu prefixul lor din ``program``. ``None`` fără măsurătoare."""
    b = dict(path_budget() if budget is None else budget)
    if "package" not in b:
        return None
    longest = b["package"]
    if not outside:
        longest = max([longest] + [len(INSIDE_PREFIX[k]) + b[k] for k in INSIDE_PREFIX if k in b])
    return MAX_PATH - 1 - longest


#: Lungimea maximă a folderului ``program`` cu mediul în el (rezerva; scriptul Inno Setup folosește aceeași limită):
#: calculată din :data:`BUDGET_FILE`, nu scrisă de mână.
MAX_APP_PATH = (max_root_len(False) or 0) + len("\\program")
#: Adresele verificate de ``--doctor``: (cheia etichetei, adresa, cheia „la ce folosește”); textele în
#: ``installer.net.*``.
NETWORK_CHECK_KEYS: tuple[tuple[str, str, str], ...] = (
    ("pypi_index", "https://pypi.org/simple/pip/", "packages"),
    ("pypi_files", "https://files.pythonhosted.org/", "packages"),
    ("astral", "https://releases.astral.sh/", "python"),
    ("github", "https://github.com/", "python_source"),
    ("yahoo", "https://query1.finance.yahoo.com/", "prices"),
)


def network_checks() -> tuple[tuple[str, str, str], ...]:
    """NETWORK_CHECKS: (eticheta, adresa, la ce folosește), în limba curentă."""
    return tuple((_t(f"installer.net.label.{k}"), url, _t(f"installer.net.why.{w}"))
                 for k, url, w in NETWORK_CHECK_KEYS)


def installer_language(environ: Mapping[str, str] | None = None) -> str | None:
    """Limba mesajelor: ``QUANT_RISK_LANG``, altfel cea aleasă în aplicație (``language.txt`` din folderul de date);
    ``None`` = încă nealeasă (prima instalare): mesajele apar în ambele limbi."""
    env = os.environ if environ is None else environ
    value = env.get(i18n.LANG_ENV, "").strip()
    if value in i18n.LANGS:
        return value
    base = datahome.home(env)
    return i18n.saved_language(base) if base is not None else None


def __getattr__(name: str) -> object:
    """Constantele de text ale modulului, în limba curentă (``FIRST_RUN_TEXT``, ``NETWORK_CHECKS``)."""
    if name == "FIRST_RUN_TEXT":
        return _t("installer.first_run_text")
    if name == "NETWORK_CHECKS":
        return network_checks()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "all_proxy")
#: Erorile din ieșirea uv care înseamnă „fără rețea / acces blocat” (mesajul pentru utilizator e altul).
NETWORK_ERROR_RE = re.compile(r"failed to fetch|error sending request|tcp connect|dns error|timed out|"
                              r"connection refused|could not connect|failed to download|proxy|certificate|tls|"
                              r"no such host|network", re.IGNORECASE)
DOWNLOADING_RE = re.compile(r"^\s*Downloading (\S+) \(([\d.]+)\s*(KiB|MiB|GiB)\)")
DOWNLOADED_RE = re.compile(r"^\s*Downloaded (\S+)")
RESOLVED_RE = re.compile(r"Resolved (\d+) packages?")


# --------------------------------------------------------------------------- #
# Locuri
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Places:
    """Folderele instalării. ``root`` = folderul cu ``START_AICI.bat``; ``app`` = codul (``root/program`` în pachet,
    ``root`` în repo); ``home`` = folderul de date."""

    root: Path
    app: Path
    home: Path
    uv: Path | None

    @property
    def venv(self) -> Path:
        """Mediul Python: ``%LOCALAPPDATA%\\qr\\<id>\\venv`` sau ``program/.venv`` (rezerva), vezi :mod:`envplace`."""
        return envplace.venv_dir(self.app)

    @property
    def env_outside(self) -> bool:
        return envplace.is_outside(self.app)

    @property
    def python(self) -> Path:
        return self.venv / "Scripts" / "python.exe" if os.name == "nt" else self.venv / "bin" / "python"

    @property
    def marker(self) -> Path:
        return self.venv / MARKER

    @property
    def log(self) -> Path:
        return self.home / "logs" / LOG_NAME

    @property
    def uv_env(self) -> dict[str, str]:
        """Variabilele uv: Python-ul descărcat și cache-ul lângă mediu (:mod:`envplace`), fără configurația
        calculatorului."""
        where = envplace.places(self.app)
        return {"UV_PYTHON_INSTALL_DIR": str(where["python"]), "UV_CACHE_DIR": str(where["uv_cache"]),
                "UV_NO_CONFIG": "1"}

    @classmethod
    def detect(cls, environ: Mapping[str, str] | None = None, app: Path = APP) -> Places:
        env = os.environ if environ is None else environ
        root = Path(env["QR_ROOT"]) if env.get("QR_ROOT") else (app.parent if app.name == "program" else app)
        home = datahome.home(env) or root / "data"
        uv = Path(env["QR_UV"]) if env.get("QR_UV") else app / "uv" / ("uv.exe" if os.name == "nt" else "uv")
        return cls(root, app, home, uv if uv.is_file() else None)


# --------------------------------------------------------------------------- #
# Jurnal și mesaje
# --------------------------------------------------------------------------- #
class Console:
    """Mesajele pentru utilizator (consola) și jurnalul ``install.log`` (totul, cu ora)."""

    def __init__(self, log: Path, out: TextIO | None = None, lang: str | None = None) -> None:
        self.log_path = log
        self.out = out or sys.stdout
        self.lang = lang  # None = limba încă nealeasă: fiecare mesaj apare și în engleză
        log.parent.mkdir(parents=True, exist_ok=True)
        self.interactive = bool(getattr(self.out, "isatty", lambda: False)())

    def log(self, text: str) -> None:
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.log_path.open("a", encoding="utf-8") as fh:
            for line in str(text).splitlines() or [""]:
                fh.write(f"{stamp}  {line}\n")

    def say(self, text: str = "") -> None:
        if self.lang is None and text:
            other = i18n.relang(text, "en")
            if str(other) != str(text):
                text = f"{text}\n{other}"
        print(text, file=self.out, flush=True)
        self.log(text)

    def status(self, text: str) -> None:
        """O linie care se rescrie în consolă (progresul); în jurnal doar la cerere."""
        if self.interactive:
            print("\r" + text.ljust(78)[:78], end="", file=self.out, flush=True)

    def end_status(self) -> None:
        if self.interactive:
            print(file=self.out, flush=True)


# --------------------------------------------------------------------------- #
# Instalarea pachetelor
# --------------------------------------------------------------------------- #
def lock_hash(app: Path) -> str:
    return hashlib.sha256((app / LOCK_FILE).read_bytes()).hexdigest()


def read_marker(places: Places) -> dict[str, str]:
    try:
        return json.loads(places.marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def is_installed(places: Places) -> bool:
    """Mediul e complet: semnul instalării reușite există și corespunde ``requirements-lock.txt`` de acum."""
    return places.python.is_file() and read_marker(places).get("lock_sha256") == lock_hash(places.app)


@dataclass
class DownloadProgress:
    """Progresul descărcării din ieșirea uv (``Downloading X (N MiB)`` / ``Downloaded X``)."""

    sizes: dict[str, float] = field(default_factory=dict)
    done: set[str] = field(default_factory=set)
    packages: int = 0
    started: float = field(default_factory=time.monotonic)

    def feed(self, line: str) -> bool:
        """Citește o linie; ``True`` dacă progresul s-a schimbat."""
        if m := DOWNLOADING_RE.match(line):
            unit = {"KiB": 1 / 1024, "MiB": 1.0, "GiB": 1024.0}[m.group(3)]
            self.sizes[m.group(1)] = float(m.group(2)) * unit
            return True
        if m := DOWNLOADED_RE.match(line):
            self.done.add(m.group(1))
            return True
        if m := RESOLVED_RE.search(line):
            self.packages = int(m.group(1))
            return True
        return False

    @property
    def total_mb(self) -> float:
        return sum(self.sizes.values())

    @property
    def done_mb(self) -> float:
        return sum(v for k, v in self.sizes.items() if k in self.done)

    def text(self, spinner: str = "") -> str:
        elapsed = int(time.monotonic() - self.started)
        clock = f"{elapsed // 60}:{elapsed % 60:02d}"
        if not self.sizes:
            return _t("installer.text.pregatesc_lista_pachetel", spinner=spinner, clock=clock)
        frac = self.done_mb / self.total_mb if self.total_mb else 0.0
        bar = "#" * int(frac * 20) + "." * (20 - int(frac * 20))
        return (_t("installer.text.mb_pachete_mari", spinner=spinner, bar=bar, p1=frac * 100, done_mb=self.done_mb,
                   total_mb=self.total_mb, done=len(self.done), sizes=len(self.sizes), clock=clock))


def run_streaming(cmd: Sequence[str], env: Mapping[str, str], on_line: Callable[[str], None],
                  tick: Callable[[], None] | None = None, cwd: Path | None = None) -> int:
    """Rulează ``cmd`` cu ieșirea (stdout + stderr) citită linie cu linie; ``tick`` la ~0,5 s cât rulează."""
    proc = subprocess.Popen(list(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(env),
                            cwd=str(cwd) if cwd else None, text=True, encoding="utf-8", errors="replace", bufsize=1)
    assert proc.stdout is not None

    def reader() -> None:
        for line in proc.stdout:  # type: ignore[union-attr]
            on_line(line.rstrip("\r\n"))

    reader_thread = threading.Thread(target=reader, daemon=True)
    reader_thread.start()
    while reader_thread.is_alive():
        reader_thread.join(0.5)
        if tick is not None:
            tick()
    return proc.wait()


def network_hint(environ: Mapping[str, str]) -> str:
    proxies = [v for v in PROXY_VARS if environ.get(v)]
    names = ", ".join(sorted(set(v.upper() for v in proxies)))
    extra = _t("installer.network_hint.pe_calculator_e", p1=names) if proxies else ""
    return concat(_t("installer.network_hint.nu_am_putut"), extra, _t("installer.network_hint.ce_s_a"))


def install_packages(places: Places, con: Console, environ: Mapping[str, str] | None = None) -> bool:
    """``uv pip install -r requirements-lock.txt`` în mediul aplicației, cu progres; ``False`` = eșec (explicat)."""
    env = dict(os.environ if environ is None else environ)
    if places.uv is None:
        con.say(_t("installer.install_packages.lipseste_uv_program"))
        return False
    env.update(places.uv_env)
    cmd = [str(places.uv), "pip", "install", "-r", str(places.app / LOCK_FILE), "--python", str(places.python)]
    con.log(_t("installer.install_packages.comanda_uv_pip"))
    progress = DownloadProgress()
    tail: list[str] = []
    spin = iter(lambda: "|/-\\"[int(time.monotonic() * 2) % 4], None)
    last_print = [0.0]

    def on_line(line: str) -> None:
        con.log("uv: " + line)
        tail.append(line)
        del tail[:-30]
        if progress.feed(line) and not con.interactive and DOWNLOADED_RE.match(line):
            if time.monotonic() - last_print[0] > 5:
                last_print[0] = time.monotonic()
                con.say(progress.text())

    def tick() -> None:
        con.status(progress.text(next(spin)))

    started = time.monotonic()
    code = run_streaming(cmd, env, on_line, tick)
    con.end_status()
    if code != 0:
        text = "\n".join(tail)
        con.say("")
        if NETWORK_ERROR_RE.search(text):
            con.say(network_hint(env))
        elif re.search(r"no space|disk full|os error 112", text, re.IGNORECASE):
            con.say(_t("installer.install_packages.nu_mai_e", min_free_gb=MIN_FREE_GB))
        else:
            con.say(_t("installer.install_packages.instalarea_pachetelor_a"))
        con.say(_t("installer.install_packages.detalii", log=display_path(places.log, places)))
        return False
    con.say(_t("installer.install_packages.pachete_instalate_pachet", p1=progress.packages or '?',
               total_mb=progress.total_mb, p2=time.monotonic() - started))
    return True


def health_check(places: Places, con: Console) -> bool:
    started = time.perf_counter()
    proc = subprocess.run([str(places.python), str(places.app / "tools" / "health_check.py")], cwd=str(places.app),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    con.log(proc.stdout + proc.stderr)
    if proc.returncode != 0:
        con.say(_t("installer.health_check.testul_de_sanatate", log=display_path(places.log, places)))
        return False
    # misiunea 14 (A13-34): rezultatul în limba aleasă (și în engleză cât limba e nealeasă), nu linia din ieșirea
    # testului, scrisă doar în română
    con.say(_t("health_check.main.analiza_de_proba", p1="OK", p2=time.perf_counter() - started))
    return True


def write_marker(places: Places) -> None:
    data = {"lock_sha256": lock_hash(places.app), "python": platform.python_version(),
            "installed_at": dt.datetime.now().isoformat(timespec="seconds"), "program": program_version(places.app)}
    places.marker.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def long_paths_enabled() -> bool:
    """Windows acceptă căi peste 260 de caractere (``LongPathsEnabled`` = 1; implicit 0). Pe alte sisteme: da."""
    if os.name != "nt":
        return True
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            return winreg.QueryValueEx(key, "LongPathsEnabled")[0] == 1
    except OSError:
        return False


#: Smart App Control (Windows 11, misiunea 15, A13-31): ``VerifiedAndReputablePolicyState`` din cheia de mai jos —
#: 0 = oprit, 1 = activ (blochează codul nesemnat: modulele .pyd ale pachetelor Python nu sunt semnate), 2 = evaluare.
SAC_KEY = r"SYSTEM\CurrentControlSet\Control\CI\Policy"
SAC_VALUE = "VerifiedAndReputablePolicyState"


def smart_app_control() -> int | None:
    """Starea Smart App Control (0 / 1 / 2) sau ``None`` (alt sistem, Windows fără funcție, cheia lipsă)."""
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SAC_KEY) as key:
            return int(winreg.QueryValueEx(key, SAC_VALUE)[0])
    except (OSError, ValueError):
        return None


def smart_app_control_lines(state: int | None) -> list[str]:
    """Rândurile din doctor.txt: starea și, dacă Windows poate bloca pachetele, ce se poate face, în limbaj simplu."""
    key = {0: "off", 1: "on", 2: "evaluation"}.get(state, "unknown") if state is not None else "unknown"
    lines = [_t(f"installer.sac.{key}")]
    if key in ("on", "evaluation"):
        lines.append(_t("installer.sac.what_to_do"))
    return lines


def path_too_long(app: Path, long_ok: bool | None = None, outside: bool | None = None) -> str | None:
    """Mesajul pentru un folder prea adânc (fișierele instalate ar depăși limita Windows de 260 de caractere). Pragul =
    :func:`max_root_len` pentru locul mediului (``outside``: implicit cel ales de :mod:`envplace`), din aceeași
    măsurătoare ca instalarea; primul sfat: dezarhivează în C:\\quant_risk."""
    if long_ok is None:
        long_ok = long_paths_enabled()
    root = app.parent if app.name == "program" else app
    limit = max_root_len(envplace.is_outside(app) if outside is None else outside)
    if long_ok or limit is None or len(str(root)) <= limit:
        return None
    return _t("installer.path_too_long.folderul_programului_e", len=len(str(root)), max_app_path=limit)


def install(places: Places, con: Console, environ: Mapping[str, str] | None = None) -> bool:
    """Pașii de instalare de după ``START_AICI.bat`` (pachete, test de sănătate, semnul instalării)."""
    if is_installed(places):
        return True
    started = time.monotonic()
    too_long = path_too_long(places.app)
    if too_long:
        con.say(too_long)
        return False
    if not os.environ.get("QR_FIRST"):  # START_AICI.bat a spus deja asta la prima pornire
        con.say(_t("installer.first_run_text"))
    free = disk_free_gb(places.app)
    if free is not None and free < MIN_FREE_GB:
        con.say(_t("installer.install.atentie_pe_disc", free=free, min_free_gb=MIN_FREE_GB))
    con.say(_t("installer.install.2_3_descarc"))
    if not install_packages(places, con, environ):
        return False
    con.say(_t("installer.install.3_3_verific"))
    if not health_check(places, con):
        return False
    write_marker(places)
    con.say(_t("installer.install.instalare_reusita_in", p1=time.monotonic() - started))
    return True


# --------------------------------------------------------------------------- #
# Pornirea aplicației
# --------------------------------------------------------------------------- #
def app_env(places: Places, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Mediul aplicației: folderul de date, lansatorul (pentru scurtătura de pe Desktop), fără întrebarea de email."""
    env = dict(os.environ if environ is None else environ)
    env[datahome.HOME_ENV] = str(places.home)
    launcher = places.root / "START_AICI.bat"
    if launcher.is_file():
        env.setdefault("QUANT_RISK_LAUNCHER", str(launcher))
    env["STREAMLIT_SERVER_SHOW_EMAIL_PROMPT"] = "false"
    env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def configured_port(app: Path, extra: Sequence[str] = ()) -> int:
    """Portul cerut în argumente (``--server.port N``), altfel cel din ``.streamlit/config.toml``, altfel 8501."""
    sys.path.insert(0, str(app / "tools"))
    try:
        import app_port  # type: ignore[import-not-found]

        return app_port.port_from_args(list(extra)) or app_port.configured_port(app / ".streamlit" / "config.toml")
    except Exception:  # noqa: BLE001 - portul implicit Streamlit
        return 8501
    finally:
        sys.path.pop(0)


def port_busy(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def is_streamlit(port: int, timeout: float = 2.0) -> bool:
    """Pe port răspunde un server Streamlit (``/_stcore/health`` → „ok”): probabil aplicația, deja pornită."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=timeout) as resp:
            return resp.read(10).strip() == b"ok"
    except (OSError, ValueError):
        return False


def free_port(start: int, tries: int = 20) -> int | None:
    return next((p for p in range(start + 1, start + 1 + tries) if not port_busy(p)), None)


def start_app(places: Places, con: Console, extra: Sequence[str] = ()) -> int:
    extra = list(extra)
    port = configured_port(places.app, extra)
    if port_busy(port):
        if is_streamlit(port):
            url = f"http://localhost:{port}"
            con.say(_t("installer.start_app.aplicatia_ruleaza_deja", url=url))
            import webbrowser

            webbrowser.open(url)
            return 0
        other = free_port(port)
        if other is None:
            con.say(_t("installer.start_app.portul_si_urmatoarele", port=port))
            return 1
        con.say(_t("installer.start_app.portul_e_folosit", port=port, other=other))
        extra = [a for a in extra if not a.startswith("--server.port")] + [f"--server.port={other}"]
        port = other
    url = f"http://localhost:{port}"
    datahome.apply_env(env := app_env(places))  # creează folderul de date (schema, subfolderele)
    con.say(_t("installer.start_app.pornesc_aplicatia_in", url=url))
    con.say(_t("installer.start_app.first_open"))  # misiunea 15 (A13-25): pagina goală ~1 minut la prima deschidere
    cmd = [str(places.python), "-m", "streamlit", "run", "app.py", "--server.showEmailPrompt=false",
           "--browser.gatherUsageStats=false", *extra]
    try:
        return subprocess.call(cmd, cwd=str(places.app), env=env)
    except KeyboardInterrupt:
        return 0


# --------------------------------------------------------------------------- #
# Doctor
# --------------------------------------------------------------------------- #
def display_path(path: Path, places: Places) -> str:
    """O cale fără partea personală: relativă la folderul aplicației, altfel doar numele."""
    sep = "\\" if os.name == "nt" else "/"  # în mesajele pentru utilizator: separatorul sistemului (data\logs\…)
    for base, label in ((places.root, ""), (places.home, _t("installer.display_path.data_folder") + sep)):
        try:
            return label + sep.join(Path(path).resolve().relative_to(base.resolve()).parts)
        except ValueError:
            continue
    return f"<…>{sep}{Path(path).name}"


def private_terms(places: Places, environ: Mapping[str, str] | None = None) -> list[str]:
    """Ce nu trebuie să apară în ``doctor.txt``: căile aplicației / ale utilizatorului, numele lui, al calculatorului."""
    env = os.environ if environ is None else environ
    terms = [str(places.root.resolve()), str(places.app.resolve()), str(places.home.resolve()), str(Path.home())]
    for var in ("USERPROFILE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "ONEDRIVE"):
        if env.get(var):
            terms.append(env[var])
    try:
        terms.append(getpass.getuser())
    except Exception:  # noqa: BLE001
        pass
    for var in ("USERNAME", "COMPUTERNAME", "USERDOMAIN"):
        if env.get(var):
            terms.append(env[var])
    return sorted({t for t in terms if len(t) >= 3}, key=len, reverse=True)


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
HOME_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+|/home/|/Users/)[^\\/\s\"']+",
                          re.IGNORECASE)


def scrub(text: str, terms: Iterable[str]) -> str:
    """Textul fără adrese de email, fără termenii privați (căile întregi întâi, cele mai lungi primele) și fără alte
    căi de utilizator — în această ordine: o adresă care conține numele trebuie prinsă întreagă, iar o cale a
    aplicației trebuie înlocuită întreagă, nu doar începutul ei."""
    text = EMAIL_RE.sub(_t("sanitize.email"), text)
    text = re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@", _t("installer.scrub.proxy") + "/", text)
    for term in terms:
        text = re.sub(re.escape(term), _t("installer.scrub.private"), text, flags=re.IGNORECASE)
    return HOME_PATH_RE.sub(_t("sanitize.path"), text)


def disk_free_gb(path: Path) -> float | None:
    try:
        return shutil.disk_usage(path).free / 1024 ** 3
    except OSError:
        return None


def program_version(app: Path) -> str:
    try:
        m = re.search(r'__version__\s*=\s*"([^"]+)"', (app / "version.py").read_text(encoding="utf-8"))
        return m.group(1) if m else "?"
    except OSError:
        return "?"


def lock_packages(app: Path) -> dict[str, str]:
    out = {}
    for line in (app / LOCK_FILE).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if "==" in line:
            name, version = line.split("==", 1)
            out[name.strip()] = version.split(";")[0].strip()
    return out


def check_url(url: str, timeout: float = 8.0) -> str:
    """„răspunde” la orice răspuns HTTP (chiar 403/404: rețeaua merge), altfel motivul, fără detalii personale."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "quant_risk-doctor"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _t("installer.check_url.raspunde_http", status=resp.status)
    except urllib.error.HTTPError as exc:
        return _t("installer.check_url.raspunde_http_2", code=exc.code)
    except urllib.error.URLError as exc:
        reason = exc.reason
        if not isinstance(reason, str):
            return _t("installer.check_url.nu_raspunde", name__=type(reason).__name__, reason=reason)
        return _t("installer.check_url.nu_raspunde_2", reason=reason)
    except (TimeoutError, OSError) as exc:
        return _t("installer.check_url.nu_raspunde_3", name__=type(exc).__name__)


#: Canarul monedei sursei (``source_probe.py``), rulat în mediul aplicației de ``--doctor``.
PROBE_FILE = "source_probe.py"


def source_currency_check(places: Places) -> str:
    """Starea canarului din mediul aplicației: ``ok``, ``missing``, ``absent`` sau ``error``; gol dacă mediul nu există
    sau verificarea nu a mers (fără rețea: canarul e offline)."""
    if not places.python.is_file() or not (places.app / PROBE_FILE).is_file():
        return ""
    try:
        proc = subprocess.run([str(places.python), str(places.app / PROBE_FILE)], cwd=str(places.app),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except (OSError, subprocess.SubprocessError):
        return ""
    word = proc.stdout.strip().splitlines()[-1:] if proc.returncode == 0 else []
    return word[0] if word and word[0] in ("ok", "missing", "absent", "error") else ""


def package_lines(places: Places) -> list[str]:
    """Pachetele mediului curent față de ``requirements-lock.txt`` (rândurile secțiunii „Pachete” din doctor.txt)."""
    lines: list[str] = []
    try:
        from importlib import metadata

        wanted = lock_packages(places.app)
        missing, different = [], []
        for name, version in wanted.items():
            try:
                have = metadata.version(name)
                if have != version:
                    different.append(_t("installer.doctor_lines.cerut", name=name, have=have, version=version))
            except metadata.PackageNotFoundError:
                missing.append(name)
        lines.append(_t("installer.doctor_lines.din_la_versiunea", p1=len(wanted) - len(missing) - len(different),
                        wanted=len(wanted)))
        if missing:
            lines.append(_t("installer.doctor_lines.lipsesc", missing=len(missing)) + ", ".join(missing[:20])
                         + (" …" if len(missing) > 20 else ""))
        if different:
            lines.append(_t("installer.doctor_lines.alte_versiuni") + ", ".join(different[:20]))
    except OSError as exc:
        lines.append(_t("installer.doctor_lines.nu_pot_citi", lock_file=LOCK_FILE, name__=type(exc).__name__))
    return lines


def doctor_lines(places: Places, environ: Mapping[str, str] | None = None,
                 url_check: Callable[[str], str] = check_url,
                 currency_check: Callable[[], str] | None = None) -> list[str]:
    """Rândurile din ``doctor.txt`` (încă necurățate; :func:`doctor_report` le curăță)."""
    env = os.environ if environ is None else environ
    lines = [_t("installer.doctor_lines.quant_risk_doctor", now=dt.datetime.now()), "",
             _t("installer.doctor_lines.program_quant_risk", app=program_version(places.app)),
             _t("installer.doctor_lines.system", system=platform.system(), release=platform.release(),
                version=platform.version(), machine=platform.machine()),
             _t("installer.doctor_lines.asezare",
                p1=_t("installer.doctor_lines.pachet_start_aici" if places.app != places.root
                      else "installer.doctor_lines.folderul_codului")),
             _t("installer.doctor_lines.calea_folderului_program", len=len(str(places.app)),
                p1=_t("installer.doctor_lines.yes") if long_paths_enabled()
                else _t("installer.doctor_lines.nu_merge_pana", max_app_path=MAX_APP_PATH)),
             "", _t("installer.doctor_lines.python_si_uv")]
    base = Path(sys.base_prefix).resolve()
    managed = envplace.places(places.app)["python"]
    downloaded = str(base).lower().startswith(str(managed.resolve()).lower())
    origin = _t("installer.doctor_lines.descarcat_de_uv" if downloaded else "installer.doctor_lines.python_de_pe")
    in_venv = sys.prefix != sys.base_prefix
    # misiunea 14 (A13-33): înainte de prima instalare nu există mediul aplicației — nu e o instalare „INCOMPLETĂ”, iar
    # pachetele Python-ului de pe calculator (pe care aplicația nu le folosește) nu se compară cu lock-ul
    fresh = not in_venv and not places.python.is_file()
    lines.append(f"- Python {platform.python_version()} ({platform.architecture()[0]}); {origin}; "
                 + _t("installer.doctor_lines.in_mediul_aplicatiei" if in_venv
                      else "installer.doctor_lines.nu_in_mediul"))
    if fresh:
        lines.append(_t("installer.doctor_lines.venv_not_yet"))
    else:
        lines.append(_t("installer.doctor_lines.mediul_aplicatiei_venv",
                        p1=_t("installer.doctor_lines.exista" if places.python.is_file()
                              else "installer.doctor_lines.lipseste"),
                        p2=_t("installer.doctor_lines.completa" if is_installed(places)
                              else "installer.doctor_lines.incompleta_sau_veche")))
    if places.uv is not None:
        try:
            out = subprocess.run([str(places.uv), "--version"], capture_output=True, text=True, timeout=30)
            lines.append(f"- uv: {out.stdout.strip() or out.stderr.strip()}")
        except (OSError, subprocess.SubprocessError) as exc:
            lines.append(_t("installer.doctor_lines.uv_nu_porneste", name__=type(exc).__name__))
    else:
        lines.append(_t("installer.doctor_lines.uv_lipseste_program"))
    lines += ["", _t("installer.doctor_lines.pachete_fata_de")]
    lines += [_t("installer.doctor_lines.packages_not_yet")] if fresh else package_lines(places)
    if not fresh and (currency_check or (lambda: source_currency_check(places)))() == "missing":
        lines.append("- " + _t("data_manager.source_currency_unavailable"))  # misiunea 37 (E2)
    lines += ["", _t("installer.doctor_lines.disc")]
    free = disk_free_gb(places.app)
    lines.append(_t("installer.doctor_lines.liber_gb", free=free) if free is not None
                 else _t("installer.doctor_lines.liber_necunoscut"))
    if free is not None and free < MIN_FREE_GB:
        lines.append(_t("installer.doctor_lines.prea_putin_instalarea", min_free_gb=MIN_FREE_GB))
    lines += ["", _t("installer.sac.title"), *smart_app_control_lines(smart_app_control())]
    lines += ["", _t("installer.doctor_lines.retea")]
    proxies = sorted({v.upper() for v in PROXY_VARS if env.get(v)})
    lines.append(_t("installer.doctor_lines.proxy_setat_in",
                    p1=", ".join(proxies) if proxies else _t("installer.doctor_lines.no")))
    for label, url, why in network_checks():
        lines.append(f"- {label} ({why}): {url_check(url)}")
    lines += ["", _t("installer.doctor_lines.folderul_de_date")]
    home = places.home
    if home.is_dir():
        schema = datahome.read_schema(home)
        state = (_t("installer.doctor_lines.schema", schema=schema) if schema
                 else _t("installer.doctor_lines.nepregatit_inca_aplicati"))
        lines.append(_t("installer.doctor_lines.exista_contine", p1=state)
                     + (", ".join(datahome.describe_home(home)) or _t("installer.doctor_lines.nimic_inca")))
        try:
            probe = home / ".doctor_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            lines.append(_t("installer.doctor_lines.se_poate_scrie"))
        except OSError as exc:
            lines.append(_t("installer.doctor_lines.se_poate_scrie_2", name__=type(exc).__name__))
    else:
        lines.append(_t("installer.doctor_lines.nu_exista_inca"))
    lines += ["", _t("installer.doctor_lines.ultimele_randuri_din")]
    try:
        tail = places.log.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
        lines += [f"    {x}" for x in tail] or [_t("installer.doctor_lines.gol")]
    except OSError:
        lines.append(_t("installer.doctor_lines.fara_jurnal_de"))
    return lines


def doctor_report(places: Places, environ: Mapping[str, str] | None = None,
                  url_check: Callable[[str], str] = check_url) -> str:
    text = "\n".join(doctor_lines(places, environ, url_check)) + "\n"
    return scrub(text, private_terms(places, environ))


def doctor(places: Places, con: Console) -> int:
    con.say(_t("installer.doctor.verific_calculatorul_pyt"))
    text = doctor_report(places)
    out = places.root / DOCTOR_FILE
    out.write_text(text, encoding="utf-8")
    print(text)
    con.log(_t("installer.doctor.doctor_txt_scris"))
    con.say(_t("installer.doctor.am_scris_langa", doctor_file=DOCTOR_FILE))
    return 0


# --------------------------------------------------------------------------- #
# Intrare
# --------------------------------------------------------------------------- #
def main(argv: Sequence[str] | None = None) -> int:
    from console import ensure_utf8_stdio

    ensure_utf8_stdio()
    args = list(sys.argv[1:] if argv is None else argv)
    places = Places.detect()
    lang = installer_language()
    i18n.set_language(lang or i18n.DEFAULT_LANG)  # doctor.txt: în limba aleasă, altfel în română
    con = Console(places.log, lang=lang)
    con.log(_t("installer.main.installer_program_python", p1=' '.join(args) or 'start',
               app=program_version(places.app), python_version=platform.python_version()))
    if "--doctor" in args:
        return doctor(places, con)
    if not install(places, con):
        return 1
    if "--install-only" in args:
        return 0
    extra = [a for a in args if a.startswith("--server.")]
    return start_app(places, con, extra)


if __name__ == "__main__":
    sys.exit(main())
