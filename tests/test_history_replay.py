"""Teste pentru history_replay.py: serii construite cu rezultat cunoscut (fără rețea)."""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import analyze
from data_manager import DataManager, DataManagerConfig
from history_replay import (
    ReplayResult,
    ReplaySetup,
    choose_horizon,
    compare_with_simulation,
    replay,
    replay_for_analysis,
    replay_lines,
    replay_tables,
)
from instrument import InstrumentConfig, build_plan
from pipeline import run_full_analysis
from simulation import SimulationConfig, Simulator
from sizing import TradeLevels


def series(values: np.ndarray | list[float], start: str = "2015-01-01") -> pd.Series:
    values = np.asarray(values, dtype=float)
    return pd.Series(values, index=pd.bdate_range(start, periods=values.size), name="Adj Close")


def geometric(n: int, daily: float, start: float = 100.0) -> np.ndarray:
    return start * (1 + daily) ** np.arange(n)


# --------------------------------- setup -------------------------------------- #
def test_setup_validation_and_from_levels() -> None:
    s = ReplaySetup.from_levels(200.0, 240.0, 180.0, 252, 5, "1y")
    assert s.target_pct == pytest.approx(0.20) and s.stop_pct == pytest.approx(0.10) and s.horizon_label == "1y"
    for bad in (dict(target_pct=0, stop_pct=0.1, horizon_bars=10), dict(target_pct=0.1, stop_pct=1, horizon_bars=10),
                dict(target_pct=0.1, stop_pct=0.1, horizon_bars=0), dict(target_pct=0.1, stop_pct=0.1, horizon_bars=5, step=0)):
        with pytest.raises(ValueError):
            ReplaySetup(**bad)
    with pytest.raises(ValueError, match="ținta"):
        ReplaySetup.from_levels(200.0, 190.0, 180.0, 10)
    with pytest.raises(ValueError, match="stopul"):
        ReplaySetup.from_levels(200.0, 240.0, 205.0, 10)


# ------------------------------ cazuri construite ------------------------------ #
def test_constant_rise_hits_target_in_same_number_of_bars() -> None:
    close = series(geometric(300, 0.01))
    r = replay(close, ReplaySetup(0.05, 0.05, horizon_bars=20, step=5))
    full = r.full
    k = math.ceil(math.log(1.05) / math.log(1.01))  # 1,01^5 = 1,051 ≥ 1,05
    assert r.ok and full.p_target == 1.0 and full.p_stop == 0.0 and full.p_expired == 0.0
    assert full.median_bars_target == k and set(r.bars_to_target.tolist()) == {k}
    n_entries = (300 - 1 - 20) // 5 + 1  # ancorat la ultima intrare completă (bara 279)
    assert full.n == n_entries and full.n_independent == math.ceil(n_entries / 4)  # 20 bare = 4 pași de 5
    assert full.independent == (1.0, 0.0, 0.0) and full.mdd_median == 0.0
    assert int(r.by_year.to_numpy().sum()) == n_entries


def test_sawtooth_always_stops() -> None:
    cycle = [1.01, 1.01, 1.01, 0.90]  # urcă cel mult +3%, apoi −10%: stopul de −5% vine înaintea țintei de +10%
    values = 100 * np.cumprod(np.tile(cycle, 60))
    r = replay(series(values), ReplaySetup(0.10, 0.05, horizon_bars=12, step=1))
    assert r.full.p_stop == 1.0 and r.full.p_target == 0.0 and r.full.median_bars_stop <= 4


def test_gap_over_stop_is_paid_in_full() -> None:
    values = np.r_[np.full(60, 100.0), np.full(60, 80.0)]  # gap de la 100 direct la 80, stopul e la 95
    r = replay(series(values), ReplaySetup(0.10, 0.05, horizon_bars=10, step=1))
    full = r.full
    assert full.stop_exit_return_median == pytest.approx(-0.20)  # ieșire la prima închidere dincolo: 80, nu 95
    assert full.mdd_p5 == pytest.approx(-0.20)
    stops = r.bars_to_stop
    assert stops.size == 10 and stops.min() == 1 and stops.max() == 10  # intrările din cele 10 bare dinaintea gap-ului


