"""tools/snapshot_run.py — rulează ``analyze.py`` OFFLINE pe un director de cache și salvează cifrele-cheie.

Pentru comparații înainte/după cu ``tools/diff_runs.py``: tot ce produce analiza (simulare, execuție după costuri, prag,
deriva de echilibru, sensibilitate, rejucare, comparația CFD vs acțiuni, verificările de cost, proveniența costurilor,
avertismentele) într-un JSON, plus raportul HTML, promptul și ieșirea din consolă. Datele vin DOAR din cache (niciun
provider de rețea, cache-ul nu se actualizează): dă o COPIE a cache-ului ca să nu-l atingi.

Utilizare::

    python tools/snapshot_run.py --cache-dir COPIE --out out/baseline_m2 --name SAP.DE -- \\
        SAP.DE --entry 202 --target 240 --stop 188 --capital 10000 --instrument cfd --broker xtb --compare-shares
    python tools/snapshot_run.py --cache-dir COPIE --out out/run_e1 --standard      # rulările standard (STANDARD_RUNS)

Scrie ``OUT/NAME.json`` și ``OUT/NAME/`` (raportul, promptul, ``console.txt``). Folderul de date e ``OUT/empty_data``
(gol, deci fără ``symbols.toml``-ul utilizatorului), sau cel dat cu ``--data-dir``.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import i18n  # noqa: E402 - după calea spre program
from i18n import t  # noqa: E402

#: Fișierul de configurare gol din rulările „fără override-uri” (creat în directorul de ieșire).
EMPTY_CONFIG = "empty_instrument.toml"
#: Folderul de date al rulărilor de referință (M37): gol, lângă ieșire — un ``symbols.toml`` al utilizatorului
#: (moneda pe simbol) ar schimba tăcut cifrele.
EMPTY_DATA = "empty_data"
_COMMON = ["--capital", "10000", "--risk", "0.01", "--instrument", "cfd", "--broker", "xtb", "--compare-shares",
           "--seed", "42"]
#: Rulările standard: nume → argumentele ``analyze.py`` (``{empty}`` = configurația goală, fără override-uri).
STANDARD_RUNS: dict[str, list[str]] = {
    "SAP.DE": ["SAP.DE", "--entry", "202", "--target", "240", "--stop", "188", *_COMMON, "--instrument-config", "{empty}"],
    "VOD.L": ["VOD.L", "--entry", "1.22", "--target", "1.40", "--stop", "1.13", "--price-scale", "0.01", *_COMMON,
              "--instrument-config", "{empty}"],
    "MC.PA": ["MC.PA", "--entry", "398", "--target", "460", "--stop", "370", *_COMMON, "--instrument-config", "{empty}"],
}
#: Câmpurile rezultatului care nu sunt cifre (textul promptului e salvat separat; căile depind de directorul de ieșire).
SKIP_FIELDS = frozenset({"prompt", "prompt_result", "html_path", "prompt_path"})
MAX_DEPTH = 14


class OfflineProvider:
    """Un „provider” care refuză orice descărcare: analiza folosește doar cache-ul."""

    name = "offline"

    def fetch(self, symbol: str, *args: Any, **kwargs: Any) -> pd.DataFrame:
        from data_manager import ProviderError

        raise ProviderError(t("snapshot.fetch.rulare_offline_fara", symbol=symbol))


def array_summary(values: Any) -> dict[str, Any]:
    """Rezumatul determinist al unui vector: forma și, după tip, suma/min/max sau numărul de valori adevărate."""
    a = np.asarray(values)
    out: dict[str, Any] = {"shape": list(a.shape)}
    if a.size == 0:
        return out
    if a.dtype.kind == "b":
        out["true"] = int(a.sum())
    elif a.dtype.kind in "iuf":
        f = a.astype(float).ravel()
        finite = f[np.isfinite(f)]
        out["n_nonfinite"] = int(f.size - finite.size)
        if finite.size:
            out.update(sum=float(finite.sum()), min=float(finite.min()), max=float(finite.max()))
    elif a.dtype.kind == "M":
        out.update(first=str(a.flat[0]), last=str(a.flat[-1]))
    else:
        out["kind"] = a.dtype.kind
    return out


def to_jsonable(obj: Any, depth: int = 0) -> Any:
    """Structura rezultatului ca JSON: dataclass-uri pe câmpuri, vectorii rezumați (``array_summary``)."""
    if depth > MAX_DEPTH:
        return t("snapshot.to_jsonable.prea_adanc", name__=type(obj).__name__)
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        return float(obj)
    if isinstance(obj, (dt.date, dt.datetime, pd.Timestamp)):
        return obj.isoformat()
    if isinstance(obj, Path):
        return None
    if isinstance(obj, Enum):
        return to_jsonable(obj.value, depth + 1)
    if isinstance(obj, np.ndarray):
        return array_summary(obj)
    if isinstance(obj, pd.Series):
        out = array_summary(obj.to_numpy())
        if len(obj):
            out["index"] = [str(obj.index[0]), str(obj.index[-1])]
        return out
    if isinstance(obj, pd.DataFrame):
        return {"shape": list(obj.shape), **{str(c): array_summary(obj[c].to_numpy()) for c in obj.columns}}
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name), depth + 1) for f in fields(obj) if f.name not in SKIP_FIELDS}
    if isinstance(obj, Mapping):
        return {str(k): to_jsonable(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v, depth + 1) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(str(v) for v in obj)
    if callable(obj):
        return t("snapshot.to_jsonable.functie", obj=getattr(obj, '__name__', type(obj).__name__))
    if hasattr(obj, "__dict__"):
        return {k: to_jsonable(v, depth + 1) for k, v in vars(obj).items() if not k.startswith("_")}
    return repr(obj)


@contextlib.contextmanager
def _data_folder(folder: Path) -> Iterator[Path]:
    """Folderul de date al rulării, fixat necondiționat (valoarea utilizatorului nu contează) și restaurat la ieșire."""
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    # limba aleasă (language.txt al utilizatorului) nu e în folderul gol: fixată pentru cât ține rularea
    values = {"QUANT_RISK_DATA_DIR": str(folder), "QUANT_RISK_LANG": i18n.current()}
    before = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield folder
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def run_one(cache_dir: Path, out: Path, name: str, analyze_args: Sequence[str],
            data_dir: Path | None = None) -> int:
    """Rulează o analiză offline și scrie ``out/name.json`` + ``out/name/`` (raport, prompt, consolă).

    ``data_dir`` = folderul de date al rulării (implicit ``out/empty_data``, gol: fără ``symbols.toml``-ul
    utilizatorului)."""
    import analyze
    from data_manager import DataManager, DataManagerConfig

    run_dir = out / name
    run_dir.mkdir(parents=True, exist_ok=True)
    empty = out / EMPTY_CONFIG
    if not empty.exists():
        empty.write_text(t("snapshot.run_one.configuratie_goala_rular"), encoding="utf-8")
    argv = [str(empty) if a == "{empty}" else a for a in analyze_args]
    argv += ["--out-dir", str(run_dir), "--no-journal", "--no-clipboard"]

    def offline_manager(cache: Any, interval: str = "1d", csv_dir: Any = None) -> DataManager:
        return DataManager(DataManagerConfig(cache_dir=cache_dir, interval=interval, max_age_hours=1e9),
                           [OfflineProvider()])

    captured: dict[str, Any] = {}
    original_run, original_manager = analyze.run, analyze.build_data_manager

    def keep_result(args: argparse.Namespace, out: Any = print) -> Any:
        captured["result"] = original_run(args, out)
        return captured["result"]

    buffer = io.StringIO()
    analyze.build_data_manager = offline_manager  # type: ignore[assignment]
    analyze.run = keep_result  # type: ignore[assignment]
    try:
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer), \
                _data_folder(data_dir or out / EMPTY_DATA):
            code = analyze.main(argv)
    finally:
        analyze.run, analyze.build_data_manager = original_run, original_manager  # type: ignore[assignment]
    (run_dir / "console.txt").write_text(buffer.getvalue(), encoding="utf-8")
    if code != 0 or "result" not in captured:
        print(t("snapshot.run_one.analiza_a_esuat", name=name, code=code, p1=run_dir / 'console.txt'), file=sys.stderr)
        return code or 1
    data = {"_args": list(analyze_args), **to_jsonable(captured["result"])}
    (out / f"{name}.json").write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    print(f"{name}: {out / (name + '.json')}")
    return 0


def run_standard(cache_dir: Path, out: Path, names: Sequence[str], workers: int,
                 data_dir: Path | None = None) -> int:
    """Rulările standard, fiecare într-un proces separat (stare izolată, în paralel)."""
    def one(name: str) -> int:
        cmd = [sys.executable, str(Path(__file__).resolve()), "--cache-dir", str(cache_dir), "--out", str(out),
               "--name", name, *([] if data_dir is None else ["--data-dir", str(data_dir.resolve())]), "--",
               *STANDARD_RUNS[name]]
        done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        sys.stdout.write(done.stdout)
        sys.stderr.write(done.stderr)
        return done.returncode

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        codes = list(pool.map(one, names))
    return max(codes) if codes else 0


def main(argv: Sequence[str] | None = None) -> int:
    from console import ensure_utf8_stdio

    ensure_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    i18n.init_cli_argv(argv)
    extra: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    p = argparse.ArgumentParser(description=t("snapshot.main.analiza_offline_pe"))
    p.add_argument("--cache-dir", required=True, help=t("snapshot.main.directorul_cache_ului"))
    p.add_argument("--out", required=True, help=t("snapshot.main.directorul_de_iesire"))
    p.add_argument("--name", help=t("snapshot.main.numele_rularii_fisierul"))
    p.add_argument("--standard", action="store_true", help=t("snapshot.main.rularile_standard",
                                                             standard_runs=', '.join(STANDARD_RUNS)))
    p.add_argument("--only", default=None, help=t("snapshot.main.cu_standard_doar"))
    p.add_argument("--workers", type=int, default=3, help=t("snapshot.main.cu_standard_rulari"))
    p.add_argument("--data-dir", default=None, help=t("snapshot.main.data_dir", p1=EMPTY_DATA))
    args = p.parse_args(argv)
    cache, out = Path(args.cache_dir), Path(args.out)
    if not cache.is_dir():
        p.error(t("snapshot.main.cache_ul_nu", cache=cache))
    out.mkdir(parents=True, exist_ok=True)
    from run_archive import ENV_VAR
    os.environ.setdefault(ENV_VAR, str(out / "runs"))  # istoricul rulărilor lângă instantanee, nu în out/runs
    if args.data_dir is not None and not Path(args.data_dir).is_dir():
        p.error(t("snapshot.main.data_dir_missing", path=args.data_dir))
    if args.standard:
        names = [n.strip() for n in args.only.split(",")] if args.only else list(STANDARD_RUNS)
        unknown = [n for n in names if n not in STANDARD_RUNS]
        if unknown:
            p.error(t("snapshot.main.rulari_standard_necunosc", unknown=unknown))
        return run_standard(cache, out, names, args.workers, None if args.data_dir is None else Path(args.data_dir))
    if not args.name or not extra:
        p.error(t("snapshot.main.da_name_si"))
    return run_one(cache, out, args.name, extra, None if args.data_dir is None else Path(args.data_dir))


if __name__ == "__main__":
    sys.exit(main())
