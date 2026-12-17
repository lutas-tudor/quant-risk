"""Misiunea 38 (E4, D7): o serie goală de dividende nu înlocuiește una validă când sursa a căzut.

yfinance 1.7.0 distinge eșecul (``Ticker.dividends`` = ``None``) de „fără dividende” (serie goală după un răspuns valid);
programul le trata la fel, scria seria goală peste cea bună și nu spunea nimic (EV-ul unui CFD își putea schimba semnul).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import data_manager
import i18n
import pipeline
import simulation
from data_manager import DataManager, DataManagerConfig, ProviderError, YFinanceProvider

ROOT = Path(__file__).resolve().parents[1]
#: Funcția reală (``conftest`` o înlocuiește în fiecare test, ca nimic să nu ajungă la Yahoo).
REAL_FETCH = YFinanceProvider.fetch_dividends
SYMBOL = "SAP.DE"
DIVS = pd.Series([1.0, 2.0], index=pd.to_datetime(["2025-11-14", "2026-05-15"]))


def _frame() -> pd.DataFrame:
    idx = pd.bdate_range("2020-01-06", "2026-10-30")
    c = 100 * np.exp(np.cumsum(np.random.default_rng(3).normal(0.0, 0.012, len(idx))))
    return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)


FRAME = _frame()


class Source:
    """Un provider cu prețuri și dividende; ``out`` = ce întoarce (sau ridică) la dividende."""

    name = "fals"

    def __init__(self) -> None:
        self.out: Any = DIVS
        self.calls = 0

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        return FRAME if start is None else FRAME[FRAME.index >= pd.Timestamp(start)]

    def fetch_dividends(self, symbol: str) -> Any:
        self.calls += 1
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


def _age(cache: Path) -> None:
    """Seria din cache devine veche (metadatele fără niciun câmp nou)."""
    meta = cache / f"{SYMBOL}__dividends.meta.json"
    data = json.loads(meta.read_text("utf-8"))
    data["fetched_at"] = "2026-01-01T00:00:00+00:00"
    meta.write_text(json.dumps(data), "utf-8")


def _world(tmp_path: Path, provider: Any, **config: Any) -> DataManager:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=None, **config), [provider])
    dm.load(SYMBOL)
    assert len(dm.load_dividends(SYMBOL).series) == 2
    _age(tmp_path / "c")
    return dm


def _on_disk(tmp_path: Path) -> int:
    return len(pd.read_parquet(tmp_path / "c" / f"{SYMBOL}__dividends.parquet"))


# --------------------------------------------------------------------------- #
# Providerul generic: o serie goală neconfirmată = eșec
# --------------------------------------------------------------------------- #
def test_an_unconfirmed_empty_series_does_not_replace_a_valid_one(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    source = Source()
    dm = _world(tmp_path, source)
    source.out, before = pd.Series(dtype=float), source.calls
    with caplog.at_level("WARNING", logger="data_manager"):
        got = [dm.load_dividends(SYMBOL) for _ in range(3)]
    assert all(g is not None and list(g.series) == [1.0, 2.0] and g.stale and g.warning for g in got)
    assert _on_disk(tmp_path) == 2
    assert source.calls == before + 1  # memoria eșecurilor (M37): o singură cerere
    note = str(i18n.t("data_manager.load_dividends.dividendele_nu_s", symbol=SYMBOL, errors="§")).split("§")[0]
    assert sum(note in r.getMessage() for r in caplog.records) == 1
    dm.forget_failures(SYMBOL)  # un clic nou încearcă din nou
    source.out = DIVS
    assert not dm.load_dividends(SYMBOL).stale


def test_an_all_zero_column_is_an_explicit_no_dividends(tmp_path: Path) -> None:
    source = Source()
    dm = _world(tmp_path, source)
    source.out = pd.Series(0.0, index=FRAME.index[-5:])
    got = dm.load_dividends(SYMBOL)
    assert got is not None and got.series.empty and not got.stale and _on_disk(tmp_path) == 0


def test_a_raised_error_keeps_the_series_and_is_logged_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    source = Source()
    dm = _world(tmp_path, source)
    source.out = ProviderError("jos")
    with caplog.at_level("WARNING", logger="data_manager"):
        got = dm.load_dividends(SYMBOL)
        dm.load_dividends(SYMBOL)
    assert got.stale and len(got.series) == 2
    note = str(i18n.t("data_manager.load_dividends.dividendele_nu_s", symbol=SYMBOL, errors="§")).split("§")[0]
    assert sum(note in r.getMessage() for r in caplog.records) == 1


def test_an_old_cache_without_new_fields_behaves_as_before(tmp_path: Path) -> None:
    source = Source()
    _world(tmp_path, source)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", max_age_hours=1e9), [source])
    before = source.calls
    got = dm.load_dividends(SYMBOL)
    assert got.source == "cache" and not got.stale and len(got.series) == 2 and source.calls == before


# --------------------------------------------------------------------------- #
# Yahoo (yfinance fals): None = eșec; serie goală după un răspuns valid = fără dividende
# --------------------------------------------------------------------------- #
class Ticker:
    mode = "ok"

    def __init__(self, symbol: str) -> None:
        self._price_history = types.SimpleNamespace(_history_metadata=None)

    def history(self, **kwargs: Any) -> pd.DataFrame:
        self._price_history._history_metadata = {"currency": "EUR"}
        start = kwargs.get("start")
        return FRAME if start is None else FRAME[FRAME.index >= pd.Timestamp(start)]

    @property
    def dividends(self) -> Any:
        answered = Ticker.mode in ("ok", "empty", "no_quotes")
        self._price_history._history_metadata = {"currency": "EUR"} if answered else {"YF repair?": False}
        return {"ok": DIVS, "empty": pd.Series(dtype=float), "old_empty": pd.Series(dtype=float), "none": None,
                "no_quotes": None}[Ticker.mode]


@pytest.fixture()
def yahoo(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = types.ModuleType("yfinance")
    fake.Ticker = Ticker  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    monkeypatch.setattr(YFinanceProvider, "fetch_dividends", REAL_FETCH)
    Ticker.mode = "ok"


def _yahoo(reachable: bool) -> YFinanceProvider:
    return YFinanceProvider(retries=1, sleep=lambda s: None, reachable=lambda: reachable)


@pytest.mark.parametrize("mode,reachable", [("none", False), ("none", True), ("no_quotes", True), ("old_empty", False),
                                            ("old_empty", True)])
def test_a_yahoo_failure_keeps_the_valid_series(tmp_path: Path, yahoo: None, mode: str, reachable: bool) -> None:
    dm = _world(tmp_path, _yahoo(reachable))
    Ticker.mode = mode
    got = dm.load_dividends(SYMBOL)
    assert got is not None and len(got.series) == 2 and got.stale and _on_disk(tmp_path) == 2


def test_an_explicit_empty_answer_of_yahoo_is_accepted(tmp_path: Path, yahoo: None) -> None:
    dm = _world(tmp_path, _yahoo(True))
    Ticker.mode = "empty"
    got = dm.load_dividends(SYMBOL)
    assert got is not None and got.series.empty and not got.stale and _on_disk(tmp_path) == 0
    again = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=None), [_yahoo(False)])
    assert again.load_dividends(SYMBOL).source == "cache"  # „fără dividende” rămâne un rezultat valid, din cache


def test_without_a_cache_a_failure_writes_nothing(tmp_path: Path, yahoo: None) -> None:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=None), [_yahoo(False)])
    dm.load(SYMBOL)
    Ticker.mode = "none"
    assert dm.load_dividends(SYMBOL) is None
    assert not (tmp_path / "c" / f"{SYMBOL}__dividends.parquet").exists()


_CANARY = """
import copy, json, logging, socket, sys
def _deny(*a, **k):
    raise OSError("network blocked")
