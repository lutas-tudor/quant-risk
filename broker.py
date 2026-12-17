"""broker.py — profile de broker în fișiere: costurile și specificațiile instrumentelor vin din date, nu din cod.

Un broker = un director ``brokers/<nume>/`` cu:

* ``profile.toml`` — regulile generale: moneda contului, comisionul pe tip de instrument (procent, minim, plafon lunar de
  rulaj și tariful de peste plafon), taxa de conversie valutară, levierul pe tip, nivelul de închidere forțată,
  convenția swap (zile calendaristice / lucrătoare, zi cu swap triplu), taxele locale pe țară sau sufix de simbol,
  valorile implicite pe tip și documentele-sursă (``valid_from``, ``valid_until``, ``retrieved_at``, ``source``);
* ``instruments.csv`` — un rând per instrument (:data:`INSTRUMENT_COLUMNS`): monedă, pas de cantitate, valoare minimă,
  spread minim cunoscut, spread-uri date de utilizator, swap zilnic long/short, taxa de conversie, program, vânzare în
  lipsă, „close only” (doar închiderea pozițiilor existente: avertisment mare, primul), scara prețului. Coloanele
  opționale lipsă (ex. ``close_only`` într-un tabel mai vechi) sunt tratate ca necunoscute.

Toate procentele din fișiere sunt FRACȚII (0.001 = 0,1%; swap −0.0001234 = −0,01234% pe zi), ca în restul
programului; semnul swap-ului e cel din documentele brokerului (negativ = cost). Valorile absurde (de exemplu procente
scrise ca 0.10 în loc de 0.001) sunt respinse cu un mesaj care spune rândul și coloana.

:func:`resolve_instrument_config` produce ``instrument.InstrumentConfig`` (aceeași execuție ca până acum), cu
precedența: valoare manuală (linia de comandă, ``instrument.toml``, aplicație) > rândul din ``instruments.csv`` >
valorile implicite ale profilului > valorile generice ale programului. Fiecare câmp își păstrează proveniența pentru
raport, prompt și aplicație. Spread-ul NU este inventat: fără o valoare dată de utilizator se folosește minimul
cunoscut (``spread_floor_pct``, de ex. markup-ul inclus în spread) și se spune explicit că e un minim, nu o estimare.

Datele de cost se schimbă: fiecare document are o dată, iar datele mai vechi de :data:`DEFAULT_MAX_AGE_DAYS` zile (sau
expirate, sau un instrument lipsă din tabel) produc avertismente. Nimic de aici nu este o recomandare.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import datetime as dt
import logging
import math
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, ContextManager, Iterable, Iterator, Mapping, Sequence

from currency import detect_currency, mismatch_warning, resolve_currency
from data_manager import XTB_TO_YAHOO_SUFFIX, to_yahoo_symbol
from instrument import (
    DEFAULT_CLOSEOUT, DEFAULT_KIND, DEFAULT_LEVERAGE, FX_FEE_BASES, INSTRUMENT_KINDS, SWAP_DAYS_PER_YEAR,
    InstrumentConfig, TaxCharge, manual_values_from_args, not_configured)
import clock
import instrument
import i18n
import symbol_links
from i18n import concat, lazy_texts, num, t

DEFAULT_BROKERS_DIR = Path("brokers")
DEFAULT_MAX_AGE_DAYS = 90
PROFILE_FILE = "profile.toml"
INSTRUMENTS_FILE = "instruments.csv"
#: Valori confirmate de utilizator în platforma brokerului, care NU apar în documente (ex. levierul, nivelul de
#: închidere forțată). Fișier separat de ``profile.toml``: importatorii regenerează profilul, confirmările rămân.
PLATFORM_FILE = "platform.toml"
#: Semnul unui profil primit de la altcineva (``wizard.import_profile_archive``): tabelele nu sunt ale tale, iar
#: valorile din cont (levier, praguri de marjă) trebuie confirmate din nou.
RECEIVED_FILE = "received.json"

logger = logging.getLogger(__name__)

#: Etichetele brokerului pentru termenii programului (misiunea 8.1; româna din misiunea 17): ``[labels.<limbă>]`` în
#: ``platform.toml`` (văzute în platformă; au prioritate), în ``profile.toml`` (din documente) sau în fișierul livrat
#: cu programul ``brokers/adapters/<broker>/labels.toml`` (:data:`ADAPTERS_DIR`; prioritatea cea mai mică), cu ``source``.
LABEL_LANGS: tuple[str, ...] = ("ro", "en")
#: Etichetele livrate cu programul, per broker (misiunea 17, A13-43): un câmp gol = eticheta nu e cunoscută.
ADAPTERS_DIR = Path(__file__).resolve().parent / "brokers" / "adapters"
#: Misiunea 20: presetul livrat al unui broker (``<adapters>/<nume>/preset_ro/``: ``profile.toml``, ``instruments.csv``,
#: ``preset.toml``) = stratul de bază al profilului. Peste el, în ordine: importul utilizatorului (``brokers/<nume>/``),
#: confirmările din cont (``platform.toml``) și valorile introduse manual (vezi :func:`load_broker`).
PRESET_DIRNAME = "preset_ro"
#: Misiunea 30 (B6): pragurile de marjă ale brokerului văzute de un utilizator în platformă (nu în documente), lângă
#: preset; sub confirmările din contul utilizatorului (``platform.toml``), peste valorile generice ale programului.
MARGIN_LEVELS_FILE = "margin_levels.toml"
PRESET_FILE = "preset.toml"
#: ``QUANT_RISK_PRESETS=off`` = fără preset (comportamentul de dinainte de misiunea 20).
PRESET_ENV = "QUANT_RISK_PRESETS"
ADAPTER_LABELS_FILE = "labels.toml"
#: Cheia etichetei → termenul generic din șabloanele engleze pe care îl înlocuiește (expresie regulată; date:
#: formularea catalogului ``locales/en.json``, vezi glosarul). „margin levels” (pragurile) NU e „margin level”.
LABEL_TERMS: dict[str, str] = {
    "margin_call": r"\bmargin[- ]call warnings?\b|\bmargin warnings?\b",  # misiunea 17 (A13-43): și „margin warning”
    "stop_out": r"\bforced close-outs?\b",
    "margin_level": r"\bmargin level\b",
    "real_shares": r"\breal shares?\b",  # și la singular („a real share”)
}
#: Aceiași termeni în șabloanele românești (formele articulate / de plural; eticheta brokerului le înlocuiește întregi).
# i18n: date — expresii care citesc formularea catalogului ``locales/ro.json`` (ca LABEL_TERMS pentru engleză)
LABEL_TERMS_RO: dict[str, str] = {
    "margin_call": r"\bavertiz[a-zăâîșț]* de marjă\b",
    "stop_out": r"\bînchider[a-zăâîșț]* forțat[a-zăâîșț]*",
    "margin_level": r"\bnivel(?:ul)? marjei\b|\bnivel(?:ul)? de marjă\b",
    "real_shares": r"\bacțiun[a-zăâîșț]* reale\b",
}
LABEL_TERMS_BY_LANG: dict[str, dict[str, str]] = {"en": LABEL_TERMS, "ro": LABEL_TERMS_RO}
LABEL_MAX = 40

#: Proveniența unui câmp rezolvat, în ordinea precedenței („minim” = minimul publicat de broker, folosit în lipsa
#: unei valori reale: o estimare optimistă, nu valoarea efectivă).
ORIGINS: tuple[str, ...] = ("manual", "csv", "minim", "derivat", "derivat_cfd", "platforma", "xstation", "profil",
                            "implicit", "generic")
#: Misiunea 29 (E2): pragurile de marjă generice ale aplicației (originea ``generic`` = „implicit generic — verifică
#: la broker”): avertizarea la equity = 100% din marjă, închiderea forțată la 50% (= ``DEFAULT_CLOSEOUT``).
#: Configurabile în Setări → Avansat; folosite doar când nici contul confirmat, nici profilul nu le dau.
GENERIC_MARGIN_WARNING = 1.0
GENERIC_MARGIN_CLOSEOUT = DEFAULT_CLOSEOUT

#: Coloanele ``instruments.csv``: obligatorii, apoi opționale (ordinea în care le scriu importatorii).
REQUIRED_COLUMNS: tuple[str, ...] = ("symbol", "kind", "currency")
OPTIONAL_COLUMNS: tuple[str, ...] = (
    "description", "category", "lot_size", "min_trade_value", "spread_floor_pct", "spread_entry_pct",
    "spread_exit_pct", "spread_stress_pct", "swap_long_daily_pct", "swap_short_daily_pct", "fx_fee_pct", "hours",
    "shortable", "close_only", "price_scale", "margin_pct", "leverage", "source", "valid_from", "retrieved_at", "notes",
)
INSTRUMENT_COLUMNS: tuple[str, ...] = REQUIRED_COLUMNS + OPTIONAL_COLUMNS
#: Misiunea 21: marja cerută de broker pentru instrument (fracție din valoarea poziției, ex. 0.2 = 20%) și levierul
#: tipărit lângă ea („1:20” → 20; gol unde documentul dă doar procentul). Doar la CFD.
MARGIN_FIELDS: tuple[str, ...] = ("margin_pct", "leverage")
#: Cheia documentului tabelului de marje (``[[documents]] key``) în preset.
MARGINS_DOCUMENT = "margins"

#: Limitele de plauzibilitate (fracții); peste ele valoarea e aproape sigur în procente sau greșită.
SPREAD_MAX = 0.2
SWAP_DAILY_MAX = 0.01
FX_FEE_MAX = 0.05
WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SWAP_CONVENTIONS: tuple[str, ...] = ("calendar", "business")
TRUE_WORDS = {"1", "true", "da", "yes", "y", "t", "x"}
FALSE_WORDS = {"0", "false", "nu", "no", "n", "f", ""}

#: Țara din sufixul Yahoo (inversul ``data_manager.XTB_TO_YAHOO_SUFFIX``: sufixele XTB sunt coduri de țară).
COUNTRY_BY_YAHOO_SUFFIX: dict[str, str] = {suffix: country for country, suffix in XTB_TO_YAHOO_SUFFIX.items() if suffix}


class BrokerError(ValueError):
    """Profil sau tabel invalid; ``problems`` = toate problemele găsite (mesaje pentru utilizator)."""

    def __init__(self, where: str, problems: Sequence[str]) -> None:
        self.where = where
        self.problems = list(problems)
        shown = self.problems[:20]
        more = t("broker.init.si_inca", p1=len(self.problems) - 20) if len(self.problems) > 20 else ""
        super().__init__(f"{where}:\n  " + "\n  ".join(shown) + more)


# --------------------------------------------------------------------------- #
# Structuri
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SourceDocument:
    """Un document al brokerului din care vin date (tabel de comisioane, de swap-uri, de specificații)."""

    key: str
    title: str = ""
    valid_from: dt.date | None = None
    valid_until: dt.date | None = None
    retrieved_at: dt.date | None = None
    source: str = ""
    #: Misiunea 20 (presetul livrat): adresa documentului (goală dacă nu e cunoscută), entitatea brokerului, categoria
    #: de client și data la care valorile au fost retranscrise din document.
    source_url: str = ""
    entity: str = ""
    client_category: str = ""
    extracted_on: dt.date | None = None
    #: Stratul din care vine documentul într-un profil cu preset: ``preset`` (livrat) / ``import`` (al utilizatorului);
    #: gol = profil fără preset (ca înainte).
    layer: str = ""

    @property
    def reference_date(self) -> dt.date | None:
        """Data după care se judecă vechimea: când au fost luate datele, altfel de când sunt în vigoare."""
        return self.retrieved_at or self.valid_from

    def describe(self) -> str:
        parts = [self.title or self.key]
        if self.valid_from:
            parts.append(t("broker.describe.in_vigoare_din", valid_from=self.valid_from))
        if self.valid_until:
            parts.append(t("broker.describe.pana_la", valid_until=self.valid_until))
        if self.retrieved_at:
            parts.append(t("broker.describe.preluat_la", retrieved_at=self.retrieved_at))
        return i18n.join(", ", parts)


#: Starea unei rate de reținere pe dividend: din documentele brokerului / dintr-o sursă oficială, dar neconfirmată
#: la broker / necunoscută (0).
WITHHOLDING_STATUSES = ("documentat", "presupus", "neconfirmat")


@dataclass(frozen=True)
class WithholdingRate:
    """Reținerea pe dividend pe o piață (fracție din dividendul brut), cu starea și sursa ei."""

    rate: float
    status: str
    source: str

    def text(self) -> str:
        """„15% — presupus (sursa: …)” (starea în limba curentă)."""
        return t("broker.withholding_text", rate=num(self.rate * 100, "g"), status=withholding_status_label(self.status),
                 source=self.source)


def withholding_status_label(status: str) -> str:
    """Starea unei rate de reținere (``documentat`` / ``presupus`` / ``neconfirmat``, din fișiere), în limba curentă."""
    return t(f"broker.withholding_status.{status}") if status in WITHHOLDING_STATUSES else status


@dataclass(frozen=True)
class MarginLevels:
    """Pragurile de marjă ale brokerului (``margin_levels.toml`` din preset): restricția la deschidere (informativă:
    analiza are o singură poziție), Margin Call (avertizarea, doar P(avertizare de marjă)) și Stop Out (închiderea
    forțată din simulare). O observație datată a unui utilizator în platformă, nu un document al brokerului."""

    source: str
    date: dt.date
    open_restriction_level: float | None = None
    margin_call_level: float | None = None
    stop_out_level: float | None = None

    def describe(self) -> str:
        return f"{MARGIN_LEVELS_FILE} — {self.source}"


def parse_margin_levels(data: Mapping[str, Any]) -> tuple[MarginLevels | None, list[str]]:
    """``[margin_levels]``: sursa, data, pragurile (fracții din marjă, în ordine descrescătoare)."""
    p = _Problems()
    sec = data.get("margin_levels")
    where = f"{MARGIN_LEVELS_FILE} [margin_levels]"
    if not isinstance(sec, Mapping):
        return None, [f"{where}: missing"]
    _check_keys(sec, ("source", "date", "open_restriction_level", "margin_call_level", "stop_out_level"), where, p)
    source = str(sec.get("source") or "").strip()
    if not source:
        p.add(t("broker.parse_platform.source_spune_unde", where=where))
    date = _as_date(sec.get("date"), f"{where} date", p)
    levels = [_as_float(sec.get(k), f"{where} {k}", p, 0.0001, 10.0, t("broker.parse_platform.fractie_din_marja_2"))
              for k in ("open_restriction_level", "margin_call_level", "stop_out_level")]
    given = [x for x in levels if x is not None]
    if given != sorted(given, reverse=True) or len(set(given)) != len(given):
        p.add(f"{where}: open_restriction_level > margin_call_level > stop_out_level")
    if p.items or date is None:
        return None, p.items
    return MarginLevels(source, date, *levels), []


@dataclass(frozen=True)
class PlatformConfirmation:
    """Valori văzute de utilizator în platforma brokerului (``platform.toml``, secțiunea ``[confirmed]``): o
    observație datată, nu un document al brokerului. Au același loc în precedență ca profilul (manual > tabel >
    minim > profil/platformă > implicit)."""

    source: str
    date: dt.date
    leverage_cfd: float | None = None
    margin_closeout_level: float | None = None
    margin_warning_level: float | None = None  # platforma avertizează la acest nivel equity / marjă (informativ)
    notes: str = ""
    #: Reținerea la sursă pe dividende la ACȚIUNI REALE, pe țara emitentului (``[dividend_withholding_shares]``):
    #: ratele care NU sunt în documentele brokerului, cu starea (presupus / neconfirmat …) și sursa lor.
    dividend_withholding_shares: Mapping[str, WithholdingRate] = field(default_factory=dict)

    def describe(self) -> str:
        return concat(PLATFORM_FILE + " — ", source_text(self.source), ", ", i18n.date(self.date))  # misiunea 41 (F2)


@dataclass(frozen=True)
class CommissionRule:
    """Comisionul unui tip de instrument (sume în moneda contului)."""

    pct: float | None = None
    min: float | None = None
    fixed: float | None = None
    monthly_free_turnover: float | None = None
    pct_above: float | None = None
    min_above: float | None = None
    document: str | None = None

    def config_fields(self) -> dict[str, Any]:
        out = {"commission_pct": self.pct, "commission_min_eur": self.min, "commission_fixed_eur": self.fixed,
               "commission_threshold_eur": self.monthly_free_turnover, "commission_pct_above": self.pct_above,
               "commission_min_above_eur": self.min_above}
        return {k: v for k, v in out.items() if v is not None}

    def describe(self) -> str:
        base = t("broker.describe.minim", p1=(self.pct or 0) * 100, p2=self.min or 0)
        if self.fixed is not None:
            base += t("broker.describe.fix", fixed=self.fixed)
        if self.monthly_free_turnover is not None:
            base += (t("broker.describe.pana_la_rulaj", monthly_free_turnover=self.monthly_free_turnover,
                       p1=(self.pct_above or 0) * 100, p2=self.min_above or 0))
        return base


@dataclass(frozen=True)
class FxFeeRule:
    pct: float
    on: str
    document: str | None = None


@dataclass(frozen=True)
class TaxRule:
    """O taxă locală: pe ce simboluri (țară sau sufix), ce tipuri, la cumpărare/vânzare, cât și de când."""

    name: str
    side: str
    kinds: tuple[str, ...]
    countries: tuple[str, ...] = ()
    suffixes: tuple[str, ...] = ()
    pct: float = 0.0
    fixed: float = 0.0
    above: float | None = None
    tiers: tuple[tuple[float, float], ...] = ()
    condition: str = ""
    currency: str | None = None
    document: str | None = None
    valid_from: dt.date | None = None
    retrieved_at: dt.date | None = None
    source: str = ""
    list_based: bool = False  # se aplică doar emitenților de pe o listă (ex. FTT FR/ES/IT): „posibil aplicabilă”

    def warning(self, symbol: str) -> str | None:
        """Avertismentul pentru o taxă cu condiție pe care programul nu o poate verifica (``None`` fără condiție)."""
        if not self.condition:
            return None
        if self.list_based:
            return (t("broker.warning.e_posibil_aplicabila", name=self.name, symbol=symbol, condition=self.condition))
        return (t("broker.warning.a_fost_aplicata", name=self.name, symbol=symbol, condition=self.condition))

    def matches(self, symbol: str, kind: str) -> bool:
        if kind not in self.kinds:
            return False
        yahoo = to_yahoo_symbol(symbol)
        if self.suffixes and any(yahoo.upper().endswith(s.upper()) or symbol.upper().endswith(s.upper())
                                 for s in self.suffixes):
            return True
        return bool(self.countries) and country_of(symbol) in self.countries

    def charge(self) -> TaxCharge:
        return TaxCharge(self.name, self.side, self.pct, self.fixed, self.above, self.tiers, self.condition)


@dataclass(frozen=True)
class DividendRule:
    """Taxa reținută de broker din echivalentul dividendului (CFD long) pe o piață: × dividendul = suma scăzută din P&L
    la datele ex-dividend proiectate (``ExecutionPlan.dividend_events``, misiunea 5), uniform pe an fără ele
    (``ExecutionPlan.dividend_tax_rate``, misiunea 4); intră în EV și în pragul de echilibru.

    Se potrivește după tip, categorie (``acțiuni`` / ``etf``), monedă, țara bursei (din sufix) sau regiune
    (``europe`` = orice bursă europeană, adică orice țară cunoscută în afară de US). Dintre regulile potrivite câștigă
    cea mai specifică (cu monedă, apoi cu categorie, apoi cu țară).
    """

    name: str
    rate: float
    kinds: tuple[str, ...] = ("cfd",)
    categories: tuple[str, ...] = ()
    currencies: tuple[str, ...] = ()
    countries: tuple[str, ...] = ()
    region: str = ""
    document: str | None = None

    def matches(self, symbol: str, kind: str, category: str | None, currency: str | None) -> bool:
        if kind not in self.kinds:
            return False
        if self.categories and (category or "").strip().lower() not in self.categories:
            return False
        if self.currencies and (currency or "") not in self.currencies:
            return False
        country = country_of(symbol)
        if self.countries:
            return country in self.countries
        if self.region == "europe":
            return country is not None and country != "US"
        return True

    @property
    def specificity(self) -> tuple[int, int, int]:
        return (bool(self.currencies), bool(self.categories), bool(self.countries))


@dataclass(frozen=True)
class SharesDividendPolicy:
    """Ce spun documentele despre dividendele acțiunilor reale (reținerea la sursă); fără rate pe țară inventate —
    doar exemplele date în document."""

    note: str
    examples: Mapping[str, float] = field(default_factory=dict)
    document: str | None = None


@dataclass(frozen=True)
class InstrumentSpec:
    """Un rând din ``instruments.csv`` (fracții; swap cu semnul brokerului, negativ = cost)."""

    symbol: str
    kind: str
    currency: str
    description: str = ""
    category: str = ""
    lot_size: float | None = None
    min_trade_value: float | None = None
    spread_floor_pct: float | None = None
    spread_entry_pct: float | None = None
    spread_exit_pct: float | None = None
    spread_stress_pct: float | None = None
    swap_long_daily_pct: float | None = None
    swap_short_daily_pct: float | None = None
    fx_fee_pct: float | None = None
    hours: str = ""
    shortable: bool | None = None
    close_only: bool | None = None  # „close only” la broker: doar închiderea pozițiilor existente (XTB: asterisc)
    price_scale: float | None = None
    margin_pct: float | None = None  # misiunea 21: marja brokerului (fracție), din tabelul de marje
    leverage: float | None = None  # levierul tipărit lângă marjă (gol = 1 / margin_pct)
    source: str = ""
    valid_from: dt.date | None = None
    retrieved_at: dt.date | None = None
    notes: str = ""
    row: int = 0
    #: Profil cu preset (misiunea 20): ``preset`` = rândul vine doar din preset; ``import`` = din tabelul utilizatorului,
    #: cu celulele goale completate din preset (``preset_fields``); gol = profil fără preset.
    layer: str = ""
    preset_fields: tuple[str, ...] = ()

    @property
    def source_keys(self) -> list[str]:
        """Documentele rândului (coloana ``source``, mai multe separate prin „;”, ex. ``specs;swaps``)."""
        return [s.strip() for s in self.source.split(";") if s.strip()]

    @property
    def has_user_spread(self) -> bool:
        return any(v is not None for v in (self.spread_entry_pct, self.spread_exit_pct, self.spread_stress_pct))

    @property
    def table_leverage(self) -> float | None:
        """Levierul din tabelul de marje: cel tipărit („1:30” → 30, raportul ESMA exact; 3,33% e 1/30 rotunjit), altfel
        1 / marjă (nerotunjit: 30% → 3,333…); ``None`` fără marjă."""
        if self.leverage is not None:
            return self.leverage
        return 1.0 / self.margin_pct if self.margin_pct else None

    def to_row(self) -> dict[str, str]:
        out = {}
        for col in INSTRUMENT_COLUMNS:
            value = getattr(self, col)
            if value is None:
                out[col] = ""
            elif isinstance(value, bool):
                out[col] = "true" if value else "false"
            elif isinstance(value, dt.date):
                out[col] = value.isoformat()
            elif isinstance(value, float):
                out[col] = f"{value:.10g}"
            else:
                out[col] = str(value)
        return out


@dataclass(frozen=True)
class PresetInfo:
    """Manifestul presetului livrat (``preset.toml``): entitatea, datele documentelor, pragurile de vechime (din
    configurare, nu din cod) și ce lipsește (marjele)."""

    directory: Path
    entity: str = ""
    client_category: str = ""
    effective_from: dt.date | None = None  # cea mai nouă dată de intrare în vigoare dintre documente
    oldest_effective_from: dt.date | None = None
    extracted_on: dt.date | None = None
    note_after_days: int | None = None
    warn_after_days: int | None = None
    margins_status: str = ""
    #: Misiunea 21: câte instrumente au marjă din tabelul de marje, de când e în vigoare tabelul și starea celor
    #: neacoperite („lipsă – de completat din tabelul XTB de marje”); 0 = presetul nu are marje (ca în M20).
    margins_covered: int = 0
    margins_effective_from: dt.date | None = None
    margins_missing_status: str = ""

    @property
    def has_margins(self) -> bool:
        return self.margins_covered > 0

    def age_days(self, today: dt.date) -> int | None:
        return None if self.effective_from is None else (today - self.effective_from).days

    def age_level(self, today: dt.date) -> str | None:
        """``warn`` peste ``warn_after_days``, ``note`` peste ``note_after_days``, altfel ``None``."""
        days = self.age_days(today)
        if days is None:
            return None
        if self.warn_after_days is not None and days > self.warn_after_days:
            return "warn"
        if self.note_after_days is not None and days > self.note_after_days:
            return "note"
        return None


def preset_dir(name: str | None, adapters_dir: Path | str | None = None) -> Path | None:
    """Folderul presetului livrat pentru brokerul ``name`` (``<adapters>/<nume>/preset_ro/`` cu ``profile.toml``);
    ``None`` dacă nu există sau dacă ``QUANT_RISK_PRESETS=off``."""
    if not name or os.environ.get(PRESET_ENV, "").strip().lower() == "off":
        return None
    directory = Path(adapters_dir or ADAPTERS_DIR) / name / PRESET_DIRNAME
    return directory if (directory / PROFILE_FILE).is_file() else None


def preset_margin_levels(name: str | None, adapters_dir: Path | str | None = None) -> MarginLevels | None:
    """Pragurile de marjă ale brokerului din preset (``margin_levels.toml``, misiunea 30); ``None`` fără ele."""
    pdir = preset_dir(name, adapters_dir)
    if pdir is None or not (pdir / MARGIN_LEVELS_FILE).is_file():
        return None
    levels, problems = parse_margin_levels(_read_toml(pdir / MARGIN_LEVELS_FILE))
    return None if problems else levels


def preset_brokers(adapters_dir: Path | str | None = None) -> list[str]:
    """Brokerii care au un preset livrat (pot fi folosiți fără niciun import al utilizatorului)."""
    root = Path(adapters_dir or ADAPTERS_DIR)
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir() if d.is_dir() and preset_dir(d.name, root) is not None)


def load_preset_info(directory: Path) -> PresetInfo:
    """``preset.toml`` din folderul presetului (lipsă sau incomplet → câmpurile lipsă rămân goale)."""
    path = Path(directory) / PRESET_FILE
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    head, age = data.get("preset") or {}, data.get("age") or {}
    margins = data.get("margins") or {}

    def as_date(v: Any) -> dt.date | None:
        return v if isinstance(v, dt.date) else None

    covered = margins.get("covered")
    return PresetInfo(Path(directory), entity=str(head.get("entity", "")),
                      client_category=str(head.get("client_category", "")),
                      effective_from=as_date(head.get("effective_from")),
                      oldest_effective_from=as_date(head.get("oldest_effective_from")),
                      extracted_on=as_date(head.get("extracted_on")),
                      note_after_days=age.get("note_after_days"), warn_after_days=age.get("warn_after_days"),
                      margins_status=str(margins.get("status", "")),
                      margins_covered=covered if isinstance(covered, int) and not isinstance(covered, bool) else 0,
                      margins_effective_from=as_date(margins.get("effective_from")),
                      margins_missing_status=str(margins.get("missing_status", "")))


#: Listele de tabele din ``profile.toml`` care se îmbină pe element (cheia elementului).
_KEYED_ARRAYS = {"documents": "key", "taxes": "name", "dividend_tax": "name"}


def merge_profile_data(base: Mapping[str, Any], top: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """``top`` (importul utilizatorului) peste ``base`` (presetul), fără să șteargă ce ``top`` nu conține: tabelele
    cheie cu cheie (subtabelele, ex. ``[commission.shares]``, cu totul din stratul care le are), listele de tabele pe
    element (``[[documents]]`` după ``key``, ``[[taxes]]`` / ``[[dividend_tax]]`` după ``name``), restul înlocuit.
    Întoarce datele îmbinate și stratul fiecărei secțiuni / reguli (``import`` / ``preset``)."""
    out: dict[str, Any] = {}
    layers: dict[str, str] = {}
    for key in list(base) + [k for k in top if k not in base]:
        low, high = base.get(key), top.get(key)
        if key in _KEYED_ARRAYS and (isinstance(low, list) or isinstance(high, list)):
            ident = _KEYED_ARRAYS[key]
            items: dict[str, tuple[str, Any]] = {}
            for layer, values in (("preset", low or []), ("import", high or [])):
                for item in values:
                    if isinstance(item, Mapping):
                        items[str(item.get(ident))] = (layer, item)
            out[key] = [item for _, item in items.values()]
            layers.update({f"{key}:{k}": layer for k, (layer, _) in items.items()})
        elif isinstance(low, Mapping) and isinstance(high, Mapping):
            out[key] = {**low, **high}
            layers.update({f"{key}.{k}": "import" if k in high else "preset" for k in out[key]})
            layers[key] = "import"
        elif key in top:
            out[key], layers[key] = high, "import"
        else:
            out[key], layers[key] = low, "preset"
            if isinstance(low, Mapping):
                layers.update({f"{key}.{k}": "preset" for k in low})
    return out, layers


def merge_instrument_rows(base: Sequence[Mapping[str, Any]], top: Sequence[Mapping[str, Any]]
                          ) -> tuple[list[dict[str, Any]], dict[tuple[str, str], tuple[str, tuple[str, ...]]]]:
    """Rândurile importului (``top``) peste cele ale presetului (``base``), pe instrument (simbol + tip) și pe celulă:
    o celulă completată în import câștigă; una goală ia valoarea presetului (ex. un import doar al specificațiilor
    păstrează swap-urile presetului). Rândurile doar din preset rămân. Întoarce rândurile (întâi cele ale importului,
    în ordinea lor) și, pe instrument, ``(strat, coloanele luate din preset)``."""
    def key(row: Mapping[str, Any]) -> tuple[str, str]:
        return str(row.get("symbol") or "").strip().upper(), str(row.get("kind") or "").strip().lower()

    def yahoo_key(row: Mapping[str, Any]) -> tuple[str, str] | None:
        yahoo = SymbolKeys.keys(str(row.get("symbol") or ""), str(row.get("category") or ""))[1]
        return (yahoo, key(row)[1]) if yahoo else None

    rest = {key(r): r for r in base}
    # misiunea 36 (D4): întâi perechile de azi (același nume), apoi — pentru rândurile importului rămase fără
    # pereche — forma Yahoo (doar rândurile care o au): „AAPL” din import = „AAPL.US” din preset. Înainte rămâneau
    # două rânduri, iar presetul câștiga în index, deci valorile importului erau ignorate fără mesaj.
    match: dict[int, tuple[str, str]] = {}
    taken: set[tuple[str, str]] = set()
    for i, row in enumerate(top):  # o dublură în import (același nume) nu ia rândul presetului a doua oară: rămâne
        k = key(row)  # separată, iar validarea spune „apare deja” (r7: un set, nu dict.values() — liniar)
        if k in rest and k not in taken:
            match[i] = k
            taken.add(k)
    by_yahoo = {yk: key(r) for r in base if key(r) not in taken and (yk := yahoo_key(r)) is not None}
    for i, row in enumerate(top):
        if i in match:  # revizuirea r8: forma Yahoo doar pentru rândurile rămase fără pereche (același rezultat)
            continue
        yk = yahoo_key(row)
        if yk is not None and yk in by_yahoo and by_yahoo[yk] not in taken:
            match[i] = by_yahoo[yk]
            taken.add(by_yahoo[yk])
    out: list[dict[str, Any]] = []
    meta: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {}
    for i, row in enumerate(top):
        k = key(row)
        low = rest.pop(match[i], None) if i in match else None
        if low is None:
            out.append(dict(row))
            meta[k] = ("import", ())
            continue
        filled = tuple(c for c, v in low.items() if str(row.get(c) or "").strip() == "" and str(v or "").strip())
        merged = {**low, **{c: v for c, v in row.items() if str(v or "").strip()}}
        if "source" in filled or ("source" in merged and filled):
            sources = [x.strip() for x in f"{row.get('source') or ''};{low.get('source') or ''}".split(";")]
            merged["source"] = ";".join(dict.fromkeys(x for x in sources if x))
        out.append(merged)
        meta[k] = ("import", tuple(c for c in filled if c != "source"))
    for k, row in rest.items():
        out.append(dict(row))
        meta[k] = ("preset", ())
    return out, meta


@dataclass(frozen=True)
class BrokerProfile:
    """Profilul complet al unui broker (vezi docstring-ul modulului)."""

    name: str
    display_name: str
    account_currency: str
    directory: Path
    commission: Mapping[str, CommissionRule] = field(default_factory=dict)
    fx_fee: Mapping[str, FxFeeRule] = field(default_factory=dict)
    leverage: Mapping[str, float] = field(default_factory=dict)
    closeout_level: float | None = None
    platform: PlatformConfirmation | None = None  # platform.toml (confirmările utilizatorului din platformă)
    swap_convention: str = "calendar"
    swap_triple_day: str | None = None
    short_swap_never_positive: bool | tuple[str, ...] = False  # True = toate; tuplu = doar acele categorii
    defaults: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    taxes: tuple[TaxRule, ...] = ()
    documents: Mapping[str, SourceDocument] = field(default_factory=dict)
    valid_from: dt.date | None = None
    valid_until: dt.date | None = None
    retrieved_at: dt.date | None = None
    source: str = ""
    notes: str = ""
    instruments: tuple[InstrumentSpec, ...] = ()
    dividend_tax: tuple[DividendRule, ...] = ()
    dividends_shares: SharesDividendPolicy | None = None
    received: Mapping[str, Any] | None = None  # received.json: profil primit de la altcineva (data, programul)
    labels: Mapping[str, Mapping[str, str]] = field(default_factory=dict)  # [labels.<limbă>]: etichetele brokerului
    #: Misiunea 20: manifestul presetului livrat (``None`` = profil fără preset) și stratul fiecărei secțiuni / reguli
    #: (``commission.shares`` → ``import`` / ``preset``, ``taxes:FTT Franța`` → …); ``has_import`` = există importul
    #: utilizatorului (``brokers/<nume>/profile.toml``).
    preset: PresetInfo | None = None
    section_layers: Mapping[str, str] = field(default_factory=dict)
    #: Misiunea 30 (B6): pragurile de marjă ale brokerului din preset (``margin_levels.toml``), sub ``platform.toml``.
    margin_levels: MarginLevels | None = None
    has_import: bool = True
    #: Misiunea 31: ``_index`` = numele brokerului, ``_yahoo_index`` = forma Yahoo (:class:`SymbolKeys`).
    _index: Mapping[tuple[str, str], InstrumentSpec] = field(default_factory=dict, repr=False, compare=False)
    _yahoo_index: Mapping[tuple[str, str], InstrumentSpec] = field(default_factory=dict, repr=False, compare=False)

    @property
    def swap_days_per_year(self) -> float:
        if self.swap_convention == "calendar":
            return SWAP_DAYS_PER_YEAR["calendar"]
        return SWAP_DAYS_PER_YEAR["business_triple" if self.swap_triple_day else "business"]

    @property
    def profile_document(self) -> SourceDocument:
        return SourceDocument("profil", t("broker.profile_document.profilul", display_name=self.display_name),
                              self.valid_from, self.valid_until,
                              self.retrieved_at, self.source)

    def document(self, key: str | None) -> SourceDocument:
        """Documentul cu cheia dată; fără cheie (sau necunoscută) → datele profilului."""
        return self.documents.get(key or "", self.profile_document)

    def lookup(self, symbol: str, kind: str) -> InstrumentSpec | None:
        """Rândul instrumentului: după simbolul brokerului sau după simbolul Yahoo (``SAP.DE``, ``AAPL.US`` = ``AAPL``);
        misiunea 30: și prin tabelul de legături al brokerului (``^GDAXI`` → rândul ``DE40``, :mod:`symbol_links`).
        Misiunea 31: la aceeași cheie, forma Yahoo a unui rând are prioritate față de numele altuia (seria de preț e a
        Yahoo): numele tastat al unei acțiuni e acțiunea, nu CFD-ul pe marfă cu același nume (legat de contractul
        futures)."""
        for key in symbol_keys(symbol):
            spec = self._yahoo_index.get((key, kind)) or self._index.get((key, kind))
            if spec is not None:
                return spec
        link = symbol_links.link_for(symbol, self.name)
        if link is not None:
            return self._index.get((link.broker_symbol, kind))
        return None

    def kinds_for(self, symbol: str) -> list[str]:
        return [k for k in INSTRUMENT_KINDS if self.lookup(symbol, k) is not None]

    def dividend_rule(self, symbol: str, kind: str, category: str | None,
                      currency: str | None) -> DividendRule | None:
        """Regula de reținere pe dividende (CFD) pentru instrument, cea mai specifică; ``None`` dacă nu există."""
        found = [r for r in self.dividend_tax if r.matches(symbol, kind, category, currency)]
        return max(found, key=lambda r: r.specificity) if found else None

    def dividend_gap(self, symbol: str, kind: str, category: str | None, currency: str | None) -> str:
        """Misiunea 40 (revizuirea E7): de ce nu se aplică nicio regulă de reținere — „” = se aplică una; „none” = profilul
        nu are nicio regulă pentru tip; „category” = o regulă a pieței s-ar aplica doar cu o categorie pe care instrumentul
        n-o are (sau n-o are deloc); „unknown_market” = țara bursei nu se recunoaște după simbol, iar regulile pe țară /
        regiune nu se pot aplica (verificarea reparațiilor E7); „market” = nicio regulă pentru piața (țara / regiunea /
        moneda) instrumentului."""
        if self.dividend_rule(symbol, kind, category, currency) is not None:
            return ""
        rules = [r for r in self.dividend_tax if kind in r.kinds]
        if not rules:
            return "none"
        if any(r.categories and any(r.matches(symbol, kind, c, currency) for c in r.categories) for r in rules):
            return "category"
        if country_of(symbol) is None and any(r.countries or r.region for r in rules):
            return "unknown_market"
        return "market"


def symbol_keys(symbol: str) -> list[str]:
    """Cheile de căutare: simbolul așa cum e scris (fără „*”) și forma Yahoo."""
    sym = symbol.strip().upper().rstrip("*")
    keys = [sym, to_yahoo_symbol(sym).upper()]
    return list(dict.fromkeys(keys))


def _lots_text(lots: float | None, units: float | None, per_lot: float | None) -> str:
    """„0,01 loturi = 1.000 unități (un lot = 100.000 × prețul)”; misiunea 31: „= 1 unitate” când pasul face exact o
    unitate, nu „1 unități”."""
    key = "lots_units_one" if units == 1 else "lots_units"
    return t(f"broker.resolve_instrument.{key}", lots=lots, units=units, per_lot=per_lot)


def has_yahoo_form(category: str | None) -> bool:
    """Misiunea 31: un rând CFD pe indice / valută / marfă / cripto (categoriile presetului,
    ``symbol_links.NON_SHARE_CATEGORIES``) poartă numele brokerului, nu un simbol Yahoo, deci nu are formă Yahoo
    automată (seria lui vine doar din legătura din ``symbol_map.csv``): același nume poate fi la broker un CFD pe
    marfă, iar la Yahoo o acțiune (alt rând al brokerului, cu sufixul bursei)."""
    return str(category or "").strip() not in symbol_links.NON_SHARE_CATEGORIES


class SymbolKeys:
    """Cheile rândurilor unui tabel de instrumente, pentru dubluri și pentru căutare (misiunea 31).

    Numele brokerului și forma Yahoo stau separat. Dublură (pe același tip): același nume, aceeași formă Yahoo sau,
    între rânduri cu formă Yahoo (acțiuni, ETF-uri), numele unuia = forma Yahoo a celuilalt (``AAPL`` și ``AAPL.US``)
    — ca până acum. Numele unui rând fără formă Yahoo (:func:`has_yahoo_form`) poate fi forma Yahoo a unei acțiuni:
    un CFD pe marfă și o acțiune cu aceeași formă Yahoo nu sunt dubluri."""

    def __init__(self) -> None:
        self.names: dict[tuple[str, str], Any] = {}
        self.yahoo: dict[tuple[str, str], Any] = {}
        self._share_names: dict[tuple[str, str], Any] = {}

    @staticmethod
    def keys(symbol: str, category: str | None) -> tuple[str, str | None]:
        """``(numele, forma Yahoo)``; forma Yahoo ``None`` la rândurile fără ea."""
        name = symbol.strip().upper().rstrip("*")
        return name, (to_yahoo_symbol(name).upper() if has_yahoo_form(category) else None)

    def clash(self, symbol: str, kind: str, category: str | None) -> tuple[Any, str] | None:
        """``(rândul deja văzut, cheia comună)`` dacă rândul e o dublură; altfel ``None``."""
        name, yahoo = self.keys(symbol, category)
        if (name, kind) in self.names:
            return self.names[(name, kind)], name
        if yahoo is not None:
            for table, key in ((self.yahoo, yahoo), (self._share_names, yahoo), (self.yahoo, name)):
                if (key, kind) in table:
                    return table[(key, kind)], key
        return None

    def add(self, symbol: str, kind: str, category: str | None, owner: Any) -> None:
        name, yahoo = self.keys(symbol, category)
        self.names[(name, kind)] = owner
        if yahoo is not None:
            self.yahoo[(yahoo, kind)] = owner
            self._share_names[(name, kind)] = owner


def country_of(symbol: str) -> str | None:
    """Țara bursei din sufixul simbolului (``SAP.DE`` → DE, ``VOD.L``/``VOD.UK`` → UK, ``AAPL``/``AAPL.US`` → US)."""
    yahoo = to_yahoo_symbol(symbol.strip().upper())
    base, dot, suffix = yahoo.rpartition(".")
    if dot and base:
        return COUNTRY_BY_YAHOO_SUFFIX.get("." + suffix)
    if any(ch in yahoo for ch in "-^=") or not yahoo:
        return None
    return "US"


# --------------------------------------------------------------------------- #
# Citire și validare
# --------------------------------------------------------------------------- #
class _Problems:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, message: str) -> None:
        self.items.append(message)


def _as_date(value: Any, where: str, problems: _Problems) -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    problems.add(t("broker.as_date.data_invalida_foloseste", where=where, text=text))
    return None


def _as_float(value: Any, where: str, problems: _Problems, lo: float | None = None, hi: float | None = None,
              hint: str = "") -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        problems.add(t("broker.as_float.se_astepta_un", where=where, value=value))
        return None
    try:
        x = float(str(value).strip().replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        problems.add(t("broker.as_float.nu_e_un", where=where, value=value))
        return None
    if math.isnan(x):
        problems.add(t("broker.as_float.valoare_lipsa_nan", where=where))
        return None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        rng = f"[{'-∞' if lo is None else num(lo, "g")}, {'∞' if hi is None else num(hi, "g")}]"
        problems.add(t("broker.as_float.e_in_afara", where=where, x=x, rng=rng, hint=hint))
        return None
    return x


def _as_bool(value: Any, where: str, problems: _Problems) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in TRUE_WORDS:
        return True
    if text in FALSE_WORDS:
        return None if text == "" else False
    problems.add(t("broker.as_bool.nu_e_o", where=where, value=value))
    return None


def _check_keys(section: Mapping[str, Any], allowed: Iterable[str], where: str, problems: _Problems) -> None:
    unknown = sorted(set(section) - set(allowed))
    if unknown:
        problems.add(t("broker.check_keys.chei_necunoscute_permise", where=where, unknown=unknown,
                       p1=', '.join(sorted(allowed))))


_PROFILE_KEYS = ("profile", "leverage", "commission", "fx_fee", "swap", "defaults", "documents", "taxes",
                 "dividend_tax", "dividends", "labels")
_DIVIDEND_KEYS = ("name", "rate", "kinds", "categories", "currencies", "countries", "region", "document")
_DIVIDEND_REGIONS = ("", "europe")
_PROFILE_HEAD = ("name", "display_name", "account_currency", "valid_from", "valid_until", "retrieved_at", "source",
                 "notes", "closeout_level")
_COMMISSION_KEYS = ("pct", "min", "fixed", "monthly_free_turnover", "pct_above", "min_above", "document")
_DEFAULT_KEYS = ("lot_size", "min_trade_value", "spread_floor_pct", "swap_long_daily_pct", "swap_short_daily_pct",
                 "fx_fee_pct", "price_scale")
#: Doar în ``[defaults.<tip>]`` (nu și coloane în instruments.csv): pasul cantității confirmat de utilizator sau de
#: documente (misiunea 15, A13-32), folosit pentru instrumentele fără ``lot_size`` în tabel.
_DEFAULT_ONLY_KEYS = ("quantity_step",)
_TAX_KEYS = ("name", "side", "kinds", "countries", "suffixes", "pct", "fixed", "above", "tiers", "condition", "currency",
             "document", "valid_from", "retrieved_at", "source", "list_based")
_DOC_KEYS = ("key", "title", "valid_from", "valid_until", "retrieved_at", "source", "source_url", "entity",
             "client_category", "extracted_on")


def _parse_kind_map(data: Any, where: str, problems: _Problems) -> dict[str, Any]:
    if data is None:
        return {}
    if not isinstance(data, Mapping):
        problems.add(t("broker.parse_kind_map.trebuie_sa_fie", where=where))
        return {}
    bad = sorted(set(data) - set(INSTRUMENT_KINDS))
    if bad:
        problems.add(t("broker.parse_kind_map.tipuri_necunoscute_permi", where=where, bad=bad,
                       instrument_kinds=', '.join(INSTRUMENT_KINDS)))
    return {k: v for k, v in data.items() if k in INSTRUMENT_KINDS}


_PLATFORM_SECTION = "confirmed"
_WITHHOLDING_SECTION = "dividend_withholding_shares"
_PLATFORM_KEYS = ("source", "date", "leverage_cfd", "margin_closeout_level", "margin_warning_level", "notes")


def parse_labels(data: Any, where: str, allow_empty: bool = False) -> tuple[dict[str, dict[str, str]], list[str]]:
    """``[labels.<limbă>]``: ``source`` (obligatoriu) + etichetele din :data:`LABEL_TERMS`, texte de 1–
    :data:`LABEL_MAX` caractere pe un rând. Întoarce ``{limbă: {cheie: etichetă}}`` și problemele.

    ``allow_empty`` (fișierul livrat, :data:`ADAPTERS_DIR`): un câmp gol = etichetă necunoscută, sărită fără eroare;
    ``source`` e obligatoriu doar dacă secțiunea are cel puțin o etichetă."""
    p = _Problems()
    out: dict[str, dict[str, str]] = {}
    if data is None:
        return out, []
    if not isinstance(data, Mapping):
        p.add(t("broker.parse_labels.not_table", where=where))
        return out, p.items
    for lang, section in data.items():
        if lang not in LABEL_LANGS:
            p.add(t("broker.parse_labels.unknown_lang", where=where, lang=lang, langs=", ".join(LABEL_LANGS)))
            continue
        if not isinstance(section, Mapping):
            p.add(t("broker.parse_labels.not_table", where=where))
            continue
        _check_keys(section, ("source", *LABEL_TERMS), f"{where} [labels.{lang}]", p)
        given = [k for k in LABEL_TERMS if k in section and not (allow_empty and section[k] == "")]
        if not str(section.get("source") or "").strip() and (given or not allow_empty):
            p.add(t("broker.parse_labels.source", where=where, lang=lang))
        labels: dict[str, str] = {}
        for key in given:
            value = section[key]
            text = value.strip() if isinstance(value, str) else ""
            if not text or len(text) > LABEL_MAX or "\n" in text:
                p.add(t("broker.parse_labels.value", where=where, lang=lang, key=key, max=LABEL_MAX))
                continue
            labels[key] = text
        out[str(lang)] = labels
    return (out if not p.items else {}), p.items


def merge_labels(*sources: Mapping[str, Mapping[str, str]]) -> dict[str, dict[str, str]]:
    """Etichetele din mai multe fișiere, pe limbă; ultimul fișier are prioritate pe fiecare cheie."""
    out: dict[str, dict[str, str]] = {}
    for labels in sources:
        for lang, values in labels.items():
            out.setdefault(lang, {}).update(values)
    return {lang: values for lang, values in out.items() if values}


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise BrokerError(str(path), [t("broker.load_broker.nu_pot_citi", exc=exc)]) from exc


def adapter_labels(name: str | None, adapters_dir: Path | str | None = None) -> dict[str, dict[str, str]]:
    """Etichetele livrate cu programul (``brokers/adapters/<name>/labels.toml``), fără câmpurile goale; lipsă → ``{}``;
    invalide → BrokerError."""
    path = Path(adapters_dir or ADAPTERS_DIR) / str(name or "") / ADAPTER_LABELS_FILE
    if not name or not path.is_file():
        return {}
    labels, problems = parse_labels(_read_toml(path).get("labels"), ADAPTER_LABELS_FILE, allow_empty=True)
    if problems:
        raise BrokerError(str(path), problems)
    return labels


def missing_adapter_labels(name: str, adapters_dir: Path | str | None = None) -> list[str]:
    """Câmpurile goale (``<limbă>.<cheie>``) din fișierul livrat al brokerului: etichete încă necunoscute."""
    path = Path(adapters_dir or ADAPTERS_DIR) / name / ADAPTER_LABELS_FILE
    data = _read_toml(path).get("labels") or {}
    return [f"{lang}.{key}" for lang in LABEL_LANGS for key in ("source", *LABEL_TERMS)
            if not str((data.get(lang) or {}).get(key) or "").strip()]


def load_labels(name: str | None, brokers_dir: Path | str = DEFAULT_BROKERS_DIR, lang: str = "en") -> dict[str, str]:
    """Etichetele brokerului pentru ``lang`` (fișierul livrat, apoi ``profile.toml`` și ``platform.toml``, fără tabelul
    instrumentelor: ieftin la fiecare pagină). Profil lipsă / fără etichete → ``{}``; etichete invalide → BrokerError."""
    if not name:
        return {}
    directory = Path(brokers_dir) / name
    found: list[Mapping[str, Mapping[str, str]]] = [adapter_labels(name)]
    for file in (PROFILE_FILE, PLATFORM_FILE):
        path = directory / file
        if not path.is_file():
            continue
        labels, problems = parse_labels(_read_toml(path).get("labels"), file)
        if problems:
            raise BrokerError(str(path), problems)
        found.append(labels)
    return dict(merge_labels(*found).get(lang, {}))


def labels_context(labels: Mapping[str, str] | None, lang: str = "en") -> ContextManager[None]:
    """Cât e activ, termenii generici ai șabloanelor limbii ``lang`` devin etichetele brokerului
    (:data:`LABEL_TERMS_BY_LANG`)."""
    terms = LABEL_TERMS_BY_LANG[lang]
    if not labels:
        return contextlib.nullcontext()
    return i18n.term_overrides(lang, [(terms[key], label) for key, label in labels.items() if key in terms])


@contextlib.contextmanager
def _all_labels(name: str | None, brokers_dir: Path | str) -> Iterator[None]:
    with contextlib.ExitStack() as stack:
        for lang in LABEL_LANGS:
            stack.enter_context(labels_context(load_labels(name, brokers_dir, lang), lang))
        yield


def terms_context(name: str | None, brokers_dir: Path | str | None = None) -> ContextManager[None]:
    """:func:`labels_context` pentru profilul ``name``, în ambele limbi; un profil lipsă sau invalid nu oprește nimic
    aici (eroarea reală apare la încărcarea costurilor), doar se scrie în jurnal."""
    try:
        for lang in LABEL_LANGS:  # validarea înainte de context: o eroare aici nu lasă un context pe jumătate
            load_labels(name, brokers_dir or DEFAULT_BROKERS_DIR, lang)
    except BrokerError as exc:
        logger.warning("broker labels: %s", exc)
        return contextlib.nullcontext()
    return _all_labels(name, brokers_dir or DEFAULT_BROKERS_DIR)


def parse_platform(data: Mapping[str, Any]) -> tuple[PlatformConfirmation | None, list[str]]:
    """Confirmările din ``platform.toml``. Întoarce și problemele (goală = valid)."""
    p = _Problems()
    _check_keys(data, (_PLATFORM_SECTION, _WITHHOLDING_SECTION, "labels"), PLATFORM_FILE, p)
    withholding: dict[str, WithholdingRate] = {}
    for country, entry in (data.get(_WITHHOLDING_SECTION) or {}).items():
        w = f"{PLATFORM_FILE} [{_WITHHOLDING_SECTION}] {country}"
        if not isinstance(entry, Mapping):
            p.add(t("broker.parse_platform.trebuie_sa_fie", w=w))
            continue
        _check_keys(entry, ("rate", "status", "source"), w, p)
        rate = _as_float(entry.get("rate"), f"{w} rate", p, 0, 0.99, t("broker._pct_hint"))
        status = str(entry.get("status") or "")
        if status not in WITHHOLDING_STATUSES:
            p.add(t("broker.parse_platform.status_permise", w=w, status=status,
                    withholding_statuses=', '.join(WITHHOLDING_STATUSES)))
        source = str(entry.get("source") or "").strip()
        if not source:
            p.add(t("broker.parse_platform.source_spune_de", w=w))
        if rate is not None and status in WITHHOLDING_STATUSES and source:
            withholding[str(country).upper()] = WithholdingRate(rate, status, source)
    sec = data.get(_PLATFORM_SECTION)
    if sec is None and data.get("labels") is not None and not p.items:
        return None, []  # doar etichetele platformei (misiunea 8.1), fără confirmări din cont
    if not isinstance(sec, Mapping):
        p.add(t("broker.parse_platform.lipseste_sectiunea_sourc", platform_file=PLATFORM_FILE,
                platform_section=_PLATFORM_SECTION))
        return None, p.items
    where = f"{PLATFORM_FILE} [{_PLATFORM_SECTION}]"
    _check_keys(sec, _PLATFORM_KEYS, where, p)
    source = str(sec.get("source") or "").strip()
    if not source:
        p.add(t("broker.parse_platform.source_spune_unde", where=where))
    date = _as_date(sec.get("date"), f"{where} date", p)
    if date is None and sec.get("date") in (None, ""):
        p.add(t("broker.parse_platform.date_lipseste_data", where=where))
    lev = _as_float(sec.get("leverage_cfd"), f"{where} leverage_cfd", p, 1, 100)
    closeout = _as_float(sec.get("margin_closeout_level"), f"{where} margin_closeout_level", p, 0.0001, 1.0,
                         t("broker.parse_platform.fractie_din_marja"))
    warn = _as_float(sec.get("margin_warning_level"), f"{where} margin_warning_level", p, 0.0001, 10.0,
                     t("broker.parse_platform.fractie_din_marja_2"))
    if closeout is not None and warn is not None and warn <= closeout:
        p.add(t("broker.parse_platform.margin_warning_level", where=where, warn=warn, closeout=closeout))
    if lev is None and closeout is None and warn is None and not p.items:
        p.add(t("broker.parse_platform.nicio_valoare_confirmata", where=where))
    if p.items or date is None:
        return None, p.items
    return PlatformConfirmation(source, date, lev, closeout, warn, str(sec.get("notes") or "").strip(),
                                withholding), []


def parse_profile(data: Mapping[str, Any], name: str, directory: Path) -> tuple[BrokerProfile, list[str]]:
    """Profilul din datele TOML (fără instrumente). Întoarce și problemele (goală = valid)."""
    p = _Problems()
    _check_keys(data, _PROFILE_KEYS, PROFILE_FILE, p)
    head = data.get("profile")
    if not isinstance(head, Mapping):
        p.add(t("broker.parse_profile.lipseste_sectiunea_profi", profile_file=PROFILE_FILE))
        head = {}
    _check_keys(head, _PROFILE_HEAD, "[profile]", p)
    account = str(head.get("account_currency", "")).strip().upper()
    if len(account) != 3 or not account.isalpha():
        p.add(t("broker.parse_profile.profile_account_currency", p1=head.get('account_currency')))
    closeout = _as_float(head.get("closeout_level"), "[profile] closeout_level", p, 0.0001, 1.0,
                         t("broker.parse_profile.fractie_din_marja"))

    leverage: dict[str, float] = {}
    for kind, value in _parse_kind_map(data.get("leverage"), "leverage", p).items():
        x = _as_float(value, f"[leverage] {kind}", p, 1, 100)
        if x is not None:
            if kind != "cfd" and x != 1:
                p.add(t("broker.parse_profile.leverage_levierul_se", kind=kind))
            leverage[kind] = x

    commission: dict[str, CommissionRule] = {}
    for kind, sec in _parse_kind_map(data.get("commission"), "commission", p).items():
        where = f"[commission.{kind}]"
        if not isinstance(sec, Mapping):
            p.add(t("broker.parse_profile.trebuie_sa_fie", where=where))
            continue
        _check_keys(sec, _COMMISSION_KEYS, where, p)
        commission[kind] = CommissionRule(
            pct=_as_float(sec.get("pct"), f"{where} pct", p, 0, 0.1, t("broker._pct_hint")),
            min=_as_float(sec.get("min"), f"{where} min", p, 0, 10_000),
            fixed=_as_float(sec.get("fixed"), f"{where} fixed", p, 0, 10_000),
            monthly_free_turnover=_as_float(sec.get("monthly_free_turnover"), f"{where} monthly_free_turnover", p, 0),
            pct_above=_as_float(sec.get("pct_above"), f"{where} pct_above", p, 0, 0.1, t("broker._pct_hint")),
            min_above=_as_float(sec.get("min_above"), f"{where} min_above", p, 0, 10_000),
            document=sec.get("document"),
        )
        if (commission[kind].pct_above is not None or commission[kind].min_above is not None) and \
                commission[kind].monthly_free_turnover is None:
            p.add(t("broker.parse_profile.pct_above_min", where=where))

    fx_fee: dict[str, FxFeeRule] = {}
    for kind, sec in _parse_kind_map(data.get("fx_fee"), "fx_fee", p).items():
        where = f"[fx_fee] {kind}"
        if not isinstance(sec, Mapping):
            p.add(t("broker.parse_profile.trebuie_sa_fie_2", where=where))
            continue
        _check_keys(sec, ("pct", "on", "document"), where, p)
        pct = _as_float(sec.get("pct"), f"{where} pct", p, 0, FX_FEE_MAX, t("broker._pct_hint"))
        on = sec.get("on", "pnl" if kind == "cfd" else "value")
        if on not in FX_FEE_BASES:
            p.add(t("broker.parse_profile.on_permise", where=where, on=on, fx_fee_bases=', '.join(FX_FEE_BASES)))
        elif pct is not None:
            fx_fee[kind] = FxFeeRule(pct, on, sec.get("document"))

    swap = data.get("swap") or {}
    _check_keys(swap, ("convention", "triple_day", "short_never_positive"), "[swap]", p)
    convention = swap.get("convention", "calendar")
    if convention not in SWAP_CONVENTIONS:
        p.add(t("broker.parse_profile.swap_convention_permise", convention=convention,
                swap_conventions=', '.join(SWAP_CONVENTIONS)))
        convention = "calendar"
    triple = swap.get("triple_day")
    if triple is not None:
        triple = str(triple).strip().lower()[:3]
        if triple not in WEEKDAYS:
            p.add(t("broker.parse_profile.swap_triple_day", p1=swap.get('triple_day'), weekdays=', '.join(WEEKDAYS)))
            triple = None
        elif convention == "calendar":
            p.add(t("broker.parse_profile.swap_triple_day_2"))
    raw_short = swap.get("short_never_positive", False)
    if isinstance(raw_short, bool):
        short_never_positive: bool | tuple[str, ...] = raw_short
    elif isinstance(raw_short, list) and all(isinstance(x, str) for x in raw_short):
        short_never_positive = tuple(raw_short)
    else:
        p.add(t("broker.parse_profile.swap_short_never"))
        short_never_positive = False

    defaults: dict[str, dict[str, Any]] = {}
    for kind, sec in _parse_kind_map(data.get("defaults"), "defaults", p).items():
        where = f"[defaults.{kind}]"
        if not isinstance(sec, Mapping):
            p.add(t("broker.parse_profile.trebuie_sa_fie", where=where))
            continue
        _check_keys(sec, _DEFAULT_KEYS + _DEFAULT_ONLY_KEYS, where, p)
        defaults[kind] = _numeric_fields(sec, where, p)

    documents: dict[str, SourceDocument] = {}
    for i, doc in enumerate(data.get("documents") or []):
        where = f"[[documents]] #{i + 1}"
        if not isinstance(doc, Mapping) or not doc.get("key"):
            p.add(t("broker.parse_profile.are_nevoie_de", where=where))
            continue
        _check_keys(doc, _DOC_KEYS, where, p)
        key = str(doc["key"])
        if key in documents:
            p.add(t("broker.parse_profile.cheia_e_folosita", where=where, key=key))
        documents[key] = SourceDocument(
            key=key, title=str(doc.get("title", "")),
            valid_from=_as_date(doc.get("valid_from"), f"{where} valid_from", p),
            valid_until=_as_date(doc.get("valid_until"), f"{where} valid_until", p),
            retrieved_at=_as_date(doc.get("retrieved_at"), f"{where} retrieved_at", p),
            source=str(doc.get("source", "")),
            source_url=str(doc.get("source_url", "")), entity=str(doc.get("entity", "")),
            client_category=str(doc.get("client_category", "")),
            extracted_on=_as_date(doc.get("extracted_on"), f"{where} extracted_on", p),
        )

    taxes: list[TaxRule] = []
    for i, tax in enumerate(data.get("taxes") or []):
        where = f"[[taxes]] #{i + 1}"
        if not isinstance(tax, Mapping):
            p.add(t("broker.parse_profile.trebuie_sa_fie_3", where=where))
            continue
        _check_keys(tax, _TAX_KEYS, where, p)
        rule = _parse_tax(tax, where, p, documents)
        if rule is not None:
            taxes.append(rule)

    dividend_tax = _parse_dividend_rules(data.get("dividend_tax") or [], documents, p)
    dividends_shares = None
    if (sec := data.get("dividends")) is not None:
        if not isinstance(sec, Mapping):
            p.add(t("broker.parse_profile.dividends_trebuie_sa"))
        else:
            _check_keys(sec, ("shares_note", "shares_examples", "document"), "[dividends]", p)
            examples = {}
            for country, rate in (sec.get("shares_examples") or {}).items():
                x = _as_float(rate, f"[dividends] shares_examples.{country}", p, 0, 0.99, t("broker._pct_hint"))
                if x is not None:
                    examples[str(country).upper()] = x
            if sec.get("document") and sec["document"] not in documents:
                p.add(t("broker.parse_profile.dividends_document_nu", sec=sec['document']))
            dividends_shares = SharesDividendPolicy(str(sec.get("shares_note", "")), examples, sec.get("document"))

    for kind_map, sec_name in ((commission, "commission"), (fx_fee, "fx_fee")):
        for kind, rule in kind_map.items():
            if rule.document and rule.document not in documents:
                p.add(t("broker.parse_profile.document_nu_e", sec_name=sec_name, kind=kind, document=rule.document))

    profile = BrokerProfile(
        name=name, display_name=source_text(str(head.get("display_name") or head.get("name") or name)),  # misiunea 41
        account_currency=account,
        directory=directory, commission=commission, fx_fee=fx_fee, leverage=leverage, closeout_level=closeout,
        swap_convention=convention, swap_triple_day=triple, short_swap_never_positive=short_never_positive,
        defaults=defaults, taxes=tuple(taxes), documents=documents,
        valid_from=_as_date(head.get("valid_from"), "[profile] valid_from", p),
        valid_until=_as_date(head.get("valid_until"), "[profile] valid_until", p),
        retrieved_at=_as_date(head.get("retrieved_at"), "[profile] retrieved_at", p),
        source=str(head.get("source", "")), notes=str(head.get("notes", "")),
        dividend_tax=tuple(dividend_tax), dividends_shares=dividends_shares,
    )
    if profile.valid_from is None and profile.retrieved_at is None:
        p.add(t("broker.parse_profile.profile_da_cel"))
    return profile, p.items


def _parse_dividend_rules(items: Any, documents: Mapping[str, SourceDocument], p: _Problems) -> list[DividendRule]:
    """``[[dividend_tax]]``: rata reținută din echivalentul dividendului, pe piață (fracție, ex. 0.15)."""
    out: list[DividendRule] = []
    if not isinstance(items, list):
        p.add(t("broker.parse_dividend_rules.dividend_tax_trebuie"))
        return out
    for i, rule in enumerate(items):
        where = f"[[dividend_tax]] #{i + 1}"
        if not isinstance(rule, Mapping):
            p.add(t("broker.parse_dividend_rules.trebuie_sa_fie", where=where))
            continue
        _check_keys(rule, _DIVIDEND_KEYS, where, p)
        rate = _as_float(rule.get("rate"), f"{where} rate", p, 0, 0.99, t("broker._pct_hint"))
        kinds = tuple(rule.get("kinds") or ("cfd",))
        bad = [k for k in kinds if k not in INSTRUMENT_KINDS]
        region = str(rule.get("region", "")).strip().lower()
        if bad:
            p.add(t("broker.parse_dividend_rules.kinds_tipuri_necunoscute", where=where, bad=bad))
        if region not in _DIVIDEND_REGIONS:
            p.add(t("broker.parse_dividend_rules.region_permise_europe", where=where, p1=rule.get('region')))
        if rule.get("document") and rule["document"] not in documents:
            p.add(t("broker.parse_dividend_rules.document_nu_e", where=where, rule=rule['document']))
        if rate is None or bad or region not in _DIVIDEND_REGIONS or not rule.get("name"):
            if not rule.get("name"):
                p.add(t("broker.parse_dividend_rules.lipseste_name", where=where))
            continue
        out.append(DividendRule(
            name=str(rule["name"]), rate=rate, kinds=kinds,
            categories=tuple(str(c).strip().lower() for c in rule.get("categories") or ()),
            currencies=tuple(str(c).strip().upper() for c in rule.get("currencies") or ()),
            countries=tuple(str(c).strip().upper() for c in rule.get("countries") or ()), region=region,
            document=rule.get("document")))
    return out


def _numeric_fields(sec: Mapping[str, Any], where: str, p: _Problems) -> dict[str, Any]:
    out: dict[str, Any] = {}
    pct_hint = t("broker._pct_hint")
    limits = {
        "lot_size": (1e-8, 1e6, ""), "quantity_step": (1e-8, 1e6, ""), "min_trade_value": (0, 1e9, ""),
        "spread_floor_pct": (0, SPREAD_MAX, pct_hint),
        "swap_long_daily_pct": (-SWAP_DAILY_MAX, SWAP_DAILY_MAX, pct_hint),
        "swap_short_daily_pct": (-SWAP_DAILY_MAX, SWAP_DAILY_MAX, pct_hint),
        "fx_fee_pct": (0, FX_FEE_MAX, pct_hint), "price_scale": (1e-6, 1e6, ""),
    }
    for key, value in sec.items():
        if key in limits:
            lo, hi, hint = limits[key]
            x = _as_float(value, f"{where} {key}", p, lo, hi, hint)
            if x is not None:
                out[key] = x
    return out


def _parse_tax(tax: Mapping[str, Any], where: str, p: _Problems,
               documents: Mapping[str, SourceDocument]) -> TaxRule | None:
    name = str(tax.get("name", "")).strip()
    if not name:
        p.add(t("broker.parse_tax.lipseste_name", where=where))
    side = tax.get("side", "buy")
    if side not in ("buy", "sell", "both"):
        p.add(t("broker.parse_tax.side_permise_buy", where=where, side=side))
    kinds = tuple(tax.get("kinds") or ("shares", "etf"))
    bad = [k for k in kinds if k not in INSTRUMENT_KINDS]
    if bad:
        p.add(t("broker.parse_tax.kinds_tipuri_necunoscute", where=where, bad=bad))
    countries = tuple(str(c).upper() for c in tax.get("countries") or ())
    suffixes = tuple(str(s) for s in tax.get("suffixes") or ())
    if not countries and not suffixes:
        p.add(t("broker.parse_tax.da_countries_ex", where=where))
    pct = _as_float(tax.get("pct", 0.0), f"{where} pct", p, 0, 0.05, t("broker._pct_hint"))
    fixed = _as_float(tax.get("fixed", 0.0), f"{where} fixed", p, 0, 10_000)
    above = _as_float(tax.get("above"), f"{where} above", p, 0)
    tiers: list[tuple[float, float]] = []
    for j, tier in enumerate(tax.get("tiers") or []):
        if not isinstance(tier, (list, tuple)) or len(tier) != 2:
            p.add(t("broker.parse_tax.tiers_fiecare_treapta", where=where, p1=j + 1))
            continue
        upper = _as_float(tier[0], t("broker.parse_tax.tiers_limita", where=where, p1=j + 1), p, 0)
        fee = _as_float(tier[1], t("broker.parse_tax.tiers_taxa", where=where, p1=j + 1), p, 0, 100_000)
        if upper is not None and fee is not None:
            tiers.append((upper, fee))
    if any(b[0] <= a[0] for a, b in zip(tiers, tiers[1:])):
        p.add(t("broker.parse_tax.tiers_limitele_trebuie", where=where))
    document = tax.get("document")
    if document and document not in documents:
        p.add(t("broker.parse_tax.document_nu_e", where=where, document=document))
    if not name or bad or (not countries and not suffixes) or pct is None or fixed is None \
            or side not in ("buy", "sell", "both"):
        return None
    return TaxRule(
        name=name, side=side, kinds=kinds, countries=countries, suffixes=suffixes, pct=pct, fixed=fixed, above=above,
        tiers=tuple(tiers), condition=str(tax.get("condition", "")), currency=tax.get("currency"), document=document,
        valid_from=_as_date(tax.get("valid_from"), f"{where} valid_from", p),
        retrieved_at=_as_date(tax.get("retrieved_at"), f"{where} retrieved_at", p), source=str(tax.get("source", "")),
        list_based=bool(tax.get("list_based", False)),
    )


def parse_instruments(rows: Sequence[Mapping[str, Any]], columns: Sequence[str], where: str = INSTRUMENTS_FILE,
                      short_never_positive: bool | Sequence[str] = False,
                      documents: Mapping[str, SourceDocument] | None = None) -> tuple[list[InstrumentSpec], list[str]]:
    """Rândurile tabelului de instrumente, validate (rândul 2 = primul rând de date, ca în Excel)."""
    p = _Problems()
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        p.add(t("broker.parse_instruments.lipsesc_coloanele_obliga", where=where, missing=missing,
                required_columns=', '.join(REQUIRED_COLUMNS)))
        return [], p.items
    unknown = [c for c in columns if c not in INSTRUMENT_COLUMNS]
    if unknown:
        p.add(t("broker.parse_instruments.coloane_necunoscute_perm", where=where, unknown=unknown,
                instrument_columns=', '.join(INSTRUMENT_COLUMNS)))
    specs: list[InstrumentSpec] = []
    seen = SymbolKeys()
    for i, raw in enumerate(rows, start=2):
        at = t("broker.parse_instruments.randul", where=where, i=i)
        sym = str(raw.get("symbol") or "").strip().upper()
        kind = str(raw.get("kind") or "").strip().lower()
        cur = str(raw.get("currency") or "").strip().upper()
        if not sym:
            p.add(t("broker.parse_instruments.coloana_symbol_lipseste", at=at))
            continue
        if kind not in INSTRUMENT_KINDS:
            p.add(t("broker.parse_instruments.coloana_kind_permise", at=at, p1=raw.get('kind'),
                    instrument_kinds=', '.join(INSTRUMENT_KINDS)))
            continue
        if len(cur) != 3 or not cur.isalpha():
            p.add(t("broker.parse_instruments.coloana_currency_nu", at=at, p1=raw.get('currency')))
        num = {c: raw.get(c) for c in _DEFAULT_KEYS + ("spread_entry_pct", "spread_exit_pct", "spread_stress_pct")}
        vals = _numeric_fields({k: v for k, v in num.items() if k in _DEFAULT_KEYS},
                               t("broker.parse_instruments.coloana",
                                                                                       at=at), p)
        for col in ("spread_entry_pct", "spread_exit_pct", "spread_stress_pct"):
            x = _as_float(raw.get(col), t("broker.parse_instruments.coloana_2", at=at, col=col), p, 0, SPREAD_MAX,
                          t("broker._pct_hint"))
            if x is not None:
                vals[col] = x
        vals.update(_margin_fields(raw, kind, at, p))
        short = vals.get("swap_short_daily_pct")
        category = str(raw.get("category") or "").strip()
        rule_applies = short_never_positive is True or (
            not isinstance(short_never_positive, bool) and category in short_never_positive)
        if rule_applies and short is not None and short > 0:
            p.add(t("broker.parse_instruments.coloana_swap_short", at=at, short=short,
                    p1=t("broker.parse_instruments.category", category=category) if category else ''))
        source = str(raw.get("source") or "").strip()
        for key in (s.strip() for s in source.split(";") if s.strip()):
            if documents is not None and key not in documents:
                p.add(t("broker.parse_instruments.coloana_source_nu", at=at, key=key, profile_file=PROFILE_FILE))
        spec = InstrumentSpec(
            symbol=sym, kind=kind, currency=cur, description=str(raw.get("description") or "").strip(),
            category=str(raw.get("category") or "").strip(), hours=str(raw.get("hours") or "").strip(),
            shortable=_as_bool(raw.get("shortable"), t("broker.parse_instruments.coloana_shortable", at=at), p),
            close_only=_as_bool(raw.get("close_only"), t("broker.parse_instruments.coloana_close_only", at=at),
                                p), source=source,
            valid_from=_as_date(raw.get("valid_from"), t("broker.parse_instruments.coloana_valid_from", at=at), p),
            retrieved_at=_as_date(raw.get("retrieved_at"), t("broker.parse_instruments.coloana_retrieved_at", at=at),
                                  p),
            notes=str(raw.get("notes") or "").strip(), row=i, **vals,
        )
        hit = seen.clash(sym, kind, spec.category)
        if hit is not None:
            p.add(t("broker.parse_instruments.apare_deja_la", at=at, sym=sym, kind=kind, seen=hit[0], key=hit[1]))
        else:
            seen.add(sym, kind, spec.category, i)
            specs.append(spec)
    return specs, p.items


def _margin_fields(raw: Mapping[str, Any], kind: str, at: str, p: _Problems) -> dict[str, float]:
    """``margin_pct`` (fracție în (0, 1]) și ``leverage`` (1–100), doar la CFD; amândouă date → coerente (raportul
    tipărit = 100 / procent, cu toleranța rotunjirii: 3,33% ↔ 1:30)."""
    out: dict[str, float] = {}
    margin = _as_float(raw.get("margin_pct"), t("broker.parse_instruments.coloana_2", at=at, col="margin_pct"), p,
                       0.0001, 1.0, t("broker._pct_hint"))
    lev = _as_float(raw.get("leverage"), t("broker.parse_instruments.coloana_2", at=at, col="leverage"), p, 1, 100)
    if (margin is not None or lev is not None) and kind != "cfd":
        p.add(t("broker.parse_instruments.margin_not_cfd", at=at, kind=kind))
        return out
    if margin is not None and lev is not None and abs(1.0 / margin - lev) > 0.5:
        p.add(t("broker.parse_instruments.margin_incoherent", at=at, margin=margin * 100, leverage=lev))
        return out
    if margin is not None:
        out["margin_pct"] = margin
    if lev is not None:
        out["leverage"] = lev
    return out


def read_instruments_csv(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    """Rândurile și antetul unui ``instruments.csv`` (UTF-8, cu sau fără BOM; separator virgulă)."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            rows = [dict(r) for r in reader]
            columns = [c.strip() for c in (reader.fieldnames or [])]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise BrokerError(str(path), [t("broker.read_instruments_csv.nu_pot_citi", exc=exc)]) from exc
    rows = [{(k or "").strip(): v for k, v in r.items()} for r in rows]
    return rows, columns


