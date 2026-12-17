"""tools/make_dist.py — pachetul pentru testeri (zip) din ultimul commit, cu verificarea datelor personale.

Ia fișierele din ``git archive HEAD`` (doar ce e în repo: fără ``.venv``, cache, rapoarte, jurnale, ``instrument.toml``
sau ``brokers/xtb``, toate ignorate de git), scoate jurnalele de dezvoltare (:data:`DEV_ONLY`) și refuză pachetul
dacă găsește:
- un fișier din ``brokers/`` în afara șablonului, a exemplului fictiv și a importatorilor;
- căi absolute spre un director de utilizator (``C:\\Users\\…``, ``/home/…``, ``/Users/…``);
- adrese de email;
- numele sau adresa din ``git config`` și numele utilizatorului sistemului (citite la rulare, nu scrise în cod).

Singurele excepții sunt datele publicate intenționat de autor (:func:`public_strings`): rândul ``Copyright`` din
``LICENSE`` și canalul de feedback din ``about.py`` (``FEEDBACK_CHANNEL``), citite din fișierele care pleacă în pachet.
Doar acele fragmente exacte sunt permise; restul rândului și orice altă apariție rămân verificate.

Așezarea (misiunea 7.4): ``quant_risk_<versiune>/START_AICI.bat`` și ``CITESTE_ma.txt`` la vedere, tot codul în
``program/``, iar ``program/uv/`` primește ``uv.exe`` (versiunea fixată în :data:`PIN_FILE`, descărcată și verificată
cu SHA-256; la nepotrivire construirea se oprește) cu licențele lui. ``uv.exe`` nu e în Git.

Valorile publice (misiunea 7.4, 4.4): fără canal de feedback sau fără textul licenței construirea eșuează; cu
``--pilot`` se completează cu valori sigure (:data:`PILOT_CHANNEL`, :data:`PILOT_LICENSE`) și pachetul e marcat
„PILOT” (numele zip-ului, ``program/build_info.json``, eticheta versiunii din aplicație și din rapoarte).

Testele marcate ``slow`` sunt scoase din pachet (funcțiile lor; un fișier rămas fără teste e scos cu totul), iar zip-ul
scris e recitit și verificat din nou (bariera finală). Lângă el: ``<nume>.zip.sha256`` (SHA-256, formatul sha256sum).

Rulare: ``python tools/make_dist.py`` → ``dist/quant_risk_beta_<versiune>.zip`` (+ ``.sha256``); ``--pilot`` →
``…_pilot.zip``; ``--unpacked DIR`` scrie folderul dezarhivat (teste de instalare); ``--check`` doar verifică.
"""

from __future__ import annotations

import argparse
import codecs
import datetime as dt
import hashlib
import getpass
import io
import json
import re
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import i18n  # noqa: E402 - după calea spre program
from i18n import t  # noqa: E402

#: Jurnalele de dezvoltare (conțin istoria lucrului, nu sunt pentru testeri).
DEV_ONLY = ("CLAUDE.md", "PROGRESS.md", "RAPORT_LUCRU.md", "requirements-next.txt",
            # misiunea 17 (A13-35): testele și uneltele de dezvoltare nu pleacă la testeri (unele citesc fișiere din
            # afara pachetului sau cer pytest / psutil, pe care mediul instalat de START_AICI.bat nu le are)
            "pytest.ini", "requirements-dev.txt", "run_fast_tests.bat", "run_fast_tests.ps1", "tools/bench.py",
            "tools/compare_numbers.py", "tools/diff_runs.py", "tools/make_dist.py", "tools/smoke_streamlit.py",
            "tools/snapshot_run.py", "tools/measure_paths.py",
            # misiunea 23: scanarea de scurgeri și exportul public (unelte de dezvoltare, nu pentru testeri)
            "tools/leak_scan.py", "tools/leak_allow.toml", "tools/make_public.py", "tools/third_party_licenses.py",
            "pyproject.toml",
            # misiunea 25: generatorul siglei (rezultatul din assets/ pleacă în pachet)
            "tools/make_icon.py")