socket.socket.connect = _deny
socket.socket.connect_ex = _deny
socket.getaddrinfo = _deny
import curl_cffi.requests.session as _cs
_cs.Session.request = _deny
sys.path.insert(0, {root!r})
import yfinance as yf
yf.set_tz_cache_location({cache!r})
logging.getLogger("yfinance").setLevel(logging.CRITICAL)
import source_probe as sp
import data_manager as dm

class Data:
    def __init__(self, answer):
        self.answer = answer
    def get(self, url, params=None, timeout=None, **k):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer
    cache_get = get

class Answer:
    text = "{{}}"
    def __init__(self, data):
        self.data = data
    def json(self):
        return copy.deepcopy(self.data)

ok = sp._chart()
paid = copy.deepcopy(ok)
t0 = paid["chart"]["result"][0]["timestamp"][1]
paid["chart"]["result"][0]["events"] = {{"dividends": {{str(t0): {{"amount": 0.5, "date": t0}}}}}}
missing = {{"chart": {{"result": None, "error": {{"code": "Not Found", "description": "No data found"}}}}}}
cases = {{"none_paid": Answer(ok), "paid": Answer(paid), "not_found": Answer(missing), "offline": OSError("offline")}}
out = {{}}
class T(yf.Ticker):
    pass
for name, answer in cases.items():
    def make(symbol, answer=answer):
        tk = T(symbol)
        tk._tz, tk._data = sp.TZ, Data(answer)
        return tk
    real, yf.Ticker = yf.Ticker, make
    provider = dm.YFinanceProvider(retries=1, sleep=lambda s: None, reachable=lambda: name != "offline")
    try:
        out[name] = len(provider.fetch_dividends(sp.SYMBOL))
    except dm.ProviderError as exc:
        out[name] = type(exc).__name__
    finally:
        yf.Ticker = real