def write_instruments_csv(specs: Iterable[InstrumentSpec], path: Path) -> int:
    """Scrie tabelul în formatul standard (coloanele :data:`INSTRUMENT_COLUMNS`). Întoarce numărul de rânduri."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(INSTRUMENT_COLUMNS))
        writer.writeheader()
        for spec in specs:
            writer.writerow(spec.to_row())
            n += 1
    return n


def load_broker(name: str, brokers_dir: Path | str = DEFAULT_BROKERS_DIR, *, include_platform: bool = True,
                adapters_dir: Path | str | None = None) -> BrokerProfile:
    """Citește ``<brokers_dir>/<name>/profile.toml`` și ``instruments.csv`` (opțional); ``platform.toml`` doar cu
    ``include_platform`` (fără = profilul documentelor, ex. în asistent când documentele noi dau o valoare
    confirmată și în ``platform.toml``, până decide utilizatorul).

    Misiunea 20: dacă brokerul are un preset livrat (:func:`preset_dir`), presetul e stratul de bază: importul
    utilizatorului îl suprascrie doar unde are date (:func:`merge_profile_data`, :func:`merge_instrument_rows`), iar
    profilul există și fără niciun import (``has_import`` = ``False``). Fără preset, totul rămâne ca înainte.

    Raises:
        BrokerError: profil lipsă sau invalid, tabel invalid (toate problemele, cu rândul și coloana).
    """
    directory = Path(brokers_dir) / name
    path = directory / PROFILE_FILE
    pdir = preset_dir(name, adapters_dir)
    if not path.is_file() and pdir is None:
        available = list_brokers(brokers_dir)
        hint = t("broker.load_broker.profile_disponibile", available=', '.join(available)) if available else ""
        raise BrokerError(str(path), [t("broker.load_broker.profilul_brokerului_nu", name=name, hint=hint)])
    data = _read_toml(path) if path.is_file() else {}
    layers: dict[str, str] = {}
    preset_data: dict[str, Any] = {}
    if pdir is not None:
        preset_data = _read_toml(pdir / PROFILE_FILE)
        data, layers = merge_profile_data(preset_data, data)
    profile, problems = parse_profile(data, name, directory)
    profile_labels, label_problems = parse_labels(data.get("labels"), PROFILE_FILE)
    problems += label_problems
    if problems:
        raise BrokerError(str(path if path.is_file() else pdir / PROFILE_FILE), problems)
    if pdir is not None and (pdir / MARGIN_LEVELS_FILE).is_file():
        levels, level_problems = parse_margin_levels(_read_toml(pdir / MARGIN_LEVELS_FILE))
        if level_problems:
            raise BrokerError(str(pdir / MARGIN_LEVELS_FILE), level_problems)
        profile = replace(profile, margin_levels=levels)
    if pdir is not None:
        profile = replace(profile, preset=load_preset_info(pdir), section_layers=layers, has_import=path.is_file(),
                          documents={k: replace(d, layer=layers.get(f"documents:{k}", "import"))
                                     for k, d in profile.documents.items()})
    platform_labels: Mapping[str, Mapping[str, str]] = {}
    platform_path = directory / PLATFORM_FILE
    if include_platform and platform_path.is_file():
        try:
            with open(platform_path, "rb") as fh:
                platform_data = tomllib.load(fh)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise BrokerError(str(platform_path), [t("broker.load_broker.nu_pot_citi", exc=exc)]) from exc
        platform, problems = parse_platform(platform_data)
        platform_labels, label_problems = parse_labels(platform_data.get("labels"), PLATFORM_FILE)
        problems += label_problems
        if platform is not None and platform.leverage_cfd is not None and "cfd" in profile.leverage:
            problems.append(t("broker.load_broker.levierul_cfd_e", profile_file=PROFILE_FILE))
        documented = set(profile.dividends_shares.examples) if profile.dividends_shares is not None else set()
        for country in sorted(documented & set(platform.dividend_withholding_shares if platform is not None else {})):
            problems.append(t("broker.load_broker.rata_e_deja", withholding_section=_WITHHOLDING_SECTION,
                              country=country, profile_file=PROFILE_FILE))
        if platform is not None and platform.margin_closeout_level is not None and profile.closeout_level is not None:
            problems.append(t("broker.load_broker.nivelul_de_inchidere", profile_file=PROFILE_FILE))
        if problems:
            raise BrokerError(str(platform_path), problems)
        profile = replace(profile, platform=platform)
    profile = replace(profile, labels=merge_labels(adapter_labels(name), profile_labels, platform_labels))
    received_path = directory / RECEIVED_FILE
    if received_path.is_file():
        try:
            received = json.loads(received_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BrokerError(str(received_path), [t("broker.load_broker.nu_pot_citi_2", exc=exc)]) from exc
        profile = replace(profile, received=received if isinstance(received, dict) else {"received": True})
    csv_path = directory / INSTRUMENTS_FILE
    specs: list[InstrumentSpec] = []
    rows: list[dict[str, Any]] = []
    columns: list[str] = []
    where = csv_path
    if csv_path.is_file():
        rows, columns = read_instruments_csv(csv_path)
    meta: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {}
    if pdir is not None and (pdir / INSTRUMENTS_FILE).is_file():
        preset_rows, preset_columns = read_instruments_csv(pdir / INSTRUMENTS_FILE)
        rows, meta = merge_instrument_rows(preset_rows, rows)
        columns = list(dict.fromkeys([*preset_columns, *columns]))
        where = csv_path if csv_path.is_file() else pdir / INSTRUMENTS_FILE
    if rows and meta:
        specs = _parse_layered_rows(rows, columns, meta, profile, preset_data, name, pdir, where)
    elif rows:
        specs, problems = parse_instruments(rows, columns, str(where), profile.short_swap_never_positive,
                                            profile.documents)
        if problems:
            raise BrokerError(str(where), problems)
    index = SymbolKeys()
    for spec in specs:
        index.add(spec.symbol, spec.kind, spec.category, spec)
    return replace(profile, instruments=tuple(specs), _index=index.names, _yahoo_index=index.yahoo)


def turnover_status(turnover: float, threshold: float, pct_above: float | None, min_above: float | None,
                    currency: str) -> str:
    """Regimul comisionului după rulajul lunii (misiunea 20, nota 3 din tabelul XTB): sub plafon = comisionul de bază
    pe ce a mai rămas până la plafon, apoi procentul de peste doar pe partea de peste; peste plafon = procentul de peste
    (cu minimul) pe toată valoarea tranzacției."""
    common = {"threshold": threshold, "pct": (pct_above or 0.0) * 100, "min": min_above or 0.0, "cur": currency}
    if turnover >= threshold:
        return t("broker.turnover_status.above", **common)
    return t("broker.turnover_status.below", done=turnover, left=threshold - turnover, **common)


def _parse_layered_rows(rows: Sequence[Mapping[str, Any]], columns: Sequence[str],
                        meta: Mapping[tuple[str, str], tuple[str, tuple[str, ...]]], profile: BrokerProfile,
                        preset_data: Mapping[str, Any], name: str, pdir: Path, where: Path) -> list[InstrumentSpec]:
    """Rândurile îmbinate (preset + import), fiecare validat cu regula stratului din care vine swap-ul lui short
    (``short_never_positive``: un profil scris de mână poate avea altă regulă decât presetul, ex. „toate categoriile”;
    rândurile presetului — valute cu short pozitiv — nu trebuie să cadă din cauza ei)."""
    preset_rule = parse_profile(preset_data, name, pdir)[0].short_swap_never_positive
    groups: dict[bool, list[tuple[int, Mapping[str, Any]]]] = {True: [], False: []}
    for i, row in enumerate(rows):
        key = (str(row.get("symbol") or "").strip().upper(), str(row.get("kind") or "").strip().lower())
        layer, filled = meta.get(key, ("import", ()))
        groups[layer == "preset" or "swap_short_daily_pct" in filled].append((i, row))
    specs: list[InstrumentSpec] = []
    for from_preset, items in groups.items():
        if not items:
            continue
        place = pdir / INSTRUMENTS_FILE if from_preset else where
        parsed, problems = parse_instruments([r for _, r in items], columns, str(place),
                                             preset_rule if from_preset else profile.short_swap_never_positive,
                                             profile.documents)
        if problems:
            raise BrokerError(str(place), problems)
        for (i, _), spec in zip(items, parsed):
            layer, filled = meta.get((spec.symbol.upper(), spec.kind), ("import", ()))
            specs.append(replace(spec, row=i + 2, layer=layer, preset_fields=filled))
    return sorted(specs, key=lambda s: s.row)


def list_brokers(brokers_dir: Path | str = DEFAULT_BROKERS_DIR) -> list[str]:
    """Numele profilelor (subdirectoare cu ``profile.toml``), sortate. Directoarele care încep cu „_” (șablonul
    ``_template``) nu sunt profile."""
    root = Path(brokers_dir)
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir()
                  if d.is_dir() and not d.name.startswith("_") and (d / PROFILE_FILE).is_file())


# --------------------------------------------------------------------------- #
# Rezolvare: InstrumentConfig + proveniență + avertismente
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class FieldSource:
    """Un cost rezolvat: ce valoare, de unde (``manual`` / ``csv`` / ``minim`` / ``profil`` / ``implicit``), detaliul
    sursei și observațiile (avertismentele relevante pentru acel cost)."""

    label: str
    value: str
    origin: str
    detail: str = ""
    note: str = ""
    field: str = ""  # identificatorul costului (ex. „spread”), același în orice limbă; ``label`` e textul afișat
    #: Misiunea 20, profil cu preset: ``preset`` (valoarea vine din presetul livrat, din documentul cu data
    #: ``layer_date``) sau ``import`` (din importul utilizatorului); gol = eticheta originii, ca înainte.
    layer: str = ""
    layer_date: dt.date | None = None

    @property
    def origin_label(self) -> str:
        if self.layer == "preset":
            return t("broker.origin_labels.preset", date=self.layer_date) if self.layer_date else \
                t("broker.origin_labels.preset_fara_data")
        if self.layer == "import":
            return t("broker.origin_labels.import")
        return origin_labels().get(self.origin, self.origin)


@dataclass(frozen=True)
class ResolvedInstrument:
    """Rezultatul rezolvării: configurația folosită în execuție și tot ce trebuie afișat despre ea."""

    config: InstrumentConfig
    broker: str
    broker_label: str
    symbol: str
    kind: str
    currency: str | None
    account_currency: str
    spec: InstrumentSpec | None
    provenance: tuple[FieldSource, ...]
    warnings: tuple[str, ...]
    documents: tuple[SourceDocument, ...]
    spread_is_floor: bool = False
    short_notes: tuple[str, ...] = ()  # aceleași avertismente, pe scurt (coloana „Note” din scanare / comparare)
    spread_floor: float | None = None  # minimul publicat de broker (ex. markup-ul inclus în spread); None = necunoscut
    spread_below_floor: bool = False  # spread-ul efectiv (intrare, ieșire sau stres) e sub minim
    swap_note: str = ""  # convenția de aplicare a swap-ului zilnic (metodologie)
    overrides: tuple[ManualOverride, ...] = ()  # valorile de cost date explicit de utilizator (bannerul)
    dividend_rule: DividendRule | None = None  # reținerea pe dividende la CFD long (intră în EV și în prag)
    dividend_policy: SharesDividendPolicy | None = None  # ce spun documentele despre acțiunile reale
    margin_warning_level: float | None = None  # avertizarea de marjă a platformei (equity / marjă), doar CFD
    #: Reținerea la acțiuni reale pe țară: din documente (``documentat``) și din ``platform.toml`` (cu starea dată).
    shares_withholding: Mapping[str, WithholdingRate] = field(default_factory=dict)
    profile_status: str = ""  # starea profilului pentru antetul rapoartelor (:func:`profile_status`)
    #: Misiunea 30: legătura seriei Yahoo cu rândul brokerului (``^GDAXI`` ↔ ``DE40``) și ordinul minim în unitățile
    #: programului (loturile minime × valoarea unui lot), verificat de ``pipeline`` după dimensionare.
    link: symbol_links.SymbolLink | None = None
    min_units: float | None = None
    #: Misiunea 36 (E3): swap-ul long necunoscut în tabel → rata 0 folosită (avertismentul „swap necunoscut”).
    financing_unknown: bool = False
    #: Revizuirea M36 (r5): moneda din RÂNDUL brokerului (``None`` fără rând); ``currency`` e moneda folosită (cu
    #: sufixul, metadatele sursei sau valoarea manuală), deci nu e un „rând” pentru :func:`currency.resolve_currency`.
    row_currency: str | None = None
    #: Misiunea 40 (revizuirea E7): de ce nu se aplică nicio regulă de reținere CFD (:meth:`BrokerProfile.dividend_gap`).
    dividend_gap: str = ""

    def floor_config(self) -> InstrumentConfig | None:
        """Configurația cu spread-urile de sub minim ridicate la minim (``None`` dacă nu e cazul)."""
        if self.spread_floor is None or not self.spread_below_floor:
            return None
        return with_spread_floor(self.config, self.spread_floor)

    @property
    def data_date(self) -> dt.date | None:
        """Cea mai veche dată de referință dintre documentele folosite (cea care contează pentru actualitate)."""
        dates = [d.reference_date for d in self.documents if d.reference_date]
        return min(dates) if dates else None

    @property
    def close_only(self) -> bool:
        """Instrumentul e „close only” la broker: nu se pot deschide poziții noi."""
        return self.spec is not None and bool(self.spec.close_only)


def close_only_warning(broker_label: str, symbol: str) -> str:
    """Avertismentul mare pentru un instrument „close only” (raport, prompt, consolă, aplicație)."""
    return t("broker.close_only_warning.nu_se_pot", close_only_prefix=t("alerts.match.close_only"),
             broker_label=broker_label, symbol=symbol)


# --------------------------------------------------------------------------- #
# Override-uri manuale (bannerul de la începutul raportului / promptului / consolei / aplicației)
# --------------------------------------------------------------------------- #
_PCT_KEYS = {"spread_pct", "spread_entry_pct", "spread_exit_pct", "spread_stress_pct", "commission_pct",
             "commission_pct_above", "fx_fee_pct", "shares_spread_pct"}
_EUR_KEYS = {"commission_min_eur", "commission_fixed_eur", "commission_threshold_eur", "commission_min_above_eur",
             "monthly_turnover_eur"}


@dataclass(frozen=True)
class ManualOverride:
    """O valoare de cost dată explicit (linia de comandă, ``instrument.toml``, aplicație) și dacă schimbă cifrele."""

    key: str
    value: Any
    origin: str
    same: bool  # egală (ca efect) cu valoarea folosită fără override

    @property
    def value_text(self) -> str:
        v = self.value
        if self.key in _PCT_KEYS:
            return pct_text(float(v))
        if self.key in _EUR_KEYS:
            return concat(num(float(v), ',.2f'), " EUR")
        if self.key == "financing_annual_rate":
            return t("broker.value_text.pe_an", p1=float(v) * 100)
        if self.key == "financing_daily_rate":
            return t("broker.value_text.pe_zi", p1=float(v) * 100)
        return num(v, 'g') if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)

    @property
    def text(self) -> str:
        # misiunea 38 (E3): concat păstrează rețeta, deci bannerul se reface în limba promptului
        out = concat(override_labels().get(self.key, self.key), " ", self.value_text, " (", self.origin, ")")
        return concat(out, " ", t("broker.same_as_default")) if self.same else out


def _effect(key: str, cfg: InstrumentConfig) -> Any:
    """Efectul unei chei de cost asupra execuției (comparat cu și fără override)."""
    if key.startswith("spread"):
        return tuple(round(x, 12) for x in (cfg.spread_entry, cfg.spread_exit, cfg.spread_stress))
    if key.startswith("commission") or key == "monthly_turnover_eur":
        prior = cfg.monthly_turnover_eur or 0.0
        return tuple(round(float(cfg.commission(v, prior + p)), 9)
                     for v in (100.0, 1_000.0, 10_000.0, 150_000.0) for p in (0.0, 50_000.0, 99_000.0))
    if key in ("financing_annual_rate", "financing_daily_rate", "swap_days_per_year"):
        return round(cfg.financing_per_bar(252), 15)
    if key.startswith("fx_fee"):
        return (cfg.fx_fee_pct, cfg.fx_base) if cfg.has_fx_fee else None
    if key == "leverage":
        return cfg.effective_leverage
    if key == "margin_closeout_level":
        return cfg.closeout_level
    return getattr(cfg, key, None)


#: Cheile din banner care nu sunt costuri, ci reguli ale brokerului (misiunea 37, E5).
MECHANIC_KEYS = frozenset({"margin_closeout_level"})


def cost_banner(res: ResolvedInstrument) -> str:
    """„Costuri: profil X (documente din …), fără override-uri manuale.” sau lista override-urilor active, cu sursa."""
    date = res.data_date
    when = t("broker.cost_banner.documente_din", date=date) if date else t("broker.cost_banner.documente_fara_data")
    costs = [o for o in res.overrides if o.key not in MECHANIC_KEYS]  # misiunea 37 (E5): regula brokerului, separat
    if not costs:
        return t("broker.cost_banner.costuri_profil_fara", broker_label=res.broker_label, when=when)
    items = i18n.join("; ", [o.text for o in costs])
    return t("broker.cost_banner.override_uri_manuale", items=items, broker_label=res.broker_label, when=when)


def cost_banner_lines(res: ResolvedInstrument, shares: ResolvedInstrument | None = None) -> list[str]:
    """Bannerul analizei; cu varianta „acțiuni reale”, și override-urile ei (dacă există)."""
    lines = [cost_banner(res)]
    if shares is not None and shares.overrides:
        lines.append(t("broker.cost_banner_lines.actiuni_reale_comparatia")
                     + i18n.join("; ", [o.text for o in shares.overrides]) + ".")
    mechanic = [o for o in res.overrides if o.key in MECHANIC_KEYS]
    if mechanic:
        lines.append(t("broker.cost_banner_lines.mechanic", items=i18n.join("; ", [o.text for o in mechanic])))
    return lines


_MANUAL_SPREAD = ("spread_pct", "spread_entry_pct", "spread_exit_pct", "spread_stress_pct")
_MANUAL_COMMISSION = ("commission_pct", "commission_min_eur", "commission_fixed_eur", "commission_threshold_eur",
                      "commission_pct_above", "commission_min_above_eur")
_MANUAL_FINANCING = ("financing_annual_rate", "financing_daily_rate")
_HANDLED = set(_MANUAL_SPREAD + _MANUAL_COMMISSION + _MANUAL_FINANCING) | {
    "fx_fee_pct", "fx_fee_on", "monthly_turnover_eur", "swap_days_per_year", "leverage", "margin_closeout_level",
    "lot_step", "fractional_shares", "price_scale", "ter_annual"}


def _pct(x: float | None, digits: int = 3) -> str:
    return "—" if x is None else concat(num(x * 100, f'.{digits}g'), "%")


def pct_text(x: float | None) -> str:
    """Formatul unic al spread-urilor și ratelor mici în texte („0.3%”, „0.05%”), ca în ``InstrumentConfig.cost_lines``."""
    return _pct(x)


#: Echivalentul anual al unei rate zilnice de swap (× 365, zile calendaristice) și pragul relativ peste care o finanțare
#: manuală diferită de tabelul brokerului produce avertisment.
ANNUALIZE_DAYS = 365
FINANCING_TOLERANCE = 0.10


def daily_and_annual(daily: float) -> str:
    """„-0.01234% pe zi ≈ -4.50% pe an” (semnul brokerului: negativ = cost)."""
    return t("broker.daily_and_annual.pe_zi_pe", p1=daily * 100, p2=daily * ANNUALIZE_DAYS * 100)


def relative_difference(value: float, reference: float) -> float:
    """|value − reference| / |reference| (∞ dacă referința e 0 și valoarea nu e)."""
    if reference == 0:
        return 0.0 if value == 0 else math.inf
    return abs(value - reference) / abs(reference)


def with_spread_floor(cfg: InstrumentConfig, floor: float) -> InstrumentConfig:
    """``cfg`` cu fiecare spread (complet, intrare, ieșire, stres) ridicat la ``floor`` dacă e sub el."""
    def up(x: float | None) -> float | None:
        return None if x is None else max(x, floor)
    return replace(cfg, spread_pct=max(cfg.spread_pct, floor), spread_entry_pct=up(cfg.spread_entry_pct),
                   spread_exit_pct=up(cfg.spread_exit_pct), spread_stress_pct=up(cfg.spread_stress_pct))


def effective_spreads(cfg: InstrumentConfig) -> list[tuple[str, float]]:
    """Spread-urile folosite efectiv în execuție: intrare, ieșire normală, ieșire în stres."""
    return [(t("broker.effective_spreads.intrare"), cfg.spread_entry),
            (t("broker.effective_spreads.iesire"), cfg.spread_exit),
            (t("broker.effective_spreads.stres"), cfg.spread_stress)]


def spread_text(values: Sequence[tuple[str, float]]) -> str:
    """„0.1%” dacă sunt toate trei (intrare, ieșire, stres) și egale, altfel „intrare 0.1%, stres 0.2%, …”."""
    if len(values) == 3 and len({round(v, 12) for _, v in values}) == 1:
        return _pct(values[0][1])
    return i18n.join(", ", [concat(lab, " ", _pct(v)) for lab, v in values])


_SWAP_FIELDS = ("swap_long_daily_pct", "swap_short_daily_pct")


def _with_layer(fs: FieldSource, broker: BrokerProfile, spec: InstrumentSpec | None, kind: str) -> FieldSource:
    """Stratul unui cost dintr-un profil cu preset: rândul tabelului (celulele luate din preset = ``preset``) sau
    secțiunea profilului (``[commission.<tip>]``, ``[[taxes]]``, ``[defaults.<tip>]``, ``[swap]`` …)."""
    def doc_date(keys: Sequence[str]) -> dt.date | None:
        dates = [broker.document(k).valid_from for k in keys if broker.document(k).valid_from]
        return max(dates) if dates else None

    if fs.origin in ("csv", "minim") and spec is not None and not fs.detail.startswith("[defaults"):
        col = fs.field if fs.field in INSTRUMENT_COLUMNS else ("spread_floor_pct" if fs.field == "spread" else "")
        from_preset = spec.layer == "preset" or (col and col in spec.preset_fields)
        if fs.origin == "minim" and not from_preset:
            return fs  # minimul din rândul importat: eticheta „estimat”, ca înainte
        if col in MARGIN_FIELDS:  # misiunea 21: marja / levierul vin doar din tabelul de marje
            keys = [k for k in spec.source_keys if k == MARGINS_DOCUMENT] or spec.source_keys
        else:
            keys = [k for k in spec.source_keys if k != MARGINS_DOCUMENT
                    and k.endswith("swaps") == (col in _SWAP_FIELDS)] or spec.source_keys
        if fs.origin == "minim":
            return replace(fs, note=i18n.join("; ", [x for x in (fs.note, t("broker.with_layer.din_preset",
                                                                            date=doc_date(keys))) if x]))
        return replace(fs, layer="preset" if from_preset else "import",
                       layer_date=doc_date(keys) if from_preset else None)
    if fs.origin != "profil":
        return fs
    if fs.field.startswith("section:"):
        key = fs.field[len("section:"):]
    elif fs.detail.startswith("[defaults."):
        key = f"defaults.{kind}"
    elif fs.detail.startswith("[swap]"):
        key = "swap"
    else:
        key = "leverage" if fs.detail.startswith("[leverage]") else "profile"
    layer = broker.section_layers.get(key) or broker.section_layers.get(key.split(".")[0].split(":")[0]) or "import"
    date = None
    if layer == "preset":  # data documentului din care vine regula (secțiunile fără document: documentul sursei lor)
        docs = {f"commission.{k}": r.document for k, r in broker.commission.items()}
        docs.update({f"fx_fee.{k}": r.document for k, r in broker.fx_fee.items()})
        docs.update({f"taxes:{r.name}": r.document for r in broker.taxes})
        doc_key = docs.get(key) or {"swap": "stock_swaps", f"defaults.{kind}": "fees"}.get(key)
        date = broker.document(doc_key).valid_from if doc_key else None
    return replace(fs, layer=layer, layer_date=date)


def margin_text(spec: InstrumentSpec | None) -> str:
    """Marja din tabelul de marje, în limba curentă: „20% (1:5)”, „3,33% (1:30)”, „100% (fără levier)”; gol fără."""
    lev = spec.table_leverage if spec is not None else None
    if spec is None or lev is None:
        return ""
    margin = spec.margin_pct if spec.margin_pct is not None else 1.0 / lev
    if math.isclose(lev, 1.0):
        return t("broker.margin_text.no_leverage", margin=margin * 100)
    return t("broker.margin_text.with_leverage", margin=margin * 100, leverage=lev)


def _resolve_leverage(broker: BrokerProfile, spec: InstrumentSpec | None, symbol: str, manual: Mapping[str, Any],
                      manual_where: str, values: dict[str, Any]) -> tuple[list[FieldSource], list[str], list[str]]:
    """Levierul unui CFD (misiunea 21), cu proveniența, avertismentele și notele scurte; scrie ``values["leverage"]``.

    Straturile, neschimbate față de misiunea 20 (manual > importul tău > confirmarea din cont > presetul > generic); în
    fiecare strat, rândul instrumentului (marja din tabelul de marje) înaintea regulii pe tip (``[leverage] cfd``):
    manual > marja din tabelul tău > ``[leverage]`` din importul tău > ``platform.toml`` > marja din preset >
    ``[leverage]`` din preset > valoarea generică. Când levierul folosit nu e cel din tabel și diferă de el:
    avertisment (mai mare decât permite brokerul = „înșală”, mai mic = prudent, informativ)."""
    K = "broker.resolve_instrument."
    label = t(K + "leverage")
    plat = broker.platform
    table_lev = spec.table_leverage if spec is not None else None
    row_preset = spec is not None and broker.preset is not None and (
        spec.layer == "preset" or bool(set(MARGIN_FIELDS) & set(spec.preset_fields)))
    lev_layer = broker.section_layers.get("leverage.cfd") or broker.section_layers.get("leverage") or "import"
    profile_lev = broker.leverage.get("cfd")
    confirmed = plat.leverage_cfd if plat is not None else None
    candidates = [("manual", manual.get("leverage")),
                  ("csv", table_lev if not row_preset else None),
                  ("profil", profile_lev if lev_layer != "preset" else None),
                  ("platforma", confirmed),
                  ("csv", table_lev if row_preset else None),
                  ("profil", profile_lev if lev_layer == "preset" else None)]
    origin, used = next(((o, v) for o, v in candidates if v is not None), ("implicit", None))
    prov: list[FieldSource] = []
    warnings: list[str] = []
    short: list[str] = []
    margins_doc = broker.documents.get(MARGINS_DOCUMENT)
    table_source = (t("broker.origin_labels.preset", date=margins_doc.valid_from)
                    if row_preset and margins_doc is not None and margins_doc.valid_from else
                    origin_labels().get("csv", "csv"))
    table_detail = (margins_doc.describe() if margins_doc is not None and spec is not None
                    and MARGINS_DOCUMENT in spec.source_keys else
                    t("broker.csv_detail.randul", instruments_file=INSTRUMENTS_FILE, row=spec.row) if spec else "")
    margin = margin_text(spec)
    if origin == "csv":
        assert spec is not None and table_lev is not None
        values["leverage"] = table_lev
        prov.append(FieldSource(label, t(K + "leverage_from_margin", leverage=table_lev, margin=margin), "csv",
                                table_detail, field="margin_pct"))
        return prov, warnings, short
    if origin == "implicit":  # instrumentul lipsește din tabelul de marje (starea din preset.toml) sau fără tabel
        missing = broker.preset is not None and broker.preset.has_margins
        prov.append(FieldSource(label, num(DEFAULT_LEVERAGE, 'g'), "implicit", t(K + "valoarea_generica_a"),
                                t(K + "margin_missing") if missing else
                                t(K + "profilul_nu_o", unconfirmed=t("broker.unconfirmed"))))
        return prov, warnings, short
    values["leverage"] = used
    if origin == "manual":
        note = "" if (table_lev, profile_lev, confirmed) != (None, None, None) else t("broker.unconfirmed")
        prov.append(FieldSource(label, num(used, 'g'), "manual", manual_where, note))
    elif origin == "platforma":
        assert plat is not None
        prov.append(FieldSource(label, num(used, 'g'), "platforma", plat.describe()))
    else:
        prov.append(FieldSource(label, num(used, 'g'), "profil", "[leverage]"))
    if table_lev is None:
        return prov, warnings, short
    used_label = origin_labels().get(origin, origin)
    prov.append(FieldSource(t(K + "margin_table"), margin, "csv", table_detail,
                            t(K + "margin_table_not_used", origin=used_label), field="margin_pct"))
    if math.isclose(used, table_lev, rel_tol=1e-9):
        return prov, warnings, short
    key = "leverage_above_table" if used > table_lev else "leverage_below_table"
    warnings.append(t(K + key, name=broker.display_name, symbol=symbol, used=used, origin=used_label, margin=margin,
                      source=table_source))
    short.append(t(K + "leverage_vs_table_short", used=used, margin=margin))
    return prov, warnings, short


def resolve_instrument_config(
    symbol: str,
    broker: BrokerProfile,
    user_overrides: Mapping[str, Any] | None = None,
    *,
    kind: str = DEFAULT_KIND,
    override_origin: Mapping[str, str] | None = None,
    today: dt.date | None = None,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    generic: Mapping[str, float] | None = None,
    quote_currency: str | None = None,
    source_currency: str | None = None,
) -> ResolvedInstrument:
    """Configurația instrumentului ``symbol`` (tip ``kind``) la brokerul dat, cu proveniența fiecărui câmp.

    Precedența: ``user_overrides`` (câmpuri ``InstrumentConfig`` date explicit de utilizator) > rândul din
    ``instruments.csv`` > ``[defaults.<tip>]`` și regulile profilului > valorile generice ale programului.

    ``generic`` (misiunea 29, „Început rapid”): pragurile de marjă generice ale aplicației (``margin_warning_level``,
    ``margin_closeout_level``), folosite la CFD doar când nici ``platform.toml``, nici profilul nu le dau; proveniența
    lor e „implicit generic — verifică la broker” (originea ``generic``), nu „confirmat în platformă”.

    Raises:
        ValueError: valori manuale invalide (mesajul lui ``InstrumentConfig``).
    """
    K = "broker.resolve_instrument."  # cheile din catalog ale funcției
    generic_levels = dict(generic or {})
    warn_generic = generic_levels.get("margin_warning_level")
    manual = {k: v for k, v in (user_overrides or {}).items() if v is not None and k != "kind"}
    where_manual = override_origin or {}
    today = today or clock.today()  # QUANT_RISK_TODAY fixează ziua (misiunea 17, A13-38)
    spec = broker.lookup(symbol, kind)
    defaults = broker.defaults.get(kind, {})
    is_cfd = kind == "cfd"
    values: dict[str, Any] = {}
    prov: list[FieldSource] = []
    warnings: list[str] = []
    short: list[str] = []
    financing_unknown = False  # misiunea 36 (E3): swap necunoscut → 0 folosit
    docs: dict[str, SourceDocument] = {}
    name = broker.display_name

    def manual_detail(keys: Iterable[str]) -> str:
        # în ordinea cheilor, nu alfabetic: ordinea alfabetică ar depinde de limbă (misiunea 38, E3)
        origins = dict.fromkeys(where_manual.get(k, t("broker.manual_detail.setari")) for k in keys if k in manual)
        return i18n.join(", ", list(origins))

    def csv_detail() -> str:
        assert spec is not None
        # misiunea 21: tabelul de marje dă doar marja / levierul (rândul lor are detaliul propriu), nu moneda sau swap-ul
        keys = [k for k in spec.source_keys if k != MARGINS_DOCUMENT]
        if spec.layer == "preset" and broker.preset is not None:  # misiunea 20: rândul presetului livrat
            titles = [broker.document(k).title or k for k in keys]
            return t("broker.csv_detail.preset", entity=broker.preset.entity or broker.display_name,
                     titles="; ".join(titles))
        text = t("broker.csv_detail.randul", instruments_file=INSTRUMENTS_FILE, row=spec.row)
        titles = [broker.document(k).title or k for k in keys]  # datele documentelor: în lista de deasupra
        return text + (f" ({'; '.join(titles)})" if titles else "")

    def use_doc(key: str | None) -> SourceDocument:
        doc = broker.document(key)
        docs[doc.key] = doc
        return doc

    def use_spec_doc() -> None:
        assert spec is not None
        for doc in [broker.document(k) for k in spec.source_keys] or [broker.profile_document]:
            if spec.valid_from or spec.retrieved_at:
                doc = replace(doc, key=f"{doc.key}:{spec.symbol}", title=f"{doc.title or doc.key} ({spec.symbol})",
                              valid_from=spec.valid_from or doc.valid_from,
                              retrieved_at=spec.retrieved_at or doc.retrieved_at)
            docs[doc.key] = doc

    if spec is None and not any(s.kind == kind for s in broker.instruments):
        short.append(t(K + "fara_tabel_pe", name=name,
                       kind=instrument.KIND_LABELS.get(kind, kind)))
        # misiunea 14 (A13-18): fără calea absolută; misiunea 30 (B4): nici cea relativă, ca la „nu e în fișierul de
        # specificații al brokerului din profil” (misiunea 28)
        warnings.append(t(K + "profilul_nu_are", name=name, kind=instrument.KIND_LABELS.get(kind, kind),
                          symbol=symbol))
    elif spec is None:
        short.append(t(K + "lipsa_din_tabelul", name=name))
        # misiunea 18 (blocant): calea absolută (cu numele utilizatorului) ajungea în prompt și raport; misiunea 28:
        # nici cea relativă („brokers/xtb/instruments.csv” e un detaliu intern), doar „fișierul de specificații”
        warnings.append(t(K + "nu_e_in", name=name, symbol=symbol, kind=instrument.KIND_LABELS.get(kind, kind)))
    else:
        use_spec_doc()
    # ---- misiunea 30: seria Yahoo legată de un rând al brokerului (^GDAXI ↔ DE40): rândul spune care instrument
    link = symbol_links.link_for(symbol, broker.name) if spec is not None else None
    if link is not None and (spec is None or spec.symbol.upper().rstrip("*") != link.broker_symbol):
        link = None
    if link is not None:
        assert spec is not None
        prov.append(FieldSource(t(K + "linked_label"), t(K + "linked_value", broker_symbol=spec.symbol,
                                                          description=spec.description or spec.symbol),
                                "csv", csv_detail(), t(K + "linked_note", yahoo=link.yahoo), field="symbol"))
        if not link.same_series:
            warnings.append(t(K + "basis", name=name, yahoo=link.yahoo, series=series_text(link),
                              broker_symbol=spec.symbol, description=spec.description or spec.symbol))
            short.append(t(K + "basis_short"))

    # ---- moneda instrumentului și a contului (misiunea 35, D1: rândul brokerului înaintea sufixului, aceeași funcție
    # ca analiza, scanarea și aplicația — ``currency.resolve_currency``)
    suffix_code = detect_currency(symbol).code
    other = None
    if spec is None:  # profilele XTB au doar rânduri CFD: la ETF / acțiuni, moneda rândului aceluiași simbol (altă
        # categorie), DOAR când diferă de sufix (VUAA.UK în USD); de acord = proveniența rămâne „dedusă din sufix”
        other = next((s for k in INSTRUMENT_KINDS if k != kind and (s := broker.lookup(symbol, k)) is not None), None)
        if other is not None and other.currency == suffix_code:
            other = None
    # revizuirea M36 (r5): și valoarea manuală (``quote_currency``) și moneda sursei din cache (``source_currency``),
    # ca taxa de conversie și proveniența să urmeze moneda folosită de analiză
    row_currency = spec.currency if spec is not None else other.currency if other is not None else None
    resolved_cur = resolve_currency(symbol, row_currency, source_currency, quote_currency)
    currency = resolved_cur.quote.code
    cur_note = t(K + "currency_mismatch_note", suffix=resolved_cur.suffix.code) if resolved_cur.conflict else ""
    if resolved_cur.unconverted is not None:  # misiunea 37: codul care nu se convertește, cu sursa lui (nu „necunoscută”)
        label_cur = resolved_cur.quote.label
        if resolved_cur.source == "manual":  # întâi de unde vine (r8): o valoare manuală egală cu rândul rămâne manuală
            origin, detail = "manual", t(K + "currency_detail_manual")
        elif resolved_cur.unconverted != resolved_cur.row:
            origin, detail = "implicit", t(K + "currency_detail_source")
        elif spec is not None:
            origin, detail = "csv", csv_detail()
        else:  # rândul altui tip al aceluiași simbol (ca mai jos)
            assert other is not None
            origin, detail = "csv", t(K + "currency_other_kind",
                                      kind=instrument.KIND_LABELS.get(other.kind, other.kind))
        cur_fs = FieldSource(t(K + "moneda_instrumentului"), label_cur, origin, detail, field="currency")
        from_other = origin == "csv" and spec is None and broker.preset is not None
        prov.append(_with_layer(cur_fs, broker, other, kind) if from_other else cur_fs)
    elif resolved_cur.source in ("manual", "source"):  # revizuirea M36 (r5): valoarea manuală / metadatele sursei
        prov.append(FieldSource(t(K + "moneda_instrumentului"), resolved_cur.quote.label,
                                "manual" if resolved_cur.source == "manual" else "implicit",
                                t(K + "currency_detail_" + resolved_cur.source), field="currency"))
    elif spec is not None:
        prov.append(FieldSource(t(K + "moneda_instrumentului"), currency or t(K + "necunoscuta"), "csv",
                                csv_detail(), cur_note, field="currency"))
    elif other is not None:
        other_fs = FieldSource(t(K + "moneda_instrumentului"), currency or t(K + "necunoscuta"), "csv",
                               t(K + "currency_other_kind", kind=instrument.KIND_LABELS.get(other.kind, other.kind)),
                               cur_note, field="currency")
        # stratul rândului celuilalt tip (preset <dată> / importat), ca restul costurilor unui profil cu preset
        prov.append(_with_layer(other_fs, broker, other, kind) if broker.preset is not None else other_fs)
    else:
        prov.append(FieldSource(t(K + "moneda_instrumentului"), currency or t(K + "necunoscuta"), "implicit",
                                t(K + "dedusa_din_sufixul"), field="currency"))
    if (mismatch := mismatch_warning(symbol, resolved_cur)) is not None:
        warnings.append(mismatch)
        short.append(t(K + "currency_mismatch_short", row=resolved_cur.quote.code, suffix=resolved_cur.suffix.code))

    # ---- spread
    # Minimul brokerului: din rândul instrumentului; implicitul profilului ([defaults.<tip>]) doar pentru instrumentele
    # LIPSĂ din tabel. Un rând fără minim (ex. CFD pe indici/valute, spread „Variabil”) rămâne fără minim.
    floor: float | None = None
    floor_detail = ""
    if spec is not None:
        if spec.spread_floor_pct is not None:
            floor, floor_detail = spec.spread_floor_pct, csv_detail()
    elif "spread_floor_pct" in defaults:
        floor, floor_detail = defaults["spread_floor_pct"], i18n.surface_text(K + "defaults_spread_floor",
                                                              kind=kind)
    spread_is_floor = False
    spread_row = len(prov)
    if any(k in manual for k in _MANUAL_SPREAD):
        for k in _MANUAL_SPREAD:
            if k in manual:
                values[k] = manual[k]
        given = [k for k in _MANUAL_SPREAD if k in manual]
        text = _pct(manual["spread_pct"]) if given == ["spread_pct"] else i18n.join(
            ", ", [concat(_spread_labels()[k], " ", _pct(manual[k])) for k in given])
        prov.append(FieldSource("Spread", text, "manual", manual_detail(_MANUAL_SPREAD), field="spread"))
    elif spec is not None and spec.has_user_spread:
        values.update({k: getattr(spec, k) for k in ("spread_entry_pct", "spread_exit_pct", "spread_stress_pct")
                       if getattr(spec, k) is not None})
        if spec.spread_floor_pct is not None:
            values["spread_pct"] = spec.spread_floor_pct  # baza pentru spread-urile nedate în tabel
        given = [k for k in ("spread_entry_pct", "spread_exit_pct", "spread_stress_pct") if getattr(spec, k) is not None]
        prov.append(FieldSource("Spread", i18n.join(", ", [concat(_spread_labels()[k], " ", _pct(getattr(spec, k)))
                                                           for k in given]), "csv", csv_detail(), field="spread"))
    elif floor is not None:
        values["spread_pct"] = floor
        spread_is_floor = True
        if spec is None:
            use_doc(None)
        prov.append(FieldSource("Spread", _pct(floor), "minim", floor_detail,
                                t(K + "minimul_publicat_de",
                                  unknown_market=t("broker.unknown_market")), field="spread"))
    else:
        prov.append(FieldSource("Spread", t(K + "0_necunoscut"), "implicit", t(K + "nicio_valoare_de"),
                                t(K + "spread_necunoscut_costul"), field="spread"))
        short.append(t(K + "spread_necunoscut_0"))
        warnings.append(t(K + "spread_ul_pentru", name=name, symbol=symbol, hint=i18n.hint("spread_unknown")))
    if spread_is_floor:
        short.append(t(K + "spread_minim_estimare", pct=_pct(values['spread_pct'])))
        warnings.append(t(K + "spread_ul_real", name=name, symbol=symbol, hint=i18n.hint("spread_floor"),
                          pct=_pct(values['spread_pct'])))

    # ---- comision (+ plafon lunar)
    rule = broker.commission.get(kind)
    if any(k in manual for k in _MANUAL_COMMISSION):
        values.update({k: manual[k] for k in _MANUAL_COMMISSION if k in manual})
        given = i18n.join(", ", [concat(f"{k} = ", num(manual[k], 'g')) for k in _MANUAL_COMMISSION if k in manual])
        prov.append(FieldSource(t(K + "commission"), given, "manual", manual_detail(_MANUAL_COMMISSION)))
    elif rule is not None:
        values.update(rule.config_fields())
        doc = use_doc(rule.document)
        prov.append(FieldSource(t(K + "commission"), rule.describe(), "profil",
                                concat(f"[commission.{kind}] — ", doc.describe()), field=f"section:commission.{kind}"))
    else:
        prov.append(FieldSource(t(K + "commission"), "0", "implicit", i18n.surface_text(K + "profilul_nu_are_2",
                                                               kind=kind)))
    if "monthly_turnover_eur" in manual:
        values["monthly_turnover_eur"] = manual["monthly_turnover_eur"]
    if values.get("commission_threshold_eur") is not None:
        # misiunea 20 (E5): rândul spune regimul aplicat (sub / peste plafon), nu doar suma rulajului
        turnover = values.get("monthly_turnover_eur", 0.0) or 0.0
        prov.append(FieldSource(t(K + "rulaj_lunar_deja"),
                                turnover_status(turnover, values["commission_threshold_eur"],
                                                values.get("commission_pct_above"),
                                                values.get("commission_min_above_eur"), broker.account_currency),
                                # misiunea 29: fără răspuns = „implicit generic — verifică la broker”
                                "manual" if "monthly_turnover_eur" in manual else "generic",
                                manual_detail(["monthly_turnover_eur"])
                                or t(K + "turnover_default", hint=i18n.hint("turnover"))))

    # ---- taxa de conversie valutară
    fx_rule = broker.fx_fee.get(kind)
    needs_fx = currency is None or currency != broker.account_currency or "fx_fee_pct" in manual
    fx_pct, fx_origin, fx_detail = None, "implicit", ""
    fx_field = "fx_fee"
    if "fx_fee_pct" in manual:  # manual: se aplică oricum (utilizatorul știe că are conversie)
        fx_pct, fx_origin, fx_detail = manual["fx_fee_pct"], "manual", manual_detail(["fx_fee_pct"])
    elif spec is not None and spec.fx_fee_pct is not None:
        fx_pct, fx_origin, fx_detail = spec.fx_fee_pct, "csv", csv_detail()
        fx_field = "fx_fee_pct"
    elif "fx_fee_pct" in defaults:
        fx_pct, fx_origin, fx_detail = defaults["fx_fee_pct"], "profil", f"[defaults.{kind}] fx_fee_pct"
    elif fx_rule is not None:
        fx_pct, fx_origin = fx_rule.pct, "profil"
        fx_detail = concat(f"[fx_fee] {kind} — ", use_doc(fx_rule.document).describe())
        fx_field = f"section:fx_fee.{kind}"
    on = (manual.get("fx_fee_on") or (fx_rule.on if fx_rule else None) or ("pnl" if is_cfd else "value"))
    if not needs_fx:
        prov.append(FieldSource(t(K + "taxa_de_conversie"), t(K + "nu_se_aplica"), "implicit",
                                t(K + "instrument_in_cont", currency=currency,
                                  account_currency=broker.account_currency),
                                t(K + "da_se_aplica", fx_origin=origin_labels().get(fx_origin, fx_origin),
                                  fx_pct=_pct(fx_pct)) if fx_pct else ""))
    elif fx_pct:
        values["fx_fee_pct"] = fx_pct
        values["fx_fee_on"] = on
        base = t(K + "rezultatul_tranzactiei") if on == "pnl" else t(K + "valoarea_fiecarei_tranza")
        prov.append(FieldSource(t(K + "taxa_de_conversie"), t(K + "din", fx_pct=_pct(fx_pct),
                                                                base=base), fx_origin, fx_detail, field=fx_field))
        if currency is None:
            warnings.append(t(K + "moneda_lui_nu", name=name, symbol=symbol) if resolved_cur.unconverted is None else
                            t(K + "moneda_neconvertita", name=name, symbol=symbol, code=resolved_cur.unconverted))
    else:
        prov.append(FieldSource(t(K + "taxa_de_conversie"), "0", "implicit",
                                t(K + "nicio_valoare_instrument",
                                  p1=currency or (t(K + "moneda_necunoscuta") if resolved_cur.unconverted is None
                                                  else resolved_cur.quote.label))))

    # ---- finanțare (doar CFD): rata folosită + swap-urile din tabel (long și short), cu echivalentul anual (× 365)
    swap_note = ""
    if is_cfd:
        table_long = spec.swap_long_daily_pct if spec is not None else None
        table_short = spec.swap_short_daily_pct if spec is not None else None
        used = t(K + "finantare_overnight_folo")
        if any(k in manual for k in _MANUAL_FINANCING):
            key = next(k for k in _MANUAL_FINANCING if k in manual)
            values[key] = manual[key]
            manual_annual = manual[key] if key == "financing_annual_rate" else manual[key] * ANNUALIZE_DAYS
            text = (t(K + "cost_pe_an", p1=manual[key] * 100) if key == "financing_annual_rate"
                    else t(K + "cost_pe_zi", p1=manual[key] * 100, p2=manual_annual * 100))
            note = ""
            if table_long is not None:
                table_annual = -table_long * ANNUALIZE_DAYS  # semnul brokerului: negativ = cost
                rel = relative_difference(manual_annual, table_annual)
                if rel > FINANCING_TOLERANCE:
                    rel_text = (t(K + "difera_mult") if rel == math.inf else concat(num(rel * 100, '.0f'), "%"))
                    note = (t(K + "difera_cu_de", rel_text=rel_text, p1=table_annual * 100))
                    short.append(t(K + "finantare_manuala_tabel", p1=manual_annual * 100,
                                   p2=table_annual * 100))
                    warnings.append(t(K + "finantarea_long_setata", name=name, symbol=symbol,
                                      p1=manual_annual * 100, rel_text=rel_text, p2=table_long * 100,
                                      p3=table_annual * 100))
            prov.append(FieldSource(used, text, "manual", manual_detail([key]), note))
        elif table_long is not None:
            values["financing_daily_rate"] = -table_long
            prov.append(FieldSource(used, t(K + "cost_pe_zi", p1=-table_long * 100,
                                            p2=-table_long * ANNUALIZE_DAYS * 100), "csv", t(K + "swap_long_din"),
                                    field="swap_long_daily_pct"))
        elif "swap_long_daily_pct" in defaults:
            values["financing_daily_rate"] = -defaults["swap_long_daily_pct"]
            prov.append(FieldSource(used, t(K + "cost_pe_zi",
                                            p1=-defaults['swap_long_daily_pct'] * 100,
                                            p2=-defaults['swap_long_daily_pct'] * ANNUALIZE_DAYS * 100), "profil",
                                    "[defaults.cfd] swap_long_daily_pct"))
        else:
            prov.append(FieldSource(used, t(K + "0_necunoscuta"), "implicit", t(K + "nicio_rata_de"),
                                    t(K + "swap_necunoscut_costul")))
            short.append(t(K + "swap_necunoscut_0"))
            warnings.append(t(K + "rata_de_finantare", name=name, symbol=symbol))
            financing_unknown = True
        if "financing_daily_rate" in values:
            if "swap_days_per_year" in manual:
                values["swap_days_per_year"] = manual["swap_days_per_year"]
            else:
                values["swap_days_per_year"] = broker.swap_days_per_year
            conv = (t(K + "zile_calendaristice_incl") if broker.swap_convention == "calendar" else
                    t(K + "zile_lucratoare") + (t(K + "swap_triplu",
                                           swap_triple_day=broker.swap_triple_day) if broker.swap_triple_day else ""))
            prov.append(FieldSource(t(K + "conventia_swap"), t(K + "zile_taxate_pe",
                                                        values=values['swap_days_per_year'], conv=conv),
                                    "manual" if "swap_days_per_year" in manual else "profil", "[swap]",
                                    t(K + "aproximare_brokerul_isi")))
            swap_note = (t(K + "swap_rata_zilnica", values=values['swap_days_per_year'],
                           conv=conv))
        if table_long is not None:
            prov.append(FieldSource(t(K + "swap_long_tabel"), daily_and_annual(table_long), "csv", csv_detail(),
                                    field="swap_long_daily_pct"))
        if table_short is not None:
            prov.append(FieldSource(t(K + "swap_short_tabel"), daily_and_annual(table_short), "csv", csv_detail(),
                                    t(K + "informativ_analiza_e"), field="swap_short_daily_pct"))
        plat = broker.platform
        lev_prov, lev_warnings, lev_short = _resolve_leverage(broker, spec, symbol, manual, manual_detail(["leverage"]),
                                                              values)
        prov += lev_prov
        warnings += lev_warnings
        short += lev_short
        levels = broker.margin_levels
        for key, label, fallback, source, confirmed in (
            ("margin_closeout_level", t(K + "inchidere_fortata_equity"),
             generic_levels.get("margin_closeout_level", DEFAULT_CLOSEOUT), broker.closeout_level,
             plat.margin_closeout_level if plat is not None else None),
        ):
            if key in manual:
                values[key] = manual[key]
                prov.append(FieldSource(label, num(manual[key], 'g'), "manual", manual_detail([key]),
                                        "" if source is not None or confirmed is not None else t("broker.unconfirmed")))
            elif confirmed is not None:
                assert plat is not None
                values[key] = confirmed
                prov.append(FieldSource(label, num(confirmed, 'g'), "platforma", plat.describe()))
            elif levels is not None and levels.stop_out_level is not None:  # misiunea 30 (B6): Stop Out
                if abs(levels.stop_out_level - DEFAULT_CLOSEOUT) > 1e-12:  # ca la generic: aceeași configurație
                    values[key] = levels.stop_out_level
                prov.append(FieldSource(label, num(levels.stop_out_level, 'g'), "xstation", levels.describe(),
                                        t(K + "stop_out_note")))
            elif source is not None:
                values[key] = source
                prov.append(FieldSource(label, num(source, 'g'), "profil", "[profile]"))
            else:  # misiunea 29: originea „generic” = „implicit generic — verifică la broker”
                if abs(fallback - DEFAULT_CLOSEOUT) > 1e-12:
                    values[key] = fallback
                prov.append(FieldSource(label, num(fallback, 'g'), "generic", t(K + "valoarea_generica_a"),
                                        t(K + "profilul_nu_o",
                                          unconfirmed=t("broker.unconfirmed"))))

        if plat is not None and plat.margin_warning_level is not None:
            prov.append(FieldSource(t(K + "avertizare_de_marja"), num(plat.margin_warning_level, 'g'), "platforma",
                                    plat.describe(), t(K + "informativ_platforma_ave")))
            if (levels is not None and levels.open_restriction_level is not None and levels.margin_call_level
                    is not None and abs(plat.margin_warning_level - levels.open_restriction_level) < 1e-9):
                # misiunea 30 (B6): avertizarea introdusă = pragul de restricție la deschidere, nu Margin Call
                warnings.append(t(K + "warning_is_open_restriction", name=name, warn=plat.margin_warning_level,
                                  call=levels.margin_call_level, source=levels.source,
                                  # valoarea din datele brokerului, ca text cu punct (TOML cere punctul zecimal)
                                  hint=i18n.hint("margin_reconfirm", call=repr(float(levels.margin_call_level)))))
        elif levels is not None and levels.margin_call_level is not None:  # misiunea 30 (B6): Margin Call
            prov.append(FieldSource(t(K + "avertizare_de_marja"), num(levels.margin_call_level, 'g'), "xstation",
                                    levels.describe(), t(K + "informativ_platforma_ave")))
        elif warn_generic is not None:  # misiunea 29: doar din aplicație („Început rapid” / Setări → Avansat)
            prov.append(FieldSource(t(K + "avertizare_de_marja"), num(warn_generic, 'g'), "generic",
                                    t(K + "generic_warning"), t(K + "informativ_platforma_ave")))
        if levels is not None and levels.open_restriction_level is not None:  # informativ: o singură poziție
            prov.append(FieldSource(t(K + "open_restriction"), num(levels.open_restriction_level, 'g'), "xstation",
                                    levels.describe(), t(K + "open_restriction_note")))
        if plat is not None and (today - plat.date).days > max_age_days:
            warnings.append(t(K + "valorile_confirmate_in", name=name,
                              describe=plat.describe(), max_age_days=max_age_days))

    # ---- cantitate, valoare minimă, scara prețului
    if "lot_step" in manual or "fractional_shares" in manual:
        for k in ("lot_step", "fractional_shares"):
            if k in manual:
                values[k] = manual[k]
        step = (num(manual["lot_step"], 'g') if "lot_step" in manual
                else t(K + ("fractionar" if manual.get("fractional_shares") else "intreg")))
        prov.append(FieldSource(t(K + "pas_de_cantitate"), step, "manual",
                                manual_detail(["lot_step", "fractional_shares"])))
    elif spec is not None and spec.lot_size is not None:
        values["lot_step"] = spec.lot_size
        prov.append(FieldSource(t(K + "pas_de_cantitate"), num(spec.lot_size, 'g'), "csv", csv_detail(),
                                field="lot_size"))
    elif link is not None and link.lot_step_units is not None:  # misiunea 30: pasul în loturi × valoarea unui lot
        values["lot_step"] = link.lot_step_units
        prov.append(FieldSource(t(K + "pas_de_cantitate"),
                                _lots_text(link.lot_step_lots, link.lot_step_units, link.units_per_lot), "csv",
                                csv_detail(), t(K + "lots_note"), field="lot_size"))
    elif "quantity_step" in defaults:  # misiunea 15 (A13-32): pasul dat în profil, prioritar față de lot_size
        values["lot_step"] = defaults["quantity_step"]
        prov.append(FieldSource(t(K + "pas_de_cantitate"), num(defaults['quantity_step'], 'g'), "profil",
                                f"[defaults.{kind}] quantity_step"))
    elif "lot_size" in defaults:
        values["lot_step"] = defaults["lot_size"]
        prov.append(FieldSource(t(K + "pas_de_cantitate"), num(defaults['lot_size'], 'g'), "profil",
                                f"[defaults.{kind}] lot_size"))
    else:
        generic = InstrumentConfig(kind).lot_size
        prov.append(FieldSource(t(K + "pas_de_cantitate"), num(generic, 'g'), "implicit",
                                t(K + "valoarea_generica_a_2")))
    if link is not None and link.min_units is not None:  # misiunea 30: ordinul minim (verificat după dimensionare)
        prov.append(FieldSource(t(K + "min_order"), _lots_text(link.min_lots, link.min_units, link.units_per_lot),
                                "csv", csv_detail(), t(K + "min_order_note"), field="lot_size"))
    if spec is not None and spec.min_trade_value is not None:
        values["min_trade_value"] = spec.min_trade_value
        value = num(spec.min_trade_value, 'g')
        value = concat(value, " ", currency) if currency else value
        prov.append(FieldSource(t(K + "valoare_minima_per"), value,
                                "csv", csv_detail(), field="min_trade_value"))
    elif "min_trade_value" in defaults:
        values["min_trade_value"] = defaults["min_trade_value"]
        prov.append(FieldSource(t(K + "valoare_minima_per"), num(defaults['min_trade_value'], 'g'), "profil",
                                f"[defaults.{kind}] min_trade_value"))
    if "price_scale" in manual:
        values["price_scale"] = manual["price_scale"]
        prov.append(FieldSource(t(K + "scara_pretului"), num(manual['price_scale'], 'g'), "manual",
                                manual_detail(["price_scale"])))
    elif spec is not None and spec.price_scale is not None:
        values["price_scale"] = spec.price_scale
        prov.append(FieldSource(t(K + "scara_pretului"), num(spec.price_scale, 'g'), "csv", csv_detail(),
                                field="price_scale"))
    if "ter_annual" in manual:
        values["ter_annual"] = manual["ter_annual"]

    # ---- taxe locale
    charges = []
    for tax in broker.taxes:
        if tax.matches(symbol, kind):
            charges.append(tax.charge())
            doc = use_doc(tax.document)
            if tax.valid_from or tax.retrieved_at:
                doc = replace(doc, key=f"tax:{tax.name}", title=t(K + "taxa", name=tax.name),
                              valid_from=tax.valid_from or doc.valid_from, retrieved_at=tax.retrieved_at or doc.retrieved_at)
                docs[doc.key] = doc
            note = ""
            if tax.condition:
                note = (t(K + "posibil_aplicabila_lista")
                        if tax.list_based else t(K + "aplicata_implicit_condit"))
            prov.append(FieldSource(t(K + "local_tax"), tax.charge().describe(), "profil",
                                    concat("[[taxes]] — ", doc.describe()),
                                    note, field=f"section:taxes:{tax.name}"))
            if (msg := tax.warning(symbol)) is not None:
                warnings.append(concat(f"{name}: ", msg))
    values["taxes"] = tuple(charges)

    # ---- rămase: valori manuale fără regulă de broker intră neschimbate
    for k, v in manual.items():
        if k not in _HANDLED:
            values.setdefault(k, v)
    if not is_cfd:
        for k in ("leverage", "margin_closeout_level", "financing_annual_rate", "financing_daily_rate",
                  "swap_days_per_year"):
            values.pop(k, None)
    config = InstrumentConfig(kind=kind, **values)

    # ---- misiunea 20: profil cu preset → fiecare cost din tabel / profil spune stratul lui (preset <data> / importat)
    if broker.preset is not None:
        prov = [_with_layer(fs, broker, spec, kind) for fs in prov]

    # ---- spread-ul efectiv sub minimul brokerului: avertisment, valoarea NU se schimbă
    below = [(lab, v) for lab, v in effective_spreads(config) if floor is not None and v < floor - 1e-12]
    if below:
        row = prov[spread_row]
        prov[spread_row] = replace(row, note=i18n.join("; ", [x for x in (row.note, t(K + "sub_minimul_brokerului",
                                                                                      floor=_pct(floor))) if x]))
        short.append(t(K + "spread_minim_broker", below=spread_text(below), floor=_pct(floor)))
        warnings.append(t(K + "spread_ul_folosit", name=name, symbol=symbol,
                          below=spread_text(below), origin_label=row.origin_label, floor=_pct(floor)))

    # ---- actualitate
    for doc in docs.values():
        ref = doc.reference_date
        if doc.valid_until is not None and doc.valid_until < today:
            short.append(t(K + "date_de_cost"))
            warnings.append(t(K + "expirat_valabil_pana", name=name, describe=doc.describe(),
                              valid_until=doc.valid_until))
        elif ref is None:
            warnings.append(t(K + "nu_are_data", name=name, p1=doc.title or doc.key))
        elif (today - ref).days > max_age_days:
            short.append(t(K + "date_de_cost_2", days=(today - ref).days))
            warnings.append(t(K + "datele_de_cost", name=name, describe=doc.describe(),
                              days=(today - ref).days, max_age_days=max_age_days))
    spec_notes = linked_notes(spec.notes) if spec is not None and link is not None else (spec.notes if spec else "")
    if spec_notes:
        warnings.append(f"{name}: {symbol}: {spec_notes}")
        short.append(spec_notes)
    if spec is not None and spec.close_only:  # primul, înaintea oricărui alt avertisment
        warnings.insert(0, close_only_warning(name, symbol))
        short.insert(0, t(K + "doar_inchidere_close"))
    # ---- override-urile de cost (bannerul): fiecare, cu sursa și dacă schimbă ceva față de rezolvarea fără ele
    overrides: tuple[ManualOverride, ...] = ()
    cost_keys = [k for k in manual if k in override_labels()]
    if cost_keys:
        plain = resolve_instrument_config(symbol, broker, {}, kind=kind, today=today, max_age_days=max_age_days,
                                          generic=generic_levels).config
        overrides = tuple(ManualOverride(k, manual[k], where_manual.get(k, t(K + "setari")),
                                         _effect(k, config) == _effect(k, plain)) for k in cost_keys)
    plat_warning = broker.platform.margin_warning_level if broker.platform is not None else None
    if plat_warning is None and broker.margin_levels is not None:  # misiunea 30 (B6): Margin Call-ul brokerului
        plat_warning = broker.margin_levels.margin_call_level
    return ResolvedInstrument(config, broker.name, broker.display_name, symbol, kind, currency, broker.account_currency,
                              spec, tuple(prov), tuple(dict.fromkeys(warnings)), tuple(docs.values()), spread_is_floor,
                              tuple(dict.fromkeys(short)), floor, bool(below), swap_note, overrides,
                              broker.dividend_rule(symbol, kind, spec.category if spec is not None else None, currency),
                              broker.dividends_shares,
                              (plat_warning if plat_warning is not None else warn_generic) if is_cfd else None,
                              shares_withholding_rates(broker), profile_status(broker), link,
                              link.min_units if link is not None else None,
                              financing_unknown=financing_unknown, row_currency=row_currency,
                              dividend_gap=broker.dividend_gap(symbol, kind, spec.category if spec is not None else None,
                                                               currency))


#: Nota importatorului XTB pentru CFD-urile care nu sunt pe acțiuni (date, în română): falsă pentru un rând legat de
#: o serie Yahoo, iar volumul în loturi apare în rândurile „Pas de cantitate” / „Ordin minim” (misiunea 30).
_UNLINKED_NOTE = re.compile(r"simbol XTB fără corespondent Yahoo automat; volum în loturi \(valoare nominală: [^)]*\)"  # i18n: date
                            r"(; )?")


def linked_notes(notes: str) -> str:
    """Observațiile rândului fără nota „fără corespondent Yahoo automat” (rândul e legat)."""
    return _UNLINKED_NOTE.sub("", notes or "").strip("; ").strip()


def series_text(link: symbol_links.SymbolLink) -> str:
    """Ce e seria Yahoo față de instrumentul brokerului (indicele cash, contractul cel mai apropiat, altă sursă)."""
    specific = f"broker.series.{link.asset_class}_{link.basis}"
    return t(specific) if i18n.has(specific) else t(f"broker.series.{link.basis}")


#: Misiunea 41 (F2): valorile stabile pe care programul le scrie în fișierele profilului în locul unei propoziții
#: traduse (înainte: propoziția în limba de la scriere → în engleză, rândul „Profil de broker” avea o propoziție
#: română). ``cod → (cheia textului afișat, cheile vechi)``. La citire (:func:`source_text`) un cod SAU o propoziție
#: veche (orice șablon al acestor chei, în orice limbă și ediție) devin textul în limba curentă; altceva (scris de mână)
#: rămâne cum e. Fișierele existente nu se rescriu. ``app:xtb_import`` = sursa literală a importatorului XTB
#: (``brokers/importers/xtb_pdf.py``, o dată în română): recunoscută după textul cheii afișate.
SOURCE_CODES: dict[str, tuple[str, ...]] = {
    "app:account_wizard": ("broker.source.account_wizard", "wizard.confirm_source"),
    "app:profile_wizard": ("broker.source.profile_wizard", "profile_wizard.source"),
    "app:quick_start": ("broker.source.quick_start", "wizard.generic_profile.source"),
    "app:xtb_import": ("broker.source.xtb_import",),
    "app:generic_broker": ("broker.source.generic_broker", "wizard.generic_profile.name"),
    "app:wizard_costs": ("broker.source.wizard_costs", "app.wizard_costs.introdus_de_utilizator"),  # misiunea 43
}
CONFIRM_SOURCE_CODE = "app:account_wizard"


def source_code(raw: object) -> str | None:
    """Codul unei surse / al unui nume scris de program (codul însuși sau o propoziție veche), altfel ``None``."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if s in SOURCE_CODES:
        return s
    return next((code for code, keys in SOURCE_CODES.items()
                 if any(s == x.strip() for k in keys for x in i18n.all_templates(k))), None)


