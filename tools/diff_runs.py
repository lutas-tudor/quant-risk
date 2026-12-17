"""tools/diff_runs.py — compară două seturi de rulări ``tools/snapshot_run.py`` și listează FIECARE diferență.

Utilizare::

    python tools/diff_runs.py out/baseline_m2 out/run_e1                 # cifrele (exact)
    python tools/diff_runs.py out/baseline_m2 out/run_e1 --text          # + diferențele de text (prompt, consolă)
    python tools/diff_runs.py A B --tol 1e-12 --only SAP.DE

Pentru fiecare ``NUME.json`` din cele două directoare: cheile doar în A, doar în B și valorile diferite (exact sau cu
``--tol`` relativ). Cu ``--text``, și liniile diferite din prompt (fără linia „Generat la”) și din consolă (fără căile
fișierelor). Codul de ieșire: 0 = nicio diferență de cifre, 1 = există diferențe, 2 = eroare.
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import i18n  # noqa: E402 - după calea spre program
from i18n import t  # noqa: E402

#: Liniile care diferă la fiecare rulare (ora generării, căile fișierelor), în ambele limbi ale rapoartelor.
VOLATILE_LINE = re.compile(r"^(Generat la:|Raport:|Prompt salvat în:|Promptul e în clipboard"  # i18n: date
                           r"|Generated on:|Report:|Prompt saved to:|The prompt is in the clipboard)")


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    """``{cale: valoare}`` pentru toate frunzele (dicționare pe chei, liste pe poziții)."""
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        if not obj:
            out[prefix or "/"] = {}
        for k in sorted(obj):
            out.update(flatten(obj[k], f"{prefix}/{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        if not obj:
            out[prefix or "/"] = []
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix or "/"] = obj
    return out


def same(a: Any, b: Any, tol: float = 0.0) -> bool:
    """Egalitate exactă; cu ``tol`` > 0, toleranță relativă pentru numere (NaN = NaN)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
            return True
        if a == b:
            return True
        return tol > 0 and abs(a - b) <= tol * max(abs(a), abs(b))
    return a == b


@dataclass
class FileDiff:
    name: str
    only_a: list[str] = field(default_factory=list)
    only_b: list[str] = field(default_factory=list)
    changed: list[tuple[str, Any, Any]] = field(default_factory=list)
    missing: str = ""

    @property
    def count(self) -> int:
        return len(self.only_a) + len(self.only_b) + len(self.changed) + (1 if self.missing else 0)


def compare_json(a: Any, b: Any, name: str, tol: float = 0.0) -> FileDiff:
    fa, fb = flatten(a), flatten(b)
    diff = FileDiff(name)
    diff.only_a = sorted(set(fa) - set(fb))
    diff.only_b = sorted(set(fb) - set(fa))
    diff.changed = [(k, fa[k], fb[k]) for k in sorted(set(fa) & set(fb)) if not same(fa[k], fb[k], tol)]
    return diff


def text_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if not VOLATILE_LINE.match(ln.strip())]


def text_diff(a: Path, b: Path) -> list[str]:
    """Liniile eliminate (``-``) și adăugate (``+``) între două texte, fără liniile volatile."""
    return [ln for ln in difflib.unified_diff(text_lines(a), text_lines(b), lineterm="", n=0)
            if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]


def prompt_file(run_dir: Path) -> Path | None:
    found = sorted(run_dir.glob("*_prompt.txt"))
    return found[-1] if found else None


def compare_files(a: Path, b: Path, tol: float = 0.0) -> FileDiff:
    """Două rulări cu nume diferite (ex. ``SAP.DE.json`` și ``SAP.DE_toml.json``)."""
    return compare_json(json.loads(a.read_text(encoding="utf-8")), json.loads(b.read_text(encoding="utf-8")),
                        f"{a.stem} → {b.stem}", tol)


def compare_dirs(a: Path, b: Path, tol: float = 0.0, only: Sequence[str] | None = None) -> list[FileDiff]:
    names = sorted({p.stem for p in a.glob("*.json")} | {p.stem for p in b.glob("*.json")})
    if only:
        names = [n for n in names if n in only]
    out = []
    for name in names:
        pa, pb = a / f"{name}.json", b / f"{name}.json"
        if not pa.is_file() or not pb.is_file():
            out.append(FileDiff(name, missing=t("diff_runs.compare_dirs.lipseste_in",
                                                p1='A' if not pa.is_file() else 'B')))
            continue
        out.append(compare_json(json.loads(pa.read_text(encoding="utf-8")),
                                json.loads(pb.read_text(encoding="utf-8")), name, tol))
    return out


def _short(value: Any, width: int = 70) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else repr(value)
    return text if len(text) <= width else text[:width - 1] + "…"


def main(argv: Sequence[str] | None = None) -> int:
    from console import ensure_utf8_stdio

    ensure_utf8_stdio()
    i18n.init_cli_argv(argv)
    p = argparse.ArgumentParser(description=t("diff_runs.main.compara_doua_seturi"))
    p.add_argument("a", help=t("diff_runs.main.directorul_de_referinta"))
    p.add_argument("b", help=t("diff_runs.main.directorul_nou_sau"))
    p.add_argument("--tol", type=float, default=0.0, help=t("diff_runs.main.toleranta_relativa_pentr"))
    p.add_argument("--only", default=None, help=t("diff_runs.main.doar_aceste_rulari"))
    p.add_argument("--text", action="store_true", help=t("diff_runs.main.si_diferentele_de"))
    p.add_argument("--max", type=int, default=200, help=t("diff_runs.main.cate_diferente_se"))
    args = p.parse_args(argv)
    a, b = Path(args.a), Path(args.b)
    pair = a.is_file() and b.is_file()
    for d in (a, b):
        if not (d.is_dir() or (pair and d.suffix == ".json")):
            print(t("diff_runs.main.eroare_nu_exista", d=d), file=sys.stderr)
            return 2
    only = [x.strip() for x in args.only.split(",")] if args.only else None
    total = 0
    diffs = [compare_files(a, b, args.tol)] if pair else compare_dirs(a, b, args.tol, only)
    for d in diffs:
        run_a, run_b = (a.with_suffix(""), b.with_suffix("")) if pair else (a / d.name, b / d.name)
        total += d.count
        print(f"== {d.name}: {'identic' if not d.count else t('diff_runs.main.diferente', count=d.count)}")
        if d.missing:
            print(f"   {d.missing}")
        shown = 0
        for k in d.only_a:
            if shown < args.max:
                print(t("diff_runs.main.doar_in_a", k=k))
            shown += 1
        for k in d.only_b:
            if shown < args.max:
                print(t("diff_runs.main.doar_in_b", k=k))
            shown += 1
        for k, va, vb in d.changed:
            if shown < args.max:
                print(f"   {k}: {_short(va)} → {_short(vb)}")
            shown += 1
        if shown > args.max:
            print(t("diff_runs.main.inca_diferente_mareste", p1=shown - args.max))
        if args.text:
            for label, fa, fb in (("prompt", prompt_file(run_a), prompt_file(run_b)),
                                  (t("diff_runs.main.consola"), run_a / "console.txt", run_b / "console.txt")):
                if fa is None or fb is None:
                    continue
                lines = text_diff(fa, fb)
                print(t("diff_runs.main.text", label=label,
                        p1='identic' if not lines else t("diff_runs.main.linii_diferite", lines=len(lines))))
                for ln in lines[:args.max]:
                    print(f"      {ln}")
    print(t("diff_runs.main.total_diferente_de", total=total))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
