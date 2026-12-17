"""data_manager.py — preluare OHLCV, curățare și cache local Parquet.

Pattern „Download Once, Slice Forever":
  * prima cerere pentru un simbol descarcă TOT istoricul disponibil și îl salvează
    în ``<cache_dir>/<simbol>__<interval>.parquet`` (+ un fișier ``.meta.json``);
  * cererile următoare taie (slice) din cache, fără rețea;
  * după ``max_age_hours`` cache-ul se actualizează INCREMENTAL (doar ultimele
    bare, cu suprapunere). Dacă în zona suprapusă prețurile ajustate s-au schimbat
    (dividend, split), istoricul se re-descarcă integral, ca seria să rămână
    consistentă; la fel când răspunde altă sursă decât cea a prețurilor din cache (misiunea 39);
  * dacă actualizarea eșuează (offline) dar există cache, se servesc datele din
    cache, marcate ``stale=True``.

Sursele de date sunt interschimbabile (:class:`DataProvider`):
  * :class:`YFinanceProvider` — gratuit, fără cheie API (sursa principală);
  * :class:`CsvProvider` — fișiere CSV locale (ex. exporturi din broker).

Notă: XTB a dezactivat xAPI pe 14.03.2025, deci nu există provider XTB. Interfața
permite adăugarea unuia dacă accesul revine.

Coloanele returnate sunt mereu: Open, High, Low, Close, Adj Close, Volume;
indexul este un ``DatetimeIndex`` naiv (fără fus orar), sortat și fără duplicate.
``risk_engine`` folosește ``Adj Close`` (randament total, cu dividende).
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable

import numpy as np
import pandas as pd
import certs
import datahome
import symbol_links
import i18n
from i18n import Text, lazy_texts, t

logger = logging.getLogger(__name__)
# misiunea 18 (blocant): înaintea oricărui import al lui curl_cffi (yfinance), certificatele HTTPS pe o cale pe care
# libcurl o poate deschide — altfel, cu „ț / ș / ă” în calea programului, nicio descărcare nu merge („negăsit”)
certs.ensure_ca_bundle()

OHLCV_COLUMNS: tuple[str, ...] = ("Open", "High", "Low", "Close", "Adj Close", "Volume")
#: Misiunea 36 (E9): moneda raportată de sursă în același răspuns (Yahoo: „GBp” = pence, „GBP” = lire), purtată de
#: ``DataFrame.attrs`` până în metadatele cache-ului (``currency``); fără ea, cheia lipsește (metadatele vechi rămân).
CURRENCY_ATTR = "source_currency"
#: Misiunea 37 (E2): mesajul „structura yfinance s-a schimbat” e scris o singură dată pe proces.
_source_currency_lock = threading.Lock()
_source_currency_reported = False
#: Misiunea 37 (E4): momentul ultimei re-descărcări cerute (metadatele cache-ului).
REFRESHED_KEY = "refreshed_at"
#: Misiunea 37 (r7): amprenta fișierului CSV din care s-au citit prețurile (metadatele cache-ului).
SOURCE_STAMP_KEY = "source_stamp"
#: Misiunea 39 (E4): sursa dinaintea ultimei reconstruiri a seriei (metadatele cache-ului; scoasă la actualizarea
#: următoare). Textul se compune la citire, în limba de atunci.
SOURCE_CHANGED_KEY = "source_changed_from"
#: Numele surselor în texte (nume proprii, la fel în ambele limbi); altă sursă = numele ei din program.
SOURCE_LABELS = {"csv": "CSV", "yfinance": "Yahoo Finance"}
#: Cât după o reconstruire o nouă descărcare (aceeași rulare) îi păstrează nota.
SOURCE_NOTE_KEPT = timedelta(minutes=10)
#: Misiunea 39 (r1, r2): seria salvată din fișierul tău (CSV) nu e înlocuită, la o actualizare obișnuită, de una a altei surse
#: prea scurtă pentru o analiză (``simulation.MIN_OBS`` randamente, deci o bară în plus; test) și mai scurtă decât ea. Invers
#: (CSV-ul tău scurt peste prețuri de la rețea) și la simbolurile „…=X” (folosite mai ales drept curs, unde contează doar ultima
#: închidere; o pereche analizată ca instrument nu are nici ea protecția): fără limită.
MIN_SERIES_BARS = 61
#: Misiunea 37 (E3): cât ține minte managerul o actualizare sau o descărcare eșuată (aplicația rulează ore întregi: o
#: rețea revenită se observă după acest interval; o cerere explicită o ignoră).
FAILURE_MEMORY_MINUTES = 3.0
SUPPORTED_INTERVALS: tuple[str, ...] = ("1d", "1wk", "1mo")

#: Bare pe an pentru ``RiskEngineConfig.periods_per_year`` (acțiuni/ETF).
#: Pentru crypto zilnic folosiți 365.
PERIODS_PER_YEAR: Mapping[str, int] = {"1d": 252, "1wk": 52, "1mo": 12}

#: Sufixe de piață XTB → sufixe Yahoo Finance (``AAPL.US`` → ``AAPL``).
XTB_TO_YAHOO_SUFFIX: Mapping[str, str] = {
    "US": "",
    "DE": ".DE",
    "UK": ".L",
    "FR": ".PA",
    "NL": ".AS",
    "ES": ".MC",
    "IT": ".MI",
    "PL": ".WA",
    "CH": ".SW",
    "BE": ".BR",
    "PT": ".LS",
    "DK": ".CO",
    "SE": ".ST",
    "NO": ".OL",
    "FI": ".HE",
}

_COLUMN_ALIASES: Mapping[str, str] = {
    "open": "Open",
    "high": "High",
    "low": "Low",
    "close": "Close",
    "adj close": "Adj Close",
    "adj_close": "Adj Close",
    "adjclose": "Adj Close",
    "volume": "Volume",
}
_DATE_COLUMNS: tuple[str, ...] = ("date", "datetime", "time", "timestamp")
#: Misiunea 36 (D3): decalajul de fus de la finalul unei date CU ORĂ („… 00:00:00+01:00”, „…T00:00:00Z”, „-0500”).
_TZ_SUFFIX = re.compile(r"^(.*\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(?:Z|[+-]\d{2}:?\d{2})$")


def _local_dates(column: pd.Series) -> pd.Series:
    """Datele unui CSV în ora LOCALĂ a fiecărui rând (misiunea 36, D3): decalajul de fus e scos înaintea conversiei.

    Înainte, ``utc=True`` muta o dată cu decalaj pozitiv în ziua anterioară (luni 00:00 +01:00 → duminică 23:00 UTC):
    o serie europeană exportată din pandas părea „pe calendar” (bare în weekend, 365 pe an). Fără decalaj (fișierele
    obișnuite, ``samples/``) citirea e exact cea de dinainte."""
    if pd.api.types.is_string_dtype(column) or column.dtype == object:
        text = column.astype(str)
        has_tz = text.str.match(_TZ_SUFFIX)
        if has_tz.any():
            column = column.where(~has_tz, text.str.replace(_TZ_SUFFIX, r"\1", regex=True))
    return pd.to_datetime(column, errors="coerce", utc=True).dt.tz_localize(None)

#: ``DataFrame.attrs`` al datelor curățate: datele (ISO) rândurilor eliminate pentru preț ≤ 0 (păstrate și în
#: metadatele cache-ului, cheia ``dropped_nonpositive``, ca analiza să le poată spune — misiunea 15, A13-09).
DROPPED_ATTR = "dropped_nonpositive"
#: ``Series.attrs``: sursa a răspuns explicit la dividende (și „fără dividende”). O serie goală fără el = răspuns
#: neconfirmat, tratat ca un eșec (misiunea 38, E4: o serie goală nu înlocuiește una validă când sursa a căzut).
DIVIDENDS_ANSWERED = "dividends_answered"
#: Misiunea 40 (E4, F9): rândurile CSV fără dată, fără Close numeric sau tăiate la final (mai puține câmpuri decât antetul,
#: fără sfârșit de rând), ignorate la citire: datele lor („?” fără dată) și dacă ultimul rând al fișierului e printre ele.
INCOMPLETE_ATTR = "incomplete_rows"
INCOMPLETE_LAST_KEY = "incomplete_last"
#: Misiunea 40 (E4, F8): sursa n-a avut coloana Adj Close (prețurile ajustate = închiderile): doar în metadate, doar atunci.
UNADJUSTED_ATTR = "unadjusted"
#: r2: coloana Adj Close prezentă, dar fără nicio valoare în citirea de acum — „neajustat” doar la o citire a ÎNTREGULUI
#: fișier (o felie a actualizării incrementale poate avea goluri doar pe ultimele rânduri).
EMPTY_ADJ_ATTR = "adj_close_empty"

#: Gazda Yahoo verificată când yfinance întoarce un tabel gol: fără rețea yfinance nu ridică mereu o excepție (fusul
#: orar nu se poate citi → „possibly delisted”, tabel gol), deci gol ≠ simbol inexistent (misiunea 15, A13-08).
YAHOO_HOST = "query2.finance.yahoo.com"
PROBE_TIMEOUT_SECONDS = 5.0


def source_reachable(host: str = YAHOO_HOST, port: int = 443, timeout: float = PROBE_TIMEOUT_SECONDS) -> bool:
    """O conexiune TCP la sursă (sau la proxy-ul HTTPS configurat, prin care trece și yfinance) se deschide?

    Fără internet: numele nu se rezolvă sau conexiunea e refuzată → ``False``. Nu trimite nicio cerere HTTP."""
    import socket
    import urllib.parse
    import urllib.request

    proxy = urllib.request.getproxies().get("https")
    if proxy and not urllib.request.proxy_bypass(host):
        parsed = urllib.parse.urlsplit(proxy if "://" in proxy else f"http://{proxy}")
        if parsed.hostname:
            host, port = parsed.hostname, parsed.port or 80
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# Excepții
# --------------------------------------------------------------------------- #
#: Timeout-ul unei cereri HTTP yfinance (secunde); limita totală e ``DataManagerConfig.fetch_deadline_seconds``.
YF_TIMEOUT_SECONDS = 15


class DataManagerError(Exception):
    """Clasa de bază pentru erorile modulului de date."""


class ProviderError(DataManagerError):
    """Sursa de date a eșuat (rețea, serviciu indisponibil, bibliotecă lipsă)."""


class SourceUnavailableError(ProviderError):
    """Sursa nu răspunde (fără internet, proxy oprit): simbolul NU e declarat inexistent (misiunea 15, A13-08)."""


class SymbolNotFoundError(DataManagerError):
    """Simbolul nu a returnat date la nicio sursă, deși sursa a răspuns."""


class _SeriesTooShort(DataManagerError):
    """Intern: seria unei alte surse e prea scurtă ca să înlocuiască seria salvată (``bars`` = câte bare are)."""

    def __init__(self, bars: int) -> None:
        super().__init__(bars)
        self.bars = bars


class InvalidDataError(DataManagerError):
    """Datele primite sunt goale sau neutilizabile după curățare."""


# --------------------------------------------------------------------------- #
# Curățare
# --------------------------------------------------------------------------- #
def clean_ohlcv(raw: pd.DataFrame | None, *, normalize_dates: bool = True) -> pd.DataFrame:
    """Normalizează un DataFrame OHLCV brut într-un format uniform.

    Operații: aplatizează coloane MultiIndex, canonizează numele coloanelor,
    elimină fusul orar, convertește la numeric, elimină rândurile fără ``Close``
    valid (NaN/<=0), completează ``Adj Close``/Open/High/Low lipsă, forțează
    ``High >= max(O,C)`` și ``Low <= min(O,C)``, elimină duplicatele (se păstrează
    ultimul) și sortează cronologic.

    Args:
        raw: Date brute de la un provider.
        normalize_dates: Aduce timestamp-urile la miezul nopții (bare zilnice+).

    Raises:
        InvalidDataError: date goale, fără coloană ``Close`` sau goale după curățare.
    """
    if raw is None or len(raw) == 0:
        raise InvalidDataError(t("data_manager.clean_ohlcv.date_goale"))

    df = raw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.columns = [_COLUMN_ALIASES.get(str(c).strip().lower(), str(c).strip()) for c in df.columns]
    df = df.loc[:, ~pd.Index(df.columns).duplicated()]
    if "Close" not in df.columns:
        raise InvalidDataError(t("data_manager.clean_ohlcv.lipseste_coloana_close"))

    idx = df.index if isinstance(df.index, pd.DatetimeIndex) else pd.to_datetime(df.index, errors="coerce")
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    if normalize_dates:
        idx = idx.normalize()
    df.index = idx
    df = df[df.index.notna()]

    for col in OHLCV_COLUMNS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.replace([np.inf, -np.inf], np.nan)

    df = df.dropna(subset=["Close"])
    nonpositive = df.index[df["Close"] <= 0]  # prețuri ≤ 0: eliminate, dar numărate (misiunea 15, A13-09)
    df = df[df["Close"] > 0]
    if df.empty:
        raise InvalidDataError(t("data_manager.clean_ohlcv.nu_a_ramas"))

    unadjusted = "Adj Close" not in df.columns
    empty_adj = not unadjusted and bool(df["Adj Close"].isna().all())  # r1 / r2: coloana goală, vezi EMPTY_ADJ_ATTR
    if unadjusted:
        df["Adj Close"] = df["Close"]
    df["Adj Close"] = df["Adj Close"].fillna(df["Close"])
    nonpositive = nonpositive.append(df.index[df["Adj Close"] <= 0])
    df = df[df["Adj Close"] > 0]

    for col in ("Open", "High", "Low"):
        if col not in df.columns:
            df[col] = df["Close"]
        df[col] = df[col].where(df[col] > 0, df["Close"])
    df["High"] = df[["Open", "High", "Low", "Close"]].max(axis=1)
    df["Low"] = df[["Open", "High", "Low", "Close"]].min(axis=1)

    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    df["Volume"] = df["Volume"].fillna(0.0).clip(lower=0.0)

    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        raise InvalidDataError(t("data_manager.clean_ohlcv.nu_a_ramas"))
    out = df.loc[:, list(OHLCV_COLUMNS)].astype("float64")
    out.attrs[DROPPED_ATTR] = sorted({pd.Timestamp(x).strftime("%Y-%m-%d") for x in nonpositive})
    if raw is not None and raw.attrs.get(CURRENCY_ATTR):  # misiunea 36 (E9): moneda sursei trece mai departe
        out.attrs[CURRENCY_ATTR] = raw.attrs[CURRENCY_ATTR]
    for key in (INCOMPLETE_ATTR, INCOMPLETE_LAST_KEY):  # misiunea 40 (E4, F9): rândurile ignorate de CSV
        if raw is not None and raw.attrs.get(key):
            out.attrs[key] = raw.attrs[key]
    if unadjusted:  # misiunea 40 (E4, F8)
        out.attrs[UNADJUSTED_ATTR] = True
    if empty_adj:
        out.attrs[EMPTY_ADJ_ATTR] = True
    return out


# --------------------------------------------------------------------------- #
# Provideri
# --------------------------------------------------------------------------- #
@runtime_checkable
class DataProvider(Protocol):
    """Contract pentru o sursă de date.

    ``fetch`` returnează date brute (curățarea o face :func:`clean_ohlcv`) sau un
    DataFrame gol dacă nu există bare în interval. Ridică :class:`ProviderError`
    la eșec tehnic și :class:`SymbolNotFoundError` dacă simbolul nu există.
    """

    name: str

    def fetch(
        self,
        symbol: str,
        start: pd.Timestamp | None,
        end: pd.Timestamp | None,
        interval: str,
    ) -> pd.DataFrame: ...


def not_found_message(symbol: str) -> str:
    """„instrument negăsit: X (căutat ca Y) — nicio sursă nu are date; formate acceptate: …”."""
    sym = symbol.strip().upper()
    yahoo = to_yahoo_symbol(sym)
    alias = t("data_manager.not_found_message.cautat_ca", yahoo=yahoo) if yahoo != sym else ""
    text = t("data_manager.not_found_message.instrument_negasit_nicio", sym=sym, alias=alias,
             t=t("data_manager.symbol_format_hint"))
    named = symbol_links.unlinked_broker_name(sym)  # misiunea 30 (I13): un nume XTB fără legătură spre Yahoo
    if named is not None:
        text = text + t("data_manager.not_found_message.broker_name", sym=sym, broker=named[0].upper(),
                        category=named[1])
    return text


def to_yahoo_symbol(symbol: str, symbol_map: Mapping[str, str] | None = None) -> str:
    """Convertește un simbol (stil XTB sau Yahoo) în simbol Yahoo Finance.

    ``AAPL.US`` → ``AAPL``; ``SAP.DE`` → ``SAP.DE``; ``VOD.UK`` → ``VOD.L``.
    Simbolurile fără sufix XTB cunoscut (``^GSPC``, ``BTC-USD``, ``VOD.L``) trec
    neschimbate. ``symbol_map`` are prioritate (suprascrieri manuale). Misiunea 30: numele unui instrument al
    brokerului legat de o serie Yahoo (``symbol_links``, ``DE40`` → ``^GDAXI``, ``BITCOIN`` → ``BTC-USD``) aduce seria.
    """
    sym = symbol.strip().upper()
    if symbol_map:
        overrides = {k.upper(): v for k, v in symbol_map.items()}
        if sym in overrides:
            return overrides[sym]
    linked = symbol_links.typed_alias_of(sym)
    if linked is not None:
        return linked.yahoo
    base, dot, suffix = sym.rpartition(".")
    if dot and base and suffix in XTB_TO_YAHOO_SUFFIX:
        return base + XTB_TO_YAHOO_SUFFIX[suffix]
    return sym


def history_currency(ticker: Any) -> str | None:
    """Misiunea 36 (E9): moneda din dicționarul de metadate pe care yfinance îl completează din răspunsul
    ``history()`` deja primit (``Ticker._price_history._history_metadata``). Doar citire: ``get_history_metadata()``
    poate cere date noi când dicționarul lipsește, deci nu e folosit; altă versiune fără dicționar → ``None``."""
    meta = getattr(getattr(ticker, "_price_history", None), "_history_metadata", None)
    cur = meta.get("currency") if isinstance(meta, dict) else None
    return cur.strip() if isinstance(cur, str) and cur.strip() else None


def currency_path(ticker: Any) -> bool:
    """Structura din care :func:`history_currency` citește moneda: dicționarul răspunsului are cheia ``currency``
    (valoarea poate lipsi: un simbol fără monedă la Yahoo nu e o structură schimbată)."""
    meta = getattr(getattr(ticker, "_price_history", None), "_history_metadata", None)
    return isinstance(meta, dict) and "currency" in meta


def _report_source_currency_unavailable() -> None:
    """O dată pe proces: yfinance nu mai oferă moneda unde o citim (altă versiune). Fără ea, moneda prețurilor se
    deduce din sufix, deci un ETF londonez cotat în lire ar fi tratat în pence (~100×)."""
    global _source_currency_reported
    with _source_currency_lock:
        if _source_currency_reported:
            return
        _source_currency_reported = True
    logger.warning("%s", t("data_manager.source_currency_unavailable"))


class YFinanceProvider:
    """Provider ``yfinance`` (gratuit) cu reîncercări și backoff liniar."""

    name = "yfinance"

    def __init__(
        self,
        symbol_map: Mapping[str, str] | None = None,
        retries: int = 3,
        backoff_seconds: float = 1.5,
        sleep: Callable[[float], None] = time.sleep,
        reachable: Callable[[], bool] | None = None,
    ) -> None:
        if retries < 1:
            raise ValueError(t("data_manager.init.retries_trebuie_sa"))
        self.symbol_map = dict(symbol_map or {})
        self.retries = retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._reachable_fn = reachable  # None = :func:`source_reachable` (căutată la apel: testele o pot înlocui)

    def _reachable(self) -> bool:
        return (self._reachable_fn or source_reachable)()

    def _unavailable(self, ysym: str, last_exc: Exception | None) -> SourceUnavailableError:
        detail = t("data_manager.fetch.detaliu", exc=last_exc) if last_exc is not None else ""
        return SourceUnavailableError(t("data_manager.fetch.sursa_indisponibila", ysym=ysym, detail=detail))

    def to_provider_symbol(self, symbol: str) -> str:
        return to_yahoo_symbol(symbol, self.symbol_map)

    def fetch(
        self,
        symbol: str,
        start: pd.Timestamp | None,
        end: pd.Timestamp | None,
        interval: str,
    ) -> pd.DataFrame:
        try:
            import yfinance as yf
        except ImportError as exc:  # pragma: no cover - depinde de mediu
            raise ProviderError(t("data_manager.fetch.pachetul_yfinance_nu")) from exc

        ysym = self.to_provider_symbol(symbol)
        kwargs: dict[str, object] = {"interval": interval, "auto_adjust": False, "actions": False,
                                     "timeout": YF_TIMEOUT_SECONDS}
        if start is None:
            kwargs["period"] = "max"
        else:
            kwargs["start"] = pd.Timestamp(start).strftime("%Y-%m-%d")
        if end is not None:
            kwargs["end"] = pd.Timestamp(end).strftime("%Y-%m-%d")

        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                ticker = yf.Ticker(ysym)
                raw = ticker.history(**kwargs)
            except Exception as exc:  # yfinance ridică tipuri variate de excepții
                last_exc = exc
                logger.warning(t("data_manager.fetch.yfinance_s_incercarea"), ysym, attempt, self.retries, exc)
                if attempt < self.retries:
                    self._sleep(self.backoff_seconds * attempt)
                continue
            if raw is not None and len(raw):
                cur = history_currency(ticker)  # misiunea 36 (E9): din același răspuns, fără o cerere în plus
                if cur:
                    raw.attrs[CURRENCY_ATTR] = cur
                elif not currency_path(ticker):  # misiunea 37 (E2): structura s-a schimbat, nu doar simbolul
                    _report_source_currency_unavailable()
                return raw
            # gol: simbol inexistent SAU fără rețea (yfinance nu ridică mereu o excepție) → se verifică sursa
            if not self._reachable():
                raise self._unavailable(ysym, last_exc)
            return pd.DataFrame()
        if not self._reachable():  # eșec la toate încercările și sursa nu răspunde
            raise self._unavailable(ysym, last_exc) from last_exc
        raise ProviderError(t("data_manager.fetch.yfinance_a_esuat", ysym=ysym, last_exc=last_exc)) from last_exc

    def fetch_dividends(self, symbol: str) -> pd.Series:
        """Dividendele brute în numerar pe acțiune, indexate pe data ex-dividend (în unitatea dată de Yahoo; la Londra
        poate fi în lire chiar dacă prețul e în pence — vezi ``dividends.cash_dividend_yield``)."""
        try:
            import yfinance as yf
        except ImportError as exc:  # pragma: no cover - depinde de mediu
            raise ProviderError(t("data_manager.fetch_dividends.pachetul_yfinance_nu")) from exc
        ysym = self.to_provider_symbol(symbol)
        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                ticker = yf.Ticker(ysym)
                raw = ticker.dividends
                series = _dividend_series(raw)
            except Exception as exc:  # yfinance ridică tipuri variate de excepții
                last_exc = exc
                logger.warning(t("data_manager.fetch_dividends.yfinance_dividende_s"), ysym, attempt, self.retries, exc)
                if attempt < self.retries:
                    self._sleep(self.backoff_seconds * attempt)
                continue
            # yfinance ascunde erorile (misiunea 38, E4): ``None`` = niciun răspuns cu prețuri (rețea, 404, 5xx, istoric
            # gol); la o serie goală se cer și metadatele răspunsului
            if raw is None or (series.empty and not currency_path(ticker)):
                if not self._reachable():
                    raise self._unavailable(ysym, last_exc)
                raise ProviderError(t("data_manager.fetch_dividends.fara_raspuns", ysym=ysym))
            series.attrs[DIVIDENDS_ANSWERED] = True
            return series
        raise ProviderError(t("data_manager.fetch_dividends.yfinance_dividende_a", ysym=ysym,
                              last_exc=last_exc)) from last_exc


def _without_path(exc: Exception) -> str:
    """Textul unei erori de citire fără calea fișierului (``OSError`` o pune în mesaj)."""
    return (exc.strerror or type(exc).__name__) if isinstance(exc, OSError) else str(exc)


class LocalFileError(ProviderError):
    """Fișierul local al prețurilor nu se poate folosi acum: deschis în alt program, folder inaccesibil sau (``broken``)
    conținut stricat ori gol; ``file`` = numele lui, fără cale (misiunea 38, E5)."""

    def __init__(self, message: str, file: str, broken: bool = False) -> None:
        super().__init__(message)
        self.file = file
        self.broken = broken


class CsvProvider:
    """Citește ``<directory>/<SIMBOL>.csv`` (coloane: Date, Open, High, Low, Close, ...).

    Util pentru exporturi din broker sau date descărcate manual. Numele fișierului
    se caută insensibil la majuscule.
    """

    name = "csv"

    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)

    @staticmethod
    def dividends_file(symbol: str) -> str:
        """Numele fișierului de dividende de lângă prețuri: ``<SIMBOL>_dividends.csv`` (``^GDAXI`` → ``_GDAXI_…``)."""
        return f"{_safe_name(symbol)}_dividends.csv"

    @staticmethod
    def prices_file(symbol: str) -> str:
        """Numele fișierului de prețuri al simbolului (``<SIMBOL>.csv``)."""
        return f"{_safe_name(symbol)}.csv"

    def accessible(self) -> bool:
        """Folderul există acum (o unitate deconectată nu înseamnă fișier șters; misiunea 38, E5)."""
        try:
            return self.directory.is_dir()
        except OSError:
            return False

    def unreadable(self, symbol: str) -> LocalFileError:
        """Eroarea în limbaj simplu: ce fișier, ce să faci (fără cale și fără textul sistemului)."""
        file = self.prices_file(symbol)
        return LocalFileError(t("data_manager.fetch.csv_inaccesibil", file=file), file)

    def unusable(self, symbol: str, reason: str | None = None) -> LocalFileError:
        """Eroarea unui fișier cu conținut stricat sau gol (``reason`` = textul citirii, fără cale): reexportă-l."""
        file = self.prices_file(symbol)
        why = " ".join(reason.split()) if reason is not None else t("data_manager.fetch.csv_gol")  # pe un singur rând
        return LocalFileError(t("data_manager.fetch.csv_stricat", file=file, why=why.removeprefix(f"{file}: ").rstrip(".")),
                              file, broken=True)

    def fetch_dividends(self, symbol: str) -> pd.Series | None:
        """``<simbol>_dividends.csv`` (coloanele Date și Dividends), dacă există; altfel ``None`` (fără informație).
        Misiunea 35 (K22): ``DataManager`` nu mai întreabă altă sursă pentru un simbol cu prețurile din CSV."""
        name = self.dividends_file(symbol)
        if not self.accessible():  # folderul întreg lipsește (unitate deconectată): nu „fără fișier” (misiunea 38)
            raise ProviderError(t("data_manager.fetch_dividends.folder_csv_lipsa"))
        try:
            path = self._find(symbol, "_dividends.csv")
            if path is None:
                return None
            name = path.name
            df = pd.read_csv(path)
        except (OSError, ValueError, pd.errors.ParserError) as exc:
            raise ProviderError(t("data_manager.fetch_dividends.csv_de_dividende", path=name,
                                  exc=_without_path(exc))) from exc
        if "Date" not in df or "Dividends" not in df:
            raise ProviderError(t("data_manager.fetch_dividends.lipsesc_coloanele_date", name=path.name))
        series = _dividend_series(pd.Series(df["Dividends"].to_numpy(), index=pd.to_datetime(df["Date"])))
        series.attrs[DIVIDENDS_ANSWERED] = True  # fișierul există: și un fișier gol e un răspuns
        return series

    def stamp(self, symbol: str) -> str | None:
        """Amprenta fișierului de prețuri (ultima modificare, mărimea); ``None`` fără fișier sau când folderul nu se
        poate citi (misiunea 37, r7–r8)."""
        try:
            path = self._find(symbol)
            info = path.stat() if path is not None else None
        except OSError:
            return None
        return f"{info.st_mtime_ns}-{info.st_size}" if info is not None else None

    def has(self, symbol: str) -> bool:
        """Fișierul de prețuri al simbolului există (misiunea 37, E4); un folder care nu se poate citi = nu."""
        try:
            return self._find(symbol) is not None
        except OSError:
            return False

    def _find(self, symbol: str, suffix: str = ".csv") -> Path | None:
        wanted = f"{_safe_name(symbol)}{suffix}".lower()
        if not self.directory.is_dir():
            return None
        return next((p for p in self.directory.iterdir() if p.name.lower() == wanted), None)

    def fetch(
        self,
        symbol: str,
        start: pd.Timestamp | None,
        end: pd.Timestamp | None,
        interval: str,
    ) -> pd.DataFrame:
        # textele ajung în note, rapoarte și jurnal: doar numele fișierului, nici calea, nici folderul (misiunea 37, r8–r9)
        try:
            path = self._find(symbol)
        except OSError:
            raise self.unreadable(symbol) from None  # fără cauză: errors.friendly ar spune „nu poate scrie”
        if path is None:
            raise SymbolNotFoundError(t("data_manager.fetch.nu_exista_csv", symbol=symbol))
        try:
            df = pd.read_csv(path)
        except OSError:
            raise self.unreadable(symbol) from None
        except (ValueError, pd.errors.ParserError) as exc:
            # misiunea 41 (C5): fără numele fișierului — textul final (``unusable``) îl pune o dată, în față
            raise ProviderError(t("data_manager.fetch.csv_ilizibil", exc=_without_path(exc))) from exc

        date_col = next((c for c in df.columns if str(c).strip().lower() in _DATE_COLUMNS), None)
        if date_col is None:
            raise ProviderError(t("data_manager.fetch.lipseste_coloana_de", name=path.name,
                                  date_columns=', '.join(_DATE_COLUMNS)))
        idx = _local_dates(df.pop(date_col))  # misiunea 36 (D3): data locală a rândului
        df.index = pd.DatetimeIndex(idx)
        bad, last = _incomplete_rows(df, path)  # misiunea 40 (E4, F9): ignorate, dar spuse
        if bad.any() and not bad.all():  # toate stricate: conținutul nu se poate folosi, ca înainte
            dates = [("?" if pd.isna(d) else pd.Timestamp(d).strftime("%Y-%m-%d")) for d in df.index[bad]]
            if last == "date":  # rândul tăiat chiar în dată (fără nicio virgulă): data citită nu e a lui
                dates[-1] = "?"
            df = df[~bad]
            df.attrs[INCOMPLETE_ATTR] = dates
            if last:
                df.attrs[INCOMPLETE_LAST_KEY] = True
        df = df[df.index.notna()]
        if start is not None:
            df = df[df.index >= pd.Timestamp(start)]
        if end is not None:
            df = df[df.index <= pd.Timestamp(end)]
        return df


# --------------------------------------------------------------------------- #
# Configurație și rezultate
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DataManagerConfig:
    """Parametrii managerului de date.

    Attributes:
        cache_dir: Directorul cache-ului Parquet.
        interval: ``"1d"``, ``"1wk"`` sau ``"1mo"``.
        history_start: Data de început a descărcării inițiale complete.
        max_age_hours: După cât timp cache-ul se actualizează incremental.
        overlap_bars: Câte bare recente se re-descarcă la actualizare (detectarea
            ajustărilor de dividend/split).
        adjustment_tolerance: Diferență relativă peste care zona suprapusă
            declanșează re-descărcarea completă.
        fetch_deadline_seconds: Cât poate dura o cerere către o sursă (prețuri sau dividende) până e abandonată
            (eroare „nu a răspuns în N s”, cu revenire pe cache dacă există); ``None`` = fără limită.
        failure_memory_minutes: Cât ține minte managerul o actualizare sau o descărcare eșuată, ca să nu o
            reîncerce în aceeași rulare (misiunea 37, E3); 0 = fără memorie.
    """

    cache_dir: Path = field(default_factory=lambda: datahome.cache_dir())  # <folderul de date>/cache
    interval: str = "1d"
    history_start: str = "1990-01-01"
    max_age_hours: float = 12.0
    overlap_bars: int = 5
    adjustment_tolerance: float = 1e-4
    fetch_deadline_seconds: float | None = 45.0
    failure_memory_minutes: float = FAILURE_MEMORY_MINUTES

    def __post_init__(self) -> None:
        object.__setattr__(self, "cache_dir", Path(self.cache_dir))  # acceptă și str
        if self.interval not in SUPPORTED_INTERVALS:
            raise ValueError(t("data_manager.check.interval_trebuie_sa", supported_intervals=SUPPORTED_INTERVALS))
        if self.max_age_hours < 0:
            raise ValueError(t("data_manager.check.max_age_hours"))
        if self.overlap_bars < 2:
            raise ValueError(t("data_manager.check.overlap_bars_trebuie"))
        if self.adjustment_tolerance <= 0:
            raise ValueError(t("data_manager.check.adjustment_tolerance_tre"))
        if self.fetch_deadline_seconds is not None and not self.fetch_deadline_seconds > 0:
            raise ValueError(t("data_manager.check.fetch_deadline_seconds"))
        if not self.failure_memory_minutes >= 0:
            raise ValueError(t("data_manager.check.failure_memory"))
        try:
            pd.Timestamp(self.history_start)
        except (ValueError, TypeError) as exc:
            raise ValueError(t("data_manager.check.history_start_invalid", history_start=self.history_start)) from exc


@dataclass(frozen=True)
class LoadResult:
    """Rezultatul unei încărcări.

    Attributes:
        frame: Datele OHLCV tăiate pe intervalul cerut.
        source: ``"cache"`` sau numele providerului care a furnizat datele proaspete.
        stale: ``True`` dacă actualizarea a eșuat și s-a servit un cache vechi.
        warning: Mesaj de afișat utilizatorului (``None`` dacă totul e în regulă).
        fetched_at: Momentul ultimei actualizări reușite a cache-ului (UTC).
        dropped: Datele (ISO) rândurilor eliminate la curățare pentru preț ≤ 0 (misiunea 15, A13-09).
    """

    frame: pd.DataFrame
    source: str
    stale: bool
    warning: str | None
    fetched_at: datetime | None
    dropped: tuple[str, ...] = ()
    #: Misiunea 36 (E9): moneda raportată de sursă la ultima descărcare (``None``: necunoscută / cache vechi).
    source_currency: str | None = None
    #: Misiunea 38 (E5): numele fișierului CSV care nu s-a putut citi (``stale``: prețurile din cache) sau ``None``.
    local_file: str | None = None
    #: Misiunea 39 (E4): sursa prețurilor s-a schimbat la ultima descărcare (seria reconstruită): textul sau ``None``.
    source_note: str | None = None
    #: Misiunea 40 (E4, F9): rândurile CSV ignorate la citire (datele lor, „?” fără dată) și dacă ultimul rând e printre ele.
    incomplete: tuple[str, ...] = ()
    incomplete_last: bool = False
    #: Misiunea 41 (N1): fișierul CSV al rulării NEcitit, fiindcă prețurile salvate de la altă sursă sunt încă proaspete
    #: (datele folosite nu se schimbă): textul cu ce să faci, sau ``None``.
    unread_note: str | None = None


@dataclass(frozen=True)
class CacheInfo:
    """Metadate despre un simbol din cache."""

    symbol: str
    interval: str
    provider: str
    fetched_at: datetime
    rows: int
    first: pd.Timestamp
    last: pd.Timestamp
    path: Path


def _dividend_series(raw: Any) -> pd.Series:
    """Seria de dividende curățată: index de date fără fus orar (zi), sume > 0, ordonată, fără dubluri."""
    empty = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    s = pd.Series(raw, dtype=float) if raw is not None else empty
    if s.empty:
        return empty
    idx = pd.DatetimeIndex(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    s = pd.Series(s.to_numpy(dtype=float), index=idx.normalize())
    s = s[np.isfinite(s) & (s > 0) & s.index.notna()]  # un rând fără dată (un total din CSV) nu e un dividend
    return s[~s.index.duplicated(keep="last")].sort_index()


@dataclass(frozen=True)
class DividendSeries:
    """Dividendele în numerar ale unui simbol: ``series`` (sumă brută pe acțiune, pe data ex-dividend, în unitatea
    sursei), ``source`` (providerul sau „cache”), ``stale`` (actualizarea a eșuat, s-a folosit cache-ul vechi),
    ``own_file`` (numele fișierului tău ``<SIMBOL>_dividends.csv``, când seria vine din el)."""

    series: pd.Series
    source: str
    stale: bool = False
    warning: str | None = None
    own_file: str | None = None


def _failed_update_text(exc: Exception, cached: pd.DataFrame, gone: str | None = None, saved: str | None = None) -> str:
    """Avertismentul unei actualizări eșuate; la un fișier local ilizibil, în limbaj simplu (misiunea 38, E5); ``gone`` =
    fișierul CSV al prețurilor salvate, care nu e în rularea aceasta (misiunea 40, E4 / F5; cauza brută rămâne în jurnal);
    ``saved`` = sursa prețurilor salvate, când nu e CSV-ul care nu se poate folosi (revizuirea E4)."""
    if gone is not None and not isinstance(exc, LocalFileError):
        why = exc.args[0] if exc.args and isinstance(exc.args[0], Text) else None  # motivul din catalog (se traduce)
        if why is not None:
            return t("data_manager.load.csv_plecat_why", file=gone, why=why, date=pd.Timestamp(cached.index[-1]).date())
        key = "csv_plecat" if isinstance(exc, SourceUnavailableError) else "csv_plecat_error"
        return t(f"data_manager.load.{key}", file=gone, date=pd.Timestamp(cached.index[-1]).date())
    if isinstance(exc, LocalFileError):
        key = "data_manager.load.csv_stricat" if exc.broken else "data_manager.load.csv_inaccesibil"
        if saved and saved != CsvProvider.name:
            return t(key + "_saved", file=exc.file, source=SOURCE_LABELS.get(saved, saved),
                     date=pd.Timestamp(cached.index[-1]).date())
        return t(key, file=exc.file, date=pd.Timestamp(cached.index[-1]).date())
    return t("data_manager.load.actualizarea_a_esuat", exc=exc)


def _extra_meta(frame: pd.DataFrame, whole: bool = True) -> dict[str, object]:
    """Misiunea 40 (E4): cheile de metadate ale unei citiri, doar cu o valoare (rândurile incomplete, prețurile
    neajustate); o citire fără ele nu adaugă nimic. ``whole`` (r2) = citirea întregului fișier: doar atunci o coloană Adj
    Close goală înseamnă prețuri neajustate."""
    out: dict[str, object] = {}
    if frame.attrs.get(INCOMPLETE_ATTR):
        out[INCOMPLETE_ATTR] = list(frame.attrs[INCOMPLETE_ATTR])
        if frame.attrs.get(INCOMPLETE_LAST_KEY):
            out[INCOMPLETE_LAST_KEY] = True
    if frame.attrs.get(UNADJUSTED_ATTR) or (whole and frame.attrs.get(EMPTY_ADJ_ATTR)):
        out[UNADJUSTED_ATTR] = True
    return out


def _incomplete_rows(df: pd.DataFrame, path: Path) -> tuple[np.ndarray, str]:
    """Misiunea 40 (E4, F9): rândurile fără dată, fără Close numeric sau, la final, tăiate (mai puține câmpuri decât antetul
    și fără sfârșit de rând — un fișier copiat pe jumătate); al doilea: „” = ultimul rând nu e printre ele, „row” = e
    (cu data lui), „date” = e tăiat chiar în dată. Limită: un rând tăiat în ultima coloană (ex. Close la final) nu se
    poate recunoaște."""
    n = len(df)
    bad = np.asarray(df.index.isna(), dtype=bool)
    close = next((c for c in df.columns if str(c).strip().lower() == "close"), None)
    if close is not None:
        bad = bad | pd.to_numeric(df[close], errors="coerce").isna().to_numpy()
    if n:
        try:
            text = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            text = ""
        lines = [x for x in text.splitlines() if x.strip()]
        if len(lines) >= 2 and not text.endswith(("\n", "\r")) and lines[-1].count(",") < lines[0].count(","):
            bad[-1] = True
            if "," not in lines[-1]:
                return bad, "date"  # tăiat chiar în dată
    return bad, ("row" if n and bad[-1] else "")


def load_notes(result: LoadResult) -> tuple[str, ...]:
    """Avertismentele unei încărcări: actualizarea eșuată și sursa schimbată (misiunea 39, E4), fiecare o dată."""
    texts = [x for x in (result.warning, result.source_note, getattr(result, "unread_note", None)) if x]
    return tuple(dict.fromkeys(texts))


def source_changed_notice(symbol: str, meta: Mapping[str, object] | None) -> str | None:
    """Avertismentul „sursa datelor s-a schimbat” (misiunea 39, E4), cât metadatele îl țin minte; altfel ``None``."""
    old, new = (meta or {}).get(SOURCE_CHANGED_KEY), (meta or {}).get("provider")
    if not (isinstance(old, str) and old and isinstance(new, str) and new and old != new):
        return None
    return t("data_manager.source_changed", symbol=symbol, old=SOURCE_LABELS.get(old, old),
             new=SOURCE_LABELS.get(new, new))


def _meta_currency(meta: Mapping[str, object] | None) -> str | None:
    cur = (meta or {}).get("currency")
    return cur if isinstance(cur, str) and cur.strip() else None


def _safe_name(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", symbol.strip())


# --------------------------------------------------------------------------- #
# Manager
# --------------------------------------------------------------------------- #
class DataManager:
    """Servește date OHLCV curate din cache Parquet, actualizate la nevoie.

    Exemplu::

        dm = DataManager(DataManagerConfig(cache_dir="data/cache"))
        df = dm.get_ohlcv("AAPL.US", start="2023-01-01")
        res = dm.load("AAPL.US")          # cu stare: stale / warning
        report = RiskEngine().analyze(df)  # se folosește 'Adj Close'

    Mai mulți provideri se încearcă în ordine; primul care răspunde câștigă.
    Metodele sunt thread-safe (un lock per manager), potrivit pentru callback-uri UI.
    """

    def __init__(
        self,
        config: DataManagerConfig | None = None,
        providers: Sequence[DataProvider] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config or DataManagerConfig()
        self.providers: tuple[DataProvider, ...] = tuple(providers) if providers else (YFinanceProvider(),)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        #: Misiunea 37 (E3): eșecurile recente, pe (simbol, „update” / „download”): (eroarea, momentul).
        self._failures: dict[tuple[str, str], tuple[Exception, datetime]] = {}
        #: Misiunea 41 (N2): simbolurile a căror serie a reconstruit-o ACEASTĂ instanță din altă sursă (nota „sursa s-a
        #: schimbat” e a rulării care a reconstruit — toate încărcările ei, și lângă o actualizare eșuată —, nu a oricărei
        #: citiri a metadatelor în următoarele 12 ore). O descărcare / actualizare reușită fără schimbarea sursei o încheie.
        self._rebuilt: set[str] = set()

    # ------------------------------ API public ------------------------------ #
    def peek(self, symbol: str) -> pd.DataFrame | None:
        """Datele din cache-ul local, fără rețea și fără actualizare (``None`` dacă simbolul nu e în cache).

        Pentru afișări rapide (ex. ultimul preț și vârsta datelor în lista de urmărire); analiza folosește
        :meth:`load`, care actualizează cache-ul.
        """
        symbol = symbol.strip()
        if not symbol:
            return None
        with self._lock:
            return self._read_cache(symbol)

    def get_ohlcv(
        self,
        symbol: str,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
        *,
        force_refresh: bool = False,
    ) -> pd.DataFrame:
        """Returnează OHLCV curat pentru ``[start, end]`` (vezi :meth:`load`)."""
        return self.load(symbol, start, end, force_refresh=force_refresh).frame

    def get_close(
        self,
        symbol: str,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
        *,
        force_refresh: bool = False,
    ) -> pd.Series:
        """Seria ``Adj Close`` (randament total) pentru ``[start, end]``."""
        return self.get_ohlcv(symbol, start, end, force_refresh=force_refresh)["Adj Close"]

    # ------------------------------ Memoria eșecurilor ------------------------------ #
    def forget_failures(self, symbol: str | None = None) -> None:
        """O cerere explicită a utilizatorului (analiza unui element, verificarea unui simbol): eșecurile ținute
        minte ale simbolului (sau toate) se uită, deci încărcarea următoare încearcă din nou."""
        with self._lock:
            if symbol is None:
                self._failures.clear()
            else:
                for key in [k for k in self._failures if k[0] == symbol.strip()]:
                    del self._failures[key]

    def _remembered(self, symbol: str, kind: str) -> Exception | None:
        """Eșecul recent de acest fel (``update`` / ``download``), dacă nu a expirat; un ceas dat înapoi nu blochează."""
        known = self._failures.get((symbol, kind))
        if known is None:
            return None
        age = self._clock() - known[1]
        if timedelta(0) <= age <= timedelta(minutes=self.config.failure_memory_minutes):
            return known[0]
        del self._failures[(symbol, kind)]
        return None

    def _remember(self, symbol: str, kind: str, exc: Exception) -> None:
        if self.config.failure_memory_minutes > 0:
            self._failures[(symbol, kind)] = (exc, self._clock())

    def _forget_updates(self, symbol: str) -> None:
        """O citire reușită: eșecurile ``update`` ale simbolului (și cele pe amprenta unui fișier) nu mai contează."""
        for key in [k for k in self._failures if k[0] == symbol and k[1].split("@")[0] == "update"]:
            del self._failures[key]

    def load(
        self,
        symbol: str,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
        *,
        force_refresh: bool = False,
    ) -> LoadResult:
        """Încarcă datele unui simbol (cache → actualizare incrementală dacă e expirat).

        Args:
            symbol: Simbolul (ex. ``"AAPL.US"``, ``"SAP.DE"``, ``"^GSPC"``).
            start: Începutul feliei (inclusiv); ``None`` = de la început.
            end: Sfârșitul feliei (inclusiv); ``None`` = până la final.
            force_refresh: Re-descarcă integral, ignorând cache-ul (și eșecurile ținute minte: cerere explicită).

        Raises:
            ValueError: simbol gol sau ``start`` > ``end``.
            ProviderError: nu există cache și toate sursele au eșuat.
            SymbolNotFoundError: simbol necunoscut tuturor surselor.
            InvalidDataError: date inutilizabile sau felie goală.
        """
        symbol = symbol.strip()
        if not symbol:
            raise ValueError(t("data_manager.load.simbolul_nu_poate"))
        start_ts = self._ts(start)
        end_ts = self._ts(end)
        if start_ts is not None and end_ts is not None and start_ts > end_ts:
            raise ValueError(t("data_manager.load.start_trebuie_sa"))

        with self._lock:
            cached = self._read_cache(symbol)
            meta = self._read_meta(symbol) if cached is not None else None
            source = "cache"
            stale = False
            warning: str | None = None
            failed: Exception | None = None  # actualizarea eșuată (acum sau ținută minte)
            unread: str | None = None  # misiunea 41 (N1)

            if cached is None or force_refresh:
                if force_refresh:
                    self.forget_failures(symbol)
                else:
                    known = self._remembered(symbol, "download")
                    if known is not None:
                        raise known.with_traceback(None)
                try:
                    frame, source = self._full_download(symbol, refreshed=force_refresh)
                except (ProviderError, SymbolNotFoundError) as exc:
                    self._remember(symbol, "download", exc)
                    raise
                self._failures.pop((symbol, "download"), None)
                self._forget_updates(symbol)
            elif ((changed := self._changed_source(symbol, meta)) is not None or self._is_expired(meta)
                  or self._csv_gone(symbol, meta)):  # misiunea 40 (E4, F5): fișierul CSV plecat, la citire
                # un fișier CSV schimbat: memoria eșecului e pe amprenta lui (r8) — un fișier stricat se citește o dată, unul
                # schimbat din nou se citește imediat
                kind = "update" if changed is None else f"update@{changed[1]}"
                known = self._remembered(symbol, kind)
                gone = CsvProvider.prices_file(symbol) if self._csv_absent(symbol, meta) else None  # misiunea 40 (E4)
                saved = str((meta or {}).get("provider") or "")
                if known is not None:  # fără cerere și fără a doua linie în jurnal; avertismentul rămâne pe rezultat
                    frame, stale, failed = cached, True, known
                    warning = _failed_update_text(known, cached, gone, saved)
                else:
                    try:
                        frame, source = (self._incremental_update(symbol, cached) if changed is None
                                         else self._full_download(symbol, only=changed[0]))
                        self._forget_updates(symbol)
                    except (ProviderError, SymbolNotFoundError) as exc:
                        frame, stale, failed = cached, True, exc
                        warning = _failed_update_text(exc, cached, gone, saved)
                        broken = isinstance(exc, LocalFileError) and exc.broken
                        logger.warning("%s: %s%s", symbol, warning, f" [{exc}]" if broken or gone else "")  # și cauza
                        self._remember(symbol, kind, exc)
            else:
                frame = cached
                unread = self._unread_csv(symbol, meta)  # misiunea 41 (N1)

            meta = self._read_meta(symbol)
            # misiunea 41 (N2): doar rularea care a reconstruit (runda globală: pe toată rularea, nu 10 minute — o
            # scanare lungă cu --report-top pierdea nota în rapoartele ei)
            note = source_changed_notice(symbol, meta) if symbol in self._rebuilt else None

        sliced = frame.loc[start_ts:end_ts]
        if sliced.empty:
            raise InvalidDataError(t("data_manager.load.nu_exista_date", symbol=symbol))
        return LoadResult(
            frame=sliced.copy(),
            source=source,
            stale=stale,
            warning=warning if warning is not None else note,
            fetched_at=_parse_dt(meta.get("fetched_at")) if meta else None,
            dropped=tuple(str(d) for d in (meta or {}).get(DROPPED_ATTR, ()) or ()),
            source_currency=_meta_currency(meta),
            incomplete=tuple(str(d) for d in (meta or {}).get(INCOMPLETE_ATTR, ()) or ()),
            incomplete_last=bool((meta or {}).get(INCOMPLETE_LAST_KEY)),
            local_file=failed.file if isinstance(failed, LocalFileError) else None,
            source_note=note,
            unread_note=unread,
        )

    def _unread_csv(self, symbol: str, meta: dict[str, object] | None) -> str | None:
        """Misiunea 41 (N1): un fișier CSV al simbolului în folderul CSV al rulării, peste prețuri salvate de la altă
        sursă și încă neexpirate — fișierul nu e citit (ca înainte); textul spune ce se folosește și cum îl folosești.
        Doar sistemul de fișiere (un folder inaccesibil = nu se știe, fără notă)."""
        saved = str((meta or {}).get("provider") or "")
        if not saved or saved == CsvProvider.name or self._run_csv(symbol) is None:
            return None
        fetched = _parse_dt((meta or {}).get("fetched_at"))
        when = i18n.datetime(fetched.astimezone()) if fetched is not None else "—"
        return t("data_manager.csv_unread", file=CsvProvider.prices_file(symbol), source=SOURCE_LABELS.get(saved, saved),
                 when=when, hint=i18n.hint("csv_unread"))

    def is_fresh(self, symbol: str) -> bool:
        """Revizuirea M36 (r7): cache-ul simbolului există și nu e expirat (``load`` nu l-ar actualiza); fără rețea."""
        symbol = symbol.strip()
        with self._lock:
            meta = self._read_meta(symbol)
            return (self._data_path(symbol).is_file() and not self._is_expired(meta)
                    and self._changed_source(symbol, meta) is None and not self._csv_gone(symbol, meta))

    def cached_currency(self, symbol: str) -> str | None:
        """Misiunea 36 (E9): moneda raportată de sursă, din metadatele cache-ului (fără rețea); ``None`` fără ea."""
        with self._lock:
            return _meta_currency(self._read_meta(symbol.strip()))

    def refreshed_at(self, symbol: str) -> str | None:
        """Misiunea 37 (E4): momentul ultimei re-descărcări CERUTE a simbolului (``force_refresh``), din metadate; fără
        rețea. O actualizare obișnuită (sau automată, la o ajustare) nu îl schimbă."""
        with self._lock:
            value = (self._read_meta(symbol.strip()) or {}).get(REFRESHED_KEY)
        return str(value) if value else None

    def cache_info(self, symbol: str) -> CacheInfo | None:
        """Metadatele cache-ului pentru ``symbol`` sau ``None`` dacă nu există."""
        with self._lock:
            frame = self._read_cache(symbol)
            meta = self._read_meta(symbol)
            if frame is None or not meta:
                return None
            fetched = _parse_dt(meta.get("fetched_at"))
            if fetched is None:
                return None
            return CacheInfo(
                symbol=symbol,
                interval=self.config.interval,
                provider=str(meta.get("provider", "?")),
                fetched_at=fetched,
                rows=int(len(frame)),
                first=pd.Timestamp(frame.index[0]),
                last=pd.Timestamp(frame.index[-1]),
                path=self._data_path(symbol),
            )

    def clear_cache(self, symbol: str | None = None) -> int:
        """Șterge cache-ul unui simbol (sau pe tot); returnează numărul de fișiere șterse."""
        with self._lock:
            if symbol is not None:
                paths = [self._data_path(symbol), self._meta_path(symbol)]
            else:
                d = self.config.cache_dir
                suffix = f"__{self.config.interval}"
                paths = (
                    [p for p in d.glob(f"*{suffix}.parquet")] + [p for p in d.glob(f"*{suffix}.meta.json")]
                    if d.is_dir()
                    else []
                )
            removed = 0
            for p in paths:
                try:
                    p.unlink()
                    removed += 1
                except FileNotFoundError:
                    continue
            return removed

    # ------------------------------ Descărcare ------------------------------ #
    def _fetch_clean(
        self, symbol: str, start: pd.Timestamp | None, end: pd.Timestamp | None,
        only: DataProvider | None = None,
    ) -> tuple[pd.DataFrame, str]:
        """Încearcă providerii în ordine; returnează ``(date curate, nume provider)``.

        Un DataFrame gol de la un provider NU este eroare aici (poate fi „fără bare
        noi"); returnează un frame gol cu numele providerului.

        Prețurile din cache venite dintr-un fișier local (CSV) nu cad pe altă sursă când fișierul nu se poate citi
        (misiunea 38, E5): eroarea lui oprește căutarea. Un fișier ȘTERS nu e o eroare a lui: se caută mai departe.
        """
        errors: list[str] = []
        not_found = 0
        unavailable = False
        local = self._local_source(symbol)
        local_error: LocalFileError | None = None
        providers = self.providers if only is None else (only,)  # un CSV recitit nu cade pe o sursă de rețea
        for provider in providers:
            mark = self._stamp_of(provider, symbol)  # înaintea citirii: o rescriere în timpul ei se vede data viitoare (r8)
            try:
                raw = self._with_deadline(provider.name, provider.fetch, symbol, start, end, self.config.interval)
                clean = (pd.DataFrame(columns=list(OHLCV_COLUMNS)) if raw is None or len(raw) == 0
                         else clean_ohlcv(raw))
                if mark is not None:
                    clean.attrs[SOURCE_STAMP_KEY] = mark
                return clean, provider.name
            except SymbolNotFoundError as exc:
                if provider is not local or provider.accessible():
                    not_found += 1
                    errors.append(f"{provider.name}: {exc}")
                    continue
                local_error = provider.unreadable(symbol)  # folderul întreg lipsește (unitate deconectată): nu „șters”
            except LocalFileError as exc:
                local_error = exc if provider is local else local_error
                errors.append(f"{provider.name}: {exc}")
            except InvalidDataError as exc:
                reason = str(exc)
                errors.append(t("data_manager.fetch_clean.date_invalide", name=provider.name, exc=exc))
            except ProviderError as exc:
                if provider is local and isinstance(exc, SourceUnavailableError):  # folderul nu răspunde în termen
                    local_error = provider.unreadable(symbol)
                reason = str(exc)
                unavailable = unavailable or isinstance(exc, SourceUnavailableError)
                errors.append(f"{provider.name}: {exc}")
            except Exception as exc:  # provider extern; nu lăsăm excepții necontrolate să iasă
                reason = f"{type(exc).__name__}: {exc}"
                errors.append(f"{provider.name}: {reason}")
            if provider is local:
                if local_error is None:  # conținut stricat: nici el nu cade pe altă sursă (și la o re-descărcare cerută)
                    local_error = provider.unusable(symbol, reason)
                break
        if local_error is not None:
            raise LocalFileError(str(local_error), local_error.file, local_error.broken)
        message = "; ".join(errors) or t("data_manager.fetch_clean.niciun_provider_configur")
        if not_found == len(providers):
            raise SymbolNotFoundError(f"{symbol}: {message}")
        if unavailable:  # o sursă n-a răspuns, celelalte nu au simbolul: nu e „negăsit” (misiunea 15, A13-08)
            raise SourceUnavailableError(f"{symbol}: {message}")
        raise ProviderError(f"{symbol}: {message}")

    def _full_download(self, symbol: str, *, refreshed: bool = False, only: DataProvider | None = None,
                       at_least: int = 0) -> tuple[pd.DataFrame, str]:
        start = pd.Timestamp(self.config.history_start)
        local = self._local_source(symbol)
        old, before = self._cached_provider(symbol), self._read_meta(symbol)
        frame, source = self._fetch_clean(symbol, start, None, only)
        if frame.empty and local is not None and source == local.name:  # doar antetul, sau date necitibile: nu „negăsit”
            raise local.unusable(symbol)
        if frame.empty:
            raise SymbolNotFoundError(
                t("data_manager.full_download.nicio_data_returnata", symbol=symbol)
            )
        if len(frame) < at_least:  # misiunea 39 (r1): prea scurtă ca să înlocuiască seria salvată
            raise _SeriesTooShort(len(frame))
        self._write_cache(symbol, frame, source, dropped=frame.attrs.get(DROPPED_ATTR, []),
                          currency=frame.attrs.get(CURRENCY_ATTR), refreshed=refreshed,
                          mark=frame.attrs.get(SOURCE_STAMP_KEY), changed_from=self._changed_from(old, source, before),
                          extra=_extra_meta(frame))
        # misiunea 41 (N2): această rulare a reconstruit seria din altă sursă — sau e a doua ei descărcare (cheia ținută
        # în metadate); o altă rulare care re-descarcă din aceeași sursă la scurt timp NU repetă nota (revizuirea E4)
        if self._changed_from(old, source, before) is not None and (old != source or symbol in self._rebuilt):
            self._rebuilt.add(symbol)
        else:
            self._rebuilt.discard(symbol)
        logger.info(t("data_manager.full_download.s_descarcare_completa"), symbol, len(frame), source)
        return frame, source

    def _incremental_update(self, symbol: str, cached: pd.DataFrame) -> tuple[pd.DataFrame, str]:
        cfg = self.config
        anchor = cached.index[-min(cfg.overlap_bars, len(cached))]
        new, source = self._fetch_clean(symbol, anchor, None)
        old = self._cached_provider(symbol)
        if old is not None and old != source:  # misiunea 39 (E4): nu se îmbină serii din surse diferite
            short = None
            if len(new) and new.index[-1] >= cached.index[-1]:
                protect = old == CsvProvider.name and not symbol.strip().upper().endswith("=X")
                try:
                    return self._full_download(symbol, only=self._provider(source),
                                               at_least=min(MIN_SERIES_BARS, len(cached)) if protect else 0)
                except _SeriesTooShort as exc:
                    short = exc.bars
            # sursa nouă nu ajunge până la ultima bară salvată (sau e prea scurtă): nu preia prețurile; se întreabă doar sursa
            # lor, dacă e în rulare
            local = self._local_source(symbol)
            if not len(new) and local is not None and source == local.name:  # revizuirea E4: fișierul tău, nicio bară
                whole, _ = self._fetch_clean(symbol, pd.Timestamp(cfg.history_start), None, local)
                if whole.empty:  # doar antetul (sau nimic citibil): nu se trece la sursa veche, ca la o re-descărcare
                    raise local.unusable(symbol)
            provider = self._provider(old)
            gone = old == CsvProvider.name and self._csv_gone(symbol, self._read_meta(symbol))  # revizuirea E4
            if provider is None or gone:
                raise SymbolNotFoundError(self._not_taken_over(symbol, old, source, cached, new, short, anchor,
                                                               gone and provider is not None))  # fără folder: textul întreg
            new, source = self._fetch_clean(symbol, anchor, None, provider)
        if new.empty:
            local = self._local_source(symbol)
            stamped = (self._read_meta(symbol) or {}).get(SOURCE_STAMP_KEY) is not None
            if local is not None and source == local.name and not stamped:  # cache de dinainte de M37: „nicio bară nouă”
                # tot fișierul, cu aceeași limită ca o re-descărcare: gol, sau doar mai vechi decât prețurile salvate?
                whole, _ = self._fetch_clean(symbol, pd.Timestamp(cfg.history_start), None, local)
                if whole.empty:
                    raise local.unusable(symbol)
            self._write_meta(symbol, cached, source, mark=new.attrs.get(SOURCE_STAMP_KEY))
            self._rebuilt.discard(symbol)  # misiunea 41 (N2): o actualizare reușită din aceeași sursă
            return cached, source

        overlap = cached.index.intersection(new.index)
        overlap = overlap[overlap < cached.index[-1]]  # ultima bară cache poate fi parțială
        if len(overlap) and self._adjustment_changed(cached.loc[overlap], new.loc[overlap]):
            logger.info(t("data_manager.incremental_update.s_ajustare_detectata"), symbol)
            # tot istoricul de la sursa care a răspuns: un CSV mai vechi, aflat înaintea ei, nu ia seria la un dividend
            return self._full_download(symbol, only=self._provider(source) if old is not None else None)

        merged = pd.concat([cached, new])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
        extra = None
        empty_whole = False  # r3: felia are Adj Close goală, iar metadatele n-au cheia (un cache de dinainte de M40)
        if new.attrs.get(EMPTY_ADJ_ATTR) and not (self._read_meta(symbol) or {}).get(UNADJUSTED_ATTR):
            local = self._local_source(symbol)
            if local is not None and source == local.name:  # o citire a întregului fișier decide, ca la prima încărcare
                whole, _ = self._fetch_clean(symbol, pd.Timestamp(cfg.history_start), None, local)
                empty_whole = bool(whole.attrs.get(EMPTY_ADJ_ATTR))
        if new.attrs.get(INCOMPLETE_ATTR) or new.attrs.get(UNADJUSTED_ATTR) or empty_whole:  # revizuirea E4: citirea de acum
            cut = [pd.Timestamp(d) for d in new.attrs.get(INCOMPLETE_ATTR, []) if d != "?"]
            merged = merged.drop(index=[d for d in cut if d in merged.index and d not in new.index])
            prev = self._read_meta(symbol) or {}
            keep = {k: prev[k] for k in (INCOMPLETE_ATTR, INCOMPLETE_LAST_KEY, UNADJUSTED_ATTR) if prev.get(k)}
            if new.attrs.get(INCOMPLETE_ATTR):  # rândurile incomplete de acum le înlocuiesc pe cele vechi
                keep.pop(INCOMPLETE_ATTR, None)
                keep.pop(INCOMPLETE_LAST_KEY, None)
            extra = {**keep, **_extra_meta(new, whole=False), **({UNADJUSTED_ATTR: True} if empty_whole else {})}
        old = (self._read_meta(symbol) or {}).get(DROPPED_ATTR, []) or []
        self._write_cache(symbol, merged, source, dropped=sorted(set(old) | set(new.attrs.get(DROPPED_ATTR, []))),
                          currency=new.attrs.get(CURRENCY_ATTR), mark=new.attrs.get(SOURCE_STAMP_KEY), extra=extra)
        logger.info(t("data_manager.incremental_update.s_actualizat_incremental"), symbol, len(merged) - len(cached))
        self._rebuilt.discard(symbol)  # misiunea 41 (N2): o actualizare reușită din aceeași sursă
        return merged, source

    @staticmethod
    def _not_taken_over(symbol: str, old: str, source: str, cached: pd.DataFrame, new: pd.DataFrame, short: int | None,
                        since: pd.Timestamp, gone: bool = False) -> str:
        """De ce rămân prețurile salvate: sursa nouă e prea scurtă, se oprește înaintea lor sau nu are nicio bară din ultimele
        salvate (se oprește mult înainte sau nu are simbolul — răspunsul gol nu le deosebește). ``gone`` (verificarea
        reparațiilor M40 E4) = sursa veche e un CSV plecat: avertismentul spune deja de ce nu e în rulare."""
        names = {"symbol": symbol, "old": SOURCE_LABELS.get(old, old), "new": SOURCE_LABELS.get(source, source)}
        suffix = "_gone" if gone else ""
        if short is not None:
            return t("data_manager.not_taken_over.short" + suffix, bars=short, saved=len(cached), **names)
        if len(new):
            return t("data_manager.not_taken_over.behind" + suffix, last=new.index[-1], saved=cached.index[-1], **names)
        return t("data_manager.not_taken_over.nothing" + suffix, since=since, saved=cached.index[-1], **names)

    def _adjustment_changed(self, old: pd.DataFrame, new: pd.DataFrame) -> bool:
        cols = ["Close", "Adj Close"]
        a = old[cols].to_numpy(dtype=float)
        b = new[cols].to_numpy(dtype=float)
        rel = np.abs(a - b) / np.maximum(np.abs(a), 1e-12)
        return bool((rel > self.config.adjustment_tolerance).any())

    def _cached_provider(self, symbol: str) -> str | None:
        """Sursa prețurilor din cache (metadate); ``None`` fără cache sau la metadate fără sursă (ca înainte de M39)."""
        return self.price_source(symbol) if self._data_path(symbol).is_file() else None

    def _provider(self, name: str) -> DataProvider | None:
        return next((p for p in self.providers if p.name == name), None)

    def _changed_from(self, old: str | None, source: str, before: dict[str, object] | None) -> str | None:
        """Sursa veche a unei reconstruiri; o a doua descărcare la câteva minute (``scan --refresh`` încarcă de două ori)
        păstrează nota primei."""
        if old is not None and old != source:
            return old
        kept, fetched = (before or {}).get(SOURCE_CHANGED_KEY), _parse_dt((before or {}).get("fetched_at"))
        recent = fetched is not None and abs(self._clock() - fetched) <= SOURCE_NOTE_KEPT
        return kept if recent and isinstance(kept, str) else None

    def _own_dividends(self, name: object, symbol: str) -> str | None:
        """Numele fișierului de dividende al unei surse locale, dacă e încă lângă prețuri (``<SIMBOL>_dividends.csv``):
        rămâne folosit."""
        provider = self._provider(str(name))
        if not isinstance(provider, CsvProvider):
            return None
        try:
            found = provider._find(symbol, "_dividends.csv")
        except OSError:
            return None
        return found.name if found is not None else None

    def _local_source(self, symbol: str) -> Any:
        """Sursa cu fișiere (CSV) din care vin prețurile din cache, dacă e în rularea aceasta; altfel (misiunea 40, E4 / F4)
        primul CSV al rulării care ARE fișierul simbolului — un fișier al tău care există, dar nu se poate folosi, nu cade
        pe altă sursă nici la prima încărcare, nici peste prețuri salvate de la altă sursă; ``None`` altfel."""
        meta = self._read_meta(symbol) if self._data_path(symbol).is_file() else None
        name = (meta or {}).get("provider")
        saved = next((p for p in self.providers if p.name == name and isinstance(p, CsvProvider)), None)
        return saved if saved is not None else self._run_csv(symbol)

    def _run_csv(self, symbol: str) -> Any:
        """Primul CSV al rulării care are fișierul simbolului (un folder care nu se poate citi = nu se știe: ``None``)."""
        return next((p for p in self.providers if isinstance(p, CsvProvider) and p.has(symbol)), None)

    def _csv_gone(self, symbol: str, meta: dict[str, object] | None) -> bool:
        """Misiunea 40 (E4, F5): prețurile salvate vin dintr-un CSV care lipsește dintr-un folder CSV accesibil al rulării.
        Atunci se actualizează acum (reconstruire din sursa de acum, cu avertismentul misiunii 39), nu după
        ``max_age_hours``. Runda globală (r1): o rulare FĂRĂ niciun folder CSV (aplicația, ``journal.py evaluate``) nu
        reconstruiește imediat — altfel rularea următoare cu fișierul ar folosi 12 ore prețurile celeilalte surse; acolo
        rămâne regula misiunii 39 (la expirare), iar antetul spune că sursa nu e în rulare (:meth:`_csv_absent`)."""
        return self._csv_absent(symbol, meta) and any(isinstance(p, CsvProvider) for p in self.providers)

    def _csv_absent(self, symbol: str, meta: dict[str, object] | None) -> bool:
        """Prețurile salvate vin dintr-un CSV pe care rularea nu-l are: fișierul lipsește dintr-un folder accesibil, sau
        rularea n-are niciun folder CSV (textele, antetul). Un folder care nu se poate citi nu e „fișier șters”."""
        if (meta or {}).get("provider") != CsvProvider.name or not self._data_path(symbol).is_file():
            return False
        for p in (p for p in self.providers if isinstance(p, CsvProvider)):
            try:
                if not p.accessible() or p._find(symbol) is not None:
                    return False
            except OSError:  # folderul nu se poate citi: nu se știe dacă fișierul mai e acolo
                return False
        return True

    def source_gone(self, symbol: str) -> bool:
        """:meth:`_csv_gone` pentru apelanți (pipeline: actualizarea eșuată a unui CSV plecat ajunge în raport); fără rețea."""
        symbol = symbol.strip()
        with self._lock:
            return self._csv_absent(symbol, self._read_meta(symbol))

    def saved_source(self, symbol: str) -> tuple[str, datetime | None, bool, bool] | None:
        """Misiunea 40 (E4, F8): sursa prețurilor salvate (numele providerului), momentul ultimei scrieri, dacă sursa e în
        rularea aceasta și dacă prețurile sunt neajustate (CSV fără Adj Close); ``None`` fără cache. Fără rețea."""
        symbol = symbol.strip()
        with self._lock:
            meta = self._read_meta(symbol) if self._data_path(symbol).is_file() else None
        if not meta:
            return None
        name = str(meta.get("provider") or "")
        in_run = any(p.name == name for p in self.providers)
        if name == CsvProvider.name:  # revizuirea E4: un CSV e în rulare doar cu fișierul lui (șters = „nu e în rulare”)
            with self._lock:
                in_run = in_run and not self._csv_absent(symbol, meta)
        return name, _parse_dt(meta.get("fetched_at")), in_run, bool(meta.get(UNADJUSTED_ATTR))

    @staticmethod
    def _stamp_of(provider: DataProvider | None, symbol: str) -> str | None:
        """Amprenta fișierului unei surse locale (:meth:`CsvProvider.stamp`); ``None`` la sursele fără fișier."""
        stamp = getattr(provider, "stamp", None)
        return stamp(symbol) if stamp is not None else None

    def _changed_source(self, symbol: str, meta: dict[str, object] | None) -> tuple[DataProvider, str] | None:
        """Sursa locală (CSV) a prețurilor al cărei fișier s-a schimbat de la ultima citire, cu amprenta lui de acum, sau
        ``None``. Misiunea 37 (r7):
        „reexportă fișierul CSV și rulează din nou” nu avea efect — cache-ul proaspăt nu recitea fișierul, iar unul expirat
        compara doar ultimele bare."""
        name = (meta or {}).get("provider")
        provider = next((p for p in self.providers if p.name == name), None)
        now = self._stamp_of(provider, symbol)
        if provider is None or now is None:
            return None
        old = (meta or {}).get(SOURCE_STAMP_KEY)
        if old is not None:
            return (provider, now) if old != now else None
        fetched = _parse_dt((meta or {}).get("fetched_at"))  # cache de dinainte de M37: fișier modificat după citire
        modified = int(now.rpartition("-")[0]) / 1e9
        return (provider, now) if fetched is not None and modified > fetched.timestamp() else None

    def _is_expired(self, meta: dict[str, object] | None) -> bool:
        fetched = _parse_dt(meta.get("fetched_at")) if meta else None
        if fetched is None:
            return True
        return self._clock() - fetched > timedelta(hours=self.config.max_age_hours)

    # -------------------------------- Cache --------------------------------- #
    def _data_path(self, symbol: str) -> Path:
        return self.config.cache_dir / f"{_safe_name(symbol)}__{self.config.interval}.parquet"

    def load_dividends(self, symbol: str, *, force_refresh: bool = False) -> DividendSeries | None:
        """Seria de dividende în numerar (cache → actualizare după ``max_age_hours``). ``None`` = niciun provider nu
        o are (ex. doar CSV-uri de prețuri) sau sursa nu răspunde și nu există cache; analiza revine atunci la estimarea
        din prețul ajustat. Misiunea 38 (E4): un eșec (și un răspuns gol neconfirmat) nu înlocuiește niciodată o serie din
        cache — ea rămâne (``stale``); doar un „fără dividende” explicit al sursei o înlocuiește. O serie salvată de la ALTĂ
        sursă decât a prețurilor nu se folosește, nici când sursa nouă eșuează (misiunea 39, E4), în afara fișierului tău
        ``<SIMBOL>_dividends.csv``, dacă e încă lângă.

        Misiunea 35 (K22): dividendele vin DOAR de la sursa prețurilor din cache (:meth:`price_source`). Cu prețurile
        din CSV (``--csv-dir``), fără ``<SIMBOL>_dividends.csv`` nu se întreabă altă sursă: nicio cerere de rețea și
        niciun cache yfinance în afara folderelor proiectului. Un simbol cu prețurile de la Yahoo rămâne ca înainte."""
        symbol = symbol.strip()
        path = self.config.cache_dir / f"{_safe_name(symbol)}__dividends.parquet"
        meta = path.with_suffix(".meta.json")
        cached = saved = None
        age_ok = False
        with self._lock:
            source = self.dividend_source(symbol)  # misiunea 35 (K22): doar sursa prețurilor
            if path.exists():
                try:
                    cached = _dividend_series(pd.read_parquet(path)["Dividends"])  # și un cache vechi cu un rând fără dată
                    info = json.loads(meta.read_text(encoding="utf-8"))
                    fetched = pd.Timestamp(info["fetched_at"])
                    age_h = (pd.Timestamp.now(tz="UTC") - fetched).total_seconds() / 3600.0
                    age_ok = age_h < self.config.max_age_hours  # număr, nu Timedelta (1e9 ore depășește pandas)
                    saved = info.get("provider")
                    if (source is not None and saved and saved != source
                            and not self._own_dividends(saved, symbol)):  # misiunea 39 (E4): altă sursă decât prețurile
                        cached, age_ok = None, False
                except Exception as exc:  # cache corupt: îl ignorăm
                    logger.warning(t("data_manager.load_dividends.cache_de_dividende"), symbol, exc)
                    cached = None
            if cached is not None and age_ok and not force_refresh:
                return DividendSeries(cached, "cache", own_file=self._own_dividends(saved, symbol))
            errors = []
            # misiunea 37 (r5): o cerere eșuată recent nu se repetă (scanarea / „Comparare” cer dividendele pe rând)
            known = None if force_refresh else self._remembered(symbol, "dividends")
            if known is not None:
                errors.append(str(known))
            for provider in () if known is not None else self.providers:
                fetch = getattr(provider, "fetch_dividends", None)
                if fetch is None:
                    continue
                try:
                    series = self._with_deadline(provider.name, fetch, symbol)
                except Exception as exc:  # provider extern: nicio excepție necontrolată
                    errors.append(f"{provider.name}: {exc}")
                    if provider.name == source:
                        break  # nicio altă sursă; cache-ul vechi (dacă există) rămâne mai jos
                    continue
                if series is None:
                    if provider.name == source:
                        return None  # ex. prețurile din CSV, fără fișier de dividende lângă ele
                    continue
                # o coloană numai cu 0 e tot un răspuns; atributul se citește înaintea curățării (o serie nouă)
                answered = len(series) > 0 or bool(getattr(series, "attrs", {}).get(DIVIDENDS_ANSWERED))
                series = _dividend_series(series)
                if series.empty and not answered:  # gol neconfirmat = eșec: nu înlocuiește o serie validă
                    errors.append(t("data_manager.load_dividends.raspuns_gol", name=provider.name))
                    if provider.name == source:
                        break
                    continue
                self.config.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".parquet.tmp")
                pd.DataFrame({"Dividends": series}).to_parquet(tmp)
                os.replace(tmp, path)
                meta.write_text(json.dumps({"symbol": symbol, "provider": provider.name,
                                            "fetched_at": pd.Timestamp.now(tz="UTC").isoformat()}), encoding="utf-8")
                self._failures.pop((symbol, "dividends"), None)
                return DividendSeries(series, provider.name, own_file=self._own_dividends(provider.name, symbol))
            if errors and known is None:
                self._remember(symbol, "dividends", ProviderError("; ".join(errors)))
            if cached is not None and len(cached):  # o serie goală veche nu se anunță ca „seria din cache”
                warning = t("data_manager.load_dividends.dividendele_nu_s", symbol=symbol, errors='; '.join(errors))
                if errors and known is None:
                    logger.warning("%s", warning)  # o dată: eșecul e ținut minte
                return DividendSeries(cached, "cache", stale=True, warning=warning)
            return None

    def dividend_source(self, symbol: str) -> str | None:
        """Sursa prețurilor din cache, dacă ea e printre providerii acestei rulări (atunci dividendele vin doar de la ea,
        misiunea 35); altfel ``None`` (ex. cache scris cu ``--csv-dir`` citit fără CSV: regula veche, toți providerii)."""
        source = self.price_source(symbol)
        return source if source is not None and any(p.name == source for p in self.providers) else None

    def price_source(self, symbol: str) -> str | None:
        """Providerul care a dat prețurile din cache (``csv``, ``yfinance`` …), din metadate; ``None`` fără cache.
        Citește doar metadatele (nu și datele, deci nu șterge un cache stricat)."""
        with self._lock:
            meta = self._read_meta(symbol.strip()) or {}
        provider = meta.get("provider")
        return str(provider) if provider else None

    def _with_deadline(self, name: str, fn: Callable[..., Any], *args: Any) -> Any:
        """Rulează cererea către o sursă cu limita ``fetch_deadline_seconds``: o sursă blocată nu blochează analiza
        (și interfața) mai mult de atât; firul rămas se termină singur (yfinance are propriul timeout)."""
        limit = self.config.fetch_deadline_seconds
        if limit is None:
            return fn(*args)
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="qr-fetch")
        # contextul (limba, suprafața) trece în firul cererii: altfel mesajele sursei ieșeau în limba implicită
        future = pool.submit(contextvars.copy_context().run, fn, *args)
        try:
            return future.result(timeout=limit)
        except FuturesTimeout:  # sursa nu răspunde: nu „simbol inexistent” (misiunea 15, A13-08)
            raise SourceUnavailableError(t("data_manager.with_deadline.nu_a_raspuns", name=name,
                                           limit=limit)) from None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _meta_path(self, symbol: str) -> Path:
        return self.config.cache_dir / f"{_safe_name(symbol)}__{self.config.interval}.meta.json"

    def _read_cache(self, symbol: str) -> pd.DataFrame | None:
        path = self._data_path(symbol)
        if not path.exists():
            return None
        try:
            df = pd.read_parquet(path)
            if list(df.columns) != list(OHLCV_COLUMNS) or df.empty:
                raise ValueError(t("data_manager.read_cache.schema_neasteptata"))
            if not isinstance(df.index, pd.DatetimeIndex):
                raise ValueError(t("data_manager.read_cache.index_non_temporal"))
            return df
        except Exception as exc:  # fișier corupt/parțial: îl ignorăm și îl re-descărcăm
            logger.warning(t("data_manager.read_cache.cache_corupt_pentru"), symbol, exc)
            for p in (path, self._meta_path(symbol)):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
            return None

    def _read_meta(self, symbol: str) -> dict[str, object] | None:
        path = self._meta_path(symbol)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write_cache(self, symbol: str, frame: pd.DataFrame, provider: str, dropped: Sequence[str] | None = None,
                     currency: str | None = None, *, refreshed: bool = False, mark: str | None = None,
                     changed_from: str | None = None, extra: Mapping[str, object] | None = None) -> None:
        self.config.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._data_path(symbol)
        tmp = path.with_suffix(".parquet.tmp")
        frame.to_parquet(tmp)
        os.replace(tmp, path)  # scriere atomică: nu rămâne un fișier pe jumătate scris
        self._write_meta(symbol, frame, provider, dropped, currency, refreshed=refreshed, mark=mark,
                         changed_from=changed_from, extra=extra)

    def _write_meta(self, symbol: str, frame: pd.DataFrame, provider: str, dropped: Sequence[str] | None = None,
                    currency: str | None = None, *, refreshed: bool = False, mark: str | None = None,
                    changed_from: str | None = None, extra: Mapping[str, object] | None = None) -> None:
        """``dropped`` = rândurile eliminate la curățare; ``None`` păstrează lista din metadatele existente.
        ``currency`` (misiunea 36, E9) = moneda raportată de sursă; ``None`` o păstrează pe cea existentă. ``mark`` =
        amprenta fișierului CSV, luată înaintea citirii lui (misiunea 37, r7–r8)."""
        self.config.cache_dir.mkdir(parents=True, exist_ok=True)
        previous = self._read_meta(symbol) or {}
        if dropped is None:
            dropped = previous.get(DROPPED_ATTR, []) or []
        if currency is None and previous.get("provider") == provider != CsvProvider.name:  # r1 / r2: aceeași sursă, nu CSV
            currency = _meta_currency(previous)  # (un CSV nu raportează moneda: una din metadate e moștenită de la altă sursă)
        meta = {
            "symbol": symbol,
            "interval": self.config.interval,
            "provider": provider,
            "fetched_at": self._clock().isoformat(),
            "rows": int(len(frame)),
            "first": pd.Timestamp(frame.index[0]).isoformat(),
            "last": pd.Timestamp(frame.index[-1]).isoformat(),
        }
        if dropped:  # doar când există (metadatele vechi rămân identice)
            meta[DROPPED_ATTR] = list(dropped)
        if currency:  # misiunea 36 (E9): doar când sursa a raportat-o
            meta["currency"] = currency
        if mark is not None:
            meta[SOURCE_STAMP_KEY] = mark
        if changed_from is not None:  # misiunea 39 (E4): doar la reconstruire; actualizarea următoare o scoate
            meta[SOURCE_CHANGED_KEY] = changed_from
        if extra is None:  # misiunea 40 (E4): o scriere fără o citire completă nouă păstrează cheile citirii anterioare
            extra = {k: previous[k] for k in (INCOMPLETE_ATTR, INCOMPLETE_LAST_KEY, UNADJUSTED_ATTR) if previous.get(k)}
        meta.update(extra)  # doar cheile cu o valoare (metadatele vechi rămân identice)
        stamp = self._clock().isoformat() if refreshed else previous.get(REFRESHED_KEY)
        if stamp:  # misiunea 37 (E4): doar după o re-descărcare cerută (celelalte scrieri o păstrează)
            meta[REFRESHED_KEY] = stamp
        path = self._meta_path(symbol)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    # ------------------------------- Utilitare ------------------------------ #
    @staticmethod
    def _ts(value: str | pd.Timestamp | None) -> pd.Timestamp | None:
        if value is None:
            return None
        ts = pd.Timestamp(value)
        return ts.tz_localize(None) if ts.tzinfo is not None else ts


def _parse_dt(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    # SYMBOL_FORMAT_HINT: Exemple de formate acceptate, în mesajele „instrument negăsit” (bara de căutare a graficului,
    "SYMBOL_FORMAT_HINT": "data_manager.symbol_format_hint",
})
