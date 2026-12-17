"""Misiunea 12: tabelul „probabilitățile mici” (frecvența realizată pe intervale de probabilitate prezisă)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import barrier_evaluate as be  # noqa: E402


def _frame(seed: int = 3, n_events: int = 400) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for e in range(n_events):
        cluster = f"S{e % 40}|2020-{1 + e % 12:02d}"
        for h in be.HORIZONS:
            for d in (0.05, 0.10, 0.25):
                p = float(rng.uniform(0.0, 0.25))
                for model in ("median", "gbm", "bootstrap", "garch"):
                    for run, mode in ((be.PRIMARY_RUN, "intraday"), (be.PRIMARY_RUN, "close"), ("w1_zero", "intraday")):
                        rows.append({"event_id": f"E{e:04d}", "run": run, "model": model, "horizon": h, "depth": d,
                                     "mode": mode, "p": p, "y": float(rng.random() < 2 * p), "cluster": cluster})
    df = pd.DataFrame(rows)
    df.loc[0, "p"] = 0.05  # marginea: intră în „5–10%”, nu în „sub 5%”
    return df


def test_bins_depths_and_cluster_bootstrap() -> None:
    df = _frame()
    out = be.small_probabilities(df)
    assert set(out.model) == {"median", "gbm", "bootstrap", "garch"}
    assert set(out.horizon) == {"all", *be.HORIZONS}
    base = df[(df.run == be.PRIMARY_RUN) & (df["mode"] == "intraday") & (df.depth >= 0.10)]
    for x in out.itertuples():
        sub = base[base.model == x.model]
        sub = sub if x.horizon == "all" else sub[sub.horizon == x.horizon]
        g = sub[(sub.p >= x.bin_low) & (sub.p < x.bin_high)]  # adâncimea 5% și celelalte rulări / moduri: excluse
        assert x.n == len(g) and x.n_events == g.event_id.nunique()
        assert x.observed == g.y.mean() and x.predicted == g.p.mean()
        assert x.observed_low <= x.observed <= x.observed_high and x.n_eff <= x.n
    edge = df.iloc[0]
    if edge.depth >= 0.10:
        row = out[(out.model == edge.model) & (out.horizon == "all") & (out.bin_low == 0.05)].iloc[0]
        assert row.n == len(base[(base.model == edge.model) & (base.p >= 0.05) & (base.p < 0.10)])
    assert list(out[out.model == "median"].horizon.unique()) == ["all", *be.HORIZONS]
