"""Misiunea 15 — corecțiile din audit, lotul B: datele (``out/audit_m13/REGISTRU.md``, A13-08 … A13-11).

Fiecare test reproduce constatarea din registru (id-ul în nume), în română și în engleză acolo unde e text. Fără
rețea: yfinance e înlocuit cu un modul fals, socket-urile sunt blocate, prețurile sunt sintetice (aceeași construcție
ca ``out/audit_m13/robust/make_csv.py``, câte un defect pe fișier).
"""

from __future__ import annotations

import datetime as dt
import socket
import sys
import types
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import repo_layout

import data_quality as dq
import i18n
from data_manager import (CsvProvider, DataManager, DataManagerConfig, SourceUnavailableError, SymbolNotFoundError,
                          YFinanceProvider, source_reachable)
from i18n import t

LANGS = ["ro", "en"]
END = pd.Timestamp("2026-10-23")  # vineri, ca în make_csv.py


# --------------------------------------------------------------------------- #
# CSV-urile sintetice ale auditului (make_csv.py), câte un defect
# --------------------------------------------------------------------------- #
def _series(n: int, start: str, freq: str = "B", seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=n, freq=freq)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.015, n)))
    op = close * np.exp(rng.normal(0, 0.005, n))
    hi = np.maximum(op, close) * (1 + np.abs(rng.normal(0, 0.0075, n)))
    lo = np.minimum(op, close) * (1 - np.abs(rng.normal(0, 0.0075, n)))
    return pd.DataFrame({"Date": idx.strftime("%Y-%m-%d"), "Open": op, "High": hi, "Low": lo, "Close": close,
                         "Volume": 1_000_000})


def make_csvs(directory: Path) -> dict[str, pd.DataFrame]:
    """BASE, SPLIT (1:10 neajustat), SPIKE (×5 o zi), GAP (130 de bare lipsă), ZERO (0 și −3), WKND (zilnic pe
    calendar), OLD (se oprește în 2024) — în ``directory``."""
    n = 1800
    start = (END - pd.offsets.BDay(n - 1)).strftime("%Y-%m-%d")
    base = _series(n, start)
    out = {"BASE.DE": base}
    split = base.copy()
    for c in ("Open", "High", "Low", "Close"):
        split.loc[n // 2:, c] = split.loc[n // 2:, c] / 10
    out["SPLIT.DE"] = split
    spike = base.copy()
    spike.loc[1500, ["Open", "High", "Low", "Close"]] *= 5
    out["SPIKE.DE"] = spike
    out["GAP.DE"] = base.drop(index=range(900, 1030)).reset_index(drop=True)
    zero = base.copy()
    zero.loc[1000, "Close"] = 0.0
    zero.loc[1001, "Close"] = -3.0
    out["ZERO.DE"] = zero
    out["WKND.DE"] = _series(1800, (END - pd.Timedelta(days=1799)).strftime("%Y-%m-%d"), freq="D")
    out["BTC-EUR"] = _series(2400, (END - pd.Timedelta(days=2399)).strftime("%Y-%m-%d"), freq="D", seed=11)
    out["OLD.DE"] = _series(1500, "2019-01-02")
    directory.mkdir(parents=True, exist_ok=True)
    for name, df in out.items():
        df.to_csv(directory / f"{name}.csv", index=False, float_format="%.4f")
    return out


@pytest.fixture(scope="module")
def csv_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("csv")
    make_csvs(d)
    return d


def manager_for(csv_dir: Path, tmp: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [CsvProvider(csv_dir)])


# --------------------------------------------------------------------------- #
# A13-08 — fără internet: „sursă de date indisponibilă”, nu „instrument negăsit”
# --------------------------------------------------------------------------- #
class _FakeTicker:
    def __init__(self, behaviour: str) -> None:
        self.behaviour = behaviour

    def history(self, **_: object) -> pd.DataFrame:
        if self.behaviour == "raise":
            raise RuntimeError("Failed to perform, curl: (7) Failed to connect to query2.finance.yahoo.com:443")
        return pd.DataFrame()  # yfinance fără rețea: fusul orar lipsește → tabel gol („possibly delisted”)


def fake_yfinance(monkeypatch: pytest.MonkeyPatch, behaviour: str) -> None:
    module = types.ModuleType("yfinance")
    module.Ticker = lambda symbol: _FakeTicker(behaviour)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "yfinance", module)


