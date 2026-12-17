"""Paza folderului real de date în teste (misiunea 8.1).

Testele nu au voie să scrie în ``data/`` al proiectului (cache-ul descărcat, lista, jurnalul, limba aleasă).
``conftest._guard_real_data`` (autouse) mută folderul de date al testului într-un director temporar
(``QUANT_RISK_DATA_DIR``, din care derivă și cache-ul și jurnalul implicite) și, după fiecare test, compară ``data/`` cu
starea de dinainte: un fișier nou, modificat sau șters face testul să cadă, cu lista fișierelor.
"""

from __future__ import annotations

from pathlib import Path

import pytest

#: Folderul real de date al proiectului (cel pe care testele nu au voie să-l atingă).
REAL_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
#: Câte fișiere se listează în mesajul de eșec.
SHOWN = 10

Snapshot = dict[str, tuple[int, int]]


def snapshot(folder: Path) -> Snapshot:
    """Fiecare fișier din ``folder`` (recursiv) → (mărime, mtime în ns); un folder inexistent = gol."""
    if not folder.is_dir():
        return {}
    out: Snapshot = {}
    for path in folder.rglob("*"):
        if path.is_file():
            st = path.stat()
            out[path.relative_to(folder).as_posix()] = (st.st_size, st.st_mtime_ns)
    return out


def changes(before: Snapshot, after: Snapshot) -> list[str]:
    """Fișierele apărute, modificate sau dispărute între două instantanee, sortate."""
    new = [f"nou: {k}" for k in sorted(set(after) - set(before))]
    changed = [f"modificat: {k}" for k in sorted(set(before) & set(after)) if before[k] != after[k]]
    gone = [f"șters: {k}" for k in sorted(set(before) - set(after))]
    return new + changed + gone


def check_unchanged(folder: Path, before: Snapshot) -> None:
    """Testul cade dacă ``folder`` s-a schimbat față de ``before``."""
    diff = changes(before, snapshot(folder))
    if diff:
        more = f" (+{len(diff) - SHOWN})" if len(diff) > SHOWN else ""
        pytest.fail(f"testul a scris în folderul real de date {folder}: {'; '.join(diff[:SHOWN])}{more}. "
                    "Dă-i un director temporar (tmp_path, --cache-dir, --journal-db).", pytrace=False)