def source_text(raw: str, flat: bool = False) -> str:
    """Textul afișat al unei surse (sau al numelui profilului generic): un cod / o propoziție veche → în limba curentă
    (``i18n.Text``, deci se poate reface în altă limbă); orice alt text → neschimbat. ``flat`` = forma fără paranteze
    proprii (starea profilului, care o pune deja între paranteze); altfel forma întreagă, aceeași cu propoziția scrisă
    înainte (detaliul proveniențelor rămâne identic în limba în care a fost scris)."""
    code = source_code(raw)
    if code is None:
        return raw
    keys = SOURCE_CODES[code]
    return t(keys[0] if flat else keys[-1])


def _source_flat(raw: str) -> str:
    """Sursa confirmării în starea profilului: textul programului (fără paranteze proprii) sau textul de mână fără
    parantezele lui (:func:`_flat`)."""
    return source_text(raw, flat=True) if source_code(raw) is not None else _flat(raw)


def _flat(text: str) -> str:
    """Sursa confirmării fără paranteze proprii — în starea profilului apare deja între paranteze (misiunea 29,
    C7: „(confirmat de utilizator în contul propriu (asistentul de broker))”)."""
    return re.sub(r"\s*\(([^()]*)\)", r", \1", text).strip()


def profile_status(profile: BrokerProfile) -> str:
    """Starea profilului, pe un rând (antetul fiecărui raport): datele documentelor, de unde vin tabelele și dacă
    valorile din cont (levier, praguri de marjă) au fost confirmate de utilizator."""
    dates = sorted(d.valid_from for d in profile.documents.values() if d.valid_from)
    if dates:
        span = (t("broker.profile_status.one_date", first=dates[0]) if dates[0] == dates[-1]
                else t("broker.profile_status.span", first=dates[0], last=dates[-1]))
        docs = t("broker.profile_status.documente_in_vigoare", span=span)
    else:
        docs = t("broker.profile_status.fara_data_documentelor")
    if profile.retrieved_at is not None:
        docs = concat(docs, t("broker.profile_status.preluate_la", retrieved_at=profile.retrieved_at))
    origin = t("broker.profile_status.tabele_primite_de") if profile.received else ""
    plat = profile.platform
    if profile.preset is not None and profile.preset.has_margins:  # misiunea 21: marjele pe instrument, din preset
        if plat is not None and plat.leverage_cfd is not None:
            lev = t("broker.profile_status.lev_confirmed_over_table", date=plat.date, source=_source_flat(plat.source))
        else:
            lev = t("broker.profile_status.margins_table", date=profile.preset.margins_effective_from)
        if plat is not None and (plat.margin_closeout_level is not None or plat.margin_warning_level is not None):
            levels = t("broker.profile_status.levels_confirmed", date=plat.date, source=_source_flat(plat.source))
        elif profile.closeout_level is not None:
            levels = t("broker.profile_status.levels_profile")
        else:
            levels = t("broker.profile_status.levels_unconfirmed")
        conf = t("broker.profile_status.conf_two", first=lev, second=levels)
    elif plat is not None and (plat.leverage_cfd is not None or plat.margin_closeout_level is not None):
        conf = t("broker.profile_status.levier_si_praguri", date=plat.date, source=_source_flat(plat.source))
    elif profile.leverage or profile.closeout_level is not None:
        conf = t("broker.profile_status.levierul_si_pragurile")
    else:
        conf = t("broker.profile_status.levierul_si_pragurile_2")
    return t("broker.profile_status.line", name=profile.display_name, docs=docs, origin=origin, conf=conf)


