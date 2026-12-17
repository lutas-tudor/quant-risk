"""levels_text.py — într-un singur loc, textul despre CUM se verifică ținta și stopul (pe închideri sau intraday).

Orice frază generată care descrie metoda (raport HTML, prompt, consolă, aplicație, scanare) vine de aici și primește
metoda EFECTIVĂ:

* pentru simulare: ``SimulationReport.config.levels_mode``;
* pentru rejucarea istorică: ``ReplayResult.levels_mode`` (poate reveni la ``close`` când datele nu au High/Low reale).

Pe închideri (``close``): un nivel e atins dacă o închidere e dincolo de el; ieșirea e la acea închidere, deci un gap
peste stop se plătește integral. Intraday (``intraday``): în simulare, la închideri și între ele — cu corecția de barieră a
podului brownian (cu σ-ul fiecărui pas al modelului) și ieșirea exact la nivel, sau, la bootstrap-ul cu excursii eșantionate,
pe Open / High / Low ale zilei eșantionate, cu ieșirea la nivel ori la Open dacă ziua deschide dincolo de el (gap); în istoric,
pe High/Low reale (ajustate), cu ieșirea la nivel sau la Open dacă bara deschide dincolo de el; stopul și ținta atinse în
aceeași bară/pas, în ordine necunoscută → stop; execuția reală, cu alunecare, poate fi mai rea. Frazele de lângă cifre
primesc simularea (``sim``) și spun ce a făcut fiecare model RULAT (misiunea 39, E3).
"""

from __future__ import annotations

from typing import Any, Iterable

from simulation import LEVELS_MODES
from i18n import concat, join, lazy_texts, t
import simulation


def _check(mode: str) -> str:
    if mode not in LEVELS_MODES:
        raise ValueError(t("levels_text._check.metoda_necunoscuta_pentru_tinta_stopul", mode=mode,
                           levels_modes=', '.join(LEVELS_MODES)))
    return mode


def label(mode: str) -> str:
    """Eticheta completă (antetul raportului / promptului / consolei)."""
    return simulation.LEVELS_MODE_LABELS[_check(mode)]


def short(mode: str) -> str:
    """„pe închideri” / „intraday”."""
    return t("levels_text.short.pe_inchideri") if _check(mode) == "close" else "intraday"


def qualifier(mode: str) -> str:
    """Paranteza de după o probabilitate de atingere: „(pe închideri)” / „(intraday)”."""
    return f"({short(mode)})"


def bridge_names(sim: Any) -> str:
    """Modelele rulate care folosesc podul brownian („GBM și GARCH”)."""
    return join(t("level_modes.closeout_mode_lines.si"),
                [{"gbm": "GBM", "garch": "GARCH"}.get(m, m) for m in sim.models if m != "bootstrap"])


def _by_models(prefix: str, bridge: str, sim: Any) -> str:
    kind = touch_kind(sim)
    if kind == "bridge":
        return t(bridge)
    return t(f"{prefix}_both", models=bridge_names(sim)) if kind == "both" else t(f"{prefix}_sampled")


def simulation_note(mode: str, sim: Any = None) -> str:
    """Fraza de lângă tabelul simulărilor."""
    if _check(mode) == "close":
        return t("levels_text.simulation_note.tinta_stopul_se_masoara_pe")
    return _by_models("levels_text.simulation_note.intraday",
                      "levels_text.simulation_note.tinta_stopul_se_verifica_intraday", sim)


def simulation_exit(mode: str, sim: Any = None) -> str:
    """Cum e prețuită ieșirea la țintă/stop în simulare."""
    if _check(mode) == "close":
        return t("levels_text.simulation_exit.iesire_la_prima_inchidere_dincolo")
    return _by_models("levels_text.simulation_exit.intraday", "levels_text.simulation_exit.iesire_exact_la_nivel_cand", sim)


def stop_exit_short(mode: str, sim: Any = None) -> str:
    """Prețul ieșirii la stop, pe scurt („Baza calculului”); detaliile sunt la tabelul net și la rejucare."""
    if _check(mode) == "close":
        return t("levels_text.stop_exit_short.in_simulare_si_in_rejucarea")
    return _by_models("levels_text.stop_exit_short.intraday", "levels_text.stop_exit_short.in_simulare_exact_la_stop", sim)


