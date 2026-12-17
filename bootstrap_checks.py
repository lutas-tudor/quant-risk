"""bootstrap_checks.py — verificările bootstrap-ului (misiunea 5, etapa 6), într-o singură secțiune a raportului.

1. **Martorul GBM:** aceeași configurație (derivă, niveluri, costuri, ieșiri dependente de traiectorie) cu un proces
   martingal: la derivă zero rezultatul brut mediu GBM ar trebui să fie ≈ 0 în eroarea Monte Carlo, deci un brut negativ
   la bootstrap vine din dependența de traiectorie (revenirea după scăderi, păstrată în blocuri, ratată de ieșirile la
   stop / închidere forțată), nu din derivă. Misiunea 40 (E3): afirmația se face doar dacă martorul trece
   (:func:`gbm_control`, |z| afișat ≤ :data:`CONTROL_SE`); altfel textul spune că pică, iar la altă derivă că nu se
   aplică.
2. **Lățimea blocului:** P(țintă întâi), P(stop întâi), EV net ± eroarea Monte Carlo și P(închidere forțată) pentru
   blocuri de 5, 10, 20 de zile și lățimea automată (Politis–White, ``arch.bootstrap.optimal_block_length``), cu
   aceeași sămânță. Diferențele mari = bootstrap instabil pe acest instrument.
3. **Efectul intraday asupra stopului:** cât crește P(stop întâi) când stopul e verificat și în timpul zilei (intraday
   − doar pe închideri), cu excursia eșantionată din aceeași zi și cu podul brownian, față de aceeași creștere în
   rejucarea istorică (High/Low − închideri). Se compară CREȘTERILE, nu nivelurile: nivelul istoric depinde de trendul
   perioadei (simularea are derivă zero), creșterea intraday mult mai puțin.

Rulările 2–3 sunt simulări SEPARATE doar ale bootstrap-ului (nu ale analizei): simularea principală nu se schimbă.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from instrument import ExecutionPlan, bias_exits, closed_at_open, fmt_ev, fmt_signed, make_path_hook, summarize_execution
from simulation import SimulationReport, Simulator
from sizing import TradeLevels
import display_currency as dcur
from i18n import num, t

WIDTHS: tuple[int, ...] = (5, 10, 20)
#: Peste aceste diferențe între lățimi, textul spune că bootstrap-ul e instabil aici.
UNSTABLE_PROB = 0.05
UNSTABLE_EV_SE = 3.0
#: Martorul GBM e „≈ 0” doar dacă |z| AFIȘAT (o zecimală) e cel mult atâtea erori standard (misiunea 40, E3) — același
#: număr ca avertismentul înclinării (``pipeline.BOOTSTRAP_BIAS_SE``), aici pe valoarea afișată. Alarmă falsă rară:
#: |z| ≥ 3,05 la ~0,23% din rulări, și mai rar, fiindcă SE-ul GBM e calculat ca pentru traiectorii independente.
CONTROL_SE = 3.0
#: La eroarea standard 0 (toate traiectoriile cu același brut): sub atât, brutul e zero (zgomot de virgulă mobilă).
FLAT_GROSS_TOL = 1e-6


def effective_drift(config: Any) -> str:
    """Revizuirea E3: deriva care contează pentru martor — și „rata fără risc” cu rata 0 e deriva zero (aceeași simulare)."""
    mode = getattr(config, "drift_mode", "zero")
    if mode == "risk_free" and getattr(config, "risk_free_rate", None) == 0:
        return "zero"
    return mode


def gbm_control(gross: float, se: float | None, drift_mode: str) -> str:
    """Verdictul martorului GBM: „drift” = altă derivă decât zero (GBM nu e martingal, martorul nu se aplică); „ok” =
    |z| afișat ≤ :data:`CONTROL_SE` (la eroarea 0: |brut| ≤ :data:`FLAT_GROSS_TOL`); „failed” altfel."""
    if drift_mode != "zero":
        return "drift"
    if not se:
        return "ok" if abs(gross) <= FLAT_GROSS_TOL else "failed"
    return "ok" if float(f"{abs(gross / se):.1f}") <= CONTROL_SE else "failed"


def control_z(gross: float, se: float | None) -> str:
    """z-ul martorului, ca în text; „—” la eroarea 0 cu un brut nenul (înainte „+0,0”)."""
    if se:
        return fmt_signed(gross / se, 1)
    return fmt_signed(0, 1) if abs(gross) <= FLAT_GROSS_TOL else "—"


@dataclass(frozen=True)
class WidthResult:
    block_length: int
    auto: bool
    p_target: float
    p_stop: float
    ev: float
    ev_se: float
    p_closeout: float | None


@dataclass(frozen=True)
class BootstrapCheck:
    horizon: str
    gbm_gross: float
    gbm_gross_se: float
    boot_gross: float
    boot_gross_se: float
    widths: tuple[WidthResult, ...]
    stop_touch: dict[str, float] | None
    lines: tuple[str, ...]


def auto_block_length(prices: Any, sim: SimulationReport) -> int:
    """Lățimea automată (Politis–White, bootstrap staționar) pe randamentele ferestrei de calibrare."""
    from arch.bootstrap import optimal_block_length

    from risk_engine import extract_close

    close = extract_close(prices)
    n = int(round(sim.config.calibration_years * sim.config.periods_per_year))
    rets = np.diff(np.log(close.to_numpy(dtype=float)[-(n + 1):]))
    value = float(optimal_block_length(rets)["stationary"].iloc[0])
    return max(1, int(round(value))) if np.isfinite(value) else sim.config.block_length


def _bootstrap_run(prices: Any, sim: SimulationReport, plan: ExecutionPlan, levels: TradeLevels, **changes: Any):  # type: ignore[no-untyped-def]
    cfg = replace(sim.config, models=("bootstrap",), **changes)
    return Simulator(cfg).run(prices, levels, path_hook=make_path_hook(plan))


def run_checks(prices: Any, sim: SimulationReport, execution: Any, plan: ExecutionPlan, levels: TradeLevels,
               horizon: str, replay: Any = None, replay_close: Any = None) -> BootstrapCheck | None:
    """Cele trei verificări; ``None`` fără bootstrap / GBM în analiză sau fără execuție."""
    if execution is None or "bootstrap" not in sim.models or "gbm" not in execution.stats:
        return None
    g, b = execution.stats["gbm"][horizon], execution.stats["bootstrap"][horizon]
    steps = sim.config.horizon_steps()
    widths = []
    auto = auto_block_length(prices, sim)
    for length, is_auto in [(w, False) for w in WIDTHS] + [(auto, True)]:
        run = _bootstrap_run(prices, sim, plan, levels, block_length=length)
        st = summarize_execution(run.models, plan, steps).stats["bootstrap"][horizon]
        widths.append(WidthResult(length, is_auto, st.prob_exit_target, st.prob_exit_stop, st.ev_eur, st.ev_se or 0.0,
                                  st.prob_closeout))
    stop_touch = None
    rp_h = getattr(getattr(replay, "setup", None), "horizon_label", None) if replay is not None else None
    ok = (replay is not None and replay_close is not None and getattr(replay, "ok", False)
          and getattr(replay_close, "ok", False) and replay.levels_mode == "intraday"
          and replay_close.levels_mode == "close" and rp_h in steps and sim.config.levels_mode == "intraday")
    if ok:
        other = "bridge" if sim.config.bootstrap_excursion == "sampled" else "sampled"
        alt = _bootstrap_run(prices, sim, plan, levels, bootstrap_excursion=other)

        def uplift(model: Any) -> float | None:  # P(stop întâi) intraday − pe închideri, aceleași traiectorii
            h = model.horizons[rp_h]
            return None if h.prob_stop_first is None or h.close_levels is None or h.close_levels[3] is None \
                else float(h.prob_stop_first - h.close_levels[3])

        mine, theirs = uplift(sim.models["bootstrap"]), uplift(alt.models["bootstrap"])
        sampled, bridge = (mine, theirs) if other == "bridge" else (theirs, mine)
        if sampled is not None and bridge is not None and replay.full is not None and replay_close.full is not None:
            stop_touch = {"sampled": sampled, "bridge": bridge,
                          "history": float(replay.full.p_stop - replay_close.full.p_stop)}
    gse = g.gross_se or 0.0
    bse = b.gross_se or 0.0
    verdict = gbm_control(g.mean_gross, gse, effective_drift(sim.config))  # misiunea 40 (E3)
    if verdict == "ok":
        control = ("martor_gbm_at_open" if closed_at_open(plan, b, sim) else {  # misiunea 39: prag = levier
            "cfd": "martor_gbm_martingal", "shares": "martor_gbm_martingal_shares",  # misiunea 41: acțiunile
            "no_stop": "martor_gbm_martingal_no_stop"}[bias_exits(plan)])
    else:
        control = f"martor_gbm_{verdict}" + ("_flat" if verdict == "failed" and not gse else "")  # eroarea 0
    lines = [
        t(f"bootstrap_checks.run_checks.{control}", horizon=horizon,
          mean_gross=fmt_signed(dcur.money(g.mean_gross), 6 if verdict == "failed" and not gse else 2),
          gse=dcur.money(gse),
          fmt_signed=control_z(g.mean_gross, gse), mean_gross2=fmt_signed(dcur.money(b.mean_gross)),
          bse=dcur.money(bse), fmt_signed2=fmt_signed(b.mean_gross / bse if bse else 0, 1), cur=dcur.CUR,
          **({"limit": CONTROL_SE} if verdict == "failed" else {})),
    ]
    p_rng = max(w.p_stop for w in widths) - min(w.p_stop for w in widths)
    ev_rng = max(w.ev for w in widths) - min(w.ev for w in widths)
    se_max = max(w.ev_se for w in widths) or 1e-12
    unstable = p_rng > UNSTABLE_PROB or ev_rng > UNSTABLE_EV_SE * se_max
    lines.append(t("bootstrap_checks.run_checks.latimea_blocului_5", auto=auto, p1=p_rng * 100,
                   ev_rng=dcur.money(ev_rng), se_max=dcur.money(se_max), cur=dcur.CUR)
                 + (t("bootstrap_checks.run_checks.aici_diferentele_sunt")
                    if unstable else t("bootstrap_checks.run_checks.aici_sunt_mici")))
    if stop_touch is not None:
        sv, bv, hv = stop_touch["sampled"], stop_touch["bridge"], stop_touch["history"]
        closer = abs(sv - hv) < abs(bv - hv)
        verdict = ("under" if bv < hv else "over") + ("_closer" if closer else "_not_closer")
        lines.append(t("bootstrap_checks.run_checks.efectul_intraday_asupra", rp_h=rp_h,
                       sampled=fmt_signed(sv * 100, 1), bridge=fmt_signed(bv * 100, 1),
                       history=fmt_signed(hv * 100, 1), verdict=t(f"bootstrap_checks.run_checks.{verdict}")))
    return BootstrapCheck(horizon, g.mean_gross, gse, b.mean_gross, bse, tuple(widths), stop_touch, tuple(lines))


def widths_table(chk: BootstrapCheck) -> tuple[list[str], list[list[str]]]:
    head = [t("bootstrap_checks.widths_table.latimea_blocului_zile"), t("bootstrap_checks.widths_table.p_tinta_intai"),
            t("bootstrap_checks.widths_table.p_stop_intai"), t("common.ev_net_eur_mc", cur=dcur.CUR),
            t("bootstrap_checks.widths_table.p_inchidere_fortata")]
    auto = t("bootstrap_checks.widths_table.latimea_automata")
    rows = [[f"{w.block_length}" + (auto if w.auto else ""), num(w.p_target, ".1%"), num(w.p_stop, ".1%"),
             fmt_ev(dcur.money(w.ev), dcur.money(w.ev_se)), "—" if w.p_closeout is None else num(w.p_closeout, ".1%")]
            for w in chk.widths]
    return head, rows
