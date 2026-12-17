"""scan.py — scanare pe o listă de simboluri, cu clasare după riscul simulat (fără recomandări).

Scannerul de oportunități rămâne extern (TradingView); aici doar primim lista și rulăm, pentru
fiecare simbol, aceeași analiză ca ``analyze.py`` (:func:`pipeline.compute_core`: cache Parquet,
risc istoric pe un an de bare, simulări multi-model), fără grafice și fără rapoarte individuale.

Exemple (PowerShell, cu mediul virtual activ)::

    python scan.py lista.csv                                   # CSV exportat din TradingView (coloana „Symbol”)
    python scan.py --symbols AAPL.US,SAP.DE,KO.US,SPY.US,BTC-USD
    python scan.py lista.csv --focus 6m --sort cvar --desc --report-top 3 --open

Ieșire: ``reports/scan_<YYYYMMDD_HHMM>.csv`` și ``.html`` (autonom, tabel sortabil).
Convenții: randamente ca fracții; CVaR / drawdown NEGATIVE.
"""

from __future__ import annotations

import argparse
import logging
import math
import re
import sys
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from analyze import join_dash_values, parse_horizons, parse_models
from basis import resolve_start
from console import ensure_utf8_stdio, log_error_to_file, setup_file_log
import currency as currency_mod
from currency import QuoteCurrency, data_warning, resolve_currency, unconverted_warning
from data_manager import (
    SUPPORTED_INTERVALS,
    DataManager,
    DataManagerError,
    LocalFileError,
    SymbolNotFoundError,
    to_yahoo_symbol,
)
import broker
from broker import (
    DEFAULT_BROKERS_DIR,
    DEFAULT_MAX_AGE_DAYS,
    BrokerProfile,
    ManualOverride,
    ResolvedInstrument,
    load_broker,
    override_labels,
    resolve_instrument_config,
)
import levels_text
import datahome
import i18n
from alerts import classify
from breakeven_drift import OUT_LOW, rate_text
from breakeven_drift import make_analyzer as make_breakeven_analyzer
from breakeven_drift import summarize as summarize_breakeven
from instrument import (
    closeout_at_entry_text,
    closeout_first,
    fmt_pct,
    DEFAULT_KIND,
    NOMINAL_CAPITAL,
    InstrumentConfig,
    add_instrument_args,
    financing_unknown,
    fmt_r,
    instrument_from_args,
    manual_values_from_args,
    not_configured,
    symbol_notes,
)
from journal import default_db, try_record
from fx import ACCOUNT_CURRENCY, FxError, fx_for
from pipeline import (
    CoreAnalysis,
    InstrumentRun,
    account_rate,
    apply_dividends,
    build_configs,
    build_data_manager,
    compute_core,
    major_unit_factor,
    periods_per_year_for,
    relative_levels,
    report_stem,
    run_full_analysis,
    scale_levels,
    with_periods,
    withholding_short,
)
from report_builder import CSS, _pct, _px
from risk_engine import RiskEngineConfig, RiskEngineError
from simulation import (
    DEFAULT_HORIZONS, DEFAULT_MODERATE_DRIFT, LEVELS_MODES, MIN_OBS, MODEL_ORDER, SimulationConfig, SimulationError,
    scenario_rates)
from sizing import TradeLevels
from quotes import Quote
from shares_compare import apply_spread_inputs
import expectancy
import simulation
import disclaimer
from i18n import num, t

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Simboluri TradingView → simboluri acceptate de ``to_yahoo_symbol`` / yfinance
# --------------------------------------------------------------------------- #
#: Burse americane: tickerul Yahoo este tickerul gol (clasele cu punct devin cratimă: BRK.B → BRK-B).
TV_US_EXCHANGES: frozenset[str] = frozenset(
    {"NASDAQ", "NYSE", "AMEX", "NYSEARCA", "NYSEAMERICAN", "ARCA", "BATS", "CBOE", "OTC"}
)
#: Prefix TradingView (normalizat: doar litere, majuscule) → sufix Yahoo.
#: „EURONEXT” fără piață e ambiguu (TradingView îl folosește pentru Paris, Amsterdam și Bruxelles):
#: vezi :data:`EURONEXT_SUFFIXES`, rezolvat la scanare după istoricul disponibil.
TV_EXCHANGE_SUFFIX: dict[str, str] = {
    "XETR": ".DE",
    "XETRA": ".DE",
    "LSE": ".L",
    "EURONEXTPARIS": ".PA",
    "EPA": ".PA",
    "EURONEXTAMSTERDAM": ".AS",
    "AMSTERDAM": ".AS",
    "AMS": ".AS",
    "EURONEXTBRUSSELS": ".BR",
    "EBR": ".BR",
    "MIL": ".MI",
    "BME": ".MC",
    "SIX": ".SW",
    "GPW": ".WA",
}
#: Burse crypto: perechile cotate în USDT/USD devin ``BASE-USD`` (USDT tratat ca USD).
TV_CRYPTO_EXCHANGES: frozenset[str] = frozenset(
    {"BINANCE", "BINANCEUS", "COINBASE", "KRAKEN", "BITSTAMP", "BITFINEX", "BYBIT", "OKX", "KUCOIN",
     "GEMINI", "BITGET", "MEXC", "CRYPTO"}
)
CRYPTO_QUOTES: tuple[str, ...] = ("USDT", "USD")  # USDT primul: „BTCUSDT” nu trebuie citit ca „BTCUSD”+„T”

#: Ordinea în care se încearcă piețele pentru prefixul generic „EURONEXT”.
EURONEXT_SUFFIXES: tuple[str, ...] = (".PA", ".AS", ".BR")

_TICKER_RE = re.compile(r"[A-Z0-9^][A-Z0-9.\-&^=]*")  # ^ la început = indice Yahoo (^GSPC)


class SymbolMappingError(ValueError):
    """Simbolul nu poate fi convertit sigur (bursă necunoscută, pereche nesuportată, format invalid)."""


def from_tradingview(symbol: str) -> str:
    """Convertește un simbol TradingView (``NASDAQ:AAPL``, ``XETR:SAP``, ``BINANCE:BTCUSDT``) în formatul
    acceptat de :func:`data_manager.to_yahoo_symbol` (``AAPL``, ``SAP.DE``, ``BTC-USD``).

    Simbolurile fără prefix de bursă (``AAPL.US``, ``BTC-USD``) trec neschimbate (doar majuscule).
    Pentru ``EURONEXT:`` (ambiguu) întoarce primul candidat (``.PA``); toți candidații:
    :func:`tradingview_candidates`.

    Raises:
        SymbolMappingError: nu știm sigur cum se mapează; simbolul trebuie sărit, nu ghicit.
    """
    return tradingview_candidates(symbol)[0]


def tradingview_candidates(symbol: str) -> tuple[str, ...]:
    """Ca :func:`from_tradingview`, dar întoarce toți candidații, în ordinea de încercare.

    Un singur candidat pentru simbolurile neambigue; ``EURONEXT:MC`` → ``("MC.PA", "MC.AS", "MC.BR")``.

    Raises:
        SymbolMappingError: vezi :func:`from_tradingview`.
    """
    raw = (symbol or "").strip()
    if not raw:
        raise SymbolMappingError(t("scan.tradingview.simbol_gol"))
    exchange, sep, ticker = raw.rpartition(":")
    ticker = ticker.strip().upper()
    if not sep:
        if not _TICKER_RE.fullmatch(ticker):
            raise SymbolMappingError(t("scan.tradingview.format_invalid", raw=raw))
        return (ticker,)
    key = re.sub(r"[^A-Z]", "", exchange.upper())
    if not key:
        raise SymbolMappingError(t("scan.tradingview.prefix_de_bursa", raw=raw))
    if not ticker:
        raise SymbolMappingError(t("scan.tradingview.ticker_lipsa", raw=raw))
    if key in TV_CRYPTO_EXCHANGES:
        for quote in CRYPTO_QUOTES:
            base = ticker[: -len(quote)]
            if ticker.endswith(quote) and re.fullmatch(r"[A-Z0-9]+", base or "-"):
                return (f"{base}-USD",)
        raise SymbolMappingError(t("scan.tradingview.pereche_crypto_nesuporta", raw=raw))
    if not _TICKER_RE.fullmatch(ticker):
        raise SymbolMappingError(t("scan.tradingview.format_invalid", raw=raw))
    if key in TV_US_EXCHANGES:
        return (ticker.replace(".", "-"),)
    if key == "EURONEXT":
        return tuple(ticker.replace(".", "-") + s for s in EURONEXT_SUFFIXES)
    if key in TV_EXCHANGE_SUFFIX:
        return (ticker.replace(".", "-") + TV_EXCHANGE_SUFFIX[key],)
    raise SymbolMappingError(t("scan.tradingview.bursa_necunoscuta_in", p1=exchange.strip(), raw=raw))


@dataclass(frozen=True)
class SymbolInput:
    """Un rând de intrare: simbolul și, opțional, nivelurile absolute din CSV (coloanele „Target”/„Stop”).

    ``level_error`` descrie o valoare de nivel ilizibilă; simbolul va fi sărit cu acest motiv.
    """

    symbol: str
    target: float | None = None
    stop: float | None = None
    level_error: str | None = None


def _parse_level(text: object) -> float | None:
    """``"241"`` / ``"241,5"`` → float; gol → ``None``; altceva → ``ValueError``."""
    if text is None or (isinstance(text, float) and math.isnan(text)):
        return None
    s = str(text).strip().replace(",", ".")
    if not s:
        return None
    value = float(s)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(t("scan.parse_level.nu_este_un", text=text))
    return value


