"""Misiunea 40 (E2, F2): pragul de marjă atins deja la intrare, la levier mai mare decât pragul.

La levier 1 (misiunea 39, E1) poziția era „închisă la intrare”; la levier 1,5–30 cu pragul 100% și marja = capitalul, ~5% din
traiectorii „scăpau” de un prag pe care porneau (swap-ul primei bare urca bariera peste prețul de start, iar podul nu
atingea un pas care pornea dincolo de ea), deci EV-ul ieșea pozitiv la derivă zero. Pragul de închidere forțată atins deja la intrare (equity după costurile de intrare ≤ prag × marja inițială + restul
rotunjirii) și sub levier (k = 1 − prag / levier > 0): închisă în prima bară, ca la levier 1 (M39 E1); la derivă zero EV-ul
după costuri e cel mult −costurile (+ zgomotul Monte Carlo); niciun NaN / inf. Cazurile vechi (nivelul de la intrare peste
prag): ieșirile identice bit cu bit cu formula de la m40-start (``_reached_at_entry`` cu garda k > 0).
"""
from __future__ import annotations

import itertools
from pathlib import Path
import math
from typing import Any

import numpy as np
import pytest

import alerts
import i18n
import instrument
import pipeline
import plain_summary
import scan
import simulation
from data_manager import DataManager, DataManagerConfig
from sizing import TradeLevels
from test_m39_margin_thresholds import Provider
from instrument import EXIT_CLOSEOUT, ExecutionPlan, InstrumentConfig, execute_paths
from simulation import bridge_touch

LEVERAGES = (1.5, 2.0, 5.0, 20.0, 30.0)
N_PATHS, STEPS, SD = 6000, 60, 0.018
_rng = np.random.default_rng(40)
LOG = np.cumsum(_rng.normal(-0.5 * SD * SD, SD, (N_PATHS, STEPS)), axis=1)  # martingal: E[r] = 1
RATIO = np.exp(LOG)
PREV_LOG = np.hstack([np.zeros((N_PATHS, 1)), LOG[:, :-1]])
PREV = np.exp(PREV_LOG)
U_T, U_S, U_C = (_rng.random((N_PATHS, STEPS)) for _ in range(3))
OPEN = PREV * np.exp(_rng.normal(0, 0.004, (N_PATHS, STEPS)))
HIGH = np.maximum(OPEN, RATIO) * np.exp(np.abs(_rng.normal(0, 0.006, (N_PATHS, STEPS))))
LOW = np.minimum(OPEN, RATIO) * np.exp(-np.abs(_rng.normal(0, 0.006, (N_PATHS, STEPS))))
TGT, STP = 1.12, 0.75
TOUCHES = {
    "close": None,
    "bridge": {"target": bridge_touch(PREV_LOG.copy(), LOG.copy(), math.log(TGT), SD * SD, U_T, False),
               "stop": bridge_touch(PREV_LOG.copy(), LOG.copy(), math.log(STP), SD * SD, U_S, True),
               "closeout_u": U_C, "var": SD * SD},
    "bar": {"target": HIGH >= TGT, "stop": LOW <= STP, "low": LOW, "open": OPEN, "high": HIGH},
    "grid": {"target": None, "stop": None, "closeout_u": U_C, "var": SD * SD, "close_levels": True},
}


def plan(leverage: float, closeout: float = 1.0, warning: float | None = None, extra: float = 0.0,
         swap: float = 0.0002) -> ExecutionPlan:
    """Poziție de 10.000 (100 × 100); capital = marja + jumătatea de spread + ``extra`` × valoarea (ca în test_m39)."""
    cfg = InstrumentConfig("cfd", leverage=leverage, margin_closeout_level=closeout, financing_daily_rate=swap or None,
                           spread_pct=0.001)
    return ExecutionPlan(instrument=cfg, capital=10_000.0 * (1 / leverage + 0.001 / 2 + extra), units=100.0, spot=100.0,
                         target_ratio=TGT, stop_ratio=STP, periods_per_year=252, margin_warning_level=warning)


def costs_first_bar(p: ExecutionPlan) -> float:
    """Spread-ul întreg (intrare + ieșirea în stres) + finanțarea primei bare, la prețul de start (= M39 E1, levier 1)."""
    return p.notional * p.instrument.spread_entry / 2 + p.notional * p.instrument.spread_stress / 2 \
        + p.daily_financing * p.notional


