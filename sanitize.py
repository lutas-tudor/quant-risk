"""sanitize.py — textul fără date personale: sume, căi absolute, emailuri, simboluri (misiunea 7, 2.3).

Folosit de jurnalul programului (``console.setup_file_log``: fiecare rând, inclusiv traceback-urile) și de pachetul de
feedback (``tools/review_pack.py``). Simbolurile cunoscute (jurnal, listă, rulări, analiza curentă) se înregistrează
cu :func:`register_symbols`; simbolurile în stil Yahoo / XTB (SAP.DE, AAPL.US, BTC-USD) sunt ascunse oricum.
"""

from __future__ import annotations

import csv
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from i18n import t

CURRENCY = r"(?:EUR|USD|GBP|GBp|CHF|SEK|DKK|NOK|PLN|RON|€|\$|£)"
MONEY_RE = re.compile(rf"[-+−]?\d[\d  ,.]*\d?\s?{CURRENCY}(?![A-Za-z])|{CURRENCY}\s?[-+−]?\d[\d  ,.]*")
#: Căile absolute. Misiunea 18 (blocant găsit pe pachetul pilot): folderele Windows pot avea spații (un utilizator
#: „Ion Popescu” în calea profilului, un folder „qr m18 țară încercare”); înainte potrivirea se oprea la primul
#: spațiu, iar numele de familie rămânea în pachetul de feedback. Un segment cu spații e acceptat când îl urmează un separator; numele utilizatorului
#: (segmentul de după „Users”) e ascuns întreg, chiar și la sfârșitul rândului.
_SEG = r"[^\\/\r\n\"'`<>|*?]"
_LAST = r"[^\s\\/\"'`<>|*?]*"
PATH_RE = re.compile(rf"[A-Za-z]:[\\/](?i:users)[\\/]{_SEG}+(?:[\\/](?:{_SEG}*[\\/])*{_LAST})?"
                     rf"|[A-Za-z]:[\\/](?:{_SEG}*[\\/])*{_LAST}"
                     r"|(?:\\\\|/(?:home|Users|tmp|var|mnt)/)[^\s\"'`<>|]*")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
#: Simboluri în stilul Yahoo / XTB (ex. SAP.DE, VOD.L, AAPL.US, BTC-USD), chiar dacă nu sunt înregistrate.
SYMBOL_RE = re.compile(r"\b[A-Z0-9][A-Z0-9&]{0,9}(?:\.(?:DE|PA|AS|MI|MC|BR|LS|HE|VI|L|SW|ST|CO|OL|WA|US|UK|FR|NL|IT|ES"
                       r"|PL|CH|IE|TO|HK|T)|-(?:USD|EUR|USDT))\b")
#: Tickerii din mesajele bibliotecilor de date (misiunea 14, A13-19: „$XXXXZZ: possibly delisted”, „Quote not found
#: for symbol: BTCUSD”, „Failed to get ticker 'X'”, „['X']: …”): orice text tastat de utilizator, nu doar simbolurile
#: din listă / jurnal.
LOG_SYMBOL_RE = re.compile(r"(?i)(?<![\w$])\$[^\s:$]+(?=:)|(\bsymbols?\s*[:=]\s*)[^\s\"'},;)\]]+"
                           r"|(\btickers?\s*['\"])[^'\"]+(?=['\"])|(\[')[^']+(?='\])")
#: Prețurile / valorile cu etichetă („S0: 84.67”, „preț 201.5”, „entry 201.5”), fără monedă scrisă după ele;
#: cuvintele din ambele limbi ale interfeței (jurnalul poate fi scris în oricare).
PRICE_RE = re.compile(r"(?i)\b(S0|preț(?:ul)?(?: de start| de intrare)?|intrare|țintă|ținta|"  # i18n: date
                      r"(?:start |entry )?price|entry|target|stop|capital|sold|balance|equity|"
                      r"valoare(?:a)?(?: poziției)?|(?:position )?value|bid|ask)"  # i18n: date
                      r"(\s*[:=]?\s*)[-+]?\d[\d  ,.]*\d")