def test_flat_series_expires() -> None:
    r = replay(series(np.full(100, 50.0)), ReplaySetup(0.10, 0.10, horizon_bars=20, step=5))
    full = r.full
    assert full.p_expired == 1.0 and full.expiry_return_median == 0.0 and full.expiry_return_mean == 0.0
    assert full.median_bars_target is None and full.median_bars_stop is None and full.stop_exit_return_median is None


def test_subperiods_show_regime_change() -> None:
    n = 10 * 261
    fall = 5 * 261  # ultimii ~5 ani în scădere, înainte urcare
    values = np.r_[geometric(n - fall, 0.005), geometric(fall, -0.005, start=100 * 1.005 ** (n - fall))]
    close = series(values, start="2014-01-01")
    r = replay(close, ReplaySetup(0.05, 0.05, horizon_bars=30, step=5))
    last3 = r.period("ultimii 3 ani")
    full = r.full
    end = close.index[-1]
    assert last3.first_entry >= end - pd.Timedelta(days=round(3 * 365.25))
    assert last3.p_stop == 1.0 and full.p_target > 0.4 and full.n > r.period("ultimii 5 ani").n > last3.n
    assert set(r.by_year.columns) == {"target", "stop", "expired"}
    assert r.by_year.loc[2015, "target"] > 0 and r.by_year.loc[end.year - 1, "target"] == 0


def test_short_history_gives_message_not_exception() -> None:
    r = replay(series(np.full(10, 100.0)), ReplaySetup(0.1, 0.1, horizon_bars=20))
    assert not r.ok and "Istoric prea scurt" in r.message and "21" in r.message and r.periods == ()
    assert replay_lines(r) == [r.message]


def test_period_without_entries_is_reported_with_dashes() -> None:
    r = replay(series(geometric(200, 0.001)), ReplaySetup(0.5, 0.5, horizon_bars=50, step=5),
               periods=(("ultimele 10 zile", 10 / 365.25), ("tot istoricul", None)))
    empty = r.period("ultimele 10 zile")
    assert empty.n == 0 and empty.p_target is None and empty.mdd_median is None
    (_, head, rows), (_, head2, rows2) = replay_tables(r)
    assert rows[0][:3] == ["ultimele 10 zile", "0", "—"] and len(rows[0]) == len(head)
    assert rows2[0] == ["ultimele 10 zile"] + ["—"] * (len(head2) - 1)


def test_invalid_prices_are_dropped_with_warning() -> None:
    values = geometric(120, 0.002)
    values[[10, 11]] = np.nan
    r = replay(series(values), ReplaySetup(0.1, 0.1, horizon_bars=20))
    assert r.ok and r.n_bars == 118 and any("ignorate" in w for w in r.warnings)


# ---------------------------------- costuri ------------------------------------ #
def test_net_return_with_spread_matches_hand_calculation() -> None:
    close = series(geometric(120, 0.01))
    cfg = InstrumentConfig("shares", spread_pct=0.01)
    plan, _ = build_plan(cfg, 100.0, TradeLevels(target=105, stop=95), 252, capital=10_000, units=100)  # 10 000 EUR
    r = replay(close, ReplaySetup(0.05, 0.05, horizon_bars=20, step=5), plan=plan)
    expected = 1.01 ** 5 * (1 - 0.005) - (1 + 0.005)  # ieșire la țintă după 5 bare, jumătate de spread la fiecare capăt
    assert r.full.net.median == pytest.approx(expected) and r.full.net.p_closeout is None
    assert r.full.net.p_loss == 0.0 and r.full.net.instrument_label == "acțiuni reale"


