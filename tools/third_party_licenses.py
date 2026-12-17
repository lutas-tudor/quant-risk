"""tools/third_party_licenses.py — ``docs/THIRD_PARTY.md`` din metadatele pachetelor INSTALATE (misiunile 23, 33).

Dependențele directe = numele din ``requirements.txt`` + :data:`EXTRA_DIRECT` (importate direct de cod, dar aduse de
alte pachete); uneltele de dezvoltare = cele fixate în ``requirements-dev.txt`` (fără :data:`DEV_SKIP`); toate
pachetele = cele fixate în ``requirements-lock.txt`` + uneltele. Pentru fiecare: versiunea fixată, licența
(``License-Expression``, altfel clasificatorii ``License ::``, altfel primul rând din ``License``, altfel fișierul de
licență al pachetului, recunoscut după textul lui) și adresa proiectului, citite cu ``importlib.metadata`` (nu scrise de
mână). Licențele copyleft (:data:`COPYLEFT`: GPL, LGPL, AGPL) și cele copyleft slab, pe fișier (:data:`WEAK_COPYLEFT`:
MPL, EPL, CDDL) se semnalează separat. Un pachet care nu e instalat în mediul curent apare ca atare; ``--extra-path``
adaugă un alt ``site-packages`` (de exemplu un mediu cu ruff).

Rulare: python tools/third_party_licenses.py [--out docs/THIRD_PARTY.md] [--extra-path DIR] [--check]
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib import metadata
from pathlib import Path
from typing import Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
OUT_FILE = ROOT / "docs" / "THIRD_PARTY.md"
#: Importate direct de cod (``certs.py``), aduse de alte pachete.
EXTRA_DIRECT = ("certifi",)
#: Dependențele pytest (nu unelte folosite direct): nu se listează separat (apar în tabelul complet).
DEV_SKIP = ("colorama", "iniconfig", "pluggy", "pygments")
NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
#: Copyleft „puternic” (semnalat ca decizie a autorului, nu rezolvat de unealtă).
COPYLEFT = re.compile(r"(?i)\b(?:A?GPL|LGPL|GNU (?:Affero |Lesser |Library )?General Public)")
#: Copyleft slab, pe fișier: obligațiile privesc doar fișierele pachetului (semnalat, compatibil cu folosirea ca bibliotecă).
WEAK_COPYLEFT = re.compile(r"(?i)\b(?:MPL|Mozilla Public|EPL|Eclipse Public|CDDL)")
#: Recunoașterea licenței din fișierul ei, când metadatele nu o spun (primul tipar care se potrivește).
LICENSE_TEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AGPL", re.compile(r"GNU AFFERO GENERAL PUBLIC LICENSE", re.I)),
    ("LGPL", re.compile(r"GNU LESSER GENERAL PUBLIC LICENSE", re.I)),
    ("GPL", re.compile(r"GNU GENERAL PUBLIC LICENSE", re.I)),
    ("MPL-2.0", re.compile(r"Mozilla Public License", re.I)),
    ("Apache-2.0", re.compile(r"Apache License,?\s+Version 2\.0", re.I)),
    ("MIT", re.compile(r"Permission is hereby granted, free of charge", re.I)),
    ("BSD", re.compile(r"Redistribution and use in source and binary forms", re.I)),
)


def requirement_names(path: Path) -> list[str]:
    """Numele pachetelor dintr-un fișier de cerințe (fără comentarii, fără ``-r``)."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = NAME_RE.match(line)
        if m:
            out.append(m.group(1))
    return out


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def find(name: str, paths: Sequence[str] = ()) -> metadata.Distribution | None:
    """Pachetul instalat: întâi mediul curent, apoi folderele ``paths`` (doar pentru ce lipsește aici)."""
    want = _normal(name)
    for search in (sys.path, list(paths)):
        for dist in metadata.distributions(path=search):
            if _normal(dist.metadata.get("Name", "")) == want:
                return dist
    return None


