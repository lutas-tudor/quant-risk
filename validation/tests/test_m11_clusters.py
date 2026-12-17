"""Misiunea 11: memorizarea clusterelor și reutilizarea reeșantionărilor dau exact valorile vechi."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import metrics as M  # noqa: E402


def _fresh_clusters(labels, n_boot=M.N_BOOT, seed=20261029):  # type: ignore[no-untyped-def]
    codes, uniq = pd.factorize(pd.Series(labels).astype(str))
    k = len(uniq)
    w = np.random.default_rng(seed).multinomial(k, np.full(k, 1.0 / k), size=n_boot).astype(float)
    return M.Clusters(np.asarray(codes), k, w)


def test_memoized_clusters_are_the_fresh_draws_and_keyed_on_everything() -> None:
    M._CLUSTER_CACHE.clear()
    labels = np.array([f"X|2020-{m:02d}" for m in (1, 1, 2, 3, 3, 3, 4)])
    a = M.clusters(labels, n_boot=50)
    ref = _fresh_clusters(labels, n_boot=50)
    assert np.array_equal(a.codes, ref.codes) and a.k == ref.k and np.array_equal(a.weights, ref.weights)
    assert M.clusters(labels.copy(), n_boot=50) is a  # același conținut → aceleași ponderi, refolosite
    assert M.clusters(labels, n_boot=50, seed=1) is not a
    assert M.clusters(labels[::-1], n_boot=50) is not a  # altă ordine = alte coduri
    assert M.clusters(labels, n_boot=60) is not a
    for i in range(M.CLUSTER_CACHE_SIZE + 2):
        M.clusters(np.array([f"Y{i}", "Z"]), n_boot=5)
    assert len(M._CLUSTER_CACHE) == M.CLUSTER_CACHE_SIZE  # memorie mărginită


def test_n_effective_with_given_boots_equals_the_recomputed_one() -> None:
    rng = np.random.default_rng(4)
    labels = rng.integers(0, 40, 500).astype(str)
    cl = M.clusters(labels, n_boot=200)
    y = (rng.random(500) < 0.3).astype(float)
    assert M.n_effective(y, cl, cl.boot(y), cl.boot(np.ones(500))) == M.n_effective(y, cl)
