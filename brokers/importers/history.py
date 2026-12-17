"""Istoricul tabelului de instrumente al unui broker, comun importatorilor.

Înainte ca un importator să suprascrie ``instruments.csv``, versiunea veche e copiată în
``<director>/history/instruments_YYYYMMDD_HHMM.csv`` (istoricul nu se șterge și nu se suprascrie niciodată), iar după
scriere ``<director>/CHANGELOG.md`` primește, primul, un paragraf cu ce s-a schimbat: instrumente adăugate și șterse,
swap-uri (long/short) sau markup (spread minim) schimbate cu peste :data:`CHANGE_THRESHOLD` relativ, instrumente
devenite „close only”.
"""

from __future__ import annotations

import datetime as dt
import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

from broker import InstrumentSpec, parse_instruments, read_instruments_csv
from i18n import t

HISTORY_DIR = "history"
CHANGELOG_FILE = "CHANGELOG.md"
#: Schimbarea relativă peste care un swap sau un markup e trecut în CHANGELOG.
CHANGE_THRESHOLD = 0.05
#: Câte simboluri se listează pe fiecare rând al CHANGELOG-ului (restul sunt numărate).
LIST_LIMIT = 40


def archive(path: Path, now: dt.datetime | None = None) -> Path | None:
    """Copiază ``path`` (tabelul sau profilul) în ``history/`` cu data și ora, păstrând extensia; nu suprascrie o copie
    existentă. ``None`` dacă fișierul nu există."""
    if not path.is_file():
        return None
    folder = path.parent / HISTORY_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stamp = (now or dt.datetime.now()).strftime("%Y%m%d_%H%M")
    target = folder / f"{path.stem}_{stamp}{path.suffix}"
    n = 1
    while target.exists():
        target = folder / f"{path.stem}_{stamp}_{n}{path.suffix}"
        n += 1
    shutil.copy2(path, target)
    return target


def read_specs(csv_path: Path) -> list[InstrumentSpec]:
    """Rândurile valide ale unui tabel existent (cele invalide nu intră în comparație); gol dacă lipsește."""
    if not csv_path.is_file():
        return []
    rows, columns = read_instruments_csv(csv_path)
    specs, _ = parse_instruments(rows, columns, str(csv_path))
    return specs


def relative_change(old: float | None, new: float | None) -> float:
    """|nou − vechi| / |vechi| (∞ dacă vechiul e 0 și noul nu; 0 dacă ambele lipsesc sau sunt egale)."""
    if old == new:
        return 0.0
    if old is None or new is None:
        return math.inf
    if old == 0:
        return math.inf
    return abs(new - old) / abs(old)


@dataclass
class TableChanges:
    """Ce s-a schimbat între două versiuni ale tabelului (cheia: simbol + tip)."""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    swap: list[str] = field(default_factory=list)
    markup: list[str] = field(default_factory=list)
    close_only: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.added or self.removed or self.swap or self.markup or self.close_only)


def _pct(x: float | None, digits: int = 5) -> str:
    return "—" if x is None else f"{x * 100:+.{digits}f}%"


def compare_tables(old: Iterable[InstrumentSpec], new: Iterable[InstrumentSpec],
                   threshold: float = CHANGE_THRESHOLD) -> TableChanges:
    before = {(s.symbol, s.kind): s for s in old}
    after = {(s.symbol, s.kind): s for s in new}
    out = TableChanges()
    out.added = sorted(f"{sym} ({kind})" for sym, kind in after.keys() - before.keys())
    out.removed = sorted(f"{sym} ({kind})" for sym, kind in before.keys() - after.keys())
    for key in sorted(before.keys() & after.keys()):
        a, b = before[key], after[key]
        label = f"{key[0]} ({key[1]})"
        moves = [t("history.compare_tables.pe_zi", side=side, x=_pct(x), y=_pct(y)) for side, x, y in
                 (("long", a.swap_long_daily_pct, b.swap_long_daily_pct),
                  ("short", a.swap_short_daily_pct, b.swap_short_daily_pct))
                 if relative_change(x, y) > threshold]
        if moves:
            out.swap.append(f"{label}: {', '.join(moves)}")
        if relative_change(a.spread_floor_pct, b.spread_floor_pct) > threshold:
            out.markup.append(f"{label}: {_pct(a.spread_floor_pct, 3)} → {_pct(b.spread_floor_pct, 3)}")
        if b.close_only is True and a.close_only is not True:
            out.close_only.append(label)
    return out


def _items(title: str, items: Sequence[str]) -> str:
    if not items:
        return t("history.items.niciunul", title=title)
    more = t("history.items.si_inca", p1=len(items) - LIST_LIMIT) if len(items) > LIST_LIMIT else ""
    shown = "; ".join(items[:LIST_LIMIT]) + more
    return f"- {title} ({len(items)}): {shown}"


def changelog_section(changes: TableChanges, source: str, archived: Path | None, total: int,
                      now: dt.datetime | None = None, threshold: float = CHANGE_THRESHOLD) -> str:
    when = (now or dt.datetime.now()).strftime("%d.%m.%Y %H:%M")
    lines = [f"## {when} — {source}", "",
             t("history.changelog_section.instrumente_in_tabelul", total=total)
             + (t("history.changelog_section.versiunea_anterioara", history_dir=HISTORY_DIR, name=archived.name)
                if archived else t("history.changelog_section.nu_exista_un"))]
    pct = f"{threshold * 100:.0f}%"
    lines += [_items(t("history.changelog_section.adaugate"), changes.added),
              _items(t("history.changelog_section.sterse"), changes.removed),
              _items(t("history.changelog_section.swap_long_sau", pct=pct), changes.swap),
              _items(t("history.changelog_section.markup_spread_minim", pct=pct), changes.markup),
              _items(t("history.changelog_section.devenite_close_only"), changes.close_only)]
    return "\n".join(lines) + "\n"


def write_changelog(folder: Path, section: str) -> Path:
    """Adaugă paragraful la începutul ``CHANGELOG.md`` (cel mai nou primul); fișierul se creează la nevoie."""
    path = folder / CHANGELOG_FILE
    title = t("history.write_changelog.changelog_tabelul_instru", name=folder.name)
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    body = old[len(title):] if old.startswith(title) else old
    path.write_text(title + section + ("\n" + body if body.strip() else ""), encoding="utf-8")
    return path


def record_import(csv_path: Path, new_specs: Sequence[InstrumentSpec], write: Callable[[], object], source: str,
                  now: dt.datetime | None = None) -> tuple[Path | None, Path, TableChanges]:
    """Pașii comuni ai importatorilor: citește tabelul vechi, îl arhivează, scrie tabelul nou (``write()``) și
    CHANGELOG-ul. Întoarce ``(copia veche, CHANGELOG.md, schimbările)``."""
    now = now or dt.datetime.now()
    old = read_specs(csv_path)
    archived = archive(csv_path, now)
    write()
    changes = compare_tables(old, new_specs)
    log = write_changelog(csv_path.parent, changelog_section(changes, source, archived, len(new_specs), now))
    return archived, log, changes


__all__ = ["CHANGELOG_FILE", "CHANGE_THRESHOLD", "HISTORY_DIR", "TableChanges", "archive", "changelog_section",
           "compare_tables", "read_specs", "record_import", "relative_change", "write_changelog"]
