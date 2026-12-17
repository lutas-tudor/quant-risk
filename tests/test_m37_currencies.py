"""M37 E6: monedele neconvertite (CAD, JPY, HKD, AUD … și subunitățile) — avertisment care blochează decizia, iar cele pe
care mecanismul de curs existent le poate lua (același `<COD>EUR=X`) se convertesc."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import alerts
import currency
import fx
import i18n
import plain_summary
import scan
import simulation
from currency import QuoteCurrency, resolve_currency
from data_manager import DataManager, DataManagerConfig, ProviderError
from fx import FxError, FxRate, fx_for
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

NEW = ("CAD", "JPY", "HKD", "AUD", "NZD", "SGD")
OLD = ("EUR", "GBP", "CHF", "SEK", "DKK", "NOK", "PLN", "USD")
#: Cursuri sintetice (EUR pentru 1 unitate).
RATES = {"CAD": 0.68, "JPY": 0.005412, "HKD": 0.11, "AUD": 0.56, "NZD": 0.51, "SGD": 0.68, "USD": 0.9, "GBP": 1.15}


def _series(level: float) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    idx = pd.bdate_range(end="2026-10-30", periods=900)
    close = level * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx))))
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Adj Close": close,
                         "Volume": 1e6}, index=idx)


class Provider:
    """Prețul instrumentului (moneda raportată de sursă) și perechile valutare; numără cererile."""

    name = "synthetic"

    def __init__(self, source_currency: str | None, level: float = 100.0, pairs: bool = True) -> None:
        self.source_currency, self.level, self.pairs = source_currency, level, pairs
        self.calls: list[str] = []

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        self.calls.append(symbol)
        if symbol.endswith("EUR=X"):
            code = symbol[:-5]
            if not self.pairs or code not in RATES:
                raise ProviderError(f"perechea {symbol} lipsește")
            df = _series(RATES[code])
            df[["Open", "High", "Low", "Close", "Adj Close"]] = RATES[code]
        else:
            df = _series(self.level)
            if self.source_currency:
                df.attrs["source_currency"] = self.source_currency
        return df if start is None else df[df.index >= pd.Timestamp(start)]


# --------------------------------------------------------------------------- #
# Pasul 1: avertismentul
# --------------------------------------------------------------------------- #
UNCONVERTED = [("ZZ.JO", None, "ZAc"), ("ZZ.TA", None, "ILA"), ("ZZ=F", None, "USX"), ("ZZ.JO", "ZAR", "ZAc"),
               ("ZZ.XX", None, "QQQ"), ("ZZ.TA", "ILA", None)]


@pytest.mark.parametrize("symbol,row,source", UNCONVERTED)
def test_an_unconverted_currency_is_told_with_a_blocking_warning(symbol: str, row: str | None, source: str | None) -> None:
    rc = resolve_currency(symbol, row, source)
    if row is not None and row in OLD:
        row = None
    assert rc.unconverted is not None
    for lang in i18n.LANGS:
        with i18n.using(lang):
            text = str(currency.unconverted_warning(symbol, rc))
            assert rc.unconverted in text
            assert alerts.classify(text)[:2] == ("currency_unconverted", alerts.BLOCKS)
            assert ("unități" if lang == "ro" else "units") in text  # ce înseamnă pentru poziție
    assert "currency_unconverted" in plain_summary.BLOCKED_REASONS


def test_a_symbols_toml_with_an_unsupported_code_is_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "symbols.toml").write_text('[quote_currency]\n"ZZ.JO" = "ZAc"\n', encoding="utf-8")
    assert currency.manual_currency("ZZ.JO", tmp_path) == "ZAc"  # scris de mână: nu mai e ignorat în tăcere
    rc = resolve_currency("ZZ.JO", None, None, manual=currency.manual_currency("ZZ.JO", tmp_path))
    assert rc.unconverted == "ZAc" and currency.unconverted_warning("ZZ.JO", rc) is not None
    with pytest.raises(ValueError):
        currency.parse_manual("ZAc")  # câmpul din „Listă” și --quote-currency îl refuză mai departe


def test_a_known_currency_and_no_information_give_no_such_warning() -> None:
    for rc in (resolve_currency("VOD.L"), resolve_currency("AAPL.US"), resolve_currency("SAP.DE", "EUR"),
               resolve_currency("X.XX"), resolve_currency("ZZQU.L", None, "GBp"), resolve_currency("ZZQU.L", "GBP", "GBp")):
        assert rc.unconverted is None and currency.unconverted_warning("X", rc) is None


def test_the_mixed_case_cents_forms_are_not_taken_for_their_major_currency() -> None:
    for code in ("USd", "EUr", "CAd", "AUd"):
        assert currency.parse_currency(code) is None
    assert currency.parse_currency("GBp") == QuoteCurrency("GBP", minor_unit=True)
    assert currency.parse_currency("gbp") == QuoteCurrency("GBP")  # scris cu litere mici (documentat)


def test_one_warning_replaces_the_old_unknown_currency_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    prov = Provider("ZAc", level=2850.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [prov])
    last = float(dm.load("ZZ.JO").frame["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, seed=5)
    res = run_full_analysis("ZZ.JO", dm, levels=TradeLevels(None, last * 1.15, last * 0.93), capital=10_000.0,
                            sim_config=sim, risk_config=risk, out_dir=tmp_path / "o", copy_prompt=False,
                            sensitivity=False, replay=False, instrument=InstrumentConfig("shares", spread_pct=0.001))
    found = [a for a in res.alerts.items if a.key == "currency_unconverted"]
    assert len(found) == 1 and found[0].severity == alerts.BLOCKS
    assert not [a for a in res.alerts.items if a.key == "currency"]  # un singur avertisment pentru un fapt
    body = Path(res.html_path).read_text(encoding="utf-8")
    assert body.count("ZAc") >= 1 and "unități" in body
    ids = res.plain_summary.ids
    assert "alerts_blocks" in ids  # „Pe scurt” spune întâi de ce nu se poate decide


# --------------------------------------------------------------------------- #
# Pasul 2: conversia pe drumul existent
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("code", NEW)
def test_the_source_currency_is_converted_with_the_existing_rate_path(tmp_path: Path, code: str) -> None:
    rc = resolve_currency("ZZ.TO", None, code)
    assert rc.quote == QuoteCurrency(code) and rc.unconverted is None
    prov = Provider(code)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [prov])
    rate = fx_for("ZZ.TO", dm, None, "EUR", currency=rc.quote)
    assert isinstance(rate, FxRate) and rate.rate == pytest.approx(RATES[code])
    assert prov.calls == [f"{code}EUR=X"]  # o singură cerere, același drum


def test_the_manual_value_can_name_the_new_currencies() -> None:
    for code in NEW:
        assert currency.parse_manual(code) == code
        assert code in currency.MANUAL_CHOICES


def test_a_missing_pair_is_a_refusal_not_a_one_to_one_assumption(tmp_path: Path) -> None:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Provider("JPY", pairs=False)])
    with pytest.raises(FxError):
        fx_for("ZZ.T", dm, None, "EUR", currency=resolve_currency("ZZ.T", None, "JPY").quote)


def test_the_position_in_a_converted_currency_uses_the_rate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """1% risc din 10.000 EUR la −7%: 2850 JPY × 0,0054 = ~15,4 EUR pe acțiune → ~92 de acțiuni, nu 0."""
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    prov = Provider("JPY", level=2850.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [prov])
    last = float(dm.load("ZZ.T").frame["Close"].iloc[-1])
    rc = resolve_currency("ZZ.T", None, dm.cached_currency("ZZ.T"))
    rate = fx_for("ZZ.T", dm, None, "EUR", currency=rc.quote)
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, seed=5)
    res = run_full_analysis("ZZ.T", dm, levels=TradeLevels(None, last * 1.15, last * 0.93), capital=10_000.0,
                            sim_config=sim, risk_config=risk, out_dir=tmp_path / "o", copy_prompt=False, fx=rate,
                            sensitivity=False, replay=False, instrument=InstrumentConfig("shares", spread_pct=0.001))
    assert res.execution.plan.fx_rate == pytest.approx(0.005412)
    assert res.execution.plan.units > 10
    assert res.sizing.risk_amount == pytest.approx(100.0, rel=0.1)
    assert not [a for a in res.alerts.items if a.key == "currency_unconverted"]


# --------------------------------------------------------------------------- #
# Cele convertite deja nu se mișcă
# --------------------------------------------------------------------------- #
def test_the_eight_old_currencies_resolve_and_convert_exactly_as_before(tmp_path: Path) -> None:
    for code in OLD:
        for symbol, row, source in ((f"ZZ.{'DE' if code == 'EUR' else 'XX'}", code, None), ("ZZ.XX", None, code)):
            rc = resolve_currency(symbol, row, source)
            if code in ("GBP",) and source == "GBP":
                assert rc.quote == QuoteCurrency("GBP")
            else:
                assert rc.quote.code == code and rc.unconverted is None
    assert currency.KNOWN_CODES.issuperset({*OLD, *NEW})
    assert resolve_currency("VOD.L").quote == QuoteCurrency("GBP", minor_unit=True)
    assert resolve_currency("0700.HK").quote.code is None  # sufixele rămân ca înainte: .HK fără metadate = necunoscut
    prov = Provider(None)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [prov])
    usd = fx_for("AAPL.US", dm, None, "EUR", currency=resolve_currency("AAPL.US").quote)
    assert usd is not None and usd.label == f"1 USD = {i18n.num(0.9, '.4f')} EUR"


def test_the_rate_label_shows_the_small_rates_with_enough_digits() -> None:
    assert FxRate("USD", "EUR", 0.9234567, "test").label == f"1 USD = {i18n.num(0.9235, '.4f')} EUR"
    assert FxRate("GBP", "EUR", 1.15, "test").label == f"1 GBP = {i18n.num(1.15, '.4f')} EUR"
    jpy = FxRate("JPY", "EUR", 0.0054123, "test").label
    assert "0,005412" in jpy or "0.005412" in jpy
    assert fx.manual_check(0.006, "JPY", "EUR", (0.0054123, pd.Timestamp("2026-10-30").date())) is not None


def test_scan_notes_and_rows_tell_the_unconverted_currency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Provider("ZAc", level=2850.0)])
    settings = scan.ScanSettings(horizons={"3m": 0.25}, focus="3m", n_paths=200, target_pct=0.1, stop_pct=0.05,
                                 instrument=InstrumentConfig("shares", spread_pct=0.001))
    row = scan.analyze_scan_item(scan.ScanItem("ZZ.JO", "ZZ.JO", "ZZ.JO"), dm, settings)
    notes = [str(n) for n in row.notes]
    assert any("ZAc" in n for n in notes)
