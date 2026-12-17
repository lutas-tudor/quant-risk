"""Teste pentru journal.py (fără rețea: provider fals cu serii construite, rezultat cunoscut)."""

from __future__ import annotations

import io
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
import journal
import scan
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from journal import (
    INSUFFICIENT,
    QUANTILE_LEVELS,
    JournalError,
    NotEvaluated,
    Pending,
    WindowOutcome,
    evaluate,
    evaluate_window,
    pit,
    record_analysis,
    try_record,
)
from pipeline import run_full_analysis
from simulation import MODEL_VERSION, SimulationConfig, Simulator
from sizing import TradeLevels

HIST = 1000  # bare de istoric aleator; după ele, continuarea construită (plată sau crah)
CFG = SimulationConfig(n_paths=300, chunk_size=300, horizons={"1m": 1 / 12, "3m": 0.25})


def series(continuation: str, n_after: int = 100, seed: int = 4) -> pd.Series:
    """Istoric aleator + continuare: ``flat`` (randament 0), ``crash`` (−90% din prima bară), ``up`` (+50%)."""
    rng = np.random.default_rng(seed)
    hist = 100 * np.exp(np.cumsum(rng.standard_t(5, HIST) * 0.012))
    last = hist[-1]
    after = {"flat": np.full(n_after, last), "crash": np.full(n_after, last * 0.1),
             "up": np.full(n_after, last * 1.5)}[continuation]
    return pd.Series(np.r_[hist, after], index=pd.bdate_range("2019-01-01", periods=HIST + n_after), name="Adj Close")


def frame(close: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                         "Volume": 1.0}, index=close.index)


class SeriesProvider:
    name = "serii"

    def __init__(self, data: dict[str, pd.Series]) -> None:
        self.data = data

    def fetch(self, symbol, start, end, interval):
        if symbol not in self.data:
            raise SymbolNotFoundError(f"{symbol} nu există")
        df = frame(self.data[symbol])
        return df[(df.index >= start) if start is not None else slice(None)]


def manager(tmp_path: Path, data: dict[str, pd.Series]) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SeriesProvider(data)])


def record_at(db: Path, symbol: str, close: pd.Series, pos: int, levels: TradeLevels | None = None,
              cfg: SimulationConfig = CFG) -> int:
    """Analiza „făcută” la bara ``pos``: simularea vede DOAR ``close[: pos + 1]``."""
    sim = Simulator(cfg).run(close.iloc[: pos + 1], levels or TradeLevels())
    return record_analysis(db, symbol, sim, None, levels, {"source": "test", "interval": "1d"})


def count(db: Path, table: str) -> int:
    with sqlite3.connect(db) as con:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ------------------------------- salvare ------------------------------------- #
def test_record_saves_models_horizons_and_19_increasing_quantiles(tmp_path: Path) -> None:
    db = tmp_path / "j.sqlite"
    close = series("flat")
    record_at(db, "TEST.US", close, HIST - 1, TradeLevels(target=close.iloc[HIST - 1] * 1.2, stop=close.iloc[HIST - 1] * 0.9))
    assert count(db, "analyses") == 1 and count(db, "predictions") == 3 * 2  # 3 modele × 2 orizonturi
    (a,) = journal.load_analyses(db)
    assert a.model_version == MODEL_VERSION and a.as_of == close.index[HIST - 1] and a.start_price == close.iloc[HIST - 1]
    for p in a.predictions:
        assert len(p.quantiles) == 19 and list(p.quantiles) == sorted(p.quantiles)
        assert p.prob_target is not None and p.prob_target_first is not None
    with sqlite3.connect(db) as con:
        row = con.execute("SELECT p5, p50, p95, seed, drift_mode, calibration_years FROM predictions "
                          "JOIN analyses ON analyses.id = analysis_id LIMIT 1").fetchone()
    assert row[0] < row[1] < row[2] and row[3:] == (42, "zero", 5.0)


def test_dedup_overwrites_same_key_but_keeps_different_levels(tmp_path: Path) -> None:
    db = tmp_path / "j.sqlite"
    close = series("flat")
    record_at(db, "TEST.US", close, HIST - 1)
    record_at(db, "test.us", close, HIST - 1, cfg=SimulationConfig(n_paths=300, horizons={"1m": 1 / 12}, seed=7))
    assert count(db, "analyses") == 1 and count(db, "predictions") == 3  # suprascris (cu predicțiile noi)
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT seed FROM analyses").fetchone()[0] == 7
    record_at(db, "TEST.US", close, HIST - 1, TradeLevels(target=500.0))
    record_at(db, "TEST.US", close, HIST - 2)
    assert count(db, "analyses") == 3


