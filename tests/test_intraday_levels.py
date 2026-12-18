"""Teste pentru ținta/stopul verificate intraday: rejucarea pe High/Low/Open, podul brownian din simulare, consecvența
(jurnal, raport, prompt, CLI). Fără rețea."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

import analyze
import journal
import scan
import services
from breakeven_drift import ev_at
from data_manager import DataManager, DataManagerConfig
from garch_exact import EXACT_GARCH, SKIP_REASON
from history_replay import ReplaySetup, replay
from instrument import EXIT_STOP, EXIT_TARGET, InstrumentConfig, build_plan, make_path_hook
from level_modes import mode_rows, replay_pair
from pipeline import build_configs, run_full_analysis
from simulation import SimulationConfig, Simulator, _garch_shocks, bridge_touch
from sizing import TradeLevels


# --------------------------------------------------------------------------- #
# Rejucarea istorică pe High/Low/Open
# --------------------------------------------------------------------------- #
N_BARS, H, SPECIAL = 30, 10, 15  # intrările 0..19; bara 15 e în fereastra intrărilor 5..14 → 10 din 20


def flat_case(**special: float) -> tuple[pd.Series, pd.DataFrame]:
    """Închideri constante 100; bara ``SPECIAL`` are Open/High/Low date (închiderea rămâne 100)."""
    idx = pd.bdate_range("2020-01-01", periods=N_BARS)
    close = pd.Series(100.0, index=idx, name="Adj Close")
    frame = pd.DataFrame({"Open": 100.0, "High": 100.0, "Low": 100.0, "Close": 100.0, "Adj Close": 100.0}, index=idx)
    for col, value in special.items():
        frame.loc[idx[SPECIAL], col] = value
    return close, frame


SETUP = ReplaySetup(target_pct=0.10, stop_pct=0.05, horizon_bars=H, step=1)


def both(close: pd.Series, frame: pd.DataFrame, setup: ReplaySetup = SETUP):  # type: ignore[no-untyped-def]
    return (replay(close, setup, ohlc=frame, levels_mode="close"),
            replay(close, setup, ohlc=frame, levels_mode="intraday"))


def test_bar_touches_stop_intraday_but_closes_above() -> None:
    c, i = both(*flat_case(Low=94.0))
    assert c.levels_mode == "close" and i.levels_mode == "intraday"
    assert c.full.n == i.full.n == 20
    assert c.full.p_stop == 0.0 and c.full.p_expired == 1.0  # pe închideri: nimic
    assert i.full.p_stop == pytest.approx(0.5) and i.full.p_target == 0.0  # intraday: stop atins în bara 15
    assert i.full.stop_exit_return_median == pytest.approx(-0.05)  # exact la nivel, nu la Low-ul barei
    assert i.full.n_gap == 0 and i.full.n_ambiguous == 0
    assert sorted(i.bars_to_stop) == list(range(1, 11))  # intrarea 14 iese după 1 bară, intrarea 5 după 10


def test_gap_open_below_stop_exits_at_open() -> None:
    _, i = both(*flat_case(Open=90.0, Low=89.0))
    assert i.full.p_stop == pytest.approx(0.5) and i.full.n_gap == 10 and i.full.n_ambiguous == 0
    assert i.full.stop_exit_return_median == pytest.approx(-0.10)  # la Open (90), nu la stop (95) și nu la Low (89)


def test_gap_open_above_target_exits_at_open_even_if_low_breaks_stop() -> None:
    # deschiderea peste țintă vine prima: ținta e lovită la Open, scăderea de după nu mai contează
    _, i = both(*flat_case(Open=112.0, High=113.0, Low=94.0))
    assert i.full.p_target == pytest.approx(0.5) and i.full.p_stop == 0.0
    assert i.full.n_gap == 10 and i.full.n_ambiguous == 0


def test_stop_and_target_in_same_bar_are_counted_and_resolved_as_stop() -> None:
    _, i = both(*flat_case(High=111.0, Low=94.0))
    assert i.full.p_stop == pytest.approx(0.5) and i.full.p_target == 0.0  # ordine necunoscută → stop (conservator)
    assert i.full.n_ambiguous == 10 and i.full.n_gap == 0
    assert i.full.stop_exit_return_median == pytest.approx(-0.05)
    pair = replay_pair(i, None)
    assert set(pair) == {"intraday"}


def test_high_low_are_adjusted_with_adj_close_factor() -> None:
    close, frame = flat_case(Low=94.0)
    raw = frame.copy()
    raw[["Open", "High", "Low", "Close"]] *= 2.0  # prețuri brute duble, Adj Close rămâne 100 → factor 0,5
    _, i = both(close, raw)
    _, ref = both(close, frame)
    assert i.full.p_stop == ref.full.p_stop == pytest.approx(0.5)
    assert i.full.stop_exit_return_median == pytest.approx(-0.05)


def test_without_real_high_low_intraday_falls_back_to_closes_with_warning() -> None:
    close, frame = flat_case()
    i = replay(close, SETUP, ohlc=frame, levels_mode="intraday")
    assert i.levels_mode == "close" and any("High/Low" in w for w in i.warnings)
    assert replay(close, SETUP, levels_mode="intraday").levels_mode == "close"  # fără OHLC deloc


def random_ohlc(n: int = 1500, seed: int = 7) -> tuple[pd.Series, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, n)))
    prev = np.r_[100.0, close[:-1]]
    open_ = prev * np.exp(rng.normal(0, 0.004, n))
    high = np.maximum(np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.008, n))), close)
    low = np.minimum(np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.008, n))), close)
    idx = pd.bdate_range("2015-01-01", periods=n)
    frame = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Adj Close": close}, index=idx)
    return pd.Series(close, index=idx, name="Adj Close"), frame


def test_replay_monotonicity_on_random_ohlc() -> None:
    close, frame = random_ohlc()
    # doar stopul contează (ținta de neatins): intraday ≥ închideri
    c, i = both(close, frame, ReplaySetup(target_pct=50.0, stop_pct=0.06, horizon_bars=40, step=3))
    assert i.full.p_stop > c.full.p_stop
    # doar ținta contează (stopul de neatins): intraday ≥ închideri
    c, i = both(close, frame, ReplaySetup(target_pct=0.06, stop_pct=0.99, horizon_bars=40, step=3))
    assert i.full.p_target > c.full.p_target
    # ambele: intraday iese cel puțin la fel de des (orice depășire la închidere e și una intraday)
    c, i = both(close, frame, ReplaySetup(target_pct=0.08, stop_pct=0.05, horizon_bars=40, step=3))
    assert i.full.p_expired <= c.full.p_expired and i.full.n == c.full.n
    assert i.full.n_ambiguous >= 0 and i.full.n_gap > 0


# --------------------------------------------------------------------------- #
# Corecția de barieră (pod brownian)
# --------------------------------------------------------------------------- #
def min_hit_prob(b: float, mu: float, sigma: float, T: float) -> float:
    """P(min_{[0,T]} X ≤ b), X = μt + σW, b < 0 (formula cunoscută a minimului mișcării browniene cu derivă)."""
    s = sigma * math.sqrt(T)
    return float(norm.cdf((b - mu * T) / s) + math.exp(2 * mu * b / sigma**2) * norm.cdf((b + mu * T) / s))


def coarse_with_bridge(b: float, mu: float, sigma: float, T: float, steps: int, n: int, seed: int,
                       below: bool = True) -> tuple[float, float]:
    """(doar închideri, închideri + pod brownian) pe ``steps`` pași mari."""
    rng = np.random.default_rng(seed)
    dt = T / steps
    log = np.cumsum(mu * dt + sigma * math.sqrt(dt) * rng.standard_normal((n, steps)), axis=1)
    prev = np.hstack([np.zeros((n, 1)), log[:, :-1]])
    closes = (log <= b if below else log >= b).any(axis=1).mean()
    touch = bridge_touch(prev, log, b, sigma**2 * dt, rng.random((n, steps)), below).any(axis=1).mean()
    return float(closes), float(touch)


@pytest.mark.parametrize("mu", [0.0, 0.15, -0.15])
def test_bridge_correction_matches_known_barrier_formula(mu: float) -> None:
    b, sigma, T, n = -0.15, 0.30, 1.0, 200_000
    exact = min_hit_prob(b, mu, sigma, T)
    closes, touch = coarse_with_bridge(b, mu, sigma, T, steps=12, n=n, seed=3)
    se = math.sqrt(exact * (1 - exact) / n)
    assert abs(touch - exact) < 4 * se  # corecția e exactă pentru mișcarea browniană (formula nu depinde de derivă)
    assert closes < exact - 10 * se  # verificarea doar la cele 12 închideri subestimează clar


def test_bridge_correction_for_upper_barrier_by_symmetry() -> None:
    b, sigma, T, n = 0.15, 0.30, 1.0, 200_000
    exact = min_hit_prob(-b, 0.0, sigma, T)  # fără derivă: P(max ≥ b) = P(min ≤ −b)
    _, touch = coarse_with_bridge(b, 0.0, sigma, T, steps=12, n=n, seed=4, below=False)
    assert abs(touch - exact) < 4 * math.sqrt(exact * (1 - exact) / n)


@pytest.mark.slow
def test_bridge_correction_matches_fine_simulation() -> None:
    """Pași mari + pod brownian ≈ simulare fină (aceeași mișcare, 1 000 de sub-pași pe pas mare)."""
    b, mu, sigma, T, big, sub = -0.12, 0.05, 0.25, 0.5, 6, 1000
    n_coarse, n_fine = 200_000, 20_000
    _, touch = coarse_with_bridge(b, mu, sigma, T, steps=big, n=n_coarse, seed=5)
    rng = np.random.default_rng(6)
    dt = T / (big * sub)
    hit = np.zeros(n_fine, dtype=bool)
    level = np.zeros(n_fine)
    for _ in range(big):  # pe bucăți, ca să nu țină în memorie 20 000 × 6 000
        path = level[:, None] + np.cumsum(mu * dt + sigma * math.sqrt(dt) * rng.standard_normal((n_fine, sub)), axis=1)
        hit |= (path <= b).any(axis=1)
        level = path[:, -1]
    fine = float(hit.mean())
    se = math.sqrt(touch * (1 - touch) / n_coarse + fine * (1 - fine) / n_fine)
    # simularea fină e și ea discretă (subestimează ușor, ~0,58·σ·√dt deplasare a barierei): toleranță 4 SE + 0,5 pp
    assert abs(touch - fine) < 4 * se + 0.005


def test_bridge_touch_edge_cases() -> None:
    prev = np.array([[0.0, 0.0, -0.2]])
    log = np.array([[-0.2, 0.05, 0.0]])
    u = np.full((1, 3), 0.999999)
    # pasul 1 închide sub barieră → atins; pasul 3 pornește sub barieră și închide deasupra → atins (a ≤ 0)
    out = bridge_touch(prev, log, -0.1, 0.01, u, below=True)
    assert out.tolist() == [[True, False, False]]  # pasul 3: capătul de început nu e „înăuntru” → doar închiderea
    assert bridge_touch(prev, log, -0.1, 0.01, np.zeros((1, 3)), below=True).tolist() == [[True, True, False]]
    # varianță zero: fără atingeri între închideri
    assert bridge_touch(np.zeros((1, 1)), np.full((1, 1), 0.05), -0.1, 0.0, np.zeros((1, 1)), True).tolist() == [[False]]


def test_garch_bridge_uses_the_conditional_variance_of_each_step() -> None:
    rng = np.random.default_rng(2)
    log_ret = rng.standard_t(5, 1500) * 0.012
    draw, _, _ = _garch_shocks(log_ret)
    shocks = draw(np.random.default_rng(1), 50, 30)
    var = draw.last_var
    assert var.shape == (50, 30) and (var > 0).all()
    assert np.array_equal(shocks, draw(np.random.default_rng(1), 50, 30))  # înregistrarea nu consumă generatorul
    # varianțele diferă pe traiectorii după primul pas (șocuri diferite)
    assert np.allclose(var[:, 0], var[0, 0]) and var[:, -1].std() > 0


# --------------------------------------------------------------------------- #
# Simulatorul: monotonie, modul close neschimbat, reproductibilitate
# --------------------------------------------------------------------------- #
def fingerprint_series(seed: int = 5) -> pd.Series:
    rng = np.random.default_rng(seed)
    v = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.013, 1600)))
    return pd.Series(v, index=pd.bdate_range("2019-01-01", periods=1600))


def cfd_plan(spot: float, levels: TradeLevels):  # type: ignore[no-untyped-def]
    cfd = InstrumentConfig("cfd", spread_pct=0.001, leverage=5, financing_annual_rate=0.07)
    units = math.floor(10000 * 5 / (spot * 1.0005) / cfd.lot_size + 1e-9) * cfd.lot_size
    plan, _ = build_plan(cfd, spot, levels, 252, capital=10000, units=units)
    return plan


def sim_run(drift: str = "zero", seed: int = 11, **extra):  # type: ignore[no-untyped-def]
    close = fingerprint_series()
    spot = float(close.iloc[-1])
    levels = TradeLevels(spot, spot * 1.2, spot * 0.9)
    plan = cfd_plan(spot, levels)
    cfg = SimulationConfig(n_paths=600, chunk_size=250, drift_mode=drift, risk_free_rate=0.03, seed=seed, **extra)
    return Simulator(cfg).run(close, levels, path_hook=make_path_hook(plan),
                              scenarios={"zero": 0.0, "risk_free": 0.02, "moderat": 0.05}), plan


#: Produse de versiunea DINAINTEA modului intraday (master 825816a), aceeași configurație ca ``sim_run``:
#: mediană, P5, P95, P(pierdere), CVaR, MDD P5, P(țintă), P(stop), P(țintă înainte de stop), P(stop înainte de țintă),
#: Σ randamente, Σ randamente nete CFD, Σ coduri de ieșire, Σ prețuri de ieșire (raport).
#: Misiunea 4 (B1, MODEL_VERSION 2): intrările bootstrap / GARCH și medianele pe modele care le conțin au fost
#: regenerate (compensatorul de derivă zero: bootstrap −σ²_eff/2 cu autocovarianța blocurilor, GARCH −σ_t²/2
#: condiționat); GBM, planul, rejucarea și riscul istoric au rămas identice (verificat înainte de regenerare).
GOLDEN = {
    ("zero", "gbm", "1y"): (
        -0.02040267173087068, -0.29985949999188777, 0.3705974316101896, 0.545, -0.3521662568452958,
        -0.3668682123572733, 0.33, 0.625, 0.29333333333333333, 0.6, -0.43944052686865165, -89.58035514386813,
        1372, 599.5865321931246),
    ("historical", "garch", "6m"): (
        0.08913037554781456, -0.1595707962077154, 0.39014424084365545, 0.2733333333333333, -0.19731600949274544,
        -0.22951764676708095, 0.36333333333333334, 0.26166666666666666, 0.35833333333333334, 0.26, 60.343829096638636,
        133.56707557089663, 725, 642.4925014541029
    ),
    ("risk_free", "bootstrap", "3m"): (
        0.0002596936884933232, -0.1463549253417778, 0.1727555588448975, 0.49833333333333335, -0.1858197555359995,
        -0.19682661699343593, 0.065, 0.255, 0.065, 0.255, 4.0427705952757655, -30.702581106993893, 506,
        603.6765504039283
    ),
}
GOLDEN_SCENARIO = (0.018949582419851674, 0.4633333333333333, 0.36, 0.515, -239007.58511189744)  # zero|garch|1y|moderat
GOLDEN_HITS = {"stop": {5: 0.0016666666666666668, 10: 0.01, 21: 0.06666666666666667}, "target": {5: 0.0, 10: 0.0, 21: 0.0}}
#: rejucarea (15% / 8%, 63 de bare, pas 5) pe închideri: n, P(țintă), P(stop), P(expirat), bare până la stop,
#: randamentul la stop, MDD P5, randamentul net mediu CFD
GOLDEN_REPLAY = {
    "ultimii 3 ani": (144, 0.2638888888888889, 0.16666666666666666, 0.5694444444444444, 24.5, -0.08548349270650157,
                      -0.1310243794598541, 0.18926861271771228),
    "tot istoricul": (308, 0.2792207792207792, 0.288961038961039, 0.4318181818181818, 24.0, -0.08643845208174761,
                      -0.14499101365059777, 0.12365738881124945),
}


#: Misiunile 23 și 49: valorile „de aur” ale GARCH (estimare prost condiționată pe seria i.i.d.) depind de calculator
#: (biblioteca C, procesorul): verificate exact doar unde au fost produse (`garch_exact.EXACT_GARCH`, altfel cazul e
#: sărit cu motiv); GBM și bootstrap exact peste tot.
@pytest.mark.parametrize("key", list(GOLDEN), ids="-".join)
@pytest.mark.parametrize("explicit", [False, True])
def test_close_mode_identical_to_previous_version(explicit: bool, key: tuple[str, str, str]) -> None:
    drift, model, h = key
    if model == "garch" and not EXACT_GARCH:
        pytest.skip(SKIP_REASON)
    extra = {"levels_mode": "close"} if explicit else {}  # implicitul bibliotecii rămâne „close”
    rep, _ = sim_run(drift, **extra)
    m = rep.models[model]
    s, po = m.horizons[h], m.path_outputs[h]
    got = (s.median, s.percentiles[5], s.percentiles[95], s.prob_loss, s.cvar, s.mdd_p5, s.prob_hit_target,
           s.prob_hit_stop, s.prob_target_first, s.prob_stop_first, float(np.sum(s.returns)),
           float(np.sum(po["net_return"])), int(np.sum(po["exit_code"])), float(np.sum(po["exit_ratio"])))
    assert got == pytest.approx(GOLDEN[key], rel=1e-12, abs=1e-12)
    assert s.close_levels is None and not m.close_path_outputs
    if drift == "zero":  # aceeași rulare cu deriva zero: loviturile bootstrap-ului în primele bare
        assert rep.models["bootstrap"].first_hit_by_bars == GOLDEN_HITS
    if model == "garch":  # scenariul moderat al GARCH, pe rularea cu deriva zero
        rep0, _ = sim_run("zero", **extra)
        g = rep0.models["garch"]
        sc, so = g.scenarios["moderat"]["1y"], g.scenario_outputs["moderat"]["1y"]
        assert (sc.median, sc.prob_loss, sc.prob_target_first, sc.prob_stop_first, float(np.sum(so["pnl"]))) == \
            pytest.approx(GOLDEN_SCENARIO, rel=1e-12)


def test_close_mode_replay_identical_to_previous_version() -> None:
    close = fingerprint_series()
    spot = float(close.iloc[-1])
    plan = cfd_plan(spot, TradeLevels(spot, spot * 1.2, spot * 0.9))
    for kwargs in ({}, {"levels_mode": "close"}):
        r = replay(close, ReplaySetup(0.15, 0.08, 63, 5, "3m"), plan=plan, **kwargs)
        for label, expected in GOLDEN_REPLAY.items():
            p = r.period(label)
            got = (p.n, p.p_target, p.p_stop, p.p_expired, p.median_bars_stop, p.stop_exit_return_median, p.mdd_p5,
                   p.net.mean)
            assert got == pytest.approx(expected, rel=1e-12)


def test_intraday_hits_at_least_close_hits_with_identical_prices() -> None:
    closed, _ = sim_run("zero")
    intra, plan = sim_run("zero", levels_mode="intraday")
    strictly = 0
    for name, m in intra.models.items():
        c = closed.models[name]
        for h, s in m.horizons.items():
            sc = c.horizons[h]
            assert np.array_equal(s.returns, sc.returns) and s.mdd_p5 == sc.mdd_p5  # prețurile simulate: aceleași
            # valorile pe închideri calculate în rularea intraday = rularea pe închideri, exact
            assert s.close_levels == (sc.prob_hit_target, sc.prob_hit_stop, sc.prob_target_first, sc.prob_stop_first)
            assert s.prob_hit_stop >= sc.prob_hit_stop and s.prob_hit_target >= sc.prob_hit_target
            strictly += (s.prob_hit_stop > sc.prob_hit_stop) + (s.prob_hit_target > sc.prob_hit_target)
            # target + stop first + niciunul = 1 (egalitățile → stop)
            neither = float(((m.path_outputs[h]["exit_code"] != EXIT_TARGET)
                             & (m.path_outputs[h]["exit_code"] != EXIT_STOP)).mean())
            assert s.prob_target_first + s.prob_stop_first <= 1.0 + 1e-12 and neither >= 0
            # execuția pe închideri din rularea intraday = execuția rulării pe închideri
            for key in ("net_return", "exit_code", "exit_ratio"):
                assert np.array_equal(m.close_path_outputs[h][key], c.path_outputs[h][key])
        for key in ("stop", "target"):
            for bars, p in m.first_hit_by_bars[key].items():
                assert p >= c.first_hit_by_bars[key][bars]
    assert strictly >= 6  # pe 3 modele × 5 orizonturi, corecția schimbă efectiv rezultatele


def test_intraday_exits_are_exactly_at_the_level() -> None:
    rep, plan = sim_run("zero", levels_mode="intraday")
    for m in rep.models.values():
        po = m.path_outputs["1y"]
        assert np.all(po["exit_ratio"][po["exit_code"] == EXIT_STOP] == plan.stop_ratio)
        assert np.all(po["exit_ratio"][po["exit_code"] == EXIT_TARGET] == plan.target_ratio)
        closed = m.close_path_outputs["1y"]  # pe închideri: la închidere, dincolo de nivel (gap plătit)
        assert np.all(closed["exit_ratio"][closed["exit_code"] == EXIT_STOP] <= plan.stop_ratio)


def test_intraday_seed_is_reproducible_and_changes_with_seed() -> None:
    a, _ = sim_run("zero", levels_mode="intraday")
    b, _ = sim_run("zero", levels_mode="intraday")
    c, _ = sim_run("zero", seed=12, levels_mode="intraday")
    for name in a.models:
        for h in a.models[name].horizons:
            x, y = a.models[name].horizons[h], b.models[name].horizons[h]
            assert (x.prob_hit_stop, x.prob_hit_target, x.prob_target_first) == \
                (y.prob_hit_stop, y.prob_hit_target, y.prob_target_first)
            assert np.array_equal(a.models[name].path_outputs[h]["pnl"], b.models[name].path_outputs[h]["pnl"])
    assert any(a.models[n].horizons["1y"].prob_hit_stop != c.models[n].horizons["1y"].prob_hit_stop for n in a.models)


def test_scenarios_use_the_same_method_and_zero_shift_matches_main() -> None:
    rep, _ = sim_run("zero", levels_mode="intraday")
    for m in rep.models.values():
        for h, s in m.horizons.items():
            z = m.scenarios["zero"][h]
            assert (z.prob_target_first, z.prob_stop_first) == (s.prob_target_first, s.prob_stop_first)
            # derivă mai mare → ținta mai des, stopul mai rar (aceleași uniforme ale podului)
            mod = m.scenarios["moderat"][h]
            assert mod.prob_target_first >= s.prob_target_first and mod.prob_stop_first <= s.prob_stop_first


def test_breakeven_analyzer_uses_the_same_intraday_touches() -> None:
    close = fingerprint_series(3)
    spot = float(close.iloc[-1])
    levels = TradeLevels(spot, spot * 1.2, spot * 0.9)
    plan, _ = build_plan(InstrumentConfig("shares", spread_pct=0.002), spot, levels, 252, capital=10_000)
    cfg = SimulationConfig(n_paths=600, chunk_size=250, horizons={"3m": 0.25, "1y": 1.0}, seed=5, levels_mode="intraday")

    def at_zero(ratio, steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
        assert touch_fn is not None
        return ev_at(ratio, plan, steps, 0.0, drift_step, var_step, ppy, touch_fn)

    rep = Simulator(cfg).run(close, levels, path_hook=make_path_hook(plan), path_analyzer=at_zero)
    for m in rep.models.values():
        for h in m.horizons:
            assert m.analysis[h] == pytest.approx(float(m.path_outputs[h]["pnl"].mean()), rel=1e-12, abs=1e-9)


def test_levels_mode_is_validated() -> None:
    with pytest.raises(ValueError):
        SimulationConfig(levels_mode="hourly")
    assert build_configs(periods_per_year=252)[0].levels_mode == "intraday"  # analizele noi: intraday implicit
    assert build_configs(periods_per_year=252, levels_mode="close")[0].levels_mode == "close"


# --------------------------------------------------------------------------- #
# Integrare: raport, prompt, CLI, scanare, aplicație, jurnal
# --------------------------------------------------------------------------- #
class OhlcProvider:
    name = "ohlc"

    def fetch(self, symbol, start, end, interval):
        close, frame = random_ohlc(1400, seed=3)
        frame = frame.assign(Volume=1_000_000.0)
        return frame[(frame.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [OhlcProvider()])


SIM = SimulationConfig(n_paths=400, horizons={"3m": 0.25, "1y": 1.0}, levels_mode="intraday")


@pytest.mark.slow
def test_report_and_prompt_show_both_methods(manager: DataManager, tmp_path: Path) -> None:
    last = float(manager.load("AAA.DE").frame["Adj Close"].iloc[-1])
    levels = TradeLevels(last, last * 1.15, last * 0.93)
    res = run_full_analysis("AAA.DE", manager, levels=levels, capital=10_000, sim_config=SIM, out_dir=tmp_path,
                            copy_prompt=False, instrument=InstrumentConfig("shares", spread_pct=0.002))
    html = res.html_path.read_text(encoding="utf-8")
    assert "Ținta și stopul: intraday vs pe închideri" in html and "P(stop) închideri" in html
    assert "ținta/stopul: intraday" in html  # eticheta în antet
    assert "Ambigue (stop + țintă în aceeași bară)" in html and "Ieșiri la Open (gap)" in html
    assert "alunecare" in html
    assert "de a fi atins intraday (și între închideri)" in html and "de a fi atins pe o închidere" not in html
    assert "## Ținta și stopul: intraday vs pe închideri (metoda folosită: intraday" in res.prompt
    assert "ținta/stopul intraday" in res.prompt
    # rejucarea principală folosește aceeași metodă ca simularea; cealaltă e doar pentru comparație
    assert res.replay is not None and res.replay.levels_mode == "intraday"
    assert res.replay_alt is not None and res.replay_alt.levels_mode == "close"
    rows = mode_rows(res.simulation, res.execution, res.execution_close)
    assert [r.horizon for r in rows] == ["3m", "1y"]
    assert all(r.intraday[1] >= r.close[1] and r.intraday[0] >= r.close[0] for r in rows)
    assert all(r.ev_close is not None and r.ev_intraday is not None for r in rows)
    pair = replay_pair(res.replay, res.replay_alt)
    assert pair["intraday"].full.p_expired <= pair["close"].full.p_expired
    summary = services.summarize_result(res, "1y")
    assert summary["levels_mode"] == "intraday" and any("intraday" in x for x in summary["mode_lines"])


@pytest.mark.slow
def test_close_mode_report_says_intraday_not_computed(manager: DataManager, tmp_path: Path) -> None:
    last = float(manager.load("AAA.DE").frame["Adj Close"].iloc[-1])
    res = run_full_analysis("AAA.DE", manager, levels=TradeLevels(last, last * 1.15, last * 0.93), sim_config=SimulationConfig(
        n_paths=300, horizons={"1y": 1.0}, levels_mode="close"), out_dir=tmp_path, copy_prompt=False,
        instrument=InstrumentConfig("shares"))
    html = res.html_path.read_text(encoding="utf-8")
    assert "varianta intraday nu a fost calculată" in html and "ținta/stopul: pe închideri" in html
    assert "de a fi atins pe o închidere" in html
    assert res.replay is not None and res.replay.levels_mode == "close" and res.replay_alt.levels_mode == "intraday"
    assert res.execution_close is None


def test_cli_scan_and_app_defaults(manager: DataManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert analyze.build_parser().parse_args(["X"]).levels_mode == "intraday"
    assert analyze.build_parser().parse_args(["X", "--levels-mode", "close"]).levels_mode == "close"
    assert scan.ScanSettings().levels_mode == "intraday"
    assert scan.ScanSettings(levels_mode="close").configs_for("SAP.DE")[0].levels_mode == "close"
    assert services.AnalysisParams().levels_mode == "intraday"
    with pytest.raises(ValueError, match="Metoda nivelurilor"):
        services.AnalysisParams(levels_mode="x").validate()
    monkeypatch.setattr(scan, "build_data_manager", lambda *a, **k: manager)
    assert scan.main(["--symbols", "AAA.DE", "--target-pct", "0.15", "--stop-pct", "0.07", "--paths", "300",
                      "--levels-mode", "close", "--out-dir", str(tmp_path / "s"), "--cache-dir", str(tmp_path / "c")]) == 0
    html = next((tmp_path / "s").glob("scan_*.html")).read_text(encoding="utf-8")
    assert "ținta/stopul: pe închideri" in html


def test_journal_keeps_method_and_skips_intraday_level_calibration(tmp_path: Path) -> None:
    rng = np.random.default_rng(4)
    hist = 100 * np.exp(np.cumsum(rng.standard_t(5, 800) * 0.012))
    close = pd.Series(np.r_[hist, np.full(100, hist[-1] * 0.1)], index=pd.bdate_range("2019-01-01", periods=900))
    frame = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                          "Volume": 1.0}, index=close.index)

    class Provider:
        name = "p"

        def fetch(self, symbol, start, end, interval):
            return frame[(frame.index >= start) if start is not None else slice(None)]

    db = tmp_path / "j.sqlite"
    levels = TradeLevels(target=hist[-1] * 1.2, stop=hist[-1] * 0.9)
    for mode in ("close", "intraday"):
        cfg = SimulationConfig(n_paths=300, horizons={"1m": 1 / 12}, levels_mode=mode)
        sim = Simulator(cfg).run(close.iloc[:800], levels)
        journal.record_analysis(db, f"{mode.upper()}.US", sim, None, levels, {"source": "test", "interval": "1d"})
    stored = {a.symbol: a.levels_mode for a in journal.load_analyses(db)}
    assert stored == {"CLOSE.US": "close", "INTRADAY.US": "intraday"}
    rep = journal.evaluate(db, lambda interval: DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Provider()]),
                           min_n=1)
    by = {e.symbol: e for e in rep.evaluated}
    assert by["CLOSE.US"].prob_stop is not None and by["CLOSE.US"].hit_stop
    # distribuția randamentelor se evaluează la ambele; P(stop) intraday nu se compară cu o lovire pe închideri
    assert by["INTRADAY.US"].prob_stop is None and by["INTRADAY.US"].prob_target_first is None
    assert by["INTRADAY.US"].pit is not None