def read_symbols_csv(path: Path | str) -> list[SymbolInput]:
    """Citește coloana „Symbol” și, dacă există, „Target”/„Stop” (insensibil la majuscule) dintr-un CSV
    exportat din TradingView. Nivelurile sunt prețuri absolute și au prioritate față de ``--target-pct``/``--stop-pct``.

    Raises:
        ValueError: fișier ilizibil sau fără coloana „Symbol”.
    """
    try:
        df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        raise ValueError(t("scan.read_symbols_csv.nu_pot_citi", path=path, exc=exc)) from exc

    def find(name: str) -> str | None:
        return next((c for c in df.columns if str(c).strip().lower() == name), None)

    column, target_col, stop_col = find("symbol"), find("target"), find("stop")
    if column is None:
        raise ValueError(t("scan.read_symbols_csv.nu_are_coloana", path=path, p1=', '.join(map(str, df.columns))))
    out: list[SymbolInput] = []
    for _, rec in df.iterrows():
        symbol = rec[column]
        if not isinstance(symbol, str) or not symbol.strip():
            continue
        levels: dict[str, float | None] = {"target": None, "stop": None}
        error = None
        for name, col in (("target", target_col), ("stop", stop_col)):
            if col is None:
                continue
            try:
                levels[name] = _parse_level(rec[col])
            except ValueError:
                error = t("scan.read_symbols_csv.invalid_in_csv", capitalize=name.capitalize(), rec=rec[col])
        out.append(SymbolInput(symbol.strip(), levels["target"], levels["stop"], error))
    return out


@dataclass(frozen=True)
class ScanItem:
    """Un simbol de scanat.

    Attributes:
        original: Cum a venit (ex. ``EURONEXT:MC``).
        symbol: După conversie; pentru simboluri ambigue, primul candidat până la rezolvare.
        yahoo: Cheia de deduplicare.
        candidates: Simbolurile de încercat în ordine (mai mulți doar pentru ``EURONEXT:``).
        target / stop: Niveluri absolute din CSV (au prioritate față de procente).
    """

    original: str
    symbol: str
    yahoo: str
    candidates: tuple[str, ...] = ()
    target: float | None = None
    stop: float | None = None
    #: Misiunea 35 (A5, „Comparare”): intrarea elementului și modul (``market`` / ``limit``), ca în analiză; scanarea
    #: din linia de comandă nu le dă (prețul de start = ultima închidere).
    entry: float | None = None
    entry_mode: str | None = None
    #: Misiunea 37 (E7, „Comparare”): valorile scrise în „Analiză” pentru element (scanarea nu le dă): cotația bid/ask
    #: (prețul de start), expunerea / alocarea (doar fără stop), cursul valutar, spread-ul acțiunii reale (la CFD).
    quote: Quote | None = None
    notional: float | None = None
    allocation: float | None = None
    fx_rate: float | None = None
    shares_spread: float | None = None
    shares_spread_origin: str | None = None

    @property
    def ambiguous(self) -> bool:
        return len(self.candidates) > 1

    @property
    def label(self) -> str:
        """Numele afișat înainte de rezolvare (originalul, dacă simbolul e ambiguu)."""
        return self.original if self.ambiguous else self.symbol


@dataclass(frozen=True)
class Skipped:
    """Un simbol care nu apare în clasare și motivul."""

    symbol: str
    reason: str


def prepare_symbols(
    raw: Iterable[str | SymbolInput], max_symbols: int = 100
) -> tuple[list[ScanItem], list[Skipped]]:
    """Conversie TradingView → dedup (după simbolul Yahoo, păstrând ordinea) → limită ``max_symbols``.

    Simbolurile ``EURONEXT:`` se deduplică după toți candidații (rezolvarea pieței are loc la scanare).
    """
    K = "scan.prepare_symbols."  # cheile din catalog ale funcției
    if max_symbols < 1:
        raise ValueError(t(K + "max_symbols_trebuie"))
    items: list[ScanItem] = []
    skipped: list[Skipped] = []
    seen: set[tuple[str, ...]] = set()
    for entry in raw:
        inp = entry if isinstance(entry, SymbolInput) else SymbolInput(str(entry))
        original = inp.symbol
        try:
            candidates = tradingview_candidates(original)
        except SymbolMappingError as exc:
            skipped.append(Skipped(str(original).strip() or t(K + "gol"), t(K + "nu_pot_mapa", exc=exc)))
            continue
        key = tuple(to_yahoo_symbol(c) for c in candidates)
        if key in seen:
            continue
        seen.add(key)
        if inp.level_error:
            skipped.append(Skipped(original, inp.level_error))
            continue
        if len(items) >= max_symbols:
            skipped.append(Skipped(original, t(K + "peste_limita_max", max_symbols=max_symbols)))
            continue
        items.append(ScanItem(original, candidates[0], key[0], candidates, inp.target, inp.stop))
    return items, skipped


# --------------------------------------------------------------------------- #
# Calcul
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ScanSettings:
    """Parametrii comuni tuturor simbolurilor (aceleași semnificații ca în ``analyze.py``)."""

    horizons: dict[str, float] = field(default_factory=lambda: {"6m": 0.5, "1y": 1.0})
    focus: str = "1y"
    n_paths: int = 2000
    models: tuple[str, ...] = MODEL_ORDER
    calibration_years: float = 5.0
    drift_mode: str = "zero"
    risk_free_rate: float = 0.0
    confidence: float = 0.95
    seed: int | None = 42
    interval: str = "1d"
    periods_per_year: int | None = None  # None = automat (365 pentru cripto și seriile cu bare în weekend)
    target_pct: float | None = None  # țintă = ultimul preț × (1 + target_pct), dacă CSV-ul nu dă „Target”
    stop_pct: float | None = None  # stop = ultimul preț × (1 − stop_pct), dacă CSV-ul nu dă „Stop”
    min_obs: int = MIN_OBS  # randamente minime ca o piață Euronext candidată să fie acceptată
    journal_db: str | None = None  # jurnalul analizelor (journal.py); None = nu se salvează (implicit la scanare)
    instrument: InstrumentConfig | None = None  # costuri și mecanica poziției (instrument.py); None = doar brut
    #: Misiunea 36 (E9): moneda prețurilor dată manual pe simbol (``symbols.toml``); ``None`` = niciuna.
    quote_currency: Callable[[str], str | None] | None = None
    sensitivity: bool = False  # scenariile de derivă zero / rata fără risc / moderat (aceleași șocuri)
    levels_mode: str = "intraday"  # ținta/stopul și între închideri (pod brownian / High-Low); "close" = doar pe închideri
    moderate_drift: float = DEFAULT_MODERATE_DRIFT
    #: Profilul de broker (broker.py): costurile se rezolvă pe fiecare simbol; ``instrument`` dă tipul și valorile
    #: manuale (``broker_overrides``, cu proveniența ``broker_override_origin``), care au prioritate.
    broker: BrokerProfile | None = None
    broker_overrides: Mapping[str, Any] = field(default_factory=dict)
    broker_override_origin: Mapping[str, str] = field(default_factory=dict)
    broker_max_age_days: int = DEFAULT_MAX_AGE_DAYS
    #: Misiunea 35 (C1 / A4): dimensionarea și pragurile ca în analiză — capitalul (``None`` = contul exemplu), riscul
    #: la stop, plafonul poziției și pragurile de marjă generice din Setări (``AnalysisParams.margin_generic``).
    capital: float | None = None
    risk_fraction: float = 0.01
    max_position_fraction: float = 1.0
    broker_generic: Mapping[str, float] | None = None

    @property
    def show_net(self) -> bool:
        """Coloanele „după costuri” apar doar dacă instrumentul schimbă ceva față de brut (cu un broker: mereu)."""
        if self.broker is not None:
            return True
        return self.instrument is not None and (self.instrument.has_costs or self.instrument.kind != "shares")

    def instrument_for(self, symbol: str, source_currency: str | None = None,
                       ) -> tuple[InstrumentConfig, ResolvedInstrument | None]:
        """Instrumentul unui simbol: cu broker, rezolvat din profil (valorile manuale au prioritate), altfel cel comun."""
        base = self.instrument or InstrumentConfig(DEFAULT_KIND)
        if self.broker is None:
            return base, None
        res = resolve_instrument_config(symbol, self.broker, self.broker_overrides, kind=base.kind,
                                        override_origin=self.broker_override_origin,
                                        max_age_days=self.broker_max_age_days, generic=self.broker_generic,
                                        quote_currency=self.quote_currency(symbol) if self.quote_currency else None,
                                        source_currency=source_currency)  # revizuirea M36 (r5)
        return res.config, res

    @property
    def show_cfd(self) -> bool:
        return self.instrument is not None and self.instrument.is_cfd

    def __post_init__(self) -> None:
        if self.focus not in self.horizons:
            raise ValueError(t("scan.check.orizontul_focus_nu", focus=self.focus, horizons=', '.join(self.horizons)))
        if self.min_obs < 1:
            raise ValueError(t("scan.check.min_obs_trebuie"))
        relative_levels(1.0, self.target_pct, self.stop_pct)  # validează procentele
        scenario_rates(self.risk_free_rate, self.moderate_drift)  # validează deriva moderată
        # validăm o dată, înainte de rețea: altfel un model greșit ar sări fiecare simbol cu aceeași eroare
        self.configs_for("")

    def configs_for(
        self, yahoo_symbol: str, horizons: dict[str, float] | None = None
    ) -> tuple[SimulationConfig, RiskEngineConfig]:
        """``(SimulationConfig, RiskEngineConfig)`` pentru simbol (bare/an după :meth:`periods_for`)."""
        return build_configs(
            periods_per_year=self.periods_for(yahoo_symbol),
            horizons=horizons or self.horizons,
            n_paths=self.n_paths,
            models=self.models,
            calibration_years=self.calibration_years,
            drift_mode=self.drift_mode,
            risk_free_rate=self.risk_free_rate,
            confidence=self.confidence,
            seed=self.seed,
            levels_mode=self.levels_mode,
        )

    @property
    def scenarios(self) -> dict[str, float] | None:
        """Ratele scenariilor de derivă (``None`` fără ``--sensitivity``)."""
        return scenario_rates(self.risk_free_rate, self.moderate_drift) if self.sensitivity else None

    @property
    def has_relative_levels(self) -> bool:
        return self.target_pct is not None or self.stop_pct is not None

    def levels_for(self, item: ScanItem, instrument: InstrumentConfig) -> Callable[[float], TradeLevels] | None:
        """Nivelurile simbolului ca funcție de ultimul preț; CSV-ul are prioritate pe fiecare nivel. ``instrument`` = cel
        REZOLVAT al simbolului (scara din rândul brokerului sau cea manuală), ca în analiză (misiunea 38, E7).

        ``None`` dacă nu există niciun nivel (comportamentul fără niveluri rămâne neschimbat).
        """
        if item.target is None and item.stop is None and not self.has_relative_levels:
            return None

        scale = instrument.scale

        def make(spot: float) -> TradeLevels:
            rel = relative_levels(spot, self.target_pct, self.stop_pct)
            # nivelurile absolute: monedă → unitatea datelor (ex. lire → pence), cu funcția analizei
            target = scale_levels(TradeLevels(target=item.target), 1 / scale).target
            stop = scale_levels(TradeLevels(stop=item.stop), 1 / scale).stop
            levels = TradeLevels(target=rel.target if target is None else target, stop=rel.stop if stop is None else stop)
            # misiunea 14 (A13-04): ca pagina „Analiză” — ținta sub preț sau stopul peste el nu sunt un setup
            # (altfel rândul ar arăta „P(țintă înainte de stop) 100%”, sortat printre celelalte); rândul e sărit
            if levels.target is not None and levels.target <= spot:
                raise ValueError(t("scan.levels.target_not_above", target=levels.target * scale, price=spot * scale))
            if levels.stop is not None and levels.stop >= spot:
                raise ValueError(t("scan.levels.stop_not_below", stop=levels.stop * scale, price=spot * scale))
            return levels

        return make

    def periods_for(self, yahoo_symbol: str) -> int:
        """Bare pe an înaintea datelor: valoarea explicită, altfel 365 pentru cripto zilnic (sufixele ``-USD`` / ``-EUR`` /
        ``-USDT``), altfel după interval; după încărcare și din date (``compute_core(periods_auto=True)``)."""
        return periods_per_year_for(yahoo_symbol, self.interval, self.periods_per_year)