def test_write_failure_raises_journal_error_and_try_record_warns(tmp_path: Path) -> None:
    blocked = tmp_path / "dir.sqlite"
    blocked.mkdir()  # un director în locul fișierului: SQLite nu îl poate deschide
    sim = Simulator(CFG).run(series("flat").iloc[:HIST])
    with pytest.raises(JournalError):
        record_analysis(blocked, "TEST.US", sim, None, None)
    warning = try_record(blocked, "TEST.US", sim, None, None)
    assert warning and "nu a fost salvată" in warning


def test_analysis_continues_when_journal_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    blocked = tmp_path / "dir.sqlite"
    blocked.mkdir()
    dm = manager(tmp_path, {"TEST.US": series("flat")})
    res = run_full_analysis("TEST.US", dm, sim_config=CFG, out_dir=tmp_path / "out", copy_prompt=False,
                            journal_db=blocked)
    assert res.html_path.exists() and res.journal_warning and "nu a fost salvată" in res.journal_warning


@pytest.mark.slow
def test_analyze_cli_journals_by_default_and_not_with_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    close = series("flat")
    pd.DataFrame({"Date": close.index, "Open": close.values, "High": close.values, "Low": close.values,
                  "Close": close.values}).to_csv(csv_dir / "TEST.US.csv", index=False)
    base = ["TEST.US", "--csv-dir", str(csv_dir), "--cache-dir", str(tmp_path / "cache"), "--out-dir",
            str(tmp_path / "out"), "--paths", "200", "--horizons", "1m", "--no-clipboard",
            "--fx-rate", "0.92"]  # cursul dat: înainte se descărca USDEUR=X din Yahoo (misiunea 17, A13-38)
    db = tmp_path / "j.sqlite"
    assert analyze.main([*base, "--journal-db", str(db), "--no-journal"]) == 0
    assert not db.exists()
    assert analyze.main([*base, "--journal-db", str(db)]) == 0
    assert "Jurnal: salvat" in capsys.readouterr().out and count(db, "analyses") == 1
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    assert analyze.main([*base, "--journal-db", str(blocked)]) == 0  # analiza nu crapă
    assert "Avertisment: Analiza nu a fost salvată în jurnal" in capsys.readouterr().out


def test_scan_journals_only_with_flag(tmp_path: Path) -> None:
    import simulation

    dm = manager(tmp_path, {"AAA": series("flat"), "BBB": series("up", seed=9)})
    items, _ = scan.prepare_symbols(["AAA", "BBB"])
    db = tmp_path / "j.sqlite"
    # misiunea 41 (E5): sub încărcarea suitei complete garda de memorie sărea ambele simboluri („Sărite”) → jurnal gol;
    # memoria liberă fixată, ca în celelalte teste ale scanării (testul verifică jurnalul, nu garda)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(simulation, "available_memory_mb", lambda: 8000.0)
        scan.scan_symbols(items, dm, scan.ScanSettings(n_paths=200))
        assert not db.exists()
        rows, _ = scan.scan_symbols(items, dm, scan.ScanSettings(n_paths=200, journal_db=str(db)))
    assert count(db, "analyses") == 2 and not any("jurnal" in n for r in rows for n in r.notes)


# --------------------------------- PIT --------------------------------------- #
def test_pit_on_known_quantiles() -> None:
    q = [lv - 0.5 for lv in QUANTILE_LEVELS]  # cuantila k = nivelul k − 0,5 (−0,45 … +0,45)
    assert pit(0.0, q) == pytest.approx(0.5)
    assert pit(q[0], q) == pytest.approx(0.05) and pit(q[-1], q) == pytest.approx(0.95)
    assert pit((q[0] + q[1]) / 2, q) == pytest.approx(0.075)  # interpolare liniară între P5 și P10
    assert pit(-0.9, q) == 0.025 and pit(0.9, q) == 0.975  # cozile: mijlocul cozii


