"""Etapa 3 a validării: predicțiile walk-forward ale motorului aplicației pentru fiecare eveniment.

Pentru fiecare eveniment și fiecare rulare din ``vconfig.RUNS`` (fereastră × derivă), ``Simulator.run`` primește DOAR
barele până la ziua semnalului inclusiv, cu S0 = Open-ul ajustat al zilei de intrare (``start_price``), nivelurile V1
(``TradeLevels``) și, pe ACELEAȘI traiectorii și uniforme, nivelurile V2 (``levels_grid.make_grid_analyzer``).
Configurația vine din ``pipeline.build_configs`` (ca în aplicație: ``levels_mode="intraday"``, bootstrap
``sampled``). Nimic din motor nu e reimplementat.

Se salvează pe (eveniment, rulare, model, orizont): P(țintă întâi) / P(stop întâi) la V1 (motorul) și V2 (grila), V1
din grilă (verificare), randamentul mediu prezis, percentilele 5…95 și PIT-ul randamentului realizat. Pe (eveniment,
rulare, orizont): amestecul celor trei modele (PIT mediu exact, P5 / P95 din eșantioanele reunite).

Rulare: ``python validation/predict.py --paths 3000 --workers 10 [--split dev|test|all] [--limit N]``; reluabil
(blocurile terminate din ``validation/work/pred/`` nu se refac), jurnal în ``validation/work/predict.log``.
"""

from __future__ import annotations

import argparse
import logging
import os

# ÎNAINTEA lui numpy (și moștenit de procesele copil): un singur fir BLAS pe proces. Altfel fiecare din cele N procese
# deschide un fond de fire cât mașina, firele OpenBLAS așteaptă activ și rularea paralelă devine de câteva ori mai lentă
# (măsurat: ~4× în prima încercare a misiunii 9).
for _var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[_var] = "1"

import sys  # noqa: E402
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from vconfig import HORIZONS, MODERATE_RATE, PIT_PERCENTILES, RUNS, WORK_DIR, seed_for
from data import load_frame, offline_manager
from events import EVENTS_FILE

log = logging.getLogger("validation.predict")
PRED_DIR = WORK_DIR / "pred"
LOG_FILE = WORK_DIR / "predict.log"
CHUNK = 40  # evenimente per bloc (un fișier de puncte de control)
DRIFTS = {"zero": ("zero", 0.0), "moderate": ("risk_free", MODERATE_RATE), "historical": ("historical", 0.0)}


def _sim_config(n_paths: int, window: float, drift: str, seed: int):  # type: ignore[no-untyped-def]
    from pipeline import build_configs

    mode, rate = DRIFTS[drift]
    cfg, _ = build_configs(horizons={k: v / 252 for k, v in HORIZONS.items()}, n_paths=n_paths,
                           calibration_years=window, drift_mode=mode, risk_free_rate=rate, periods_per_year=252,
                           seed=seed, levels_mode="intraday")
    return replace(cfg, fan_percentiles=tuple(float(p) for p in PIT_PERCENTILES))