#: Singurele directoare din ``brokers/`` care pleacă în pachet (``brokers/*.py`` la rădăcină, de asemenea).
BROKER_DIRS_ALLOWED = ("_template", "example", "importers", "adapters")  # adapters: etichetele livrate (M17)
#: Adrese generice permise (exemple din documentație, atribuiri automate).
EMAIL_ALLOWED = ("noreply" + "@anthropic.com", "example.com", "example.org")
#: Fișierele de la vedere, în folderul de sus al pachetului; restul merge în :data:`PROGRAM_DIR`.
ROOT_FILES = ("START_AICI.bat", "CITESTE_ma.txt")
PROGRAM_DIR = "program"
#: Versiunea fixată a lui uv (adrese + SHA-256).
PIN_FILE = ROOT / "tools" / "uv_pin.toml"
UV_DIR = "uv"
#: Valorile sigure pentru un pachet de pilot fără canal de feedback / licență (misiunea 7.4, 4.4).
#: Ajung în pachet (about.py / LICENSE) și se văd în ambele limbi ale interfeței: textul e bilingv.
PILOT_CHANNEL = ("Feedback: contactează persoana care ți-a trimis pachetul"  # i18n: date
                 " / contact the person who sent you the package")
PILOT_LICENSE = ("Beta privată. Drepturi rezervate. Doar pentru evaluare, fără redistribuire."  # i18n: date
                 " / Private beta. All rights reserved. For evaluation only, no redistribution.")
BUILD_INFO = "build_info.json"
#: Misiunea 30 (B5): identificatorul mediului Python (vezi :func:`env_id`), scris în ``program/``.
ENV_ID_FILE = "env_id.txt"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
HOME_RE = re.compile(r"(?:[A-Za-z]:[\\/]+Users[\\/]+|/home/|/Users/)([A-Za-z0-9._ -]+)")
#: Numele generice care pot apărea în căi de exemplu fără să fie date personale.
HOME_ALLOWED = {"public", "default", "runneradmin", "user", "username", "<user>", "nume"}


class DistError(RuntimeError):
    """Construirea se oprește (sumă de control nepotrivită, valori publice lipsă fără ``--pilot``)."""


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    text: str

    def __str__(self) -> str:
        """``kind`` e un identificator (``email``, ``personal_path`` ...); eticheta vine din catalog."""
        return f"{self.path}:{self.line}: {t(f'make_dist.kind.{self.kind}')}: {self.text}"


def personal_terms() -> list[str]:
    """Numele și adresa din ``git config`` și numele utilizatorului sistemului (cel puțin 3 caractere)."""
    terms = []
    for key in ("user.name", "user.email"):
        try:
            out = subprocess.run(["git", "config", key], cwd=ROOT, capture_output=True, text=True, check=False)
            terms.append(out.stdout.strip())
        except OSError:
            pass
    try:
        terms.append(getpass.getuser())
    except Exception:  # noqa: BLE001 - fără utilizator cunoscut, nimic de căutat
        pass
    words = set()
    for term in terms:
        words.add(term)
        words.update(w for w in re.split(r"[\s<>]+", term) if "@" not in w)
    return sorted(w for w in words if len(w) >= 3)


COPYRIGHT_RE = re.compile(r"^Copyright \(c\) .+$", re.M)
CHANNEL_RE = re.compile(r'^FEEDBACK_CHANNEL\b[^=\n]*=\s*"([^"\n]+)"', re.M)


#: Marcajul câmpurilor goale din etichetele livrate ale brokerului (misiunea 17, A13-43), cu textul cerut de autor.
# i18n: date — fraza marcajului din brokers/adapters/*/labels.toml
LABEL_MARKER_RE = re.compile(r"de completat de \S+ din xStation în (?:română|engleză)")
#: Misiunea 40 (E6, F12): marcajul unui loc pe care îl completează autorul (``TODO_<NUME>_xStation_cale…``). E permis
#: DOAR în ``brokers/adapters/*/help.toml`` (ajutorul cu marcaj nu se afișează: ``where_help.is_marker``); oriunde
#: altundeva pachetul e refuzat, indiferent de ``git config`` (înainte: o excepție exactă în ghid, misiunea 30).
MARKER_RE = re.compile(r"TODO_\w[\w.\-]*?_xStation_cale", re.I)  # orice nume și majuscule (revizuirea E6)
#: Singurul loc permis: ajutorul unui broker, exact ``brokers/adapters/<broker>/help.toml`` (cel citit de aplicație).
HELP_PATH_RE = re.compile(r"brokers/adapters/[^/]+/help\.toml")
#: Misiunea 32 (A2): marcajele cerute din ``brokers/adapters/*/help.toml`` („Unde găsesc asta?” la broker): calea din
#: platformă pe care o scrie autorul, pe câmp (``TODO_<NUME>_xStation_cale_<câmp>``) — excepție exactă, ca mai sus.
HELP_MARKER_RE = re.compile(r"TODO_[A-Z]+_xStation_cale_[a-z_]+")


