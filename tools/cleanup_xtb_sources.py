"""tools/cleanup_xtb_sources.py — curăță documentele sursă ale unui profil de broker (misiunea 12.4).

În ``<profil>/source/`` rămân doar documentele curente din ``index.json``; copiile identice (aceeași sumă SHA-256, ex.
același PDF salvat o dată de mână și o dată de asistent) și versiunile vechi ale aceluiași document se MUTĂ în
``source/arhiva/`` (cu ``arhiva/index.json``: fișierul, motivul, suma, data mutării). Nimic nu se șterge. O versiune
MAI NOUĂ decât documentul curent sau un PDF nerecunoscut rămân pe loc și sunt doar semnalate.

Rulare: ``python tools/cleanup_xtb_sources.py`` (implicit ``--dry-run``: doar arată ce ar muta) și
``python tools/cleanup_xtb_sources.py --apply`` (mută). ``--profile-dir`` = alt profil (implicit ``brokers/xtb``,
sau ``<QUANT_RISK_HOME>/brokers/xtb`` în pachet).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import datahome  # noqa: E402 - după calea spre program
import i18n  # noqa: E402
from i18n import t  # noqa: E402


def default_profile_dir() -> Path:
    """``QUANT_RISK_BROKERS_DIR`` / ``QUANT_RISK_HOME`` (ca aplicația), altfel ``brokers/`` din folderul programului."""
    import datahome

    datahome.apply_env(create=False)
    brokers = os.environ.get("QUANT_RISK_BROKERS_DIR")
    return Path(brokers) / "xtb" if brokers else ROOT / "brokers" / "xtb"


def reason_text(move) -> str:
    return t(f"cleanup.reason.{move.reason}", same_as=move.same_as or "—")


def main(argv: Sequence[str] | None = None) -> int:
    from console import ensure_utf8_stdio

    import wizard

    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    i18n.init_cli_argv(argv)
    p = argparse.ArgumentParser(description=t("cleanup.description"))
    i18n.add_lang_arg(p)
    p.add_argument("--profile-dir", type=Path, default=None, help=t("cleanup.profile_help"))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True)
    mode.add_argument("--apply", action="store_true", help=t("cleanup.apply_help"))
    args = p.parse_args(argv)
    profile = args.profile_dir or default_profile_dir()
    source = profile / wizard.SOURCE_DIR
    if not source.is_dir():
        print(t("cleanup.no_source", source=source))
        return 1
    moves = wizard.plan_source_cleanup(profile)
    if not any(m.move for m in moves):
        print(t("cleanup.nothing", source=source))
    for m in moves:
        if not m.move:
            print(t("cleanup.left", file=m.file, reason=reason_text(m)))
    if args.apply:
        targets = wizard.apply_source_cleanup(profile, moves)
        for m, target in zip([m for m in moves if m.move], targets):
            print(t("cleanup.moved", file=m.file, target=target.name, reason=reason_text(m)))
    else:
        for m in moves:
            if m.move:
                print(t("cleanup.would_move", file=m.file, reason=reason_text(m)))
        if any(m.move for m in moves):
            print(t("cleanup.dry_run_hint", profile=profile))
    return 0


if __name__ == "__main__":
    sys.exit(main())
