"""services.py — logica interfeței (fără Streamlit): listă, analiză, comparare, istoric, calibrare, setări.

``app.py`` doar afișează; tot ce se calculează sau se salvează trece prin funcțiile de aici, testate cu un provider
de date fals (fără rețea). Căile (date, rapoarte, ``instrument.toml``) vin din :class:`AppPaths`, deci testele și
verificările rulează în directoare separate, fără să atingă fișierele utilizatorului.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
from decimal import Decimal
import shutil
import webbrowser
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import pandas as pd
import pyperclip

import clock

from errors import friendly, memory_error
from key_figures import key_figures
from sanitize import register_symbols
from input_checks import capital_warning, check_capital, check_levels

from analyze import MAX_HORIZON_YEARS, MIN_HORIZON_BARS, parse_horizons
from data_manager import (CsvProvider, DataManager, DataManagerConfig, DataManagerError, LoadResult, SourceUnavailableError, SymbolNotFoundError,
                          not_found_message, to_yahoo_symbol)
from drift_compare import ALL, DriftComparison, compare_drifts, drift_label
from instrument import INSTRUMENT_KINDS, InstrumentConfig, config_to_section, dump_toml_sections, load_toml_sections
from journal import MIN_N, AnalysisFilter, EvaluationReport, JournalError, evaluate
from pipeline import AnalysisResult, build_configs, build_data_manager, periods_per_year_for, run_full_analysis
from prompt_generator import PromptConfig, clipboard_off
from risk_engine import RiskEngineError, extract_close
from scan import ScanItem, ScanRow, ScanSettings, Skipped, analyze_scan_item, sort_rows, tradingview_candidates
from breakeven_drift import breakeven_lines
from cost_checks import spread_floor_lines
from history_replay import recent_lines
from vol_check import vol_sensitivity_lines
from shares_compare import SharesVariant, apply_spread_inputs, grid_lines, grid_table, method_lines, shares_variant
from shares_compare import comparison_lines as shares_lines
from shares_compare import comparison_table as shares_table
from broker import (
    DEFAULT_BROKERS_DIR, DEFAULT_MAX_AGE_DAYS, GENERIC_MARGIN_CLOSEOUT, GENERIC_MARGIN_WARNING, INSTRUMENTS_FILE,
    PLATFORM_FILE, PROFILE_FILE, BrokerError,
    ResolvedInstrument, list_brokers, load_broker, pct_text,
    provenance_lines, provenance_table, resolve_instrument_config)
from expectancy import expectancy, expectancy_lines
from quotes import Quote, make_quote, spread_from_quote
import symbol_links
import currency
from currency import QuoteCurrency, detect_currency, resolve_currency
from fx import ACCOUNT_CURRENCY, FX_FRESH_DAYS, FxError, cached_rate, fx_for, manual_check
from level_context import context_lines
from level_modes import closeout_lines_for, mode_lines, mode_rows, replay_mode_lines, replay_pair
from sensitivity import closeout_at, scenario_label, sensitivity_lines
from simulation import (
    MemoryLimitError,
    check_memory,
    DECISION_PATHS, ROUGH_PATHS, MIN_OBS, DEFAULT_MODERATE_DRIFT, LEVELS_MODES, MODEL_ORDER, SimulationError,
    scenario_rates)
from store import RunRecord, Store, StoreError, WatchItem, status_labels
import instrument
import run_archive
import simulation
import broker
import shares_compare
import disclaimer
import backtest_universe
import display_currency as dcur
import i18n
import tail_note
from i18n import lazy_texts, t

logger = logging.getLogger(__name__)
PARAMS_KEY = "analysis_params"
#: Variabilele de mediu care mută directoarele aplicației (folosite de teste și de verificări).
ENV_VARS: dict[str, str] = {
    "data_dir": "QUANT_RISK_DATA_DIR",
    "reports_dir": "QUANT_RISK_REPORTS_DIR",
    "instrument_toml": "QUANT_RISK_INSTRUMENT_TOML",
    "csv_dir": "QUANT_RISK_CSV_DIR",
    "brokers_dir": "QUANT_RISK_BROKERS_DIR",
}


# --------------------------------------------------------------------------- #
# Căi și parametri
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AppPaths:
    """Unde citește și scrie aplicația. Implicit: ``data/``, ``reports/``, ``instrument.toml``, ``brokers/``."""

    data_dir: Path = Path("data")
    reports_dir: Path = Path("reports")
    instrument_toml: Path = Path("instrument.toml")
    csv_dir: Path | None = None
    brokers_dir: Path = DEFAULT_BROKERS_DIR

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def watchlist_db(self) -> Path:
        return self.data_dir / "watchlist.sqlite"

    @property
    def journal_db(self) -> Path:
        return self.data_dir / "journal.sqlite"

    @classmethod
    def resolve(cls, argv: Sequence[str] = (), env: Mapping[str, str] | None = None) -> AppPaths:
        """Din variabilele :data:`ENV_VARS` și din argumentele de după ``--``
        (``streamlit run app.py -- --data-dir D --reports-dir R --instrument-config F --csv-dir C --brokers-dir B``);
        argumentele au prioritate."""
        env = os.environ if env is None else env
        values: dict[str, str] = {name: env[var] for name, var in ENV_VARS.items() if env.get(var)}
        p = argparse.ArgumentParser(add_help=False)
        p.add_argument("--data-dir")
        p.add_argument("--reports-dir")
        p.add_argument("--instrument-config")
        p.add_argument("--csv-dir")
        p.add_argument("--brokers-dir")
        args, _ = p.parse_known_args(list(argv))
        for name, value in (("data_dir", args.data_dir), ("reports_dir", args.reports_dir),
                            ("instrument_toml", args.instrument_config), ("csv_dir", args.csv_dir),
                            ("brokers_dir", args.brokers_dir)):
            if value:
                values[name] = value
        return cls(**{name: Path(value) for name, value in values.items()})

    def with_reports_dir(self, reports_dir: str | None) -> AppPaths:
        return replace(self, reports_dir=Path(reports_dir)) if reports_dir else self


@dataclass(frozen=True)
class AnalysisParams:
    """Parametrii analizei din pagina „Setări” (salvați în baza listei)."""

    horizons: str = "1m,3m,6m,1y,2y"
    focus: str = "1y"
    n_paths: int = DECISION_PATHS  # 20 000 pentru decizie; sub acest număr raportul spune „estimare grosieră”
    models: tuple[str, ...] = MODEL_ORDER
    calibration_years: float = 5.0
    drift_mode: str = "zero"
    risk_free_rate: float = 0.0
    confidence: float = 0.95
    seed: int = 42
    capital: float | None = None
    risk_fraction: float = 0.01
    max_position: float = 1.0
    replay: bool = True
    replay_step: int = 5
    journal: bool = True
    reports_dir: str | None = None
    sensitivity: bool = True
    moderate_drift: float = DEFAULT_MODERATE_DRIFT
    levels_mode: str = "intraday"
    broker: str | None = None  # profilul din brokers/ (costurile vin din fișierele lui); None = doar instrument.toml
    monthly_turnover: float = 0.0  # rulajul deja făcut luna aceasta (plafonul lunar de comision al brokerului)
    #: Misiunea 20 (E5): răspunsul la „Rulajul tău din luna aceasta a depășit plafonul?” — ``no`` / ``yes`` /
    #: ``amount`` (suma din ``monthly_turnover``); ``None`` = salvat înainte de M20 (o sumă > 0 = ``amount``).
    turnover_mode: str | None = None
    broker_max_age_days: int = DEFAULT_MAX_AGE_DAYS
    compare_shares: bool = True  # la CFD: aceeași poziție ca acțiuni reale (cu broker: doar dacă profilul o suportă)
    levels_grid: bool = False  # grila de niveluri (stop × țintă) pe aceleași traiectorii — mai lent
    prompt_lang: str = ""  # limba promptului pentru alte AI-uri; "" = limba interfeței
    view: str = ""  # afișarea analizei: "" = automat („Simplu” la primele analize), "simple" / "detailed"
    #: Misiunea 27: moneda în care se AFIȘEAZĂ sumele analizei — ``account`` (moneda contului, implicit) /
    #: ``instrument`` (moneda instrumentului, cu cursul analizei); comutatorul din antet o schimbă pe sesiune.
    display_currency: str = dcur.DEFAULT_MODE
    #: Misiunea 22 (E2): cursul valutar e „proaspăt” dacă ultima închidere a perechii are cel mult atâtea zile
    #: lucrătoare (avertismentul de conversie e atunci informativ); Setări → Avansat.
    fx_fresh_days: int = FX_FRESH_DAYS
    #: Misiunea 29 (E2): pragurile de marjă „implicit generic — verifică la broker” (equity / marjă: 1,0 = 100%), doar
    #: la CFD și doar când nici contul confirmat (``platform.toml``), nici profilul nu le dau; Setări → Avansat.
    margin_warning_generic: float = GENERIC_MARGIN_WARNING
    margin_closeout_generic: float = GENERIC_MARGIN_CLOSEOUT

    def margin_generic(self) -> dict[str, float]:
        """Pragurile generice pentru ``broker.resolve_instrument_config(generic=…)``."""
        return {"margin_warning_level": float(self.margin_warning_generic),
                "margin_closeout_level": float(self.margin_closeout_generic)}

    def validate(self) -> AnalysisParams:
        """Raises: ValueError cu un mesaj pentru utilizator."""
        horizons = parse_horizons(self.horizons)
        if self.focus not in horizons:
            raise ValueError(t("services.validate.orizontul_principal_nu", focus=self.focus,
                               horizons=', '.join(horizons)))
        if self.levels_mode not in LEVELS_MODES:
            raise ValueError(t("services.validate.metoda_nivelurilor_trebu", levels_modes=', '.join(LEVELS_MODES)))
        sim_cfg, _ = build_configs(periods_per_year=252, horizons=horizons, n_paths=self.n_paths,
                                   models=tuple(self.models), calibration_years=self.calibration_years,
                                   drift_mode=self.drift_mode, risk_free_rate=self.risk_free_rate,
                                   confidence=self.confidence, seed=self.seed)
        check_memory(sim_cfg, use_free=False)  # misiunea 15 (A13-26): plafonul fix (memoria liberă: la rulare)
        if self.capital is not None and not (math.isfinite(self.capital) and self.capital > 0):
            raise ValueError(t("services.validate.capitalul_trebuie_sa"))
        if not 0 < self.risk_fraction <= 1:
            raise ValueError(t("services.validate.riscul_la_stop"))
        if not 0 < self.max_position <= 1:
            raise ValueError(t("services.validate.plafonul_pozitiei_trebui"))
        if self.replay_step < 1:
            raise ValueError(t("services.validate.pasul_rejucarii_trebuie"))
        if not (math.isfinite(self.monthly_turnover) and self.monthly_turnover >= 0):
            raise ValueError(t("services.validate.rulajul_lunar_trebuie"))
        if self.turnover_mode is not None and self.turnover_mode not in TURNOVER_ANSWERS:
            raise ValueError(t("services.validate.turnover_mode", answers=", ".join(TURNOVER_ANSWERS)))
        if self.broker_max_age_days < 1:
            raise ValueError(t("services.validate.pragul_de_actualitate"))
        if self.fx_fresh_days < 1:
            raise ValueError(t("services.validate.fx_fresh_days"))
        if not (0 < self.margin_closeout_generic <= 1 and self.margin_closeout_generic < self.margin_warning_generic
                <= 10):
            raise ValueError(t("services.validate.margin_generic", warn=self.margin_warning_generic,
                               close=self.margin_closeout_generic))
        if self.view and self.view not in ("simple", "detailed"):
            raise ValueError(t("services.validate.view"))
        if self.display_currency not in dcur.MODES:
            raise ValueError(t("services.validate.display_currency", modes=", ".join(dcur.MODES)))
        if self.prompt_lang and self.prompt_lang not in i18n.LANGS:
            raise ValueError(t("services.validate.prompt_lang", langs=", ".join(i18n.LANGS)))
        try:
            scenario_rates(self.risk_free_rate, self.moderate_drift)
        except ValueError as exc:
            raise ValueError(t("services.validate.deriva_moderata", exc=exc)) from exc
        return self

    @property
    def turnover_answer(self) -> str:
        """Răspunsul efectiv la întrebarea despre rulaj (``no`` / ``yes`` / ``amount``)."""
        if self.turnover_mode in TURNOVER_ANSWERS:
            return self.turnover_mode
        return "amount" if self.monthly_turnover else "no"

    def with_turnover(self, answer: str, amount: float | None = None) -> AnalysisParams:
        """Parametrii cu răspunsul la întrebarea despre rulaj: ``no`` → 0; ``yes`` → peste plafon (plafonul se ia din
        profil la analiză); ``amount`` → suma dată (0 dacă lipsește)."""
        if answer not in TURNOVER_ANSWERS:
            raise ValueError(t("services.validate.turnover_mode", answers=", ".join(TURNOVER_ANSWERS)))
        value = float(amount or 0.0) if answer == "amount" else 0.0
        return replace(self, turnover_mode=answer, monthly_turnover=value)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["models"] = list(self.models)
        return d

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AnalysisParams:
        """Din setările salvate; numerele primesc tipul câmpului (în SQLite/JSON un ``10000`` salvat e int, iar un
        ``5000.0`` e float), ca restul aplicației să vadă mereu aceleași tipuri.

        Raises:
            TypeError, ValueError: o valoare nu e un număr (sau nu e întreagă la un câmp întreg).
        """
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if "models" in known:
            known["models"] = tuple(known["models"])
        for name in _PARAM_FLOATS:
            if known.get(name) is not None:
                known[name] = float(known[name])
        for name in _PARAM_INTS:
            if known.get(name) is not None:
                x = float(known[name])
                if not x.is_integer():
                    raise ValueError(t("services.from_dict.trebuie_sa_fie", name=name, known=known[name]))
                known[name] = int(x)
        return cls(**known)


#: Răspunsurile la întrebarea despre rulajul lunii (misiunea 20, E5).
TURNOVER_ANSWERS: tuple[str, ...] = ("no", "yes", "amount")


def turnover_rule(profile: Any, kind: str) -> Any:
    """Regula de comision cu plafon lunar a profilului pentru ``kind`` (acțiuni / ETF la XTB), altfel ``None``."""
    rule = profile.commission.get(kind) if profile is not None else None
    return rule if rule is not None and rule.monthly_free_turnover is not None else None


def turnover_value(params: AnalysisParams, profile: Any, kind: str) -> float | None:
    """Rulajul folosit în analiză pentru ``kind`` după răspuns: ``yes`` = plafonul profilului (toată tranzacția peste
    plafon), ``amount`` = suma (``None`` dacă e 0: ca înainte), ``no`` = ``None`` (implicit 0)."""
    answer = params.turnover_answer
    if answer == "yes":
        rule = turnover_rule(profile, kind)
        return float(rule.monthly_free_turnover) if rule is not None else None
    if answer == "amount" and params.monthly_turnover:
        return float(params.monthly_turnover)
    return None


#: Câmpurile numerice ale :class:`AnalysisParams`, după tip (pentru citirea setărilor salvate).
_PARAM_FLOATS: tuple[str, ...] = ("calibration_years", "risk_free_rate", "confidence", "capital", "risk_fraction",
                                  "max_position", "moderate_drift", "monthly_turnover", "margin_warning_generic",
                                  "margin_closeout_generic")
_PARAM_INTS: tuple[str, ...] = ("n_paths", "seed", "replay_step", "broker_max_age_days", "fx_fresh_days")


def load_params(store: Store) -> tuple[AnalysisParams, str | None]:
    """Parametrii salvați; dacă baza sau valorile sunt invalide, cei impliciți plus un avertisment."""
    try:
        raw = store.get_setting(PARAMS_KEY)
    except StoreError as exc:
        return AnalysisParams(), t("services.load_params.setarile_nu_pot", exc=exc)
    if not raw:
        return AnalysisParams(), None
    try:
        return AnalysisParams.from_dict(raw).validate(), None
    except (TypeError, ValueError) as exc:
        return AnalysisParams(), t("services.load_params.setarile_salvate_sunt", exc=exc)


def save_params(store: Store, params: AnalysisParams) -> None:
    """Raises: ValueError (parametri invalizi), StoreError."""
    store.set_setting(PARAMS_KEY, params.validate().to_dict())


# --------------------------------------------------------------------------- #
# Câmpurile numerice ale interfeței (``app.num_input``)
# --------------------------------------------------------------------------- #
# Misiunea 42: citirea unui număr tastat în aplicație (câmpurile text, nu <input type="number">)
# --------------------------------------------------------------------------- #
#: Simbolurile / codurile monetare tolerate la capetele unui număr („€ 20 000”, „20.000 EUR”), scoase înainte de citire.
_MONEY_AT_ENDS = re.compile(r"^\s*(?:€|\$|£|EUR|USD|GBP|CHF|RON)\s*|\s*(?:€|\$|£|EUR|USD|GBP|CHF|RON)\s*$", re.I)
_MINUS = str.maketrans({"\u2212": "-", "\u2013": "-"})  # minusul tipografic și liniuța scurtă


@dataclass(frozen=True)
class NumberRead:
    """Ce a înțeles aplicația dintr-un câmp numeric: ``status`` = ``value`` / ``empty`` (gol = sensul câmpului: cont
    exemplu, la piață, din profil, automat) / ``rejected`` (ilizibil, ambiguu sau în afara limitelor — nu se salvează);
    ``message`` = numele câmpului, ce s-a scris și ce se acceptă; ``echo`` = „Citit: …” în formatul limbii."""

    status: str
    value: float | int | None
    text: str
    message: str | None = None
    echo: str | None = None


#: Revizuirea E1: peste această valoare absolută un număr tastat nu mai e exact ca ``float`` (2**53 ≈ 9e15) → refuzat.
MAX_ABS_NUMBER = 1e15
#: Spațiile (și apostroful) acceptate doar ca separator de grupe de câte 3 cifre („20 000,5”, „1'234”); „1 5” nu e 15.
_SPACE_GROUPS = re.compile(r"[+-]?\d{1,3}(?:[ \u00a0\u202f\u2009']\d{3})+(?:[.,]\d+)?")
_SPACE_CHARS = " \u00a0\u202f\u2009'"


def _plain(value: float) -> str:
    """Cea mai scurtă scriere zecimală exactă a lui ``value`` (fără exponent, punct zecimal): 1e-07 → „0.0000001”."""
    s = format(Decimal(repr(float(value))), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _limit_text(x: float) -> str:
    return format_number(x)  # aceeași formă ca valorile din câmp (fără exponent, fără „1.000” ambiguu)


def format_number(value: float | int | None, *, lang: str | None = None, decimals: int | None = None,
                  integer: bool = False) -> str:
    """Valoarea salvată, cum se arată în câmp (formatul limbii: „20.000,00” / „20,000.00”). Testul dus-întors:
    ``read_number(format_number(v))`` = v, exact. Fără separator de mii când nu există zecimale („1.500” ar fi citit
    înapoi ca ambiguu); zecimalele cerute sunt un minim — o valoare cu mai multe zecimale nu e rotunjită (0,0001234 nu
    devine „0,00”, 0,825 cu ``decimals=0`` nu devine „1”). Doar ``integer`` rotunjește, la jumătate în sus (``floor(x +
    0,5)``, convenția proiectului). O valoare nefinită (salvată stricat) → câmp gol."""
    if value is None:
        return ""
    lang = lang or i18n.current()
    v = float(value)
    if not math.isfinite(v):
        return ""
    if integer:
        return str(math.floor(v + 0.5))
    whole, _, frac = _plain(v).partition(".")
    if decimals is not None and len(frac) < decimals:
        frac = frac.ljust(decimals, "0")
    if not frac:
        return whole
    dec = i18n.decimal_sep(lang)
    thousands = "." if dec == "," else ","
    neg = whole.startswith("-")
    grouped = f"{int(whole.lstrip('-')):,}".replace(",", thousands)
    return ("-" if neg else "") + grouped + dec + frac


def read_number(text: str | None, *, lang: str | None = None, lo: float | None = None, hi: float | None = None,
                lo_open: bool = False, integer: bool = False, percent: bool = False, label: str = "",
                decimals: int | None = None, saved: bool = False) -> NumberRead:
    """Textul unui câmp numeric → :class:`NumberRead`. Regulile sunt ale lui ``i18n.parse_number`` (și editorul
    „Listă”: ambii separatori → ultimul e zecimalul; separatorul de mii al limbii urmat de exact 3 cifre = ambiguu, mesaj),
    plus minusul tipografic, simbolurile monetare la capete și „%” la câmpurile procentuale. ``lo`` / ``hi`` sunt incluse
    (``lo_open`` = strict peste ``lo``); ``integer`` = fără zecimale (nicio trunchiere). Nimic nu e corectat în tăcere.
    ``saved`` (misiunea 43): textul e valoarea SALVATĂ scrisă de program, nu tastată → mesajul de limite spune „valoarea
    salvată … nu e acceptată”, nu „ai scris …”."""
    lang = lang or i18n.current()
    raw = "" if text is None else str(text)
    shown = raw.strip()
    with i18n.using(lang):
        s = shown.translate(_MINUS)
        if percent:
            s = s.rstrip().removesuffix("%")
        s = _MONEY_AT_ENDS.sub("", s)
        core = re.sub(r"^([+-])\s+", r"\1", s.strip())  # „- 20 000” = „-20 000”
        s = core
        # revizuirea E1 (și verificarea ei): orice spațiu / apostrof doar ca separator de grupe de câte 3 cifre
        if re.search(r"[\s']", core) and not _SPACE_GROUPS.fullmatch(core):  # „1 5”, „1\t5” nu sunt 15
            why = t("i18n.parse_number.invalid", text=shown)
            return NumberRead("rejected", None, shown, t("services.read_number.prefix", label=label, why=why))
        try:
            value = i18n.parse_number(s, lang)
        except ValueError as exc:
            why = str(exc)
            if core and core != shown:  # mesajul citează ce s-a scris, nu textul curățat (doar textul dintre ghilimele)
                for left, right in (("„", "”"), ("“", "”")):
                    why = why.replace(left + core + right, left + shown + right)
            return NumberRead("rejected", None, shown, t("services.read_number.prefix", label=label, why=why))
        if value is None:
            if s.strip() or shown.replace("\u00a0", "").strip():  # doar un simbol monetar / „%”: nu e un număr
                why = t("i18n.parse_number.invalid", text=shown)
                return NumberRead("rejected", None, shown, t("services.read_number.prefix", label=label, why=why))
            return NumberRead("empty", None, shown)
        k = "services.read_number."
        s_ = "_saved" if saved else ""  # misiunea 43: valoarea SALVATĂ (nu tastată) — „valoarea salvată … nu e acceptată”
        if value is not None and abs(value) >= MAX_ABS_NUMBER:  # revizuirea E1: nu se rotunjește în tăcere
            return NumberRead("rejected", None, shown, t(k + "too_large" + s_, label=label, text=shown))
        if integer and not float(value).is_integer():
            return NumberRead("rejected", None, shown, t(k + "integer" + s_, label=label, text=shown))
        low = lo is not None and (value <= lo if lo_open else value < lo)
        high = hi is not None and value > hi
        if low or high:
            if lo_open and hi is None:
                msg = t(k + "greater" + s_, label=label, text=shown, lo=_limit_text(lo))
            elif lo is not None and hi is not None:
                msg = t(k + ("between_open" if lo_open else "between") + s_, label=label, text=shown,
                        lo=_limit_text(lo), hi=_limit_text(hi))
            elif lo is not None:
                msg = t(k + "at_least" + s_, label=label, text=shown, lo=_limit_text(lo))
            else:
                msg = t(k + "at_most" + s_, label=label, text=shown, hi=_limit_text(hi))
            return NumberRead("rejected", None, shown, msg)
        out: float | int = int(value) if integer else float(value)
        # revizuirea E1: ecoul = valoarea citită întreagă (zecimalele câmpului sunt un minim, nu o rotunjire)
        echo_value = format_number(out, lang=lang, decimals=decimals, integer=integer)
        echo = t(k + ("echo_pct" if percent else "echo"), value=echo_value)
        return NumberRead("value", out, shown, None, echo)


# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class NumericField:
    """Argumentele unui câmp numeric: valoarea, minimul, maximul și pasul de ACELAȘI tip, valoarea în interval."""

    value: float | int | None
    min_value: float | int | None
    max_value: float | int | None
    step: float | int | None
    note: str | None = None  # valoarea primită a fost ajustată (în afara intervalului, nenumerică, neîntreagă)


def _as_number(raw: Any) -> float | None:
    """Numărul din ``raw`` (int, float, text numeric); ``None`` pentru gol, NaN, ±inf, bool sau text nenumeric."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        x = float(raw)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _num_text(x: float | int) -> str:
    return f"{x:g}" if isinstance(x, float) else str(x)


