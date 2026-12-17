"""CFD vs acțiuni reale (``shares_compare.py``): verificări teoretice pe aceleași traiectorii, regresia analizei CFD,
cazurile nesuportate, executabilitatea, pragul la preț constant și integrarea (CLI, raport, prompt, aplicație)."""

from __future__ import annotations

import datetime as dt
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
import i18n
import services
from broker import load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig
from instrument import EXIT_CLOSEOUT, EXIT_STOP, EXIT_TARGET, ExecutionPlan, InstrumentConfig, TaxCharge, fmt_pct
from pipeline import build_configs, run_full_analysis
from shares_compare import (
    SharesVariant,
    build_comparison,
    comparison_lines,
    distribution_table,
    instrument_supports_shares,
    method_lines,
    shares_variant,
)
from sizing import TradeLevels
from i18n import format_value as fv  # formatul afișat (limba română în teste)

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)


class OhlcProvider:
    name = "ohlc"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(21)
        idx = pd.bdate_range("2017-01-02", periods=2000)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0001, 0.012, len(idx))))
        df = pd.DataFrame({"Open": close, "High": close * 1.006, "Low": close * 0.994, "Close": close,
                           "Adj Close": close, "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [OhlcProvider()])


def analysis(manager: DataManager, tmp_path: Path, cfd: InstrumentConfig, variant: SharesVariant | None,
             n_paths: int = 600, **kw):  # type: ignore[no-untyped-def]
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=n_paths, seed=3)
    return run_full_analysis("SAP.DE", manager, levels=TradeLevels(p, p * 1.15, p * 0.93), capital=10_000,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path, copy_prompt=False,
                             sensitivity=False, replay=False, instrument=cfd, shares_variant=variant, **kw)


@pytest.mark.slow
def test_zero_drift_zero_costs_same_exits_and_martingale(manager: DataManager, tmp_path: Path) -> None:
    cfd = InstrumentConfig("cfd", leverage=5.0)
    res = analysis(manager, tmp_path, cfd, SharesVariant(InstrumentConfig("shares"), "test", "fără costuri"),
                   n_paths=4000)
    notional = res.execution.plan.notional
    for name, m in res.simulation.models.items():
        for h, o in m.path_outputs.items():
            assert not (o["exit_code"] == EXIT_CLOSEOUT).any()
            # aceleași ieșiri → același P(țintă înainte de stop) pe fiecare model
            assert np.array_equal(o["exit_code"], o["shares:exit_code"])
            assert (o["exit_code"] == EXIT_TARGET).mean() == (o["shares:exit_code"] == EXIT_TARGET).mean()
            # fără costuri, P&L identic pe fiecare traiectorie
            np.testing.assert_array_equal(o["pnl"], o["shares:pnl"])
            # martingal (derivă zero): media rezultatului = 0 în zgomotul Monte Carlo (EV net = −costuri = 0)
            se = o["pnl"].std(ddof=1) / math.sqrt(o["pnl"].size)
            assert abs(o["pnl"].mean()) < 4 * se + 1e-9 * notional, (name, h)
    cmp = res.shares_comparison
    assert cmp is not None and all(r.cheaper == "tie" and r.diff_eur == 0 for r in cmp.rows)


def costs_cfd(o: dict[str, np.ndarray], notional: float, s: float) -> np.ndarray:
    """Costurile CFD pe traiectorie, din formule: jumătate de spread la intrare și la ieșire + finanțarea."""
    return notional * s / 2 + notional * o["exit_ratio"] * s / 2 + o["financing"]


def costs_shares(o: dict[str, np.ndarray], notional: float, cfg: InstrumentConfig) -> np.ndarray:
    """Costurile acțiunilor reale pe traiectorie, din formule independente de ``execute_paths``."""
    s = cfg.spread_pct
    entry_value = notional * (1 + s / 2)
    exit_value = notional * o["exit_ratio"] * (1 - s / 2)
    commission = np.maximum(entry_value * cfg.commission_pct, cfg.commission_min_eur) + \
        np.maximum(exit_value * cfg.commission_pct, cfg.commission_min_eur)
    tax = entry_value * 0.004  # FTT la cumpărare
    fx = cfg.fx_fee_pct * (entry_value + exit_value)  # conversie pe valoarea fiecărei tranzacții
    return notional * s / 2 + notional * o["exit_ratio"] * s / 2 + commission + tax + fx


def test_cost_difference_is_exact_on_the_same_paths(manager: DataManager, tmp_path: Path) -> None:
    cfd = InstrumentConfig("cfd", spread_pct=0.003, financing_daily_rate=0.0002, leverage=5.0)
    shares_cfg = InstrumentConfig("shares", spread_pct=0.001, commission_pct=0.001, commission_min_eur=1.0,
                                  fx_fee_pct=0.0032, taxes=(TaxCharge("FTT", "buy", pct=0.004),))
    res = analysis(manager, tmp_path, cfd, SharesVariant(shares_cfg, "test", "test"))
    notional = res.execution.plan.notional
    for m in res.simulation.models.values():
        for h, o in m.path_outputs.items():
            assert np.array_equal(o["exit_ratio"], o["shares:exit_ratio"])  # aceleași ieșiri (fără închideri forțate)
            gap = o["shares:pnl"] - o["pnl"]
            expected = costs_cfd(o, notional, 0.003) - costs_shares(o, notional, shares_cfg)
            np.testing.assert_allclose(gap, expected, rtol=0, atol=1e-9)
            # diferența de EV = diferența costurilor medii (exact, aceleași traiectorii)
            assert gap.mean() == pytest.approx(expected.mean(), abs=1e-9)
    cmp = res.shares_comparison
    one = cmp.row("1y")
    assert one.diff_eur == pytest.approx(res.execution.median_over_models("1y", "ev_eur") * -1
                                         + _median_shares_ev(res, "1y"))
    # capitalul angajat = numerarul ieșit la intrare: valoarea cu jumătatea de spread + comision + FTT + conversia
    entry_value = notional * (1 + 0.001 / 2)
    cash = entry_value + max(entry_value * 0.001, 1.0) + entry_value * 0.004 + entry_value * 0.0032
    assert cmp.committed_shares == pytest.approx(cash)
    assert f"cu costurile de intrare, {fv(cash, ',.2f')} EUR" in "\n".join(comparison_lines(cmp))


def _median_shares_ev(res, h):  # type: ignore[no-untyped-def]
    return float(np.median([m.path_outputs[h]["shares:pnl"].mean() for m in res.simulation.models.values()]))


@pytest.mark.slow
def test_cfd_analysis_is_identical_with_or_without_comparison(manager: DataManager, tmp_path: Path) -> None:
    cfd = InstrumentConfig("cfd", spread_pct=0.002, financing_annual_rate=0.07, leverage=5.0)
    with_cmp = analysis(manager, tmp_path / "a", cfd, SharesVariant(InstrumentConfig("shares", spread_pct=0.001), "t", "t"))
    plain = analysis(manager, tmp_path / "b", cfd, None)
    assert plain.shares_comparison is None and with_cmp.shares_comparison is not None
    for name, m in plain.simulation.models.items():
        other = with_cmp.simulation.models[name]
        for h, arrays in m.path_outputs.items():
            for key, value in arrays.items():
                assert np.array_equal(other.path_outputs[h][key], value), (name, h, key)
            assert np.array_equal(m.horizons[h].returns, other.horizons[h].returns)
            assert m.horizons[h].prob_target_first == other.horizons[h].prob_target_first
    assert plain.execution.stats == with_cmp.execution.stats
    assert plain.breakeven.by_model == with_cmp.breakeven.by_model


def test_distribution_marks_median_at_stop_like_the_net_table(manager: DataManager, tmp_path: Path) -> None:
    cfd = InstrumentConfig("cfd", spread_pct=0.002, financing_annual_rate=0.07, leverage=5.0)
    res = analysis(manager, tmp_path, cfd, SharesVariant(InstrumentConfig("shares", spread_pct=0.001), "t", "t"))
    head, rows = distribution_table(res.shares_comparison)
    col = head.index("Mediană netă")
    ex = res.execution
    r_frac = ex.planned_loss_at_stop / ex.plan.capital
    labeled = []
    for r in res.shares_comparison.rows:
        cell = next(row for row in rows if row[:2] == [r.horizon, "CFD"])[col]
        p_stop = ex.median_over_models(r.horizon, "prob_exit_stop")
        expected = p_stop > 0.5 or abs(r.cfd.net_median + r_frac) <= 0.1 * r_frac  # regula tabelului net
        assert cell.endswith("(= stop)") == expected, (r.horizon, cell, p_stop)
        assert cell.startswith(fmt_pct(r.cfd.net_median, 1, True))  # cifra rămâne (diferă între variante)
        labeled.append(expected)
    assert labeled == [False, True]  # 3m: stopul în mai puțin de jumătate din cazuri; 1y: în majoritatea


def test_unsupported_cases_return_nothing(tmp_path: Path) -> None:
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "b")
    with open(root / "b" / "instruments.csv", "a", encoding="utf-8") as fh:
        fh.write("QRX500,cfd,USD,EXEMPLU indice,indici,,,,,,,-0.00013,-0.00004,,,,,,swap,,,\n")
    broker = load_broker("b", root)
    cfd = InstrumentConfig("cfd", spread_pct=0.002)
    index_res = resolve_instrument_config("QRX500", broker, kind="cfd", today=TODAY)
    assert not instrument_supports_shares("QRX500", index_res)
    assert shares_variant("QRX500", cfd, index_res, broker) is None  # CFD pe indice: nimic, fără eroare
    assert shares_variant("SAP.DE", InstrumentConfig("shares"), None, broker) is None  # deja acțiuni reale
    no_shares = load_broker("b", root)
    object.__setattr__(no_shares, "commission", {k: v for k, v in no_shares.commission.items() if k != "shares"})
    object.__setattr__(no_shares, "fx_fee", {k: v for k, v in no_shares.fx_fee.items() if k != "shares"})
    object.__setattr__(no_shares, "taxes", tuple(t for t in no_shares.taxes if "shares" not in t.kinds))
    sap = resolve_instrument_config("SAP.DE", no_shares, kind="cfd", today=TODAY)
    assert shares_variant("SAP.DE", cfd, sap, no_shares) is None  # brokerul nu are reguli pentru acțiuni