#: Misiunea 35 (X1): în pachetul de feedback, după :class:`Sanitizer`, orice număr rămas devine ``<valoare>``, în afară
#: de formele de mai jos (:func:`mask_values`). Un număr: semn, cifre cu separatori „.” / „,”, exponent.
_NUMBER = r"[-+−±]?\d+(?:[.,]\d+)*(?:[eE][-+]?\d+)?"
_NUM = rf"(?<![\w.,]){_NUMBER}(?!\d|[.,]\d)"  # lipit de o literă după el („83,10σ”) tot e un număr
# i18n: date — unitățile de numărare (română + engleză) care păstrează numărul dinaintea lor („5.000 de traiectorii”,
# „60 de zile”, „1,260 returns”); NU cantitățile poziției (acțiuni, unități, loturi) și nici cuvintele scurte (s, an, zi)
COUNT_UNITS: tuple[str, ...] = ("traiectorii", "traiectorie", "randamente", "bare", "bară", "zile", "luni", "săptămâni",
                                "ani", "rulări", "modele", "pe model", "din 100", "paths", "returns", "bars", "bar",
                                "days", "day", "months", "weeks", "years", "runs", "models", "per model", "in 100",
                                "out of 100")
_UNITS = "|".join(sorted(map(re.escape, COUNT_UNITS), key=len, reverse=True))
_KEEP = "|".join((
    r"(?<![\w.,])\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?(?!\d)",  # data ISO (+ ora): jurnalul, ferestrele
    r"(?<![\w.,])\d{1,2}\.\d{1,2}\.\d{4}(?!\d)",  # data în română
    r"(?<![\w.,])\d{1,2}:\d{2}(?::\d{2})?(?!\d|[.,]\d)",  # ora; levierul 1:20
    r"(?<![\w.,])\d{1,4}[dwmy](?!\w)",  # codul orizontului: 1y, 6m, 120d
    r"(?<![\w.,])\d{1,2}\.\d{1,2}\.\d{1,2}(?![\d.]|,\d)",  # versiunea 0.9.5
    r"(?<=[A-Za-z]\()\d+(?:,\d+)*(?=\))",  # GJR-GARCH(1,1)
    rf"{_NUM}\s?(?:%|pp\b|R\b|×)",  # procent, puncte procentuale, multiplu de risc R, 5×
    rf"{_NUM}(?:\s?[–-]\s?\d+)?\s(?:de\s)?(?:{_UNITS})(?![\w-])",  # numărători marcate (60–252 de zile)
    r"\b(?:seed|Errno|WinError|HTTP Error)\s*[:=]?\s*\d+",
))
_VALUE_RE = re.compile(rf"(?P<keep>{_KEEP})|{_NUM}")

_REGISTERED: set[str] = set()


