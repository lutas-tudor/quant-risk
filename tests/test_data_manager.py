"""Teste pentru data_manager (fără rețea: provider fals + CSV)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from data_manager import (
    CsvProvider,
    DataManager,
    DataManagerConfig,
    InvalidDataError,
    ProviderError,
    SymbolNotFoundError,
    clean_ohlcv,
    to_yahoo_symbol,
)
from risk_engine import RiskEngine, RiskEngineConfig


class FakeProvider:
    """Serie deterministă; ``n`` controlează câte bare sunt „disponibile"."""

    name = "fake"

    def __init__(self, n: int = 300) -> None:
        rng = np.random.default_rng(5)
        idx = pd.bdate_range("2023-01-02", periods=500)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, len(idx))))
        self._base = pd.DataFrame(
            {"Open": close * 0.998, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1e6},
            index=idx,
        )
        self.n = n
        self.adj = 1.0
        self.fail = False
        self.empty = False
        self.calls: list[pd.Timestamp | None] = []

    def fetch(self, symbol, start, end, interval):
        self.calls.append(start)
        if self.fail:
            raise ProviderError("serviciu indisponibil")
        if self.empty:
            return pd.DataFrame()
        df = self._base.iloc[: self.n].copy()
        df["Adj Close"] = df["Close"] * self.adj
        if start is not None:
            df = df[df.index >= pd.Timestamp(start)]
        return df


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def env(tmp_path):
    prov = FakeProvider()
    clock = Clock()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache", history_start="2000-01-01"), [prov], clock)
    return dm, prov, clock


def test_download_once_then_cache_hits(env):
    dm, prov, _ = env
    first = dm.load("TEST.US")
    assert first.source == "fake" and not first.stale and len(first.frame) == 300
    assert len(prov.calls) == 1
    second = dm.load("TEST.US")
    assert second.source == "cache" and len(prov.calls) == 1
    info = dm.cache_info("TEST.US")
    assert info is not None and info.rows == 300 and info.provider == "fake" and info.path.exists()


def test_slice_is_inclusive_and_validates(env):
    dm, _, _ = env
    df = dm.get_ohlcv("TEST.US", start="2023-03-01", end="2023-03-31")
    assert df.index.min() >= pd.Timestamp("2023-03-01") and df.index.max() <= pd.Timestamp("2023-03-31")
    with pytest.raises(ValueError):
        dm.get_ohlcv("TEST.US", start="2024-01-01", end="2023-01-01")
    with pytest.raises(InvalidDataError):
        dm.get_ohlcv("TEST.US", start="1999-01-01", end="1999-02-01")
    with pytest.raises(ValueError):
        dm.get_ohlcv("  ")


def test_incremental_update_appends_only_new_bars(env):
    dm, prov, clock = env
    dm.load("TEST.US")
    prov.n = 320
    clock.now += timedelta(hours=13)
    res = dm.load("TEST.US")
    assert res.source == "fake" and len(res.frame) == 320
    assert prov.calls[-1] is not None and prov.calls[-1] > pd.Timestamp("2023-01-02")  # nu e descărcare completă
    assert res.frame.index.is_unique and res.frame.index.is_monotonic_increasing


def test_not_expired_does_not_hit_provider(env):
    dm, prov, clock = env
    dm.load("TEST.US")
    clock.now += timedelta(hours=1)
    dm.load("TEST.US")
    assert len(prov.calls) == 1


def test_adjustment_change_triggers_full_redownload(env):
    dm, prov, clock = env
    dm.load("TEST.US")
    prov.adj = 0.97  # dividend: toate Adj Close se modifică
    clock.now += timedelta(hours=13)
    res = dm.load("TEST.US")
    assert prov.calls[-1] == pd.Timestamp("2000-01-01")
    ratio = (res.frame["Adj Close"] / res.frame["Close"]).round(6)
    assert (ratio == 0.97).all()  # serie consistentă, fără „cusătură" între vechi și nou


def test_stale_fallback_when_provider_down(env):
    dm, prov, clock = env
    dm.load("TEST.US")
    prov.fail = True
    clock.now += timedelta(hours=13)
    res = dm.load("TEST.US")
    assert res.stale and res.warning and len(res.frame) == 300


def test_no_cache_and_provider_down_raises(env):
    dm, prov, _ = env
    prov.fail = True
    with pytest.raises(ProviderError):
        dm.load("NEW.US")


def test_unknown_symbol_raises(env):
    dm, prov, _ = env
    prov.empty = True
    with pytest.raises(SymbolNotFoundError):
        dm.load("NOPE.US")


def test_no_new_bars_refreshes_timestamp_only(env):
    dm, prov, clock = env
    dm.load("TEST.US")
    before = dm.cache_info("TEST.US").fetched_at
    prov.empty = True  # weekend / fără bare noi
    clock.now += timedelta(hours=13)
    res = dm.load("TEST.US")
    assert not res.stale and len(res.frame) == 300
    assert dm.cache_info("TEST.US").fetched_at > before