def shares_withholding_rates(broker: BrokerProfile) -> dict[str, WithholdingRate]:
    """Ratele de reținere la acțiuni reale, pe țară: cele din documente (``documentat``, cu documentul) + cele din
    ``platform.toml`` (starea și sursa date acolo). O țară nu poate fi în ambele (verificat la încărcare)."""
    out: dict[str, WithholdingRate] = {}
    policy = broker.dividends_shares
    if policy is not None:
        doc = broker.documents.get(policy.document) if policy.document else None
        where = f"{broker.display_name}: {doc.title or doc.key}" if doc is not None else broker.display_name
        out.update({c: WithholdingRate(r, "documentat", where) for c, r in policy.examples.items()})
    if broker.platform is not None:
        out.update(broker.platform.dividend_withholding_shares)
    return out


# --------------------------------------------------------------------------- #
# Text comun (raport, prompt, consolă, aplicație)
# --------------------------------------------------------------------------- #


def provenance_table(res: ResolvedInstrument) -> tuple[list[str], list[list[str]]]:
    """Tabelul proveniențelor: valoarea, proveniența, sursa și observațiile fiecărui cost."""
    return list(provenance_head()), [[f.label, f.value, f.origin_label, f.detail, f.note] for f in res.provenance]


def provenance_lines(res: ResolvedInstrument) -> list[str]:
    """Rezumatul: brokerul, data datelor de cost și documentele folosite."""
    K = "broker.provenance_lines."  # cheile din catalog ale funcției
    date = res.data_date
    lines = [t(K + "broker_profilul_cont", broker_label=res.broker_label, broker=res.broker,
               account_currency=res.account_currency, symbol=res.symbol,
               kind=instrument.KIND_LABELS.get(res.kind, res.kind))
             + (t(K + "in_tabel_la", row=res.spec.row) if res.spec is not None else t(K + "lipsa_din_tabelul"))
             + "."]
    lines.append(t(K + "data_datelor_de") + (t(K + "cea_mai_veche", date=date) if date
                                             else t(K + "necunoscuta")) + ".")
    lines += [concat(t(K + "document", describe=d.describe()), (concat(" — ", source_text(d.source)) if d.source else ""))
              for d in res.documents]  # misiunea 41 (F2): sursa scrisă de program, în limba curentă
    if res.swap_note:
        lines.append(res.swap_note)
    lines.append(t("broker.disclaimer"))
    return lines


