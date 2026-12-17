"""store.py — lista de urmărire persistentă (SQLite din stdlib, implicit ``data/watchlist.sqlite``).

Tabele:

* ``items`` — un setup urmărit: simbol, tipul instrumentului (``cfd`` / ``shares`` / ``etf``), niveluri opționale
  (intrare / țintă / stop, validate cu :class:`sizing.TradeLevels`), teza, starea (``now`` = de analizat acum,
  ``watch`` = urmărit, ``archived``), datele și ultimele fișiere generate;
* ``runs`` — fiecare analiză rulată pentru un element: rapoartele, cifrele cheie (``summary_json``) și parametrii;
* ``settings`` — preferințele interfeței (cheie → JSON).

Schema e versionată cu ``PRAGMA user_version`` (migrări în tranzacție). Același setup activ (simbol, tip, niveluri)
nu poate exista de două ori (index unic parțial pe elementele nearhivate). Orice eroare SQLite devine
:class:`StoreError`, ca interfața să poată afișa un mesaj în loc să se oprească.
"""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from basis import ENTRY_MODES
from instrument import INSTRUMENT_KINDS, kind_label
from sizing import TradeLevels
from i18n import lazy_texts, t

DEFAULT_DB = Path("data/watchlist.sqlite")
STATUSES: tuple[str, ...] = ("now", "watch", "archived")
#: Versiunea 2 (misiunea 29): modul de intrare al elementului (``entry_mode``: ``market`` / ``limit``; NULL = salvat
#: înainte, fără mod ales — analiza aplică regula veche: piață dacă intrarea e la cel mult 1% de preț, altfel refuz).
SCHEMA_VERSION = 2

_MIGRATIONS: dict[int, str] = {
    1: """
    CREATE TABLE items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL,
        instrument_kind TEXT NOT NULL,
        entry REAL,
        target REAL,
        stop REAL,
        thesis TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL,
        dedup_key TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_analyzed_at TEXT,
        last_report_path TEXT,
        last_prompt_path TEXT
    );
    CREATE UNIQUE INDEX ux_items_active ON items(dedup_key) WHERE status != 'archived';
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
        ran_at TEXT NOT NULL,
        report_path TEXT,
        prompt_path TEXT,
        summary_json TEXT NOT NULL,
        params_json TEXT NOT NULL
    );
    CREATE INDEX ix_runs_item ON runs(item_id, ran_at);
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    2: """
    ALTER TABLE items ADD COLUMN entry_mode TEXT;
    """,
}


class StoreError(Exception):
    """Baza listei nu poate fi citită sau scrisă (fișier blocat, cale invalidă, bază coruptă)."""


class DuplicateItemError(StoreError):
    """Același setup (simbol, tip, niveluri) există deja printre elementele nearhivate."""


class ItemNotFoundError(StoreError):
    """Elementul cerut nu există."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _level(x: Any) -> float | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return float(x)


def _key_part(x: float | None) -> str:
    return "-" if x is None else repr(float(x))


def normalize_symbol(symbol: str) -> str:
    """Majuscule, fără spații; ``ValueError`` dacă e gol."""
    s = (symbol or "").strip().upper()
    if not s:
        raise ValueError(t("store.normalize_symbol.simbolul_nu_poate"))
    return s


def item_dedup_key(symbol: str, instrument_kind: str, entry: float | None, target: float | None,
                   stop: float | None) -> str:
    return "|".join([normalize_symbol(symbol), instrument_kind, _key_part(entry), _key_part(target), _key_part(stop)])


@dataclass(frozen=True)
class WatchItem:
    """Un element din listă (prețurile în moneda utilizatorului)."""

    id: int
    symbol: str
    instrument_kind: str
    entry: float | None
    target: float | None
    stop: float | None
    thesis: str
    status: str
    created_at: str
    updated_at: str
    last_analyzed_at: str | None = None
    last_report_path: str | None = None
    last_prompt_path: str | None = None
    #: Misiunea 29: ``market`` (intrarea = prețul pieței la analiză) / ``limit`` (ordin limită la ``entry``);
    #: ``None`` = element salvat înainte de versiunea 2 a bazei.
    entry_mode: str | None = None

    @property
    def levels(self) -> TradeLevels:
        return TradeLevels(self.entry, self.target, self.stop)

    @property
    def label(self) -> str:
        names = (("entry", self.entry), ("target", self.target), ("stop", self.stop))
        lv = [t("store.label.level", name=t("store.label.limit" if k == "entry" and self.entry_mode == "limit"
                                            else f"store.label.{k}"), value=v) for k, v in names if v is not None]
        if self.entry is None and self.entry_mode == "market":
            lv.insert(0, t("store.label.market"))
        text = " / ".join(lv)
        return f"#{self.id} {self.symbol} ({kind_label(self.instrument_kind)})" + (f" — {text}" if text else "")


@dataclass(frozen=True)
class RunRecord:
    """O analiză rulată pentru un element."""

    id: int
    item_id: int
    ran_at: str
    report_path: str | None
    prompt_path: str | None
    summary: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)


