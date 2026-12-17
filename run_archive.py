"""run_archive.py — istoricul rulărilor: fiecare analiză își păstrează raportul și promptul într-un director propriu.

Raportul din ``reports/`` (sau ``--out-dir``) rămâne „ultima rulare” pentru simbol și dată; o copie merge în
``out/runs/<YYYYMMDD_HHMMSS>_<simbol>_<hash>/`` (``report.html``, ``prompt.txt``, ``args.json``), iar
``out/runs/index.csv`` primește un rând per rulare. ``hash`` = primele 8 caractere din SHA-1 al argumentelor analizei
(JSON cu chei sortate): aceeași configurație → același hash, deci rulările repetate se găsesc ușor în index.

Directorul: argumentul ``runs_dir``, altfel variabila de mediu ``QUANT_RISK_RUNS_DIR``, altfel ``out/runs`` (relativ
la folderul curent). Un eșec la arhivare nu oprește analiza (avertisment).

Limita (misiunea 17, A13-49): implicit ultimele :data:`DEFAULT_KEEP` rulări (``QUANT_RISK_RUNS_KEEP``, Setări → „Arhiva
rulărilor”, ``tools/prune_runs.py --keep``). Peste limită programul doar spune (:func:`over_limit_message`); șterge
numai cu confirmare (:func:`prune_runs` cu ``confirm=True``: butonul din Setări cu bifa, ``prune_runs.py --apply``).
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

ENV_VAR = "QUANT_RISK_RUNS_DIR"
KEEP_ENV = "QUANT_RISK_RUNS_KEEP"
#: Câte rulări păstrează arhiva implicit (~0,9 MB fiecare: ~180 MB).
DEFAULT_KEEP = 200
DEFAULT_DIR = Path("out") / "runs"
INDEX_NAME = "index.csv"
#: Fișierele fiecărei rulări (citite și de aplicație: copia unică a rulării, misiunea 18).
REPORT_FILE, PROMPT_FILE, ARGS_FILE = "report.html", "prompt.txt", "args.json"
INDEX_COLUMNS = ("timestamp", "symbol", "args_hash", "dir", "start_price", "entry_mode", "instrument", "n_paths",
                 "seed", "drift", "focus", "ev_eur", "ev_se_eur", "p_target_first", "threshold")


@dataclass(frozen=True)
class ArchivedRun:
    directory: Path
    args_hash: str
    index: Path


def runs_dir(explicit: Path | str | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    env = os.environ.get(ENV_VAR)
    return Path(env) if env else DEFAULT_DIR


def args_hash(args: Mapping[str, Any]) -> str:
    """SHA-1 (8 caractere) al argumentelor, în JSON cu chei sortate (valorile ne-JSON prin ``str``)."""
    text = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def _safe(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", symbol) or "simbol"


def display_report_file(code: str) -> str:
    """Numele copiei raportului cu sumele în moneda instrumentului (misiunea 27): ``report_USD.html``."""
    return f"report_{code}.html"


def archive_run(symbol: str, html_path: Path, prompt_path: Path, args: Mapping[str, Any],
                summary: Mapping[str, Any] | None = None, *, directory: Path | str | None = None,
                now: datetime | None = None, extra: Mapping[str, Path] | None = None) -> ArchivedRun:
    """Copiază raportul și promptul într-un director nou și adaugă rândul în index (creat la nevoie). ``extra`` =
    alte fișiere ale rulării, ``{nume în arhivă: sursă}`` (raportul în moneda instrumentului, misiunea 27)."""
    base = runs_dir(directory)
    base.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    h = args_hash(args)
    name = f"{stamp}_{_safe(symbol)}_{h}"
    target, k = base / name, 1
    while target.exists():  # aceeași secundă, aceleași argumente: sufix, nu suprascriere
        k += 1
        target = base / f"{name}_{k}"
    target.mkdir()
    shutil.copy2(html_path, target / REPORT_FILE)
    shutil.copy2(prompt_path, target / PROMPT_FILE)
    for name, source in (extra or {}).items():
        shutil.copy2(source, target / name)
    (target / ARGS_FILE).write_text(json.dumps(dict(args), indent=2, sort_keys=True, ensure_ascii=False,
                                                 default=str), encoding="utf-8")
    index = base / INDEX_NAME
    new = not index.exists()
    row = {"timestamp": stamp, "symbol": symbol, "args_hash": h, "dir": target.name}
    row.update({k: "" if v is None else v for k, v in (summary or {}).items() if k in INDEX_COLUMNS})
    with index.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=INDEX_COLUMNS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow({c: row.get(c, "") for c in INDEX_COLUMNS})
    return ArchivedRun(target, h, index)


def run_count(directory: Path | str | None = None) -> int:
    """Câte rulări sunt în index (0 fără index sau cu un index ilizibil)."""
    try:
        return len(read_index(directory))
    except (OSError, csv.Error, UnicodeDecodeError):
        return 0


def keep_limit(explicit: int | None = None) -> int:
    """Limita arhivei: argumentul, altfel ``QUANT_RISK_RUNS_KEEP``, altfel :data:`DEFAULT_KEEP` (cel puțin 1)."""
    if explicit is not None:
        return max(1, int(explicit))
    try:
        return max(1, int(os.environ.get(KEEP_ENV) or DEFAULT_KEEP))
    except ValueError:
        return DEFAULT_KEEP


@dataclass(frozen=True)
class ArchiveStatus:
    """Câte rulări are arhiva, limita și mărimea lor (MB)."""

    directory: Path
    count: int
    keep: int
    size_mb: float

    @property
    def over(self) -> int:
        return max(0, self.count - self.keep)


def run_dirs(directory: Path | str | None = None) -> list[Path]:
    """Directoarele rulărilor, de la cea mai veche (numele începe cu data și ora)."""
    base = runs_dir(directory)
    if not base.is_dir():
        return []
    return sorted(d for d in base.iterdir() if d.is_dir() and re.match(r"\d{8}_\d{6}_", d.name))


def archive_status(directory: Path | str | None = None, keep: int | None = None) -> ArchiveStatus:
    dirs = run_dirs(directory)
    size = sum(f.stat().st_size for d in dirs for f in d.iterdir() if f.is_file())
    return ArchiveStatus(runs_dir(directory), len(dirs), keep_limit(keep), size / 1_000_000)


def over_limit_message(directory: Path | str | None = None, keep: int | None = None) -> str | None:
    """Mesajul când arhiva depășește limita (nimic nu se șterge singur); ``None`` sub limită."""
    from i18n import hint, t

    status = archive_status(directory, keep)
    if not status.over:
        return None
    return t("run_archive.over_limit", count=status.count, keep=status.keep, size=status.size_mb, over=status.over,
             hint=hint("runs_prune"))


def prune_runs(directory: Path | str | None = None, keep: int | None = None, *, confirm: bool = False) -> list[Path]:
    """Rulările cele mai vechi peste limită. Fără ``confirm=True`` NU șterge nimic (doar le întoarce); cu el, le șterge
    și le scoate din ``index.csv``."""
    dirs = run_dirs(directory)
    victims = dirs[: max(0, len(dirs) - keep_limit(keep))]
    if not confirm or not victims:
        return victims
    for d in victims:
        shutil.rmtree(d)
    index = runs_dir(directory) / INDEX_NAME
    if index.exists():
        gone = {d.name for d in victims}
        rows = [r for r in read_index(directory) if r.get("dir") not in gone]
        with index.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=INDEX_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerows({c: r.get(c, "") for c in INDEX_COLUMNS} for r in rows)
    return victims


def read_index(directory: Path | str | None = None) -> list[dict[str, str]]:
    index = runs_dir(directory) / INDEX_NAME
    if not index.exists():
        return []
    with index.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