def public_strings(files: dict[str, bytes] | None = None) -> list[str]:
    """Datele publicate intenționat (rândul ``Copyright`` din ``LICENSE``, canalul de feedback din ``about.py``,
    marcajul cerut al etichetelor brokerului din ``brokers/adapters/*/labels.toml``), citite din fișierele pachetului
    (implicit: din directorul de lucru)."""
    def read(name: str) -> str:
        if files is not None:
            return files.get(name, b"").decode("utf-8", errors="replace")
        path = ROOT / name
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    out = [m.group(0).strip() for m in COPYRIGHT_RE.finditer(read("LICENSE"))]
    out += [m.group(1) for m in CHANNEL_RE.finditer(read("about.py"))]
    labels = ([p for p in files if p.startswith("brokers/adapters/") and p.endswith("/labels.toml")] if files is not None
              else [p.relative_to(ROOT).as_posix() for p in (ROOT / "brokers" / "adapters").glob("*/labels.toml")])
    out += sorted({m.group(0) for name in labels for m in LABEL_MARKER_RE.finditer(read(name))})
    helps = ([p for p in files if HELP_PATH_RE.fullmatch(p)] if files is not None
             else [p.relative_to(ROOT).as_posix() for p in (ROOT / "brokers" / "adapters").glob("*/help.toml")])
    # cele lungi întâi: un marcaj de câmp conține prefixul marcajului din ghid (înlocuirile se fac pe rând)
    out += sorted({m.group(0) for name in helps for m in HELP_MARKER_RE.finditer(read(name))}, key=len, reverse=True)
    return out


def scan_text(path: str, text: str, terms: Sequence[str] = (), allowed: Sequence[str] = ()) -> list[Finding]:
    """Datele personale dintr-un fișier text (vezi docstring-ul modulului); ``allowed`` = fragmentele publice exacte."""
    out = []
    lowered = [term.lower() for term in terms]
    for n, line in enumerate(text.splitlines(), 1):
        for public in allowed:
            line = line.replace(public, " ")
        for m in EMAIL_RE.finditer(line):
            if not any(a in m.group(0).lower() for a in EMAIL_ALLOWED):
                out.append(Finding(path, n, "email", m.group(0)))
        for m in HOME_RE.finditer(line):
            if (m.group(1).split() or [""])[0].lower() not in HOME_ALLOWED:  # „Public e generic”: primul cuvânt
                out.append(Finding(path, n, "personal_path", m.group(0)))
        low = line.lower()
        for term, low_term in zip(terms, lowered):
            if re.search(rf"(?<![a-z0-9]){re.escape(low_term)}(?![a-z0-9])", low):
                out.append(Finding(path, n, "name_user", term))
    return out


#: Folderele de dezvoltare care nu pleacă la testeri (misiunea 9: validarea predictivă, cu datele ei ignorate de git).
#: Misiunea 20: ``tools/preset`` construiește presetul XTB din PDF-uri (cere docs_sursa_m20/ și pdftotext): doar dezvoltare.
#: Misiunea 23: ``public/`` = documentele repo-ului public (README englez, CI, șabloane), exportate de
#: ``tools/make_public.py`` la rădăcina exportului; nu pleacă în pachetul pentru testeri.
DEV_DIRS = ("validation", "tests", "tools/preset", "public",
            # misiunea 25: scriptul Inno Setup (opțional, necompilat; pachetul de pilot rămâne zip + START_AICI.bat)
            "tools/installer")


