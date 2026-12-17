"""Teste pentru instrument.py: costuri și mecanica poziției, cazuri calculate de mână (fără rețea)."""

from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import analyze
import scan
from data_manager import DataManager, DataManagerConfig
from instrument import (
    scope_lines,
    EXIT_CLOSEOUT,
    EXIT_HORIZON,
    EXIT_STOP,
    EXIT_TARGET,
    InstrumentConfig,
    add_instrument_args,
    break_even_ratio,
    build_plan,
    execute_paths,
    instrument_from_args,
    instrument_warnings,
    make_path_hook,
    summarize_execution,
    symbol_notes,
)
from pipeline import run_full_analysis
from simulation import SimulationConfig, Simulator
from sizing import TradeLevels, size_position

SHARES = InstrumentConfig("shares")
CFD = InstrumentConfig("cfd")


def path(*values: float) -> np.ndarray:
    """O singură traiectorie: preț / preț de start la închiderile 1..T."""
    return np.array([values], dtype=float)


def plan(cfg: InstrumentConfig, *, capital: float = 10_000, units: float | None = None, spot: float = 100.0,
         target: float | None = None, stop: float | None = None, ppy: int = 252):
    p, warnings = build_plan(cfg, spot, TradeLevels(target=target, stop=stop), ppy, capital=capital, units=units)
    assert p is not None, warnings
    return p


def run1(p, ratios: np.ndarray, steps: int) -> dict[str, float]:
    out = execute_paths(ratios, p, {"h": steps})["h"]
    return {k: float(v[0]) for k, v in out.items()}


# ------------------------------- configurare --------------------------------- #
def test_defaults_and_validation() -> None:
    assert not SHARES.fractional and SHARES.lot_size == 1 and SHARES.effective_leverage == 1
    assert CFD.fractional and CFD.lot_size == 0.0001 and CFD.effective_leverage == 5 and CFD.closeout_level == 0.5
    assert InstrumentConfig("etf").closeout_level is None and not InstrumentConfig("etf").fractional
    assert not SHARES.has_costs and InstrumentConfig("shares", spread_pct=0.001).has_costs
    for bad in (dict(kind="futures"), dict(kind="shares", leverage=2), dict(kind="etf", financing_annual_rate=0.05),
                dict(kind="cfd", ter_annual=0.001), dict(spread_pct=0.5), dict(commission_pct=0.2),
                dict(kind="cfd", leverage=0.5), dict(kind="cfd", margin_closeout_level=0), dict(price_scale=0)):
        with pytest.raises(ValueError):
            InstrumentConfig(**bad)


def test_commission_min_vs_percent_fixed_and_both() -> None:
    pct_min = InstrumentConfig(commission_pct=0.001, commission_min_eur=5)
    assert pct_min.commission(1_000) == 5.0 and pct_min.commission(10_000) == pytest.approx(10.0)  # minim vs procent
    assert InstrumentConfig(commission_fixed_eur=3).commission(50_000) == 3.0
    both = InstrumentConfig(commission_pct=0.001, commission_min_eur=1, commission_fixed_eur=4)
    assert both.commission(10_000) == pytest.approx(10.0) and both.commission(1_000) == 4.0  # maximul dintre ele
    assert SHARES.commission(10_000) == 0.0
    assert np.allclose(pct_min.commission(np.array([1_000, 10_000])), [5, 10])


# ------------------------------- costuri ------------------------------------- #
def test_shares_spread_entry_and_exit_and_commission_by_hand() -> None:
    cfg = InstrumentConfig("shares", spread_pct=0.002, commission_pct=0.001, commission_min_eur=5)
    p = plan(cfg, units=50)  # 50 × 100 = 5 000 EUR
    r = run1(p, path(1, 1, 1, 1, 1), 5)  # preț neschimbat
    # intrare la ask 5 005, ieșire la bid 4 995 → −10; comision max(5.005, 5) + max(4.995, 5) = 10.005
    assert r["pnl"] == pytest.approx(-20.005) and r["net_return"] == pytest.approx(-20.005 / 10_000)
    assert r["exit_code"] == EXIT_HORIZON and r["financing"] == 0
    assert p.entry_cost == pytest.approx(5 + 5.005)


def test_break_even_after_costs() -> None:
    cfg = InstrumentConfig("shares", spread_pct=0.002, commission_fixed_eur=5)
    p = plan(cfg, units=50)
    m = break_even_ratio(p)
    # 5000·m·0.999 − 5005 − 5 − 5 = 0  →  m = 5015 / 4995
    assert m == pytest.approx(5015 / 4995, rel=1e-9) and p.pnl_at(m) == pytest.approx(0, abs=1e-6)