@pytest.mark.parametrize("mode", list(TOUCHES))
@pytest.mark.parametrize("leverage", LEVERAGES)
@pytest.mark.parametrize("extra", [0.0, 0.00005])  # rezerva 0 (cazul AI-ului) și restul rotunjirii (< MARGIN_REST·N)
def test_reached_on_entry_below_the_leverage_closes_in_the_first_bar(leverage: float, mode: str, extra: float) -> None:
    p = plan(leverage, 1.0, extra=extra)
    assert instrument.closeout_kind(p) == "entry", "pragul atins la intrare trebuie recunoscut și sub levier"
    out = execute_paths(RATIO, p, {"H": STEPS}, TOUCHES[mode])["H"]
    for name, arr in out.items():
        assert np.isfinite(np.asarray(arr, dtype=float)).all(), (mode, name)
    assert (out["exit_code"] == EXIT_CLOSEOUT).all() and (out["bars_held"] == 1).all(), (
        mode, float((out["exit_code"] == EXIT_CLOSEOUT).mean()))
    pnl = out["pnl"]
    se = float(pnl.std(ddof=1) / math.sqrt(pnl.size))
    assert pnl.mean() <= -costs_first_bar(p) + 4 * se + 1e-9, (mode, pnl.mean(), -costs_first_bar(p), se)
    if mode in ("bridge", "grid"):  # la începutul primului pas: prețul de start, exact (ca la levier 1)
        np.testing.assert_allclose(out["exit_ratio"], 1.0, rtol=0, atol=0)
        np.testing.assert_allclose(pnl, -costs_first_bar(p), rtol=1e-12)
    if mode == "bar":  # istoricul: la Open-ul primei bare (ca la levier 1)
        np.testing.assert_allclose(out["exit_ratio"], OPEN[:, 0], rtol=0, atol=1e-12)


@pytest.mark.parametrize("leverage", (5.0, 20.0, 30.0))
@pytest.mark.parametrize("mode", list(TOUCHES))
def test_a_warning_already_reached_on_entry_is_warned_everywhere(leverage: float, mode: str) -> None:
    """Avertizarea 120% cu nivelul de la intrare ≈ 100%: 100%, nu 99,9 / 97,2 / 95,2% (A6.4); ieșirile neschimbate."""
    p = plan(leverage, 0.5, warning=1.2)
    out = execute_paths(RATIO, p, {"H": STEPS}, TOUCHES[mode])["H"]
    assert out["margin_warned"].all(), float(out["margin_warned"].mean())


def _old_reached(p: ExecutionPlan, level: float | None) -> bool:
    """``_reached_at_entry`` la m40-start (garda k > 0)."""
    lev = p.instrument.effective_leverage
    if not level or instrument._margin_slope(level, lev) > 0:
        return False
    return p.capital - p.entry_cost <= level * p.notional / lev + instrument.MARGIN_REST * p.notional


OLD_CASES = [(lev, co, w, extra, swap) for lev, co, w, extra, swap in itertools.product(
    LEVERAGES, (0.5, 0.55, 1.0), (None, 0.55, 1.0, 1.2), (0.001, 0.01, 0.3), (0.0, 0.0002))]