#: Constantele de text, în limba curentă la fiecare citire (``levels_text.STOP_IN_THE_DIP``; vezi ``i18n.lazy_texts``).
#: STOP_IN_THE_DIP = secvența „V” (misiunea 5, 6.4): stopul atins în groapă se execută, iar revenirea de după e
#: pierdută — corect.
__getattr__ = lazy_texts(__name__, {"STOP_IN_THE_DIP": "levels_text.stop_in_the_dip"})


def net_table_note(mode: str, sim: Any = None) -> str:
    """Introducerea tabelului cu rezultatele nete."""
    return t("levels_text.net_table_note.altfel_iesire_la_orizont", mode=simulation_exit(mode, sim))


def replay_exit(mode: str) -> str:
    """Cum se iese din pozițiile rejucate pe istoric."""
    if _check(mode) == "close":
        return t("levels_text.replay_exit.iesire_la_prima_inchidere_dincolo")
    return t("levels_text.replay_exit.iesire_cand_high_low_ul")


def limitation(mode: str) -> str:
    """Limitarea metodei (lista „Limitările modelului” din prompt)."""
    if _check(mode) == "close":
        return t("levels_text.limitation.iesirile_la_tinta_stop_se")
    return t("levels_text.limitation.tinta_stopul_se_verifica_intraday")


def touch_kind(sim: Any = None) -> str:
    """Cum verifică nivelurile, intraday, modelele RULATE: „bridge” (toate cu podul brownian: ieșire exact la nivel),
    „sampled” (doar bootstrap-ul, pe Open / High / Low eșantionate: și ieșiri la Open) sau „both”; fără ``sim``: „bridge”."""
    models = getattr(sim, "models", None) or {}
    boot = models.get("bootstrap")
    if boot is None or (getattr(boot, "details", None) or {}).get("excursion") != 1.0:
        return "bridge"
    return "both" if len(models) > 1 else "sampled"


def methodology(mode: str, execution: Any = None) -> str:
    """Punctul despre metodă din „Metodologie și limite” (raport); ``execution`` = excepția pragului de închidere forțată egal
    cu levierul (misiunea 39, E1)."""
    if _check(mode) == "close":
        return t("levels_text.methodology.tinta_stop_se_verifica_doar")
    text = t("levels_text.methodology.tinta_stop_se_verifica_intraday")
    from instrument import at_leverage, closeout_kind  # local: ``instrument`` nu depinde de texte

    if execution is None or closeout_kind(execution.plan) is None:
        return text
    key = "prag_la_levier" if at_leverage(execution.plan) else "prag_la_intrare"  # misiunea 40 (E2)
    return concat(text, " ", t(f"levels_text.methodology.{key}"))


def threshold_scope(mode: str) -> str:
    """Ce rămâne în afara pragului de echilibru (din P&L-ul mediu al ieșirilor simulate la țintă / stop)."""
    if _check(mode) == "close":
        return t("levels_text.threshold_scope.expirarile_si_gap_urile_peste")
    return t("levels_text.threshold_scope.expirarile_intra_doar_in_valoarea")


def scan_note(mode: str, models: Iterable[str] = ()) -> str:
    """Nota de sub tabelul scanării; ``models`` = modelele cerute (bootstrap-ul poate folosi High/Low, pe simbol)."""
    if _check(mode) == "close":
        return t("levels_text.scan_note.verificate_doar_pe_inchideri_nu")
    if "bootstrap" in models:
        return t("levels_text.scan_note.intraday_bootstrap")
    return t("levels_text.scan_note.verificate_intraday_la_inchideri_si")


def scan_exit(mode: str, models: Iterable[str] = ()) -> str:
    """Ieșirea în nota „după costuri” a scanării."""
    if _check(mode) == "intraday" and "bootstrap" in models:
        return t("levels_text.net_table_note.altfel_iesire_la_orizont", mode=t("levels_text.scan_exit.intraday_bootstrap"))
    return net_table_note(mode)


def probability_help(mode: str) -> str:
    """Textul de ajutor al metricii P(țintă înainte de stop) din aplicație."""
    if _check(mode) == "close":
        return t("levels_text.probability_help.pe_inchideri_pana_la_orizont")
    return t("levels_text.probability_help.intraday_la_inchideri_si_intre")


__all__ = ["label", "limitation", "methodology", "net_table_note", "probability_help", "qualifier", "replay_exit",
           "scan_exit", "scan_note", "short", "simulation_exit", "simulation_note", "threshold_scope", "touch_kind"]
