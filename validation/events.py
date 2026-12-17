"""Etapa 2 a validării: evenimentele mecanice și rezultatul lor real.

Reguli (``PREREGISTRATION.md`` 4): semnal la închiderea zilei t, intrare la DESCHIDEREA zilei t+1 (S0 = Open ajustat);
familiile A (pseudoaleator), B (spargere 20 de zile), C (închidere sub minimul de 20 de zile); niveluri în multipli de
ATR(14) (V1 1,5/3, V2 1/2); orizonturi H60 / H120; un eveniment activ pe (instrument, familie) până la ieșirea reală în
V1/H120. Rezultatul real folosește convențiile rejucării (``history_replay``: gap la Open, ambiguitate = stop) și
``instrument.execute_paths`` cu un plan brut.

Rulare: ``python validation/events.py`` → ``validation/work/events.parquet`` (+ rezumat pe ecran).
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd

from vconfig import (CHANNEL, DEFAULT_WINDOW, DEV_END, EVENT_START, FAMILIES, HORIZONS, MIN_SPACING,
                     RANDOM_WAIT_MEAN, REFERENCE_HORIZON, REFERENCE_VARIANT, VARIANTS, WORK_DIR, seed_for, split_of)
from data import DATA_END, kept_symbols, load_frame, offline_manager

from history_replay import ReplaySetup, _adjusted_ohlc, _touch_from_ratios  # noqa: E402
from instrument import EXIT_HORIZON, EXIT_STOP, EXIT_TARGET, ExecutionPlan, InstrumentConfig, execute_paths  # noqa: E402
from level_context import typical_daily_move  # noqa: E402

log = logging.getLogger("validation.events")
EVENTS_FILE = WORK_DIR / "events.parquet"
OUTCOMES = {EXIT_TARGET: "target", EXIT_STOP: "stop", EXIT_HORIZON: "neither"}
ATR_LOOKBACK = 30  # barele date lui typical_daily_move (are nevoie de ATR_BARS + 1)


@dataclass(frozen=True)
class Bars:
    """Seriile ajustate ale unui instrument (aceeași unitate: Adj Close)."""

    index: pd.DatetimeIndex
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    frame: pd.DataFrame  # cadrul brut (OHLC + Adj Close), pentru ATR-ul motorului


def bars_of(frame: pd.DataFrame) -> Bars:
    adj = _adjusted_ohlc(frame, frame.index)
    if adj is None:
        raise ValueError("fără High/Low reale")
    close = frame["Adj Close"].to_numpy(dtype=float)
    return Bars(pd.DatetimeIndex(frame.index), adj["open"], adj["high"], adj["low"], close, frame)


def atr_fraction(bars: Bars, t: int) -> float | None:
    """ATR(14) al motorului (``level_context.typical_daily_move``) la închiderea zilei t, ca fracție din preț."""
    frac, _ = typical_daily_move(bars.frame.iloc[max(0, t - ATR_LOOKBACK):t + 1])
    return frac if frac is not None and np.isfinite(frac) and frac > 0 else None


def levels(atr_abs: float, s0: float, variant: str) -> tuple[float, float]:
    """(target_ratio, stop_ratio) față de S0."""
    k_stop, k_target = VARIANTS[variant]
    return 1 + k_target * atr_abs / s0, 1 - k_stop * atr_abs / s0


def real_outcome(bars: Bars, e: int, target_ratio: float, stop_ratio: float, h: int) -> dict:
    """Rezultatul real al unei vederi: intrare la Open-ul barei ``e``, orizont ``h`` bare (bara ``e`` inclusiv)."""
    n = len(bars.close)
    s0 = bars.open[e]
    end = e + h - 1
    avail = min(end, n - 1)
    sl = slice(e, avail + 1)
    ratio = (bars.close[sl] / s0)[None, :]
    o, hi, lo = (bars.open[sl] / s0)[None, :], (bars.high[sl] / s0)[None, :], (bars.low[sl] / s0)[None, :]
    setup = ReplaySetup(target_ratio - 1, 1 - stop_ratio, ratio.shape[1])
    touch, ambiguous, gap = _touch_from_ratios(o, hi, lo, setup)
    plan = ExecutionPlan(InstrumentConfig("shares"), capital=1.0, units=1.0, spot=1.0, target_ratio=target_ratio,
                         stop_ratio=stop_ratio, periods_per_year=252)
    out = execute_paths(ratio, plan, {"H": ratio.shape[1]}, touch)["H"]
    code, held = int(out["exit_code"][0]), int(out["bars_held"][0])
    censored = end > n - 1
    resolved = code in (EXIT_TARGET, EXIT_STOP)
    outcome = OUTCOMES[code] if not censored else "censored"
    at = held - 1
    return {
        "outcome": outcome,
        "resolved_before_end": bool(resolved),  # pentru cenzurate: dacă ținta / stopul fuseseră deja atinse
        "exit_index": e + held - 1 if (resolved or not censored) else n - 1,
        "bars_held": held,
        "gap": bool(gap[0, at]) if resolved else False,
        "ambiguous": bool(ambiguous[0, at] and code == EXIT_STOP),
        "realized_return": float(bars.close[end] / s0 - 1) if not censored else np.nan,
        "horizon_end": bars.index[end] if not censored else pd.NaT,
    }


def signals(bars: Bars, family: str) -> np.ndarray:
    """Zilele t cu semnal (B, C); A nu are semnal propriu (data se trage la întâmplare)."""
    n = len(bars.close)
    out = np.zeros(n, dtype=bool)
    if family == "A":
        return out
    hi = pd.Series(bars.high).shift(1).rolling(CHANNEL, min_periods=CHANNEL).max().to_numpy()
    lo = pd.Series(bars.low).shift(1).rolling(CHANNEL, min_periods=CHANNEL).min().to_numpy()
    with np.errstate(invalid="ignore"):
        out = bars.close > hi if family == "B" else bars.close < lo
    return np.nan_to_num(out, nan=False).astype(bool)


def annual_vol(bars: Bars, t: int, years: float = DEFAULT_WINDOW) -> float:
    """Volatilitatea anuală a log-randamentelor ajustate din fereastra de ``years`` ani dinaintea zilei t inclusiv."""
    start = bars.index[t] - pd.DateOffset(days=round(years * 365.25))
    lo = int(np.searchsorted(bars.index, start))
    r = np.diff(np.log(bars.close[lo:t + 1]))
    r = r[np.isfinite(r)]
    return float(np.std(r, ddof=1) * np.sqrt(252)) if r.size > 20 else np.nan


def family_events(symbol: str, kind: str, region: str, bars: Bars, family: str) -> list[dict]:
    """Evenimentele unei familii pe un instrument, cu regula „un eveniment activ” și rezultatul real pe 4 vederi."""
    n = len(bars.close)
    first_entry = int(np.searchsorted(bars.index, EVENT_START))
    t = max(first_entry - 1, CHANNEL + 1)
    sig = signals(bars, family)
    rng = np.random.default_rng(seed_for(symbol, family))
    events: list[dict] = []
    last_entry = -10**9
    next_random = t + int(rng.geometric(1 / RANDOM_WAIT_MEAN)) - 1 if family == "A" else None
    while t < n - 1:
        e = t + 1
        fire = (t >= next_random) if family == "A" else bool(sig[t])
        if not fire or e - last_entry < MIN_SPACING or bars.index[e] < EVENT_START:
            t += 1
            continue
        frac = atr_fraction(bars, t)
        s0 = bars.open[e]
        if frac is None or not (np.isfinite(s0) and s0 > 0):
            t += 1
            continue
        atr_abs = frac * bars.close[t]
        row = {
            "symbol": symbol, "kind": kind, "region": region, "family": family,
            "signal_date": bars.index[t], "entry_date": bars.index[e], "signal_index": t, "entry_index": e,
            "s0": float(s0), "atr_abs": float(atr_abs), "atr_frac": float(atr_abs / s0),
            "vol_annual": annual_vol(bars, t), "split": split_of(bars.index[e]),
            "cluster": f"{symbol}|{bars.index[e]:%Y-%m}", "year": int(bars.index[e].year),
        }
        ref_exit = None
        for v in VARIANTS:
            tr, sr = levels(atr_abs, s0, v)
            row[f"{v}_target_ratio"], row[f"{v}_stop_ratio"] = tr, sr
            for hl, h in HORIZONS.items():
                res = real_outcome(bars, e, tr, sr, h)
                key = f"{v}_{hl}"
                row[f"{key}_outcome"] = res["outcome"]
                row[f"{key}_resolved_before_end"] = res["resolved_before_end"]
                row[f"{key}_bars"] = res["bars_held"]
                row[f"{key}_gap"] = res["gap"]
                row[f"{key}_ambiguous"] = res["ambiguous"]
                row[f"{key}_realized_return"] = res["realized_return"]
                # purjare: o vedere de dezvoltare al cărei orizont trece de DEV_END nu intră în metricile de dezvoltare
                row[f"{key}_purged"] = bool(row["split"] == "dev" and (pd.isna(res["horizon_end"])
                                                                      or res["horizon_end"] > DEV_END))
                if v == REFERENCE_VARIANT and hl == REFERENCE_HORIZON:
                    ref_exit = res["exit_index"]
        events.append(row)
        last_entry = e
        t = int(ref_exit) + 1  # următorul semnal: cel mai devreme în ziua de după ieșire
        if family == "A":
            next_random = t + int(rng.geometric(1 / RANDOM_WAIT_MEAN)) - 1
    return events


def build_events() -> pd.DataFrame:
    manager = offline_manager()
    rows: list[dict] = []
    for inst in kept_symbols().itertuples(index=False):
        bars = bars_of(load_frame(manager, inst.symbol))
        for family in FAMILIES:
            evs = family_events(inst.symbol, inst.kind, inst.region, bars, family)
            rows += evs
        log.info("%s: %d evenimente cumulate", inst.symbol, len(rows))
    frame = pd.DataFrame(rows)
    frame.insert(0, "event_id", [f"{r.symbol}|{r.family}|{r.entry_date:%Y-%m-%d}" for r in frame.itertuples()])
    return frame


def summary(events: pd.DataFrame) -> str:
    """Numărul evenimentelor; frecvențele rezultatelor DOAR pe dezvoltare (testul final rămâne nevăzut până la
    evaluarea lui unică — pe test se arată doar câte vederi sunt cenzurate)."""
    lines = [f"evenimente: {len(events)} (date până la {DATA_END.date()})"]
    lines.append(events.groupby(["split", "family"]).size().unstack(fill_value=0).to_string())
    dev, test = events[events.split == "dev"], events[events.split == "test"]
    for v in VARIANTS:
        for hl in HORIZONS:
            key = f"{v}_{hl}"
            usable = dev[~dev[f"{key}_purged"]]
            c = usable[f"{key}_outcome"].value_counts()
            lines.append(f"{key} dezvoltare (fără purjate): " + ", ".join(
                f"{k} {c.get(k, 0)}" for k in ("target", "stop", "neither")) + f"; purjate {int(dev[f'{key}_purged'].sum())}"
                f"; test: {int((test[f'{key}_outcome'] != 'censored').sum())} evaluabile, "
                f"{int((test[f'{key}_outcome'] == 'censored').sum())} cenzurate")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    events = build_events()
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    events.to_parquet(EVENTS_FILE)
    print(summary(events))
    return 0


if __name__ == "__main__":
    sys.exit(main())
