"""Teste pentru backtest_universe.py, compararea derivelor (drift_compare.py) și integrarea în backtest/jurnal.

Fără rețea: seriile sunt construite (provider fals), cu derivă cunoscută acolo unde testul o cere.
"""

from __future__ import annotations

import math
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import backtest
import backtest_universe
import drift_compare
import journal
from backtest import BacktestSettings, run_drift_backtest
from backtest_universe import CATEGORIES, UNIVERSES, category_of, universe_symbols, validate_close
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from drift_compare import ALL, DriftComparison, build_cells, common_points, compare_drifts, effective_n, findings
from journal import BACKTEST_SOURCE, AnalysisFilter, EvaluatedPrediction, aggregate, load_analyses

FAST = dict(horizons={"1m": 1 / 12}, n_paths=200, models=("gbm", "bootstrap"))


def gbm_close(n: int, log_drift: float, vol: float = 0.01, seed: int = 3, start: str = "2008-01-01") -> pd.Series:
    rng = np.random.default_rng(seed)
    values = 100 * np.exp(np.cumsum(rng.normal(log_drift, vol, n)))
    return pd.Series(values, index=pd.bdate_range(start, periods=n), name="Adj Close")


class SeriesProvider:
    name = "serii"

    def __init__(self, data: dict[str, pd.Series]) -> None:
        self.data = data

    def fetch(self, symbol, start, end, interval):
        if symbol not in self.data:
            raise SymbolNotFoundError(f"{symbol} nu există")
        s = self.data[symbol]
        df = pd.DataFrame({"Open": s, "High": s, "Low": s, "Close": s, "Adj Close": s, "Volume": 1.0}, index=s.index)
        return df[(df.index >= start) if start is not None else slice(None)]


def manager(tmp_path: Path, data: dict[str, pd.Series], name: str = "cache") -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / name), [SeriesProvider(data)])


def quiet(_: str) -> None:
    return None


def quantiles(db: Path, drift: str | None = None) -> dict[str, list[float]]:
    out = {}
    for a in load_analyses(db, AnalysisFilter(sources=(BACKTEST_SOURCE,), drift_mode=drift)):
        for p in a.predictions:
            out[f"{a.symbol}|{a.drift_mode}|{a.as_of:%Y-%m-%d}|{p.model}|{p.horizon}"] = list(p.quantiles)
    return out


# ------------------------------- universul ------------------------------- #
def test_universe_lists_and_categories() -> None:
    mixt = universe_symbols("mixt")
    assert len(mixt) == len(set(mixt)) >= 20  # niciun simbol în două categorii
    assert set(mixt) == {s for c in CATEGORIES.values() for s in c.symbols}
    assert universe_symbols("castigatori") == ["SAP.DE", "ASML.AS", "EUNL.DE"]
    assert all(category_of(s) == k for k, c in CATEGORIES.items() for s in c.symbols)
    assert category_of("sap.de") == "castigatori" and category_of("XYZ.DE") == backtest_universe.UNCATEGORIZED
    assert "ING.AS" not in mixt and "INGA.AS" in mixt  # ING.AS nu există pe Yahoo
    with pytest.raises(ValueError, match="univers necunoscut"):
        universe_symbols("nope")


def test_validate_close_window_jumps_and_late_start() -> None:
    close = gbm_close(4000, 0.0002)  # 2008 → 2023
    start = pd.Timestamp("2015-01-01")
    ok = validate_close("X", close, start, None, 5.0, 1.0)
    assert ok.ok and ok.start == start
    pence = close.copy()
    pence[pence.index >= "2016-03-01"] /= 100  # lire în loc de pence (×100) în perioada folosită
    bad = validate_close("X", pence, start, None, 5.0, 1.0)
    assert not bad.ok and "salt de preț suspect (×10" in str(bad.reason) and "pe 01.03.2016" in str(bad.reason)
    old = close.copy()
    old[old.index < "2009-06-01"] *= 100  # split neajustat ÎNAINTE de fereastra de calibrare: nu contează
    assert validate_close("X", old, start, None, 5.0, 1.0).ok
    late = gbm_close(2500, 0.0002, start="2012-06-01")  # prima bară 2012 → prima analiză cu 5 ani de calibrare 2017
    v = validate_close("Y", late, start, None, 5.0, 1.0)
    assert v.ok and v.start is not None and v.start.year == 2017
    short = gbm_close(1500, 0.0002, start="2016-01-01")
    s = validate_close("Z", short, start, None, 5.0, 1.0)
    assert not s.ok and "istoric insuficient" in str(s.reason)


