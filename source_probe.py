"""source_probe.py — canarul monedei sursei (misiunea 37, E2): yfinance încă oferă moneda acolo unde o citește programul?

Moneda prețurilor (ex. lire sau pence la Londra) se citește din dicționarul pe care yfinance îl completează din
răspunsul ``history()`` (:func:`data_manager.history_currency`). E o structură internă: o altă versiune o poate schimba,
iar atunci moneda devine „necunoscută” fără semn vizibil. Aici ``history()`` REAL rulează pe un răspuns sintetic, fără
rețea, și se verifică dacă moneda ajunge la program.

Rezultatul e un cuvânt ASCII pe ieșirea standard: ``ok``, ``missing`` (structura s-a schimbat), ``absent`` (yfinance nu
e instalat) sau ``error`` (verificarea însăși nu a mers). Folosit de ``START_AICI.bat --doctor``.
"""

from __future__ import annotations

import copy
import tempfile
from dataclasses import dataclass
from typing import Any, Callable

SYMBOL = "ZZGB.L"
TZ = "Europe/London"
EXPECTED = "GBp"
DAYS = 5


@dataclass(frozen=True)
class Result:
    status: str  # ok | missing | absent | error
    version: str = ""
    currency: str | None = None
    detail: str = ""


def _chart() -> dict[str, Any]:
    """Un răspuns ``chart`` ca al Yahoo (câteva zile de prețuri, metadatele cu moneda)."""
    import pandas as pd

    idx = pd.bdate_range(end="2026-10-30", periods=DAYS, tz=TZ) + pd.Timedelta(hours=8)
    ts = [int(x.timestamp()) for x in idx]
    period = {k: {"timezone": "GMT", "start": ts[-1], "end": ts[-1] + 100, "gmtoffset": 0}
              for k in ("pre", "regular", "post")}
    meta = {"currency": EXPECTED, "symbol": SYMBOL, "instrumentType": "EQUITY", "exchangeTimezoneName": TZ,
            "exchangeName": "LSE", "timezone": "GMT", "gmtoffset": 0, "regularMarketTime": ts[-1], "firstTradeDate": ts[0],
            "priceHint": 2, "validRanges": ["1d", "5d", "1mo", "max"], "dataGranularity": "1d", "range": "max",
            "currentTradingPeriod": period}
    quote = {"open": [1.0] * DAYS, "high": [2.0] * DAYS, "low": [0.5] * DAYS, "close": [1.5] * DAYS,
             "volume": [10] * DAYS}
    return {"chart": {"error": None, "result": [{"meta": meta, "timestamp": ts, "indicators": {
        "quote": [quote], "adjclose": [{"adjclose": [1.5] * DAYS}]}}]}}


class _Response:
    text = "{}"

    def __init__(self, chart: dict[str, Any]) -> None:
        self._chart = chart

    def json(self) -> dict[str, Any]:
        return copy.deepcopy(self._chart)


class _Data:
    """Înlocuiește clientul HTTP al yfinance: răspunde cu datele sintetice, nu ajunge la rețea."""

    def __init__(self, chart: dict[str, Any]) -> None:
        self._chart = chart

    def get(self, url: str, params: Any = None, timeout: Any = None, **_: Any) -> _Response:
        return _Response(self._chart)

    cache_get = get


def probe(after: Callable[[Any], None] | None = None) -> Result:
    """Rulează ``history()`` pe yfinance-ul instalat și citește moneda. ``after`` (doar teste) schimbă obiectul
    ``Ticker`` după ``history()``, ca la o structură schimbată."""
    try:
        import yfinance as yf
    except ImportError:
        return Result("absent")
    version = str(getattr(yf, "__version__", ""))
    try:  # ce nu ține de yfinance: folderul temporar, fusul orar, modulul programului → „error”, nu structură schimbată
        from data_manager import history_currency

        chart, folder = _chart(), tempfile.TemporaryDirectory()
    except Exception as exc:
        return Result("error", version, None, f"{type(exc).__name__}: {exc}")
    try:
        with folder as place:
            if hasattr(yf, "set_tz_cache_location"):
                yf.set_tz_cache_location(place)
            ticker = yf.Ticker(SYMBOL)
            ticker._tz = TZ
            ticker._data = _Data(chart)
            ticker.history(interval="1d", auto_adjust=False, actions=False, timeout=15, period="max")
            if after is not None:
                after(ticker)
            found = history_currency(ticker)
    except Exception as exc:  # o structură schimbată poate ridica orice fel de eroare
        return Result("missing", version, None, f"{type(exc).__name__}: {exc}")
    return Result("ok" if found == EXPECTED else "missing", version, found)


def main() -> int:
    from console import ensure_utf8_stdio

    ensure_utf8_stdio()
    print(probe().status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
