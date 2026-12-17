"""tools/bench.py — măsurătorile de viteză (misiunea 11): aceleași încărcări, deterministe, înainte și după.

Încărcările:

- ``A_SAP.DE``, ``A_AAPL.US``, ``A_MC.FR`` — analiza aplicației offline (``tools/snapshot_run.py``) cu argumentele
  rulărilor de referință (seed 42, 5 000 de traiectorii = viteza implicită „rapid”, toate cele 3 modele, intraday);
- ``B40`` / ``B400`` — predicția de bariere a validării (``validation/barrier_predict.py``) pe primele 40 / pe toate cele
  400 de evenimente ale eșantionului de cronometrare din misiunea 10, cu 10 procese și 3 000 de traiectorii;
- ``C`` — evaluarea barierelor (``validation/barrier_evaluate.py --set principal``) pe blocurile de predicție scrise.

Fiecare rulare e un proces NOU (ca la utilizare), măsurat din afară cu ``psutil`` (timp real, timp CPU al arborelui de
procese, memoria maximă = suma RSS a arborelui eșantionată la 0,2 s și suma vârfurilor fiecărui proces). Înainte de
fiecare rulare, procesorul trebuie să fie liber (> 95% timp de 30 s); altfel se așteaptă cel mult ``--max-wait`` (150 s),
apoi se măsoară oricum, iar gradul atins se notează (pe laptopul autorului fundalul ține ~5–8% din procesor).
Ieșirile numerice primesc un hash (SHA-256) — poarta de echivalență: același seed → același hash, bit cu bit.

Utilizare::

    python tools/bench.py measure --out out/m11/baseline.json [--workloads A,B40,B400,C] [--reps 3]
    python tools/bench.py compare out/m11/baseline.json out/m11/after.json
    python tools/bench.py profile B --out out/m11/profile_B.txt        # cProfile într-un singur proces
    python tools/bench.py hash-check B400 --against validation/work/barrier/timing

``psutil`` e necesar doar pentru ``measure`` (venv-ul de dezvoltare); restul folosește biblioteca standard + numpy/pandas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parents[1]
VALIDATION = ROOT / "validation"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: Fișierele de lucru ale încărcării A (copii ale datelor git-ignorate): cache-ul rulărilor de referință, profilul de
#: broker și configurația goală.
ASSETS = ROOT / "out" / "m11"
#: Argumentele rulărilor de referință (``final_runs.sh``) pentru cele trei analize ale încărcării A; din misiunea 44
#: cotația SAP.DE e una inventată (hash-ul A_SAP.DE diferă de baza M11, care trebuie măsurată din nou). Misiunea 45:
#: AAPL.US / MC.FR cu ``--entry-mode market`` (ca rulările de referință): fără mod explicit, o intrare la peste 1% de
#: ultima închidere a cache-ului e refuzată (misiunea 4), deci încărcarea ar depinde de vârsta cache-ului.
A_RUNS: dict[str, list[str]] = {
    "A_SAP.DE": ["SAP.DE", "--entry", "202", "--target", "240", "--stop", "188", "--bid", "206.12", "--ask", "206.71",
                 "--entry-mode", "market", "--capital", "10000", "--instrument", "cfd", "--compare-shares"],
    "A_AAPL.US": ["AAPL.US", "--entry-mode", "market", "--entry", "347", "--target", "400", "--stop", "320", "--capital", "10000",
                  "--instrument", "shares"],
    "A_MC.FR": ["MC.FR", "--entry-mode", "market", "--entry", "398", "--target", "460", "--stop", "380", "--capital", "10000",
                "--instrument", "shares"],
}
B_PATHS = 3000
B_WORKERS = 10
#: B40 = primele 40 de evenimente ale eșantionului de cronometrare, în blocuri de 4 (10 procese ocupate).
B_SIZES = {"B40": (40, 4), "B400": (400, 40)}
WORKLOADS = (*A_RUNS, "B40", "B400", "C")
GROUPS = {"A": list(A_RUNS)}
SINGLE_THREAD = {"OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
PRED_KEYS = ["event_id", "run", "model", "horizon", "depth"]


# --------------------------------------------------------------------------- #
# Încărcările (rulate în procesul măsurat)
# --------------------------------------------------------------------------- #
def a_argv(name: str, run_dir: Path, assets: Path = ASSETS) -> list[str]:
    """Argumentele ``snapshot_run.py`` pentru o analiză A (cache-ul = copia din ``run_dir``)."""
    common = ["--broker", "xtb", "--brokers-dir", str(assets / "brokers"), "--seed", "42", "--instrument-config",
              str(assets / "empty_instrument.toml"), "--paths", "5000", "--lang", "ro"]
    return ["--cache-dir", str(run_dir / "cache"), "--out", str(run_dir / "out"), "--name", name, "--",
            *A_RUNS[name], *common]


def b_events(workload: str):  # type: ignore[no-untyped-def]
    """Evenimentele încărcării B: eșantionul de cronometrare din M10 (``barrier_predict --limit 400``)."""
    import pandas as pd

    sys.path.insert(0, str(VALIDATION))
    from vconfig import seed_for
    from barrier_events import BARRIER_EVENTS

    events = pd.read_parquet(BARRIER_EVENTS)
    events = events[events.set == "principal"]
    sample = events.sample(n=400, random_state=seed_for("barrier-timing") % 2**31)  # = barrier_predict --limit 400
    return sample.iloc[: B_SIZES[workload][0]]


def b_chunks(workload: str) -> list[tuple[int, Any]]:
    import barrier_predict as bp

    events = b_events(workload)
    size = B_SIZES[workload][1]
    ordered = events.sort_values(["symbol", "entry_date"]).reset_index(drop=True)
    if size == bp.CHUNK:
        return bp.chunks_for(events)  # exact blocurile rulării de cronometrare din M10
    return [(i // size, ordered.iloc[i:i + size]) for i in range(0, len(ordered), size)]


def run_b(workload: str, out_dir: Path) -> None:
    """Predicțiile B în ``out_dir`` (blocuri ``chunk_bench_*.parquet``), cu procesele și parametrii din M10."""
    from concurrent.futures import ProcessPoolExecutor

    import barrier_predict as bp

    out_dir.mkdir(parents=True, exist_ok=True)
    chunks = b_chunks(workload)
    with ProcessPoolExecutor(max_workers=B_WORKERS, initializer=bp._init_worker) as pool:
        futures = [pool.submit(bp.run_chunk, cid, part, B_PATHS, out_dir, "bench") for cid, part in chunks]
        for fut in futures:
            fut.result()


def run_workload(workload: str, run_dir: Path) -> None:
    """Corpul procesului măsurat."""
    if workload in A_RUNS:
        import snapshot_run

        code = snapshot_run.main(a_argv(workload, run_dir))
        if code:
            raise SystemExit(code)
    elif workload in B_SIZES:
        sys.path.insert(0, str(VALIDATION))
        run_b(workload, run_dir / "pred")
    else:
        raise SystemExit(f"unknown workload {workload}")


# --------------------------------------------------------------------------- #
# Hash-urile ieșirilor
# --------------------------------------------------------------------------- #
def hash_a(run_dir: Path, name: str) -> str:
    """SHA-256 al JSON-ului rezultatului (toate cifrele și textele analizei), fără ``_args`` (conține căi) și fără
    ora generării raportului (``report_inputs.generated_at``, misiunea 45: altfel două rulări identice diferă)."""
    data = json.loads((run_dir / "out" / f"{name}.json").read_text(encoding="utf-8"))
    data.pop("_args", None)
    if isinstance(data.get("report_inputs"), dict):
        data["report_inputs"].pop("generated_at", None)
    blob = json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def load_predictions(pred_dir: Path, pattern: str = "chunk_*.parquet"):  # type: ignore[no-untyped-def]
    import pandas as pd

    files = sorted(pred_dir.glob(pattern))
    if not files:
        raise SystemExit(f"no prediction blocks in {pred_dir}")
    errors = sorted(pred_dir.glob("err_*.parquet"))
    if errors:
        raise SystemExit(f"prediction errors in {pred_dir}: {[e.name for e in errors]}")
    frame = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    return frame.sort_values(PRED_KEYS, kind="mergesort").reset_index(drop=True)


def hash_predictions(frame) -> str:  # type: ignore[no-untyped-def]
    """SHA-256 pe chei (text) + octeții float64 ai probabilităților, în ordinea cheilor."""
    import numpy as np

    h = hashlib.sha256()
    for col in PRED_KEYS + ["window", "drift"]:
        h.update("\x1f".join(map(str, frame[col].tolist())).encode("utf-8"))
    for col in ("p_intraday", "p_close"):
        h.update(np.ascontiguousarray(frame[col].to_numpy(dtype=np.float64)).tobytes())
    return h.hexdigest()


def hash_dir(directory: Path) -> str:
    """SHA-256 pe numele relative și conținutul tuturor fișierelor (ieșirile evaluării C)."""
    h = hashlib.sha256()
    for f in sorted(p for p in directory.rglob("*") if p.is_file()):
        h.update(f.relative_to(directory).as_posix().encode("utf-8") + b"\0")
        h.update(f.read_bytes())
    return h.hexdigest()


def output_hash(workload: str, run_dir: Path) -> str:
    if workload in A_RUNS:
        return hash_a(run_dir, workload)
    if workload in B_SIZES:
        return hash_predictions(load_predictions(run_dir / "pred"))
    return hash_dir(run_dir / "out")


# --------------------------------------------------------------------------- #
# Măsurarea (procesul părinte)
# --------------------------------------------------------------------------- #
def machine_info() -> dict[str, Any]:
    import numpy as np
    import psutil

    info: dict[str, Any] = {
        "platform": platform.platform(), "python": sys.version.split()[0], "numpy": np.__version__,
        "cpu_logical": psutil.cpu_count(logical=True), "cpu_physical": psutil.cpu_count(logical=False),
        "ram_gb": round(psutil.virtual_memory().total / 2**30, 1), "executable": sys.executable,
    }
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        info["cpu"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    except (ImportError, OSError):
        info["cpu"] = platform.processor()
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    info["power_plugged"] = None if battery is None else bool(battery.power_plugged)
    try:
        blas = np.show_config(mode="dicts")["Build Dependencies"]["blas"]
        info["blas"] = f"{blas.get('name')} {blas.get('version')}"
    except Exception:  # noqa: BLE001 - informativ
        info["blas"] = None
    try:
        info["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                                        check=True).stdout.strip()
        info["dirty"] = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                                            capture_output=True, text=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        info["commit"] = None
    return info


def wait_idle(threshold: float = 95.0, window: int = 30, max_wait: float = 150.0,
              log: Callable[[str], None] = lambda s: print(s, flush=True)) -> dict[str, Any]:
    """Așteaptă până când procesorul e liber > ``threshold``% în medie pe ``window`` secunde (cel mult ``max_wait``,
    apoi măsoară oricum: ``ok`` = False și gradul de liber atins rămân în rezultat)."""
    import psutil

    start = time.time()
    attempts = 0
    while True:
        attempts += 1
        samples = [psutil.cpu_percent(interval=1.0) for _ in range(window)]
        idle = 100.0 - statistics.fmean(samples)
        waited = time.time() - start - window
        if idle > threshold:
            return {"idle_pct": round(idle, 1), "busiest_s_pct": max(samples), "attempts": attempts,
                    "waited_s": round(max(waited, 0.0), 1), "ok": True}
        log(f"  cpu idle {idle:.1f}% <= {threshold}% (busiest second {max(samples):.0f}%), waiting")
        if time.time() - start > max_wait:
            return {"idle_pct": round(idle, 1), "busiest_s_pct": max(samples), "attempts": attempts,
                    "waited_s": round(waited, 1), "ok": False}


def measure_process(cmd: Sequence[str], env: dict[str, str], cwd: Path, log_file: Path,
                    interval: float = 0.2) -> dict[str, Any]:
    """Rulează ``cmd`` și măsoară arborele de procese: timp real, CPU (user + sistem), memoria."""
    import psutil

    cpu: dict[int, float] = {}
    peak_wset: dict[int, int] = {}
    peak_rss = 0
    with open(log_file, "wb") as out:
        t0 = time.perf_counter()
        proc = psutil.Popen(list(cmd), cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)
        while proc.poll() is None:
            try:
                procs = [proc, *proc.children(recursive=True)]
            except psutil.NoSuchProcess:
                procs = []
            rss = 0
            for p in procs:
                try:
                    with p.oneshot():
                        times, mem = p.cpu_times(), p.memory_info()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                cpu[p.pid] = times.user + times.system
                rss += mem.rss
                peak_wset[p.pid] = max(peak_wset.get(p.pid, 0), int(getattr(mem, "peak_wset", mem.rss)))
            peak_rss = max(peak_rss, rss)
            time.sleep(interval)
        wall = time.perf_counter() - t0
    return {"returncode": proc.returncode, "wall_s": round(wall, 3), "cpu_s": round(sum(cpu.values()), 3),
            "peak_rss_mb": round(peak_rss / 2**20, 1), "peak_wset_sum_mb": round(sum(peak_wset.values()) / 2**20, 1),
            "processes": len(cpu)}


def prepare_run_dir(workload: str, base: Path) -> Path:
    run_dir = Path(tempfile.mkdtemp(prefix=f"{workload}_", dir=base))
    if workload in A_RUNS:
        shutil.copytree(ASSETS / "cache_a", run_dir / "cache")
    return run_dir


def child_command(workload: str, run_dir: Path) -> list[str]:
    if workload == "C":
        return [sys.executable, str(VALIDATION / "barrier_evaluate.py"), "--set", "principal",
                "--pred-dir", str(VALIDATION / "work" / "barrier" / "pred"), "--out-dir", str(run_dir / "out")]
    return [sys.executable, str(Path(__file__).resolve()), "run", workload, "--dir", str(run_dir)]


def child_env(workload: str, run_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    # nimic în data/, logs/ sau out/runs ale proiectului: totul în directorul rulării
    env.update(QUANT_RISK_DATA_DIR=str(run_dir / "data"), QUANT_RISK_LOG_DIR=str(run_dir / "logs"),
               QUANT_RISK_RUNS_DIR=str(run_dir / "runs"), PYTHONIOENCODING="utf-8")
    if workload in B_SIZES:
        env.update(SINGLE_THREAD)  # ca barrier_predict.py, care le pune înaintea lui numpy
    return env


def expand(names: str) -> list[str]:
    out: list[str] = []
    for n in (x.strip() for x in names.split(",") if x.strip()):
        out += GROUPS.get(n, [n])
    unknown = [n for n in out if n not in WORKLOADS]
    if unknown:
        raise SystemExit(f"unknown workloads: {unknown}; known: {', '.join(WORKLOADS)} (group A)")
    return out


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("wall_s", "cpu_s", "peak_rss_mb", "peak_wset_sum_mb"):
        vals = [r[key] for r in runs]
        med = statistics.median(vals)
        out[key] = {"median": med, "min": min(vals), "max": max(vals),
                    "spread_pct": round(100 * (max(vals) - min(vals)) / med, 1) if med else 0.0}
    hashes = sorted({r["hash"] for r in runs})
    out["hash"] = hashes[0] if len(hashes) == 1 else None
    out["deterministic"] = len(hashes) == 1
    return out


def cmd_measure(args: argparse.Namespace) -> int:
    workloads = expand(args.workloads)
    scratch = Path(args.scratch or (ROOT / "out" / "m11" / "runs_tmp"))
    scratch.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out)
    result: dict[str, Any] = {"machine": machine_info(), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                              "reps": args.reps, "workloads": {}}
    if out_path.exists() and args.resume:
        result = json.loads(out_path.read_text(encoding="utf-8"))
    for wl in workloads:
        entry = result["workloads"].setdefault(wl, {"runs": []})
        while len(entry["runs"]) < args.reps:
            rep = len(entry["runs"]) + 1
            idle = wait_idle(threshold=args.idle, max_wait=args.max_wait) if args.idle > 0 else {"ok": None}
            run_dir = prepare_run_dir(wl, scratch)
            print(f"{wl} rep {rep}/{args.reps}: idle {idle.get('idle_pct')}% ...", flush=True)
            m = measure_process(child_command(wl, run_dir), child_env(wl, run_dir), ROOT, run_dir / "child.log")
            if m["returncode"] != 0:
                print((run_dir / "child.log").read_text(encoding="utf-8", errors="replace")[-3000:])
                raise SystemExit(f"{wl} failed (exit {m['returncode']}), see {run_dir}")
            m.update(hash=output_hash(wl, run_dir), idle=idle, finished=time.strftime("%H:%M:%S"))
            entry["runs"].append(m)
            print(f"  wall {m['wall_s']:.1f} s, cpu {m['cpu_s']:.1f} s, rss {m['peak_rss_mb']:.0f} MB, "
                  f"hash {m['hash'][:16]}", flush=True)
            if not args.keep:
                shutil.rmtree(run_dir, ignore_errors=True)
            entry.update(summarize(entry["runs"]))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(result, indent=1), encoding="utf-8")
        if not entry["deterministic"]:
            print(f"WARNING: {wl} produced different hashes across runs")
    result["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out_path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(f"written {out_path}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    base = json.loads(Path(args.base).read_text(encoding="utf-8"))["workloads"]
    new = json.loads(Path(args.new).read_text(encoding="utf-8"))["workloads"]
    print("| workload | wall base (s) | wall new (s) | speedup | cpu base (s) | cpu new (s) | rss base (MB) | "
          "rss new (MB) | identical hash |")
    print("|---|---|---|---|---|---|---|---|---|")
    bad = 0
    for wl in WORKLOADS:
        if wl not in base or wl not in new:
            continue
        b, n = base[wl], new[wl]
        same = b.get("hash") is not None and b.get("hash") == n.get("hash")
        bad += not same
        speed = b["wall_s"]["median"] / n["wall_s"]["median"]
        print(f"| {wl} | {b['wall_s']['median']:.1f} | {n['wall_s']['median']:.1f} | {speed:.2f}x | "
              f"{b['cpu_s']['median']:.1f} | {n['cpu_s']['median']:.1f} | {b['peak_rss_mb']['median']:.0f} | "
              f"{n['peak_rss_mb']['median']:.0f} | {'yes' if same else 'NO'} |")
    return 1 if bad else 0


# --------------------------------------------------------------------------- #
# Profil și verificări
# --------------------------------------------------------------------------- #
def cmd_profile(args: argparse.Namespace) -> int:
    """cProfile într-un singur proces: ``A_<simbol>`` (o analiză), ``B`` (primele ``--events`` evenimente ale lui B40,
    secvențial, fără procese), ``C`` (evaluarea)."""
    import cProfile
    import io
    import pstats

    run_dir = Path(tempfile.mkdtemp(prefix="profile_", dir=ROOT / "out" / "m11"))
    os.environ.update(QUANT_RISK_DATA_DIR=str(run_dir / "data"), QUANT_RISK_LOG_DIR=str(run_dir / "logs"),
                      QUANT_RISK_RUNS_DIR=str(run_dir / "runs"))
    if args.workload in A_RUNS:
        shutil.copytree(ASSETS / "cache_a", run_dir / "cache")
        import snapshot_run

        target: Callable[[], Any] = lambda: snapshot_run.main(a_argv(args.workload, run_dir))  # noqa: E731
    elif args.workload == "B":
        os.environ.update(SINGLE_THREAD)  # înaintea primului import numpy din acest proces
        sys.path.insert(0, str(VALIDATION))
        import pandas as pd
        import barrier_predict as bp
        from data import load_frame, offline_manager

        events = b_events("B40").iloc[: args.events]
        manager = offline_manager()
        frames = {s: load_frame(manager, s) for s in events.symbol.unique()}

        def target() -> None:
            for ev in events.itertuples(index=False):
                ev = pd.Series(ev._asdict())
                bp.predict_event(ev, frames[ev.symbol], B_PATHS)
    elif args.workload == "C":
        sys.path.insert(0, str(VALIDATION))
        import barrier_evaluate as be

        target = lambda: be.evaluate("principal", out_root=run_dir / "out")  # noqa: E731
    else:
        raise SystemExit("profile: A_<symbol>, B or C")
    prof = cProfile.Profile()
    t0 = time.perf_counter()
    prof.enable()
    target()
    prof.disable()
    wall = time.perf_counter() - t0
    buf = io.StringIO()
    buf.write(f"# profile {args.workload}: {wall:.1f} s under cProfile\n\n## tottime\n")
    stats = pstats.Stats(prof, stream=buf)
    stats.sort_stats("tottime").print_stats(args.top)
    buf.write("\n## cumulative\n")
    stats.sort_stats("cumulative").print_stats(args.top)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(buf.getvalue(), encoding="utf-8")
    prof.dump_stats(str(Path(args.out).with_suffix(".prof")))
    shutil.rmtree(run_dir, ignore_errors=True)
    print(f"{args.workload}: {wall:.1f} s under cProfile -> {args.out}")
    return 0


def cmd_hash_check(args: argparse.Namespace) -> int:
    """Recalculează evenimentele B și le compară cu blocurile de pe disc (``--against``): diferența maximă."""
    import numpy as np

    sys.path.insert(0, str(VALIDATION))
    disk = load_predictions(Path(args.against))
    with tempfile.TemporaryDirectory(dir=ROOT / "out" / "m11") as tmp:
        if args.events:
            new = recompute(Path(tmp), int(args.events), disk, args.workers)
        else:
            run_b(args.workload, Path(tmp) / "pred")
            new = load_predictions(Path(tmp) / "pred")
    old = disk[disk.event_id.isin(set(new.event_id))].reset_index(drop=True)
    same_keys = old[PRED_KEYS].equals(new[PRED_KEYS])
    diff = (float(np.max(np.abs(old[["p_intraday", "p_close"]].to_numpy() - new[["p_intraday", "p_close"]].to_numpy())))
            if same_keys else float("inf"))
    exact = same_keys and old[["p_intraday", "p_close"]].equals(new[["p_intraday", "p_close"]])
    print(f"events {new.event_id.nunique()}, values {2 * len(new)}, same keys {same_keys}, max |diff| {diff}, "
          f"bitwise equal {exact}")
    return 0 if exact else 1


def recompute(tmp: Path, n_events: int, disk, workers: int):  # type: ignore[no-untyped-def]
    """``n_events`` evenimente din blocurile de pe disc (pas regulat peste ordinea lor), recalculate cu codul curent."""
    from concurrent.futures import ProcessPoolExecutor

    import pandas as pd
    import barrier_predict as bp
    from barrier_events import BARRIER_EVENTS

    ids = sorted(disk.event_id.unique())
    step = max(1, len(ids) // n_events)
    chosen = set(ids[::step][:n_events])
    events = pd.read_parquet(BARRIER_EVENTS)
    events = events[events.event_id.isin(chosen)].sort_values(["symbol", "entry_date"]).reset_index(drop=True)
    size = max(1, -(-len(events) // workers))
    parts = [(i // size, events.iloc[i:i + size]) for i in range(0, len(events), size)]
    with ProcessPoolExecutor(max_workers=workers, initializer=bp._init_worker) as pool:
        for fut in [pool.submit(bp.run_chunk, cid, part, B_PATHS, tmp, "check") for cid, part in parts]:
            fut.result()
    return load_predictions(tmp)


def main(argv: Sequence[str] | None = None) -> int:
    from console import ensure_utf8_stdio

    ensure_utf8_stdio()
    p = argparse.ArgumentParser(description="Speed measurements (mission 11): same workloads, same seeds, before/after.")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure", help="measure workloads, each in a fresh process")
    m.add_argument("--out", required=True)
    m.add_argument("--workloads", default="A,B40,B400,C")
    m.add_argument("--reps", type=int, default=3)
    m.add_argument("--idle", type=float, default=95.0, help="required idle CPU %% over 30 s before each run (0 = skip)")
    m.add_argument("--max-wait", type=float, default=150.0)
    m.add_argument("--scratch", default=None)
    m.add_argument("--keep", action="store_true", help="keep run directories")
    m.add_argument("--resume", action="store_true", help="continue an existing output file")
    r = sub.add_parser("run", help="(internal) the measured process")
    r.add_argument("workload")
    r.add_argument("--dir", required=True)
    c = sub.add_parser("compare", help="before/after table")
    c.add_argument("base")
    c.add_argument("new")
    pr = sub.add_parser("profile", help="cProfile one workload in a single process")
    pr.add_argument("workload")
    pr.add_argument("--out", required=True)
    pr.add_argument("--events", type=int, default=3)
    pr.add_argument("--top", type=int, default=45)
    h = sub.add_parser("hash-check", help="recompute B predictions and compare with blocks on disk")
    h.add_argument("workload", nargs="?", default="B400")
    h.add_argument("--against", required=True)
    h.add_argument("--events", type=int, default=0, help="recompute N events spread over the blocks on disk")
    h.add_argument("--workers", type=int, default=B_WORKERS)
    args = p.parse_args(argv)
    if args.cmd == "run":
        run_workload(args.workload, Path(args.dir))
        return 0
    return {"measure": cmd_measure, "compare": cmd_compare, "profile": cmd_profile,
            "hash-check": cmd_hash_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