# ------------------------------- fără look-ahead la deriva istorică ------------------------------- #
def test_historical_drift_has_no_look_ahead_and_uses_only_the_calibration_window(tmp_path: Path) -> None:
    close = gbm_close(2200, 0.0004, start="2010-01-01")
    cut = pd.Timestamp("2016-06-30")
    settings = BacktestSettings(start=pd.Timestamp("2016-01-01"), end=cut, calibration_years=2.0,
                                drift_mode="historical", **FAST)

    def run(series: pd.Series, name: str) -> dict[str, list[float]]:
        db = tmp_path / f"{name}.sqlite"
        backtest.run_backtest(["X"], manager(tmp_path, {"X": series}, name), settings, db, quiet)
        return quantiles(db)

    base = run(close, "base")
    future = close.copy()
    future[future.index > cut] *= np.linspace(0.3, 3.0, int((future.index > cut).sum()))  # alt viitor
    assert base and run(future, "future") == base
    ancient = close.copy()  # înainte de fereastra de 2 ani a PRIMEI date (2016-01-29 − 2 ani): invizibil
    ancient[ancient.index < "2013-12-01"] *= np.linspace(0.2, 1.0, int((ancient.index < "2013-12-01").sum()))
    assert run(ancient, "ancient") == base
    inside = close.copy()  # în fereastră: altă medie a randamentelor → altă derivă → alte predicții
    mask = (inside.index >= "2015-01-01") & (inside.index <= "2015-12-31")
    inside[mask] *= np.linspace(1.0, 1.6, int(mask.sum()))
    inside[inside.index > "2015-12-31"] *= 1.6
    changed = run(inside, "inside")
    assert changed.keys() == base.keys() and changed != base
    zero = BacktestSettings(start=settings.start, end=cut, calibration_years=2.0, drift_mode="zero", **FAST)
    db0 = tmp_path / "zero.sqlite"
    backtest.run_backtest(["X"], manager(tmp_path, {"X": close}, "z"), zero, db0, quiet)
    assert list(quantiles(db0).values()) != list(base.values())  # martor: deriva chiar schimbă predicțiile


# ------------------------------- serii construite ------------------------------- #
def _compare_on(tmp_path: Path, series: pd.Series, name: str) -> DriftComparison:
    settings = BacktestSettings(start=pd.Timestamp("2011-01-01"), calibration_years=3.0, horizons={"3m": 0.25},
                                n_paths=300, models=("gbm",), risk_free_rate=0.02)
    dm = manager(tmp_path, {"S": series}, name)
    db = tmp_path / f"{name}.sqlite"
    run = run_drift_backtest(["S"], dm, settings, ("zero", "risk_free", "historical"), db, quiet)
    assert run.ok_symbols == ["S"]
    return compare_drifts(db, lambda _: dm, categorize=lambda _: "test")


@pytest.mark.slow
def test_constructed_series_zero_is_calibrated_without_drift_and_too_pessimistic_with_it(tmp_path: Path) -> None:
    vol = 0.01
    flat = _compare_on(tmp_path, gbm_close(3800, -0.5 * vol**2, vol), "flat")  # E[preț] constant: deriva zero e corectă
    z = flat.cell("zero", ALL, ALL, "3m")
    assert z is not None and abs(z.coverage_90 - 0.90) <= 0.08 and abs(z.mean_pit - 0.5) <= 0.08
    trend = _compare_on(tmp_path, gbm_close(3800, 0.0012, vol), "trend")  # ~+30%/an
    zt, ht = trend.cell("zero", ALL, ALL, "3m"), trend.cell("historical", ALL, ALL, "3m")
    assert zt is not None and ht is not None
    assert zt.mean_pit > 0.6 and zt.median_error > 0  # zero subestimează: realizatul peste mediana simulată
    assert abs(ht.mean_pit - 0.5) < abs(zt.mean_pit - 0.5)  # deriva istorică e mai aproape
    assert abs(ht.coverage_90 - 0.9) < abs(zt.coverage_90 - 0.9)
    assert trend.risk_free_rates == [0.02]
    text = "\n".join(findings(trend))
    assert "Deriva zero — prea pesimistă" in text and "recomand" not in text.lower()
    assert "Pe simbol, deriva zero la 3m (1 simboluri cu date suficiente): prea optimistă (PIT < 0,45) la 0; prea "            "pesimistă (PIT > 0,55) la 1 — S" in text
    assert "Pe ani" not in text  # un singur simbol: ~12 puncte pe an, sub pragul de 30 → fără concluzii pe ani


