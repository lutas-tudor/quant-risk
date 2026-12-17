"""Misiunea 10, etapa 3: calibrarea P(atinge bariera în jos) — metricile și verdictele din ``BARRIER_PREREGISTRATION.md``.

Intrări: ``validation/work/barrier/events.parquet`` (rezultatul real) și blocurile ``validation/work/barrier/pred/``.
Ieșiri în ``validation/out/barrier/<set>/``: ``cells.csv`` (model × rulare × orizont × prag × mod), ``strata.csv``
(regimurile, predictorii la fereastra de 5 ani cu deriva zero, intraday), ``bridge.csv`` (intraday − pe închideri),
``reliability.csv`` (decile, celulele principale), ``small_probabilities.csv`` (misiunea 12: frecvența realizată pe
intervale de probabilitate prezisă, barierele de cel puțin 10%; ``small_probabilities_no2020.csv`` = același tabel fără 2020,
misiunea 12.2) și ``metrics.json``.

Rulare: ``python validation/barrier_evaluate.py [--set principal|secundar]``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import metrics as M
from vconfig import OUT_DIR
from barrier_events import BARRIER_EVENTS, DEPTHS, HORIZONS, MODES, TAIL_DEPTH, hit_column
from barrier_predict import PRED_DIR

BARRIER_OUT = OUT_DIR / "barrier"
PRIMARY_RUN = "w5_zero"
MODELS = ("gbm", "bootstrap", "garch", "median")
#: verdictul pe celulă (preînregistrarea, secțiunea 7)
MIN_HITS = 20
RATIO_UNDER = 1.25
RATIO_OVER = 0.8
VERDICTS = ("subestimează", "supraestimează", "abatere mică", "în limite", "date insuficiente")
VOL_RATIO_EDGES = (0.8, 1.25)
DRAWDOWN_EDGES = (0.05, 0.15)
#: Misiunea 12: intervalele de probabilitate PREZISĂ ale tabelului „probabilitățile mici” și barierele incluse (≥ 10%)
SMALL_BINS = ((0.0, 0.05), (0.05, 0.10), (0.10, 0.20))
SMALL_MIN_DEPTH = 0.10
#: Misiunea 12.2: perioada scoasă în tabelul de control (``small_probabilities_no2020.csv``); cifra principală o păstrează
EXCLUDED_PERIOD = "2020"


def load_predictions(which: str, pred_dir: Path = PRED_DIR) -> pd.DataFrame:
    files = sorted(pred_dir.glob(f"chunk_{which}_*.parquet"))
    if not files:
        raise SystemExit(f"nicio predicție pentru setul {which} în {pred_dir}")
    pred = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    med = (pred.groupby(["event_id", "run", "window", "drift", "horizon", "depth"], as_index=False)
           [["p_intraday", "p_close"]].median())
    med["model"] = "median"
    return pd.concat([pred, med], ignore_index=True)


def real_long(events: pd.DataFrame) -> pd.DataFrame:
    """O linie pe (eveniment, orizont, prag, mod) necenzurată, cu rezultatul real ``y``."""
    parts = []
    for h in HORIZONS:
        ok = events[~events[f"censored_{h}"]]
        for d in DEPTHS:
            for mode in MODES:
                parts.append(pd.DataFrame({"event_id": ok.event_id.to_numpy(), "horizon": h, "depth": d, "mode": mode,
                                           "y": ok[hit_column(mode, h, d)].to_numpy(dtype=float)}))
    return pd.concat(parts, ignore_index=True)


def verdict(n_real: float, n_expected: float, diff_low: float, diff_high: float, ratio: float) -> str:
    if n_real < MIN_HITS or n_expected < MIN_HITS:
        return "date insuficiente"
    if diff_low <= 0.0 <= diff_high:
        return "în limite"
    if diff_low > 0.0:
        return "subestimează" if ratio >= RATIO_UNDER else "abatere mică"
    return "supraestimează" if ratio <= RATIO_OVER else "abatere mică"


def cell_stats(p: np.ndarray, y: np.ndarray, cl: M.Clusters) -> dict[str, float | str]:
    p, y = np.asarray(p, float), np.asarray(y, float)
    n = y.size
    boot_n, boot_y, boot_p = cl.boot_ones, cl.boot(y), cl.boot(p)  # boot(1): o dată pe set de clustere
    with np.errstate(invalid="ignore", divide="ignore"):
        diff_lo, diff_hi = M.ci((boot_y - boot_p) / boot_n)
        ratio_lo, ratio_hi = M.ci(boot_y / boot_p)
    obs, pred = float(y.mean()), float(p.mean())
    ratio = obs / pred if pred > 0 else math.nan
    base = np.full(n, obs)
    se, se_ref = (p - y) ** 2, (base - y) ** 2
    out = {"n": n, "n_eff": M.n_effective(y, cl, boot_y, boot_n) if 0 < obs < 1 else float(n), "hits": float(y.sum()),
           "expected": float(p.sum()), "observed": obs, "predicted": pred, "diff": obs - pred,
           "diff_low": diff_lo, "diff_high": diff_hi, "ratio": ratio, "ratio_low": ratio_lo, "ratio_high": ratio_hi,
           "brier": float(se.mean()),
           "bss_constant": float(1 - se.mean() / se_ref.mean()) if se_ref.mean() > 0 else math.nan,
           "ece": M.ece(p, y), "auc": M.auc(p, y)}
    out["verdict"] = verdict(out["hits"], out["expected"], diff_lo, diff_hi, ratio)
    return out


def joined(events: pd.DataFrame, pred: pd.DataFrame) -> pd.DataFrame:
    real = real_long(events)
    long = pred.melt(id_vars=["event_id", "run", "window", "drift", "model", "horizon", "depth"],
                     value_vars=["p_intraday", "p_close"], var_name="mode", value_name="p")
    long["mode"] = long["mode"].str.replace("p_", "", regex=False)
    df = long.merge(real, on=["event_id", "horizon", "depth", "mode"], how="inner")
    attrs = events[["event_id", "symbol", "kind", "region", "cluster", "period", "vol_annual", "vol_ratio",
                    "drawdown_252"]]
    return df.merge(attrs, on="event_id", how="left")


def aligned(g: pd.DataFrame, ids: pd.Series, cl: M.Clusters, col: str = "p",
            cols: tuple[str, ...] = ("p", "y")) -> tuple[dict[str, np.ndarray], M.Clusters]:
    """Coloanele ``cols`` ale grupului în ordinea clusterelor (``ids`` = cluster pe eveniment), fără rândurile cu ``col``
    lipsă; dacă un model a fost sărit la unele evenimente, clusterele se refac pe subset.

    Aceleași valori, în aceeași ordine, ca ``g.set_index("event_id").reindex(ids.index).dropna(subset=[col])``, prin
    poziții întregi (fără reindexarea pe șiruri; un eveniment dublat e refuzat, ca de ``reindex``)."""
    pos = ids.index.get_indexer(g["event_id"])
    rows = np.flatnonzero(pos >= 0)  # evenimentele din afara ``ids`` cad (ca la ``reindex``)
    if np.unique(pos[rows]).size != rows.size:
        raise ValueError("event_id dublat în grup")
    rows = rows[np.argsort(pos[rows], kind="stable")]
    rows = rows[~pd.isna(g[col].to_numpy()[rows])]
    out = {c: g[c].to_numpy()[rows] for c in cols}
    return out, (cl if rows.size == len(ids) else M.clusters(ids.to_numpy()[pos[rows]]))


def cells(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for h in HORIZONS:
        sub_h = df[df.horizon == h]
        # aceleași evenimente (necenzurate la h) în toate celulele orizontului → un singur set de clustere
        ids = sub_h[["event_id", "cluster"]].drop_duplicates("event_id").set_index("event_id").cluster
        cl = M.clusters(ids.to_numpy())
        keys = ["run", "model", "depth", "mode"]
        # doar coloanele folosite: grupurile (și ordinea lor) sunt aceleași, dar fiecare grup copiază mai puțin
        for (run, model, d, mode), g in sub_h[[*keys, "event_id", "p", "y"]].groupby(keys, sort=True):
            v, cl_g = aligned(g, ids, cl)
            rows.append({"run": run, "model": model, "horizon": h, "depth": d, "mode": mode,
                         **cell_stats(v["p"], v["y"], cl_g)})
    return pd.DataFrame(rows)


def vol_terciles(events: pd.DataFrame) -> tuple[float, float]:
    v = events.vol_annual.dropna()
    return float(v.quantile(1 / 3)), float(v.quantile(2 / 3))


def stratum_labels(frame: pd.DataFrame, terciles: tuple[float, float]) -> dict[str, pd.Series]:
    vol = pd.cut(frame.vol_annual, [-np.inf, *terciles, np.inf], labels=["1 mică", "2 medie", "3 mare"])
    recent = pd.cut(frame.vol_ratio, [-np.inf, *VOL_RATIO_EDGES, np.inf],
                    labels=["liniștită (< 0,8)", "normală", "agitată (> 1,25)"])
    dd = pd.cut(frame.drawdown_252, [-np.inf, *DRAWDOWN_EDGES, np.inf],
                labels=["< 5% sub maxim", "5–15% sub maxim", "> 15% sub maxim"])
    return {"tip": frame.kind, "regiune": frame.region, "volatilitate (5 ani)": vol.astype(str),
            "volatilitate recentă / 5 ani": recent.astype(str), "distanța față de maximul pe un an": dd.astype(str),
            "perioada": frame.period}


def strata(df: pd.DataFrame, terciles: tuple[float, float]) -> pd.DataFrame:
    base = df[(df.run == PRIMARY_RUN) & (df["mode"] == "intraday")]
    labels = stratum_labels(base, terciles)
    rows = []
    narrow = base[["event_id", "cluster", "horizon", "model", "depth", "p", "y"]]  # doar coloanele folosite
    for dim, lab in labels.items():
        base_dim = narrow.assign(_s=lab.to_numpy())
        for (h, s), sub in base_dim.groupby(["horizon", "_s"], sort=True):
            if s in ("nan", "None"):
                continue
            ids = sub[["event_id", "cluster"]].drop_duplicates("event_id").set_index("event_id").cluster
            cl = M.clusters(ids.to_numpy())
            for (model, d), g in sub.groupby(["model", "depth"], sort=True):
                v, cl_g = aligned(g, ids, cl)
                rows.append({"dimensiune": dim, "strat": s, "model": model, "horizon": h, "depth": d,
                             **cell_stats(v["p"], v["y"], cl_g)})
    return pd.DataFrame(rows)


def bridge_check(df: pd.DataFrame) -> pd.DataFrame:
    """Creșterea intraday față de închideri: prezisă vs realizată (aceleași evenimente), cu IC pe clustere."""
    wide = df.pivot_table(index=["event_id", "cluster", "run", "model", "horizon", "depth"], columns="mode",
                          values=["p", "y"]).reset_index()
    wide.columns = ["_".join(c).strip("_") for c in wide.columns]
    rows = []
    for h in HORIZONS:
        sub_h = wide[wide.horizon == h]
        ids = sub_h[["event_id", "cluster"]].drop_duplicates("event_id").set_index("event_id").cluster
        cl = M.clusters(ids.to_numpy())
        for (run, model, d), g in sub_h.groupby(["run", "model", "depth"], sort=True):
            v, cl_g = aligned(g, ids, cl, "p_intraday", ("p_intraday", "p_close", "y_intraday", "y_close"))
            n = v["p_intraday"].size
            pred_gap = v["p_intraday"] - v["p_close"]
            real_gap = v["y_intraday"] - v["y_close"]
            lo, hi = M.ci((cl_g.boot(real_gap) - cl_g.boot(pred_gap)) / cl_g.boot_ones)
            mean = {k: float(pd.Series(a).mean()) for k, a in v.items()}  # media pandas (sare NaN), ca înainte
            rows.append({"run": run, "model": model, "horizon": h, "depth": d, "n": n,
                         "pred_close": mean["p_close"], "pred_intraday": mean["p_intraday"],
                         "real_close": mean["y_close"], "real_intraday": mean["y_intraday"],
                         "pred_gap": float(pred_gap.mean()), "real_gap": float(real_gap.mean()),
                         "gap_diff": float(real_gap.mean() - pred_gap.mean()), "gap_diff_low": lo,
                         "gap_diff_high": hi})
    return pd.DataFrame(rows)


def reliability_tables(df: pd.DataFrame) -> pd.DataFrame:
    """Decile pe celulele principale: predictorii la fereastra de 5 ani, deriva zero, intraday, pragurile 5 / 10 / 20%."""
    out = []
    base = df[(df.run == PRIMARY_RUN) & (df["mode"] == "intraday") & df.depth.isin((0.05, 0.10, 0.20))]
    for h in HORIZONS:
        sub_h = base[base.horizon == h]
        ids = sub_h[["event_id", "cluster"]].drop_duplicates("event_id").set_index("event_id").cluster
        cl = M.clusters(ids.to_numpy())
        for (model, d), g in sub_h[["model", "depth", "event_id", "p", "y"]].groupby(["model", "depth"], sort=True):
            v, cl_g = aligned(g, ids, cl)
            t = M.reliability(v["p"], v["y"], cl_g, "decile")
            out.append(t.assign(model=model, horizon=h, depth=d))
    return pd.concat(out, ignore_index=True)


def small_probabilities(df: pd.DataFrame) -> pd.DataFrame:
    """Misiunea 12: frecvența realizată pe intervale de probabilitate PREZISĂ (:data:`SMALL_BINS`), pe barierele de cel
    puțin :data:`SMALL_MIN_DEPTH` (rularea principală: 5 ani, derivă zero, intraday — setările implicite ale aplicației).

    Un rând de intrare = (eveniment, prag, orizont) cu predicția în interval; ``horizon = "all"`` comasează pragurile și
    orizonturile. IC 95% al frecvenței realizate și al raportului, n efectiv: bootstrap pe clustere instrument × lună
    (toate rândurile unui cluster intră împreună, deci și cele ale aceluiași eveniment pe praguri / orizonturi diferite).
    Nicio predicție nouă: aceleași rânduri ca ``cells``."""
    base = df[(df.run == PRIMARY_RUN) & (df["mode"] == "intraday") & (df.depth >= SMALL_MIN_DEPTH - 1e-9)]
    rows = []
    for model in ("median", "gbm", "bootstrap", "garch"):
        sub_m = base[base.model == model]
        for scope in ("all", *HORIZONS):
            sub = sub_m if scope == "all" else sub_m[sub_m.horizon == scope]
            for lo, hi in SMALL_BINS:
                g = sub[(sub.p >= lo) & (sub.p < hi)]
                if g.empty:
                    continue
                p, y = g.p.to_numpy(float), g.y.to_numpy(float)
                cl = M.clusters(g.cluster.to_numpy())
                boot_n, boot_y, boot_p = cl.boot_ones, cl.boot(y), cl.boot(p)
                with np.errstate(invalid="ignore", divide="ignore"):
                    obs_lo, obs_hi = M.ci(boot_y / boot_n)
                    ratio_lo, ratio_hi = M.ci(boot_y / boot_p)
                obs, pred = float(y.mean()), float(p.mean())
                rows.append({"model": model, "horizon": scope, "bin_low": lo, "bin_high": hi, "n": int(len(g)),
                             "n_events": int(g.event_id.nunique()), "n_clusters": int(cl.k),
                             "n_eff": M.n_effective(y, cl, boot_y, boot_n) if 0 < obs < 1 else float(len(g)),
                             "hits": float(y.sum()), "expected": float(p.sum()), "predicted": pred, "observed": obs,
                             "observed_low": obs_lo, "observed_high": obs_hi,
                             "ratio": obs / pred if pred > 0 else math.nan, "ratio_low": ratio_lo,
                             "ratio_high": ratio_hi})
    return pd.DataFrame(rows)


def skipped_models(pred: pd.DataFrame, events: pd.DataFrame) -> dict[str, int]:
    """Perechi (eveniment, rulare) fără predicție, pe model (un model care nu se calibrează e sărit, ca în aplicație)."""
    pairs = pred[["event_id", "run"]].drop_duplicates()
    total = len(pairs)
    have = pred[pred.model != "median"].groupby("model").apply(lambda g: len(g[["event_id", "run"]].drop_duplicates()))
    return {m: int(total - n) for m, n in have.items()}


def _json(x):  # type: ignore[no-untyped-def]
    if isinstance(x, (np.floating, np.integer, np.bool_)):
        return x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    raise TypeError(type(x))


def evaluate(which: str, pred_dir: Path = PRED_DIR, out_root: Path = BARRIER_OUT) -> dict:
    events = pd.read_parquet(BARRIER_EVENTS)
    events = events[events.set == which]
    pred = load_predictions(which, pred_dir)
    events = events[events.event_id.isin(pred.event_id)] if pred_dir != PRED_DIR else events  # verificarea tehnică
    missing = sorted(set(events.event_id) - set(pred.event_id))
    df = joined(events, pred)
    out_dir = out_root / which
    out_dir.mkdir(parents=True, exist_ok=True)
    terc = vol_terciles(events)
    c = cells(df)
    c.to_csv(out_dir / "cells.csv", index=False)
    strata(df, terc).to_csv(out_dir / "strata.csv", index=False)
    bridge_check(df).to_csv(out_dir / "bridge.csv", index=False)
    reliability_tables(df).to_csv(out_dir / "reliability.csv", index=False)
    small_probabilities(df).to_csv(out_dir / "small_probabilities.csv", index=False)
    # misiunea 12.2: același tabel fără perioada 2020 (aceleași rânduri, aceeași funcție, clusterele subsetului)
    small_probabilities(df[df.period != EXCLUDED_PERIOD]).to_csv(out_dir / "small_probabilities_no2020.csv",
                                                                 index=False)
    result = {"set": which, "n_events": int(events.event_id.nunique()),
              "n_predicted": int(pred.event_id.nunique()), "missing": len(missing),
              "n_instruments": int(events.symbol.nunique()), "vol_terciles": terc,
              "censored": {h: int(events[f"censored_{h}"].sum()) for h in HORIZONS},
              "skipped_models": skipped_models(pred, events),
              "verdicts": {f"{run}|{mode}|{model}": g.verdict.value_counts().to_dict()
                           for (run, mode, model), g in c.groupby(["run", "mode", "model"])},
              "tail_depth": TAIL_DEPTH}
    (out_dir / "metrics.json").write_text(json.dumps(result, indent=1, default=_json, ensure_ascii=False,
                                                     sort_keys=False), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--set", dest="which", choices=("principal", "secundar"), default="principal")
    p.add_argument("--pred-dir", type=Path, default=PRED_DIR, help="alt director de predicții (verificare tehnică)")
    p.add_argument("--out-dir", type=Path, default=BARRIER_OUT)
    args = p.parse_args(argv)
    res = evaluate(args.which, args.pred_dir, args.out_dir)
    print(json.dumps({k: res[k] for k in ("set", "n_events", "n_predicted", "missing", "censored")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
