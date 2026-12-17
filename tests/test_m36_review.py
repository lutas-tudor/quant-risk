"""Misiunea 36 — constatările revizuirii adversariale a diff-urilor (agenți noi, fără context), reparate cu test roșu
întâi (tag-uri ``m36-rN``). Valori și simboluri inventate, date sintetice, fără rețea.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import broker
import repo_layout

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# r1 — D4: o dublură în import dădea KeyError în loc de mesajul „apare deja”
# --------------------------------------------------------------------------- #
def test_r1_duplicate_import_rows_do_not_crash_the_merge() -> None:
    base = [{"symbol": "EXEMPLU4.US", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0002"}]
    top = [{"symbol": "EXEMPLU4.US", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0009"},
           {"symbol": "exemplu4.us", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0008"}]
    rows, _ = broker.merge_instrument_rows(base, top)
    assert [r["swap_long_daily_pct"] for r in rows] == ["-0.0009", "-0.0008"]  # dublura rămâne, ca s-o prindă validarea


def test_r1_duplicate_import_rows_give_the_duplicate_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    example = repo_layout.public_doc("docs/examples/preset_example")
    adapters = tmp_path / "adapters"
    shutil.copytree(example, adapters / "exemplu" / broker.PRESET_DIRNAME, ignore=shutil.ignore_patterns("README.md"))
    monkeypatch.setattr(broker, "ADAPTERS_DIR", adapters)
    monkeypatch.delenv(broker.PRESET_ENV, raising=False)
    own = tmp_path / "brokers" / "exemplu"
    own.mkdir(parents=True)
    (own / "profile.toml").write_text(
        '[profile]\nname = "exemplu"\ndisplay_name = "EXEMPLU broker (invented example)"\naccount_currency = "EUR"\n'
        'valid_from = 2026-06-01\n', encoding="utf-8")
    cells = {"symbol": "EXEMPLU1.XX", "kind": "cfd", "currency": "EUR", "swap_long_daily_pct": "-0.0003"}
    line = ",".join(cells.get(c, "") for c in broker.INSTRUMENT_COLUMNS)
    (own / "instruments.csv").write_text(",".join(broker.INSTRUMENT_COLUMNS) + "\n" + line + "\n" + line + "\n",
                                         encoding="utf-8")
    with pytest.raises(broker.BrokerError, match="EXEMPLU1.XX"):
        broker.load_broker("exemplu", tmp_path / "brokers")


# --------------------------------------------------------------------------- #
# r2 — D2: splitul ratat când prețul s-a mișcat și el în aceeași zi; volumul zero; ultima bară; mesajul fără volum
# --------------------------------------------------------------------------- #
def _series(event: float, at: int = 300, volume_after: float = 2.0, zero_at: int | None = None, n: int = 500):  # type: ignore[no-untyped-def]
    import math

    import numpy as np
    import pandas as pd

    idx = pd.bdate_range("2024-01-02", periods=n)
    rng = np.random.default_rng(3)
    r = rng.normal(0, 0.01, n)
    close = 100 * np.exp(np.cumsum(r))
    close[at:] *= event / math.exp(r[at])
    vol = 1e6 * np.exp(rng.normal(0, 0.2, n))
    vol[at:] *= volume_after
    if zero_at is not None:
        vol[zero_at] = 0.0
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                         "Adj Close": close, "Volume": vol}, index=idx)


@pytest.mark.parametrize("event", [0.5 * 1.03, 0.5 * 0.97, 0.5 * 1.05, (1 / 3) * 1.03])
def test_r2_a_split_on_a_moving_day_is_found_when_volume_confirms(event: float) -> None:
    import data_quality

    k = 2.0 if event > 0.4 else 3.0
    found = data_quality.split_suspects(_series(event, volume_after=k), 5.0)
    assert len(found) == 1 and found[0][2] is not None


def test_r2_a_real_crash_on_a_moving_day_without_volume_shift_stays_unflagged() -> None:
    import data_quality

    assert not data_quality.split_suspects(_series(0.5 * 1.05, volume_after=1.0), 5.0)


def test_r2_one_zero_volume_bar_does_not_switch_to_price_only() -> None:
    import data_quality

    found = data_quality.split_suspects(_series(0.5 * 1.03, volume_after=2.0, zero_at=295), 5.0)
    assert len(found) == 1 and found[0][2] is not None


def test_r2_a_split_on_the_last_bar_with_a_partial_volume_is_found_on_price() -> None:
    import data_quality

    frame = _series(0.5, at=499, volume_after=0.3)
    found = data_quality.split_suspects(frame, 5.0)
    assert len(found) == 1 and found[0][2] is None  # volumul unei bare parțiale nu decide


def test_r2_the_message_says_when_the_volume_could_not_be_compared() -> None:
    import data_quality
    import i18n

    note = next(n for n in data_quality.quality_notices("TST.XX", _series(0.5, at=499, volume_after=0.3), 5.0)
                if n.startswith(str(i18n.t("alerts.match.data_split"))))
    assert str(i18n.t("data_quality.split_item_no_volume", date="X", factor="Y")).split("Y")[1].strip(")") in note


# --------------------------------------------------------------------------- #
# r3 — D5: celulele numerice (Excel) sunt numere, nu text de reinterpretat după zecimala declarată
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("decimal", [".", ","])
def test_r3_numeric_cells_are_read_as_numbers_whatever_the_declared_decimal(decimal: str) -> None:
    from brokers.importers import generic_csv

    assert generic_csv.to_number(0.0005, decimal) == 0.0005
    assert generic_csv.to_number(1000, decimal) == 1000.0
    assert generic_csv.to_number(float("nan"), decimal) is None


def test_r3_an_excel_file_with_comma_decimals_keeps_its_numeric_cells(tmp_path: Path) -> None:
    """Excel cu ``decimal = ","`` în mapare: celulele NUMERICE (0,0005 în Excel) nu se mai citesc ca text „0.0005”
    reinterpretat (înainte 5, după M36 e5 refuzat); celulele text „0,35%” urmează zecimala declarată."""
    import openpyxl

    from brokers.importers import generic_csv

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Ticker", "Spread"])
    ws.append(["EXEMPLU1.XX", 0.0005])
    ws.append(["EXEMPLU2.XX", "0,35%"])
    path = tmp_path / "x.xlsx"
    wb.save(path)
    mapping = generic_csv.ColumnMapping(
        source={"decimal": ","}, constants={"kind": "cfd"},
        columns=(generic_csv.ColumnRule("symbol", "Ticker"), generic_csv.ColumnRule("spread_floor_pct", "Spread")))
    rows, problems = generic_csv.convert(generic_csv.read_source(path, mapping), mapping)
    assert not problems, problems
    assert [float(r["spread_floor_pct"]) for r in rows] == [0.0005, 0.35]


# --------------------------------------------------------------------------- #
# r4 — K1 / K2: 0 dat explicit ≠ neconfigurat; swap 0 cunoscut; CFD fără costuri; CFD vs acțiuni; indicația; EN
# --------------------------------------------------------------------------- #
def test_r4_an_explicit_zero_financing_is_not_unknown() -> None:
    import instrument
    from instrument import InstrumentConfig

    for cfg in (InstrumentConfig("cfd", spread_pct=0.001, financing_annual_rate=0.0),
                InstrumentConfig("cfd", spread_pct=0.001, financing_daily_rate=-0.0)):
        assert not instrument.financing_unknown(cfg, None)
        assert "nu e configurată" not in str(instrument.financing_convention(cfg))
    unset = InstrumentConfig("cfd", spread_pct=0.001)
    assert instrument.financing_unknown(unset, None)
    assert "nu e configurată" in str(instrument.financing_convention(unset))


def test_r4_a_cfd_without_any_cost_does_not_call_the_close_out_a_cost() -> None:
    import instrument
    from instrument import InstrumentConfig

    lines = [str(x) for x in instrument.scope_lines(InstrumentConfig("cfd"))]
    assert "(CFD: închidere forțată)" not in lines[0] and "închider" not in lines[0]  # misiunea 37 (E5)
    assert any("Închiderea forțată" in x and "nu e un cost" in x for x in lines)


def test_r4_the_cfd_vs_shares_comparison_says_the_cfd_financing_is_missing() -> None:
    import dataclasses

    import i18n
    import shares_compare

    fields = {f.name for f in dataclasses.fields(shares_compare.SharesComparison)}
    assert "cfd_financing_unknown" in fields
    assert i18n.has("shares_compare.crossing_text.no_financing")


def test_r4_the_app_hint_names_the_settings_heading() -> None:
    import i18n

    heading = str(i18n.t("app.page_settings.costuri_per_tip")).strip("# ")
    with i18n.using_surface("app"):
        assert heading in str(i18n.hint("financing"))


def test_r4_the_english_expiry_sentence_fits_the_word_limit() -> None:
    import i18n
    import plain_summary as ps

    with i18n.using("en"):
        text = i18n.t("plain.breakeven_expiry", n="70", horizon=ps.horizon_words("1m"))
    assert ps.word_count(text) <= ps.MAX_WORDS, text


# --------------------------------------------------------------------------- #
# r5 — E9: moneda manuală și a sursei pe TOATE drumurile (aplicația, scanarea la prima rulare, brokerul, amprenta)
# --------------------------------------------------------------------------- #
class _GbpProvider:
    """Un ETF londonez cotat în lire (~40 GBP); ``source_currency`` = moneda raportată de sursă (sau nimic)."""

    name = "synthetic"

    def __init__(self, source_currency: str | None = None) -> None:
        self.source_currency = source_currency

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        import numpy as np
        import pandas as pd

        idx = pd.bdate_range(end="2026-10-30", periods=900)
        c = np.exp(np.cumsum(np.random.default_rng(5).normal(0, 0.01, 900))) * 40.0
        df = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Adj Close": c, "Volume": 1e5},
                          index=idx)
        if self.source_currency:
            df.attrs["source_currency"] = self.source_currency
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def _app(tmp_path: Path, source: str | None = None):  # type: ignore[no-untyped-def]
    import services
    from data_manager import DataManager, DataManagerConfig
    from store import Store

    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                              instrument_toml=tmp_path / "instrument.toml")
    manager = DataManager(DataManagerConfig(cache_dir=paths.cache_dir), [_GbpProvider(source)])
    return paths, manager, Store(paths.watchlist_db)


@pytest.mark.parametrize(("manual", "code", "minor"), [("GBP", "GBP", False), ("USD", "USD", False)])
def test_r5_the_app_analysis_uses_the_manual_currency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manual: str,
                                                      code: str, minor: bool) -> None:
    import services
    import simulation
    from instrument import InstrumentConfig
    from services import AnalysisParams

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    paths, manager, store = _app(tmp_path)
    p = float(manager.load("ZZGB.L").frame["Close"].iloc[-1])
    item = store.add_item("ZZGB.L", "etf", None, round(p * 1.15, 2), round(p * 0.93, 2), "", "now")
    services.save_quote_currency(paths.data_dir, "ZZGB.L", manual)
    params = AnalysisParams(n_paths=300, horizons="3m,1y", fx_rate=1.15 if manual == "GBP" else 0.9) \
        if hasattr(AnalysisParams, "fx_rate") else AnalysisParams(n_paths=300, horizons="3m,1y")
    a = services.analyze_item(store, item, manager, paths, params, InstrumentConfig("etf", spread_pct=0.001),
                              overrides={services.FX_RATE_KEY: 1.15})
    assert (a.result.currency.code, a.result.currency.minor_unit) == (code, minor)


def test_r5_the_first_scan_already_uses_the_source_currency(tmp_path: Path) -> None:
    import scan
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [_GbpProvider("GBP")])
    settings = scan.ScanSettings(horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, target_pct=0.15, stop_pct=0.07,
                                 instrument=InstrumentConfig("etf", spread_pct=0.001))
    item = scan.ScanItem("ZZGB.L", "ZZGB.L", "ZZGB.L", ("ZZGB.L",))
    first = scan.analyze_scan_item(item, dm, settings)
    second = scan.analyze_scan_item(item, dm, settings)
    assert first.currency == second.currency == "GBP"
    # aceeași unitate la prima rulare și la a doua (înainte: pence, apoi lire — alte note și alt rezultat net)
    assert first.notes == second.notes and first.net_median == second.net_median


def test_r5_the_header_is_unchanged_without_source_metadata_or_manual_value() -> None:
    import pipeline
    from currency import resolve_currency

    for symbol, row, data in (("ZZQU.UK", "USD", None), ("SAP.DE", None, "EUR"), ("VOD.L", "GBP", "GBp")):
        rc = resolve_currency(symbol, row, data)
        assert pipeline.currency_header(rc.quote, None, rc).text() == pipeline.currency_header(rc.quote, None).text()


def test_r5_the_header_credits_the_source_that_decided() -> None:
    import currency
    import pipeline
    from currency import resolve_currency

    rc = resolve_currency("ZZGB.UK", "GBP", "GBP")  # rândul dă moneda, metadatele unitatea (lire)
    assert str(currency.source_label("source")) in pipeline.currency_header(rc.quote, None, rc).text()
    rc = resolve_currency("ZZGB.UK", "GBP", None, manual="GBP")
    assert str(currency.source_label("manual")) in pipeline.currency_header(rc.quote, None, rc).text()


def test_r5_a_currency_change_marks_the_analysis_outdated(tmp_path: Path) -> None:
    from types import SimpleNamespace

    import services
    from services import AnalysisParams

    paths, manager, store = _app(tmp_path)
    item = store.add_item("ZZGB.L", "etf", None, 46.0, 37.0, "", "now")
    params = AnalysisParams()
    fp = services.analysis_fingerprint(item, params, None, None, None, None,
                                       currency=services.currency_stamp(item.symbol, paths))
    analysis = SimpleNamespace(fingerprint=fp)
    assert not services.analysis_outdated(analysis, item, params, None, {}, paths)  # type: ignore[arg-type]
    services.save_quote_currency(paths.data_dir, "ZZGB.L", "GBP")
    assert services.analysis_outdated(analysis, item, params, None, {}, paths)  # type: ignore[arg-type]


def test_r5_the_scan_report_top_gets_the_manual_currency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import inspect

    import scan

    src = inspect.getsource(scan)
    assert "quote_currency=" in src[src.index("for row in rows[: args.report_top]"):]


def test_r5_the_manual_value_is_found_under_any_symbol_form(tmp_path: Path) -> None:
    import currency
    import services

    services.save_quote_currency(tmp_path, "zzgb.uk", "GBP")
    for form in ("ZZGB.UK", "ZZGB.L", "zzgb.l"):
        assert currency.manual_currency(form, tmp_path) == "GBP", form
    (tmp_path / currency.SYMBOLS_FILE).write_text('[quote_currency]  # mine\n"aaa.l" = "GBp"\n"BBB.L" = 2026-01-01\n',
                                                  encoding="utf-8")
    assert currency.manual_currency("AAA.UK", tmp_path) == "GBp"  # cheie scrisă de mână, cu litere mici
    services.save_quote_currency(tmp_path, "CCC.L", "USD")  # antetul cu comentariu și o valoare-dată: fără eroare
    assert currency.manual_currency("CCC.L", tmp_path) == "USD" and currency.manual_currency("AAA.L", tmp_path) == "GBp"


def test_r5_the_broker_layer_follows_the_final_currency(tmp_path: Path) -> None:
    import datetime as dt

    from broker import load_broker, resolve_instrument_config

    example = load_broker("example", ROOT / "brokers")
    plain = resolve_instrument_config("ZZGB.L", example, kind="cfd", today=dt.date(2026, 11, 1))
    assert plain.currency == "GBP" and plain.row_currency is None  # sufixul nu e un „rând al brokerului”
    manual = resolve_instrument_config("ZZGB.L", example, kind="cfd", today=dt.date(2026, 11, 1), quote_currency="EUR")
    assert manual.currency == "EUR"
    assert any(f.field == "currency" and f.origin == "manual" for f in manual.provenance)


def test_r5_the_cli_hint_names_analyze_py() -> None:
    import i18n

    assert "analyze.py" in str(i18n.hint("quote_currency"))


# --------------------------------------------------------------------------- #
# r7 — a doua rundă de revizuire (workflow cu verificatori independenți)
# --------------------------------------------------------------------------- #
def test_r7_the_merge_stays_linear() -> None:
    import time

    rows = [{"symbol": f"S{i}.US", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0002"}
            for i in range(20_000)]
    started = time.perf_counter()
    merged, _ = broker.merge_instrument_rows(rows, [dict(r) for r in rows])
    assert len(merged) == 20_000 and time.perf_counter() - started < 3.0


def test_r7_the_split_check_stays_fast_on_long_series() -> None:
    import time

    import data_quality

    frame = _series(1.0, n=20_000)
    started = time.perf_counter()
    data_quality.split_suspects(frame, 100.0)
    assert time.perf_counter() - started < 0.5


def test_r7_the_no_cost_cfd_methodology_is_true_and_consistent() -> None:
    import instrument
    from instrument import InstrumentConfig

    for cfg in (InstrumentConfig("cfd"), InstrumentConfig("cfd", financing_annual_rate=0.0)):
        first = str(instrument.scope_lines(cfg)[0])
        assert "doar prin închiderea forțată" not in first and "nu conțin aceste costuri" in first  # r8: textul
        assert "comision" in first and "finanțare)" not in first  # nu mai spune că finanțarea „nu e configurată”
    stress = str(instrument.scope_lines(InstrumentConfig("cfd", spread_stress_pct=0.01))[0])
    assert "spread" in stress and "nu conțin aceste costuri" not in stress  # spread-ul de stres e un cost


def test_r7_the_cfd_vs_shares_comparison_shows_the_reservation(tmp_path: Path) -> None:
    import i18n
    import shares_compare
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from shares_compare import SharesVariant
    from sizing import TradeLevels

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [_GbpProvider()])
    p = float(dm.load("ZZGB.DE").frame["Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, seed=5)
    res = run_full_analysis("ZZGB.DE", dm, levels=TradeLevels(None, p * 1.15, p * 0.93), capital=10_000.0,
                            sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                            sensitivity=False, replay=False, instrument=InstrumentConfig("cfd", spread_pct=0.001),
                            shares_variant=SharesVariant(InstrumentConfig("shares"), "test", "fără costuri"))
    cmp = res.shares_comparison
    assert cmp is not None and cmp.cfd_financing_unknown
    text = " ".join(str(x) for x in shares_compare.comparison_lines(cmp))
    assert str(i18n.t("shares_compare.crossing_text.no_financing")) in text
    assert "rămâne mai ieftin oricât" not in text


def _stale_cache(tmp_path: Path, symbol: str):  # type: ignore[no-untyped-def]
    """Un cache de dinainte de M36 (fără monedă în metadate) și expirat: actualizarea adaugă moneda sursei."""
    import json

    from data_manager import DataManager, DataManagerConfig

    paths, _, store = _app(tmp_path)
    DataManager(DataManagerConfig(cache_dir=paths.cache_dir), [_GbpProvider()]).load(symbol)
    meta_path = paths.cache_dir / f"{symbol}__1d.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta.pop("currency", None)
    meta["fetched_at"] = "2020-01-01T00:00:00+00:00"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return paths, DataManager(DataManagerConfig(cache_dir=paths.cache_dir), [_GbpProvider("USD")]), store


def test_r7_an_expired_cache_without_currency_does_not_break_the_app_analysis(tmp_path: Path,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    import services
    import simulation
    from instrument import InstrumentConfig
    from services import AnalysisParams

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    paths, manager, store = _stale_cache(tmp_path, "ZZQU.L")
    p = float(_GbpProvider().fetch("ZZQU.L", None, None, "1d")["Close"].iloc[-1])
    item = store.add_item("ZZQU.L", "etf", None, round(p * 1.15, 2), round(p * 0.93, 2), "", "now")
    a = services.analyze_item(store, item, manager, paths, AnalysisParams(n_paths=300, horizons="3m,1y"),
                              InstrumentConfig("etf", spread_pct=0.001), overrides={services.FX_RATE_KEY: 0.9})
    assert a.result.currency.code == "USD"  # moneda sursei, aflată la actualizarea dinaintea cursului


def test_r7_a_failed_refresh_is_not_silently_replaced_by_the_old_cache(tmp_path: Path,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    import shutil

    import analyze

    csv = tmp_path / "csv"
    csv.mkdir()
    shutil.copy(ROOT / "samples" / "DEMO.DE.csv", csv / "DEMO.DE.csv")
    args = ["DEMO.DE", "--csv-dir", str(csv), "--cache-dir", str(tmp_path / "cache"), "--out-dir", str(tmp_path / "o"),
            "--no-journal", "--no-clipboard", "--fast", "--no-replay", "--no-sensitivity", "--target-pct", "0.1",
            "--stop-pct", "0.05"]
    assert analyze.main(args) == 0
    (csv / "DEMO.DE.csv").unlink()  # sursa nu mai are datele: re-descărcarea cerută eșuează
    assert analyze.main([*args, "--refresh"]) == 1
    assert "Eroare" in capsys.readouterr().err


def test_r7_the_real_shares_variant_follows_the_manual_currency() -> None:
    import datetime as dt

    from broker import load_broker
    from instrument import InstrumentConfig
    from shares_compare import shares_variant

    example = load_broker("example", ROOT / "brokers")
    cfd = InstrumentConfig("cfd", spread_pct=0.002)
    v = shares_variant("ZZGB.L", cfd, None, example, today=dt.date(2026, 11, 1), quote_currency="EUR")
    assert v is not None and v.resolved is not None and v.resolved.currency == "EUR"
    assert not v.config.fx_fee_pct  # o linie în EUR, fără taxa de conversie


def test_r7_the_fingerprint_is_taken_before_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import services
    import simulation
    from instrument import InstrumentConfig
    from services import AnalysisParams

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    paths, manager, store = _app(tmp_path)
    p = float(manager.load("ZZGB.L").frame["Close"].iloc[-1])
    item = store.add_item("ZZGB.L", "etf", None, round(p * 1.15, 2), round(p * 0.93, 2), "", "now")
    real = services.run_full_analysis

    def during(*a, **k):  # type: ignore[no-untyped-def]
        out = real(*a, **k)
        services.save_quote_currency(paths.data_dir, "ZZGB.L", "GBP")  # schimbată cât rula analiza
        return out

    monkeypatch.setattr(services, "run_full_analysis", during)
    params = AnalysisParams(n_paths=300, horizons="3m,1y")
    a = services.analyze_item(store, item, manager, paths, params, InstrumentConfig("etf", spread_pct=0.001),
                              overrides={services.FX_RATE_KEY: 1.15})
    assert services.analysis_outdated(a, item, params, None, {"etf": InstrumentConfig("etf", spread_pct=0.001)},
                                      paths)


def test_r7_the_header_credits_the_row_when_the_metadata_only_agree() -> None:
    import currency
    from currency import resolve_currency

    assert currency.decided_by(resolve_currency("ZZQU.UK", "USD", "USD")) is None  # rândul a decis
    assert currency.decided_by(resolve_currency("ZZGB.UK", "GBP", "GBP")) == "source"  # metadatele: unitatea
    assert currency.decided_by(resolve_currency("ZZQU.L", None, "USD")) == "source"


def test_r7_the_public_doctor_message_has_no_recipient(monkeypatch: pytest.MonkeyPatch) -> None:
    import i18n

    monkeypatch.setattr(i18n, "_edition", "public")
    for lang in ("ro", "en"):
        text = str(i18n.tr(lang, "installer.doctor.am_scris_langa", doctor_file="doctor.txt")).lower()
        assert "persoan" not in text and "person who" not in text, lang


# --------------------------------------------------------------------------- #
# r8 — revizuirea r7 (a treia rundă)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r8_the_no_cost_cfd_line_names_the_zeros_and_does_not_reclassify_the_close_out(lang: str) -> None:
    import i18n
    import instrument
    from instrument import InstrumentConfig

    zero = {"ro": "0 în calcul", "en": "0 in the calculation"}[lang]
    with i18n.using(lang):
        for cfg in (InstrumentConfig("cfd"),
                    InstrumentConfig("cfd", spread_pct=0.0, commission_pct=0.0, financing_annual_rate=0.0)):
            line = str(instrument.scope_lines(cfg)[0])
            # linia costurilor spune ce e 0; închiderea forțată e pe linia ei, „nu e un cost” (misiunea 37, E5)
            assert "nu e un cost" not in line and "not a cost" not in line, line
            assert zero in line, line  # spune ce e 0 (și un 0 dat explicit), nu „niciun cost”


def test_r8_a_cfd_with_dividend_withholding_is_not_called_cost_free(tmp_path: Path) -> None:
    import datetime as dt
    import shutil

    from broker import load_broker, resolve_instrument_config
    from data_manager import CsvProvider, DataManager, DataManagerConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    csv = tmp_path / "csv"
    csv.mkdir()
    shutil.copy(ROOT / "samples" / "DEMO.DE.csv", csv / "SAP.DE.csv")
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [CsvProvider(csv)])
    p = float(dm.load("SAP.DE").frame["Close"].iloc[-1])
    res = resolve_instrument_config("SAP.DE", load_broker("example", ROOT / "brokers"),
                                    {"spread_pct": 0.0, "financing_annual_rate": 0.0}, kind="cfd",
                                    today=dt.date(2026, 2, 1))
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, seed=5)
    r = run_full_analysis("SAP.DE", dm, levels=TradeLevels(None, p * 1.15, p * 0.93), capital=10_000.0,
                          sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                          sensitivity=False, replay=False, instrument=res.config, cost_sources=res,
                          dividend_yield_pct=0.03)
    assert r.execution is not None and r.execution.plan.dividend_tax_rate > 0  # reținerea intră în P&L
    for text in (Path(r.html_path).read_text(encoding="utf-8"), Path(r.prompt_path).read_text(encoding="utf-8")):
        assert "nete sunt fără costuri" not in text and "Niciun cost al CFD" not in text


def _stale_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, symbol: str):  # type: ignore[no-untyped-def]
    import analyze
    import simulation

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    paths, manager, _ = _stale_cache(tmp_path, symbol)
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    p = float(_GbpProvider().fetch(symbol, None, None, "1d")["Close"].iloc[-1])
    base = [symbol, "--target", f"{p * 1.15:.4f}", "--stop", f"{p * 0.93:.4f}", "--capital", "10000",
            "--paths", "300", "--horizons", "3m,1y", "--focus", "1y", "--no-replay", "--no-sensitivity",
            "--no-journal", "--no-clipboard", "--out-dir", str(tmp_path / "o"), "--cache-dir", str(paths.cache_dir)]
    return analyze, base, manager


def test_r8_the_cli_learns_the_source_currency_from_an_expired_cache(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    analyze, base, _ = _stale_cli(tmp_path, monkeypatch, "ZZQU.L")
    args = analyze.build_parser().parse_args([*base, "--instrument", "etf", "--spread-pct", "0.001",
                                              "--fx-rate", "0.9"])
    result = analyze.run(args, out=lambda *a, **k: None)
    assert result.currency.code == "USD"  # moneda sursei, aflată la actualizarea dinaintea cursului


def test_r8_the_scan_learns_the_source_currency_from_an_expired_cache(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    import scan
    import simulation
    from instrument import InstrumentConfig

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    _paths, manager, _ = _stale_cache(tmp_path, "ZZQU.L")
    settings = scan.ScanSettings(horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, target_pct=0.15, stop_pct=0.07,
                                 instrument=InstrumentConfig("etf", spread_pct=0.001))
    row = scan.analyze_scan_item(scan.ScanItem("ZZQU.L", "ZZQU.L", "ZZQU.L", ("ZZQU.L",)), manager, settings)
    assert row.currency == "USD"


def test_r8_the_app_shares_variant_follows_the_manual_currency(tmp_path: Path) -> None:
    import dataclasses

    import services
    from instrument import InstrumentConfig
    from services import AnalysisParams

    paths, _, store = _app(tmp_path)
    paths = dataclasses.replace(paths, brokers_dir=ROOT / "brokers")
    services.save_quote_currency(paths.data_dir, "ZZGB.L", "EUR")
    item = store.add_item("ZZGB.L", "cfd", None, 46.0, 37.0, "", "now")
    params = AnalysisParams(broker="example", compare_shares=True)
    v = services.shares_variant_for(item, InstrumentConfig("cfd", spread_pct=0.002), None, params, paths)
    assert v is not None and v.resolved is not None and v.resolved.currency == "EUR"


def test_r8_the_cli_shares_variant_follows_the_manual_currency(tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    analyze, base, _ = _stale_cli(tmp_path, monkeypatch, "ZZGB.L")
    seen: list = []
    real = analyze.shares_variant

    def spy(*a, **k):  # type: ignore[no-untyped-def]
        out = real(*a, **k)
        seen.append(out)
        return out

    monkeypatch.setattr(analyze, "shares_variant", spy)
    args = analyze.build_parser().parse_args([*base, "--instrument", "cfd", "--spread-pct", "0.002",
                                              "--broker", "example", "--brokers-dir", str(ROOT / "brokers"),
                                              "--quote-currency", "EUR", "--compare-shares"])
    analyze.run(args, out=lambda *a, **k: None)
    assert seen and seen[0] is not None and seen[0].resolved is not None and seen[0].resolved.currency == "EUR"
