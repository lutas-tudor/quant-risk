"""symbol_links.py — legătura dintre simbolurile Yahoo și numele instrumentelor la broker (misiunea 30, B2 / I13).

Presetul XTB are moneda, marja, swap-ul și specificațiile indicilor, valutelor, mărfurilor și cripto sub numele XTB
(``DE40``, ``EURUSD``, ``BITCOIN``), iar prețurile vin de la Yahoo sub alte nume (``^GDAXI``, ``EURUSD=X``,
``BTC-USD``). Fără legătură, ``^GDAXI`` primea „monedă necunoscută”, minimul de spread al CFD-urilor pe acțiuni, swap 0
și o taxă de conversie „conservatoare”, iar ``DE40`` tastat nu avea date de preț.

Tabelul ``symbol_map.csv`` stă în folderul presetului (``brokers/adapters/<broker>/preset_ro/``; ca tot presetul, nu
intră în exportul public), scris de mână și verificat la încărcare — nicio legătură nu se ghicește:

* ``yahoo`` — simbolul seriei de preț (unic în tabel);
* ``broker_symbol`` — rândul CFD din ``instruments.csv`` al presetului (trebuie să existe, cu moneda cunoscută);
* ``asset_class`` — ``index`` / ``forex`` / ``commodity`` / ``crypto``;
* ``basis`` — ``same`` (aceeași piață: cursul spot), ``futures`` (seria Yahoo și CFD-ul brokerului urmăresc contracte
  diferite: indicele cash față de futures, contractul cel mai apropiat cu salturi la rulare), ``venue`` (același activ,
  prețul altei surse) → la ``futures`` / ``venue`` raportul spune că diferențele de bază sunt posibile;
* ``typed_alias`` — ``yes`` = numele brokerului tastat (``DE40``) aduce seria Yahoo (``^GDAXI``); doar pentru nume pe
  care Yahoo nu le are (verificat la scrierea tabelului: un nume de CFD pe marfă poate fi la Yahoo o acțiune);
  ``no`` (misiunea 31: un CFD pe marfă al cărui nume e la Yahoo altă acțiune) = numele tastat rămâne simbolul Yahoo,
  cu nota :func:`shadowed_note`;
* ``yahoo_currency`` — moneda seriei în metadatele Yahoo, la scrierea tabelului; trebuie să fie moneda rândului
  brokerului, altfel legătura e respinsă (o sumă convertită cu moneda greșită ar fi greșită cu un ordin de mărime);
* ``notes`` — observații pentru cine întreține tabelul (nu apar în rapoarte).

Pașii de cantitate vin din ``cfd_specs.csv`` al presetului: valoarea unui lot („Nivelul Instrumentului * EUR 35” → 35
unități ale prețului, „EUR 100 000” → 100 000 de unități ale monedei de bază), pasul și ordinul minim în loturi →
în unitățile programului (prețul × cantitatea = valoarea poziției).

Doar biblioteca standard: modulul e importat de ``currency`` și ``data_manager`` (``broker`` îi importă pe amândoi).
``QUANT_RISK_PRESETS=off`` = fără legături, ca fără preset.
"""

from __future__ import annotations

import csv
import logging
import math
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

logger = logging.getLogger(__name__)

LINK_FILE = "symbol_map.csv"
LINK_COLUMNS: tuple[str, ...] = ("yahoo", "broker_symbol", "asset_class", "basis", "typed_alias", "yahoo_currency",
                                 "notes")
ASSET_CLASSES: tuple[str, ...] = ("index", "forex", "commodity", "crypto")
BASES: tuple[str, ...] = ("same", "futures", "venue")
#: Ca în ``broker`` (folderul adaptoarelor, al presetului și variabila care îl oprește); ``broker.ADAPTERS_DIR``,
#: dacă modulul e încărcat, are prioritate (testele îl înlocuiesc).
DEFAULT_ADAPTERS_DIR = Path(__file__).resolve().parent / "brokers" / "adapters"
PRESET_DIRNAME = "preset_ro"
PRESET_ENV = "QUANT_RISK_PRESETS"
INSTRUMENTS_FILE = "instruments.csv"
CFD_SPECS_FILE = "cfd_specs.csv"
#: Categoriile presetului care nu sunt acțiuni (date: valorile din ``instruments.csv``).
NON_SHARE_CATEGORIES: tuple[str, ...] = ("valute", "indici", "mărfuri", "criptoactive")  # i18n: date
_NUMBER_AT_END = re.compile(r"([0-9][0-9 .,]*)\s*$")


@dataclass(frozen=True)
class SymbolLink:
    """O legătură verificată: seria Yahoo ``yahoo`` ↔ instrumentul ``broker_symbol`` al brokerului ``broker``."""

    broker: str
    yahoo: str
    broker_symbol: str
    asset_class: str
    basis: str
    typed_alias: bool
    currency: str
    description: str = ""
    units_per_lot: float | None = None  # unitățile programului într-un lot (din specificațiile brokerului)
    lot_step_lots: float | None = None
    min_lots: float | None = None

    @property
    def same_series(self) -> bool:
        """Seria Yahoo e chiar prețul instrumentului (valute spot): fără avertismentul de bază."""
        return self.basis == "same"

    @property
    def lot_step_units(self) -> float | None:
        if self.lot_step_lots is None or self.units_per_lot is None:
            return None
        return _clean(self.lot_step_lots * self.units_per_lot)

    @property
    def min_units(self) -> float | None:
        if self.min_lots is None or self.units_per_lot is None:
            return None
        return _clean(self.min_lots * self.units_per_lot)