def test_cfd_forced_closeout_in_replay() -> None:
    close = series(geometric(100, -0.02))  # −2% pe zi
    cfg = InstrumentConfig("cfd")
    plan, _ = build_plan(cfg, 100.0, TradeLevels(target=150, stop=70), 252, capital=1_000,
                         units=50)  # expunere maximă: 5 000 EUR la levier 5 (nu după risc)
    r = replay(close, ReplaySetup(0.5, 0.3, horizon_bars=20, step=1), plan=plan)
    # pierderea de ~11% din preț (≈ 55% din capital) declanșează închiderea înaintea stopului de −30%
    assert r.full.net.p_closeout == 1.0 and r.full.p_stop == 1.0
    (_, head, rows), _ = replay_tables(r)
    assert "Închidere forțată" in head and rows[-1][head.index("Închidere forțată")] == "100,0%"


# ------------------------------ comparația ------------------------------------- #
def _fake_sim(pt: float, ps: float, label: str = "1y"):  # type: ignore[no-untyped-def]
    h = SimpleNamespace(prob_target_first=pt, prob_stop_first=ps)
    return SimpleNamespace(models={"gbm": SimpleNamespace(horizons={label: h})})


def _result_with(p_target: float, p_stop: float) -> ReplayResult:
    from history_replay import OutcomeStats

    full = OutcomeStats("all", pd.Timestamp("2000-01-03"), pd.Timestamp("2020-01-01"), 100, 20,
                        p_target, p_stop, 1 - p_target - p_stop)
    return ReplayResult(ReplaySetup(0.2, 0.1, 252, 5, "1y"), 5000, pd.Timestamp("2000-01-03"),
                        pd.Timestamp("2021-01-01"), (full,))


@pytest.mark.parametrize(("sim_pt", "hist_pt", "verdict"), [
    (0.50, 0.30, "mai optimistă decât istoricul cu 20,0 pp"),
    (0.30, 0.45, "mai pesimistă decât istoricul cu 15,0 pp"),
    (0.40, 0.39, "apropiate (diferență 1,0 pp)"),
])
def test_comparison_verdict(sim_pt: float, hist_pt: float, verdict: str) -> None:
    cmp = compare_with_simulation(_result_with(hist_pt, 0.3), _fake_sim(sim_pt, 0.3))
    assert verdict in cmp.sentence and cmp.diff_target == pytest.approx(sim_pt - hist_pt)
    assert cmp.sim_mean[2] == pytest.approx(1 - sim_pt - 0.3)


def test_comparison_needs_levels_and_matching_horizon() -> None:
    assert compare_with_simulation(_result_with(0.3, 0.3), _fake_sim(0.3, 0.3, label="6m")) is None
    no_levels = SimpleNamespace(models={"gbm": SimpleNamespace(horizons={"1y": SimpleNamespace(
        prob_target_first=None, prob_stop_first=None)})})
    assert compare_with_simulation(_result_with(0.3, 0.3), no_levels) is None


def test_choose_horizon_and_impossible_levels() -> None:
    rng = np.random.default_rng(1)
    close = series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 900))))
    spot = float(close.iloc[-1])
    cfg = SimulationConfig(n_paths=200, horizons={"1m": 1 / 12, "3m": 0.25})
    sim = Simulator(cfg).run(close, TradeLevels(target=spot * 1.1, stop=spot * 0.95))
    assert choose_horizon(sim, None, "1y") == "3m" and choose_horizon(sim, None, "1m") == "1m"
    with pytest.raises(ValueError):
        choose_horizon(sim, "2y", None)
    r = replay_for_analysis(close, sim, focus="3m")
    assert r.ok and r.setup.horizon_bars == 63 and r.setup.target_pct == pytest.approx(0.1)
    cmp = compare_with_simulation(r, sim)
    assert cmp is not None and set(cmp.by_model) == set(sim.models)
    beyond = Simulator(cfg).run(close, TradeLevels(target=spot * 0.9, stop=spot * 0.8))  # ținta sub preț
    bad = replay_for_analysis(close, beyond)
    assert not bad.ok and "ținta" in bad.message


# ----------------------------- integrare analiză ------------------------------- #
class FakeProvider:
    name = "fake"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(3)
        idx = pd.bdate_range("2016-01-01", periods=1600)
        close = 100 * np.exp(np.cumsum(rng.standard_t(5, len(idx)) * 0.012 + 0.0003))
        df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                           "Adj Close": close, "Volume": 1_000_000.0}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