_ITEM_COLUMNS = ("id, symbol, instrument_kind, entry, target, stop, thesis, status, created_at, updated_at, "
                 "last_analyzed_at, last_report_path, last_prompt_path, entry_mode")


def _validate(symbol: str, instrument_kind: str, entry: float | None, target: float | None, stop: float | None,
              status: str, entry_mode: str | None = None) -> str:
    sym = normalize_symbol(symbol)
    if instrument_kind not in INSTRUMENT_KINDS:
        raise ValueError(t("store.validate.tip_de_instrument", instrument_kind=instrument_kind,
                           instrument_kinds=', '.join(INSTRUMENT_KINDS)))
    if status not in STATUSES:
        raise ValueError(t("store.validate.stare_necunoscuta_optiun", status=status, statuses=', '.join(STATUSES)))
    if entry_mode is not None and entry_mode not in ENTRY_MODES:
        raise ValueError(t("store.validate.entry_mode", mode=entry_mode, modes=", ".join(ENTRY_MODES)))
    if entry_mode == "limit" and entry is None:
        raise ValueError(t("store.validate.limit_needs_entry"))
    TradeLevels(entry, target, stop)  # ridică ValueError pentru niveluri imposibile (stop ≥ țintă etc.)
    return sym


class Store:
    """Acces la lista de urmărire. Fiecare operație își deschide conexiunea (sigur pentru reîncărcările Streamlit).

    Raises (toate metodele):
        StoreError: problemă de bază de date; ``ValueError`` pentru date invalide.
    """

    def __init__(self, path: Path | str = DEFAULT_DB) -> None:
        self.path = Path(path)

    # ------------------------------ conexiune ------------------------------ #
    def _connect(self) -> sqlite3.Connection:
        con: sqlite3.Connection | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(self.path, timeout=10)
            con.execute("PRAGMA foreign_keys = ON")
            self._migrate(con)
            return con
        except (sqlite3.Error, OSError, StoreError) as exc:
            if con is not None:  # altfel conexiunea trăiește cât excepția și blochează fișierul (Windows)
                con.close()
            if isinstance(exc, StoreError):
                raise
            raise StoreError(t("store.connect.nu_pot_deschide", path=self.path, exc=exc)) from exc

    @staticmethod
    def _migrate(con: sqlite3.Connection) -> None:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise StoreError(t("store.migrate.baza_are_versiunea", version=version, schema_version=SCHEMA_VERSION))
        for target in range(version + 1, SCHEMA_VERSION + 1):
            try:  # o migrare = o tranzacție (schema + versiunea), totul sau nimic
                con.executescript("BEGIN;" + _MIGRATIONS[target] + f"PRAGMA user_version = {target}; COMMIT;")
            except sqlite3.Error:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise

    def _run(self, fn):  # type: ignore[no-untyped-def]
        con = self._connect()
        try:
            with closing(con):
                with con:
                    return fn(con)
        except sqlite3.IntegrityError as exc:
            raise DuplicateItemError(t("store.run.acelasi_setup_simbol")) from exc
        except sqlite3.Error as exc:
            raise StoreError(t("store.run.eroare_in_baza", path=self.path, exc=exc)) from exc

    # ------------------------------ elemente ------------------------------ #
    def add_item(
        self,
        symbol: str,
        instrument_kind: str = "shares",
        entry: float | None = None,
        target: float | None = None,
        stop: float | None = None,
        thesis: str = "",
        status: str = "watch",
        entry_mode: str | None = None,
    ) -> WatchItem:
        """Adaugă un element (``entry_mode``: ``market`` / ``limit`` / ``None`` = fără mod ales).

        Raises:
            ValueError: simbol gol, tip/stare/mod necunoscute, niveluri imposibile, ordin limită fără intrare.
            DuplicateItemError: același setup există deja (nearhivat).
        """
        entry, target, stop = _level(entry), _level(target), _level(stop)
        sym = _validate(symbol, instrument_kind, entry, target, stop, status, entry_mode)
        now = _now()

        def op(con: sqlite3.Connection) -> int:
            cur = con.execute(
                """INSERT INTO items (symbol, instrument_kind, entry, target, stop, thesis, status, dedup_key,
                                      created_at, updated_at, entry_mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (sym, instrument_kind, entry, target, stop, (thesis or "").strip(), status,
                 item_dedup_key(sym, instrument_kind, entry, target, stop), now, now, entry_mode),
            )
            return int(cur.lastrowid)

        return self.get_item(self._run(op))

    def get_item(self, item_id: int) -> WatchItem:
        row = self._run(lambda con: con.execute(f"SELECT {_ITEM_COLUMNS} FROM items WHERE id = ?",
                                                (item_id,)).fetchone())
        if row is None:
            raise ItemNotFoundError(t("store.get_item.elementul_nu_exista", item_id=item_id))
        return WatchItem(*row)

    def list_items(self, statuses: Sequence[str] | None = None) -> list[WatchItem]:
        """Elementele cu stările date (``None`` = toate), ordonate: ``now``, ``watch``, ``archived``, apoi simbol."""
        where, params = "", []
        if statuses is not None:
            if not statuses:
                return []
            where = f" WHERE status IN ({','.join('?' * len(statuses))})"
            params = list(statuses)
        rows = self._run(lambda con: con.execute(
            f"""SELECT {_ITEM_COLUMNS} FROM items{where}
                ORDER BY CASE status WHEN 'now' THEN 0 WHEN 'watch' THEN 1 ELSE 2 END, symbol, id""", params,
        ).fetchall())
        return [WatchItem(*r) for r in rows]

    def update_item(self, item_id: int, **changes: Any) -> WatchItem:
        """Modifică simbolul, tipul, nivelurile, teza, starea sau modul de intrare; restul rămâne. Validează
        rezultatul. Misiunea 29: un ordin limită căruia i se șterge intrarea (tabelul listei) devine intrare la piață.

        Raises:
            ValueError / DuplicateItemError / ItemNotFoundError.
        """
        allowed = {"symbol", "instrument_kind", "entry", "target", "stop", "thesis", "status", "entry_mode"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(t("store.update_item.campuri_necunoscute", p1=', '.join(sorted(unknown))))
        cur = self.get_item(item_id)
        merged = {name: changes.get(name, getattr(cur, name)) for name in allowed}
        for name in ("entry", "target", "stop"):
            merged[name] = _level(merged[name])
        if merged["entry"] is None and merged["entry_mode"] == "limit" and "entry_mode" not in changes:
            merged["entry_mode"] = "market"
        merged["thesis"] = (merged["thesis"] or "").strip()
        merged["symbol"] = _validate(merged["symbol"], merged["instrument_kind"], merged["entry"], merged["target"],
                                     merged["stop"], merged["status"], merged["entry_mode"])
        key = item_dedup_key(merged["symbol"], merged["instrument_kind"], merged["entry"], merged["target"],
                             merged["stop"])

        def op(con: sqlite3.Connection) -> None:
            con.execute(
                """UPDATE items SET symbol=?, instrument_kind=?, entry=?, target=?, stop=?, thesis=?, status=?,
                       dedup_key=?, updated_at=?, entry_mode=? WHERE id=?""",
                (merged["symbol"], merged["instrument_kind"], merged["entry"], merged["target"], merged["stop"],
                 merged["thesis"], merged["status"], key, _now(), merged["entry_mode"], item_id),
            )

        self._run(op)
        return self.get_item(item_id)

    def set_status(self, item_id: int, status: str) -> WatchItem:
        return self.update_item(item_id, status=status)

    def delete_item(self, item_id: int) -> None:
        """Șterge elementul și rulările lui (ireversibil)."""
        self.get_item(item_id)
        self._run(lambda con: con.execute("DELETE FROM items WHERE id = ?", (item_id,)))

    # ------------------------------ rulări ------------------------------ #
    def record_run(
        self,
        item_id: int,
        report_path: str | Path | None,
        prompt_path: str | Path | None,
        summary: Mapping[str, Any],
        params: Mapping[str, Any],
        ran_at: str | None = None,
    ) -> RunRecord:
        """Salvează o rulare și actualizează „ultima analiză” a elementului, în aceeași tranzacție."""
        self.get_item(item_id)
        when = ran_at or _now()
        rp = None if report_path is None else str(report_path)
        pp = None if prompt_path is None else str(prompt_path)
        summary_json = json.dumps(dict(summary), ensure_ascii=False, default=str)
        params_json = json.dumps(dict(params), ensure_ascii=False, default=str)

        def op(con: sqlite3.Connection) -> int:
            cur = con.execute(
                "INSERT INTO runs (item_id, ran_at, report_path, prompt_path, summary_json, params_json) "
                "VALUES (?, ?, ?, ?, ?, ?)", (item_id, when, rp, pp, summary_json, params_json))
            con.execute("UPDATE items SET last_analyzed_at=?, last_report_path=?, last_prompt_path=? WHERE id=?",
                        (when, rp, pp, item_id))
            return int(cur.lastrowid)

        run_id = self._run(op)
        return RunRecord(run_id, item_id, when, rp, pp, json.loads(summary_json), json.loads(params_json))

    def count_runs(self) -> int:
        """Câte analize au fost salvate (toate elementele)."""
        with self._connect() as con:
            return int(con.execute("SELECT COUNT(*) FROM runs").fetchone()[0])

    def list_runs(self, item_id: int) -> list[RunRecord]:
        rows = self._run(lambda con: con.execute(
            "SELECT id, item_id, ran_at, report_path, prompt_path, summary_json, params_json FROM runs "
            "WHERE item_id = ? ORDER BY ran_at, id", (item_id,)).fetchall())
        return [RunRecord(r[0], r[1], r[2], r[3], r[4], json.loads(r[5]), json.loads(r[6])) for r in rows]

    # ------------------------------ setări ------------------------------ #
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self._run(lambda con: con.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone())
        return default if row is None else json.loads(row[0])

    def set_setting(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        self._run(lambda con: con.execute(
            "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
            (key, payload, _now())))


def status_labels() -> dict:
    """STATUS_LABELS (în limba curentă)."""
    return {
        'now': t("store.status_labels.now"),
        'watch': t("store.status_labels.watch"),
        'archived': t("store.status_labels.archived"),
    }


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "STATUS_LABELS": status_labels,
})
