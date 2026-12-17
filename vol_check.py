"""vol_check.py — volatilitatea recentă (fereastra de risc) față de cea din calibrarea simulării.

Simularea își ia volatilitatea din fereastra de calibrare (implicit 5 ani): GBM și bootstrap direct, GJR-GARCH pornind
de la volatilitatea condiționată curentă și revenind spre nivelul din calibrare. Dacă volatilitatea ultimei ferestre de
risc (implicit un an de bare) diferă cu peste :data:`VOL_TOLERANCE` (relativ) de cea din calibrare, raportul și promptul
o spun, cu ambele valori și volatilitatea curentă GARCH: dacă volatilitatea recentă persistă, riscul simulat poate fi
subestimat (recentă > calibrare) sau supraestimat (invers).

Opțional, o linie de sensibilitate: DOAR GBM, calibrat pe fereastra recentă, aceeași sămânță (aceleași numere
aleatoare ca GBM-ul principal, doar σ diferă), aceleași niveluri și aceeași poziție: P(țintă înainte de stop) și EV
net la orizontul de referință. Setările implicite ale simulării nu se schimbă.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import pandas as pd

from instrument import ExecutionPlan, fmt_pct, make_path_hook, summarize_execution
from risk_engine import RiskReport
from simulation import SimulationReport, Simulator
from sizing import TradeLevels
import display_currency as dcur
from i18n import num, t

#: Diferența relativă (față de volatilitatea din calibrare) peste care apare avertismentul.
VOL_TOLERANCE = 0.25


@dataclass(frozen=True)
class VolCheck:
    """Volatilitățile anualizate: fereastra de risc, calibrarea simulării și (dacă există) GARCH curent."""

    recent: float
    calibration: float
    garch_current: float | None
    calibration_years: float
    window_start: pd.Timestamp
    window_end: pd.Timestamp

    @property
    def relative(self) -> float:
        return (self.recent - self.calibration) / self.calibration

    @property
    def flagged(self) -> bool:
        """Strict peste prag (toleranță de 1e-12 pentru erorile de virgulă mobilă exact la ±25%)."""
        return abs(self.relative) > VOL_TOLERANCE + 1e-12

    @property
    def effect(self) -> str:
        return t("vol_check.effect.under") if self.recent > self.calibration else t("vol_check.effect.over")


def vol_check(risk: RiskReport | None, sim: SimulationReport) -> VolCheck | None:
    """Comparația (``None`` fără raport de risc sau fără volatilitate de calibrare)."""
    if risk is None:
        return None
    cal = float(sim.calibration.get("vol_annual", math.nan))
    if not (math.isfinite(cal) and cal > 0 and math.isfinite(risk.annualized_vol)):
        return None
    g = sim.models.get("garch")
    garch = (g.details["garch_current_vol_period"] * math.sqrt(sim.config.periods_per_year)
             if g is not None and "garch_current_vol_period" in g.details else None)
    return VolCheck(float(risk.annualized_vol), cal, garch, sim.config.calibration_years, risk.start, risk.end)


def vol_warning(check: VolCheck | None) -> str | None:
    """Avertismentul (``None`` sub prag)."""
    if check is None or not check.flagged:
        return None
    garch = (t("vol_check.vol_warning.volatilitatea_conditiona", garch_current=fmt_pct(check.garch_current))
             if check.garch_current is not None else "")
    return (t("vol_check.vol_warning.volatilitatea_recenta_di", recent=fmt_pct(check.recent),
              window_start=check.window_start, window_end=check.window_end, calibration=fmt_pct(check.calibration),
              calibration_years=check.calibration_years, relative=fmt_pct(check.relative, 0, True), garch=garch,
              effect=check.effect))


@dataclass(frozen=True)
class VolSensitivity:
    """GBM cu volatilitatea ferestrei recente vs GBM cu calibrarea standard (aceeași sămânță, aceeași poziție)."""

    horizon: str
    sigma_recent: float
    sigma_standard: float
    ptf_recent: float | None
    ptf_standard: float | None
    ev_eur_recent: float | None = None
    ev_eur_standard: float | None = None
    r_unit: float | None = None

    def in_r(self, eur: float | None) -> float | None:
        return None if eur is None or not self.r_unit else eur / self.r_unit


def gbm_recent_sensitivity(close: pd.Series, levels: TradeLevels, sim: SimulationReport, risk: RiskReport,
                           plan: ExecutionPlan | None, horizon: str) -> VolSensitivity | None:
    """Rulează DOAR GBM calibrat pe fereastra de risc (o rulare separată; simularea principală nu se schimbă)."""
    main = sim.models.get("gbm")
    if main is None or levels.target is None or levels.stop is None or horizon not in sim.horizon_labels:
        return None
    years = risk.n_returns / sim.config.periods_per_year
    cfg = replace(sim.config, models=("gbm",), calibration_years=years)
    rep = Simulator(cfg).run(close, levels, path_hook=make_path_hook(plan) if plan is not None else None)
    gbm = rep.models.get("gbm")
    if gbm is None:
        return None
    steps = sim.config.horizon_steps()
    ev_recent = ev_standard = r_unit = None
    if plan is not None:
        recent_exec = summarize_execution({"gbm": gbm}, plan, steps)
        standard_exec = summarize_execution({"gbm": main}, plan, steps)
        ev_recent = recent_exec.stats["gbm"][horizon].ev_eur
        ev_standard = standard_exec.stats["gbm"][horizon].ev_eur
        r_unit = standard_exec.planned_loss_at_stop
    return VolSensitivity(
        horizon=horizon, sigma_recent=float(rep.calibration["vol_annual"]),
        sigma_standard=float(sim.calibration["vol_annual"]),
        ptf_recent=gbm.horizons[horizon].prob_target_first, ptf_standard=main.horizons[horizon].prob_target_first,
        ev_eur_recent=ev_recent, ev_eur_standard=ev_standard, r_unit=r_unit,
    )


def _r(x: float | None) -> str:
    return "—" if x is None else f"{num(x + 0.0, '+.2f')} R".replace("-0.00", "+0.00")


def vol_sensitivity_lines(vs: VolSensitivity | None) -> list[str]:
    if vs is None:
        return []
    ev = ""
    if vs.ev_eur_recent is not None and vs.ev_eur_standard is not None:
        ev = (t("vol_check.vol_sensitivity.ev_net_eur", ev_eur_recent=dcur.money(vs.ev_eur_recent),
                r=_r(vs.in_r(vs.ev_eur_recent)), ev_eur_standard=dcur.money(vs.ev_eur_standard),
                r2=_r(vs.in_r(vs.ev_eur_standard)), cur=dcur.CUR))
    return [t("vol_check.vol_sensitivity.sensibilitate_doar_gbm", sigma_recent=fmt_pct(vs.sigma_recent),
              sigma_standard=fmt_pct(vs.sigma_standard), horizon=vs.horizon, ptf_recent=fmt_pct(vs.ptf_recent),
              ptf_standard=fmt_pct(vs.ptf_standard), ev=ev)]


__all__ = ["VOL_TOLERANCE", "VolCheck", "VolSensitivity", "gbm_recent_sensitivity", "vol_check",
           "vol_sensitivity_lines", "vol_warning"]
