"""Importator XTB: PDF-urile oficiale → ``instruments.csv`` + ``profile.toml`` + ``import_report.txt``.

Rulare (din directorul proiectului; PDF-urile tale, descărcate de pe site-ul XTB — de preferat în
``brokers/xtb/source/``, care nu intră în repository)::

    python -m brokers.importers.xtb_pdf \\
        --specs tabel-specificatii-actiuni-cfd-etf-cfd.pdf tabel-specificatii-cfd.pdf \\
        --swaps ro-rm.pdf swaps-ro.pdf --fees tabelul-de-comisioane-si-taxe.pdf --out brokers/xtb

Tipul fiecărui PDF se recunoaște după text (specificații acțiuni/ETF CFD, specificații CFD pe valute/indici/mărfuri/
cripto, swap-uri acțiuni/ETF CFD, swap-uri celelalte CFD, tabelul de comisioane), deci ordinea nu contează.

Ce se extrage:

* specificații acțiuni/ETF CFD: monedă, valoare minimă per tranzacție, markup-ul inclus în spread (→
  ``spread_floor_pct``, un MINIM, nu spread-ul real), taxa de conversie, program; instrumentele „close only”;
* swap-uri acțiuni/ETF CFD: rata ZILNICĂ long/short (semnul XTB, negativ = cost) și vânzarea în lipsă;
* specificații și swap-uri CFD pe valute/indici/mărfuri/cripto: monedă, program, swap (simboluri XTB, fără
  corespondent Yahoo automat; volumul e în loturi);
* comisioane (în ``profile.toml``): comisionul OMI cu plafonul lunar, comisionul CFD, taxele de conversie, taxele
  locale (FTT Franța/Spania/Italia, taxa SEC, taxa de timbru și PTM în Marea Britanie, taxa fixă pe trepte pentru
  CFD-urile pe acțiuni italiene), cu condițiile pe care programul nu le poate verifica.

Ce NU există în aceste documente și rămâne de completat de utilizator: spread-ul real (variabil), levierul și nivelul de
închidere forțată. Orice rând sau valoare care nu se potrivește formatului așteptat ajunge în ``import_report.txt``;
importatorul nu se oprește pe pagini ciudate. Datele sunt ale XTB și se schimbă: reimportă când apar versiuni noi.
"""

from __future__ import annotations

import argparse
import datetime as dt
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from brokers.importers.history import archive, record_import
from broker import (
    INSTRUMENT_COLUMNS,
    PROFILE_FILE,
    InstrumentSpec,
    SymbolKeys,
    parse_instruments,
    toml_dumps,
    write_instruments_csv,
)
from console import ensure_utf8_stdio
from i18n import t as _t

GENERATED_MARKER = "GENERAT de brokers.importers.xtb_pdf"
REPORT_FILE = "import_report.txt"
#: Tipurile de document recunoscute și cheia lor în ``[[documents]]``.
DOC_TITLES: dict[str, str] = {
    "stock_specs": "XTB — Tabel specificații Acțiuni CFD, ETF CFD",
    "cfd_specs": "XTB — Tabel de specificații CFD pe valute, mărfuri, indici, criptoactive",
    "stock_swaps": "XTB — Tabela ratelor punctelor swap, Acțiuni CFD și ETF CFD",
    "other_swaps": "XTB — Tabelul punctelor swap și finanțării peste noapte (valute, indici, mărfuri, cripto)",
    "fees": "XTB — Tabelul de comisioane și taxe",
}  # i18n: date

_NUM = r"[-+]?\d[\d.,]*"
_SYM_STOCK = r"[A-Z0-9][A-Z0-9_\-]*(?:\.[A-Z0-9_\-]+)*\.[A-Z]{2}"
SPEC_LINE = re.compile(
    rf"^(?P<sym>{_SYM_STOCK})(?P<star>\*)?\s+(?P<desc>.*?)\s+(?P<cur>[A-Z]{{3}})\s+(?P<minv>\d[\d.,]*)\s+(?P=cur)\s+"
    rf"(?P<cmin>\d[\d.,]*)\s+(?P<cpct>\d[\d.,]*)%?\s+(?P<markup>\d[\d.,]*)%\s+(?P<fx>\d[\d.,]*)%\s+"
    r"(?P<hours>\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}|-)\s+(?P<days>.+)$"
)
STOCK_LINE_START = re.compile(rf"^{_SYM_STOCK}\*?(\s|$)")
STOCK_SWAP_LINE = re.compile(
    rf"^(?P<sym>{_SYM_STOCK})(?P<star>\*)?\s+(?P<long>{_NUM})%\s+(?P<short>{_NUM})%\s+(?P<sh>Da|Nu)\s*$")
OTHER_SWAP_LINE = re.compile(rf"^(?P<sym>[A-Za-z0-9][A-Za-z0-9.\-_]*)\s+(?P<long>{_NUM})%\s+(?P<short>{_NUM})%\s*$")
# i18n: date
DATE_RE = re.compile(r"(?:în vigoare din|activ din|din)\s*(?:data de\s*)?(\d{2})\.(\d{2})\.(\d{4})", re.IGNORECASE)
CFD_SYMBOL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_]*$")
CURRENCY = re.compile(r"\b([A-Z]{3})\b")


@dataclass
class DocumentReport:
    """Ce s-a citit dintr-un PDF."""

    key: str
    file: str
    pages: int = 0
    valid_from: dt.date | None = None
    retrieved_at: dt.date | None = None
    parsed: int = 0
    unparsed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class ImportResult:
    specs: list[InstrumentSpec]
    profile: dict[str, Any]
    reports: list[DocumentReport]
    problems: list[str]