# --------------------------------------------------------------------------- #
# Integrare cu linia de comandă
# --------------------------------------------------------------------------- #
def instrument_for_args(args: argparse.Namespace, symbol: str, today: dt.date | None = None, *,
                        quote_currency: str | None = None, source_currency: str | None = None,
                        ) -> tuple[InstrumentConfig, list[str], ResolvedInstrument | None]:
    """``(configurație, mesaje, rezolvare)``: cu ``--broker`` din profil (valorile date de utilizator au prioritate),
    altfel exact ca ``instrument.instrument_from_args``.

    Raises:
        BrokerError, ValueError: profil invalid, valori invalide.
    """
    from instrument import instrument_from_args

    name = getattr(args, "broker", None)
    if not name:
        cfg, notices = instrument_from_args(args)
        return cfg, notices, None
    profile = load_broker(name, getattr(args, "brokers_dir", None) or DEFAULT_BROKERS_DIR)
    kind, manual, origin, source = manual_values_from_args(args)
    max_age = getattr(args, "broker_max_age_days", None) or DEFAULT_MAX_AGE_DAYS
    res = resolve_instrument_config(symbol, profile, manual, kind=kind, override_origin=origin, today=today,
                                    max_age_days=max_age, quote_currency=quote_currency,
                                    source_currency=source_currency)
    notices = []
    if getattr(args, "instrument", None) is None:
        notices.append(t("broker.instrument_for_args.tipul_instrumentului_nu", default_kind=DEFAULT_KIND,
                         label=res.config.label, source=source))
    if not res.config.has_costs:
        notices.append(not_configured(res.config.is_cfd))
    return res.config, notices, res