# ---------------------------- fereastra realizată ---------------------------- #
def test_evaluate_window_known_path_and_first_hit() -> None:
    idx = pd.bdate_range("2024-01-01", periods=12)
    close = pd.Series([100, 100, 105, 112, 95, 89, 100, 120, 100, 100, 100, 100.0], index=idx)
    out = evaluate_window(close, idx[1], steps=6, years=6 / 252, target_ratio=1.10, stop_ratio=0.90)
    assert isinstance(out, WindowOutcome) and out.end_date == idx[7]
    assert out.realized_return == pytest.approx(0.20) and out.first == "target"  # 112 (bara 3) înainte de 89 (bara 5)
    assert out.hit_target and out.hit_stop
    out = evaluate_window(close, idx[3], steps=2, years=2 / 252, target_ratio=1.30, stop_ratio=0.85)
    assert out.first == "stop" and out.realized_return == pytest.approx(89 / 112 - 1)  # 95/112 = 0,848 ≤ 0,85
    out = evaluate_window(close, idx[8], steps=3, years=3 / 252, target_ratio=1.5, stop_ratio=0.5)
    assert out.first == "none" and not out.hit_target and not out.hit_stop
    assert evaluate_window(close, idx[8], 3, 3 / 252).first is None  # fără niveluri


def test_evaluate_window_pending_missing_as_of_and_gaps() -> None:
    idx = pd.bdate_range("2024-01-01", periods=30)
    close = pd.Series(np.linspace(100, 130, 30), index=idx)
    assert isinstance(evaluate_window(close, idx[20], steps=10, years=10 / 252), Pending)  # ar cere bara 30
    assert isinstance(evaluate_window(close, idx[19], steps=10, years=10 / 252), WindowOutcome)  # exact ultima bară
    missing = evaluate_window(close, pd.Timestamp("2023-06-01"), 5, 5 / 252)
    assert isinstance(missing, NotEvaluated) and "lipsește" in missing.reason
    gappy = close.drop(idx[3:25])  # 22 de bare lipsă în mijloc
    out = evaluate_window(gappy, idx[0], steps=5, years=5 / 252)
    assert isinstance(out, NotEvaluated) and "lipsesc date" in out.reason


def test_no_look_ahead_and_invariant_to_adjustment_rescaling() -> None:
    idx = pd.bdate_range("2024-01-01", periods=40)
    close = pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.02, 40))), index=idx)
    base = evaluate_window(close, idx[10], steps=15, years=15 / 252, target_ratio=1.05, stop_ratio=0.95)
    changed = close.copy()
    changed.iloc[26:] *= 10  # după sfârșitul orizontului (bara 25): nu are voie să conteze
    changed.iloc[:10] *= 0.1  # înainte de as_of: nu are voie să conteze
    assert evaluate_window(changed, idx[10], 15, 15 / 252, 1.05, 0.95) == base
    # Adj Close rescalat retroactiv (dividend): randamentele relative rămân aceleași
    rescaled = evaluate_window(close * 0.97, idx[10], 15, 15 / 252, 1.05, 0.95)
    assert rescaled.realized_return == pytest.approx(base.realized_return) and rescaled.first == base.first
    # o schimbare ÎN fereastră contează (controlul testului)
    inside = close.copy()
    inside.iloc[25] *= 2
    assert evaluate_window(inside, idx[10], 15, 15 / 252).realized_return != pytest.approx(base.realized_return)


# ------------------------------ evaluare completă ---------------------------- #
def _journal_with(tmp_path: Path, continuation: str, positions: list[int], levels: bool = False) -> Path:
    db = tmp_path / f"{continuation}.sqlite"
    close = series(continuation)
    for pos in positions:
        lv = TradeLevels(target=close.iloc[pos] * 1.2, stop=close.iloc[pos] * 0.9) if levels else None
        record_at(db, "TEST.US", close, pos, lv)
    return db


def test_flat_continuation_gives_full_coverage(tmp_path: Path) -> None:
    db = _journal_with(tmp_path, "flat", [HIST - 1, HIST + 4, HIST + 40])
    rep = evaluate(db, lambda interval: manager(tmp_path, {"TEST.US": series("flat")}), min_n=1)
    one_month = [c for c in rep.cells if c.horizon == "1m"]
    # la +40 istoricul se termină cu 40 de bare plate → GARCH nestaționar, sărit: nu are predicție pentru ea
    assert {c.model: c.n for c in one_month} == {"gbm": 3, "bootstrap": 3, "garch": 2}
    assert all(c.coverage_90 == 1.0 and c.coverage_50 == 1.0 for c in one_month)
    assert all(abs(c.mean_pit - 0.5) < 0.25 for c in one_month)
    assert all(e.realized_return == 0 for e in rep.evaluated)
    # 3m (63 bare) pentru analiza de la +40 ar cere bara HIST+103, dar seria se termină la HIST+99
    assert [(a.as_of, h) for a, h, _ in rep.pending] == [(series("flat").index[HIST + 40], "3m")]
    # primele două analize (la 5 bare distanță) se suprapun pe 1m și 3m: 2 analize × 3 modele × 2 orizonturi
    assert rep.overlapping == 12


