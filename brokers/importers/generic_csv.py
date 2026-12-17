"""Importator generic: orice CSV sau Excel al unui broker → ``instruments.csv`` standard, cu maparea coloanelor într-un
``mapping.toml``.

Rulare (din directorul proiectului)::

    python -m brokers.importers.generic_csv specificatii.csv --mapping brokers/example/mapping.toml \\
        --out brokers/brokerul_meu/instruments.csv [--merge]

Formatul ``mapping.toml`` (exemplu complet, cu date fictive: ``brokers/example/mapping.toml``)::

    [source]
    format = "csv"            # "csv" sau "excel" (implicit după extensie)
    sheet = "Acțiuni"         # doar Excel (implicit prima foaie)
    delimiter = ";"           # doar CSV (implicit ",")
    decimal = ","             # separatorul zecimal din fișier (implicit ".")
    encoding = "utf-8"        # doar CSV
    skip_rows = 0             # rânduri de sărit înaintea antetului

    [constants]               # aceeași valoare pe toate rândurile
    kind = "cfd"
    source = "specs"          # cheia documentului din [[documents]] al profilului

    [columns]                 # câmp standard = coloana din fișier, sau tabel cu opțiuni
    symbol = "Instrument"
    currency = "Monedă"
    spread_floor_pct = { column = "Markup", unit = "percent" }       # „0,20%” → 0.002
    swap_long_daily_pct = { column = "Swap long", unit = "percent" }
    min_trade_value = "Valoare minimă"                              # „45 EUR” → 45
    shortable = { column = "Short", true = ["Da"], false = ["Nu"] }
    symbol_suffix = ".DE"     # opțional: adăugat la simbolurile fără sufix (doar pentru symbol)

Unitățile (``unit``): ``fraction`` (implicit, valoarea e deja fracție), ``percent`` (÷ 100), ``bp`` (÷ 10 000).
Opțional ``scale`` = un multiplicator suplimentar (ex. ``scale = -1`` dacă brokerul dă costul swap-ului pozitiv).
Numerele pot conține ``%``, spații, separatori de mii și un cod de monedă la final (``45 EUR``).

Rezultatul trece prin aceeași validare ca la încărcare (``broker.parse_instruments``); rândurile invalide sunt raportate
cu numărul rândului din fișierul-sursă și nu se scriu. ``--merge`` păstrează rândurile existente din ``--out``
(cele cu același simbol și tip sunt înlocuite).
"""

from __future__ import annotations

import argparse
import math
import numbers
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import pandas as pd

from brokers.importers.history import record_import
from broker import (
    INSTRUMENT_COLUMNS,
    OPTIONAL_COLUMNS,
    REQUIRED_COLUMNS,
    InstrumentSpec,
    parse_instruments,
    read_instruments_csv,
    symbol_keys,
    write_instruments_csv,
)
from console import ensure_utf8_stdio
from i18n import t

UNITS: dict[str, float] = {"fraction": 1.0, "percent": 0.01, "bp": 0.0001}
NUMERIC_FIELDS: tuple[str, ...] = (
    "lot_size", "min_trade_value", "spread_floor_pct", "spread_entry_pct", "spread_exit_pct", "spread_stress_pct",
    "swap_long_daily_pct", "swap_short_daily_pct", "fx_fee_pct", "price_scale",
)
_SOURCE_KEYS = ("format", "sheet", "delimiter", "decimal", "encoding", "skip_rows")
_COLUMN_OPTIONS = ("column", "unit", "scale", "true", "false")


class MappingError(ValueError):
    """``mapping.toml`` invalid sau fișierul-sursă nu corespunde mapării."""


@dataclass(frozen=True)
class ColumnRule:
    field: str
    column: str
    unit: str = "fraction"
    scale: float = 1.0
    true_values: tuple[str, ...] = ()
    false_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class ColumnMapping:
    """Maparea citită din ``mapping.toml``."""

    source: dict[str, Any]
    constants: dict[str, Any]
    columns: tuple[ColumnRule, ...]
    symbol_suffix: str = ""