@dataclass
class ScanRow:
    """Un rând din clasare. Valorile la orizontul focus sunt mediana modelelor rulate (ca în raport și aplicație).

    Attributes:
        p5_model_spread: max − min între modele la P5 (fracție): cât de mult depinde riscul de model.
        median_to_abs_p5: mediană / |P5| (negativ când mediana e sub zero).
        report: Linkul relativ către raportul individual, dacă există.
        target_level / stop_level: Nivelurile folosite (prețuri), ``None`` fără niveluri.
        prob_target / prob_stop / prob_target_first: La orizontul focus, cu metoda nivelurilor a scanării
            (``ScanSettings.levels_mode``); ``None`` dacă lipsește nivelul.
    """

    symbol: str
    original: str
    as_of: pd.Timestamp
    price: float
    vol_annual: float
    mdd_window: float
    p5: float
    median: float
    p95: float
    prob_loss: float
    cvar: float
    mdd_p5: float
    median_to_abs_p5: float
    p5_model_spread: float
    models: tuple[str, ...]
    skipped_models: dict[str, str]
    notes: tuple[str, ...]
    report: str | None = None
    target_level: float | None = None
    stop_level: float | None = None
    prob_target: float | None = None
    prob_stop: float | None = None
    prob_target_first: float | None = None
    net_median: float | None = None  # după costuri, pe capital (mediana modelelor)
    net_prob_loss: float | None = None
    prob_closeout: float | None = None  # doar CFD
    mean_financing: float | None = None  # doar CFD, EUR pe capitalul nominal
    #: ``{scenariu: {mărime: valoare}}`` la orizontul focus, mediana modelelor (doar cu ``--sensitivity``).
    scenarios: dict[str, dict[str, float | None]] = field(default_factory=dict)
    #: Locul în clasare pe scenariu și nota când intră / iese din primele :data:`TOP_N` (doar cu ``--sensitivity``).
    scenario_ranks: dict[str, int] = field(default_factory=dict)
    rank_note: str | None = None
    ev_r: float | None = None  # valoarea așteptată netă per tranzacție la focus, în R (mediana modelelor; cu stop)
    breakeven_drift: float | None = None  # deriva de echilibru la focus (mediana modelelor), fracție anuală
    breakeven_status: str | None = None  # "ok" sau „în afara intervalului” (sub / peste)
    currency: str | None = None  # moneda de cotare (rândul brokerului, altfel sufixul; ``None`` = necunoscută)
    fx_rate: float | None = None  # cursul folosit pentru sumele în EUR (None = fără conversie)
    unconverted: str | None = None  # codul monedei care nu se convertește (misiunea 37): sumele în EUR sunt greșite
    price_scale: float = 1.0  # scara rezolvată: ``price`` × scara = prețul în unitatea utilizatorului (misiunea 38, r2)
    price_unit: str | None = None  # unitatea acelui preț (USD, GBp / GBP …; misiunea 41, F8), doar în „Comparare”

    @property
    def has_levels(self) -> bool:
        return self.target_level is not None or self.stop_level is not None


#: Cheie ``--sort`` → atributul din ``ScanRow``.
SORT_KEYS: dict[str, str] = {
    "symbol": "symbol",
    "price": "price",
    "vol": "vol_annual",
    "mdd": "mdd_window",
    "p5": "p5",
    "median": "median",
    "p95": "p95",
    "prob_loss": "prob_loss",
    "cvar": "cvar",
    "mdd_p5": "mdd_p5",
    "ratio": "median_to_abs_p5",
    "spread": "p5_model_spread",
    "target": "prob_target",
    "stop": "prob_stop",
    "target_first": "prob_target_first",
}
#: Chei sortate implicit descrescător (mai mare = mai favorabil); restul crescător.
DESCENDING_BY_DEFAULT: frozenset[str] = frozenset({"target_first"})
#: Chei care au sens doar cu niveluri țintă/stop.
LEVEL_SORT_KEYS: frozenset[str] = frozenset({"target", "stop", "target_first"})


def default_descending(key: str) -> bool:
    return key in DESCENDING_BY_DEFAULT


#: Cheie ``--sort`` → mărimea disponibilă și pe scenarii de derivă (restul cheilor: clasarea pe scenarii după P(pierdere)).
SCENARIO_SORT: dict[str, str] = {"prob_loss": "prob_loss", "median": "median", "p5": "p5", "p95": "p95",
                                 "target_first": "prob_target_first"}
#: „Primele N”: o schimbare a acestui grup între scenarii e marcată ca schimbare semnificativă a ordinii.
TOP_N = 3


def scenario_ranking(rows: Sequence[ScanRow], key: str = "prob_loss", descending: bool | None = None,
                     top: int = TOP_N) -> list[str]:
    """Clasează rândurile separat pe fiecare scenariu de derivă (``ScanRow.scenario_ranks``) și marchează simbolurile
    care intră în primele ``top`` sau ies din ele între ``zero`` și ``moderat`` (``ScanRow.rank_note``).

    Clasarea pe scenarii folosește ``key`` dacă mărimea există pe scenarii (:data:`SCENARIO_SORT`), altfel P(pierdere)
    crescător. Întoarce textul rezumatului (gol fără scenarii).
    """
    K = "scan.scenario_ranking."  # cheile din catalog ale funcției
    rows = [r for r in rows if r.scenarios]
    if not rows:
        return []
    attr = SCENARIO_SORT.get(key, "prob_loss")
    desc = (default_descending(key) if descending is None else descending) if key in SCENARIO_SORT else False
    tops: dict[str, list[str]] = {}
    for s in rows[0].scenarios:
        valid = [r for r in rows if r.scenarios.get(s, {}).get(attr) is not None]
        ordered = sorted(valid, key=lambda r: r.scenarios[s][attr], reverse=desc)  # type: ignore[arg-type, return-value]
        for i, r in enumerate(ordered, start=1):
            r.scenario_ranks[s] = i
        tops[s] = [r.symbol for r in ordered[:top]]
    label = {"prob_loss": t(K + "p_pierdere"), "median": t(K + "mediana"), "p5": "P5", "p95": "P95",
             "prob_target_first": t(K + "p_tinta_inainte")}[attr]
    if "zero" not in tops or "moderat" not in tops:
        return []
    z, m = tops["zero"], tops["moderat"]
    for r in rows:
        if r.symbol in z and r.symbol not in m:
            r.rank_note = t(K + "iese_din_primele", top=top,
                            scenario_ranks=r.scenario_ranks['zero'], scenario_ranks2=r.scenario_ranks['moderat'])
        elif r.symbol in m and r.symbol not in z:
            r.rank_note = t(K + "intra_in_primele", top=top,
                            scenario_ranks=r.scenario_ranks['zero'], scenario_ranks2=r.scenario_ranks['moderat'])
    same = set(z) == set(m)
    return [t(K + "primele_dupa_cu", top=top, label=label, z=', '.join(z), m=', '.join(m))
            + (t(K + "aceleasi_simboluri_clasa") if same else
               t(K + "grupul_se_schimba"))]


