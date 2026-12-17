"""breakeven_drift.py — deriva de echilibru: cât ar trebui să crească prețul în medie, pe an, ca setup-ul (țintă + stop)
să nu piardă după costuri.

Pentru fiecare model și orizont se caută rata anuală ``g`` (prețul MEDIU crește cu ``g`` pe an, ca la scenariile
``risk_free`` / ``moderat``) la care valoarea așteptată netă per tranzacție — media P&L-ului din ieșirile simulate
(țintă, stop, expirare — pe închideri cu gap sau intraday la nivel ori la Open; costuri, la CFD finanțare și închidere
forțată) — este zero.

Metoda: deriva e aditivă în log-randament, deci pe ACELEAȘI traiectorii ale simulării ``ratio_g = ratio × exp(Δ·t)``,
Δ = log1p(g)/bare_pe_an − σ²/2 − deriva folosită (fără rerulări). EV(g) se evaluează întâi pe o grilă din
:data:`DRIFT_RANGE` (verifică monotonia și găsește intervalul cu schimbare de semn), apoi rădăcina se rafinează prin
regula falsi (varianta Illinois). Dacă EV nu schimbă semnul în interval, rezultatul e „în afara intervalului”.

Comparația cu trecutul folosește CAGR pe prețurile ajustate (ultimii 5 și 10 ani). ``g`` e o rată a prețului MEDIU;
creșterea tipică (mediană, comparabilă cu un CAGR) e mai mică cu aproximativ σ²/2 — textul arată ambele.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from instrument import ExecutionPlan, execute_paths, fmt_pct
from simulation import MODEL_ORDER, SimulationReport
from i18n import join, t
import simulation

#: ``touch_fn(ratio) -> {"target", "stop"}``: atingerile intraday pe traiectoriile date (din ``Simulator``).
TouchFn = Callable[[np.ndarray], Mapping[str, "np.ndarray | None"]]
#: Intervalul ratelor anuale în care se caută deriva de echilibru.
DRIFT_RANGE: tuple[float, float] = (-0.30, 0.60)
GRID_POINTS = 10
#: Toleranța pe rată (fracție anuală) și pe EV (fracție din pierderea planificată la stop, R).
RATE_TOL = 1e-4
EV_TOL_R = 1e-4
#: O scădere a EV mai mare de atât (în R) între două puncte vecine ale grilei = EV nemonoton în derivă.
MONOTONE_TOL_R = 1e-3
OUT_LOW, OUT_HIGH = "sub interval", "peste interval"


@dataclass(frozen=True)
class DriftRoot:
    """Deriva de echilibru a unui model la un orizont.

    ``rate`` = rata anuală (fracție) sau ``None`` dacă rădăcina e în afara intervalului (``status`` spune de ce parte:
    ``sub interval`` = setup-ul nu pierde nici la −30%/an; ``peste interval`` = pierde chiar și la +60%/an).
    ``monotone`` = EV(g) nu scade pe grilă (dincolo de :data:`MONOTONE_TOL_R`).
    """

    horizon: str
    rate: float | None
    status: str
    monotone: bool
    ev_at_root: float | None = None
    grid: tuple[tuple[float, float], ...] = field(default=(), repr=False)


def ev_at(ratio: np.ndarray, plan: ExecutionPlan, steps: Mapping[str, int], rate: float, drift_step: float,
          var_step: float, ppy: int, touch_fn: TouchFn | None = None) -> dict[str, float]:
    """EV net (EUR) pe orizonturi cu prețul mediu crescând cu ``rate`` pe an, pe traiectoriile date.

    ``touch_fn`` (modul intraday) dă atingerile țintei/stopului pe traiectoriile deplasate (aceleași uniforme).
    """
    t_max = max(steps.values())
    delta = math.log1p(rate) / ppy - 0.5 * var_step - drift_step
    shifted = ratio[:, :t_max] if delta == 0.0 else ratio[:, :t_max] * np.exp(delta * np.arange(1, t_max + 1))
    out = execute_paths(shifted, plan, steps, touch_fn(shifted) if touch_fn is not None else None)
    return {h: float(out[h]["pnl"].mean()) for h in steps}


def solve_breakeven(
    ratio: np.ndarray,
    plan: ExecutionPlan,
    horizon_steps: Mapping[str, int],
    drift_step: float,
    var_step: float,
    ppy: int,
    *,
    only: Sequence[str] | None = None,
    bounds: tuple[float, float] = DRIFT_RANGE,
    touch_fn: TouchFn | None = None,
) -> dict[str, DriftRoot]:
    """Deriva de echilibru pe fiecare orizont (``only`` = doar acestea), pe traiectoriile ``ratio`` ale unui model."""
    steps = {h: s for h, s in horizon_steps.items() if only is None or h in only}
    if not steps or plan.stop_ratio is None:
        return {}
    unit = -plan.pnl_at(plan.stop_ratio) or 1.0  # R, pentru toleranțe
    grid = np.linspace(bounds[0], bounds[1], GRID_POINTS)
    values = [ev_at(ratio, plan, steps, float(g), drift_step, var_step, ppy, touch_fn) for g in grid]
    out: dict[str, DriftRoot] = {}
    for h, s in steps.items():
        ev = np.array([v[h] for v in values])
        pairs = tuple(zip(map(float, grid), map(float, ev)))
        monotone = bool(np.all(np.diff(ev) >= -MONOTONE_TOL_R * unit))
        if ev[0] > 0:
            out[h] = DriftRoot(h, None, OUT_LOW, monotone, grid=pairs)
            continue
        if ev[-1] < 0:
            out[h] = DriftRoot(h, None, OUT_HIGH, monotone, grid=pairs)
            continue
        k = int(np.argmax(ev >= 0))  # primul punct cu EV ≥ 0; ev[k−1] < 0
        if k == 0:
            out[h] = DriftRoot(h, float(grid[0]), "ok", monotone, float(ev[0]), pairs)
            continue
        f = lambda g: ev_at(ratio, plan, {h: s}, g, drift_step, var_step, ppy, touch_fn)[h]  # noqa: E731
        rate, value = _illinois(f, float(grid[k - 1]), float(ev[k - 1]), float(grid[k]), float(ev[k]), unit)
        out[h] = DriftRoot(h, rate, "ok", monotone, value, pairs)
    return out


def _illinois(f: Callable[[float], float], a: float, fa: float, b: float, fb: float, unit: float,
              max_iter: int = 40) -> tuple[float, float]:
    """Regula falsi (Illinois) pe [a, b] cu f(a) < 0 ≤ f(b); oprire la |b−a| < RATE_TOL sau |f| < EV_TOL_R·R."""
    side = 0
    c, fc = b, fb
    for _ in range(max_iter):
        c = (a * fb - b * fa) / (fb - fa) if fb != fa else (a + b) / 2
        fc = f(c)
        if abs(fc) < EV_TOL_R * unit or abs(b - a) < RATE_TOL:
            break
        if fc < 0:
            a, fa = c, fc
            if side == -1:
                fb /= 2
            side = -1
        else:
            b, fb = c, fc
            if side == 1:
                fa /= 2
            side = 1
    return c, fc


#: Cheia rezultatului acestui analizor când rulează împreună cu alții pe aceleași traiectorii
#: (``pipeline.combine_analyzers``: ``ModelResult.analysis = {ANALYZER_KEY: …, alt analizor: …}``).
ANALYZER_KEY = "breakeven"


def model_roots(analysis: Any) -> dict[str, DriftRoot] | None:
    """Rădăcinile unui model din ``ModelResult.analysis`` (singur sau împreună cu alți analizori)."""
    if isinstance(analysis, Mapping) and ANALYZER_KEY in analysis:
        analysis = analysis[ANALYZER_KEY]
    return analysis if isinstance(analysis, dict) and analysis else None


def make_analyzer(plan_fn: Callable[[], ExecutionPlan | None], only: Sequence[str] | None = None):  # type: ignore[no-untyped-def]
    """``simulation.PathAnalyzer`` pentru ``Simulator.run``; ``plan_fn`` dă planul (cunoscut după prețul de start)."""
    def analyze(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
        plan = plan_fn()
        if plan is None or plan.stop_ratio is None or plan.target_ratio is None:
            return None
        return solve_breakeven(ratio, plan, horizon_steps, drift_step, var_step, ppy, only=only, touch_fn=touch_fn)
    return analyze


# --------------------------------------------------------------------------- #
# Agregare, istoric, text
# --------------------------------------------------------------------------- #
def cagr(close: pd.Series, years: float) -> float | None:
    """Creșterea anuală compusă a prețului ajustat pe ultimii ``years`` ani (``None`` dacă istoricul e mai scurt)."""
    s = pd.Series(close, dtype=float).dropna()
    s = s[s > 0]
    if s.size < 2:
        return None
    if isinstance(s.index, pd.DatetimeIndex) and s.index.tz is not None:
        s = s.tz_localize(None)
    end = s.index[-1]
    start_target = end - pd.DateOffset(days=round(years * 365.25))
    if s.index[0] > start_target + pd.Timedelta(days=7):
        return None
    start = s.loc[:start_target].index[-1] if (s.index <= start_target).any() else s.index[0]
    span = (end - start).days / 365.25
    return float((s.iloc[-1] / s.loc[start]) ** (1 / span) - 1) if span > 0 else None


@dataclass(frozen=True)
class BreakevenDrift:
    """Deriva de echilibru pe orizont: per model și mediana lor; plus CAGR-ul istoric pentru comparație."""

    by_model: dict[str, dict[str, DriftRoot]]
    horizons: list[str]
    vol_annual: float
    cagr_5y: float | None
    cagr_10y: float | None

    def median(self, horizon: str) -> tuple[float | None, str]:
        """Mediana modelelor: ``(rată, "ok")`` sau ``(None, status)`` dacă mediana cade în afara intervalului."""
        vals = []
        for roots in self.by_model.values():
            r = roots.get(horizon)
            if r is None:
                continue
            vals.append(r.rate if r.rate is not None else (-math.inf if r.status == OUT_LOW else math.inf))
        if not vals:
            return None, "indisponibil"
        m = float(np.median(vals))
        if math.isinf(m):
            return None, OUT_LOW if m < 0 else OUT_HIGH
        return m, "ok"

    @property
    def monotone(self) -> bool:
        return all(r.monotone for roots in self.by_model.values() for r in roots.values())


def summarize(sim: SimulationReport, close: pd.Series) -> BreakevenDrift | None:
    """Rezultatele analizorului din fiecare model; ``None`` dacă nu s-a calculat (fără țintă, stop sau plan)."""
    by_model = {name: roots for name, m in sim.models.items() if (roots := model_roots(m.analysis))}
    if not by_model:
        return None
    horizons = [h for h in sim.horizon_labels if any(h in roots for roots in by_model.values())]
    return BreakevenDrift(by_model, horizons, float(sim.calibration["vol_annual"]), cagr(close, 5), cagr(close, 10))


#: Sub această scădere (jumătate din ultima zecimală afișată, 0,05%/an) rata rămâne în forma „să crească cu …”.
FALL_TEXT_MIN = 0.0005


def rate_text(rate: float | None, status: str) -> str:
    if rate is None:
        return {OUT_LOW: t("breakeven_drift.rate_text.in_afara_intervalului"),
                OUT_HIGH: t("breakeven_drift.rate_text.in_afara_intervalului_2")}.get(
            status, "—")
    return t("common.per_year", value=fmt_pct(rate, 1, True))


def typical_growth(rate: float, vol_annual: float) -> float:
    """Creșterea tipică (mediană, comparabilă cu un CAGR) când prețul MEDIU crește cu ``rate``: exp(ln(1+g) − σ²/2) − 1."""
    return math.exp(math.log1p(rate) - 0.5 * vol_annual**2) - 1


def breakeven_lines(be: BreakevenDrift, focus: str | None) -> list[str]:
    """Textul factual la orizontul de referință (focus, altfel cel mai lung). Fără recomandări."""
    if not be.horizons:
        return []
    h = focus if focus in be.horizons else be.horizons[-1]
    rate, status = be.median(h)
    out = []
    if rate is not None:
        # misiunea 17 (A13-42): o rată negativă se spune ca scădere suportată, nu „să crească cu -0,3%”
        falling = rate < -FALL_TEXT_MIN
        out.append(t("breakeven_drift.breakeven_lines." + ("ca_setup_ul_scade" if falling else "ca_setup_ul"),
                     rate=t("common.per_year", value=fmt_pct(-rate, 1)) if falling else rate_text(rate, status), h=h,
                     fmt_pct=fmt_pct(typical_growth(rate, be.vol_annual), 1, True)))
    elif status == OUT_LOW:
        out.append(t("breakeven_drift.breakeven_lines.la_setup_ul", h=h))
    elif status == OUT_HIGH:
        out.append(t("breakeven_drift.breakeven_lines.la_setup_ul_2", h=h))
    hist = []
    if be.cagr_5y is not None:
        hist.append(t("breakeven_drift.breakeven_lines.an_in_ultimii", cagr_5y=fmt_pct(be.cagr_5y, 1, True)))
    if be.cagr_10y is not None:
        hist.append(t("breakeven_drift.breakeven_lines.an_in_ultimii_2", cagr_10y=fmt_pct(be.cagr_10y, 1, True)))
    if hist:
        out.append(t("breakeven_drift.breakeven_lines.cagr_ul_pretului",
                     hist=join(t("breakeven_drift.breakeven_lines.si"), hist)))
    else:
        out.append(t("breakeven_drift.breakeven_lines.istoricul_disponibil_e"))
    if not be.monotone:
        out.append(t("breakeven_drift.breakeven_lines.atentie_valoarea_astepta"))
    return out


def breakeven_table(be: BreakevenDrift) -> tuple[list[str], list[list[str]]]:
    models = [m for m in MODEL_ORDER if m in be.by_model]
    head = [t("common.horizon")] + [simulation.MODEL_LABELS[m] for m in models] + [
        t("breakeven_drift.breakeven_table.mediana_modelelor"), t("breakeven_drift.breakeven_table.ca_rata_tipica")]
    rows = []
    for h in be.horizons:
        row = [h]
        for m in models:
            r = be.by_model[m].get(h)
            row.append("—" if r is None else rate_text(r.rate, r.status))
        rate, status = be.median(h)
        row += [rate_text(rate, status),
                "—" if rate is None else t("common.per_year", value=fmt_pct(typical_growth(rate, be.vol_annual), 1,
                                                                                True))]
        rows.append(row)
    return head, rows