# ------------------------------- agregare ------------------------------- #
def _ev(symbol: str, as_of: str, drift: str, realized: float, model: str = "gbm", horizon: str = "3m",
        pit: float = 0.5, median: float = 0.0, months: int = 3) -> EvaluatedPrediction:
    a = pd.Timestamp(as_of)
    return EvaluatedPrediction(
        analysis_id=1, symbol=symbol, as_of=a, end_date=a + pd.DateOffset(months=months), model_version="1",
        model=model, horizon=horizon, years=months / 12, realized_return=realized, pit=pit,
        in_90=abs(realized) < 0.1, in_50=abs(realized) < 0.03, prob_loss=0.5, prob_target=None, prob_stop=None,
        prob_target_first=None, hit_target=None, hit_stop=None, first=None, above_95=realized >= 0.1,
        below_5=realized <= -0.1, drift_mode=drift, predicted_median=median,
    )


def test_effective_n_counts_non_overlapping_windows_per_symbol() -> None:
    dates = pd.date_range("2020-01-31", periods=12, freq="ME")
    pts = [(s, d, d + pd.DateOffset(months=3)) for s in ("A", "B") for d in dates]
    assert effective_n(pts) == 8  # ian, apr, iul, oct pe fiecare simbol
    assert effective_n(pts + [("a", dates[0], dates[0] + pd.DateOffset(months=3))]) == 8  # dubluri: nu contează
    assert effective_n([(s, d, d + pd.DateOffset(years=1)) for s in ("A",) for d in dates]) == 1
    assert effective_n([]) == 0


def test_cells_aggregate_by_category_and_model_and_flag_insufficient() -> None:
    dates = pd.date_range("2016-01-31", periods=40, freq="ME")
    ev = []
    for i, d in enumerate(dates):
        for drift, shift in (("zero", 0.05), ("historical", 0.0)):
            ev.append(_ev("WIN", str(d.date()), drift, 0.08 + shift, pit=0.8 if drift == "zero" else 0.5, median=0.0))
            ev.append(_ev("LOSE", str(d.date()), drift, -0.12 if i % 2 else 0.0, model="bootstrap", pit=0.3))
    cat = {"WIN": "castigatori", "LOSE": "in_urma"}
    cells, symbols = build_cells(ev, lambda s: cat[s], min_n=30, min_eff=10)
    by = {(c.drift, c.category, c.model, c.horizon): c for c in cells}
    w0 = by[("zero", "castigatori", ALL, "3m")]
    assert w0.n == 40 and w0.n_points == 40 and w0.n_eff == 14  # ferestre de 3 luni, o dată pe lună
    assert w0.coverage_90 == 0.0 and w0.above_95 == 1.0 and w0.mean_pit == pytest.approx(0.8)
    assert w0.median_error == pytest.approx(0.13) and not w0.insufficient
    l0 = by[("zero", "in_urma", ALL, "3m")]
    assert l0.coverage_90 == 0.5 and l0.below_5 == 0.5 and l0.loss_realized == 0.5
    all0 = by[("zero", ALL, ALL, "3m")]
    assert all0.n == 80 and all0.n_points == 80 and all0.n_eff == 28
    assert by[("zero", ALL, "gbm", "3m")].n == 40 and ("zero", "in_urma", "gbm", "3m") not in by
    assert {c.symbol for c in symbols} == {"WIN", "LOSE"}
    few, _ = build_cells(ev[:20], lambda s: cat[s], min_n=30, min_eff=10)
    assert all(c.insufficient for c in few)


def test_common_points_keep_only_dates_present_for_every_drift() -> None:
    ev = [_ev("A", "2016-01-29", "zero", 0.0), _ev("A", "2016-01-29", "historical", 0.0),
          _ev("A", "2016-02-29", "zero", 0.0)]
    kept, dropped = common_points(ev)
    assert dropped == 1 and {e.as_of for e in kept} == {pd.Timestamp("2016-01-29")}
    single, none = common_points(ev[:1])
    assert none == 0 and single == ev[:1]