def test_cfd_financing_on_calendar_days_by_hand() -> None:
    cfg = InstrumentConfig("cfd", financing_annual_rate=0.0365)
    # expunerea dată explicit (misiunea 4: fără stop, CFD-ul nu mai primește implicit capital × levier)
    p = plan(cfg, capital=1_000, ppy=365, units=50)  # 5 000 EUR expunere la levier 5
    assert p.notional == pytest.approx(5_000)
    r = run1(p, path(*[1.0] * 10), 10)
    assert r["financing"] == pytest.approx(0.0365 / 365 * 5_000 * 10) and r["net_return"] == pytest.approx(-0.005)
    # zilnic pe bursă (252 bare/an): fiecare bară acoperă 365/252 zile calendaristice (weekend inclus)
    r = run1(plan(cfg, capital=1_000, ppy=252, units=50), path(*[1.0] * 10), 10)
    assert r["financing"] == pytest.approx(5_000 * 0.0365 / 252 * 10)
    # acțiuni: fără finanțare (cantitatea dată explicit: fără stop, acțiunile nu mai primesc implicit tot contul)
    assert run1(plan(SHARES, capital=1_000, units=10), path(*[1.0] * 10), 10)["financing"] == 0


def test_cfd_forced_closeout_by_hand_and_none_for_shares() -> None:
    p = plan(CFD, capital=1_000, units=50)  # 5 000 EUR expunere, marjă 1 000 (explicit, vezi testul de mai sus)
    # −10%: equity 500 > 0.5 × 900; −12%: equity 400 ≤ 0.5 × 880 → închidere forțată la a doua închidere
    r = run1(p, path(0.90, 0.88, 0.88, 0.88), 4)
    assert r["exit_code"] == EXIT_CLOSEOUT and r["exit_ratio"] == pytest.approx(0.88) and r["net_return"] == pytest.approx(-0.6)
    for kind in ("shares", "etf"):
        s = plan(InstrumentConfig(kind), capital=1_000, units=10)
        crash = run1(s, path(0.5, 0.1, 0.01, 0.01), 4)  # −99%: nicio închidere forțată, pierdere ≤ suma investită
        assert crash["exit_code"] == EXIT_HORIZON and crash["net_return"] == pytest.approx(-0.99)


def test_exit_at_first_close_beyond_levels_with_gap() -> None:
    p = plan(SHARES, units=100, target=105, stop=95)
    t = run1(p, path(1.02, 1.06, 1.20), 3)
    assert t["exit_code"] == EXIT_TARGET and t["exit_ratio"] == pytest.approx(1.06)  # la închiderea de după depășire
    s = run1(p, path(0.97, 0.90, 1.50), 3)  # gap: de la 97 direct la 90, sub stopul de 95
    assert s["exit_code"] == EXIT_STOP and s["pnl"] == pytest.approx(100 * 100 * -0.10)
    rep = summarize_execution({"gbm": SimpleNamespace(path_outputs=execute_paths(path(0.97, 0.90, 1.5), p, {"3m": 3}))},
                              p, {"3m": 3})
    st = rep.stats["gbm"]["3m"]
    assert rep.planned_loss_at_stop == pytest.approx(500) and st.prob_loss_beyond_plan == 1.0
    assert st.prob_loss_beyond_severe == 1.0  # 1 000 > 1,5 × 500
    assert st.mean_stop_slippage == pytest.approx(0.05) and st.prob_closeout is None and st.mean_financing is None
    mild = execute_paths(path(0.97, 0.94, 1.5), p, {"3m": 3})  # 94: pierdere 600 > 500, dar < 750
    st = summarize_execution({"gbm": SimpleNamespace(path_outputs=mild)}, p, {"3m": 3}).stats["gbm"]["3m"]
    assert st.prob_loss_beyond_plan == 1.0 and st.prob_loss_beyond_severe == 0.0


def test_shares_without_costs_equal_raw_simulation() -> None:
    rng = np.random.default_rng(3)
    prices = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.012, 900))), index=pd.bdate_range("2021-01-01", periods=900))
    cfg = SimulationConfig(n_paths=400, chunk_size=200, horizons={"1m": 1 / 12, "6m": 0.5})
    raw = Simulator(cfg).run(prices)
    spot = float(prices.iloc[-1])
    p = plan(SHARES, capital=10_000, units=10_000 / spot, spot=spot)  # expunere = exact capitalul
    hooked = Simulator(cfg).run(prices, path_hook=make_path_hook(p))
    for name, m in raw.models.items():
        for label, h in m.horizons.items():
            assert np.allclose(hooked.models[name].horizons[label].returns, h.returns)  # hook-ul nu schimbă simularea
            net = hooked.models[name].path_outputs[label]["net_return"]
            assert np.allclose(net, h.returns)  # fără costuri și fără niveluri: net = brut


