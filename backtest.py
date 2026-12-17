"""backtest.py — walk-forward pe istoric: cât de calibrate sunt probabilitățile simulate.

La fiecare dată din program (sfârșit de lună, din ``--step-months`` în ``--step-months``), simularea rulează folosind
DOAR prețurile de până la acea dată (felia ``close.loc[:as_of]``), iar predicțiile se salvează în jurnal cu
``source="backtest"`` — separat de analizele reale (cheia de unicitate conține sursa). Apoi :func:`journal.evaluate`
compară predicțiile cu ce s-a întâmplat după fiecare dată (doar prețuri de după ``as_of``) și produce raportul de
calibrare pe model și orizont: acoperire P5–P95 / P25–P75, PIT, calibrarea P(pierdere), țintă/stop dacă sunt date.

Semințele sunt deterministe per (simbol, dată): aceeași comandă dă aceleași cifre. Prețurile sunt cele ajustate;
ajustările ulterioare (dividende, splituri) rescalează tot trecutul cu același factor, deci randamentele văzute la o
dată nu depind de viitor.

Exemple (PowerShell)::

    python backtest.py SAP.DE,ASML.AS,EUNL.DE --start 2015-01-01 --step-months 1 --paths 1000 --horizons 3m,6m,1y
    python backtest.py SAP.DE --target-pct 0.2 --stop-pct 0.1 --open
    python backtest.py --universe mixt --compare-drifts --rf 0.02 --workers 4 --open

Cu ``--universe`` (vezi :mod:`backtest_universe`) simbolurile sunt luate dintr-o listă predefinită pe categorii și
fiecare e verificat înainte (descărcare, istoric, salturi suspecte); cele care nu trec apar ca sărite, cu motiv. Cu
``--compare-drifts`` același walk-forward (aceleași date, aceleași semințe) rulează pentru derivele ``zero``,
``risk_free`` și ``historical``, iar raportul :mod:`drift_compare` le compară pe categorii, pe simboluri și pe ani.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
import webbrowser
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

import pandas as pd

from analyze import parse_horizons, parse_models
from backtest_universe import UNIVERSES, Validation, universe_symbols, validate_close
from console import ensure_utf8_stdio
from data_manager import SUPPORTED_INTERVALS, DataManager, DataManagerError
from journal import (
    BACKTEST_SOURCE,
    default_db,
    MIN_N,
    AnalysisFilter,
    EvaluationReport,
    JournalError,
    build_evaluation_html,
    evaluate,
    format_report,
    record_analysis,
)
from pipeline import build_data_manager, periods_per_year_for, relative_levels
from risk_engine import RiskEngineError, extract_close
from simulation import DRIFT_MODES, MIN_OBS, MODEL_ORDER, SimulationConfig, SimulationError, Simulator
from sizing import TradeLevels
import datahome
from i18n import num, t

logger = logging.getLogger(__name__)

DEFAULT_START = "2015-01-01"
DEFAULT_HORIZONS = "3m,6m,1y"
#: Rata fără risc anuală, constantă, folosită de backtest la deriva ``risk_free`` când ``--rf`` lipsește.
DEFAULT_RF = 0.02


@dataclass(frozen=True)
class BacktestSettings:
    """Parametrii backtestului (aceleași semnificații ca în ``analyze.py``).

    Attributes:
        start / end: Intervalul datelor de analiză (``end=None`` = până la ultima bară).
        step_months: O analiză la fiecare N luni (la sfârșitul lunii, ultima bară disponibilă).
        target_pct / stop_pct: Niveluri relative la prețul de la fiecare dată (opțional; pentru P(țintă înainte de stop)).
        periods_per_year: Bare pe an pentru toate simbolurile (``None`` = automat: 365 doar pentru ``-USD`` zilnic).
    """

    start: pd.Timestamp = field(default_factory=lambda: pd.Timestamp(DEFAULT_START))
    end: pd.Timestamp | None = None
    step_months: int = 1
    horizons: dict[str, float] = field(default_factory=lambda: {"3m": 0.25, "6m": 0.5, "1y": 1.0})
    n_paths: int = 1000
    models: tuple[str, ...] = MODEL_ORDER
    calibration_years: float = 5.0
    drift_mode: str = "zero"
    risk_free_rate: float = 0.0
    seed: int = 42
    interval: str = "1d"
    periods_per_year: int | None = None
    target_pct: float | None = None
    stop_pct: float | None = None

    def __post_init__(self) -> None:
        if self.step_months < 1:
            raise ValueError(t("backtest.check.step_months_trebuie"))
        if self.end is not None and self.end < self.start:
            raise ValueError(t("backtest.check.end_trebuie_sa"))
        self.sim_config("TEST", self.start)  # validează o dată, înainte de rețea
        relative_levels(1.0, self.target_pct, self.stop_pct)

    def sim_config(self, symbol: str, as_of: pd.Timestamp) -> SimulationConfig:
        return SimulationConfig(
            horizons=dict(self.horizons), n_paths=self.n_paths, models=self.models,
            calibration_years=self.calibration_years, drift_mode=self.drift_mode, risk_free_rate=self.risk_free_rate,
            periods_per_year=periods_per_year_for(symbol, self.interval, self.periods_per_year),
            seed=seed_for(symbol, as_of, self.seed),
        )

    def levels_at(self, spot: float) -> TradeLevels:
        if self.target_pct is None and self.stop_pct is None:
            return TradeLevels()
        return relative_levels(spot, self.target_pct, self.stop_pct)

    def describe(self, with_drift: bool = True) -> str:
        K = "backtest.describe."  # cheile din catalog ale funcției
        lv = ""
        if self.target_pct is not None or self.stop_pct is not None:
            parts = []
            if self.target_pct is not None:
                parts.append(t(K + "tinta", p1=self.target_pct * 100))
            if self.stop_pct is not None:
                parts.append(f"stop −{num(self.stop_pct * 100, 'g')}%")
            lv = ", " + " / ".join(parts) + t(K + "fata_de_pretul")
        drift = ""
        if with_drift:
            rf = t(K + "rf", rf=self.risk_free_rate * 100) if self.drift_mode == "risk_free" else ""
            drift = t(K + "deriva", drift_mode=self.drift_mode, rf=rf)
        every = t(K + "every_month") if self.step_months == 1 else t(K + "every_months", n=self.step_months)
        return t(K + "traiectorii_model_orizon", n_paths=self.n_paths, horizons=', '.join(self.horizons), drift=drift,
                 calibration_years=self.calibration_years, every=every, seed=self.seed, lv=lv)


def seed_for(symbol: str, as_of: pd.Timestamp, base: int) -> int:
    """Sămânța deterministă pentru (simbol, dată): aceeași comandă → aceleași traiectorii, date diferite → altele."""
    key = f"{symbol.strip().upper()}|{pd.Timestamp(as_of):%Y-%m-%d}".encode()
    return (base * 1_000_003 + zlib.crc32(key)) % 2**32


def schedule_dates(
    index: pd.DatetimeIndex, start: pd.Timestamp, end: pd.Timestamp | None, step_months: int
) -> list[pd.Timestamp]:
    """Datele de analiză: sfârșiturile de lună din [start, end], din ``step_months`` în ``step_months``, fiecare mutată
    la ultima bară ≤ acea zi. Datele dinaintea primei bare sunt omise; dublurile (aceeași bară) eliminate."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    if idx.empty:
        return []
    stop = min(pd.Timestamp(end), idx[-1]) if end is not None else idx[-1]
    month_ends = pd.date_range(pd.Timestamp(start), stop + pd.offsets.MonthEnd(0), freq="ME")[::step_months]
    out: list[pd.Timestamp] = []
    for d in month_ends:
        pos = idx.searchsorted(min(d, stop), side="right") - 1
        if pos >= 0 and (not out or idx[pos] > out[-1]):
            out.append(idx[pos])
    return out