def pins(*files: Path) -> dict[str, str]:
    """Versiunile fixate (``nume==versiune``) din fișierele de cerințe."""
    out = {}
    for path in files:
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;#]+)", line)
            if m:
                out[_normal(m.group(1))] = m.group(2)
    return out


def license_from_file(dist: metadata.Distribution) -> str:
    """Licența recunoscută din fișierul de licență al pachetului (``""`` dacă nu e niciunul cunoscut)."""
    for f in dist.files or []:
        name = f.name.lower()
        if not re.match(r"(?:licen[cs]e|copying|notice)", name):
            continue
        try:
            text = Path(str(dist.locate_file(f))).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for spdx, pattern in LICENSE_TEXT_PATTERNS:
            if pattern.search(text):
                return f"{spdx} (from the licence file)"
    return ""


def license_of(dist: metadata.Distribution) -> str:
    md = dist.metadata
    expr = (md.get("License-Expression") or "").strip()
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return "; ".join(dict.fromkeys(classifiers))
    text = (md.get("License") or "").strip().splitlines()
    if text and len(text[0]) <= 80:
        return text[0]
    return license_from_file(dist) or (text[0][:80] if text else "not stated in the metadata")


def url_of(dist: metadata.Distribution) -> str:
    md = dist.metadata
    urls = {}
    for raw in md.get_all("Project-URL") or []:
        label, _, url = raw.partition(",")
        urls[label.strip().lower()] = url.strip()
    for key in ("source", "source code", "repository", "homepage", "home"):
        if urls.get(key):
            return urls[key]
    return (md.get("Home-page") or "").strip() or next(iter(urls.values()), "")


def rows(names: Iterable[str], paths: Sequence[str] = (), pinned: dict[str, str] | None = None
         ) -> list[tuple[str, str, str, str]]:
    """(nume, versiunea fixată, licența, adresa); dacă metadatele vin din altă versiune decât cea fixată, se spune."""
    out = []
    pinned = pinned or {}
    for name in names:
        dist = find(name, paths)
        pin = pinned.get(_normal(name))
        if dist is None:
            out.append((name, pin or "", "not installed when this file was generated", ""))
            continue
        version = pin or dist.version
        if pin and pin != dist.version:
            version = f"{pin} (metadata read from {dist.version})"
        out.append((dist.metadata["Name"], version, license_of(dist), url_of(dist)))
    return out


def flag(licence: str) -> str:
    """„copyleft” / „weak copyleft (file-level)” / ``""``."""
    if COPYLEFT.search(licence):
        return "copyleft"
    if WEAK_COPYLEFT.search(licence):
        return "weak copyleft (file-level)"
    return ""