# --------------------------------------------------------------------------- #
# Ajutoare
# --------------------------------------------------------------------------- #
def number(text: str) -> float:
    """``"0.35%"``, ``"0,9%"``, ``"45.0 EUR"``, ``"300 000"``, ``"6,500"`` (mii) → float.

    Raises:
        ValueError: nu e un număr.
    """
    s = re.sub(r"[%\s]|[A-Za-z]{3}$", "", text.strip()).replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(,\d{3})+", s):
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    return float(s)


def clean(cell: str | None) -> str:
    return re.sub(r"\s+", " ", cell or "").strip()


def document_date(text: str) -> dt.date | None:
    m = DATE_RE.search(text)
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def classify(first_page_text: str) -> str | None:
    """Tipul documentului după prima pagină (``None`` = necunoscut)."""
    t = first_page_text.lower()
    if "comisioane" in t and "taxe" in t:
        return "fees"
    # i18n: date
    if "swap" in t and ("acțiuni cfd" in t or "actiuni cfd" in t):
        return "stock_swaps"
    if "swap" in t:
        return "other_swaps"
    # i18n: date
    if "specifica" in t and ("acțiuni cfd" in t or "actiuni cfd" in t):
        return "stock_specs"
    if "specifica" in t and "cfd" in t:
        return "cfd_specs"
    return None