@dataclass
class SymbolRun:
    """Ce s-a întâmplat cu un simbol: câte date au fost salvate și care au fost sărite (cu motiv)."""

    symbol: str
    planned: int = 0
    recorded: int = 0
    first: pd.Timestamp | None = None
    last: pd.Timestamp | None = None
    skipped: list[tuple[pd.Timestamp, str]] = field(default_factory=list)


@dataclass
class BacktestRun:
    symbols: list[SymbolRun]
    failed: list[tuple[str, str]]
    seconds: float

    @property
    def ok_symbols(self) -> list[str]:
        return [s.symbol for s in self.symbols if s.recorded]


def backtest_symbol(
    symbol: str,
    close: pd.Series,
    settings: BacktestSettings,
    db: Path | str,
    out: Callable[[str], None] = print,
) -> SymbolRun:
    """Rulează simularea la fiecare dată din program, cu DOAR datele de până la acea dată, și o salvează în jurnal.

    Raises:
        JournalError: jurnalul nu poate fi scris (oprește backtestul: rezultatele n-ar avea unde merge).
    """
    if isinstance(close.index, pd.DatetimeIndex) and close.index.tz is not None:
        close = close.tz_localize(None)  # programul de date e fără fus orar; felierea trebuie să fie la fel
    dates = schedule_dates(close.index, settings.start, settings.end, settings.step_months)
    run = SymbolRun(symbol, planned=len(dates))
    every = max(1, len(dates) // 10)
    for k, as_of in enumerate(dates, start=1):
        history = close.loc[:as_of]  # NUMAI trecutul: tot ce vine după as_of e invizibil simulării
        if len(history) < MIN_OBS + 1:
            run.skipped.append((as_of, t("backtest.backtest_symbol.istoric_prea_scurt", history=len(history))))
            continue
        cfg = settings.sim_config(symbol, as_of)
        levels = settings.levels_at(float(history.iloc[-1]))
        try:
            sim = Simulator(cfg).run(history, levels)
        except (SimulationError, RiskEngineError, ValueError) as exc:
            run.skipped.append((as_of, str(exc)))
            continue
        record_analysis(db, symbol, sim, None, levels, {
            "source": BACKTEST_SOURCE, "interval": settings.interval,
            "backtest": {"start": f"{settings.start:%Y-%m-%d}", "step_months": settings.step_months},
        })
        run.recorded += 1
        run.first = run.first or as_of
        run.last = as_of
        if k % every == 0 or k == len(dates):
            out(f"[{symbol}] {k}/{len(dates)} {as_of:%Y-%m-%d}")
    return run


def run_backtest(
    symbols: Sequence[str],
    manager: DataManager,
    settings: BacktestSettings,
    db: Path | str,
    out: Callable[[str], None] = print,
) -> BacktestRun:
    """Backtestul pe toate simbolurile; unul care eșuează (date lipsă etc.) nu le oprește pe celelalte.

    Raises:
        JournalError: jurnalul nu poate fi scris.
    """
    started = time.perf_counter()
    runs: list[SymbolRun] = []
    failed: list[tuple[str, str]] = []
    for symbol in symbols:
        try:
            close = extract_close(manager.load(symbol).frame)
        except (DataManagerError, RiskEngineError, ValueError) as exc:
            failed.append((symbol, t("backtest.run_backtest.datele_nu_pot", exc=exc)))
            out(t("backtest.run_backtest.sarit", symbol=symbol, exc=exc))
            continue
        try:
            runs.append(backtest_symbol(symbol, close, settings, db, out))
        except JournalError:
            raise
        except Exception as exc:  # noqa: BLE001 - un simbol nu trebuie să oprească restul
            logger.debug(t("backtest.run_backtest.backtest_esuat_pentru"), symbol, exc_info=True)
            failed.append((symbol, t("backtest.run_backtest.eroare_neasteptata", name__=type(exc).__name__, exc=exc)))
            out(t("backtest.run_backtest.eroare", symbol=symbol, exc=exc))
    return BacktestRun(runs, failed, time.perf_counter() - started)


@dataclass
class DriftRun:
    """Backtestul pe mai multe derive: rulările per derivă, simbolurile sărite și prima dată folosită per simbol."""

    runs: dict[str, list[SymbolRun]]
    failed: list[tuple[str, str]]
    starts: dict[str, pd.Timestamp]
    seconds: float

    @property
    def ok_symbols(self) -> list[str]:
        """Simbolurile cu analize salvate la fiecare derivă (doar ele se compară)."""
        per_drift = [{s.symbol for s in runs if s.recorded} for runs in self.runs.values()]
        common = set.intersection(*per_drift) if per_drift else set()
        return [s for s in self.starts if s in common]


def prepare_symbols(
    symbols: Sequence[str], manager: DataManager, settings: BacktestSettings, out: Callable[[str], None] = print,
) -> tuple[dict[str, tuple[pd.Series, Validation]], list[tuple[str, str]]]:
    """Încarcă și verifică fiecare simbol (:func:`backtest_universe.validate_close`); cele care nu trec sunt sărite."""
    ready: dict[str, tuple[pd.Series, Validation]] = {}
    failed: list[tuple[str, str]] = []
    longest = max(settings.horizons.values())
    for symbol in symbols:
        try:
            close = extract_close(manager.load(symbol).frame)
        except (DataManagerError, RiskEngineError, ValueError) as exc:
            failed.append((symbol, t("backtest.prepare_symbols.datele_nu_pot", exc=exc)))
            out(t("backtest.prepare_symbols.sarit", symbol=symbol, exc=exc))
            continue
        v = validate_close(symbol, close, settings.start, settings.end, settings.calibration_years, longest)
        if not v.ok:
            failed.append((symbol, str(v.reason)))
            out(t("backtest.prepare_symbols.sarit_2", symbol=symbol, reason=v.reason))
            continue
        ready[symbol] = (close, v)
    return ready, failed


def drift_settings(settings: BacktestSettings, drift: str, rf: float) -> BacktestSettings:
    """Aceleași setări (date, semințe, modele) cu altă derivă; rata fără risc se păstrează doar la ``risk_free``."""
    return replace(settings, drift_mode=drift, risk_free_rate=rf if drift == "risk_free" else 0.0)


def _quiet(_: str) -> None:
    return None


def _init_worker(level: int) -> None:
    """Procesele noi (pe Windows pornesc de la zero) primesc nivelul de logging al părintelui: fără mesaje în plus."""
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger().setLevel(level)
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)


