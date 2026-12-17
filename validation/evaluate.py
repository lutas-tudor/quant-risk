"""Etapele 4–5 ale validării: metricile pe dezvoltare și, O SINGURĂ DATĂ, pe testul final.

``python validation/evaluate.py --split dev`` → ``validation/out/dev/`` (oricâte ori).
``python validation/evaluate.py --split test --final`` → ``validation/out/test/`` + ``validation/out/final_test.lock``;
o a doua evaluare a testului e refuzată (``--force-second-evaluation`` o permite și o înregistrează în lacăt, ca să
apară în raport). Criteriile C1–C5 și hărțile de recalibrare (potrivite pe dezvoltare) sunt cele din
``PREREGISTRATION.md`` (8, 9).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from vconfig import HORIZONS, OUT_DIR, REFERENCE_VARIANT, ROOT, VARIANTS, WORK_DIR
import metrics as M
from events import EVENTS_FILE

PRED_DIR = WORK_DIR / "pred"
LOCK = OUT_DIR / "final_test.lock"
PRIMARY_RUN = "w5_zero"
PREDICTORS = ("median", "gbm", "bootstrap", "garch")
GEOMETRIC = 1 / 3  # (S0 − stop) / (țintă − stop) la R = 2, ambele variante
THRESHOLD = 1 / 3  # tabelul de clasificare (echilibrul brut la R = 2)


# --------------------------------------------------------------------------- #
# Date
# --------------------------------------------------------------------------- #
def _files(prefix: str, splits: tuple[str, ...]) -> list[Path]:
    """Fișierele de predicții ale split-urilor cerute (``chunk_dev_00012.parquet``, vezi ``predict.chunk_name``)."""
    return sorted(f for s in splits for f in PRED_DIR.glob(f"{prefix}_{s}_*.parquet"))


def load_predictions(splits: tuple[str, ...] = ("dev", "test")) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Doar fișierele split-urilor cerute: evaluarea dezvoltării nu citește fișierele testului (nici pe cele în curs de
    scriere cât rulează predicțiile testului)."""
    chunks = _files("chunk", splits)
    mixes = _files("mix", splits)
    if not chunks:
        raise SystemExit(f"nicio predicție în {PRED_DIR}")
    return (pd.concat([pd.read_parquet(c) for c in chunks], ignore_index=True),
            pd.concat([pd.read_parquet(m) for m in mixes], ignore_index=True))


def errors(splits: tuple[str, ...] = ("dev", "test")) -> pd.DataFrame:
    files = _files("err", splits)
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True) if files else pd.DataFrame()


def missing_events(split: str) -> list[str]:
    """Evenimentele split-ului fără predicții și fără eroare înregistrată: testul final nu pornește cu ele (lacătul s-ar
    închide pe o evaluare parțială, iar evaluarea unică s-ar consuma pe date incomplete)."""
    wanted = set(pd.read_parquet(EVENTS_FILE, columns=["event_id", "split"]).query("split == @split").event_id)
    have = {e for f in _files("chunk", (split,)) for e in pd.read_parquet(f, columns=["event_id"]).event_id}
    failed = errors((split,))
    have |= set(failed.event_id) if len(failed) else set()
    return sorted(wanted - have)


def views(events: pd.DataFrame) -> pd.DataFrame:
    """O linie pe (eveniment, variantă, orizont), cu rezultatul real și atributele pentru stratificare."""
    rows = []
    base_cols = ["event_id", "symbol", "kind", "region", "family", "entry_date", "split", "cluster", "year",
                 "vol_annual", "atr_frac"]
    for v in VARIANTS:
        for h in HORIZONS:
            k = f"{v}_{h}"
            part = events[base_cols].copy()
            part["variant"], part["horizon"] = v, h
            part["outcome"] = events[f"{k}_outcome"].to_numpy()
            part["purged"] = events[f"{k}_purged"].to_numpy()
            part["realized_return"] = events[f"{k}_realized_return"].to_numpy()
            rows.append(part)
    out = pd.concat(rows, ignore_index=True)
    out["y_target"] = (out.outcome == "target").astype(float)
    out["y_stop"] = (out.outcome == "stop").astype(float)
    return out


