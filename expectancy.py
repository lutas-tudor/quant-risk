"""expectancy.py — valoarea așteptată netă per tranzacție și pragul de echilibru pentru țintă/stop.

* **Pragul de echilibru** pe orizont (``ExecutionReport.threshold_at``): P(țintă înainte de stop) la care câștigurile
  și pierderile se compensează: L̄/(W̄+L̄), cu W̄ / L̄ = P&L-ul net mediu al ieșirilor SIMULATE la țintă / stop — aceleași
  costuri ca EV (spread, swap acumulat până la ieșire, comisioane, taxe, conversie). Fără costuri și cu ieșiri exact la
  niveluri: 1/(1+R). Înainte de
  misiunea 4 pragul folosea ieșirea exactă la niveluri FĂRĂ swap, iar EV-ul îl includea.
* **Valoarea așteptată netă (EV)** = media P&L-ului pe traiectoriile simulate, cu ieșirile REALE (țintă/stop cu metoda
  nivelurilor a analizei — pe închideri cu gap sau intraday la nivel ori la Open, vezi ``levels_text``; altfel expirare la
  orizont;
  la CFD și închiderea forțată și finanțarea) — nu formula
  p·W − (1−p)·L. În EUR, ca fracție din capital și în unități R (R = pierderea planificată la stop, cu costuri).

Cu derivă zero, prețul mediu la orice orizont fix e cel de start (test pe fiecare model); ieșirea la niveluri păstrează
media doar pentru un proces fără memorie (GBM, GARCH): la bootstrap, autocorelația păstrată în blocuri poate face
rezultatul brut al ieșirilor la stop / închidere forțată negativ (misiunea 4, etapa B1).

Misiunea 15 (A13-27): orizonturile sub :data:`TESTED_MIN_BARS` 60 de bare sunt „în afara testului istoric” (validarea
M9 a acoperit 60 și 120 de zile); peste :data:`EXPIRY_NO_COMPARE` 50% de expirări comparația cu pragul nu se face —
pragul L̄/(W̄+L̄) ține seama doar de ieșirile la țintă și la stop, nu de tranzacțiile care expiră fără niciun nivel.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

import display_currency as dcur
import levels_text
from instrument import (CLOSEOUT_SIGNIFICANT, ExecutionReport, Threshold, closeout_first, ev_decimals, fmt_ev,
                        fmt_pct, fmt_r, fmt_signed)
from simulation import SimulationReport, mc_prob_se
from i18n import lazy_texts, num, t

#: Cel mai scurt orizont verificat în testul istoric (misiunea 9: 60 și 120 de zile de tranzacționare), în bare.
TESTED_MIN_BARS = 60
#: P(expirare) peste care P(țintă înainte de stop) nu se compară cu pragul (misiunea 15, A13-27).
EXPIRY_NO_COMPARE = 0.5


def expiry_share(prob_target_first: float | None, prob_stop_first: float | None) -> float | None:
    """P(expirare fără niciun nivel) a unui model: 1 − P(țintă întâi) − P(stop întâi), cel puțin 0."""
    if prob_target_first is None or prob_stop_first is None:
        return None
    return max(0.0, 1 - prob_target_first - prob_stop_first)


def mostly_expires(prob_expiry: float | None) -> bool:
    """Peste :data:`EXPIRY_NO_COMPARE` din tranzacții expiră fără niciun nivel: fără comparația cu pragul (garda
    UNICĂ: cifrele-cheie, consola, „Pe scurt”, „Ce trebuie să fie adevărat” și sensibilitatea; misiunea 36, S2 / K3)."""
    return prob_expiry is not None and prob_expiry > EXPIRY_NO_COMPARE


@dataclass(frozen=True)
class HorizonEV:
    """Un orizont: probabilitățile simulate și valoarea așteptată netă — mediana modelelor (ca peste tot în rapoarte)."""

    horizon: str
    prob_target_first: float | None
    prob_stop_first: float | None
    ev_eur: float
    ev_pct: float
    ev_r: float | None
    #: P(expirare fără niciun nivel) = mediana modelelor a lui 1 − P(țintă întâi) − P(stop întâi), calculat pe model
    #: (aceeași cifră ca în comparația cu istoricul; NU 1 − mediana − mediana).
    prob_expiry: float | None = None
    #: Pragul de echilibru la acest orizont, cu aceleași costuri ca EV (mediana modelelor); fără ieșiri la ambele
    #: niveluri, pragul la ieșirea exactă la niveluri (fără swap).
    threshold_net: float | None = None
    #: Eroarea Monte Carlo a EV (cea mai mare dintre modele), EUR.
    ev_se: float | None = None
    #: EV net pe fiecare model (EUR), afișat lângă mediană (misiunea 6).
    ev_by_model: tuple[tuple[str, float], ...] = ()
    #: Lungimea orizontului în bare (``None`` = necunoscută, ca în dublurile din teste).
    steps: int | None = None
    #: Misiunea 40 (E1): închiderea forțată vine înaintea stopului (``instrument.closeout_first``: „stop” / „often”) și
    #: P(închidere forțată), mediana modelelor; atunci P(țintă înainte de stop) e a prețului și nu se compară cu pragul.
    closeout_first: str | None = None
    prob_closeout: float | None = None

    @property
    def short(self) -> bool:
        """Sub :data:`TESTED_MIN_BARS` bare: în afara testului istoric."""
        return self.steps is not None and self.steps < TESTED_MIN_BARS

    @property
    def mostly_expires(self) -> bool:
        """Peste :data:`EXPIRY_NO_COMPARE` din tranzacții expiră fără niciun nivel: fără comparația cu pragul."""
        return mostly_expires(self.prob_expiry)

    @property
    def no_compare(self) -> bool:
        """Fără comparația cu pragul: majoritatea expiră sau închiderea forțată vine înaintea stopului (misiunea 40)."""
        return self.mostly_expires or self.closeout_first is not None


@dataclass(frozen=True)
class Expectancy:
    threshold: Threshold | None
    horizons: list[HorizonEV]
    capital: float
    planned_loss: float | None
    levels_mode: str = "close"
    n_paths: int = 0  # traiectorii per model (eroarea Monte Carlo a probabilităților)

    def get(self, horizon: str) -> HorizonEV | None:
        return next((h for h in self.horizons if h.horizon == horizon), None)


def model_median(values: list[float | None]) -> float | None:
    """Mediana valorilor modelelor (``None`` ignorate): convenția comună raport / prompt / aplicație / scanare / consolă."""
    vals = [v for v in values if v is not None]
    return float(np.median(vals)) if vals else None


def expectancy(sim: SimulationReport, execution: ExecutionReport | None) -> Expectancy | None:
    """EV pe orizonturi și pragul; ``None`` fără plan de execuție."""
    if execution is None:
        return None
    rows = []
    for h in sim.horizon_labels:
        stats = [by_h[h] for by_h in execution.stats.values() if h in by_h]
        if not stats:
            continue
        hs = [m.horizons[h] for m in sim.models.values()]
        th_h = execution.threshold_at(h)
        if th_h is None and execution.threshold is not None:
            th_h = execution.threshold.net
        ses = [s.ev_se for s in stats if s.ev_se is not None]
        steps = int(hs[0].steps) if hs and getattr(hs[0], "steps", None) is not None else None
        rows.append(HorizonEV(
            horizon=h,
            prob_target_first=model_median([x.prob_target_first for x in hs]),
            prob_stop_first=model_median([x.prob_stop_first for x in hs]),
            ev_eur=float(np.median([s.ev_eur for s in stats])),
            ev_pct=float(np.median([s.ev_pct for s in stats])),
            ev_r=model_median([s.ev_r for s in stats]),
            prob_expiry=model_median([expiry_share(x.prob_target_first, x.prob_stop_first) for x in hs]),
            threshold_net=th_h,
            ev_se=max(ses) if ses else None,
            ev_by_model=tuple((name, by_h[h].ev_eur) for name, by_h in execution.stats.items() if h in by_h),
            steps=steps,
            closeout_first=closeout_first(execution, h, steps),
            prob_closeout=model_median([s.prob_closeout for s in stats]),
        ))
    return Expectancy(execution.threshold, rows, execution.plan.capital, execution.planned_loss_at_stop,
                      sim.config.levels_mode, sim.config.n_paths)


def prob_with_se(p: float | None, n: int) -> str:
    """„37.5% ± 0.7 pp” (eroarea Monte Carlo, o deviație standard); fără ``n``, doar procentul."""
    se = mc_prob_se(p, n) if n else None
    return fmt_pct(p) + (f" ± {num(se * 100, '.1f')} pp" if se is not None else "")


def threshold_sentence(th: Threshold, prob: float | None, horizon: str, net: float | None = None,
                       n_paths: int = 0) -> str:
    """„P(țintă înainte de stop) la 1y: 33.5% față de pragul de echilibru 37.1% după costuri — sub prag cu 3.6 pp.”

    ``net`` = pragul la orizont cu aceleași costuri ca EV (implicit pragul la ieșirea exactă la niveluri)."""
    net = th.net if net is None else net
    if abs(net - th.gross) < 1e-9:  # fără costuri: un singur prag
        base = t("expectancy.threshold_sentence.pragul_de_echilibru", gross=fmt_pct(th.gross),
                 reward_risk=th.reward_risk)
    else:
        base = (t("expectancy.threshold_sentence.pragul_de_echilibru_2", net=fmt_pct(net), gross=fmt_pct(th.gross),
                  reward_risk=th.reward_risk))
    if prob is None:
        return t("expectancy.threshold_sentence.p_tinta_inainte", horizon=horizon, base=base)
    gap = (prob - net) * 100
    side = t("expectancy.threshold_sentence.peste_prag") if gap >= 0 else t("expectancy.threshold_sentence.sub_prag")
    return (t("expectancy.threshold_sentence.p_tinta_inainte_2", horizon=horizon, prob=prob_with_se(prob, n_paths),
              base=base, side=side, gap=abs(gap)))


def short_mark(h: HorizonEV) -> str:
    """„ (în afara testului istoric: sub 60 de bare)” lângă un orizont scurt; gol altfel."""
    return t("expectancy.short_mark", bars=TESTED_MIN_BARS) if h.short else ""


def horizon_threshold_sentence(th: Threshold, h: HorizonEV, n_paths: int = 0) -> str:
    """Fraza pragului la un orizont (raport, prompt, aplicație, consolă): fără comparație când majoritatea
    tranzacțiilor expiră (misiunea 15, A13-27), cu marcajul orizonturilor scurte."""
    if h.closeout_first is not None and h.prob_target_first is not None:  # misiunea 40 (E1)
        text = t("expectancy.threshold_sentence.no_compare_closeout", horizon=h.horizon,
                 prob=prob_with_se(h.prob_target_first, n_paths), closeout=fmt_pct(h.prob_closeout))
    elif h.mostly_expires and h.prob_target_first is not None:
        text = t("expectancy.threshold_sentence.no_compare", horizon=h.horizon,
                 prob=prob_with_se(h.prob_target_first, n_paths), expiry=fmt_pct(h.prob_expiry),
                 limit=fmt_pct(EXPIRY_NO_COMPARE, 0))
    else:
        text = threshold_sentence(th, h.prob_target_first, h.horizon, h.threshold_net, n_paths)
    mark = short_mark(h)
    return text[:-1] + mark + "." if mark and text.endswith(".") else text + mark


def expectancy_lines(exp: Expectancy, focus: str | None) -> list[str]:
    """Textul factual la orizontul de referință (focus, altfel cel mai lung)."""
    if not exp.horizons:
        return []
    labels = [h.horizon for h in exp.horizons]
    h = exp.get(focus) if focus in labels else exp.horizons[-1]
    assert h is not None
    out = []
    if exp.threshold is not None:
        th = exp.threshold
        out.append(horizon_threshold_sentence(th, h, exp.n_paths))
        out.append(t("expectancy.expectancy_lines.la_iesirea_exact", win_eur=dcur.money(th.win_eur),
                     loss_eur=dcur.money(th.loss_eur), levels_mode=levels_text.threshold_scope(exp.levels_mode),
                     cur=dcur.CUR))
    r = f", {fmt_r(h.ev_r)}" if h.ev_r is not None else ""
    expiry = t("expectancy.expectancy_lines.p_expirare_fara",
               prob_expiry=fmt_pct(h.prob_expiry)) if h.prob_expiry is not None and h.closeout_first is None else ""
    ev_se = dcur.money(h.ev_se)
    d = ev_decimals(ev_se)  # fără cenți când eroarea Monte Carlo e de cel puțin 1 (în moneda afișată)
    se = (t("expectancy.expectancy_lines.eur_eroarea_monte", ev_se=num(ev_se, f",.{d}f"), cur=dcur.CUR)
          if h.ev_se is not None else "")
    # misiunea 41 (C3): cu închiderea forțată înaintea stopului, ieșirile poziției o includ, iar P(expirare) e a prețului
    key = ("expectancy.expectancy_lines.valoarea_asteptata_neta_closeout" if h.closeout_first is not None
           else "expectancy.expectancy_lines.valoarea_asteptata_neta")
    out.append(t(key, horizon=h.horizon, ev=fmt_ev(dcur.money(h.ev_eur), ev_se, with_se=False), se=se,
                 ev_pct=fmt_pct(h.ev_pct, 2, True), r=r, expiry=expiry, cur=dcur.CUR,
                 closeout=t("expectancy.close_out_word")))
    out.append(t("expectancy.ev_note"))
    return out


def expectancy_table(exp: Expectancy) -> tuple[list[str], list[list[str]]]:
    """Pe orizont: P(țintă înainte de stop) vs prag, P(expirare), EV net în EUR / % capital / R."""
    th = exp.threshold
    has_r = any(h.ev_r is not None for h in exp.horizons)
    has_models = any(h.ev_by_model for h in exp.horizons)
    k = "expectancy.expectancy_table."
    head = [t("common.horizon"), t(k + "p_tinta_inainte")] + ([t(k + "fata_de_pragul")] if th else []) + [
        t(k + "p_expirare"), t(k + "ev_net_eur", cur=dcur.CUR), t(k + "ev_net_capital")] + (
        [t(k + "ev_net_r")] if has_r else []) + ([t(k + "ev_net_pe", cur=dcur.CUR)] if has_models else [])
    rows = []
    for h in exp.horizons:
        row = [h.horizon + (" †" if h.short else ""), prob_with_se(h.prob_target_first, exp.n_paths)]
        if th:
            net = h.threshold_net if h.threshold_net is not None else th.net
            row.append("—" if h.prob_target_first is None or h.no_compare
                       else f"{num((h.prob_target_first - net) * 100, '+.1f')} pp")
        ev_se = dcur.money(h.ev_se)
        d = ev_decimals(ev_se)  # fără cenți când eroarea Monte Carlo e de cel puțin 1 (ca cifrele-cheie)
        expiry = "—" if h.closeout_first is not None else fmt_pct(h.prob_expiry)  # misiunea 41 (C3): a prețului
        row += [expiry, fmt_ev(dcur.money(h.ev_eur), ev_se, with_se=False), fmt_pct(h.ev_pct, 2, True)]
        if has_r:
            row.append(fmt_r(h.ev_r))
        if has_models:
            row.append(" · ".join(f"{model_short().get(m, m)} {fmt_signed(dcur.money(v), d)}" for m, v in h.ev_by_model))
        rows.append(row)
    return head, rows


def expectancy_table_notes(exp: Expectancy) -> list[str]:
    """Notele de sub tabel (misiunea 15, A13-27): „†” = orizont sub 60 de bare, în afara testului istoric; „—” la
    prag = peste 50% expirări, deci fără comparație."""
    out = []
    if any(h.short for h in exp.horizons):
        out.append(t("expectancy.note_short", bars=TESTED_MIN_BARS))
    expiry = exp.threshold is not None and any(h.mostly_expires and h.closeout_first is None
                                               and h.prob_target_first is not None for h in exp.horizons)
    if expiry:
        out.append(t("expectancy.note_expiry", limit=fmt_pct(EXPIRY_NO_COMPARE, 0)))
    if exp.threshold is not None and any(h.closeout_first is not None and h.prob_target_first is not None
                                         for h in exp.horizons):  # „și” doar lângă nota expirărilor (runda globală r1)
        key = "expectancy.note_closeout_also" if expiry else "expectancy.note_closeout"
        out.append(t(key, limit=fmt_pct(CLOSEOUT_SIGNIFICANT, 0)))
    return out


# --------------------------------------------------------------------------- #
# Raportul recompensă/risc: o singură convenție (față de prețul de start S0 = baza tuturor cifrelor)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RewardRisk:
    """R = (țintă − preț) / (preț − stop): ``from_spot`` față de ultimul preț (convenția rapoartelor), ``from_entry`` față
    de intrarea dată (``None`` fără intrare sau dacă e egală cu ultimul preț). Prețurile în aceeași unitate."""

    from_spot: float
    spot: float
    from_entry: float | None = None
    entry: float | None = None


def reward_risk(target: float | None, stop: float | None, spot: float, entry: float | None = None) -> RewardRisk | None:
    if target is None or stop is None or not target > spot > stop:
        return None
    from_entry = None
    if entry is not None and target > entry > stop and abs(entry / spot - 1) > 1e-9:
        from_entry = (target - entry) / (entry - stop)
    return RewardRisk((target - spot) / (spot - stop), spot, from_entry, entry if from_entry is not None else None)


def reward_risk_text(rr: RewardRisk) -> str:
    """„R = 1.38 față de prețul de start 121.50”."""
    text = t("expectancy.reward_risk_text.r_fata_de", from_spot=rr.from_spot, spot=rr.spot)
    if rr.from_entry is not None and rr.entry is not None:
        text += t("expectancy.reward_risk_text.fata_de_intrarea", from_entry=rr.from_entry, entry=rr.entry)
    return text


def model_short() -> dict:
    """Numele scurte ale modelelor în coloana „EV net pe model”. (în limba curentă)."""
    return {
        'gbm': t("expectancy.model_short.gbm"),
        'bootstrap': t("expectancy.model_short.bootstrap"),
        'garch': t("expectancy.model_short.garch"),
    }


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "MODEL_SHORT": model_short,
    "EV_NOTE": "expectancy.ev_note",
    "RR_NOTE": "expectancy.rr_note",
})