def _drift_job(symbol: str, close: pd.Series, settings: BacktestSettings, db: str) -> SymbolRun:
    """O unitate de lucru (simbol × derivă), la nivel de modul ca să poată rula în alt proces."""
    return backtest_symbol(symbol, close, settings, db, out=_quiet)


def run_drift_backtest(
    symbols: Sequence[str],
    manager: DataManager,
    settings: BacktestSettings,
    drifts: Sequence[str],
    db: Path | str,
    out: Callable[[str], None] = print,
    workers: int = 1,
) -> DriftRun:
    """Walk-forward pe fiecare derivă, cu aceleași date de analiză și aceleași semințe (deci diferențele vin doar din
    derivă). Fiecare simbol începe la prima dată cu fereastra de calibrare completă (aceeași pentru toate derivele).

    ``workers > 1`` rulează simbolurile × derivele în procese separate (rezultate identice: semințele depind doar de
    simbol și dată). Un simbol care eșuează la o derivă e raportat și nu oprește restul.

    Raises:
        JournalError: jurnalul nu poate fi scris.
        ValueError: derivă necunoscută.
    """
    bad = [d for d in drifts if d not in DRIFT_MODES]
    if bad or not drifts:
        raise ValueError(t("backtest.run_drift_backtest.derive_permise_primit", drift_modes=', '.join(DRIFT_MODES),
                           p1=', '.join(drifts) or 'nimic'))
    started = time.perf_counter()
    ready, failed = prepare_symbols(symbols, manager, settings, out)
    jobs = [(sym, close, drift_settings(replace(settings, start=v.start), d, settings.risk_free_rate), d)
            for sym, (close, v) in ready.items() for d in drifts]
    runs: dict[str, list[SymbolRun]] = {d: [] for d in drifts}

    def done(sym: str, drift: str, run: SymbolRun) -> None:
        runs[drift].append(run)
        span = f"{run.first:%Y-%m-%d} → {run.last:%Y-%m-%d}" if run.first is not None else "—"
        out(t("backtest.done.date", sym=sym, drift=drift, recorded=run.recorded, span=span))

    def fail(sym: str, drift: str, exc: Exception) -> None:
        logger.debug(t("backtest.fail.backtest_esuat_pentru"), sym, drift, exc_info=True)
        failed.append((sym, t("backtest.fail.deriva_eroare_neasteptat", drift=drift, name__=type(exc).__name__,
                              exc=exc)))
        out(t("backtest.fail.eroare", sym=sym, drift=drift, exc=exc))

    if workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                 initargs=(logging.getLogger().getEffectiveLevel(),)) as pool:
            futures = {pool.submit(_drift_job, sym, close, s, str(db)): (sym, d) for sym, close, s, d in jobs}
            for fut in as_completed(futures):
                sym, d = futures[fut]
                try:
                    done(sym, d, fut.result())
                except JournalError:
                    raise
                except Exception as exc:  # noqa: BLE001 - un simbol nu trebuie să oprească restul
                    fail(sym, d, exc)
    else:
        for sym, close, s, d in jobs:
            try:
                done(sym, d, _drift_job(sym, close, s, str(db)))
            except JournalError:
                raise
            except Exception as exc:  # noqa: BLE001 - un simbol nu trebuie să oprească restul
                fail(sym, d, exc)
    order = {s: i for i, s in enumerate(symbols)}
    for d in runs:
        runs[d].sort(key=lambda r: order.get(r.symbol, len(order)))
    return DriftRun(runs, failed, {s: v.start for s, (_, v) in ready.items() if v.start is not None},
                    time.perf_counter() - started)


