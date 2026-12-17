"""journal.py — jurnal local al analizelor și evaluarea calibrării probabilităților simulate.

Fiecare analiză (``analyze.py`` implicit, ``scan.py --journal``) salvează în SQLite (stdlib) ce a prezis
fiecare model pe fiecare orizont: percentile, 19 cuantile ale randamentului final (5%, 10%, …, 95%),
P(pierdere), P(țintă), P(stop), P(țintă înainte de stop). După ce orizontul trece, ``evaluate`` compară
predicțiile cu prețurile realizate:

* PIT (probability integral transform) = în ce cuantilă a distribuției simulate a căzut randamentul realizat.
  Un model calibrat dă PIT uniform: media ~0,5, P5–P95 conține realizatul ~90% din timp, P25–P75 ~50%.
* Calibrarea P(pierdere) pe coșuri de probabilitate prezisă și, pentru țintă/stop, prezis vs realizat.

Fără look-ahead: pentru o analiză cu data ``as_of`` și un orizont de ``steps`` bare se folosesc DOAR
închiderile de la poziția lui ``as_of`` până la ``as_of + steps`` (aceeași definiție ca în simulare).
Prețurile ajustate (``Adj Close``) se recalculează retroactiv după dividende/splituri, deci evaluarea
lucrează cu rapoarte pe seria curentă (preț / preț la ``as_of``), iar ținta/stopul ca rapoarte față de
prețul de start salvat — ambele invariante la rescalare.

Exemple (PowerShell)::

    python journal.py list
    python journal.py evaluate
    python journal.py evaluate --html --open
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import webbrowser
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from console import ensure_utf8_stdio
from data_manager import DataManager, DataManagerError
from report_builder import CSS, GRID, INK, MODEL_COLORS, MUTED, _img, _pct, _png, _style
from risk_engine import RiskEngineError, RiskReport, extract_close
from simulation import MODEL_ORDER, MODEL_VERSION, SimulationReport
from sizing import TradeLevels
import simulation
import disclaimer
import datahome
import i18n
from i18n import lazy_texts, num, t as _t

logger = logging.getLogger(__name__)

def default_db() -> Path:
    """Jurnalul implicit: ``<folderul de date>/journal.sqlite`` (``datahome.journal_db``; implicit ``data/journal.sqlite``)."""
    return datahome.journal_db()
#: Cuantilele salvate per model/orizont, din care se interpolează PIT-ul.
QUANTILE_LEVELS: tuple[float, ...] = tuple(round(0.05 * k, 2) for k in range(1, 20))
#: Sub acest număr de evaluări într-o celulă nu afișăm procente (ar fi înșelătoare).
MIN_N = 30
#: Pragurile interpretării acoperirii P5–P95 (sub / peste = cozi subestimate / supraestimate).
COVERAGE_LOW, COVERAGE_HIGH = 0.85, 0.95
#: Abaterea PIT-ului mediu de la 0,5 peste care spunem că realizatul a fost sistematic peste/sub mediana simulată.
PIT_BIAS = 0.05
#: Coșurile de probabilitate prezisă pentru calibrarea P(pierdere).
LOSS_BINS: tuple[tuple[float, float], ...] = ((0.40, 0.50), (0.50, 0.60), (0.60, 0.70))

SCHEMA = """
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL,
    as_of TEXT NOT NULL,
    start_price REAL NOT NULL,
    entry REAL,
    target REAL,
    stop REAL,
    seed INTEGER,
    drift_mode TEXT NOT NULL,
    calibration_years REAL NOT NULL,
    periods_per_year INTEGER NOT NULL,
    interval TEXT NOT NULL,
    model_version TEXT NOT NULL,
    risk_start TEXT,
    risk_end TEXT,
    risk_vol REAL,
    config_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'analyze',
    instrument_kind TEXT
);
CREATE TABLE IF NOT EXISTS predictions (
    analysis_id INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    horizon TEXT NOT NULL,
    years REAL NOT NULL,
    steps INTEGER NOT NULL,
    p5 REAL, p25 REAL, p50 REAL, p75 REAL, p95 REAL,
    prob_loss REAL NOT NULL,
    prob_target REAL,
    prob_stop REAL,
    prob_target_first REAL,
    quantiles_json TEXT NOT NULL,
    PRIMARY KEY (analysis_id, model, horizon)
);
CREATE INDEX IF NOT EXISTS ix_analyses_symbol ON analyses(symbol, as_of);
"""


#: Versiunea schemei (``PRAGMA user_version``). 1 = coloanele ``source`` și ``instrument_kind`` + cheia cu sursa.
SCHEMA_VERSION = 1
#: Sursele „reale” (analize făcute de utilizator); ``backtest`` e separat ca să nu se amestece.
BACKTEST_SOURCE = "backtest"
SOURCE_FILTERS: dict[str, tuple[str, ...] | None] = {"real": None, "backtest": (BACKTEST_SOURCE,), "all": None}


class JournalError(Exception):
    """Jurnalul nu poate fi citit sau scris (fișier blocat, cale invalidă, bază coruptă)."""


def _connect(db: Path | str) -> sqlite3.Connection:
    path = Path(db)
    con: sqlite3.Connection | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path, timeout=10)  # timeout: scan --workers scrie din mai multe fire
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(SCHEMA)
        _migrate(con)
        return con
    except (sqlite3.Error, OSError) as exc:
        if con is not None:  # altfel conexiunea trăiește cât excepția și blochează fișierul (Windows)
            con.close()
        raise JournalError(_t("journal.connect.nu_pot_deschide", path=path, exc=exc)) from exc


def _migrate(con: sqlite3.Connection) -> None:
    """Aduce un jurnal mai vechi la :data:`SCHEMA_VERSION` (idempotent, într-o tranzacție).

    Versiunea 0 nu avea ``source``/``instrument_kind``: sursa era doar în ``config_json``, iar cheia de unicitate nu
    conținea sursa. După migrare cheia începe cu sursa, ca un backtest să nu suprascrie o analiză reală.
    """
    columns = {row[1] for row in con.execute("PRAGMA table_info(analyses)")}
    with con:
        if "source" not in columns:
            con.execute("ALTER TABLE analyses ADD COLUMN source TEXT NOT NULL DEFAULT 'analyze'")
            con.execute("UPDATE analyses SET source = COALESCE(json_extract(config_json, '$.source'), 'analyze')")
            con.execute("UPDATE analyses SET dedup_key = source || '|' || dedup_key")
        if "instrument_kind" not in columns:
            con.execute("ALTER TABLE analyses ADD COLUMN instrument_kind TEXT")
            con.execute("UPDATE analyses SET instrument_kind = json_extract(config_json, '$.instrument_kind')")
        con.execute("CREATE INDEX IF NOT EXISTS ix_analyses_source ON analyses(source, symbol)")
        if con.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _level_key(x: float | None) -> str:
    return "-" if x is None else repr(float(x))


def dedup_key(
    symbol: str, as_of: str, drift_mode: str, calibration_years: float, levels: TradeLevels, source: str = "analyze"
) -> str:
    """Cheia de unicitate: aceeași combinație (sursă, simbol, as_of, derivă, calibrare, niveluri) se suprascrie.

    Sursa face parte din cheie: un backtest (``source="backtest"``) nu poate înlocui o analiză reală.
    """
    return "|".join(
        [source, symbol.strip().upper(), as_of, drift_mode, f"{calibration_years:g}",
         _level_key(levels.entry), _level_key(levels.target), _level_key(levels.stop)]
    )


def _date(ts: Any) -> str:
    t = pd.Timestamp(ts)
    return f"{(t.tz_localize(None) if t.tzinfo else t):%Y-%m-%d}"


def record_analysis(
    db: Path | str,
    symbol: str,
    sim_report: SimulationReport,
    risk_report: RiskReport | None,
    levels: TradeLevels | None,
    config_info: Mapping[str, Any] | None = None,
) -> int:
    """Salvează analiza și predicțiile fiecărui model pe fiecare orizont; întoarce id-ul analizei.

    ``config_info`` (ex. ``{"source": "analyze", "interval": "1d", "instrument_kind": "shares"}``) se păstrează ca
    JSON, împreună cu restul configurației simulării; ``source`` (implicit ``analyze``; ``backtest`` pentru
    ``backtest.py``) și ``instrument_kind`` au și coloane proprii. O analiză cu aceeași :func:`dedup_key` e înlocuită.

    Raises:
        JournalError: baza nu poate fi scrisă.
    """
    cfg = sim_report.config
    levels = levels if levels is not None else sim_report.levels
    info = dict(config_info or {})
    as_of = _date(sim_report.as_of)
    source = str(info.get("source") or "analyze")
    instrument_kind = info.get("instrument_kind")
    key = dedup_key(symbol, as_of, cfg.drift_mode, cfg.calibration_years, levels, source)
    config_json = json.dumps(
        {**info, "n_paths": cfg.n_paths, "models": list(sim_report.models), "horizons": dict(cfg.horizons),
         "risk_free_rate": cfg.risk_free_rate, "confidence": cfg.confidence, "block_length": cfg.block_length,
         "levels_mode": cfg.levels_mode,
         "skipped_models": sim_report.skipped},
        ensure_ascii=False,
    )
    predictions = []
    for name, model in sim_report.models.items():
        for label, h in model.horizons.items():
            pct = {p: h.percentiles.get(p) for p in (5, 25, 50, 75, 95)}
            quantiles = np.quantile(h.returns, QUANTILE_LEVELS).tolist()
            predictions.append((
                name, label, h.years, h.steps, pct[5], pct[25], pct[50], pct[75], pct[95],
                h.prob_loss, h.prob_hit_target, h.prob_hit_stop, h.prob_target_first, json.dumps(quantiles),
            ))
    con = _connect(db)
    try:
        with con:  # tranzacție: ștergerea dublurii + inserarea sunt atomice
            con.execute("DELETE FROM analyses WHERE dedup_key = ?", (key,))
            cur = con.execute(
                """INSERT INTO analyses (dedup_key, symbol, as_of, start_price, entry, target, stop, seed, drift_mode,
                       calibration_years, periods_per_year, interval, model_version, risk_start, risk_end, risk_vol,
                       config_json, created_at, source, instrument_kind)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    key, symbol.strip(), as_of, sim_report.spot, levels.entry, levels.target, levels.stop, cfg.seed,
                    cfg.drift_mode, cfg.calibration_years, cfg.periods_per_year, str(info.get("interval", "1d")),
                    MODEL_VERSION,
                    _date(risk_report.start) if risk_report else None,
                    _date(risk_report.end) if risk_report else None,
                    risk_report.annualized_vol if risk_report else None,
                    config_json, datetime.now(timezone.utc).isoformat(timespec="seconds"), source,
                    None if instrument_kind is None else str(instrument_kind),
                ),
            )
            analysis_id = int(cur.lastrowid)
            con.executemany(
                """INSERT INTO predictions (analysis_id, model, horizon, years, steps, p5, p25, p50, p75, p95,
                       prob_loss, prob_target, prob_stop, prob_target_first, quantiles_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(analysis_id, *row) for row in predictions],
            )
        return analysis_id
    except sqlite3.Error as exc:
        raise JournalError(_t("journal.record_analysis.nu_pot_scrie", db=db, exc=exc)) from exc
    finally:
        con.close()


def try_record(
    db: Path | str,
    symbol: str,
    sim_report: SimulationReport,
    risk_report: RiskReport | None,
    levels: TradeLevels | None,
    config_info: Mapping[str, Any] | None = None,
) -> str | None:
    """Ca :func:`record_analysis`, dar un eșec întoarce un avertisment în loc să oprească analiza."""
    try:
        record_analysis(db, symbol, sim_report, risk_report, levels, config_info)
        return None
    except JournalError as exc:
        logger.warning("%s", exc)
        return _t("journal.try_record.analiza_nu_a", exc=exc)


# --------------------------------------------------------------------------- #
# Citire
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class StoredPrediction:
    model: str
    horizon: str
    years: float
    steps: int
    prob_loss: float
    prob_target: float | None
    prob_stop: float | None
    prob_target_first: float | None
    quantiles: tuple[float, ...]


@dataclass(frozen=True)
class StoredAnalysis:
    id: int
    symbol: str
    as_of: pd.Timestamp
    start_price: float
    target: float | None
    stop: float | None
    interval: str
    model_version: str
    drift_mode: str
    predictions: tuple[StoredPrediction, ...]
    source: str = "analyze"
    instrument_kind: str | None = None
    calibration_years: float | None = None
    risk_free_rate: float | None = None
    levels_mode: str = "close"  # „intraday” = P(țintă)/P(stop) cu atingeri între închideri


@dataclass(frozen=True)
class AnalysisFilter:
    """Ce analize se citesc. ``sources=None`` cu ``exclude_backtest=True`` = analizele reale (implicit).

    Attributes:
        sources: Doar aceste surse (ex. ``("backtest",)``); ``None`` = toate.
        exclude_backtest: Exclude sursa ``backtest`` (ignorat dacă ``sources`` e dat).
        symbols: Doar aceste simboluri (insensibil la majuscule); ``None`` = toate.
        drift_mode / calibration_years: Doar această configurație a simulării; ``None`` = oricare.
    """

    sources: tuple[str, ...] | None = None
    exclude_backtest: bool = True
    symbols: tuple[str, ...] | None = None
    drift_mode: str | None = None
    calibration_years: float | None = None

    @classmethod
    def for_label(cls, label: str, **kw: Any) -> AnalysisFilter:
        """``real`` (fără backtest), ``backtest`` sau ``all``."""
        if label not in SOURCE_FILTERS:
            raise ValueError(_t("journal.for_label.sursa_necunoscuta_optiun", label=label,
                                source_filters=', '.join(SOURCE_FILTERS)))
        return cls(sources=SOURCE_FILTERS[label], exclude_backtest=label == "real", **kw)

    def sql(self) -> tuple[str, list[Any]]:
        where, params = [], []
        if self.sources is not None:
            where.append(f"source IN ({','.join('?' * len(self.sources))})")
            params += list(self.sources)
        elif self.exclude_backtest:
            where.append("source != ?")
            params.append(BACKTEST_SOURCE)
        if self.symbols is not None:
            where.append(f"UPPER(symbol) IN ({','.join('?' * len(self.symbols))})")
            params += [s.strip().upper() for s in self.symbols]
        if self.drift_mode is not None:
            where.append("drift_mode = ?")
            params.append(self.drift_mode)
        if self.calibration_years is not None:
            where.append("ABS(calibration_years - ?) < 1e-9")
            params.append(float(self.calibration_years))
        return (" WHERE " + " AND ".join(where)) if where else "", params


def load_analyses(db: Path | str, filt: AnalysisFilter | None = None) -> list[StoredAnalysis]:
    """Analizele din jurnal care trec de ``filt`` (implicit: cele reale, fără backtest), cu predicțiile lor,
    ordonate după simbol și dată.

    Raises:
        JournalError: baza nu există sau nu poate fi citită.
    """
    if not Path(db).is_file():
        raise JournalError(_t("journal.load_analyses.jurnalul_nu_exista", db=db))
    con = _connect(db)
    try:
        with closing(con):
            where, params = (filt or AnalysisFilter()).sql()
            rows = con.execute(
                f"""SELECT id, symbol, as_of, start_price, target, stop, interval, model_version, drift_mode, source,
                           instrument_kind, calibration_years, json_extract(config_json, '$.risk_free_rate'),
                           COALESCE(json_extract(config_json, '$.levels_mode'), 'close')
                    FROM analyses{where} ORDER BY symbol, as_of, id""",
                params,
            ).fetchall()
            preds: dict[int, list[StoredPrediction]] = defaultdict(list)
            for row in con.execute(
                f"""SELECT analysis_id, model, horizon, years, steps, prob_loss, prob_target, prob_stop,
                           prob_target_first, quantiles_json FROM predictions
                    WHERE analysis_id IN (SELECT id FROM analyses{where}) ORDER BY analysis_id, years, model""",
                params,
            ):
                preds[row[0]].append(StoredPrediction(*row[1:9], tuple(json.loads(row[9]))))
            return [
                StoredAnalysis(r[0], r[1], pd.Timestamp(r[2]), r[3], r[4], r[5], r[6], r[7], r[8], tuple(preds[r[0]]),
                               r[9], r[10], r[11], r[12], r[13])
                for r in rows
            ]
    except sqlite3.Error as exc:
        raise JournalError(_t("journal.load_analyses.nu_pot_citi", db=db, exc=exc)) from exc


# --------------------------------------------------------------------------- #
# Evaluare
# --------------------------------------------------------------------------- #
def pit(realized: float, quantiles: Sequence[float]) -> float:
    """Poziția randamentului realizat în distribuția simulată (0–1), interpolată liniar între cuantile.

    Sub P5 / peste P95 nu știm forma cozii (doar 19 cuantile salvate): întoarcem mijlocul cozii,
    0,025 / 0,975.
    """
    q = np.maximum.accumulate(np.asarray(quantiles, dtype=float))  # protecție la cuantile egale/neordonate
    if realized < q[0]:
        return QUANTILE_LEVELS[0] / 2
    if realized > q[-1]:
        return 1 - (1 - QUANTILE_LEVELS[-1]) / 2
    return float(np.interp(realized, q, QUANTILE_LEVELS))


@dataclass(frozen=True)
class WindowOutcome:
    """Ce s-a întâmplat după ``as_of`` pe ``steps`` bare (doar închideri)."""

    realized_return: float
    end_date: pd.Timestamp
    hit_target: bool | None
    hit_stop: bool | None
    first: str | None  # "target" / "stop" / "none"; None dacă lipsește un nivel


@dataclass(frozen=True)
class Pending:
    due: pd.Timestamp  # estimare calendaristică (orizontul real este în bare)


@dataclass(frozen=True)
class NotEvaluated:
    reason: str


def evaluate_window(
    close: pd.Series,
    as_of: pd.Timestamp,
    steps: int,
    years: float,
    target_ratio: float | None = None,
    stop_ratio: float | None = None,
) -> WindowOutcome | Pending | NotEvaluated:
    """Rezultatul realizat al unei predicții. Folosește NUMAI ``close[poz(as_of) : poz(as_of) + steps]``.

    ``target_ratio`` / ``stop_ratio`` sunt nivelurile împărțite la prețul de start al analizei.
    """
    dates = pd.DatetimeIndex(close.index)
    if dates.tz is not None:
        dates = dates.tz_localize(None)
    dates = dates.normalize()
    pos = np.flatnonzero(dates == pd.Timestamp(as_of).normalize())
    if pos.size == 0:
        return NotEvaluated(_t("journal.evaluate_window.data_analizei_lipseste", as_of=as_of))
    start = int(pos[0])
    end = start + steps
    if end >= len(close):
        return Pending(pd.Timestamp(as_of) + pd.Timedelta(days=round(years * 365.25)))
    window = close.iloc[start: end + 1].to_numpy(dtype=float)
    if not np.isfinite(window).all() or (window <= 0).any():
        return NotEvaluated(_t("journal.evaluate_window.preturi_lipsa_sau"))
    span = (dates[end] - dates[start]).days
    if span > years * 365.25 * 1.25 + 20:
        return NotEvaluated(_t("journal.evaluate_window.lipsesc_date_in", span=span, steps=steps))
    path = window[1:] / window[0]

    def first_index(mask: np.ndarray) -> int | None:
        hits = np.flatnonzero(mask)
        return int(hits[0]) if hits.size else None

    t_idx = first_index(path >= target_ratio) if target_ratio is not None else None
    s_idx = first_index(path <= stop_ratio) if stop_ratio is not None else None
    first: str | None = None
    if target_ratio is not None and stop_ratio is not None:
        if t_idx is None and s_idx is None:
            first = "none"
        elif s_idx is None or (t_idx is not None and t_idx < s_idx):
            first = "target"
        else:
            first = "stop"
    return WindowOutcome(
        realized_return=float(path[-1] - 1),
        end_date=dates[end],
        hit_target=None if target_ratio is None else t_idx is not None,
        hit_stop=None if stop_ratio is None else s_idx is not None,
        first=first,
    )


@dataclass(frozen=True)
class EvaluatedPrediction:
    analysis_id: int
    symbol: str
    as_of: pd.Timestamp
    end_date: pd.Timestamp
    model_version: str
    model: str
    horizon: str
    years: float
    realized_return: float
    pit: float
    in_90: bool
    in_50: bool
    prob_loss: float
    prob_target: float | None
    prob_stop: float | None
    prob_target_first: float | None
    hit_target: bool | None
    hit_stop: bool | None
    first: str | None
    above_95: bool = False  # realizatul peste P95 simulat
    below_5: bool = False  # realizatul sub P5 simulat
    drift_mode: str = "zero"
    predicted_median: float = float("nan")  # P50 simulat al randamentului final
    risk_free_rate: float | None = None


@dataclass(frozen=True)
class SkippedEvaluation:
    symbol: str
    as_of: pd.Timestamp
    horizon: str | None  # None = toată analiza
    reason: str


@dataclass(frozen=True)
class Rate:
    """Prezis (medie) vs realizat (frecvență) pe ``n`` observații."""

    n: int
    predicted: float
    realized: float


@dataclass(frozen=True)
class CellStats:
    """Agregatul unei celule (versiune model, model, orizont)."""

    model_version: str
    model: str
    horizon: str
    years: float
    n: int
    coverage_90: float
    coverage_50: float
    mean_pit: float
    loss_bins: tuple[tuple[tuple[float, float], Rate], ...]
    loss_all: Rate
    target: Rate | None
    stop: Rate | None
    target_first: Rate | None
    above_95: float | None = None  # frecvența realizatului peste P95 (ideal ~5%)
    below_5: float | None = None  # frecvența realizatului sub P5 (ideal ~5%)
    drift_mode: str | None = None  # setat doar când evaluarea conține mai multe derive (altfel ar fi amestecate)


@dataclass
class EvaluationReport:
    db: str
    n_analyses: int
    n_symbols: int
    evaluated: list[EvaluatedPrediction]
    cells: list[CellStats]
    pending: list[tuple[StoredAnalysis, str, pd.Timestamp]]
    skipped: list[SkippedEvaluation]
    overlapping: int
    min_n: int = MIN_N
    generated_at: datetime = field(default_factory=datetime.now)
    source_label: str = ""  # gol = analizele reale (textul în limba curentă, la afișare)


def _rate(pairs: Iterable[tuple[float | None, bool | None]]) -> Rate | None:
    vals = [(p, bool(o)) for p, o in pairs if p is not None and o is not None]
    if not vals:
        return None
    return Rate(len(vals), float(np.mean([p for p, _ in vals])), float(np.mean([o for _, o in vals])))


#: Ordinea derivelor în rapoarte: de la ipoteza cea mai prudentă (preț mediu constant) la cea mai optimistă de obicei.
DRIFT_ORDER: tuple[str, ...] = ("zero", "risk_free", "historical")


def drifts_in(evaluated: Sequence[EvaluatedPrediction]) -> list[str]:
    """Derivele prezente, în ordinea :data:`DRIFT_ORDER` (apoi orice altă valoare, alfabetic)."""
    present = {e.drift_mode for e in evaluated}
    return [d for d in DRIFT_ORDER if d in present] + sorted(present - set(DRIFT_ORDER))


def aggregate(evaluated: Sequence[EvaluatedPrediction]) -> list[CellStats]:
    """Agregă pe (versiune model, model, orizont), în ordinea modelelor și a orizonturilor.

    Dacă evaluările vin din mai multe derive (ex. backtestul comparativ), deriva intră în cheie: predicțiile cu
    derive diferite nu se amestecă niciodată în aceeași celulă.
    """
    drifts = drifts_in(evaluated)
    multi = len(drifts) > 1
    groups: dict[tuple[str, str, str, str], list[EvaluatedPrediction]] = defaultdict(list)
    for e in evaluated:
        groups[(e.model_version, e.drift_mode if multi else "", e.model, e.horizon)].append(e)
    order = {m: i for i, m in enumerate(MODEL_ORDER)}
    d_order = {d: i for i, d in enumerate(drifts)}
    cells = []
    for (version, drift, model, horizon), es in sorted(
        groups.items(), key=lambda kv: (kv[0][0], d_order.get(kv[0][1], -1), order.get(kv[0][2], 99), kv[1][0].years)
    ):
        bins = []
        for lo, hi in LOSS_BINS:
            r = _rate((e.prob_loss, e.realized_return < 0) for e in es if lo <= e.prob_loss < hi)
            bins.append(((lo, hi), r or Rate(0, float("nan"), float("nan"))))
        cells.append(CellStats(
            model_version=version, model=model, horizon=horizon, years=es[0].years, n=len(es),
            coverage_90=float(np.mean([e.in_90 for e in es])),
            above_95=float(np.mean([e.above_95 for e in es])),
            below_5=float(np.mean([e.below_5 for e in es])),
            coverage_50=float(np.mean([e.in_50 for e in es])),
            mean_pit=float(np.mean([e.pit for e in es])),
            loss_bins=tuple(bins),
            loss_all=_rate((e.prob_loss, e.realized_return < 0) for e in es),  # type: ignore[arg-type]
            target=_rate((e.prob_target, e.hit_target) for e in es),
            stop=_rate((e.prob_stop, e.hit_stop) for e in es),
            target_first=_rate((e.prob_target_first, None if e.first is None else e.first == "target") for e in es),
            drift_mode=drift or None,
        ))
    return cells


def _count_overlapping(evaluated: Sequence[EvaluatedPrediction]) -> int:
    """Câte evaluări au fereastra suprapusă cu a altei evaluări (același simbol, model, orizont)."""
    groups: dict[tuple[str, str, str], list[EvaluatedPrediction]] = defaultdict(list)
    for e in evaluated:
        groups[(e.symbol.upper(), e.model, e.horizon)].append(e)
    overlapping = 0
    for es in groups.values():
        es = sorted(es, key=lambda e: e.as_of)
        for i, e in enumerate(es):
            if any(o is not e and o.as_of < e.end_date and e.as_of < o.end_date for o in es):
                overlapping += 1
    return overlapping


def REAL_LABEL() -> str:  # noqa: N802 - folosit ca o constantă
    """Descrierea setului implicit (analizele reale), în limba curentă."""
    return _t("journal.source_real")


def evaluate(
    db: Path | str,
    manager_for: Callable[[str], DataManager],
    *,
    min_n: int = MIN_N,
    filt: AnalysisFilter | None = None,
    source_label: str | None = None,
) -> EvaluationReport:
    """Evaluează predicțiile cu orizontul trecut.

    Args:
        db: Fișierul jurnalului.
        manager_for: ``interval -> DataManager`` (cache Parquet / yfinance; în teste, provider fals).
        min_n: Sub atâtea evaluări într-o celulă, raportul spune „date insuficiente”.
        filt: Ce analize se evaluează (implicit: cele reale, fără backtest).
        source_label: Descrierea setului evaluat, pentru raport.

    Raises:
        JournalError: jurnalul nu poate fi citit.
    """
    analyses = load_analyses(db, filt)
    closes: dict[tuple[str, str], pd.Series | str] = {}
    evaluated: list[EvaluatedPrediction] = []
    pending: list[tuple[StoredAnalysis, str, pd.Timestamp]] = []
    skipped: list[SkippedEvaluation] = []
    for a in analyses:
        key = (a.symbol, a.interval)
        if key not in closes:
            try:
                closes[key] = extract_close(manager_for(a.interval).load(a.symbol).frame)
            except (DataManagerError, RiskEngineError, ValueError) as exc:
                closes[key] = _t("journal.evaluate.datele_nu_pot", exc=exc)
        close = closes[key]
        if isinstance(close, str):
            skipped.append(SkippedEvaluation(a.symbol, a.as_of, None, close))
            continue
        t_ratio = None if a.target is None else a.target / a.start_price
        s_ratio = None if a.stop is None else a.stop / a.start_price
        outcomes: dict[tuple[int, float], WindowOutcome | Pending | NotEvaluated] = {}
        for p in a.predictions:
            k = (p.steps, p.years)
            if k not in outcomes:
                outcomes[k] = evaluate_window(close, a.as_of, p.steps, p.years, t_ratio, s_ratio)
            out = outcomes[k]
            if isinstance(out, Pending):
                if p.model == a.predictions[0].model:  # o dată per orizont, nu per model
                    pending.append((a, p.horizon, out.due))
                continue
            if isinstance(out, NotEvaluated):
                if p.model == a.predictions[0].model:
                    skipped.append(SkippedEvaluation(a.symbol, a.as_of, p.horizon, out.reason))
                continue
            q = p.quantiles
            r = out.realized_return
            evaluated.append(EvaluatedPrediction(
                analysis_id=a.id, symbol=a.symbol, as_of=a.as_of, end_date=out.end_date,
                model_version=a.model_version, model=p.model, horizon=p.horizon, years=p.years,
                realized_return=r, pit=pit(r, q),
                in_90=q[0] <= r <= q[-1],  # P5–P95
                in_50=q[QUANTILE_LEVELS.index(0.25)] <= r <= q[QUANTILE_LEVELS.index(0.75)],
                prob_loss=p.prob_loss,
                # evaluarea țintei/stopului e pe închideri: predicțiile intraday nu se compară cu ea (alt eveniment)
                prob_target=p.prob_target if a.levels_mode == "close" else None,
                prob_stop=p.prob_stop if a.levels_mode == "close" else None,
                prob_target_first=p.prob_target_first if a.levels_mode == "close" else None,
                hit_target=out.hit_target, hit_stop=out.hit_stop,
                first=out.first, above_95=r > q[-1], below_5=r < q[0], drift_mode=a.drift_mode,
                predicted_median=q[QUANTILE_LEVELS.index(0.5)], risk_free_rate=a.risk_free_rate,
            ))
    return EvaluationReport(
        db=str(db), n_analyses=len(analyses), n_symbols=len({a.symbol.upper() for a in analyses}),
        evaluated=evaluated, cells=aggregate(evaluated), pending=pending, skipped=skipped,
        overlapping=_count_overlapping(evaluated), min_n=min_n, source_label=source_label or "",
    )


# --------------------------------------------------------------------------- #
# Afișare
# --------------------------------------------------------------------------- #


def _cell_title(c: CellStats) -> str:
    drift = _t("journal.cell_title.deriva", drift_mode=c.drift_mode) if c.drift_mode else ""
    return f"v{c.model_version}{drift} · {simulation.MODEL_LABELS.get(c.model, c.model)} · {c.horizon}"


def _rate_text(r: Rate | None, min_n: int) -> str:
    if r is None or r.n == 0:
        return "—"
    if r.n < min_n:
        return f"n={r.n} — {_t("journal.insufficient")}"
    return _t("journal.rate_text.prezis_vs_realizat", predicted=_pct(r.predicted, 1, False),
              realized=_pct(r.realized, 1, False), n=r.n)


def db_label(db: str | Path) -> str:
    """Jurnalul așa cum apare în rapoarte: doar numele fișierului. Misiunea 18 (blocant): calea completă, cu numele
    utilizatorului Windows, ajungea în rapoartele HTML de calibrare și de comparare a derivelor."""
    return Path(str(db)).name


def _summary_lines(rep: EvaluationReport) -> list[str]:
    lines = [_t("journal.summary_lines.jurnal_analize_pe", db=db_label(rep.db), n_analyses=rep.n_analyses,
                p1=rep.source_label or REAL_LABEL(), n_symbols=rep.n_symbols)]
    lines.append(
        _t("journal.summary_lines.evaluate_predictii_model", evaluated=len(rep.evaluated), pending=len(rep.pending),
           skipped=len(rep.skipped))
    )
    if rep.pending:
        due = min(d for _, _, d in rep.pending)
        lines.append(_t("journal.summary_lines.primul_orizont_in", due=due))
    if not rep.evaluated:
        lines.append(_t("journal.summary_lines.nicio_analiza_nu"))
    elif rep.overlapping:
        lines.append(_t("journal.summary_lines.din_evaluari_au", overlapping=rep.overlapping,
                        evaluated=len(rep.evaluated)))
    return lines


def _tail_split(c: CellStats) -> str:
    """Unde au ieșit realizatele din P5–P95: sus (peste P95) sau jos (sub P5); fiecare ideal ~5%."""
    if c.above_95 is None or c.below_5 is None:
        return ""
    above, below = c.above_95, c.below_5
    text = _t("journal.tail_split.peste_p95_sub", above=_pct(above, 1, False), below=_pct(below, 1, False))
    total = above + below
    if total > 0 and max(above, below) >= 2 / 3 * total:
        side = _t("journal.tail_split.superioara_realizatul_ma") if above > below else \
            _t("journal.tail_split.inferioara_realizatul_ma")
        text += _t("journal.tail_split.abaterea_vine_mai", side=side)
    else:
        text += "."
    return text


def interpretation_lines(rep: EvaluationReport) -> list[str]:
    """Constatări factuale pe celulele cu date suficiente (fără recomandări de schimbare a modelului).

    Acoperirea P5–P95 sub :data:`COVERAGE_LOW` = cozi subestimate (realizatul iese mai des din interval decât
    prezice modelul); peste :data:`COVERAGE_HIGH` = cozi supraestimate (interval prea larg). PIT mediu departe de
    0,5 = realizatul a fost sistematic peste/sub mediana simulată în perioada evaluată.
    """
    K = "journal.interpretation_lines."  # cheile din catalog ale funcției
    out: list[str] = []
    ok = [c for c in rep.cells if c.n >= rep.min_n]
    for c in ok:
        title = _cell_title(c)
        cov = _pct(c.coverage_90, 1, False)
        if c.coverage_90 < COVERAGE_LOW:
            out.append(_t(K + "p5_p95_a", title=title, cov=cov)
                       + _tail_split(c))
        elif c.coverage_90 > COVERAGE_HIGH:
            out.append(_t(K + "p5_p95_a_2", title=title, cov=cov))
    by_h: dict[str, list[CellStats]] = defaultdict(list)
    for c in ok:
        by_h[f"v{c.model_version}{_t(K + 'deriva') + c.drift_mode if c.drift_mode else ''} · {c.horizon}"].append(c)
    above = _t(K + "realizatul_a_fost")
    below = _t(K + "realizatul_a_fost_2")
    for h, cells in by_h.items():
        signs = [1 if c.mean_pit > 0.5 + PIT_BIAS else -1 if c.mean_pit < 0.5 - PIT_BIAS else 0 for c in cells]
        if len(cells) > 1 and signs[0] != 0 and all(s == signs[0] for s in signs):
            pits = ", ".join(f"{simulation.MODEL_LABELS.get(c.model, c.model)} {num(c.mean_pit, '.2f')}" for c in cells)
            out.append(_t(K + "pit_mediu_la", h=h, pits=pits,
                          p1=above if signs[0] > 0 else below))
        else:
            for c, s in zip(cells, signs):
                if s:
                    out.append(_t(K + "pit_mediu", c=_cell_title(c), mean_pit=c.mean_pit,
                                  p1=above if s > 0 else below))
    for h, cells in by_h.items():
        if len(cells) > 1:
            best = min(cells, key=lambda c: abs(c.coverage_90 - 0.90))
            out.append(_t(K + "acoperirea_p5_p95", h=h,
                          model=simulation.MODEL_LABELS.get(best.model, best.model),
                          coverage_90=_pct(best.coverage_90, 1, False)))
    if rep.evaluated and not ok:
        out.append(_t(K + "nicio_celula_nu", min_n=rep.min_n, t=_t("journal.insufficient")))
    return out


def format_report(rep: EvaluationReport) -> str:
    """Textul pentru consolă."""
    K = "journal.format_report."  # cheile din catalog ale funcției
    out = _summary_lines(rep)
    if rep.evaluated:
        out += ["", _t("journal.overlap_note")]
        interp = interpretation_lines(rep)
        if interp:
            out += ["", _t(K + "constatari")] + [f"- {line}" for line in interp]
    for c in rep.cells:
        out.append("")
        if c.n < rep.min_n:
            out.append(f"{_cell_title(c)}: n={c.n} — {_t("journal.insufficient")}")
            continue
        out.append(
            _t(K + "n_p5_p95", c=_cell_title(c), n=c.n, coverage_90=_pct(c.coverage_90, 1, False),
               coverage_50=_pct(c.coverage_50, 1, False), mean_pit=c.mean_pit, above_95=_pct(c.above_95, 1, False),
               below_5=_pct(c.below_5, 1, False))
        )
        out.append(_t(K + "p_pierdere_total", loss_all=_rate_text(c.loss_all, rep.min_n)))
        for (lo, hi), r in (b for b in c.loss_bins if b[1].n):  # coșurile goale nu spun nimic
            out.append(_t(K + "p_pierdere_prezis", p1=lo * 100, p2=hi * 100,
                          r=_rate_text(r, rep.min_n)))
        for name, r in ((_t(K + "p_tinta"), c.target), ("P(stop)", c.stop),
                        (_t(K + "p_tinta_inainte"), c.target_first)):
            if r is not None:
                out.append(f"  {name}: {_rate_text(r, rep.min_n)}")
    if rep.skipped:
        out += ["", _t("journal.format_report.not_evaluated")]
        out += [f"  {s.symbol} {s.as_of:%Y-%m-%d}{' ' + s.horizon if s.horizon else ''}: {s.reason}" for s in rep.skipped]
    return "\n".join(out)


def _horizon_order(evaluated: Sequence[EvaluatedPrediction]) -> list[str]:
    years = {}
    for e in evaluated:
        years.setdefault(e.horizon, e.years)
    return sorted(years, key=years.get)  # type: ignore[arg-type]


def _models_in(evaluated: Sequence[EvaluatedPrediction]) -> list[str]:
    present = {e.model for e in evaluated}
    return [m for m in MODEL_ORDER if m in present]


def chart_coverage_over_time(evaluated: Sequence[EvaluatedPrediction]) -> str | None:
    """Acoperirea P5–P95 pe anul analizei, o linie per model, un panou per orizont (banda 85–95%)."""
    K = "journal.chart_coverage_over."  # cheile din catalog ale funcției
    if not evaluated:
        return None
    df = pd.DataFrame([(e.as_of.year, e.model, e.horizon, e.in_90) for e in evaluated],
                      columns=["year", "model", "horizon", "in90"])
    horizons = _horizon_order(evaluated)
    fig, axes = plt.subplots(1, len(horizons), figsize=(4.0 * len(horizons), 3.1), sharey=True, squeeze=False)
    for ax, h in zip(axes[0], horizons):
        ax.axhspan(COVERAGE_LOW * 100, COVERAGE_HIGH * 100, color=GRID, alpha=0.7, linewidth=0)
        ax.axhline(90, color=MUTED, linewidth=0.8, linestyle=":")
        sub = df[df.horizon == h]
        for m in _models_in(evaluated):
            g = sub[sub.model == m].groupby("year")["in90"].mean()
            if not g.empty:
                ax.plot(g.index, g.to_numpy() * 100, color=MODEL_COLORS[m], marker="o", markersize=3, linewidth=1.6,
                        label=simulation.MODEL_LABELS[m])
        ax.set_title(_t(K + "acoperire_p5_p95", h=h), loc="left", fontsize=9, color=INK)
        ax.set_ylim(0, 102)
        ax.set_xlabel(_t(K + "anul_analizei"), fontsize=8, color=MUTED)
        _style(ax)
    axes[0][0].set_ylabel(_t(K + "realizat_in_p5"), fontsize=8, color=MUTED)
    handles, labels = axes[0][0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.0), fontsize=8, frameon=False,
                   ncol=len(labels))
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    return _png(fig)


def chart_pit_histograms(evaluated: Sequence[EvaluatedPrediction]) -> str | None:
    """Histogramele PIT (10 coșuri, densitate: 1 = uniform = calibrat), rânduri = orizonturi, coloane = modele."""
    if not evaluated:
        return None
    horizons, models = _horizon_order(evaluated), _models_in(evaluated)
    fig, axes = plt.subplots(len(horizons), len(models), figsize=(3.4 * len(models), 2.3 * len(horizons)),
                             sharex=True, sharey=True, squeeze=False)
    bins = np.linspace(0, 1, 11)
    top = 1.0
    for i, h in enumerate(horizons):
        for j, m in enumerate(models):
            ax = axes[i][j]
            vals = np.array([e.pit for e in evaluated if e.horizon == h and e.model == m])
            if vals.size:
                dens, _ = np.histogram(vals, bins=bins)
                dens = dens / vals.size * 10  # 1 = uniform
                top = max(top, float(dens.max()))
                ax.bar(bins[:-1], dens, width=0.1, align="edge", color=MODEL_COLORS[m], alpha=0.85, linewidth=0)
            ax.axhline(1.0, color=INK, linewidth=0.8, linestyle="--")
            ax.set_title(f"{simulation.MODEL_LABELS[m]} · {h} (n={vals.size})", loc="left", fontsize=8, color=INK)
            _style(ax)
    for ax in axes.ravel():
        ax.set_ylim(0, top * 1.1)
    for ax in axes[-1]:
        ax.set_xlabel("PIT", fontsize=8, color=MUTED)
    fig.tight_layout()
    return _png(fig)


def chart_loss_calibration(evaluated: Sequence[EvaluatedPrediction], min_bin: int = 10) -> str | None:
    """P(pierdere) prezisă vs frecvența realizată a pierderilor, pe coșuri de 5 pp cu ≥ ``min_bin`` evaluări."""
    K = "journal.chart_loss."  # cheile din catalog ale funcției
    if not evaluated:
        return None
    horizons, models = _horizon_order(evaluated), _models_in(evaluated)
    edges = np.arange(0.0, 1.0001, 0.05)
    fig, axes = plt.subplots(1, len(horizons), figsize=(3.6 * len(horizons), 3.3), sharey=True, squeeze=False)
    for ax, h in zip(axes[0], horizons):
        ax.plot([0, 1], [0, 1], color=MUTED, linewidth=0.8, linestyle=":")
        lo, hi = 1.0, 0.0
        for m in models:
            pred = np.array([e.prob_loss for e in evaluated if e.horizon == h and e.model == m])
            real = np.array([e.realized_return < 0 for e in evaluated if e.horizon == h and e.model == m])
            if not pred.size:
                continue
            idx = np.clip(np.digitize(pred, edges) - 1, 0, len(edges) - 2)
            xs, ys = [], []
            for k in np.unique(idx):
                sel = idx == k
                if sel.sum() >= min_bin:
                    xs.append(pred[sel].mean())
                    ys.append(real[sel].mean())
            if xs:
                ax.plot(xs, ys, color=MODEL_COLORS[m], marker="o", markersize=4, linewidth=1.4,
                        label=simulation.MODEL_LABELS[m])
                lo, hi = min(lo, min(xs), min(ys)), max(hi, max(xs), max(ys))
        if hi > lo:
            pad = 0.05
            ax.set_xlim(max(0, lo - pad), min(1, hi + pad))
            ax.set_ylim(max(0, lo - pad), min(1, hi + pad))
        ax.set_title(_t(K + "p_pierdere_prezis", h=h), loc="left", fontsize=9, color=INK)
        ax.set_xlabel(_t(K + "p_pierdere_prezisa"), fontsize=8, color=MUTED)
        _style(ax)
    axes[0][0].set_ylabel(_t(K + "frecventa_pierderilor"), fontsize=8, color=MUTED)
    handles, labels = axes[0][0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.0), fontsize=8, frameon=False,
                   ncol=len(labels))
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    return _png(fig)


def _html_rate(r: Rate | None, min_n: int) -> str:
    if r is None or r.n == 0:
        return "<td>—</td><td>—</td><td>0</td>"
    if r.n < min_n:
        return f'<td colspan="2" class="ins">{_t("journal.insufficient")}</td><td>{r.n}</td>'
    return f"<td>{_pct(r.predicted, 1, False)}</td><td>{_pct(r.realized, 1, False)}</td><td>{r.n}</td>"


def build_evaluation_html(
    rep: EvaluationReport,
    *,
    title: str | None = None,
    intro: Sequence[str] = (),
    charts: bool = True,
    min_chart_n: int = MIN_N,
) -> str:
    """Raport HTML autonom (fără resurse externe), în stilul rapoartelor existente.

    Graficele (acoperirea în timp, histogramele PIT, calibrarea P(pierdere)) apar când există cel puțin
    ``min_chart_n`` evaluări (sub atât, ar arăta zgomot).
    """
    K = "journal.build_evaluation."  # cheile din catalog ale funcției
    title = title or _t("journal.evaluation_title")
    stamp = i18n.datetime(rep.generated_at)
    parts = [
        f"<h1>{escape(title)}</h1>",
        _t(K + "div_class_sub", stamp=stamp, db=escape(db_label(rep.db)), model_version=MODEL_VERSION,
           min_n=rep.min_n),
        "<ul>" + "".join(f"<li>{escape(line)}</li>" for line in [*intro, *_summary_lines(rep)]) + "</ul>",
    ]
    if rep.evaluated:
        parts.append(_t(K + "div_class_warn", escape=escape(_t("journal.overlap_note"))))
        interp = interpretation_lines(rep)
        if interp:
            parts.append(_t(K + "h2_constatari_h2") + "".join(f"<li>{escape(x)}</li>" for x in interp) + "</ul>")
        mixed = len(drifts_in(rep.evaluated)) > 1
        if mixed:
            parts.append(_t(K + "p_class_sub"))
        if charts and not mixed and len(rep.evaluated) >= min_chart_n:
            for heading, note, chart, alt in (
                (_t(K + "acoperirea_in_timp"), _t(K + "banda_gri_85"),
                 chart_coverage_over_time(rep.evaluated), _t(K + "acoperire_p5_p95")),
                (_t(K + "histograma_pit"), _t(K + "linia_intrerupta_uniform"),
                 chart_pit_histograms(rep.evaluated), _t(K + "histograme_pit_pe")),
                (_t(K + "calibrarea_p_pierdere"), _t(K + "cosuri_de_5"),
                 chart_loss_calibration(rep.evaluated), _t(K + "p_pierdere_prezis")),
            ):
                if chart:
                    parts.append(f'<h2>{heading}</h2><p class="sub">{escape(note)}</p>' + _img(chart, alt))
        rows = []
        for c in rep.cells:
            if c.n < rep.min_n:
                rows.append(f'<tr><td class="l">{escape(_cell_title(c))}</td><td>{c.n}</td><td colspan="5" class="ins">{_t("journal.insufficient")}</td></tr>')
            else:
                rows.append(
                    f'<tr><td class="l">{escape(_cell_title(c))}</td><td>{c.n}</td>'
                    f"<td>{_pct(c.coverage_90, 1, False)}</td><td>{_pct(c.coverage_50, 1, False)}</td>"
                    f"<td>{num(c.mean_pit, ".2f")}</td><td>{_pct(c.above_95, 1, False)}</td>"
                    f"<td>{_pct(c.below_5, 1, False)}</td></tr>"
                )
        parts.append(
            _t(K + "h2_acoperire_si")
            + "".join(rows) + "</tbody></table></div>"
        )
        prob_rows = []
        for c in rep.cells:
            items = [(_t(K + "p_pierdere_total"), c.loss_all)]
            items += [(_t(K + "p_pierdere_prezis_2", p1=lo * 100, p2=hi * 100), r) for (lo, hi),
                      r in c.loss_bins if r.n]
            items += [(n, r) for n, r in ((_t(K + "p_tinta"), c.target), ("P(stop)", c.stop),
                                          (_t(K + "p_tinta_inainte"), c.target_first)) if r is not None]
            for name, r in items:
                prob_rows.append(f'<tr><td class="l">{escape(_cell_title(c))}</td><td class="l">{escape(name)}</td>{_html_rate(r, rep.min_n)}</tr>')
        parts.append(
            _t(K + "h2_probabilitati_prezis") + "".join(prob_rows) + "</tbody></table></div>"
        )
    if rep.pending:
        by_h: dict[str, list[pd.Timestamp]] = defaultdict(list)
        for _, h, due in rep.pending:
            by_h[h].append(due)
        parts.append(
            _t(K + "h2_in_asteptare")
            + "".join(_t(K + "li_analize_prima", h=escape(h), d=len(d), d2=min(d)) for h, d in by_h.items())
            + "</ul>"
        )
    parts.append(
        "<h2>Neevaluate</h2>"
        + ("<ul>" + "".join(
            f"<li><b>{escape(s.symbol)}</b> {s.as_of:%Y-%m-%d}{escape(' ' + s.horizon) if s.horizon else ''}: "
            f"{escape(s.reason)}</li>" for s in rep.skipped) + "</ul>" if rep.skipped else _t(K + "p_class_sub_2"))
    )
    parts.append(
        _t(K + "div_class_disc")
    )
    extra = ".ins{color:#8a5a00;font-style:italic;text-align:left}.warn.big{font-size:14px;border-left-width:5px}"
    return (
        _t(K + "doctype_html_html", stamp=stamp, css=CSS, extra=extra,
           not_advice_html=disclaimer.NOT_ADVICE_HTML, parts=''.join(parts))
    )


def list_analyses(db: Path | str, limit: int = 20, filt: AnalysisFilter | None = None) -> str:
    """Ultimele analize din jurnal (text pentru consolă); implicit cele reale, fără backtest."""
    K = "journal.list_analyses."  # cheile din catalog ale funcției
    analyses = load_analyses(db, filt)
    if not analyses:
        return _t(K + "jurnalul_este_gol", db=db)
    lines = [_t(K + "analize_in_ultimele", analyses=len(analyses), db=db,
                limit=min(limit, len(analyses)))]
    for a in sorted(analyses, key=lambda a: a.id)[-limit:]:
        lv = " ".join(f"{n} {num(v, ',.2f')}" for n,
                      v in ((_t(K + "tinta"), a.target), ("stop", a.stop)) if v is not None)
        horizons = ",".join(dict.fromkeys(p.horizon for p in a.predictions))
        kind = f" {a.instrument_kind}" if a.instrument_kind else ""
        lines.append(_t(K + "pret_deriva_v", id=a.id, symbol=a.symbol, as_of=a.as_of,
                        start_price=a.start_price, drift_mode=a.drift_mode, model_version=a.model_version,
                        horizons=horizons, source=a.source, kind=kind, p1=' ' + lv if lv else ''))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=_t("journal.build_parser.jurnalul_analizelor_list"))
    db = default_db()
    p.add_argument("--db", default=str(db), help=_t("journal.build_parser.fisierul_jurnalului_impl", default_db=db))
    sub = p.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("evaluate", help=_t("journal.build_parser.compara_predictiile_cu"))
    ev.add_argument("--html", action="store_true", help=_t("journal.build_parser.scrie_si_un"))
    ev.add_argument("--open", action="store_true", help=_t("journal.build_parser.deschide_raportul_html"))
    ev.add_argument("--out-dir", default=str(datahome.reports_dir()))
    ev.add_argument("--cache-dir", default=str(datahome.cache_dir()))
    ev.add_argument("--csv-dir", default=None, help=_t("journal.build_parser.director_cu_simbol"))
    ev.add_argument("--min-n", type=int, default=MIN_N, help=_t("journal.build_parser.evaluari_minime_pe",
                                                                min_n=MIN_N))
    ev.add_argument("--compare-drifts", action="store_true",
                    help=_t("journal.build_parser.compara_derivele_zero"))
    ls = sub.add_parser("list", help=_t("journal.build_parser.ultimele_analize_salvate"))
    ls.add_argument("--limit", type=int, default=20)
    for sp in (ev, ls):
        sp.add_argument("--source", choices=tuple(SOURCE_FILTERS), default=None,
                        help=_t("journal.build_parser.real_analize_fara"))
    for sp in (ev, ls):  # --db acceptat și după subcomandă
        sp.add_argument("--db", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    K = "journal.main."  # cheile din catalog ale funcției
    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    compare = getattr(args, "compare_drifts", False)
    if args.source is None:
        args.source = "backtest" if compare else "real"
    try:
        filt = AnalysisFilter.for_label(args.source)
        if args.command == "list":
            print(list_analyses(args.db, args.limit, filt))
            return 0
        from pipeline import build_data_manager  # local: pipeline importă jurnalul

        managers: dict[str, DataManager] = {}

        def manager_for(interval: str) -> DataManager:
            if interval not in managers:
                managers[interval] = build_data_manager(args.cache_dir, interval, args.csv_dir)
            return managers[interval]

        if compare:
            return _main_compare_drifts(args, filt, manager_for)
        labels = {"real": _t(K + "analize_reale"), "backtest": "backtest", "all": _t(K + "toate_sursele")}
        rep = evaluate(args.db, manager_for, min_n=args.min_n, filt=filt, source_label=labels[args.source])
    except JournalError as exc:
        print(_t(K + "eroare", exc=exc), file=sys.stderr)
        return 1
    print(format_report(rep))
    if args.html:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        suffix = "" if args.source == "real" else f"_{args.source}"
        path = out / f"journal_eval{suffix}_{rep.generated_at:%Y%m%d_%H%M}.html"
        path.write_text(build_evaluation_html(rep), encoding="utf-8")
        print(f"HTML: {path.resolve()}")
        if args.open:
            webbrowser.open(path.resolve().as_uri())
    return 0


def _main_compare_drifts(args: argparse.Namespace, filt: AnalysisFilter,
                         manager_for: Callable[[str], DataManager]) -> int:
    """``evaluate --compare-drifts``: aceeași comparație ca ``backtest.py --compare-drifts``, din jurnalul existent."""
    from drift_compare import build_drift_html, compare_drifts, format_comparison  # local: drift_compare importă jurnalul

    comp = compare_drifts(args.db, manager_for, filt=filt, min_n=args.min_n)
    print(format_comparison(comp))
    if args.html:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"journal_derive_{comp.generated_at:%Y%m%d_%H%M}.html"
        path.write_text(build_drift_html(comp, title=_t("journal.main_compare_drifts.jurnal_compararea_derive")),
                        encoding="utf-8")
        print(f"HTML: {path.resolve()}")
        if args.open:
            webbrowser.open(path.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "INSUFFICIENT": "journal.insufficient",
    "OVERLAP_NOTE": "journal.overlap_note",
})