def load_mapping(path: Path | str) -> ColumnMapping:
    """Citește și validează ``mapping.toml``.

    Raises:
        MappingError: fișier ilizibil, câmp standard necunoscut, unitate necunoscută, câmp obligatoriu nemapat.
    """
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise MappingError(t("generic_csv.load_mapping.nu_pot_citi", path=path, exc=exc)) from exc
    problems = []
    unknown = sorted(set(data) - {"source", "constants", "columns"})
    if unknown:
        problems.append(t("generic_csv.load_mapping.sectiuni_necunoscute_per", unknown=unknown))
    source = dict(data.get("source") or {})
    bad = sorted(set(source) - set(_SOURCE_KEYS))
    if bad:
        problems.append(t("generic_csv.load_mapping.source_chei_necunoscute", bad=bad,
                          source_keys=', '.join(_SOURCE_KEYS)))
    constants = dict(data.get("constants") or {})
    bad = sorted(set(constants) - set(INSTRUMENT_COLUMNS))
    if bad:
        problems.append(t("generic_csv.load_mapping.constants_campuri_necuno", bad=bad,
                          instrument_columns=', '.join(INSTRUMENT_COLUMNS)))
    rules: list[ColumnRule] = []
    suffix = ""
    for name, spec in (data.get("columns") or {}).items():
        if name == "symbol_suffix":
            suffix = str(spec)
            continue
        if name not in INSTRUMENT_COLUMNS:
            problems.append(t("generic_csv.load_mapping.columns_campul_standard", name=name,
                              instrument_columns=', '.join(INSTRUMENT_COLUMNS)))
            continue
        if isinstance(spec, str):
            rules.append(ColumnRule(name, spec))
            continue
        if not isinstance(spec, dict) or "column" not in spec:
            problems.append(t("generic_csv.load_mapping.columns_da_numele", name=name))
            continue
        bad = sorted(set(spec) - set(_COLUMN_OPTIONS))
        if bad:
            problems.append(t("generic_csv.load_mapping.columns_optiuni_necunosc", name=name, bad=bad,
                              column_options=', '.join(_COLUMN_OPTIONS)))
        unit = spec.get("unit", "fraction")
        if unit not in UNITS:
            problems.append(t("generic_csv.load_mapping.columns_unitatea_nu", name=name, unit=unit,
                              units=', '.join(UNITS)))
            continue
        if unit != "fraction" and name not in NUMERIC_FIELDS:
            problems.append(t("generic_csv.load_mapping.columns_unit_se", name=name))
        rules.append(ColumnRule(name, str(spec["column"]), unit, float(spec.get("scale", 1.0)),
                                tuple(str(x).strip().lower() for x in spec.get("true", ())),
                                tuple(str(x).strip().lower() for x in spec.get("false", ()))))
    mapped = {r.field for r in rules} | set(constants)
    missing = [c for c in REQUIRED_COLUMNS if c not in mapped]
    if missing:
        problems.append(t("generic_csv.load_mapping.campuri_obligatorii_nema", missing=missing))
    if problems:
        raise MappingError(f"{path}:\n  " + "\n  ".join(problems))
    return ColumnMapping(source, constants, tuple(rules), suffix)


def read_source(path: Path, mapping: ColumnMapping) -> pd.DataFrame:
    """Fișierul-sursă ca tabel de text (fără conversii automate de tip).

    Raises:
        MappingError: fișier ilizibil sau format necunoscut.
    """
    src = mapping.source
    fmt = src.get("format") or ("excel" if path.suffix.lower() in (".xlsx", ".xlsm", ".xls") else "csv")
    skip = int(src.get("skip_rows", 0))
    try:
        if fmt == "excel":
            # misiunea 36 (r3): celulele numerice rămân numere (``to_number`` le ia ca atare); cu ``dtype=str`` deveneau
            # textul „0.0005”, reinterpretat apoi după zecimala declarată (cu „,”: 5)
            frame = pd.read_excel(path, sheet_name=src.get("sheet", 0), dtype=object, skiprows=skip)
        elif fmt == "csv":
            frame = pd.read_csv(path, sep=src.get("delimiter", ","), dtype=str, skiprows=skip,
                                encoding=src.get("encoding", "utf-8-sig"), keep_default_na=False)
        else:
            raise MappingError(t("generic_csv.read_source.source_format_permise", fmt=fmt))
    except MappingError:
        raise
    except ImportError as exc:  # ex. openpyxl lipsă pentru .xlsx
        raise MappingError(t("generic_csv.read_source.pentru_excel_instaleaza", path=path, exc=exc)) from exc
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise MappingError(t("generic_csv.read_source.nu_pot_citi", path=path, exc=exc)) from exc
    frame.columns = [str(c).strip() for c in frame.columns]
    return frame.fillna("")


