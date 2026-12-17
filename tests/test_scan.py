"""Teste pentru scan.py (fără rețea: provider fals, ca în test_pipeline.py)."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import scan
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from pipeline import compute_core, relative_levels, report_stem
from scan import (
    ScanSettings,
    SymbolInput,
    SymbolMappingError,
    from_tradingview,
    prepare_symbols,
    read_symbols_csv,
    resolve_item,
    scan_symbols,
    sort_rows,
    tradingview_candidates,
)
from sizing import TradeLevels


class FakeProvider:
    """Prețuri sintetice deterministe per simbol; ``SHORT`` are istoric scurt, ``BAD*`` nu există."""

    name = "fake"

    def fetch(self, symbol, start, end, interval):
        if symbol.upper().startswith("BAD") or symbol.endswith("=X"):  # fără cursuri valutare (misiunea 5: rânduri .US
            raise SymbolNotFoundError(f"{symbol} nu există")             # fără curs → avertismentul de monedă)
        seed = sum(map(ord, symbol))
        rng = np.random.default_rng(seed)
        n = 40 if symbol.upper() == "SHORT" else 1400
        crypto = symbol.upper().endswith("-USD")
        idx = pd.date_range("2021-01-01", periods=n, freq="D") if crypto else pd.bdate_range("2020-01-01", periods=n)
        vol = 0.008 + (seed % 7) * 0.004  # volatilități diferite → clasare netrivială
        close = 100 * np.exp(np.cumsum(rng.standard_t(5, n) * vol))
        df = pd.DataFrame(
            {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Adj Close": close,
             "Volume": 1_000.0},
            index=idx,
        )
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


FAST = ScanSettings(n_paths=300)


@pytest.fixture()
def patched_manager(manager: DataManager, monkeypatch: pytest.MonkeyPatch) -> DataManager:
    """CLI-ul construiește singur DataManager-ul; îl înlocuim cu cel fals (fără rețea)."""
    monkeypatch.setattr(scan, "build_data_manager", lambda *a, **k: manager)
    return manager


# ------------------------- conversie TradingView ----------------------------- #
@pytest.mark.parametrize(
    ("tv", "expected"),
    [
        ("NASDAQ:AAPL", "AAPL"),
        ("NYSE:KO", "KO"),
        ("AMEX:SPY", "SPY"),
        ("NYSE:BRK.B", "BRK-B"),
        ("XETR:SAP", "SAP.DE"),
        ("LSE:VOD", "VOD.L"),
        ("EURONEXT:MC", "MC.PA"),
        ("Euronext Paris:OR", "OR.PA"),
        ("EURONEXT AMSTERDAM:ASML", "ASML.AS"),
        ("MIL:ENI", "ENI.MI"),
        ("BME:SAN", "SAN.MC"),
        ("SIX:NESN", "NESN.SW"),
        ("GPW:PKN", "PKN.WA"),
        ("BINANCE:BTCUSDT", "BTC-USD"),
        ("COINBASE:ETHUSD", "ETH-USD"),
        (" nasdaq:msft ", "MSFT"),
        ("AAPL.US", "AAPL.US"),
        ("BTC-USD", "BTC-USD"),
        ("^GSPC", "^GSPC"),
    ],
)
def test_from_tradingview(tv: str, expected: str) -> None:
    assert from_tradingview(tv) == expected


@pytest.mark.parametrize(
    "bad", ["", "   ", "TSX:RY", "BINANCE:BTCEUR", "BINANCE:BTCUSDT.P", "BINANCE:USDT", "NASDAQ:", ":AAPL", "NYSE:A B"]
)
def test_from_tradingview_refuses_instead_of_guessing(bad: str) -> None:
    with pytest.raises(SymbolMappingError):
        from_tradingview(bad)


def test_prepare_symbols_dedups_keeps_order_and_limits() -> None:
    items, skipped = prepare_symbols(
        ["NASDAQ:AAPL", "AAPL.US", "XETR:SAP", "TSX:RY", "SAP.DE", "BINANCE:BTCUSDT", "KO.US", "NYSE:PEP"],
        max_symbols=3,
    )
    assert [i.symbol for i in items] == ["AAPL", "SAP.DE", "BTC-USD"]
    reasons = {s.symbol: s.reason for s in skipped}
    assert "bursă necunoscută" in reasons["TSX:RY"]
    assert "--max-symbols" in reasons["KO.US"] and "--max-symbols" in reasons["NYSE:PEP"]


def test_read_symbols_csv_case_insensitive_column(tmp_path: Path) -> None:
    path = tmp_path / "tv.csv"
    path.write_text("Ticker,SYMBOL ,Description\nx,NASDAQ:AAPL,Apple\ny,,gol\nz,XETR:SAP,SAP\n", encoding="utf-8-sig")
    assert [e.symbol for e in read_symbols_csv(path)] == ["NASDAQ:AAPL", "XETR:SAP"]
    assert all(e.target is None and e.stop is None for e in read_symbols_csv(path))
    (tmp_path / "bad.csv").write_text("Ticker\nAAPL\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Symbol"):
        read_symbols_csv(tmp_path / "bad.csv")


def test_crypto_periods_only_from_usd_suffix() -> None:
    assert FAST.periods_for("BTC-USD") == 365
    assert FAST.periods_for("AAPL") == 252 and FAST.periods_for("BTCUSDT") == 252
    assert ScanSettings(periods_per_year=300).periods_for("BTC-USD") == 300
    with pytest.raises(ValueError, match="focus"):
        ScanSettings(focus="2y")
    with pytest.raises(ValueError):
        ScanSettings(models=("nope",))


# --------------------------------- calcul ------------------------------------ #
def test_scan_continues_after_failures_and_marks_reasons(manager: DataManager) -> None:
    items, _ = prepare_symbols(["AAA.US", "BAD.US", "SHORT", "COIN-USD"])
    rows, skipped = scan_symbols(items, manager, FAST)
    assert [r.symbol for r in rows] == ["AAA.US", "COIN-USD"]
    reasons = {s.symbol: s.reason for s in skipped}
    assert set(reasons) == {"BAD.US", "SHORT"} and "nu există" in reasons["BAD.US"]
    r = rows[0]
    assert r.p5 < r.median < r.p95 and r.cvar <= r.p5 and r.mdd_p5 < 0 and r.mdd_window <= 0
    assert 0 <= r.prob_loss <= 1 and r.p5_model_spread >= 0 and set(r.models) == {"gbm", "bootstrap", "garch"}


def test_skipped_model_is_marked_in_row(manager: DataManager) -> None:
    """GARCH cere >= 250 randamente; cu 0.5 ani de calibrare e sărit, dar rândul rămâne (marcat)."""
    items, _ = prepare_symbols(["AAA.US"])
    rows, skipped = scan_symbols(items, manager, ScanSettings(n_paths=300, calibration_years=0.5))
    assert not skipped and "garch" in rows[0].skipped_models and "garch" not in rows[0].models
    html = scan.build_scan_html(rows, [], FAST)
    assert "modele sărite: GJR-GARCH(1,1)-t" in html


def test_workers_give_same_result_as_sequential(manager: DataManager) -> None:
    items, _ = prepare_symbols(["AAA.US", "BBB.US", "CCC.DE", "BAD.US"])
    seq, s1 = scan_symbols(items, manager, FAST)
    par, s2 = scan_symbols(items, manager, FAST, workers=3)
    assert [(r.symbol, r.p5, r.prob_loss) for r in seq] == [(r.symbol, r.p5, r.prob_loss) for r in par]
    assert [s.symbol for s in s1] == [s.symbol for s in s2] == ["BAD.US"]


def test_sort_rows(manager: DataManager) -> None:
    items, _ = prepare_symbols(["AAA.US", "BBB.US", "CCC.DE", "DDD.US"])
    rows, _ = scan_symbols(items, manager, FAST)
    rows[1].median_to_abs_p5 = float("nan")
    by_loss = sort_rows(rows)
    assert [r.prob_loss for r in by_loss] == sorted(r.prob_loss for r in rows)
    desc = sort_rows(rows, "cvar", descending=True)
    assert [r.cvar for r in desc] == sorted((r.cvar for r in rows), reverse=True)
    ratio = sort_rows(rows, "ratio")
    assert np.isnan(ratio[-1].median_to_abs_p5)  # NaN la final, în ambele direcții
    assert np.isnan(sort_rows(rows, "ratio", descending=True)[-1].median_to_abs_p5)
    assert [r.symbol for r in sort_rows(rows, "symbol")] == ["AAA.US", "BBB.US", "CCC.DE", "DDD.US"]
    with pytest.raises(ValueError):
        sort_rows(rows, "nope")


# ---------------------------- CLI + fișiere ---------------------------------- #
def _args(tmp_path: Path, *extra: str) -> list[str]:
    return ["--out-dir", str(tmp_path / "out"), "--cache-dir", str(tmp_path / "cache"), "--paths", "300", *extra]


def test_cli_csv_with_invalid_symbol_writes_csv_and_html(
    tmp_path: Path, patched_manager: DataManager, capsys: pytest.CaptureFixture[str]
) -> None:
    tv = tmp_path / "lista.csv"
    tv.write_text(
        "Symbol,Description\nNASDAQ:AAA,a\nTSX:RY,canadian\nNASDAQ:BAD,lipsă\nXETR:CCC,c\nNASDAQ:AAA,dublură\n",
        encoding="utf-8",
    )
    assert scan.main([str(tv), "--symbols", "COIN-USD", *_args(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "[1/4] AAA: ok" in out and "BAD: sărit" in out

    csv_path = next((tmp_path / "out").glob("scan_*.csv"))
    df = pd.read_csv(csv_path, encoding="utf-8-sig")
    assert list(df.columns) == list(scan.CSV_COLUMNS)
    ok = df[df.status == "ok"]
    assert ok["symbol"].tolist() == sorted(ok["symbol"], key=lambda s: ok.set_index("symbol").loc[s, "prob_loss"])
    assert ok["rank"].tolist() == [1, 2, 3] and ok["prob_loss"].is_monotonic_increasing
    assert ((ok.p5 < 0) & (ok.cvar < 0) & (ok.prob_loss.between(0, 1))).all()  # fracții, CVaR negativ
    assert set(df[df.status == "sarit"].symbol) == {"TSX:RY", "BAD"}

    html = csv_path.with_suffix(".html").read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html and "<link" not in html and "src=" not in html
    assert html.startswith("<!doctype html>") and "<script>" in html and 'aria-sort="ascending"' in html
    assert "<h2>Sărite</h2>" in html and "TSX:RY" in html and "nu o recomandare de investiții" in html
    assert html.index("<h2>Sărite</h2>") > html.index("</table>")


@pytest.mark.slow
def test_cli_report_top_links_individual_reports(tmp_path: Path, patched_manager: DataManager) -> None:
    assert scan.main(["--symbols", "AAA.US,BBB.US,CCC.DE", "--report-top", "1", "--sort", "vol", *_args(tmp_path)]) == 0
    out_dir = tmp_path / "out"
    reports = [p for p in out_dir.glob("*.html") if not p.name.startswith("scan_")]
    assert len(reports) == 1
    html = next(out_dir.glob("scan_*.html")).read_text(encoding="utf-8")
    assert f'<a href="{reports[0].name}">' in html
    df = pd.read_csv(next(out_dir.glob("scan_*.csv")), encoding="utf-8-sig")
    assert df.loc[0, "report"] == reports[0].name and df["vol_annual"].is_monotonic_increasing


def test_existing_individual_report_is_linked(tmp_path: Path, patched_manager: DataManager) -> None:
    items, _ = prepare_symbols(["AAA.US"])
    rows, _ = scan_symbols(items, patched_manager, FAST)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / f"{report_stem('AAA.US', rows[0].as_of)}.html").write_text("x", encoding="utf-8")
    scan.attach_reports(rows, out_dir)
    assert rows[0].report == f"{report_stem('AAA.US', rows[0].as_of)}.html"


def test_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert scan.main(_args(tmp_path)) == 2
    assert "--symbols" in capsys.readouterr().err
    assert scan.main(["--symbols", "AAA", "--focus", "2y", *_args(tmp_path)]) == 2
    assert scan.main(["--symbols", "AAA", "--models", "nope", *_args(tmp_path)]) == 2


def test_cli_all_skipped_returns_1_and_still_writes(tmp_path: Path, patched_manager: DataManager) -> None:
    assert scan.main(["--symbols", "BAD.US,TSX:RY", *_args(tmp_path)]) == 1
    html = next((tmp_path / "out").glob("scan_*.html")).read_text(encoding="utf-8")
    assert "Niciun simbol" in html and "BAD.US" in html


def test_cli_survives_non_utf8_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    with pytest.raises(SystemExit):
        scan.main(["--help"])
    sys.stdout.flush()
    assert "re-descărcarea datelor" in raw.getvalue().decode("utf-8")


# ------------------------- niveluri țintă / stop ----------------------------- #
LEVELS = ScanSettings(n_paths=300, target_pct=0.25, stop_pct=0.10)


def test_relative_levels() -> None:
    lv = relative_levels(200.0, 0.25, 0.10)
    assert lv.target == pytest.approx(250) and lv.stop == pytest.approx(180) and lv.entry is None
    assert relative_levels(200.0, None, 0.1).target is None
    for bad in ((0.0, None), (-0.1, None), (None, 1.0), (None, 0.0)):
        with pytest.raises(ValueError):
            relative_levels(100.0, *bad)
    with pytest.raises(ValueError):
        ScanSettings(stop_pct=1.5)


def test_pct_levels_add_probabilities_matching_direct_simulation(manager: DataManager) -> None:
    items, _ = prepare_symbols(["AAA.US"])
    (row,), _ = scan_symbols(items, manager, LEVELS)
    assert row.target_level == pytest.approx(row.price * 1.25) and row.stop_level == pytest.approx(row.price * 0.9)
    assert 0 < row.prob_target_first <= row.prob_target <= 1 and 0 < row.prob_stop <= 1
    # aceleași cifre ca o simulare directă cu nivelurile absolute (aceeași sămânță)
    sim_cfg, risk_cfg = LEVELS.configs_for("AAA")
    core = compute_core("AAA.US", manager, levels=TradeLevels(target=row.target_level, stop=row.stop_level),
                        sim_config=sim_cfg, risk_config=risk_cfg)
    direct = np.median([m.horizons["1y"].prob_target_first for m in core.simulation.models.values()])
    assert row.prob_target_first == pytest.approx(direct)


def test_csv_levels_take_priority_per_row(tmp_path: Path, manager: DataManager) -> None:
    path = tmp_path / "tv.csv"
    path.write_text('symbol,TARGET,stop\nNASDAQ:AAA,"1000,5",\nNASDAQ:BBB,,\nNASDAQ:CCC,abc,1\nNASDAQ:DDD,1,2\n',
                    encoding="utf-8")
    entries = read_symbols_csv(path)
    assert entries[0] == SymbolInput("NASDAQ:AAA", 1000.5, None)
    assert entries[2].level_error and "Target" in entries[2].level_error
    items, skipped = prepare_symbols(entries)
    assert [i.symbol for i in items] == ["AAA", "BBB", "DDD"] and skipped[0].symbol == "NASDAQ:CCC"
    rows, failed = scan_symbols(items, manager, LEVELS)
    by = {r.symbol: r for r in rows}
    assert by["AAA"].target_level == 1000.5 and by["AAA"].stop_level == pytest.approx(by["AAA"].price * 0.9)
    assert by["BBB"].target_level == pytest.approx(by["BBB"].price * 1.25)
    assert [s.symbol for s in failed] == ["DDD"] and "stop" in failed[0].reason  # stop 2 >= țintă 1


def test_csv_level_columns_empty_means_no_levels(tmp_path: Path, manager: DataManager) -> None:
    path = tmp_path / "tv.csv"
    path.write_text("Symbol,Target,Stop\nNASDAQ:AAA,,\n", encoding="utf-8")
    items, _ = prepare_symbols(read_symbols_csv(path))
    (row,), _ = scan_symbols(items, manager, FAST)
    assert not row.has_levels and row.prob_target is None  # fără niveluri = comportamentul vechi


def test_sort_target_first_descending_by_default(manager: DataManager) -> None:
    items, _ = prepare_symbols(["AAA.US", "BBB.US", "CCC.DE", "DDD.US"])
    rows, _ = scan_symbols(items, manager, LEVELS)
    vals = [r.prob_target_first for r in sort_rows(rows, "target_first")]
    assert vals == sorted(vals, reverse=True)
    asc = [r.prob_target_first for r in sort_rows(rows, "target_first", descending=False)]
    assert asc == sorted(asc)
    assert [r.prob_loss for r in sort_rows(rows)] == sorted(r.prob_loss for r in rows)  # implicit neschimbat


@pytest.mark.slow
def test_cli_levels_columns_and_sort(tmp_path: Path, patched_manager: DataManager) -> None:
    argv = ["--symbols", "AAA.US,BBB.US,CCC.DE", "--target-pct", "0.25", "--stop-pct", "0.10", "--sort", "target_first",
            "--report-top", "1", *_args(tmp_path)]
    assert scan.main(argv) == 0
    out_dir = tmp_path / "out"
    df = pd.read_csv(next(out_dir.glob("scan_*.csv")), encoding="utf-8-sig")
    assert list(df.columns) == list(scan.CSV_COLUMNS) + list(scan.LEVEL_CSV_COLUMNS) + list(scan.EV_CSV_COLUMNS)
    assert df["prob_target_first"].is_monotonic_decreasing
    assert df["ev_net_r"].between(-1.5, 1.5).all() and sorted(df["currency"]) == ["EUR", "USD", "USD"]
    assert (df["target_level"] / df["price"]).round(6).eq(1.25).all()
    html = next(out_dir.glob("scan_*.html")).read_text(encoding="utf-8")
    assert "țintă +25%" in html and "stop −10%" in html
    assert '<th aria-sort="descending">Țintă înainte de stop 1y</th>' in html
    assert "EV net (R) 1y" in html and "<b>Monedă:</b> USD:" in html  # .US → USD: avertismentul de curs valutar
    report = next(p for p in out_dir.glob("*.html") if not p.name.startswith("scan_"))
    assert "P(țintă)" in report.read_text(encoding="utf-8")  # raportul individual primește aceleași niveluri


def test_cli_without_levels_unchanged_and_level_sort_needs_levels(
    tmp_path: Path, patched_manager: DataManager, capsys: pytest.CaptureFixture[str]
) -> None:
    assert scan.main(["--symbols", "AAA.US", *_args(tmp_path)]) == 0
    html = next((tmp_path / "out").glob("scan_*.html")).read_text(encoding="utf-8")
    assert "P(țintă)" not in html and "Niveluri:" not in html
    df = pd.read_csv(next((tmp_path / "out").glob("scan_*.csv")), encoding="utf-8-sig")
    assert list(df.columns) == list(scan.CSV_COLUMNS)
    capsys.readouterr()
    assert scan.main(["--symbols", "AAA.US", "--sort", "target_first", *_args(tmp_path)]) == 2
    assert "cere niveluri" in capsys.readouterr().err


# ----------------------- rezolvare EURONEXT (.PA/.AS/.BR) -------------------- #
class EuronextProvider:
    """XYZ: ``.PA`` lipsește, ``.AS`` are istoric scurt, ``.BR`` e bun; NONE nu are istoric suficient nicăieri."""

    name = "euronext-fake"
    BARS = {"XYZ.PA": None, "XYZ.AS": 30, "XYZ.BR": 1400, "OK.PA": 1400, "NONE.PA": None, "NONE.AS": None, "NONE.BR": 10}

    def __init__(self) -> None:
        self.calls: list[str] = []

    def fetch(self, symbol, start, end, interval):
        self.calls.append(symbol)
        n = self.BARS.get(symbol)
        if n is None:
            raise SymbolNotFoundError(f"{symbol} nu există")
        idx = pd.bdate_range("2020-01-01", periods=n)
        close = 50 * np.exp(np.cumsum(np.random.default_rng(n).standard_t(5, n) * 0.015))
        df = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                           "Volume": 1.0}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def euronext(tmp_path: Path) -> tuple[DataManager, EuronextProvider]:
    provider = EuronextProvider()
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [provider]), provider


def test_euronext_candidates() -> None:
    assert tradingview_candidates("EURONEXT:MC") == ("MC.PA", "MC.AS", "MC.BR")
    assert from_tradingview("EURONEXT:MC") == "MC.PA"
    assert tradingview_candidates("Euronext Paris:OR") == ("OR.PA",)
    assert tradingview_candidates("EURONEXT AMSTERDAM:ASML") == ("ASML.AS",)
    assert tradingview_candidates("Euronext Brussels:ABI") == ("ABI.BR",)
    assert tradingview_candidates("NASDAQ:AAPL") == ("AAPL",)


def test_euronext_falls_back_to_first_market_with_enough_history(euronext) -> None:
    manager, provider = euronext
    (item,), _ = prepare_symbols(["EURONEXT:XYZ"])
    resolved, note = resolve_item(item, manager, min_obs=60)
    assert resolved.symbol == "XYZ.BR" and provider.calls[:3] == ["XYZ.PA", "XYZ.AS", "XYZ.BR"]
    assert note.startswith("Euronext → XYZ.BR")
    assert "XYZ.PA: inexistent" in note and "XYZ.AS: doar 29 de randamente (< 60)" in note
    # cu prag mai mic, .AS (29 randamente) e suficient
    assert resolve_item(item, manager, min_obs=20)[0].symbol == "XYZ.AS"


def test_euronext_first_candidate_ok_tries_nothing_else(euronext) -> None:
    manager, provider = euronext
    (item,), _ = prepare_symbols(["EURONEXT:OK"])
    resolved, note = resolve_item(item, manager)
    assert resolved.symbol == "OK.PA" and note == "Euronext → OK.PA" and provider.calls == ["OK.PA"]


def test_euronext_scan_notes_choice_and_skips_when_nothing_works(euronext, tmp_path: Path) -> None:
    manager, _ = euronext
    items, _ = prepare_symbols(["EURONEXT:XYZ", "EURONEXT:NONE", "XYZ.BR"])
    rows, skipped = scan_symbols(items, manager, FAST)
    assert [r.symbol for r in rows] == ["XYZ.BR"] and rows[0].original == "EURONEXT:XYZ"
    assert rows[0].notes[0].startswith("Euronext → XYZ.BR")
    reasons = {s.symbol: s.reason for s in skipped}
    assert "nicio piață Euronext" in reasons["EURONEXT:NONE"] and "NONE.BR: doar 9 randamente" in reasons["EURONEXT:NONE"]
    assert "dublură după rezolvare" in reasons["XYZ.BR"]  # XYZ.BR direct = aceeași piață ca EURONEXT:XYZ

    path = tmp_path / "scan.csv"
    scan.write_csv(rows, skipped, path)
    df = pd.read_csv(path, encoding="utf-8-sig")
    ok = df[df.status == "ok"].iloc[0]
    assert ok["symbol"] == "XYZ.BR" and ok["original"] == "EURONEXT:XYZ" and "Euronext → XYZ.BR" in ok["notes"]
    html = scan.build_scan_html(rows, skipped, FAST)
    assert "Euronext → XYZ.BR" in html and "EURONEXT:NONE" in html
