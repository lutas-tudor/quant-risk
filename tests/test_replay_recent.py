"""Rejucarea istorică: blocul separat „Intrări recente (fără fereastră completă)” și fraza despre un episod ieșit din
comun. Serii construite cu rezultat cunoscut, în ambele metode (pe închideri / intraday)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from data_manager import DataManager, DataManagerConfig
from history_replay import RECENT_CAVEAT, ReplaySetup, episode_line, recent_lines, recent_table, replay
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

N, H, JUMP = 60, 20, 50  # intrări complete 0..39; recente 40..58 (din 1 în 1); saltul la bara 50
SETUP = ReplaySetup(target_pct=0.05, stop_pct=0.05, horizon_bars=H, step=1)


def frames(after: float, low_at_jump: float | None = None, open_at_jump: float | None = None
           ) -> tuple[pd.Series, pd.DataFrame]:
    """Închideri 100 până la bara 49, apoi ``after`` (constant); opțional Low/Open diferite la bara 50."""
    idx = pd.bdate_range("2020-01-01", periods=N)
    close = np.r_[np.full(JUMP, 100.0), np.full(N - JUMP, after)]
    frame = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close}, index=idx)
    frame.loc[idx[0], "High"] = 100.5  # date intraday reale (altfel modul intraday revine la închideri)
    if low_at_jump is not None:
        frame.loc[idx[JUMP], "Low"] = low_at_jump
    if open_at_jump is not None:
        frame.loc[idx[JUMP], "Open"] = open_at_jump
    return pd.Series(close, index=idx, name="Adj Close"), frame


@pytest.mark.parametrize("mode", ["close", "intraday"])
def test_recent_entries_target_stop_and_open(mode: str) -> None:
    for after, expected in ((106.0, (10, 0)), (94.0, (0, 10)), (100.0, (0, 0))):
        close, frame = frames(after)
        r = replay(close, SETUP, ohlc=frame, levels_mode=mode)
        rec = r.recent
        assert r.levels_mode == mode and rec is not None and rec.levels_mode == mode
        assert rec.n == 19 and (rec.min_bars, rec.max_bars) == (1, 19)
        assert (rec.n_target, rec.n_stop) == expected
        assert rec.n_open == 19 - sum(expected) and rec.open_return_median == pytest.approx(0.0)
        assert rec.first_entry == close.index[40] and rec.last_entry == close.index[58]
        assert r.full.n == 40  # tabelul principal: doar intrările cu fereastră completă (0..39)


def test_intraday_touch_resolves_recent_entries_that_close_mode_leaves_open() -> None:
    close, frame = frames(100.0, low_at_jump=94.0)  # bara 50 atinge stopul intraday, dar închide la 100
    by_close = replay(close, SETUP, ohlc=frame, levels_mode="close").recent
    by_bars = replay(close, SETUP, ohlc=frame, levels_mode="intraday").recent
    assert (by_close.n_stop, by_close.n_open) == (0, 19)
    assert (by_bars.n_stop, by_bars.n_open) == (10, 9)  # intrările 40..49 văd bara 50; 50..58 nu


def test_recent_block_is_labelled_and_kept_out_of_the_main_table() -> None:
    close, frame = frames(94.0)
    r = replay(close, SETUP, ohlc=frame, levels_mode="close")
    lines = recent_lines(r)
    assert lines[1] == RECENT_CAVEAT and "NU sunt comparabile" in RECENT_CAVEAT and "nu sunt incluse" in RECENT_CAVEAT
    assert "rezolvate la țintă: 0, la stop: 10; încă deschise: 9" in lines[0]  # misiunea 17 (A13-30)
    assert "randamentul curent median al celor deschise: +0,0%" in lines[0]
    head, rows = recent_table(r)
    assert rows == [["19", "0", "10", "9", "+0,0%"]] and head[0] == "Intrări recente"
    # aceleași date fără ultimele bare: tabelul principal nu depinde de blocul recent
    trimmed = replay(close.iloc[:-1], SETUP, ohlc=frame.iloc[:-1], levels_mode="close")
    assert trimmed.full.n == 39 and trimmed.recent.n == 19


def test_episode_line_threshold_both_sides() -> None:
    start, end = pd.Timestamp("2025-10-21"), pd.Timestamp("2026-10-20")
    line = episode_line(-0.4608, start, end)
    assert line == ("În fereastra de risc (21.10.2025 → 20.10.2026) prețul a avut un drawdown maxim de -46,1% "
                    "(peste pragul de 30% pentru un episod ieșit din comun).")
    assert episode_line(-0.30, start, end) is None and episode_line(-0.29, start, end) is None
    assert episode_line(-0.3001, start, end) is not None and episode_line(None, start, end) is None


class CrashProvider:
    """Un istoric lung, apoi o scădere de ~45% în ultimul an (episod ieșit din comun)."""

    name = "crash"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(4)
        idx = pd.bdate_range("2016-01-01", periods=2700)
        r = rng.normal(0.0003, 0.011, len(idx))
        r[-200:-80] -= 0.005  # ~ −45% în ultimele luni
        close = 100 * np.exp(np.cumsum(r))
        df = pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                           "Adj Close": close, "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.mark.slow
def test_report_and_prompt_show_recent_block_and_episode(tmp_path: Path) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [CrashProvider()])
    p = float(manager.load("CR.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=200)
    res = run_full_analysis("CR.DE", manager, levels=TradeLevels(p, p * 1.2, p * 0.9), sim_config=sim_cfg,
                            risk_config=risk_cfg, out_dir=tmp_path, copy_prompt=False, sensitivity=False,
                            instrument=InstrumentConfig("shares"))
    assert res.risk.drawdown.max_drawdown < -0.30 and res.replay.recent.n > 0
    html = res.html_path.read_text(encoding="utf-8")
    for text in (html, res.prompt):
        assert "Intrări recente (fără fereastră completă)" in text and "NU sunt comparabile" in text
        assert "pentru un episod ieșit din comun" in text and "nu sunt incluse în aceste statistici" in text
