"""sensitivity.py — cât depind concluziile unei analize de ipoteza de derivă.

Lățimea distribuției simulate a fost rezonabilă în backtest, dar centrul ei depinde de derivă, care nu se poate
cunoaște. Analiza individuală rulează deci, pe ACELEAȘI șocuri (``Simulator.run(scenarios=...)``), trei scenarii:

* ``zero`` — prețul mediu rămâne constant (deriva implicită a analizelor);
* ``risk_free`` — prețul mediu crește cu rata fără risc din setări (2%/an dacă setările au 0);
* ``moderat`` — prețul mediu crește cu o rată anuală fixă (implicit 5%/an): o IPOTEZĂ, nu o predicție.

Deriva istorică nu intră: extrapolează trecutul și a fost cea mai instabilă în backtest. Modulul doar descrie cât se
schimbă cifrele între scenarii; nu alege o derivă și nu recomandă nimic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

import matplotlib.pyplot as plt
import numpy as np

from expectancy import EXPIRY_NO_COMPARE, expiry_share, mostly_expires
from instrument import ExecutionReport, fmt_pct, fmt_r
from report_builder import GRID, INK, MUTED, _png, _style
from simulation import SCENARIO_ORDER, SimulationReport
from i18n import lazy_texts, t

SCENARIO_COLORS: dict[str, str] = {"zero": "#2a78d6", "risk_free": "#8e6bbf", "moderat": "#c98a12"}


def scenario_label(key: str, rates: dict[str, float]) -> str:
    """Eticheta scenariului, cu rata lui (``moderat`` marcat explicit ca ipoteză)."""
    r = rates.get(key, 0.0)
    if key == "zero":
        return t("sensitivity.scenario_label.zero_pret_mediu")
    if key == "risk_free":
        return t("sensitivity.scenario_label.rata_fara_risc", p1=r * 100)
    if key == "moderat":
        return t("sensitivity.scenario_label.moderat_an_ipoteza", p1=r * 100)
    return key


def short_label(key: str) -> str:
    return {"zero": t("sensitivity.short_label.zero"), "risk_free": t("sensitivity.short_label.rata_fara_risc"),
            "moderat": t("sensitivity.short_label.moderat")}.get(key, key)


@dataclass(frozen=True)
class ScenarioRow:
    """Un scenariu la un orizont: mediana valorilor celor trei modele (``None`` = nu se aplică)."""

    scenario: str
    horizon: str
    years: float
    median: float
    p5: float
    p95: float
    prob_loss: float
    prob_target_first: float | None
    net_prob_loss: float | None
    net_median: float | None
    ev_pct: float | None = None  # valoarea așteptată netă per tranzacție, fracție din capital (mediana modelelor)
    ev_r: float | None = None  # aceeași în R (pierderea planificată la stop); None fără stop
    #: Misiunea 36 (S2): P(expirare fără țintă și fără stop), mediana modelelor ca ``expectancy.HorizonEV`` — doar
    #: pentru garda „majoritatea expiră” (comparația cu pragul nu se face), neafișată.
    prob_expiry: float | None = None


@dataclass(frozen=True)
class Sensitivity:
    """Rezultatele pe scenarii de derivă ale unei analize.

    Attributes:
        rates: ``{scenariu: rată anuală}``.
        chosen_drift: Deriva simulării principale (``zero`` implicit).
        rows: Un rând per (scenariu, orizont).
        horizons: Orizonturile, în ordinea simulării.
        has_levels: Există țintă și stop (deci P(țintă înainte de stop)).
        has_net: Există rezultate după costuri (instrument cu plan de execuție).
        break_even: Break-even-ul după costuri (nu depinde de derivă), dacă există.
        threshold: Pragul de echilibru pentru P(țintă înainte de stop) (``instrument.breakeven_threshold``; fără plan
            de execuție, 1/(1+R) din niveluri), ``None`` fără țintă și stop.
        threshold_after_costs: Pragul include costurile instrumentului.
    """

    rates: dict[str, float]
    chosen_drift: str
    rows: list[ScenarioRow]
    horizons: list[str]
    has_levels: bool
    has_net: bool
    break_even: float | None = None
    threshold: float | None = None
    threshold_after_costs: bool = False
    #: Pragul pe orizont cu aceleași costuri ca EV (swap-ul crește cu orizontul); lipsă → ``threshold``.
    thresholds: dict[str, float] = field(default_factory=dict)

    def threshold_for(self, horizon: str) -> float | None:
        return self.thresholds.get(horizon, self.threshold)

    @property
    def scenarios(self) -> list[str]:
        present = {r.scenario for r in self.rows}
        return [s for s in SCENARIO_ORDER if s in present] + sorted(present - set(SCENARIO_ORDER))

    def row(self, scenario: str, horizon: str) -> ScenarioRow | None:
        return next((r for r in self.rows if r.scenario == scenario and r.horizon == horizon), None)

    def horizon_for(self, focus: str | None) -> str:
        """Orizontul de referință al textului: ``focus`` dacă a fost simulat, altfel cel mai lung."""
        return focus if focus in self.horizons else self.horizons[-1]


def _med(values: Sequence[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return float(np.median(vals)) if vals else None


def summarize(sim: SimulationReport, execution: ExecutionReport | None = None) -> Sensitivity | None:
    """Mediana modelelor pe fiecare scenariu și orizont; ``None`` dacă simularea nu a rulat scenarii."""
    if not sim.scenario_rates or not sim.models:
        return None
    horizons = sim.horizon_labels
    planned = execution.planned_loss_at_stop if execution is not None else None
    years = {h: sim.config.horizon_steps()[h] / sim.config.periods_per_year for h in horizons}
    rows: list[ScenarioRow] = []
    has_net = False
    for key in [s for s in SCENARIO_ORDER if s in sim.scenario_rates] + \
               sorted(set(sim.scenario_rates) - set(SCENARIO_ORDER)):
        for h in horizons:
            stats = [m.scenarios[key][h] for m in sim.models.values() if key in m.scenarios]
            if not stats:
                continue
            outs = [m.scenario_outputs.get(key, {}).get(h, {}) for m in sim.models.values()]
            nets = [o["net_return"] for o in outs if "net_return" in o]
            pnls = [o["pnl"] for o in outs if "pnl" in o]
            has_net = has_net or bool(nets)
            rows.append(ScenarioRow(
                scenario=key, horizon=h, years=years[h],
                median=float(np.median([s.median for s in stats])), p5=float(np.median([s.p5 for s in stats])),
                p95=float(np.median([s.p95 for s in stats])), prob_loss=float(np.median([s.prob_loss for s in stats])),
                prob_target_first=_med([s.prob_target_first for s in stats]),
                net_prob_loss=_med([float((n < 0).mean()) for n in nets]) if nets else None,
                net_median=_med([float(np.median(n)) for n in nets]) if nets else None,
                ev_pct=_med([float(n.mean()) for n in nets]) if nets else None,
                ev_r=_med([float(x.mean()) / planned for x in pnls]) if pnls and planned else None,
                prob_expiry=_med([expiry_share(s.prob_target_first, s.prob_stop_first) for s in stats]),
            ))
    has_levels = any(r.prob_target_first is not None for r in rows)
    # fără costuri, fără finanțare CFD și fără ieșiri la țintă/stop, netul e identic cu brutul: nu se repetă
    if execution is not None and _no_costs(execution) and not execution.instrument.is_cfd             and execution.plan.target_ratio is None and execution.plan.stop_ratio is None:
        has_net = False
    threshold, after_costs = None, False
    th = execution.threshold if execution is not None else None
    if th is not None:
        threshold, after_costs = th.net, not _no_costs(execution) or execution.instrument.is_cfd  # type: ignore[union-attr]
    elif sim.levels.target is not None and sim.levels.stop is not None and sim.levels.target > sim.spot > sim.levels.stop:
        threshold = 1 / (1 + (sim.levels.target / sim.spot - 1) / (1 - sim.levels.stop / sim.spot))
    per_h: dict[str, float] = {}
    if execution is not None and th is not None:
        per_h = {h: v for h in horizons if (v := execution.threshold_at(h)) is not None}
    return Sensitivity(dict(sim.scenario_rates), sim.config.drift_mode, rows, horizons, has_levels, has_net,
                       execution.break_even_pct if execution is not None and not _no_costs(execution) else None,
                       threshold, after_costs, per_h)


def closeout_at(sens: Sensitivity | None, execution: Any, sim: Any, focus: str | None) -> bool:
    """Misiunea 40 (E1): închiderea forțată vine înaintea stopului la orizontul liniilor (``instrument.closeout_first``)."""
    if sens is None or execution is None:
        return False
    from instrument import closeout_first

    h = sens.horizon_for(focus)
    steps = sim.config.horizon_steps().get(h) if sim is not None else None
    return closeout_first(execution, h, steps) is not None


def _no_costs(execution: ExecutionReport) -> bool:
    return abs(execution.break_even_pct) < 1e-12


# --------------------------------------------------------------------------- #
# Text
# --------------------------------------------------------------------------- #
def _pct(x: float | None, d: int = 1, signed: bool = True) -> str:
    """Ca în raport (semn implicit), fără „-0.0%” (``instrument.fmt_pct``)."""
    return fmt_pct(x, d, signed)


def _p(x: float | None) -> str:
    return "—" if x is None else _pct(x, 1, False)


def _join(keys: Sequence[str]) -> str:
    names = [short_label(k) for k in keys]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + t("sensitivity.join.si") + names[-1]


def sensitivity_lines(sens: Sensitivity, focus: str | None = None, closeout_first: bool = False) -> list[str]:
    """Constatările factuale la orizontul de referință (fără recomandări). ``closeout_first`` (misiunea 40, E1):
    închiderea forțată vine înaintea stopului la acest orizont (:func:`closeout_at`), deci fără comparația cu pragul."""
    h = sens.horizon_for(focus)
    rows = {s: sens.row(s, h) for s in sens.scenarios}
    z, m = rows.get("zero"), rows.get("moderat")
    out: list[str] = []
    if z is None or m is None:
        return out
    labels = {s: scenario_label(s, sens.rates) for s in sens.scenarios}
    out.append(t("sensitivity.sensitivity_lines.cu_deriva_zero", h=h, median=_pct(z.median),
                 prob_loss=_p(z.prob_loss), p1=sens.rates['moderat'] * 100, median2=_pct(m.median),
                 prob_loss2=_p(m.prob_loss))
               + (t("sensitivity.sensitivity_lines.cu_p_pierdere", labels=labels['risk_free'],
                    prob_loss=_p(rows['risk_free'].prob_loss))  # type: ignore[union-attr]
                  if rows.get("risk_free") else "") + ".")
    # pierderea „mai probabilă decât câștigul” = P(pierdere) > P(câștig) = 1 − P(pierdere): o definiție, nu un prag ales
    above = [s for s, r in rows.items() if r is not None and r.prob_loss > 1 - r.prob_loss]
    if len(above) == len(rows):
        out.append(t("sensitivity.sensitivity_lines.p_pierdere_depaseste"))
    elif not above:
        out.append(t("sensitivity.sensitivity_lines.p_castig_depaseste"))
    else:
        out.append(t("sensitivity.sensitivity_lines.p_pierdere_depaseste_2", above=_join(above)))
    thr = sens.threshold_for(h)
    if sens.has_levels and thr is not None:
        with_p = {s: r.prob_target_first for s, r in rows.items() if r is not None and r.prob_target_first is not None}
        kind = (t("sensitivity.sensitivity_lines.dupa_costuri") if sens.threshold_after_costs
                else t("sensitivity.sensitivity_lines.fara_costuri"))
        text = (t("sensitivity.sensitivity_lines.p_tinta_inainte", h=h)
                + ", ".join(f"{short_label(s)} {_p(p)}" for s, p in with_p.items())
                + t("sensitivity.sensitivity_lines.pragul_de_echilibru", kind=kind, thr=_p(thr)))
        # misiunea 36 (S2): un scenariu în care majoritatea tranzacțiilor expiră nu se compară cu pragul (aceeași
        # gardă ca cifrele-cheie); fără astfel de scenarii, textul e cel de dinainte
        expiring = [s for s in with_p if mostly_expires(rows[s].prob_expiry)]  # type: ignore[union-attr]
        compared = {s: p for s, p in with_p.items() if s not in expiring}
        over = [s for s, p in compared.items() if p >= thr]
        under = [s for s, p in compared.items() if p < thr]
        limit = fmt_pct(EXPIRY_NO_COMPARE, 0)
        if closeout_first:
            text += t("sensitivity.sensitivity_lines.no_compare_closeout")
        elif not compared:
            text += t("sensitivity.sensitivity_lines.no_compare_all", limit=limit)
        elif expiring and not under:
            text += t("sensitivity.sensitivity_lines.over_only", over=_join(over))
        elif expiring and not over:
            text += t("sensitivity.sensitivity_lines.under_only", under=_join(under))
        elif not under:
            text += t("sensitivity.sensitivity_lines.setup_ul_e")
        elif not over:
            text += t("sensitivity.sensitivity_lines.setup_ul_e_2")
        else:
            text += (t("sensitivity.sensitivity_lines.setup_ul_e_3", over=_join(over), under=_join(under)))
        if expiring and compared and not closeout_first:
            text += t("sensitivity.sensitivity_lines.no_compare_some", names=_join(expiring), limit=limit)
        out.append(text)
    widths = [r.p95 - r.p5 for r in rows.values() if r is not None]
    if widths:
        out.append(t("sensitivity.sensitivity_lines.latimea_intervalului_p5", h=h, pct=_pct(min(widths), 1, False),
                     pct2=_pct(max(widths), 1, False)))
    if sens.has_net and z.net_prob_loss is not None and m.net_prob_loss is not None:
        be = t("sensitivity.sensitivity_lines.break_even_ul", break_even=_pct(sens.break_even, 2)) \
            if sens.break_even is not None else ""
        if z.ev_r is not None and m.ev_r is not None:
            ev = t("sensitivity.sensitivity_lines.valoarea_asteptata_neta", ev_r=fmt_r(z.ev_r), ev_r2=fmt_r(m.ev_r))
        elif z.ev_pct is not None and m.ev_pct is not None:
            ev = (t("sensitivity.sensitivity_lines.valoarea_asteptata_neta_2", ev_pct=_pct(z.ev_pct, 2),
                    ev_pct2=_pct(m.ev_pct, 2)))
        else:
            ev = ""
        out.append(t("sensitivity.sensitivity_lines.p_pierdere_neta", h=h, net_prob_loss=_p(z.net_prob_loss),
                     net_prob_loss2=_p(m.net_prob_loss), ev=ev, be=be))
    if sens.chosen_drift not in ("zero", "risk_free"):
        out.append(t("sensitivity.sensitivity_lines.simularea_principala_a", chosen_drift=sens.chosen_drift))
    return out


def table_rows(sens: Sensitivity) -> tuple[list[str], list[list[str]]]:
    """Antetul și rândurile tabelului (orizont × scenariu), comune raportului și promptului."""
    head = [t("common.horizon"), t("sensitivity.table_rows.scenariu_de_deriva"), t("sensitivity.table_rows.mediana"),
            "P5", "P95",
            t("sensitivity.table_rows.p_pierdere")]
    if sens.has_levels:
        head.append(t("sensitivity.table_rows.p_tinta_inainte"))
    if sens.has_net:
        has_r = any(r.ev_r is not None for r in sens.rows)
        head += [t("sensitivity.table_rows.p_pierdere_neta"),
                 t("sensitivity.table_rows.ev_net_r") if has_r else t("sensitivity.table_rows.ev_net_capital")]
    rows = []
    for h in sens.horizons:
        for s in sens.scenarios:
            r = sens.row(s, h)
            if r is None:
                continue
            cells = [h, short_label(s), _pct(r.median), _pct(r.p5), _pct(r.p95), _p(r.prob_loss)]
            if sens.has_levels:
                cells.append(_p(r.prob_target_first))
            if sens.has_net:
                cells += [_p(r.net_prob_loss), fmt_r(r.ev_r) if has_r else _pct(r.ev_pct, 2)]
            rows.append(cells)
    return head, rows


# --------------------------------------------------------------------------- #
# Grafic
# --------------------------------------------------------------------------- #
def _label_positions(values: list[float], gap: float) -> list[float]:
    """Pozițiile verticale ale etichetelor directe: valorile, depărtate cu cel puțin ``gap`` (ordinea păstrată)."""
    order = np.argsort(values)
    pos = np.array(values, dtype=float)
    placed: list[float] = []
    for i in order:
        y = pos[i] if not placed else max(pos[i], placed[-1] + gap)
        pos[i] = y
        placed.append(y)
    return pos.tolist()


def chart_sensitivity(sens: Sensitivity) -> list[str]:
    """P(pierdere) și, cu niveluri, P(țintă înainte de stop) pe orizont: o linie per scenariu, etichete directe.

    O imagine per panou (PNG base64), ca raportul să le poată așeza alăturat pe ecran lat și una sub alta pe telefon.
    """
    if not sens.rows:
        return []
    panels = [("prob_loss", t("sensitivity.chart_sensitivity.p_pierdere"))]
    if sens.has_levels:
        panels.append(("prob_target_first", t("sensitivity.chart_sensitivity.p_tinta_inainte")))
    images = []
    for attr, title in panels:
        fig, ax = plt.subplots(figsize=(4.9, 3.3))
        ends: list[tuple[str, float, float]] = []
        all_vals: list[float] = []
        for s in sens.scenarios:
            pts = [(r.years, getattr(r, attr)) for h in sens.horizons if (r := sens.row(s, h)) is not None]
            pts = [(x, y * 100) for x, y in pts if y is not None]
            if not pts:
                continue
            xs, ys = zip(*pts)
            ax.plot(xs, ys, color=SCENARIO_COLORS.get(s, MUTED), marker="o", markersize=3.5, linewidth=1.8)
            ends.append((s, xs[-1], ys[-1]))
            all_vals += list(ys)
        ref = 50.0 if attr == "prob_loss" else (sens.threshold * 100 if sens.threshold is not None else None)
        if attr != "prob_loss" and sens.thresholds:  # pragul pe orizont (crește cu swap-ul): o linie, nu o constantă
            pts_th = [(r.years, sens.thresholds[h] * 100) for h in sens.horizons if h in sens.thresholds
                      and (r := sens.row(sens.scenarios[0], h)) is not None]
            if pts_th:
                ax.plot(*zip(*pts_th), color=MUTED, linewidth=0.9, linestyle=":")
                ax.annotate(t("sensitivity.chart_sensitivity.prag_de_echilibru",
                              p1=t("sensitivity.chart_sensitivity.dupa_costuri") if sens.threshold_after_costs else ''),
                            pts_th[0], xytext=(3, 3), textcoords="offset points", fontsize=7, color=MUTED)
                all_vals += [y for _, y in pts_th]
                ref = None
        if ref is not None:  # P(pierdere) = P(câștig); pragul de echilibru real (nu un prag fix)
            ax.axhline(ref, color=MUTED, linewidth=0.8, linestyle=":")
            ax.annotate(t("sensitivity.chart_sensitivity.p_pierdere_p") if attr == "prob_loss" else
                        t("sensitivity.chart_sensitivity.prag_de_echilibru",
                          p1=t("sensitivity.chart_sensitivity.dupa_costuri") if sens.threshold_after_costs else ''),
                        (0, ref), xytext=(3, 3), textcoords="offset points", fontsize=7, color=MUTED)
            all_vals.append(ref)
        lo, hi = min(all_vals, default=0), max(all_vals, default=100)
        pad = max(3.0, (hi - lo) * 0.15)
        ax.set_ylim(max(0, lo - pad), min(100, hi + pad))
        ys = _label_positions([e[2] for e in ends], gap=(hi - lo + 2 * pad) * 0.07)
        x_end = max(r.years for r in sens.rows)
        for (s, _, _), y in zip(ends, ys):
            ax.annotate(short_label(s), (x_end, y), xytext=(6, 0), textcoords="offset points", va="center",
                        fontsize=8, color=SCENARIO_COLORS.get(s, MUTED))
        ax.set_xlim(0, x_end * 1.32)  # loc pentru etichetele directe
        ax.set_title(t("sensitivity.chart_sensitivity.dupa_orizont_mediana", title=title), loc="left", fontsize=9,
                     color=INK)
        ax.set_xlabel(t("sensitivity.chart_sensitivity.orizont_ani"), fontsize=8, color=MUTED)
        ax.set_ylabel("%", fontsize=8, color=MUTED)
        _style(ax)
        ax.grid(True, color=GRID, linewidth=0.6)
        fig.tight_layout()
        images.append(_png(fig))
    return images


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "BACKTEST_NOTE": "sensitivity.backtest_note",
})
