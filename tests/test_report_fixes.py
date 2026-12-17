"""Teste pentru corecturile din rapoarte: monedă, capital nespecificat, prag de echilibru, valoare așteptată, nivelurile
față de volatilitate, metodologia dinamică. Fără rețea (provider fals, traiectorii construite)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import repo_layout

from currency import QuoteCurrency, currency_warning, detect_currency
from data_manager import DataManager, DataManagerConfig
from expectancy import EV_NOTE, expectancy, expectancy_lines, threshold_sentence
from instrument import (
    NOMINAL_CAPITAL,
    InstrumentConfig,
    breakeven_threshold,
    build_plan,
    execute_paths,
    execution_table,
    scope_lines,
    summarize_execution,
)
from level_context import context_lines, typical_daily_move
from pipeline import run_full_analysis
from simulation import MODEL_LABELS, SimulationConfig
from sizing import TradeLevels


# ------------------------------- moneda ------------------------------- #
@pytest.mark.parametrize("symbol,code", [
    *[(f"ABC{s}", "EUR") for s in (".DE", ".PA", ".AS", ".MI", ".MC", ".BR", ".LS", ".HE", ".VI")],
    ("VOD.L", "GBP"), ("VOD.UK", "GBP"), ("NESN.SW", "CHF"), ("VOLV-B.ST", "SEK"), ("NOVO-B.CO", "DKK"),
    ("EQNR.OL", "NOK"), ("PKN.WA", "PLN"), ("AAPL.US", "USD"), ("AAPL", "USD"), ("BTC-USD", "USD"),
    ("^IXIC", None), ("AUDUSD=X", None), pytest.param("^GSPC", "USD", marks=repo_layout.needs_preset),
    ("0700.HK", None), ("BTC-EUR", "EUR"), ("", None),
])
def test_currency_from_every_suffix(symbol: str, code: str | None) -> None:
    cur = detect_currency(symbol)
    assert cur.code == code
    assert cur.minor_unit == (code == "GBP")


def test_currency_warning_and_labels() -> None:
    assert currency_warning(detect_currency("SAP.DE")) is None
    gbp = currency_warning(detect_currency("VOD.L"))
    assert gbp is not None and gbp.startswith("Instrumentul e cotat în GBP (prețuri în pence); conversia în EUR (curs "
                                              "valutar) nu e modelată; costurile și P&L-ul în EUR sunt aproximative")
    usd = currency_warning(detect_currency("AAPL.US"))
    assert usd is not None and "cotat în USD;" in usd and "1 USD = 1 EUR" in usd
    unknown = currency_warning(detect_currency("^IXIC"))  # misiunea 30: ^GSPC / EURUSD=X sunt legate de XTB (USD); exemplele de monedă necunoscută: simboluri nelegate
    assert unknown is not None and "cotat în monedă necunoscută" in unknown
    assert QuoteCurrency("GBP", True).price_label(0.01) == "GBP" and QuoteCurrency("GBP", True).price_label() == "GBp"
    assert QuoteCurrency(None).price_label() == "(monedă necunoscută)"


# ------------------------------- prag și valoare așteptată ------------------------------- #
def test_breakeven_threshold_by_hand() -> None:
    free, _ = build_plan(InstrumentConfig("shares"), 100.0, TradeLevels(target=120, stop=90), 252, units=100)
    th = breakeven_threshold(free)  # type: ignore[arg-type]
    assert th is not None and th.reward_risk == pytest.approx(2.0) and th.gross == pytest.approx(1 / 3)
    assert th.net == pytest.approx(1 / 3)  # fără costuri: pragul net = cel brut
    assert "pragul de echilibru 33,3% (fără costuri configurate, R = 2,00) — sub prag cu 3,3 pp" in threshold_sentence(
        th, 0.3, "1y")
    cfg = InstrumentConfig("shares", spread_pct=0.002, commission_fixed_eur=5.0)
    plan, _ = build_plan(cfg, 100.0, TradeLevels(target=120, stop=90), 252, units=100)
    notional = 100 * 100.0
    entry = notional * 1.001
    win = notional * 1.2 * 0.999 - entry - 5 - 5
    loss = entry + 5 + 5 - notional * 0.9 * 0.999
    th2 = breakeven_threshold(plan)  # type: ignore[arg-type]
    assert th2 is not None and th2.win_eur == pytest.approx(win) and th2.loss_eur == pytest.approx(loss)
    assert th2.net == pytest.approx(loss / (win + loss)) and th2.net > th2.gross  # costurile ridică pragul
    assert "sub prag cu 3,1 pp" in threshold_sentence(th2, th2.net - 0.031, "1y")
    assert "peste prag cu 2,0 pp" in threshold_sentence(th2, th2.net + 0.02, "1y")
    assert breakeven_threshold(build_plan(cfg, 100.0, TradeLevels(stop=90), 252, units=1)[0]) is None  # type: ignore[arg-type]


def _paths(n_target: int, n_stop: int, stop_exit: float = 0.9, steps: int = 10) -> np.ndarray:
    """Traiectorii construite: ținta (1.2) atinsă la bara 3, stopul la bara 2 cu ieșire la ``stop_exit`` (gap)."""
    up = np.tile([1.05, 1.1, 1.2] + [1.2] * (steps - 3), (n_target, 1))
    down = np.tile([0.95, stop_exit] + [stop_exit] * (steps - 2), (n_stop, 1))
    return np.vstack([up, down])


@pytest.mark.parametrize("costs", [False, True])
def test_expected_value_on_constructed_paths(costs: bool) -> None:
    cfg = InstrumentConfig("shares", spread_pct=0.002, commission_fixed_eur=5.0) if costs else InstrumentConfig("shares")
    plan, _ = build_plan(cfg, 100.0, TradeLevels(target=120, stop=90), 252, capital=10_000, units=100)
    assert plan is not None
    out = {"h": execute_paths(_paths(40, 60), plan, {"h": 10})["h"]}
    rep = summarize_execution({"m": SimpleNamespace(path_outputs=out)}, plan, {"h": 10})
    s = rep.stats["m"]["h"]
    win, loss = plan.pnl_at(1.2), -plan.pnl_at(0.9)
    assert s.ev_eur == pytest.approx(0.4 * win - 0.6 * loss)  # 40% țintă / 60% stop, calculat de mână
    assert s.ev_r == pytest.approx((0.4 * win - 0.6 * loss) / loss) and s.ev_pct == pytest.approx(s.ev_eur / 10_000)
    if not costs:
        assert s.ev_r == pytest.approx(0.4 * 2 - 0.6)  # = 0,2 R: R = 2, fără costuri
    gap = {"h": execute_paths(_paths(40, 60, stop_exit=0.85), plan, {"h": 10})["h"]}  # gap: ieșire la 0,85, nu la 0,9
    s_gap = summarize_execution({"m": SimpleNamespace(path_outputs=gap)}, plan, {"h": 10}).stats["m"]["h"]
    assert s_gap.ev_eur == pytest.approx(0.4 * win + 0.6 * plan.pnl_at(0.85)) and s_gap.ev_eur < s.ev_eur


def test_net_table_drops_plan_column_and_hides_stop_median() -> None:
    plan, _ = build_plan(InstrumentConfig("shares"), 100.0, TradeLevels(target=120, stop=90), 252, capital=10_000,
                         units=100)
    out = {"h": execute_paths(_paths(30, 70), plan, {"h": 10})["h"]}
    rep = summarize_execution({"gbm": SimpleNamespace(path_outputs=out)}, plan, {"h": 10})
    head, rows = execution_table(rep, ["h"], MODEL_LABELS)
    assert "P(pierdere > plan la stop)" not in head and "P(pierdere > 1,5× plan)" in head
    assert "Alunecare medie sub stop" in head and head[2:4] == ["EV net (% capital)", "EV net (R)"]
    assert rows[0][head.index("Mediană netă")] == "= stop"  # stopul în 70% din cazuri: mediana e pierderea la stop
    assert rows[0][head.index("EV net (R)")] == "-0,10 R"  # 0,3 × 2 − 0,7 × 1


# ------------------------------- capital nespecificat ------------------------------- #
class FakeProvider:
    name = "fake"

    def __init__(self, ohlc: bool = True) -> None:
        self.ohlc = ohlc

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(sum(map(ord, symbol)))
        idx = pd.bdate_range("2019-01-01", periods=1400)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, idx.size)))
        span = 1.01 if self.ohlc else 1.0
        df = pd.DataFrame({"Open": close, "High": close * span, "Low": close / span, "Close": close,
                           "Adj Close": close, "Volume": 1.0}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def manager(tmp_path: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [FakeProvider()])


SIM = SimulationConfig(n_paths=300, horizons={"1m": 1 / 12, "3m": 0.25, "1y": 1.0})


def _levels(dm: DataManager, symbol: str = "AAA.DE") -> TradeLevels:
    last = float(dm.load(symbol).frame["Adj Close"].iloc[-1])
    return TradeLevels(last, last * 1.2, last * 0.9)


@pytest.mark.slow
def test_without_capital_position_is_risk_sized_example(manager: DataManager, tmp_path: Path) -> None:
    lv = _levels(manager)
    res = run_full_analysis("AAA.DE", manager, levels=lv, sim_config=SIM, out_dir=tmp_path / "a", copy_prompt=False,
                            instrument=InstrumentConfig("shares", spread_pct=0.001))
    assert res.sizing_example and res.sizing is not None and res.execution is not None
    plan = res.execution.plan
    assert plan.nominal_capital and plan.capital == NOMINAL_CAPITAL and plan.risk_fraction == 0.01
    assert res.sizing.risk_amount <= 0.01 * NOMINAL_CAPITAL and res.sizing.risk_fraction_actual > 0.008  # acțiuni întregi
    assert plan.notional < 0.2 * NOMINAL_CAPITAL  # nu tot capitalul: stop la −10% → ~10% din cont
    notice = ("Capital nespecificat: cifrele nete sunt pentru un cont exemplu de 10.000 EUR cu risc 1% la stop; "
              "dă --capital")
    assert res.notices[0].startswith(notice)
    html = res.html_path.read_text(encoding="utf-8")
    assert notice in html and "Dimensionarea poziției — EXEMPLU (capital nespecificat)" in html
    assert html.index(notice) < html.index("Ce spun simulările")  # vizibil la început
    assert "## AVERTISMENTE" in res.prompt and notice in res.prompt and "Poziție EXEMPLU" in res.prompt
    given = run_full_analysis("AAA.DE", manager, levels=lv, capital=20_000, risk_fraction=0.02, sim_config=SIM,
                              out_dir=tmp_path / "b", copy_prompt=False, instrument=InstrumentConfig("shares"))
    assert not given.sizing_example and not any("Capital nespecificat" in n for n in given.notices)
    assert given.sizing is not None and given.sizing.risk_amount <= 0.02 * 20_000
    capped = run_full_analysis("AAA.DE", manager, levels=lv, risk_fraction=0.5, max_position_fraction=0.2,
                               sim_config=SIM, out_dir=tmp_path / "c", copy_prompt=False,
                               instrument=InstrumentConfig("shares"))
    assert capped.execution is not None and capped.execution.plan.notional <= 0.2 * NOMINAL_CAPITAL + 1e-6
    no_stop = run_full_analysis("AAA.DE", manager, levels=TradeLevels(target=lv.target), sim_config=SIM,
                                out_dir=tmp_path / "d", copy_prompt=False, instrument=InstrumentConfig("shares"))
    # misiunea 5 (2.4): acțiunile fără stop nu mai primesc tot contul — cer alocarea, fără cifre nete până atunci
    assert no_stop.notices[0].startswith("Fără alocare") and no_stop.execution is None


def test_build_plan_sizes_by_risk_when_units_missing() -> None:
    plan, _ = build_plan(InstrumentConfig("shares"), 100.0, TradeLevels(stop=90), 252, risk_fraction=0.01)
    assert plan is not None and plan.units == 10 and plan.risk_fraction == 0.01  # 100 EUR risc / 10 EUR pe acțiune
    # misiunea 5 (2.4): fără stop, acțiunile cer alocarea explicită; cu 100% din cont → tot capitalul (spread 0)
    none, warnings = build_plan(InstrumentConfig("shares"), 100.0, TradeLevels(target=120), 252)
    assert none is None and warnings[0].startswith("Fără alocare")
    full, _ = build_plan(InstrumentConfig("shares"), 100.0, TradeLevels(target=120), 252, allocation=1.0)
    assert full is not None and full.units == 100 and full.risk_fraction is None


# ------------------------------- metodologie, EV, niveluri în raport ------------------------------- #
@pytest.mark.slow
def test_methodology_is_dynamic(manager: DataManager, tmp_path: Path) -> None:
    assert "sunt incluse în cifrele nete" in scope_lines(InstrumentConfig("shares", spread_pct=0.001))[0]
    assert "nu sunt configurate" in scope_lines(InstrumentConfig("shares"))[0]
    assert "nu sunt incluse" in scope_lines(None)[0]
    assert scope_lines(None, "GBP (prețuri în pence)")[3].startswith("Cursul valutar nu e modelat")
    lv = _levels(manager, "VOD.L")
    res = run_full_analysis("VOD.L", manager, levels=lv, sim_config=SIM, out_dir=tmp_path, copy_prompt=False,
                            instrument=InstrumentConfig("shares", spread_pct=0.001))
    html = res.html_path.read_text(encoding="utf-8")
    assert "Nu sunt incluse costuri, taxe, dividende sau curs valutar" not in html
    # misiunea 5 (1.2): moneda e spusă o dată, sus (avertismentul), iar metodologia trimite la el
    ref = res.alerts.ref("currency")
    for text in ("sunt incluse în cifrele nete", "Impozitele personale ale rezidentului (pe câștig și pe dividende) nu "
                 "sunt modelate", "prețul ajustat (randament total)", f"Cursul valutar: vezi avertismentul {ref}."):
        assert text in html and text in res.prompt
    assert "Cursul valutar nu e modelat" not in html
    assert "nu include știri, regimuri macro sau gap-uri" not in res.prompt
    assert res.currency is not None and res.currency.code == "GBP"
    assert any(n.startswith("Instrumentul e cotat în GBP") for n in res.notices)
    assert "la " in html and " GBp = " in html  # prețul poziției în moneda de cotare (pence, fără --price-scale)


@pytest.mark.slow
def test_report_has_expectancy_and_levels_sections(manager: DataManager, tmp_path: Path) -> None:
    lv = _levels(manager)
    res = run_full_analysis("AAA.DE", manager, levels=lv, capital=10_000, sim_config=SIM, out_dir=tmp_path,
                            copy_prompt=False, instrument=InstrumentConfig("shares", commission_fixed_eur=3.0))
    html = res.html_path.read_text(encoding="utf-8")
    assert "Valoarea așteptată și pragul de echilibru" in html and EV_NOTE in html
    assert "față de pragul de echilibru" in html and "după costuri" in html
    assert "Nivelurile tale față de volatilitate" in html and "σ anual" in html and "ATR 14 din OHLC" in html
    assert "### Valoarea așteptată și pragul de echilibru" in res.prompt
    assert "## Nivelurile țintă/stop față de volatilitate" in res.prompt
    exp = expectancy(res.simulation, res.execution)
    assert exp is not None and exp.threshold is not None and exp.threshold.net > exp.threshold.gross
    assert any("Valoarea așteptată netă per tranzacție la 1y" in x for x in expectancy_lines(exp, "1y"))
    ctx = res.level_context
    assert ctx is not None and ctx.get("stop") is not None
    # „atins în primele 21 de bare” și P(atins) la orizontul de 1m (21 de bare) vin din aceleași traiectorii
    hits21 = np.median([m.first_hit_by_bars["stop"][21] for m in res.simulation.models.values()])
    assert ctx.stop_hit_by_bars[21] == pytest.approx(hits21) == pytest.approx(ctx.stop_hit_by_horizon["1m"])
    assert ctx.stop_hit_by_bars[5] <= ctx.stop_hit_by_bars[10] <= ctx.stop_hit_by_bars[21] <= ctx.stop_hit_by_horizon["3m"]
    assert any(line.startswith("Stopul e la ") and "în 3m probabilitatea simulată" in line for line in context_lines(ctx))
    head = html[html.index("Valoarea așteptată și pragul de echilibru"):]
    assert "recomand" not in head[:3000].lower()


def test_typical_daily_move_atr_and_fallback() -> None:
    idx = pd.bdate_range("2024-01-01", periods=20)
    close = pd.Series(100.0, index=idx)
    frame = pd.DataFrame({"Open": close, "High": close + 2, "Low": close - 1, "Close": close, "Adj Close": close})
    move, source = typical_daily_move(frame)
    assert move == pytest.approx(3 / 100) and source == "ATR 14 din OHLC"  # TR = H − L = 3 în fiecare zi
    flat = pd.Series(np.linspace(100, 119, 20), index=idx)
    only_close = pd.DataFrame({"Open": flat, "High": flat, "Low": flat, "Close": flat, "Adj Close": flat})
    move2, source2 = typical_daily_move(only_close)
    expected = np.mean(np.abs(np.diff(np.log(flat.to_numpy()[-15:]))))
    assert move2 == pytest.approx(expected) and "fără High/Low reale" in source2