# --------------------------------------------------------------------------- #
# TOML (pentru importatori): serializare simplă a structurii profilului
# --------------------------------------------------------------------------- #
def _toml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        if math.isnan(value):
            raise ValueError(t("broker.toml_scalar.toml_nan_nu"))
        return repr(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_scalar(v) for v in value) + "]"
    if isinstance(value, Mapping):
        return "{ " + ", ".join(f"{_toml_key(k)} = {_toml_scalar(v)}" for k, v in value.items()) + " }"
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{text}"'


def _toml_key(key: Any) -> str:
    """O cheie TOML: „bare” dacă are doar litere ASCII, cifre, „_” și „-”, altfel între ghilimele (ex. ``"acțiuni"``)."""
    text = str(key)
    return text if re.fullmatch(r"[A-Za-z0-9_-]+", text) else _toml_scalar(text)


def toml_dumps(data: Mapping[str, Any], header: str = "", comments: Mapping[str, str] | None = None) -> str:
    """TOML pentru un dicționar cu: scalari/date/liste la nivel de secțiune, secțiuni (un nivel de subsecțiuni)
    și liste de tabele (``[[x]]``). ``comments`` = comentariu deasupra secțiunii (cheia = numele secțiunii)."""
    comments = comments or {}
    out = [f"# {line}" if line else "#" for line in header.splitlines()]

    def emit_table(path: str, table: Mapping[str, Any], array: bool = False) -> None:
        scalars = {k: v for k, v in table.items() if not isinstance(v, Mapping) or _inline(v)}
        subtables = {k: v for k, v in table.items() if isinstance(v, Mapping) and not _inline(v)}
        if out:
            out.append("")
        if path in comments:
            out.extend(f"# {line}" for line in comments[path].splitlines())
        out.append(f"[[{path}]]" if array else f"[{path}]")
        out.extend(f"{_toml_key(k)} = {_toml_scalar(v)}" for k, v in scalars.items())
        for k, v in subtables.items():
            emit_table(f"{path}.{k}", v)

    for key, value in data.items():
        if isinstance(value, Mapping):
            emit_table(key, value)
        elif isinstance(value, list) and value and all(isinstance(v, Mapping) for v in value):
            for item in value:
                emit_table(key, item, array=True)
        else:
            out.append(f"{_toml_key(key)} = {_toml_scalar(value)}")
    return "\n".join(out).strip("\n") + "\n"


