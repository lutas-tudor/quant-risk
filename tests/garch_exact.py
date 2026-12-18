"""Când se verifică bit cu bit valorile „de aur” ale GARCH (misiunile 23 și 49).

Estimarea GJR-GARCH-t pe seriile i.i.d. ale testelor e prost condiționată (α și β aproape 0, ν mare, verosimilitatea
aproape plată): o diferență de 1 ULP în exp / log (altă bibliotecă C, alt procesor) mută punctul în care se oprește
optimizarea, deci parametrii și cifrele GARCH. M23 a văzut asta pe Linux; M49 pe un runner GitHub Windows cu alt procesor.
GBM și bootstrap nu depind de estimare și se verifică exact pe orice calculator.

``QUANT_RISK_EXACT_GARCH=0`` le oprește (alt procesor, local), ``=1`` le pornește oriunde (de exemplu în CI, la cerere).
"""
from __future__ import annotations

import os
import sys
from collections.abc import Mapping

ENV = "QUANT_RISK_EXACT_GARCH"
#: variabilele puse de serviciile de CI (GitHub Actions le pune pe amândouă: ``GITHUB_ACTIONS=true``, ``CI=true``)
CI_VARS = ("GITHUB_ACTIONS", "CI")
_OFF = ("", "0", "false", "no")


def in_ci(environ: Mapping[str, str]) -> bool:
    return any(environ.get(name, "").strip().lower() not in _OFF for name in CI_VARS)


def exact_garch(environ: Mapping[str, str] | None = None, platform: str | None = None) -> bool:
    """True = valorile „de aur” ale GARCH se verifică exact (toleranța 1e-12)."""
    env = os.environ if environ is None else environ
    forced = env.get(ENV, "").strip()
    if forced == "1":
        return True
    if forced == "0":
        return False
    return (sys.platform if platform is None else platform) == "win32" and not in_ci(env)


# exactitatea GARCH e un contract al calculatorului autorului (unde au fost produse valorile), nu al oricărui Windows
EXACT_GARCH = exact_garch()

#: motivul afișat de pytest când un caz GARCH exact e sărit
SKIP_REASON = ("valorile „de aur” ale GARCH se verifică exact doar pe calculatorul autorului "
               "(QUANT_RISK_EXACT_GARCH=1 le pornește)")