def drift_intro_lines(run: DriftRun, settings: BacktestSettings, universe: str | None) -> list[str]:
    """Descrierea rulării comparative, pentru raport."""
    lines = []
    if universe:
        lines.append(t("backtest.drift_intro_lines.univers_simboluri_propus", universe=universe,
                       len=len(UNIVERSES[universe]), ok_symbols=len(run.ok_symbols)))
    lines.append(t("backtest.drift_intro_lines.parametri_comuni_tuturor",
                   describe=settings.describe(with_drift=False)))
    late = {s: d for s, d in run.starts.items() if d > settings.start}
    if late:
        lines.append(t("backtest.drift_intro_lines.inceput_mai_tarziu")
                     + ", ".join(f"{s} {d:%Y-%m}" for s, d in late.items()) + ".")
    lines.append(t("backtest.drift_intro_lines.durata_rularii_min", p1=run.seconds / 60))
    return lines


def evaluate_backtest(
    db: Path | str, manager: DataManager, settings: BacktestSettings, symbols: Sequence[str], min_n: int = MIN_N
) -> EvaluationReport:
    """Calibrarea predicțiilor de backtest ale acestor simboluri, cu aceeași derivă și calibrare.

    Include și backtesturile anterioare cu aceeași configurație (aceleași chei se suprascriu, datele noi se adaugă).
    """
    filt = AnalysisFilter(sources=(BACKTEST_SOURCE,), symbols=tuple(symbols), drift_mode=settings.drift_mode,
                          calibration_years=settings.calibration_years)
    return evaluate(db, lambda interval: manager, min_n=min_n, filt=filt,
                    source_label=t("backtest.evaluate_backtest.backtest_walk_forward"))