def _inline(table: Mapping[str, Any]) -> bool:
    """Tabelele mici doar cu scalari se scriu inline (ex. ``cfd = { pct = 0.004, on = "pnl" }``)."""
    return bool(table) and len(table) <= 3 and all(not isinstance(v, (Mapping, list, tuple)) for v in table.values())


def origin_labels() -> dict:
    """ORIGIN_LABELS (în limba curentă)."""
    return {
        'manual': t("broker.origin_labels.manual"),
        'csv': t("broker.origin_labels.csv"),
        'minim': t("broker.origin_labels.minim"),
        'derivat': t("broker.origin_labels.derivat"),
        'derivat_cfd': t("broker.origin_labels.derivat_cfd"),
        'platforma': t("broker.origin_labels.platforma"),
        'xstation': t("broker.origin_labels.xstation"),
        'profil': t("broker.origin_labels.profil"),
        'implicit': t("broker.origin_labels.implicit"),
        'generic': t("broker.origin_labels.generic"),
    }


def override_labels() -> dict:
    """Cheile de cost (plus levierul și închiderea forțată) listate în banner, cu eticheta lor (în limba curentă)."""
    return {
        'spread_pct': t("broker.override_labels.spread_pct"),
        'spread_entry_pct': t("broker.override_labels.spread_entry_pct"),
        'spread_exit_pct': t("broker.override_labels.spread_exit_pct"),
        'spread_stress_pct': t("broker.override_labels.spread_stress_pct"),
        'commission_pct': t("broker.override_labels.commission_pct"),
        'commission_min_eur': t("broker.override_labels.commission_min_eur"),
        'commission_fixed_eur': t("broker.override_labels.commission_fixed_eur"),
        'commission_threshold_eur': t("broker.override_labels.commission_threshold_eur"),
        'commission_pct_above': t("broker.override_labels.commission_pct_above"),
        'commission_min_above_eur': t("broker.override_labels.commission_min_above_eur"),
        'monthly_turnover_eur': t("broker.override_labels.monthly_turnover_eur"),
        'financing_annual_rate': t("broker.override_labels.financing_annual_rate"),
        'financing_daily_rate': t("broker.override_labels.financing_daily_rate"),
        'swap_days_per_year': t("broker.override_labels.swap_days_per_year"),
        'fx_fee_pct': t("broker.override_labels.fx_fee_pct"),
        'fx_fee_on': t("broker.override_labels.fx_fee_on"),
        'leverage': t("broker.override_labels.leverage"),
        'margin_closeout_level': t("broker.override_labels.margin_closeout_level"),
        'shares_spread_pct': t("broker.override_labels.shares_spread_pct"),
    }


