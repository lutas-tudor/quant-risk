"""tools/leak_scan.py — scanarea de scurgeri pentru exportul public (misiunea 23, etapa 1).

Caută, fără să tipărească valorile (ies mascate, :func:`mask`):
- adrese de email (în afara celor generice, :data:`EMAIL_ALLOWED`);
- căi spre un director de utilizator (``C:\\Users\\…``, ``/home/…``, ``/Users/…``);
- numele / adresa din ``git config``, numele utilizatorului sistemului, autorii din istoricul git și termenii dați cu
  ``--term`` (citite la rulare: niciun nume nu e scris în cod, altfel scanerul s-ar găsi pe el însuși);
- adrese IP (în afara celor de buclă și a celor rezervate pentru documentație);
- secrete: formatele cunoscute de token-uri și chei, chei private, atribuiri ``password = "…"``, URL-uri cu parolă;
- șiruri cu entropie mare (posibile chei); sumele de control hex (SHA-256 …) se raportează separat, ca informație;
- IBAN-uri valide (mod 97), numere de card valide (Luhn), numere de telefon, numere lângă „cont / account / login”;
- fișiere care nu au ce căuta într-un repo public (PDF, Parquet, SQLite, ``instrument.toml``, ``platform.toml`` în afara
  șablonului, ``brokers/xtb``, ``data/``, jurnale, chei, arhive, executabile) și imaginile (de verificat cu ochii).

Gravitatea (:data:`BLOCKING`): secretele, emailurile, căile personale, numele, IBAN-urile / cardurile / telefoanele și
fișierele private blochează exportul; IP-urile, entropia mare, sumele de control, prețurile salvate și imaginile sunt
„de verificat” (raportate, nu blochează). Fragmentele publicate intenționat se dau cu ``--allow`` (text exact).

Rulare:
  python tools/leak_scan.py [DIR]                   # arborele (implicit: rădăcina repo-ului), fără .git / .venv
  python tools/leak_scan.py --history [--git REPO]  # toate blob-urile din istoricul git + autorii commit-urilor
  python tools/leak_scan.py DIR --json out.json     # constatările (mascate) în JSON
Codul de ieșire: 0 = nimic care blochează, 1 = cel puțin o constatare care blochează.
Doar biblioteca standard (rulează și pe exportul public, fără mediul aplicației).
"""

from __future__ import annotations

import argparse
import getpass
import json
import math
import re
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Iterator, Sequence

ROOT = Path(__file__).resolve().parents[1]

#: Adrese generice permise (exemple din documentație, atribuiri automate ale commit-urilor).
EMAIL_ALLOWED = ("noreply" + "@anthropic.com", "@example.com", "@example.org", "@example.net", "@example.invalid",
                 "@users.noreply.github.com")
#: Numele generice care pot apărea în căi de exemplu fără să fie date personale (ca în ``make_dist.HOME_ALLOWED``).
HOME_ALLOWED = {"public", "default", "runneradmin", "runner", "user", "username", "<user>", "nume", "you", "name",
                "<name>", "<nume>", "all users", "x"}

#: Partea locală limitată (64, RFC 5321): fără limită, o linie lungă fără „@” făcea căutarea pătratică.
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}"
                      r"\.[A-Za-z]{2,24}")
#: Folderul unui utilizator în orice formă: ``C:\Users\x``, ``c:/users/x``, ``/c/Users/x`` (Git Bash),
#: ``/mnt/c/Users/x`` (WSL), ``/home/x``, ``/Users/x`` (macOS); numele poate avea diacritice.
HOME_RE = re.compile(r"(?i)(?:\b[a-z]:[\\/]+|(?<![\w.])/(?:mnt/)?[a-z]/|(?<![\w.])/)(?:users|home)[\\/]+"
                     r"([^\\/\s\"'`<>:|*?()\[\]]+)")