def _v2_analyzer(target_ratio: float, stop_ratio: float, v1: tuple[float, float]):  # type: ignore[no-untyped-def]
    """Analizorul de traiectorii: V2 (și V1, ca verificare a grilei față de motor) la ambele orizonturi."""
    from instrument import ExecutionPlan, InstrumentConfig
    from levels_grid import CellDef, make_grid_analyzer

    cells = (CellDef(1.0, 2.0, stop_ratio, target_ratio), CellDef(1.5, 2.0, v1[1], v1[0]))

    def plan():  # type: ignore[no-untyped-def]
        return ExecutionPlan(InstrumentConfig("shares"), capital=1.0, units=1.0, spot=1.0, target_ratio=target_ratio,
                             stop_ratio=stop_ratio, periods_per_year=252)

    grids = {h: make_grid_analyzer(plan, h, cells) for h in HORIZONS}

    def analyze(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
        return {h: g(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=touch_fn) for h, g in grids.items()}

    return analyze


def predict_event(ev: pd.Series, frame: pd.DataFrame, n_paths: int) -> tuple[list[dict], list[dict], list[dict]]:
    """(rânduri pe model, rânduri pe amestec, erori) pentru toate rulările unui eveniment."""
    from simulation import Simulator
    from sizing import TradeLevels

    hist = frame.iloc[: int(ev.signal_index) + 1]  # DOAR trecutul: barele până la ziua semnalului inclusiv
    s0 = float(ev.s0)
    v1 = (float(ev.V1_target_ratio), float(ev.V1_stop_ratio))
    v2 = (float(ev.V2_target_ratio), float(ev.V2_stop_ratio))
    levels = TradeLevels(entry=s0, target=s0 * v1[0], stop=s0 * v1[1])
    realized = {h: float(ev[f"V1_{h}_realized_return"]) for h in HORIZONS}
    rows, mixes, errors = [], [], []
    for window, drift in RUNS:
        run = f"w{window:g}_{drift}"
        seed = seed_for(ev.symbol, ev.family, f"{ev.entry_date:%Y-%m-%d}", window, drift)
        try:
            cfg = _sim_config(n_paths, window, drift, seed)
            sim = Simulator(cfg).run(hist, levels, start_price=s0, path_analyzer=_v2_analyzer(*v2, v1))
        except Exception as exc:  # noqa: BLE001 - un eveniment eșuat nu oprește rularea
            errors.append({"event_id": ev.event_id, "run": run, "error": f"{type(exc).__name__}: {exc}",
                           "trace": traceback.format_exc(limit=3)})
            continue
        for h in HORIZONS:
            samples = []
            for name, m in sim.models.items():
                hs = m.horizons[h]
                grid = (m.analysis or {}).get(h) or {}
                cells = grid.get("cells") or [None, None]
                r = realized[h]
                pit = float((hs.returns <= r).mean()) if np.isfinite(r) else np.nan
                row = {"event_id": ev.event_id, "run": run, "window": window, "drift": drift, "model": name,
                       "horizon": h, "V1_p_target": hs.prob_target_first, "V1_p_stop": hs.prob_stop_first,
                       "V1_p_target_grid": cells[1].p_target_first if cells[1] else np.nan,
                       "V2_p_target": cells[0].p_target_first if cells[0] else np.nan,
                       "V2_p_stop": cells[0].p_stop_first if cells[0] else np.nan,
                       "mean_return": hs.mean, "pit": pit}
                row.update({f"q{int(p)}": v for p, v in hs.percentiles.items()})
                rows.append(row)
                samples.append(hs.returns)
            if samples:
                pooled = np.concatenate(samples)
                r = realized[h]
                mixes.append({"event_id": ev.event_id, "run": run, "window": window, "drift": drift, "horizon": h,
                              "n_models": len(samples), "mix_p5": float(np.quantile(pooled, 0.05)),
                              "mix_p50": float(np.quantile(pooled, 0.50)), "mix_p95": float(np.quantile(pooled, 0.95)),
                              "mix_mean": float(pooled.mean()),
                              "mix_pit": float(np.mean([(s <= r).mean() for s in samples])) if np.isfinite(r)
                              else np.nan,
                              "skipped": ";".join(sorted(sim.skipped))})
    return rows, mixes, errors


def _init_worker() -> None:
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[var] = "1"
    logging.getLogger("arch").setLevel(logging.ERROR)
    logging.getLogger().setLevel(logging.ERROR)
    import warnings

    warnings.filterwarnings("ignore")


def chunk_name(prefix: str, tag: str, chunk_id: int) -> str:
    """``chunk_dev_00012.parquet``: eticheta (split-ul) în nume, pentru că numerotarea blocurilor pornește de la 0 pe
    fiecare split (fără ea, rularea testului ar fi găsit blocurile dezvoltării și le-ar fi luat drept terminate)."""
    return f"{prefix}_{tag}_{chunk_id:05d}.parquet"


def run_chunk(chunk_id: int, events: pd.DataFrame, n_paths: int, out_dir: Path,
              tag: str) -> tuple[int, int, int, float]:
    """Un bloc de evenimente → ``chunk_<tag>_<id>.parquet`` (+ ``mix_`` și ``err_``); întoarce (id, rânduri, erori,
    sec)."""
    t0 = time.time()
    manager = offline_manager()
    frames: dict[str, pd.DataFrame] = {}
    rows, mixes, errors = [], [], []
    for ev in events.itertuples(index=False):
        ev = pd.Series(ev._asdict())
        if ev.symbol not in frames:
            frames[ev.symbol] = load_frame(manager, ev.symbol)
        r, m, e = predict_event(ev, frames[ev.symbol], n_paths)
        rows += r
        mixes += m
        errors += e
    pd.DataFrame(rows).to_parquet(out_dir / chunk_name("chunk", tag, chunk_id))
    pd.DataFrame(mixes).to_parquet(out_dir / chunk_name("mix", tag, chunk_id))
    if errors:
        pd.DataFrame(errors).to_parquet(out_dir / chunk_name("err", tag, chunk_id))
    return chunk_id, len(rows), len(errors), time.time() - t0


def chunks_for(events: pd.DataFrame) -> list[tuple[int, pd.DataFrame]]:
    """Blocuri stabile (ordinea evenimentelor după simbol și dată): același id la reluare."""
    ordered = events.sort_values(["symbol", "family", "entry_date"]).reset_index(drop=True)
    return [(i // CHUNK, ordered.iloc[i:i + CHUNK]) for i in range(0, len(ordered), CHUNK)]


def select(events: pd.DataFrame, split: str, limit: int | None, sample_file: Path | None) -> pd.DataFrame:
    if sample_file is not None and sample_file.is_file():
        keep = set(pd.read_csv(sample_file)["event_id"])
        events = events[events.event_id.isin(keep)]
    if split != "all":
        events = events[events.split == split]
    if limit:
        events = events.sort_values("event_id").head(limit)
    return events


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--paths", type=int, required=True)
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    p.add_argument("--split", choices=("dev", "test", "all"), default="all")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--out", type=Path, default=PRED_DIR)
    p.add_argument("--sample", type=Path, default=WORK_DIR / "sample.csv",
                   help="lista evenimentelor păstrate (subeșantionul preînregistrat), dacă există")
    args = p.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()])
    events = select(pd.read_parquet(EVENTS_FILE), args.split, args.limit, args.sample)
    todo = [(cid, part) for cid, part in chunks_for(events)
            if not (args.out / chunk_name("chunk", args.split, cid)).exists()]
    log.info("evenimente: %d, blocuri de făcut: %d (traiectorii/model %d, procese %d)", len(events), len(todo),
             args.paths, args.workers)
    t0, done = time.time(), 0
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_worker) as pool:
        futures = [pool.submit(run_chunk, cid, part, args.paths, args.out, args.split) for cid, part in todo]
        for fut in as_completed(futures):
            try:
                cid, n, n_err, sec = fut.result()
            except Exception as exc:  # noqa: BLE001 - un bloc eșuat se reface la reluare
                log.error("bloc eșuat: %s", exc)
                continue
            done += 1
            elapsed = time.time() - t0
            eta = elapsed / done * (len(todo) - done)
            log.info("bloc %d: %d rânduri, %d erori, %.0f s; %d/%d, ETA %.1f h", cid, n, n_err, sec, done, len(todo),
                     eta / 3600)
    log.info("gata în %.1f h", (time.time() - t0) / 3600)
    return 0


if __name__ == "__main__":
    sys.exit(main())