def _spread_labels() -> dict:
    """_SPREAD_LABELS (în limba curentă)."""
    return {
        'spread_pct': t("broker._spread_labels.spread_pct"),
        'spread_entry_pct': t("broker._spread_labels.spread_entry_pct"),
        'spread_exit_pct': t("broker._spread_labels.spread_exit_pct"),
        'spread_stress_pct': t("broker._spread_labels.spread_stress_pct"),
    }


def provenance_head() -> tuple[str, ...]:
    """PROVENANCE_HEAD (în limba curentă)."""
    return (
        t("broker.provenance_head.0"),
        t("broker.provenance_head.1"),
        t("broker.provenance_head.2"),
        t("broker.provenance_head.3"),
        t("broker.provenance_head.4"),
    )


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "ORIGIN_LABELS": origin_labels,
    "_PCT_HINT": "broker._pct_hint",
    # CLOSE_ONLY_PREFIX: Începutul avertismentului pentru instrumentele „close only” (primul avertisment, peste tot)
    "CLOSE_ONLY_PREFIX": "alerts.match.close_only",
    # UNCONFIRMED: Observația pentru o valoare pe care documentele brokerului (profilul) nu o dau: levierul, închiderea
    "UNCONFIRMED": "broker.unconfirmed",
    # UNKNOWN_MARKET: Marcajul spread-urilor nedate de utilizator: minimul brokerului la CFD, 0 la acțiunile reale
    "UNKNOWN_MARKET": "broker.unknown_market",
    "OVERRIDE_LABELS": override_labels,
    # SAME_AS_DEFAULT: Marcajul unui override egal cu valoarea folosită fără el
    "SAME_AS_DEFAULT": "broker.same_as_default",
    "_SPREAD_LABELS": _spread_labels,
    "DISCLAIMER": "broker.disclaimer",
    "PROVENANCE_HEAD": provenance_head,
})


__all__ = ["_spread_labels", "ANNUALIZE_DAYS", "BrokerError", "BrokerProfile", "CommissionRule", "country_of",
           "daily_and_annual", "DEFAULT_BROKERS_DIR", "DEFAULT_MAX_AGE_DAYS", "effective_spreads", "FieldSource",
           "FINANCING_TOLERANCE", "FxFeeRule", "INSTRUMENT_COLUMNS", "instrument_for_args", "InstrumentSpec",
           "list_brokers", "load_broker", "origin_labels", "override_labels", "parse_instruments", "parse_profile",
           "pct_text", "provenance_head", "provenance_lines", "provenance_table", "read_instruments_csv",
           "relative_difference", "resolve_instrument_config", "ResolvedInstrument", "SourceDocument", "spread_text",
           "symbol_keys", "SymbolKeys", "has_yahoo_form", "TaxRule", "toml_dumps", "with_spread_floor", "write_instruments_csv"]