def intro_lines(run: BacktestRun, settings: BacktestSettings) -> list[str]:
    """Descrierea rulării, pentru raport."""
    lines = []
    for s in run.symbols:
        span = f"{s.first:%Y-%m-%d} → {s.last:%Y-%m-%d}" if s.first is not None else "—"
        skipped = t("backtest.intro_lines.date_sarite", skipped=len(s.skipped)) if s.skipped else ""
        lines.append(t("backtest.intro_lines.date_de_analiza", symbol=s.symbol, recorded=s.recorded, span=span,
                       skipped=skipped))
    lines += [t("backtest.not_run", sym=sym, reason=reason) for sym, reason in run.failed]
    lines.append(t("backtest.intro_lines.parametri", describe=settings.describe()))
    lines.append(t("backtest.intro_lines.fara_look_ahead"))
    return lines


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=t("backtest.build_parser.backtest_walk_forward"))
    p.add_argument("symbols", nargs="?", default=None,
                   help=t("backtest.build_parser.simboluri_separate_prin"))
    p.add_argument("--universe", choices=tuple(UNIVERSES), default=None,
                   help=t("backtest.build_parser.lista_predefinita_pe"))
    p.add_argument("--compare-drifts", action="store_true",
                   help=t("backtest.build_parser.ruleaza_toate_derivele"))
    p.add_argument("--drifts", default=None, help=t("backtest.build_parser.derivele_comparate_ex"))
    p.add_argument("--workers", type=int, default=1, help=t("backtest.build_parser.procese_in_paralel"))
    p.add_argument("--start", default=DEFAULT_START, help=t("backtest.build_parser.prima_data_de",
                                                            default_start=DEFAULT_START))
    p.add_argument("--end", default=None, help=t("backtest.build_parser.ultima_data_de"))
    p.add_argument("--step-months", type=int, default=1, help=t("backtest.build_parser.o_analiza_la"))
    p.add_argument("--paths", type=int, default=1000, help=t("backtest.build_parser.traiectorii_per_model"))
    p.add_argument("--horizons", default=DEFAULT_HORIZONS, help=t("backtest.build_parser.implicit",
                                                                  default_horizons=DEFAULT_HORIZONS))
    p.add_argument("--models", default=",".join(MODEL_ORDER), help=t("backtest.build_parser.subset_din",
                                                                     model_order=','.join(MODEL_ORDER)))
    p.add_argument("--calibration-years", type=float, default=5.0)
    p.add_argument("--drift", choices=("zero", "historical", "risk_free"), default="zero")
    p.add_argument("--rf", type=float, default=None,
                   help=t("backtest.build_parser.rata_fara_risc", default_rf=DEFAULT_RF))
    p.add_argument("--seed", type=int, default=42, help=t("backtest.build_parser.baza_semintelor_determin"))
    p.add_argument("--interval", choices=SUPPORTED_INTERVALS, default="1d")
    p.add_argument("--periods", type=int, default=None, help=t("backtest.build_parser.bare_pe_an"))
    p.add_argument("--target-pct", type=float, default=None, help=t("backtest.build_parser.tinta_relativa_la"))
    p.add_argument("--stop-pct", type=float, default=None, help=t("backtest.build_parser.stop_relativ_la"))
    db = default_db()
    p.add_argument("--db", default=str(db), help=t("backtest.build_parser.jurnalul_implicit_intrar", default_db=db))
    p.add_argument("--cache-dir", default=str(datahome.cache_dir()))
    p.add_argument("--csv-dir", default=None, help=t("backtest.build_parser.director_cu_simbol"))
    p.add_argument("--out-dir", default=str(datahome.reports_dir()))
    p.add_argument("--min-n", type=int, default=MIN_N, help=t("backtest.build_parser.evaluari_minime_pe",
                                                              min_n=MIN_N))
    p.add_argument("--no-html", action="store_true", help=t("backtest.build_parser.fara_raport_html"))
    p.add_argument("--open", action="store_true", help=t("backtest.build_parser.deschide_raportul_html"))
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def settings_from_args(args: argparse.Namespace) -> BacktestSettings:
    """Raises: ValueError pentru argumente invalide."""
    return BacktestSettings(
        start=pd.Timestamp(args.start), end=pd.Timestamp(args.end) if args.end else None, step_months=args.step_months,
        horizons=parse_horizons(args.horizons), n_paths=args.paths, models=parse_models(args.models),
        calibration_years=args.calibration_years, drift_mode=args.drift,
        risk_free_rate=DEFAULT_RF if args.rf is None else args.rf, seed=args.seed,
        interval=args.interval, periods_per_year=args.periods, target_pct=args.target_pct, stop_pct=args.stop_pct,
    )