IPV4_RE = re.compile(r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w.])")
#: Formatele cunoscute de secrete (numele = tipul raportat).
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("llm_api_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("stripe_key", re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("url_credentials", re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@\"'<>]+:[^/\s@\"'<>]+@[^\s/\"'<>]+")),
    ("password_assignment", re.compile(
        r"(?i)\b(?:password|passwd|pwd|parola|secret|token|api[_-]?key|apikey|access[_-]?key|auth[_-]?token)\b"
        r"\s*[:=]\s*[\"']([^\"'\s]{6,})[\"']")),
)
#: Valorile care, într-o atribuire ``password = "…"``, sunt evident nume de variabile / exemple, nu secrete.
ASSIGNMENT_DUMMIES = re.compile(r"(?i)^(?:x+|\*+|\.+|<[^>]*>|\{[^}]*\}|\$\{?\w+\}?|changeme|example\w*|dummy\w*|"
                                r"placeholder\w*|secret|token|password|none|null|test\w*)$")
TOKEN_RE = re.compile(r"[A-Za-z0-9+/_=-]{24,}")
HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
DATA_URI_RE = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=\s]+")
IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?)\b")
CARD_RE = re.compile(r"(?<![\w.,])\d(?:[ -]?\d){12,18}(?![\w.,])")
#: Mobil și fix românesc, cu sau fără prefixul de țară (+40 / 0040, cu paranteze sau spații).
PHONE_RE = re.compile(r"(?<![\w.+])(?:(?:\(?\+40\)?|0040)[ .-]?|0)(?:7\d{2}[ .-]?\d{3}[ .-]?\d{3}|"
                      r"[23]\d{1,2}[ .-]?\d{3}[ .-]?\d{2}[ .-]?\d{2})(?![\w.])")
#: Orice număr internațional (E.164): „de verificat”, nu blochează (poate fi un exemplu).
INTL_PHONE_RE = re.compile(r"(?<![\w.+])\+(?!40)\d{1,3}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d{2,4}){2,4}(?![\w.])")
ACCOUNT_RE = re.compile(r"(?i)\b(?:account|cont(?:ul)?|login|client\s*id|id\s*client|nr\.?\s*cont)\b"
                        r"[^\n\d]{0,24}\b(\d{6,12})\b")
#: Entropia Shannon (biți / caracter) peste care un șir lung e o posibilă cheie.
ENTROPY_MIN = 4.3

#: Fișierele care nu au ce căuta într-un repo public (după cale): (tipul, expresia pe calea POSIX relativă).
RISKY_PATHS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("broker_documents", re.compile(r"(?i)\.pdf$")),
    ("market_data_cache", re.compile(r"(?i)\.parquet$")),
    ("database", re.compile(r"(?i)\.(?:sqlite3?|db)(?:-journal|-wal|-shm)?$")),
    ("personal_config", re.compile(r"(?i)(?:^|/)instrument\.toml(?:\.bak[\w-]*)?$")),  # M35: și .bak-AAAAMMZZ
    ("account_confirmation", re.compile(r"(?i)(?:^|/)platform\.toml(?:\.bak[\w-]*)?$")),
    ("personal_broker_data", re.compile(r"(?i)^brokers/xtb/|(?:^|/)docs_sursa")),
    ("private_folder", re.compile(r"(?i)^(?:data|logs|feedback|dist|reports|out)/")),
    ("private_notes", re.compile(r"(?i)^(?:CLAUDE|PROGRESS|RAPORT_LUCRU)\.md$")),
    ("log_file", re.compile(r"(?i)\.log$")),
    ("key_or_certificate", re.compile(r"(?i)(?:\.(?:pem|key|p12|pfx|jks|keystore)|(?:^|/)id_(?:rsa|dsa|ecdsa|ed25519)"
                                      r"(?:\.pub)?)$")),
    ("env_file", re.compile(r"(?i)(?:^|/)\.env(?:\.[\w-]+)?$|(?:^|/)credentials(?:\.\w+)?$|\.netrc$")),
    ("archive_or_binary", re.compile(r"(?i)\.(?:zip|7z|rar|tar|gz|exe|dll|msi)$")),
    # documentele Office / OpenDocument păstrează autorul în metadate (docProps/core.xml) și sunt binare aici
    ("office_document", re.compile(r"(?i)\.(?:xlsx|xlsm|xls|docx|doc|pptx|odt|ods|odp)$")),
)
#: Excepțiile cunoscute ale :data:`RISKY_PATHS` (șablonul fără valori; tabelele de validare agregate).
RISKY_ALLOWED = (re.compile(r"(?:^|/)_template/platform\.toml$"),)
IMAGE_RE = re.compile(r"(?i)\.(?:png|jpe?g|gif|bmp|webp|svg|ico)$")
PRICE_HEADER_RE = re.compile(r"(?i)^\W*(?:date|datetime)?\W*.*\bopen\b.*\bhigh\b.*\blow\b.*\bclose\b")

