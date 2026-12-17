"""Teste pentru backtest.py și extinderile jurnalului (sursă, tip instrument, migrare, interpretare). Fără rețea."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import backtest
import journal
from backtest import BacktestSettings, run_backtest, schedule_dates, seed_for
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from instrument import InstrumentConfig
from journal import (
    BACKTEST_SOURCE,
    AnalysisFilter,
    CellStats,
    EvaluationReport,
    Rate,
    interpretation_lines,
    load_analyses,
    record_analysis,
)
from pipeline import run_full_analysis
from simulation import SimulationConfig, Simulator
from sizing import TradeLevels

FAST = dict(horizons={"1m": 1 / 12}, n_paths=200, models=("gbm", "bootstrap"))


def make_close(n: int = 1600, seed: int = 7, start: str = "2012-01-02") -> pd.Series:
    rng = np.random.default_rng(seed)
    values = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, n)))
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


def quantiles_by_date(db: Path, symbol: str) -> dict[str, list[float]]:
    out = {}
    for a in load_analyses(db, AnalysisFilter(sources=(BACKTEST_SOURCE,), symbols=(symbol,))):
        for p in a.predictions:
            out[f"{a.as_of:%Y-%m-%d}|{p.model}|{p.horizon}"] = list(p.quantiles)
    return out


def silent(_: str) -> None:
    return None


# ------------------------------- program și semințe ------------------------------- #
def test_schedule_dates_month_ends_step_and_bounds() -> None:
    idx = pd.bdate_range("2014-12-15", "2016-03-20")
    monthly = schedule_dates(idx, pd.Timestamp("2015-01-01"), None, 1)
    assert monthly[0] == pd.Timestamp("2015-01-30") and monthly[-1] == idx[-1] and len(monthly) == 15
    assert all(d in idx for d in monthly) and monthly == sorted(set(monthly))
    quarterly = schedule_dates(idx, pd.Timestamp("2015-01-01"), pd.Timestamp("2015-12-31"), 3)
    assert [d.month for d in quarterly] == [1, 4, 7, 10]
    early = schedule_dates(idx, pd.Timestamp("2010-01-01"), pd.Timestamp("2015-02-15"), 1)
    assert early[0] == pd.Timestamp("2014-12-31") and early[-1] == pd.Timestamp("2015-02-13")  # nimic înainte de date
    assert schedule_dates(pd.DatetimeIndex([]), pd.Timestamp("2015-01-01"), None, 1) == []


def test_seeds_are_deterministic_and_distinct() -> None:
    d = pd.Timestamp("2020-03-31")
    assert seed_for("SAP.DE", d, 42) == seed_for("sap.de", d, 42)
    assert len({seed_for("SAP.DE", d, 42), seed_for("ASML.AS", d, 42), seed_for("SAP.DE", d + pd.Timedelta(days=1), 42),
                seed_for("SAP.DE", d, 43)}) == 4


def test_settings_validation() -> None:
    with pytest.raises(ValueError):
        BacktestSettings(step_months=0)
    with pytest.raises(ValueError):
        BacktestSettings(start=pd.Timestamp("2020-01-01"), end=pd.Timestamp("2019-01-01"))
    with pytest.raises(ValueError):
        BacktestSettings(models=("nope",))
    with pytest.raises(ValueError):
        BacktestSettings(stop_pct=1.5)


# ------------------------------- fără look-ahead ------------------------------- #
@pytest.mark.slow
def test_no_look_ahead_future_changes_do_not_change_predictions(tmp_path: Path) -> None:
    original = make_close()
    cut = pd.Timestamp("2016-06-30")
    changed = original.copy()
    changed[changed.index > cut] *= np.linspace(1.5, 3.0, int((changed.index > cut).sum()))  # alt viitor
    settings = BacktestSettings(start=pd.Timestamp("2015-01-01"), end=cut, **FAST)
    db_a, db_b = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    run_backtest(["X"], manager(tmp_path, {"X": original}, "ca"), settings, db_a, silent)
    run_backtest(["X"], manager(tmp_path, {"X": changed}, "cb"), settings, db_b, silent)
    qa, qb = quantiles_by_date(db_a, "X"), quantiles_by_date(db_b, "X")
    assert qa and qa == qb  # predicțiile de până la `cut` nu depind de ce vine după
    # control: o schimbare a TRECUTULUI schimbă predicțiile (testul chiar poate detecta o diferență)
    past = original.copy()
    past[past.index < pd.Timestamp("2014-06-30")] *= 0.7
    db_c = tmp_path / "c.sqlite"
    run_backtest(["X"], manager(tmp_path, {"X": past}, "cc"), settings, db_c, silent)
    assert quantiles_by_date(db_c, "X") != qa


def test_backtest_is_deterministic(tmp_path: Path) -> None:
    close = make_close()
    settings = BacktestSettings(start=pd.Timestamp("2016-01-01"), end=pd.Timestamp("2016-06-30"), **FAST)
    run_backtest(["X"], manager(tmp_path, {"X": close}, "c1"), settings, tmp_path / "1.sqlite", silent)
    run_backtest(["X"], manager(tmp_path, {"X": close}, "c2"), settings, tmp_path / "2.sqlite", silent)
    assert quantiles_by_date(tmp_path / "1.sqlite", "X") == quantiles_by_date(tmp_path / "2.sqlite", "X")


# ---------------------------- eșecuri și separare ---------------------------- #
def test_failing_symbol_does_not_stop_others(tmp_path: Path) -> None:
    settings = BacktestSettings(start=pd.Timestamp("2016-01-01"), end=pd.Timestamp("2016-12-31"), **FAST)
    lines: list[str] = []
    run = run_backtest(["BAD", "X"], manager(tmp_path, {"X": make_close()}), settings, tmp_path / "j.sqlite", lines.append)
    assert run.ok_symbols == ["X"] and run.failed[0][0] == "BAD" and "nu pot fi încărcate" in run.failed[0][1]
    assert run.symbols[0].recorded == 12 and any("[BAD] sărit" in x for x in lines)


def test_short_history_dates_are_skipped_with_reason(tmp_path: Path) -> None:
    close = make_close(n=300, start="2015-10-01")
    settings = BacktestSettings(start=pd.Timestamp("2015-10-01"), end=pd.Timestamp("2016-06-30"), **FAST)
    run = run_backtest(["X"], manager(tmp_path, {"X": close}), settings, tmp_path / "j.sqlite", silent)
    skipped = run.symbols[0].skipped
    assert skipped and all("istoric prea scurt" in reason for _, reason in skipped) and run.symbols[0].recorded > 0


def test_backtest_never_overwrites_a_real_analysis(tmp_path: Path) -> None:
    close = make_close()
    db = tmp_path / "j.sqlite"
    as_of = pd.Timestamp("2016-06-30")
    hist = close.loc[:as_of]
    cfg = SimulationConfig(**FAST, seed=1)
    record_analysis(db, "X", Simulator(cfg).run(hist), None, None, {"source": "analyze", "interval": "1d"})
    settings = BacktestSettings(start=pd.Timestamp("2016-06-01"), end=as_of, **FAST)
    run_backtest(["X"], manager(tmp_path, {"X": close}), settings, db, silent)
    real = load_analyses(db)  # implicit: fără backtest
    bt = load_analyses(db, AnalysisFilter(sources=(BACKTEST_SOURCE,)))
    assert len(real) == 1 and real[0].source == "analyze" and len(bt) == 1 and bt[0].as_of == real[0].as_of
    assert len(load_analyses(db, AnalysisFilter.for_label("all"))) == 2


@pytest.mark.slow
def test_instrument_kind_is_journaled(tmp_path: Path) -> None:
    close = make_close()
    dm = manager(tmp_path, {"X": close})
    last = float(close.iloc[-1])
    db = tmp_path / "j.sqlite"
    run_full_analysis("X", dm, levels=TradeLevels(last, last * 1.2, last * 0.9), sim_config=SimulationConfig(**FAST),
                      out_dir=tmp_path / "out", copy_prompt=False, journal_db=db, instrument=InstrumentConfig("cfd"))
    (a,) = load_analyses(db)
    assert a.instrument_kind == "cfd" and a.source == "analyze"


# ------------------------------- migrare ------------------------------- #
OLD_SCHEMA = """
CREATE TABLE analyses (id INTEGER PRIMARY KEY AUTOINCREMENT, dedup_key TEXT NOT NULL UNIQUE, symbol TEXT NOT NULL,
  as_of TEXT NOT NULL, start_price REAL NOT NULL, entry REAL, target REAL, stop REAL, seed INTEGER,
  drift_mode TEXT NOT NULL, calibration_years REAL NOT NULL, periods_per_year INTEGER NOT NULL, interval TEXT NOT NULL,
  model_version TEXT NOT NULL, risk_start TEXT, risk_end TEXT, risk_vol REAL, config_json TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE TABLE predictions (analysis_id INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE, model TEXT NOT NULL,
  horizon TEXT NOT NULL, years REAL NOT NULL, steps INTEGER NOT NULL, p5 REAL, p25 REAL, p50 REAL, p75 REAL, p95 REAL,
  prob_loss REAL NOT NULL, prob_target REAL, prob_stop REAL, prob_target_first REAL, quantiles_json TEXT NOT NULL,
  PRIMARY KEY (analysis_id, model, horizon));
"""


def test_old_journal_is_migrated_in_place(tmp_path: Path) -> None:
    db = tmp_path / "old.sqlite"
    q = json.dumps([0.01 * k for k in range(19)])
    with sqlite3.connect(db) as con:
        con.executescript(OLD_SCHEMA)
        for i, (src, extra) in enumerate((("analyze", {}), ("scan", {"instrument_kind": "etf"}))):
            key = f"SYM{i}|2026-10-15|zero|5|-|-|-"
            con.execute("INSERT INTO analyses VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (i + 1, key, f"SYM{i}", "2026-10-15", 100.0, None, None, None, 42, "zero", 5.0, 252, "1d", "1",
                         None, None, None, json.dumps({"source": src, **extra}), "2026-10-15T00:00:00+00:00"))
            con.execute("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (i + 1, "gbm", "1m", 1 / 12, 21, -0.1, -0.05, 0, 0.05, 0.1, 0.5, None, None, None, q))
    analyses = load_analyses(db, AnalysisFilter.for_label("all"))
    assert [(a.symbol, a.source, a.instrument_kind) for a in analyses] == [("SYM0", "analyze", None),
                                                                            ("SYM1", "scan", "etf")]
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == journal.SCHEMA_VERSION
        keys = [r[0] for r in con.execute("SELECT dedup_key FROM analyses ORDER BY id")]
    assert keys == ["analyze|SYM0|2026-10-15|zero|5|-|-|-", "scan|SYM1|2026-10-15|zero|5|-|-|-"]
    load_analyses(db)  # a doua deschidere: migrarea e idempotentă
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM analyses").fetchone()[0] == 2


# ------------------------------- interpretare ------------------------------- #
def _cell(model: str, cov90: float, pit: float, n: int = 100, horizon: str = "1y",
          above: float | None = None, below: float | None = None) -> CellStats:
    empty = Rate(0, float("nan"), float("nan"))
    return CellStats("1", model, horizon, 1.0, n, cov90, 0.5, pit, (((0.4, 0.5), empty),), Rate(n, 0.5, 0.5),
                     None, None, None, above, below)


def _report(cells: list[CellStats], evaluated: int = 300) -> EvaluationReport:
    return EvaluationReport("j", 10, 2, [object()] * evaluated, cells, [], [], 0)  # type: ignore[list-item]


def test_interpretation_is_factual_and_thresholded() -> None:
    lines = interpretation_lines(_report([_cell("gbm", 0.80, 0.50), _cell("bootstrap", 0.97, 0.62),
                                          _cell("garch", 0.90, 0.38)]))
    text = "\n".join(lines)
    assert "GBM (normal) · 1y: P5–P95 a conținut realizatul în 80,0%" in text and "subestimează cozile" in text
    assert "Bootstrap pe blocuri · 1y: P5–P95 a conținut realizatul în 97,0%" in text and "supraestimează cozile" in text
    assert "Bootstrap pe blocuri · 1y: PIT mediu 0,62 — realizatul a fost sistematic peste mediana simulată" in text
    assert "GJR-GARCH(1,1)-t · 1y: PIT mediu 0,38 — realizatul a fost sistematic sub mediana simulată" in text
    same = "\n".join(interpretation_lines(_report([_cell("gbm", 0.9, 0.70), _cell("garch", 0.9, 0.66)])))
    assert "v1 · 1y: PIT mediu la toate modelele (GBM (normal) 0,70, GJR-GARCH(1,1)-t 0,66) — realizatul" in same
    assert same.count("PIT mediu") == 1  # comasat, nu repetat pe model
    assert "cea mai apropiată de 90% — GJR-GARCH(1,1)-t (90,0%)" in text
    assert not any("recomand" in x.lower() for x in lines)
    split = "\n".join(interpretation_lines(_report([_cell("gbm", 0.78, 0.7, above=0.18, below=0.04)])))
    assert "Peste P95: 18,0%, sub P5: 4,0%" in split and "coada superioară" in split and "poziția distribuției" in split
    sym = "\n".join(interpretation_lines(_report([_cell("gbm", 0.80, 0.5, above=0.10, below=0.10)])))
    assert "Peste P95: 10,0%, sub P5: 10,0% (fiecare ideal ~5%)." in sym and "poziția" not in sym
    few = interpretation_lines(_report([_cell("gbm", 0.5, 0.5, n=10)], evaluated=10))
    assert few == [f"Nicio celulă nu are încă 30 de evaluări: {journal.INSUFFICIENT}."]  # „de”: misiunea 17


# ------------------------------- CLI cap-coadă ------------------------------- #
@pytest.mark.slow
def test_backtest_cli_end_to_end_with_charts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    dm = manager(tmp_path, {"AAA.DE": make_close(seed=1), "BBB.AS": make_close(seed=2)})
    monkeypatch.setattr(backtest, "build_data_manager", lambda *a, **k: dm)
    db = tmp_path / "j.sqlite"
    argv = ["AAA.DE,BBB.AS,NOPE.XX", "--start", "2015-01-01", "--end", "2017-06-30", "--paths", "200",
            "--horizons", "1m,3m", "--models", "gbm,bootstrap", "--db", str(db), "--out-dir", str(tmp_path / "out"),
            "--target-pct", "0.1", "--stop-pct", "0.05"]
    assert backtest.main(argv) == 0
    out = capsys.readouterr().out
    assert "[AAA.DE]" in out and "[NOPE.XX] sărit" in out and "backtest walk-forward" in out
    html = next((tmp_path / "out").glob("backtest_*.html")).read_text(encoding="utf-8")
    assert html.count("data:image/png;base64,") == 3  # acoperire în timp, PIT, calibrare P(pierdere)
    assert "Fără look-ahead" in html and "NOPE.XX: nerulat" in html and "http" not in html
    assert "P(țintă înainte de stop)" in html
    # analizele reale rămân goale: backtestul nu apare în evaluarea implicită
    assert journal.main(["--db", str(db), "list"]) == 0
    assert "este gol" in capsys.readouterr().out
    assert journal.main(["--db", str(db), "list", "--source", "backtest", "--limit", "2"]) == 0
    assert "backtest" in capsys.readouterr().out


def test_backtest_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backtest, "build_data_manager", lambda *a, **k: manager(tmp_path, {}))
    assert backtest.main(["X", "--step-months", "0", "--db", str(tmp_path / "j.sqlite")]) == 2
    assert backtest.main(["NOPE", "--db", str(tmp_path / "j.sqlite"), "--no-html"]) == 1
    assert "Niciun simbol" in capsys.readouterr().err


def test_tz_aware_index_gives_same_predictions(tmp_path: Path) -> None:
    close = make_close()
    aware = close.tz_localize("Europe/Berlin")
    settings = BacktestSettings(start=pd.Timestamp("2016-01-01"), end=pd.Timestamp("2016-04-30"), **FAST)
    run_a = backtest.backtest_symbol("X", close, settings, tmp_path / "a.sqlite", silent)
    run_b = backtest.backtest_symbol("X", aware, settings, tmp_path / "b.sqlite", silent)
    assert run_a.recorded == run_b.recorded == 4
    assert quantiles_by_date(tmp_path / "a.sqlite", "X") == quantiles_by_date(tmp_path / "b.sqlite", "X")
