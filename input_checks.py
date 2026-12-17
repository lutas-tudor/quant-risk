"""input_checks.py — verificarea intrărilor înainte de analiză, cu mesaje clare (misiunea 7, 2.2).

Misiunea 17 (A13-40): numele vechi, ``validation.py``, se suprapunea cu folderul ``validation/`` (validarea predictivă,
fără ``__init__.py``): un ``__init__.py`` adăugat acolo ar fi stricat importurile. Cheile din catalog păstrează
prefixul ``validation.`` (sunt doar identificatori).

Programul analizează doar poziții LONG (cumpărare): stopul sub intrare, ținta peste intrare (și peste stop).
Fiecare funcție întoarce lista problemelor (goală = în regulă); niciuna nu ghicește o corectură.
"""

from __future__ import annotations

import math
from typing import Iterable
from i18n import num, t


def _num(x: float | None) -> str:
    # misiunea 29: 6 cifre semnificative — cu 4, 183,68 apărea „183,7” (prețul din formular avea două zecimale) și
    # 24000 „2,4e+04”
    return num(x, ",.6g") if x is not None else "—"


def check_levels(entry: float | None, target: float | None, stop: float | None,
                 price: float | None = None) -> list[str]:
    """Intrare / țintă / stop pentru o poziție long. ``price`` (opțional) = prețul curent, folosit când lipsește
    intrarea."""
    out = []
    for name, v in ((t("validation.check_levels.entry_name"), entry), (t("validation.check_levels.tinta"), target),
                    (t("validation.check_levels.stop_name"), stop)):
        if v is not None and not (math.isfinite(v) and v > 0):
            out.append(t("validation.check_levels.trebuie_sa_fie", name=name, v=_num(v)))
    if out:
        return out
    ref, ref_name = ((entry, t("validation.check_levels.entry_ref")) if entry is not None
                     else (price, t("validation.check_levels.pretul_curent")))
    if stop is not None and ref is not None and stop >= ref:
        out.append(t("validation.check_levels.stopul_trebuie_sa", stop=_num(stop), ref_name=ref_name, ref=_num(ref)))
    if target is not None and ref is not None and target <= ref:
        out.append(t("validation.check_levels.tinta_trebuie_sa", target=_num(target), ref_name=ref_name,
                     ref=_num(ref)))
    if target is not None and stop is not None and target <= stop:
        out.append(t("validation.check_levels.tinta_trebuie_sa_2", target=_num(target), stop=_num(stop)))
    return out


def check_capital(capital: float | None) -> list[str]:
    """``None`` = contul exemplu (acceptat); zero sau negativ = eroare."""
    if capital is None:
        return []
    if not math.isfinite(capital) or capital <= 0:
        from instrument import NOMINAL_CAPITAL  # local: fără import circular la încărcare

        return [t("validation.check_capital.capitalul_trebuie_sa", capital=_num(capital), nominal=NOMINAL_CAPITAL)]
    return []


#: Misiunea 41 (F6): peste acest capital (în moneda contului), un avertisment NEBLOCANT — 1e12 tastat din greșeală se
#: salva și se folosea fără niciun semnal. 10.000.000 = de 1.000 de ori contul exemplu, mult peste un cont de retail
#: obișnuit; o valoare mai mare la un cont personal e aproape sigur zerouri în plus. Definit doar aici (Setări, nota
#: capitalului, linia de comandă, raportul).
CAPITAL_WARN_ABOVE = 10_000_000.0


def capital_warning(capital: float | None, cur: object = "EUR", wrap=float) -> str | None:  # type: ignore[no-untyped-def]
    """Avertismentul „capital foarte mare” (STRICT peste :data:`CAPITAL_WARN_ABOVE`), altfel ``None``. Zero, negativ și
    nefinit nu primesc avertismentul: sunt erorile lui :func:`check_capital`. ``cur`` / ``wrap`` = moneda și
    conversia sumelor în raport (``display_currency.CUR`` / ``money``, misiunea 27); implicit EUR, fără conversie."""
    if capital is None or not math.isfinite(capital) or capital <= CAPITAL_WARN_ABOVE:
        return None
    return t("validation.capital_warning", capital=wrap(capital), limit=wrap(CAPITAL_WARN_ABOVE), cur=cur)


def check_percent(value: float | None, label: str) -> list[str]:
    """Un procent introdus ca număr între 0 și 100 (ex. 2 = 2%)."""
    if value is None:
        return []
    if not math.isfinite(value) or value < 0 or value > 100:
        return [t("validation.check_percent.un_procent_intre", label=label, value=_num(value))]
    return []


def check_fraction(value: float | None, label: str, upper: float = 1.0) -> list[str]:
    """O fracție (0.02 = 2%), între 0 și ``upper``."""
    if value is None:
        return []
    if not math.isfinite(value) or value < 0 or value > upper:
        return [t("validation.check_fraction.o_fractie_intre", label=label, upper=upper, value=_num(value))]
    return []


def problems(*groups: Iterable[str]) -> list[str]:
    return [p for g in groups for p in g]


__all__ = ["CAPITAL_WARN_ABOVE", "capital_warning", "check_capital", "check_fraction", "check_levels", "check_percent", "problems"]
