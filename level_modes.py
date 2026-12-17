"""level_modes.py — ținta și stopul verificate pe închideri vs intraday, una lângă alta (simulare și istoric).

Metoda aleasă (``--levels-mode``, implicit ``intraday``) e folosită peste tot (prag de echilibru, valoare așteptată,
deriva de echilibru, sensibilitate, scanare, prompt, aplicație); acest modul arată cât de mult contează alegerea:

* în simulare, aceleași traiectorii verificate o dată doar pe închideri și o dată și între închideri (pod brownian sau, la
  bootstrap-ul cu excursii eșantionate, Open / High / Low): P(țintă), P(stop), P(țintă înainte de stop) și valoarea așteptată netă, mediana modelelor;
* în istoric (rejucarea), aceleași intrări verificate pe închideri și pe High/Low/Open reale, cu numărul de bare
  ambigue (stop și țintă în aceeași bară → stop) și de ieșiri la Open (gap);
* la CFD, închiderea forțată (equity ≤ nivelul × marja curentă) verificată și între închideri: în simulare prin podul
  brownian pe bariera de preț echivalentă (la bootstrap, Low-ul zilei eșantionate, dacă datele au High/Low), în istoric
  prin Low-ul barei (misiunea 4, etapa C3) — ``closeout_mode_lines``.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Mapping

import numpy as np

import levels_text
from history_replay import ReplayResult
from instrument import ExecutionPlan, ExecutionReport, at_leverage, closeout_kind, fmt_pct, fmt_r, summarize_execution
from simulation import SimulationReport
from i18n import join, lazy_texts, num, t
import simulation


def mode_label(mode: str) -> str:
    """Eticheta metodei (din ``levels_text``; o valoare necunoscută rămâne așa cum e)."""
    return levels_text.label(mode) if mode in simulation.LEVELS_MODE_LABELS else mode


def close_execution(sim: SimulationReport, plan: ExecutionPlan | None) -> ExecutionReport | None:
    """Execuția cu ținta/stopul verificate doar pe închideri, pe aceleași traiectorii (doar în modul intraday)."""
    if plan is None or sim.config.levels_mode != "intraday":
        return None
    models = {n: SimpleNamespace(path_outputs=m.close_path_outputs) for n, m in sim.models.items() if m.close_path_outputs}
    if not models:
        return None
    return summarize_execution(models, plan, sim.config.horizon_steps())


@dataclass(frozen=True)
class ModeRow:
    """Un orizont: ``(P(țintă), P(stop), P(țintă înainte de stop))`` pe închideri și intraday + valoarea așteptată în R."""

    horizon: str
    close: tuple[float | None, float | None, float | None]
    intraday: tuple[float | None, float | None, float | None]
    ev_close: float | None = None
    ev_intraday: float | None = None


def _med(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return float(np.median(vals)) if vals else None


def mode_rows(sim: SimulationReport, execution: ExecutionReport | None = None,
              execution_close: ExecutionReport | None = None) -> list[ModeRow]:
    """Comparația pe orizonturi (gol în modul ``close`` sau fără niveluri)."""
    if sim.config.levels_mode != "intraday":
        return []
    rows = []
    for h in sim.horizon_labels:
        hs = [m.horizons[h] for m in sim.models.values()]
        if not hs or hs[0].close_levels is None:
            continue
        close = tuple(_med([x.close_levels[i] for x in hs if x.close_levels]) for i in range(3))
        intr = (_med([x.prob_hit_target for x in hs]), _med([x.prob_hit_stop for x in hs]),
                _med([x.prob_target_first for x in hs]))
        rows.append(ModeRow(h, close, intr,  # type: ignore[arg-type]
                            execution_close.median_over_models(h, "ev_r") if execution_close else None,
                            execution.median_over_models(h, "ev_r") if execution else None))
    return rows


def _diff(a: float | None, b: float | None) -> str:
    return "" if a is None or b is None else f" ({num((b - a) * 100, '+.1f')} pp)"


def mode_lines(rows: list[ModeRow], focus: str | None, sim: Any = None) -> list[str]:
    """Textul: cu cât diferă intraday de pe închideri, la orizontul de referință; ``sim`` = ce a făcut fiecare model."""
    if not rows:
        return []
    kind = levels_text.touch_kind(sim)
    r = next((x for x in rows if x.horizon == focus), rows[-1])
    (ct, cs, cf), (it, is_, if_) = r.close, r.intraday
    out = [t("level_modes.mode_lines.cu_tinta_stopul", horizon=r.horizon, is_=fmt_pct(is_), cs=fmt_pct(cs),
             cs2=_diff(cs, is_), it=fmt_pct(it), ct=fmt_pct(ct), ct2=_diff(ct, it), if_=fmt_pct(if_), cf=fmt_pct(cf),
             cf2=_diff(cf, if_))]
    if r.ev_close is not None and r.ev_intraday is not None:
        out.append(t("level_modes.mode_lines.valoarea_asteptata_neta" + ("" if kind == "bridge" else "_open"),
                     horizon=r.horizon, ev_intraday=fmt_r(r.ev_intraday), ev_close=fmt_r(r.ev_close)))
    if kind == "bridge":
        out.append(t("level_modes.mode_lines.in_simulare_atingerile"))
    elif kind == "both":
        out.append(t("level_modes.mode_lines.in_simulare_atingerile_both", models=levels_text.bridge_names(sim)))
    else:
        out.append(t("level_modes.mode_lines.in_simulare_atingerile_sampled"))
    return out


def mode_table(rows: list[ModeRow]) -> tuple[list[str], list[list[str]]]:
    has_ev = any(r.ev_close is not None for r in rows)
    head = [t("common.horizon"), t("level_modes.mode_table.p_tinta_inchideri"),
            t("level_modes.mode_table.p_tinta_intraday"),
            t("level_modes.mode_table.p_stop_inchideri"), t("level_modes.mode_table.p_stop_intraday"),
            t("level_modes.mode_table.tinta_inainte_de"), t("level_modes.mode_table.tinta_inainte_de_2")]
    if has_ev:
        head += [t("level_modes.mode_table.ev_net_r"), t("level_modes.mode_table.ev_net_r_intraday")]
    out = []
    for r in rows:
        row = [r.horizon, fmt_pct(r.close[0]), fmt_pct(r.intraday[0]), fmt_pct(r.close[1]), fmt_pct(r.intraday[1]),
               fmt_pct(r.close[2]), fmt_pct(r.intraday[2])]
        if has_ev:
            row += [fmt_r(r.ev_close), fmt_r(r.ev_intraday)]
        out.append(row)
    return head, out


def closeout_probs(execution: ExecutionReport | None,
                   execution_close: ExecutionReport | None) -> dict[str, tuple[float, float]]:
    """``{orizont: (P(închidere forțată) intraday, pe închideri)}`` — mediana modelelor; gol fără CFD / mod intraday."""
    if execution is None or execution_close is None:
        return {}
    out = {}
    for h in next(iter(execution.stats.values()), {}):
        i, c = execution.median_over_models(h, "prob_closeout"), execution_close.median_over_models(h, "prob_closeout")
        if i is not None and c is not None:
            out[h] = (i, c)
    return out


def replay_closeouts(pair: Mapping[str, ReplayResult]) -> tuple[float, float] | None:
    """``(P(închidere forțată) cu Low-ul barei, pe închideri)`` din rejucările pe tot istoricul (CFD)."""
    c, i = pair.get("close"), pair.get("intraday")
    nets = [r.full.net if r is not None and r.full is not None else None for r in (i, c)]
    if any(n is None or n.p_closeout is None for n in nets):
        return None
    return nets[0].p_closeout, nets[1].p_closeout  # type: ignore[union-attr]


#: Numele scurte ale modelelor cu podul brownian, în textul închiderii forțate.
BRIDGE_NAMES: dict[str, str] = {"gbm": "GBM", "garch": "GARCH"}


def closeout_check_text(sim: Any = None) -> tuple[str, str]:
    """``(cum se verifică între închideri, adaosul despre Open)`` după modelele rulate (misiunea 38, E2): bootstrap-ul cu
    excursii eșantionate folosește Low-ul zilei; altfel (și fără ``sim``) toate folosesc podul brownian."""
    models = getattr(sim, "models", None) or {}
    boot = models.get("bootstrap")
    if boot is None or (boot.details or {}).get("excursion") != 1.0:
        return t("level_modes.closeout_mode_lines.how_bridge"), ""
    bridge = [BRIDGE_NAMES.get(m, m) for m in models if m != "bootstrap"]
    how = (t("level_modes.closeout_mode_lines.how_both", models=join(t("level_modes.closeout_mode_lines.si"), bridge))
           if bridge else t("level_modes.closeout_mode_lines.how_sampled"))
    return how, t("level_modes.closeout_mode_lines.open")


def _step_start_text(sim: Any = None) -> str:
    """Unde e „începutul pasului” la modelele rulate: închiderea anterioară (podul brownian) sau Open-ul eșantionat."""
    return t(f"level_modes.closeout_mode_lines.start_{levels_text.touch_kind(sim)}")


def closeout_mode_lines(sim_probs: Mapping[str, tuple[float, float]], focus: str | None,
                        replay_probs: tuple[float, float] | None = None, sim: Any = None,
                        kind: str | None = None) -> list[str]:
    """Cât schimbă verificarea intraday a închiderii forțate (simulare și istoric); nimic când ambele sunt 0. ``sim`` =
    raportul simulării (ce face fiecare model); ``kind`` = ``instrument.closeout_kind``: pragul e egal cu levierul, deci nu
    depinde de preț (misiunea 39, E1)."""
    out = []
    h = (focus if focus in sim_probs else list(sim_probs)[-1]) if sim_probs else None
    if h is not None and max(sim_probs[h]) > 0:
        i, c = sim_probs[h]
        how, opens = closeout_check_text(sim)
        if kind is not None:
            out.append(t(f"level_modes.closeout_mode_lines.{kind}", h=h, i=fmt_pct(i), c=fmt_pct(c), c2=_diff(c, i),
                         where=_step_start_text(sim)))
        else:
            out.append(t("level_modes.closeout_mode_lines.p_inchidere_fortata", h=h, i=fmt_pct(i), c=fmt_pct(c),
                         c2=_diff(c, i), how=how, open=opens))
    if replay_probs is not None and max(replay_probs) > 0:
        i, c = replay_probs
        out.append(t("level_modes.closeout_mode_lines." + (f"{kind}_history" if kind else "in_istoric_aceleasi"),
                     i=fmt_pct(i), c=fmt_pct(c), c2=_diff(c, i)))
    return out


def closeout_lines_for(execution: ExecutionReport | None, execution_close: ExecutionReport | None,
                       replay: ReplayResult | None, replay_alt: ReplayResult | None, focus: str | None,
                       sim: Any = None) -> list[str]:
    plan = getattr(execution, "plan", None)
    kind = closeout_kind(plan) if plan is not None else None
    if kind == "entry" and not at_leverage(plan):  # misiunea 40 (E2): sub levier, nu „egal cu levierul”
        kind = "entry_price"
    return closeout_mode_lines(closeout_probs(execution, execution_close), focus,
                               replay_closeouts(replay_pair(replay, replay_alt)), sim, kind)


# --------------------------------------------------------------------------- #
# Istoric: aceleași intrări, două metode
# --------------------------------------------------------------------------- #
def replay_pair(chosen: ReplayResult | None, other: ReplayResult | None) -> Mapping[str, ReplayResult]:
    """``{"close": …, "intraday": …}`` din rejucarea aleasă și cea de comparație (doar cele reușite)."""
    out = {}
    for r in (chosen, other):
        if r is not None and r.ok:
            out.setdefault(r.levels_mode, r)
    return out


def replay_mode_table(pair: Mapping[str, ReplayResult]) -> tuple[list[str], list[list[str]]]:
    head = [t("level_modes.replay_mode_table.metoda_istoric_tot"), t("level_modes.replay_mode_table.tinta_intai"),
            t("level_modes.replay_mode_table.stop_intai"), t("level_modes.replay_mode_table.expired"),
            t("level_modes.replay_mode_table.ambigue_stop_tinta"), t("level_modes.replay_mode_table.iesiri_la_open")]
    rows = []
    for mode in ("close", "intraday"):
        r = pair.get(mode)
        f = r.full if r is not None else None
        if f is None or not f.n:
            continue
        rows.append([mode_label(mode).split(" (")[0], fmt_pct(f.p_target), fmt_pct(f.p_stop), fmt_pct(f.p_expired),
                     "—" if mode == "close" else t("level_modes.replay_mode_table.din", n_ambiguous=f.n_ambiguous,
                                                   n=f.n),
                     "—" if mode == "close" else t("level_modes.replay_mode_table.din_2", n_gap=f.n_gap, n=f.n)])
    return head, rows


def replay_mode_lines(pair: Mapping[str, ReplayResult]) -> list[str]:
    c, i = pair.get("close"), pair.get("intraday")
    cf = c.full if c is not None else None
    fi = i.full if i is not None else None
    if cf is None or fi is None or not cf.n or not fi.n:
        return []
    return [t("level_modes.replay_mode_lines.in_istoric_aceleasi", n=fi.n, p_stop=fmt_pct(fi.p_stop),
              p_stop2=fmt_pct(cf.p_stop), p_stop3=_diff(cf.p_stop, fi.p_stop), p_target=fmt_pct(fi.p_target),
              p_target2=fmt_pct(cf.p_target), p_target3=_diff(cf.p_target, fi.p_target), n_ambiguous=fi.n_ambiguous,
              n_gap=fi.n_gap),
            t("level_modes.gap_note")]


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "GAP_NOTE": "level_modes.gap_note",
})
