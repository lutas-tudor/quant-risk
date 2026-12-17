"""Cronometrarea preînregistrată (secțiunea 5): 50 de evenimente de dezvoltare, un singur proces, pentru fiecare număr
de traiectorii din ``vconfig.PATH_CHOICES``; scrie ``validation/work/timing.json`` și alegerea (cel mai mare număr cu
care toate evenimentele încap în ~10 ore cu procesele disponibile).

Rulare: ``python validation/timing.py [--workers 10]``.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import warnings

import pandas as pd

from vconfig import PATH_CHOICES, WORK_DIR, seed_for
from data import load_frame, offline_manager
from events import EVENTS_FILE
from predict import predict_event

BUDGET_HOURS = 10.0
PARALLEL_EFFICIENCY = 0.8  # pierderea măsurată/estimată la paralelizare (pornirea proceselor, memoria)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--workers", type=int, default=10)
    p.add_argument("--n", type=int, default=50)
    args = p.parse_args(argv)
    warnings.filterwarnings("ignore")
    logging.getLogger().setLevel(logging.ERROR)
    events = pd.read_parquet(EVENTS_FILE)
    dev = events[events.split == "dev"]
    sample = dev.sample(n=args.n, random_state=seed_for("timing") % (2**32 - 1))
    manager = offline_manager()
    frames = {s: load_frame(manager, s) for s in sample.symbol.unique()}
    result = {"events_total": int(len(events)), "workers": args.workers, "per_event_seconds": {}}
    for n_paths in PATH_CHOICES:
        t0 = time.time()
        for _, ev in sample.iterrows():
            predict_event(ev, frames[ev.symbol], n_paths)
        per = (time.time() - t0) / len(sample)
        hours = per * len(events) / (args.workers * PARALLEL_EFFICIENCY) / 3600
        result["per_event_seconds"][str(n_paths)] = {"seconds": round(per, 3), "estimated_hours": round(hours, 2)}
        print(f"{n_paths} traiectorii/model: {per:.2f} s/eveniment → toate {len(events)}: ~{hours:.1f} h "
              f"cu {args.workers} procese")
    fits = [n for n in PATH_CHOICES if result["per_event_seconds"][str(n)]["estimated_hours"] <= BUDGET_HOURS]
    result["chosen_paths"] = max(fits) if fits else min(PATH_CHOICES)
    result["subsample_needed"] = not fits
    (WORK_DIR / "timing.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(f"ales: {result['chosen_paths']} traiectorii/model; subeșantion necesar: {result['subsample_needed']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
