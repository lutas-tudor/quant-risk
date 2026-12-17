"""Misiunea 10, etapa 1: rezultatul real al barierelor în jos și regimurile la intrare (``BARRIER_PREREGISTRATION.md``).

Pentru fiecare eveniment al misiunii 9 (setul principal: familia A; secundar: B și C, deduplicate pe instrument și zi
de intrare) și fiecare prag d / orizont H: atins intraday (min Low ajustat ≤ S0 × (1 − d) pe barele intrare … intrare
+ H − 1) și atins pe închideri (min Adj Close), plus cenzurarea. Regimurile se calculează DOAR din barele până la ziua
semnalului inclusiv.

Rulare: ``python validation/barrier_events.py`` → ``validation/work/barrier/events.parquet``.
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
import pandas as pd

from vconfig import WORK_DIR
from data import load_frame, offline_manager
from events import EVENTS_FILE, Bars, bars_of

BARRIER_DIR = WORK_DIR / "barrier"
BARRIER_EVENTS = BARRIER_DIR / "events.parquet"
#: pragurile de scădere față de S0 (fracții) și orizonturile în bare (preînregistrarea, secțiunea 3)
DEPTHS = (0.03, 0.05, 0.075, 0.10, 0.125, 0.15, 0.20, 0.25)
TAIL_DEPTH = 0.15
HORIZONS = {"H60": 60, "H120": 120, "H250": 250}
MODES = ("intraday", "close")
PRIMARY_FAMILIES = ("A",)
SECONDARY_FAMILIES = ("B", "C")
RECENT_BARS = 63
HIGH_LOOKBACK = 252
PERIODS = ((pd.Timestamp("2016-01-01"), "2016–2019"), (pd.Timestamp("2020-01-01"), "2020"),
           (pd.Timestamp("2021-01-01"), "2021"), (pd.Timestamp("2022-01-01"), "2022"),
           (pd.Timestamp("2023-01-01"), "2023–2026"))


def depth_key(d: float) -> str:
    """``d750`` = 7,5% (puncte de bază / 10, fără virgulă în numele coloanelor)."""
    return f"d{round(d * 10000):d}"


def hit_column(mode: str, horizon: str, d: float) -> str:
    return f"hit_{mode}_{horizon}_{depth_key(d)}"


def period_of(day: pd.Timestamp) -> str:
    label = PERIODS[0][1]
    for start, name in PERIODS:
        if day >= start:
            label = name
    return label


def barrier_outcomes(bars: Bars, e: int, s0: float) -> dict[str, object]:
    """Atingerile reale pentru toate pragurile și orizonturile (cenzurat → NaN)."""
    n = len(bars.close)
    out: dict[str, object] = {}
    for h, steps in HORIZONS.items():
        end = e + steps - 1
        censored = end > n - 1
        out[f"censored_{h}"] = bool(censored)
        if censored:
            for d in DEPTHS:
                for mode in MODES:
                    out[hit_column(mode, h, d)] = np.nan
            continue
        low = float(np.min(bars.low[e:end + 1])) / s0
        close = float(np.min(bars.close[e:end + 1])) / s0
        for d in DEPTHS:
            out[hit_column("intraday", h, d)] = float(low <= 1.0 - d)
            out[hit_column("close", h, d)] = float(close <= 1.0 - d)
    return out


def regime(bars: Bars, t: int) -> dict[str, float]:
    """Regimul la ziua semnalului t (doar trecutul): volatilitatea recentă și distanța față de maximul pe un an."""
    r = np.diff(np.log(bars.close[max(0, t - RECENT_BARS):t + 1]))
    r = r[np.isfinite(r)]
    recent = float(np.std(r, ddof=1) * np.sqrt(252)) if r.size > 20 else np.nan
    window = bars.close[max(0, t - HIGH_LOOKBACK + 1):t + 1]
    drawdown = float(1.0 - bars.close[t] / np.max(window)) if window.size else np.nan
    return {"vol_recent": recent, "drawdown_252": drawdown}


def select_events(events: pd.DataFrame) -> pd.DataFrame:
    """Setul principal (A) și cel secundar (B, C fără intrările deja prezente în A sau între ele)."""
    order = {f: i for i, f in enumerate(PRIMARY_FAMILIES + SECONDARY_FAMILIES)}
    ev = events[events.family.isin(order)].copy()
    ev["_order"] = ev.family.map(order)
    ev = ev.sort_values(["_order", "event_id"]).drop_duplicates(["symbol", "entry_date"], keep="first")
    ev["set"] = np.where(ev.family.isin(PRIMARY_FAMILIES), "principal", "secundar")
    return ev.drop(columns="_order").reset_index(drop=True)


def build() -> pd.DataFrame:
    events = select_events(pd.read_parquet(EVENTS_FILE))
    manager = offline_manager()
    rows = []
    for symbol, group in events.groupby("symbol", sort=True):
        bars = bars_of(load_frame(manager, symbol))
        for ev in group.itertuples(index=False):
            e, t = int(ev.entry_index), int(ev.signal_index)
            s0 = float(bars.open[e])
            if not np.isclose(s0, float(ev.s0), rtol=1e-9):
                raise ValueError(f"{ev.event_id}: S0 {s0} diferit de cel din evenimente {ev.s0}")
            row = {"event_id": ev.event_id, "symbol": symbol, "kind": ev.kind, "region": ev.region,
                   "family": ev.family, "set": ev.set, "signal_index": t, "entry_index": e,
                   "entry_date": ev.entry_date, "s0": s0, "cluster": ev.cluster, "year": ev.year,
                   "vol_annual": ev.vol_annual, "period": period_of(ev.entry_date)}
            row.update(regime(bars, t))
            row.update(barrier_outcomes(bars, e, s0))
            rows.append(row)
    out = pd.DataFrame(rows)
    out["vol_ratio"] = out.vol_recent / out.vol_annual
    return out.sort_values("event_id").reset_index(drop=True)


def summary(frame: pd.DataFrame) -> str:
    lines = [f"evenimente: {len(frame)} (principal {int((frame.set == 'principal').sum())}, "
             f"secundar {int((frame.set == 'secundar').sum())}), instrumente {frame.symbol.nunique()}"]
    for h in HORIZONS:
        lines.append(f"{h}: cenzurate {int(frame[f'censored_{h}'].sum())}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    BARRIER_DIR.mkdir(parents=True, exist_ok=True)
    frame = build()
    frame.to_parquet(BARRIER_EVENTS)
    print(summary(frame))
    return 0


if __name__ == "__main__":
    sys.exit(main())
