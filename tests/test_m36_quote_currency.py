"""Misiunea 36 (E9): moneda prețurilor pe simbol.

Un ETF londonez cotat în GBP (lire, nu pence) cu rândul brokerului în GBP era tratat ca „GBP în pence” (sufixul .L /
.UK) → poziție greșită de ~100×. Acum:
- la o descărcare normală, moneda raportată de sursă în ACELAȘI răspuns (Yahoo distinge „GBp” = pence de „GBP” =
  lire) se păstrează în metadatele cache-ului, fără nicio cerere în plus; un cache vechi fără ea = ca înainte;
- ``currency.resolve_currency``: valoarea manuală > rândul brokerului > metadatele sursei > legăturile > sufixul; rândul
  dă moneda, metadatele (de acord cu ea) dau unitatea; orice conflict între surse → avertismentul „înșală” din M35;
- valoarea manuală: ``symbols.toml`` în folderul de date (scris prin îmbinare + copie ``.bak``), coloana „Moneda
  prețurilor” din „Listă”, ``--quote-currency`` în linia de comandă.
Yahoo poate eticheta greșit unele ETF-uri londoneze: metadatele nu sunt presupuse corecte (conflict → avertisment).
Valori și simboluri inventate, fără rețea (yfinance fals).
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import alerts
import currency
import services
from currency import QuoteCurrency, resolve_currency
from data_manager import DataManager, DataManagerConfig, YFinanceProvider
from fx import fx_for
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

PENCE, POUNDS = QuoteCurrency("GBP", minor_unit=True), QuoteCurrency("GBP")


def _prices(n: int = 900, end: str = "2026-10-30") -> pd.DataFrame:
    idx = pd.bdate_range(end=end, periods=n, tz="Europe/London")
    c = np.exp(np.cumsum(np.random.default_rng(5).normal(0, 0.01, n))) * 40.0
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Adj Close": c,
                         "Volume": 1e5, "Dividends": 0.0, "Stock Splits": 0.0}, index=idx)


def fake_yfinance(monkeypatch: pytest.MonkeyPatch, meta_currency: str | None, calls: list[str],
                  with_meta: bool = True) -> None:
    """Un ``yfinance`` fals: ``history()`` întoarce prețuri și completează dicționarul de metadate al răspunsului (ca
    yfinance 1.x); orice altă metodă (ex. ``get_history_metadata``, care poate cere date) e înregistrată ca apel."""

    class Ticker:
        def __init__(self, symbol: str) -> None:
            self.symbol = symbol
            self._price_history = types.SimpleNamespace(_history_metadata=None)

        def history(self, **kwargs: object) -> pd.DataFrame:
            calls.append("history")
            if with_meta:
                self._price_history._history_metadata = {"currency": meta_currency} if meta_currency else {}
            df = _prices()
            start = kwargs.get("start")
            return df if start is None else df[df.index >= pd.Timestamp(str(start), tz="Europe/London")]

        def __getattr__(self, name: str) -> object:
            calls.append(name)
            raise AttributeError(name)

    module = types.ModuleType("yfinance")
    module.Ticker = Ticker  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "yfinance", module)


def _manager(tmp: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [YFinanceProvider(retries=1, sleep=lambda s: None)])


# --------------------------------------------------------------------------- #
# Metadatele sursei în cache
# --------------------------------------------------------------------------- #
def test_the_source_currency_is_kept_from_the_same_response(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    fake_yfinance(monkeypatch, "GBp", calls)
    dm = _manager(tmp_path)
    res = dm.load("TST.L")
    assert res.source_currency == "GBp"
    meta = json.loads((tmp_path / "cache" / "TST.L__1d.meta.json").read_text(encoding="utf-8"))
    assert meta["currency"] == "GBp"
    assert calls == ["history"]  # o singură cerere, nicio metodă în plus (fără a doua cerere)
    assert dm.cached_currency("TST.L") == "GBp"


def test_without_metadata_nothing_breaks_and_an_old_cache_stays_the_same(tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    fake_yfinance(monkeypatch, None, calls, with_meta=False)  # altă versiune: dicționarul lipsește
    dm = _manager(tmp_path)
    res = dm.load("TST.L")
    assert res.source_currency is None and calls == ["history"]
    meta = json.loads((tmp_path / "cache" / "TST.L__1d.meta.json").read_text(encoding="utf-8"))
    assert "currency" not in meta  # metadatele vechi rămân identice


def test_an_incremental_update_without_currency_keeps_the_stored_one(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    fake_yfinance(monkeypatch, "GBP", calls)
    dm = _manager(tmp_path)
    dm.load("TST.L")
    fake_yfinance(monkeypatch, None, calls, with_meta=False)
    dm.load("TST.L", force_refresh=True)
    assert dm.cached_currency("TST.L") == "GBP"


# --------------------------------------------------------------------------- #
# Ordinea surselor
# --------------------------------------------------------------------------- #
def test_vod_l_and_the_m35_cases_are_unchanged() -> None:
    assert resolve_currency("VOD.L", "GBP").quote == PENCE
    assert resolve_currency("VOD.L", "GBP", "GBp").quote == PENCE
    assert resolve_currency("ZZQU.UK", "USD").quote == QuoteCurrency("USD")  # ETF .UK în USD (M35)
    assert resolve_currency("ZZQU.UK", "USD", "USD").quote == QuoteCurrency("USD")
    assert resolve_currency("SAP.DE").quote == QuoteCurrency("EUR")


def test_a_pound_quoted_etf_with_a_gbp_row_is_not_pence() -> None:
    rc = resolve_currency("ZZGB.UK", "GBP", "GBP")
    assert rc.quote == POUNDS and not rc.conflict and currency.data_warning("ZZGB.UK", rc) is None


def test_metadata_against_the_broker_row_warns_and_the_row_wins() -> None:
    rc = resolve_currency("ZZQU.UK", "USD", "GBp")
    assert rc.quote == QuoteCurrency("USD")
    text = currency.data_warning("ZZQU.UK", rc)
    assert text is not None and alerts.classify(text) == ("currency_mismatch", alerts.MISLEADS)


def test_without_a_row_metadata_beats_the_suffix_with_a_warning() -> None:
    rc = resolve_currency("ZZQU.L", None, "USD")
    assert rc.quote == QuoteCurrency("USD") and rc.source == "source"
    assert alerts.classify(currency.data_warning("ZZQU.L", rc) or "")[0] == "currency_mismatch"
    assert resolve_currency("ZZGB.L", None, "GBP").quote == POUNDS  # lire: tot cu avertisment (unitatea)
    assert currency.data_warning("ZZGB.L", resolve_currency("ZZGB.L", None, "GBP")) is not None
    assert currency.data_warning("VOD.L", resolve_currency("VOD.L", None, "GBp")) is None  # de acord


def test_the_manual_value_wins_and_unknown_codes_are_ignored() -> None:
    assert resolve_currency("ZZGB.L", "GBP", "GBp", manual="GBP").quote == POUNDS
    assert resolve_currency("ZZGB.L", None, None, manual="GBp").quote == PENCE
    rc = resolve_currency("ZZQU.UK", "USD", None, manual="EUR")
    assert rc.quote == QuoteCurrency("EUR") and currency.data_warning("ZZQU.UK", rc) is not None
    assert resolve_currency("ZZ.JO", None, "ZAc").quote == resolve_currency("ZZ.JO").quote  # cod necunoscut: ignorat
    with pytest.raises(ValueError):
        currency.parse_manual("lire sterline")


# --------------------------------------------------------------------------- #
# Analiza: poziția corectă (nu ~100×)
# --------------------------------------------------------------------------- #
class CacheProvider:
    """Prețurile unui ETF londonez în lire (~40 GBP), cu moneda raportată de sursă."""

    name = "synthetic"

    def __init__(self, source_currency: str | None) -> None:
        self.source_currency = source_currency

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        df = _prices().tz_localize(None).drop(columns=["Dividends", "Stock Splits"])
        if self.source_currency:
            df.attrs["source_currency"] = self.source_currency
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def _analysis(tmp: Path, source_currency: str | None, **kw):  # type: ignore[no-untyped-def]
    dm = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [CacheProvider(source_currency)])
    last = float(dm.load("ZZGB.L").frame["Close"].iloc[-1])
    rc = resolve_currency("ZZGB.L", None, dm.cached_currency("ZZGB.L"), kw.pop("manual", None))
    fx = fx_for("ZZGB.L", None, 1.15, "EUR", currency=rc.quote)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, seed=5)
    return run_full_analysis("ZZGB.L", dm, levels=TradeLevels(None, last * 1.15, last * 0.93), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp / "o", copy_prompt=False,
                             sensitivity=False, replay=False, fx=fx, quote_currency=rc.manual,
                             instrument=InstrumentConfig("etf", spread_pct=0.001), **kw)


def test_the_position_of_a_pound_quoted_etf_is_right(tmp_path: Path) -> None:
    pounds = _analysis(tmp_path / "a", "GBP")
    assert pounds.currency == POUNDS
    assert pounds.sizing.risk_amount == pytest.approx(100.0, rel=0.1)  # 1% din 10.000 EUR, cu cursul 1,15
    units = pounds.execution.plan.units
    pence = _analysis(tmp_path / "b", None)  # cache fără metadate: ca înainte (pence)
    assert pence.currency == PENCE
    # vechiul rezultat: prețul de ~40 GBP luat drept 40 pence → de ~100 de ori mai multe unități (expunerea reală
    # ~100× bugetul; valoarea în EUR calculată pare aceeași, fiindcă dimensionarea după risc o păstrează)
    assert pence.execution.plan.units > 50 * units


def test_the_header_names_the_currency_source(tmp_path: Path) -> None:
    res = _analysis(tmp_path, "GBP")
    header = "\n".join(f"{h.label}: {h.text()}" for h in res.header)
    assert str(currency.source_label("source")) in header


# --------------------------------------------------------------------------- #
# Valoarea manuală: symbols.toml (îmbinare + copie) și „Listă”
# --------------------------------------------------------------------------- #
def test_the_manual_file_is_merged_and_backed_up(tmp_path: Path) -> None:
    path = tmp_path / currency.SYMBOLS_FILE
    path.write_text('# notă\n[quote_currency]\n"AAA.L" = "GBp"\n\n[alta]\nx = 1\n', encoding="utf-8")
    services.save_quote_currency(tmp_path, "zzgb.uk", "GBP", today=dt.date(2026, 11, 23))
    assert currency.manual_currency("ZZGB.UK", tmp_path) == "GBP"
    assert currency.manual_currency("AAA.L", tmp_path) == "GBp"  # cheile celelalte rămân
    assert "x = 1" in path.read_text(encoding="utf-8")  # secțiunile celelalte rămân
    assert (tmp_path / f"{currency.SYMBOLS_FILE}.bak-20261123").is_file()
    services.save_quote_currency(tmp_path, "ZZGB.UK", "auto", today=dt.date(2026, 11, 23))
    assert currency.manual_currency("ZZGB.UK", tmp_path) is None


def test_the_list_column_saves_the_currency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from store import Store

    monkeypatch.setenv("QUANT_RISK_DATA_DIR", str(tmp_path))
    store = Store(tmp_path / "watchlist.sqlite")
    item = store.add_item("ZZGB.L", "etf", None, 46.0, 37.0, "", "now")
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [])
    frame = services.list_editor_frame(services.list_frame([item], dm, {}))
    col = services.QUOTE_CURRENCY_COLUMN()
    assert frame[col].tolist() == ["auto"]
    edited = frame.copy()
    edited[col] = ["GBP"]
    updated, errors = services.apply_list_edits(store, frame, edited)
    assert not errors and updated == [item.id]
    assert currency.manual_currency("ZZGB.L", tmp_path) == "GBP"
