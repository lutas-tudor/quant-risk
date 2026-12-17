"""Misiunea 10, etapa 2: P(atinge bariera în jos) prezisă de motorul aplicației, pentru fiecare eveniment.

Pentru fiecare eveniment și rulare (fereastră × derivă), ``Simulator.run`` primește DOAR barele până la ziua semnalului
inclusiv, cu S0 = Open-ul ajustat al zilei de intrare, configurația aplicației (``pipeline.build_configs``,
``levels_mode="intraday"``, bootstrap ``sampled``), un stop tehnic la −3% (ca să existe uniformele de atingere) și
ținta departe. Un ``PathAnalyzer`` primește toate traiectoriile fiecărui model și calculează, prin ``touch_fn(ratio,
levels=(None, 1 − d))`` — ACELAȘI mecanism și aceleași uniforme ca stopul și închiderea forțată din aplicație —
P(atins intraday) și P(atins pe închideri) pentru fiecare prag d și orizont H.

Rulare: ``python validation/barrier_predict.py --paths 2000 --workers 10 [--set principal|secundar] [--limit N]``;
reluabil (blocurile terminate din ``validation/work/barrier/pred/`` nu se refac).
"""

from __future__ import annotations

import argparse
import logging
import os

# ÎNAINTEA lui numpy: un singur fir BLAS pe proces (vezi predict.py, capcana (a) din notele de dezvoltare (nepublicate))
for _var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[_var] = "1"

import sys  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
from concurrent.futures import ProcessPoolExecutor, as_completed  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from vconfig import seed_for  # noqa: E402
from data import load_frame, offline_manager  # noqa: E402
from barrier_events import BARRIER_DIR, BARRIER_EVENTS, DEPTHS, HORIZONS  # noqa: E402

log = logging.getLogger("validation.barrier_predict")
PRED_DIR = BARRIER_DIR / "pred"
LOG_FILE = BARRIER_DIR / "predict.log"
CHUNK = 40
TECH_STOP = 0.97  # stopul tehnic (doar ca să existe uniformele de atingere; nu intră în rezultate)
FAR_TARGET = 10.0
#: (fereastră în ani, derivă): implicitul aplicației (zero) pe trei ferestre + deriva istorică ca diagnostic
RUNS = ((1.0, "zero"), (3.0, "zero"), (5.0, "zero"), (5.0, "historical"))


def run_name(window: float, drift: str) -> str:
    return f"w{window:g}_{drift}"


def sim_config(n_paths: int, window: float, drift: str, seed: int):  # type: ignore[no-untyped-def]
    from pipeline import build_configs

    cfg, _ = build_configs(horizons={k: v / 252 for k, v in HORIZONS.items()}, n_paths=n_paths,
                           calibration_years=window, drift_mode=drift, risk_free_rate=0.0, periods_per_year=252,
                           seed=seed, levels_mode="intraday")
    return cfg


#: Rânduri pe bloc în ``barrier_probabilities``: un tablou al unui bloc are 64 × 250 × 8 B = 128 KB și încape, cu
#: celelalte, în cache-ul L2; pe toată matricea fiecare trecere citea / scria ~6 MB. Măsurat pe i7-1255U (M11): o analiză
#: 58 → 55 ms într-un proces, 693 → 349 ms pe proces cu 10 procese (acolo memoria era limita).
BLOCK_ROWS = 64