@pytest.mark.parametrize("mode", list(TOUCHES))
def test_old_cases_are_bitwise_the_same(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nivelul de la intrare peste prag (+ restul rotunjirii): toate ieșirile identice cu formula veche."""
    seen = 0
    for lev, co, w, extra, swap in OLD_CASES:
        p = plan(lev, co, warning=w, extra=extra, swap=swap)
        lvl = (p.capital - p.entry_cost) / (p.notional / lev)
        if any(t is not None and lvl <= t + instrument.MARGIN_REST * lev for t in (co, w)):
            continue  # atins la intrare: alt test
        new = execute_paths(RATIO, p, {"H": STEPS, "h": 20}, TOUCHES[mode])
        with monkeypatch.context() as m:
            m.setattr(instrument, "_reached_at_entry", _old_reached)
            old = execute_paths(RATIO, p, {"H": STEPS, "h": 20}, TOUCHES[mode])
        assert all(np.array_equal(new[h][k], old[h][k]) for h in old for k in old[h]), (lev, co, w, extra, swap)
        seen += 1
    assert seen > 100


# ------------------------------------------------------------------------- analiza întreagă, aplicația, scanarea
@pytest.fixture(scope="module")
def dm(tmp_path_factory: pytest.TempPathFactory) -> DataManager:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path_factory.mktemp("m40e2") / "cache"), [Provider()])
    manager.load("TST.DE")
    return manager


def analyse(dm: DataManager, tmp: Any, leverage: float, lang: str = "ro", closeout: float = 1.0) -> Any:
    """Cazul raportat (--margin = capitalul, lot fracționar): cantitatea limitată de capital, deci marja + costurile de intrare
    = capitalul și nivelul de la intrare = 100% (restul rotunjirii)."""
    sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"6m": 0.5, "1y": 1.0}, n_paths=400,
                                               models=("gbm", "bootstrap"), levels_mode="intraday")
    cfg = InstrumentConfig("cfd", leverage=leverage, margin_closeout_level=closeout, financing_daily_rate=0.0003,
                           spread_pct=0.001)
    with i18n.using(lang):
        return pipeline.run_full_analysis("TST.DE", dm, levels=TradeLevels(None, 112.0, 75.0), capital=10_000.0,
                                          notional=10_000.0 * leverage, lot_size=0.0001, sim_config=sim_cfg,
                                          risk_config=risk_cfg,
                                          out_dir=tmp, instrument=cfg, copy_prompt=False, archive=False, replay=False,
                                          sensitivity=False, prompt_lang=lang)


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("leverage", [1.5, 5.0, 30.0])
def test_the_whole_analysis_is_closed_on_entry(dm: DataManager, tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
                                               leverage: float, lang: str) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    res = analyse(dm, tmp_path, leverage, lang)
    ex = res.execution
    assert instrument.closeout_kind(ex.plan) == "entry"
    for h in ("6m", "1y"):
        assert ex.median_over_models(h, "prob_closeout") == 1.0
        assert ex.median_over_models(h, "ev_eur") < 0
    found = [a for a in res.alerts.items if a.key == "closeout_at_entry"]
    assert len(found) == 1 and found[0].severity == alerts.BLOCKS, [a.key for a in res.alerts.items]
    ids = res.plain_summary.ids
    assert "alerts_blocks" in ids and "breakeven" not in ids, ids
    plain = " ".join(str(s) for s in res.plain_summary.sentences)
    page = res.html_path.read_text(encoding="utf-8")
    with i18n.using(lang):
        gain = "câștigă" if lang == "ro" else "makes"  # i18n: date
        assert gain not in plain, plain
        for bad in (("o scădere de 0,0%", "egal cu levierul", "la orice preț") if lang == "ro"  # i18n: date
                    else ("a fall of 0.0%", "equals the leverage", "at any price")):
            assert bad not in page and bad not in res.prompt, bad


def test_at_leverage_one_only_the_new_warning_appears(dm: DataManager, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Levier 1 (misiunea 39): cifrele neschimbate; apare doar avertismentul care blochează decizia."""
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    res = analyse(dm, tmp_path, 1.0)
    assert instrument.closeout_kind(res.execution.plan) == "entry"
    assert [a.key for a in res.alerts.items if a.severity == alerts.BLOCKS] == ["closeout_at_entry"]


def test_the_scan_row_is_closed_on_entry(dm: DataManager, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    cfg = InstrumentConfig("cfd", leverage=5.0, margin_closeout_level=1.0, financing_daily_rate=0.0003, spread_pct=0.001)
    s = scan.ScanSettings(horizons={"6m": 0.5, "1y": 1.0}, focus="1y", n_paths=300, seed=1, instrument=cfg, models=("gbm",))
    row = scan.analyze_scan_item(scan.ScanItem("TST.DE", "TST.DE", "TST.DE", ("TST.DE",), notional=50_000.0), dm, s)
    assert isinstance(row, scan.ScanRow), row
    assert row.prob_closeout == 1.0 and row.net_median < 0
    text = " ".join(str(n) for n in row.notes)
    assert str(i18n.t("alerts.match.closeout_at_entry")) in text, row.notes


def test_the_new_warning_has_a_rule_and_a_reason() -> None:
    assert "closeout_at_entry" in plain_summary.BLOCKED_REASONS
    with i18n.using("ro"):
        text = instrument.closeout_at_entry_text(plan(5.0, 1.0))
        assert alerts.classify(str(text)) == ("closeout_at_entry", alerts.BLOCKS)
        assert "pornește pe nivelul la care brokerul o închide" in str(text)  # i18n: date
    assert instrument.closeout_at_entry_text(plan(5.0, 0.5)) is None  # nivelul de la intrare peste prag


# ------------------------------------------------------------------------- din revizuirea E2
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_warning_variant_follows_the_reserve_and_promises_nothing_false(lang: str) -> None:
    """Rezerva 0 → „nu trece de prag”; rezervă mică → suma ei, fără „restul rotunjirii” (poate fi aleasă de utilizator);
    nicio promisiune „rezultatul e practic doar costurile” (la bootstrap ieșirea e la Open-ul primei bare)."""
    words = {"ro": ("nu trece de pragul", "restul rotunjirii", "doar costurile", "rămâne deschisă doar cu equity-ul peste"),  # i18n: date
             "en": ("does not exceed the forced", "remainder of rounding", "just the costs",
                    "stays open only with the equity above")}[lang]
    with i18n.using(lang):
        flat = str(instrument.closeout_at_entry_text(plan(5.0, 1.0)))
        rest = str(instrument.closeout_at_entry_text(plan(5.0, 1.0, extra=0.00005)))
        line = " ".join(str(x) for x in instrument.margin_lines(plan(5.0, 1.0, extra=0.00005)))
    assert words[0] in flat and words[0] not in rest, (flat, rest)
    assert ("0,50" if lang == "ro" else "0.50") in rest, rest
    for text in (flat, rest, line):
        assert not any(w in text for w in words[1:]), text


def test_the_scan_row_keeps_the_price_label(dm: DataManager, monkeypatch: pytest.MonkeyPatch) -> None:
    """Închisă la intrare, cu stop: coloana „Țintă înainte de stop” rămâne a prețului — eticheta E1 nu se pierde."""
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    cfg = InstrumentConfig("cfd", leverage=5.0, margin_closeout_level=1.0, financing_daily_rate=0.0003, spread_pct=0.001)
    s = scan.ScanSettings(horizons={"6m": 0.5, "1y": 1.0}, focus="1y", n_paths=300, seed=1, target_pct=0.04, stop_pct=0.02,
                          instrument=cfg, models=("gbm",), risk_fraction=0.5)
    row = scan.analyze_scan_item(scan.ScanItem("TST.DE", "TST.DE", "TST.DE", ("TST.DE",)), dm, s)
    assert isinstance(row, scan.ScanRow) and row.prob_closeout == 1.0, row
    text = " ".join(str(n) for n in row.notes)
    assert str(i18n.t("alerts.match.closeout_at_entry")) in text and "a prețului" in text, row.notes  # i18n: date


def test_the_public_methodology_names_the_exception() -> None:
    import repo_layout

    text = repo_layout.public_doc("docs/METHODOLOGY.md").read_text(encoding="utf-8")
    assert "or one already reached on entry" in text
    assert "rounding remainder" not in text


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_margin_line_agrees_with_the_warning_at_a_zero_reserve(lang: str) -> None:
    """Verificarea reparațiilor E2: cu rezerva 0 (zgomot de virgulă mobilă), avertismentul spune „nu trece de prag”, iar
    linia marjei spunea „rămân doar 0,00 EUR peste el” — aceeași regulă a rezervei afișate în ambele."""
    with i18n.using(lang):
        line = " ".join(str(x) for x in instrument.margin_lines(plan(5.0, 1.0)))
    assert ("doar 0,00" if lang == "ro" else "only 0.00") not in line, line  # i18n: date
    assert ("atins deja la intrare" if lang == "ro" else "already reached on entry") in line, line  # i18n: date


def test_the_docs_say_where_the_first_bar_exit_is_on_closes() -> None:
    import repo_layout

    text = " ".join(repo_layout.public_doc("docs/METHODOLOGY.md").read_text(encoding="utf-8").split())
    assert "position closes at the start of the first step (on closes, at the first close)" in text
    assert "+ restul rotunjirii" not in (Path(instrument.__file__).read_text(encoding="utf-8"))  # i18n: date