def predictor_table(pred: pd.DataFrame) -> pd.DataFrame:
    """(eveniment, rulare, orizont, predictor, variantă) → p_target, p_stop (mediana = pe modele, ca în aplicație)."""
    long = []
    for v in VARIANTS:
        part = pred[["event_id", "run", "window", "drift", "model", "horizon", f"{v}_p_target", f"{v}_p_stop",
                     "mean_return"]].rename(columns={f"{v}_p_target": "p_target", f"{v}_p_stop": "p_stop"})
        part["variant"] = v
        part["p_neither"] = (1 - part.p_target - part.p_stop).clip(lower=0)
        long.append(part)
    per_model = pd.concat(long, ignore_index=True).rename(columns={"model": "predictor"})
    keys = ["event_id", "run", "window", "drift", "horizon", "variant"]
    med = per_model.groupby(keys, as_index=False)[["p_target", "p_stop", "p_neither", "mean_return"]].median()
    med["predictor"] = "median"
    return pd.concat([per_model, med], ignore_index=True)


def joined(events: pd.DataFrame, pred: pd.DataFrame, split: str) -> pd.DataFrame:
    v = views(events)
    v = v[(v.split == split) & (v.outcome != "censored")]
    if split == "dev":
        v = v[~v.purged]
    table = predictor_table(pred)
    return v.merge(table, on=["event_id", "horizon", "variant"], how="inner")


def dev_base_rates(events: pd.DataFrame) -> dict[tuple[str, str, str], float]:
    """Rata de bază din DEZVOLTARE (nepurjate) pe (familie, variantă, orizont): referința onestă pentru BSS."""
    v = views(events)
    v = v[(v.split == "dev") & (v.outcome != "censored") & ~v.purged]
    return {k: float(g.y_target.mean()) for k, g in v.groupby(["family", "variant", "horizon"])}


def vol_terciles(events: pd.DataFrame) -> tuple[float, float]:
    vol = events.loc[events.split == "dev", "vol_annual"].dropna()
    return float(vol.quantile(1 / 3)), float(vol.quantile(2 / 3))


# --------------------------------------------------------------------------- #
# Metrici
# --------------------------------------------------------------------------- #
def summarize(frame: pd.DataFrame, base: dict, label: dict) -> dict:
    ref = np.array([base.get((f, v, h), np.nan) for f, v, h in zip(frame.family, frame.variant, frame.horizon)])
    ok = np.isfinite(ref)
    frame, ref = frame[ok], ref[ok]
    if len(frame) < 30:
        return {**label, "n": float(len(frame))}
    cl = M.clusters(frame.cluster)
    s = M.binary_summary(frame.p_target.to_numpy(), frame.y_target.to_numpy(), frame.cluster.to_numpy(), ref, cl,
                         GEOMETRIC)
    stop = M.calibration_in_the_large(frame.p_stop.to_numpy(), frame.y_stop.to_numpy(), cl)
    s.update({"stop_observed": stop["observed"], "stop_predicted": stop["predicted"], "stop_diff": stop["diff"],
              "stop_diff_low": stop["diff_low"], "stop_diff_high": stop["diff_high"]})
    s["multiclass_brier"] = M.multiclass_brier(frame.p_target, frame.p_stop, frame.outcome)
    return {**label, **s}


