"""target_first_note.py — ce înseamnă P(țintă înainte de stop) (misiunea 14, constatarea A13-01 din audit).

Cu deriva zero (implicită), probabilitatea e în esență un reper geometric: depinde aproape numai de unde sunt ținta și
stopul față de prețul de start, ≈ (S0 − stop) / (țintă − stop). Validarea predictivă (misiunea 9, testul final evaluat
o singură dată) n-a găsit că ea separă setup-urile care ating ținta de cele care ating stopul (AUC ≈ 0,5).

Un singur loc pentru textele care spun asta: cardul din cifrele-cheie, „Pe scurt”, faptele din prompt și paragraful
din „Despre și limite” (cel propus în ``validation/out/VALIDARE.md``). Cifrele = constantele de mai jos, copiate din
``validation/out/test/metrics.json`` (rândul principal la 120 de zile); testul le compară cu fișierul.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from i18n import date as fmt_date
from i18n import num, pct, t

#: Fișierul cu cifrele testului final (misiunea 9).
SOURCE = "validation/out/test/metrics.json"
N_EVENTS = 7635  # setup-uri mecanice în testul final
N_INSTRUMENTS = 103
TEST_FROM = dt.date(2022, 11, 1)  # intrările testului final
#: Rândul principal la 120 de zile (deriva zero): setup-uri complete, frecvența reală, media prezisă, AUC.
H120_N = 7156
H120_OBSERVED = 0.4073504751257686
H120_PREDICTED = 0.33238098565306506
H120_AUC = 0.4871318255225575


def drift_mode_of(sim: Any) -> str:
    """Deriva simulării (``zero`` dacă lipsește configurația, ca în dublurile din teste)."""
    return getattr(getattr(sim, "config", None), "drift_mode", "zero")


def card_tag(drift_mode: str) -> str:
    """Sufixul etichetei cardului: „reper geometric (derivă zero)” doar cu deriva zero."""
    return t("target_first_note.card_tag") if drift_mode == "zero" else ""


def card_tag_short(drift_mode: str) -> str:
    """„reper geometric” — eticheta scurtă a metricii din pagina „Analiză” (misiunea 15; ``st.metric`` taie eticheta
    lungă); eticheta întreagă și fraza stau în tooltip."""
    return t("target_first_note.card_tag_short") if drift_mode == "zero" else ""


def card_note(drift_mode: str) -> str:
    """Fraza cardului: la derivă zero geometria nivelurilor + testul istoric; altfel doar testul istoric."""
    return t("target_first_note.card_note" if drift_mode == "zero" else "target_first_note.card_note_drift")


def plain_sentence(drift_mode: str, n: str, horizon: str, price: bool = False) -> str:
    """Propoziția din „Pe scurt” (fără cuvinte-verdict): frecvența țintei înainte de stop (``n`` din 100 pe
    ``horizon``) și ce înseamnă — la derivă zero un reper geometric; testul istoric n-a deosebit setup-urile (misiunea
    17: o singură propoziție, înainte două). ``price`` (misiunea 40, E1): închiderea forțată vine înaintea stopului, deci
    cifra e a prețului, nu a poziției."""
    key = "target_first_note.plain" if drift_mode == "zero" else "target_first_note.plain_drift"
    return t(key + ("_price" if price else ""), n=n, horizon=horizon)


def params() -> dict[str, str]:
    """Cifrele testului, în formatul limbii curente (aceleași în fapte, „Despre și limite”, README)."""
    return {"n_events": num(N_EVENTS, ","), "n_instruments": str(N_INSTRUMENTS), "test_from": fmt_date(TEST_FROM),
            "n120": num(H120_N, ","), "observed": pct(H120_OBSERVED), "predicted": pct(H120_PREDICTED),
            "auc": num(H120_AUC, ".2f")}


def facts_line() -> str:
    """Rândul din „FAPTE PE CARE NU AI VOIE SĂ LE GHICEȘTI” (prompt): limitele validării."""
    return t("target_first_note.facts", **params())


def about_lines() -> tuple[str, ...]:
    """„Despre și limite”: reperul geometric, apoi paragraful propus în VALIDARE.md (aplicat în misiunea 14)."""
    return t("target_first_note.about_geometric"), t("target_first_note.about_test", **params())


__all__ = ["H120_AUC", "H120_N", "H120_OBSERVED", "H120_PREDICTED", "N_EVENTS", "N_INSTRUMENTS", "SOURCE", "TEST_FROM",
           "about_lines", "card_note", "card_tag", "card_tag_short", "drift_mode_of", "facts_line", "params",
           "plain_sentence"]