def _file_form(symbol: str) -> str:
    """Simbolul așa cum apare în numele fișierelor (GC=F → GC_F, ^GDAXI → _GDAXI): și el trebuie ascuns (misiunea 38)."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", symbol)


def register_symbols(symbols: Iterable[str]) -> None:
    """Simbolurile de ascuns în jurnalul programului (și forma lor fără sufix: SAP.DE → SAP)."""
    for s in symbols:
        s = (s or "").strip()
        if len(s) < 2:
            continue
        _REGISTERED.add(s)
        _REGISTERED.add(_file_form(s))
        base = re.split(r"[.\-:]", s)[-1 if ":" in s else 0]
        if len(base) >= 3:
            _REGISTERED.add(base)


def registered_symbols() -> list[str]:
    return sorted(_REGISTERED)


def _sql_symbols(db: Path, table: str) -> list[str]:
    if not db.is_file():
        return []
    try:
        with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as con:
            return [r[0] for r in con.execute(f"SELECT DISTINCT symbol FROM {table}")]  # noqa: S608 - nume fix
    except sqlite3.Error:
        return []


def known_symbols(data_dir: Path | str, runs_dir: Path | str) -> list[str]:
    """Simbolurile din jurnal, din lista de urmărire și din indexul rulărilor (doar pentru a le ascunde), plus forma
    lor fără sufix (SAP.DE → SAP)."""
    data_dir, runs_dir = Path(data_dir), Path(runs_dir)
    out = _sql_symbols(data_dir / "journal.sqlite", "analyses") + _sql_symbols(data_dir / "watchlist.sqlite", "items")
    index = runs_dir / "index.csv"
    if index.is_file():
        try:
            with index.open(encoding="utf-8", newline="") as f:
                out += [r.get("symbol", "") for r in csv.DictReader(f)]
        except (OSError, csv.Error):
            pass
    extra = [_file_form(s) for s in out if s]
    for s in out:
        base = re.split(r"[.\-:]", s)[-1 if ":" in s else 0]
        if len(base) >= 3:
            extra.append(base)
    return sorted(set(out + extra))


@dataclass
class Sanitizer:
    """Înlocuiește sumele, căile, adresele și simbolurile cunoscute (cele mai lungi întâi)."""

    symbols: Sequence[str] = ()
    _symbol_re: re.Pattern[str] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        names = sorted({s.strip() for s in self.symbols if s and len(s.strip()) >= 2}, key=len, reverse=True)
        if names:
            # sensibil la majuscule: simbolurile sunt scrise cu majuscule, cuvintele obișnuite („test”, „sapă”) nu
            self._symbol_re = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9])")

    def __call__(self, text: str) -> str:
        symbol, value = t("sanitize.symbol"), t("sanitize.value")
        text = PATH_RE.sub(t("sanitize.path"), text)
        text = EMAIL_RE.sub(t("sanitize.email"), text)
        if self._symbol_re is not None:
            text = self._symbol_re.sub(symbol, text)
        text = LOG_SYMBOL_RE.sub(lambda m: next((g for g in m.groups() if g), "") + symbol, text)
        text = SYMBOL_RE.sub(symbol, text)
        text = MONEY_RE.sub(t("sanitize.money"), text)
        return PRICE_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{value}", text)


_CACHED: list = [Sanitizer(), None]  # (sanitizer, mulțimea de simboluri pentru care e construit)


def clean(text: str, extra_symbols: Iterable[str] = ()) -> str:
    """Curăță ``text`` cu simbolurile înregistrate (+ ``extra_symbols``)."""
    extra = list(extra_symbols)
    if extra:
        return Sanitizer(registered_symbols() + extra)(text)
    key = frozenset(_REGISTERED)
    if _CACHED[1] != key:  # alte simboluri înregistrate: expresia se reconstruiește o dată
        _CACHED[0], _CACHED[1] = Sanitizer(sorted(key)), key
    return _CACHED[0](text)


def mask_values(text: str) -> str:
    """Misiunea 35 (X1): după :class:`Sanitizer`, în liniile pachetului de feedback (antet, avertismente, jurnal),
    orice număr rămas → ``<valoare>``, în afară de procente / pp / R / ×, date, ore, versiuni, ordinul modelului
    (``GARCH(1,1)``), seed / coduri de eroare și numerele urmate de o unitate din :data:`COUNT_UNITS`. Prețurile,
    cantitățile poziției și bugetele fără monedă scrisă devin astfel ``<valoare>`` (cu monedă: ``<sumă>`` deja)."""
    value = t("sanitize.value")
    return _VALUE_RE.sub(lambda m: m.group(0) if m.group("keep") is not None else value, text)


__all__ = ["COUNT_UNITS", "LOG_SYMBOL_RE", "Sanitizer", "clean", "known_symbols", "mask_values", "register_symbols",
           "registered_symbols"]
