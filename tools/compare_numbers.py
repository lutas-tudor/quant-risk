"""tools/compare_numbers.py — cifrele a două seturi de rulări ``snapshot_run``, indiferent de formatul lor în text.

Misiunea 8 a schimbat doar afișarea (română: ``1.234,56`` și ``15.10.2026``; identificatori în locul cuvintelor
românești în cheile interne). Scriptul arată că NICIO cifră nu s-a schimbat: valorile numerice ale JSON-ului trebuie
să fie identice, iar în fiecare text numerele (după ce formatul fiecărei părți e citit corect) trebuie să fie aceleași,
în aceeași ordine. Diferențele de formulare (fără cifre) sunt doar numărate și listate separat.

Rulare: ``python tools/compare_numbers.py out/m74 out/m8_ro [--old-format en] [--new-format ro]``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import i18n  # noqa: E402 - după calea spre program

#: Identificatorii care au înlocuit cuvinte românești în cheile / valorile interne (misiunea 8): date (cheile vechi).
# i18n: date
RENAMED = {
    "eșantionat": "sampled", "istoric": "history", "pod brownian": "bridge",
    "înșală": "misleads", "blochează decizia": "blocks", "informativ": "info",
}
DATE_RO = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b")
MONTH_RO = re.compile(r"\b(\d{2})\.(\d{4})\b")
DATETIME_RO = re.compile(r"\b(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})\b")
NUMBER = re.compile(r"-?\d(?:[\d.,  ]*\d)?")


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = RENAMED.get(k, k)
            out.update(flatten(v, f"{prefix}/{key}" if prefix else str(key)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix or "/"] = RENAMED.get(obj, obj) if isinstance(obj, str) else obj
    return out


def canonical(token: str, fmt: str) -> str | None:
    """Numărul scris în formatul ``fmt`` (``ro`` = 1.234,56; ``en`` = 1,234.56) → forma canonică (``1234.56``)."""
    t = token.replace(" ", "").replace(" ", "")
    neg = t.startswith("-")
    t = t.lstrip("-")
    thousands, decimal = (".", ",") if fmt == "ro" else (",", ".")
    if thousands in t and decimal in t:
        t = t.replace(thousands, "").replace(decimal, ".")
    elif thousands in t:
        groups = t.split(thousands)
        if groups[0] != "0" and all(len(g) == 3 for g in groups[1:]) and 1 <= len(groups[0]) <= 3:
            t = t.replace(thousands, "")
        elif len(groups) == 2:
            t = t.replace(thousands, ".")  # un text scris direct (ex. „0.003” într-un șablon)
        else:
            return None
    elif decimal in t:
        if t.count(decimal) > 1:
            return None
        t = t.replace(decimal, ".")
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return str(-d if neg else d)


def numbers(text: str, fmt: str) -> list[str]:
    text = DATE_RO.sub(r"\3-\2-\1", text)  # datele zz.ll.aaaa apăreau și înainte: în ambele părți
    if fmt == "ro":
        text = MONTH_RO.sub(r"\2-\1", text)
    text = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", r"\1 \2 \3", text)  # datele: trei numere, în ambele formate
    text = re.sub(r"\b(\d{4})-(\d{2})\b", r"\1 \2", text)
    out = []
    for m in NUMBER.finditer(text):
        c = canonical(m.group(0), fmt)
        out.append(c if c is not None else m.group(0))
    return out


def skeleton(text: str) -> str:
    return NUMBER.sub("#", text)


def same_number(a: str, b: str) -> bool:
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return a == b


def compare(old: dict[str, Any], new: dict[str, Any], old_fmt: str, new_fmt: str) -> dict[str, list[str]]:
    a, b = flatten(old), flatten(new)
    out: dict[str, list[str]] = {"numeric": [], "text_numbers": [], "wording": [], "only_old": [], "only_new": []}
    for k in sorted(set(a) | set(b)):
        if k not in b:
            out["only_old"].append(k)
            continue
        if k not in a:
            out["only_new"].append(k)
            continue
        x, y = a[k], b[k]
        if isinstance(x, str) and isinstance(y, str):
            nx, ny = numbers(x, old_fmt), numbers(y, new_fmt)
            if len(nx) != len(ny) or not all(same_number(p, q) for p, q in zip(nx, ny)):
                out["text_numbers"].append(f"{k}: {x[:120]!r} → {y[:120]!r}")
            elif skeleton(x) != skeleton(y):
                out["wording"].append(f"{k}: {x[:100]!r} → {y[:100]!r}")
        elif x != y and not (isinstance(x, float) and isinstance(y, float) and x != x and y != y):
            out["numeric"].append(f"{k}: {x!r} → {y!r}")
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--old-format", default="en", choices=("en", "ro"))
    p.add_argument("--new-format", default="ro", choices=("en", "ro"))
    p.add_argument("--show", type=int, default=10)
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    bad = 0
    for path in sorted(Path(args.old).glob("*.json")):
        other = Path(args.new) / path.name
        if not other.is_file():
            continue
        res = compare(json.loads(path.read_text(encoding="utf-8")), json.loads(other.read_text(encoding="utf-8")),
                      args.old_format, args.new_format)
        bad += len(res["numeric"]) + len(res["text_numbers"])
        print(i18n.t("compare_numbers.summary", name=path.stem, numeric=len(res["numeric"]),
                     text=len(res["text_numbers"]), wording=len(res["wording"]), old=len(res["only_old"]),
                     new=len(res["only_new"])))
        for kind in ("numeric", "text_numbers", "only_old"):
            for line in res[kind][:args.show]:
                print(f"   [{kind}] {line}")
    print(i18n.t("compare_numbers.total", n=bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