def test_crash_gives_zero_coverage_and_stop_first(tmp_path: Path) -> None:
    db = _journal_with(tmp_path, "crash", [HIST - 1, HIST + 4], levels=True)
    rep = evaluate(db, lambda interval: manager(tmp_path, {"TEST.US": series("crash")}), min_n=1)
    first = [e for e in rep.evaluated if e.as_of == series("crash").index[HIST - 1]]
    assert all(e.realized_return == pytest.approx(-0.9) and not e.in_90 and e.pit == 0.025 for e in first)
    assert all(e.below_5 and not e.above_95 for e in first)
    assert all(e.first == "stop" and e.hit_stop and not e.hit_target for e in first)
    cell = next(c for c in rep.cells if c.horizon == "1m" and c.model == "gbm")
    assert cell.loss_all.realized == pytest.approx(0.5)  # a doua analiză (după crah) vede randament 0, nu pierdere
    assert cell.target_first.n == 2 and cell.stop.realized == pytest.approx(0.5)


def test_analyses_with_horizon_not_passed_are_skipped_as_pending(tmp_path: Path) -> None:
    close = series("flat", n_after=5)
    db = tmp_path / "j.sqlite"
    record_at(db, "TEST.US", close, len(close) - 1)  # analiză „de azi”
    rep = evaluate(db, lambda interval: manager(tmp_path, {"TEST.US": close}))
    assert not rep.evaluated and not rep.cells and len(rep.pending) == 2
    text = journal.format_report(rep)
    assert "Nicio analiză nu are încă orizontul trecut" in text


def test_small_n_says_insufficient_instead_of_percentages(tmp_path: Path) -> None:
    db = _journal_with(tmp_path, "flat", [HIST - 1, HIST + 4])
    rep = evaluate(db, lambda interval: manager(tmp_path, {"TEST.US": series("flat")}))  # min_n = 30
    text = journal.format_report(rep)
    assert f"n=2 — {INSUFFICIENT}" in text and "P5–P95 conține" not in text
    assert "nu sunt independente" in text
    html = journal.build_evaluation_html(rep)
    from disclaimer import NOT_ADVICE_HTML
    assert NOT_ADVICE_HTML in html
    assert INSUFFICIENT in html and "http://" not in html and "https://" not in html and "<script" not in html


def test_missing_data_symbol_goes_to_not_evaluated(tmp_path: Path) -> None:
    db = _journal_with(tmp_path, "flat", [HIST - 1])
    record_at(db, "GONE.US", series("flat"), HIST - 1)
    rep = evaluate(db, lambda interval: manager(tmp_path, {"TEST.US": series("flat")}), min_n=1)
    assert [s.symbol for s in rep.skipped] == ["GONE.US"] and "nu pot fi încărcate" in rep.skipped[0].reason
    assert {e.symbol for e in rep.evaluated} == {"TEST.US"}


# ---------------------------------- CLI -------------------------------------- #
def test_cli_evaluate_list_and_html(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    import pipeline

    db = _journal_with(tmp_path, "flat", [HIST - 1])
    monkeypatch.setattr(pipeline, "build_data_manager",
                        lambda *a, **k: manager(tmp_path, {"TEST.US": series("flat")}))
    assert journal.main(["--db", str(db), "evaluate", "--html", "--out-dir", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    assert "1 analize (analize reale) pe 1 simboluri" in out and "HTML:" in out
    assert next((tmp_path / "out").glob("journal_eval_*.html")).read_text(encoding="utf-8").startswith("<!doctype html>")
    assert journal.main(["list", "--db", str(db)]) == 0
    assert "#1 TEST.US" in capsys.readouterr().out
    assert journal.main(["--db", str(tmp_path / "nu-exista.sqlite"), "evaluate"]) == 1
    assert "nu există încă" in capsys.readouterr().err


def test_cli_survives_non_utf8_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    with pytest.raises(SystemExit):
        journal.main(["--help"])
    sys.stdout.flush()
    assert "evaluarea calibrării" in raw.getvalue().decode("utf-8")


def test_failed_open_releases_the_file(tmp_path: Path) -> None:
    """Regresie: un jurnal corupt lăsa conexiunea deschisă cât trăia excepția (fișier blocat pe Windows)."""
    garbage = tmp_path / "garbage.sqlite"
    garbage.write_bytes(b"not an SQLite database" * 100)
    with pytest.raises(JournalError) as broken:
        journal.load_analyses(garbage)
    assert broken.value
    garbage.unlink()