# --------------------------------------------------------------------------- #
# Parsare pe text (testabilă fără PDF-uri)
# --------------------------------------------------------------------------- #
def parse_stock_specs(pages: Sequence[str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Specificațiile acțiunilor/ETF-urilor CFD: ``{simbol: câmpuri}`` și rândurile neparsate (cu pagina)."""
    out: dict[str, dict[str, Any]] = {}
    unparsed: list[str] = []
    category = "acțiuni"  # i18n: date
    for page_no, text in enumerate(pages, start=1):
        for line in text.splitlines():
            line = line.strip()
            low = line.lower()
            if "pagina" not in low and low.startswith("etf") and "cfd" in low:
                category = "etf"
            # i18n: date
            elif "pagina" not in low and low in ("acțiuni cfd", "actiuni cfd"):
                category = "acțiuni"  # i18n: date
            if not STOCK_LINE_START.match(line):
                continue
            m = SPEC_LINE.match(line)
            if not m:
                unparsed.append(_t("xtb_pdf.parse_stock_specs.pagina", page_no=page_no, line=line))
                continue
            try:
                row = {
                    "currency": m["cur"], "min_trade_value": number(m["minv"]),
                    "commission_min": number(m["cmin"]), "commission_pct": number(m["cpct"]) / 100,
                    "spread_floor_pct": number(m["markup"]) / 100, "fx_fee_pct": number(m["fx"]) / 100,
                    "hours": "" if m["hours"] == "-" else f"{m['hours']} {m['days']}".strip(),
                    "description": m["desc"].strip(),
                    "category": category,
                    "close_only": bool(m["star"]) or "CLOSE ONLY" in m["desc"].upper(),
                }
            except ValueError:
                unparsed.append(_t("xtb_pdf.parse_stock_specs.pagina", page_no=page_no, line=line))
                continue
            sym = m["sym"]
            if sym in out:
                unparsed.append(_t("xtb_pdf.parse_stock_specs.pagina_apare_de", page_no=page_no, sym=sym))
                continue
            out[sym] = row
    return out, unparsed


def parse_stock_swaps(pages: Sequence[str]) -> tuple[dict[str, tuple[float, float, bool]], list[str]]:
    """Swap-urile zilnice acțiuni/ETF CFD: ``{simbol: (long, short, vânzare în lipsă)}`` (fracții, semnul XTB)."""
    out: dict[str, tuple[float, float, bool]] = {}
    unparsed: list[str] = []
    for page_no, text in enumerate(pages, start=1):
        for line in text.splitlines():
            line = line.strip()
            if not STOCK_LINE_START.match(line):
                continue
            m = STOCK_SWAP_LINE.match(line)
            if not m:
                unparsed.append(_t("xtb_pdf.parse_stock_swaps.pagina", page_no=page_no, line=line))
                continue
            try:
                out[m["sym"]] = (number(m["long"]) / 100, number(m["short"]) / 100, m["sh"] == "Da")
            except ValueError:
                unparsed.append(_t("xtb_pdf.parse_stock_swaps.pagina", page_no=page_no, line=line))
    return out, unparsed


_OTHER_SECTIONS = (("indici", "indici"), ("mărfuri", "mărfuri"), ("marfuri", "mărfuri"),
                   ("criptoactive", "criptoactive"))  # i18n: date


def parse_other_swaps(pages: Sequence[str]) -> tuple[dict[str, tuple[float, float, str]], list[str]]:
    """Swap-urile zilnice CFD pe valute/indici/mărfuri/cripto: ``{simbol: (long, short, categorie)}``."""
    out: dict[str, tuple[float, float, str]] = {}
    unparsed: list[str] = []
    section = None
    for page_no, text in enumerate(pages, start=1):
        for line in text.splitlines():
            line = line.strip()
            low = line.lower()
            if low.startswith("tabel") and "swap" in low:
                section = next((name for word, name in _OTHER_SECTIONS if word in low), "valute")
                continue
            if section is None or low.startswith("instrumente"):
                continue
            m = OTHER_SWAP_LINE.match(line)
            if m:
                try:
                    out[m["sym"].upper()] = (number(m["long"]) / 100, number(m["short"]) / 100, section)
                except ValueError:
                    unparsed.append(_t("xtb_pdf.parse_other_swaps.pagina", page_no=page_no, line=line))
            elif re.match(r"^[A-Za-z][A-Za-z0-9.\-_]*\s+-?\d", line) and line.count("%") >= 2:
                unparsed.append(_t("xtb_pdf.parse_other_swaps.pagina", page_no=page_no, line=line))
    return out, unparsed


_CFD_SECTIONS = (("valute", "valute"), ("indici", "indici"), ("mărfuri", "mărfuri"), ("marfuri", "mărfuri"),
                 ("criptoactive", "criptoactive"))  # i18n: date


def parse_cfd_specs(pages: Sequence[tuple[str, Sequence[Sequence[Sequence[str | None]]]]]
                    ) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    """Specificațiile CFD pe valute/indici/mărfuri/cripto din TABELELE paginilor (``(text, tabele)`` per pagină).

    Întoarce ``({simbol: câmpuri}, neparsate, note)``; tabelele cu alt format (nu 9 coloane) sunt numărate în note.
    """
    out: dict[str, dict[str, Any]] = {}
    unparsed: list[str] = []
    other_tables = 0
    section = "valute"
    for page_no, (text, tables) in enumerate(pages, start=1):
        for line in text.splitlines():
            low = line.strip().lower()
            if low.startswith("cfd-uri pe") or low.startswith("cfd pe"):
                section = next((name for word, name in _CFD_SECTIONS if word in low), section)
        for table in tables:
            if not table or len(table[0]) < 9:
                other_tables += 1
                continue
            for row in table:
                cells = [clean(c) for c in row]
                first = cells[0]
                starred = first.endswith("*")
                first = first.rstrip("*").strip()
                if not first or first.lower().startswith("instrument"):
                    continue
                if not CFD_SYMBOL.match(first):
                    unparsed.append(_t("xtb_pdf.parse_cfd_specs.pagina", page_no=page_no, cells=' | '.join(cells)))
                    continue
                nominal = cells[2]
                if section == "valute" and len(first) == 6 and first.isalpha():
                    currency = first[3:].upper()
                else:
                    found = CURRENCY.findall(nominal)
                    currency = found[-1] if found else None
                if currency is None:
                    unparsed.append(_t("xtb_pdf.parse_cfd_specs.pagina_moneda_nu", page_no=page_no, first=first,
                                       nominal=nominal))
                    continue
                spread = cells[-1]
                if starred:
                    # i18n: date
                    spread = (spread + "; " if spread and spread.lower() != "variabil" else "") + "marcat cu * în tabel"
                out[first.upper()] = {
                    "currency": currency, "description": cells[1], "category": section,
                    "hours": cells[-2], "nominal": nominal,
                    "spread_note": spread if spread and spread.lower() != "variabil" else "",
                }
    notes = [_t("xtb_pdf.parse_cfd_specs.tabele_cu_alt", other_tables=other_tables)] \
        if other_tables else []
    return out, unparsed, notes


def parse_fees(text: str) -> tuple[dict[str, Any], list[str], list[str]]:
    """Regulile din tabelul de comisioane: ``(fragment de profil, găsite, negăsite)``."""
    found: list[str] = []
    missing: list[str] = []
    frag: dict[str, Any] = {"commission": {}, "fx_fee": {}, "defaults": {}, "taxes": []}
    flat = re.sub(r"\s+", " ", text)

    m = re.search(rf"({_NUM})%,\s*minim\s*({_NUM})\s*EUR\s+({_NUM})%,\s*minim\s*({_NUM})\s*EUR\s+({_NUM})%", flat)
    t = re.search(r"rulaj(?:ului|ul)? de ([\d .]+?)\s*EUR", flat)
    if m and t:
        rule = {"pct": number(m[1]) / 100, "min": number(m[2]), "monthly_free_turnover": number(t[1]),
                "pct_above": number(m[3]) / 100, "min_above": number(m[4]), "document": "fees"}
        frag["commission"]["shares"] = dict(rule)
        frag["commission"]["etf"] = dict(rule)
        frag["fx_fee"]["shares"] = {"pct": number(m[5]) / 100, "on": "value", "document": "fees"}
        frag["fx_fee"]["etf"] = {"pct": number(m[5]) / 100, "on": "value", "document": "fees"}
        found.append(_t("xtb_pdf.parse_fees.comision_actiuni_etf", m=m[1], m2=m[2], p1=t[1].strip(), m3=m[3],
                        m4=m[4], m5=m[5]))
    else:
        missing.append(_t("xtb_pdf.parse_fees.comisionul_omi_actiuni"))

    m = re.search(rf"Acțiuni CFD \w+ ({_NUM})% din valoarea tranzacției, minim ({_NUM}) [A-Z]{{3}}\*?\s+({_NUM})%\s+"
                  rf"({_NUM})%\s+({_NUM})%", flat)  # i18n: date
    if m:
        frag["commission"]["cfd"] = {"pct": number(m[1]) / 100, "min": number(m[2]), "document": "fees"}
        frag["defaults"]["cfd"] = {"spread_floor_pct": number(m[3]) / 100}
        frag["fx_fee"]["cfd"] = {"pct": number(m[5]) / 100, "on": "pnl", "document": "fees"}
        found.append(_t("xtb_pdf.parse_fees.cfd_pe_actiuni", m=m[1], m2=m[2], m3=m[3], m4=m[5]))
    else:
        missing.append(_t("xtb_pdf.parse_fees.comisionul_markup_ul"))

    cap_1bn = bool(re.search(r"capitalizare de piață mai mare de 1 miliard", flat))  # i18n: date
    # i18n: date
    for country, label, pattern in (
        ("FR", "FTT Franța", r"Fran[țt]a Taxa pe Tranzac[țt]ii Financiare din Fran[țt]a \(FTT\) ({n})% din valoarea"),
        ("ES", "FTT Spania", r"Spania Taxa pe Tranzac[țt]ii Financiare din Spania ({n})% din valoarea"),
        ("IT", "FTT Italia", r"Italia Taxa pe Tranzac[țt]ii Financiare din Italia \(FTT\) ({n})% din valoarea"),
    ):
        m = re.search(pattern.format(n=_NUM), flat)
        if m:
            condition = ""
            if country in ("FR", "ES") and cap_1bn:
                # i18n: date
                condition = "doar acțiunile companiilor cu capitalizare de piață > 1 mld EUR (lista oficială)"
            # i18n: date
            if country == "IT" and re.search(r"capitalizare mai mică decât 500 milioane", flat):
                condition = "nu se aplică companiilor cu capitalizare < 500 mil. EUR"  # i18n: date
            frag["taxes"].append({"name": label, "countries": [country], "kinds": ["shares", "etf"], "side": "buy",
                                  "pct": number(m[1]) / 100, "condition": condition, "list_based": bool(condition),
                                  "document": "fees"})
            found.append(_t("xtb_pdf.parse_fees.la_cumparare", label=label, m=m[1])
                         + (f" ({condition})" if condition else ""))
        else:
            missing.append(f"{label}")
    # i18n: date
    m = re.search(rf"Taxa Sec \(Sec Fee\)\s*({_NUM})\s*% din valoarea titlurilor de valoare\s*v[âa]ndute", flat)
    if m:
        frag["taxes"].append({"name": "Taxa SEC (SUA)", "countries": ["US"], "kinds": ["shares", "etf"],
                              "side": "sell", "pct": number(m[1]) / 100, "document": "fees"})
        found.append(_t("xtb_pdf.parse_fees.taxa_sec_la", m=m[1]))
    else:
        missing.append(_t("xtb_pdf.parse_fees.taxa_sec_sua"))
    # i18n: date
    stamp = sorted({number(x) for x in re.findall(rf"({_NUM})% din valoarea de cumpărare a tranzacției", flat)})
    if stamp:
        irish = f"; companiile cu sediul în Irlanda plătesc {stamp[-1]:g}%" if len(stamp) > 1 else ""  # i18n: date
        # i18n: date
        frag["taxes"].append({"name": "Taxa de timbru (Marea Britanie)", "countries": ["UK"], "kinds": ["shares", "etf"],
                              "side": "buy", "pct": stamp[0] / 100,
                              "condition": f"companii cu sediul în afara Irlandei{irish}", "document": "fees"})
        found.append(_t("xtb_pdf.parse_fees.taxa_de_timbru", stamp=stamp[0], irish=irish))
    else:
        missing.append(_t("xtb_pdf.parse_fees.taxa_de_timbru_2"))
    m = re.search(rf"({_NUM}) GBP pe tranzacție", flat)  # i18n: date
    thr = re.search(r"mai mare de (\d+)\b.{0,80}?\b(\d{3}) GBP", flat)
    if m and thr:
        frag["taxes"].append({"name": "Taxa PTM (Marea Britanie)", "countries": ["UK"], "kinds": ["shares", "etf"],
                              "side": "both", "fixed": number(m[1]), "above": float(thr[1] + thr[2]),
                              "currency": "GBP", "condition": "companii din Regatul Unit, Insulele Canalului sau Insula Man",
                              "document": "fees"})
        found.append(_t("xtb_pdf.parse_fees.taxa_ptm_uk", m=m[1], thr=thr[1], thr2=thr[2]))
    else:
        missing.append(_t("xtb_pdf.parse_fees.taxa_ptm_marea"))
    tiers = _italian_cfd_tiers(text)
    if tiers:
        frag["taxes"].append({"name": "FTT Italia (CFD pe acțiuni)", "countries": ["IT"], "kinds": ["cfd"],
                              "side": "both", "tiers": tiers, "document": "fees"})  # i18n: date
        found.append(_t("xtb_pdf.parse_fees.ftt_italia_pentru", tiers=len(tiers)))
    else:
        missing.append(_t("xtb_pdf.parse_fees.taxa_fixa_pe"))
    rules, shares = _dividend_taxes(flat)
    if rules:
        frag["dividend_tax"] = rules
        found.append(_t("xtb_pdf.parse_fees.taxa_pe_echivalentul", rules=len(rules)))
    else:
        missing.append(_t("xtb_pdf.parse_fees.taxa_pe_echivalentul_2"))
    if shares:
        frag["dividends"] = shares
        found.append(_t("xtb_pdf.parse_fees.retinerea_la_sursa"))
    else:
        missing.append(_t("xtb_pdf.parse_fees.retinerea_la_sursa_2"))
    symbols, tiers = _turnover_fee_tiers(text)
    if tiers:
        frag["taxes"].append({"name": f"FTT Italia (CFD {', '.join(symbols)})", "suffixes": symbols, "kinds": ["cfd"],
                              "side": "both", "tiers": tiers, "document": "fees"})
        found.append(_t("xtb_pdf.parse_fees.ftt_italia_pentru_2", symbols=', '.join(symbols), tiers=len(tiers)))
    else:
        missing.append(_t("xtb_pdf.parse_fees.taxa_fixa_pe_2"))
    return frag, found, missing


#: Piețele din tabelul acțiunilor CFD (secțiunea 3) → codul țării bursei (ca în ``broker.country_of``).
_DIVIDEND_MARKETS = {"US": "US", "UK": "UK", "Portugalia": "PT", "Spania": "ES", "Germania": "DE", "Franța": "FR",
                     "Cehia": "CZ", "Italia": "IT", "Elveția": "CH", "Olanda": "NL", "Belgia": "BE", "Danemarca": "DK",
                     "Finlanda": "FI", "Norvegia": "NO", "Suedia": "SE"}  # i18n: date


def _dividend_taxes(flat: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Secțiunea 3: „Taxă dedusă din echivalentul dividendelor datorate Clientului” pe piață (coloana de după
    markup), și paragraful „Impozite reținute la sursă” al acțiunilor reale (OMI)."""
    rules: list[dict[str, Any]] = []
    seen: set[str] = set()
    stock = re.compile(r"Acțiuni CFD (?P<name>US|UK|[A-ZĂÂÎȘȚ][a-zăâîșțţş]+)(?P<rest>.{0,140}?)"
                       rf"(?P<markup>{_NUM})% (?P<rate>{_NUM})%(?P<intl> Internațional)?")  # i18n: date
    for m in stock.finditer(flat):
        code = _DIVIDEND_MARKETS.get(m["name"])
        if code is None:
            continue
        intl = bool(m["intl"])
        label = f"Acțiuni CFD {m['name']}" + (" Internațional" if intl else "")  # i18n: date
        if label in seen:
            continue
        seen.add(label)
        rule: dict[str, Any] = {"name": label, "kinds": ["cfd"], "categories": ["acțiuni"], "countries": [code],
                                "rate": number(m["rate"]) / 100, "document": "fees"}  # i18n: date
        if intl:  # „UK Internațional”: acțiunile cotate la Londra în USD (comisionul minim e în USD) — interpretare
            rule["currencies"] = ["USD"]
        rules.append(rule)
    for m in re.finditer(rf"ETF-uri CFD (?P<name>Europa|US)(?P<rest>.{{0,140}}?)(?P<markup>{_NUM})% (?P<rate>{_NUM})%",
                         flat):
        label = f"ETF-uri CFD {m['name']}"
        if label in seen:
            continue
        seen.add(label)
        rule = {"name": label, "kinds": ["cfd"], "categories": ["etf"], "rate": number(m["rate"]) / 100,
                "document": "fees"}
        if m["name"] == "US":
            rule["countries"] = ["US"]
        else:
            rule["region"] = "europe"
        rules.append(rule)
    shares: dict[str, Any] = {}
    if re.search(r"cea mai mare rat\S* (?:de )?impozitare", flat):
        examples = {}
        # i18n: date
        for pct, country in re.findall(rf"({_NUM})% pentru acțiunile listate în (\w+)", flat):
            code = {"Cehia": "CZ", "Portugalia": "PT"}.get(country) or _DIVIDEND_MARKETS.get(country)
            if code:
                examples[code] = number(pct) / 100
        w8 = " Excepție: acțiunile listate în SUA, pentru care se poate completa formularul W-8BEN." \
            if "W-8BEN" in flat else ""  # i18n: date
        shares = {"shares_note": "dividendele acțiunilor reale se plătesc cu impozitul reținut la sursă la cea mai mare "
                                 "rată prevăzută de reglementările locale (tratatele de evitare a dublei impuneri pot "
                                 "să nu fie aplicate)." + w8,
                  "shares_examples": examples, "document": "fees"}  # i18n: date
    return rules, shares


_TIER_RANGE = re.compile(r"^(\d[\d,]*)\s*-\s*(\d[\d,]*) EUR (\d+(?:,\d+)?) EUR$")
_TIER_TOP = re.compile(r"^peste (\d[\d,]*) EUR (\d+(?:,\d+)?) EUR$")


def _turnover_fee_tiers(text: str) -> tuple[list[str], list[list[float]]]:
    """Secțiunea 1 (GENERAL): taxa fixă pe trepte „dedusă din rulaj” pentru unele CFD-uri (ex. un CFD pe un indice
    italian, FTT Italia pe derivate): ``(simbolurile, [[limită superioară, taxă], …])``. Limita superioară a unei trepte = începutul treptei
    următoare: documentul scrie limitele o dată cu ultimul euro al treptei (terminate în „,499”) și o dată rotunjite
    (la acțiunile CFD italiene), deci la exact limita dintre trepte se aplică treapta următoare în ambele."""
    flat = re.sub(r"\s+", " ", text)
    m = re.search(r"Comision dedus din rulajul pentru urm\S*toarele instrumente CFD:\s*"
                  r"([A-Z][A-Z0-9.]*(?:\s*,\s*[A-Z][A-Z0-9.]*)*)", flat)
    start = re.search(r"Tax\S fix\S leg\S+ de valoarea no\S+ional\S a tranzac\S+iei", text)
    if not m or not start:
        return [], []
    symbols = [s.strip() for s in m[1].split(",") if s.strip()]
    lows: list[float] = []
    fees: list[float] = []
    top: tuple[float, float] | None = None
    for line in text[start.start():].splitlines()[1:]:
        line = line.strip()
        if (r := _TIER_RANGE.match(line)):
            lows.append(number(r[1]))
            fees.append(number(r[3].replace(",", ".")))
        elif (t := _TIER_TOP.match(line)):
            top = (number(t[1]), number(t[2].replace(",", ".")))
            break
    if top is None or not lows or lows[0] != 0:
        return [], []
    tiers = [[hi, fee] for hi, fee in zip(lows[1:] + [top[0]], fees)] + [[math.inf, top[1]]]
    if any(b[0] <= a[0] for a, b in zip(tiers, tiers[1:])):
        return [], []
    return symbols, tiers


def _italian_cfd_tiers(text: str) -> list[list[float]]:
    """Treptele de taxă fixă de după „Acțiuni CFD Italia”: ``[[limită superioară, taxă], …]`` (ultima = ``inf``)."""
    start = text.find("Acțiuni CFD Italia")  # i18n: date
    if start < 0:
        return []
    tiers: list[list[float]] = []
    for line in text[start:].splitlines()[1:]:
        line = line.strip()
        m = re.match(r"^(\d[\d,]*)\s*-\s*(\d[\d,]*) EUR (\d+(?:,\d+)?) EUR$", line)
        top = re.match(r"^peste (\d[\d,]*) EUR (\d+(?:,\d+)?) EUR$", line)
        if m:
            tiers.append([number(m[2]), number(m[3].replace(",", "."))])
        elif top:
            tiers.append([math.inf, number(top[2].replace(",", "."))])
            break
        # i18n: date
        elif tiers or line.startswith("Valoarea") or line.startswith("Acțiuni CFD Italia"):
            if tiers:
                break
    if len(tiers) < 2 or tiers[-1][0] != math.inf or any(b[0] <= a[0] for a, b in zip(tiers, tiers[1:])):
        return []
    return tiers


# --------------------------------------------------------------------------- #
# Asamblare
# --------------------------------------------------------------------------- #
def build_specs(stock_specs: dict[str, dict[str, Any]], stock_swaps: dict[str, tuple[float, float, bool]],
                cfd_specs: dict[str, dict[str, Any]], other_swaps: dict[str, tuple[float, float, str]],
                short_never_positive: Sequence[str] = ()) -> tuple[list[InstrumentSpec], list[str]]:
    """Unește specificațiile cu swap-urile; rândurile invalide sau duplicate merg în probleme (nu în tabel)."""
    specs: list[InstrumentSpec] = []
    problems: list[str] = []
    for sym, s in stock_specs.items():
        swap = stock_swaps.get(sym)
        notes = []
        if swap is not None and swap[0] == 0 and swap[1] == 0:
            notes.append("swap 0 în tabelul XTB")  # i18n: date
        if s["commission_pct"] or s["commission_min"]:
            notes.append(f"comision în tabel: {s['commission_pct'] * 100:g}% min {s['commission_min']:g}")  # i18n: date
        specs.append(InstrumentSpec(
            symbol=sym, kind="cfd", currency=s["currency"], description=s["description"], category=s["category"],
            min_trade_value=s["min_trade_value"], spread_floor_pct=s["spread_floor_pct"], fx_fee_pct=s["fx_fee_pct"],
            hours=s["hours"], swap_long_daily_pct=swap[0] if swap else None,
            swap_short_daily_pct=swap[1] if swap else None, shortable=swap[2] if swap else None,
            close_only=s["close_only"], source="stock_specs;stock_swaps" if swap else "stock_specs",
            notes="; ".join(notes)))
    missing_swap = [s for s in stock_specs if s not in stock_swaps]
    if missing_swap:
        problems.append(_t("xtb_pdf.build_specs.actiuni_etf_cfd", missing_swap=len(missing_swap))
                        + ", ".join(missing_swap[:15]) + (" …" if len(missing_swap) > 15 else ""))
    orphan = [s for s in stock_swaps if s not in stock_specs]
    if orphan:
        problems.append(_t("xtb_pdf.build_specs.simboluri_au_swap", orphan=len(orphan))
                        + ", ".join(orphan[:15]) + (" …" if len(orphan) > 15 else ""))
    for sym, s in cfd_specs.items():
        swap = other_swaps.get(sym)
        # i18n: date
        notes = [f"simbol XTB fără corespondent Yahoo automat; volum în loturi (valoare nominală: {s['nominal']})"]
        if s["spread_note"]:
            notes.append(f"spread în tabel: {s['spread_note']}")  # i18n: date
        specs.append(InstrumentSpec(
            symbol=sym, kind="cfd", currency=s["currency"], description=s["description"], category=s["category"],
            hours=s["hours"], swap_long_daily_pct=swap[0] if swap else None,
            swap_short_daily_pct=swap[1] if swap else None,
            source="cfd_specs;other_swaps" if swap else "cfd_specs", notes="; ".join(notes)))
    orphan = [s for s in other_swaps if s not in cfd_specs]
    if orphan:
        problems.append(_t("xtb_pdf.build_specs.cfd_uri_au", orphan=len(orphan))
                        + ", ".join(orphan[:15]) + (" …" if len(orphan) > 15 else ""))
    # validare cu regulile încărcării; un rând invalid nu intră în tabel. Misiunea 31: numele XTB și forma Yahoo
    # ținute separat (broker.SymbolKeys) — un CFD pe marfă nu mai cade ca dublură a unei acțiuni cu aceeași formă Yahoo
    valid: list[InstrumentSpec] = []
    seen = SymbolKeys()
    for spec in specs:
        _, errs = parse_instruments([spec.to_row()], INSTRUMENT_COLUMNS, f"{spec.symbol}",
                                    short_never_positive=tuple(short_never_positive))
        if errs:
            problems += [_t("xtb_pdf.build_specs.rand_exclus", e=e) for e in errs]
            continue
        hit = seen.clash(spec.symbol, spec.kind, spec.category)
        if hit is not None:
            problems.append(_t("xtb_pdf.build_specs.rand_exclus_are", symbol=spec.symbol, dup=hit[0]))
            continue
        seen.add(spec.symbol, spec.kind, spec.category, spec.symbol)
        valid.append(spec)
    return valid, problems


def short_rule_categories(stock_swaps_text: str, other_swaps_text: str) -> list[str]:
    """Categoriile pentru care documentele spun că swap-ul short „nu poate fi pozitiv”."""
    rule = r"SHORT.{0,160}?nu poate (?:să )?fi pozitiv"  # i18n: date
    out = []
    if re.search(rule, re.sub(r"\s+", " ", stock_swaps_text), re.IGNORECASE):
        out += ["acțiuni", "etf"]  # i18n: date
    if re.search(rule, re.sub(r"\s+", " ", other_swaps_text), re.IGNORECASE):
        # i18n: date
        out += ["indici", "mărfuri"]  # secțiunea 3 a tabelului: CFD pe indici și pe mărfuri
    return out


def build_profile(fees: dict[str, Any], reports: Sequence[DocumentReport], account_currency: str,
                  short_categories: Sequence[str], today: dt.date) -> dict[str, Any]:
    """Structura ``profile.toml`` (pentru ``broker.toml_dumps``)."""
    docs = [r for r in reports if r.key in DOC_TITLES]
    valid_from = next((r.valid_from for r in docs if r.key == "fees" and r.valid_from), None) or \
        min((r.valid_from for r in docs if r.valid_from), default=None)
    retrieved = max((r.retrieved_at for r in docs if r.retrieved_at), default=today)
    profile: dict[str, Any] = {
        "profile": {
            "name": "xtb", "display_name": "XTB", "account_currency": account_currency,
            "valid_from": valid_from or today, "retrieved_at": retrieved,
            "source": "importat din documentele oficiale XTB (vezi [[documents]])",
            "notes": (f"Generat la {today:%d.%m.%Y}. Levierul și nivelul de închidere forțată nu apar în aceste "
                      "documente: completează [leverage] și closeout_level din Regulament / platformă dacă vrei alte "
                      "valori decât cele generice ale programului. Spread-ul real e variabil și nu e publicat."),
        },
    }  # i18n: date
    for key in ("commission", "fx_fee", "defaults"):
        if fees.get(key):
            profile[key] = fees[key]
    profile["swap"] = {"convention": "calendar", "short_never_positive": list(short_categories)}
    profile["documents"] = [{
        "key": r.key, "title": DOC_TITLES[r.key], **({"valid_from": r.valid_from} if r.valid_from else {}),
        "retrieved_at": r.retrieved_at or today, "source": r.file,
    } for r in docs]
    if fees.get("taxes"):
        profile["taxes"] = fees["taxes"]
    if fees.get("dividend_tax"):
        profile["dividend_tax"] = fees["dividend_tax"]
    if fees.get("dividends"):
        profile["dividends"] = fees["dividends"]
    return profile


# --------------------------------------------------------------------------- #
# PDF-uri
# --------------------------------------------------------------------------- #
def read_pdf(path: Path, with_tables: bool = False) -> tuple[list[str], list[list[Any]], list[str]]:
    """``(textele paginilor, tabelele paginilor, erori)``; o pagină care nu se poate citi nu oprește restul."""
    import pdfplumber  # dependență opțională, doar pentru acest importator

    texts: list[str] = []
    tables: list[list[Any]] = []
    errors: list[str] = []
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            try:
                texts.append(page.extract_text() or "")
            except Exception as exc:  # noqa: BLE001 — orice eroare a unei pagini e raportată, nu oprește importul
                texts.append("")
                errors.append(_t("xtb_pdf.read_pdf.pagina_textul_nu", i=i, exc=exc))
            if with_tables:
                try:
                    tables.append(page.extract_tables() or [])
                except Exception as exc:  # noqa: BLE001
                    tables.append([])
                    errors.append(_t("xtb_pdf.read_pdf.pagina_tabelele_nu", i=i, exc=exc))
    return texts, tables, errors


def run_import(pdfs: Iterable[Path], account_currency: str = "EUR", today: dt.date | None = None) -> ImportResult:
    """Citește PDF-urile (tipul recunoscut din text) și construiește tabelul și profilul."""
    today = today or dt.date.today()
    reports: list[DocumentReport] = []
    problems: list[str] = []
    stock_specs: dict[str, dict[str, Any]] = {}
    stock_swaps: dict[str, tuple[float, float, bool]] = {}
    cfd_specs: dict[str, dict[str, Any]] = {}
    other_swaps: dict[str, tuple[float, float, str]] = {}
    fees: dict[str, Any] = {}
    stock_swaps_text = other_swaps_text = ""
    for path in pdfs:
        path = Path(path)
        try:
            texts, tables, errors = read_pdf(path, with_tables=True)
        except Exception as exc:  # noqa: BLE001 — fișier lipsă / PDF corupt: raportat, restul continuă
            problems.append(_t("xtb_pdf.run_import.nu_poate_fi", name=path.name, exc=exc))
            continue
        kind = classify(texts[0] if texts else "")
        if kind is None:
            problems.append(_t("xtb_pdf.run_import.tip_de_document", name=path.name))
            continue
        if any(r.key == kind for r in reports):
            problems.append(_t("xtb_pdf.run_import.al_doilea_document", name=path.name, kind=kind))
            continue
        rep = DocumentReport(kind, path.name, len(texts), document_date("\n".join(texts[:2])),
                             dt.date.fromtimestamp(path.stat().st_mtime))
        rep.unparsed += errors
        if kind == "stock_specs":
            stock_specs, bad = parse_stock_specs(texts)
            rep.parsed, rep.unparsed = len(stock_specs), rep.unparsed + bad
        elif kind == "stock_swaps":
            stock_swaps, bad = parse_stock_swaps(texts)
            stock_swaps_text = "\n".join(texts[:3])
            rep.parsed, rep.unparsed = len(stock_swaps), rep.unparsed + bad
        elif kind == "other_swaps":
            other_swaps, bad = parse_other_swaps(texts)
            other_swaps_text = "\n".join(texts)
            rep.parsed, rep.unparsed = len(other_swaps), rep.unparsed + bad
        elif kind == "cfd_specs":
            cfd_specs, bad, notes = parse_cfd_specs(list(zip(texts, tables)))
            rep.parsed, rep.unparsed, rep.notes = len(cfd_specs), rep.unparsed + bad, notes
        else:
            fees, found, missing = parse_fees("\n".join(texts))
            rep.parsed = len(found)
            rep.notes = [_t("xtb_pdf.run_import.gasit", x=x) for x in found] \
        + [_t("xtb_pdf.run_import.negasit_completeaza_manu", x=x) for x in missing]
        if rep.valid_from is None:
            rep.notes.append(_t("xtb_pdf.run_import.data_intrarii_in"))
        reports.append(rep)
    short_categories = short_rule_categories(stock_swaps_text, other_swaps_text)
    specs, build_problems = build_specs(stock_specs, stock_swaps, cfd_specs, other_swaps, short_categories)
    problems += build_problems
    profile = build_profile(fees, reports, account_currency, short_categories, today)
    return ImportResult(specs, profile, reports, problems)


def report_text(result: ImportResult, out_dir: Path, profile_path: Path) -> str:
    lines = [_t("xtb_pdf.report_text.import_xtb", today=dt.date.today()), ""]
    for r in result.reports:
        date = _t("xtb_pdf.report_text.in_vigoare_din", valid_from=r.valid_from) if r.valid_from \
            else _t("xtb_pdf.report_text.fara_data_gasita")
        lines.append(_t("xtb_pdf.report_text.pagini_randuri_reguli", file=r.file, key=r.key, pages=r.pages,
                        date=date, parsed=r.parsed, unparsed=len(r.unparsed)))
        lines += [f"    {n}" for n in r.notes]
        lines += [f"    NEPARSAT {u}" for u in r.unparsed]
    lines += ["", _t("xtb_pdf.report_text.instrumente_scrise_in", specs=len(result.specs),
                     p1=out_dir / 'instruments.csv'),
              _t("xtb_pdf.report_text.profil", profile_path=profile_path)]
    if result.problems:
        lines += ["", "Probleme:"] + [f"    {p}" for p in result.problems]
    lines += ["", _t("xtb_pdf.report_text.de_completat_manual")]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class WrittenImport:
    """Ce a scris :func:`write_import`."""

    profile_path: Path
    csv_path: Path
    archived: Path | None
    changelog: Path | None
    changes: Any


def write_import(result: ImportResult, out: Path, pdf_names: Sequence[str]) -> WrittenImport:
    """Scrie ``instruments.csv`` (versiunea veche în ``history/``), ``profile.toml`` (un profil scris de mână nu e
    suprascris: atunci ``profile.imported.toml``) și ``import_report.txt`` în ``out`` (linia de comandă și asistentul
    din aplicație)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "instruments.csv"
    archived, changelog, changes = record_import(csv_path, result.specs,
                                                 lambda: write_instruments_csv(result.specs, csv_path),
                                                 "import xtb_pdf (" + ", ".join(pdf_names) + ")")
    profile_path = out / PROFILE_FILE
    if profile_path.is_file() and GENERATED_MARKER not in profile_path.read_text(encoding="utf-8")[:300]:
        profile_path = out / "profile.imported.toml"  # nu suprascrie un profil scris de mână
    archive(profile_path)  # și profilul generat anterior rămâne în history/
    header = (f"{GENERATED_MARKER} la {dt.date.today():%d.%m.%Y} din PDF-urile XTB.\n"
              "Toate procentele sunt FRACȚII (0.001 = 0,1%). Datele sunt ale XTB și se schimbă: reimportă când apar\n"
              "versiuni noi ale documentelor. Nu constituie recomandare.")  # i18n: date
    profile_path.write_text(toml_dumps(result.profile, header=header), encoding="utf-8")
    (out / REPORT_FILE).write_text(report_text(result, out, profile_path), encoding="utf-8")
    return WrittenImport(profile_path, csv_path, archived, changelog, changes)


def main(argv: Sequence[str] | None = None) -> int:
    ensure_utf8_stdio()
    p = argparse.ArgumentParser(description=_t("xtb_pdf.main.importa_pdf_urile"))
    p.add_argument("--specs", nargs="*", default=[], help=_t("xtb_pdf.main.tabelele_de_specificatii"))
    p.add_argument("--swaps", nargs="*", default=[], help=_t("xtb_pdf.main.tabelele_de_swap"))
    p.add_argument("--fees", nargs="*", default=[], help=_t("xtb_pdf.main.tabelul_de_comisioane"))
    p.add_argument("--out", default="brokers/xtb", help=_t("xtb_pdf.main.directorul_profilului_im"))
    p.add_argument("--account-currency", default="EUR", help=_t("xtb_pdf.main.moneda_contului_tau"))
    args = p.parse_args(argv)
    pdfs = [Path(x) for x in args.specs + args.swaps + args.fees]
    if not pdfs:
        p.error(_t("xtb_pdf.main.da_cel_putin"))
    result = run_import(pdfs, args.account_currency.upper())
    out = Path(args.out)
    written = write_import(result, out, [p.name for p in pdfs])
    archived, changelog, changes = written.archived, written.changelog, written.changes
    n = len(result.specs)
    profile_path = written.profile_path
    for r in result.reports:
        print(_t("xtb_pdf.main.citite_neparsate", file=r.file, key=r.key, parsed=r.parsed, unparsed=len(r.unparsed)))
    print(_t("xtb_pdf.main.instrumente_profil_rapor", n=n, p1=out / 'instruments.csv', profile_path=profile_path,
             p2=out / REPORT_FILE))
    print(_t("xtb_pdf.main.versiunea_anterioara_a", p1=archived or _t("xtb_pdf.main.nu_exista"), changelog=changelog)
          + ("" if not changes.empty else _t("xtb_pdf.main.niciuna")))
    if result.problems:
        print(_t("xtb_pdf.main.probleme_vezi_raportul", problems=len(result.problems)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
