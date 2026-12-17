"""Misiunea 35, E1 (D1 din auditul M34): un simbol londonez (``.UK`` / ``.L``) cotat în USD sau EUR (ETF-urile UCITS)
era tratat ca „GBP în pence”, fiindcă moneda venea doar din sufix: cursul GBPEUR × 0,01 în loc de USDEUR, poziția
dimensionată după risc ~75× prea mare. Moneda vine acum din rândul brokerului (``currency.resolve_currency``), iar un
rând care contrazice sufixul dă un avertisment „înșală”.

Doar valori INVENTATE (profilul ``brokers/example`` copiat, rânduri ``ZZQ*`` fictive); verificarea pe rândurile reale
ale presetului XTB e în ``tests/test_xtb_m35_uk_currency.py`` (privat). Fără rețea."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import alerts
import analyze
import currency
import i18n
import scan
import services
from broker import load_broker, resolve_instrument_config
from currency import QuoteCurrency, detect_currency
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from fx import fx_for
from scan import ScanItem, ScanSettings, analyze_scan_item
from store import Store

ROOT = Path(__file__).resolve().parents[1]
RATES = {"GBPEUR=X": 1.14, "USDEUR=X": 0.86}
PRICES = {"ZZQU": 110.0, "ZZQE": 50.0, "ZZQG": 80.0, "VOD": 120.0}  # ZZQ* = ETF-uri inventate; VOD în pence
MISMATCH_RO = ("moneda din rândul brokerului (USD) diferă de cea dedusă din sufix (GBP): verifică în platformă că "
               "prețurile sunt în USD")
#: Rânduri inventate în formatul ``instruments.csv`` (valori ca rândurile EXEMPLU, nicio valoare de broker).
ROWS = [f"{sym},cfd,{cur},EXEMPLU fictiv / fictitious EXAMPLE,etf,,25,0.002,,,,-0.00043,-0.00014,,"
        f"08:15 - 16:45 Lu - Vi,false,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values"
        for sym, cur in (("ZZQU.UK", "USD"), ("ZZQE.UK", "EUR"), ("ZZQG.UK", "GBP"))]


class Provider:
    """Prețuri sintetice pentru simbolurile Londrei (în moneda rândului) și cursurile; notează ce i se cere."""

    name = "fals"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        self.calls.append(symbol)
        base = symbol.split(".")[0]
        if symbol in RATES:
            idx = pd.bdate_range("2024-01-01", "2026-10-30")
            c = np.full(len(idx), RATES[symbol])
        elif base in PRICES and symbol.endswith((".L", ".UK")):
            idx = pd.bdate_range("2020-01-01", "2026-10-30")
            c = np.exp(np.cumsum(np.random.default_rng(len(base)).normal(0, 0.01, len(idx))))
            c = c / c[-1] * PRICES[base]
        else:
            raise SymbolNotFoundError(symbol)
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


@pytest.fixture()
def brokers_dir(tmp_path: Path) -> Path:
    """Profilul EXEMPLU copiat, cu trei rânduri ``.UK`` inventate: USD, EUR, GBP."""
    root = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", root / "example")
    csv = root / "example" / "instruments.csv"
    text = csv.read_text(encoding="utf-8")
    csv.write_text(text.rstrip("\n") + "\n" + "\n".join(ROWS) + "\n", encoding="utf-8")
    return root


def _analyze(tmp_path: Path, brokers: Path, symbol: str, target: float, stop: float, *extra: str,
             provider: Provider | None = None, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    provider = provider or Provider()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [provider])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: dm)
    empty = tmp_path / "empty.toml"
    empty.write_text("# gol\n", encoding="utf-8")
    args = analyze.build_parser().parse_args([
        symbol, "--entry-mode", "market", "--target", str(target), "--stop", str(stop), "--capital", "10000",
        "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(brokers), "--paths", "200",
        "--horizons", "1y", "--no-replay", "--no-sensitivity", "--no-journal", "--no-clipboard",
        "--no-compare-shares", "--out-dir", str(tmp_path / "out"), "--instrument-config", str(empty), *extra])
    with i18n.using("ro"):
        return analyze.run(args, out=lambda s: None), provider


def _real_risk_eur(res, stop: float, rate: float) -> float:  # type: ignore[no-untyped-def]
    """Riscul la stop în EUR cu cursul CORECT al monedei rândului (nu cu cel folosit de program)."""
    return res.sizing.shares * (res.start.price - stop) * rate


# --------------------------------------------------------------------------- #
# roșu înaintea reparației: comportamentul, prin API-urile existente
# --------------------------------------------------------------------------- #
def test_a_usd_row_on_a_london_symbol_converts_at_the_usd_rate_end_to_end(tmp_path: Path, brokers_dir: Path,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    res, provider = _analyze(tmp_path, brokers_dir, "ZZQU.UK", 125.0, 104.5, monkeypatch=monkeypatch)
    plan = res.execution.plan
    assert res.fx is not None and res.fx.base == "USD"
    assert "USDEUR=X" in provider.calls and "GBPEUR=X" not in provider.calls
    assert plan.fx_rate == pytest.approx(0.86) and plan.price_label == "USD"
    # riscul real la stop = bugetul (1% din 10.000), nu ~75× (înainte: cursul 0,0114 → 1.594 de unități)
    assert 90.0 <= _real_risk_eur(res, 104.5, 0.86) <= 101.0
    a = res.alerts.get("currency_mismatch")
    assert a is not None and a.severity == alerts.MISLEADS and MISMATCH_RO in a.text
    row = next(p for p in res.cost_sources.provenance if p.field == "currency")
    assert row.value == "USD" and row.origin == "csv" and "GBP" in row.note


def test_a_eur_row_on_london_needs_no_rate_at_all(tmp_path: Path, brokers_dir: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    res, provider = _analyze(tmp_path, brokers_dir, "ZZQE.UK", 58.0, 47.0, monkeypatch=monkeypatch)
    assert res.fx is None and res.execution.plan.fx_rate == 1.0
    assert not any(c.endswith("EUR=X") for c in provider.calls)
    assert 90.0 <= _real_risk_eur(res, 47.0, 1.0) <= 101.0
    assert res.alerts.get("currency_mismatch") is not None
    assert not res.cost_sources.config.fx_fee_pct  # fără conversie: nicio taxă de conversie


def test_the_dot_l_spelling_finds_the_same_row_without_the_pence_note(tmp_path: Path, brokers_dir: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    res, _ = _analyze(tmp_path, brokers_dir, "ZZQU.L", 125.0, 104.5, monkeypatch=monkeypatch)
    assert res.fx is not None and res.fx.base == "USD" and res.execution.plan.fx_rate == pytest.approx(0.86)
    assert not any("pence" in n for n in res.notices) and res.alerts.get("pence") is None


def test_the_manual_rate_is_checked_against_the_row_currency(tmp_path: Path, brokers_dir: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    provider = Provider()
    res, _ = _analyze(tmp_path, brokers_dir, "ZZQU.UK", 125.0, 104.5, "--fx-rate", "0.87", provider=provider,
                      monkeypatch=monkeypatch)
    assert res.fx.base == "USD" and res.fx.manual and res.execution.plan.fx_rate == pytest.approx(0.87)
    assert "GBPEUR=X" not in provider.calls


def test_scan_and_comparare_use_the_row_currency(tmp_path: Path, brokers_dir: Path) -> None:
    from instrument import InstrumentConfig

    provider = Provider()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [provider])
    settings = ScanSettings(horizons={"1y": 1.0}, focus="1y", n_paths=200, instrument=InstrumentConfig("cfd"),
                            broker=load_broker("example", brokers_dir), target_pct=0.15, stop_pct=0.05)
    with i18n.using("ro"):
        row = analyze_scan_item(ScanItem("ZZQU.UK", "ZZQU.UK", "ZZQU.L", ("ZZQU.UK",)), dm, settings)
    assert not isinstance(row, scan.Skipped), row
    assert row.currency == "USD" and row.fx_rate == pytest.approx(0.86)
    assert "GBPEUR=X" not in provider.calls


def test_the_app_analysis_uses_the_row_currency(tmp_path: Path, brokers_dir: Path) -> None:
    from tests.test_streamlit_app import FAST

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    store = Store(tmp_path / "w.sqlite")
    item = services.add_item(store, "ZZQU.UK", "cfd", None, 125.0, 104.5, "", "watch")
    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                              instrument_toml=tmp_path / "instrument.toml", brokers_dir=brokers_dir)
    params = dataclasses.replace(FAST, broker="example", capital=10_000.0)
    with i18n.using("ro"), i18n.using_surface("app"):
        a = services.analyze_item(store, item, dm, paths, params, overrides={services.MODE_KEY: "market"})
    assert a.result.fx.base == "USD" and a.result.execution.plan.fx_rate == pytest.approx(0.86)


# --------------------------------------------------------------------------- #
# rezolvarea monedei: matricea sufix × rândul brokerului
# --------------------------------------------------------------------------- #
LONDON = ("ZZQX.L", "ZZQX.UK")
EURO = ("ZZQX.DE", "ZZQX.PA", "ZZQX.AS", "ZZQX.MI")
USD_SFX = ("ZZQX.US", "ZZQX")


@pytest.mark.parametrize("symbol", LONDON + EURO + USD_SFX)
@pytest.mark.parametrize("row", [None, "GBP", "USD", "EUR"])
def test_resolve_currency_matrix(symbol: str, row: str | None) -> None:
    suffix = detect_currency(symbol)
    rc = currency.resolve_currency(symbol, row)
    assert rc.suffix == suffix
    if row is None or row == suffix.code:  # fără rând sau rând de acord: exact sufixul (pence la Londra + GBP)
        assert rc.quote == suffix and not rc.conflict and currency.mismatch_warning(symbol, rc) is None
        assert rc.source == ("row" if row is not None else "suffix")
    else:  # rândul contrazice sufixul: moneda rândului, fără pence, cu avertisment
        assert rc.quote == QuoteCurrency(row) and not rc.quote.minor_unit
        assert rc.source == "row" and rc.conflict
        with i18n.using("ro"):
            text = currency.mismatch_warning(symbol, rc)
        assert text is not None and f"moneda din rândul brokerului ({row}) diferă de cea dedusă din sufix " \
                                     f"({suffix.code}): verifică în platformă că prețurile sunt în {row}" in text


def test_an_unknown_suffix_takes_the_row_without_a_conflict() -> None:
    for symbol in ("ZZQ.EU", "^ZZQ", "ZZQ=X"):
        rc = currency.resolve_currency(symbol, "USD")
        assert rc.quote == QuoteCurrency("USD") and rc.source == "row" and not rc.conflict
        assert currency.mismatch_warning(symbol, rc) is None
    assert currency.resolve_currency("ZZQ.EU").quote == QuoteCurrency(None)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_mismatch_alert_misleads_in_both_languages(lang: str) -> None:
    rc = currency.resolve_currency("ZZQU.UK", "USD")
    with i18n.using(lang):
        text = currency.mismatch_warning("ZZQU.UK", rc)
        assert alerts.classify(text) == ("currency_mismatch", alerts.MISLEADS)


# --------------------------------------------------------------------------- #
# ce NU se schimbă: VOD.L (pence), rândurile de acord, API-ul vechi al lui fx_for
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("symbol", ["VOD.L", "VOD.UK"])
def test_vod_l_is_unchanged_with_and_without_a_broker(symbol: str) -> None:
    prof = load_broker("example", ROOT / "brokers")
    for kind in ("cfd", "shares", "etf"):
        res = resolve_instrument_config(symbol, prof, kind=kind)
        rc = currency.resolve_currency(symbol, res.currency)
        assert rc.quote == detect_currency(symbol) == QuoteCurrency("GBP", minor_unit=True)
        assert not res.warnings or not any("moneda din rândul" in w for w in res.warnings)
    assert currency.resolve_currency(symbol).quote == QuoteCurrency("GBP", minor_unit=True)


def test_an_agreeing_row_keeps_the_old_provenance_and_adds_no_field() -> None:
    prof = load_broker("example", ROOT / "brokers")
    res = resolve_instrument_config("AAPL.US", prof, kind="shares")  # fără rând de acțiuni; rândul CFD = USD = sufix
    row = next(p for p in res.provenance if p.field == "currency")
    with i18n.using("ro"):
        assert (row.value, row.origin, row.note) == ("USD", "implicit", "")
    cfd = next(p for p in resolve_instrument_config("AAPL.US", prof, kind="cfd").provenance if p.field == "currency")
    assert (cfd.value, cfd.origin, cfd.note) == ("USD", "csv", "")
    assert [f.name for f in dataclasses.fields(QuoteCurrency)] == ["code", "minor_unit"]


def test_etf_and_shares_use_the_cfd_row_currency_of_the_same_symbol_when_it_differs(brokers_dir: Path) -> None:
    prof = load_broker("example", brokers_dir)
    for kind in ("etf", "shares"):
        res = resolve_instrument_config("ZZQU.UK", prof, kind=kind)
        row = next(p for p in res.provenance if p.field == "currency")
        assert res.currency == "USD" and row.origin == "csv"
        assert any("moneda din rândul brokerului (USD)" in w for w in res.warnings)
        gbp = resolve_instrument_config("ZZQG.UK", prof, kind=kind)  # rândul GBP = sufixul: neschimbat
        assert gbp.currency == "GBP" and next(p for p in gbp.provenance if p.field == "currency").origin == "implicit"


def test_fx_for_keeps_the_old_default_and_follows_the_given_currency(tmp_path: Path) -> None:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    assert fx_for("ZZQU.UK", dm).base == "GBP"  # fără monedă dată: sufixul, ca înainte
    assert fx_for("ZZQU.UK", dm, currency=QuoteCurrency("USD")).base == "USD"
    assert fx_for("ZZQU.UK", dm, currency=QuoteCurrency("EUR")) is None


def test_the_price_now_label_follows_the_row_currency(tmp_path: Path, brokers_dir: Path) -> None:
    """Revizuirea M35: și „Preț acum” din formularul „Listă” / asistent folosește moneda rândului (nu „GBp”)."""
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    paths = services.AppPaths(data_dir=tmp_path / "data", brokers_dir=brokers_dir)
    params = dataclasses.replace(services.AnalysisParams(), broker="example")
    old = services.price_now(dm, "ZZQU.UK")
    new = services.price_now(dm, "ZZQU.UK", 1.0, lambda s: services.item_currency(s, "cfd", params, paths, {}))
    assert old.unit == "GBp" and new.unit == "USD" and new.price == old.price