class AmbiguousNumberError(ValueError):
    """Misiunea 36 (D5): un număr cu celălalt separator (virgula când zecimala e „.”, punctul când e „,”) care nu e o
    grupare corectă de mii: „0,05%” cu zecimala „.” era citit 5% (virgula ștearsă). ``sep`` = separatorul găsit."""

    def __init__(self, text: str, sep: str, decimal: str) -> None:
        super().__init__(f"{text!r}: '{sep}' with decimal '{decimal}'")
        self.text, self.sep, self.decimal = text, sep, decimal


def to_number(text: Any, decimal: str = ".") -> float | None:
    """``"0,35%"`` / ``"1 000,5"`` / ``"45 EUR"`` / ``"-0.01234%"`` → float; gol → ``None``.

    Raises:
        ValueError: textul nu conține un număr valid; :class:`AmbiguousNumberError` (misiunea 36, D5): celălalt
            separator nu e o grupare corectă de mii (grupe de 3 cifre, prima fără „0” în față, înaintea zecimalei).
    """
    if isinstance(text, numbers.Real) and not isinstance(text, bool):  # misiunea 36 (r3): o celulă numerică (Excel)
        return None if math.isnan(float(text)) else float(text)  # e deja un număr: nicio zecimală de ghicit
    s = str(text).strip()
    if not s or s.lower() in ("nan", "-", "—", "n/a"):
        return None
    s = re.sub(r"[%\s ]", "", s)
    s = re.sub(r"[A-Za-z]{3}$", "", s)
    group = "," if decimal == "." else "."
    if group in s:  # misiunea 36 (D5): separatorul de mii doar ca grupare corectă, în partea întreagă
        whole, dot, frac = s.partition(decimal)
        if not re.fullmatch(rf"[-+]?[1-9]\d{{0,2}}(?:{re.escape(group)}\d{{3}})+", whole):
            raise AmbiguousNumberError(str(text).strip(), group, decimal)
        s = whole.replace(group, "") + dot + frac
    if decimal == ",":
        s = s.replace(",", ".")
    return float(s)


def convert(frame: pd.DataFrame, mapping: ColumnMapping) -> tuple[list[dict[str, str]], list[str]]:
    """Rândurile în coloanele standard (text) și problemele (cu numărul rândului din fișierul-sursă)."""
    problems: list[str] = []
    missing = [r.column for r in mapping.columns if r.column not in frame.columns]
    if missing:
        raise MappingError(t("generic_csv.convert.coloane_lipsa_in", missing=missing, columns=list(frame.columns)))
    decimal = mapping.source.get("decimal", ".")
    first_row = int(mapping.source.get("skip_rows", 0)) + 2  # antetul e rândul 1 după cele sărite
    rows: list[dict[str, str]] = []
    for i, (_, rec) in enumerate(frame.iterrows()):
        line = first_row + i
        out = {k: "" if v is None else str(v) for k, v in mapping.constants.items()}
        ok = True
        for rule in mapping.columns:
            raw = rec[rule.column]
            if rule.field in NUMERIC_FIELDS:
                try:
                    value = to_number(raw, decimal)
                except AmbiguousNumberError as exc:  # misiunea 36 (D5): zecimală sau separator de mii?
                    problems.append(t("generic_csv.convert.ambiguous", line=line, column=rule.column, raw=raw,
                                      sep=exc.sep, decimal=exc.decimal))
                    ok = False
                    continue
                except ValueError:
                    problems.append(t("generic_csv.convert.randul_coloana_nu", line=line, column=rule.column,
                                      raw=raw))
                    ok = False
                    continue
                out[rule.field] = "" if value is None else f"{value * UNITS[rule.unit] * rule.scale:.10g}"
            elif rule.field == "shortable" and (rule.true_values or rule.false_values):
                text = str(raw).strip().lower()
                out[rule.field] = "true" if text in rule.true_values else "false" if text in rule.false_values else text
            else:
                out[rule.field] = str(raw).strip()
        sym = out.get("symbol", "").strip()
        if not sym:
            continue  # rânduri goale / separatoare
        if mapping.symbol_suffix and "." not in sym:
            out["symbol"] = sym + mapping.symbol_suffix
        if ok:
            out["_line"] = str(line)
            rows.append(out)
    return rows, problems


