"""Conversia valutară a sumelor (etapa 7, misiunea 2, sub-ramura ``feature/fx-conversion``): instrumentele în moneda
contului rămân identice bit cu bit; un curs forțat 1 dă sumele vechi („1 unitate = 1 EUR”); sumele scalează liniar cu
cursul la aceeași cantitate; dimensionarea după risc rămâne în EUR; pence; baza taxei de conversie; erorile."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
from data_manager import DataManager, DataManagerConfig, ProviderError
from fx import FxError, FxRate, fx_for, fx_notice, pair_symbol
from currency import detect_currency
from instrument import ExecutionPlan, InstrumentConfig, execute_paths
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels


class Provider:
    """Prețuri sintetice; perechea valutară ``GBPEUR=X`` are cursul 1.15 la ultima închidere."""

    name = "p"

    def fetch(self, symbol, start, end, interval):
        idx = pd.bdate_range("2019-01-01", periods=1500)
        if symbol.endswith("=X"):
            if symbol != "GBPEUR=X":
                raise ProviderError(f"{symbol}: indisponibil (test)")
            rate = np.full(len(idx), 1.15)
            return pd.DataFrame({"Open": rate, "High": rate, "Low": rate, "Close": rate, "Adj Close": rate,
                                 "Volume": 0.0}, index=idx)
        rng = np.random.default_rng(6)
        close = 120 * np.exp(np.cumsum(rng.normal(0.0001, 0.012, len(idx))))
        return pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])


CFD = InstrumentConfig("cfd", spread_pct=0.003, financing_daily_rate=0.0002, swap_days_per_year=365, leverage=5.0,
                       fx_fee_pct=0.0032, fx_fee_on="pnl")


def analysis(manager: DataManager, tmp_path: Path, symbol: str, fx: FxRate | None, cfg: InstrumentConfig = CFD,
             entry_scale: float = 1.0):  # type: ignore[no-untyped-def]
    p = float(manager.load(symbol).frame["Adj Close"].iloc[-1]) * entry_scale
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, seed=8)
    return run_full_analysis(symbol, manager, levels=TradeLevels(p, p * 1.15, p * 0.93), capital=10_000,
                             lot_size=cfg.lot_size, sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o",
                             copy_prompt=False, sensitivity=False, replay=False, instrument=cfg, fx=fx)


def numbers(res) -> list[float]:  # type: ignore[no-untyped-def]
    ex = res.execution
    out = [ex.plan.units, ex.plan.notional, ex.planned_loss_at_stop, ex.break_even_pct, res.sizing.notional]
    for per_h in ex.stats.values():
        for st in per_h.values():
            out += [st.ev_eur, st.net_median, st.prob_net_loss, st.mean_financing]
    return out


def test_account_currency_instrument_is_not_converted(manager: DataManager) -> None:
    assert fx_for("SAP.DE", manager) is None and fx_for("^IXIC", manager) is None  # EUR / monedă necunoscută (^GSPC: USD din XTB, M30)
    plan = ExecutionPlan(instrument=CFD, capital=10_000.0, units=7.0, spot=200.0, target_ratio=1.2, stop_ratio=0.9,
                         periods_per_year=252)
    ratio = np.exp(np.cumsum(np.random.default_rng(0).normal(0, 0.01, (200, 252)), axis=1))
    a = execute_paths(ratio, plan, {"1y": 252})["1y"]["pnl"]
    b = execute_paths(ratio, ExecutionPlan(**{**plan.__dict__, "fx_rate": 1.0}), {"1y": 252})["1y"]["pnl"]
    assert np.array_equal(a, b)  # bit cu bit


@pytest.mark.slow
def test_forced_rate_one_gives_the_old_amounts(manager: DataManager, tmp_path: Path) -> None:
    old = analysis(manager, tmp_path / "a", "AAPL.US", None)
    one = analysis(manager, tmp_path / "b", "AAPL.US", FxRate("USD", "EUR", 1.0, "test"))
    assert numbers(old) == numbers(one)  # aceleași sume, inclusiv taxa de conversie (pe rezultat)
    cur = detect_currency("AAPL.US")
    assert fx_notice(FxRate("USD", "EUR", 1.0, "test"), cur) in one.notices
    assert not any("1 USD = 1 EUR)" in n for n in one.notices)  # avertismentul vechi e înlocuit


def test_amounts_scale_linearly_with_the_rate_at_the_same_quantity() -> None:
    cfg = InstrumentConfig("cfd", spread_pct=0.003, financing_daily_rate=0.0002, swap_days_per_year=365,
                           leverage=5.0, fx_fee_pct=0.0032, fx_fee_on="pnl")
    ratio = np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, (300, 252)), axis=1))
    out = {}
    for rate in (1.0, 1.15, 0.8):
        plan = ExecutionPlan(instrument=cfg, capital=10_000.0, units=10.0, spot=1.22, target_ratio=1.2,
                             stop_ratio=0.9, periods_per_year=252, fx_rate=rate)
        out[rate] = execute_paths(ratio, plan, {"1y": 252})["1y"]
    for rate in (1.15, 0.8):
        assert np.allclose(out[rate]["pnl"], out[1.0]["pnl"] * rate, rtol=1e-12, atol=1e-12)
        assert np.allclose(out[rate]["financing"], out[1.0]["financing"] * rate, rtol=1e-12)
        assert np.array_equal(out[rate]["exit_code"], out[1.0]["exit_code"])  # ieșirile nu depind de curs
    shares = InstrumentConfig("shares", spread_pct=0.001, fx_fee_pct=0.0032, fx_fee_on="value")
    base = ExecutionPlan(instrument=shares, capital=10_000.0, units=10.0, spot=1.22, target_ratio=1.2, stop_ratio=0.9,
                         periods_per_year=252)
    conv = ExecutionPlan(**{**base.__dict__, "fx_rate": 1.15})
    # taxa pe valoare la cumpărare și la vânzare se calculează pe sumele în EUR
    assert conv.pnl_at(1.1) == pytest.approx(base.pnl_at(1.1) * 1.15, rel=1e-12)


@pytest.mark.slow
def test_risk_sizing_stays_in_euros(manager: DataManager, tmp_path: Path) -> None:
    one = analysis(manager, tmp_path / "a", "AAPL.US", None)
    conv = analysis(manager, tmp_path / "b", "AAPL.US", FxRate("USD", "EUR", 1.15, "test"))
    assert conv.execution.plan.fx_rate == 1.15
    assert conv.execution.plan.units == pytest.approx(one.execution.plan.units / 1.15, rel=1e-3)  # lotul 0,0001
    # riscul la stop (fără costuri) rămâne bugetul de 1% în EUR, iar valoarea poziției în EUR aceeași
    assert conv.sizing.risk_amount == pytest.approx(100.0, rel=1e-3)
    assert conv.execution.plan.notional == pytest.approx(one.execution.plan.notional, rel=1e-3)
    assert re.search(r"= [\d.,]+ EUR \(cu 1 USD = 1,1500 EUR; [\d,]+× capitalul", conv.prompt)  # o paranteză
    html = conv.html_path.read_text(encoding="utf-8")  # dimensionarea: prețurile în USD, sumele în EUR
    assert re.search(r"la intrarea ta \([\d.,]+ USD\) [\d.,]+ EUR", html)
    assert re.search(r"Capital [\d.,]+ EUR, risc la stop", html)
    # fără curs: sumele tot cu moneda lângă ele (misiunea 27: eticheta la fiecare sumă, nu doar la conversie)
    assert re.search(r"Capital [\d.,]+ EUR, risc la stop", one.html_path.read_text(encoding="utf-8"))
    assert "la intrarea ta (" in one.html_path.read_text(encoding="utf-8")  # fără curs: textul vechi, fără etichete
    assert not re.search(r"la intrarea ta \([\d.,]+ USD\)", one.html_path.read_text(encoding="utf-8"))


@pytest.mark.slow
def test_pence_without_price_scale_uses_the_rate_per_penny(manager: DataManager, tmp_path: Path) -> None:
    pence = analysis(manager, tmp_path / "a", "VOD.L", FxRate("GBP", "EUR", 1.15, "test"))  # prețuri în pence
    pounds = analysis(manager, tmp_path / "b", "VOD.L", FxRate("GBP", "EUR", 1.15, "test"),
                      cfg=InstrumentConfig(**{**CFD.__dict__, "price_scale": 0.01}), entry_scale=0.01)
    assert pence.execution.plan.fx_rate == pytest.approx(0.0115)  # 1 penny = 0,0115 EUR
    assert pounds.execution.plan.fx_rate == pytest.approx(1.15)
    # aceeași poziție în EUR, indiferent de unitatea prețurilor
    assert pence.execution.plan.notional == pytest.approx(pounds.execution.plan.notional, rel=1e-3)
    assert pence.execution.median_over_models("1y", "ev_eur") == pytest.approx(
        pounds.execution.median_over_models("1y", "ev_eur"), rel=1e-2)


def test_rate_sources_and_errors(manager: DataManager) -> None:
    assert pair_symbol("GBP") == "GBPEUR=X"
    got = fx_for("VOD.L", manager)
    assert (got.base, got.quote, got.rate) == ("GBP", "EUR", 1.15) and got.source.startswith("Yahoo GBPEUR=X")
    manual = fx_for("VOD.L", manager, 1.2)
    assert manual.rate == 1.2 and manual.source == "introdus manual (--fx-rate)"  # misiunea 22 (E4)
    with pytest.raises(FxError, match="--fx-rate"):
        fx_for("AAPL.US", manager)  # USDEUR=X indisponibil: eroare clară, nu o estimare
    with pytest.raises(FxError, match="pozitiv"):
        fx_for("VOD.L", manager, 0.0)
    with pytest.raises(FxError, match="doar pentru un cont în EUR"):
        fx_for("VOD.L", manager, account="USD")


def test_stale_rate_says_so(tmp_path: Path) -> None:
    class Flaky(Provider):
        fail = False

        def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
            if symbol.endswith("=X") and Flaky.fail:
                raise ProviderError("fără rețea (test)")
            return super().fetch(symbol, start, end, interval)

    now = [dt.datetime(2026, 10, 21, 8, tzinfo=dt.timezone.utc)]
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Flaky()], clock=lambda: now[0])
    fresh = fx_for("VOD.L", dm)
    assert "cache" not in fresh.source
    Flaky.fail, now[0] = True, now[0] + dt.timedelta(days=2)  # cache expirat, actualizarea eșuează
    stale = fx_for("VOD.L", dm)
    assert stale.rate == fresh.rate and stale.source.startswith(fresh.source)
    assert stale.source.endswith("; actualizarea cursului a eșuat, e ultima valoare din cache")


@pytest.mark.slow
def test_cli_converts_and_fails_clearly_without_a_rate(manager: DataManager, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    p = float(manager.load("VOD.L").frame["Adj Close"].iloc[-1]) * 0.01
    base = ["--entry", f"{p:.4f}", "--target", f"{p * 1.15:.4f}", "--stop", f"{p * 0.93:.4f}", "--capital", "10000",
            "--instrument", "cfd", "--spread-pct", "0.003", "--price-scale", "0.01", "--paths", "200", "--horizons",
            "1y", "--no-replay", "--no-sensitivity", "--no-journal", "--no-clipboard", "--out-dir", str(tmp_path)]
    assert analyze.main(["VOD.L", *base]) == 0
    out = capsys.readouterr().out
    assert "convertite cu cursul spot 1 GBP = 1,1500 EUR (Yahoo GBPEUR=X" in out
    assert "riscul valutar nu e modelat" in out
    assert analyze.main(["AAPL.US", *base[:-2], "--out-dir", str(tmp_path / "x")]) == 1  # fără curs: eroare
    assert "USDEUR=X nu e disponibil" in capsys.readouterr().err
