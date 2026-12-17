"""Testele validării (misiunea 9): metricile pe date sintetice și convențiile rezultatului real.

Nu fac parte din suita aplicației (``pytest.ini``: ``testpaths = tests``); rulare:
``python -m pytest validation/tests -q``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import metrics  # noqa: E402
from events import Bars, real_outcome  # noqa: E402


def _calibrated(n: int = 20000, shift: float = 0.0, seed: int = 1):
    rng = np.random.default_rng(seed)
    p = rng.uniform(0.1, 0.6, n)
    y = (rng.uniform(size=n) < np.clip(p + shift, 0, 1)).astype(float)
    groups = np.arange(n) // 5  # 5 evenimente pe cluster
    return p, y, groups


def test_calibrated_predictions_pass_and_shifted_ones_do_not() -> None:
    p, y, g = _calibrated()
    cl = metrics.clusters(g, n_boot=300)
    s = metrics.binary_summary(p, y, g, np.full(len(y), y.mean()), cl)
    assert abs(s["diff"]) < 0.01 and s["ece"] < 0.02 and 0.9 < s["slope"] < 1.1 and abs(s["intercept"]) < 0.05
    assert s["bss_base"] > 0 and s["diff_low"] < 0 < s["diff_high"]
    p2, y2, g2 = _calibrated(shift=0.1)
    s2 = metrics.binary_summary(p2, y2, g2, np.full(len(y2), y2.mean()), metrics.clusters(g2, n_boot=300))
    assert s2["diff"] == pytest.approx(0.1, abs=0.015) and s2["diff_low"] > 0.07 and s2["ece"] > 0.07


def test_murphy_identity_and_brier() -> None:
    p, y, _ = _calibrated(5000)
    m = metrics.murphy(p, y)
    assert m["brier"] == pytest.approx(m["reliability"] - m["resolution"] + m["uncertainty"] + m["within_bin"])
    assert m["brier"] == pytest.approx(metrics.brier(p, y))


def test_effective_sample_size_sees_the_clusters() -> None:
    rng = np.random.default_rng(3)
    base = (rng.uniform(size=2000) < 0.4).astype(float)
    y = np.repeat(base, 10)  # 10 copii identice pe cluster
    groups = np.repeat(np.arange(2000), 10)
    n_eff = metrics.n_effective(y, metrics.clusters(groups, n_boot=500))
    assert 1500 < n_eff < 2700  # ~2 000 de observații independente, nu 20 000


def test_reliability_bands_and_bins() -> None:
    p, y, g = _calibrated()
    table = metrics.reliability(p, y, metrics.clusters(g, n_boot=300), kind="decile")
    assert len(table) == 10 and table.n.sum() == len(y)
    inside = ((table.ci_low <= table.mean_pred) & (table.mean_pred <= table.ci_high)).mean()
    assert inside >= 0.8
    eq = metrics.reliability(p, y, metrics.clusters(g, n_boot=100), kind="equal")
    assert eq.lo_edge.min() >= 0 and eq.hi_edge.max() <= 1


def test_multiclass_brier_classification_and_logloss() -> None:
    o = np.array(["target", "stop", "neither"])
    assert metrics.multiclass_brier(np.array([1, 0, 0.]), np.array([0, 1, 0.]), o) == 0
    c = metrics.classification(np.array([0.5, 0.2, 0.4, 0.1]), np.array([1, 1, 0, 0]), 1 / 3)
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (1, 1, 1, 1)
    assert np.isfinite(metrics.log_loss(np.array([0.0, 1.0]), np.array([1.0, 0.0])))


def test_auc_is_half_without_information_and_one_with_perfect_ordering() -> None:
    rng = np.random.default_rng(3)
    y = (rng.uniform(size=4000) < 0.4).astype(float)
    assert metrics.auc(np.full(y.size, 1 / 3), y) == pytest.approx(0.5)
    assert metrics.auc(rng.uniform(size=y.size), y) == pytest.approx(0.5, abs=0.03)
    assert metrics.auc(y + 0.1 * rng.uniform(size=y.size), y) == pytest.approx(1.0)
    assert np.isnan(metrics.auc(np.ones(3), np.ones(3)))


def test_recalibration_maps() -> None:
    p, y, _ = _calibrated(shift=0.1)
    iso = metrics.fit_isotonic(p, y)
    q = np.linspace(0.1, 0.6, 50)
    assert np.all(np.diff(iso(q)) >= -1e-12)  # monotonă
    assert abs(np.mean(iso(p)) - y.mean()) < 0.01
    platt = metrics.fit_platt(p, y)
    assert abs(np.mean(platt(p)) - y.mean()) < 0.01


def test_coverage_and_pit() -> None:
    rng = np.random.default_rng(5)
    r = rng.normal(size=10000)
    cl = metrics.clusters(np.arange(10000) // 4, n_boot=200)
    cov = metrics.coverage(np.full(10000, -1.645), np.full(10000, 1.645), r, cl)
    assert cov["coverage"] == pytest.approx(0.90, abs=0.01)
    from scipy.stats import norm

    pit = metrics.pit_summary(norm.cdf(r), cl)
    assert pit["pit_mean"] == pytest.approx(0.5, abs=0.01)


# --------------------------------------------------------------------------- #
# Rezultatul real (convențiile rejucării)
# --------------------------------------------------------------------------- #
def _bars(o, h, low, c) -> Bars:  # type: ignore[no-untyped-def]
    idx = pd.bdate_range("2020-01-01", periods=len(c))
    frame = pd.DataFrame({"Open": o, "High": h, "Low": low, "Close": c, "Adj Close": c}, index=idx)
    return Bars(idx, np.array(o, float), np.array(h, float), np.array(low, float), np.array(c, float), frame)


def test_target_first_stop_first_gap_ambiguity_and_censoring() -> None:
    # intrare la Open-ul barei 0 = 100; țintă 1,06, stop 0,97
    up = _bars([100, 101, 103], [101, 103, 107], [99.5, 100, 102], [101, 102, 106])
    res = real_outcome(up, 0, 1.06, 0.97, 3)
    assert res["outcome"] == "target" and res["bars_held"] == 3 and not res["gap"]
    gap = _bars([100, 95, 96], [100.5, 96, 97], [99.5, 94, 95], [100, 95.5, 96])
    res = real_outcome(gap, 0, 1.06, 0.97, 3)
    assert res["outcome"] == "stop" and res["gap"] and res["bars_held"] == 2  # deschiderea sub stop
    amb = _bars([100, 100, 100], [100.5, 107, 100], [99.5, 96, 100], [100, 100, 100])
    res = real_outcome(amb, 0, 1.06, 0.97, 3)
    assert res["outcome"] == "stop" and res["ambiguous"]  # ținta și stopul în aceeași bară → stop
    flat = _bars([100] * 4, [100.5] * 4, [99.5] * 4, [100] * 4)
    assert real_outcome(flat, 0, 1.06, 0.97, 3)["outcome"] == "neither"
    res = real_outcome(flat, 0, 1.06, 0.97, 10)  # orizontul trece de ultima bară
    assert res["outcome"] == "censored" and np.isnan(res["realized_return"])


# --------------------------------------------------------------------------- #
# Lacătul testului final
# --------------------------------------------------------------------------- #
def test_final_test_lock_allows_a_retry_after_an_error_but_not_a_second_evaluation(tmp_path, monkeypatch) -> None:
    import evaluate

    monkeypatch.setattr(evaluate, "LOCK", tmp_path / "final_test.lock")
    monkeypatch.setattr(evaluate, "_fingerprint", lambda: "f")
    monkeypatch.setattr(evaluate, "_git_head", lambda: "h")
    evaluate.acquire_lock(force=False)  # prima încercare se oprește cu o eroare (fără mark_completed)
    history = evaluate.acquire_lock(force=False)  # reluarea e permisă și rămâne în lacăt
    assert history["evaluations"][-1]["retry_after_error"]
    evaluate.mark_completed()
    with pytest.raises(SystemExit):
        evaluate.acquire_lock(force=False)
    history = evaluate.acquire_lock(force=True)
    assert history["evaluations"][-1]["forced"] and len(history["evaluations"]) == 3


def test_final_test_refuses_to_start_with_missing_predictions(tmp_path, monkeypatch) -> None:
    import evaluate

    events = pd.DataFrame({"event_id": ["a", "b", "c", "d"], "split": ["test", "test", "test", "dev"]})
    events.to_parquet(tmp_path / "events.parquet")
    pred = tmp_path / "pred"
    pred.mkdir()
    pd.DataFrame({"event_id": ["a", "a"]}).to_parquet(pred / "chunk_test_00000.parquet")
    pd.DataFrame({"event_id": ["b"], "error": ["x"]}).to_parquet(pred / "err_test_00000.parquet")
    monkeypatch.setattr(evaluate, "EVENTS_FILE", tmp_path / "events.parquet")
    monkeypatch.setattr(evaluate, "PRED_DIR", pred)
    monkeypatch.setattr(evaluate, "LOCK", tmp_path / "final_test.lock")
    assert evaluate.missing_events("test") == ["c"]  # „b” are eroarea înregistrată, „d” e dezvoltare
    with pytest.raises(SystemExit, match="1 evenimente lipsă"):
        evaluate.main(["--split", "test", "--final"])
    assert not (tmp_path / "final_test.lock").exists()  # lacătul nu a fost atins


def test_smoke_split_keeps_dataframes_and_every_row() -> None:
    import run_smoke

    frame = pd.DataFrame({"event_id": [f"e{i}" for i in range(7)], "x": range(7)})
    parts = run_smoke.split_rows(frame, 3)
    assert all(isinstance(p, pd.DataFrame) and list(p.columns) == ["event_id", "x"] for p in parts)
    assert pd.concat(parts).event_id.tolist() == frame.event_id.tolist()
    assert len(run_smoke.split_rows(frame.head(2), 6)) == 2  # fără bucăți goale
