"""Spread-ul din cotațiile văzute în platformă (``--bid/--ask``, ``--shares-bid/--shares-ask`` și câmpurile din
„Analiză”; misiunea 3, etapa 4): o cotație inventată (Sell 206,12 / Buy 206,71 → 0,286%), validările, precedența
față de ``--spread-pct``, intrarea = prețul mediu, echivalența cu spread-ul dat în procente și proveniența."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
from data_manager import DataManager, DataManagerConfig
from quotes import FROM_QUOTE, SPREAD_TOLERANCE, Quote, make_quote, spread_from_quote
from i18n import format_value as fv  # formatul afișat (limba română în teste)

BROKERS = Path(__file__).resolve().parents[1] / "brokers"


# --------------------------------------------------------------------------- #
# Calculul și validările
# --------------------------------------------------------------------------- #
def test_quote_example() -> None:
    q = make_quote(206.12, 206.71)
    assert q is not None and q.mid == pytest.approx(206.415)
    assert q.spread_pct == pytest.approx(0.59 / 206.415) and round(q.spread_pct * 100, 3) == 0.286
    assert q.describe() == "bid 206,12 / ask 206,71: 0,286% din prețul mediu 206,415"
    assert q.origin("linia de comandă") == f"{FROM_QUOTE} 206,12 / 206,71, linia de comandă"


@pytest.mark.parametrize("bid, ask, message", [
    (206.12, None, "lipsește --ask"), (None, 206.71, "lipsește --bid"), (206.71, 206.12, "ask > bid > 0"),
    (207.0, 207.0, "ask > bid > 0"), (0.0, 1.0, "ask > bid > 0"), (-1.0, 1.0, "ask > bid > 0"),
    (float("nan"), 1.0, "ask > bid > 0"),
])
def test_invalid_quotes(bid: float | None, ask: float | None, message: str) -> None:
    with pytest.raises(ValueError, match=message.replace("+", "\\+")):
        make_quote(bid, ask)
    assert make_quote(None, None) is None


def test_quote_wins_and_warns_only_beyond_ten_percent() -> None:
    q = Quote(206.12, 206.71)
    assert spread_from_quote(q, None, "--spread-pct") == (q.spread_pct, None)
    assert spread_from_quote(q, 0.003, "--spread-pct") == (q.spread_pct, None)  # 4,96% peste cotație: fără avertisment
    spread, warning = spread_from_quote(q, 0.002, "--spread-pct")
    assert spread == q.spread_pct and "--spread-pct 0,2% diferă cu peste 10%" in warning and "bid/ask" in warning
    assert spread_from_quote(q, q.spread_pct * (1 + SPREAD_TOLERANCE * 0.99), "x")[1] is None


# --------------------------------------------------------------------------- #
# Linia de comandă
# --------------------------------------------------------------------------- #
class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2019-01-01", periods=1500)
        close = 120 * np.exp(np.cumsum(np.random.default_rng(3).normal(0.0002, 0.012, len(idx))))
        return pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


@pytest.fixture()
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DataManager:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: dm)
    return dm


def run(tmp_path: Path, *extra: str):  # type: ignore[no-untyped-def]
    p = float(Provider().fetch("SAP.DE", None, None, "1d")["Close"].iloc[-1])
    args = analyze.build_parser().parse_args([
        "SAP.DE", "--target", f"{p * 1.15:.4f}", "--stop", f"{p * 0.93:.4f}", "--capital", "10000", "--instrument",
        "cfd", "--broker", "example", "--brokers-dir", str(BROKERS), "--broker-max-age-days", "36500", "--paths", "200",
        "--horizons", "3m,1y", "--no-replay", "--no-sensitivity", "--no-journal", "--no-clipboard", "--no-compare-shares",
        "--out-dir", str(tmp_path / "out"), *extra])
    lines: list[str] = []
    return analyze.run(args, out=lines.append), lines, p


def spread_row(res):  # type: ignore[no-untyped-def]
    return next(f for f in res.cost_sources.provenance if f.label == "Spread")


@pytest.mark.slow
def test_cli_bid_ask_sets_the_spread_with_provenance_and_entry_at_mid(tmp_path: Path, manager: DataManager) -> None:
    p = float(Provider().fetch("SAP.DE", None, None, "1d")["Close"].iloc[-1])
    bid, ask = round(p * 0.998, 2), round(p * 1.002, 2)
    res, lines, _ = run(tmp_path, "--bid", str(bid), "--ask", str(ask))
    quote = Quote(bid, ask)
    assert res.execution.instrument.spread_pct == pytest.approx(quote.spread_pct)
    row = spread_row(res)
    assert row.origin == "manual" and row.detail == f"calculat din bid/ask {fv(bid, 'g')} / {fv(ask, 'g')}, linia de comandă"
    assert res.sizing.notional / res.sizing.shares == pytest.approx(quote.mid)  # intrarea la piață: prețul mediu
    assert res.simulation.spot == pytest.approx(quote.mid) and res.entry_mode == "market"
    assert any(line.startswith("Override-uri manuale active: spread") and FROM_QUOTE in line for line in lines)


@pytest.mark.slow
def test_cli_bid_ask_equals_the_same_spread_given_in_percent(tmp_path: Path, manager: DataManager) -> None:
    p = float(Provider().fetch("SAP.DE", None, None, "1d")["Close"].iloc[-1])
    bid, ask = p * 0.998, p * 1.002  # cotație centrată pe ultima închidere: același preț de start (la rotunjire)
    quote = Quote(bid, ask)
    a, _, _ = run(tmp_path / "a", "--bid", repr(bid), "--ask", repr(ask))
    b, _, _ = run(tmp_path / "b", "--spread-pct", repr(quote.spread_pct))
    assert a.simulation.spot == pytest.approx(b.simulation.spot, rel=1e-12)
    for h in ("3m", "1y"):
        assert a.execution.median_over_models(h, "ev_eur") == pytest.approx(
            b.execution.median_over_models(h, "ev_eur"), rel=1e-9)
    assert a.execution.break_even_pct == pytest.approx(b.execution.break_even_pct, rel=1e-12)


@pytest.mark.slow
def test_cli_quote_beats_a_far_spread_pct_with_a_warning(tmp_path: Path, manager: DataManager) -> None:
    p = float(Provider().fetch("SAP.DE", None, None, "1d")["Close"].iloc[-1])
    bid, ask = round(p * 0.998, 2), round(p * 1.002, 2)
    res, _, _ = run(tmp_path, "--bid", str(bid), "--ask", str(ask), "--spread-pct", "0.001", "--entry", f"{p:.2f}")
    assert res.execution.instrument.spread_pct == pytest.approx(Quote(bid, ask).spread_pct)
    assert any("--spread-pct 0,1% diferă cu peste 10%" in n for n in res.notices)  # sus în raport / prompt / consolă
    assert "diferă cu peste 10%" in res.prompt


@pytest.mark.slow
def test_cli_shares_quote_sets_the_shares_spread(tmp_path: Path, manager: DataManager) -> None:
    p = float(Provider().fetch("SAP.DE", None, None, "1d")["Close"].iloc[-1])
    sb, sa = round(p * 0.9997, 2), round(p * 1.0003, 2)
    args = ["--compare-shares", "--shares-bid", str(sb), "--shares-ask", str(sa), "--entry", f"{p:.2f}"]
    res, _, _ = run(tmp_path, *[a for a in args])
    cmp = res.shares_comparison
    assert cmp is not None and cmp.shares_plan.instrument.spread_pct == pytest.approx(Quote(sb, sa).spread_pct)
    row = spread_row(res)  # CFD = acțiune + markup (minimul example 0,20%), derivat
    assert row.origin == "derivat_cfd" and row.value.startswith("0,")


def test_cli_rejects_incomplete_or_inverted_quotes(tmp_path: Path, manager: DataManager,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    base = ["SAP.DE", "--entry", "100", "--target", "120", "--stop", "90", "--no-replay", "--no-sensitivity",
            "--no-journal", "--no-clipboard", "--paths", "200", "--horizons", "3m", "--out-dir", str(tmp_path)]
    assert analyze.main([*base, "--bid", "100"]) == 1
    assert "--bid și --ask se dau împreună" in capsys.readouterr().err
    assert analyze.main([*base, "--bid", "101", "--ask", "100"]) == 1
    assert "ask > bid > 0" in capsys.readouterr().err