def numeric_field(value: Any, min_value: float | None = None, max_value: float | None = None,
                  step: float | None = None, *, integer: bool = False, allow_none: bool = True,
                  default: float | None = None) -> NumericField:
    """Pregătește un câmp numeric pentru Streamlit, care refuză numerele de tipuri amestecate
    (``StreamlitMixedNumericTypesError``: ex. ``leverage = 5`` din instrument.toml, un int, lângă limite float) și
    valorile în afara limitelor (``StreamlitValueBelowMinError`` / ``StreamlitValueAboveMaxError``).

    Valoarea, minimul, maximul și pasul devin toate ``int`` (``integer=True``, rotunjite) sau toate ``float``. O
    valoare lipsă sau nenumerică (``None``, NaN, ±inf, bool, text) → câmp gol dacă ``allow_none``, altfel ``default``
    (ori minimul, ori 0). O valoare în afara [min, max] → limita cea mai apropiată. Orice valoare primită care a fost
    schimbată are o notă pentru utilizator (câmpul arată altceva decât ce e salvat, iar salvarea o înlocuiește).
    """
    def conv(x: float) -> float | int:
        return int(round(x)) if integer else float(x)

    lo = None if min_value is None else conv(min_value)
    hi = None if max_value is None else conv(max_value)
    stp = None if step is None else conv(step)
    x = _as_number(value)
    if x is None:
        if allow_none:
            shown: float | int | None = None
            after = t("services.numeric_field.campul_e_gol")
        else:
            fallback = default if default is not None else (lo if lo is not None else 0)
            shown = conv(fallback)
            after = t("services.numeric_field.campul_arata", shown=_num_text(shown))
        note = None if value is None else t("services.numeric_field.valoarea_salvata_nu", value=value, after=after)
        return NumericField(shown, lo, hi, stp, note)
    out = conv(x)
    note = None
    if lo is not None and out < lo:
        note = (t("services.numeric_field.valoarea_salvata_e", x=_num_text(x), lo=_num_text(lo)))
        out = lo
    elif hi is not None and out > hi:
        note = (t("services.numeric_field.valoarea_salvata_e_2", x=_num_text(x), hi=_num_text(hi)))
        out = hi
    elif integer and abs(x - out) > 1e-9:
        note = t("services.numeric_field.valoarea_salvata_nu_2", x=_num_text(x), out=out)
    return NumericField(out, lo, hi, stp, note)


# --------------------------------------------------------------------------- #
# Instrumente (instrument.toml)
# --------------------------------------------------------------------------- #
def load_instrument_configs(path: Path, broker: str | None = None, missing_note: bool = True
                            ) -> tuple[dict[str, InstrumentConfig], list[str]]:
    """Configurația fiecărui tip din ``instrument.toml``; fișier lipsă sau invalid → fără valori + mesaj. Cu un profil
    de broker activ (``broker``), costurile vin din profil, iar fișierul are doar valorile manuale: un fișier lipsă
    NU înseamnă rezultate brute. ``missing_note=False`` (aplicația pornită din pachet: costurile vin din asistentul
    de broker) = fără nota „nu există”; un fișier invalid are mesajul lui oricum."""
    notes: list[str] = []
    sections: dict[str, dict[str, Any]] = {}
    fallback = t("services.load_instrument.se_foloseste_doar",
                 broker=broker) if broker else t("services.load_instrument.se_folosesc_costuri")
    if path.is_file():
        try:
            sections = load_toml_sections(path)
        except ValueError as exc:
            notes.append(t("services.load_instrument.pana_la_corectare", exc=exc, fallback=fallback))
    elif not missing_note:
        pass
    elif broker:
        notes.append(t("services.load_instrument.nu_exista_fara", path=path, broker=broker))
    else:
        notes.append(t("services.load_instrument.nu_exista_costurile", path=path))
    configs: dict[str, InstrumentConfig] = {}
    for kind in INSTRUMENT_KINDS:
        try:
            configs[kind] = InstrumentConfig(kind=kind, **sections.get(kind, {}))
        except (TypeError, ValueError) as exc:
            notes.append(t("services.load_instrument.sectiunea_din_e", kind=kind, path=path, exc=exc,
                           fallback=fallback))
            configs[kind] = InstrumentConfig(kind)
    return configs, notes


def cost_notice(cfg: InstrumentConfig, cost_sources: ResolvedInstrument | None = None) -> str | None:
    """Avertismentul „costuri neconfigurate”. Cu un profil de broker care are reguli pentru tipul instrumentului nu
    apare (sursa costurilor e în bannerul de sus, chiar dacă unele costuri sunt 0 la acel broker); fără profil, doar
    dacă instrument.toml nu dă niciun cost; cu un profil fără nicio regulă pentru tip, spune asta."""
    if cost_sources is not None:
        if profile_covers_kind(cost_sources):
            return None
        return (t("services.cost_notice.profilul_nu_are", broker_label=cost_sources.broker_label, label=cfg.label))
    if cfg.has_costs:
        return None
    return (t("services.cost_notice.costurile_pentru_nu", label=cfg.label))


#: Originile care înseamnă că valoarea vine din fișierele brokerului (nu din valorile generice ale programului).
_PROFILE_ORIGINS = frozenset({"csv", "profil", "minim", "platforma"})


def profile_covers_kind(res: ResolvedInstrument) -> bool:
    """``True`` dacă profilul are cel puțin o regulă pentru tipul instrumentului (rândul din tabel, comision, taxă de
    conversie, minimul de spread etc.); altfel toate costurile sunt valorile generice ale programului."""
    return any(f.origin in _PROFILE_ORIGINS for f in res.provenance)


def instrument_toml_text(configs: Mapping[str, InstrumentConfig]) -> str:
    return dump_toml_sections({k: config_to_section(v) for k, v in configs.items()}, t("services.toml_header"))


@dataclass(frozen=True)
class SavedCosts:
    """Rezultatul salvării ``instrument.toml`` (misiunea 35, A3).

    Attributes:
        text: Textul scris.
        backup: Copia fișierului de dinainte (``instrument.toml.bak-AAAAMMZZ``, apoi ``-2`` …); ``None`` = nu exista.
        previous_invalid: Fișierul de dinainte nu era valid: ``"file"`` = nu se putea citi deloc (s-au salvat doar
            valorile paginii, în toate secțiunile), ``"sections"`` = doar unele secțiuni; ``""`` = valid (restul e în copie).
    """

    text: str
    backup: Path | None
    previous_invalid: str = ""


def backup_copy(path: Path, day: date) -> Path:
    """Copia ``<fișier>.bak-AAAAMMZZ`` (a doua din aceeași zi: ``…-2`` …; nimic nu se suprascrie), ca la
    ``platform.toml`` (``wizard.backup_platform``)."""
    name = f"{path.name}.bak-{day:%Y%m%d}"
    target, n = path.parent / name, 1
    while target.exists():
        n += 1
        target = path.parent / f"{name}-{n}"
    shutil.copy2(path, target)
    return target


def save_instrument_configs(path: Path, configs: Mapping[str, InstrumentConfig], *, overwrite: bool,
                            today: date | None = None) -> SavedCosts:
    """Scrie ``instrument.toml`` (atomic). Un fișier existent se suprascrie doar cu ``overwrite=True``, după o copie
    (:func:`backup_copy`, misiunea 35: înainte se suprascria fără copie). Comentariile scrise de mână rămân doar în copie:
    niciun scriitor TOML care să le păstreze nu e printre dependențe (limită).

    Raises:
        FileExistsError: fișierul există și nu s-a confirmat suprascrierea.
        OSError: copia sau scrierea a eșuat (nimic nu e scris dacă eșuează copia).
    """
    text = instrument_toml_text(configs)
    if path.exists() and not overwrite:
        raise FileExistsError(t("services.save_instrument.exista_deja_confirma", path=path))
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.is_file()
    previous_invalid = ""
    if existed:
        try:  # „file” = fișierul nu se citește deloc (nicio secțiune păstrată); „sections” = doar unele secțiuni
            load_toml_sections(path)
            previous_invalid = "sections" if load_instrument_configs(path, missing_note=False)[1] else ""
        except ValueError:
            previous_invalid = "file"
    backup = backup_copy(path, today or clock.today()) if existed else None
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return SavedCosts(text, backup, previous_invalid)