def main(argv: Sequence[str] | None = None) -> int:
    K = "backtest.main."  # cheile din catalog ale funcției
    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.ERROR, format="%(levelname)s %(name)s: %(message)s")
    if not args.verbose:
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    try:
        settings = settings_from_args(args)
        if args.universe and args.symbols:
            raise ValueError(t(K + "dati_fie_simboluri"))
        if args.universe:
            symbols = universe_symbols(args.universe)
        else:
            symbols = list(dict.fromkeys(s.strip() for s in (args.symbols or "").split(",") if s.strip()))
        if not symbols:
            raise ValueError(t(K + "niciun_simbol_dat"))
        if args.workers < 1:
            raise ValueError(t(K + "workers_trebuie_sa"))
        manager = build_data_manager(args.cache_dir, args.interval, args.csv_dir)
        if args.compare_drifts or args.drifts:
            drifts = [d.strip() for d in (args.drifts or ",".join(DRIFT_MODES)).split(",") if d.strip()]
            return _main_compare(args, settings, symbols, drifts, manager)
        print(t(K + "backtest_pe", symbols=', '.join(symbols), describe=settings.describe()))
        if args.universe:  # verificarea simbolurilor (istoric, salturi) și începutul cu calibrare completă
            drift_run = run_drift_backtest(symbols, manager, settings, [settings.drift_mode], args.db,
                                           workers=args.workers)
            run = BacktestRun(drift_run.runs[settings.drift_mode], drift_run.failed, drift_run.seconds)
        else:
            run = run_backtest(symbols, manager, settings, args.db)
        print(t(K + "simulari_salvate_in", resolve=Path(args.db).resolve(), seconds=run.seconds))
        if not run.ok_symbols:
            print(t(K + "niciun_simbol_nu"), file=sys.stderr)
            for sym, reason in run.failed:
                print(f"  {sym}: {reason}", file=sys.stderr)
            return 1
        rep = evaluate_backtest(args.db, manager, settings, run.ok_symbols, args.min_n)
    except (ValueError, JournalError) as exc:
        print(t(K + "eroare", exc=exc), file=sys.stderr)
        return 2
    print(format_report(rep))
    if not args.no_html:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"backtest_{datetime.now():%Y%m%d_%H%M}.html"
        path.write_text(build_evaluation_html(rep, title=t(K + "backtest_walk_forward"),
                                              intro=intro_lines(run, settings)), encoding="utf-8")
        print(f"HTML: {path.resolve()}")
        if args.open:
            webbrowser.open(path.resolve().as_uri())
    return 0


