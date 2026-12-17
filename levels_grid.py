"""levels_grid.py — grila de niveluri (stop × țintă) pe ACELEAȘI traiectorii simulate (misiunea 5, etapa 5).

Stopurile sunt multipli ``k`` ai mișcării zilnice tipice (σ zilnic × S0, din fereastra de calibrare), țintele multipli
``m`` ai distanței până la stop (R brut = ``m``). Pentru fiecare celulă și fiecare model: P(țintă înainte de stop),
P(stop înainte de țintă), durata medie în poziție, EV net ± eroarea Monte Carlo și EV în unități R (R = pierderea netă
la ieșirea exact la stop a celulei), plus „ține până la orizont” (fără niveluri) — EV-ul mecanic de expirare.

Nimic nu se re-simulează: un ``simulation.PathAnalyzer`` primește traiectoriile fiecărui model și le execută cu
``instrument.execute_paths`` pentru fiecare celulă, cu aceeași cantitate ca analiza; în modul intraday atingerile dintre
închideri folosesc ACELEAȘI uniforme ale podului brownian (``touch_fn(ratio, levels=…)``) pentru nivelurile analizei,
deci celula cu nivelurile analizei reproduce analiza; un nivel pe care analiza nu-l are (doar stop / doar țintă)
primește uniforme proprii, fixate pe sămânță (misiunea 37, E8). La o analiză fără niciun nivel, nivelurile celulelor se
verifică pe închideri, dar închiderea forțată ca în analiză, deci „ține până la orizont” = EV-ul analizei (misiunea 38,
E8). Ordinea celulelor e cea a grilei (stop, apoi țintă) — niciodată după EV: celula cu EV maxim
e optimistă prin selecție (avertismentul :func:`selection_notice`). Grilă mecanică, nu recomandare.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from instrument import (EXIT_HORIZON, EXIT_STOP, EXIT_TARGET, ExecutionPlan, ev_decimals, execute_paths, fmt_ev,
                        fmt_signed)
import display_currency as dcur
import i18n
from i18n import lazy_texts, num, t

GRID_KEY = "levels_grid"
DEFAULT_STOPS_K: tuple[float, ...] = (2.0, 3.0, 4.0, 6.0, 8.0)
DEFAULT_R: tuple[float, ...] = (1.0, 1.5, 2.0, 3.0)


@dataclass(frozen=True)
class CellStats:
    p_target_first: float
    p_stop_first: float
    p_horizon: float
    mean_bars: float
    ev_eur: float
    ev_se: float
    ev_r: float | None


@dataclass(frozen=True)
class CellDef:
    stop_k: float
    r_mult: float
    stop_ratio: float
    target_ratio: float


@dataclass(frozen=True)
class GridCell:
    stop_k: float
    r_mult: float
    stop_price: float
    target_price: float
    by_model: dict[str, CellStats]

    def median(self, attr: str) -> float | None:
        vals = [getattr(s, attr) for s in self.by_model.values() if getattr(s, attr) is not None]
        return float(np.median(vals)) if vals else None


@dataclass(frozen=True)
class LevelsGrid:
    horizon: str
    sigma_daily: float
    spot: float
    stops_k: tuple[float, ...]
    r_mults: tuple[float, ...]
    cells: tuple[GridCell, ...]
    hold: dict[str, CellStats]
    intraday: bool
    n_paths: int
    #: Bootstrap-ul folosește Open / High / Low eșantionate din aceeași zi, nu uniformele podului (misiunea 37, r6).
    sampled: bool = False
    #: Analiza fără niveluri a unui CFD (misiunea 38, E8): nivelurile pe închideri, închiderea forțată și între ele.
    closeout_intraday: bool = False

    def hold_median(self, attr: str) -> float | None:
        vals = [getattr(s, attr) for s in self.hold.values() if getattr(s, attr) is not None]
        return float(np.median(vals)) if vals else None


def define_cells(sigma_daily: float, stops_k: Sequence[float] = DEFAULT_STOPS_K,
                 r_mults: Sequence[float] = DEFAULT_R) -> tuple[CellDef, ...]:
    """Celulele ca rapoarte față de S0: stop = 1 − k·σ, țintă = 1 + m·k·σ (stopurile ≤ 0 sunt sărite)."""
    out = []
    for k in stops_k:
        for m in r_mults:
            d = k * sigma_daily
            if 0 < d < 1:
                out.append(CellDef(float(k), float(m), 1.0 - d, 1.0 + m * d))
    return tuple(out)


def _stats(out: Mapping[str, np.ndarray], planned: float | None) -> CellStats:
    code, pnl = out["exit_code"], out["pnl"]
    n = pnl.size
    p_t, p_s = float((code == EXIT_TARGET).mean()), float((code == EXIT_STOP).mean())
    ev = float(pnl.mean())
    return CellStats(p_t, p_s, float((code == EXIT_HORIZON).mean()), float(out["bars_held"].mean()), ev,
                     float(pnl.std(ddof=1) / np.sqrt(n)) if n > 1 else 0.0, ev / planned if planned else None)


def make_grid_analyzer(plan_fn: Callable[[], ExecutionPlan | None], horizon: str, cells: Sequence[CellDef]):  # type: ignore[no-untyped-def]
    """``simulation.PathAnalyzer``: execută fiecare celulă pe traiectoriile modelului, la orizontul ``horizon``."""
    def analyze(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
        plan = plan_fn()
        if plan is None or horizon not in horizon_steps:
            return None
        steps = horizon_steps[horizon]
        r = ratio[:, :steps]
        at = None  # atingerile pe ACELEAȘI traiectorii pentru fiecare celulă: partea independentă de nivel o dată
        if touch_fn is not None:
            prepare = getattr(touch_fn, "prepare", None)
            at = prepare(r) if prepare is not None else (lambda levels: touch_fn(r, levels=levels))
        # analiza fără niveluri (misiunea 38, E8): nivelurile celulelor pe închideri, închiderea forțată ca în analiză
        own_levels = getattr(touch_fn, "has_levels", True) if touch_fn is not None else False
        hold_touch = at((None, None)) if at is not None else None
        results = []
        for c in cells:
            cell_plan = replace(plan, stop_ratio=c.stop_ratio, target_ratio=c.target_ratio)
            if at is None:
                touch = None
            elif own_levels:
                touch = at((c.target_ratio, c.stop_ratio))
            else:
                touch = {**hold_touch, "close_levels": True}
            out = execute_paths(r, cell_plan, {horizon: steps}, touch)[horizon]
            results.append(_stats(out, -cell_plan.pnl_at(c.stop_ratio, stress=True)))
        hold_plan = replace(plan, stop_ratio=None, target_ratio=None)
        hold = _stats(execute_paths(r, hold_plan, {horizon: steps}, hold_touch)[horizon], None)
        return {"cells": results, "hold": hold, "intraday": touch_fn is not None and own_levels,
                "closeout_intraday": touch_fn is not None and not own_levels and plan.instrument.is_cfd}
    analyze.touch_without_levels = True  # type: ignore[attr-defined]
    return analyze


def summarize(models: Mapping[str, Any], cells: Sequence[CellDef], horizon: str, sigma_daily: float, spot: float,
              stops_k: Sequence[float], r_mults: Sequence[float], n_paths: int) -> LevelsGrid | None:
    """Grila din ``ModelResult.analysis[GRID_KEY]`` a fiecărui model (``None`` dacă lipsește)."""
    per_model = {}
    for name, m in models.items():
        a = m.analysis.get(GRID_KEY) if isinstance(m.analysis, Mapping) else None
        if a:
            per_model[name] = a
    if not per_model:
        return None
    out_cells = tuple(GridCell(c.stop_k, c.r_mult, spot * c.stop_ratio, spot * c.target_ratio,
                               {name: a["cells"][i] for name, a in per_model.items()}) for i, c in enumerate(cells))
    hold = {name: a["hold"] for name, a in per_model.items()}
    intraday = all(a["intraday"] for a in per_model.values())
    boot = models.get("bootstrap") if "bootstrap" in per_model else None
    sampled = boot is not None and (boot.details or {}).get("excursion") == 1.0
    closeout = all(a.get("closeout_intraday", False) for a in per_model.values())
    return LevelsGrid(horizon, sigma_daily, spot, tuple(stops_k), tuple(r_mults), out_cells, hold, intraday, n_paths,
                      sampled, closeout)


def selection_notice(grid: LevelsGrid | None) -> str | None:
    """Avertismentul (o singură dată): celula cu EV maxim e optimistă prin selecție."""
    if grid is None or not grid.cells:
        return None
    best = max(grid.cells, key=lambda c: c.median("ev_eur") or -np.inf)
    se = dcur.money(best.median("ev_se") or 0.0)
    return (t("levels_grid.selection_notice.celule_comparate_pe", t=t("levels_grid.selection_prefix"),
              cells=len(grid.cells), fmt_signed=fmt_ev(dcur.money(best.median('ev_eur')), se, with_se=False),
              se=num(se, f",.{ev_decimals(se)}f"),
              t2=t("levels_grid.grid_label"), cur=dcur.CUR))


def grid_table(grid: LevelsGrid, unit: str = "") -> tuple[list[str], list[list[str]]]:
    """Tabelul grilei, în ordinea grilei (stop, apoi țintă), mediana modelelor; ultimul rând = ține până la orizont."""
    u = f" {unit}" if unit else ""
    head = [t("levels_grid.grid_table.stop_zilnic"), t("levels_grid.grid_table.tinta_distanta_stopului"),
            t("levels_grid.grid_table.p_tinta_intai"), t("levels_grid.grid_table.p_stop_intai"),
            t("levels_grid.grid_table.p_orizont"),
            t("levels_grid.grid_table.durata_medie_bare"), t("common.ev_net_eur_mc", cur=dcur.CUR),
            t("levels_grid.grid_table.ev_net_r")]
    rows = []
    for c in grid.cells:
        ev, se, evr = c.median("ev_eur"), c.median("ev_se"), c.median("ev_r")
        stop_move, target_move = c.stop_price / grid.spot - 1, c.target_price / grid.spot - 1
        rows.append([f"{num(c.stop_k, 'g')} → {num(c.stop_price, ',.2f')}{u} ({num(stop_move, '+.1%')})",
                     f"{num(c.r_mult, 'g')} → {num(c.target_price, ',.2f')}{u} ({num(target_move, '+.1%')})",
                     num(c.median('p_target_first'), '.1%'), num(c.median('p_stop_first'), '.1%'),
                     num(c.median('p_horizon'), '.1%'), num(c.median('mean_bars'), '.0f'),
                     fmt_ev(dcur.money(ev), dcur.money(se)), "—" if evr is None else f"{fmt_signed(evr)}"])
    hev, hse = grid.hold_median("ev_eur"), grid.hold_median("ev_se")
    rows.append([t("levels_grid.grid_table.fara_stop"), t("levels_grid.grid_table.fara_tinta_tine"), "—", "—",
                 num(grid.hold_median('p_horizon'), '.1%'),
                 num(grid.hold_median('mean_bars'), '.0f'), fmt_ev(dcur.money(hev), dcur.money(hse)), "—"])
    return head, rows


#: Numele scurte ale modelelor cu podul brownian, în textul grilei.
BRIDGE_NAMES: dict[str, str] = {"gbm": "GBM", "garch": "GARCH"}


def grid_lines(grid: LevelsGrid, labels: Mapping[str, str]) -> list[str]:
    """Textul: ce e grila și „ține până la orizont” pe fiecare model."""
    hold = "; ".join(f"{labels.get(m, m)} {fmt_ev(dcur.money(s.ev_eur), dcur.money(s.ev_se))} {dcur.CUR}" for m,
                     s in grid.hold.items())
    if grid.closeout_intraday:
        how = t("levels_grid.grid_lines.nivelurile_inchideri_fortata")
    elif not grid.intraday:
        how = t("levels_grid.grid_lines.nivelurile_verificate_do")
    elif not grid.sampled:
        how = t("levels_grid.grid_lines.atingerile_intre_inchide")
    else:  # doar modelele rulate (r9): un GARCH sărit sau doar bootstrap-ul
        bridge = [BRIDGE_NAMES.get(m, m) for m in grid.hold if m != "bootstrap"]
        how = (t("levels_grid.grid_lines.atingerile_bootstrap_esantionat",
                 models=i18n.join(t("levels_grid.grid_lines.si"), bridge)) if bridge else
               t("levels_grid.grid_lines.atingerile_doar_bootstrap"))
    return [t("levels_grid.grid_lines.stop_s0_k", sigma_daily=grid.sigma_daily, horizon=grid.horizon,
              n_paths=grid.n_paths, how=how),
            t("levels_grid.grid_lines.tine_pana_la", hold=hold)]


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "GRID_LABEL": "levels_grid.grid_label",
    "SELECTION_PREFIX": "levels_grid.selection_prefix",
})
