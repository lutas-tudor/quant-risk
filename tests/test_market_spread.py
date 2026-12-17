"""Spread-ul de piață (etapa 4, misiunea 2): cele două intrări (CFD cu markup, acțiune fără), grila de sensibilitate pe
aceleași traiectorii și rata de echilibru a capitalului liber (r*). Profilul ``example`` (fictiv), cu minimul lui de spread."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import analyze
from broker import ORIGIN_LABELS, UNKNOWN_MARKET, cost_banner, load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig
from pipeline import build_configs, run_full_analysis
from shares_compare import (
    MARKET_SPREAD_GRID,
    SPREAD_PAIR_TOLERANCE,
    ComparisonRow,
    FreeCapitalRate,
    GridPoint,
    SpreadGrid,
    VariantStats,
    apply_spread_inputs,
    comparison_lines,
    free_capital_line,
    free_capital_rates,
    grid_lines,
    shares_variant,
)
from sizing import TradeLevels
import i18n
from i18n import format_value as fv  # formatul afișat (limba română în teste)

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)


@pytest.fixture()
def with_markup(tmp_path: Path) -> Path:
    """Profilul example cu un markup de 0,12% (valoare inventată) pe SAP.DE și AAPL.US."""
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "example")
    path = root / "example" / "instruments.csv"
    text = path.read_text(encoding="utf-8")
    for sym in ("SAP.DE,cfd,EUR", "AAPL.US,cfd,USD"):
        text = text.replace(f"{sym},EXEMPLU fictiv / fictitious EXAMPLE,acțiuni,,15,0.0015,", f"{sym},EXEMPLU fictiv / fictitious EXAMPLE,acțiuni,,15,0.0012,", 1)
    path.write_text(text, encoding="utf-8")
    return root


class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(12)
        idx = pd.bdate_range("2018-01-01", periods=1500)
        close = 200 * np.exp(np.cumsum(rng.normal(0.0001, 0.013, len(idx))))
        return pd.DataFrame({"Open": close, "High": close * 1.006, "Low": close * 0.994, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


# --------------------------------------------------------------------------- #
# (a) cele patru reguli
# --------------------------------------------------------------------------- #
def test_only_shares_given_cfd_is_shares_plus_markup(with_markup: Path) -> None:
    broker = load_broker("example", with_markup)
    res = resolve_instrument_config("SAP.DE", broker, kind="cfd", today=TODAY)
    assert res.spread_is_floor and res.config.spread_pct == 0.0012
    out = apply_spread_inputs(res, 0.0005)
    assert out.config.spread_pct == pytest.approx(0.0017) and not out.spread_is_floor  # 0,05% + 0,12%
    row = next(f for f in out.provenance if f.label == "Spread")
    assert row.origin == "derivat_cfd" and row.origin_label == ORIGIN_LABELS["derivat_cfd"]
    assert row.detail == "spread-ul acțiunii (linia de comandă) + markup-ul brokerului 0,12%"
    assert not any("MINIMUL brokerului" in w for w in out.warnings)  # nu mai e minimul: e derivat din valoarea ta
    assert "spread acțiune reală (CFD = acțiune + markup) 0,05% (linia de comandă)" in cost_banner(out)
    sh = shares_variant("SAP.DE", out.config, out, broker, {}, {}, today=TODAY, shares_spread=0.0005)
    sh_row = next(f for f in sh.resolved.provenance if f.label == "Spread")
    assert sh.config.spread_pct == 0.0005 and (sh_row.origin, sh_row.detail) == ("manual", "linia de comandă")


def test_only_cfd_given_shares_are_cfd_minus_markup(with_markup: Path) -> None:
    broker = load_broker("example", with_markup)
    res = resolve_instrument_config("SAP.DE", broker, {"spread_pct": 0.0042}, kind="cfd", today=TODAY)
    assert apply_spread_inputs(res, None) is res
    sh = shares_variant("SAP.DE", res.config, res, broker, {}, {}, today=TODAY)
    assert sh.config.spread_pct == pytest.approx(0.003)  # max(0,42% − 0,12%, 0)
    low = resolve_instrument_config("SAP.DE", broker, {"spread_pct": 0.001}, kind="cfd", today=TODAY)  # 0,10% < markup
    assert shares_variant("SAP.DE", low.config, low, broker, {}, {}, today=TODAY).config.spread_pct == 0.0


@pytest.mark.parametrize(("cfd", "shares", "warned"), [
    (0.0018, 0.0005, False),  # 0,13% față de markup 0,12%: abatere 8,3%
    (0.00156, 0.0, False),    # 0,156% = 1,3 × 0,12%: exact 30%, nu (prag strict)
    (0.006, 0.0005, True),    # 0,55% față de 0,12%: abatere 358%
    (0.0012, 0.0005, True),   # 0,07% față de 0,12%: abatere 41,7% (CFD citit prea mic)
])
def test_both_given_are_kept_and_checked_against_the_markup(with_markup: Path, cfd: float, shares: float,
                                                            warned: bool) -> None:
    broker = load_broker("example", with_markup)
    res = resolve_instrument_config("SAP.DE", broker, {"spread_pct": cfd}, kind="cfd", today=TODAY)
    out = apply_spread_inputs(res, shares)
    assert out.config.spread_pct == cfd  # păstrat ca atare
    assert abs((cfd - shares) - 0.0012) / 0.0012 > SPREAD_PAIR_TOLERANCE + 1e-12 if warned else True
    assert any("posibilă eroare de citire" in w for w in out.warnings) == warned


def test_none_given_both_marked_optimistic(with_markup: Path) -> None:
    broker = load_broker("example", with_markup)
    res = resolve_instrument_config("SAP.DE", broker, kind="cfd", today=TODAY)
    cfd_row = next(f for f in res.provenance if f.label == "Spread")
    assert cfd_row.origin == "minim" and cfd_row.note.startswith(UNKNOWN_MARKET)
    sh = shares_variant("SAP.DE", res.config, res, broker, {}, {}, today=TODAY)
    sh_row = next(f for f in sh.resolved.provenance if f.label == "Spread")
    assert sh.config.spread_pct == 0.0 and UNKNOWN_MARKET in sh_row.note


# --------------------------------------------------------------------------- #
# (b) grila: aceleași traiectorii; diferența nu depinde de spread-ul de piață
# --------------------------------------------------------------------------- #
def run(tmp_path: Path, broker_root: Path, symbol: str):  # type: ignore[no-untyped-def]
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(manager.load(symbol).frame["Adj Close"].iloc[-1])
    broker = load_broker("example", broker_root)
    res = resolve_instrument_config(symbol, broker, kind="cfd", today=TODAY)
    variant = shares_variant(symbol, res.config, res, broker, {}, {}, today=TODAY)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=400, seed=9)
    return run_full_analysis(symbol, manager, levels=TradeLevels(p, p * 1.15, p * 0.93), capital=10_000,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "out", copy_prompt=False,
                             sensitivity=False, replay=False, instrument=res.config, cost_sources=res,
                             shares_variant=variant)


@pytest.mark.slow
def test_grid_difference_is_exactly_invariant_without_value_based_costs(tmp_path: Path, with_markup: Path) -> None:
    """SAP.DE (EUR): acțiunile sub plafonul de comision, fără taxe și fără conversie; CFD fără comision și fără
    închideri forțate (capital 10 000, marjă mică) → diferența acțiuni − CFD e aceeași pe toată grila."""
    res = run(tmp_path, with_markup, "SAP.DE")
    grid = res.shares_comparison.grid
    assert grid is not None and grid.horizon == "1y" and [p.market for p in grid.points] == list(MARKET_SPREAD_GRID)
    assert grid.diff_range == pytest.approx(0.0, abs=1e-9)
    assert grid.model_diff_range == pytest.approx(0.0, abs=1e-9)  # și pe fiecare model, nu doar pe mediană
    evs = [p.ev_cfd for p in grid.points]
    assert all(b < a for a, b in zip(evs, evs[1:]))  # nivelul EV scade cu spread-ul
    # punctul de 0% = analiza principală (CFD la minim, acțiuni cu spread derivat 0): aceleași cifre
    row = res.shares_comparison.row("1y")
    assert grid.points[0].ev_cfd == pytest.approx(row.cfd.ev_eur, abs=1e-9)
    assert grid.points[0].ev_shares == pytest.approx(row.shares.ev_eur, abs=1e-9)
    assert grid.points[0].break_even_cfd == pytest.approx(res.execution.break_even_pct, abs=1e-12)
    text = grid_lines(grid)[1]
    assert "variază cu 0,00 EUR între 0% și 0,4%" in text and "nu și diferența dintre ele" in text
    prompt = res.prompt
    assert "### Sensibilitate la spreadul de piață" in prompt and "| Spread de piață (dus-întors) |" in prompt
    assert "<h3>Sensibilitate la spreadul de piață</h3>" in res.html_path.read_text(encoding="utf-8")


def test_grid_difference_moves_a_little_with_value_based_costs(tmp_path: Path, with_markup: Path) -> None:
    """AAPL.US în cont EUR: conversia pe valoare la acțiuni (include spread-ul) și pe rezultat la CFD → diferența
    variază puțin, iar textul spune cât și de ce."""
    grid = run(tmp_path, with_markup, "AAPL.US").shares_comparison.grid
    assert grid.diff_range > 0.001 and grid.model_diff_range > 0.001
    text = grid_lines(grid)[1]
    assert f"variază cu {fv(grid.diff_range, '.2f')} EUR" in text and "costurile proporționale cu valoarea" in text
    assert f"până la {fv(grid.model_diff_range, '.2f')} EUR pe un singur model" in text


def test_grid_text_when_only_the_median_moves() -> None:
    """Pe fiecare model diferența e constantă, dar mediana modelelor se mută: textul nu dă vina pe costuri."""
    points = tuple(GridPoint(m, m + 0.0012, 0.0012 + m, m, -20.0 - 1000 * m, 0.6 - 1000 * m + (0.01 if m == 0.004 else 0))
                   for m in MARKET_SPREAD_GRID)
    grid = SpreadGrid("1y", 0.0012, True, 95.0, points, model_diff_range=0.0)
    text = grid_lines(grid)[1]
    assert "variază cu 0,01 EUR" in text and "vine doar din mediana pe modele" in text
    assert "costurile proporționale" not in text


# --------------------------------------------------------------------------- #
# (c) r* pe valori rotunde
# --------------------------------------------------------------------------- #
def _row(h: str, cfd: float, shares: float) -> ComparisonRow:
    def stats(ev: float) -> VariantStats:
        return VariantStats(ev, None, None, None, None, None, None)
    return ComparisonRow(h, 1.0, stats(cfd), stats(shares), 100.0)


def test_free_capital_rate_with_round_numbers() -> None:
    report = SimpleNamespace(median_over_models=lambda h, attr: {"1y": 126.0, "3m": 0.0}.get(h))
    rows = [_row("1y", -20.0, 0.0), _row("3m", 5.0, 1.0)]
    out = free_capital_rates(rows, report, committed_shares=1_500.0, committed_cfd=300.0, periods_per_year=252)
    # (0 − (−20)) / (1 500 − 300) / (126 / 252) = 20 / 1 200 / 0,5 = 3,33%/an; la 3m durata e 0 → nimic
    assert out == (FreeCapitalRate("1y", pytest.approx(20 / 1200 / 0.5), 20.0, 1200.0, 0.5),)
    neg = free_capital_rates([_row("1y", 5.0, 1.0)], report, 1_500.0, 300.0, 252)
    assert neg[0].rate is None and neg[0].diff_eur == -4.0  # CFD-ul are deja EV mai mare
    assert free_capital_rates(rows, report, 300.0, 300.0, 252) == ()  # fără capital în plus: nu se afișează


def test_free_capital_rate_in_the_analysis(tmp_path: Path, with_markup: Path) -> None:
    cmp = run(tmp_path, with_markup, "SAP.DE").shares_comparison
    fc = next(f for f in cmp.free_capital if f.horizon == "1y")
    row = cmp.row("1y")
    assert fc.diff_eur == pytest.approx(row.diff_eur) and fc.extra_capital == pytest.approx(
        cmp.committed_shares - cmp.committed_cfd)
    line = free_capital_line(cmp)
    assert line in comparison_lines(cmp)
    if fc.rate is not None:
        assert fc.rate == pytest.approx(fc.diff_eur / fc.extra_capital / fc.years)
        # misiunea 14 (A13-48): rata folosită și la costul de oportunitate (2%, configurarea are 0%), nu „0,0%/an”
        assert line.startswith(f"Rata de echilibru a capitalului liber la 1y: {fv(fc.rate * 100, '.1f')}%/an (rata "
                               "fără risc folosită aici și la costul de oportunitate de mai jos: 2,0%/an (configurarea "
                               "are 0%; se folosește rata fără risc a sensibilității))")
        days = fv(fc.years * 365, ',.0f')  # „87 de zile” / „9 zile” (misiunea 17, A13-30: i18n.needs_de)
        assert f"durata medie în poziție {days}{' de' if i18n.needs_de(days) else ''} zile" in line
    else:
        assert line.startswith("La 1y, CFD-ul are deja EV net mai mare")


def test_cli_shares_spread_flag(tmp_path: Path, with_markup: Path, monkeypatch: pytest.MonkeyPatch,
                                capsys: pytest.CaptureFixture[str]) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    argv = ["SAP.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.15:.2f}", "--stop", f"{p * 0.93:.2f}",
            "--capital", "10000", "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(with_markup),
            "--broker-max-age-days", "100000", "--paths", "200", "--horizons", "1y", "--no-replay", "--no-sensitivity",
            "--no-journal", "--no-clipboard", "--instrument-config", str(tmp_path / "gol.toml"),
            "--shares-spread-pct", "0.0005", "--out-dir", str(tmp_path / "o")]
    (tmp_path / "gol.toml").write_text("", encoding="utf-8")
    assert analyze.main(argv) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("Override-uri manuale active: spread acțiune reală (CFD = acțiune + markup) "
                                          "0,05% (linia de comandă).")
    assert "Acțiuni reale (comparația): override-uri manuale active: spread 0,05% (linia de comandă)." in out
    be = (1 + 0.00085) / (1 - 0.00085) - 1  # CFD 0,17% (0,05% + markup 0,12%): break-even ≈ +0,17%
    assert f"break-even fără finanțare pe orizont +{fv(be * 100, '.2f')}%" in out


def test_analysis_page_fields_follow_the_spread_rules(tmp_path: Path, with_markup: Path) -> None:
    import services
    from services import AnalysisParams, AppPaths
    from store import WatchItem

    paths = AppPaths(tmp_path / "data", tmp_path / "reports", tmp_path / "nu-exista.toml", None, with_markup)
    params = AnalysisParams(broker="example", broker_max_age_days=100_000, compare_shares=True)
    item = WatchItem(1, "SAP.DE", "cfd", 200.0, 240.0, 186.0, "", "now", "", "")
    cfd = services.spread_default(item, params, paths, {})
    shares = services.shares_spread_default(item, params, paths, {})
    assert (cfd.value, cfd.floor, shares.value) == (0.0012, 0.0012, 0.0)
    assert shares.origin_label == UNKNOWN_MARKET and UNKNOWN_MARKET in shares.label
    # câmpul acțiunii urmează câmpul CFD scris: 0,45% − 0,12% = 0,33%
    assert services.shares_spread_default(item, params, paths, {}, 0.0045).value == pytest.approx(0.0033)
    origin = services.spread_field_origin
    assert origin(cfd, {}, {}).startswith("estimat: minimul brokerului (optimist)")
    assert origin(cfd, {"spread_pct": 0.004}, {}) == "manual (pagina Analiză)"
    assert origin(cfd, {}, {"shares_spread_pct": 0.0005}) == (  # misiunea 20: valorile derivate sunt „estimat”
        "estimat: derivat (spread acțiune + markup broker) = 0,17%")  # 0,05% + 0,12%
    no_cmp = AnalysisParams(broker="example", broker_max_age_days=100_000, compare_shares=False)
    assert services.shares_spread_default(item, no_cmp, paths, {}) is None  # fără comparație: niciun câmp