# ------------------------- sizing, scara prețului ----------------------------- #
def test_fractional_vs_whole_units_in_sizing() -> None:
    levels = TradeLevels(entry=300, stop=270)  # buget 100 / risc 30 pe unitate = 3,33
    assert size_position(10_000, levels, 0.01, lot_size=SHARES.lot_size).shares == 3
    assert size_position(10_000, levels, 0.01, lot_size=CFD.lot_size, leverage=5).shares == pytest.approx(3.3333)
    capped = size_position(10_000, TradeLevels(entry=100, stop=99), 0.5, lot_size=1, leverage=5)
    assert capped.shares == 500 and capped.capped  # CFD: plafon = capital × levier, nu capitalul


def _pence_manager(tmp_path: Path) -> DataManager:
    """Serie în pence (ultimul preț exact 500p = 5 lire)."""
    rng = np.random.default_rng(2)
    close = np.exp(np.cumsum(rng.normal(0, 0.01, 800)))
    close = 500 * close / close[-1]
    idx = pd.bdate_range("2022-01-03", periods=800)

    class Provider:
        name = "pence"

        def fetch(self, symbol, start, end, interval):
            df = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                               "Volume": 1.0}, index=idx)
            return df[(df.index >= start) if start is not None else slice(None)]

    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])


@pytest.mark.slow
def test_price_scale_001_gives_expected_shares_and_consistent_levels(tmp_path: Path) -> None:
    cfg = InstrumentConfig("shares", price_scale=0.01)
    res = run_full_analysis(
        "VOD.L", _pence_manager(tmp_path), levels=TradeLevels(entry=5.0, target=6.0, stop=4.5), capital=10_000,
        sim_config=SimulationConfig(n_paths=200, horizons={"1m": 1 / 12}), out_dir=tmp_path / "out",
        copy_prompt=False, instrument=cfg,
    )
    assert res.sizing.shares == 200  # 100 EUR risc / 0,50 pe acțiune (în lire, nu în pence)
    assert res.simulation.levels.target == pytest.approx(600) and res.simulation.levels.stop == pytest.approx(450)
    assert res.execution.plan.spot == pytest.approx(5.0) and res.execution.plan.notional == pytest.approx(1_000)
    assert not any("pence" in n for n in res.instrument_notes)  # price_scale setat explicit → fără avertisment


def test_london_pence_warning() -> None:
    assert symbol_notes("VOD.L", SHARES) and "--price-scale 0.01" in symbol_notes("vod.l", SHARES)[0]
    assert not symbol_notes("VOD.L", InstrumentConfig("shares", price_scale=1.0))  # setat explicit
    assert not symbol_notes("SAP.DE", SHARES)


def test_warnings_by_kind() -> None:
    etf = " ".join(instrument_warnings(InstrumentConfig("etf", ter_annual=0.0007)))
    assert "0,07%" in etf and "nu se scade a doua oară" in etf
    # misiunea 5 (1.2): dividendele și impozitele se spun o singură dată, în metodologie (scope_lines), nu și aici
    assert "Dividende" not in etf and "Impozit" not in etf
    assert "Impozitele personale ale rezidentului" in " ".join(scope_lines(SHARES))
    cfd = " ".join(instrument_warnings(CFD))
    assert "închiderea forțată" in cfd and "doar la închiderea zilei" not in cfd  # C3: verificată și intraday
    assert instrument_warnings(SHARES) == []


# ------------------------------ TOML și CLI ---------------------------------- #
def _args(*argv: str) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    add_instrument_args(p)
    return p.parse_args(list(argv))


