"""key_figures.py — rândul de cifre-cheie din capul raportului și al paginii „Analiză” (misiunea 7, 1.4).

Cinci cifre la orizontul principal: P(țintă înainte de stop), pragul de echilibru, EV net ± eroarea Monte Carlo,
P(închidere forțată) și marja folosită. Fiecare vine din ACEEAȘI funcție ca tabelele de mai jos (``expectancy``,
``ExecutionReport.median_over_models``, formula avertismentului de marjă), cu aceeași formatare, deci textul de sus nu
poate contrazice detaliile. Fără culori care depind de valoare: cifrele descriu, nu recomandă.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import display_currency as dcur
import target_first_note
from expectancy import EXPIRY_NO_COMPARE, TESTED_MIN_BARS, expectancy, prob_with_se
from i18n import t
from instrument import ev_decimals, financing_unknown, fmt_pct, fmt_r


@dataclass(frozen=True)
class KeyFigure:
    label: str
    value: str
    note: str = ""


def _horizon(sim: Any, focus: str | None) -> str:
    labels = list(sim.horizon_labels)
    return focus if focus in labels else labels[-1]


def key_figures(sim: Any, execution: Any, focus: str | None, cost_sources: Any = None) -> list[KeyFigure]:
    """Cele cinci cifre-cheie (``[]`` fără plan de execuție sau fără orizonturi)."""
    exp = expectancy(sim, execution)
    if exp is None or not exp.horizons:
        return []
    hz = _horizon(sim, focus)
    h = exp.get(hz) or exp.horizons[-1]
    hz = h.horizon
    th = exp.threshold
    no_fin = financing_unknown(getattr(getattr(execution, "plan", None), "instrument", None), cost_sources)
    # misiunea 14 (A13-01): cu deriva zero cifra e un reper geometric, iar testul istoric n-a găsit că separă setup-urile
    drift = target_first_note.drift_mode_of(sim)
    tag = target_first_note.card_tag(drift)
    label = (t("key_figures.p_target_first_tag", horizon=hz, tag=tag) if tag
             else t("key_figures.p_target_first", horizon=hz))
    short = t("key_figures.short_note", horizon=hz, bars=TESTED_MIN_BARS) if h.short else ""  # A13-27
    out = [KeyFigure(label, prob_with_se(h.prob_target_first, exp.n_paths),
                     t("key_figures.p_target_first_note", note=target_first_note.card_note(drift),
                       mc=t("key_figures.mc_note")) + short)]
    if th is not None:
        net = h.threshold_net if h.threshold_net is not None else th.net
        costs = abs(net - th.gross) >= 1e-9
        note = t("key_figures.threshold_costs") if costs else t("key_figures.threshold_no_costs")
        if costs and no_fin:  # misiunea 36 (E3, K1)
            note = note + t("key_figures.no_financing")
        if h.closeout_first is not None:  # misiunea 40 (E1): închiderea forțată vine înaintea stopului
            note = t("key_figures.threshold_closeout", closeout=fmt_pct(h.prob_closeout))
        elif h.mostly_expires:  # A13-27: majoritatea tranzacțiilor expiră, pragul nu ține seama de ele
            note = t("key_figures.threshold_expiry", expiry=fmt_pct(h.prob_expiry),
                     limit=fmt_pct(EXPIRY_NO_COMPARE, 0))
        out.append(KeyFigure(t("key_figures.threshold"), fmt_pct(net), note))
    else:
        out.append(KeyFigure(t("key_figures.threshold"), "—", t("key_figures.no_levels")))
    ev, se = dcur.money(h.ev_eur), dcur.money(h.ev_se)  # în moneda de afișare (misiunea 27)
    if se is None:
        value = t("key_figures.ev_value", ev=ev, cur=dcur.CUR)
    else:  # fără cenți când eroarea Monte Carlo e de cel puțin 1 (instrument.ev_decimals, în moneda afișată)
        whole = ev_decimals(se) == 0
        value = t("key_figures.ev_value_se_whole" if whole else "key_figures.ev_value_se", ev=ev, se=se, cur=dcur.CUR)
    mc = "_mc" if h.ev_se is not None else ""
    note = (t(f"key_figures.ev_note_r{mc}", r=fmt_r(h.ev_r)) if h.ev_r is not None else t(f"key_figures.ev_note{mc}"))
    if no_fin:  # misiunea 36 (E3, K1): „după costuri” fără finanțarea overnight
        note = note + t("key_figures.no_financing")
    out.append(KeyFigure(t("key_figures.ev", horizon=hz), value, note))
    plan = execution.plan
    if plan.instrument.is_cfd:
        co = execution.median_over_models(hz, "prob_closeout")
        out.append(KeyFigure(t("key_figures.closeout", horizon=hz), fmt_pct(co), t("key_figures.median")))
        margin = plan.notional / plan.instrument.effective_leverage
        used = t("key_figures.margin_pct", pct=margin / plan.capital * 100) if plan.capital > 0 else "—"
        note = (t("key_figures.margin_note_full", margin=dcur.money(margin), cur=dcur.CUR) if plan.instrument.full_margin
                else t("key_figures.margin_note", margin=dcur.money(margin), leverage=plan.instrument.effective_leverage,
                       cur=dcur.CUR))
        out.append(KeyFigure(t("key_figures.margin"), used, note))
    else:
        out.append(KeyFigure(t("key_figures.closeout", horizon=hz), "—", t("key_figures.closeout_none")))
        out.append(KeyFigure(t("key_figures.margin"), "—", t("key_figures.margin_none")))
    return out


__all__ = ["KeyFigure", "key_figures"]