def summarize(item: ScanItem, core: CoreAnalysis, focus: str, extra_notes: Sequence[str] = ()) -> ScanRow:
    """Reduce o analiză completă la un rând (orizontul ``focus``, mediana modelelor)."""
    sim = core.simulation
    lo, hi = min(sim.config.fan_percentiles), max(sim.config.fan_percentiles)
    hs = [m.horizons[focus] for m in sim.models.values()]

    def median_of(values: Iterable[float | None]) -> float | None:  # convenția comună (misiunea 17, A13-39)
        return expectancy.model_median(list(values))

    p5s = [h.percentiles[lo] for h in hs]
    p5, median = median_of(p5s), median_of(h.median for h in hs)
    # modelele sărite au coloana lor; nota de rezolvare Euronext vine prima
    notes = tuple(extra_notes) + tuple(w for w in sim.warnings if classify(w)[0] != "model_skipped")
    if core.data_warning:
        notes += (core.data_warning,)
    return ScanRow(
        symbol=item.symbol,
        original=item.original,
        as_of=sim.as_of,
        price=float(core.close.iloc[-1]),  # misiunea 35 (A5): ultimul preț, și la un ordin limită (S0 = intrarea)
        vol_annual=sim.calibration["vol_annual"],
        mdd_window=core.risk.drawdown.max_drawdown,
        p5=p5,
        median=median,
        p95=median_of(h.percentiles[hi] for h in hs),
        prob_loss=median_of(h.prob_loss for h in hs),
        cvar=median_of(h.cvar for h in hs),
        mdd_p5=median_of(h.mdd_p5 for h in hs),
        median_to_abs_p5=median / abs(p5) if p5 != 0 else float("nan"),
        p5_model_spread=max(p5s) - min(p5s),
        models=tuple(sim.models),
        skipped_models=dict(sim.skipped),
        notes=notes,
        target_level=sim.levels.target,
        stop_level=sim.levels.stop,
        prob_target=median_of(h.prob_hit_target for h in hs),
        prob_stop=median_of(h.prob_hit_stop for h in hs),
        prob_target_first=median_of(h.prob_target_first for h in hs),
    )


ProgressFn = Callable[[int, int, ScanItem, str], None]


def resolve_item(
    item: ScanItem, manager: DataManager, min_obs: int = MIN_OBS, force_refresh: bool = False
) -> tuple[ScanItem, str | None]:
    """Alege piața pentru un simbol ambiguu (``EURONEXT:``): primul candidat cu cel puțin ``min_obs`` randamente.

    Întoarce elementul cu simbolul ales și nota pentru coloana „Note” (``None`` dacă nu era ambiguu).

    Raises:
        ValueError: niciun candidat nu are istoric suficient (motivele fiecăruia, în mesaj).
    """
    K = "scan.resolve_item."  # cheile din catalog ale funcției
    if not item.ambiguous:
        return item, None
    tried: list[str] = []
    for cand in item.candidates:
        try:
            n_returns = len(manager.load(cand, force_refresh=force_refresh).frame) - 1
        except SymbolNotFoundError:
            tried.append(t(K + "inexistent", cand=cand))  # nota rămâne scurtă în tabel
            continue
        except LocalFileError:  # CSV-ul candidatului nu se poate folosi acum: nu se trece la altă piață (misiunea 38, E5)
            raise
        except DataManagerError as exc:  # ex. rețea: motivul complet contează
            tried.append(f"{cand}: {str(exc).removeprefix(f'{cand}: ').rstrip('.')}")
            continue
        if n_returns >= min_obs:
            note = t(K + "euronext", cand=cand) + (t(K + "incercat", tried='; '.join(tried)) if tried else "")
            return replace(item, symbol=cand, yahoo=to_yahoo_symbol(cand)), note
        tried.append(t(K + "doar_randamente", cand=cand, n_returns=n_returns, min_obs=min_obs))
    raise ValueError(t(K + "nicio_piata_euronext") + "; ".join(tried))


def item_has_stop(core: Any) -> bool:
    """Rândul are stop (P(țintă înainte de stop) există)."""
    return core.simulation.levels.stop is not None


def _analyze_one(item: ScanItem, manager: DataManager, settings: ScanSettings, force_refresh: bool) -> ScanRow:
    item, note = resolve_item(item, manager, settings.min_obs, force_refresh)
    sim_cfg, risk_cfg = settings.configs_for(item.yahoo)
    # misiunea 35 (C1): cu stop, poziția e dimensionată după riscul la stop, ca în analiză (aceeași formulă:
    # ``sizing.size_position`` + ``instrument.max_affordable_units``); fără stop, acțiunile tot capitalul permis, un CFD
    # 1× capitalul (fără levier); execuția rulează și pentru EV (în R) când există niveluri
    loaded = manager.load(item.symbol, force_refresh=force_refresh)  # datele (și moneda sursei) înaintea monedei
    force_refresh = False  # analiza le citește apoi din cache
    instrument, cost_sources = settings.instrument_for(item.symbol, manager.cached_currency(item.symbol))
    if cost_sources is not None and instrument.is_cfd and item.shares_spread is not None:  # spread-ul acțiunii, ca în
        cost_sources = apply_spread_inputs(cost_sources, item.shares_spread,  # analiză (misiunea 37, E7)
                                           item.shares_spread_origin or "")
        instrument = cost_sources.config
    levels_fn = settings.levels_for(item, instrument)  # misiunea 38 (E7): cu scara rezolvată, ca în analiză
    start_fn: Callable[[float], float] | None = None
    if item.entry is not None or item.quote is not None:  # misiunea 35 (A5, „Comparare”): prețul de start din intrarea
        # și modul elementului; misiunea 37 (E7): și din cotația scrisă în „Analiză”
        scale, entry, mode, quote = instrument.scale, item.entry, item.entry_mode, item.quote

        def item_start(last: float) -> float:  # ultima închidere (unitatea datelor) → S0 (unitatea datelor)
            return resolve_start(entry, last * scale, quote, mode).price / scale

        start_fn = item_start
    # misiunea 35 (D1): moneda din rândul brokerului înaintea sufixului, aceeași funcție ca analiza („Comparare” la fel)
    resolved_cur = resolve_currency(item.symbol, cost_sources.row_currency if cost_sources is not None else None,
                                    manager.cached_currency(item.symbol),  # misiunea 36 (E9): datele sunt încărcate
                                    settings.quote_currency(item.symbol) if settings.quote_currency else None)
    currency = resolved_cur.quote
    fx, fx_note = None, None
    if not currency.is_eur and currency.code is not None:  # sumele în EUR: același curs automat ca analiza
        try:
            fx = fx_for(item.symbol, manager, item.fx_rate,
                        cost_sources.account_currency if cost_sources else ACCOUNT_CURRENCY, currency=currency)
        except FxError as exc:
            fx_note = t("scan.analyze_one.cotat_in_fara", label=currency.label, exc=exc)
    # fără niveluri, acțiunile cer o alocare explicită (misiunea 5): scanarea folosește tot contul EXEMPLU, plafonat ca
    # totalul plătit la intrare (inclusiv FTT / comision) să încapă în el — doar pentru clasare
    has_stop = item.stop is not None or settings.stop_pct is not None
    run = InstrumentRun(instrument, TradeLevels(), capital=settings.capital, data_levels_fn=levels_fn,
                        risk_fraction=settings.risk_fraction, max_position_fraction=settings.max_position_fraction,
                        notional=None if has_stop else item.notional,
                        allocation=None if (has_stop and levels_fn is not None) or item.notional is not None
                        else item.allocation or 1.0,
                        price_label=currency.price_label(instrument.price_scale),
                        fx_rate=account_rate(currency, instrument, fx),
                        margin_warning_level=cost_sources.margin_warning_level if cost_sources is not None else None,
                        quote_unit=major_unit_factor(currency, instrument)) \
        if settings.show_net or levels_fn is not None else None
    assumed = dividends_stale = None
    if run is not None and cost_sources is not None:  # misiunea 37 (E7): reținerea pe dividend, ca în analiză (profil)
        div_cfg = sim_cfg if settings.periods_per_year is not None else with_periods(
            sim_cfg, risk_cfg, periods_per_year_for(item.symbol, settings.interval, frame=loaded.frame))[0]
        div_yield, _, _, main_w, _, dividends_stale = apply_dividends(
            run, manager, item.symbol, loaded.frame, instrument, cost_sources, currency, div_cfg, run.fx_rate)
        assumed = withholding_short(main_w, instrument, div_yield, cost_sources)  # rata presupusă / neconfirmată (r5, r7)
    sim_levels = levels_fn
    if start_fn is not None and levels_fn is not None:  # nivelurile verificate față de S0, ca în analiză
        sim_levels = lambda last: levels_fn(start_fn(last))  # noqa: E731
    core = compute_core(
        item.symbol, manager, levels=sim_levels, sim_config=sim_cfg, risk_config=risk_cfg, start_price=start_fn,
        force_refresh=force_refresh, path_hook_factory=run.hook_factory if run else None,
        scenarios=settings.scenarios,
        path_analyzer=make_breakeven_analyzer(lambda: run.plan, only=[settings.focus]) if run else None,
        periods_auto=settings.periods_per_year is None,  # cripto și seriile cu bare în weekend: 365 (A13-11)
    )
    notes = [note] if note else []
    if start_fn is not None:  # ordinul limită: rezultatele condiționate de umplere (ca în analiză)
        last_user = float(core.close.iloc[-1]) * instrument.scale
        start_note = resolve_start(item.entry, last_user, item.quote, item.entry_mode).notice(
            currency.price_label(instrument.price_scale))
        notes += [start_note] if start_note else []
    notes += list(core.data_notes)  # vârsta și calitatea datelor, ca în analiza individuală (misiunea 17, A13-09 / 10)
    if settings.instrument is not None or cost_sources is not None:
        notes += symbol_notes(item.symbol, instrument, currency)
    notes += [n] if (n := data_warning(item.symbol, resolved_cur)) else []  # misiunea 36 (E9)
    notes += [assumed] if assumed else []
    notes += [dividends_stale] if dividends_stale else []  # misiunea 38 (E4)
    if cost_sources is not None:
        notes += list(cost_sources.short_notes)
    elif settings.instrument is not None and financing_unknown(instrument, None):  # misiunea 36 (E3, K1)
        notes.append(t("scan.analyze_one.no_financing"))
    execution = run.report(core.simulation) if run else None
    if run and execution is None:
        notes += [w for w in run.warnings or [] if not w.startswith(i18n.t("alerts.match.capital_example"))]
    if settings.journal_db:  # un eșec al jurnalului devine notă pe rând, nu oprește scanarea
        warning = try_record(settings.journal_db, item.symbol, core.simulation, core.risk, core.simulation.levels,
                             {"source": "scan", "interval": settings.interval, "original": item.original,
                              "instrument_kind": instrument.kind if run or settings.instrument else None,
                              **({"broker": cost_sources.broker} if cost_sources else {})})
        if warning:
            notes.append(warning)
    if execution is not None and (entry := closeout_at_entry_text(execution.plan)):  # misiunea 40 (E2)
        notes.append(entry)  # închisă în prima bară; nota E1 rămâne: coloana „Țintă înainte de stop” e a prețului
    if execution is not None:  # misiunea 40 (E1): închiderea forțată vine înaintea stopului
        first = closeout_first(execution, settings.focus, core.simulation.config.horizon_steps().get(settings.focus))
        if first is not None and item_has_stop(core):
            co = execution.median_over_models(settings.focus, "prob_closeout")
            notes.append(t(f"scan.analyze_one.closeout_first_{first}", closeout=fmt_pct(co), horizon=settings.focus))
    unconverted = unconverted_warning(item.symbol, resolved_cur)  # misiunea 37 (E6): înaintea oricărui curs găsit
    if unconverted:
        notes.append(unconverted)
    elif fx is not None:
        notes += [fx.manual_warning] if fx.manual_warning else []  # cursul scris, departe de ultimul din cache
        notes += [fx.local_warning] if fx.local_warning else []  # CSV-ul perechii de necitit sau altă sursă (misiunea 39, r1)
        fx = fx.checked_against(core.close.index[-1])
        notes.append(t("scan.analyze_one.convertit_in_eur", label_with_date=fx.label_with_date))
    elif not currency.is_eur:
        notes.append(fx_note or t("scan.analyze_one.cotat_in_conversia", label=currency.label))
    row = summarize(item, core, settings.focus, notes)
    row.currency = currency.code
    row.price_scale = instrument.scale
    row.price_unit = currency.price_label(instrument.price_scale)  # misiunea 41 (F8): „Moneda” din „Comparare”
    row.unconverted = resolved_cur.unconverted
    row.fx_rate = fx.rate if fx is not None else None
    if execution is not None:
        row.ev_r = execution.median_over_models(settings.focus, "ev_r")
    be = summarize_breakeven(core.simulation, core.close)
    if be is not None and settings.focus in be.horizons:
        row.breakeven_drift, row.breakeven_status = be.median(settings.focus)
    if execution is not None and settings.show_net:
        f = settings.focus
        row.net_median = execution.median_over_models(f, "net_median")
        row.net_prob_loss = execution.median_over_models(f, "prob_net_loss")
        row.prob_closeout = execution.median_over_models(f, "prob_closeout")
        row.mean_financing = execution.median_over_models(f, "mean_financing")
    sim = core.simulation
    for key in sim.scenario_rates:  # mediana modelelor, ca restul rândului
        stats = [m.scenarios[key][settings.focus] for m in sim.models.values() if key in m.scenarios]
        if stats:
            row.scenarios[key] = {
                "prob_loss": float(np.median([s.prob_loss for s in stats])),
                "median": float(np.median([s.median for s in stats])),
                "p5": float(np.median([s.p5 for s in stats])), "p95": float(np.median([s.p95 for s in stats])),
                "prob_target_first": None if any(s.prob_target_first is None for s in stats)
                else float(np.median([s.prob_target_first for s in stats])),  # type: ignore[misc]
            }
    return row


