"""Misiunea 11: alinierea prin poziții, ``boot_ones`` și cheia memorizării dau exact valorile vechi."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import barrier_evaluate as be  # noqa: E402
import metrics as M  # noqa: E402


def _old_aligned(g, ids, cl, col="p"):  # type: ignore[no-untyped-def]
    g = g.set_index("event_id").reindex(ids.index).dropna(subset=[col])
    return g, (cl if len(g) == len(ids) else M.clusters(ids.loc[g.index].to_numpy()))


def _frame(seed: int, n: int = 300):  # type: ignore[no-untyped-def]
    rng = np.random.default_rng(seed)
    events = pd.Series([f"E{i:05d}" for i in range(n)], dtype="str")
    ids = pd.Series(pd.array([f"S{i % 37}|2020-{1 + i % 12:02d}" for i in range(n)], dtype="str"),
                    index=pd.Index(events, name="event_id"), name="cluster")
    keep = rng.random(n) > 0.1  # unele evenimente lipsesc din grup (model sărit)
    g = pd.DataFrame({"event_id": pd.array(events[keep].to_numpy(), dtype="str"),
                      "p": rng.random(keep.sum()), "y": (rng.random(keep.sum()) < 0.3).astype(float),
                      "p_close": rng.random(keep.sum())})
    g.loc[g.sample(frac=0.05, random_state=seed).index, "p"] = np.nan  # predicții lipsă
    g.loc[g.sample(frac=0.05, random_state=seed + 1).index, "p_close"] = np.nan
    extra = pd.DataFrame({"event_id": pd.array(["X0001", "X0002"], dtype="str"), "p": [0.5, 0.2], "y": [1.0, 0.0],
                          "p_close": [0.1, 0.2]})  # evenimente din afara ``ids``
    return pd.concat([g, extra]).sample(frac=1.0, random_state=seed).reset_index(drop=True), ids


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("col", ["p", "p_close"])
def test_aligned_by_positions_equals_the_reindexed_frame(seed: int, col: str) -> None:
    M._CLUSTER_CACHE.clear()
    g, ids = _frame(seed)
    cl = M.clusters(ids.to_numpy(), n_boot=40)
    old, cl_old = _old_aligned(g, ids, cl, col)
    new, cl_new = be.aligned(g, ids, cl, col, ("p", "y", "p_close"))
    for c in ("p", "y", "p_close"):
        assert np.array_equal(new[c], old[c].to_numpy(), equal_nan=True)
        assert float(pd.Series(new[c]).mean()) == float(old[c].mean())
    assert np.array_equal(cl_new.codes, cl_old.codes) and np.array_equal(cl_new.weights, cl_old.weights)


def test_aligned_full_group_keeps_the_clusters_and_refuses_duplicates() -> None:
    g, ids = _frame(4)
    full = pd.DataFrame({"event_id": pd.array(ids.index.to_numpy()[::-1], dtype="str"), "p": np.linspace(0, 1, len(ids)),
                         "y": np.ones(len(ids))})
    cl = M.clusters(ids.to_numpy(), n_boot=20)
    v, cl_g = be.aligned(full, ids, cl)
    assert cl_g is cl and np.array_equal(v["p"], np.linspace(0, 1, len(ids))[::-1])
    with pytest.raises(ValueError):
        be.aligned(pd.concat([full, full.iloc[:1]]), ids, cl)


def test_boot_ones_and_the_cache_key_are_the_old_values() -> None:
    M._CLUSTER_CACHE.clear()
    labels = pd.Series(pd.array([f"S{i % 9}|m{i % 5}" for i in range(500)], dtype="str"))
    cl = M.clusters(labels, n_boot=60)
    assert np.array_equal(cl.boot_ones, cl.boot(np.ones(500))) and cl.boot_ones is cl.boot_ones
    text = labels.astype(str)
    assert "\x1f".join(text.tolist()) == "\x1f".join(text)  # cheia: aceleași șiruri, în aceeași ordine
    assert M.clusters(labels.to_numpy(dtype=object), n_boot=60) is cl
