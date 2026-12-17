"""``tools/bench.py`` (misiunea 11): hash-urile ieșirilor, rezumatul măsurătorilor și selecția încărcărilor."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench  # noqa: E402


def _pred(rows: list[tuple]) -> pd.DataFrame:
    cols = ["event_id", "run", "window", "drift", "model", "horizon", "depth", "p_intraday", "p_close"]
    return pd.DataFrame(rows, columns=cols)


def test_prediction_hash_ignores_block_order_but_sees_one_ulp(tmp_path: Path) -> None:
    rows = [("e1", "w5_zero", 5.0, "zero", "gbm", "H60", 0.05, 0.4, 0.3),
            ("e2", "w5_zero", 5.0, "zero", "gbm", "H60", 0.05, 0.2, 0.1)]
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    _pred(rows).to_parquet(a / "chunk_x_00000.parquet")
    _pred(rows[1:]).to_parquet(b / "chunk_x_00000.parquet")
    _pred(rows[:1]).to_parquet(b / "chunk_x_00001.parquet")
    h = bench.hash_predictions(bench.load_predictions(a))
    assert h == bench.hash_predictions(bench.load_predictions(b))  # alt împărțire în blocuri, aceleași rânduri
    bumped = _pred(rows)
    bumped.loc[0, "p_close"] = np.nextafter(0.3, 1.0)
    assert bench.hash_predictions(bumped.sort_values(bench.PRED_KEYS).reset_index(drop=True)) != h


def test_prediction_errors_on_disk_are_refused(tmp_path: Path) -> None:
    _pred([("e1", "r", 1.0, "zero", "gbm", "H60", 0.05, 0.4, 0.3)]).to_parquet(tmp_path / "chunk_x_00000.parquet")
    pd.DataFrame({"event_id": ["e2"], "error": ["boom"]}).to_parquet(tmp_path / "err_x_00000.parquet")
    with pytest.raises(SystemExit):
        bench.load_predictions(tmp_path)


def test_directory_hash_sees_names_and_contents(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "a.csv").write_text("1,2\n", encoding="utf-8")
    first = bench.hash_dir(tmp_path)
    (tmp_path / "x" / "a.csv").write_text("1,3\n", encoding="utf-8")
    assert bench.hash_dir(tmp_path) != first
    (tmp_path / "x" / "a.csv").write_text("1,2\n", encoding="utf-8")
    assert bench.hash_dir(tmp_path) == first
    (tmp_path / "x" / "a.csv").rename(tmp_path / "x" / "b.csv")
    assert bench.hash_dir(tmp_path) != first


def test_summary_reports_median_spread_and_determinism() -> None:
    runs = [{"wall_s": w, "cpu_s": 2 * w, "peak_rss_mb": 100.0, "peak_wset_sum_mb": 120.0, "hash": "h"}
            for w in (10.0, 12.0, 11.0)]
    s = bench.summarize(runs)
    assert s["wall_s"]["median"] == 11.0 and s["wall_s"]["spread_pct"] == pytest.approx(100 * 2 / 11, abs=0.05)
    assert s["deterministic"] and s["hash"] == "h"
    runs[1]["hash"] = "other"
    s = bench.summarize(runs)
    assert not s["deterministic"] and s["hash"] is None


def test_workload_groups_and_unknown_names() -> None:
    assert bench.expand("A,C") == [*bench.A_RUNS, "C"]
    with pytest.raises(SystemExit):
        bench.expand("B4000")


def test_a_runs_are_the_reference_runs() -> None:
    """Încărcarea A = argumentele rulărilor de referință (seed 42, 5 000 de traiectorii, aceeași configurație goală)."""
    argv = bench.a_argv("A_SAP.DE", Path("run"))
    tail = argv[argv.index("--") + 1:]
    assert tail[0] == "SAP.DE" and "--seed" in tail and tail[tail.index("--seed") + 1] == "42"
    assert tail[tail.index("--paths") + 1] == "5000" and "--compare-shares" in tail
    assert argv[argv.index("--cache-dir") + 1] == str(Path("run") / "cache")


def test_a_hash_ignores_only_the_generation_time(tmp_path: Path) -> None:
    """Misiunea 45 (E0): două rulări identice ale aceleiași analize diferă doar prin ``report_inputs.generated_at``
    (ora generării raportului); hash-ul nu trebuie să depindă de ea, dar vede orice altă cifră sau text."""
    import json

    def write(stamp: str, value: float) -> str:
        out = tmp_path / stamp.replace(":", "") / "out"
        out.mkdir(parents=True)
        data = {"_args": ["x"], "report_inputs": {"generated_at": stamp, "symbol": "SAP.DE"}, "ev": value}
        (out / "A_SAP.DE.json").write_text(json.dumps(data), encoding="utf-8")
        return bench.hash_a(out.parent, "A_SAP.DE")

    assert write("2026-12-14T00:45:05", 1.5) == write("2026-12-14T00:44:17", 1.5)
    assert write("2026-12-14T00:43:00", 1.5) != write("2026-12-14T00:42:00", 1.25)


def test_a_runs_choose_the_entry_mode() -> None:
    """Misiunea 45 (E0): fără ``--entry-mode`` o intrare la peste 1% de ultima închidere e refuzată (misiunea 4), deci
    încărcarea A ar depinde de vârsta cache-ului; ca în rulările de referință, fiecare analiză își alege modul."""
    for name in bench.A_RUNS:
        tail = bench.A_RUNS[name]
        assert "--entry-mode" in tail and tail[tail.index("--entry-mode") + 1] in ("market", "limit"), name