def test_toml_sections_and_cli_priority(tmp_path: Path) -> None:
    toml = tmp_path / "instrument.toml"
    toml.write_text("[cfd]\nspread_pct = 0.001\nleverage = 10\nfinancing_annual_rate = 0.06\n"
                    "[shares]\ncommission_pct = 0.001\ncommission_min_eur = 5.0\n", encoding="utf-8")
    cfg, notices = instrument_from_args(_args("--instrument", "cfd", "--instrument-config", str(toml), "--leverage", "3"))
    assert cfg.kind == "cfd" and cfg.leverage == 3 and cfg.spread_pct == 0.001 and cfg.financing_annual_rate == 0.06
    assert not notices
    shares, notices = instrument_from_args(_args("--instrument-config", str(toml)))  # tip lipsă → shares din TOML
    assert shares.kind == "shares" and shares.commission_min_eur == 5.0
    assert len(notices) == 1 and "shares" in notices[0]
    toml.write_text("[cfd]\nlevrage = 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="chei necunoscute"):
        instrument_from_args(_args("--instrument", "cfd", "--instrument-config", str(toml)))


def test_missing_kind_defaults_to_shares_with_raw_notice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # fără instrument.toml în folderul curent
    cfg, notices = instrument_from_args(_args())
    assert cfg == InstrumentConfig("shares") and any("brute" in n for n in notices)
    with pytest.raises(ValueError):
        instrument_from_args(_args("--leverage", "3"))  # levier fără CFD


# ---------------------------- integrare analyze/scan ------------------------- #
def _csv_dir(tmp_path: Path) -> Path:
    d = tmp_path / "csv"
    d.mkdir()
    rng = np.random.default_rng(5)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.012, 900)))
    pd.DataFrame({"Date": pd.bdate_range("2021-01-04", periods=900), "Open": close, "High": close, "Low": close,
                  "Close": close}).to_csv(d / "ABC.DE.csv", index=False)
    return d


def _analyze(tmp_path: Path, *extra: str) -> str:
    base = ["ABC.DE", "--csv-dir", str(_csv_dir(tmp_path) if not (tmp_path / "csv").exists() else tmp_path / "csv"),
            "--cache-dir", str(tmp_path / "cache"), "--out-dir", str(tmp_path / "out"), "--paths", "200",
            "--horizons", "1m,3m", "--no-clipboard", "--no-journal", "--capital", "10000"]
    assert analyze.main([*base, *extra]) == 0
    return next((tmp_path / "out").glob("ABC.DE_*.html")).read_text(encoding="utf-8")


@pytest.mark.slow
def test_report_cost_section_by_kind(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfd = _analyze(tmp_path, "--instrument", "cfd", "--spread-pct", "0.001", "--financing-rate", "0.07")
    assert "Instrument și costuri: CFD" in cfd and "Marjă inițială" in cfd and "P(închidere forțată)" in cfd
    assert "Finanțare overnight" in cfd and "Break-even după costuri" in cfd
    prompt = next((tmp_path / "out").glob("*_prompt.txt")).read_text(encoding="utf-8")
    assert "## Instrument și costuri (CFD)" in prompt and "P(închidere forțată)" in prompt
    out = capsys.readouterr().out
    assert "Costuri (CFD): break-even" in out and "P(închidere forțată)" in out
    shares = _analyze(tmp_path, "--instrument", "shares", "--commission-fixed", "5")
    assert "Instrument și costuri: acțiuni reale" in shares
    assert "Marjă inițială" not in shares and "Finanțare" not in shares and "P(închidere forțată)" not in shares
    etf = _analyze(tmp_path, "--instrument", "etf", "--ter", "0.002")
    assert "TER-ul de 0,2% anual este deja inclus" in etf


def test_scan_cfd_columns_only_for_cfd(tmp_path: Path) -> None:
    d = _csv_dir(tmp_path)
    common = ["--symbols", "ABC.DE", "--csv-dir", str(d), "--cache-dir", str(tmp_path / "cache"), "--paths", "200"]
    assert scan.main([*common, "--instrument", "cfd", "--out-dir", str(tmp_path / "cfd")]) == 0
    df = pd.read_csv(next((tmp_path / "cfd").glob("scan_*.csv")), encoding="utf-8-sig")
    assert list(df.columns[-4:]) == ["net_median", "net_prob_loss", "prob_closeout", "mean_financing"]
    assert 0 <= df.loc[0, "prob_closeout"] <= 1
    assert scan.main([*common, "--instrument", "shares", "--spread-pct", "0.001", "--out-dir", str(tmp_path / "sh")]) == 0
    df = pd.read_csv(next((tmp_path / "sh").glob("scan_*.csv")), encoding="utf-8-sig")
    assert list(df.columns[-2:]) == ["net_median", "net_prob_loss"] and "prob_closeout" not in df.columns
    html = next((tmp_path / "sh").glob("scan_*.html")).read_text(encoding="utf-8")
    assert "Mediană netă 1y" in html and "P(închidere forțată)" not in html