def _main_compare(args: argparse.Namespace, settings: BacktestSettings, symbols: list[str], drifts: list[str],
                  manager: DataManager) -> int:
    """``--compare-drifts``: rulează fiecare derivă, apoi raportul comparativ (:mod:`drift_compare`)."""
    from drift_compare import build_drift_html, compare_drifts, format_comparison  # local: importă journal

    print(t("backtest.main_compare.backtest_comparativ_pe", drifts=', '.join(drifts), symbols=len(symbols),
            describe=settings.describe(with_drift=False), p1=settings.risk_free_rate * 100))
    try:
        run = run_drift_backtest(symbols, manager, settings, drifts, args.db, workers=args.workers)
        print(t("backtest.main_compare.simulari_salvate_in", resolve=Path(args.db).resolve(), p1=run.seconds / 60))
        if not run.ok_symbols:
            print(t("backtest.main_compare.niciun_simbol_nu"), file=sys.stderr)
            for sym, reason in run.failed:
                print(f"  {sym}: {reason}", file=sys.stderr)
            return 1
        comp = compare_drifts(args.db, lambda interval: manager, symbols=run.ok_symbols,
                              calibration_years=settings.calibration_years, min_n=args.min_n)
    except (ValueError, JournalError) as exc:
        print(t("backtest.main_compare.eroare", exc=exc), file=sys.stderr)
        return 2
    print(format_comparison(comp))
    for sym, reason in run.failed:
        print(t("backtest.main_compare.sarit", sym=sym, reason=reason))
    if not args.no_html:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"backtest_derive_{datetime.now():%Y%m%d_%H%M}.html"
        path.write_text(build_drift_html(comp, intro=drift_intro_lines(run, settings, args.universe),
                                         skipped_symbols=run.failed), encoding="utf-8")
        print(f"HTML: {path.resolve()}")
        if args.open:
            webbrowser.open(path.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