#: Tipurile care blochează exportul; restul sunt „de verificat”.
BLOCKING = frozenset({"email", "personal_path", "name_user", "secret", "iban", "card_number", "phone",
                      "account_number"} | {k for k, _ in RISKY_PATHS})
#: Folderele care nu se scanează niciodată în arbore (mediul, cache-urile).
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "node_modules", ".uv-cache",
             ".python"}
#: Peste această mărime un fișier text se citește doar parțial (rapoartele HTML cu imagini base64).
MAX_TEXT_BYTES = 8_000_000


@dataclass(frozen=True)
class Finding:
    """O constatare: ``value`` e deja mascat (niciun secret nu iese din funcțiile modulului în clar)."""

    path: str
    line: int
    kind: str
    detail: str
    value: str
    allowed: str = ""  # motivul din lista de excepții (:func:`apply_allowlist`); gol = constatare activă

    @property
    def blocking(self) -> bool:
        return self.kind in BLOCKING and not self.allowed

    @property
    def plain_path(self) -> str:
        """Calea fișierului, fără prefixele istoricului (``history:<sha>:``, ``history:``)."""
        if self.path.startswith("history:"):
            rest = self.path[len("history:"):]
            head, sep, tail = rest.partition(":")
            return tail if sep and re.fullmatch(r"[0-9a-f]{8}", head) else rest
        return self.path

    def __str__(self) -> str:
        level = "allowed" if self.allowed else ("BLOCK" if self.blocking else "review")
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"[{level}] {where}: {self.kind}" + (f" ({self.detail})" if self.detail else "") + \
            (f": {self.value}" if self.value else "")


def mask(value: str) -> str:
    """Valoarea mascată, cu lungimea: sub 12 caractere (nume, utilizatori, părți de adresă) doar prima literă
    (``T**** (len 5)``), altfel primele 2 și ultimul caracter (``ab********z (len 40)``)."""
    value = value.strip()
    if len(value) <= 4:
        return "*" * len(value) + f" (len {len(value)})"
    if len(value) < 12:
        return f"{value[0]}{'*' * (len(value) - 1)} (len {len(value)})"
    return f"{value[:2]}{'*' * 8}{value[-1]} (len {len(value)})"


def mask_email(value: str) -> str:
    local, _, domain = value.partition("@")
    return f"{mask(local).split(' ')[0]}@{mask(domain).split(' ')[0]} (len {len(value)})"