def analyze_scan_item(
    item: ScanItem, manager: DataManager, settings: ScanSettings, force_refresh: bool = False
) -> ScanRow | Skipped:
    """Analizează un simbol ca într-o scanare (aceeași logică pentru ``scan.py`` și pagina „Comparare”).

    Un eșec devine ``Skipped`` cu motivul (un simbol nu oprește scanarea).
    """
    try:
        return _analyze_one(item, manager, settings, force_refresh)
    except (DataManagerError, RiskEngineError, SimulationError, ValueError) as exc:
        reason = str(exc) or type(exc).__name__
        return Skipped(item.label, reason.removeprefix(f"{item.symbol}: "))  # simbolul e deja în prima coloană
    except Exception as exc:  # noqa: BLE001 - yfinance/arch aruncă tipuri variate; restul scanării continuă
        logger.debug(t("scan.analyze_scan_item.eroare_neasteptata_la"), item.label, exc_info=True)
        return Skipped(item.label, t("scan.analyze_scan_item.eroare_neasteptata", name__=type(exc).__name__, exc=exc))


def scan_symbols(
    items: Sequence[ScanItem],
    manager: DataManager,
    settings: ScanSettings,
    *,
    workers: int = 1,
    force_refresh: bool = False,
    progress: ProgressFn | None = None,
) -> tuple[list[ScanRow], list[Skipped]]:
    """Analizează simbolurile; întoarce rândurile reușite și pe cele sărite, în ordinea de intrare.

    Cu ``workers > 1`` calculele rulează în fire paralele. E sigur cu cache-ul: ``DataManager.load``
    ține un lock pe toată încărcarea (citire, descărcare, scriere atomică ``os.replace``), deci doar
    simulările rulează concurent; fiecare simbol are propriul generator aleator.
    """
    K = "scan.scan_symbols."  # cheile din catalog ale funcției
    if workers < 1:
        raise ValueError(t(K + "workers_trebuie_sa"))
    results: list[ScanRow | Skipped | None] = [None] * len(items)
    total = len(items)

    def done(i: int, res: ScanRow | Skipped, count: int) -> None:
        results[i] = res
        if progress:
            ok = f"ok ({res.symbol})" if isinstance(res, ScanRow) and items[i].ambiguous else "ok"
            status = ok if isinstance(res, ScanRow) else t("scan.done.sarit", reason=res.reason)
            progress(count, total, items[i], status)

    if workers == 1:
        for i, item in enumerate(items):
            done(i, analyze_scan_item(item, manager, settings, force_refresh), i + 1)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(analyze_scan_item, it, manager, settings, force_refresh): i for i, it in enumerate(items)}
            for count, fut in enumerate(as_completed(futures), start=1):
                done(futures[fut], fut.result(), count)
    rows: list[ScanRow] = []
    skipped: list[Skipped] = []
    seen: set[str] = set()
    for res in results:
        if isinstance(res, Skipped):
            skipped.append(res)
        elif res is not None:
            yahoo = to_yahoo_symbol(res.symbol)
            if yahoo in seen:  # ex. EURONEXT:ASML rezolvat la ASML.AS, iar ASML.AS era deja în listă
                skipped.append(Skipped(res.original, t(K + "dublura_dupa_rezolvare", symbol=res.symbol)))
                continue
            seen.add(yahoo)
            rows.append(res)
    return rows, skipped


def sort_rows(rows: Iterable[ScanRow], key: str = "prob_loss", descending: bool | None = None) -> list[ScanRow]:
    """Sortează după ``key`` (vezi :data:`SORT_KEYS`); valorile lipsă (NaN/None) sunt mereu la final.

    ``descending=None`` = direcția implicită a cheii (descrescător doar pentru :data:`DESCENDING_BY_DEFAULT`).
    """
    if key not in SORT_KEYS:
        raise ValueError(t("scan.sort_rows.sort_necunoscut_optiuni", key=key, sort_keys=', '.join(SORT_KEYS)))
    if descending is None:
        descending = default_descending(key)
    attr = SORT_KEYS[key]
    rows = list(rows)

    def missing(r: ScanRow) -> bool:
        v = getattr(r, attr)
        return v is None or (isinstance(v, float) and math.isnan(v))

    present = sorted((r for r in rows if not missing(r)), key=lambda r: getattr(r, attr), reverse=descending)
    return present + [r for r in rows if missing(r)]


def attach_reports(rows: Iterable[ScanRow], out_dir: Path) -> None:
    """Leagă fiecare rând de raportul individual existent (``<simbol>_<dată>.html`` din ``out_dir``)."""
    for row in rows:
        name = f"{report_stem(row.symbol, row.as_of)}.html"
        if (out_dir / name).is_file():
            row.report = name


# --------------------------------------------------------------------------- #
# Ieșire: CSV + HTML
# --------------------------------------------------------------------------- #
CSV_COLUMNS: tuple[str, ...] = (
    "rank", "symbol", "original", "status", "as_of", "price", "vol_annual", "mdd_window", "p5", "median", "p95",
    "prob_loss", "cvar", "mdd_p5", "median_to_abs_p5", "p5_model_spread", "models", "skipped_models", "notes", "report",
)
#: Coloane adăugate doar când cel puțin un rând are niveluri (fără niveluri, CSV-ul rămâne ca înainte).
LEVEL_CSV_COLUMNS: tuple[str, ...] = ("target_level", "stop_level", "prob_target", "prob_stop", "prob_target_first")
#: După costuri (când instrumentul are costuri sau nu e „shares”) și, doar la CFD, coloanele specifice.
NET_CSV_COLUMNS: tuple[str, ...] = ("net_median", "net_prob_loss")
CFD_CSV_COLUMNS: tuple[str, ...] = ("prob_closeout", "mean_financing")
#: Cu ``--sensitivity``: P(pierdere) la focus pe scenarii, locul în clasare pe scenarii și nota de schimbare.
#: Cu niveluri (stop): valoarea așteptată netă per tranzacție la focus, în R; plus moneda de cotare.
EV_CSV_COLUMNS: tuple[str, ...] = ("ev_net_r", "breakeven_drift", "currency")
SENSITIVITY_CSV_COLUMNS: tuple[str, ...] = ("prob_loss_zero", "prob_loss_risk_free", "prob_loss_moderat",
                                            "rank_zero", "rank_moderat", "rank_change")