def dev_dir_of(path: str) -> str | None:
    """Folderul de dezvoltare (:data:`DEV_DIRS`) care conține ``path``, altfel ``None``."""
    return next((d for d in DEV_DIRS if path == d or path.startswith(d + "/")), None)


def allowed_path(path: str) -> tuple[str, str] | None:
    """``None`` = fișierul pleacă în pachet; altfel ``(tip, motiv)``: ``dev`` = scos (jurnal sau folder de
    dezvoltare), ``broker`` = date de broker real → pachetul e REFUZAT. Tipul e un identificator (motivul e tradus)."""
    if path in DEV_ONLY:
        return "dev", t("make_dist.allowed_path.jurnal_de_dezvoltare")
    parts = path.split("/")
    dev = dev_dir_of(path)
    if dev is not None:
        return "dev", t({"validation": "make_dist.allowed_path.validation",
                         "tools/preset": "make_dist.allowed_path.tools_preset",
                         "tools/installer": "make_dist.allowed_path.tools_installer",
                         "public": "make_dist.allowed_path.public"}.get(dev, "make_dist.allowed_path.tests"))
    if parts[0] == "brokers" and len(parts) > 2 and parts[1] not in BROKER_DIRS_ALLOWED:
        return "broker", t("make_dist.allowed_path.refuzat_date_de")
    return None


def archive_files(ref: str = "HEAD") -> dict[str, bytes]:
    """Conținutul fișierelor din ``git archive <ref>`` (doar fișierele, nu directoarele)."""
    raw = subprocess.run(["git", "archive", "--format=tar", ref], cwd=ROOT, capture_output=True, check=True).stdout
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        for member in tar.getmembers():
            if member.isfile():
                files[member.name] = tar.extractfile(member).read()  # type: ignore[union-attr]
    return files


def check(files: dict[str, bytes], terms: Sequence[str]) -> tuple[dict[str, bytes], list[Finding], list[str]]:
    """(fișierele care pleacă, problemele găsite, fișierele scoase cu motiv)."""
    keep, findings, removed = {}, [], []
    public = public_strings(files)
    for path, data in sorted(files.items()):
        status = allowed_path(path)
        if status is not None:
            kind, reason = status
            if kind == "broker":
                findings.append(Finding(path, 0, "broker", reason))
            removed.append(f"{path} ({reason})")
            continue
        if path.lower().endswith(".pdf"):  # misiunea 20: documentele brokerului nu pleacă (presetul are valorile)
            findings.append(Finding(path, 0, "pdf", t("make_dist.pdf.refused")))
            removed.append(f"{path} ({t('make_dist.pdf.refused')})")
            continue
        keep[path] = data
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            if not data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                continue  # fișier binar (imagine, uv.exe): nu se caută text
            try:
                text = data.decode("utf-16")  # revizuirea M40 E6: un text UTF-16 se citește și el
            except UnicodeDecodeError:
                continue  # doar arată ca UTF-16: binar, ca înainte
        findings += scan_text(path, text, terms, public)
        if not HELP_PATH_RE.fullmatch(path):  # misiunea 40 (E6, F12)
            findings += [Finding(path, n, "marker", t("make_dist.marker.refused"))
                         for n, line in enumerate(text.splitlines(), 1) if MARKER_RE.search(line)]
    return keep, findings, removed


# --------------------------------------------------------------------------- #
# uv: versiunea fixată, verificată cu SHA-256
# --------------------------------------------------------------------------- #
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_pin(path: Path = PIN_FILE) -> dict:
    with path.open("rb") as fh:
        return tomllib.load(fh)


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "quant_risk-make_dist"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def fetch_verified(url: str, sha256: str, cache: Path | None, downloader: Callable[[str], bytes] = http_get) -> bytes:
    """Conținutul de la ``url`` cu SHA-256 egal cu ``sha256`` (din cache dacă e acolo și se potrivește).

    Raises:
        DistError: suma nu se potrivește (construirea se oprește; nimic nu se scrie în cache).
    """
    if cache is not None and cache.is_file() and sha256_bytes(cache.read_bytes()) == sha256:
        return cache.read_bytes()
    data = downloader(url)
    got = sha256_bytes(data)
    if got != sha256:
        raise DistError(t("make_dist.fetch.sha_mismatch", url=url, expected=sha256, got=got, pin=PIN_FILE.name))
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(data)
    return data


