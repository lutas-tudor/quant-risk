"""Etapa 1 a validării: datele universului și verificarea lor de calitate.

Descarcă prin ``DataManager``-ul aplicației (Yahoo, același cache Parquet „download once”) în ``validation/data``,
aplică filtrele din preînregistrare (istoric, lichiditate, goluri, ``backtest_universe.validate_close``) și scrie:

* ``validation/work/universe_final.csv`` — instrumentele păstrate (cu motivul pentru cele scoase);
* ``validation/out/data_quality.md`` — raportul de calitate (splituri, valori lipsă, goluri, salturi mari, dividende).

Rulare: ``python validation/data.py`` (cu rețea la prima rulare; apoi din cache).
"""

from __future__ import annotations

import argparse
import logging
import math
import sys
import time
from dataclasses import asdict, dataclass

import pandas as pd

from vconfig import (BIG_MOVE, CACHE_DIR, DEFAULT_WINDOW, EVENT_START, HISTORY_START, HORIZONS, LIQUIDITY_MIN,
                     MAX_GAP_DAYS, OUT_DIR, UNIVERSE_CSV, WORK_DIR)

from backtest_universe import validate_close  # noqa: E402
from pipeline import build_data_manager  # noqa: E402

log = logging.getLogger("validation.data")
#: Ultima bară folosită: ziua dinaintea descărcării (bara zilei curente poate fi incompletă).
DATA_END = pd.Timestamp("2026-10-28")
FINAL_CSV = WORK_DIR / "universe_final.csv"
QUALITY_MD = OUT_DIR / "data_quality.md"


@dataclass
class Quality:
    symbol: str
    kind: str
    region: str
    first: str = ""
    last: str = ""
    bars: int = 0
    missing_ohlc: int = 0
    bad_range: int = 0  # High < Low sau Close în afara [Low, High]
    zero_volume: int = 0
    max_gap_days: int = 0
    liquidity: float = math.nan
    big_moves: int = 0
    max_abs_return: float = math.nan
    adj_jumps: int = 0  # zile în care factorul Adj Close / Close sare > 2% (dividende mari / splituri)
    dividends: int = 0
    kept: bool = False
    reason: str = ""


def load_frame(manager, symbol: str) -> pd.DataFrame:  # type: ignore[no-untyped-def]
    """Cadrul OHLC + Adj Close + Volume al simbolului, până la :data:`DATA_END` inclusiv."""
    frame = manager.load(symbol).frame
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    return frame.loc[:DATA_END]


def check(symbol: str, kind: str, region: str, frame: pd.DataFrame, n_dividends: int) -> Quality:
    q = Quality(symbol, kind, region)
    if frame.empty:
        q.reason = "fără date"
        return q
    q.first, q.last, q.bars = str(frame.index[0].date()), str(frame.index[-1].date()), len(frame)
    used = frame.loc[HISTORY_START:]
    ohlc = used[["Open", "High", "Low", "Close"]]
    q.missing_ohlc = int(ohlc.isna().any(axis=1).sum())
    q.bad_range = int(((used["High"] < used["Low"]) | (used["Close"] > used["High"] * (1 + 1e-9))
                       | (used["Close"] < used["Low"] * (1 - 1e-9))).sum())
    q.zero_volume = int((used["Volume"].fillna(0) <= 0).sum())
    gaps = used.index.to_series().diff().dt.days.dropna()
    q.max_gap_days = int(gaps.max()) if len(gaps) else 0
    last_year = used.loc[DATA_END - pd.Timedelta(days=365):]
    q.liquidity = float((last_year["Volume"] * last_year["Close"]).median())
    adj = used["Adj Close"].astype(float)
    r = adj.pct_change().dropna()
    q.big_moves = int((r.abs() > BIG_MOVE).sum())
    q.max_abs_return = float(r.abs().max()) if len(r) else math.nan
    factor = (used["Adj Close"] / used["Close"]).astype(float)
    q.adj_jumps = int((factor.pct_change().abs() > 0.02).sum())
    q.dividends = n_dividends

    reasons = []
    if frame.index[0] > HISTORY_START:
        reasons.append(f"istoric de la {q.first} (> {HISTORY_START.date()})")
    if not (q.liquidity >= LIQUIDITY_MIN):
        reasons.append(f"lichiditate {q.liquidity:,.0f} < {LIQUIDITY_MIN:,.0f}")
    if q.max_gap_days > MAX_GAP_DAYS:
        reasons.append(f"gol de {q.max_gap_days} zile")
    longest = max(HORIZONS.values()) / 252
    v = validate_close(symbol, frame["Adj Close"], EVENT_START, DATA_END, DEFAULT_WINDOW, longest)
    if v.reason:
        reasons.append(f"validate_close: {v.reason}")
    q.kept = not reasons
    q.reason = "; ".join(reasons)
    return q