def write_csv(
    rows: Sequence[ScanRow], skipped: Sequence[Skipped], path: Path, settings: ScanSettings | None = None
) -> None:
    """CSV cu rândurile clasate (în ordine) și apoi cele sărite (``status = sarit``, motivul în ``notes``).

    Valorile sunt fracții (0.25 = 25%), ca în restul proiectului; UTF-8 cu BOM pentru Excel.
    Cu niveluri țintă/stop se adaugă :data:`LEVEL_CSV_COLUMNS`.
    """
    has_levels = any(r.has_levels for r in rows)
    extra = list(LEVEL_CSV_COLUMNS) if has_levels else []
    ev_cols = list(EV_CSV_COLUMNS) if any(r.ev_r is not None for r in rows) else []
    if settings is not None and settings.show_net:
        extra += list(NET_CSV_COLUMNS) + (list(CFD_CSV_COLUMNS) if settings.show_cfd else [])
    sens_cols = list(SENSITIVITY_CSV_COLUMNS) if any(r.scenarios for r in rows) else []

    def sens_values(r: ScanRow) -> dict[str, object]:
        if not sens_cols:
            return {}
        return {**{f"prob_loss_{s}": r.scenarios.get(s, {}).get("prob_loss") for s in ("zero", "risk_free", "moderat")},
                "rank_zero": r.scenario_ranks.get("zero"), "rank_moderat": r.scenario_ranks.get("moderat"),
                "rank_change": r.rank_note or ""}

    records = [
        {
            "rank": i, "symbol": r.symbol, "original": r.original, "status": "ok", "as_of": f"{r.as_of:%Y-%m-%d}",
            "price": r.price, "vol_annual": r.vol_annual, "mdd_window": r.mdd_window, "p5": r.p5, "median": r.median,
            "p95": r.p95, "prob_loss": r.prob_loss, "cvar": r.cvar, "mdd_p5": r.mdd_p5,
            "median_to_abs_p5": r.median_to_abs_p5, "p5_model_spread": r.p5_model_spread,
            "models": ";".join(r.models), "skipped_models": ";".join(r.skipped_models),
            "notes": " | ".join(r.notes), "report": r.report or "",
            **{c: getattr(r, c) for c in extra}, **sens_values(r),
            **({"ev_net_r": r.ev_r, "breakeven_drift": r.breakeven_drift if r.breakeven_status == "ok"
                else r.breakeven_status, "currency": r.currency or r.unconverted or t("scan.write_csv.necunoscuta")} if ev_cols else {}),
        }
        for i, r in enumerate(rows, start=1)
    ]
    records += [{"symbol": s.symbol, "status": "sarit", "notes": s.reason} for s in skipped]
    columns = list(CSV_COLUMNS) + extra + ev_cols + sens_cols
    pd.DataFrame(records, columns=columns).to_csv(path, index=False, encoding="utf-8-sig", float_format="%.6f")


SCAN_CSS = """
.tablewrap{max-height:78vh;overflow:auto;border:1px solid var(--grid);border-radius:8px;background:#fff}
.tablewrap table{min-width:100%}
.tablewrap thead th{position:sticky;top:0;z-index:1;box-shadow:inset 0 -1px 0 var(--grid);cursor:pointer;user-select:none}
.tablewrap thead th:hover{color:var(--ink)}
th[aria-sort=ascending]::after{content:" ▲";font-size:10px}
th[aria-sort=descending]::after{content:" ▼";font-size:10px}
td.sym a{color:#2a78d6;text-decoration:none;font-weight:600} td.sym a:hover{text-decoration:underline}
td.sym{font-weight:600} .tablewrap thead th:last-child{text-align:left}
td.note{white-space:normal;max-width:280px;color:var(--ink2);font-size:11.5px;text-align:left}
td.note:not(:empty){min-width:180px}
td.n{color:var(--muted)} td.wrap{white-space:normal;min-width:76px}
.warn.big{font-size:14px;border-left-width:5px;padding:12px 14px}
"""

SORT_JS = """
document.querySelectorAll('table.sortable').forEach(function (t) {
  var ths = t.tHead.rows[0].cells;
  Array.prototype.forEach.call(ths, function (th, i) {
    function sort() {
      var asc = th.getAttribute('aria-sort') !== 'ascending';
      Array.prototype.forEach.call(ths, function (o) { o.removeAttribute('aria-sort'); });
      th.setAttribute('aria-sort', asc ? 'ascending' : 'descending');
      var body = t.tBodies[0], rows = Array.prototype.slice.call(body.rows);
      rows.sort(function (a, b) {
        var x = a.cells[i].getAttribute('data-v'), y = b.cells[i].getAttribute('data-v');
        var mx = x === null || x === '', my = y === null || y === '';
        if (mx || my) return mx - my;
        var fx = parseFloat(x), fy = parseFloat(y);
        var c = (isNaN(fx) || isNaN(fy)) ? x.localeCompare(y) : fx - fy;
        return asc ? c : -c;
      });
      rows.forEach(function (r) { body.appendChild(r); });
    }
    th.tabIndex = 0;
    th.addEventListener('click', sort);
    th.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sort(); } });
  });
});
"""


def _px_or_dash(x: float | None) -> str:
    return "—" if x is None else _px(x)


def _instrument_note(settings: ScanSettings) -> str:
    K = "scan.instrument_note."  # cheile din catalog ale funcției
    cfg = settings.instrument
    assert cfg is not None
    if settings.broker is not None:  # misiunea 37 (r3, r7): cu profil, costurile și regulile brokerului sunt pe simbol;
        # levierul, marja și închiderea forțată doar la CFD; fără stop un CFD folosește 1× capitalul, fără levier
        manual = "; ".join(ManualOverride(k, v, settings.broker_override_origin.get(k, ""), False).text
                           for k, v in settings.broker_overrides.items() if k in override_labels())
        return t(K + ("per_symbol" if cfg.is_cfd else "per_symbol_shares"), label=escape(cfg.label),
                 broker=escape(settings.broker.display_name), nominal_capital=NOMINAL_CAPITAL,
                 sized=t(K + "cu_stop_pozitia") + t(K + ("cfd_fara_stop" if cfg.is_cfd else "tot_capitalul_investit")),
                 escape2=escape(levels_text.scan_exit(settings.levels_mode, settings.models))) + (
            t(K + "manual_values", items=escape(manual)) if manual else "")
    if cfg.full_margin:  # misiunea 21: marja 100% = fără levier
        exposure = t(K + "fara_levier_pe")
    elif cfg.is_cfd:  # misiunea 38 (E3): fără stop, scanarea folosește 1× capitalul, oricât ar fi levierul
        exposure = t(K + "cfd_fara_stop_levier", effective_leverage=cfg.effective_leverage)
    else:
        exposure = t(K + "tot_capitalul_investit")
    sized = t(K + "cu_stop_pozitia") + exposure
    return (
        t(K + "p_class_sub", label=escape(cfg.label),
          escape=escape("; ".join(cfg.cost_lines()[1:])), nominal_capital=NOMINAL_CAPITAL, sized=sized,
          escape2=escape(levels_text.scan_exit(settings.levels_mode, settings.models)))
        + "".join(f'<p class="sub">{escape(line)}</p>' for line in cfg.mechanic_lines())
    )


def _levels_note(settings: ScanSettings) -> str:
    rel = []
    if settings.target_pct is not None:
        rel.append(t("scan.levels_note.tinta", p1=settings.target_pct * 100))
    if settings.stop_pct is not None:
        rel.append(f"stop −{num(settings.stop_pct * 100, 'g')}%")
    source = (t("scan.levels_note.fata_de_ultimul", rel=t("scan.levels_note.si").join(rel))
              if rel else t("scan.levels_note.din_coloanele_target"))
    return (
        t("scan.levels_note.p_class_sub", source=escape(source),
          escape=escape(levels_text.scan_note(settings.levels_mode, settings.models)))
    )


def _ev_note() -> str:
    return (
        t("scan.ev_note.p_class_sub", ev_note=escape(expectancy.EV_NOTE))
    )


def _currency_note(rows: Sequence[ScanRow]) -> str:
    """Avertismentul vizibil pentru simbolurile care nu sunt cotate în EUR (randamentele nu depind de monedă)."""
    wrong = [r for r in rows if r.unconverted]  # misiunea 37 (r7): moneda care nu se convertește — sumele sunt greșite
    blocked = t("scan.currency_note.unconverted", groups="; ".join(
        f"{escape(str(r.unconverted))}: {escape(r.symbol)}" for r in wrong)) if wrong else ""
    other = [r for r in rows if r.currency != "EUR" and r.fx_rate is None and not r.unconverted]  # conversia lipsește
    if not other:
        return blocked
    by_cur: dict[str, list[str]] = {}
    for r in other:
        by_cur.setdefault(QuoteCurrency(r.currency, r.currency == "GBP").label, []).append(r.symbol)
    groups = "; ".join(f"{escape(cur)}: {escape(', '.join(syms))}" for cur, syms in by_cur.items())
    return blocked + t("scan.currency_note.div_class_warn", groups=groups)


def _sensitivity_note(settings: ScanSettings, summary: Sequence[str]) -> str:
    rates = settings.scenarios or {}
    rf, mod = rates.get("risk_free", 0.0), rates.get("moderat", 0.0)
    return (
        t("scan.sensitivity_note.p_class_sub", p1=rf * 100, p2=mod * 100, top_n=TOP_N)
        + "".join(f'<p class="sub"><b>{escape(x)}</b></p>' for x in summary)
    )


def _num(x: float | None) -> str:
    """Valoarea brută pentru sortare (``data-v``); gol dacă lipsește."""
    return "" if x is None or not np.isfinite(x) else repr(float(x))