def strata(df: pd.DataFrame, base: dict, terciles: tuple[float, float]) -> pd.DataFrame:
    """Metricile pe straturi (predictorul principal, cu variația unei singure dimensiuni la un moment dat)."""
    rows = []
    prim = df[(df.predictor == "median") & (df.run == PRIMARY_RUN) & (df.variant == REFERENCE_VARIANT)]
    lo, hi = terciles
    regime = np.where(prim.vol_annual <= lo, "1 vol. mică", np.where(prim.vol_annual <= hi, "2 vol. medie",
                                                                       "3 vol. mare"))
    dims = {"familie": prim.family, "an": prim.year.astype(str), "tip": prim.kind, "regiune": prim.region,
            "regim": pd.Series(regime, index=prim.index)}
    for h in HORIZONS:
        mh = prim.horizon == h
        rows.append(summarize(prim[mh], base, {"dimensiune": "toate", "strat": "toate", "horizon": h}))
        for dim, col in dims.items():
            for val in sorted(col[mh].unique()):
                rows.append(summarize(prim[mh & (col == val)], base, {"dimensiune": dim, "strat": str(val),
                                                                      "horizon": h}))
    for (pred, run, v, h), g in df.groupby(["predictor", "run", "variant", "horizon"]):
        if (pred, run, v) == ("median", PRIMARY_RUN, REFERENCE_VARIANT):
            continue
        rows.append(summarize(g, base, {"dimensiune": "predictor / rulare / variantă",
                                        "strat": f"{pred} · {run} · {v}", "horizon": h}))
    return pd.DataFrame(rows)


def percentile_metrics(events: pd.DataFrame, pred: pd.DataFrame, mix: pd.DataFrame, split: str) -> pd.DataFrame:
    v = views(events)
    v = v[(v.split == split) & (v.variant == REFERENCE_VARIANT) & (v.outcome != "censored")]
    if split == "dev":
        v = v[~v.purged]
    rows = []
    m = v.merge(mix, on=["event_id", "horizon"])
    for (run, h), g in m.groupby(["run", "horizon"]):
        g = g[np.isfinite(g.realized_return)]
        cl = M.clusters(g.cluster)
        row = {"predictor": "amestec", "run": run, "horizon": h, "n": len(g)}
        row.update(M.coverage(g.mix_p5, g.mix_p95, g.realized_return, cl))
        row.update(M.pit_summary(g.mix_pit, cl))
        rows.append(row)
    pm = v.merge(pred, on=["event_id", "horizon"])
    for (model, run, h), g in pm.groupby(["model", "run", "horizon"]):
        g = g[np.isfinite(g.realized_return)]
        cl = M.clusters(g.cluster)
        row = {"predictor": model, "run": run, "horizon": h, "n": len(g)}
        row.update(M.coverage(g.q5, g.q95, g.realized_return, cl))
        row.update(M.pit_summary(g.pit, cl))
        rows.append(row)
    return pd.DataFrame(rows)


def mean_return_tables(events: pd.DataFrame, mix: pd.DataFrame, split: str) -> dict[str, pd.DataFrame]:
    v = views(events)
    v = v[(v.split == split) & (v.variant == REFERENCE_VARIANT) & (v.outcome != "censored")]
    if split == "dev":
        v = v[~v.purged]
    m = v.merge(mix, on=["event_id", "horizon"])
    out = {}
    for (run, h), g in m.groupby(["run", "horizon"]):
        if not run.startswith("w5"):
            continue
        g = g[np.isfinite(g.realized_return)]
        out[f"{run}_{h}"] = M.mean_return_table(g.mix_mean.to_numpy(), g.realized_return.to_numpy(),
                                                M.clusters(g.cluster))
        fam = []
        for f, gf in g.groupby("family"):
            cl = M.clusters(gf.cluster)
            boot = cl.boot(gf.realized_return.to_numpy()) / cl.boot(np.ones(len(gf)))
            lo, hi = M.ci(boot)
            fam.append({"family": f, "n": len(gf), "predicted": float(gf.mix_mean.mean()),
                        "realized": float(gf.realized_return.mean()), "ci_low": lo, "ci_high": hi})
        out[f"{run}_{h}_family"] = pd.DataFrame(fam)
    return out


def _ro(x: float, spec: str) -> str:
    """Un număr în format românesc (virgulă zecimală), pentru textele criteriilor."""
    return format(x, spec).replace(".", ",")