print(json.dumps(out))
"""


def test_the_installed_yfinance_still_tells_a_failure_from_no_dividends(tmp_path: Path) -> None:
    """Canar pe yfinance REAL (proces separat, fără rețea): dacă semnalul se schimbă într-o versiune nouă, testul pică."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    code = _CANARY.format(root=str(ROOT), cache=str(tmp_path / "tz"))
    done = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=180)
    assert done.returncode == 0, done.stderr[-2000:]
    assert json.loads(done.stdout.strip().splitlines()[-1]) == {
        "none_paid": 0, "paid": 1, "not_found": "ProviderError", "offline": "SourceUnavailableError"}


# --------------------------------------------------------------------------- #
# Analiza: aceleași cifre ca înainte de cădere, și nota
# --------------------------------------------------------------------------- #
def _analysis(tmp_path: Path, manager: DataManager, name: str) -> Any:
    from broker import load_broker, resolve_instrument_config
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    res = resolve_instrument_config(SYMBOL, load_broker("example", ROOT / "brokers"), kind="cfd")
    last = float(FRAME["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=200, seed=5)
    return run_full_analysis(SYMBOL, manager, levels=TradeLevels(None, last * 1.2, last * 0.9), capital=10_000.0,
                             sim_config=sim, risk_config=risk, out_dir=tmp_path / name, copy_prompt=False,
                             instrument=res.config, cost_sources=res, replay=False, sensitivity=False, data_age=False)


def test_an_analysis_with_the_source_down_keeps_its_figures_and_says_so(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    import alerts

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    source = Source()
    dm = _world(tmp_path, source)
    fresh = _analysis(tmp_path, dm, "a")
    note = str(i18n.t("alerts.match.dividends_stale"))
    assert not any(note in str(n) for n in fresh.notices)
    _age(tmp_path / "c")
    source.out = pd.Series(dtype=float)
    down = _analysis(tmp_path, dm, "b")
    h = fresh.execution.stats[next(iter(fresh.execution.stats))]["1y"]
    k = down.execution.stats[next(iter(down.execution.stats))]["1y"]
    assert (k.ev_eur, k.net_median, k.prob_closeout) == (h.ev_eur, h.net_median, h.prob_closeout)
    found = [a for a in down.alerts.items if a.key == "dividends_stale"]
    assert len(found) == 1 and found[0].severity == alerts.INFO
    text = str(found[0].text)
    assert i18n.date(DIVS.index[-1].date()) in text and "jos" not in text and "fals" not in text
    assert down.prompt.count(note) == 1
    assert down.html_path.read_text(encoding="utf-8").count(note) == 1


def test_the_scan_row_says_that_the_dividends_are_not_updated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scan
    from broker import load_broker
    from instrument import InstrumentConfig

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    source = Source()
    dm = _world(tmp_path, source)
    source.out = pd.Series(dtype=float)
    settings = scan.ScanSettings(n_paths=200, horizons={"1y": 1.0}, models=("gbm",),
                                 broker=load_broker("example", ROOT / "brokers"),
                                 instrument=InstrumentConfig("cfd"),
                                 target_pct=0.2, stop_pct=0.1)
    row = scan.analyze_scan_item(scan.ScanItem("SAP.DE", "SAP.DE", "SAP.DE"), dm, settings)
    assert isinstance(row, scan.ScanRow), row
    note = str(i18n.t("alerts.match.dividends_stale"))
    assert sum(note in str(n) for n in row.notes) == 1


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_note_is_plain_and_in_both_languages(lang: str) -> None:
    got = data_manager.DividendSeries(DIVS, "cache", stale=True, warning="x (detalii brute)")
    with i18n.using(lang):
        text = str(pipeline.dividends_stale_notice(got))
        assert "detalii" not in text and str(i18n.date(DIVS.index[-1].date())) in text
        assert text.startswith(str(i18n.t("alerts.match.dividends_stale")))
        assert pipeline.dividends_stale_notice(data_manager.DividendSeries(DIVS, "cache")) is None
        assert pipeline.dividends_stale_notice(None) is None


# --------------------------------------------------------------------------- #
# Revizuirea E4: seria salvată incompletă, folderul CSV lipsă, nota după ce se folosește chiar
# --------------------------------------------------------------------------- #
def _frame_with_dividend(amount: float = 6.0, ex: str = "2026-05-15") -> pd.DataFrame:
    """Prețuri ajustate cu un dividend (Adj Close / Close sare la data ex-dividend)."""
    frame = FRAME.copy()
    prev = frame["Close"].iloc[frame.index.get_loc(pd.Timestamp(ex)) - 1]
    frame.loc[frame.index < pd.Timestamp(ex), "Adj Close"] *= 1 - amount / prev
    return frame


def _applied(dm: DataManager, frame: pd.DataFrame) -> tuple[Any, str | None]:
    from broker import load_broker, resolve_instrument_config
    from currency import QuoteCurrency

    res = resolve_instrument_config(SYMBOL, load_broker("example", ROOT / "brokers"), kind="cfd")
    sim, _ = pipeline.build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=200, seed=5)
    out = pipeline.apply_dividends(None, dm, SYMBOL, frame, res.config, res, QuoteCurrency("EUR"), sim, 1.0)
    return out[0], out[-1]


def test_a_saved_series_that_misses_a_dividend_shown_by_the_prices_is_not_a_zero_yield(tmp_path: Path) -> None:
    """Plătitor anual: seria salvată se oprește la 2025, prețurile arată dividendul din 2026 — nu „0% din sursă”."""
    source = Source()
    source.out = pd.Series([6.0, 6.0], index=pd.to_datetime(["2024-05-15", "2025-05-15"]))
    dm = _world(tmp_path, source)
    frame = _frame_with_dividend()
    source.out = pd.Series(dtype=float)
    div, note = _applied(dm, frame)
    assert div.source == "estimat" and div.value == pytest.approx(6.0 / float(frame["Close"].iloc[-1]), rel=0.02)
    assert note is not None and "prețul ajustat" in str(note)  # i18n: date
    # martor: fără niciun dividend nou în prețuri, seria salvată se folosește
    div, note = _applied(dm, FRAME)
    assert div.source == "numerar" and "seria salvată" in str(note)  # i18n: date


def test_the_note_says_the_series_is_used_only_when_it_is(tmp_path: Path) -> None:
    source = Source()
    source.out = pd.Series([90.0, 90.0], index=pd.to_datetime(["2025-12-15", "2026-05-15"]))  # peste 15% din preț: respinsă
    dm = _world(tmp_path, source)
    source.out = pd.Series(dtype=float)
    div, note = _applied(dm, FRAME)
    assert div.source != "numerar" and note is not None and "Se folosește seria salvată" not in str(note)  # i18n: date


def test_a_missing_csv_folder_keeps_the_saved_dividends(tmp_path: Path) -> None:
    from data_manager import CsvProvider

    folder = tmp_path / "csv"
    folder.mkdir()
    FRAME.rename_axis("Date").reset_index().to_csv(folder / f"{SYMBOL}.csv", index=False)
    DIVS.rename("Dividends").rename_axis("Date").reset_index().to_csv(folder / CsvProvider.dividends_file(SYMBOL), index=False)
    dm = _world(tmp_path, CsvProvider(folder))
    folder.rename(tmp_path / "mutat")
    got = dm.load_dividends(SYMBOL)
    assert got is not None and got.stale and len(got.series) == 2


def test_a_row_without_a_date_is_not_a_dividend(tmp_path: Path) -> None:
    from data_manager import CsvProvider

    folder = tmp_path / "csv"
    folder.mkdir()
    FRAME.rename_axis("Date").reset_index().to_csv(folder / f"{SYMBOL}.csv", index=False)
    (folder / CsvProvider.dividends_file(SYMBOL)).write_text("Date,Dividends\n2025-11-14,1.0\n2026-05-15,2.0\n,3.0\n",
                                                             encoding="utf-8")
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=None), [CsvProvider(folder)])
    dm.load(SYMBOL)
    got = dm.load_dividends(SYMBOL)
    assert list(got.series) == [1.0, 2.0] and got.series.index.notna().all()