def barrier_probabilities(ratio: np.ndarray, horizon_steps: dict[str, int], touch_fn=None,  # type: ignore[no-untyped-def]
                          depths: tuple[float, ...] = DEPTHS,
                          block_rows: int = BLOCK_ROWS) -> dict[tuple[str, float], tuple[float, float]]:
    """{(orizont, d): (P intraday, P pe închideri)} pe traiectoriile date (``ratio`` = preț / S0 la închideri).

    Intraday = ``touch_fn(ratio, levels=(None, 1 − d))["stop"]`` (mecanismul aplicației); fără ``touch_fn`` (mod pe
    închideri) intraday = NaN. Cu ``touch_fn.prepare`` (simulatorul aplicației), partea independentă de prag se
    calculează o singură dată pentru toate pragurile, pe blocuri de ``block_rows`` rânduri. Minimul / „atins până la
    pasul k” se citesc doar la orizonturi, cumulat pe intervalele de coloane dintre ele (aceleași valori ca
    ``minimum.accumulate`` / ``logical_or.accumulate`` pe toată matricea). Toate operațiile sunt pe element sau pe
    rând, iar rezultatele pe rând ale blocurilor se pun cap la cap înainte de medie → exact valorile pe toată matricea."""
    order = sorted(horizon_steps.items(), key=lambda kv: kv[1])
    n = ratio.shape[0]
    prepare = getattr(touch_fn, "prepare", None) if touch_fn is not None else None
    if touch_fn is not None and prepare is None:
        block_rows = max(n, 1)  # fără ``prepare`` uniformele sunt ale întregii matrice → un singur bloc
    hit_close = {(h, d): np.empty(n, dtype=bool) for h in horizon_steps for d in depths}
    hit_intra = ({(h, d): np.empty(n, dtype=bool) for h in horizon_steps for d in depths}
                 if touch_fn is not None else None)
    for r0 in range(0, n, block_rows):
        rows = slice(r0, min(r0 + block_rows, n))
        blk = ratio[rows]
        closes = _cumulative_at(blk, order, np.min, np.minimum)
        at = None
        if touch_fn is not None:
            at = prepare(blk, rows=rows) if prepare is not None else (lambda levels: touch_fn(blk, levels=levels))
        for d in depths:
            b = 1.0 - d
            touched = None if at is None else _cumulative_at(at((None, b))["stop"], order, np.any, np.logical_or)
            for h in horizon_steps:
                hit_close[(h, d)][rows] = closes[h] <= b
                if touched is not None:
                    hit_intra[(h, d)][rows] = touched[h]  # type: ignore[index]
    return {(h, d): (float(hit_intra[(h, d)].mean()) if hit_intra is not None else np.nan,
                     float(hit_close[(h, d)].mean()))
            for d in depths for h in horizon_steps}


def _cumulative_at(matrix: np.ndarray, order: list[tuple[str, int]], reduce, combine) -> dict[str, np.ndarray]:  # type: ignore[no-untyped-def]
    """``{orizont: reduce(matrix[:, :pași], axis=1)}`` pentru orizonturile crescătoare din ``order``, pe intervale:
    ``combine(rezultatul anterior, reduce(coloanele noi))`` — min și „sau” sunt exacte, deci identice cu acumularea."""
    out: dict[str, np.ndarray] = {}
    acc, start = None, 0
    for h, steps in order:
        if steps > start:
            part = reduce(matrix[:, start:steps], axis=1)
            acc = part if acc is None else combine(acc, part)
            start = steps
        out[h] = acc
    return out


