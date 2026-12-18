"""Teste pentru sensibilitatea la derivă (simulation.scenarios, sensitivity.py) și integrarea ei. Fără rețea."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
import scan
import services
from data_manager import DataManager, DataManagerConfig
from garch_exact import EXACT_GARCH, SKIP_REASON, exact_garch
from instrument import InstrumentConfig, build_plan, make_path_hook
from pipeline import run_full_analysis
from scan import ScanRow, ScanSettings, scenario_ranking
from sensitivity import BACKTEST_NOTE, ScenarioRow, Sensitivity, sensitivity_lines, summarize, table_rows
from simulation import SCENARIO_ORDER, SimulationConfig, Simulator, scenario_rates
from sizing import TradeLevels

RATES = {"zero": 0.0, "risk_free": 0.02, "moderat": 0.05}


def series(seed: int = 5, n: int = 1600) -> pd.Series:
    rng = np.random.default_rng(seed)
    v = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.013, n)))
    return pd.Series(v, index=pd.bdate_range("2019-01-01", periods=n))


class FakeProvider:
    name = "fake"

    def fetch(self, symbol, start, end, interval):
        s = series(seed=sum(map(ord, symbol)), n=1400)
        df = pd.DataFrame({"Open": s, "High": s, "Low": s, "Close": s, "Adj Close": s, "Volume": 1.0}, index=s.index)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


def _cfd_run(drift: str, scenarios: dict[str, float] | None):
    close = series()
    spot = float(close.iloc[-1])
    levels = TradeLevels(spot, spot * 1.2, spot * 0.9)
    cfg = SimulationConfig(n_paths=600, chunk_size=250, drift_mode=drift, risk_free_rate=0.03, seed=11)
    cfd = InstrumentConfig("cfd", spread_pct=0.001, leverage=5, financing_annual_rate=0.07)
    # cantitatea de dinaintea dimensionării după risc (tot capitalul × levier), ca valorile „de aur” să rămână comparabile
    units = math.floor(10000 * 5 / (spot * (1 + 0.0005)) / cfd.lot_size + 1e-9) * cfd.lot_size
    plan, _ = build_plan(cfd, spot, levels, 252, capital=10000, units=units)
    return Simulator(cfg).run(close, levels, path_hook=make_path_hook(plan), scenarios=scenarios)


# ------------------------------- regresie ------------------------------- #
#: Valori produse de versiunea dinaintea sensibilității (commit 94426ec), aceeași configurație ca `_cfd_run`:
#: mediană, P5, P95, P(pierdere), CVaR, MDD P5, P(țintă înainte de stop), P(stop înainte de țintă), Σ randamente,
#: Σ randamente nete (CFD).
#: Misiunea 4 (B1, MODEL_VERSION 2): intrările bootstrap / GARCH și medianele pe modele care le conțin au fost
#: regenerate (compensatorul de derivă zero: bootstrap −σ²_eff/2 cu autocovarianța blocurilor, GARCH −σ_t²/2
#: condiționat); GBM, planul, rejucarea și riscul istoric au rămas identice (verificat înainte de regenerare).
GOLDEN = {
    ("zero", "gbm", "1y"): (-0.02040267173087068, -0.29985949999188777, 0.3705974316101896, 0.545, -0.3521662568452958,
                            -0.3668682123572733, 0.29333333333333333, 0.6, -0.43944052686865165, -89.58035514386813),
    ("zero", "garch", "6m"): (
        -0.01102087901964277, -0.23685267267047622, 0.26231318142600807, 0.5333333333333333, -0.2711270154800495,
        -0.275369193230508, 0.16, 0.435, -0.3782519459018363, -72.14892020700199
    ),
    ("risk_free", "bootstrap", "1y"): (
        0.00287078583859135, -0.2791487422705853, 0.4210070034878074, 0.49166666666666664, -0.3404504691827616,
        -0.35333495135809784, 0.32, 0.5533333333333333, 18.513373160802868, -62.95388718798667
    ),
}


#: Misiunile 23 și 49: estimarea GJR-GARCH-t pe o serie i.i.d. e prost condiționată, deci valorile „de aur” ale GARCH
#: (bit cu bit) depind de calculator (biblioteca C, procesorul): verificate exact doar unde au fost produse
#: (`garch_exact.EXACT_GARCH`, altfel cazul e sărit cu motiv). GBM și bootstrap rămân verificate exact peste tot.
@pytest.mark.parametrize("key", list(GOLDEN), ids="-".join)
@pytest.mark.parametrize("with_scenarios", [False, True])
def test_chosen_drift_results_identical_to_previous_version(with_scenarios: bool, key: tuple[str, str, str]) -> None:
    drift, model, h = key
    if model == "garch" and not EXACT_GARCH:
        pytest.skip(SKIP_REASON)
    rep = _cfd_run(drift, RATES if with_scenarios else None)
    m = rep.models[model]
    s = m.horizons[h]
    got = (s.median, s.percentiles[5], s.percentiles[95], s.prob_loss, s.cvar, s.mdd_p5, s.prob_target_first,
           s.prob_stop_first, float(np.sum(s.returns)), float(np.sum(m.path_outputs[h]["net_return"])))
    assert got == pytest.approx(GOLDEN[key], rel=1e-12, abs=1e-12)


def test_exact_garch_rule() -> None:
    """Misiunea 49: exactitatea GARCH e a calculatorului autorului (Windows, în afara unui CI), nu a oricărui Windows."""
    assert exact_garch({}, "win32") is True
    assert exact_garch({}, "linux") is False
    assert exact_garch({"GITHUB_ACTIONS": "true"}, "win32") is False
    assert exact_garch({"CI": "true"}, "win32") is False
    assert exact_garch({"CI": "false", "GITHUB_ACTIONS": ""}, "win32") is True
    assert exact_garch({"QUANT_RISK_EXACT_GARCH": "0"}, "win32") is False
    assert exact_garch({"QUANT_RISK_EXACT_GARCH": "1", "GITHUB_ACTIONS": "true"}, "linux") is True
    assert exact_garch({"QUANT_RISK_EXACT_GARCH": "da"}, "win32") is True  # altă valoare: regula obișnuită


def test_scenarios_do_not_change_any_main_output() -> None:
    a, b = _cfd_run("zero", None), _cfd_run("zero", RATES)
    for name in a.models:
        for h in a.models[name].horizons:
            x, y = a.models[name].horizons[h], b.models[name].horizons[h]
            assert np.array_equal(x.returns, y.returns) and x.prob_drawdown == y.prob_drawdown
            assert np.array_equal(a.models[name].path_outputs[h]["net_return"], b.models[name].path_outputs[h]["net_return"])
        assert all(np.array_equal(a.models[name].fan.prices[p], b.models[name].fan.prices[p]) for p in a.models[name].fan.prices)
    assert not a.scenario_rates and b.scenario_rates == RATES


# ------------------------------- aceleași șocuri, monotonie ------------------------------- #
def test_same_shocks_between_scenarios_and_reuse_of_chosen_drift() -> None:
    rep = _cfd_run("zero", RATES)
    ppy = rep.config.periods_per_year
    for name, m in rep.models.items():
        for h, s in m.horizons.items():
            z = m.scenarios["zero"][h]  # aceeași derivă ca simularea principală: exact aceleași traiectorii
            assert (z.median, z.p5, z.p95, z.prob_loss, z.prob_target_first) == (
                s.median, s.percentiles[5], s.percentiles[95], s.prob_loss, s.prob_target_first)
            # aceleași șocuri: fiecare traiectorie e înmulțită cu exp(Δ·pași), deci și orice cuantilă a raportului
            factor = math.exp(math.log1p(0.05) / ppy * s.steps)
            assert 1 + m.scenarios["moderat"][h].median == pytest.approx((1 + s.median) * factor, rel=1e-9)
            assert 1 + m.scenarios["moderat"][h].p5 == pytest.approx((1 + s.percentiles[5]) * factor, rel=1e-9)
    rf = _cfd_run("risk_free", {"risk_free": 0.03})  # deriva aleasă e risk_free cu aceeași rată → refolosită
    for m in rf.models.values():
        for h, s in m.horizons.items():
            assert m.scenarios["risk_free"][h].median == s.median
            assert m.scenario_outputs["risk_free"][h] is m.path_outputs[h]


def test_higher_drift_lowers_prob_loss_and_raises_median() -> None:
    rep = _cfd_run("zero", RATES)
    for name, m in rep.models.items():
        for h in m.horizons:
            sc = [m.scenarios[k][h] for k in SCENARIO_ORDER]
            assert sc[0].prob_loss >= sc[1].prob_loss >= sc[2].prob_loss, (
                f"{name} {h} P(pierdere) {dict(zip(SCENARIO_ORDER, [s.prob_loss for s in sc]))}")
            assert sc[0].median < sc[1].median < sc[2].median, (
                f"{name} {h} mediana {dict(zip(SCENARIO_ORDER, [s.median for s in sc]))}")
            assert sc[0].prob_target_first <= sc[1].prob_target_first <= sc[2].prob_target_first, (  # type: ignore[operator]
                f"{name} {h} P(țintă întâi) {dict(zip(SCENARIO_ORDER, [s.prob_target_first for s in sc]))}")
            nets = [np.median(m.scenario_outputs[k][h]["net_return"]) for k in SCENARIO_ORDER]
            assert nets[0] <= nets[1] <= nets[2], f"{name} {h} mediana netă {dict(zip(SCENARIO_ORDER, nets))}"
    # pe 600 de traiectorii diferența GARCH (−0,015) e sub o eroare standard: decisă de parametrii estimați, deci de
    # calculator (misiunea 49) → GARCH doar cu EXACT_GARCH; gbm și bootstrap nu depind de estimare
    checked = [name for name in rep.models if name != "garch" or EXACT_GARCH]
    long = [rep.models[name].scenarios["moderat"]["2y"].prob_loss - rep.models[name].scenarios["moderat"]["1m"].prob_loss
            for name in checked]
    loss = {name: (m.scenarios["moderat"]["1m"].prob_loss, m.scenarios["moderat"]["2y"].prob_loss)
            for name, m in rep.models.items()}
    detail = "; ".join(f"{name}: 1m={p1!r}, 2y={p2!r}, 2y-1m={p2 - p1!r}" for name, (p1, p2) in loss.items())
    # cu creștere pozitivă, P(pierdere) scade cu orizontul
    assert all(x < 0 for x in long), (
        f"moderat: P(pierdere) la 2y nu e sub cea de la 1m pe toate modelele verificate ({', '.join(checked)}): {detail}")


# ------------------------------- validare ------------------------------- #
def test_parameter_validation(manager: DataManager, tmp_path: Path) -> None:
    assert scenario_rates(0.0) == {"zero": 0.0, "risk_free": 0.02, "moderat": 0.05}  # rf = 0 → 2%
    assert scenario_rates(0.035, 0.07)["risk_free"] == 0.035
    for bad in (5.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="fracție anuală"):
            scenario_rates(0.0, bad)
    with pytest.raises(ValueError):
        Simulator(SimulationConfig(n_paths=100)).run(series(), scenarios={"x": float("nan")})
    with pytest.raises(ValueError, match="Deriva moderată"):
        services.AnalysisParams(moderate_drift=2.0).validate()
    with pytest.raises(ValueError):
        ScanSettings(sensitivity=True, moderate_drift=-1.5)
    with pytest.raises(ValueError):
        run_full_analysis("AAA", manager, sim_config=SimulationConfig(n_paths=100), out_dir=tmp_path,
                          copy_prompt=False, moderate_drift=3.0)


# ------------------------------- raport, prompt, CLI ------------------------------- #
@pytest.mark.slow
def test_report_and_prompt_have_sensitivity_with_and_without_levels(manager: DataManager, tmp_path: Path) -> None:
    sim = SimulationConfig(n_paths=300, horizons={"3m": 0.25, "1y": 1.0})
    last = float(manager.load("AAA").frame["Adj Close"].iloc[-1])
    res = run_full_analysis("AAA", manager, levels=TradeLevels(last, last * 1.15, last * 0.9), sim_config=sim,
                            out_dir=tmp_path / "a", copy_prompt=False, instrument=InstrumentConfig("shares", spread_pct=0.002),
                            capital=10_000)
    html = res.html_path.read_text(encoding="utf-8")
    assert res.sensitivity is not None and res.sensitivity.has_levels and res.sensitivity.has_net
    assert "Cât depinde rezultatul de ipoteza de derivă" in html and BACKTEST_NOTE in html
    assert "P(țintă înainte de stop)" in html and "pragul de echilibru după costuri este" in html
    assert "moderat (+5%/an, ipoteză)" in html
    assert "rata fără risc (2%/an)" in html and "nu depinde de derivă" in html
    # 7 grafice + cel din „Simplu” (misiunea 27)
    assert html.count("data:image/png;base64,") == 8 and html.count('<div class="pair">') == 1
    assert "## Sensibilitate la ipoteza de derivă" in res.prompt and "P(țintă înainte de stop) la 1y: zero " in res.prompt
    nocost = run_full_analysis("AAA", manager, sim_config=sim, out_dir=tmp_path / "n", copy_prompt=False,
                               instrument=InstrumentConfig("shares"))  # fără costuri: netul = brutul, nu se repetă
    assert nocost.sensitivity is not None and not nocost.sensitivity.has_net
    exits = run_full_analysis("AAA", manager, levels=TradeLevels(last, last * 1.15, last * 0.9), sim_config=sim,
                              out_dir=tmp_path / "e", copy_prompt=False, instrument=InstrumentConfig("shares"))
    assert exits.sensitivity is not None and exits.sensitivity.has_net and exits.sensitivity.break_even is None
    assert "după ieșirile la țintă/stop și costuri" in exits.prompt and "break-even" not in "\n".join(
        sensitivity_lines(exits.sensitivity, "1y"))  # fără costuri: netul diferă doar prin ieșiri
    plain = run_full_analysis("AAA", manager, sim_config=sim, out_dir=tmp_path / "b", copy_prompt=False)
    head, _ = table_rows(plain.sensitivity)  # type: ignore[arg-type]
    assert not any(h.startswith(("P(țintă", "P(pierdere netă", "Mediană netă")) for h in head)
    assert "Cât depinde rezultatul" in plain.html_path.read_text(encoding="utf-8")
    off = run_full_analysis("AAA", manager, sim_config=sim, out_dir=tmp_path / "c", copy_prompt=False, sensitivity=False)
    assert off.sensitivity is None and not off.simulation.scenario_rates
    assert "Cât depinde rezultatul" not in off.html_path.read_text(encoding="utf-8")
    assert "Sensibilitate la ipoteza de derivă" not in off.prompt
    assert off.simulation.models["gbm"].horizons["1y"].median == plain.simulation.models["gbm"].horizons["1y"].median


@pytest.mark.slow
def test_analyze_cli_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manager: DataManager,
                           capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    base = ["AAA", "--paths", "200", "--horizons", "6m,1y", "--out-dir", str(tmp_path / "out"), "--no-clipboard",
            "--no-journal"]
    assert analyze.main(base + ["--drift-moderate", "0.08"]) == 0
    html = next((tmp_path / "out").glob("AAA_*.html")).read_text(encoding="utf-8")
    assert "moderat (+8%/an, ipoteză)" in html
    assert analyze.main(base + ["--no-sensitivity"]) == 0
    assert "Cât depinde rezultatul" not in next((tmp_path / "out").glob("AAA_*.html")).read_text(encoding="utf-8")
    assert analyze.main(base + ["--drift-moderate", "5"]) == 1
    assert "fracție anuală" in capsys.readouterr().err


# ------------------------------- text ------------------------------- #
def _sens(ptf: dict[str, float], loss: dict[str, float], threshold: float = 0.4) -> Sensitivity:
    rows = [ScenarioRow(s, "1y", 1.0, 0.01 * i, -0.2 + 0.01 * i, 0.3 + 0.01 * i, loss[s], ptf[s], None, None)
            for i, s in enumerate(SCENARIO_ORDER)]
    return Sensitivity(dict(RATES), "zero", rows, ["1y"], True, False, threshold=threshold, threshold_after_costs=True)


def test_lines_use_the_real_breakeven_threshold_not_a_fixed_one() -> None:
    changes = "\n".join(sensitivity_lines(_sens({"zero": 0.35, "risk_free": 0.38, "moderat": 0.45},
                                                {"zero": 0.53, "risk_free": 0.51, "moderat": 0.46}, 0.371), "1y"))
    assert ("P(țintă înainte de stop) la 1y: zero 35,0%, rata fără risc 38,0%, moderat 45,0%; pragul de echilibru după "
            "costuri este 37,1%; setup-ul e peste prag în scenariile: rata fără risc și moderat; sub prag în: zero — "
            "avantajul depinde de presupunerea de creștere.") in changes
    assert "P(pierdere) depășește P(câștig) doar cu: zero și rata fără risc" in changes
    stable = "\n".join(sensitivity_lines(_sens({"zero": 0.45, "risk_free": 0.47, "moderat": 0.5},
                                               {"zero": 0.55, "risk_free": 0.54, "moderat": 0.52}, 0.42), "1y"))
    assert "setup-ul e peste prag în toate scenariile." in stable and "în toate scenariile: concluzia" in stable
    low = "\n".join(sensitivity_lines(_sens({"zero": 0.1, "risk_free": 0.1, "moderat": 0.2}, {k: 0.4 for k in RATES},
                                            0.33), "1y"))
    assert "setup-ul e sub prag în toate scenariile." in low
    all_text = changes + stable + low
    assert "recomand" not in all_text.lower()
    # pragul vine din cifre, nu dintr-o constantă: același setup cu alt prag schimbă concluzia
    other = "\n".join(sensitivity_lines(_sens({"zero": 0.35, "risk_free": 0.38, "moderat": 0.45},
                                              {k: 0.5 for k in RATES}, 0.30), "1y"))
    assert "peste prag în toate scenariile" in other and "40%" not in all_text + other


def test_summarize_takes_median_of_models() -> None:
    rep = _cfd_run("zero", RATES)
    sens = summarize(rep)
    assert sens is not None and sens.scenarios == list(SCENARIO_ORDER) and sens.has_levels and sens.has_net
    row = sens.row("moderat", "1y")
    vals = sorted(m.scenarios["moderat"]["1y"].prob_loss for m in rep.models.values())
    assert row is not None and row.prob_loss == vals[1]
    assert summarize(_cfd_run("zero", None)) is None


# ------------------------------- scanare ------------------------------- #
def _row(sym: str, zero: float, moderat: float) -> ScanRow:
    r = ScanRow(sym, sym, pd.Timestamp("2026-01-01"), 1.0, 0.2, -0.1, -0.2, 0.0, 0.2, zero, -0.3, -0.3, 0.0, 0.0,
                ("gbm",), {}, ())
    r.scenarios = {"zero": {"prob_loss": zero}, "risk_free": {"prob_loss": (zero + moderat) / 2},
                   "moderat": {"prob_loss": moderat}}
    return r


def test_scenario_ranking_marks_top3_changes() -> None:
    rows = [_row("A", 0.40, 0.30), _row("B", 0.41, 0.36), _row("C", 0.42, 0.35), _row("D", 0.45, 0.31)]
    summary = scenario_ranking(rows, "prob_loss")
    assert "cu derivă zero: A, B, C; cu derivă moderată: A, D, C — grupul se schimbă" in summary[0]
    by = {r.symbol: r for r in rows}
    assert by["B"].rank_note == "iese din primele 3 cu derivă moderată (loc 2 → 4)"
    assert by["D"].rank_note == "intră în primele 3 cu derivă moderată (loc 4 → 2)"
    assert by["A"].rank_note is None
    same = [_row("A", 0.40, 0.30), _row("B", 0.41, 0.31), _row("C", 0.42, 0.32), _row("D", 0.45, 0.40)]
    assert "aceleași simboluri" in scenario_ranking(same, "vol")[0]  # cheie fără scenarii → P(pierdere)


def test_scan_cli_sensitivity_columns(tmp_path: Path, manager: DataManager, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scan, "build_data_manager", lambda *a, **k: manager)
    argv = ["--symbols", "AAA.US,BBB.US,CCC.DE,DDD.DE", "--out-dir", str(tmp_path / "out"), "--cache-dir",
            str(tmp_path / "c"), "--paths", "300", "--sensitivity"]
    assert scan.main(argv) == 0
    csv = pd.read_csv(next((tmp_path / "out").glob("scan_*.csv")))
    assert {"prob_loss_zero", "prob_loss_moderat", "rank_zero", "rank_moderat", "rank_change"} <= set(csv.columns)
    ok = csv[csv.status == "ok"]
    assert (ok.prob_loss_zero == ok.prob_loss).all() and (ok.prob_loss_moderat < ok.prob_loss_zero).all()
    html = next((tmp_path / "out").glob("scan_*.html")).read_text(encoding="utf-8")
    assert "P(pierdere) 1y: zero → moderat" in html and "Primele 3 după P(pierdere)" in html
    plain = tmp_path / "plain"
    assert scan.main(["--symbols", "AAA.US", "--out-dir", str(plain), "--cache-dir", str(tmp_path / "c"),
                      "--paths", "300"]) == 0
    assert "prob_loss_zero" not in pd.read_csv(next(plain.glob("scan_*.csv"))).columns


# ------------------------------- aplicație (logica) ------------------------------- #
def test_services_summary_and_frame(manager: DataManager, tmp_path: Path) -> None:
    res = run_full_analysis("AAA", manager, sim_config=SimulationConfig(n_paths=200, horizons={"1y": 1.0}),
                            out_dir=tmp_path, copy_prompt=False)
    summary = services.summarize_result(res, "1y")
    assert [r["scenario"] for r in summary["sensitivity"]] == list(SCENARIO_ORDER) and summary["sensitivity_lines"]
    frame = services.sensitivity_frame(summary)
    assert list(frame.columns) == ["Scenariu de derivă", "Mediană %", "P(pierdere) %"]  # fără niveluri și costuri
    assert frame["P(pierdere) %"].is_monotonic_decreasing


def test_table_has_no_negative_zero() -> None:
    """Regresie: o mediană de −0,00001 apărea ca „-0.0%” (formatarea raportului nu rotunjea la zero)."""
    rows = [ScenarioRow(s, "1m", 1 / 12, -1e-6, -0.1, 0.1, 0.5, None, None, None) for s in SCENARIO_ORDER]
    _, cells = table_rows(Sensitivity(dict(RATES), "zero", rows, ["1m"], False, False))
    assert all(c[2] == "+0,0%" for c in cells) and not any("-0,0%" in x for c in cells for x in c)


def test_report_percent_formatting_has_no_negative_zero() -> None:
    """Regresie: formatarea comună a rapoartelor (scanare, raport) afișa „-0.0%” pentru valori ca −0,00001."""
    from report_builder import _pct

    assert _pct(-1e-6) == "+0,0%" and _pct(-0.0004) == "+0,0%" and _pct(-0.0006) == "-0,1%"
    assert _pct(-4e-5, 2) == "+0,00%" and _pct(-2e-6, 1, False) == "0,0%"