def test_variant_from_broker_rules_and_derived_spread(tmp_path: Path) -> None:
    broker = load_broker("example", BROKERS)
    cfd_res = resolve_instrument_config("SAP.DE", broker, {"spread_pct": 0.005}, kind="cfd", today=TODAY)
    v = shares_variant("SAP.DE", cfd_res.config, cfd_res, broker, {}, {}, today=TODAY)
    assert v is not None and v.config.kind == "shares"
    assert v.config.spread_pct == pytest.approx(0.0035)  # 0,5% CFD − 0,15% markup = 0,35% spread de piață
    assert v.config.commission_threshold_eur == 30_000 and v.config.fx_fee_pct is None  # EUR, cont EUR
    spread = next(f for f in v.resolved.provenance if f.label == "Spread")
    assert spread.origin == "derivat" and "minus markup-ul brokerului" in spread.note
    us = resolve_instrument_config("AAPL.US", broker, kind="cfd", today=TODAY)
    v_us = shares_variant("AAPL.US", us.config, us, broker, {"monthly_turnover_eur": 60_000.0}, {}, today=TODAY)
    assert v_us.config.fx_fee_pct == 0.0035 and v_us.config.fx_base == "value"  # USD într-un cont EUR
    assert [t.side for t in v_us.config.taxes] == ["sell"] and v_us.config.monthly_turnover_eur == 60_000
    assert ("= 0%; estimare optimistă (spread de piață necunoscut): CFD-ul folosește doar minimul brokerului"
            in v_us.spread_note)
    fr = resolve_instrument_config("MC.PA", broker, kind="cfd", today=TODAY)
    v_fr = shares_variant("MC.PA", fr.config, fr, broker, today=TODAY)
    assert any("verifică dacă emitentul e pe lista brokerului" in w for w in v_fr.warnings)