def test_journal_cells_are_split_by_drift_only_when_several_drifts_are_present() -> None:
    one = [_ev("A", "2016-01-29", "zero", 0.0)]
    assert aggregate(one)[0].drift_mode is None
    mixed = aggregate(one + [_ev("A", "2016-01-29", "historical", 0.0)])
    assert [c.drift_mode for c in mixed] == ["zero", "historical"]
    assert "derivă historical" in journal._cell_title(mixed[1])


# ------------------------------- rulare pe derive ------------------------------- #
def test_run_drift_backtest_same_dates_and_seeds_rf_only_on_risk_free_and_skips(tmp_path: Path) -> None:
    good = gbm_close(2600, 0.0003, start="2008-01-01")
    jump = good.copy()
    jump[jump.index >= "2014-05-05"] *= 100  # unitate schimbată în fereastra folosită
    dm = manager(tmp_path, {"GOOD": good, "JUMP": jump})
    settings = BacktestSettings(start=pd.Timestamp("2015-01-01"), end=pd.Timestamp("2015-12-31"), calibration_years=3.0,
                                risk_free_rate=0.03, **FAST)
    db = tmp_path / "j.sqlite"
    lines: list[str] = []
    run = run_drift_backtest(["GOOD", "JUMP", "MISSING"], dm, settings, ("zero", "risk_free", "historical"), db,
                             lines.append)
    assert run.ok_symbols == ["GOOD"]
    reasons = dict(run.failed)
    assert "salt de preț suspect" in reasons["JUMP"] and "nu pot fi încărcate" in reasons["MISSING"]
    assert any("[JUMP] sărit" in x for x in lines)
    with sqlite3.connect(db) as con:
        rows = con.execute("SELECT drift_mode, as_of, seed, json_extract(config_json, '$.risk_free_rate') "
                           "FROM analyses").fetchall()
    by_drift: dict[str, set[tuple[str, int]]] = {}
    for drift, as_of, seed, rf in rows:
        by_drift.setdefault(drift, set()).add((as_of, seed))
        assert rf == (0.03 if drift == "risk_free" else 0.0)
    assert len(by_drift) == 3 and by_drift["zero"] == by_drift["risk_free"] == by_drift["historical"]
    assert len(by_drift["zero"]) == 12
    with pytest.raises(ValueError, match="derive permise"):
        run_drift_backtest(["GOOD"], dm, settings, ("nope",), db, quiet)


@pytest.mark.slow
def test_workers_give_identical_predictions(tmp_path: Path) -> None:
    data = {"A": gbm_close(2400, 0.0003, seed=1), "B": gbm_close(2400, -0.0001, seed=2)}
    settings = BacktestSettings(start=pd.Timestamp("2015-01-01"), end=pd.Timestamp("2015-06-30"), calibration_years=3.0,
                                **FAST)
    run_drift_backtest(["A", "B"], manager(tmp_path, data, "c1"), settings, ("zero", "historical"),
                       tmp_path / "1.sqlite", quiet, workers=1)
    run_drift_backtest(["A", "B"], manager(tmp_path, data, "c2"), settings, ("zero", "historical"),
                       tmp_path / "2.sqlite", quiet, workers=2)
    one, two = quantiles(tmp_path / "1.sqlite"), quantiles(tmp_path / "2.sqlite")
    assert one and one == two