@dataclass(frozen=True)
class LinkTable:
    """Legăturile tuturor brokerilor cu preset, plus problemele găsite la încărcare (o legătură invalidă lipsește)."""

    links: tuple[SymbolLink, ...]
    problems: tuple[str, ...]
    #: Numele brokerului → numele rândurilor CFD care nu sunt acțiuni (pentru sugestia din „instrument negăsit”).
    non_share_names: Mapping[str, Mapping[str, str]]


def _clean(x: float) -> float:
    """Produsul fără zgomotul împărțirii (0,01 × 35 = 0,35, nu 0,35000000000000003)."""
    return float(f"{x:.12g}")


def _norm(symbol: str) -> str:
    return symbol.strip().upper().rstrip("*")


def adapters_dir() -> Path:
    mod = sys.modules.get("broker")
    return Path(getattr(mod, "ADAPTERS_DIR", DEFAULT_ADAPTERS_DIR))


def presets_off() -> bool:
    return os.environ.get(PRESET_ENV, "").strip().lower() == "off"


def lot_units(nominal: str) -> float | None:
    """Unitățile programului într-un lot, din „valoarea unui lot” a specificațiilor (ultimul număr din text)."""
    m = _NUMBER_AT_END.search(nominal or "")
    if not m:
        return None
    digits = m.group(1).replace(" ", "").replace(",", "")
    try:
        value = float(digits)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _float(text: str | None) -> float | None:
    try:
        value = float((text or "").strip())
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return [{k: (v or "").strip() for k, v in row.items() if k} for row in csv.DictReader(fh)]


def _load_broker(name: str, directory: Path, problems: list[str]) -> tuple[list[SymbolLink], dict[str, str]]:
    rows = {(r.get("symbol", "").upper(), r.get("kind", "")): r for r in _read_csv(directory / INSTRUMENTS_FILE)}
    non_share = {sym: r.get("category", "") for (sym, kind), r in rows.items()
                 if kind == "cfd" and r.get("category", "") in NON_SHARE_CATEGORIES}
    specs_path = directory / CFD_SPECS_FILE
    specs = {r.get("symbol", "").upper(): r for r in _read_csv(specs_path)} if specs_path.is_file() else {}
    path = directory / LINK_FILE
    if not path.is_file():
        return [], non_share
    out: list[SymbolLink] = []
    seen_yahoo: set[str] = set()
    seen_alias: set[str] = set()
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in LINK_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            problems.append(f"{name}/{LINK_FILE}: missing columns {missing}")
            return [], non_share
        for line, raw in enumerate(reader, start=2):
            r = {k: (v or "").strip() for k, v in raw.items() if k}
            where = f"{name}/{LINK_FILE}:{line}"
            yahoo, sym = r["yahoo"].upper(), r["broker_symbol"].upper()
            cls, basis, alias = r["asset_class"], r["basis"], r["typed_alias"].lower()
            errs = []
            if not yahoo or not sym:
                errs.append("empty yahoo / broker_symbol")
            if cls not in ASSET_CLASSES:
                errs.append(f"asset_class {cls!r} not in {ASSET_CLASSES}")
            if basis not in BASES:
                errs.append(f"basis {basis!r} not in {BASES}")
            if alias not in ("yes", "no"):
                errs.append(f"typed_alias {alias!r} must be yes / no")
            if yahoo in seen_yahoo:
                errs.append(f"duplicate yahoo symbol {yahoo}")
            spec = rows.get((sym, "cfd"))
            if spec is None:
                errs.append(f"{sym} is not a CFD row of {INSTRUMENTS_FILE}")
            currency = (spec or {}).get("currency", "").upper()
            if spec is not None and not currency:
                errs.append(f"{sym}: the broker row has no currency")
            if spec is not None and currency and r["yahoo_currency"].upper() != currency:
                errs.append(f"{yahoo} is quoted in {r['yahoo_currency'] or '?'} at Yahoo, {sym} in {currency}")
            if alias == "yes" and sym in seen_alias:
                errs.append(f"{sym} is the typed alias of two Yahoo symbols")
            if errs:
                problems.append(f"{where}: " + "; ".join(errs))
                continue
            assert spec is not None
            seen_yahoo.add(yahoo)
            if alias == "yes":
                seen_alias.add(sym)
            cfd = specs.get(sym, {})
            out.append(SymbolLink(name, yahoo, sym, cls, basis, alias == "yes", currency, spec.get("description", ""),
                                  lot_units(cfd.get("nominal", "")), _float(cfd.get("lot_step")),
                                  _float(cfd.get("min_order_lots"))))
    return out, non_share