def build_scan_html(
    rows: Sequence[ScanRow],
    skipped: Sequence[Skipped],
    settings: ScanSettings,
    *,
    sort_key: str = "prob_loss",
    descending: bool | None = None,
    generated_at: datetime | None = None,
    sensitivity_summary: Sequence[str] = (),
) -> str:
    """HTML autonom (fără resurse externe): tabel sortabil, secțiunea „Sărite” și avertismentul.

    Coloanele țintă/stop apar doar dacă cel puțin un rând are niveluri.
    """
    K = "scan.build_scan_html."  # cheile din catalog ale funcției
    if descending is None:
        descending = default_descending(sort_key)
    has_levels = any(r.has_levels for r in rows)
    stamp = i18n.datetime(generated_at or datetime.now())
    f = settings.focus
    conf = f"{num(settings.confidence * 100, 'g')}%"
    models_txt = ", ".join(simulation.MODEL_LABELS[m] for m in MODEL_ORDER if m in settings.models)
    # (cheie sort, antet, celula) — antetele spun pe ce fereastră/orizont e fiecare cifră
    cols: list[tuple[str | None, str, Callable[[ScanRow], tuple[str, str, str]]]] = [
        (None, "#", lambda r: ("n", "", "")),
        ("symbol", t(K + "symbol"), lambda r: ("sym", r.symbol, "")),
        ("price", t(K + "ultimul_pret"), lambda r: ("", _num(r.price), _px(r.price))),
        ("vol", t(K + "vol_anualizata_calibrare", calibration_years=settings.calibration_years),
         lambda r: ("", _num(r.vol_annual), _pct(r.vol_annual, 1, False))),
        ("mdd", t(K + "max_dd_fereastra"), lambda r: ("", _num(r.mdd_window), _pct(r.mdd_window))),
        ("p5", f"P5 {f}", lambda r: ("", _num(r.p5), _pct(r.p5))),
        ("median", t(K + "mediana", f=f), lambda r: ("", _num(r.median), _pct(r.median))),
        ("p95", f"P95 {f}", lambda r: ("", _num(r.p95), _pct(r.p95))),
        ("prob_loss", t(K + "p_pierdere", f=f), lambda r: ("", _num(r.prob_loss), _pct(r.prob_loss, 1, False))),
        ("cvar", f"CVaR {conf} {f}", lambda r: ("", _num(r.cvar), _pct(r.cvar))),
        ("mdd_p5", f"MDD P5 {f}", lambda r: ("", _num(r.mdd_p5), _pct(r.mdd_p5))),
        ("ratio", t(K + "mediana_p5"), lambda r: ("", _num(r.median_to_abs_p5),
                                               "—" if not np.isfinite(r.median_to_abs_p5) else num(
                                                   0.0 if abs(r.median_to_abs_p5) < 0.005 else r.median_to_abs_p5, '+.2f'))),
        ("spread", t(K + "dispersie_p5_intre"),
         lambda r: ("", _num(r.p5_model_spread), f"{num(r.p5_model_spread * 100, '.1f')} pp")),
    ]
    if has_levels:
        cols += [
            ("target_level", t(K + "tinta"), lambda r: ("", _num(r.target_level), _px_or_dash(r.target_level))),
            ("stop_level", "Stop", lambda r: ("", _num(r.stop_level), _px_or_dash(r.stop_level))),
            ("target", t(K + "p_tinta", f=f), lambda r: ("", _num(r.prob_target), _pct(r.prob_target, 1, False))),
            ("stop", f"P(stop) {f}", lambda r: ("", _num(r.prob_stop), _pct(r.prob_stop, 1, False))),
            ("target_first", t(K + "tinta_inainte_de", f=f),
             lambda r: ("", _num(r.prob_target_first), _pct(r.prob_target_first, 1, False))),
        ]
    if any(r.ev_r is not None for r in rows):
        cols.append(("ev_r", t(K + "ev_net_r", f=f), lambda r: ("", _num(r.ev_r), fmt_r(r.ev_r))))
    if any(r.breakeven_status is not None for r in rows):
        def be_cell(r: ScanRow) -> tuple[str, str, str]:
            if r.breakeven_status is None:
                return "", "", "—"
            if r.breakeven_drift is None:  # sortare: sub interval primul, peste interval ultimul
                return "", "-1e9" if r.breakeven_status == OUT_LOW else "1e9", rate_text(None, r.breakeven_status)
            return "", _num(r.breakeven_drift), rate_text(r.breakeven_drift, "ok")

        cols.append(("breakeven", t(K + "deriva_de_echilibru", f=f), be_cell))
    if settings.show_net:
        cols += [
            ("net_median", t(K + "mediana_neta", f=f), lambda r: ("", _num(r.net_median), _pct(r.net_median))),
            ("net_loss", t(K + "p_pierdere_neta", f=f),
             lambda r: ("", _num(r.net_prob_loss), _pct(r.net_prob_loss, 1, False))),
        ]
    if settings.show_cfd:
        cols += [
            ("closeout", t(K + "p_inchidere_fortata", f=f),
             lambda r: ("", _num(r.prob_closeout), _pct(r.prob_closeout, 1, False))),
            ("financing", t(K + "finantare_medie_eur", f=f), lambda r: ("", _num(r.mean_financing),
                                                                 "—" if r.mean_financing is None else num(r.mean_financing, ',.0f'))),
        ]
    if any(r.scenarios for r in rows):
        def sens_cell(r: ScanRow) -> tuple[str, str, str]:
            z, m = r.scenarios.get("zero", {}).get("prob_loss"), r.scenarios.get("moderat", {}).get("prob_loss")
            if z is None or m is None:
                return "", "", "—"
            mark = " ⚠" if r.rank_note else ""
            return "", _num(m), f"{_pct(z, 1, False)} → {_pct(m, 1, False)}{mark}"

        cols.append(("sens", t(K + "p_pierdere_zero", f=f), sens_cell))
    cols.append((None, t(K + "notes"), lambda r: ("note", "", "")))
    initial_sort = f' aria-sort="{"descending" if descending else "ascending"}"'
    head = "".join(f"<th{initial_sort if k == sort_key else ''}>{escape(h)}</th>" for k, h, _ in cols)
    body_rows = []
    for rank, r in enumerate(rows, start=1):
        cells = []
        for key, _, cell in cols:
            cls, v, text = cell(r)
            if key is None and cls == "n":
                cells.append(f'<td class="n" data-v="{rank}">{rank}</td>')
            elif key == "symbol":
                label = escape(r.symbol)
                inner = f'<a href="{escape(r.report)}">{label}</a>' if r.report else label
                title = f' title="{escape(r.original)}"' if r.original != r.symbol else ""
                cells.append(f'<td class="sym l" data-v="{label}"{title}>{inner}</td>')
            elif cls == "note":
                skipped_models = ', '.join(simulation.MODEL_LABELS.get(m, m) for m in r.skipped_models)
                notes = [t(K + "modele_sarite", p1=skipped_models)] if r.skipped_models else []
                notes += list(r.notes) + ([r.rank_note] if r.rank_note else [])
                cells.append(f'<td class="note">{escape("; ".join(n.rstrip(".") for n in notes))}</td>')
            elif key == "sens":  # „57.3% → 52.2% ⚠” se poate rupe pe două rânduri: tabelul rămâne în pagină
                cells.append(f'<td class="wrap" data-v="{v}">{escape(text)}</td>')
            else:
                cells.append(f'<td data-v="{v}">{escape(text)}</td>')
        body_rows.append("<tr>" + "".join(cells) + "</tr>")
    table = (
        '<div class="tablewrap"><table class="sortable"><thead><tr>' + head + '</tr></thead><tbody>'
        + "".join(body_rows) + '</tbody></table></div>'
        if rows else t(K + "p_class_sub")
    )
    skipped_html = (
        t(K + "h2_sarite_h2") + "".join(f"<li><b>{escape(s.symbol)}</b>: {escape(s.reason)}</li>" for s in skipped)
        + "</ul>"
        if skipped else t(K + "h2_sarite_h2_2")
    )
    sort_desc = f"{sort_key} {t(K + 'descrescator') if descending else t(K + 'crescator')}"
    parts = [
        t(K + "h1_scanare_simboluri", rows=len(rows)),
        t(K + "div_class_sub", stamp=stamp, f=escape(f), n_paths=settings.n_paths,
          models_txt=escape(models_txt), drift_mode=escape(settings.drift_mode), seed=settings.seed,
          escape=escape(simulation.LEVELS_MODE_LABELS[settings.levels_mode]), sort_desc=escape(sort_desc)),
        t(K + "p_class_sub_2", f=escape(f)),
        _levels_note(settings) if has_levels else "",
        _ev_note() if any(r.ev_r is not None for r in rows) else "",
        _currency_note(rows),
        _instrument_note(settings) if settings.show_net else "",
        _sensitivity_note(settings, sensitivity_summary) if any(r.scenarios for r in rows) else "",
        table,
        skipped_html,
        t(K + "div_class_warn"),
    ]
    return (
        t(K + "doctype_html_html", stamp=stamp, css=CSS, scan_css=SCAN_CSS,
          not_advice_html=disclaimer.NOT_ADVICE_HTML, parts="".join(parts), sort_js=SORT_JS)
    )


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ScanResult:
    rows: list[ScanRow]
    skipped: list[Skipped]
    csv_path: Path
    html_path: Path


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=t("scan.build_parser.scanare_pe_o")
    )
    p.add_argument("csv", nargs="?", help=t("scan.build_parser.csv_exportat_din"))
    p.add_argument("--symbols", default=None, help=t("scan.build_parser.lista_separata_prin"))
    p.add_argument("--max-symbols", type=int, default=100, help=t("scan.build_parser.limita_de_simboluri"))
    p.add_argument("--horizons", default="6m,1y", help=t("scan.build_parser.ex_6m_1y"))
    p.add_argument("--focus", default="1y", help=t("scan.build_parser.orizontul_folosit_in"))
    p.add_argument("--models", default=",".join(MODEL_ORDER), help=t("scan.build_parser.subset_din",
                                                                     model_order=','.join(MODEL_ORDER)))
    p.add_argument("--paths", type=int, default=2000, help=t("scan.build_parser.traiectorii_per_model"))
    p.add_argument("--calibration-years", type=float, default=5.0)
    p.add_argument("--confidence", type=float, default=0.95, help=t("scan.build_parser.nivelul_de_incredere"))
    p.add_argument("--drift", choices=("zero", "historical", "risk_free"), default="zero")
    p.add_argument("--levels-mode", choices=LEVELS_MODES, default="intraday",
                   help=t("scan.build_parser.tinta_stopul_verificate"))
    p.add_argument("--rf", type=float, default=0.0, help=t("scan.build_parser.rata_fara_risc"))
    p.add_argument("--interval", choices=SUPPORTED_INTERVALS, default="1d")
    p.add_argument("--periods", type=int, default=None,
                   help=t("scan.build_parser.bare_pe_an"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--target-pct", type=float, default=None,
                   help=t("scan.build_parser.tinta_fata_de"))
    p.add_argument("--stop-pct", type=float, default=None,
                   help=t("scan.build_parser.stop_fata_de"))
    p.add_argument("--min-obs", type=int, default=MIN_OBS,
                   help=t("scan.build_parser.randamente_minime_ca", min_obs=MIN_OBS))
    p.add_argument("--sort", default="prob_loss", choices=tuple(SORT_KEYS),
                   help=t("scan.build_parser.coloana_de_clasare"))
    direction = p.add_mutually_exclusive_group()
    direction.add_argument("--desc", action="store_true", help=t("scan.build_parser.sortare_descrescatoare"))
    direction.add_argument("--asc", action="store_true",
                           help=t("scan.build_parser.sortare_crescatoare_impl"))
    p.add_argument("--workers", type=int, default=1, help=t("scan.build_parser.fire_paralele_pentru"))
    p.add_argument("--sensitivity", action="store_true",
                   help=t("scan.build_parser.scenariile_de_deriva"))
    p.add_argument("--drift-moderate", type=float, default=DEFAULT_MODERATE_DRIFT,
                   help=t("scan.build_parser.cresterea_anuala_a", default_moderate_drift=DEFAULT_MODERATE_DRIFT))
    p.add_argument("--report-top", type=int, default=0, help=t("scan.build_parser.raport_html_individual"))
    p.add_argument("--out-dir", default=str(datahome.reports_dir()))
    p.add_argument("--cache-dir", default=str(datahome.cache_dir()))
    p.add_argument("--csv-dir", default=None, help=t("scan.build_parser.director_cu_simbol"))
    p.add_argument("--refresh", action="store_true", help=t("scan.build_parser.forteaza_re_descarcarea"))
    p.add_argument("--journal", action="store_true",
                   help=t("scan.build_parser.salveaza_fiecare_analiza"))
    db = default_db()
    p.add_argument("--journal-db", default=str(db), help=t("scan.build_parser.fisierul_jurnalului_impl",
                                                           default_db=db))
    p.add_argument("--open", action="store_true", help=t("scan.build_parser.deschide_html_ul"))
    p.add_argument("-v", "--verbose", action="store_true")
    add_instrument_args(p)
    return p


def run(args: argparse.Namespace, out: Callable[[str], None] = print) -> ScanResult:
    """Rulează scanarea completă din argumente.

    Raises:
        ValueError: argumente invalide sau listă de intrare inutilizabilă.
    """
    K = "scan.run."  # cheile din catalog ale funcției
    if not args.csv and not args.symbols:
        raise ValueError(t(K + "dati_un_csv"))
    if args.report_top < 0:
        raise ValueError(t(K + "report_top_trebuie"))
    instrument, notices = instrument_from_args(args)
    broker_profile = None
    overrides: dict[str, Any] = {}
    origin: dict[str, str] = {}
    if args.broker:
        broker_profile = load_broker(args.broker, args.brokers_dir or DEFAULT_BROKERS_DIR)
        _, overrides, origin, _ = manual_values_from_args(args)
        notices = [n for n in notices if not n.startswith(not_configured(False)[:40])]
        out(t(K + "costuri_din_profilul", display_name=broker_profile.display_name))
    for notice in notices:  # o singură dată, nu per simbol
        out(t(K + "nota", notice=notice))
    settings = ScanSettings(
        horizons=parse_horizons(args.horizons),
        focus=args.focus.strip().lower(),
        n_paths=args.paths,
        models=parse_models(args.models),
        calibration_years=args.calibration_years,
        drift_mode=args.drift,
        risk_free_rate=args.rf,
        confidence=args.confidence,
        seed=args.seed,
        interval=args.interval,
        periods_per_year=args.periods,
        target_pct=args.target_pct,
        stop_pct=args.stop_pct,
        min_obs=args.min_obs,
        journal_db=args.journal_db if args.journal else None,
        instrument=instrument,
        quote_currency=currency_mod.manual_currency,  # misiunea 36 (E9): symbols.toml din folderul de date
        sensitivity=args.sensitivity,
        moderate_drift=args.drift_moderate,
        levels_mode=args.levels_mode,
        broker=broker_profile,
        broker_overrides=overrides,
        broker_override_origin=origin,
        broker_max_age_days=args.broker_max_age_days or DEFAULT_MAX_AGE_DAYS,
    )
    raw: list[str | SymbolInput] = list(read_symbols_csv(args.csv)) if args.csv else []
    if args.symbols:
        raw += [s for s in args.symbols.split(",") if s.strip()]
    has_levels = settings.has_relative_levels or any(
        isinstance(e, SymbolInput) and (e.target is not None or e.stop is not None) for e in raw
    )
    if args.sort in LEVEL_SORT_KEYS and not has_levels:
        raise ValueError(t(K + "sort_cere_niveluri", sort=args.sort))
    descending = True if args.desc else False if args.asc else default_descending(args.sort)
    items, skipped = prepare_symbols(raw, args.max_symbols)
    out(t(K + "simboluri_de_analizat", items=len(items))
        + (t(K + "sarite_la_citire", skipped=len(skipped)) if skipped else ""))

    def progress(done: int, total: int, item: ScanItem, status: str) -> None:
        out(f"[{done}/{total}] {item.label}: {status}")

    manager = build_data_manager(args.cache_dir, args.interval, args.csv_dir)
    started = time.perf_counter()
    rows, failed = scan_symbols(items, manager, settings, workers=args.workers, force_refresh=args.refresh, progress=progress)
    skipped += failed
    rows = sort_rows(rows, args.sort, descending)
    sens_summary = scenario_ranking(rows, args.sort, descending) if settings.sensitivity else []
    for line in sens_summary:
        out(line)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for row in rows[: args.report_top]:
        out(t(K + "raport_individual", symbol=row.symbol))
        # raport „complet”: orizonturile standard + cele ale scanării, aceiași parametri ca în tabel
        sim_cfg, risk_cfg = settings.configs_for(to_yahoo_symbol(row.symbol), {**DEFAULT_HORIZONS, **settings.horizons})
        try:
            row_instrument, row_costs = settings.instrument_for(row.symbol, manager.cached_currency(row.symbol))
            data_levels = TradeLevels(target=row.target_level, stop=row.stop_level)  # în unitatea datelor
            run_full_analysis(row.symbol, manager, levels=scale_levels(data_levels, row_instrument.scale),
                              sim_config=sim_cfg, risk_config=risk_cfg, out_dir=out_dir, copy_prompt=False,
                              journal_db=settings.journal_db, journal_info={"source": "scan-report"},
                              instrument=row_instrument, lot_size=row_instrument.lot_size,
                              moderate_drift=settings.moderate_drift, cost_sources=row_costs,
                              quote_currency=settings.quote_currency(row.symbol) if settings.quote_currency else None,
                              periods_auto=settings.periods_per_year is None)
        except (DataManagerError, RiskEngineError, SimulationError, ValueError) as exc:
            row.notes += (t(K + "raportul_individual_a", exc=exc),)
    attach_reports(rows, out_dir)

    stamp = datetime.now()
    stem = out_dir / f"scan_{stamp:%Y%m%d_%H%M}"
    csv_path, html_path = stem.with_suffix(".csv"), stem.with_suffix(".html")
    write_csv(rows, skipped, csv_path, settings)
    html_path.write_text(
        build_scan_html(rows, skipped, settings, sort_key=args.sort, descending=descending, generated_at=stamp,
                        sensitivity_summary=sens_summary),
        encoding="utf-8",
    )
    out(t(K + "gata_in_s", p1=time.perf_counter() - started, rows=len(rows), skipped=len(skipped)))
    return ScanResult(rows, skipped, csv_path, html_path)


def main(argv: Sequence[str] | None = None) -> int:
    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    args = build_parser().parse_args(join_dash_values(argv))  # „--horizons -1m” → mesaj clar (A13-26)
    # simbolurile sărite apar în raport; logurile de avertisment ar amesteca progresul
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.ERROR, format="%(levelname)s %(name)s: %(message)s")
    if not args.verbose:  # „possibly delisted” etc. repetă motivul care apare deja la „Sărite”
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    setup_file_log()
    try:
        with broker.terms_context(args.broker, args.brokers_dir):  # etichetele brokerului (misiunea 8.1)
            result = run(args)
    except ValueError as exc:
        log_error_to_file("scan", f"{type(exc).__name__}: {exc}")  # pe ecran o singură dată (A13-47)
        print(t("scan.main.eroare", exc=exc), file=sys.stderr)
        return 2
    print(f"CSV:  {result.csv_path.resolve()}")
    print(f"HTML: {result.html_path.resolve()}")
    if args.open:
        webbrowser.open(result.html_path.resolve().as_uri())
    return 0 if result.rows else 1


if __name__ == "__main__":
    sys.exit(main())