def kept_keys(configs: Mapping[str, InstrumentConfig], shown: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """Cheile salvate pe care pagina „Setări” nu le arată (păstrate din fișier, misiunea 35), pe tipuri."""
    out: dict[str, list[str]] = {}
    for kind in INSTRUMENT_KINDS:
        if kind in configs:
            page = set(shown.get(kind, ()))
            keys = [k for k in config_to_section(configs[kind]) if k not in page]
            if keys:
                out[kind] = keys
    return out


# --------------------------------------------------------------------------- #
# Lista de urmărire
# --------------------------------------------------------------------------- #
def parse_symbol(raw: str) -> str:
    """Simbol în stil XTB/Yahoo (``SAP.DE``) sau TradingView (``XETR:SAP``). ``EURONEXT:`` fără piață e refuzat
    (ambiguu), cu sugestia formei explicite.

    Raises:
        ValueError: simbol gol, nemapabil sau ambiguu.
    """
    s = (raw or "").strip()
    if not s:
        raise ValueError(t("services.parse_symbol.simbolul_nu_poate"))
    if ":" not in s:  # misiunea 30 (I13): numele brokerului legat (DE40) → seria Yahoo (^GDAXI), același instrument
        return symbol_links.data_symbol(s.upper())
    candidates = tradingview_candidates(s)
    if len(candidates) > 1:
        raise ValueError(t("services.parse_symbol.e_ambiguu_scrie", s=s, candidates=', '.join(candidates),
                           candidates2=candidates[0]))
    return candidates[0]


def preset_margin_levels(name: str | None) -> Any | None:
    """Pragurile de marjă ale brokerului din preset (misiunea 30, B6): ``broker.preset_margin_levels``."""
    import broker as _broker

    return _broker.preset_margin_levels(name)


def typed_alias_note(raw: str) -> str | None:
    """„DE40 e numele XTB al instrumentului; prețurile vin de la Yahoo ca ^GDAXI …” când ``raw`` e numele brokerului
    legat de o serie Yahoo (misiunea 30); ``None`` altfel."""
    linked = symbol_links.typed_alias_of(raw or "")
    if linked is None:
        return None
    return t("symbols.typed_alias", typed=(raw or "").strip().upper(), broker=linked.broker.upper(),
             yahoo=linked.yahoo)


def shadowed_note(raw: str) -> str | None:
    """„X e la Yahoo alt instrument decât CFD-ul brokerului X (marfa) … Pentru marfă folosește simbolul futures.”
    (misiunea 31);
    ``None`` altfel (:func:`symbol_links.shadowed_note`)."""
    return symbol_links.shadowed_note(raw or "")


class SymbolLookupError(ValueError):
    """Simbolul nu are date (``instrument negăsit``, ``not_found``) sau verificarea nu s-a putut face (sursă
    indisponibilă)."""

    def __init__(self, message: str, not_found: bool = False) -> None:
        super().__init__(message)
        self.not_found = not_found


@dataclass(frozen=True)
class SymbolCheck:
    symbol: str
    bars: int
    last_date: pd.Timestamp
    warning: str | None = None  # ex. istoric prea scurt pentru simulări


def horizons_help() -> str:
    """Indicația câmpului „Orizonturi” din Setări: limitele (misiunea 15, A13-26), aceleași ca în linia de comandă."""
    return t("app.page_settings.horizons_help", bars=MIN_HORIZON_BARS, years=MAX_HORIZON_YEARS)


def check_symbol(manager: DataManager, raw: str) -> SymbolCheck:
    """Verifică dacă simbolul are date: întâi cache-ul local, altfel o descărcare (care rămâne în cache).

    Raises:
        SymbolLookupError: „instrument negăsit: …” (nicio sursă nu îl cunoaște) sau „nu pot verifica …” (sursă
            indisponibilă: simbolul nu e respins ca inexistent, dar nici acceptat neverificat).
        ValueError: simbol gol sau ambiguu (``parse_symbol``).
    """
    symbol = parse_symbol(raw)
    manager.forget_failures(symbol)  # misiunea 37 (E3): utilizatorul cere verificarea acum, deci se încearcă din nou
    frame = manager.peek(symbol)
    if frame is None or frame.empty:
        try:
            frame = manager.load(symbol).frame
        except SymbolNotFoundError as exc:
            raise SymbolLookupError(not_found_message(symbol), not_found=True) from exc
        except SourceUnavailableError as exc:  # fără internet: nu „negăsit” (misiunea 15, A13-08)
            raise SymbolLookupError(t("services.check_symbol.sursa_indisponibila", symbol=symbol)) from exc
        except DataManagerError as exc:
            raise SymbolLookupError(t("services.check_symbol.nu_pot_verifica", symbol=symbol, exc=exc)) from exc
    if frame is None or frame.empty:
        raise SymbolLookupError(not_found_message(symbol), not_found=True)
    warning = None
    if len(frame) < MIN_OBS + 1:
        warning = (t("services.check_symbol.are_doar_bare", symbol=symbol, frame=len(frame), p1=MIN_OBS + 1))
    return SymbolCheck(symbol, int(len(frame)), pd.Timestamp(frame.index[-1]), warning)


def add_item(store: Store, symbol: str, instrument_kind: str = "shares", entry: float | None = None,
             target: float | None = None, stop: float | None = None, thesis: str = "", status: str = "watch",
             *, manager: DataManager | None = None, entry_mode: str | None = None) -> WatchItem:
    """Adaugă un element (simbolul poate fi și în stil TradingView). Cu ``manager``, simbolul e verificat întâi
    (:func:`check_symbol`): fără date nu intră în listă. ``entry_mode`` (misiunea 29): ``market`` / ``limit``, păstrat
    pe element (vezi :func:`prepare_levels`).

    Raises:
        SymbolLookupError, ValueError, DuplicateItemError, StoreError.
    """
    bad = check_levels(entry, target, stop)
    if bad:  # înaintea verificării simbolului (fără descărcare inutilă)
        raise ValueError(" ".join(bad))
    # tipul din simbol (misiunea 15, A13-23): „auto” → CFD la indici / valute / cripto; acțiuni reale / ETF refuzate
    instrument_kind = instrument.resolve_kind(parse_symbol(symbol), instrument_kind)
    sym = check_symbol(manager, symbol).symbol if manager is not None else parse_symbol(symbol)
    return store.add_item(sym, instrument_kind, entry, target, stop, thesis, status, entry_mode)


@dataclass(frozen=True)
class PriceNow:
    """Ultima închidere a simbolului (moneda utilizatorului: × scara prețului) și data ei — afișată lângă intrare în
    formularele de niveluri (misiunea 29, B1)."""

    symbol: str
    price: float
    as_of: pd.Timestamp
    unit: str  # moneda prețului („EUR”, „GBp”, „(monedă necunoscută)”)


def price_now(manager: DataManager, raw: str, scale: float = 1.0,
              currency_for: Callable[[str], QuoteCurrency] | None = None) -> PriceNow:
    """Prețul de acum al simbolului: cache-ul local sau o descărcare (aceeași verificare ca la adăugare).
    ``currency_for(simbol)`` = moneda rezolvată (misiunea 35: rândul brokerului, :func:`item_currency`); fără ea, din
    simbol.

    Raises:
        SymbolLookupError, ValueError: ca :func:`check_symbol`.
    """
    check = check_symbol(manager, raw)
    quote = cached_quote(manager, check.symbol)
    if quote is None:
        raise SymbolLookupError(not_found_message(check.symbol), not_found=True)
    cur = currency_for(check.symbol) if currency_for is not None else detect_currency(check.symbol)
    return PriceNow(check.symbol, quote.price * scale, quote.as_of, cur.price_label(scale))


@dataclass(frozen=True)
class EntryChoice:
    """Intrarea scrisă e la peste :data:`basis.ENTRY_TOLERANCE` de prețul de acum, la „La piață”: utilizatorul alege
    (analiză la piață sau ordin limită) înainte ca ceva să intre în listă."""

    entry: float
    price: float
    as_of: pd.Timestamp

    @property
    def gap(self) -> float:
        return self.entry / self.price - 1

    @property
    def limit_possible(self) -> bool:
        """O limită de cumpărare are sens doar SUB prețul de acum (peste el s-ar executa imediat, la piață)."""
        return self.entry <= self.price * (1 + 1e-9)

    def question(self) -> str:
        key = "app.levels.choice.above" if self.gap > 0 else "app.levels.choice.below"
        return t(key, entry=self.entry, p1=abs(self.gap) * 100, price=self.price, date=self.as_of)


@dataclass(frozen=True)
class PreparedLevels:
    """Nivelurile gata de salvat (``entry`` = ``None`` la piață: intrarea e prețul de la analiză), sau ce lipsește:
    ``problems`` (mesaje simple) ori ``choice`` (întrebarea „la piață sau ordin limită?”)."""

    mode: str
    entry: float | None
    target: float | None
    stop: float | None
    problems: tuple[str, ...] = ()
    choice: EntryChoice | None = None

    @property
    def ready(self) -> bool:
        return not self.problems and self.choice is None


def prepare_levels(mode: str, entry: float | None, target: float | None, stop: float | None,
                   price: PriceNow | None) -> PreparedLevels:
    """Misiunea 29 (B1): nivelurile din formular, cu modul de intrare ales.

    * ``market`` — intrarea e prețul de la analiză: nu se salvează (``entry=None``); o intrare scrisă la cel mult 1% de
      prețul de acum e aceeași alegere, una mai departe cere alegerea (:class:`EntryChoice`, nimic salvat încă);
    * ``limit`` — intrarea e obligatorie și sub prețul de acum (o limită de cumpărare peste el s-ar executa imediat).

    Ordinea long (stop < intrare < țintă) se verifică întâi față de intrarea scrisă, apoi față de prețul de start.
    Regula de refuz din :func:`basis.resolve_start` rămâne neschimbată; aici doar se cere alegerea înainte.
    """
    import basis

    if mode not in basis.ENTRY_MODES:
        raise ValueError(t("store.validate.entry_mode", mode=mode, modes=", ".join(basis.ENTRY_MODES)))
    bad = tuple(check_levels(entry, target, stop))
    if bad:
        return PreparedLevels(mode, entry, target, stop, bad)
    now = price.price if price is not None else None
    if mode == "limit":
        if entry is None:
            return PreparedLevels(mode, entry, target, stop, (t("app.levels.limit_needs_entry"),))
        if now is not None and entry > now * (1 + 1e-9):
            return PreparedLevels(mode, entry, target, stop, (t("app.levels.limit_above", entry=entry, price=now),))
        return PreparedLevels(mode, entry, target, stop)
    if entry is not None and now is not None and abs(entry / now - 1) > basis.ENTRY_TOLERANCE + 1e-12:
        assert price is not None
        return PreparedLevels(mode, entry, target, stop, choice=EntryChoice(entry, now, price.as_of))
    return PreparedLevels(mode, None, target, stop, tuple(check_levels(None, target, stop, now)))


def choose_entry(prepared: PreparedLevels, mode: str) -> PreparedLevels:
    """Răspunsul la :class:`EntryChoice`: ``market`` (intrarea scrisă se renunță, nivelurile se verifică față de
    prețul de acum) sau ``limit`` (doar dacă intrarea e sub prețul de acum)."""
    choice = prepared.choice
    if choice is None:
        return prepared
    price = PriceNow("", choice.price, choice.as_of, "")
    if mode == "market":
        return prepare_levels("market", None, prepared.target, prepared.stop, price)
    return prepare_levels("limit", choice.entry, prepared.target, prepared.stop, price)


def scale_lookup(params: AnalysisParams, paths: AppPaths,
                 configs: Mapping[str, InstrumentConfig]) -> Callable[[str, str], float]:
    """``(simbol, tip) → scara prețului``, ca în analiză: valoarea manuală (``instrument.toml``), apoi rândul brokerului,
    apoi configurația de bază (misiunea 38, E7). Profilul se citește o dată și doar dacă are rânduri cu scară."""
    def base(kind: str) -> float:
        cfg = configs.get(kind)
        return cfg.scale if cfg is not None else 1.0

    profile = _scaled_profile(params.broker, paths)
    if profile is None:
        return lambda symbol, kind: base(kind)

    def scale(symbol: str, kind: str) -> float:
        try:
            manual, origin = broker_overrides(configs.get(kind) or InstrumentConfig(kind), params, paths, profile=profile)
            return resolve_instrument_config(symbol, profile, manual, kind=kind, override_origin=origin,
                                             max_age_days=params.broker_max_age_days).config.scale
        except (BrokerError, ValueError):
            return base(kind)

    return scale


#: Profilul cu rânduri cu scară, după fișierele lui (o citire a tabelului brokerului durează ~2 s).
_SCALED_PROFILES: dict[tuple[Any, ...], Any] = {}


def _scaled_profile(broker: str | None, paths: AppPaths) -> Any:
    """Profilul de broker dacă are rânduri cu ``price_scale`` (altfel ``None``); păstrat cât fișierele nu se schimbă. O
    citire eșuată nu se păstrează: fișierul poate fi blocat doar o clipă, iar amprenta lui rămâne aceeași."""
    if not broker:
        return None
    key = (broker, str(paths.brokers_dir), broker_stamp(paths, broker))
    if key not in _SCALED_PROFILES:
        try:
            profile: Any = load_broker(broker, paths.brokers_dir)
        except BrokerError:
            return None
        if not any(s.price_scale is not None for s in profile.instruments):
            profile = None
        _SCALED_PROFILES.clear()
        _SCALED_PROFILES[key] = profile
    return _SCALED_PROFILES[key]


def level_warnings(item: WatchItem, manager: DataManager, configs: Mapping[str, InstrumentConfig] | None = None,
                   scale_for: Callable[[str, str], float] | None = None) -> list[str]:
    """Nivelurile unui element FĂRĂ intrare față de ultimul preț din cache (misiunea 14, A13-04): ținta sub preț sau
    stopul peste el fac setup-ul de neanalizat — „Analiză” îl refuză, „Comparare” îl sare. Avertisment la adăugare,
    nu refuz (prețul se mișcă; cu o intrare dată, ``check_levels`` verifică deja ordinea)."""
    if item.entry is not None:
        return []
    quote = cached_quote(manager, item.symbol)
    if quote is None:
        return []
    price = quote.price * _item_scale(item, configs or {}, scale_for)
    out = []
    if item.target is not None and item.target <= price:
        out.append(t("services.level_warnings.target", target=item.target, price=price))
    if item.stop is not None and item.stop >= price:
        out.append(t("services.level_warnings.stop", stop=item.stop, price=price))
    return out


def analyzed_items(store: Store, statuses: Sequence[str] | None = None) -> list[WatchItem]:
    """Elementele cu cel puțin o analiză reușită (istoricul nu arată simboluri neanalizate sau fără date)."""
    return [i for i in store.list_items(statuses) if store.list_runs(i.id)]


def items_without_data(store: Store, manager: DataManager) -> list[WatchItem]:
    """Elementele existente fără date: nimic în cache, nicio analiză reușită, iar sursa spune că simbolul nu există.
    Nu șterge nimic (ștergerea cere confirmare în aplicație, :func:`delete_items`); o sursă indisponibilă nu face
    un element „fără date”."""
    out = []
    for item in store.list_items():
        cached = manager.peek(item.symbol)
        if (cached is not None and not cached.empty) or store.list_runs(item.id):
            continue
        try:
            check_symbol(manager, item.symbol)
        except SymbolLookupError as exc:
            if exc.not_found:
                out.append(item)
    return out


def discard_failed_item(store: Store, item_id: int) -> bool:
    """Misiunea 29 (I1): elementul adăugat chiar acum pentru o analiză care a fost refuzată se scoate din listă —
    altfel fiecare reîncercare lăsa în urmă un duplicat. Doar dacă nu are nicio rulare reușită; ``True`` = scos."""
    try:
        if store.list_runs(item_id):
            return False
        store.delete_item(item_id)
        return True
    except StoreError as exc:
        logger.warning("%s", exc)
        return False


def delete_items(store: Store, ids: Sequence[int]) -> int:
    """Șterge elementele date (și rulările lor); întoarce câte au fost șterse."""
    for i in ids:
        store.delete_item(i)
    return len(ids)


@dataclass(frozen=True)
class CachedQuote:
    """Ultimul preț din cache (unitatea datelor) și vârsta lui în zile calendaristice."""

    price: float
    as_of: pd.Timestamp
    age_days: int


def cached_quote(manager: DataManager, symbol: str, today: pd.Timestamp | None = None) -> CachedQuote | None:
    """Fără rețea: ultimul preț din cache-ul local, sau ``None`` dacă simbolul nu e încă descărcat."""
    try:
        frame = manager.peek(symbol)  # cache-ul e indexat după simbolul dat (ca la load)
        if frame is None or frame.empty:
            return None
        close = extract_close(frame)
    except (DataManagerError, RiskEngineError, ValueError):
        return None
    as_of = pd.Timestamp(close.index[-1])
    as_of = as_of.tz_localize(None) if as_of.tzinfo else as_of
    now = (today or pd.Timestamp(clock.today())).normalize()
    return CachedQuote(float(close.iloc[-1]), as_of, int((now - as_of.normalize()).days))


def distance_to_levels(price: float | None, item: WatchItem) -> dict[str, float | None]:
    """Distanța procentuală (fracție) de la ultimul preț (în moneda utilizatorului) la intrare/țintă/stop:
    nivel / preț − 1 (pozitiv = nivelul e peste preț)."""
    out: dict[str, float | None] = {}
    for name in ("entry", "target", "stop"):
        level = getattr(item, name)
        out[name] = None if price is None or level is None or not price > 0 else level / price - 1
    return out


def QUOTE_CURRENCY_COLUMN() -> str:  # noqa: N802 - numele coloanei în limba curentă (ca o constantă)
    """Misiunea 36 (E9): coloana „Moneda prețurilor” din „Listă” (``currency.MANUAL_CHOICES``; ``auto`` = fără
    valoare manuală), salvată pe simbol în ``symbols.toml`` (:func:`save_quote_currency`)."""
    return t("col.quote_currency")


def list_columns() -> list[str]:
    """Coloanele tabelului listei (LIST_COLUMNS), în limba curentă."""
    return ["id", t("col.symbol"), t("col.type"), t("col.status"), t("col.entry"), t("col.target"), "Stop",
            QUOTE_CURRENCY_COLUMN(), t("col.thesis"), t("col.last_price"), t("col.data_age"), t("col.to_entry"), t("col.to_target"),
            t("col.to_stop"), t("col.last_analysis")]


def editable_list_columns() -> dict[str, str]:
    """Coloanele editabile ale listei (EDITABLE_LIST_COLUMNS) → câmpul elementului."""
    return {t("col.type"): "instrument_kind", t("col.status"): "status", t("col.entry"): "entry",
            t("col.target"): "target", "Stop": "stop", t("col.thesis"): "thesis"}


def _item_scale(item: WatchItem, configs: Mapping[str, InstrumentConfig],
                scale_for: Callable[[str, str], float] | None) -> float:
    if scale_for is not None:
        return scale_for(item.symbol, item.instrument_kind)
    return configs.get(item.instrument_kind, InstrumentConfig(item.instrument_kind)).scale


def list_frame(items: Sequence[WatchItem], manager: DataManager, configs: Mapping[str, InstrumentConfig],
               today: pd.Timestamp | None = None, data_dir: Path | None = None,
               scale_for: Callable[[str, str], float] | None = None) -> pd.DataFrame:
    """Tabelul listei: niveluri, ultimul preț din cache (în moneda utilizatorului), vârsta datelor și distanțele."""
    rows = []
    for item in items:
        quote = cached_quote(manager, item.symbol, today)
        price = None if quote is None else quote.price * _item_scale(item, configs, scale_for)
        dist = distance_to_levels(price, item)
        rows.append({
            "id": item.id, t("col.symbol"): item.symbol, t("col.type"): item.instrument_kind,
            t("col.status"): item.status,
            t("col.entry"): item.entry, t("col.target"): item.target, "Stop": item.stop,
            QUOTE_CURRENCY_COLUMN(): currency.manual_currency(item.symbol, data_dir) or "auto",
            t("col.thesis"): item.thesis,
            t("col.last_price"): price, t("col.data_age"): None if quote is None else quote.age_days,
            t("col.to_entry"): _pct_num(dist["entry"]), t("col.to_target"): _pct_num(dist["target"]),
            t("col.to_stop"): _pct_num(dist["stop"]),
            t("col.last_analysis"): local_time(item.last_analyzed_at, seconds=False),
        })
    return pd.DataFrame(rows, columns=list_columns())


def local_time(iso: str | None, seconds: bool = True, sortable: bool = False) -> str:
    """Momentul salvat în UTC (ISO) → ora locală a calculatorului, în formatul limbii; gol dacă lipsește.

    ``sortable=True`` = forma ISO în orice limbă (etichetele graficului istoricului: Vega le ordonează alfabetic).
    """
    if not iso:
        return ""
    try:
        moment = datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return iso
    day = "%Y-%m-%d" if sortable else i18n.DATE_FORMATS[i18n.current()]
    return moment.strftime(f"{day} %H:%M:%S" if seconds else f"{day} %H:%M")


def date_text(value: Any) -> str:
    """O dată salvată ISO („2026-10-29”, ex. data datelor din rezumat) → formatul limbii; altfel ca atare."""
    try:
        return i18n.date(date.fromisoformat(str(value)[:10]))
    except (TypeError, ValueError):
        return str(value or "?")


def _pct_num(x: float | None) -> float | None:
    """Fracție → procent pentru tabele (afișate cu o zecimală); sub 0,05% → 0, ca să nu apară „-0.0%”."""
    if x is None or not np.isfinite(x):
        return None
    value = round(x * 100, 4)
    return 0.0 if abs(value) < 0.05 else value


def _clean(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if value is pd.NA or value is pd.NaT:
        return None
    return value


#: Câmpurile de preț ale listei, afișate ca text în formatul limbii în tabelul editabil.
LEVEL_FIELDS = ("entry", "target", "stop")


def level_text(value: Any) -> str:
    """Un nivel de preț în formatul limbii pentru tabelul editabil, cu toate zecimalele lui (2–6): ce se afișează și
    se salvează neschimbat nu rotunjește valoarea din bază. Gol = fără nivel."""
    value = _clean(value)
    if value is None:
        return ""
    digits = next((d for d in range(2, 7) if math.isclose(round(float(value), d), float(value), abs_tol=1e-12)), 6)
    return i18n.num(float(value), f",.{digits}f", missing="")


def list_editor_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Tabelul listei pentru editare: intrarea, ținta și stopul ca text în formatul limbii (Streamlit ar afișa
    numerele editabile cu punct zecimal în orice limbă); celelalte coloane rămân numerice (sortare numerică)."""
    shown = frame.copy()
    for col, name in editable_list_columns().items():
        if name in LEVEL_FIELDS and col in shown:
            shown[col] = [level_text(v) for v in shown[col]]
    return shown


def apply_list_edits(store: Store, original: pd.DataFrame, edited: pd.DataFrame,
                     data_dir: Path | None = None) -> tuple[list[int], list[str]]:
    """Salvează modificările din tabelul editabil (tip, stare, niveluri, teză). Întoarce id-urile actualizate și
    erorile (pe rând, cu motivul); un rând invalid nu le blochează pe celelalte.

    Nivelurile pot veni ca text (:func:`list_editor_frame`): se compară textul, iar doar un text schimbat se citește
    cu :func:`read_number` (aceleași reguli ca în câmpurile numerice, misiunea 42); un text de nerecunoscut → eroare pe
    rând, nimic salvat din el."""
    updated, errors = [], []
    before = original.set_index("id")
    for _, row in edited.iterrows():
        item_id = int(row["id"])
        if item_id not in before.index:
            continue
        changes: dict[str, Any] = {}
        problem = None
        for col, name in editable_list_columns().items():
            new, old = _clean(row[col]), _clean(before.loc[item_id, col])
            if name == "thesis":
                new, old = (new or ""), (old or "")
            if name in LEVEL_FIELDS and (isinstance(new, str) or isinstance(old, str)):
                if (new or "").strip() == (old or "").strip():
                    continue
                r = read_number(new, label=col)  # misiunea 42 (runda globală): aceleași reguli ca în câmpuri
                if r.status == "rejected":
                    msg = str(r.message)
                    problem = t("services.apply_list_edits.bad_level", item_id=item_id, symbol=row[t("col.symbol")],
                                column=col, error=msg.removeprefix(f"{col}: "))
                    break
                changes[name] = None if r.value is None else float(r.value)
                continue
            if new != old and not (isinstance(new, float) and isinstance(old, float) and math.isclose(new, old)):
                changes[name] = float(new) if name in LEVEL_FIELDS and new is not None else new
        if problem is not None:
            errors.append(problem)
            continue
        col = QUOTE_CURRENCY_COLUMN()  # misiunea 36 (E9): moneda prețurilor, pe simbol (symbols.toml)
        if col in edited.columns and col in before.columns and \
                str(_clean(row[col]) or "auto") != str(_clean(before.loc[item_id, col]) or "auto"):
            try:
                save_quote_currency(data_dir, str(row[t("col.symbol")]), str(_clean(row[col]) or "auto"))
                if not changes:
                    updated.append(item_id)
            except (ValueError, OSError) as exc:
                errors.append(f"#{item_id} {row[t('col.symbol')]}: {exc}")
                continue
        if not changes:
            continue
        try:
            if "instrument_kind" in changes:  # A13-23: nici la schimbarea tipului în listă
                instrument.resolve_kind(str(row[t("col.symbol")]), str(changes["instrument_kind"]))
            store.update_item(item_id, **changes)
            updated.append(item_id)
        except (ValueError, StoreError) as exc:
            errors.append(f"#{item_id} {row[t("col.symbol")]}: {exc}")
    return updated, errors


# --------------------------------------------------------------------------- #
# Tabelele aplicației: numerele în formatul limbii (misiunea 8.1)
# --------------------------------------------------------------------------- #
#: Specificația „procent” din :func:`column_formats`: valoarea e deja în procente (``_pct_num``), cu o zecimală.
PCT_SPEC = "pct"


def column_formats(frame: pd.DataFrame) -> dict[str, str]:
    """Formatul fiecărei coloane numerice a unui tabel (pentru :func:`format_cell`), după numele și tipul ei:
    „… %” → procent cu o zecimală, „… (pp)” → o zecimală, prețul → 2 zecimale cu separator de mii, întregii → fără
    zecimale, restul → câte zecimale au valorile (2–4). ``id`` și coloanele text rămân neatinse."""
    prices = {t("col.last_price"), t("col.price")}
    out: dict[str, str] = {}
    for col in frame.columns:
        series = frame[col]
        if col == "id" or pd.api.types.is_bool_dtype(series) or not pd.api.types.is_numeric_dtype(series):
            continue
        name = str(col)
        values = series.dropna().astype(float)
        if name.endswith("%"):
            out[col] = PCT_SPEC
        elif name.endswith("(pp)"):
            out[col] = ".1f"
        elif name in prices:
            out[col] = ",.2f"
        elif pd.api.types.is_integer_dtype(series):
            out[col] = ",d"
        elif len(values) and bool(np.all(np.isclose(values, values.round(0), rtol=0, atol=1e-12))):
            out[col] = ",.0f"
        else:
            digits = next((d for d in (2, 3) if bool(np.all(np.isclose(values, values.round(d), rtol=0,
                                                                        atol=1e-12)))), 4)
            out[col] = f",.{digits}f"
    return out


def format_cell(value: Any, spec: str) -> str:
    """O celulă numerică în formatul limbii (gol pentru lipsă; Streamlit arată oricum celula goală)."""
    value = _clean(value)
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return ""
    if spec == PCT_SPEC:
        x = 0.0 if abs(float(value)) < 0.05 else float(value)  # fără „-0,0%”
        return i18n.num(x, ".1f") + "%"
    if spec.endswith("d"):
        return i18n.num(int(value), spec)
    return i18n.num(float(value), spec)


#: Misiunea 12: textul unei celule numerice lipsă în tabelele aplicației (Streamlit 1.66 scrie „None” gri în orice
#: celulă nulă, oricare ar fi formatul ei).
MISSING_TEXT = "—"
#: În copia AFIȘATĂ o valoare numerică lipsă devine −inf: celula nu mai e nulă, deci Streamlit folosește textul din
#: format (:data:`MISSING_TEXT`), iar sortarea rămâne numerică (lipsurile la un capăt). Datele nu se schimbă.
MISSING_SENTINEL = float("-inf")


def display_frame(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, str]]:
    """Copia de afișat a unui tabel și formatul coloanelor (:func:`column_formats`), fără celule „None”:

    * coloanele numerice: lipsurile → :data:`MISSING_SENTINEL` (sortarea rămâne numerică), afișate „—”;
    * coloanele fără nicio valoare (tip „object”, ex. o probabilitate necalculată pe toate rândurile): la fel;
    * coloanele text doar de citit: lipsurile → „—” (text).

    Coloanele editabile ale listei (:func:`editable_list_columns`) rămân neatinse: ce se editează se și salvează."""
    formats = column_formats(frame)
    shown = frame.copy()
    editable = set(editable_list_columns())
    for col in frame.columns:
        series = shown[col]
        if col == "id" or col in editable or not series.isna().any():
            continue
        if col in formats:
            shown[col] = series.astype(float).fillna(MISSING_SENTINEL)
        elif series.isna().all():
            shown[col] = pd.Series(MISSING_SENTINEL, index=series.index, dtype=float)
            formats[col] = ".2f"
        elif series.dtype == object or pd.api.types.is_string_dtype(series):
            shown[col] = series.astype(object).where(series.notna(), MISSING_TEXT)
    return shown, formats


def format_display(value: Any, spec: str) -> str:
    """:func:`format_cell` pentru tabelele afișate: o valoare lipsă (sau santinela ei) → :data:`MISSING_TEXT`."""
    clean = _clean(value)
    if clean is None or (isinstance(clean, float) and not math.isfinite(clean)):
        return MISSING_TEXT
    return format_cell(value, spec)


# --------------------------------------------------------------------------- #
# Analiză
# --------------------------------------------------------------------------- #
@dataclass
class ItemAnalysis:
    """Rezultatul analizei unui element, pentru afișare."""

    item: WatchItem
    result: AnalysisResult
    summary: dict[str, Any]
    notes: list[str] = field(default_factory=list)
    run: RunRecord | None = None
    store_warning: str | None = None
    data_note: str | None = None  # banda „DATE DE PROBĂ” a demo-ului (cu profilul utilizatorului, misiunea 7.4)
    #: Misiunea 27: același rezumat cu sumele în moneda instrumentului (``None`` = nu se poate, motivul în
    #: :attr:`display`); ``summary`` rămâne în moneda contului (istoricul îl salvează pe el).
    display_summary: dict[str, Any] | None = None
    #: Misiunea 35 (A1): amprenta parametrilor cu care s-a făcut analiza (:func:`analysis_fingerprint`); ``None`` =
    #: fără amprentă (demo-ul), afișată mereu.
    fingerprint: str | None = None
    #: Misiunea 41 (F1): limba în care a fost făcut rezultatul (textele lui sunt compuse la rulare; în firul analizei
    #: limba e cea de la clic, copiată de ``jobs``). În altă limbă, pagina arată banda „Rezultatul e în …”.
    lang: str = field(default_factory=lambda: i18n.current())

    @property
    def html_path(self) -> Path:
        return run_files(self.result)[0]

    @property
    def display(self) -> dcur.DisplayChoice:
        """Moneda instrumentului pentru această analiză, sau motivul pentru care sumele rămân în moneda contului."""
        choice = getattr(self.result, "display", None)
        return choice if isinstance(choice, dcur.DisplayChoice) else dcur.DisplayChoice(None, "unknown")

    @property
    def display_html_path(self) -> Path | None:
        """Raportul cu sumele în moneda instrumentului (copia din arhiva rulării, altfel cel din ``reports/``)."""
        choice = self.display
        if choice.display is None:
            return None
        if self.result.archive is not None:
            path = self.result.archive.directory / run_archive.display_report_file(choice.display.code)
            if path.is_file():
                return path
        return getattr(self.result, "display_html_path", None)

    def in_instrument_currency(self, mode: str) -> bool:
        """Comutatorul pe ``mode``: se arată sumele în moneda instrumentului (există rezumatul și raportul)?"""
        return mode == "instrument" and self.display_summary is not None and self.display_html_path is not None

    def shown_summary(self, mode: str) -> dict[str, Any]:
        """Rezumatul afișat: în moneda instrumentului când se poate (:meth:`in_instrument_currency`), altfel al contului."""
        return self.display_summary if self.in_instrument_currency(mode) else self.summary  # type: ignore[return-value]

    def shown_html_path(self, mode: str) -> Path:
        """Raportul afișat / descărcat, în aceeași monedă ca rezumatul (:meth:`shown_summary`)."""
        return self.display_html_path if self.in_instrument_currency(mode) else self.html_path  # type: ignore[return-value]

    @property
    def prompt_path(self) -> Path:
        return run_files(self.result)[1]

    @property
    def prompt(self) -> str:
        return self.result.prompt


def run_files(result: AnalysisResult) -> tuple[Path, Path]:
    """Raportul și promptul ACESTEI rulări. Misiunea 18 (blocant): ``reports/<simbol>_<dată>`` e „ultima rulare” pentru
    simbol și dată, deci două elemente cu același simbol analizate în aceeași zi (ex. CFD și acțiuni reale, alt stop)
    și-l suprascriau — elementul #2 arăta și descărca raportul și promptul lui #1, iar „Istoric” arăta pentru o rulare
    raportul alteia. Copia din arhiva rulărilor e unică pe rulare; fără ea (arhivare eșuată), fișierele din ``reports/``.
    O copie ștearsă între timp (arhiva tăiată la limită) rămâne calea ei („Raportul nu mai există”), nu ``reports/``,
    unde poate fi deja raportul altui element."""
    if result.archive is not None:
        return result.archive.directory / run_archive.REPORT_FILE, result.archive.directory / run_archive.PROMPT_FILE
    return result.html_path, result.prompt_path


def download_name(path: Path | str) -> str:
    """Numele fișierului descărcat: o copie din arhiva rulărilor („report.html” / „prompt.txt”) primește numele
    directorului rulării (data, ora, simbolul), ca descărcările să nu se numească toate „report.html”."""
    path = Path(path)
    archived = (path.parent / run_archive.ARGS_FILE).is_file()
    if archived and path.name in (run_archive.REPORT_FILE, run_archive.PROMPT_FILE):
        return path.parent.name + ("_prompt" if path.name == run_archive.PROMPT_FILE else "") + path.suffix
    return path.name


@dataclass(frozen=True)
class ItemFailure:
    item: WatchItem
    reason: str


def _median(values: Sequence[float | None]) -> float | None:
    vals = [v for v in values if v is not None and np.isfinite(v)]
    return float(np.median(vals)) if vals else None


def summarize_result(result: AnalysisResult, focus: str) -> dict[str, Any]:
    """Cifrele cheie ale unei analize (mediana modelelor la orizontul principal, ca în raport), salvate în istoric."""
    sim = result.simulation
    label = focus if focus in sim.horizon_labels else sim.horizon_labels[-1]
    hs = [m.horizons[label] for m in sim.models.values()]
    out: dict[str, Any] = {
        "as_of": f"{sim.as_of:%Y-%m-%d}", "focus": label, "spot": sim.spot,
        "vol_annual": sim.calibration["vol_annual"],
        "prob_loss": _median([h.prob_loss for h in hs]),
        "prob_target_first": _median([h.prob_target_first for h in hs]),
        "prob_stop_first": _median([h.prob_stop_first for h in hs]),
        "mdd_p5": _median([h.mdd_p5 for h in hs]),
        "cvar": _median([h.cvar for h in hs]),
        "median": _median([h.median for h in hs]),
        "p5": _median([h.percentiles[min(sim.config.fan_percentiles)] for h in hs]),
        "p95": _median([h.percentiles[max(sim.config.fan_percentiles)] for h in hs]),
        "break_even_pct": None, "cost_move_pct": None, "net_median": None, "instrument": None,
        "replay_target": None, "replay_stop": None, "replay_diff_pp": None,
        "broker": None, "cost_source_lines": [], "cost_source_rows": [],
        "spread_floor_lines": spread_floor_lines(result.spread_floor_check),
        "replay_recent_lines": recent_lines(result.replay) if result.replay is not None else [],
        "vol_lines": vol_sensitivity_lines(result.vol_sensitivity),
        "shares_lines": [], "shares_rows": [], "shares_method": [], "grid_head": [], "grid_rows": [], "grid_lines": [],
        "cost_banner": list(result.cost_banner),
        "must_be_true": list(result.must_be_true),
        "plain": list(result.plain_summary.sentences) if result.plain_summary is not None else [],
        # rândul de cifre-cheie, exact ca sus în raport (key_figures)
        "key_figures": ([[f.label, f.value, f.note] for f in key_figures(sim, result.execution, label,
                                                                         result.cost_sources)]
                        if result.execution is not None else []),
    }
    if result.shares_comparison is not None:
        out["shares_lines"] = shares_lines(result.shares_comparison)
        out["shares_rows"] = shares_table(result.shares_comparison)[1]
        out["shares_method"] = method_lines(result.shares_comparison)
        if result.shares_comparison.grid is not None:
            out["grid_head"], out["grid_rows"] = grid_table(result.shares_comparison.grid)
            out["grid_lines"] = grid_lines(result.shares_comparison.grid)
    if result.cost_sources is not None:
        out["broker"] = result.cost_sources.broker_label
        out["cost_source_lines"] = provenance_lines(result.cost_sources)
        out["cost_source_rows"] = provenance_table(result.cost_sources)[1]
    ex = result.execution
    if ex is not None:
        out["break_even_pct"] = ex.break_even_pct
        # misiunea 12.3: la CFD, lângă break-even-ul fără finanțare, mișcarea care acoperă toate costurile medii ale EV
        out["cost_move_pct"] = ex.cost_move(label) if ex.instrument.is_cfd else None
        out["net_median"] = ex.median_over_models(label, "net_median")
        out["instrument"] = ex.instrument.kind
    rp = result.replay
    if rp is not None and rp.ok and rp.full is not None:
        out["replay_target"], out["replay_stop"] = rp.full.p_target, rp.full.p_stop
    if result.replay_comparison is not None:
        out["replay_diff_pp"] = result.replay_comparison.diff_target * 100
    sens = result.sensitivity
    out["sensitivity"], out["sensitivity_lines"] = None, []
    if sens is not None and sens.rows:
        h = sens.horizon_for(label)
        out["sensitivity"] = [
            {"scenario": key, "label": scenario_label(key, sens.rates), "median": r.median, "prob_loss": r.prob_loss,
             "prob_target_first": r.prob_target_first, "net_prob_loss": r.net_prob_loss, "ev_r": r.ev_r}
            for key in sens.scenarios if (r := sens.row(key, h)) is not None
        ]
        out["sensitivity_lines"] = sensitivity_lines(sens, label, closeout_at(sens, result.execution, sim, label))
    exp = expectancy(sim, result.execution)
    out["expectancy_lines"] = expectancy_lines(exp, label) if exp is not None and exp.horizons else []
    h_ev = exp.get(label) if exp is not None else None
    th = exp.threshold if exp is not None else None
    out.update({
        "ev_eur": h_ev.ev_eur if h_ev else None, "ev_pct": h_ev.ev_pct if h_ev else None,
        "ev_r": h_ev.ev_r if h_ev else None,
        "threshold_net": (h_ev.threshold_net if h_ev is not None and h_ev.threshold_net is not None
                          else (th.net if th else None)),
        "threshold_gross": th.gross if th else None, "ev_se": h_ev.ev_se if h_ev else None,
        "reward_risk": th.reward_risk if th else None,
        "level_lines": context_lines(result.level_context) if result.level_context is not None else [],
        "notices": list(result.notices),
        "alerts": [[a.severity, a.ref, a.text] for a in result.alerts.items],
        "breakeven_lines": breakeven_lines(result.breakeven, label) if result.breakeven is not None else [],
        "levels_mode": result.simulation.config.levels_mode,
        "drift_mode": result.simulation.config.drift_mode,  # misiunea 14: eticheta „reper geometric”
        "mode_lines": mode_lines(mode_rows(result.simulation, result.execution, result.execution_close), label,
                                 result.simulation)
        + replay_mode_lines(replay_pair(result.replay, result.replay_alt))
        + closeout_lines_for(result.execution, result.execution_close, result.replay, result.replay_alt, label,
                             result.simulation),
        # probabilitățile de stop / avertizare / închidere forțată sub 5% (misiunile 12 și 12.1): secțiunile, cu sau fără
        # o valoare în domeniul testului istoric, și mecanismele; nota se scrie la afișare, în limba curentă
        "tail": tail_note.assess_analysis(result, label).to_dict(),
    })
    return out


def display_summary(result: AnalysisResult, focus: str) -> dict[str, Any] | None:
    """Misiunea 27: rezumatul analizei cu sumele în moneda instrumentului — aceleași texte, refăcute din rețete în
    ``display_currency.displaying`` (ca promptul în altă limbă), cu cursul analizei; ``None`` când moneda
    instrumentului nu se poate folosi (instrument în EUR, monedă necunoscută, fără curs, curs „VECHI”)."""
    choice = getattr(result, "display", None)
    if not isinstance(choice, dcur.DisplayChoice) or choice.display is None:
        return None
    with dcur.displaying(choice.display):
        return summarize_result(i18n.relang_deep(result, i18n.current()), focus)


def sensitivity_frame(summary: Mapping[str, Any]) -> pd.DataFrame:
    """Tabelul scenariilor de derivă la orizontul principal (coloanele fără valori sunt omise)."""
    rows = summary.get("sensitivity") or []
    frame = pd.DataFrame([{
        t("col.drift_scenario"): r["label"], t("col.median_pct"): _pct_num(r["median"]),
        t("col.prob_loss_pct"): _pct_num(r["prob_loss"]),
        t("col.target_first_pct"): _pct_num(r["prob_target_first"]),
        t("col.net_prob_loss_pct"): _pct_num(r["net_prob_loss"]),
        t("services.sensitivity_frame.ev_net_r"): None if r.get("ev_r") is None else round(r["ev_r"], 2),
    } for r in rows])
    return frame.dropna(axis=1, how="all") if not frame.empty else frame


# --------------------------------------------------------------------------- #
# Profile de broker
# --------------------------------------------------------------------------- #
def available_brokers(paths: AppPaths) -> list[str]:
    """Profilele din ``paths.brokers_dir`` (subdirectoare cu ``profile.toml``) și, din misiunea 20, brokerii cu preset
    livrat (XTB: datele incluse, fără niciun import)."""
    from broker import preset_brokers

    return sorted({*list_brokers(paths.brokers_dir), *preset_brokers()})


def feedback_pack(paths: AppPaths) -> str:
    """Textul pachetului de feedback (``tools/review_pack``), deja curățat de sume, căi și simboluri."""
    from tools import review_pack

    return review_pack.build_pack(paths.data_dir, brokers_dir=paths.brokers_dir, instrument_toml=paths.instrument_toml)


def save_feedback(text: str, out_dir: Path | str | None = None) -> Path:
    """Salvează pachetul arătat utilizatorului în ``out_dir``, altfel în ``feedback/`` al folderului de date
    (``QUANT_RISK_FEEDBACK_DIR``) sau al folderului curent."""
    from tools import review_pack

    return review_pack.save_pack(text, out_dir)


# --------------------------------------------------------------------------- #
# Misiunea 7: prima pornire, demo, raportul ca Markdown, rapid / precis
# --------------------------------------------------------------------------- #
ONBOARDING_KEY = "onboarding_done"


def onboarding_steps() -> tuple[tuple[str, str], ...]:
    """Ecranul „Primii pași” (ONBOARDING_STEPS): (titlu, text) pentru cei trei pași, în limba curentă."""
    return tuple((t(f"services.onboarding.{k}.title"), t(f"services.onboarding.{k}.text")) for k in (1, 2, 3))


#: Precizia analizelor din pagina „Analiză”: rapid = estimare grosieră (marcată în raport), precis = pentru decizie.
SPEED_PATHS = {"rapid": ROUGH_PATHS, "precis": DECISION_PATHS}
#: Durata măsurată (aplicația, toate verificările, un laptop obișnuit): CFD rapid 36–40 s, precis 135–147 s
#: (26.10.2026); acțiuni rapid 38 s, precis 109 s (27.10.2026).
def speed_labels() -> dict[str, str]:
    """Etichetele preciziei (SPEED_LABELS), în limba curentă; cheile ``rapid`` / ``precis`` rămân identificatori."""
    return {k: t(f"services.speed.{k}", n=n) for k, n in SPEED_PATHS.items()}


#: Prima analiză pornește pe „rapid” (o primă privire într-un minut); „precis” e pentru decizie.
DEFAULT_SPEED = "rapid"
_SECONDS_PER_PATH = (140 - 40) / (DECISION_PATHS - ROUGH_PATHS)  # CFD, din timpii măsurați de mai sus


#: Cheia din tabela ``settings`` a listei pentru limita arhivei rulărilor.
RUNS_KEEP_SETTING = "runs_keep"


def runs_keep(store: Store) -> int:
    """Limita arhivei rulărilor salvată în Setări, altfel ``run_archive.keep_limit()`` (misiunea 17, A13-49)."""
    import run_archive

    try:
        return run_archive.keep_limit(store.get_setting(RUNS_KEEP_SETTING))
    except (StoreError, TypeError, ValueError):
        return run_archive.keep_limit()


def save_runs_keep(store: Store, keep: int) -> None:
    store.set_setting(RUNS_KEEP_SETTING, max(1, int(keep)))


def wait_message(n_paths: int, background: bool = True) -> str:
    """Mesajul afișat cât rulează analiza: durata estimată și ce se întâmplă cu interfața. În fundal (misiunea 15,
    A13-07: ``app.start_analysis``) clicurile nu o mai opresc; în firul scriptului (prima analiză din asistent) un clic
    o oprește, iar mesajul o spune (înainte spunea „Interfața nu se blochează” și în cazul acesta)."""
    if n_paths <= ROUGH_PATHS:
        duration = t("services.wait_message.circa_40_de" if n_paths == ROUGH_PATHS
                     else "services.wait_message.sub_40_de")
    elif n_paths >= DECISION_PATHS:
        duration = t("services.wait_message.2_3_minute" if n_paths == DECISION_PATHS
                     else "services.wait_message.peste_2_3")
    else:
        seconds = 40 + (n_paths - ROUGH_PATHS) * _SECONDS_PER_PATH
        duration = t("services.wait.minutes", n=seconds / 60) if seconds >= 90 else \
            t("services.wait.seconds", n=round(seconds, -1))
    return t("services.wait_message.durata_estimata_traiecto" if background else "services.wait_message.sync",
             duration=duration, n_paths=n_paths)


def known_symbols(paths: AppPaths) -> list[str]:
    """Simbolurile din jurnal, listă și rulări (pentru a le ascunde în jurnalul programului și în pachetul de feedback)."""
    from run_archive import runs_dir
    from sanitize import known_symbols as _known

    return _known(paths.data_dir, runs_dir(None))


def capital_problems(capital: float | None) -> list[str]:
    """Capitalul scris în pagină: gol = cont exemplu; zero sau negativ = mesaj clar (nu se înlocuiește în tăcere)."""
    return check_capital(capital)


def capital_line(params: AnalysisParams) -> str:
    """Misiunea 29 (I2): capitalul folosit de analize — un singur loc, Setările —, arătat în „Analiză” și „Listă”."""
    from instrument import NOMINAL_CAPITAL

    # misiunea 41: unde se schimbă (fila, secțiunea, câmpul) și ce înseamnă gol; un capital foarte mare (F6) — avertismentul
    example = t("services.capital_line.example_word")
    if params.capital:
        line = t("services.capital_line.set", capital=params.capital, example=example, nominal=NOMINAL_CAPITAL)
        # forma scurtă: fraza lungă e avertismentul numerotat al analizei, pe aceeași pagină (revizuirea E1)
        warning = t("validation.capital_warning_short") if capital_warning(params.capital) else None
        return i18n.join(" ", [line, warning]) if warning else line
    return t("services.capital_line.example", nominal=NOMINAL_CAPITAL, risk=params.risk_fraction, example=example)


def set_onboarding_done(store: Store, done: bool = True) -> None:
    store.set_setting(ONBOARDING_KEY, bool(done))


def with_speed(params: AnalysisParams, speed: str | None) -> AnalysisParams:
    """Parametrii cu numărul de traiectorii al preciziei alese (``None`` = cel din Setări)."""
    if speed is None:
        return params
    return replace(params, n_paths=SPEED_PATHS[speed])


DEMO_ITEM_ID = 0  # elementele reale din listă au id ≥ 1 (SQLite)


def run_demo_analysis(paths: AppPaths, progress: Callable[[float, str], None] | None = None,
                      broker_name: str | None = None) -> ItemAnalysis:
    """Modul demo (``demo.run_demo``): date de probă incluse, fără rețea, fără jurnal și fără istoric; raportul în
    ``<rapoarte>/demo``. Cu ``broker_name`` (asistentul, pasul „Gata”): costurile unui CFD pe acțiuni din profilul
    acelui broker (rândul ``demo.PROFILE_COST_SYMBOL``, altfel valorile profilului pentru un instrument lipsă)."""
    import demo

    instrument = cost_sources = banner = None
    if broker_name:
        profile = load_broker(broker_name, paths.brokers_dir)
        cost_sources = resolve_instrument_config(demo.PROFILE_COST_SYMBOL, profile, kind="cfd")
        instrument = cost_sources.config
        banner = demo.profile_banner(profile.display_name, demo.PROFILE_COST_SYMBOL, cost_sources.spec is not None)
    result = demo.run_demo(paths.reports_dir / "demo", progress=progress, instrument=instrument,
                           cost_sources=cost_sources, banner=banner)
    lv = result.simulation.levels
    now = datetime.now().isoformat(timespec="seconds")
    item = WatchItem(DEMO_ITEM_ID, demo.DEMO_SYMBOL, "cfd", lv.entry, lv.target, lv.stop, "", "watch", now, now)
    return ItemAnalysis(item, result, summarize_result(result, "1y"),  # banda „date de probă”: sus, în aplicație
                        data_note=banner or demo.DEMO_BANNER)


def analysis_markdown(a: ItemAnalysis) -> str:
    """Raportul analizei ca Markdown (cifrele-cheie, antetul, avertismentele, detaliile, disclaimerul)."""
    from report_markdown import report_markdown

    return report_markdown(a.prompt, a.item.symbol, a.summary.get("key_figures") or [],
                           generated=i18n.datetime(datetime.now()), plain=a.summary.get("plain") or [],
                           note=tail_note.block_sentences(tail_note.Assessment.from_dict(a.summary.get("tail"))))


def default_view(store: Store, params: AnalysisParams | None = None) -> str:
    """Afișarea implicită a analizei: cea aleasă în Setări, altfel „Simplu” la primele analize
    (``plain_summary.FIRST_RUNS_SIMPLE``), apoi „Detaliat”."""
    from plain_summary import default_view as by_count

    if params is not None and params.view:
        return params.view
    try:
        return by_count(store.count_runs())
    except StoreError:
        return "detailed"


# --------------------------------------------------------------------------- #
# Misiunea 7.4: asistentul de broker, contul doar în EUR, scurtătura, datele versiunii anterioare
# --------------------------------------------------------------------------- #
class AccountCurrencyError(ValueError):
    """Analizele reale sunt oprite: contul nu e în EUR (asistentul de broker)."""


def wizard_state(store: Store) -> Any:
    import wizard

    return wizard.load_state(store)


def save_wizard_state(store: Store, state: Any) -> None:
    import wizard

    wizard.save_state(store, state)


def wizard_needed(store: Store) -> bool:
    """Asistentul de broker apare la prima pornire și când e redeschis din Setări (până la „Gata”)."""
    try:
        return not wizard_state(store).completed
    except StoreError:
        return False


def account_block(store: Store, params: AnalysisParams | None = None, paths: AppPaths | None = None) -> str | None:
    """Mesajul care oprește analizele reale: moneda contului aleasă în asistent sau a profilului ales nu e EUR."""
    import wizard

    try:
        blocked = wizard_state(store).blocked
    except StoreError:
        blocked = None
    if blocked:
        return blocked
    if params is not None and paths is not None and params.broker:
        try:
            cur = load_broker(params.broker, paths.brokers_dir).account_currency
        except BrokerError:
            return None  # profilul invalid are deja mesajul lui
        if cur.upper() != wizard.SUPPORTED_CURRENCY:
            return wizard.NON_EUR_MESSAGE.format(cur=cur.upper())
    return None


@dataclass(frozen=True)
class FxFieldInfo:
    """Misiunea 22 (E4): câmpul „Curs valutar” din „Analiză → Avansat” — moneda instrumentului și ultimul curs din
    cache (fără rețea), pentru eticheta, ajutorul și verificarea valorii introduse."""

    base: str
    reference: tuple[float, date] | None

    def warning(self, value: float | None) -> str | None:
        """Problema valorii introduse (≤ 0 sau departe de ultimul curs), aceeași ca în analiză, sau ``None``."""
        if value is None:
            return None
        if not (math.isfinite(value) and value > 0):
            return t("services.fx_field.positive", base=self.base)
        return manual_check(float(value), self.base, ACCOUNT_CURRENCY, self.reference)


def fx_field_info(symbol: str, manager: DataManager | None,
                  currency: QuoteCurrency | None = None) -> FxFieldInfo | None:
    """Doar pentru un instrument într-o monedă cunoscută, alta decât a contului (EUR); altfel ``None``. ``currency`` =
    moneda rezolvată (:func:`item_currency`, misiunea 35: rândul brokerului); fără ea, moneda din simbol."""
    cur = currency if currency is not None else detect_currency(symbol)
    if cur.code is None or cur.code == ACCOUNT_CURRENCY:
        return None
    return FxFieldInfo(cur.code, cached_rate(cur.code, manager))


def account_currency(store: Store, params: AnalysisParams | None = None, paths: AppPaths | None = None) -> str | None:
    """Moneda contului afișată în Setări → Broker (misiunea 22, E1; nu se editează acolo): a profilului ales, altfel cea
    aleasă în asistent; ``None`` dacă nu se știe."""
    if params is not None and paths is not None and params.broker:
        try:
            return load_broker(params.broker, paths.brokers_dir).account_currency.upper()
        except BrokerError:
            pass
    try:
        cur = wizard_state(store).currency
    except StoreError:
        return None
    return cur.upper() if cur else None


#: Variabila pusă de START_AICI.bat (și de lansatorul ferestrei de aplicație): calea lui START_AICI.bat (pentru
#: scurtături și datele vechi).
LAUNCHER_ENV = "QUANT_RISK_LAUNCHER"


def launcher_path(env: Mapping[str, str] | None = None) -> Path | None:
    value = (os.environ if env is None else env).get(LAUNCHER_ENV, "").strip()
    return Path(value) if value and Path(value).is_file() else None


def shortcut_target() -> Any | None:
    """Ținta scurtăturilor quant_risk (``shortcuts.Target``) — doar pe Windows și doar când programul a pornit din
    pachet (START_AICI.bat sau scurtătura); altfel (din repo, alt sistem) nu se oferă nicio scurtătură."""
    import shortcuts

    if launcher_path() is None or not shortcuts.supported():
        return None
    return shortcuts.launch_target()


def shortcut_status() -> dict[str, Any]:
    """Scurtăturile quant_risk din fiecare loc (``desktop`` / ``start``) față de ACEASTĂ instalare
    (``shortcuts.LinkState``: ``this`` / ``other`` / ``foreign`` / ``none``); la o eroare de citire: niciuna."""
    import shortcuts

    target = shortcut_target()
    try:
        if target is None:
            raise shortcuts.ShortcutError(t("shortcuts.error.not_created"))
        return shortcuts.status(shortcuts.folders(), target)
    except OSError as exc:
        logger.warning("%s", exc)
        return {"desktop": shortcuts.LinkState("none"), "start": shortcuts.LinkState("none")}


def _other_messages(result: Any, created: bool) -> list[tuple[str, str]]:
    """Misiunea 29 (I9): scurtăturile altei instalări, lăsate neatinse — cu numele folderului ei (nu toată calea)."""
    import shortcuts

    out = []
    for info in shortcuts.read(list(result.other)):
        key = "app.shortcuts.other_kept" if created else "app.shortcuts.other_untouched"
        alt = next((p.name for p in result.created if p.parent == info.path.parent), "")
        out.append(("warning", t(key, name=info.path.stem, folder=shortcuts.install_folder(info),
                                 alternate=Path(alt).stem if alt else "")))
    return out


def create_shortcuts(replace_other: bool = False) -> list[tuple[str, str]]:
    """Scurtăturile pe Desktop și în meniul Start pentru ACEASTĂ instalare, cu acordul utilizatorului → mesajele
    (nivel, text). ``replace_other`` = confirmarea explicită că „quant_risk” al altei instalări se înlocuiește.

    Raises:
        OSError: nu s-au putut crea (mesajul spune ce faci în loc).
    """
    import shortcuts

    target = shortcut_target()
    if target is None:
        raise shortcuts.ShortcutError(t("shortcuts.error.not_created"))
    result = shortcuts.create(target, shortcuts.folders(), replace_other=replace_other)
    out = [("success", t("app.shortcuts.created"))] if result.created else []
    out += [("info", t("app.shortcuts.legacy_removed")) for _ in result.removed]
    out += _other_messages(result, created=True)
    out += [("warning", t("app.shortcuts.foreign", name=p.name)) for p in result.foreign]
    return out


def remove_shortcuts() -> list[tuple[str, str]]:
    """Scoate scurtăturile quant_risk ale ACESTEI instalări → mesajele (nivel, text); ale altei instalări rămân."""
    import shortcuts

    target = shortcut_target()
    if target is None:
        raise shortcuts.ShortcutError(t("shortcuts.error.not_created"))
    result = shortcuts.remove(shortcuts.folders(), target)
    out = [("success", t("app.shortcuts.removed", n=len(result.removed)))] if result.removed else [
        ("info", t("app.shortcuts.none_removed"))]
    out += _other_messages(result, created=False)
    out += [("warning", t("app.shortcuts.foreign", name=p.name)) for p in result.foreign]
    return out


def previous_data(env: Mapping[str, str] | None = None) -> list[Any]:
    """Datele versiunilor anterioare găsite lângă versiunea curentă (doar când pornești din START_AICI.bat)."""
    import datahome

    launcher = launcher_path(env)
    return datahome.find_previous(launcher.parent) if launcher is not None else []


def home_has_user_data(paths: AppPaths, store: Store | None = None) -> bool:
    """În folderul de date există deja date ale utilizatorului (profile, rulări, jurnal sau elemente în listă)."""
    import datahome

    if paths.brokers_dir.is_dir() and datahome._broker_profiles(paths.brokers_dir):
        return True
    if paths.journal_db.is_file():
        return True
    if store is not None:
        try:
            if store.list_items():
                return True
        except StoreError:
            pass
    return False


def create_broker_profile(paths: AppPaths, answers: Any, today: date | None = None) -> tuple[Path, list[str]]:
    """Asistentul de profil (``profile_wizard``) din aplicație: creează ``paths.brokers_dir/<nume>/`` și întoarce
    calea + câmpurile rămase necompletate (text scurt). ``ValueError`` / ``BrokerError`` la răspunsuri invalide."""
    import profile_wizard

    path = profile_wizard.create_profile(paths.brokers_dir, answers, today)
    return path, [profile_wizard.short_label(f) for f in profile_wizard.missing(answers)]


#: Profilul cu date FICTIVE din repo (documentație și teste): nu e ales niciodată automat.
EXAMPLE_PROFILE = "example"


def ensure_generic_profile(paths: AppPaths, currency: str) -> str:
    """Misiunea 32 (B1): profilul neutru al „Începutului rapid” fără preset (``wizard.GENERIC_PROFILE``): creat o
    singură dată, cu moneda contului și nimic altceva (câmp gol = necunoscut, ca în asistentul de profil). Un profil
    cu același nume existent rămâne neatins (al utilizatorului). Întoarce numele profilului."""
    import profile_wizard
    import wizard

    name = wizard.GENERIC_PROFILE
    if not (paths.brokers_dir / name / "profile.toml").is_file():
        profile_wizard.create_profile(paths.brokers_dir, profile_wizard.ProfileAnswers(
            name=name, display_name="app:generic_broker", account_currency=currency,  # misiunea 41 (F2): coduri
            source="app:quick_start"))
    load_broker(name, paths.brokers_dir)  # validat înainte de a fi salvat în parametri
    return name


def default_broker(paths: AppPaths) -> str | None:
    """Profilul folosit când nu s-a ales niciunul: singurul profil real din ``paths.brokers_dir`` (fără
    :data:`EXAMPLE_PROFILE`); cu zero sau mai multe profile reale, niciunul (alegerea rămâne în Setări)."""
    # doar profilele din folderul de date: un preset livrat nu devine profilul implicit fără alegerea utilizatorului
    real = [b for b in list_brokers(paths.brokers_dir) if b != EXAMPLE_PROFILE]
    return real[0] if len(real) == 1 else None


def with_default_broker(params: AnalysisParams, paths: AppPaths) -> tuple[AnalysisParams, str | None]:
    """Parametrii cu profilul implicit (:func:`default_broker`) când nu s-a ales nimic (``broker`` lipsă), plus nota
    pentru utilizator. „Fără profil” ales în Setări se salvează ca text gol și e respectat."""
    if params.broker is not None:
        return params, None
    name = default_broker(paths)
    if name is None:
        return params, None
    note = (t("services.with_default_broker.profilul_de_broker", name=name, brokers_dir=paths.brokers_dir))
    return replace(params, broker=name), note


def kind_hint(kind: str | None) -> str:
    return kind_hints().get(kind or "", instrument.KIND_LABELS.get(kind or "", kind or t("services.kind_hint.unknown")))


def broker_overrides(cfg: InstrumentConfig, params: AnalysisParams, paths: AppPaths,
                     extra: Mapping[str, Any] | None = None,
                     extra_origin: Mapping[str, str] | None = None,
                     profile: Any = None) -> tuple[dict[str, Any], dict[str, str]]:
    """Valorile manuale (``instrument.toml`` / pagina Setări; ``extra`` = câmpurile paginii „Analiză”, cu sursa din
    ``extra_origin``, implicit „pagina Analiză”) care au prioritate față de profil, cu proveniența lor. ``profile`` =
    profilul brokerului (pentru răspunsul „Da” la rulaj: plafonul lui)."""
    manual = config_to_section(cfg)
    # misiunea 18 (blocant): doar numele fișierului — calea absolută ajungea în prompt și în raport
    origin = {k: t("services.broker_overrides.pagina_setari", instrument_toml=paths.instrument_toml.name)
              for k in manual}
    turnover = turnover_value(params, profile, cfg.kind)
    if turnover is not None:
        manual["monthly_turnover_eur"] = turnover
        origin["monthly_turnover_eur"] = t(f"services.broker_overrides.turnover_{params.turnover_answer}")
    for key, value in (extra or {}).items():
        manual[key] = value
        origin[key] = (extra_origin or {}).get(key, t("services.analysis_page"))
    return manual, origin


def item_currency(symbol: str, kind: str, params: AnalysisParams, paths: AppPaths,
                  configs: Mapping[str, InstrumentConfig]) -> QuoteCurrency:
    """Moneda unui element, ca în analiză (misiunea 35, D1): rândul brokerului ales înaintea sufixului; fără broker
    sau cu un profil care nu se încarcă, moneda din simbol."""
    return item_resolved_currency(symbol, kind, params, paths, configs).quote


def item_resolved_currency(symbol: str, kind: str, params: AnalysisParams, paths: AppPaths,
                           configs: Mapping[str, InstrumentConfig]) -> currency.ResolvedCurrency:
    """:func:`item_currency` cu tot rezultatul rezolvării (sursa deciziei, dezacordurile; misiunea 40, E5)."""
    # misiunea 36 (E9): și valoarea manuală și moneda sursei din cache (fără rețea), ca analiza
    return resolve_currency(symbol, _row_currency(symbol, kind, params, paths, configs),
                            cached_source_currency(symbol, paths), currency.manual_currency(symbol, paths.data_dir))


def manual_currency_warnings(items: Sequence[WatchItem], params: AnalysisParams, paths: AppPaths,
                             configs: Mapping[str, InstrumentConfig]) -> list[str]:
    """Misiunea 40 (E5): în „Listă”, avertismentele monedei setate manual pe care sursa sau rândul brokerului o contrazic —
    același text ca analiza (``currency.data_warning``); fără rețea.

    Revizuirea E5: doar simbolurile cu o valoare în ``symbols.toml`` (fără ea nu există avertisment, iar rândul
    brokerului înseamnă o citire a profilului). Un text comun tuturor tipurilor unui simbol apare o dată, ca în analiză;
    texte diferite pe tipuri (ex. CFD cu rândul brokerului, acțiuni fără) apar fiecare cu tipul elementului."""
    table = currency.manual_table(paths.data_dir)
    # cheia simbolului → tipul → textele elementelor lui („” = fără avertisment); o listă, nu o valoare: două grafii ale
    # aceluiași instrument (VOD.UK / VOD.L) au aceeași cheie și pot avea același tip (verificarea reparațiilor E5)
    found: dict[str, dict[str, list[str]]] = {}
    for item in items:
        key = currency.symbol_key(item.symbol)
        if table.get(key) is None:
            continue
        rc = item_resolved_currency(item.symbol, item.instrument_kind, params, paths, configs)
        text = currency.data_warning(item.symbol, rc) if rc.source == "manual" else None
        found.setdefault(key, {}).setdefault(item.instrument_kind, []).append(text or "")
    out: list[str] = []
    for by_kind in found.values():
        same = len({tuple(sorted(set(map(str, texts)))) for texts in by_kind.values()}) == 1
        shown = []
        for kind, texts in by_kind.items():
            for text in dict.fromkeys(x for x in texts if x):  # distincte, în ordinea listei
                shown.append(text if same else t("services.manual_currency_warnings.kind",
                                                  kind=instrument.kind_label(kind), text=text))
        for text in shown:  # același text pe toate tipurile: o dată, fără tip; altfel fiecare cu tipul elementului
            if str(text) not in map(str, out):
                out.append(text)
    return out


#: Moneda rândului brokerului pe (simbol, tip), cât fișierele profilului nu se schimbă (o citire durează ~1–2 s).
_ROW_CURRENCIES: dict[tuple[Any, ...], str | None] = {}


def _preset_stamp(name: str) -> tuple[Any, ...]:
    """Tabelul presetului livrat (cale, ultima modificare, mărime), dacă brokerul are unul; doar ``stat``."""
    directory = broker.preset_dir(name)
    if directory is None:
        return ()
    try:
        st = (directory / INSTRUMENTS_FILE).stat()
    except OSError:
        return (str(directory),)
    return (str(directory), st.st_mtime_ns, st.st_size)


def _row_currency(symbol: str, kind: str, params: AnalysisParams, paths: AppPaths,
                  configs: Mapping[str, InstrumentConfig]) -> str | None:
    """Moneda din rândul brokerului (``None`` fără broker, fără rând sau cu un profil care nu se încarcă; o citire
    eșuată nu se păstrează, ca la :func:`_scaled_profile`). Misiunea 39 (E6): formularul o cere la fiecare rulare."""
    if not params.broker:
        return None
    key = (symbol, kind, params.broker, str(paths.brokers_dir), broker_stamp(paths, params.broker),
           _preset_stamp(params.broker))
    if key not in _ROW_CURRENCIES:
        try:
            res = resolve_costs(symbol, kind, configs.get(kind), params, paths)
        except (BrokerError, ValueError):
            return None
        if len(_ROW_CURRENCIES) >= 256:
            _ROW_CURRENCIES.clear()
        _ROW_CURRENCIES[key] = res.row_currency if res is not None else None
    return _ROW_CURRENCIES[key]


def cached_source_currency(symbol: str, paths: AppPaths) -> str | None:
    """Misiunea 36 (E9): moneda raportată de sursă la ultima descărcare (metadatele cache-ului; fără rețea)."""
    return DataManager(DataManagerConfig(cache_dir=paths.cache_dir), []).cached_currency(symbol)


#: Antetul unui ``symbols.toml`` nou (ASCII: fișierul îl poate deschide oricine).
SYMBOLS_HEADER = ("# quant_risk: the price currency per symbol (List -> Price currency; --quote-currency).\n"
                  "# GBp = pence, GBP = pounds; written by the program (a copy .bak-YYYYMMDD before each change).\n")


def save_quote_currency(folder: Path | str | None, symbol: str, value: str, today: date | None = None) -> Path:
    """Misiunea 36 (E9): moneda prețurilor dată manual pentru ``symbol`` (``auto`` o șterge), în ``symbols.toml``.

    Ca la ``instrument.toml`` (misiunea 35, E4): îmbinare peste fișierul citit (celelalte simboluri și secțiuni rămân,
    ca text), copie ``.bak-AAAAMMZZ`` înaintea oricărei schimbări, scriere atomică verificată cu ``tomllib``.

    Raises:
        ValueError: o monedă necunoscută sau un fișier existent care nu se poate citi (lăsat neatins).
    """
    import tomllib

    canon = currency.parse_manual(value)
    path = currency.symbols_path(folder)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        raw_table = tomllib.loads(text).get(currency.MANUAL_SECTION) if text else None
    except ValueError as exc:
        raise ValueError(t("services.save_quote_currency.invalid_file", path=path.name, exc=exc)) from exc
    # revizuirea M36 (r5): cheile canonice (forma Yahoo), doar valorile text (o valoare-dată scrisă de mână se pierde)
    table = ({currency.symbol_key(str(k)): v for k, v in raw_table.items() if isinstance(v, str)}
             if isinstance(raw_table, dict) else {})
    key = currency.symbol_key(symbol)
    if table.get(key) == canon or (canon is None and key not in table):
        return path
    if canon is None:
        table.pop(key, None)
    else:
        table[key] = canon
    keep, inside = [], False
    section = re.compile(rf"^\s*\[\s*{currency.MANUAL_SECTION}\s*\]\s*(#.*)?$")  # și cu un comentariu după
    for line in text.splitlines():
        if line.lstrip().startswith("["):
            inside = section.match(line) is not None
        if not inside:
            keep.append(line)
    block = [f"[{currency.MANUAL_SECTION}]"] + [f"{json.dumps(k)} = {json.dumps(v)}" for k, v in sorted(table.items())]
    rest = "\n".join(keep).rstrip()
    new_text = (rest + "\n\n" if rest else SYMBOLS_HEADER) + "\n".join(block) + "\n"
    tomllib.loads(new_text)  # verificat înainte de scriere
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        backup_copy(path, today or date.today())
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def resolve_costs(symbol: str, kind: str, cfg: InstrumentConfig | None, params: AnalysisParams, paths: AppPaths,
                  today: date | None = None, extra: Mapping[str, Any] | None = None,
                  extra_origin: Mapping[str, str] | None = None) -> ResolvedInstrument | None:
    """Costurile unui element din profilul brokerului ales (``None`` fără broker); ``extra`` = valorile scrise în
    pagina „Analiză” (manuale, doar pentru acea analiză).

    Raises:
        BrokerError: profilul lipsește sau e invalid (mesaj pentru utilizator).
    """
    if not params.broker:
        return None
    profile = load_broker(params.broker, paths.brokers_dir)
    manual, origin = broker_overrides(cfg or InstrumentConfig(kind), params, paths, extra, extra_origin, profile)
    return resolve_instrument_config(symbol, profile, manual, kind=kind, override_origin=origin, today=today,
                                     max_age_days=params.broker_max_age_days, generic=params.margin_generic(),
                                     quote_currency=currency.manual_currency(symbol, paths.data_dir),
                                     source_currency=cached_source_currency(symbol, paths))  # M36 (r5)


@dataclass(frozen=True)
class SpreadDefault:
    """Valoarea cu care pornește câmpul de spread din pagina „Analiză” (rezolvată din profil) și de unde vine."""

    value: float
    origin_label: str
    detail: str
    label: str
    floor: float | None = None  # minimul (markup-ul) brokerului din rândul instrumentului


def spread_default(item: WatchItem, params: AnalysisParams, paths: AppPaths,
                   configs: Mapping[str, InstrumentConfig]) -> SpreadDefault | None:
    """Spread-ul rezolvat (fără valorile paginii „Analiză”) pentru câmpul elementului; ``None`` fără broker."""
    res = resolve_costs(item.symbol, item.instrument_kind, configs.get(item.instrument_kind), params, paths)
    if res is None:
        return None
    row = next((f for f in res.provenance if f.field == "spread"), None)
    origin = row.origin_label if row is not None else ""
    what = t("services.spread_default.spread_cfd_fractie" if item.instrument_kind == "cfd"
             else "services.spread_default.spread_fractie")
    if res.spread_is_floor:
        label = f"{what} — {t("services.floor_field_label")}"
    elif row is not None and row.origin == "implicit":
        label = t("services.spread_default.spread_de_piata", what=what)
    else:
        label = f"{what} — {origin}"
    return SpreadDefault(res.config.spread_pct, origin, row.detail if row is not None else "", label, res.spread_floor)


def spread_field_origin(default: SpreadDefault, override: Mapping[str, float],
                        shares_override: Mapping[str, float]) -> str:
    """Proveniența spread-ului CFD pentru câmpurile din „Analiză”, după regulile spread-urilor (etapa 4)."""
    if override:
        return t("services.manual_origin", page=t("services.analysis_page"))
    if SHARES_SPREAD_KEY in shares_override:
        if default.floor is None:
            return (t("services.spread_field_origin.markup_ul_brokerului", origin_label=default.origin_label))
        value = shares_override[SHARES_SPREAD_KEY] + default.floor
        return f"{broker.ORIGIN_LABELS['derivat_cfd']} = {pct_text(value)}"
    return default.origin_label + (f" — {default.detail}" if default.detail else "")


def spread_override(default: SpreadDefault | None, value: float | None,
                    key: str = "spread_pct") -> dict[str, float]:
    """Câmpul devine valoare manuală doar dacă utilizatorul a scris altceva decât valoarea rezolvată (gol = profil)."""
    if default is None or value is None or abs(float(value) - default.value) <= 1e-12:
        return {}
    return {key: float(value)}


#: Cheia spread-ului acțiunii reale în valorile paginii „Analiză” (nu e un câmp al configurației CFD).
SHARES_SPREAD_KEY = "shares_spread_pct"
#: Chei speciale în valorile paginii „Analiză” (nu sunt câmpuri de cost): sursa unei valori (ex. „calculat din
#: bid/ask …”), cotația bid/ask (prețul pieței pentru intrarea la piață) și modul de intrare (``basis.ENTRY_MODES``).
ORIGINS_KEY = "_origins"
QUOTE_KEY = "_quote"
MODE_KEY = "_entry_mode"
NOTIONAL_KEY = "_notional"  # expunerea / suma alocată explicit (EUR), fără stop
ALLOCATION_KEY = "_allocation"  # fără stop: fracția din cont alocată (acțiuni / ETF o cer)
FX_RATE_KEY = "_fx_rate"  # misiunea 22 (E4): cursul introdus în „Analiză → Avansat” (1 unitate = ? EUR), prioritar


def quote_inputs(bid: float | None, ask: float | None, what: str = "") -> tuple[Quote | None, str | None]:
    """Cotația din câmpurile Bid/Ask ale paginii (``None`` dacă sunt goale) și, pentru una incompletă sau invalidă,
    mesajul (atunci cotația nu se folosește)."""
    try:
        return make_quote(bid, ask, (f"Bid{what}", f"Ask{what}")), None
    except ValueError as exc:
        return None, str(exc)


def apply_quote(values: dict[str, Any], quote: Quote, key: str = "spread_pct",
                given_name: str | None = None) -> str | None:
    """Spread-ul din cotație în valorile paginii (câștigă față de câmpul de spread), cu sursa „calculat din bid/ask”;
    întoarce avertismentul când valoarea din câmp diferă cu peste 10%."""
    spread, warning = spread_from_quote(quote, values.get(key), given_name or t("services.apply_quote.given_name"))
    values[key] = spread
    values.setdefault(ORIGINS_KEY, {})[key] = quote.origin(t("services.analysis_page"))
    return warning


def shares_spread_default(item: WatchItem, params: AnalysisParams, paths: AppPaths,
                          configs: Mapping[str, InstrumentConfig],
                          cfd_spread: float | None = None) -> SpreadDefault | None:
    """Spread-ul acțiunii reale pentru comparația unui CFD: spread-ul CFD (rezolvat, sau ``cfd_spread`` scris în
    pagină) − markup-ul brokerului (0 când CFD-ul e la minim); ``None`` fără broker, fără comparație sau pentru alt tip
    decât CFD. Misiunea 29 (C11): nici la indici / valute / cripto — nu există o acțiune reală de comparat (înainte
    pagina „Analiză” arăta „Proveniența spread-ului acțiunii: … spread CFD − markup” și la ^GDAXI)."""
    if item.instrument_kind != "cfd" or not params.compare_shares or instrument.cfd_only_market(item.symbol):
        return None
    res = resolve_costs(item.symbol, item.instrument_kind, configs.get(item.instrument_kind), params, paths)
    if res is None:
        return None
    floor = res.spread_floor
    cfd = res.config.spread_pct if cfd_spread is None else cfd_spread
    value = max(cfd - floor, 0.0) if floor is not None else cfd
    label = (t("services.shares_spread.spread_actiune_reala", unknown_market=broker.UNKNOWN_MARKET)
             if value == 0 else t("services.shares_spread.spread_actiune_reala_2"))
    detail = (t("services.shares_spread.detail", cfd=pct_text(cfd), floor=pct_text(floor)) if floor is not None
              else t("services.shares_spread.detail_unknown"))
    return SpreadDefault(value, broker.UNKNOWN_MARKET if value == 0 else t("services.shares_spread.derived"), detail,
                         label)


def shares_variant_for(item: WatchItem, cfg: InstrumentConfig, cost_sources: ResolvedInstrument | None,
                       params: AnalysisParams, paths: AppPaths, shares_manual: InstrumentConfig | None = None,
                       shares_spread: float | None = None,
                       shares_spread_origin: str | None = None) -> SharesVariant | None:
    """Varianta „acțiuni reale” pentru un element CFD (caseta „Compară cu acțiuni reale”); ``shares_spread`` = spread-ul
    acțiunii scris în pagina „Analiză”."""
    if not params.compare_shares or not cfg.is_cfd:
        return None
    shares_spread_origin = shares_spread_origin or t("services.analysis_page")
    profile = load_broker(params.broker, paths.brokers_dir) if params.broker else None
    manual, origin = broker_overrides(shares_manual or InstrumentConfig("shares"), params, paths, profile=profile)
    return shares_variant(item.symbol, cfg, cost_sources, profile, manual, origin,
                          max_age_days=params.broker_max_age_days, shares_spread=shares_spread,
                          shares_spread_origin=shares_spread_origin,
                          quote_currency=currency.manual_currency(item.symbol, paths.data_dir),
                          source_currency=cached_source_currency(item.symbol, paths))  # revizuirea M36 (r7)


def shares_frame(rows: Sequence[Sequence[str]]) -> pd.DataFrame:
    """Tabelul CFD vs acțiuni reale (din ``summary["shares_rows"]``); rândurile salvate înainte de coloana r* primesc
    „—”."""
    head = list(shares_compare.COMPARISON_HEAD)
    return pd.DataFrame([list(r) + ["—"] * (len(head) - len(r)) for r in rows], columns=head)


def grid_frame(head: Sequence[str], rows: Sequence[Sequence[str]]) -> pd.DataFrame:
    """Sensibilitatea la spread-ul de piață (din ``summary["grid_head"]`` / ``summary["grid_rows"]``)."""
    return pd.DataFrame([list(r) for r in rows], columns=list(head))


def cost_source_frame(rows: Sequence[Sequence[str]]) -> pd.DataFrame:
    """Tabelul proveniențelor (din ``summary["cost_source_rows"]``); rândurile salvate înainte de coloana
    „Observații” (4 coloane) primesc o observație goală."""
    head = list(broker.PROVENANCE_HEAD)
    return pd.DataFrame([list(r) + [""] * (len(head) - len(r)) for r in rows], columns=head)


#: Misiunea 35 (A1): ce NU intră în amprenta unei analize — afișarea, limba promptului, unde se scriu fișierele (nu
#: schimbă cifrele). Orice câmp nou al ``AnalysisParams`` intră implicit (test: fiecare câmp e clasificat).
FINGERPRINT_IGNORED_PARAMS = frozenset({"view", "display_currency", "prompt_lang", "journal", "reports_dir"})
#: Câmpurile elementului care nu schimbă analiza (identitatea, teza, starea, datele și fișierele ultimei rulări).
FINGERPRINT_IGNORED_ITEM = frozenset({"id", "thesis", "status", "created_at", "updated_at", "last_analyzed_at",
                                      "last_report_path", "last_prompt_path"})


def analysis_fingerprint(item: WatchItem, params: AnalysisParams, overrides: Mapping[str, Any] | None = None,
                         instrument_cfg: InstrumentConfig | None = None, shares_cfg: InstrumentConfig | None = None,
                         stamp: Sequence[Any] | None = None, currency: Sequence[Any] | None = None,
                         data: str | None = None) -> str:
    """Amprenta parametrilor care schimbă cifrele unei analize (misiunea 35, A1): elementul (simbol, tip, niveluri,
    modul de intrare efectiv, din ``overrides`` sau din element), parametrii (fără :data:`FINGERPRINT_IGNORED_PARAMS`;
    rulajul după răspunsul efectiv), configurația tipului din ``instrument.toml`` (și a acțiunilor la comparația CFD) și
    ``stamp`` (fișierele profilului de broker, :func:`broker_stamp`). Fără limbă (aceeași în română și engleză). Fără
    valorile scrise în pagina „Analiză” (spread, bid / ask, swap, comision, curs, expunere): Streamlit le golește când
    se alege alt element, deci o analiză neschimbată ar fi ascunsă la întoarcere (revizuirea M35). ``data`` =
    :func:`data_stamp` (misiunea 37, E4: datele re-descărcate la cerere)."""
    ov = dict(overrides or {})
    it = {f.name: getattr(item, f.name) for f in fields(WatchItem) if f.name not in FINGERPRINT_IGNORED_ITEM}
    it["entry_mode"] = "market" if item.entry is None else (ov.get(MODE_KEY) or item.entry_mode)
    p = {k: v for k, v in params.to_dict().items() if k not in FINGERPRINT_IGNORED_PARAMS}
    answer = params.turnover_answer  # „nedecis” și „nu” dau aceleași cifre (rulaj 0)
    p.update(turnover_mode=answer, monthly_turnover=float(params.monthly_turnover) if answer == "amount" else 0.0,
             broker=params.broker or None)
    kind = item.instrument_kind
    payload = {
        "item": it, "params": p,
        "instrument": config_to_section(instrument_cfg or InstrumentConfig(kind)),
        "shares": config_to_section(shares_cfg or InstrumentConfig("shares"))
        if kind == "cfd" and params.compare_shares else None,
        "broker_files": [list(x) for x in stamp] if stamp else None,
        "currency": list(currency) if currency is not None else None,  # revizuirea M36 (r5): moneda prețurilor
        "data": data,
    }
    return json.dumps(payload, sort_keys=True, default=repr)


def stale_update_note(manager: DataManager, symbol: str, preloaded: Any) -> str | None:
    """Nota aplicației pentru o actualizare eșuată (misiunea 37, E4); ``None`` când avertismentul e deja în analiză: un CSV
    care nu se poate folosi (misiunea 38, r3) sau CSV-ul prețurilor salvate plecat din rulare (revizuirea M40 E4)."""
    if preloaded is None or not preloaded.stale or preloaded.local_file is not None or manager.source_gone(symbol):
        return None
    key = "services.update_failed_note_csv" if reads_csv(manager, symbol) else "services.update_failed_note"
    return t(key, file=CsvProvider.prices_file(symbol), date=i18n.date(preloaded.frame.index[-1].date()))


def reads_csv(manager: DataManager, symbol: str) -> bool:
    """Misiunea 37 (E4): prețurile simbolului vin dintr-un CSV al acestei rulări (o re-descărcare ar reciti același
    fișier); fără rețea. Un simbol încă nedescărcat e din CSV dacă are un fișier acolo."""
    if manager.price_source(symbol) is None:
        return any(isinstance(p, CsvProvider) and p.has(symbol) for p in manager.providers)
    return manager.dividend_source(symbol) == CsvProvider.name


def redownload(manager: DataManager, symbol: str) -> LoadResult:
    """Misiunea 37 (E4): „Re-descarcă datele” — același drum ca ``--refresh`` (tot istoricul, fără cache), doar la
    cerere. Un eșec ridică eroarea, iar datele din cache rămân neatinse."""
    register_symbols([symbol])
    return manager.load(symbol, force_refresh=True)


def data_stamp(symbol: str, paths: AppPaths) -> str | None:
    """Misiunea 37 (E4): când s-au re-descărcat ultima dată datele, la cerere (o actualizare obișnuită nu contează)."""
    return DataManager(DataManagerConfig(cache_dir=paths.cache_dir), []).refreshed_at(symbol)


def currency_stamp(symbol: str, paths: AppPaths) -> tuple[str | None, str | None]:
    """Revizuirea M36 (r5): moneda prețurilor din amprentă — valoarea manuală (coloana din „Listă”) și moneda sursei
    din cache; schimbarea oricăreia marchează analiza „veche”. Fără rețea."""
    return currency.manual_currency(symbol, paths.data_dir), cached_source_currency(symbol, paths)


def broker_stamp(paths: AppPaths, broker: str | None) -> tuple[tuple[str, int, int], ...]:
    """Fișierele profilului de broker ales (nume, ultima modificare, mărime): un import nou sau o confirmare din
    asistent (``platform.toml``) schimbă amprenta analizelor făcute înainte. Doar ``stat``, fără citire."""
    if not broker:
        return ()
    out = []
    for name in (PROFILE_FILE, INSTRUMENTS_FILE, PLATFORM_FILE):
        path = paths.brokers_dir / broker / name
        try:
            st = path.stat()
        except OSError:
            continue
        out.append((name, st.st_mtime_ns, st.st_size))
    return tuple(out)


def analysis_outdated(analysis: ItemAnalysis, item: WatchItem, params: AnalysisParams,
                      overrides: Mapping[str, Any] | None, configs: Mapping[str, InstrumentConfig],
                      paths: AppPaths) -> bool:
    """``True`` dacă parametrii de acum (elementul din listă, Setări, valorile paginii, ``instrument.toml``, fișierele
    profilului) diferă de cei ai analizei afișate sau datele s-au re-descărcat la cerere; o analiză fără amprentă
    (demo) nu e niciodată „veche”."""
    return outdated_reason(analysis, item, params, overrides, configs, paths) is not None


def outdated_reason(analysis: ItemAnalysis, item: WatchItem, params: AnalysisParams,
                    overrides: Mapping[str, Any] | None, configs: Mapping[str, InstrumentConfig],
                    paths: AppPaths) -> str | None:
    """``None`` = analiza e la zi; ``data`` = doar datele s-au re-descărcat la cerere (misiunea 37, E4); ``params`` =
    parametrii diferă (și eventual datele); ``lang`` = aceleași cifre, dar textele sunt în altă limbă (misiunea 41, F1;
    ultimul motiv: cel care schimbă cifrele se spune primul). Amprenta rămâne fără limbă."""
    if getattr(analysis, "fingerprint", None) is None:
        return None
    why = _fingerprint_reason(analysis, item, params, overrides, configs, paths)
    return why if why is not None else ("lang" if other_language(analysis) else None)


def _fingerprint_reason(analysis: ItemAnalysis, item: WatchItem, params: AnalysisParams,
                        overrides: Mapping[str, Any] | None, configs: Mapping[str, InstrumentConfig],
                        paths: AppPaths) -> str | None:
    now = analysis_fingerprint(item, params, overrides, configs.get(item.instrument_kind), configs.get("shares"),
                               broker_stamp(paths, params.broker), currency=currency_stamp(item.symbol, paths),
                               data=data_stamp(item.symbol, paths))
    if analysis.fingerprint == now:
        return None
    try:
        old_fp, new_fp = json.loads(analysis.fingerprint or ""), json.loads(now)
    except ValueError:
        return "params"
    if old_fp.get("data") != new_fp.get("data"):  # o re-descărcare poate aduce și moneda sursei: tot „date”
        for fp in (old_fp, new_fp):  # moneda manuală (primul element) rămâne un parametru
            fp["currency"] = fp["currency"][:1] if isinstance(fp.get("currency"), list) else fp.get("currency")
    old_fp.pop("data", None)
    new_fp.pop("data", None)
    return "data" if old_fp == new_fp else "params"


def analyze_item(
    store: Store,
    item: WatchItem,
    manager: DataManager,
    paths: AppPaths,
    params: AnalysisParams,
    instrument: InstrumentConfig | None = None,
    shares_manual: InstrumentConfig | None = None,
    overrides: Mapping[str, Any] | None = None,
    sim_progress: Callable[[float, str], None] | None = None,
    *,
    retry: bool = True,
) -> ItemAnalysis:
    """Rulează analiza completă (raport HTML + prompt + jurnal + rejucare) și o salvează în istoricul elementului.
    ``retry`` = o cerere eșuată recent se încearcă din nou (un clic al utilizatorului); lotul o face o dată la început.

    ``overrides`` = valorile scrise în pagina „Analiză” pentru acest element (ex. ``{"spread_pct": 0.004}``): manuale,
    doar pentru această analiză (fără profil de broker se aplică direct configurației).

    Raises:
        DataManagerError, RiskEngineError, SimulationError, ValueError: analiza nu se poate face.
    """
    blocked = account_block(store, params, paths)
    if blocked:  # contul nu e în EUR (asistentul de broker): cifrele ar fi greșite
        raise AccountCurrencyError(blocked)
    register_symbols([item.symbol])  # jurnalul programului nu păstrează simbolul (sanitize)
    if retry:  # misiunea 37 (E3): o analiză cerută = o încercare nouă (inclusiv perechea valutară), nu eșecul de acum un
        manager.forget_failures()  # minut; într-un lot o singură dată, la început (analyze_many)
    # misiunea 35 (A1): amprenta parametrilor, înainte ca valorile speciale să fie scoase din ``overrides``
    fp_overrides = dict(overrides or {})  # amprenta: mai jos, după preîncărcare (moneda sursei)
    cfg = instrument or InstrumentConfig(item.instrument_kind)
    preloaded: LoadResult | None = None
    if not manager.is_fresh(item.symbol):  # revizuirea M36 (r5, r7): fără cache sau expirat — datele (și moneda
        try:  # sursei) înaintea costurilor și a cursului; analiza le citește apoi din cache
            preloaded = manager.load(item.symbol)
        except DataManagerError:
            pass  # eroarea de date apare din analiză, ca înainte (după cea de curs)
    # amprenta la ÎNCEPUT (r7): o schimbare făcută cât rulează analiza o face „veche”; moneda sursei e deja citită
    fingerprint = analysis_fingerprint(item, params, fp_overrides, instrument, shares_manual,
                                       broker_stamp(paths, params.broker), currency=currency_stamp(item.symbol, paths),
                                       data=data_stamp(item.symbol, paths))
    typed = typed_values(item, overrides)  # misiunea 37 (E7): aceeași despărțire ca „Comparare”
    overrides, origins, quote, entry_mode = typed.overrides, typed.origins, typed.quote, typed.entry_mode
    notional, allocation, manual_fx = typed.notional, typed.allocation, typed.fx_rate
    shares_spread, shares_origin = typed.shares_spread, typed.shares_origin
    cost_sources = resolve_costs(item.symbol, item.instrument_kind, cfg, params, paths, extra=overrides,
                                 extra_origin=origins)
    if cost_sources is not None:
        if cfg.is_cfd and shares_spread is not None:  # doar acțiunea dată → CFD = acțiune + markup (regulile etapei 4)
            cost_sources = apply_spread_inputs(cost_sources, shares_spread, shares_origin)
        cfg = cost_sources.config
    elif overrides:
        cfg = replace(cfg, **overrides)
    variant = shares_variant_for(item, cfg, cost_sources, params, paths, shares_manual, shares_spread, shares_origin)
    levels = item.levels
    horizons = parse_horizons(params.horizons)
    focus = params.focus if params.focus in horizons else list(horizons)[-1]
    sim_cfg, risk_cfg = build_configs(
        periods_per_year=periods_per_year_for(item.symbol), horizons=horizons, n_paths=params.n_paths,
        models=tuple(params.models), calibration_years=params.calibration_years, drift_mode=params.drift_mode,
        risk_free_rate=params.risk_free_rate, confidence=params.confidence, seed=params.seed,
        levels_mode=params.levels_mode,
    )
    manual_cur = currency.manual_currency(item.symbol, paths.data_dir)  # misiunea 36 (E9): „Listă” → moneda
    try:  # cursul pentru sumele în EUR (instrument în altă monedă); fără curs: eroare clară, nu o estimare.
        # Misiunea 22 (E4): cursul introdus în „Analiză → Avansat” e prioritar (fără descărcare), „introdus manual”
        fx = fx_for(item.symbol, manager, None if manual_fx is None else float(manual_fx),
                    cost_sources.account_currency if cost_sources is not None else ACCOUNT_CURRENCY,
                    currency=resolve_currency(item.symbol, cost_sources.row_currency if cost_sources is not None
                                              else None, manager.cached_currency(item.symbol),
                                              manual_cur).quote)  # misiunea 35 (D1) / 36 (E9, r5)
    except FxError as exc:
        raise FxError(t("services.analyze_item.in_aplicatie_cursul", exc=exc)) from exc
    result = run_full_analysis(
        item.symbol, manager, levels=levels, capital=params.capital, risk_fraction=params.risk_fraction,
        max_position_fraction=params.max_position, lot_size=cfg.lot_size, sim_config=sim_cfg, risk_config=risk_cfg,
        prompt_config=PromptConfig(focus_horizon=focus), out_dir=paths.reports_dir, notes=item.thesis or None,
        copy_prompt=False, journal_db=paths.journal_db if params.journal else None, journal_info={"source": "app"},
        instrument=cfg, replay=params.replay, replay_step=params.replay_step,
        sensitivity=params.sensitivity, moderate_drift=params.moderate_drift, cost_sources=cost_sources,
        shares_variant=variant, fx=fx, entry_mode=entry_mode, quote=quote, notional=notional, allocation=allocation,
        levels_grid=params.levels_grid, bootstrap_check=True, progress=sim_progress,
        prompt_lang=params.prompt_lang or None, view=default_view(store, params), periods_auto=True,
        fx_fresh_days=params.fx_fresh_days, display_report=True, quote_currency=manual_cur,  # revizuirea M36 (r5)
    )
    summary = summarize_result(result, focus)
    # avertismentele de început sunt în summary["notices"]; „costuri neconfigurate” doar fără reguli pentru tip
    notes = [n for n in (cost_notice(cfg, cost_sources), result.journal_warning) if n]
    if result.sizing is not None:
        notes += list(result.sizing.warnings)
    # misiunea 37 (E4): înainte doar în jurnal; un CSV care nu se poate folosi e deja în avertismente (misiunea 38, r3)
    notes += [n] if (n := stale_update_note(manager, item.symbol, preloaded)) else []
    if result.replay is not None and not result.replay.ok and result.replay.message:
        notes.append(t("services.analyze_item.rejucare_istorica", message=result.replay.message))
    analysis = ItemAnalysis(item, result, summary, notes, display_summary=display_summary(result, focus),
                            fingerprint=fingerprint)
    run_params = {**params.to_dict(), "instrument": {"kind": cfg.kind, **config_to_section(cfg)}}
    try:
        analysis.run = store.record_run(item.id, *run_files(result), summary, run_params)
    except StoreError as exc:
        analysis.store_warning = t("services.analyze_item.analiza_nu_a", exc=exc)
    return analysis


ProgressFn = Callable[[int, int, WatchItem], None]


def analyze_many(
    store: Store,
    items: Sequence[WatchItem],
    manager: DataManager,
    paths: AppPaths,
    params: AnalysisParams,
    configs: Mapping[str, InstrumentConfig],
    progress: ProgressFn | None = None,
    overrides: Mapping[int, Mapping[str, Any]] | None = None,
    sim_progress: Callable[[float, str], None] | None = None,
) -> list[ItemAnalysis | ItemFailure]:
    """Analizează pe rând; un element care eșuează (date lipsă, niveluri imposibile etc.) nu le oprește pe celelalte.
    ``overrides`` = valorile din pagina „Analiză”, pe id-ul elementului."""
    out: list[ItemAnalysis | ItemFailure] = []
    manager.forget_failures()  # misiunea 37 (E3): un clic = o încercare nouă, apoi o singură cerere pe simbol în lot
    for k, item in enumerate(items, start=1):
        if progress:
            progress(k, len(items), item)
        try:
            out.append(analyze_item(store, item, manager, paths, params, configs.get(item.instrument_kind),
                                    configs.get("shares"), (overrides or {}).get(item.id), sim_progress, retry=False))
        except (DataManagerError, RiskEngineError, SimulationError, ValueError) as exc:
            logger.warning(t("services.analyze_many.analiza_elementului_s"), item.symbol, type(exc).__name__, exc)
            out.append(ItemFailure(item, friendly(exc).text()))
        except Exception as exc:  # noqa: BLE001 - un element nu trebuie să oprească restul
            logger.exception(t("services.analyze_many.analiza_elementului_s_2"), item.symbol)
            out.append(ItemFailure(item, friendly(exc).text()))
    return out


# --------------------------------------------------------------------------- #
# Comparare (aceeași logică ca scan.py)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CompareResult:
    rows: list[tuple[WatchItem, ScanRow]]
    skipped: list[tuple[WatchItem, str]]
    focus: str
    #: Deriva și metoda nivelurilor comparării: eticheta și explicația coloanei P(țintă înainte de stop), ca în
    #: analiză (misiunea 19).
    drift_mode: str = "zero"
    levels_mode: str = "intraday"
    #: Misiunea 41 (F1): limba rezultatului (coloana „Note” și „Sărite” sunt compuse la rulare).
    lang: str = field(default_factory=lambda: i18n.current())


def other_language(result: object) -> str | None:
    """Misiunea 41 (F1): limba rezultatului dacă diferă de cea a paginii (``None`` = aceeași, sau necunoscută)."""
    lang = getattr(result, "lang", None)
    return lang if lang and lang != i18n.current() else None


@dataclass(frozen=True)
class TypedValues:
    """Valorile scrise în pagina „Analiză” pentru un element, fără cheile speciale (misiunea 37, E7: aceleași la analiză
    și la „Comparare”).

    Attributes:
        overrides: Câmpurile de cost (``spread_pct``, ``financing_daily_rate``, ``commission_fixed_eur``).
        origins: Sursa fiecărui câmp.
        quote: Cotația bid/ask (prețul de start la piață).
        entry_mode: Modul de intrare efectiv (al paginii, altfel al elementului).
        notional, allocation: Expunerea / alocarea (``None`` cu stop: nu înlocuiesc dimensionarea după risc).
        fx_rate: Cursul valutar scris.
        shares_spread, shares_origin: Spread-ul acțiunii reale (la CFD) și sursa lui.
    """

    overrides: dict[str, Any]
    origins: dict[str, str]
    quote: Quote | None
    entry_mode: str | None
    notional: float | None
    allocation: float | None
    fx_rate: float | None
    shares_spread: float | None
    shares_origin: str

    @property
    def any(self) -> bool:
        """S-a scris ceva care schimbă cifrele (modul de intrare se vede deja în listă)."""
        return bool(self.overrides or self.quote or self.notional or self.allocation or self.fx_rate
                    or self.shares_spread is not None)


def typed_values(item: WatchItem, overrides: Mapping[str, Any] | None) -> TypedValues:
    """Desparte valorile scrise pentru ``item`` de cheile speciale (:data:`ORIGINS_KEY`, :data:`QUOTE_KEY` …)."""
    values = dict(overrides or {})
    origins = dict(values.pop(ORIGINS_KEY, None) or {})
    raw_quote = values.pop(QUOTE_KEY, None)
    page_mode = values.pop(MODE_KEY, None)
    # misiunea 29: modul păstrat pe element; fără intrare e mereu „la piață” (un mod rămas din sesiune după ștergerea
    # intrării oprea analiza), ca amprenta și alegerea din pagină (misiunea 37, r5)
    entry_mode = "market" if item.entry is None else page_mode or item.entry_mode
    notional = values.pop(NOTIONAL_KEY, None)
    allocation = values.pop(ALLOCATION_KEY, None)
    if item.stop is not None:  # misiunea 35 (C2): în aplicație expunerea se scrie doar fără stop; o valoare rămasă
        notional = allocation = None  # în sesiune după adăugarea unui stop nu înlocuiește dimensionarea după risc
    manual_fx = values.pop(FX_RATE_KEY, None)
    shares_spread = values.pop(SHARES_SPREAD_KEY, None)
    return TypedValues(values, origins, Quote(*raw_quote) if raw_quote else None, entry_mode, notional, allocation,
                       manual_fx, shares_spread, origins.get(SHARES_SPREAD_KEY, t("services.analysis_page")))


def compare_items(
    items: Sequence[WatchItem],
    manager: DataManager,
    params: AnalysisParams,
    configs: Mapping[str, InstrumentConfig],
    sort_key: str = "prob_loss",
    descending: bool | None = None,
    paths: AppPaths | None = None,
    overrides: Mapping[int, Mapping[str, Any]] | None = None,
) -> CompareResult:
    """Fiecare element trece prin :func:`scan.analyze_scan_item` cu instrumentul tipului său; apoi sortare.

    Cu un broker în ``params`` (și ``paths``), costurile fiecărui element vin din profilul lui (ca în analiză).
    ``overrides`` = valorile scrise în „Analiză”, pe id-ul elementului: se aplică și aici (misiunea 37, E7), iar
    metoda nivelurilor e cea din Setări.

    Raises:
        BrokerError: profilul brokerului lipsește sau e invalid.

    Un element care n-ar încăpea în memorie ajunge la „Sărite”, cu cât ar trebui, cât e liber și ce să schimbi în
    Setări (misiunea 19: verificat ÎNAINTEA simulării lui; înainte motivul recomanda „rapid”, pe care „Comparare”
    nu-l folosește). Celelalte elemente se compară în continuare.
    """
    horizons = parse_horizons(params.horizons)
    focus = params.focus if params.focus in horizons else list(horizons)[-1]
    by_marker: dict[str, WatchItem] = {}
    rows: list[ScanRow] = []
    skipped: list[tuple[WatchItem, str]] = []
    paths = paths or AppPaths()
    profile = load_broker(params.broker, paths.brokers_dir) if params.broker else None
    manager.forget_failures()  # misiunea 37 (E3): o comparație cerută = încercări noi (perechile valutare o dată)
    for item in items:
        cfg = configs.get(item.instrument_kind, InstrumentConfig(item.instrument_kind))
        # misiunea 35 (A4): aceleași costuri ca „Analiză” — profilul (răspunsul la plafonul de rulaj), pragurile de
        # marjă generice; (C1) aceeași dimensionare — capitalul, riscul și plafonul din Setări
        typed = typed_values(item, (overrides or {}).get(item.id))
        try:
            manual, origin = broker_overrides(cfg, params, paths, typed.overrides, typed.origins, profile) \
                if profile is not None else ({}, {})
            if profile is None and typed.overrides:
                cfg = replace(cfg, **typed.overrides)
        except (BrokerError, ValueError, TypeError) as exc:
            skipped.append((item, str(exc)))
            continue
        settings = ScanSettings(
            horizons=horizons, focus=focus, n_paths=params.n_paths, models=tuple(params.models),
            calibration_years=params.calibration_years, drift_mode=params.drift_mode,
            risk_free_rate=params.risk_free_rate, confidence=params.confidence, seed=params.seed,
            instrument=cfg, broker=profile, broker_overrides=manual, broker_override_origin=origin,
            broker_max_age_days=params.broker_max_age_days, capital=params.capital,
            risk_fraction=params.risk_fraction, max_position_fraction=params.max_position,
            broker_generic=params.margin_generic(),
            quote_currency=lambda s: currency.manual_currency(s, paths.data_dir),  # misiunea 36 (E9)
            levels_mode=params.levels_mode,  # misiunea 37 (E7): metoda din Setări, ca „Analiză”
        )
        marker = f"#{item.id}"
        try:
            check_memory(build_configs(periods_per_year=periods_per_year_for(item.symbol), horizons=horizons,
                                       n_paths=params.n_paths, models=tuple(params.models))[0])
        except MemoryLimitError as exc:
            skipped.append((item, memory_error(exc, t("services.compare_items.memory_choice",
                                                      paths=params.n_paths)).text()))
            continue
        scan_item = ScanItem(marker, item.symbol, to_yahoo_symbol(item.symbol), (item.symbol,), item.target, item.stop,
                             entry=item.entry, entry_mode=typed.entry_mode,  # misiunea 35 (A5)
                             quote=typed.quote, notional=typed.notional, allocation=typed.allocation,
                             fx_rate=typed.fx_rate, shares_spread=typed.shares_spread,
                             shares_spread_origin=typed.shares_origin)
        res = analyze_scan_item(scan_item, manager, settings)
        if isinstance(res, Skipped):
            skipped.append((item, res.reason))
        else:
            if typed.any:  # valorile scrise pentru element nu se văd în tabel: o notă pe rând
                res = replace(res, notes=(*res.notes, t("services.compare_items.typed_values")))
            rows.append(res)
            by_marker[marker] = item
    if sort_key == "price":  # ordinea coloanei afișate (unitatea utilizatorului; misiunea 38, r3)
        rows_of = {r.original: r for r in rows}
        shown = [replace(r, price=r.price * r.price_scale) for r in rows]
        ordered = [rows_of[r.original] for r in sort_rows(shown, sort_key, descending)]
    else:
        ordered = sort_rows(rows, sort_key, descending)
    return CompareResult([(by_marker[r.original], r) for r in ordered], skipped, focus, params.drift_mode,
                         params.levels_mode)


def compare_frame(result: CompareResult) -> pd.DataFrame:
    """Tabelul comparării, cu procente ca numere (0–100) ca sortarea pe coloane să rămână numerică."""
    records = []
    for item, r in result.rows:
        rec = {
            t("col.symbol"): r.symbol, t("col.type"): instrument.kind_label(item.instrument_kind),
            t("col.status"): status_labels().get(item.status, item.status),
            t("col.last_price"): r.price * r.price_scale,  # ca „Listă” și „Analiză” (misiunea 38, r2)
            # misiunea 41 (F8): moneda rezolvată de aceeași analiză (manual > rândul brokerului > sursă > sufix), cu
            # unitatea prețului (GBp fără scara 0,01, GBP cu ea)
            t("col.currency"): getattr(r, "price_unit", None),
            t("col.vol_annual_pct"): _pct_num(r.vol_annual), t("col.max_dd_pct"): _pct_num(r.mdd_window),
            "P5 %": _pct_num(r.p5), t("col.median_pct"): _pct_num(r.median), "P95 %": _pct_num(r.p95),
            t("col.prob_loss_pct"): _pct_num(r.prob_loss), "CVaR %": _pct_num(r.cvar), "MDD P5 %": _pct_num(r.mdd_p5),
            t("col.p5_spread_pp"): None if r.p5_model_spread is None else round(r.p5_model_spread * 100, 2),
            t("col.target_first_pct"): _pct_num(r.prob_target_first),
            t("col.net_median_pct"): _pct_num(r.net_median), t("col.net_prob_loss_pct"): _pct_num(r.net_prob_loss),
            t("col.closeout_pct"): _pct_num(r.prob_closeout),
            t("col.notes"): "; ".join(r.notes),
        }
        records.append(rec)
    frame = pd.DataFrame(records)
    if frame.empty:
        return frame
    return frame.dropna(axis=1, how="all")  # coloanele fără valori (ex. fără niveluri / fără CFD) dispar


# --------------------------------------------------------------------------- #
# Istoric și calibrare
# --------------------------------------------------------------------------- #
def history_columns() -> dict[str, str]:
    """Cifrele din istoric (HISTORY_COLUMNS): cheia din rezumat → coloana, în limba curentă."""
    return {
        "prob_loss": t("col.prob_loss_pct"), "prob_target_first": t("col.target_first_pct"), "mdd_p5": "MDD P5 %",
        "vol_annual": t("col.volatility_pct"), "break_even_pct": t("services.history_columns.break_even"),
        "net_median": t("col.net_median_pct"),
        "replay_target": t("col.replay_target_pct"),
    }


def history_frame(runs: Sequence[RunRecord]) -> pd.DataFrame:
    """Evoluția cifrelor cheie pe rulări (procente ca numere), cu raportul fiecărei rulări."""
    records = []
    for r in runs:
        rec: dict[str, Any] = {t("col.ran_at"): local_time(r.ran_at),
                               t("col.data_until"): date_text(r.summary.get("as_of")),
                               t("col.horizon"): r.summary.get("focus"), t("col.price"): r.summary.get("spot")}
        for key, col in history_columns().items():
            rec[col] = _pct_num(r.summary.get(key))
        rec[t("col.report")] = r.report_path or ""
        records.append(rec)
    return pd.DataFrame(records)


def manager_for_paths(paths: AppPaths) -> Callable[[str], DataManager]:
    managers: dict[str, DataManager] = {}

    def get(interval: str) -> DataManager:
        if interval not in managers:
            managers[interval] = build_data_manager(paths.cache_dir, interval, paths.csv_dir)
        return managers[interval]

    return get


def evaluate_journal(paths: AppPaths, source: str = "real", min_n: int = MIN_N,
                     manager_for: Callable[[str], DataManager] | None = None) -> EvaluationReport | None:
    """Evaluarea jurnalului (``real`` = analize, ``backtest``); ``None`` dacă jurnalul nu există încă.

    Raises:
        JournalError: jurnalul există dar nu poate fi citit.
    """
    if not paths.journal_db.is_file():
        return None
    labels = {"real": t("services.evaluate_journal.analize_reale"),
              "backtest": t("services.evaluate_journal.backtest_walk_forward"),
              "all": t("services.evaluate_journal.toate_sursele")}
    return evaluate(paths.journal_db, manager_for or manager_for_paths(paths), min_n=min_n,
                    filt=AnalysisFilter.for_label(source), source_label=labels[source])


def compare_journal_drifts(paths: AppPaths, min_n: int = MIN_N,
                           manager_for: Callable[[str], DataManager] | None = None) -> DriftComparison | None:
    """Compararea derivelor pe backtesturile din jurnal (ca ``backtest.py --compare-drifts``); ``None`` fără jurnal.

    Raises:
        JournalError: jurnalul există dar nu poate fi citit.
    """
    if not paths.journal_db.is_file():
        return None
    return compare_drifts(paths.journal_db, manager_for or manager_for_paths(paths), min_n=min_n)


def category_label(key: str) -> str:
    if key == ALL:
        return t("services.category_label.toate_categoriile")
    return backtest_universe.CATEGORY_LABELS.get(key, key)


def drift_frame(comp: DriftComparison, drift: str | None, category: str, horizon: str) -> pd.DataFrame:
    """Tabelul unei selecții (derivă sau toate derivele × categorie × orizont), pe model și „toate modelele”.

    Celulele insuficiente au cifrele goale și „Stare” = insuficient (prea puține puncte independente).
    """
    models = [m for m in MODEL_ORDER if any(c.model == m for c in comp.cells)] + [ALL]
    rows = []
    for d in ([drift] if drift else comp.drifts):
        for m in models:
            c = comp.cell(d, category, m, horizon)
            if c is None:
                continue
            ok = not c.insufficient
            rows.append({
                t("col.drift"): drift_label(d),
                "Model": t("services.drift_frame.toate_modelele") if m == ALL else simulation.MODEL_LABELS.get(m, m),
                "n": c.n, t("col.n_eff"): c.n_eff,
                "P5–P95 %": _pct_num(c.coverage_90) if ok else None,
                "P25–P75 %": _pct_num(c.coverage_50) if ok else None,
                t("col.mean_pit"): round(c.mean_pit, 2) if ok else None,
                t("col.above_p95_pct"): _pct_num(c.above_95) if ok else None,
                t("col.below_p5_pct"): _pct_num(c.below_5) if ok else None,
                t("col.loss_predicted_pct"): _pct_num(c.loss_predicted) if ok else None,
                t("col.loss_realized_pct"): _pct_num(c.loss_realized) if ok else None,
                t("col.median_error_pp"): round(c.median_error * 100, 1) if ok else None,
                t("col.status"): "ok" if ok else t("services.drift_frame.insufficient"),
            })
    return pd.DataFrame(rows)


def existing_reports(paths: AppPaths, patterns: Sequence[str] = ("backtest_*.html", "journal_eval*.html",
                                                                  "journal_derive_*.html")) -> list[Path]:
    """Rapoartele de calibrare deja generate (cele mai noi primele)."""
    if not paths.reports_dir.is_dir():
        return []
    found = {p for pattern in patterns for p in paths.reports_dir.glob(pattern)}
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


# --------------------------------------------------------------------------- #
# Acțiuni locale
# --------------------------------------------------------------------------- #
def copy_to_clipboard(text: str) -> tuple[bool, str | None]:
    """Copiază în clipboard; la eșec întoarce ``(False, motiv)`` (interfața arată atunci textul pentru copiere)."""
    if clipboard_off():  # misiunea 39 (E2): QUANT_RISK_CLIPBOARD=off
        return False, t("services.copy_to_clipboard.off")
    try:
        pyperclip.copy(text)
        return True, None
    except (pyperclip.PyperclipException, OSError) as exc:
        return False, str(exc)


def open_in_browser(path: Path) -> bool:
    """Deschide un fișier local în browserul implicit (aplicația rulează pe același calculator)."""
    if not path.is_file():
        return False
    return bool(webbrowser.open(path.resolve().as_uri()))


def kind_hints() -> dict:
    """Ce înseamnă fiecare tip, în antetul analizei (în limba curentă)."""
    return {
        'cfd': t("services.kind_hints.cfd"),
        'shares': t("services.kind_hints.shares"),
        'etf': t("services.kind_hints.etf"),
    }


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "DISCLAIMER": disclaimer.not_advice,
    "LIST_COLUMNS": list_columns,
    "EDITABLE_LIST_COLUMNS": editable_list_columns,
    "HISTORY_COLUMNS": history_columns,
    "ONBOARDING_STEPS": onboarding_steps,
    "SPEED_LABELS": speed_labels,
    "TOML_HEADER": "services.toml_header",
    "PRECISE_HINT": "services.precise_hint",
    "KIND_HINTS": kind_hints,
    # KIND_HELP: Indiciul de lângă selectoarele de tip
    "KIND_HELP": "services.kind_help",
    # ANALYSIS_PAGE: Proveniența valorilor scrise în câmpurile paginii „Analiză” (doar pentru acea analiză, nu se salve
    "ANALYSIS_PAGE": "services.analysis_page",
    # FLOOR_FIELD_LABEL: Eticheta câmpului când profilul dă doar minimul brokerului (markup-ul inclus în spread)
    "FLOOR_FIELD_LABEL": "services.floor_field_label",
})


__all__ = ["add_item", "AnalysisParams", "analyze_item", "analyze_many", "apply_list_edits", "AppPaths",
           "available_brokers", "broker_overrides", "BrokerError", "cached_quote", "CachedQuote", "compare_frame",
           "compare_items", "CompareResult", "copy_to_clipboard", "cost_notice", "cost_source_frame",
           "distance_to_levels", "evaluate_journal", "existing_reports", "grid_frame", "history_frame",
           "instrument_toml_text", "ItemAnalysis", "ItemFailure", "JournalError", "kind_hints", "list_frame",
           "load_instrument_configs", "load_params", "local_time", "open_in_browser", "parse_symbol", "resolve_costs",
           "save_instrument_configs", "save_params", "shares_spread_default", "SHARES_SPREAD_KEY", "spread_default",
           "spread_field_origin", "spread_override", "SpreadDefault", "summarize_result"]