def shannon(text: str) -> float:
    counts = Counter(text)
    n = len(text)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def iban_valid(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    try:
        digits = "".join(str(int(ch, 36)) for ch in moved)
    except ValueError:
        return False
    return int(digits) % 97 == 1


def luhn_valid(raw: str) -> bool:
    digits = [int(c) for c in raw if c.isdigit()]
    if not 13 <= len(digits) <= 19 or len(set(digits)) < 2:  # „0000 0000 …” nu e un card
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def public_ip(parts: Sequence[str]) -> bool:
    """IP-urile care merită raportate: nu bucla, nu 0.0.0.0, nu blocurile de documentație (RFC 5737), nu măștile."""
    try:
        o = [int(p) for p in parts]
    except ValueError:
        return False
    if any(x > 255 for x in o) or o[0] in (0, 127, 255) or o == [1, 1, 1, 1]:
        return False
    if (o[0], o[1], o[2]) in ((192, 0, 2), (198, 51, 100), (203, 0, 113)):
        return False
    return True


# --------------------------------------------------------------------------- #
# Termenii personali (citiți la rulare)
# --------------------------------------------------------------------------- #
def _git(args: Sequence[str], cwd: Path) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", check=False)
    except OSError:
        return ""
    return out.stdout


def personal_terms(repo: Path | None = None, extra: Iterable[str] = (), history: bool = True) -> list[str]:
    """Numele și adresa din ``git config``, utilizatorul sistemului, autorii din istoric (dacă ``repo`` e un depozit
    git) și termenii ``extra``; cuvintele de cel puțin 3 caractere, fără adresele generice."""
    terms: list[str] = list(extra)
    cwd = repo or ROOT
    for key in ("user.name", "user.email"):
        terms.append(_git(["config", key], cwd).strip())
    try:
        terms.append(getpass.getuser())
    except Exception:  # noqa: BLE001 - fără utilizator cunoscut, nimic de căutat
        pass
    if history and repo is not None:
        terms += _git(["log", "--all", "--format=%an%n%ae%n%cn%n%ce"], repo).splitlines()
        terms += _git(["for-each-ref", "refs/tags", "--format=%(taggername)%0a%(taggeremail)"], repo).splitlines()
    words: set[str] = set()
    for term in terms:
        term = term.strip()
        if not term or any(a in term.lower() for a in EMAIL_ALLOWED):
            continue
        words.add(term)
        words.update(w for w in re.split(r"[\s<>]+", term) if "@" not in w)
        if "@" in term:  # partea locală a unei adrese poate apărea singură (ex. un nume de utilizator)
            words.add(term.split("@", 1)[0])
    generic = {"user", "admin", "root", "test", "runner", "runneradmin", "claude"}
    unique: dict[str, str] = {}
    for w in sorted(words):  # căutarea nu ține cont de majuscule: un singur termen pe formă
        if len(w) >= 3 and w.lower() not in generic:
            unique.setdefault(w.lower(), w)
    return sorted(unique.values())


# --------------------------------------------------------------------------- #
# Scanarea textului și a căilor
# --------------------------------------------------------------------------- #
def scan_path(path: str) -> list[Finding]:
    """Constatările după calea fișierului (relativă, POSIX)."""
    out = []
    if any(p.search(path) for p in RISKY_ALLOWED):
        return out
    for kind, pattern in RISKY_PATHS:
        if pattern.search(path):
            out.append(Finding(path, 0, kind, "file type / location", ""))
            break
    if IMAGE_RE.search(path):
        out.append(Finding(path, 0, "image", "check visually for personal data", ""))
    return out


def scan_text(path: str, text: str, terms: Sequence[str] = (), allowed: Sequence[str] = ()) -> list[Finding]:
    """Constatările din conținutul unui fișier text. ``allowed`` = fragmente publice exacte (ignorate)."""
    out: list[Finding] = []
    lowered = [(term, term.lower()) for term in terms]
    first_line = text.split("\n", 1)[0]
    if path.lower().endswith(".csv") and PRICE_HEADER_RE.search(first_line):
        out.append(Finding(path, 1, "price_data", "OHLC table: check that it is synthetic or public", ""))
    text = DATA_URI_RE.sub(" ", text)  # imaginile base64 din HTML: nu sunt text (verificate separat, ca imagini)
    for n, line in enumerate(text.splitlines(), 1):
        for public in allowed:
            line = line.replace(public, " ")
        for m in EMAIL_RE.finditer(line):
            low = m.group(0).lower()
            if not any(a in low for a in EMAIL_ALLOWED):
                out.append(Finding(path, n, "email", "", mask_email(m.group(0))))
        for m in HOME_RE.finditer(line):
            name = (m.group(1).split() or [""])[0].strip("<>").lower()
            if name.startswith(("{", "…", "...", "$", "%", "*")):
                continue  # un câmp de format, o variabilă sau „…”: exemplu, nu un nume
            if name and name not in HOME_ALLOWED and f"<{name}>" not in HOME_ALLOWED:
                out.append(Finding(path, n, "personal_path", "user folder", mask(m.group(0))))
        low = line.lower()
        for term, low_term in lowered:
            if re.search(rf"(?<![a-z0-9]){re.escape(low_term)}(?![a-z0-9])", low):
                out.append(Finding(path, n, "name_user", "name / user / author", mask(term)))
        for kind, pattern in SECRET_PATTERNS:
            for m in pattern.finditer(line):
                value = m.group(1) if pattern.groups else m.group(0)
                if kind == "password_assignment" and ASSIGNMENT_DUMMIES.match(value):
                    continue
                out.append(Finding(path, n, "secret", kind, mask(value)))
        for m in IPV4_RE.finditer(line):
            if public_ip(m.groups()):
                out.append(Finding(path, n, "ip_address", "", mask(m.group(0))))
        for m in IBAN_RE.finditer(line):
            if iban_valid(m.group(1)):
                out.append(Finding(path, n, "iban", "valid checksum", mask(m.group(1))))
        for m in CARD_RE.finditer(line):
            raw = m.group(0).strip()
            grouped = re.fullmatch(r"\d{4}(?:[ -]\d{4}){2,3}(?:[ -]\d{1,4})?", raw) is not None
            if luhn_valid(raw) and (grouped or len(raw) == 16):  # 16 cifre lipite sau grupate câte 4, ca pe card
                out.append(Finding(path, n, "card_number", "Luhn-valid digits", mask(raw)))
        for m in PHONE_RE.finditer(line):
            out.append(Finding(path, n, "phone", "", mask(m.group(0))))
        for m in INTL_PHONE_RE.finditer(line):
            if not IPV4_RE.fullmatch(m.group(0).lstrip("+")):
                out.append(Finding(path, n, "phone_international", "check: example or real number", mask(m.group(0))))
        for m in ACCOUNT_RE.finditer(line):
            out.append(Finding(path, n, "account_number", "digits after account/login", mask(m.group(1))))
        hexes = set()
        for m in HEX_RE.finditer(line):
            hexes.add(m.group(0))
            out.append(Finding(path, n, "checksum", f"hex, {len(m.group(0))} chars", mask(m.group(0))))
        for m in TOKEN_RE.finditer(line):
            tok = m.group(0)
            if tok in hexes or any(tok in h or h in tok for h in hexes):
                continue
            if sum(c.isdigit() for c in tok) < 2 or sum(c.isalpha() for c in tok) < 6:
                continue
            if re.fullmatch(r"[a-z_]+|[A-Z_]+|[a-z0-9_.-]+/[a-z0-9_./-]+", tok):
                continue  # identificatori și căi, nu chei
            if shannon(tok) >= ENTROPY_MIN:
                out.append(Finding(path, n, "high_entropy", f"entropy {shannon(tok):.2f}", mask(tok)))
    return out


def decode(data: bytes) -> str | None:
    """Textul unui fișier (UTF-8, cu sau fără BOM; UTF-16 cu BOM), altfel ``None`` (binar). Un UTF-8 tăiat sau
    stricat se citește cu înlocuiri (nu se pierde tot fișierul ca „binar”)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def png_text(data: bytes) -> str:
    """Textul din metadatele unui PNG (blocurile ``tEXt`` / ``zTXt`` / ``iTXt``: autor, program, comentarii)."""
    import struct
    import zlib

    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ""
    out, pos = [], 8
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        try:
            if kind == b"tEXt":
                out.append(body.replace(b"\0", b": ").decode("latin-1"))
            elif kind == b"zTXt":
                key, _, rest = body.partition(b"\0")
                out.append(key.decode("latin-1") + ": " + zlib.decompress(rest[1:]).decode("latin-1"))
            elif kind == b"iTXt":
                key, _, rest = body.partition(b"\0")
                compressed, rest = rest[0], rest[2:]
                _lang, _, rest = rest.partition(b"\0")
                _tkey, _, text = rest.partition(b"\0")
                text = zlib.decompress(text) if compressed else text
                out.append(key.decode("latin-1") + ": " + text.decode("utf-8", errors="replace"))
        except (zlib.error, IndexError, UnicodeDecodeError):
            out.append(f"{kind.decode('latin-1')}: (unreadable)")
        if kind == b"IEND":
            break
        pos += 12 + length
    return "\n".join(out)


def scan_blob(path: str, data: bytes, terms: Sequence[str], allowed: Sequence[str]) -> list[Finding]:
    out = scan_path(path)
    if IMAGE_RE.search(path) and not path.lower().endswith(".svg"):
        meta = png_text(data) if path.lower().endswith(".png") else ""
        if meta:  # metadatele imaginii pot avea autorul, calea sau programul
            out.append(Finding(path, 0, "image_metadata", "PNG text chunks present: check them", ""))
            out += scan_text(path, meta, terms, allowed)
        return out
    if len(data) > MAX_TEXT_BYTES:
        out.append(Finding(path, 0, "not_fully_scanned", f"only the first {MAX_TEXT_BYTES:,} bytes", ""))
    text = decode(data[:MAX_TEXT_BYTES])
    if text is not None:
        out += scan_text(path, text, terms, allowed)
    return out


def iter_tree(root: Path) -> Iterator[tuple[str, Path]]:
    """Fișierele arborelui. Într-un depozit git: TOATE fișierele urmărite (și cele noi neignorate), chiar dacă stau
    într-un folder sărit de obicei (``.venv``, ``node_modules`` …); altfel totul, fără :data:`SKIP_DIRS`."""
    if (root / ".git").exists():
        listed = _git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"], root)
        if listed:
            for rel in sorted(set(listed.split("\0")) - {""}):
                p = root / rel
                if p.is_file():
                    yield rel, p
            return
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS or part.startswith(".venv") for part in rel.parts):
            continue
        if p.is_file():
            yield rel.as_posix(), p


def scan_tree(root: Path, terms: Sequence[str] = (), allowed: Sequence[str] = ()) -> list[Finding]:
    """Toate fișierele de sub ``root`` (fără :data:`SKIP_DIRS`)."""
    out: list[Finding] = []
    for rel, p in iter_tree(root):
        out += scan_blob(rel, p.read_bytes(), terms, allowed)
    return out


def scan_history(repo: Path, terms: Sequence[str] = (), allowed: Sequence[str] = ()) -> list[Finding]:
    """Toate blob-urile atinse de orice referință (o dată pe conținut, cu prima cale găsită), TOATE căile care au
    existat vreodată (și cele cu același conținut ca alt fișier, ex. un ``instrument.toml`` gol), metadatele
    commit-urilor (autor, adresă, mesaj) și ale tag-urilor adnotate. Căile: ``history:<sha scurt>:<cale>``."""
    out: list[Finding] = []
    listing = _git(["-c", "core.quotePath=false", "rev-list", "--all", "--objects"], repo).splitlines()
    first_path: dict[str, str] = {}
    for row in listing:
        sha, _, path = row.partition(" ")
        if path and sha not in first_path:
            first_path[sha] = path
    every_path = {line.strip() for line in _git(["-c", "core.quotePath=false", "log", "--all", "--format=",
                                                 "--name-only", "--no-renames"], repo).splitlines() if line.strip()}
    for path in sorted(every_path | set(first_path.values())):
        out += [Finding(f"history:{path}", 0, f.kind, f.detail + " (path existed in history)", f.value)
                for f in scan_path(path)]
    shas = list(first_path)
    proc = subprocess.run(["git", "cat-file", "--batch"], cwd=repo, input="\n".join(shas).encode() + b"\n",
                          capture_output=True, check=True)
    buf, pos = proc.stdout, 0
    for sha in shas:
        header_end = buf.index(b"\n", pos)
        header = buf[pos:header_end].decode()
        parts = header.split()
        if len(parts) < 3 or parts[1] == "missing":
            pos = header_end + 1
            continue
        size = int(parts[2])
        data = buf[header_end + 1: header_end + 1 + size]
        pos = header_end + 1 + size + 1
        if parts[1] != "blob":
            continue
        path = first_path[sha]
        out += [Finding(f"history:{sha[:8]}:{path}", f.line, f.kind, f.detail, f.value)
                for f in scan_blob(path, data, terms, allowed) if f.line or f.kind in ("image_metadata",
                                                                                        "not_fully_scanned")]
    # Identitățile git (autor, committer, tagger) sunt publice într-un repo publicat, prin alegere: se raportează „de
    # verificat”, câte una, cu numărul de commit-uri (în istoricul privat = adresa personală pe fiecare commit). Mesajele
    # commit-urilor și ale tag-urilor se scanează strict (un nume sau o adresă acolo blochează).
    identities: Counter[str] = Counter()
    log = _git(["log", "--all", "--format=%H%x1f%an <%ae>%x1f%cn <%ce>%x1f%B%x1e"], repo)
    for record in log.split("\x1e"):
        fields = record.strip("\n").split("\x1f")
        if len(fields) < 4:
            continue
        sha, author, committer, message = fields
        identities.update({author, committer})
        out += [Finding(f"commit:{sha[:8]}", f.line, f.kind, f.detail, f.value)
                for f in scan_text("commit", message, terms, allowed)]
    tags = _git(["for-each-ref", "refs/tags", "--format=%(objecttype)%1f%(refname:short)%1f%(taggername) "
                 "%(taggeremail)%1f%(contents)%1e"], repo)
    for record in tags.split("\x1e"):
        fields = record.strip("\n").split("\x1f")
        if len(fields) < 4 or fields[0] != "tag":
            continue  # tag-urile simple n-au autor și mesaj
        _, name, tagger, message = fields
        identities[tagger] += 1
        out += [Finding(f"tag:{name}", f.line, f.kind, f.detail, f.value)
                for f in scan_text("tag", message, terms, allowed)]
    for ident, n in sorted(identities.items()):
        name, _, addr = ident.partition(" <")
        shown = f"{mask(name).split(' ')[0]} <{mask_email(addr.rstrip('>')).split(' ')[0]}>"
        out.append(Finding("history:identities", 0, "git_identity",
                           f"{n} commits / tags: public in a published repository", shown))
    return out


@dataclass(frozen=True)
class Allow:
    """O excepție documentată: constatările de tipul ``kind`` din fișierele ``path`` (glob) sunt cunoscute (ex. nume
    fictive în testele sanitizer-ului); ``reason`` apare în raport."""

    path: str
    kind: str
    reason: str


#: Lista de excepții implicită (lângă scaner).
ALLOWLIST_FILE = Path(__file__).with_name("leak_allow.toml")


def load_allowlist(path: Path | None = ALLOWLIST_FILE) -> list[Allow]:
    import tomllib

    if path is None or not path.is_file():
        return []
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    out = []
    for row in data.get("allow", []):
        if not {"path", "kind", "reason"} <= set(row) or not str(row["reason"]).strip():
            raise ValueError(f"{path}: every [[allow]] needs path, kind and a non-empty reason: {row}")
        out.append(Allow(str(row["path"]), str(row["kind"]), str(row["reason"])))
    return out


def apply_allowlist(findings: Iterable[Finding], allow: Sequence[Allow]) -> list[Finding]:
    """Constatările, cu motivul excepției completat acolo unde una se potrivește (calea glob + tipul)."""
    from dataclasses import replace
    from fnmatch import fnmatchcase

    out = []
    for f in findings:
        rule = next((a for a in allow if a.kind == f.kind and fnmatchcase(f.plain_path, a.path)), None)
        out.append(replace(f, allowed=rule.reason) if rule else f)
    return out


COPYRIGHT_LINE_RE = re.compile(r"^Copyright \(c\) .+$", re.M)
CHANNEL_VALUE_RE = re.compile(r'^FEEDBACK_CHANNEL\b[^=\n]*=\s*"([^"\n]+)"', re.M)


def public_strings(root: Path) -> list[str]:
    """Fragmentele publicate intenționat (ca ``make_dist.public_strings``): rândul ``Copyright`` din ``LICENSE`` și
    canalul de feedback din ``about.py``. Doar fragmentele exacte se ignoră; restul rândului rămâne verificat."""
    def read(name: str) -> str:
        path = root / name
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    out = [m.group(0).strip() for m in COPYRIGHT_LINE_RE.finditer(read("LICENSE"))]
    out += [m.group(1) for m in CHANNEL_VALUE_RE.finditer(read("about.py"))]
    return [s for s in out if s]


def summarize(findings: Sequence[Finding]) -> dict[str, dict[str, int]]:
    """Numărul constatărilor pe tip, separat „blochează” / „de verificat” / „excepții documentate”."""
    out: dict[str, dict[str, int]] = {"blocking": {}, "review": {}, "allowed": {}}
    for f in findings:
        side = "allowed" if f.allowed else ("blocking" if f.blocking else "review")
        out[side][f.kind] = out[side].get(f.kind, 0) + 1
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Leak scan (personal data, secrets, private files); values masked.")
    parser.add_argument("dir", nargs="?", default=str(ROOT), help="folder to scan (default: the repository root)")
    parser.add_argument("--history", action="store_true", help="scan every blob in the git history and commit metadata")
    parser.add_argument("--git", default=None, help="git repository for --history and for author names (default: dir)")
    parser.add_argument("--term", action="append", default=[], help="extra personal term to look for (repeatable)")
    parser.add_argument("--allow", action="append", default=[], help="exact public fragment to ignore (repeatable)")
    parser.add_argument("--no-history-terms", action="store_true", help="do not read author names from git history")
    parser.add_argument("--public-strings", action="store_true",
                        help="ignore the LICENSE copyright line and the about.py feedback channel (public on purpose)")
    parser.add_argument("--allowlist", default=str(ALLOWLIST_FILE),
                        help="TOML file with documented exceptions ([[allow]] path, kind, reason); '' = none")
    parser.add_argument("--json", default=None, help="write the (masked) findings to this JSON file")
    parser.add_argument("--quiet", action="store_true", help="print only the summary")
    args = parser.parse_args(argv)
    try:  # ieșirea redirecționată pe Windows (cp1252): valorile mascate pot avea diacritice
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

    root = Path(args.dir).resolve()
    repo = Path(args.git).resolve() if args.git else root
    is_repo = (repo / ".git").exists()
    terms = personal_terms(repo if is_repo else None, args.term, history=not args.no_history_terms)
    allowed = list(args.allow) + (public_strings(root) if args.public_strings else [])
    findings = scan_history(repo, terms, allowed) if args.history else scan_tree(root, terms, allowed)
    findings = apply_allowlist(findings, load_allowlist(Path(args.allowlist) if args.allowlist else None))
    if not args.quiet:
        for f in findings:
            print(f)
    summary = summarize(findings)
    print(f"personal terms searched: {len(terms)} (from git config, the system user, the history authors, --term)")
    for side, label in (("blocking", "blocking"), ("review", "to review"), ("allowed", "documented exceptions")):
        print(f"{label}: " + (", ".join(f"{k}={v}" for k, v in sorted(summary[side].items())) or "none"))
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, "findings": [asdict(f) | {"blocking": f.blocking}
                                                                                for f in findings]},
                                              ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if summary["blocking"] else 0


if __name__ == "__main__":
    sys.exit(main())