def import_file(source: Path, mapping: ColumnMapping) -> tuple[list[InstrumentSpec], list[str]]:
    """Specificațiile valide și toate problemele (conversie + validare)."""
    frame = read_source(source, mapping)
    rows, problems = convert(frame, mapping)
    specs: list[InstrumentSpec] = []
    seen: dict[tuple[str, str], str] = {}
    for row in rows:
        line = row.pop("_line")
        parsed, errs = parse_instruments([row], INSTRUMENT_COLUMNS, source.name)
        if errs:  # parse_instruments numără de la rândul 2; aici contează rândul din fișierul-sursă
            first = t("broker.parse_instruments.randul", where=source.name, i=2)  # același șablon ca broker.py
            here = t("broker.parse_instruments.randul", where=source.name, i=line)
            problems += [e.replace(first, here, 1) for e in errs]
            continue
        spec = parsed[0]
        keys = [(k, spec.kind) for k in symbol_keys(spec.symbol)]
        dup = next((seen[k] for k in keys if k in seen), None)
        if dup is not None:
            problems.append(t("generic_csv.import_file.randul_apare_deja", name=source.name, line=line,
                              symbol=spec.symbol, kind=spec.kind, dup=dup))
            continue
        for k in keys:
            seen[k] = t("generic_csv.import_file.randul_3", line=line)
        specs.append(spec)
    return specs, problems


def merge(existing: Sequence[InstrumentSpec], new: Sequence[InstrumentSpec]) -> list[InstrumentSpec]:
    """Rândurile existente + cele noi; aceeași cheie (simbol, tip) → rândul nou."""
    new_keys = {(k, s.kind) for s in new for k in symbol_keys(s.symbol)}
    kept = [s for s in existing if not any((k, s.kind) in new_keys for k in symbol_keys(s.symbol))]
    return kept + list(new)


def main(argv: Sequence[str] | None = None) -> int:
    ensure_utf8_stdio()
    p = argparse.ArgumentParser(description=t("generic_csv.main.importa_un_csv"))
    p.add_argument("source", help=t("generic_csv.main.fisierul_brokerului_csv"))
    p.add_argument("--mapping", required=True, help=t("generic_csv.main.mapping_toml_vezi"))
    p.add_argument("--out", required=True, help=t("generic_csv.main.instruments_csv_de"))
    p.add_argument("--merge", action="store_true", help=t("generic_csv.main.pastreaza_randurile_exis"))
    args = p.parse_args(argv)
    try:
        mapping = load_mapping(args.mapping)
        specs, problems = import_file(Path(args.source), mapping)
    except MappingError as exc:
        print(t("generic_csv.main.eroare", exc=exc), file=sys.stderr)
        return 1
    out = Path(args.out)
    if args.merge and out.is_file():
        rows, columns = read_instruments_csv(out)
        existing, errs = parse_instruments(rows, columns, str(out))
        if errs:
            print(t("generic_csv.main.eroare_fisierul_existent") + "\n  ".join(errs[:20]), file=sys.stderr)
            return 1
        specs = merge(existing, specs)
    archived, changelog, changes = record_import(out, specs, lambda: write_instruments_csv(specs, out),
                                                 t("generic_csv.main.import_generic_csv",
                                                   name=Path(args.source).name))
    n = len(specs)
    print(t("generic_csv.main.instrumente_scrise_in", n=n, out=out, problems=len(problems)))
    print(t("generic_csv.main.versiunea_anterioara_sch", p1=archived or t("generic_csv.main.nu_exista"),
            changelog=changelog)
          + ("" if not changes.empty else t("generic_csv.main.niciuna")))
    for msg in problems[:50]:
        print(f"  {msg}")
    if len(problems) > 50:
        print(t("generic_csv.main.si_inca", p1=len(problems) - 50))
    return 0


__all__ = ["ColumnMapping", "ColumnRule", "MappingError", "OPTIONAL_COLUMNS", "UNITS", "convert", "import_file", "load_mapping",
           "merge", "read_source", "to_number"]

if __name__ == "__main__":
    sys.exit(main())