def criteria(primary: dict[str, dict], pct: pd.DataFrame) -> list[dict]:
    """C1–C5 din preînregistrare, pe orizont (DA / NU)."""
    out = []
    for h in HORIZONS:
        s = primary[h]
        c1 = abs(s["diff"]) <= 0.03 and abs(s["stop_diff"]) <= 0.03
        c2 = 0.8 <= s["slope"] <= 1.25
        c3 = s["ece"] <= 0.03
        c4 = s["bss_base"] > 0
        p = pct[(pct.predictor == "amestec") & (pct.run == PRIMARY_RUN) & (pct.horizon == h)].iloc[0]
        c5 = 0.85 <= p.coverage <= 0.95 and 0.45 <= p.pit_mean <= 0.55
        out.append({"horizon": h,
                    "C1": (c1, f"ținta {_ro(s['diff'] * 100, '+.1f')} pp, stopul {_ro(s['stop_diff'] * 100, '+.1f')} pp (prag ±3 pp)"),
                    "C2": (c2, f"panta {_ro(s['slope'], '.2f')} (IC {_ro(s['slope_low'], '.2f')} … {_ro(s['slope_high'], '.2f')}; prag 0,8–1,25)"),
                    "C3": (c3, f"ECE {_ro(s['ece'], '.3f')} (prag 0,03)"),
                    "C4": (c4, f"BSS {_ro(s['bss_base'], '+.3f')} (IC {_ro(s['bss_base_low'], '+.3f')} … {_ro(s['bss_base_high'], '+.3f')})"),
                    "C5": (c5, f"acoperire P5–P95 {_ro(p.coverage * 100, '.1f')}%, PIT mediu {_ro(p.pit_mean, '.3f')}")})
    return out


def recalibration(dev: pd.DataFrame, test: pd.DataFrame, base: dict) -> pd.DataFrame:
    """Hărțile izotonică și Platt potrivite pe dezvoltare (predictorul principal), evaluate pe test."""
    rows = []
    sel = lambda d, h: d[(d.predictor == "median") & (d.run == PRIMARY_RUN) & (d.variant == REFERENCE_VARIANT)  # noqa: E731
                         & (d.horizon == h)]
    for h in HORIZONS:
        d, t = sel(dev, h), sel(test, h)
        maps = {"fără": lambda q: np.asarray(q, float), "izotonică": M.fit_isotonic(d.p_target, d.y_target),
                "Platt": M.fit_platt(d.p_target, d.y_target)}
        for name, fn in maps.items():
            tt = t.copy()
            tt["p_target"] = np.clip(fn(tt.p_target), 0, 1)
            s = summarize(tt, base, {"horizon": h, "harta": name})
            rows.append({k: s.get(k) for k in ("horizon", "harta", "n", "diff", "ece", "slope", "murphy_brier",
                                                "bss_base", "bss_base_low", "bss_base_high", "log_loss")})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Lacătul testului final
# --------------------------------------------------------------------------- #
def _fingerprint() -> str:
    h = hashlib.sha256()
    for f in sorted(PRED_DIR.glob("*.parquet")):
        h.update(f.name.encode())
        h.update(str(f.stat().st_size).encode())
    return h.hexdigest()


def _git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "?"


def acquire_lock(force: bool) -> dict:
    """Lacătul se scrie ÎNAINTEA evaluării (``completed: false``) și se închide după ea (``mark_completed``). O evaluare
    terminată blochează orice altă evaluare fără ``--force-second-evaluation``; o încercare oprită de o eroare înainte
    de rezultate se poate relua și rămâne în lacăt (``retry_after_error``), deci și în raport."""
    record = {"evaluated_at": dt.datetime.now().isoformat(timespec="seconds"), "git_head": _git_head(),
              "predictions": _fingerprint(), "completed": False}
    if LOCK.exists():
        history = json.loads(LOCK.read_text(encoding="utf-8"))
        done = [e for e in history["evaluations"] if e.get("completed", True)]
        if done and not force:
            raise SystemExit(f"testul final a fost deja evaluat ({done[0]['evaluated_at']}); "
                             "o a doua evaluare cere --force-second-evaluation și apare în raport")
        history["evaluations"].append({**record, "forced": True} if done else {**record, "retry_after_error": True})
    else:
        history = {"evaluations": [record]}
    LOCK.write_text(json.dumps(history, indent=1), encoding="utf-8")
    return history


def mark_completed() -> None:
    history = json.loads(LOCK.read_text(encoding="utf-8"))
    history["evaluations"][-1].update(completed=True,
                                      completed_at=dt.datetime.now().isoformat(timespec="seconds"))
    LOCK.write_text(json.dumps(history, indent=1), encoding="utf-8")


