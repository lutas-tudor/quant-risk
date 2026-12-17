"""M37 E10 (S5 din auditul M34): CVaR-ul principal e media empirică a pierderilor din coada dincolo de VaR, pe aceeași probă,
nu cel parametric gaussian. Gardă pentru probe mici; varianta gaussiană rămâne doar ca linie de comparație etichetată."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

import i18n
import quantstats as qs
import risk_engine
from prompt_generator import PromptConfig, PromptGenerator
from report_builder import _pct
from risk_engine import RiskEngine, RiskEngineConfig, TailMetrics, _tail_metrics

T3 = pd.Series(np.random.default_rng(7).standard_t(3, 2000) * 0.012, index=pd.bdate_range("2018-01-01", periods=2000))
NORMAL = pd.Series(np.random.default_rng(3).normal(0, 0.01, 200_000), index=pd.date_range("2000-01-01", periods=200_000))


def _tail(returns: pd.Series, confidence: float) -> TailMetrics:
    return _tail_metrics(returns, confidence)


def _prices(n: int, seed: int = 1) -> pd.DataFrame:
    r = np.random.default_rng(seed).standard_t(4, n) * 0.011
    close = 100 * np.exp(np.cumsum(r))
    idx = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close, "Volume": 1e6},
                        index=idx)


# --------------------------------------------------------------------------- #
# Constatarea S5
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("confidence", [0.95, 0.99])
def test_the_main_cvar_is_the_mean_of_the_losses_beyond_the_var(confidence: float) -> None:
    m = _tail(T3, confidence)
    var = np.quantile(T3.to_numpy(), 1 - confidence)
    tail = T3.to_numpy()[T3.to_numpy() <= var]
    assert m.cvar == pytest.approx(float(tail.mean()), rel=1e-12)
    assert m.cvar == m.cvar_hist and m.n_tail_obs == tail.size
    assert m.var_hist == pytest.approx(float(var), rel=1e-12)


def test_the_main_cvar_is_never_milder_than_the_var() -> None:
    for confidence in (0.9, 0.95, 0.975, 0.99):
        m = _tail(T3, confidence)
        assert m.cvar <= m.var_hist + 1e-15


def test_the_old_gaussian_value_is_not_the_main_one(monkeypatch: pytest.MonkeyPatch) -> None:
    gaussian = float(qs.stats.cvar(T3, sigma=1, confidence=0.99))
    m = _tail(T3, 0.99)
    assert m.cvar < gaussian - 0.005  # coada reală e mai grea decât cea gaussiană
    assert m.cvar_param == pytest.approx(gaussian, rel=1e-9)  # rămâne doar ca valoare de comparație
    # independent de quantstats: o altă semantică a pachetului nu mută cifra principală
    monkeypatch.setattr(qs.stats, "cvar", lambda *a, **k: -0.5)
    assert _tail(T3, 0.99).cvar == m.cvar


def test_on_a_gaussian_sample_the_two_methods_agree_and_on_a_heavy_tail_the_empirical_one_is_larger() -> None:
    g = _tail(NORMAL, 0.95)
    assert g.cvar == pytest.approx(g.cvar_param, rel=0.02)
    h = _tail(T3, 0.95)
    assert abs(h.cvar) > abs(h.cvar_param) * 1.02


def test_the_cvar_uses_the_same_sample_as_the_var() -> None:
    prices = _prices(400)
    engine = RiskEngine(RiskEngineConfig(confidence=0.95, mc_paths=100))
    report = engine.analyze_at(prices, prices.index[-1], lookback_bars=252)
    window = prices["Adj Close"].iloc[-253:]
    r = window.pct_change().dropna().to_numpy()
    var = np.quantile(r, 0.05)
    assert report.tail.var_hist == pytest.approx(float(var), rel=1e-12)
    assert report.tail.cvar == pytest.approx(float(r[r <= var].mean()), rel=1e-12)
    assert report.tail.n_tail_obs == 13


def test_one_tail_observation_is_itself() -> None:
    sample = T3.iloc[:20]
    m = _tail(sample, 0.95)
    assert m.n_tail_obs == 1
    assert m.cvar == pytest.approx(float(sample.min()), rel=1e-12)  # media unei singure observații = ea însăși


# --------------------------------------------------------------------------- #
# Garda pentru probe mici
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("n,conf,warned", [(180, 0.95, True), (181, 0.95, False), (252, 0.95, False), (252, 0.99, True),
                                           (63, 0.99, True)])
def test_a_small_tail_is_told_in_plain_language(n: int, conf: float, warned: bool) -> None:
    prices = _prices(n + 1, seed=4)
    report = RiskEngine(RiskEngineConfig(confidence=conf, mc_paths=100)).analyze_at(prices, prices.index[-1],
                                                                                    lookback_bars=n)
    with i18n.using("ro"):
        warns = [str(w) for w in report.warnings if str(w).startswith("CVaR") and "nesigur" in str(w)]
    assert bool(warns) is warned, (n, conf, report.tail.n_tail_obs)
    assert report.tail.cvar_reliable is not warned
    for w in warns:
        assert str(report.tail.n_tail_obs) in w and "pierderea medie" in w and f"{risk_engine.MIN_TAIL_OBS}" in w
    assert report.tail.cvar == report.tail.cvar_hist  # cifra rămâne cea empirică, nu una inventată


def test_the_minimum_is_ten_tail_observations() -> None:
    assert risk_engine.MIN_TAIL_OBS == 10
    assert _tail(T3.iloc[:180], 0.95).cvar_reliable is False
    assert _tail(T3.iloc[:400], 0.95).cvar_reliable is True


# --------------------------------------------------------------------------- #
# Textele: promptul, cardul din raport, linia graficului
# --------------------------------------------------------------------------- #
def _report(n: int = 400, confidence: float = 0.95, lookback: int = 252) -> Any:
    prices = _prices(n)
    return RiskEngine(RiskEngineConfig(confidence=confidence, mc_paths=100)).analyze_at(
        prices, prices.index[-1], lookback_bars=lookback)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_prompt_shows_the_empirical_pair_as_the_main_figures(lang: str) -> None:
    report = _report()
    with i18n.using(lang):
        lines = PromptGenerator(PromptConfig())._section_tail(report).splitlines()
        var, cvar = _pct(report.tail.var_hist, 2), _pct(report.tail.cvar, 2)
        gauss = _pct(report.tail.cvar_param, 2)
    assert gauss != cvar
    main = [x for x in lines if cvar in x and "VaR" in x or x.startswith("- CVaR")]
    assert any(x.startswith("- VaR") and var in x for x in lines)
    assert any("CVaR" in x and cvar in x and str(report.tail.n_tail_obs) in x for x in main)
    # varianta gaussiană: o singură linie, cea de comparație, etichetată
    carrying = [x for x in lines if gauss in x]
    assert len(carrying) == 1 and ("presupusă, nu măsurată" in carrying[0] or "assumed, not measured" in carrying[0])


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_prompt_marks_a_small_tail(lang: str) -> None:
    report = _report(100, lookback=60)  # 60 de bare la 95% = 3 observații în coadă
    with i18n.using(lang):
        text = PromptGenerator(PromptConfig())._section_tail(report)
    assert ("estimare nesigură" if lang == "ro" else "unreliable estimate") in text


def test_the_methodology_no_longer_says_the_var_is_parametric() -> None:
    for lang in ("ro", "en"):
        with i18n.using(lang):
            text = str(i18n.t("prompt.section_methodology.var_cvar"))
        assert "parametric" not in text.lower()


class _Provider:
    name = "synthetic"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        df = _prices(900, seed=8)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def test_the_report_card_and_the_prompt_show_the_empirical_value(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import re

    import simulation
    from data_manager import DataManager, DataManagerConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [_Provider()])
    last = float(dm.load("SYN.DE").frame["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=200, seed=5)
    res = run_full_analysis("SYN.DE", dm, levels=TradeLevels(None, last * 1.1, last * 0.95), capital=10_000.0,
                            sim_config=sim, risk_config=risk, out_dir=tmp_path / "o", copy_prompt=False,
                            sensitivity=False, replay=False, data_age=False)
    tail = res.risk.tail
    html = re.sub(r"data:image[^\"']*", "", res.html_path.read_text(encoding="utf-8"))
    cvar, gauss = _pct(tail.cvar, 2), _pct(tail.cvar_param, 2)
    assert cvar != gauss and tail.cvar == tail.cvar_hist
    card = html[html.index("CVaR 95%"):][:600]
    assert cvar in card and gauss not in card
    assert str(i18n.t("report_builder.cards.tail_mean", n=tail.n_tail_obs)) in html
    assert any("CVaR" in x and cvar in x for x in res.prompt.splitlines())


def test_the_chart_line_marks_a_small_tail(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Linia graficului, din controller: marcajul apare doar când coada are prea puține observații."""
    import pyperclip

    from controller import AnalysisController
    from data_manager import DataManager, DataManagerConfig

    class Source:
        name = "s"

        def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
            df = _prices(900, seed=8)
            return df if start is None else df[df.index >= pd.Timestamp(start)]

    monkeypatch.setattr(pyperclip, "copy", lambda text: None)
    for lookback, marked in ((60, True), (600, False)):
        ctl = AnalysisController(DataManager(DataManagerConfig(cache_dir=tmp_path / str(lookback)), [Source()]),
                                 RiskEngineConfig(mc_paths=100, seed=1, confidence=0.95), lookback_bars=lookback)
        ctl.load_symbol("SYN.DE")
        with i18n.using("ro"):
            outcome = ctl.analyze_at(_prices(900, seed=8).index[-1])
        assert ("nesigur" in str(outcome.message)) is marked, (lookback, outcome.message)


# --------------------------------------------------------------------------- #
# Ce NU se schimbă
# --------------------------------------------------------------------------- #
def test_the_simulated_cvar_does_not_come_from_the_risk_engine_tail() -> None:
    """Simularea și scanarea folosesc CVaR-ul simulat (deja media cozii): nicio legătură cu ``TailMetrics``."""
    import simulation

    src = open(simulation.__file__, encoding="utf-8").read()
    assert "_tail_metrics" not in src and "TailMetrics" not in src
