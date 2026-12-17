"""prune_runs.py — arhiva rulărilor peste limită (misiunea 17, A13-49).

Fiecare analiză își copiază raportul și promptul în arhivă (``run_archive``: ``out/runs`` sau, din pachet,
``data\runs``). Implicit arată doar ce ar șterge (cele mai vechi rulări peste limită); cu ``--apply`` le șterge și le
scoate din ``index.csv``. Limita: ``--keep``, altfel ``QUANT_RISK_RUNS_KEEP``, altfel ``run_archive.DEFAULT_KEEP``.

    python tools/prune_runs.py                 # arată
    python tools/prune_runs.py --keep 100 --apply
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import datahome  # noqa: E402 - după calea spre program
import i18n  # noqa: E402
import run_archive  # noqa: E402
from console import ensure_utf8_stdio  # noqa: E402
from i18n import t  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()
    datahome.init_cli()  # din pachet: arhiva aplicației (data\runs)
    i18n.init_cli_argv(argv)
    p = argparse.ArgumentParser(description=t("prune_runs.description"))
    p.add_argument("--keep", type=int, default=None, help=t("prune_runs.keep", keep=run_archive.DEFAULT_KEEP))
    p.add_argument("--apply", action="store_true", help=t("prune_runs.apply"))
    p.add_argument("--runs-dir", default=None, help=t("prune_runs.runs_dir"))
    i18n.add_lang_arg(p)
    args = p.parse_args(argv)
    status = run_archive.archive_status(args.runs_dir, args.keep)
    print(t("prune_runs.status", directory=status.directory, count=status.count, size=status.size_mb,
            keep=status.keep))
    victims = run_archive.prune_runs(args.runs_dir, args.keep, confirm=args.apply)
    if not victims:
        print(t("prune_runs.nothing"))
    elif args.apply:
        print(t("prune_runs.done", n=len(victims)))
    else:
        print(t("prune_runs.would", n=len(victims), first=victims[0].name, last=victims[-1].name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
