"""Etapele B2 și B3 (misiunea 4).

B2: rapoartele de decizie folosesc implicit 20 000 de traiectorii/model; ``--fast`` = 5 000, marcat „estimare
grosieră”; eroarea Monte Carlo apare lângă EV și lângă probabilități (√(p(1−p)/n) pentru o probabilitate).

B3: prețul ajustat creditează dividendul BRUT; reținerea brokerului (CFD long: rata din profil × randamentul) se scade
zilnic din P&L, deci intră în EV și în prag. Înainte era doar informativă (EV-ul o ignora)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

import analyze
from instrument import EXIT_TARGET, ExecutionPlan, InstrumentConfig, execute_paths
from simulation import DECISION_PATHS, ROUGH_PATHS, mc_prob_se
from tests.test_start_price import Provider
from i18n import format_value as fv  # formatul afișat (limba română în teste)

BROKERS = Path(__file__).resolve().parents[1] / "brokers"


def test_decision_reports_use_20000_paths_and_fast_is_marked_rough() -> None:
    p = analyze.build_parser()
    assert p.parse_args(["SAP.DE"]).paths == DECISION_PATHS == 20_000
    assert p.parse_args(["SAP.DE", "--fast"]).fast and ROUGH_PATHS == 5_000
    assert mc_prob_se(0.5, 20_000) == pytest.approx(math.sqrt(0.25 / 20_000))


def test_probabilities_and_ev_carry_the_monte_carlo_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from data_manager import DataManager, DataManagerConfig

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: dm)
    args = analyze.build_parser().parse_args([
        "SAP.DE", "--target", "240", "--stop", "188", "--capital", "10000", "--instrument", "cfd", "--spread-pct",
        "0.003", "--paths", "400", "--horizons", "3m,1y", "--no-replay", "--no-sensitivity", "--no-journal",
        "--no-clipboard", "--out-dir", str(tmp_path)])
    res = analyze.run(args, out=lambda _: None)
    assert any(n.startswith("Estimare grosieră: 400 de traiectorii/model") for n in res.notices)
    p = float(np.median([m.horizons["1y"].prob_target_first for m in res.simulation.models.values()]))
    se = mc_prob_se(p, 400)
    assert f"{fv(p * 100, '.1f')}% ± {fv(se * 100, '.1f')} pp" in res.prompt  # lângă P(țintă înainte de stop)
    assert "± " in res.prompt.split("Valoarea așteptată netă per tranzacție la 1y")[1].split("\n")[0]  # lângă EV
    assert "Eroarea Monte Carlo a unei probabilități din tabel: cel mult ±2,5 pp" in res.prompt  # 0,5/√400


def test_dividend_tax_is_a_daily_cost_in_ev() -> None:
    cfg = InstrumentConfig("cfd", spread_pct=0.002, leverage=5.0)
    ratio = np.exp(np.cumsum(np.random.default_rng(4).normal(0, 0.012, (2000, 252)), axis=1))
    base = ExecutionPlan(instrument=cfg, capital=10_000.0, units=50.0, spot=100.0, target_ratio=1.15, stop_ratio=0.9,
                         periods_per_year=252)
    taxed = ExecutionPlan(**{**base.__dict__, "dividend_tax_rate": 0.012 * 0.17125})
    a, b = execute_paths(ratio, base, {"1y": 252})["1y"], execute_paths(ratio, taxed, {"1y": 252})["1y"]
    assert np.array_equal(a["exit_code"], b["exit_code"])  # ieșirile nu se schimbă
    held = b["bars_held"]
    # taxa = rata / 252 × valoarea poziției la fiecare închidere până la ieșire
    expected = np.array([0.012 * 0.17125 / 252 * 5000.0 * ratio[i, :held[i]].sum() for i in range(ratio.shape[0])])
    assert np.allclose(a["pnl"] - b["pnl"], expected, rtol=1e-12)
    assert np.allclose(b["dividend_tax"], expected, rtol=1e-12) and not a["dividend_tax"].any()
    win = (b["exit_code"] == EXIT_TARGET)
    assert (b["pnl"][win] < a["pnl"][win]).all()  # pragul (din P&L-ul mediu la țintă / stop) include reținerea


def test_cfd_analysis_deducts_the_profile_withholding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from data_manager import DataManager, DataManagerConfig

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: dm)
    common = ["SAP.DE", "--target", "240", "--stop", "188", "--capital", "10000", "--instrument", "cfd",
              "--broker", "example", "--brokers-dir", str(BROKERS), "--broker-max-age-days", "36500",
              "--no-compare-shares", "--paths", "300", "--horizons", "1y", "--no-replay", "--no-sensitivity",
              "--no-journal", "--no-clipboard"]
    with_div = analyze.run(analyze.build_parser().parse_args(
        common + ["--dividend-yield-pct", "0.02", "--out-dir", str(tmp_path / "a")]), out=lambda _: None)
    plan = with_div.execution.plan
    assert plan.dividend_tax_rate == pytest.approx(0.25 * 0.02)  # example: DE 25% din echivalentul dividendului
    s = with_div.execution.stats["gbm"]["1y"]
    assert s.mean_dividend_tax > 0 and s.mean_dividend_tax <= s.mean_cost_other + 1e-9
    assert "se scade uniform pe an" in with_div.prompt  # misiunea 5: fără date ex-dividend (randament dat manual)
