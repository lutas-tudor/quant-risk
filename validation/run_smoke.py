"""Verificarea rapidă a validării după o schimbare de model (misiunea 9, 5.3): ~300 de evenimente, sub 10 minute.

Ia un eșantion determinist de 300 de evenimente de DEZVOLTARE (aceeași listă la fiecare rulare), rulează motorul doar
în configurația principală (fereastra de 5 ani, deriva zero, V1, 2 000 de traiectorii/model) și compară predictorul
principal (mediana modelelor) cu rezultatul real: frecvența realizată, predicția medie, diferența, ECE, Brier. Dacă
există referința salvată (``validation/out/smoke_reference.json``, scrisă cu ``--save-reference``), arată și abaterea
față de ea. NU face parte din suita de teste a aplicației.

Rulare: ``python validation/run_smoke.py [--workers 6] [--save-reference]``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

for _var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[_var] = "1"

from concurrent.futures import ProcessPoolExecutor  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from vconfig import OUT_DIR, seed_for  # noqa: E402
import metrics as M  # noqa: E402
from events import EVENTS_FILE  # noqa: E402

N_EVENTS = 300
PATHS = 2000
REFERENCE = OUT_DIR / "smoke_reference.json"
TOLERANCE_PP = 3.0  # abaterea față de referință peste care verificarea „cade”


def split_rows(frame: pd.DataFrame, parts: int) -> list[pd.DataFrame]:
    """Împarte rândurile în ``parts`` bucăți aproape egale, ca DataFrame-uri (cu pandas 3, ``np.array_split`` direct pe
    un DataFrame întoarce tablouri numpy, fără coloane)."""
    return [frame.iloc[idx] for idx in np.array_split(np.arange(len(frame)), parts) if len(idx)]


def _one(rows: pd.DataFrame) -> list[dict]:
    import logging
    import warnings

    warnings.filterwarnings("ignore")
    logging.getLogger().setLevel(logging.ERROR)
    from data import load_frame, offline_manager
    from predict import _sim_config
    from simulation import Simulator
    from sizing import TradeLevels

    manager = offline_manager()
    frames: dict[str, pd.DataFrame] = {}
    out = []
    for ev in rows.itertuples(index=False):
        if ev.symbol not in frames:
            frames[ev.symbol] = load_frame(manager, ev.symbol)
        hist = frames[ev.symbol].iloc[: int(ev.signal_index) + 1]
        s0 = float(ev.s0)
        levels = TradeLevels(entry=s0, target=s0 * ev.V1_target_ratio, stop=s0 * ev.V1_stop_ratio)
        cfg = _sim_config(PATHS, 5.0, "zero", seed_for(ev.symbol, ev.family, f"{ev.entry_date:%Y-%m-%d}", 5.0, "zero"))
        try:
            sim = Simulator(cfg).run(hist, levels, start_price=s0)
        except Exception as exc:  # noqa: BLE001
            out.append({"event_id": ev.event_id, "error": str(exc)})
            continue
        for h in ("H60", "H120"):
            pt = float(np.median([m.horizons[h].prob_target_first for m in sim.models.values()]))
            out.append({"event_id": ev.event_id, "horizon": h, "p_target": pt,
                        "y": float(getattr(ev, f"V1_{h}_outcome") == "target"), "cluster": ev.cluster})
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--save-reference", action="store_true")
    p.add_argument("--n", type=int, default=N_EVENTS, help="evenimente (implicit 300; mai puține doar pentru depanare)")
    args = p.parse_args(argv)
    t0 = time.time()
    events = pd.read_parquet(EVENTS_FILE)
    dev = events[(events.split == "dev") & ~events.V1_H120_purged & (events.V1_H120_outcome != "censored")]
    sample = dev.sample(n=N_EVENTS, random_state=seed_for("smoke") % (2**32 - 1)).head(args.n)
    parts = split_rows(sample, args.workers)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        rows = [r for part in pool.map(_one, parts) for r in part]
    frame = pd.DataFrame([r for r in rows if "error" not in r])
    result: dict[str, object] = {"events": len(sample), "paths": PATHS, "errors": sum("error" in r for r in rows),
                                 "seconds": round(time.time() - t0, 1)}
    for h, g in frame.groupby("horizon"):
        cl = M.clusters(g.cluster, n_boot=300)
        cal = M.calibration_in_the_large(g.p_target, g.y, cl)
        result[h] = {"observed": cal["observed"], "predicted": cal["predicted"], "diff_pp": cal["diff"] * 100,
                     "ece": M.ece(g.p_target, g.y), "brier": M.brier(g.p_target, g.y)}
    print(json.dumps(result, indent=1))
    status = 0
    if args.save_reference:
        REFERENCE.write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(f"referința salvată în {REFERENCE}")
    elif REFERENCE.is_file():
        ref = json.loads(REFERENCE.read_text(encoding="utf-8"))
        for h in ("H60", "H120"):
            delta = (result[h]["predicted"] - ref[h]["predicted"]) * 100  # type: ignore[index]
            ok = abs(delta) <= TOLERANCE_PP
            status |= 0 if ok else 1
            print(f"{h}: predicția medie s-a mutat cu {delta:+.2f} pp față de referință "
                  f"({'în' if ok else 'PESTE'} toleranța de ±{TOLERANCE_PP} pp)")
    return status


if __name__ == "__main__":
    sys.exit(main())
