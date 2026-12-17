"""level_context.py — nivelurile țintă/stop față de volatilitatea instrumentului (fără recomandări).

Pentru fiecare nivel: distanța față de prețul de start în procente, în abateri standard ale fiecărui orizont
(σ·√t, cu σ = volatilitatea anualizată din calibrarea simulării, pe log-randamente) și în multipli ai mișcării zilnice
tipice — ATR 14 din OHLC (True Range = max(H−L, |H−C₋₁|, |L−C₋₁|), media ultimelor 14 bare, raportată la închidere), sau,
dacă datele nu au High/Low reale, media lui |randament| pe ultimele 14 bare. Plus probabilitatea simulată ca stopul să fie
atins în primele 5 / 10 / 21 bare și la fiecare orizont (mediana modelelor, aceleași traiectorii), cu metoda
nivelurilor a simulării: pe închideri sau intraday (și între închideri: pod brownian sau Open / High / Low eșantionate).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from simulation import HIT_BARS, SimulationReport
from i18n import num, t

ATR_BARS = 14


@dataclass(frozen=True)
class LevelDistance:
    """Un nivel (``stop`` sau ``target``) față de prețul de start."""

    name: str
    level: float
    pct: float  # nivel / start − 1 (negativ la stop)
    sigmas: dict[str, float]  # orizont → |ln(nivel/start)| / (σ·√t)
    sigma_annual: float  # |ln(nivel/start)| / σ anual
    move_multiple: float | None  # |nivel/start − 1| / mișcarea zilnică tipică


@dataclass(frozen=True)
class LevelContext:
    """Nivelurile față de volatilitate (vezi docstring-ul modulului)."""

    distances: list[LevelDistance]
    vol_annual: float
    daily_move: float | None  # fracție din preț
    daily_move_source: str
    stop_hit_by_bars: dict[int, float]  # N bare → P(stop atins în primele N bare), mediana modelelor
    stop_hit_by_horizon: dict[str, float]
    target_hit_by_bars: dict[int, float]
    levels_mode: str = "close"  # metoda simulării: „close” = atins pe o închidere, „intraday” = și între închideri

    def get(self, name: str) -> LevelDistance | None:
        return next((d for d in self.distances if d.name == name), None)


def typical_daily_move(frame: pd.DataFrame, bars: int = ATR_BARS) -> tuple[float | None, str]:
    """Mișcarea zilnică tipică ca fracție din preț: ATR 14 din OHLC sau, fără High/Low reale, media |randament|."""
    cols = {c.lower(): c for c in frame.columns}
    close_col = cols.get("close") or cols.get(t("level_context.typical_daily_move.adj_close"))
    if close_col is None:
        return None, t("level_context.typical_daily_move.indisponibila")
    close = pd.Series(frame[close_col], dtype=float)
    if "high" in cols and "low" in cols:
        high, low = pd.Series(frame[cols["high"]], dtype=float), pd.Series(frame[cols["low"]], dtype=float)
        tail = slice(-bars - 1, None)
        real_range = bool(((high - low).iloc[tail].abs() > 1e-12 * close.iloc[tail].abs()).any())
        if real_range and len(close) > bars:
            prev = close.shift(1)
            tr = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
            atr = float(tr.iloc[-bars:].mean())
            last = float(close.iloc[-1])
            if math.isfinite(atr) and last > 0:
                return atr / last, t("level_context.typical_daily_move.atr_din_ohlc", bars=bars)
    adj = pd.Series(frame[cols.get(t("level_context.typical_daily_move.adj_close"), close_col)], dtype=float)
    r = np.abs(np.diff(np.log(adj.to_numpy()[-bars - 1:])))
    if r.size:
        return float(np.mean(r)), t("level_context.typical_daily_move.media_randament_zilnic", bars=bars)
    return None, t("level_context.typical_daily_move.indisponibila")


def level_context(frame: pd.DataFrame, sim: SimulationReport) -> LevelContext | None:
    """Contextul nivelurilor simulării; ``None`` fără țintă și fără stop."""
    lv, spot = sim.levels, sim.spot
    if lv.target is None and lv.stop is None:
        return None
    vol = float(sim.calibration["vol_annual"])
    years = {h: sim.config.horizon_steps()[h] / sim.config.periods_per_year for h in sim.horizon_labels}
    move, source = typical_daily_move(frame)
    distances = []
    for name, level in (("stop", lv.stop), ("target", lv.target)):
        if level is None or level <= 0:
            continue
        log_dist = abs(math.log(level / spot))
        distances.append(LevelDistance(
            name=name, level=level, pct=level / spot - 1,
            sigmas={h: log_dist / (vol * math.sqrt(y)) for h, y in years.items()} if vol > 0 else {},
            sigma_annual=log_dist / vol if vol > 0 else float("nan"),
            move_multiple=abs(level / spot - 1) / move if move else None,
        ))

    def mean_hits(key: str) -> dict[int, float]:
        per_model = [m.first_hit_by_bars.get(key, {}) for m in sim.models.values()]
        bars = [k for k in HIT_BARS if all(k in d for d in per_model)]
        return {k: float(np.median([d[k] for d in per_model])) for k in bars} if per_model else {}

    stop_h = {} if lv.stop is None else {
        h: float(np.median([m.horizons[h].prob_hit_stop for m in sim.models.values()])) for h in sim.horizon_labels}
    return LevelContext(distances, vol, move, source, mean_hits("stop"), stop_h, mean_hits("target"),
                        sim.config.levels_mode)


def _p(x: float) -> str:
    return f"{num(x * 100, '.1f')}%"


def reference_horizon(ctx: LevelContext, preferred: str = "3m") -> str | None:
    """Orizontul din textul „în 3 luni …”: 3m dacă a fost simulat, altfel primul orizont."""
    if not ctx.stop_hit_by_horizon:
        return None
    return preferred if preferred in ctx.stop_hit_by_horizon else next(iter(ctx.stop_hit_by_horizon))


def context_lines(ctx: LevelContext) -> list[str]:
    """Constatările factuale (fără sugestii despre unde să fie nivelurile)."""
    out = []
    names = {"stop": t("level_context.context_lines.stop_name"), "target": t("level_context.context_lines.tinta")}
    for d in ctx.distances:
        move = t("level_context.context_lines.miscarea_zilnica_tipica",
                 move_multiple=d.move_multiple) if d.move_multiple is not None else ""
        out.append(t("level_context.context_lines.e_la_de", names=names[d.name], p1=d.pct * 100,
                     sigma_annual=d.sigma_annual, move=move))
    stop = ctx.get("stop")
    h = reference_horizon(ctx)
    if stop is not None and h is not None:
        bars = ", ".join(t("level_context.context_lines.bare", k=k, p1=_p(p)) for k, p in ctx.stop_hit_by_bars.items())
        how = (t("level_context.context_lines.intraday_si_intre") if ctx.levels_mode == "intraday"
               else t("level_context.context_lines.pe_o_inchidere"))
        out.append(t("level_context.context_lines.stopul_e_la", sigma_annual=stop.sigma_annual,
                     h=stop.sigmas.get(h, float('nan')), h2=h, how=how, p1=_p(ctx.stop_hit_by_horizon[h]))
                   + (t("level_context.context_lines.in_primele", bars=bars) if bars else "."))
    if ctx.daily_move is not None:
        out.append(t("level_context.context_lines.miscarea_zilnica_tipica_2", p1=ctx.daily_move * 100,
                     daily_move_source=ctx.daily_move_source, p2=ctx.vol_annual * 100))
    return out


def context_table(ctx: LevelContext) -> tuple[list[str], list[list[str]]]:
    """Tabelul distanțelor: nivel, %, σ pe fiecare orizont, multipli ai mișcării zilnice."""
    horizons = list(ctx.distances[0].sigmas) if ctx.distances else []
    head = [t("common.level"), t("level_context.context_table.distanta")] + [
        t("level_context.context_table.la",
          h=h) for h in horizons] + [t("level_context.context_table.miscarea_zilnica")]
    rows = []
    for d in ctx.distances:
        name = t("common.stop") if d.name == "stop" else t("level_context.context_table.tinta")
        rows.append([name, f"{num(d.pct * 100, '+.1f')}%"]
                    + [f"{num(d.sigmas[h], '.2f')}σ" for h in horizons]
                    + ["—" if d.move_multiple is None else f"{num(d.move_multiple, '.1f')}×"])
    return head, rows