def test_not_executable_when_position_exceeds_capital(manager: DataManager, tmp_path: Path) -> None:
    cfd = InstrumentConfig("cfd", spread_pct=0.002, leverage=5.0)
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=200)
    res = run_full_analysis("SAP.DE", manager, levels=TradeLevels(p, p * 1.05, p * 0.99), capital=10_000,
                            risk_fraction=0.04, sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path,
                            copy_prompt=False, sensitivity=False, replay=False, instrument=cfd,
                            shares_variant=SharesVariant(InstrumentConfig("shares"), "t", "t"))
    # misiunea 5 (2.2): nicio cifră pentru o cantitate neexecutabilă — comparația nu e afișată, avertisment informativ
    assert res.shares_comparison is None
    note = res.alerts.get("shares_not_payable")
    assert note is not None and note.text.startswith("Comparația cu acțiunile reale nu e afișată")
    html = res.html_path.read_text(encoding="utf-8")
    assert "NEEXECUTABIL" not in html and "CFD sau acțiuni reale?" not in html


def test_constant_price_crossing() -> None:
    cfd = ExecutionPlan(InstrumentConfig("cfd", spread_pct=0.003, financing_daily_rate=0.0002), capital=10_000,
                        units=10, spot=100.0, target_ratio=None, stop_ratio=None, periods_per_year=252)
    shares = ExecutionPlan(InstrumentConfig("shares", commission_fixed_eur=5.0), capital=10_000, units=10, spot=100.0,
                           target_ratio=None, stop_ratio=None, periods_per_year=252)

    class Rep:  # ExecutionReport minimal
        def __init__(self, plan):  # type: ignore[no-untyped-def]
            self.plan, self.planned_loss_at_stop, self.break_even_pct, self.break_even_by_horizon = plan, None, 0.0, {}

        def median_over_models(self, h, attr):  # type: ignore[no-untyped-def]
            return None

    sim = type("S", (), {"config": type("C", (), {"periods_per_year": 252, "horizon_steps": lambda self: {"1y": 252}})(),
                         "horizon_labels": ["1y"]})()
    cmp = build_comparison(Rep(cfd), Rep(shares), sim, SharesVariant(shares.instrument, "t", "t"), focus="1y")
    cost_cfd = 1_000 * 0.003  # spread complet la preț constant
    fin = 0.0002 * 365 / 252 * 1_000  # EUR pe bară
    assert cmp.cost_cfd_fixed == pytest.approx(cost_cfd) and cmp.cost_shares_fixed == pytest.approx(10.0)
    assert cmp.crossing_bars == pytest.approx((10.0 - cost_cfd) / fin)
    days = cmp.crossing_bars * 365 / 252
    shown = f"{days:,.0f}"
    assert f"după aproximativ {shown}{' de' if i18n.needs_de(shown) else ''} zile de deținere" in comparison_lines(cmp)[1]