def test_force_refresh_and_clear_cache(env):
    dm, prov, _ = env
    dm.load("TEST.US")
    dm.load("TEST.US", force_refresh=True)
    assert len(prov.calls) == 2
    assert dm.clear_cache("TEST.US") == 2
    assert dm.cache_info("TEST.US") is None


def test_corrupt_cache_is_redownloaded(env):
    dm, prov, _ = env
    dm.load("TEST.US")
    dm.cache_info("TEST.US").path.write_bytes(b"not parquet")
    res = dm.load("TEST.US")
    assert res.source == "fake" and len(res.frame) == 300 and len(prov.calls) == 2


def test_get_close_feeds_risk_engine(env):
    dm, _, _ = env
    report = RiskEngine(RiskEngineConfig(mc_paths=300, seed=1)).analyze(dm.get_ohlcv("TEST.US"))
    assert report.n_returns == 299
    assert dm.get_close("TEST.US").name == "Adj Close"


def test_clean_ohlcv_handles_messy_input():
    idx = pd.to_datetime(
        ["2024-01-03", "2024-01-02", "2024-01-02", "2024-01-04", "2024-01-05"]
    ).tz_localize("America/New_York")
    raw = pd.DataFrame(
        {
            ("Open", "X"): [10.0, 9.0, 9.5, 10.0, 11.0],
            ("High", "X"): [10.5, 9.1, 9.4, 9.0, 11.2],  # High < Close pe rândul 4
            ("Low", "X"): [9.8, 8.9, 9.0, 9.5, 10.8],
            ("Close", "X"): [10.2, 9.0, 9.2, 10.5, -1.0],  # preț negativ → eliminat
            ("Volume", "X"): [100, None, 200, 300, 400],
        },
        index=idx,
    )
    raw.columns = pd.MultiIndex.from_tuples(raw.columns)
    df = clean_ohlcv(raw)
    assert list(df.columns) == ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    assert df.index.tz is None and df.index.is_monotonic_increasing and df.index.is_unique
    assert len(df) == 3  # un duplicat și un preț negativ eliminate
    assert (df["High"] >= df[["Open", "Close"]].max(axis=1)).all()
    assert (df["Low"] <= df[["Open", "Close"]].min(axis=1)).all()
    assert (df["Adj Close"] == df["Close"]).all() and df["Volume"].notna().all()


def test_clean_ohlcv_rejects_bad_input():
    with pytest.raises(InvalidDataError):
        clean_ohlcv(pd.DataFrame())
    with pytest.raises(InvalidDataError):
        clean_ohlcv(pd.DataFrame({"Open": [1.0]}, index=pd.to_datetime(["2024-01-02"])))


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("AAPL.US", "AAPL"),
        ("sap.de", "SAP.DE"),
        ("VOD.UK", "VOD.L"),
        ("CDR.PL", "CDR.WA"),
        ("VOD.L", "VOD.L"),
        ("^GSPC", "^GSPC"),
        ("BTC-USD", "BTC-USD"),
        ("EURUSD=X", "EURUSD=X"),
    ],
)
def test_symbol_mapping(symbol, expected):
    assert to_yahoo_symbol(symbol) == expected


def test_symbol_map_override():
    assert to_yahoo_symbol("QRGLD", {"qrgld": "QRG=F"}) == "QRG=F"


def test_csv_provider_with_manager(tmp_path):
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    idx = pd.bdate_range("2024-01-01", periods=60)
    pd.DataFrame(
        {"Date": idx.strftime("%Y-%m-%d"), "Open": 10.0, "High": 11.0, "Low": 9.0, "Close": np.linspace(10, 12, 60), "Volume": 5}
    ).to_csv(csv_dir / "mine.csv", index=False)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [CsvProvider(csv_dir)])
    res = dm.load("MINE")
    assert res.source == "csv" and len(res.frame) == 60
    with pytest.raises(SymbolNotFoundError):
        dm.load("MISSING")


def test_provider_chain_falls_through(tmp_path):
    bad = FakeProvider()
    bad.fail = True
    bad.name = "bad"
    good = FakeProvider()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path), [bad, good])
    assert dm.load("X.US").source == "fake"


def test_cache_dir_accepts_str(tmp_path):
    cfg = DataManagerConfig(cache_dir=str(tmp_path / "c"))
    assert cfg.cache_dir == tmp_path / "c"
    dm = DataManager(cfg, [FakeProvider()])
    assert len(dm.get_ohlcv("S.US")) == 300


def test_config_validation(tmp_path):
    with pytest.raises(ValueError):
        DataManagerConfig(interval="5m")
    with pytest.raises(ValueError):
        DataManagerConfig(overlap_bars=1)
    with pytest.raises(ValueError):
        DataManagerConfig(history_start="not-a-date")