def uv_files(pin: dict, cache_dir: Path | None = None,
             downloader: Callable[[str], bytes] = http_get) -> dict[str, bytes]:
    """``{"uv/uv.exe": …, "uv/LICENSE-MIT": …, "uv/LICENSE-APACHE": …, "uv/SURSA.txt": …}`` (căi în ``program/``).

    Raises:
        DistError: o sumă nepotrivită sau arhiva fără ``uv.exe``.
    """
    version = pin["version"]
    cache = (cache_dir / f"uv-{version}") if cache_dir is not None else None
    arch = pin["archive"]
    archive = fetch_verified(arch["url"], arch["sha256"], cache / Path(arch["url"]).name if cache else None,
                             downloader)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        if arch["member"] not in z.namelist():
            raise DistError(t("make_dist.uv_files.arhiva_uv_nu", arch=arch['member'], arch2=arch['url']))
        exe = z.read(arch["member"])
    out = {f"{UV_DIR}/{arch['member']}": exe}
    lines = []  # SURSA.txt din pachet: în ambele limbi
    for lang in i18n.LANGS:
        lines += [i18n.tr(lang, "make_dist.uv_source.what", version=version),
                  i18n.tr(lang, "make_dist.uv_source.used"), ""]
    lines += [f"URL: {arch['url']}", f"SHA-256 (zip): {arch['sha256']}",
              f"SHA-256 {arch['member']}: {sha256_bytes(exe)}"]
    for lic in pin.get("licenses", []):
        out[f"{UV_DIR}/{lic['name']}"] = fetch_verified(lic["url"], lic["sha256"], cache / lic["name"] if cache else None,
                                                        downloader)
        lines.append(f"{lic['name']}: {lic['url']} (SHA-256 {lic['sha256']})")
    out[f"{UV_DIR}/SURSA.txt"] = ("\n".join(lines) + "\n").encode("utf-8")
    return out


# --------------------------------------------------------------------------- #
# Valorile publice și pachetul de pilot
# --------------------------------------------------------------------------- #
CHANNEL_ASSIGN_RE = re.compile(r'^(FEEDBACK_CHANNEL\b[^=\n]*=\s*)"([^"\n]*)"', re.M)
LICENSE_ASSIGN_RE = re.compile(r'^(LICENSE_TEXT\b[^=\n]*=\s*)"""(.*?)"""', re.M | re.S)


def public_values(files: dict[str, bytes]) -> tuple[str, str]:
    """(canalul de feedback, textul licenței) din ``about.py`` / ``LICENSE``; gol = lipsă."""
    about = files.get("about.py", b"").decode("utf-8", errors="replace")
    m = CHANNEL_ASSIGN_RE.search(about)
    channel = m.group(2).strip() if m else ""
    m = LICENSE_ASSIGN_RE.search(about)
    license_text = (m.group(2).strip() if m else "") or files.get("LICENSE", b"").decode("utf-8", "replace").strip()
    return channel, license_text


def apply_public_values(files: dict[str, bytes], pilot: bool) -> tuple[dict[str, bytes], list[str]]:
    """Fără canal / licență: eroare (fără ``--pilot``) sau valorile sigure de pilot. ``--pilot`` adaugă și
    :data:`BUILD_INFO` (marcajul „PILOT”). Întoarce (fișierele, ce s-a completat).

    Raises:
        DistError: valori lipsă fără ``--pilot``.
    """
    channel, license_text = public_values(files)
    missing = [name for name, value in (("FEEDBACK_CHANNEL", channel),
                                        (t("make_dist.apply_public_values.textul_licentei"), license_text)) if not value]
    if missing and not pilot:
        raise DistError(t("make_dist.apply_public_values.lipsesc_about_py", missing=', '.join(missing)))
    out, filled = dict(files), []
    if pilot and not channel:
        about = out["about.py"].decode("utf-8")
        out["about.py"] = CHANNEL_ASSIGN_RE.sub(lambda m: f'{m.group(1)}"{PILOT_CHANNEL}"', about, count=1).encode()
        filled.append(t("make_dist.apply_public_values.feedback_channel", pilot_channel=PILOT_CHANNEL))
    if pilot and not license_text:
        about = out["about.py"].decode("utf-8")
        out["about.py"] = LICENSE_ASSIGN_RE.sub(lambda m: f'{m.group(1)}"""{PILOT_LICENSE}\n"""', about,
                                                count=1).encode()
        out["LICENSE"] = (PILOT_LICENSE + "\n").encode("utf-8")
        filled.append(t("make_dist.apply_public_values.licenta", pilot_license=PILOT_LICENSE))
    if pilot:
        version = re.search(r'__version__\s*=\s*"([^"]+)"', out.get("version.py", b"").decode("utf-8"))
        info = {"pilot": True, "version": version.group(1) if version else "?", "built": dt.date.today().isoformat()}
        out[BUILD_INFO] = (json.dumps(info, indent=2) + "\n").encode("utf-8")
    return out, filled