def analyzer(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
    return barrier_probabilities(ratio, dict(horizon_steps), touch_fn)


def predict_event(ev: pd.Series, frame: pd.DataFrame, n_paths: int) -> tuple[list[dict], list[dict]]:
    from simulation import Simulator
    from sizing import TradeLevels

    hist = frame.iloc[: int(ev.signal_index) + 1]  # DOAR trecutul
    s0 = float(ev.s0)
    levels = TradeLevels(entry=s0, target=s0 * FAR_TARGET, stop=s0 * TECH_STOP)
    rows, errors = [], []
    for window, drift in RUNS:
        run = run_name(window, drift)
        seed = seed_for(ev.symbol, ev.family, f"{ev.entry_date:%Y-%m-%d}", window, drift)
        try:
            # doar analizorul (statisticile aplicației nu se folosesc aici); aceleași traiectorii și uniforme
            sim = Simulator(sim_config(n_paths, window, drift, seed)).run(hist, levels, start_price=s0,
                                                                          path_analyzer=analyzer, analysis_only=True)
        except Exception as exc:  # noqa: BLE001 - un eveniment eșuat nu oprește rularea
            errors.append({"event_id": ev.event_id, "run": run, "error": f"{type(exc).__name__}: {exc}",
                           "trace": traceback.format_exc(limit=3)})
            continue
        for name, m in sim.models.items():
            for (h, d), (p_intra, p_close) in (m.analysis or {}).items():
                rows.append({"event_id": ev.event_id, "run": run, "window": window, "drift": drift, "model": name,
                             "horizon": h, "depth": d, "p_intraday": p_intra, "p_close": p_close})
    return rows, errors


def chunk_name(prefix: str, tag: str, chunk_id: int) -> str:
    return f"{prefix}_{tag}_{chunk_id:05d}.parquet"


def run_chunk(chunk_id: int, events: pd.DataFrame, n_paths: int, out_dir: Path, tag: str) -> tuple[int, int, int, float]:
    t0 = time.time()
    manager = offline_manager()
    frames: dict[str, pd.DataFrame] = {}
    rows, errors = [], []
    for ev in events.itertuples(index=False):
        ev = pd.Series(ev._asdict())
        if ev.symbol not in frames:
            frames[ev.symbol] = load_frame(manager, ev.symbol)
        r, e = predict_event(ev, frames[ev.symbol], n_paths)
        rows += r
        errors += e
    pd.DataFrame(rows).to_parquet(out_dir / chunk_name("chunk", tag, chunk_id))
    if errors:
        pd.DataFrame(errors).to_parquet(out_dir / chunk_name("err", tag, chunk_id))
    return chunk_id, len(rows), len(errors), time.time() - t0


def chunks_for(events: pd.DataFrame) -> list[tuple[int, pd.DataFrame]]:
    """Blocuri stabile (după simbol și dată): același id la reluare."""
    ordered = events.sort_values(["symbol", "entry_date"]).reset_index(drop=True)
    return [(i // CHUNK, ordered.iloc[i:i + CHUNK]) for i in range(0, len(ordered), CHUNK)]


def _init_worker() -> None:
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[var] = "1"
    logging.getLogger("arch").setLevel(logging.ERROR)
    logging.getLogger().setLevel(logging.ERROR)
    import warnings

    warnings.filterwarnings("ignore")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--paths", type=int, required=True)
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    p.add_argument("--set", dest="which", choices=("principal", "secundar"), default="principal")
    p.add_argument("--limit", type=int, default=None, help="primele N evenimente (cronometrare)")
    p.add_argument("--out", type=Path, default=PRED_DIR)
    args = p.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()])
    events = pd.read_parquet(BARRIER_EVENTS)
    events = events[events.set == args.which]
    if args.limit:
        events = events.sample(n=min(args.limit, len(events)), random_state=seed_for("barrier-timing") % 2**31)
    todo = [(cid, part) for cid, part in chunks_for(events)
            if not (args.out / chunk_name("chunk", args.which, cid)).exists()]
    log.info("evenimente: %d, blocuri de făcut: %d (traiectorii/model %d, procese %d)", len(events), len(todo),
             args.paths, args.workers)
    t0, done = time.time(), 0
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_worker) as pool:
        futures = [pool.submit(run_chunk, cid, part, args.paths, args.out, args.which) for cid, part in todo]
        for fut in as_completed(futures):
            try:
                cid, n, n_err, sec = fut.result()
            except Exception as exc:  # noqa: BLE001 - un bloc eșuat se reface la reluare
                log.error("bloc eșuat: %s", exc)
                continue
            done += 1
            elapsed = time.time() - t0
            log.info("bloc %d: %d rânduri, %d erori, %.0f s; %d/%d, ETA %.1f h", cid, n, n_err, sec, done, len(todo),
                     elapsed / done * (len(todo) - done) / 3600)
    log.info("gata în %.2f h", (time.time() - t0) / 3600)
    return 0


if __name__ == "__main__":
    sys.exit(main())