# --------------------------------------------------------------------------- #
def _json(x):  # type: ignore[no-untyped-def]
    if isinstance(x, (np.floating, np.integer, np.bool_)):
        return x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    raise TypeError(type(x))


def evaluate(split: str) -> dict:
    events = pd.read_parquet(EVENTS_FILE)
    splits = ("dev",) if split == "dev" else ("dev", "test")  # testul: și dezvoltarea, pentru hărțile de recalibrare
    pred, mix = load_predictions(splits)
    df = joined(events, pred, split)
    base = dev_base_rates(events)
    terc = vol_terciles(events)
    out_dir = OUT_DIR / split
    out_dir.mkdir(parents=True, exist_ok=True)
    st = strata(df, base, terc)
    st.to_csv(out_dir / "strata.csv", index=False)
    prim = df[(df.predictor == "median") & (df.run == PRIMARY_RUN) & (df.variant == REFERENCE_VARIANT)]
    primary = {h: st[(st.dimensiune == "toate") & (st.horizon == h)].iloc[0].to_dict() for h in HORIZONS}
    for h in HORIZONS:
        g = prim[prim.horizon == h]
        cl = M.clusters(g.cluster)
        for kind in ("decile", "equal"):
            M.reliability(g.p_target, g.y_target, cl, kind).to_csv(out_dir / f"reliability_{kind}_{h}.csv", index=False)
        pd.DataFrame([M.classification(g.p_target, g.y_target, THRESHOLD)]).to_csv(
            out_dir / f"classification_{h}.csv", index=False)
        primary[h]["sharpness"] = M.sharpness(g.p_target.to_numpy())
    pct = percentile_metrics(events, pred, mix, split)
    pct.to_csv(out_dir / "percentiles.csv", index=False)
    for name, table in mean_return_tables(events, mix, split).items():
        table.to_csv(out_dir / f"mean_return_{name}.csv", index=False)
    result = {"split": split, "n_views": int(len(prim)), "n_events": int(prim.event_id.nunique()),
              "n_instruments": int(prim.symbol.nunique()), "vol_terciles": terc,
              "base_rates_dev": {"|".join(k): v for k, v in base.items()}, "primary": primary,
              "censored": {f"{v}_{h}": int(((events.split == split) & (events[f"{v}_{h}_outcome"] == "censored")).sum())
                           for v in VARIANTS for h in HORIZONS},
              "purged": {f"{v}_{h}": int(((events.split == split) & events[f"{v}_{h}_purged"]).sum())
                         for v in VARIANTS for h in HORIZONS},
              "errors": int(len(errors((split,))))}
    result["criteria"] = criteria(primary, pct)
    if split == "test":
        dev_df = joined(events, pred, "dev")
        recalibration(dev_df, df, base).to_csv(out_dir / "recalibration.csv", index=False)
    (out_dir / "metrics.json").write_text(json.dumps(result, indent=1, default=_json, ensure_ascii=False),
                                          encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--split", choices=("dev", "test"), required=True)
    p.add_argument("--final", action="store_true", help="necesar pentru test: evaluarea unică a testului final")
    p.add_argument("--force-second-evaluation", action="store_true")
    args = p.parse_args(argv)
    if args.split == "test":
        if not args.final:
            raise SystemExit("testul final se evaluează doar cu --final (o singură dată)")
        missing = missing_events("test")
        if missing:
            raise SystemExit(f"predicțiile testului nu sunt complete: {len(missing)} evenimente lipsă "
                             f"(ex. {missing[0]}); lacătul nu a fost atins")
        acquire_lock(args.force_second_evaluation)
    res = evaluate(args.split)
    if args.split == "test":
        mark_completed()
    for c in res["criteria"]:
        print(c["horizon"], " ".join(f"{k}={'DA' if v[0] else 'NU'}" for k, v in c.items() if k != "horizon"))
    print(f"vederi evaluate (predictor principal): {res['n_views']}, evenimente {res['n_events']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
