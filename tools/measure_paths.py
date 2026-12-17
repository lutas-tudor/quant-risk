"""Cele mai lungi căi dintr-o instalare a pachetului (misiunea 30, B5) → ``path_budget.json``.

Windows fără căile lungi activate (implicit) refuză o cale peste ``MAX_PATH`` = 260 de caractere cu terminatorul, deci
cel mult 259 de caractere vizibile. Ce se instalează are trei părți, fiecare într-un loc:

* ``package`` — fișierele pachetului și ale datelor (``START_AICI.bat``, ``program/…``, ``data/…``), relative la
  folderul de sus al instalării;
* ``venv`` — mediul Python creat de uv (``Lib/site-packages/…``), relativ la folderul mediului;
* ``uv_cache`` și ``python`` — cache-ul uv și Python-ul descărcat de uv, relative la folderele lor.

Instalarea (``tools/installer.py``) citește ``program/path_budget.json`` și calculează din aceleași cifre lungimea
maximă a folderului instalării, pentru locul în care stă mediul (în afara pachetului sau, ca rezervă, în
``program/``): pragul nu e un număr scris de mână.

Utilizare (după o instalare completă din zip):
    python tools/measure_paths.py --root C:\\qr\\quant_risk --venv %LOCALAPPDATA%\\qr\\<id>\\venv
        --uv-cache %LOCALAPPDATA%\\qr\\uv-cache --python %LOCALAPPDATA%\\qr\\python --out program/path_budget.json

Doar biblioteca standard. Căile sunt scrise în fișier relative (fără numele calculatorului sau al utilizatorului).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

#: Câte căi cele mai lungi se păstrează pe parte (raportul misiunii le listează).
TOP = 20
#: Folderele de dezvoltare / cache care nu fac parte dintr-o instalare normală (``__pycache__`` se creează la rulare,
#: dar are nume scurte; se măsoară și el).
SKIP_PARTS = (".git",)


def longest(root: Path, n: int = TOP, skip: set[str] | None = None) -> tuple[int, list[tuple[int, str]]]:
    """Lungimea celei mai lungi căi relative (cu separatorul Windows) și primele ``n``; ``skip`` = folderele (absolute,
    cu litere mici) lăsate deoparte (mediul Python și cache-urile, măsurate separat)."""
    items: list[tuple[int, str]] = []
    skip = skip or set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_PARTS
                       and str((Path(dirpath) / d).resolve()).lower() not in skip]
        for name in filenames:
            rel = os.path.relpath(os.path.join(dirpath, name), root).replace("/", "\\")
            items.append((len(rel), rel))
    items.sort(key=lambda x: (-x[0], x[1]))
    return (items[0][0] if items else 0), items[:n]


def measure(parts: dict[str, Path]) -> dict:
    out = {"measured_on": dt.date.today().isoformat(), "max_path": 259, "parts": {}}
    env_dirs = {str(r.resolve()).lower() for n, r in parts.items() if n != "package" and r is not None and r.is_dir()}
    for name, root in parts.items():
        if root is None or not root.is_dir():
            continue
        top, items = longest(root, skip=env_dirs if name == "package" else set())
        out["parts"][name] = {"max": top, "top": [{"len": k, "path": p} for k, p in items]}
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="The longest paths of an installation -> path_budget.json")
    p.add_argument("--root", required=True, help="the top folder of the installation (with START_AICI.bat)")
    p.add_argument("--venv", help="the Python environment folder (default program/.venv)")
    p.add_argument("--uv-cache", help="the uv cache (default program/.uv-cache)")
    p.add_argument("--python", help="the Python downloaded by uv (default program/.python)")
    p.add_argument("--out", help="the JSON file (default: printed only)")
    a = p.parse_args(argv)
    root = Path(a.root)
    prog = root / "program"
    parts = {"package": root,
             "venv": Path(a.venv) if a.venv else prog / ".venv",
             "uv_cache": Path(a.uv_cache) if a.uv_cache else prog / ".uv-cache",
             "python": Path(a.python) if a.python else prog / ".python"}
    data = measure(parts)  # „package” fără mediul și cache-urile (măsurate separat, relativ la folderele lor)
    lock = prog / "requirements-lock.txt"
    if lock.is_file():  # testul cere aceeași amprentă ca lock-ul din repo: pachete noi = măsurătoare nouă
        data["lock_sha256"] = hashlib.sha256(lock.read_bytes()).hexdigest()
    text = json.dumps(data, indent=1, ensure_ascii=True) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    for name, part in data["parts"].items():
        print(f"{name}: max {part['max']}")
        for item in part["top"]:
            print(f"  {item['len']:4d} {item['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