def _manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


SIM = SimulationConfig(n_paths=300, chunk_size=300, horizons={"3m": 0.25, "1y": 1.0})


@pytest.mark.slow
def test_pipeline_adds_replay_section_report_and_prompt(tmp_path: Path) -> None:
    dm = _manager(tmp_path)
    last = float(dm.load("X").frame["Adj Close"].iloc[-1])
    res = run_full_analysis("X", dm, levels=TradeLevels(last, last * 1.2, last * 0.9), sim_config=SIM,
                            out_dir=tmp_path / "out", copy_prompt=False, instrument=InstrumentConfig("shares", spread_pct=0.001),
                            capital=10_000)
    assert res.replay is not None and res.replay.ok and res.replay.setup.horizon_label == "1y"
    assert res.replay.full.net is not None and res.replay_comparison is not None
    html = res.html_path.read_text(encoding="utf-8")
    # 7 grafice în „Detaliat” + graficul din „Simplu” (misiunea 27)
    assert "Istoric: același setup rejucat pe date reale" in html and html.count("data:image/png;base64,") == 8
    assert "Comparație cu simularea" in html and "nu sunt observații independente" in html.replace("NU", "nu")
    assert "## Istoric: același setup rejucat pe date reale" in res.prompt and res.replay_comparison.sentence in res.prompt


@pytest.mark.slow
def test_pipeline_replay_off_or_without_levels(tmp_path: Path) -> None:
    dm = _manager(tmp_path)
    last = float(dm.load("X").frame["Adj Close"].iloc[-1])
    off = run_full_analysis("X", dm, levels=TradeLevels(last, last * 1.2, last * 0.9), sim_config=SIM,
                            out_dir=tmp_path / "a", copy_prompt=False, replay=False)
    assert off.replay is None and "rejucat" not in off.html_path.read_text(encoding="utf-8")
    none = run_full_analysis("X", dm, levels=TradeLevels(last, last * 1.2), sim_config=SIM, out_dir=tmp_path / "b",
                             copy_prompt=False)
    assert none.replay is None


@pytest.mark.slow
def test_analyze_cli_replay_options(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    rng = np.random.default_rng(4)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.012, 1500)))
    pd.DataFrame({"Date": pd.bdate_range("2019-01-01", periods=1500), "Open": close, "High": close, "Low": close,
                  "Close": close}).to_csv(csv_dir / "ABC.DE.csv", index=False)
    last = close[-1]
    base = ["ABC.DE", "--csv-dir", str(csv_dir), "--cache-dir", str(tmp_path / "cache"), "--out-dir", str(tmp_path / "out"),
            "--paths", "200", "--horizons", "3m,1y", "--no-clipboard", "--no-journal",
            "--entry", f"{last:.4f}", "--target", f"{last * 1.15:.4f}", "--stop", f"{last * 0.92:.4f}"]
    assert analyze.main([*base, "--replay-step", "10"]) == 0
    out = capsys.readouterr().out
    assert "Rejucare istorică (1y" in out and "Simularea" in out
    assert analyze.main([*base, "--replay-horizon", "2y"]) == 1
    assert "--replay-horizon" in capsys.readouterr().err
    assert analyze.main([*base, "--no-replay"]) == 0
    assert "Rejucare" not in capsys.readouterr().out


def test_unsorted_or_duplicated_index_is_normalized() -> None:
    close = series(geometric(300, 0.01))
    messy = pd.concat([close.iloc[150:], close.iloc[:150], close.iloc[[10]]])  # dezordonat + o dată dublată
    setup = ReplaySetup(0.05, 0.05, horizon_bars=20, step=5)
    a, b = replay(close, setup), replay(messy, setup)
    assert b.ok and b.n_bars == a.n_bars == 300
    assert (b.full.n, b.full.p_target, b.full.median_bars_target) == (a.full.n, a.full.p_target, a.full.median_bars_target)
    assert b.by_year.equals(a.by_year)
