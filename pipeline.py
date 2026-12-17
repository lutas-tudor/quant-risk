"""pipeline.py — orchestrează analiza completă a unui simbol: date → risc → simulări → raport HTML + prompt.

Folosit de ``analyze.py`` (CLI) și, mai târziu, de un buton din interfața grafică. Nu are
dependențe de GUI, deci se testează direct cu un ``DataManager`` cu provider fals.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from types import SimpleNamespace
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np
import pandas as pd

from breakeven_drift import ANALYZER_KEY as BREAKEVEN_KEY
from breakeven_drift import BreakevenDrift
from breakeven_drift import make_analyzer as make_breakeven_analyzer
from breakeven_drift import summarize as summarize_breakeven
from currency import (QuoteCurrency, ResolvedCurrency, currency_warning, data_warning, decided_by, resolve_currency, unconverted_warning,
                      source_label)
import levels_grid as lg
import math
from bootstrap_checks import run_checks
from fx import FxRate, fx_notice, fx_scope_line, fx_sensitivity, fx_sensitivity_lines, fx_stale_notice
from basis import StartPrice, resolve_start
from expectancy import expectancy as build_expectancy
from run_archive import ArchivedRun, archive_run, display_report_file, run_count
from alerts import Alerts, build_alerts
from run_header import KIND_DATA, HeaderItem, facts_block, header_items, must_be_true_lines
from quotes import Quote
from data_manager import (
    PERIODS_PER_YEAR,
    SOURCE_LABELS,
    CsvProvider,
    DataManager,
    DataManagerConfig,
    YFinanceProvider,
    load_notes,
)
from history_replay import (
    DEFAULT_STEP,
    ReplayResult,
    SimulationComparison,
    compare_with_simulation,
    replay_for_analysis,
)
from instrument import (
    FRACTIONAL_LOT, NOMINAL_CAPITAL, bias_exits, cfd_only_market, closed_at_open, fmt_signed, capital_limited_notice, max_affordable_units,
    ExecutionPlan, ExecutionReport,
    margin_use_notice, closeout_at_entry_text, InstrumentConfig, build_plan, execute_paths, financing_unknown, instrument_warnings,
    make_path_hook,
    summarize_execution, symbol_notes)
from journal import try_record
from level_context import LevelContext, level_context
from level_modes import close_execution
from broker import withholding_status_label, ResolvedInstrument, WithholdingRate, cost_banner_lines, country_of
from dividends import CASH_SOURCE, contradicts_no_dividends, dividend_yield, misses_dividend, project_events
from cost_checks import SpreadFloorCheck, spread_floor_check
from vol_check import VolCheck, VolSensitivity, gbm_recent_sensitivity, vol_check, vol_warning
from shares_compare import (
    GRID_KEY,
    DividendInfo,
    SharesComparison,
    SharesVariant,
    build_comparison,
    dividend_asymmetry_notice,
    make_grid_analyzer,
    summarize_grid,
    unknown_cfd,
    unknown_shares,
)
from prompt_generator import PromptConfig, PromptGenerator, PromptResult
from plain_summary import FIRST_RUNS_SIMPLE, VIEWS, default_view
from plain_summary import build_summary as build_plain_summary
from report_builder import ReportInputs, build_report_html, simple_chart
from risk_engine import InsufficientDataError, RiskEngine, RiskEngineConfig, RiskReport, extract_close
from sensitivity import Sensitivity
from sensitivity import summarize as summarize_sensitivity
from simulation import (
    MIN_OBS,
    DECISION_PATHS,
    DEFAULT_MODERATE_DRIFT,
    DEFAULT_SCENARIO_RF,
    MODEL_ORDER,
    PathAnalyzer,
    PathHook,
    SimulationConfig,
    SimulationReport,
    Simulator,
    check_memory,
    scenario_rates,
)
from sizing import PositionSizing, TradeLevels, size_position
import basis
import data_quality
import display_currency as dcur
import i18n
from i18n import concat, hint, lazy_texts, num, t, t as _t
from input_checks import capital_warning
import broker
import tail_note

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnalysisResult:
    """Tot ce produce o analiză completă.

    Attributes:
        symbol: Simbolul analizat.
        risk: Raportul de risc istoric (fereastra recentă).
        simulation: Rezultatele simulării.
        sizing: Dimensionarea poziției (``None`` dacă lipsesc capitalul/intrarea/stopul).
        html_path: Fișierul raportului HTML.
        prompt: Textul promptului.
        prompt_result: Rezultatul copierii în clipboard (``None`` dacă nu s-a cerut).
        prompt_path: Fișierul text cu promptul.
        journal_warning: Avertismentul dacă salvarea în jurnal a eșuat (analiza continuă), altfel ``None``.
        execution: Rezultatele după costuri și mecanica instrumentului (``None`` fără ``instrument``).
        instrument_notes: Avertismentele instrumentului (dividende, impozit, pence etc.).
        replay / replay_comparison: Rejucarea istorică a setup-ului și comparația cu simularea (``None`` fără
            țintă+stop sau cu ``replay=False``).
        sensitivity: Rezultatele pe scenarii de derivă (``None`` cu ``sensitivity=False``).
        currency: Moneda de cotare dedusă din simbol (``currency.py``).
        notices: Avertismentele afișate la începutul raportului și al promptului (capital nespecificat, monedă).
        level_context: Nivelurile țintă/stop față de volatilitate (``None`` fără niveluri).
        sizing_example: Poziția e calculată pe contul exemplu (:data:`instrument.NOMINAL_CAPITAL`), capital nespecificat.
        breakeven: Deriva de echilibru (creșterea anuală medie la care EV net = 0), cu țintă, stop și instrument.
        replay_alt: Rejucarea cu cealaltă metodă a nivelurilor (comparația închideri / intraday).
        execution_close: În modul intraday, execuția cu nivelurile verificate doar pe închideri (aceleași traiectorii).
        cost_sources: Costurile rezolvate din profilul unui broker (proveniența fiecărui câmp, documentele, data);
            ``None`` fără ``--broker``.
        spread_floor_check: Cu spread-ul efectiv sub minimul brokerului: aceeași analiză cu spread-ul la minim, pe
            aceleași traiectorii (``cost_checks.py``); altfel ``None``.
        vol_check / vol_sensitivity: Volatilitatea ferestrei de risc față de cea din calibrare și, dacă diferă cu peste
            25%, sensibilitatea doar-GBM cu volatilitatea recentă (``vol_check.py``).
        shares_comparison: CFD vs acțiuni reale pentru același setup, pe aceleași traiectorii (``shares_compare.py``);
            ``None`` dacă nu s-a cerut sau instrumentul nu e CFD.
        cost_banner: Bannerul costurilor (``broker.cost_banner_lines``): profilul și data documentelor, fără override-uri
            sau lista override-urilor manuale active; gol fără profil de broker.
    """

    symbol: str
    risk: RiskReport
    simulation: SimulationReport
    sizing: PositionSizing | None
    html_path: Path
    prompt: str
    prompt_result: PromptResult | None
    prompt_path: Path
    journal_warning: str | None = None
    execution: ExecutionReport | None = None
    instrument_notes: tuple[str, ...] = ()
    replay: ReplayResult | None = None
    replay_comparison: SimulationComparison | None = None
    sensitivity: Sensitivity | None = None
    currency: QuoteCurrency | None = None
    notices: tuple[str, ...] = ()
    level_context: LevelContext | None = None
    sizing_example: bool = False
    breakeven: BreakevenDrift | None = None
    replay_alt: ReplayResult | None = None
    execution_close: ExecutionReport | None = None
    cost_sources: ResolvedInstrument | None = None
    spread_floor_check: SpreadFloorCheck | None = None
    vol_check: VolCheck | None = None
    vol_sensitivity: VolSensitivity | None = None
    shares_comparison: SharesComparison | None = None
    cost_banner: tuple[str, ...] = ()
    start: StartPrice | None = None  # prețul de start P0 și modul de intrare (baza tuturor cifrelor)
    alerts: Alerts = Alerts()  # avertismentele, o singură dată, ordonate după gravitate (``notices`` = textele lor)
    header: tuple[HeaderItem, ...] = ()  # antetul obligatoriu (raport + prompt)
    archive: ArchivedRun | None = None  # copia din out/runs (istoricul rulărilor)
    archive_warning: str | None = None  # arhivarea a eșuat (analiza continuă)
    fx: FxRate | None = None  # cursul folosit (cu data și marcajul „vechi”), None = fără conversie
    levels_grid: Any = None  # ``levels_grid.LevelsGrid`` (opțiune ``levels_grid=True``), None = neceruta
    bootstrap_check: Any = None  # ``bootstrap_checks.BootstrapCheck`` (martorul GBM, lățimea blocului, atingerile)
    must_be_true: tuple[str, ...] = ()  # „Ce trebuie să fie adevărat” (același text ca în raport și prompt)
    plain_summary: Any = None  # ``plain_summary.PlainSummary``: „Pe scurt” (în orice analiză, din misiunea 12.3)
    simple_chart: str | None = None  # graficul din „Simplu” (PNG base64), același ca în raport (misiunea 27)
    #: Moneda de afișare posibilă (misiunea 27): ``display.display`` = moneda instrumentului cu cursul analizei, sau
    #: ``None`` cu motivul (instrument în EUR, monedă necunoscută, fără curs, curs „VECHI”).
    display: Any = None
    display_html_path: Path | None = None  # raportul cu sumele în moneda instrumentului (``display_report=True``)
    report_inputs: Any = None  # intrările raportului (``ReportInputs``), pentru textele în moneda de afișare

    @property
    def start_price(self) -> float | None:
        return self.start.price if self.start is not None else None

    @property
    def entry_mode(self) -> str | None:
        return self.start.mode if self.start is not None else None


@dataclass(frozen=True)
class CoreAnalysis:
    """Partea comună analizei individuale și scanării: date → risc istoric → simulări (fără fișiere).

    Attributes:
        symbol: Simbolul cerut.
        frame: OHLCV încărcat.
        close: Prețul ajustat.
        risk: Raportul de risc pe ultima fereastră (implicit un an de bare).
        simulation: Rezultatul simulării.
        data_warning: Avertismentul încărcării (ex. cache vechi folosit offline), altfel ``None``.
        data_notes: Vârsta și calitatea datelor (``data_quality.notices``, misiunea 15), aceleași ca în analiza
            individuală; scanarea și „Comparare” le pun în coloana „Note” (misiunea 17).
    """

    symbol: str
    frame: pd.DataFrame
    close: pd.Series
    risk: RiskReport
    simulation: SimulationReport
    data_warning: str | None
    data_notes: tuple[str, ...] = ()


def _slug(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", symbol.strip()) or "symbol"


def report_stem(symbol: str, as_of: pd.Timestamp) -> str:
    """Numele (fără extensie) al raportului individual: ``AAPL.US_20261015``."""
    return f"{_slug(symbol)}_{pd.Timestamp(as_of):%Y%m%d}"


def periods_per_year_for(symbol: str, interval: str = "1d", override: int | None = None,
                         frame: pd.DataFrame | None = None) -> int:
    """Bare pe an pentru un simbol: ``override`` dacă e dat; la date zilnice 365 pentru cripto (sufixele Yahoo
    ``-USD`` / ``-EUR`` / ``-USDT``) și pentru o serie cu bare în weekend (``frame`` dat,
    ``data_quality.is_calendar_daily``); altfel după interval (252 / 52 / 12). Misiunea 15 (A13-11): înainte doar
    ``-USD``, iar ``analyze.py`` folosea 252 chiar și la BTC-USD — „1y” era ~8 luni, volatilitatea anualizată cu √252,
    swap-ul pe bară ×1,45."""
    if override:
        return override
    if interval == "1d" and (data_quality.is_crypto_symbol(symbol) or data_quality.is_calendar_daily(frame)):
        return 365
    return PERIODS_PER_YEAR[interval]


def with_periods(sim_cfg: SimulationConfig, risk_cfg: RiskEngineConfig,
                 periods_per_year: int) -> tuple[SimulationConfig, RiskEngineConfig]:
    """Aceleași configurații cu alte bare pe an; orizonturile în zile (``120d``) rămân N bare (:func:`day_horizons`)."""
    if sim_cfg.periods_per_year == periods_per_year and risk_cfg.periods_per_year == periods_per_year:
        return sim_cfg, risk_cfg
    return (replace(sim_cfg, periods_per_year=periods_per_year,
                    horizons=day_horizons(sim_cfg.horizons, periods_per_year)),
            replace(risk_cfg, periods_per_year=periods_per_year))


def build_data_manager(cache_dir: Path | str, interval: str = "1d", csv_dir: Path | str | None = None) -> DataManager:
    """``DataManager`` cu cache Parquet; ``csv_dir`` (dacă e dat) este încercat înaintea yfinance."""
    providers = ([CsvProvider(csv_dir)] if csv_dir else []) + [YFinanceProvider()]
    return DataManager(DataManagerConfig(cache_dir=Path(cache_dir), interval=interval), providers)


def day_horizons(horizons: Mapping[str, float], periods_per_year: int) -> dict[str, float]:
    """Orizonturile în zile de tranzacționare (``120d``, misiunea 12.4) = exact N bare la barele pe an ale
    instrumentului (N / bare pe an ani; la cripto 365); celelalte rămân neschimbate."""
    out = {}
    for label, years in horizons.items():
        m = re.fullmatch(r"(\d+)d", str(label))
        out[label] = int(m.group(1)) / periods_per_year if m else years
    return out


def build_configs(
    *,
    periods_per_year: int,
    horizons: dict[str, float] | None = None,
    n_paths: int = 5000,
    models: tuple[str, ...] = MODEL_ORDER,
    calibration_years: float = 5.0,
    drift_mode: str = "zero",
    risk_free_rate: float = 0.0,
    confidence: float = 0.95,
    seed: int | None = 42,
    levels_mode: str = "intraday",
    bootstrap_excursion: str = "sampled",
) -> tuple[SimulationConfig, RiskEngineConfig]:
    """Configurațiile simulării și ale riscului istoric, cu aceleași bare/an, derivă și nivel de încredere.

    ``levels_mode`` implicit ``intraday`` pentru analizele noi (ținta/stopul și între închideri); ``close`` la cerere.
    """
    sim_kwargs = {} if horizons is None else {"horizons": day_horizons(horizons, periods_per_year)}
    sim_cfg = SimulationConfig(
        **sim_kwargs,
        bootstrap_excursion=bootstrap_excursion,
        n_paths=n_paths,
        models=models,
        calibration_years=calibration_years,
        drift_mode=drift_mode,
        risk_free_rate=risk_free_rate,
        periods_per_year=periods_per_year,
        confidence=confidence,
        seed=seed,
        levels_mode=levels_mode,
    )
    risk_cfg = RiskEngineConfig(
        periods_per_year=periods_per_year, confidence=confidence, risk_free_rate=risk_free_rate, drift_mode=drift_mode
    )
    return sim_cfg, risk_cfg


def relative_levels(
    spot: float, target_pct: float | None = None, stop_pct: float | None = None
) -> TradeLevels:
    """Niveluri față de ``spot``: țintă = spot × (1 + target_pct), stop = spot × (1 − stop_pct) (fracții).

    Raises:
        ValueError: ``target_pct <= 0`` sau ``stop_pct`` în afara (0, 1).
    """
    if target_pct is not None and not target_pct > 0:
        raise ValueError(_t("pipeline.relative_levels.target_pct_trebuie"))
    if stop_pct is not None and not 0 < stop_pct < 1:
        raise ValueError(_t("pipeline.relative_levels.stop_pct_trebuie"))
    return TradeLevels(
        target=None if target_pct is None else spot * (1 + target_pct),
        stop=None if stop_pct is None else spot * (1 - stop_pct),
    )


def require_history(symbol: str, close: pd.Series, manager: Any) -> None:
    """Misiunea 40 (E4, F6): sub ``simulation.MIN_OBS + 1`` bare (60 de randamente, minimul unei analize) — un mesaj cu
    numărul de bare, minimul, sursa (fișierul CSV sau numele sursei) și ce să faci; înainte „lookback_bars trebuie să fie
    >= 20” sau „Prea puține date pentru simulare (21 < 61)”."""
    need = MIN_OBS + 1
    if len(close) >= need:
        return
    info = manager.saved_source(symbol) if hasattr(manager, "saved_source") else None
    if info is not None and info[0] == CsvProvider.name:
        raise InsufficientDataError(_t("pipeline.require_history.csv", symbol=symbol, n=len(close), need=need,
                                       returns=MIN_OBS, file=CsvProvider.prices_file(symbol)))
    source = SOURCE_LABELS.get(info[0], info[0]) if info is not None else "?"
    raise InsufficientDataError(_t("pipeline.require_history.online", symbol=symbol, n=len(close), need=need,
                                   returns=MIN_OBS, source=source))


def incomplete_args(symbol: str, loaded: Any) -> dict[str, Any]:
    """Misiunea 40 (E4, F9): rândurile CSV ignorate la citire, pentru ``data_quality.notices``."""
    if not getattr(loaded, "incomplete", ()):
        return {}
    return {"incomplete": loaded.incomplete, "incomplete_last": loaded.incomplete_last,
            "file": CsvProvider.prices_file(symbol)}


def price_source_item(symbol: str, manager: Any) -> HeaderItem | None:
    """Misiunea 40 (E4, F8): rândul „Sursa prețurilor” din antet — Yahoo Finance / fișierul CSV, data ultimei descărcări
    sau citiri; „cache din …” când sursa prețurilor salvate nu e în rularea aceasta; la un CSV fără Adj Close, „prețuri
    neajustate”. ``None`` fără informație (fără cache)."""
    info = manager.saved_source(symbol) if hasattr(manager, "saved_source") else None
    if info is None or info[1] is None:
        return None
    name, when, in_run, unadjusted = info
    date = when.astimezone().date()
    if name == CsvProvider.name:
        text = _t("pipeline.price_source." + ("csv" if in_run else "csv_cached"), file=CsvProvider.prices_file(symbol),
                  date=date)
    else:
        text = _t("pipeline.price_source." + ("online" if in_run else "cached"), source=SOURCE_LABELS.get(name, name),
                  date=date)
    if unadjusted:
        text = concat(text, _t("pipeline.price_source.unadjusted"))
    return HeaderItem(_t("run_header.label.price_source"), text, KIND_DATA)


def compute_core(
    symbol: str,
    data_manager: DataManager,
    *,
    levels: TradeLevels | Callable[[float], TradeLevels] | None = None,
    sim_config: SimulationConfig | None = None,
    risk_config: RiskEngineConfig | None = None,
    window_bars: int | None = None,
    force_refresh: bool = False,
    path_hook_factory: Callable[[float, int], PathHook | None] | None = None,
    scenarios: Mapping[str, float] | None = None,
    path_analyzer: PathAnalyzer | None = None,
    start_price: float | Callable[[float], float] | None = None,
    progress: Callable[[float, str], None] | None = None,
    periods_auto: bool = False,
) -> CoreAnalysis:
    """Încarcă datele, calculează riscul pe fereastra recentă și rulează simulările.

    ``path_hook_factory(ultimul preț, bare pe an)`` (opțional) construiește hook-ul aplicat traiectoriilor
    (ex. execuția poziției din ``instrument.py``), după ce prețul de start e cunoscut.

    ``levels`` poate fi și o funcție de ultimul preț (ex. :func:`relative_levels`), pentru niveluri
    cunoscute doar relativ (țintă +25%, stop −10%) înainte de încărcarea datelor.

    ``scenarios`` (opțional, ``{nume: rată anuală}``) rulează aceleași șocuri cu alte derive (sensibilitate).

    ``start_price`` (unitatea datelor; sau o funcție de ultima închidere) = S0 al simulării; implicit ultima
    închidere. Hook-ul de execuție primește același S0.

    ``window_bars`` (fereastra metricilor istorice de risc) implicit = un an de bare
    (``risk_config.periods_per_year``: 252 acțiuni, 365 crypto).

    ``periods_auto``: barele pe an se stabilesc după încărcare, din simbol și din date (:func:`periods_per_year_for`;
    scanarea fără ``--periods``).

    Raises:
        DataManagerError, RiskEngineError, SimulationError, ValueError: vezi modulele respective.
    """
    ppy = PERIODS_PER_YEAR[data_manager.config.interval]
    sim_cfg = sim_config or SimulationConfig(periods_per_year=ppy)
    risk_cfg = risk_config or RiskEngineConfig(periods_per_year=ppy)

    loaded = data_manager.load(symbol, force_refresh=force_refresh)
    frame = loaded.frame
    close = extract_close(frame)
    require_history(symbol, close, data_manager)  # misiunea 40 (E4, F6)
    if periods_auto:
        sim_cfg, risk_cfg = with_periods(sim_cfg, risk_cfg,
                                         periods_per_year_for(symbol, data_manager.config.interval, frame=frame))
    check_memory(sim_cfg)  # misiunea 15 (A13-26): refuz clar înainte de rulare, nu după minute de calcul

    bars = min(window_bars or risk_cfg.periods_per_year, len(close) - 1)
    risk = RiskEngine(risk_cfg).analyze_at(frame, at=close.index[-1], lookback_bars=bars)
    last = float(close.iloc[-1])
    if callable(levels):
        levels = levels(last)
    s0 = start_price(last) if callable(start_price) else (start_price if start_price is not None else last)
    hook = path_hook_factory(s0, sim_cfg.periods_per_year) if path_hook_factory else None
    sim = Simulator(sim_cfg).run(frame, levels or TradeLevels(), path_hook=hook, scenarios=scenarios,
                                 path_analyzer=path_analyzer, start_price=s0, progress=progress)
    data_notes = tuple(data_quality.notices(symbol, frame, sim_cfg.calibration_years, loaded.dropped,
                                            source=data_manager.dividend_source(symbol), **incomplete_args(symbol, loaded)))
    notes = load_notes(loaded)  # misiunea 41 (N1): și CSV-ul necitit; o singură notă = textul ei, ca înainte
    warning = i18n.join(" ", notes) if len(notes) > 1 else (notes[0] if notes else None)
    return CoreAnalysis(symbol, frame, close, risk, sim, warning, data_notes)


def scale_levels(levels: TradeLevels, factor: float) -> TradeLevels:
    """Nivelurile înmulțite cu ``factor`` (ex. lire → pence: ``1 / price_scale``)."""
    if factor == 1:
        return levels
    return TradeLevels(*(None if v is None else v * factor for v in (levels.entry, levels.target, levels.stop)))


@dataclass
class InstrumentRun:
    """Leagă instrumentul de o analiză: planul se construiește când prețul de start devine cunoscut."""

    instrument: InstrumentConfig
    levels: TradeLevels  # în moneda utilizatorului
    capital: float | None = None
    units: float | None = None
    max_position_fraction: float = 1.0
    data_levels_fn: Callable[[float], TradeLevels] | None = None  # niveluri în unitatea datelor, din ultimul preț
    plan: ExecutionPlan | None = None
    warnings: list[str] | None = None
    risk_fraction: float = 0.01  # dimensionarea după risc când ``units`` lipsește și există stop
    price_label: str = "EUR"
    sized_by_risk: float | None = None  # riscul cu care au fost calculate ``units`` (pentru text)
    fx_rate: float = 1.0  # EUR pentru 1 unitate din moneda instrumentului (``fx.py``); 1 = fără conversie
    margin_warning_level: float | None = None  # avertizarea de marjă a platformei (CFD, informativ)
    notional: float | None = None  # expunerea dată explicit (EUR), prioritară față de dimensionarea implicită
    allocation: float | None = None  # fără stop: fracția din cont alocată explicit (acțiuni / ETF o cer)
    dividend_tax_rate: float = 0.0  # taxa pe dividend pe an, fracție din valoare (planul principal)
    alt_dividend_tax_rates: dict[str, float] = field(default_factory=dict)  # pe variantă (ex. acțiuni reale)
    dividend_events: tuple[tuple[int, float], ...] = ()  # reținerea la datele ex-dividend (prioritară)
    alt_dividend_events: dict[str, tuple[tuple[int, float], ...]] = field(default_factory=dict)
    #: Variante executate pe ACELEAȘI traiectorii și cu ACEEAȘI cantitate (ex. spread-ul la minimul brokerului,
    #: acțiuni reale în loc de CFD); ieșirile lor stau în ``path_outputs`` cu cheile ``„<nume>:<cheie>”``, iar
    #: ieșirile principale rămân exact cele de dinainte.
    alternatives: dict[str, InstrumentConfig] = field(default_factory=dict)
    alt_plans: dict[str, ExecutionPlan] = field(default_factory=dict)
    alt_warnings: dict[str, list[str]] = field(default_factory=dict)
    #: Misiunea 22 (E5): unitatea principală a monedei pentru 1 unitate a prețului din plan (0,01 = pence fără
    #: ``--price-scale 0.01``; :func:`major_unit_factor`) — valoarea minimă a brokerului e în GBP.
    quote_unit: float = 1.0

    def hook_factory(self, spot_quote: float, periods_per_year: int) -> PathHook | None:
        if self.data_levels_fn is not None:  # ex. scan: țintă/stop relative la ultimul preț
            self.levels = scale_levels(self.data_levels_fn(spot_quote), self.instrument.scale)
        self.plan, self.warnings = build_plan(
            self.instrument, spot_quote, self.levels, periods_per_year, capital=self.capital, units=self.units,
            max_position_fraction=self.max_position_fraction, risk_fraction=self.risk_fraction,
            price_label=self.price_label, sized_by_risk=self.sized_by_risk, fx_rate=self.fx_rate,
            margin_warning_level=self.margin_warning_level, dividend_tax_rate=self.dividend_tax_rate,
            notional=self.notional, allocation=self.allocation, dividend_events=self.dividend_events,
            quote_unit=self.quote_unit,
        )
        if self.plan is None:
            return None
        self.alt_plans, self.alt_warnings = {}, {}
        for name, cfg in self.alternatives.items():
            alt, warnings = build_plan(cfg, spot_quote, self.levels, periods_per_year, capital=self.capital,
                                       units=self.plan.units, max_position_fraction=self.max_position_fraction,
                                       risk_fraction=self.risk_fraction, price_label=self.price_label,
                                       sized_by_risk=self.plan.risk_fraction, fx_rate=self.fx_rate,
                                       margin_warning_level=self.margin_warning_level,
                                       dividend_tax_rate=self.alt_dividend_tax_rates.get(name, self.dividend_tax_rate),
                                       dividend_events=self.alt_dividend_events.get(name, self.dividend_events),
                                       sizing_basis=self.plan.sizing_basis, quote_unit=self.quote_unit)
            self.alt_warnings[name] = warnings
            if alt is not None:
                self.alt_plans[name] = alt
        return self._hook_with_alternatives if self.alt_plans else make_path_hook(self.plan)

    def _hook_with_alternatives(self, ratio, horizon_steps, touch=None):  # type: ignore[no-untyped-def]
        assert self.plan is not None
        out = execute_paths(ratio, self.plan, horizon_steps, touch)
        for name, plan in self.alt_plans.items():
            for label, arrays in execute_paths(ratio, plan, horizon_steps, touch).items():
                out[label].update({f"{name}{ALT_SEP}{key}": value for key, value in arrays.items()})
        return out

    def report(self, sim: SimulationReport) -> ExecutionReport | None:
        if self.plan is None:
            return None
        return summarize_execution(sim.models, self.plan, sim.config.horizon_steps(), self.warnings or [])

    def alt_report(self, name: str, sim: SimulationReport) -> ExecutionReport | None:
        """Execuția variantei ``name`` pe aceleași traiectorii (``None`` dacă varianta nu a putut fi construită)."""
        plan = self.alt_plans.get(name)
        if plan is None:
            return None
        return summarize_execution(alt_models(sim, name), plan, sim.config.horizon_steps(),
                                   self.alt_warnings.get(name, []))


#: Separatorul cheilor variantelor în ``path_outputs`` („spread_floor:pnl”).
ALT_SEP = ":"


def combine_analyzers(analyzers: Mapping[str, PathAnalyzer]) -> PathAnalyzer:
    """Mai mulți analizori pe aceleași traiectorii (simularea are un singur ``path_analyzer``): ``ModelResult.analysis``
    devine ``{nume: rezultat}`` (deriva de echilibru îl citește prin ``breakeven_drift.model_roots``)."""
    def wants(fn: PathAnalyzer, touch_fn: Any) -> dict[str, Any]:
        """Aceleași uniforme pentru toți analizorii; fără niveluri în analiză, ``touch_fn`` doar celor marcați."""
        if touch_fn is None or not (getattr(touch_fn, "has_levels", True) or getattr(fn, "touch_without_levels", False)):
            return {}
        return {"touch_fn": touch_fn}

    def analyze(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
        return {name: fn(ratio, horizon_steps, drift_step, var_step, ppy, **wants(fn, touch_fn))
                for name, fn in analyzers.items()}
    analyze.touch_without_levels = any(  # type: ignore[attr-defined]
        getattr(fn, "touch_without_levels", False) for fn in analyzers.values())
    return analyze  # type: ignore[return-value]


def alt_models(sim: SimulationReport, name: str) -> dict[str, SimpleNamespace]:
    """Modelele cu ``path_outputs`` restrânse la varianta ``name`` (pentru ``summarize_execution``)."""
    prefix = name + ALT_SEP
    return {model: SimpleNamespace(path_outputs={h: {k[len(prefix):]: v for k, v in arrays.items() if k.startswith(prefix)}
                                                 for h, arrays in m.path_outputs.items()})
            for model, m in sim.models.items()}


def run_full_analysis(
    symbol: str,
    data_manager: DataManager,
    *,
    levels: TradeLevels | None = None,
    capital: float | None = None,
    risk_fraction: float = 0.01,
    max_position_fraction: float = 1.0,
    lot_size: float = 1.0,
    sim_config: SimulationConfig | None = None,
    risk_config: RiskEngineConfig | None = None,
    prompt_config: PromptConfig | None = None,
    window_bars: int | None = None,
    out_dir: Path | str = "reports",
    notes: str | None = None,
    copy_prompt: bool = True,
    force_refresh: bool = False,
    journal_db: Path | str | None = None,
    journal_info: Mapping[str, Any] | None = None,
    instrument: InstrumentConfig | None = None,
    replay: bool = True,
    replay_step: int = DEFAULT_STEP,
    replay_horizon: str | None = None,
    sensitivity: bool = True,
    moderate_drift: float = DEFAULT_MODERATE_DRIFT,
    cost_sources: ResolvedInstrument | None = None,
    shares_variant: SharesVariant | None = None,
    dividend_yield_pct: float | None = None,
    fx: FxRate | None = None,
    entry_mode: str | None = None,
    quote: Quote | None = None,
    notional: float | None = None,
    allocation: float | None = None,
    levels_grid: bool = False,
    bootstrap_check: bool = False,
    grid_stops: tuple[float, ...] | None = None,
    grid_r: tuple[float, ...] | None = None,
    runs_dir: Path | str | None = None,
    archive: bool = True,
    progress: Callable[[float, str], None] | None = None,
    data_note: str | None = None,
    prompt_lang: str | None = None,
    view: str | None = None,
    periods_auto: bool = False,
    data_age: bool = True,
    fx_fresh_days: int | None = None,
    display_report: bool = False,
    quote_currency: str | None = None,
) -> AnalysisResult:
    """Rulează analiza completă (:func:`compute_core`) și scrie raportul HTML + promptul în ``out_dir``.

    ``display_report`` (misiunea 27) = scrie și raportul cu sumele în moneda instrumentului (``<stem>_<COD>.html``,
    aceleași intrări refăcute în ``display_currency.displaying``; promptul rămâne în moneda contului), dacă moneda e
    cunoscută, diferită de cea a contului și cursul nu e „VECHI” (``display_currency.instrument_display``).

    ``fx_fresh_days`` (misiunea 22, E2) = pragul „curs proaspăt” din configurare (zile lucrătoare de la ultima închidere
    a perechii); ``None`` = cel al cursului (implicit ``fx.FX_FRESH_DAYS``). Schimbă doar gravitatea avertismentului de
    conversie și marcajul „VECHI”, nu cifrele.

    ``quote_currency`` (misiunea 36, E9) = moneda prețurilor dată manual (``GBp`` / ``GBP`` / ``USD`` / ``EUR``; câmpul
    din „Listă” sau ``--quote-currency``), prioritară față de rândul brokerului și de metadatele sursei din cache.

    Cu ``instrument``: nivelurile și dimensionarea sunt în moneda utilizatorului (prețul cotat × ``price_scale``),
    levierul CFD ridică plafonul poziției, iar fiecare traiectorie e executată după costuri (``instrument.py``).

    Cu țintă și stop (și ``replay=True``), același setup e rejucat pe istoricul real (``history_replay.py``) la
    orizontul ``replay_horizon`` (implicit orizontul focus al promptului, altfel cel mai lung simulat).

    Cu ``sensitivity=True`` (implicit), aceleași modele și aceleași șocuri sunt evaluate și cu derivele ``zero``,
    ``risk_free`` (rf din setări, 2% dacă e 0) și ``moderat`` (``moderate_drift``, ipoteză); rezultatele derivei alese
    nu se schimbă (``sensitivity.py``).

    ``shares_variant`` (``shares_compare.shares_variant``, doar pentru CFD) = aceeași poziție executată ca acțiuni
    reale pe aceleași traiectorii; analiza CFD rămâne identică.

    ``fx`` (``fx.fx_for``) = cursul pentru sumele în EUR la un instrument cotat în altă monedă: dimensionarea, costurile,
    marja și valoarea așteptată sunt convertite cu un curs fix (riscul valutar NU e modelat); prețurile, nivelurile și
    simularea rămân în moneda instrumentului. ``None`` = fără conversie (rezultate identice cu înainte).

    Prețul de start P0 (``basis.resolve_start``): ``entry_mode`` = ``market`` (P0 = prețul mediu al cotației ``quote``,
    altfel ultima închidere; cumpărarea la ask prin jumătatea de spread) sau ``limit`` (P0 = ``levels.entry``,
    rezultate condiționate de umplere); fără mod, intrarea la peste 1% de piață e o eroare. Simularea (S0),
    dimensionarea, R, pragul, EV și marja pornesc toate de la P0.

    ``dividend_yield_pct`` = randamentul din dividende dat de utilizator; altfel seria de dividende în numerar a sursei
    (``DataManager.load_dividends``, cu datele ex-dividend), altfel estimarea din prețul ajustat. Reținerea fiecărei
    părți (``dividend_withholding``: CFD din documente, acțiuni reale din documente / ``platform.toml`` cu starea) se
    scade la datele ex-dividend proiectate (``dividends.project_events``), altfel uniform pe an.

    ``notional`` = expunerea dată explicit (EUR; CLI ``--notional`` / ``--margin`` × levier), prioritară față de
    dimensionarea implicită. Fără stop și fără ea, un CFD primește o expunere conservatoare de 1× capitalul (fără levier),
    cu avertismentul „Fără stop” primul în raport, prompt, consolă și aplicație.

    Cu ``archive=True`` (implicit), raportul și promptul sunt copiate și în ``runs_dir`` (``run_archive``: implicit
    ``QUANT_RISK_RUNS_DIR`` sau ``out/runs``), într-un director cu data, simbolul și hash-ul argumentelor, plus un rând
    în ``index.csv``; raportul din ``out_dir`` rămâne „ultima rulare”.

    ``cost_sources`` (din ``broker.resolve_instrument_config``) = de unde vin costurile lui ``instrument``: raportul și
    promptul listează brokerul, data datelor de cost și proveniența fiecărui cost; avertismentele lui (date vechi,
    instrument lipsă, spread doar minim) apar primele, ca celelalte avertismente.

    Raises:
        DataManagerError, RiskEngineError, SimulationError, ValueError: vezi modulele respective.
    """
    levels = levels or TradeLevels()
    if allocation is not None and levels.stop is not None:  # misiunea 36 (E7): alocarea e doar fără stop
        raise ValueError(_t("pipeline.allocation_with_stop"))
    # prețul pieței (ultima închidere, în moneda utilizatorului) e necesar înaintea dimensionării: P0 e baza tuturor
    scale = instrument.scale if instrument is not None else 1.0
    loaded_first = data_manager.load(symbol, force_refresh=force_refresh)
    require_history(symbol, extract_close(loaded_first.frame), data_manager)  # misiunea 40 (E4, F6)
    if periods_auto:  # barele pe an din simbol și din date (misiunea 15, A13-11: cripto, serii cu bare în weekend)
        sim_config, risk_config = with_periods(
            sim_config or SimulationConfig(), risk_config or RiskEngineConfig(),
            periods_per_year_for(symbol, data_manager.config.interval, frame=loaded_first.frame))
    check_memory(sim_config or SimulationConfig())  # misiunea 15 (A13-26): înaintea dividendelor și a simulării
    # calitatea și vârsta datelor (misiunea 15, A13-09 / A13-10): doar avertismente, cifrele nu se schimbă;
    # ``data_age=False`` = fără vârstă (misiunea 19: demo-ul, pe date SINTETICE cu date fixe, începea cu „Date
    # expirate … decizia e blocată”; datele lui sunt marcate „date de probă” prin ``data_note``)
    data_notes = data_quality.notices(symbol, loaded_first.frame, (sim_config or SimulationConfig()).calibration_years,
                                      loaded_first.dropped, check_age=data_age,
                                      source=data_manager.dividend_source(symbol), **incomplete_args(symbol, loaded_first))
    last_user = float(extract_close(loaded_first.frame).iloc[-1]) * scale
    start = resolve_start(levels.entry, last_user, quote, entry_mode)
    if levels.stop is not None and levels.stop >= start.price:  # misiunea 29: mesajul în limbaj simplu (doar long)
        raise basis.LevelOrderError(_t("pipeline.run_full_analysis.stopul_nu_e", stop=levels.stop, price=start.price,
                                       mode_labels=basis.MODE_LABELS[start.mode]))
    if levels.target is not None and levels.target <= start.price:
        raise basis.LevelOrderError(_t("pipeline.run_full_analysis.tinta_nu_e", target=levels.target,
                                       price=start.price, mode_labels=basis.MODE_LABELS[start.mode]))
    levels = TradeLevels(start.price, levels.target, levels.stop)
    force_refresh = False  # datele sunt deja la zi
    rates = scenario_rates((sim_config or SimulationConfig()).risk_free_rate, moderate_drift) if sensitivity else None
    # misiunea 35 (D1): moneda din rândul brokerului înaintea sufixului — aceeași funcție ca linia de comandă, scanarea
    # și aplicația (un ETF londonez în USD nu mai e „GBP în pence”); ``cost_sources`` e citit fără a cere tipul lui
    # misiunea 36 (E9): și valoarea manuală și moneda raportată de sursă (metadatele cache-ului), aceeași funcție
    # (revizuirea M36, r5) rândul REAL al brokerului (``row_currency``), nu moneda dedusă de profil din sufix
    resolved_currency = resolve_currency(symbol, getattr(cost_sources, "row_currency", None),
                                         loaded_first.source_currency, quote_currency)
    currency = resolved_currency.quote
    if fx is not None and fx.base != currency.code:  # un apelant a cerut cursul altei monede decât a instrumentului
        raise ValueError(_t("pipeline.fx_currency_mismatch", base=fx.base, code=currency.code or "?"))
    # EUR pentru 1 unitate a prețurilor date (pence fără --price-scale 0.01 → cursul lirei / 100)
    if fx is not None:  # vârsta cursului față de data prețurilor („VECHI” peste FX_STALE_DAYS) și față de azi
        # (misiunea 22, E2: peste ``fx_fresh_days`` zile lucrătoare de la ultima închidere a perechii = „VECHI”)
        fx = fx.checked_against(loaded_first.frame.index[-1], today=data_quality.today() if data_age else None,
                                fresh_days=fx_fresh_days)
    fx_rate = account_rate(currency, instrument, fx)
    sizing: PositionSizing | None = None
    sizing_example = False
    if levels.entry is not None and levels.stop is not None:
        # fără capital: poziția EXEMPLU pe contul nominal, tot după riscul la stop (nu tot capitalul); sumele în EUR
        sizing_example = capital is None
        if notional is not None and instrument is not None:  # misiunea 35 (C2): expunerea dată, prioritară
            sizing = explicit_sizing(instrument, levels, NOMINAL_CAPITAL if capital is None else capital, notional,
                                     risk_fraction, max_position_fraction, lot_size, fx_rate)
        else:
            sizing = executable_sizing(instrument, levels, NOMINAL_CAPITAL if capital is None else capital,
                                       risk_fraction, max_position_fraction, lot_size, fx_rate)
        if (instrument is not None and instrument.lot_step is None and instrument.fractional
                and abs(lot_size - FRACTIONAL_LOT) < 1e-12):  # misiunea 15 (A13-32): pasul nu vine din profil
            sizing = replace(sizing, step_assumed=True)
        if cfd_only_market(symbol) is not None:  # misiunea 31: indici / valute / mărfuri → „unități”
            sizing = replace(sizing, share_units=False)
    run = None
    if instrument is not None:
        run = InstrumentRun(instrument, levels, capital, sizing.shares if sizing else None, max_position_fraction,
                            risk_fraction=risk_fraction,
                            sized_by_risk=risk_fraction if sizing is not None and notional is None else None,
                            price_label=currency.price_label(instrument.price_scale), fx_rate=fx_rate,
                            margin_warning_level=cost_sources.margin_warning_level if cost_sources is not None else None,
                            notional=notional, allocation=allocation,
                            quote_unit=major_unit_factor(currency, instrument))
    floor_cfg = cost_sources.floor_config() if cost_sources is not None else None
    if run is not None and floor_cfg is not None:
        run.alternatives["spread_floor"] = floor_cfg  # aceeași poziție, spread-ul la minimul brokerului
    if run is not None and shares_variant is not None and instrument is not None and instrument.is_cfd:
        run.alternatives["shares"] = shares_variant.config  # aceeași poziție, ca acțiuni reale
    # dividendele (misiunea 5): seria în numerar a sursei (cu datele ex-dividend), altfel estimarea din prețul ajustat;
    # reținerea fiecărei părți (CFD: documente; acțiuni reale: documente / platform.toml, cu stare) la datele ex-dividend
    # proiectate în orizont, altfel uniform pe an. Creditul brut e în prețul ajustat.
    div_yield, projected, withholding, main_w, csv_no_dividends, dividends_stale = apply_dividends(
        run, data_manager, symbol, loaded_first.frame, instrument, cost_sources, currency, sim_config, fx_rate,
        dividend_yield_pct)
    sim_levels = scale_levels(levels, 1 / instrument.scale) if instrument else levels  # în unitatea datelor
    labels = list((sim_config or SimulationConfig()).horizons)
    pre_focus = (prompt_config or PromptConfig()).focus_horizon
    pre_focus = pre_focus if pre_focus in labels else labels[-1]
    analyzers: dict[str, PathAnalyzer] = {}
    if run is not None and levels.target is not None and levels.stop is not None:
        analyzers[BREAKEVEN_KEY] = make_breakeven_analyzer(lambda: run.plan)
    markup = cost_sources.spread_floor if cost_sources is not None else None
    if run is not None and "shares" in run.alternatives:  # grila spread-ului de piață, pe aceleași traiectorii
        analyzers[GRID_KEY] = make_grid_analyzer(lambda: run.plan, lambda: run.alternatives.get("shares"),
                                                 markup or 0.0, pre_focus)
    grid_cells: tuple = ()
    grid_sigma = 0.0
    if levels_grid and run is not None:  # grila de niveluri: pe aceleași traiectorii, fără simulări în plus
        frame_close = extract_close(loaded_first.frame)
        n_cal = int(round((sim_config or SimulationConfig()).calibration_years
                          * (sim_config or SimulationConfig()).periods_per_year))
        rets = np.diff(np.log(frame_close.to_numpy(dtype=float)[-(n_cal + 1):]))
        grid_sigma = float(np.std(rets, ddof=1)) if rets.size > 1 else 0.0
        grid_cells = lg.define_cells(grid_sigma, grid_stops or lg.DEFAULT_STOPS_K, grid_r or lg.DEFAULT_R)
        analyzers[lg.GRID_KEY] = lg.make_grid_analyzer(lambda: run.plan, pre_focus, grid_cells)
    path_analyzer = None
    if len(analyzers) == 1 and BREAKEVEN_KEY in analyzers:
        path_analyzer = analyzers[BREAKEVEN_KEY]  # ca înainte: rezultatul derivei direct în ModelResult.analysis
    elif analyzers:
        path_analyzer = combine_analyzers(analyzers)
    def stage(fraction: float, text: str) -> None:  # progresul pentru interfață (nu influențează cifrele)
        if progress is not None:
            progress(fraction, text)

    core = compute_core(
        symbol, data_manager, levels=sim_levels, sim_config=sim_config, risk_config=risk_config,
        window_bars=window_bars, force_refresh=force_refresh, path_hook_factory=run.hook_factory if run else None,
        scenarios=rates, path_analyzer=path_analyzer, start_price=start.price / scale,
        progress=((lambda f, t: progress(SIM_SHARE * f, _t("pipeline.run_full_analysis.simulare", t=t)))
                  if progress is not None else None),
    )
    stage(SIM_SHARE + 0.02, _t("pipeline.run_full_analysis.executia_pozitiilor_cost"))
    close, risk, sim = core.close, core.risk, core.simulation
    execution = run.report(sim) if run else None
    execution_close = close_execution(sim, run.plan if run else None)
    focus_h = (prompt_config or PromptConfig()).focus_horizon
    focus_h = focus_h if focus_h in sim.horizon_labels else sim.horizon_labels[-1]
    spread_check = None
    if run is not None and execution is not None and cost_sources is not None and "spread_floor" in run.alt_plans:
        floor_rep = run.alt_report("spread_floor", sim)
        spread_check = spread_floor_check(cost_sources, execution, floor_rep, focus_h) if floor_rep else None
    shares_cmp = None
    if run is not None and execution is not None and shares_variant is not None and "shares" in run.alt_plans:
        shares_rep = run.alt_report("shares", sim)
        if shares_rep is not None:
            rf_cfg = sim.config.risk_free_rate
            grid = None
            if GRID_KEY in analyzers and run.plan is not None:
                grid = summarize_grid(sim, run.plan, run.alternatives["shares"], markup or 0.0, markup is not None,
                                      pre_focus, execution.planned_loss_at_stop)
            shares_cmp = build_comparison(
                execution, shares_rep, sim, shares_variant, focus=focus_h, max_position_fraction=max_position_fraction,
                risk_free_rate=rf_cfg if rf_cfg > 0 else DEFAULT_SCENARIO_RF,
                rf_note="" if rf_cfg > 0 else _t("pipeline.run_full_analysis.configurarea_are_0"),
                rf_config=rf_cfg, grid=grid)
            if shares_cmp is not None and financing_unknown(instrument, cost_sources):  # revizuirea M36 (r4)
                shares_cmp = replace(shares_cmp, cfd_financing_unknown=True)
            shares_cmp = replace(shares_cmp, dividends=DividendInfo(
                div_yield,
                cost_sources.dividend_rule if cost_sources is not None else None,
                cost_sources.dividend_policy if cost_sources is not None else None,
                country_of(symbol), shares_cmp.shares_plan.notional, broker_known=cost_sources is not None,
                cfd_withholding=withholding["cfd"], shares_withholding=withholding["shares"], projected=projected))
    not_payable = None
    if shares_cmp is not None and not shares_cmp.executable:  # nicio cifră pentru o cantitate neexecutabilă
        not_payable = (_t("pipeline.run_full_analysis.comparatia_cu_actiunile",
                          committed_shares=dcur.money(shares_cmp.committed_shares),
                          limit=dcur.money(shares_cmp.limit), committed_cfd=dcur.money(shares_cmp.committed_cfd),
                          cur=dcur.CUR))
        shares_cmp = None
    sens = summarize_sensitivity(sim, execution)
    boot_chk = None
    has_levels = levels.target is not None and levels.stop is not None
    want_boot = bootstrap_check and run is not None and run.plan is not None and has_levels
    if want_boot and not replay:  # simulări SEPARATE doar ale bootstrap-ului; analiza nu se schimbă
        stage(0.72, _t("pipeline.run_full_analysis.verificarile_bootstrap_u"))  # cu rejucare: o singură dată, mai jos
        boot_chk = run_checks(core.frame, sim, execution, run.plan, sim_levels, pre_focus, None)
    grid = (lg.summarize(sim.models, grid_cells, pre_focus, grid_sigma, start.price, grid_stops or lg.DEFAULT_STOPS_K,
                         grid_r or lg.DEFAULT_R, sim.config.n_paths) if grid_cells else None)
    replay_result: ReplayResult | None = None
    replay_alt: ReplayResult | None = None
    replay_cmp: SimulationComparison | None = None
    if replay and has_levels:
        stage(0.72, _t("pipeline.run_full_analysis.rejucarea_istorica"))
        focus = (prompt_config or PromptConfig()).focus_horizon
        # aceeași metodă a nivelurilor ca simularea (comparația e corectă), plus cealaltă metodă pentru tabelul alăturat
        replay_result = replay_for_analysis(close, sim, step=replay_step, horizon_label=replay_horizon, focus=focus,
                                            plan=run.plan if run else None, frame=core.frame)
        other = "close" if sim.config.levels_mode == "intraday" else "intraday"
        replay_alt = replay_for_analysis(close, sim, step=replay_step, horizon_label=replay_horizon, focus=focus,
                                         plan=run.plan if run else None, frame=core.frame, levels_mode=other)
        if (data_manager.saved_source(symbol) or (None,) * 4)[3]:  # misiunea 40 (E4, F8): CSV fără Adj Close
            replay_result, replay_alt = (replace(replay_result, prices="unadjusted"),
                                         replace(replay_alt, prices="unadjusted"))
        replay_cmp = compare_with_simulation(replay_result, sim)
        if want_boot:  # înainte se rula o dată fără rejucare și se arunca rezultatul: aceleași cifre, jumătate din timp
            stage(0.8, _t("pipeline.run_full_analysis.verificarile_bootstrap_u"))
            intr, clo = ((replay_result, replay_alt) if replay_result.levels_mode == "intraday"
                         else (replay_alt, replay_result))
            boot_chk = run_checks(core.frame, sim, execution, run.plan, sim_levels, pre_focus, intr, clo)
    notes_instr: tuple[str, ...] = ()
    if instrument is not None:  # în registrul de avertismente (o singură dată, cu gravitate)
        notes_instr = tuple(symbol_notes(symbol, instrument, currency) + [w for w in run.warnings or []
                                                                           if not w.startswith(t("alerts.match.no_stop"))]
                            + instrument_warnings(instrument))
    no_stop = [w for w in (run.warnings or []) if w.startswith(t("alerts.match.no_stop"))] if run is not None else []
    plan = run.plan if run else None
    cost_warnings = list(cost_sources.warnings) if cost_sources is not None else []
    urgent = [w for w in cost_warnings if w.startswith(broker.CLOSE_ONLY_PREFIX)]  # „close only”: primul avertisment
    unit = currency.price_label(instrument.price_scale if instrument is not None else None)
    start_notice = start.notice(unit)
    rough = None
    if sim.config.n_paths < DECISION_PATHS:
        rough = (_t("pipeline.run_full_analysis.estimare_grosiera_traiec", n_paths=sim.config.n_paths,
                    decision_paths=DECISION_PATHS, p1=(DECISION_PATHS / sim.config.n_paths) ** 0.5))
    notices = urgent + no_stop + data_notes + ([start_notice] if start_notice else []) + list(
        analysis_notices(currency, plan, sizing_example and notional is None, risk_fraction, fx,
                         unconverted_warning(symbol, resolved_currency))) + (
        [rough] if rough else [])
    notices += [m] if (m := closeout_at_entry_text(plan)) else []  # misiunea 40 (E2): blochează decizia
    notices += [m] if (m := margin_use_notice(plan)) else []
    # misiunea 41 (F6): un capital neobișnuit de mare (o greșeală de tastare?) — avertisment, nu blocare
    notices += [m] if (m := capital_warning(capital, cur=dcur.CUR, wrap=dcur.money)) else []
    notices += [n] if (n := min_order_notice(cost_sources, plan)) else []  # misiunea 30
    notices += [w for w in cost_warnings if w not in urgent]
    notices += [not_payable] if not_payable else []
    notices += [n] if (n := dividend_asymmetry_notice(shares_cmp.dividends if shares_cmp is not None else None)) else []
    notices += [n] if (n := withholding_notice(main_w, instrument, symbol, div_yield, cost_sources)) else []
    notices += [loaded_first.warning] if loaded_first.local_file and loaded_first.warning else []  # misiunea 38 (E5)
    # misiunea 40 (E4, F5): CSV-ul prețurilor salvate nu e în rulare, iar reconstruirea din altă sursă a eșuat
    notices += [loaded_first.warning] if (loaded_first.stale and loaded_first.warning and not loaded_first.local_file
                                          and data_manager.source_gone(symbol)) else []
    notices += [loaded_first.source_note] if loaded_first.source_note else []  # misiunea 39 (E4)
    notices += [loaded_first.unread_note] if loaded_first.unread_note else []  # misiunea 41 (N1): CSV-ul necitit
    notices += [csv_dividends_notice(symbol)] if csv_no_dividends else []  # misiunea 35 (K22)
    notices += [dividends_stale] if dividends_stale else []  # misiunea 38 (E4)
    notices += [n] if (n := fx_stale_notice(fx)) else []
    notices += [n] if (n := fx_local_notice(fx)) else []  # misiunea 38 (E5)
    notices += [n] if (n := data_warning(symbol, resolved_currency)) else []  # misiunea 36 (E9)
    notices += [fx.manual_warning] if fx is not None and fx.manual_warning else []  # misiunea 22 (E4)
    notices += [n] if (n := bootstrap_bias_notice(execution, focus_h, sim.config.drift_mode, sim)) else []
    notices += [n] if (n := stop_dividend_notice(start.price, levels.stop, projected,
                                                 instrument.scale if instrument else 1.0, unit)) else []
    notices += [n] if (n := no_financing_notice(instrument, cost_sources)) else []  # misiunea 36 (E3, K1)
    net_caveat = (_t("pipeline.optimistic_net", hint=hint("spread")) if execution is not None and instrument is not None
                  and instrument.spread_entry == 0 and instrument.spread_exit == 0 else None)
    notices += [n] if (n := lg.selection_notice(grid)) else []
    stage(0.9, _t("pipeline.run_full_analysis.volatilitatea_recenta_de"))
    vcheck = vol_check(risk, sim)
    vol_sens = None
    if (warning := vol_warning(vcheck)) is not None:
        notices.append(warning)
        vol_sens = gbm_recent_sensitivity(close, sim_levels, sim, risk, plan, focus_h)
    # registrul: avertismentele de sus + ale simulării, ale ferestrei de risc, ale dimensionării și ale instrumentului
    window = [_t("pipeline.run_full_analysis.fereastra_de_risc", start=risk.start, end=risk.end, text=w)
              for w in risk.warnings]  # un singur șablon (refăcut întreg în limba promptului, vezi mai jos)
    alerts = build_alerts(notices + list(sim.warnings) + window
                          + list(sizing.warnings if sizing is not None else []) + list(notes_instr))
    notices = list(alerts.texts)
    banner: tuple[str, ...] = ()
    if cost_sources is not None:  # sursa costurilor, cu override-urile manuale active (și ale variantei „acțiuni”)
        banner = tuple(cost_banner_lines(cost_sources, shares_variant.resolved if shares_variant is not None else None))
    level_ctx = level_context(core.frame, sim)
    breakeven = summarize_breakeven(sim, close)

    # antetul obligatoriu, faptele fixe ale promptului și „ce trebuie să fie adevărat” (aceleași în raport și prompt)
    n_cal = int(sim.calibration.get("n_returns", 0))
    window = (close.index[max(0, len(close) - n_cal - 1)], close.index[-1]) if n_cal else None
    header = tuple(header_items(sim, start, instrument, plan, cost_sources, unit, window, alerts,
                                extra=dividend_header(instrument, div_yield, projected, main_w, currency.price_label(None)),
                                currency_item=currency_header(currency, fx, resolved_currency),
                                fx_rate=fx_rate if fx else None, source_item=price_source_item(symbol, data_manager)))
    fx_lines = tuple(fx_sensitivity_lines(fx_sensitivity(execution, focus_h, fx)))
    facts = tuple(facts_block(instrument, cost_sources, sim.config.drift_mode))
    exp = build_expectancy(sim, execution)
    must = tuple(must_be_true_lines(breakeven, exp, focus_h, sim.config.drift_mode))
    # probabilitățile mici (misiunile 12 și 12.1): aceleași câmpuri ca ReportInputs de mai jos, deci aceleași secțiuni
    # și același domeniu ca raportul
    small = tail_note.assess_analysis(SimpleNamespace(
        simulation=sim, execution=execution, execution_close=execution_close, level_context=level_ctx,
        levels_grid=grid, bootstrap_check=boot_chk, replay=replay_result, replay_comparison=replay_cmp),
        (prompt_config or PromptConfig()).focus_horizon)
    # „Pe scurt” în orice analiză (misiunea 12.3): și fără țintă / stop / plan de execuție sau cu decizia blocată
    plain = build_plain_summary(sim, execution, alerts, cost_sources, focus_h, tail=small, unit=unit,
                                scale=instrument.scale if instrument is not None else 1.0)
    if view not in VIEWS:  # „Simplu” la primele rulări (numărate în istoricul rulărilor), apoi „Detaliat”
        view = default_view(run_count(runs_dir) if archive else FIRST_RUNS_SIMPLE)

    stage(0.95, _t("pipeline.run_full_analysis.raportul_si_promptul"))
    lang_now = i18n.current()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = report_stem(symbol, close.index[-1])
    # misiunea 27: graficul din „Simplu”, desenat o dată, același în raport și în aplicație
    simple_png = simple_chart(sim, (prompt_config or PromptConfig()).focus_horizon) if plain is not None else None
    inputs = ReportInputs(
            symbol=symbol,
            close=close,
            simulation=sim,
            risk=risk,
            sizing=sizing,
            capital=NOMINAL_CAPITAL if sizing_example else capital,
            risk_fraction=risk_fraction if sizing is not None and notional is None else None,  # None: expunerea dată
            notes=notes,
            instrument=instrument,
            execution=execution,
            instrument_notes=notes_instr,
            replay=replay_result,
            replay_comparison=replay_cmp,
            sensitivity=sens,
            focus=(prompt_config or PromptConfig()).focus_horizon,
            notices=tuple(notices),
            level_context=level_ctx,
            currency=currency,
            capital_example=sizing_example,
            breakeven=breakeven,
            replay_alt=replay_alt,
            execution_close=execution_close,
            cost_sources=cost_sources,
            spread_floor_check=spread_check,
            vol_sensitivity=vol_sens,
            shares_comparison=shares_cmp,
            cost_banner=banner,
            fx_line=fx_scope_line(fx) if fx is not None else None,
            fx_rate=fx_rate,
            start=start,
            header=header,
            must_be_true=must,
            alerts=alerts,
            fx_lines=fx_lines,
            levels_grid=grid,
            bootstrap_check=boot_chk,
            net_caveat=net_caveat,
            data_note=data_note,
            plain=plain,
            view=view,
            simple_chart=simple_png,
            generated_at=datetime.now(),
        )
    html = build_report_html(inputs)
    html_path = out / f"{stem}.html"
    html_path.write_text(html, encoding="utf-8")
    # misiunea 27: aceleași intrări, cu sumele în moneda instrumentului (doar afișare: textele refăcute din rețete,
    # cu același curs ca analiza; nicio cifră calculată din nou)
    display = dcur.instrument_display(currency, fx)
    display_path = None
    if display_report and display.display is not None:
        with dcur.displaying(display.display):
            html_d = build_report_html(replace(i18n.relang_deep(inputs, lang_now),
                                               display_status=dcur.status_text(display, "instrument")))
        display_path = out / f"{stem}_{display.display.code}.html"
        display_path.write_text(html_d, encoding="utf-8")

    prompt_path = out / f"{stem}_prompt.txt"
    generator = PromptGenerator(prompt_config, fallback_path=prompt_path)
    prompt_result: PromptResult | None = None
    # promptul poate fi în altă limbă decât interfața (raportul): textele deja calculate (avertismente, antet, surse,
    # etichete) se refac în limba promptului din rețetele lor (i18n.Text), fără o a doua simulare
    p_lang = i18n.check_lang(prompt_lang) if prompt_lang else i18n.current()
    p_args: dict[str, Any] = dict(
        simulation=sim, sizing=sizing, instrument=instrument, execution=execution, replay=replay_result,
        replay_comparison=replay_cmp, sensitivity=sens, notices=notices, level_context=level_ctx, currency=currency,
        sizing_example=sizing_example, breakeven=breakeven, replay_alt=replay_alt, execution_close=execution_close,
        cost_sources=cost_sources, spread_floor_check=spread_check, vol_sensitivity=vol_sens,
        shares_comparison=shares_cmp, cost_banner=banner, fx_line=fx_scope_line(fx) if fx is not None else None,
        start=start, header=header, facts=facts, must_be_true=must, alerts=alerts, fx_lines=fx_lines,
        levels_grid=grid, bootstrap_check=boot_chk, net_caveat=net_caveat, data_note=data_note)
    p_risk, p_notes = risk, notes
    with i18n.using(p_lang):
        if p_lang != lang_now:
            p_args = i18n.relang_deep(p_args, p_lang)
            p_args["alerts"] = build_alerts(list(p_args["alerts"].texts))  # gravitatea, în limba promptului
            p_args["notices"] = list(p_args["alerts"].texts)
            p_risk, p_notes = i18n.relang_deep(risk, p_lang), i18n.relang_deep(notes, p_lang)
        if copy_prompt:
            prompt_result = generator.generate_and_copy(p_risk, symbol, p_notes, **p_args)
            text = prompt_result.text
        else:
            text = generator.build(p_risk, symbol, p_notes, **p_args)
    prompt_path.write_text(text, encoding="utf-8")
    if progress is not None:
        progress(1.0, _t("pipeline.run_full_analysis.raport_si_prompt"))
    archived, archive_warning = None, None
    if archive:  # istoricul rulărilor: o copie per rulare, fără suprascriere; un eșec nu oprește analiza
        h_ev = exp.get(focus_h) if exp is not None else None
        run_args = {
            "symbol": symbol, "as_of": f"{sim.as_of:%Y-%m-%d}", "entry": start.entry, "target": levels.target,
            "stop": levels.stop, "entry_mode": start.mode,
            "quote": [quote.bid, quote.ask] if quote is not None else None, "capital": capital,
            "risk": risk_fraction, "max_position": max_position_fraction, "notional": notional,
            "instrument": asdict(instrument) if instrument is not None else None,
            "broker": cost_sources.broker if cost_sources is not None else None,
            "simulation": {k: getattr(sim.config, k) for k in ("n_paths", "seed", "drift_mode", "risk_free_rate",
                                                               "calibration_years", "levels_mode", "models",
                                                               "horizons")},
        }
        run_summary = {
            "start_price": round(start.price, 6), "entry_mode": start.mode,
            "instrument": instrument.kind if instrument is not None else "", "n_paths": sim.config.n_paths,
            "seed": sim.config.seed, "drift": sim.config.drift_mode, "focus": focus_h,
            "ev_eur": round(h_ev.ev_eur, 2) if h_ev is not None else None,
            "ev_se_eur": round(h_ev.ev_se, 2) if h_ev is not None and h_ev.ev_se is not None else None,
            "p_target_first": round(h_ev.prob_target_first, 4) if h_ev is not None and h_ev.prob_target_first is not None
            else None,
            "threshold": round(h_ev.threshold_net, 4) if h_ev is not None and h_ev.threshold_net is not None else None,
        }
        try:
            extra = ({display_report_file(display.display.code): display_path}
                     if display_path is not None and display.display is not None else None)
            archived = archive_run(symbol, html_path, prompt_path, run_args, run_summary, directory=runs_dir,
                                   extra=extra)
        except OSError as exc:
            archive_warning = _t("pipeline.run_full_analysis.rularea_nu_a", exc=exc)
            logger.warning(archive_warning)
    logger.info(_t("pipeline.run_full_analysis.raport_s"), html_path)
    journal_warning = None
    if journal_db is not None:  # un eșec al jurnalului nu oprește analiza
        info = {"source": "analyze", "interval": data_manager.config.interval,
                "instrument_kind": instrument.kind if instrument else None, **(journal_info or {})}
        if cost_sources is not None:
            info["broker"] = cost_sources.broker
        journal_warning = try_record(journal_db, symbol, sim, risk, sim_levels, info)  # niveluri în unitatea datelor
    return AnalysisResult(symbol, risk, sim, sizing, html_path, text, prompt_result, prompt_path, journal_warning,
                          execution, notes_instr, replay_result, replay_cmp, sens, currency, tuple(notices), level_ctx,
                          sizing_example, breakeven, replay_alt, execution_close, cost_sources, spread_check, vcheck,
                          vol_sens, shares_cmp, banner, start, alerts, header, archived, archive_warning, fx, grid,
                          boot_chk, must, plain, simple_png, display, display_path, inputs)


#: Partea simulării din bara de progres (restul: execuție, rejucare, verificări, raport).
SIM_SHARE = 0.7
#: Bootstrap vs GBM: diferența rezultatului brut mediu, în erori standard, peste care apare avertismentul.
BOOTSTRAP_BIAS_SE = 3.0


def bootstrap_bias_notice(execution: Any, horizon: str, drift_mode: str, sim: Any) -> str | None:
    """La derivă zero, brutul bootstrap diferit de brutul GBM (martingal) cu peste ``BOOTSTRAP_BIAS_SE`` erori standard
    = înclinare dependentă de traiectorie (nu derivă); ``None`` altfel."""
    from bootstrap_checks import control_z, effective_drift, gbm_control  # local: ``bootstrap_checks`` importă simularea

    config = getattr(sim, "config", None)
    mode = effective_drift(config) if config is not None else drift_mode  # revizuirea E3: rata fără risc 0 = derivă zero
    if execution is None or mode != "zero":
        return None
    g = execution.stats.get("gbm", {}).get(horizon)
    b = execution.stats.get("bootstrap", {}).get(horizon)
    if g is None or b is None or g.mean_gross is None or b.mean_gross is None:
        return None
    se = float(np.hypot(g.gross_se or 0.0, b.gross_se or 0.0))
    diff = b.mean_gross - g.mean_gross
    if se <= 0 or abs(diff) <= BOOTSTRAP_BIAS_SE * se:
        return None
    # verificarea reparațiilor E3: la „rata fără risc” 0, deriva zero e numită ca atare (antetul spune „rata fără risc”)
    at_zero = _t("pipeline.bootstrap_bias.at_zero" + ("_rf" if drift_mode == "risk_free"
                                                      or getattr(config, "drift_mode", None) == "risk_free" else ""))
    if gbm_control(g.mean_gross, g.gross_se, mode) == "failed":  # misiunea 40 (E3): nici martorul GBM nu e ≈ 0
        flat = not g.gross_se  # toate traiectoriile GBM cu același brut: nu e întâmplarea; brutul cu toate zecimalele
        return _t("pipeline.bootstrap_bias.gbm_failed" + ("_flat" if flat else ""), horizon=horizon,
                  mean_gross=fmt_signed(dcur.money(b.mean_gross)),
                  mean_gross2=fmt_signed(dcur.money(g.mean_gross), 6 if flat else 2), p1=abs(diff) / se,
                  z=control_z(g.mean_gross, g.gross_se), at_zero=at_zero, cur=dcur.CUR)
    plan = getattr(execution, "plan", None)
    key = ("pipeline.bootstrap_bias.at_open" if closed_at_open(plan, b, sim) else {  # misiunea 41: acțiunile, fără închidere
        "cfd": "pipeline.bootstrap_bias.bootstrap_rezultatul_bru",
        "shares": "pipeline.bootstrap_bias.bootstrap_rezultatul_bru_shares",
        "no_stop": "pipeline.bootstrap_bias.bootstrap_rezultatul_bru_no_stop"}[bias_exits(plan)])
    return (_t(key, horizon=horizon,
               mean_gross=fmt_signed(dcur.money(b.mean_gross)), mean_gross2=fmt_signed(dcur.money(g.mean_gross)),
               p1=abs(diff) / se, at_zero=at_zero, cur=dcur.CUR))


def stop_dividend_notice(start_price: float, stop: float | None, projected: Any, scale: float,
                         unit: str = "") -> str | None:
    """Stopul mai aproape de intrare decât dividendul brut estimat al următoarei date ex-dividend din orizont."""
    if stop is None or not projected:
        return None
    nxt = projected[0]
    dist, amount = start_price - stop, nxt.amount * scale
    if dist >= amount:
        return None
    u = " " + unit if unit else ""  # păstrează rețeta textului (misiunea 38, E3)
    return (_t("pipeline.stop_dividend_notice.stop_mai_aproape", dist=dist, u=u, ex_date=nxt.ex_date, amount=amount))


def major_unit_factor(currency: QuoteCurrency, instrument: InstrumentConfig | None) -> float:
    """Unitatea principală a monedei (GBP) pentru 1 unitate a prețurilor date: 0,01 la pence fără ``--price-scale
    0.01``, altfel 1. Misiunea 22 (E5): aceeași regulă pentru curs (:func:`account_rate`) și pentru valoarea minimă per
    tranzacție a brokerului (dată în GBP)."""
    pence = currency.minor_unit and (instrument is None or abs(instrument.scale - 0.01) > 1e-12)
    return 0.01 if pence else 1.0


def account_rate(currency: QuoteCurrency, instrument: InstrumentConfig | None, fx: FxRate | None) -> float:
    """EUR pentru 1 unitate a prețurilor date (pence fără ``--price-scale 0.01`` → cursul lirei / 100); 1 fără curs."""
    if fx is None:
        return 1.0
    return fx.rate * major_unit_factor(currency, instrument)


def executable_sizing(instrument: InstrumentConfig | None, levels: TradeLevels, capital: float, risk_fraction: float,
                      max_position_fraction: float, lot_size: float, fx_rate: float = 1.0) -> PositionSizing:
    """Dimensionarea după risc (``sizing.size_position``, sumele în EUR), limitată ca totalul plătit la intrare
    (``instrument.entry_cash``: valoare + spread + comision + taxe + conversie, la CFD marja + costuri) să încapă în
    capital × plafonul poziției. O limitare apare ca avertisment „Limitat de capital” cu riscul efectiv; cantitatea
    afișată e cea simulată (nu se arată niciodată cifre pentru o cantitate neexecutabilă)."""
    assert levels.entry is not None and levels.stop is not None
    money = levels if fx_rate == 1.0 else TradeLevels(levels.entry * fx_rate, None, levels.stop * fx_rate)
    leverage = instrument.effective_leverage if instrument is not None else 1.0
    s = size_position(capital, money, risk_fraction, max_position_fraction, lot_size, leverage)
    if instrument is None or s.shares <= 0:
        return s
    spot_eur = levels.entry * fx_rate
    budget = capital * max_position_fraction
    afford = max_affordable_units(instrument, spot_eur, budget, lot_size)
    if s.shares <= afford + 1e-12:
        return s
    risk_eur = afford * (levels.entry - levels.stop) * fx_rate
    note = capital_limited_notice(instrument, s.shares, afford, spot_eur, budget, capital, risk_eur, risk_fraction)
    notional = afford * spot_eur
    zero = () if afford > 0 else (_t("pipeline.executable_sizing.pozitia_calculata_este"),)
    return replace(s, shares=afford, notional=notional, position_fraction=notional / capital, risk_amount=risk_eur,
                   risk_fraction_actual=risk_eur / capital, capped=True, warnings=s.warnings + (note,) + zero)


def no_financing_notice(cfg: InstrumentConfig | None, cost_sources: Any) -> str | None:
    """Misiunea 36 (E3, K1): un CFD fără profil de broker cu finanțarea 0 (neconfigurată) — cifrele „după costuri”
    sunt optimiste. Pe calea profilului avertismentul „swap necunoscut” există deja (aceeași regulă, ``swap_unknown``)."""
    if cost_sources is not None or not financing_unknown(cfg, None):
        return None
    return _t("pipeline.no_financing", hint=hint("financing"))


def explicit_sizing(instrument: InstrumentConfig, levels: TradeLevels, capital: float, notional: float,
                    risk_fraction: float, max_position_fraction: float, lot_size: float,
                    fx_rate: float = 1.0) -> PositionSizing:
    """Misiunea 35 (C2): expunerea dată explicit (``--notional`` / ``--margin`` × levier, EUR la prețul de start),
    prioritară și lângă un stop (înainte era ignorată fără avertisment). Cantitatea = expunerea / prețul de start,
    rotunjită în jos la pas și limitată ca totalul plătit la intrare să încapă în capital × plafon („Limitat de
    capital”, ca :func:`executable_sizing`). Riscul la stop e cel EFECTIV; peste bugetul de risc (``risk_fraction``
    din capital) un avertisment „înșală”.

    Raises:
        ValueError: expunerea nu e un număr pozitiv.
    """
    assert levels.entry is not None and levels.stop is not None
    if not (math.isfinite(notional) and notional > 0):
        raise ValueError(_t("instrument.build_plan.expunerea_notional_trebu", notional=notional))
    spot_eur = levels.entry * fx_rate
    units = math.floor(notional / spot_eur / lot_size + 1e-9) * lot_size
    below = units <= 0  # misiunea 36 (E8): expunerea dată e sub prețul unei unități
    warnings: list[str] = []
    budget = capital * max_position_fraction
    afford = max_affordable_units(instrument, spot_eur, budget, lot_size)
    capped = units > afford + 1e-12
    if capped:
        warnings.append(capital_limited_notice(instrument, units, afford, spot_eur, budget, capital,
                                               afford * (levels.entry - levels.stop) * fx_rate, None))
        units = afford
    risk_eur = units * (levels.entry - levels.stop) * fx_rate
    if units <= 0:
        warnings.append(_t("instrument.build_plan.zero_units_exposure" if below
                           else "pipeline.executable_sizing.pozitia_calculata_este"))
    elif round(risk_eur / capital * 100, 2) > risk_fraction * 100 + 1e-9:  # pe valoarea afișată (2 zecimale)
        warnings.append(_t("pipeline.explicit_sizing.over_budget", risk=dcur.money(risk_eur), cur=dcur.CUR,
                           actual=risk_eur / capital * 100, budget=risk_fraction * 100))
    value = units * spot_eur
    return PositionSizing(shares=units, notional=value, position_fraction=value / capital, risk_amount=risk_eur,
                          risk_fraction_actual=risk_eur / capital, capped=capped, lot_size=lot_size,
                          warnings=tuple(warnings))


def apply_dividends(
    run: InstrumentRun | None, data_manager: DataManager, symbol: str, frame: pd.DataFrame,
    instrument: InstrumentConfig | None, cost_sources: ResolvedInstrument | None, currency: QuoteCurrency,
    sim_config: SimulationConfig | None, fx_rate: float, dividend_yield_pct: float | None = None,
) -> tuple[Any, Any, Any, Any, bool, str | None]:
    """Seria de dividende și reținerea ei în planul de execuție (``run``), la fel în analiza individuală și în scanare /
    „Comparare” (misiunea 37, E7): ``(div_yield, projected, withholding, main_w, csv_no_dividends, stale_notice)``. Scrie
    ``run.dividend_events`` / ``dividend_tax_rate`` (și variantele „acțiuni reale” ale lui ``run``)."""
    div_cash = None
    csv_no_dividends = False  # misiunea 35 (K22): prețurile din CSV, fără serie de dividende lângă ele
    got = None
    contradicted = False  # misiunea 39 (E5): „fără dividende” de la sursă, dar prețurile ajustate arată dividende
    if instrument is not None and dividend_yield_pct is None:
        got = data_manager.load_dividends(symbol)
        div_cash = got.series if got is not None else None
        if got is not None and got.stale and misses_dividend(got.series, frame):
            div_cash = None  # misiunea 38 (E4): seria salvată nu are dividendul din prețuri → estimarea, nu „0%”
        elif got is not None and not got.stale and contradicts_no_dividends(got.series, frame):
            div_cash, contradicted = None, True
        csv_no_dividends = got is None and data_manager.dividend_source(symbol) == CsvProvider.name
    div_yield = dividend_yield(frame, dividend_yield_pct, currency.minor_unit, cash=div_cash,
                               unit=currency.price_label(None))
    notice = (dividends_contradicted_notice(div_yield, got.own_file) if contradicted
              else dividends_stale_notice(got, div_yield))  # misiunea 38 (E4): sursa n-a răspuns
    withholding = dividend_withholding(cost_sources, instrument, symbol)
    sim_base = sim_config or SimulationConfig()
    projected = project_events(div_yield.events, pd.Timestamp(frame.index[-1]),
                               max(sim_base.horizons.values()), sim_base.periods_per_year) if div_yield.events else ()
    main_w = (withholding["cfd"] if instrument.is_cfd else withholding["shares"]) if instrument is not None else None
    if run is not None:
        scale_eur = instrument.scale * fx_rate  # suma dividendului (unitatea datelor) → EUR pe unitate
        if div_yield.events:  # datele ex-dividend: reținerea la fiecare dată proiectată
            run.dividend_events = tuple((p.bar, p.amount * scale_eur * main_w.rate) for p in projected
                                        if main_w is not None and main_w.rate)
            if "shares" in run.alternatives:
                sw = withholding["shares"]
                run.alt_dividend_events["shares"] = tuple((p.bar, p.amount * scale_eur * sw.rate) for p in projected
                                                          if sw.rate)
        elif div_yield.known and div_yield.value:  # fără date ex-dividend: uniform pe an (ca în misiunea 4)
            run.dividend_tax_rate = (main_w.rate if main_w is not None else 0.0) * div_yield.value
            if "shares" in run.alternatives:
                run.alt_dividend_tax_rates["shares"] = withholding["shares"].rate * div_yield.value
    return div_yield, projected, withholding, main_w, csv_no_dividends, notice


def dividend_withholding(cost_sources: ResolvedInstrument | None, instrument: InstrumentConfig | None,
                         symbol: str) -> dict[str, WithholdingRate | None]:
    """Reținerea pe dividend pe fiecare parte: ``cfd`` = regula CFD long din documente (``None`` dacă lipsește),
    ``shares`` = rata pentru acțiuni reale a țării emitentului (documente / ``platform.toml``, cu starea), altfel 0
    „neconfirmat”. Fără profil de broker: ambele necunoscute."""
    country = country_of(symbol)
    if cost_sources is None:
        return {"cfd": None, "shares": unknown_shares()}
    rule = cost_sources.dividend_rule
    cfd = WithholdingRate(rule.rate, "documentat", f"{cost_sources.broker_label}: {rule.name}") if rule else None
    shares = cost_sources.shares_withholding.get(country or "") or unknown_shares()
    return {"cfd": cfd, "shares": shares}


def fx_local_notice(fx: FxRate | None) -> str | None:
    """CSV-ul perechii valutare nu s-a putut citi: ce fișier și ce să faci (misiunea 38, E5)."""
    return fx.local_warning if fx is not None else None


def dividends_stale_notice(got: Any, div_yield: Any = None) -> str | None:
    """Misiunea 38 (E4): dividendele nu s-au putut actualiza și ce folosește analiza (seria salvată, estimarea din prețul
    ajustat sau nimic), fără textul brut al erorii (poate conține căi); ``None`` când seria e la zi sau nu există."""
    if got is None or not got.stale or not len(got.series):
        return None
    key = "pipeline.dividends_stale_notice"
    if div_yield is not None and div_yield.source != CASH_SOURCE:
        key = "pipeline.dividends_stale_estimate" if div_yield.known else "pipeline.dividends_stale_unknown"
    return _t(key, date=pd.Timestamp(got.series.index[-1]).date())


def dividends_contradicted_notice(div_yield: Any, own_file: str | None = None) -> str:
    """Misiunea 39 (E5): sursa nu dă niciun dividend pe ultimele 12 luni, dar prețurile ajustate arată dividende; ce
    folosește analiza (estimarea din preț sau nimic, ex. la prețurile în pence)."""
    key = "estimate" if div_yield.known else "unknown"
    if own_file:  # seria vine din fișierul tău: sursa prețurilor nu a fost întrebată
        return _t(f"pipeline.dividends_contradicted_own_{key}", file=own_file)
    return _t(f"pipeline.dividends_contradicted_{key}")


def csv_dividends_notice(symbol: str) -> str:
    """Misiunea 35 (K22): prețurile vin din ``--csv-dir`` și lângă ele nu e o serie de dividende; sursa online nu e
    întrebată (comanda demo din README rămâne fără rețea). În aplicație, fără numele fișierului (``surface_text``)."""
    return i18n.surface_text("pipeline.csv_dividends_notice", file=CsvProvider.dividends_file(symbol))


def undocumented_withholding(w: WithholdingRate | None, instrument: InstrumentConfig | None,
                             div_yield: Any, cost_sources: Any = "") -> WithholdingRate | None:
    """Rata de reținere folosită, când nu e documentată (presupusă sau neconfirmată) și instrumentul plătește dividende.
    ``cost_sources`` (misiunea 40, E7): motivul real al ratei CFD necunoscute (``None`` = fără profil)."""
    if instrument is None or not div_yield.known or not div_yield.value:
        return None
    w = w or (unknown_cfd(cost_sources) if instrument.is_cfd else unknown_shares())
    return None if w.status == "documentat" else w


def withholding_short(w: WithholdingRate | None, instrument: InstrumentConfig | None, div_yield: Any,
                      cost_sources: Any = "") -> str | None:
    """Nota scurtă a unui rând de scanare / „Comparare”, după efect: inclusă, neinclusă (rată neconfirmată) sau 0 presupus
    (misiunea 37, r7)."""
    w = undocumented_withholding(w, instrument, div_yield, cost_sources)
    if w is None:
        return None
    if w.rate > 0:
        return _t("scan.analyze_one.assumed_withholding")
    return _t("scan.analyze_one.withholding_not_included" if w.status == "neconfirmat"
              else "scan.analyze_one.withholding_assumed_zero")


def withholding_notice(w: WithholdingRate | None, instrument: InstrumentConfig | None, symbol: str,
                       div_yield: Any, cost_sources: Any = "") -> str | None:
    """Avertismentul pentru reținerea instrumentului analizat când rata nu e documentată (presupusă sau neconfirmată)."""
    w = undocumented_withholding(w, instrument, div_yield, cost_sources)
    if w is None or instrument is None:
        return None
    side = "CFD" if instrument.is_cfd else _t("pipeline.withholding_notice.actiuni_reale")
    if w.rate == 0 and w.status == "neconfirmat":
        effect = _t("pipeline.withholding_notice.nu_e_inclusa")
    elif w.rate == 0:
        effect = _t("pipeline.withholding_notice.nicio_retinere_rata")
    else:
        effect = _t("pipeline.withholding_notice.intra_in_ev")
    market = country_of(symbol) or _t("pipeline.withholding_notice.piata_necunoscuta")
    return _t("pipeline.withholding_notice.retinerea_pe_dividend", side=side, p1=market, text=w.text(), effect=effect)


def currency_header(currency: QuoteCurrency, fx: FxRate | None, resolved: ResolvedCurrency | None = None) -> HeaderItem:
    """Rândul „Monedă” al antetului: moneda instrumentului, a contului, cursul și data lui (sau de ce lipsește).
    Misiunea 36 (E9): sursa monedei prețurilor, când nu e cea obișnuită — valoarea manuală, metadatele sursei sau un
    rând al brokerului care contrazice sufixul (altfel rândul rămâne cel de dinainte)."""
    src = ""
    by = decided_by(resolved) if resolved is not None else None  # revizuirea M36 (r5): doar când a schimbat ceva
    if by is not None:
        src = _t("pipeline.currency_header.source", label=source_label(by))
    if fx is not None:
        return HeaderItem(_t("pipeline.currency_header.moneda"),
                          _t("pipeline.currency_header.instrument_in_cont", base=fx.base, quote=fx.quote,
                                       label_with_date=fx.label_with_date) + src, "date")
    if currency.is_eur:
        return HeaderItem(_t("pipeline.currency_header.moneda"),
                          _t("pipeline.currency_header.instrument_si_cont") + src, "date")
    return HeaderItem(_t("pipeline.currency_header.moneda"),
                      _t("pipeline.currency_header.instrument_in_cont_2", label=currency.label) + src,
                      "presupus")


#: Câte date ex-dividend arată tabelul „Antet” din raportul HTML înainte de „+ X ulterioare” (misiunea 28); lista
#: completă rămâne în rând, la cerere, în prompt și în consolă.
HEADER_DIVIDENDS_SHOWN = 3


def dividend_header(instrument: InstrumentConfig | None, div_yield: Any, projected: Any, w: WithholdingRate | None,
                    unit: str) -> tuple[HeaderItem, ...]:
    """Rândul „Dividende în orizont” al antetului: datele ex-dividend proiectate și sumele (sau de ce lipsesc)."""
    if instrument is None:
        return ()
    k = "pipeline.dividend_header."
    status = withholding_status_label(w.status) if w is not None else ""
    rate = _t(k + "retinere", p1=w.rate * 100, status=status) if w is not None else ""
    label = _t(k + "dividende_in_orizont")
    if projected:
        dates = i18n.join("; ", [_t(k + "actiune", ex_date=p.ex_date, amount=p.amount, unit=unit) for p in projected])
        short = None
        if len(projected) > HEADER_DIVIDENDS_SHOWN:  # misiunea 28: în tabelul HTML primele date, numărul și totalul
            first = i18n.join("; ", [_t(k + "actiune", ex_date=p.ex_date, amount=p.amount, unit=unit)
                                     for p in projected[:HEADER_DIVIDENDS_SHOWN]])
            short = _t(k + "estimat_scurt", dates=first, more=len(projected) - HEADER_DIVIDENDS_SHOWN,
                       n=len(projected), total=sum(p.amount for p in projected), unit=unit, rate=rate)
        return (HeaderItem(label, _t(k + "estimat_aceeasi_luna", dates=dates, rate=rate), "presupus", short),)
    if div_yield.events:
        return (HeaderItem(label, _t(k + "nicio_data_ex"), "calculat"),)
    if div_yield.known:
        return (HeaderItem(label, _t(k + "fara_date_ex", label=div_yield.label), "presupus"),)
    return (HeaderItem(label, _t(k + "randament_necunoscut_nic"), "presupus"),)


def capital_notice(plan: ExecutionPlan | None, sizing_example: bool, risk_fraction: float) -> str | None:
    """Avertismentul „capital nespecificat” (``None`` dacă utilizatorul a dat capitalul)."""
    if not sizing_example and (plan is None or not plan.nominal_capital):
        return None
    cap = num(dcur.money(NOMINAL_CAPITAL), ',.0f')  # în moneda de afișare (misiunea 27)
    risk = plan.risk_fraction if plan is not None and plan.risk_fraction is not None else (
        risk_fraction if sizing_example else None)
    basis = plan.sizing_basis if plan is not None else "all_capital"
    how = (_t("pipeline.capital_notice.cu_risc_la", p1=risk * 100) if risk is not None
           else {"explicit": _t("pipeline.capital_notice.cu_expunerea_data"),
                 "conservative": _t("pipeline.capital_notice.cu_o_expunere"),
                 }.get(basis, _t("pipeline.capital_notice.cu_tot_capitalul")))
    return (_t("pipeline.capital_notice.capital_nespecificat_cif", cap=cap, how=how, hint=hint("capital"),
               cur=dcur.CUR))


def min_order_notice(cost_sources: ResolvedInstrument | None, plan: ExecutionPlan | None) -> str | None:
    """Misiunea 30: poziția calculată e sub ordinul minim al brokerului (loturile minime × valoarea unui lot, din
    specificațiile CFD ale unui instrument legat, ``^GDAXI`` → ``DE40``); ``None`` altfel."""
    if cost_sources is None or plan is None or cost_sources.min_units is None or cost_sources.link is None:
        return None
    if plan.units >= cost_sources.min_units - 1e-9:
        return None
    link = cost_sources.link
    return _t("pipeline.min_order", units=plan.units, broker_symbol=link.broker_symbol, lots=link.min_lots,
              min_units=cost_sources.min_units)


def analysis_notices(currency: QuoteCurrency, plan: ExecutionPlan | None, sizing_example: bool,
                     risk_fraction: float, fx: FxRate | None = None, unconverted: str | None = None) -> tuple[str, ...]:
    """Avertismentele de la începutul raportului / promptului / paginii: capitalul și moneda (cu un curs: conversia
    folosită și riscul valutar nemodelat, în locul avertismentului „1 unitate = 1 EUR”)."""
    out = [capital_notice(plan, sizing_example, risk_fraction),
           fx_notice(fx, currency) if fx is not None else unconverted or currency_warning(currency)]
    return tuple(x for x in out if x)


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    # OPTIMISTIC_NET: Marcajul cifrelor nete când spread-ul e necunoscut (0): titlul secțiunii EV, în raport și în prom
    "OPTIMISTIC_NET": lambda: _t("pipeline.optimistic_net", hint=hint("spread")),
})