# ------------------------------- CLI cap-coadă ------------------------------- #
@pytest.mark.slow
def test_compare_drifts_cli_report_and_journal_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    data = {"AAA.DE": gbm_close(2600, 0.0005, seed=1), "BBB.AS": gbm_close(2600, -0.0002, seed=2)}
    dm = manager(tmp_path, data)
    monkeypatch.setattr(backtest, "build_data_manager", lambda *a, **k: dm)
    monkeypatch.setitem(UNIVERSES, "test", ("AAA.DE", "BBB.AS", "NOPE.XX"))
    db, out = tmp_path / "j.sqlite", tmp_path / "out"
    argv = ["--universe", "test", "--compare-drifts", "--start", "2014-01-01", "--end", "2016-06-30",
            "--calibration-years", "3", "--paths", "200", "--horizons", "1m,3m", "--models", "gbm,bootstrap",
            "--db", str(db), "--out-dir", str(out)]
    assert backtest.main(argv) == 0
    text = capsys.readouterr().out
    assert "rata fără risc 2,00%/an" in text and "[NOPE.XX] sărit" in text and "Deriva zero" in text
    html = next(out.glob("backtest_derive_*.html")).read_text(encoding="utf-8")
    assert html.count("data:image/png;base64,") == 3  # pe categorie, pe ani, PIT pe derivă
    assert "Rata fără risc folosită: 2,00% pe an" in html and "Decizia rămâne a ta." in html
    assert "bias de supraviețuire" in html and "Simboluri sărite" in html and "NOPE.XX" in html
    assert "AAA.DE" in html and "BBB.AS" in html and "Univers: test (3 simboluri propuse, folosite: 2)" in html
    assert "http" not in html
    # aceeași comparație din jurnalul existent, fără a rula din nou
    assert journal.main(["--db", str(db), "evaluate", "--compare-drifts", "--html", "--out-dir", str(out),
                         "--cache-dir", str(tmp_path / "cache")]) == 0
    assert "Deriva istorică" in capsys.readouterr().out and list(out.glob("journal_derive_*.html"))
    # evaluarea standard separă derivele (nu le amestecă în aceeași celulă)
    monkeypatch.setattr("pipeline.build_data_manager", lambda *a, **k: dm)
    assert journal.main(["--db", str(db), "evaluate", "--source", "backtest"]) == 0
    std = capsys.readouterr().out
    assert "derivă zero" in std and "derivă historical" in std and "derivă risk_free" in std


def test_cli_rejects_symbols_and_universe_together(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert backtest.main(["SAP.DE", "--universe", "castigatori", "--db", str(tmp_path / "j.sqlite")]) == 2
    assert "nu ambele" in capsys.readouterr().err
    assert backtest.main(["--db", str(tmp_path / "j.sqlite")]) == 2


def test_report_marks_insufficient_cells_and_has_warning() -> None:
    ev = [_ev("A", str(d.date()), drift, 0.02) for d in pd.date_range("2016-01-31", periods=12, freq="ME")
          for drift in ("zero", "historical")]
    cells, symbols = build_cells(ev, lambda _: "castigatori", min_n=30, min_eff=10)
    comp = DriftComparison("j", 24, ev, cells, symbols, ["zero", "historical"], ["3m"], ["castigatori"], [], 0, 0, [],
                           {"A": (pd.Timestamp("2016-01-31"), pd.Timestamp("2017-03-31"), 0.25)})
    html = drift_compare.build_drift_html(comp)
    from disclaimer import NOT_ADVICE_HTML
    assert NOT_ADVICE_HTML in html
    assert "insuficient (n ef. 4)" in html and "decizia rămâne a ta" in html and "+25%" in html
    assert any("date insuficiente" in x for x in findings(comp))
    assert math.isfinite(cells[0].median_error)


# ------------------------------- aplicație (logica, fără Streamlit) ------------------------------- #
def test_services_drift_frame_filters_and_blanks_insufficient_cells() -> None:
    import services

    dates = pd.date_range("2016-01-31", periods=40, freq="ME")
    ev = [_ev(s, str(d.date()), drift, 0.02, model=m) for s in ("WIN",) for d in dates
          for drift in ("zero", "historical") for m in ("gbm", "bootstrap")]
    ev += [_ev("LOSE", str(d.date()), drift, -0.02) for d in dates[:5] for drift in ("zero", "historical")]
    cat = {"WIN": "castigatori", "LOSE": "in_urma"}
    cells, symbols = build_cells(ev, lambda s: cat[s], min_n=30, min_eff=10)
    comp = DriftComparison("j", 90, ev, cells, symbols, ["zero", "historical"], ["3m"], ["castigatori", "in_urma"],
                           [], 0, 0, [], {})
    both = services.drift_frame(comp, None, "castigatori", "3m")
    assert list(both["Derivă"]) == ["zero"] * 3 + ["istorică"] * 3
    assert list(both["Model"][:3]) == ["GBM (normal)", "Bootstrap pe blocuri", "toate modelele"]
    assert set(both["Stare"]) == {"ok"} and both["P5–P95 %"].iloc[0] == 100.0 and both["Eroare mediană (pp)"].iloc[0] == 2.0
    one = services.drift_frame(comp, "historical", "in_urma", "3m")
    assert list(one["Derivă"].unique()) == ["istorică"] and set(one["Stare"]) == {"insuficient"}
    assert one["P5–P95 %"].isna().all() and one["n efectiv"].iloc[0] == 2
    assert services.category_label(ALL) == "toate categoriile" and services.category_label("etf") == "ETF-uri"