@pytest.mark.slow
def test_cli_report_prompt_and_app(manager: DataManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                   capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    base = ["SAP.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.15:.2f}", "--stop", f"{p * 0.93:.2f}", "--capital",
            "10000", "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(BROKERS), "--paths", "300",
            "--horizons", "3m,1y", "--no-clipboard", "--no-journal", "--no-sensitivity", "--no-replay",
            "--broker-max-age-days", "100000"]
    assert analyze.main(base + ["--out-dir", str(tmp_path / "auto")]) == 0  # automat: brokerul are reguli pentru acțiuni
    out = capsys.readouterr().out
    assert "CFD vs acțiuni reale: Mai ieftin" in out
    html = next((tmp_path / "auto").glob("SAP.DE_*.html")).read_text(encoding="utf-8")
    prompt = next((tmp_path / "auto").glob("SAP.DE_*_prompt.txt")).read_text(encoding="utf-8")
    assert "CFD sau acțiuni reale? (același setup, aceleași traiectorii)" in html
    assert "## CFD vs acțiuni reale (același setup, aceleași traiectorii)" in prompt
    for needed in ("impozitele personale — vezi metodologia", "posibil aplicabile", "doar dacă moneda instrumentului diferă",
                   "presupus 0, adică sub plafon", "Opțional, NU inclus în EV"):
        assert needed in prompt, needed
    assert analyze.main(base + ["--out-dir", str(tmp_path / "off"), "--no-compare-shares"]) == 0
    assert "CFD vs acțiuni reale" not in capsys.readouterr().out
    # fără broker: doar la cerere
    plain = ["SAP.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.15:.2f}", "--stop", f"{p * 0.93:.2f}",
             "--instrument", "cfd", "--spread-pct", "0.002", "--paths", "200", "--horizons", "1y", "--no-clipboard",
             "--no-journal", "--no-sensitivity", "--no-replay"]
    assert analyze.main(plain + ["--out-dir", str(tmp_path / "p1")]) == 0
    assert "CFD vs acțiuni reale" not in capsys.readouterr().out
    assert analyze.main(plain + ["--out-dir", str(tmp_path / "p2"), "--compare-shares"]) == 0
    assert "CFD vs acțiuni reale: Mai ieftin" in capsys.readouterr().out
    # acțiuni reale analizate direct: nicio comparație, nicio eroare
    assert analyze.main(["SAP.DE", "--instrument", "shares", "--compare-shares", "--paths", "200", "--horizons", "1y",
                         "--out-dir", str(tmp_path / "s"), "--no-clipboard", "--no-journal", "--no-sensitivity"]) == 0
    assert "CFD vs acțiuni reale" not in capsys.readouterr().out
    # aplicația: caseta „Compară cu acțiuni reale”
    from services import AnalysisParams, AppPaths
    from store import Store

    paths = AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "rep", instrument_toml=tmp_path / "i.toml",
                     brokers_dir=BROKERS)
    store = Store(paths.watchlist_db)
    item = services.add_item(store, "SAP.DE", "cfd", p, p * 1.15, p * 0.93)
    params = AnalysisParams(horizons="1y", focus="1y", n_paths=200, replay=False, sensitivity=False, journal=False,
                            broker="example", broker_max_age_days=100000)
    s = services.analyze_item(store, item, manager, paths, params, InstrumentConfig("cfd")).summary
    assert s["shares_rows"] and s["shares_lines"][0].startswith("Mai ieftin") and s["shares_method"]
    assert list(services.shares_frame(s["shares_rows"]).columns)[0] == "Orizont"
    off = services.analyze_item(store, item, manager, paths, AnalysisParams(
        horizons="1y", focus="1y", n_paths=200, replay=False, sensitivity=False, journal=False, broker="example",
        broker_max_age_days=100000, compare_shares=False), InstrumentConfig("cfd")).summary
    assert off["shares_rows"] == []
    assert "impozitele personale" in " ".join(method_lines(analysis(manager, tmp_path / "m", InstrumentConfig("cfd"), SharesVariant(
        InstrumentConfig("shares"), "t", "t")).shares_comparison))
    assert EXIT_STOP != EXIT_TARGET