def render(direct: list[tuple[str, str, str, str]], dev: list[tuple[str, str, str, str]],
           every: list[tuple[str, str, str, str, str]]) -> str:
    def table(items: list[tuple[str, str, str, str]]) -> list[str]:
        lines = ["| Package | Version | Licence (from the package metadata) | Project |", "|---|---|---|---|"]
        lines += [f"| {n} | {v} | {lic} | {u} |" for n, v, lic, u in items]
        return lines

    strong = [r for r in every if flag(r[2]) == "copyleft"]
    weak = [r for r in every if flag(r[2]) == "weak copyleft (file-level)"]
    if strong:
        copyleft = ["Packages under a copyleft licence (GPL, LGPL or AGPL): " +
                    ", ".join(f"{n} {v} ({lic})" for n, v, lic, _k, _u in strong) + "."]
    else:
        copyleft = ["No package is under a GPL, LGPL or AGPL licence."]
    if weak:
        copyleft += ["", "Weak (file-level) copyleft: " + ", ".join(f"{n} {v} ({lic})" for n, v, lic, _k, _u in weak) +
                     ". The obligations of such a licence concern the files of that package (for example, a modified "
                     "copy of them must stay under the same licence); quant-risk installs it from PyPI and uses it as "
                     "a library, and this repository neither includes nor modifies its files (at run time "
                     "`certs.py` may copy certifi's certificate bundle, unchanged, to a folder with an ASCII-only "
                     "path)."]
    parts = [
        "# Third-party software",
        "",
        "quant-risk itself is MIT-licensed (see [LICENSE](../LICENSE)). It depends on the packages below, each under its",
        "own licence; none of them is included in this repository: they are installed from PyPI with the pinned",
        "versions of `requirements-lock.txt` (the program) and `requirements-dev.txt` (the tests). The licence and the",
        "project address are read from the installed package metadata by `tools/third_party_licenses.py` (regenerate",
        "this file after changing the requirements; `--check` compares).",
        "",
        "## Direct dependencies (used by the program)",
        "",
        *table(direct),
        "",
        "## Development tools (tests and static checks)",
        "",
        *table(dev),
        "",
        "## Copyleft",
        "",
        *copyleft,
        "",
        "## Every pinned package",
        "",
        "The direct dependencies, the development tools and everything they bring with them (the exact list of",
        "`requirements-lock.txt` and `requirements-dev.txt`).",
        "",
        "| Package | Version | Licence | Used as | Note |",
        "|---|---|---|---|---|",
        *[f"| {n} | {v} | {lic} | {k} | {flag(lic)} |" for n, v, lic, k, _u in every],
        "",
        "## Bundled in the Windows release package only",
        "",
        "The Windows release package built by `tools/make_dist.py` contains `uv.exe` (Astral), at the version pinned in",
        "`tools/uv_pin.toml`, together with its licence files (Apache-2.0 and MIT), downloaded and verified by SHA-256.",
        "The repository itself does not contain it.",
        "",
        "## Data",
        "",
        "- **Market data:** none in the repository. Prices, dividends and exchange rates are downloaded at run time from",
        "  Yahoo Finance through `yfinance`, kept in your local cache (`data/cache`, ignored by git) and never",
        "  redistributed. They are for your personal use and subject to the terms of the source; check them for your use.",
        "- **Demo data:** `samples/DEMO.DE.csv` is a synthetic series (generated prices, a constant volume, rows on every",
        "  weekday including the days when exchanges are closed); it is not taken from any market data source.",
        "- **Validation results** (`validation/out/`): aggregated statistics (probabilities, coverage rates, counts)",
        "  computed by the author from downloaded prices; no prices are included.",
        "",
    ]
    return "\n".join(parts)


def build(extra_paths: Sequence[str] = ()) -> str:
    direct_names = [*requirement_names(ROOT / "requirements.txt"), *EXTRA_DIRECT]
    lock_names = requirement_names(ROOT / "requirements-lock.txt")
    lock = {_normal(n) for n in lock_names}
    dev_all = [n for n in requirement_names(ROOT / "requirements-dev.txt") if _normal(n) not in lock]
    dev_names = [n for n in dev_all if _normal(n) not in DEV_SKIP]
    pinned = pins(ROOT / "requirements-lock.txt", ROOT / "requirements-dev.txt")
    direct_set = {_normal(n) for n in direct_names}
    every = []
    for name in sorted({*lock_names, *dev_all}, key=_normal):
        (n, v, lic, u), = rows([name], extra_paths, pinned)
        kind = "direct" if _normal(name) in direct_set else ("development" if _normal(name) not in lock
                                                               else "dependency of a package above")
        every.append((n, v, lic, kind, u))
    return render(rows(direct_names, extra_paths, pinned), rows(dev_names, extra_paths, pinned), every)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Write docs/THIRD_PARTY.md from the installed package metadata.")
    p.add_argument("--out", default=str(OUT_FILE))
    p.add_argument("--extra-path", action="append", default=[], help="another site-packages folder to read")
    p.add_argument("--check", action="store_true", help="only compare with the existing file")
    args = p.parse_args(argv)
    text = build(args.extra_path)
    out = Path(args.out)
    if args.check:
        same = out.is_file() and out.read_text(encoding="utf-8").replace("\r\n", "\n") == text
        print("up to date" if same else "differs from the installed metadata")
        return 0 if same else 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