# --------------------------------------------------------------------------- #
# Așezarea în pachet
# --------------------------------------------------------------------------- #
def dist_name(pilot: bool = False) -> str:
    """``quant_risk_beta_0.9.5`` (din ``version.BETA_LABEL``), cu ``_pilot`` pentru pachetul de pilot."""
    from version import BETA_LABEL

    return "quant_risk_" + BETA_LABEL.lower().replace(" ", "_") + ("_pilot" if pilot else "")


def top_folder() -> str:
    """Folderul de sus din pachet: ``quant_risk`` (misiunea 30, B5: înainte ``quant_risk_0.9.5``; cu „Extrage tot” în
    ``C:\\`` apare ``C:\\quant_risk``; versiunea rămâne în numele zip-ului și în ``program/build_info.json``)."""
    return "quant_risk"


def env_id(files: Mapping[str, bytes]) -> str:
    """Identificatorul mediului Python (``program/env_id.txt``, :mod:`envplace`): Python 3.12 + amprenta
    ``requirements-lock.txt`` — aceleași pachete = același mediu în ``%LOCALAPPDATA%\\qr``, oricare ar fi versiunea
    programului sau folderul lui."""
    return "py312-" + hashlib.sha256(files["requirements-lock.txt"]).hexdigest()[:8]


def package_layout(files: dict[str, bytes], top: str) -> dict[str, bytes]:
    """Căile din pachet: :data:`ROOT_FILES` la vedere în ``top/``, restul în ``top/program/``."""
    return {(f"{top}/{p}" if p in ROOT_FILES else f"{top}/{PROGRAM_DIR}/{p}"): d for p, d in files.items()}


def repo_path(name: str) -> str | None:
    """Calea din repo a unui fișier din pachet (``None`` = director)."""
    if "/" not in name or name.endswith("/"):
        return None
    rest = name.split("/", 1)[1]
    return rest.split("/", 1)[1] if rest.startswith(PROGRAM_DIR + "/") else rest


def layout_problems(names: Iterable[str]) -> list[Finding]:
    """Fișierele de la vedere trebuie să fie în folderul de sus, iar ``.bat``-urile să aibă sfârșit de linie CRLF."""
    names = list(names)
    tops = {n.split("/", 1)[0] for n in names if "/" in n}
    out = []
    if len(tops) != 1:
        out.append(Finding("<zip>", 0, "layout", t("make_dist.layout.one_top", tops=sorted(tops))))
    top = next(iter(tops), "")
    for f in ROOT_FILES:
        if f"{top}/{f}" not in names:
            out.append(Finding(f, 0, "layout", t("make_dist.layout.missing")))
    return out


def crlf_problems(files: dict[str, bytes]) -> list[Finding]:
    return [Finding(p, 0, "line_ending", t("make_dist.line_ending.crlf"))
            for p, d in files.items() if p.lower().endswith(".bat") and re.search(rb"(?<!\r)\n", d)]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify_zip(path: Path, terms: Sequence[str], require_layout: bool = False) -> list[Finding]:
    """Recitește zip-ul scris și îl verifică din nou (aceleași reguli ca la intrare, plus așezarea și CRLF)."""
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        files = {}
        for name in names:
            rel = repo_path(name)
            if rel is not None:
                files[rel] = z.read(name)
    _, findings, removed = check(files, terms)
    findings += [Finding(r, 0, "file", t("make_dist.file.not_allowed")) for r in removed] + crlf_problems(files)
    if require_layout:
        findings += layout_problems(names)
    return findings