_LOCK = threading.Lock()
_CACHE: dict[tuple[str, bool], LinkTable] = {}


def table() -> LinkTable:
    """Toate legăturile (o dată pe folderul adaptoarelor; :func:`clear_cache` după ce un test scrie fișiere)."""
    key = (str(adapters_dir()), presets_off())
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            return hit
        links: list[SymbolLink] = []
        problems: list[str] = []
        names: dict[str, dict[str, str]] = {}
        root = Path(key[0])
        if not key[1] and root.is_dir():
            for directory in sorted(p for p in root.iterdir() if (p / PRESET_DIRNAME / INSTRUMENTS_FILE).is_file()):
                found, non_share = _load_broker(directory.name, directory / PRESET_DIRNAME, problems)
                links += found
                names[directory.name] = non_share
        for p in problems:
            logger.warning("symbol links: %s", p)
        result = LinkTable(tuple(links), tuple(problems), names)
        _CACHE[key] = result
        return result


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def links(broker: str | None = None) -> tuple[SymbolLink, ...]:
    return tuple(link for link in table().links if broker is None or link.broker == broker)


def link_for(symbol: str, broker: str | None = None) -> SymbolLink | None:
    """Legătura pentru ``symbol`` (simbolul Yahoo sau numele brokerului cu ``typed_alias``); ``None`` dacă nu e legat.
    ``broker`` = doar tabelul acelui broker (altfel primul broker care îl are, în ordinea numelui)."""
    sym = _norm(symbol)
    if not sym:
        return None
    candidates = links(broker)
    for link in candidates:
        if link.yahoo == sym:
            return link
    for link in candidates:
        if link.typed_alias and link.broker_symbol == sym:
            return link
    return None


def data_symbol(symbol: str) -> str:
    """Simbolul Yahoo pentru un nume de broker tastat (``DE40`` → ``^GDAXI``); altfel simbolul, neschimbat."""
    sym = _norm(symbol)
    for link in links():
        if link.typed_alias and link.broker_symbol == sym:
            return link.yahoo
    return symbol


def typed_alias_of(symbol: str) -> SymbolLink | None:
    """Legătura dacă ``symbol`` e chiar numele brokerului tastat (nu simbolul Yahoo)."""
    sym = _norm(symbol)
    return next((link for link in links() if link.typed_alias and link.broker_symbol == sym), None)


def shadowed_name(symbol: str) -> SymbolLink | None:
    """Misiunea 31: legătura dacă ``symbol`` e numele brokerului FĂRĂ alias tastat (``typed_alias = no``): la Yahoo
    numele e alt instrument (un CFD pe marfă și o acțiune cu aceeași formă Yahoo), deci analiza rămâne pe seria
    Yahoo, iar :func:`shadowed_note` arată simbolul Yahoo al CFD-ului (contractul futures)."""
    sym = _norm(symbol)
    return next((link for link in links() if not link.typed_alias and link.broker_symbol == sym), None)


def shadowed_note(symbol: str) -> str | None:
    """„X e la Yahoo alt instrument decât CFD-ul brokerului X (marfa) … Pentru marfă folosește simbolul futures.”
    (aplicația și linia de comandă, ca nota numelui tastat); ``None`` dacă ``symbol`` nu e un astfel de nume."""
    link = shadowed_name(symbol)
    if link is None:
        return None
    from i18n import t  # doar biblioteca standard; aici, ca modulul să rămână fără dependențe la import

    what = link.description[:1].lower() + link.description[1:] if link.description else link.broker_symbol
    return t("symbols.shadowed", typed=_norm(symbol), broker=link.broker.upper(), what=what, yahoo=link.yahoo)


def currency_of(symbol: str) -> str | None:
    """Moneda instrumentului legat (din rândul brokerului); ``None`` dacă simbolul nu e legat."""
    link = link_for(symbol)
    return link.currency if link is not None else None


def unlinked_broker_name(symbol: str) -> tuple[str, str] | None:
    """``(broker, categorie)`` dacă ``symbol`` e numele unui CFD (indice / valută / marfă / cripto) din presetul unui
    broker, fără legătură spre Yahoo; altfel ``None`` (pentru mesajul „instrument negăsit”)."""
    sym = _norm(symbol)
    if any(link.broker_symbol == sym for link in links()):  # legat (cu alias tastat sau fără)
        return None
    for name, rows in sorted(table().non_share_names.items()):
        if sym in rows:
            return name, rows[sym]
    return None


def yahoo_symbols(link_set: Iterable[SymbolLink] | None = None) -> list[str]:
    return [link.yahoo for link in (links() if link_set is None else link_set)]


__all__ = ["ASSET_CLASSES", "BASES", "LINK_COLUMNS", "LINK_FILE", "LinkTable", "SymbolLink", "clear_cache",
           "currency_of", "data_symbol", "link_for", "links", "lot_units", "shadowed_name", "shadowed_note", "table",
           "typed_alias_of", "unlinked_broker_name", "yahoo_symbols"]