def build(universe: pd.DataFrame, offline: bool = False) -> list[Quality]:
    manager = build_data_manager(CACHE_DIR, "1d")
    if offline:
        manager = build_data_manager(CACHE_DIR, "1d")
    out: list[Quality] = []
    for row in universe.itertuples(index=False):
        t0 = time.time()
        try:
            frame = load_frame(manager, row.symbol)
            try:
                divs = manager.load_dividends(row.symbol)
                n_div = int(len(divs.series.loc[HISTORY_START:DATA_END])) if divs is not None else 0
            except Exception as exc:  # noqa: BLE001 - dividendele lipsă nu opresc verificarea
                log.warning("%s: dividende indisponibile (%s)", row.symbol, exc)
                n_div = 0
            q = check(row.symbol, row.kind, row.region, frame, n_div)
        except Exception as exc:  # noqa: BLE001 - un simbol eșuat nu oprește universul
            q = Quality(row.symbol, row.kind, row.region, reason=f"eroare: {type(exc).__name__}: {exc}")
        out.append(q)
        log.info("%s: %s (%.1f s)", row.symbol, "păstrat" if q.kept else f"scos — {q.reason}", time.time() - t0)
    return out


def write(results: list[Quality]) -> pd.DataFrame:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    table = pd.DataFrame([asdict(q) for q in results])
    table.to_csv(FINAL_CSV, index=False)
    kept = table[table.kept]
    lines = [
        "# Calitatea datelor — universul validării (misiunea 9)",
        "",
        f"Sursa: Yahoo prin `DataManager`-ul aplicației (cache separat `validation/data/`, ignorat de git). Ultima bară "
        f"folosită: {DATA_END.date()} (ziua dinaintea descărcării). Filtrele sunt cele din `PREREGISTRATION.md` (3).",
        "",
        f"- Candidați: **{len(table)}**; păstrați: **{len(kept)}** "
        f"({int((kept.kind == 'stock').sum())} acțiuni, {int((kept.kind == 'etf').sum())} ETF-uri; "
        f"{int((kept.region == 'US').sum())} SUA, {int((kept.region == 'EU').sum())} Europa).",
        f"- Bare cu OHLC lipsă (după {HISTORY_START.date()}): {int(table.missing_ohlc.sum())}; bare cu High < Low sau "
        f"Close în afara [Low, High]: {int(table.bad_range.sum())}; zile cu volum 0: {int(table.zero_volume.sum())}.",
        f"- Zile cu |randament ajustat| > {BIG_MOVE:.0%}: {int(table.big_moves.sum())} "
        f"(instrumente: {', '.join(table.loc[table.big_moves > 0, 'symbol']) or 'niciunul'}).",
        f"- Salturi ale factorului Adj Close / Close > 2% (dividende mari, splituri): {int(table.adj_jumps.sum())}; "
        f"dividende înregistrate: {int(table.dividends.sum())}.",
        "- **Survivorship bias:** universul e ales după componența și notorietatea de azi; instrumentele delistate sau "
        "prăbușite lipsesc.",
        "",
        "## Scoase",
        "",
    ]
    dropped = table[~table.kept]
    lines += [f"- `{r.symbol}`: {r.reason}" for r in dropped.itertuples()] or ["- niciunul"]
    lines += ["", "## Toate instrumentele", "",
              "| Simbol | Tip | Regiune | Prima bară | Bare | Gol max (zile) | Lichiditate (mediană) | Salturi > 40% | "
              "Randament max | Salturi Adj | Dividende | Păstrat |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in table.itertuples():
        lines.append(f"| {r.symbol} | {r.kind} | {r.region} | {r.first} | {r.bars} | {r.max_gap_days} | "
                     f"{r.liquidity:,.0f} | {r.big_moves} | {r.max_abs_return:.1%} | {r.adj_jumps} | {r.dividends} | "
                     f"{'da' if r.kept else 'nu'} |")
    QUALITY_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return table


class _NoNetwork:
    """Provider care refuză orice descărcare: după etapa 1, validarea citește doar cache-ul (rezultate reproductibile)."""

    name = "offline"

    def fetch(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("validarea citește doar cache-ul (validation/data/cache)")

    def fetch_dividends(self, symbol: str):  # type: ignore[no-untyped-def]
        return None


def offline_manager():  # type: ignore[no-untyped-def]
    """``DataManager`` peste cache-ul validării, fără rețea (cache-ul e considerat mereu proaspăt)."""
    from data_manager import DataManager, DataManagerConfig

    return DataManager(DataManagerConfig(cache_dir=CACHE_DIR, interval="1d", max_age_hours=1e9), [_NoNetwork()])


def kept_symbols() -> pd.DataFrame:
    """Universul final (după filtre), din ``validation/work/universe_final.csv``."""
    table = pd.read_csv(FINAL_CSV)
    return table[table.kept].reset_index(drop=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--limit", type=int, default=None, help="doar primele N simboluri (încercare)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    universe = pd.read_csv(UNIVERSE_CSV)
    if args.limit:
        universe = universe.head(args.limit)
    table = write(build(universe))
    print(f"păstrați {int(table.kept.sum())} din {len(table)}; raport: {QUALITY_MD}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