def write_zip(files: dict[str, bytes], out: Path, prefix: str | None = None) -> Path:
    """``files`` = căile din pachet (cu ``prefix``, dacă e dat, adăugat în față)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in sorted(files.items()):
            z.writestr(f"{prefix}/{path}" if prefix else path, data)
    return out


def write_unpacked(files: dict[str, bytes], out_dir: Path) -> Path:
    """Pachetul dezarhivat în ``out_dir`` (testele de instalare); întoarce folderul de sus."""
    for path, data in files.items():
        target = out_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return out_dir / next(iter(files)).split("/", 1)[0]


def main(argv: Iterable[str] | None = None) -> int:
    from console import ensure_utf8_stdio

    ensure_utf8_stdio()
    argv = list(argv) if argv is not None else None
    i18n.init_cli_argv(argv)
    p = argparse.ArgumentParser(description=t("make_dist.main.pachetul_pentru_testeri"))
    i18n.add_lang_arg(p)
    p.add_argument("--ref", default="HEAD", help=t("make_dist.main.commit_ul_tag"))
    p.add_argument("--out-dir", default=str(ROOT / "dist"))
    p.add_argument("--check", action="store_true", help=t("make_dist.main.doar_verifica_nu"))
    p.add_argument("--pilot", action="store_true",
                   help=t("make_dist.main.pachet_de_pilot"))
    p.add_argument("--unpacked", default=None, help=t("make_dist.main.scrie_pachetul_dezarhiva"))
    args = p.parse_args(argv)
    files = archive_files(args.ref)
    keep, findings, removed = check(files, personal_terms())
    print(t("make_dist.main.fisiere_in_in", files=len(files), ref=args.ref, keep=len(keep), removed=len(removed)))
    for r in removed:
        print(t("make_dist.main.scos", r=r))
    if findings:
        print(t("make_dist.main.refuzat_probleme_de", findings=len(findings)))
        for f in findings:
            print(f"  {f}")
        return 1
    if args.check:
        print(t("make_dist.main.verificare_ok_nicio"))
        return 0
    try:
        keep, filled = apply_public_values(keep, args.pilot)
        for x in filled:
            print(f"  pilot: {x}")
        uv = uv_files(load_pin(), Path(args.out_dir) / ".downloads")
    except DistError as exc:
        print(t("make_dist.main.oprit", exc=exc))
        return 1
    print(t("make_dist.main.uv_verified", version=load_pin()["version"]))
    keep.update(uv)
    keep[ENV_ID_FILE] = (env_id(keep) + "\r\n").encode("ascii")  # misiunea 30 (B5): citit de START_AICI.bat
    problems = crlf_problems(keep)
    if problems:
        print(t("make_dist.main.refuzat") + "\n  ".join(map(str, problems)))
        return 1
    laid = package_layout(keep, top_folder())
    if args.unpacked:
        top = write_unpacked(laid, Path(args.unpacked))
        print(t("make_dist.main.pachet_dezarhivat_fisier", top=top, laid=len(laid)))
        return 0
    name = dist_name(args.pilot)
    out = write_zip(laid, Path(args.out_dir) / f"{name}.zip")
    again = verify_zip(out, personal_terms(), require_layout=True)
    if again:
        out.unlink()
        print(t("make_dist.main.refuzat_la_verificarea", again=len(again)))
        for f in again:
            print(f"  {f}")
        return 1
    digest = sha256_file(out)
    out.with_name(out.name + ".sha256").write_text(f"{digest}  {out.name}\n", encoding="ascii")
    rev = subprocess.run(["git", "rev-parse", "--short", args.ref], cwd=ROOT, capture_output=True, text=True,
                         check=False).stdout.strip()
    print(t("make_dist.main.pachet_commit_fisiere", out=out, p1=rev or '?', laid=len(laid),
             p2=', PILOT' if args.pilot else ''))
    print(f"SHA-256: {digest}")
    return 0


if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    sys.exit(main())