def block_sockets(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """Orice conexiune eșuează (ca fără internet); întoarce lista încercărilor (gazdă, port)."""
    tried: list[tuple[str, int]] = []

    def refuse(address: tuple[str, int], *args: object, **kwargs: object) -> socket.socket:
        tried.append(address)
        raise OSError("network is unreachable (blocked in the test)")

    monkeypatch.setattr(socket, "create_connection", refuse)
    return tried


def offline_manager(tmp: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [YFinanceProvider(sleep=lambda s: None)])


@pytest.mark.parametrize("behaviour", ["empty", "raise"])
@pytest.mark.parametrize("lang", LANGS)
def test_a13_08_offline_symbol_is_source_unavailable_not_unknown(behaviour: str, lang: str, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: proxy mort → „ADS.DE: nicio dată returnată (simbol inexistent …)” / „instrument negăsit”."""
    fake_yfinance(monkeypatch, behaviour)
    tried = block_sockets(monkeypatch)
    with i18n.using(lang):
        with pytest.raises(SourceUnavailableError) as info:
            offline_manager(tmp_path).load("ADS.DE")
        expected = str(t("data_manager.fetch.sursa_indisponibila", detail="")).split(":")[0]
    assert tried, "sursa trebuie verificată cu o conexiune"
    assert expected in str(info.value)
    assert not isinstance(info.value, SymbolNotFoundError)


def test_a13_08_source_that_answers_without_data_is_still_not_found(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """„Negăsit” doar când sursa a răspuns fără date."""
    fake_yfinance(monkeypatch, "empty")
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"),
                          [YFinanceProvider(sleep=lambda s: None, reachable=lambda: True)])
    with pytest.raises(SymbolNotFoundError):
        manager.load("NOSUCH.DE")


def test_a13_08_the_probe_goes_through_the_configured_https_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """yfinance trece prin proxy-ul HTTPS: un proxy oprit = fără internet, chiar dacă Yahoo s-ar putea atinge direct."""
    tried = block_sockets(monkeypatch)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert source_reachable() is False
    assert tried == [("127.0.0.1", 9)]


@pytest.mark.parametrize("lang", LANGS)
def test_a13_08_adding_a_symbol_offline_says_source_unavailable(lang: str, tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    import services

    fake_yfinance(monkeypatch, "empty")
    block_sockets(monkeypatch)
    with i18n.using(lang):
        with pytest.raises(services.SymbolLookupError) as info:
            services.check_symbol(offline_manager(tmp_path), "ADS.DE")
        expected = str(t("services.check_symbol.sursa_indisponibila", symbol="ADS.DE"))
        not_found = str(t("data_manager.not_found_message.instrument_negasit_nicio", sym="", alias="", t=""))[:15]
    assert str(info.value) == expected
    assert not info.value.not_found and not_found not in str(info.value)


@pytest.mark.parametrize("lang", LANGS)
def test_a13_08_exchange_rate_offline_says_source_unavailable(lang: str, tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: „cursul USDEUR=X nu e disponibil (… simbol inexistent sau sursă indisponibilă)”."""
    import fx

    fake_yfinance(monkeypatch, "empty")
    block_sockets(monkeypatch)
    with i18n.using(lang):
        with pytest.raises(fx.FxError) as info:
            fx.fx_for("AAPL.US", offline_manager(tmp_path))
        start = str(t("fx.fx_for.sursa_indisponibila", pair="USDEUR=X", hint="")).split(";")[0]
    assert str(info.value).startswith(start)


@pytest.mark.parametrize("lang", LANGS)
def test_a13_08_friendly_error_is_the_network_one(lang: str) -> None:
    from errors import friendly

    with i18n.using(lang):
        f = friendly(SourceUnavailableError("ADS.DE: yfinance: …"))
        assert f.kind == "retea" and f.title == t("errors.retea.title")


# --------------------------------------------------------------------------- #
# A13-09 — calitatea datelor: salturi, lacune, weekend, rânduri eliminate
# --------------------------------------------------------------------------- #
def _notices(symbol: str, csv_dir: Path, tmp: Path, lang: str) -> list[str]:
    loaded = manager_for(csv_dir, tmp).load(symbol)
    with i18n.using(lang):
        return [str(x) for x in dq.quality_notices(symbol, loaded.frame, 5.0, loaded.dropped)]


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("symbol, key, needle", [
    ("SPLIT.DE", "data_jump", "÷"),
    ("SPIKE.DE", "data_jump", "×"),
    ("GAP.DE", "data_gap", None),
    ("WKND.DE", "data_weekend", None),
    ("ZERO.DE", "data_dropped", None),
])
def test_a13_09_each_synthetic_defect_gets_its_warning(symbol: str, key: str, needle: str | None, lang: str,
                                                       csv_dir: Path, tmp_path: Path) -> None:
    """Defectul: split 1:10, salt +400%, lacună de 6 luni, weekend la o acțiune .DE și prețuri ≤ 0 treceau tăcut."""
    import alerts

    found = _notices(symbol, csv_dir, tmp_path, lang)
    with i18n.using(lang):
        keys = [alerts.classify(x)[0] for x in found]
    assert key in keys, found
    if needle:
        assert any(needle in x for x in found), found


def test_a13_09_clean_series_has_no_data_warning(csv_dir: Path, tmp_path: Path) -> None:
    assert _notices("BASE.DE", csv_dir, tmp_path, "ro") == []


def test_a13_09_dates_and_counts_are_given(csv_dir: Path, tmp_path: Path) -> None:
    frame = manager_for(csv_dir, tmp_path).load("SPLIT.DE").frame
    [(day, factor)] = dq.jumps(frame, 5.0)
    assert factor == pytest.approx(0.1, rel=0.05) and day == frame.index[900]
    gap_frame = manager_for(csv_dir, tmp_path).load("GAP.DE").frame
    [(a, b, missing)] = dq.gaps(gap_frame, 5.0)
    assert missing == 130 and (a, b) == (gap_frame.index[899], gap_frame.index[900])
    loaded = manager_for(csv_dir, tmp_path).load("ZERO.DE")
    assert len(loaded.dropped) == 2  # prețul 0 și cel negativ, păstrate în metadatele cache-ului
    assert manager_for(csv_dir, tmp_path).load("ZERO.DE").dropped == loaded.dropped  # și din cache


def test_a13_09_thresholds_are_the_documented_ones() -> None:
    assert dq.JUMP_LOG == pytest.approx(np.log(3)) and dq.GAP_BUSINESS_DAYS == 10
    idx = pd.bdate_range("2026-01-05", periods=40)
    frame = pd.DataFrame({"Adj Close": 100.0}, index=idx.delete(range(10, 20)))  # exact 10 zile lucrătoare lipsă
    assert dq.gaps(frame, 5.0) == []
    frame = pd.DataFrame({"Adj Close": 100.0}, index=idx.delete(range(10, 21)))  # 11
    assert [g[2] for g in dq.gaps(frame, 5.0)] == [11]
    prices = pd.Series([100.0, 299.0, 100.0, 301.0], index=idx[:4])  # ×2,99 nu; ×3,01 da
    assert [round(f, 2) for _, f in dq.jumps(pd.DataFrame({"Adj Close": prices}), 5.0)] == [3.01]


# --------------------------------------------------------------------------- #
# A13-10 — date vechi: „înșală” peste 5 zile lucrătoare, „blochează” peste 30 de zile
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("now, expected", [
    ("2026-10-30", None),  # 5 zile lucrătoare după vineri 23.10
    ("2026-11-02", "stale"),  # 6
    ("2026-11-22", "stale"),  # 30 de zile calendaristice
    ("2026-11-23", "expired"),  # 31
])
def test_a13_10_age_thresholds(now: str, expected: str | None) -> None:
    import alerts

    text = dq.age_notice(END, dt.date.fromisoformat(now))
    if expected is None:
        assert text is None
        return
    key, severity = alerts.classify(str(text))
    assert key == f"data_{expected}"
    assert severity == (alerts.BLOCKS if expected == "expired" else alerts.MISLEADS)


@pytest.mark.parametrize("lang", LANGS)
def test_a13_10_two_year_old_data_block_the_decision_with_the_last_bar_date(lang: str, csv_dir: Path,
                                                                            tmp_path: Path,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: OLD.DE cu ultima bară în 2024 analizat în 2026 fără niciun avertisment."""
    import plain_summary
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    monkeypatch.setenv(dq.TODAY_ENV, "2026-11-01")
    monkeypatch.delenv(dq.DATA_AGE_ENV)  # vârsta prețurilor pornită
    manager = manager_for(csv_dir, tmp_path)
    last = manager.load("OLD.DE").frame
    price = float(last["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=200, seed=1)
    with i18n.using(lang):
        res = run_full_analysis("OLD.DE", manager, levels=TradeLevels(None, price * 1.2, price * 0.9),
                                sim_config=sim, risk_config=risk, out_dir=tmp_path / "out", copy_prompt=False,
                                replay=False, sensitivity=False, bootstrap_check=False)
        alert = res.alerts.get("data_expired")
        assert alert is not None and alert.severity == "blocks"
        assert i18n.date(last.index[-1].date()) in alert.text
        reason = str(plain_summary.blocked_reason("data_expired"))
        assert reason in res.plain_summary.text
        assert i18n.date(last.index[-1].date()) in res.html_path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# A13-09 — avertismentele nu schimbă nicio cifră
# --------------------------------------------------------------------------- #
def test_a13_09_warnings_do_not_change_the_figures(csv_dir: Path, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    def once(sub: str) -> dict:
        manager = manager_for(csv_dir, tmp_path / sub)
        price = float(manager.load("SPLIT.DE").frame["Close"].iloc[-1])
        sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, seed=3)
        res = run_full_analysis("SPLIT.DE", manager, levels=TradeLevels(None, price * 1.2, price * 0.9),
                                sim_config=sim, risk_config=risk, out_dir=tmp_path / sub / "out", copy_prompt=False,
                                replay=False, sensitivity=False, bootstrap_check=False)
        hs = [m.horizons["3m"] for m in res.simulation.models.values()]
        return {"p5": [h.percentiles for h in hs], "loss": [h.prob_loss for h in hs],
                "tf": [h.prob_target_first for h in hs], "keys": [a.key for a in res.alerts.items]}

    with_checks = once("a")
    monkeypatch.setattr(dq, "quality_notices", lambda *a, **k: [])
    without = once("b")
    assert "data_jump" in with_checks["keys"] and "data_jump" not in without["keys"]
    assert {k: with_checks[k] for k in ("p5", "loss", "tf")} == {k: without[k] for k in ("p5", "loss", "tf")}


# --------------------------------------------------------------------------- #
# A13-11 — cripto și seriile cu bare în weekend: 365 de bare pe an; moneda din sufix
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("symbol, ppy", [("BTC-USD", 365), ("BTC-EUR", 365), ("ETH-USDT", 365), ("SAP.DE", 252),
                                         ("AAPL.US", 252), ("^GSPC", 252), ("EURUSD=X", 252), ("BRK-B", 252)])
def test_a13_11_periods_from_the_symbol(symbol: str, ppy: int) -> None:
    from pipeline import periods_per_year_for

    assert periods_per_year_for(symbol) == ppy
    assert periods_per_year_for(symbol, override=52) == 52


def test_a13_11_periods_from_the_data(csv_dir: Path, tmp_path: Path) -> None:
    from pipeline import periods_per_year_for

    manager = manager_for(csv_dir, tmp_path)
    assert periods_per_year_for("WKND.DE", frame=manager.load("WKND.DE").frame) == 365
    assert periods_per_year_for("BASE.DE", frame=manager.load("BASE.DE").frame) == 252
    stray = manager.load("BASE.DE").frame.copy()
    stray.index = stray.index.where(np.arange(len(stray)) != len(stray) - 5, stray.index[-5] + pd.Timedelta(days=1))
    assert periods_per_year_for("BASE.DE", frame=stray.sort_index()) == 252  # un rând rătăcit nu e o serie pe calendar


@pytest.mark.parametrize("symbol, code", [("BTC-EUR", "EUR"), ("BTC-USD", "USD"), ("BRK-B", "USD"),
                                          ("ETH-USDT", None), ("^IXIC", None), ("AUDUSD=X", None),  # misiunea 30: ^GSPC / EURUSD=X sunt legate de XTB (USD); exemplele de monedă necunoscută: simboluri nelegate
                                          # misiunea 33: legăturile vin din presetul XTB (exclus din export)
                                          pytest.param("^GSPC", "USD", marks=repo_layout.needs_preset),
                                          pytest.param("EURUSD=X", "USD", marks=repo_layout.needs_preset)])
def test_a13_11_currency_from_the_suffix(symbol: str, code: str | None) -> None:
    """Defectul: BTC-EUR „monedă necunoscută … ca și cum 1 unitate = 1 EUR”; BRK-B „monedă necunoscută”."""
    from currency import detect_currency

    assert detect_currency(symbol).code == code


def test_a13_11_btc_eur_analysis_uses_365_bars_and_calendar_years(csv_dir: Path, tmp_path: Path) -> None:
    """analyze.py: „1y” = 365 de bare, volatilitatea anualizată cu √365, calibrarea pe 5 ani calendaristici, swap-ul pe
    o zi calendaristică pe bară; ``120d`` rămâne 120 de bare. Înainte: 252 (≈ 8 luni, √252, swap ×1,45)."""
    import analyze

    captured = {}
    original = analyze.run_full_analysis

    def keep(*a, **k):  # type: ignore[no-untyped-def]
        captured["res"] = original(*a, **k)
        return captured["res"]

    manager = manager_for(csv_dir, tmp_path)
    price = float(manager.load("BTC-EUR").frame["Close"].iloc[-1])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
        mp.setattr(analyze, "run_full_analysis", keep)
        code = analyze.main(["BTC-EUR", "--target", f"{price * 1.2:.4f}", "--stop", f"{price * 0.9:.4f}",
                             "--instrument", "cfd", "--financing-rate", "0.0365", "--capital", "10000",
                             "--paths", "200", "--horizons", "1y,120d", "--no-replay", "--no-clipboard",
                             "--no-journal", "--out-dir", str(tmp_path / "out")])
    assert code == 0
    res = captured["res"]
    cfg = res.simulation.config
    assert cfg.periods_per_year == 365 and cfg.horizon_steps() == {"1y": 365, "120d": 120}
    assert res.risk.periods_per_year == 365
    assert res.execution is not None and res.execution.plan.daily_financing == pytest.approx(0.0365 / 365)
    assert res.currency.code == "EUR" and res.alerts.get("currency") is None
    n_cal = int(res.simulation.calibration["n_returns"])
    assert 5 * 365 - 5 <= n_cal <= 5 * 365 + 5  # 5 ani calendaristici de bare zilnice


def test_a13_11_stocks_keep_252_bars_in_every_entry_point(csv_dir: Path, tmp_path: Path) -> None:
    """Referințele (acțiuni / ETF / CFD obișnuite) nu se schimbă: aceleași bare pe an ca înainte."""
    from pipeline import build_configs, with_periods

    sim, risk = build_configs(periods_per_year=252, horizons={"1y": 1.0, "120d": 120 / 252}, n_paths=100)
    assert with_periods(sim, risk, 252) == (sim, risk)
    sim365, _ = with_periods(sim, risk, 365)
    assert sim365.horizon_steps() == {"1y": 365, "120d": 120}
    assert replace(sim365, periods_per_year=252, horizons=sim.horizons) == sim
