"""M37: constatările revizuirii adversariale (runda 1), fiecare cu testul care pica înainte."""
from __future__ import annotations

import datetime as dt
import json
import re
import tempfile
import types
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import i18n
import source_probe
from tools import installer, snapshot_run

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# r1 — E1 / E2
# --------------------------------------------------------------------------- #
def test_r1_a_failing_check_of_the_probe_itself_is_not_a_changed_yfinance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(ROOT / "nu-exista-folderul"))  # folderul temporar inutilizabil
    result = source_probe.probe()
    assert result.status == "error", result


def test_r1_a_changed_structure_still_gives_missing() -> None:
    def after(tk: Any) -> None:
        tk._price_history = types.SimpleNamespace()

    if source_probe.probe().status == "absent":
        pytest.skip("yfinance lipsește din mediu")
    # conftest înlocuiește yfinance cu un modul care refuză orice cerere: structura lui nu e cea așteptată
    assert source_probe.probe(after=after).status in ("missing", "error")


@pytest.mark.parametrize("fresh", [False, True])
def test_r1_the_doctor_test_does_not_depend_on_the_interpreter(fresh: bool, monkeypatch: pytest.MonkeyPatch,
                                                               tmp_path: Path) -> None:
    """Un interpretor fără mediu (CI): linia canarului apare doar când mediul aplicației există."""
    fake = types.SimpleNamespace(app=tmp_path, root=tmp_path, home=tmp_path / "home", log=tmp_path / "log.txt",
                                 python=tmp_path / ("python.exe" if not fresh else "lipseste.exe"), uv=None)
    if not fresh:
        fake.python.write_text("x", encoding="utf-8")
    monkeypatch.setattr(installer.sys, "prefix", installer.sys.base_prefix)
    monkeypatch.setattr(installer, "program_version", lambda app: "x")
    monkeypatch.setattr(installer, "package_lines", lambda places: [])
    monkeypatch.setattr(installer, "is_installed", lambda places: True)
    lines = installer.doctor_lines(fake, {}, url_check=lambda u: "ok", currency_check=lambda: "missing")
    text = i18n.t("data_manager.source_currency_unavailable")
    assert any(text in line for line in lines) is (not fresh)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r1_the_doctor_text_does_not_promise_less_time_than_the_canary_may_take(lang: str) -> None:
    text = str(i18n.tr(lang, "installer.doctor.verific_calculatorul_pyt")).lower()
    assert "un minut ..." not in text and "at most a minute" not in text


def test_r1_a_mistyped_data_folder_is_an_error_not_an_empty_new_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "cache").mkdir()
    with pytest.raises(SystemExit):
        snapshot_run.main(["--cache-dir", str(tmp_path / "cache"), "--out", str(tmp_path / "out"), "--name", "X",
                           "--data-dir", str(tmp_path / "gresit"), "--", "X.DE"])
    assert not (tmp_path / "gresit").exists()


def test_r1_the_reference_run_keeps_the_chosen_language(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Limba aleasă (language.txt al utilizatorului) nu se pierde în folderul de date gol al rulării."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "language.txt").write_text("en", encoding="utf-8")
    monkeypatch.setenv("QUANT_RISK_DATA_DIR", str(home))
    monkeypatch.delenv("QUANT_RISK_LANG", raising=False)
    i18n.init_cli()
    assert i18n.current() == "en"
    seen: list[str] = []

    import analyze

    def fake_main(argv: list[str]) -> int:
        i18n.init_cli()  # ca analyze.main: recitește limba din folderul de date
        seen.append(i18n.current())
        return 3

    monkeypatch.setattr(analyze, "main", fake_main)
    try:
        snapshot_run.run_one(tmp_path, tmp_path / "out", "X", ["X.DE"])
        assert seen == ["en"]
        assert i18n.current() == "en"  # și după rulare
    finally:
        i18n.set_language("ro")


# --------------------------------------------------------------------------- #
# r2 — E3 / E4
# --------------------------------------------------------------------------- #
class _Net:
    """Sursă falsă: SAP.DE și AAPL (USD), cu perechea USDEUR=X; ``down`` o oprește (sau doar perechea)."""

    name = "net"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.down: set[str] = set()

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        from data_manager import SourceUnavailableError

        self.calls.append(symbol)
        if symbol in self.down or "*" in self.down:
            raise SourceUnavailableError("fără internet")
        idx = pd.bdate_range("2021-01-01", "2026-10-30")
        base = 0.9 if symbol.endswith("=X") else 100.0
        rng = np.random.default_rng(len(symbol))
        close = base * np.exp(np.cumsum(rng.normal(0, 0.0001 if symbol.endswith("=X") else 0.01, len(idx))))
        close = close / close[-1] * base
        df = pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                           "Adj Close": close, "Volume": 1e6}, index=idx)
        if not symbol.endswith("=X") and symbol == "AAPL":
            df.attrs["source_currency"] = "USD"
        return df if start is None else df[df.index >= pd.Timestamp(start)]


class _Clock:
    def __init__(self) -> None:
        self.now = dt.datetime(2026, 10, 31, 12, 0, tzinfo=dt.timezone.utc)

    def __call__(self) -> dt.datetime:
        return self.now


def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    import services
    import simulation
    from data_manager import DataManager, DataManagerConfig
    from store import Store

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    paths = services.AppPaths(data_dir=tmp_path / "d", reports_dir=tmp_path / "r", instrument_toml=tmp_path / "i.toml",
                              brokers_dir=tmp_path / "b")
    net, clock = _Net(), _Clock()
    dm = DataManager(DataManagerConfig(cache_dir=paths.cache_dir, history_start="2020-01-01", overlap_bars=5),
                     [net], clock)
    return services, paths, net, clock, dm, Store(tmp_path / "d" / "w.sqlite")


def _params(services: Any) -> Any:
    return services.AnalysisParams(n_paths=200, horizons="3m", focus="3m", replay=False, sensitivity=False, journal=False,
                                   models=("gbm",))


def test_r2_a_requested_analysis_tries_the_exchange_rate_again_when_the_network_is_back(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from instrument import InstrumentConfig

    services, paths, net, clock, dm, store = _world(tmp_path, monkeypatch)
    p = float(dm.load("AAPL").frame["Close"].iloc[-1])
    item = store.add_item("AAPL", "shares", None, round(p * 1.15, 2), round(p * 0.93, 2), "", "now")
    net.down = {"USDEUR=X"}
    with pytest.raises(services.FxError):
        services.analyze_item(store, item, dm, paths, _params(services), InstrumentConfig("shares", spread_pct=0.001))
    net.down = set()
    net.calls.clear()
    clock.now += dt.timedelta(seconds=30)
    a = services.analyze_item(store, item, dm, paths, _params(services), InstrumentConfig("shares", spread_pct=0.001))
    assert "USDEUR=X" in net.calls  # cerută din nou, nu blocată trei minute
    assert a.result.execution.plan.fx_rate != 1.0


def test_r2_a_batch_with_several_setups_of_one_symbol_makes_one_attempt(tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    from instrument import InstrumentConfig

    services, paths, net, clock, dm, store = _world(tmp_path, monkeypatch)
    p = float(dm.load("SAP.DE").frame["Close"].iloc[-1])
    items = [store.add_item("SAP.DE", "shares", None, round(p * x, 2), round(p * 0.9, 2), "", "now")
             for x in (1.1, 1.2, 1.3)]
    clock.now += dt.timedelta(hours=13)  # cache expirat
    net.down, net.calls[:] = {"*"}, []
    out = services.analyze_many(store, items, dm, paths, _params(services),
                                {"shares": InstrumentConfig("shares", spread_pct=0.001)})
    assert len(out) == 3 and net.calls.count("SAP.DE") == 1  # o singură încercare în tot lotul


def test_r2_the_chart_retries_a_symbol_when_the_user_searches_it_again(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    from controller import AnalysisController
    from data_manager import DataManagerError
    from risk_engine import RiskEngineConfig

    _, _, net, _, dm, _ = _world(tmp_path, monkeypatch)
    ctl = AnalysisController(dm, RiskEngineConfig(mc_paths=200, seed=1), lookback_bars=60)
    net.down = {"*"}
    with pytest.raises(DataManagerError):
        ctl.load_symbol("SAP.DE")
    net.down = set()
    assert len(ctl.load_symbol("SAP.DE").frame) > 100  # a doua căutare încearcă din nou


def test_r2_a_redownload_that_also_brings_the_source_currency_is_still_a_data_change(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from instrument import InstrumentConfig

    services, paths, net, clock, dm, store = _world(tmp_path, monkeypatch)
    p = float(dm.load("SAP.DE").frame["Close"].iloc[-1])
    meta_path = paths.cache_dir / "SAP.DE__1d.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta.pop("currency", None)  # cache de dinainte de M36: fără moneda sursei
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    item = store.add_item("SAP.DE", "shares", None, round(p * 1.15, 2), round(p * 0.9, 2), "", "now")
    params, cfgs = _params(services), {"shares": InstrumentConfig("shares", spread_pct=0.001)}
    a = services.analyze_item(store, item, dm, paths, params, cfgs["shares"])

    class WithCurrency(_Net):
        def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
            df = super().fetch(symbol, start, end, interval)
            df.attrs["source_currency"] = "EUR"
            return df

    from data_manager import DataManager, DataManagerConfig

    fresh = DataManager(DataManagerConfig(cache_dir=paths.cache_dir, history_start="2020-01-01"), [WithCurrency()], clock)
    services.redownload(fresh, "SAP.DE")
    assert services.outdated_reason(a, item, params, None, cfgs, paths) == "data"
    # și o schimbare manuală de monedă e un parametru
    services.save_quote_currency(paths.data_dir, "SAP.DE", "USD")
    assert services.outdated_reason(a, item, params, None, cfgs, paths) == "params"


# --------------------------------------------------------------------------- #
# r3 — E5
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r3_the_scan_note_of_a_profile_does_not_claim_the_base_costs_and_level(lang: str) -> None:
    """Cu profil de broker fiecare rând are costurile și nivelul închiderii forțate ale lui: nota nu spune „50%” / „0%”."""
    import scan
    from broker import load_broker
    from instrument import InstrumentConfig

    profile = load_broker("example")
    settings = scan.ScanSettings(horizons={"3m": 0.25}, focus="3m", n_paths=200, broker=profile,
                                 instrument=InstrumentConfig("cfd"))
    with i18n.using(lang):
        note = str(scan._instrument_note(settings))
    assert "50%" not in note and "Spread: 0%" not in note
    assert profile.display_name in note
    with i18n.using(lang):  # fără profil: ca înainte, costurile configurației și regula brokerului
        plain = str(scan._instrument_note(scan.ScanSettings(horizons={"3m": 0.25}, focus="3m", n_paths=200,
                                                            instrument=InstrumentConfig("cfd"))))
    assert "50%" in plain


# --------------------------------------------------------------------------- #
# r4 — E6
# --------------------------------------------------------------------------- #
class _Cents(_Net):
    """Prețuri într-o monedă dată de sursă, cu perechile în cache."""

    def __init__(self, source: str, level: float = 2850.0) -> None:
        super().__init__()
        self.source, self.level = source, level

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        df = super().fetch(symbol, start, end, interval)
        if symbol.endswith("=X"):
            df[["Open", "High", "Low", "Close", "Adj Close"]] = 0.05
        else:
            scale = self.level / float(df["Close"].iloc[-1])
            for c in ("Open", "High", "Low", "Close", "Adj Close"):
                df[c] = df[c] * scale
            df.attrs["source_currency"] = self.source
        return df


def _run_cents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, symbol: str, source: str, row: str | None = None,
               level: float = 2850.0):  # type: ignore[no-untyped-def]
    import simulation
    from currency import resolve_currency
    from data_manager import DataManager, DataManagerConfig
    from fx import fx_for
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [_Cents(source, level)])
    last = float(dm.load(symbol).frame["Close"].iloc[-1])
    rc = resolve_currency(symbol, row, dm.cached_currency(symbol))
    fx = fx_for(symbol, dm, None, "EUR", currency=rc.quote)
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=200, seed=5)
    return run_full_analysis(symbol, dm, levels=TradeLevels(None, last * 1.15, last * 0.93), capital=10_000.0,
                             sim_config=sim, risk_config=risk, out_dir=tmp_path / "o", copy_prompt=False, fx=fx,
                             sensitivity=False, replay=False, data_age=False,
                             instrument=InstrumentConfig("shares", spread_pct=0.001)), rc


@pytest.mark.parametrize("symbol,source", [("ZZ.L", "USX"), ("ZZ.JO", "ZAc"), ("ZZ.DE", "CZK")])
def test_r4_the_blocking_warning_is_shown_even_when_a_rate_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 symbol: str, source: str) -> None:
    import alerts

    res, rc = _run_cents(tmp_path, monkeypatch, symbol, source)
    assert rc.unconverted == source
    found = [a for a in res.alerts.items if a.key == "currency_unconverted"]
    assert len(found) == 1 and found[0].severity == alerts.BLOCKS
    html = res.html_path.read_text(encoding="utf-8")
    assert "sunt aproximative" not in html and "EUR (fără conversie)" not in html  # nimic nu contrazice avertismentul


def test_r4_a_cents_code_next_to_a_row_is_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from currency import resolve_currency, unconverted_warning

    for source in ("USd", "EUr", "CAd", "AUd"):
        rc = resolve_currency("ZZ.US", "USD", source)
        assert rc.unconverted == source, source
        assert unconverted_warning("ZZ.US", rc) is not None
    # o formă scrisă normal („Eur”, „Usd”) rămâne o monedă, ca înainte
    from currency import QuoteCurrency, parse_currency, parse_manual

    for text, code in (("Eur", "EUR"), ("Usd", "USD"), ("Gbp", "GBP"), ("usd", "USD")):
        assert parse_currency(text) == QuoteCurrency(code)
        assert parse_manual(text) in ("EUR", "USD", "GBP")


def test_r4_a_row_with_a_subunit_code_never_prints_none(monkeypatch: pytest.MonkeyPatch) -> None:
    from currency import data_warning, mismatch_warning, resolve_currency

    for lang in ("ro", "en"):
        with i18n.using(lang):
            rc = resolve_currency("ZZ.L", "USX", "GBp")
            texts = [str(x) for x in (mismatch_warning("ZZ.L", rc), data_warning("ZZ.L", rc)) if x]
            assert not any("None" in x for x in texts), texts
            assert rc.unconverted == "USX"
            assert not rc.conflict and rc.data_conflicts == ()


def test_r4_the_methodology_points_to_the_blocking_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    res, _ = _run_cents(tmp_path, monkeypatch, "ZZ.JO", "ZAc")
    assert any(a.ref for a in res.alerts.items if a.key == "currency_unconverted")
    assert "sunt aproximative" not in res.prompt


def test_r4_scan_tells_the_unconverted_currency_also_when_the_quote_is_eur(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    import scan
    import simulation
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [_Cents("CZK", 100.0)])
    settings = scan.ScanSettings(horizons={"3m": 0.25}, focus="3m", n_paths=200, models=("gbm",), target_pct=0.1,
                                 stop_pct=0.05, instrument=InstrumentConfig("shares", spread_pct=0.001))
    row = scan.analyze_scan_item(scan.ScanItem("ZZ.DE", "ZZ.DE", "ZZ.DE"), dm, settings)
    assert any("CZK" in str(n) for n in row.notes), row.notes


# --------------------------------------------------------------------------- #
# r5 — E7
# --------------------------------------------------------------------------- #
class _NoDividends(_Net):
    def __init__(self) -> None:
        super().__init__()
        self.div_calls = 0

    def fetch_dividends(self, symbol: str) -> Any:
        from data_manager import ProviderError

        self.div_calls += 1
        raise ProviderError("dividendele nu se pot citi")


def test_r5_a_failing_dividend_source_is_asked_once_per_run(tmp_path: Path) -> None:
    from data_manager import DataManager, DataManagerConfig

    prov = _NoDividends()
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", history_start="2020-01-01"), [prov])
    dm.load("SAP.DE")
    results = [dm.load_dividends("SAP.DE") for _ in range(4)]
    assert prov.div_calls == 1 and all(r is None for r in results)
    dm.forget_failures()
    assert dm.load_dividends("SAP.DE") is None and prov.div_calls == 2


def test_r5_the_page_text_about_the_quote_also_names_compare() -> None:
    for lang, word in (("ro", "Comparare"), ("en", "Compare")):
        assert word in str(i18n.tr(lang, "app.quote_help")), lang


def test_r5_the_entry_mode_of_an_item_without_an_entry_is_market(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    services, paths, net, clock, dm, store = _world(tmp_path, monkeypatch)
    item = store.add_item("SAP.DE", "cfd", None, 130.0, 90.0, "", "now")
    stale = {services.MODE_KEY: "limit"}  # rămas din sesiune după ce intrarea a fost ștearsă
    assert services.typed_values(item, stale).entry_mode == "market"
    limit = store.add_item("SAP.DE", "cfd", 95.0, 130.0, 80.0, "", "now", entry_mode="limit")
    assert services.typed_values(limit, {}).entry_mode == "limit"
    assert services.typed_values(limit, {services.MODE_KEY: "market"}).entry_mode == "market"


def test_r5_the_scan_row_says_that_the_withholding_is_assumed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    import scan
    import simulation
    from broker import load_broker
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig

    class WithDividends(_Net):
        def fetch_dividends(self, symbol: str) -> Any:
            return pd.Series([1.0], index=pd.DatetimeIndex(["2026-06-15"])) if symbol == "AAPL" else None

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    brokers = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    (brokers / "example" / "platform.toml").write_text(
        '[confirmed]\nsource="test"\ndate=2026-10-01\nmargin_warning_level=1.0\n[dividend_withholding_shares]\n'
        'US={rate=0.15,status="presupus",source="test"}\n', encoding="utf-8")
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", history_start="2020-01-01"), [WithDividends()])
    dm.load("USDEUR=X")
    settings = scan.ScanSettings(horizons={"1y": 1.0}, focus="1y", n_paths=200, models=("gbm",), target_pct=0.1,
                                 stop_pct=0.05, instrument=InstrumentConfig("shares"), capital=10000.0,
                                 broker=load_broker("example", brokers))
    row = scan.analyze_scan_item(scan.ScanItem("AAPL", "AAPL", "AAPL"), dm, settings)
    assert isinstance(row, scan.ScanRow)
    assert any("presupus" in str(n) or "assumed" in str(n) for n in row.notes), row.notes


# --------------------------------------------------------------------------- #
# r6 — E8 (textul grilei) și r7 — E10 (egalitate la cuantila VaR)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r6_the_grid_text_is_true_for_the_sampled_bootstrap(lang: str) -> None:
    from levels_grid import GridCell, LevelsGrid, grid_lines

    grid = LevelsGrid("6m", 0.01, 100.0, (2.0,), (1.0,), (), {}, True, 100, sampled=True)
    del GridCell
    with i18n.using(lang):
        text = " ".join(str(x) for x in grid_lines(grid, {}))
    assert ("bootstrap" in text.lower()) and ("eșantion" in text or "sampled" in text)
    grid2 = LevelsGrid("6m", 0.01, 100.0, (2.0,), (1.0,), (), {}, True, 100, sampled=False)
    with i18n.using(lang):
        text2 = " ".join(str(x) for x in grid_lines(grid2, {}))
    assert "eșantion" not in text2 and "sampled Open" not in text2


def test_r7_a_tie_at_the_var_quantile_does_not_make_the_whole_window_the_tail() -> None:
    """240 de închideri plate și 12 zile de −5%…−20%: coada la 95% sunt 13 zile, nu toate cele 252."""
    from risk_engine import _tail_metrics

    r = np.concatenate([np.zeros(240), np.linspace(-0.05, -0.20, 12)])
    s = pd.Series(r, index=pd.bdate_range("2025-01-01", periods=len(r)))
    m = _tail_metrics(s, 0.95)
    assert m.n_tail_obs == 13 and m.var_hist == pytest.approx(0.0)
    worst = np.sort(r)[:13]
    assert m.cvar == pytest.approx(float(worst.mean()), rel=1e-12)
    assert m.cvar < -0.1


def test_r7_without_ties_the_tail_is_exactly_the_returns_at_or_below_the_var() -> None:
    from risk_engine import _tail_metrics

    for n in (20, 40, 60, 181, 252, 365, 1000):
        r = np.random.default_rng(n).standard_t(4, n) * 0.01
        m = _tail_metrics(pd.Series(r, index=pd.bdate_range("2020-01-01", periods=n)), 0.95)
        tail = r[r <= np.quantile(r, 0.05)]
        assert m.n_tail_obs == tail.size and m.cvar == pytest.approx(float(tail.mean()), rel=1e-12), n


# --------------------------------------------------------------------------- #
# Runda 2 — E4 / E5 / E6 / E7
# --------------------------------------------------------------------------- #
def _scan_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, symbol: str, kind: str, source: str | None = None,
              dividends: bool = True, platform: str = "") -> Any:
    import shutil

    import scan
    import simulation
    from broker import load_broker
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig

    class Source(_Net):
        def fetch(self, s: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
            df = super().fetch(s, start, end, interval)
            if source and not s.endswith("=X"):
                df.attrs["source_currency"] = source
            return df

        def fetch_dividends(self, s: str) -> Any:
            return pd.Series([2.0], index=pd.DatetimeIndex(["2026-06-15"])) if dividends else None

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    brokers = tmp_path / "brokers"
    if not brokers.exists():
        shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    if platform:
        (brokers / "example" / "platform.toml").write_text(platform, encoding="utf-8")
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", history_start="2020-01-01"), [Source()])
    settings = scan.ScanSettings(horizons={"1y": 1.0}, focus="1y", n_paths=200, models=("gbm",), target_pct=0.1,
                                 stop_pct=0.05, instrument=InstrumentConfig(kind), capital=10000.0,
                                 broker=load_broker("example", brokers))
    row = scan.analyze_scan_item(scan.ScanItem(symbol, symbol, symbol), dm, settings)
    assert isinstance(row, scan.ScanRow), row
    return row


def test_r7_the_scan_note_says_not_included_when_nothing_is_withheld(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    notes = [str(n) for n in _scan_row(tmp_path, monkeypatch, "AAPL", "shares").notes]  # nicio rată în profil: 0, neconfirmat
    assert any("NU includ" in n for n in notes), notes
    assert not any("includ o reținere" in n for n in notes), notes


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r7_the_scan_note_of_a_profile_is_true_for_shares_and_for_no_stop(lang: str) -> None:
    import scan
    from broker import load_broker
    from instrument import InstrumentConfig

    def note(kind: str, **kw: Any) -> str:
        settings = scan.ScanSettings(horizons={"3m": 0.25}, focus="3m", n_paths=200, broker=load_broker("example"),
                                     instrument=InstrumentConfig(kind), **kw)
        with i18n.using(lang):
            return str(scan._instrument_note(settings)).lower()

    words = {"ro": ("finanțar", "levier", "închiderii forțate"), "en": ("financing", "leverage", "close-out")}[lang]
    for kind in ("shares", "etf"):
        assert not any(w in note(kind) for w in words), note(kind)
    cfd = note("cfd")
    assert all(w in cfd for w in words)
    assert ("fără levier" if lang == "ro" else "without leverage") in cfd  # fără stop: 1× capitalul
    manual = note("cfd", broker_overrides={"spread_pct": 0.004}, broker_override_origin={"spread_pct": "linia de comandă"})
    assert ("0,4%" if lang == "ro" else "0.4%") in manual


def test_r7_the_scan_banner_does_not_call_approximate_what_the_row_calls_wrong(tmp_path: Path,
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    import scan

    row = _scan_row(tmp_path, monkeypatch, "ZZ.JO", "shares", source="ZAc", dividends=False)
    assert row.unconverted == "ZAc"
    for lang in ("ro", "en"):
        with i18n.using(lang):
            banner = str(scan._currency_note([row]))
        assert "ZAc" in banner and ("greșite" in banner or "wrong" in banner)
        assert "aproximative" not in banner and "approximate" not in banner


def test_r7_a_row_next_to_a_source_currency_that_is_not_converted_is_a_conflict() -> None:
    from currency import data_warning, resolve_currency

    for row, source in (("EUR", "CZK"), ("USD", "KRW")):
        rc = resolve_currency("SAP.DE" if row == "EUR" else "AAPL", row, source)
        assert rc.quote.code == row and rc.unconverted is None  # rândul decide, dar dezacordul se spune
        assert rc.data_conflicts == ("row_data",)
        text = str(data_warning("X", rc))
        assert source in text and row in text
    assert resolve_currency("SAP.DE", "EUR", "EUR").data_conflicts == ()
    assert resolve_currency("SAP.DE", "EUR", None).data_conflicts == ()


def test_r7_the_unconverted_code_is_named_everywhere_not_only_in_the_warning(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    res, rc = _run_cents(tmp_path, monkeypatch, "ZZ.JO", "ZAc")
    assert "ZAc" in rc.quote.label
    header = next(h for h in res.header if "Moned" in str(h.label))
    assert "ZAc" in str(header.value) and "necunoscut" not in str(header.value)
    warning = next(a.text for a in res.alerts.items if a.key == "currency_unconverted")
    assert "Un curs dat de tine nu se aplică" in str(warning)


def test_r7_exporting_the_csv_again_is_seen_at_the_next_run(tmp_path: Path) -> None:
    """Indicația pentru CSV („reexportă fișierul și rulează din nou”) chiar funcționează, și cu un cache proaspăt."""
    import os

    from data_manager import CsvProvider, DataManager, DataManagerConfig

    folder = tmp_path / "csv"
    folder.mkdir()
    path = folder / "TST.DE.csv"
    idx = pd.bdate_range("2024-01-02", periods=300)

    def write(factor: float) -> None:
        close = np.linspace(100, 120, 300)
        close[:150] *= factor
        pd.DataFrame({"Date": idx, "Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                      "Volume": 1e6}).to_csv(path, index=False)

    write(2.0)  # un split 2:1 neajustat
    cfg = DataManagerConfig(cache_dir=tmp_path / "c")
    dm = DataManager(cfg, [CsvProvider(folder)])
    first = dm.load("TST.DE").frame["Close"].iloc[0]
    assert dm.load("TST.DE").source == "cache" and dm.is_fresh("TST.DE")
    write(1.0)  # reexportat, corectat (aceeași oră: cache-ul e „proaspăt”)
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 5_000_000_000))
    assert not dm.is_fresh("TST.DE")
    again = dm.load("TST.DE")
    assert again.source == "csv" and again.frame["Close"].iloc[0] == pytest.approx(first / 2)
    assert DataManager(cfg, [CsvProvider(folder)]).load("TST.DE").source == "cache"  # apoi iar din cache
    path.unlink()  # fișierul șters: datele din cache rămân (ca înainte)
    assert dm.load("TST.DE").source == "cache"


# --------------------------------------------------------------------------- #
# r8 — runda 3: fișierul CSV recitit (memoria eșecurilor, amprenta, căile), moneda care nu se convertește (texte)
# --------------------------------------------------------------------------- #
def _csv_text(factor: float = 1.0) -> str:
    idx = pd.bdate_range("2024-01-02", periods=300)
    close = np.linspace(100, 120, 300) * factor
    return pd.DataFrame({"Date": idx, "Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                         "Volume": 1e6}).to_csv(index=False)


class _CsvFile:
    """Un CSV care se poate rescrie (fiecare scriere are o oră de modificare nouă) și numărul de citiri."""

    def __init__(self, tmp_path: Path) -> None:
        from data_manager import CsvProvider

        self.folder = tmp_path / "csv"
        self.folder.mkdir()
        self.path = self.folder / "TST.DE.csv"
        self.tick = 1_700_000_000
        self.reads = 0
        outer = self

        class Counting(CsvProvider):
            def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
                outer.reads += 1
                return super().fetch(symbol, start, end, interval)

        self.provider = Counting(self.folder)

    def write(self, text: str) -> None:
        import os

        self.path.write_text(text, encoding="utf-8")
        self.tick += 100
        os.utime(self.path, (self.tick, self.tick))


def _csv_manager(tmp_path: Path, file: _CsvFile) -> Any:
    from data_manager import DataManager, DataManagerConfig

    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [file.provider])


def test_r8_an_unreadable_new_file_is_read_once_until_it_changes_or_the_user_asks(tmp_path: Path,
                                                                                   caplog: pytest.LogCaptureFixture) -> None:
    file = _CsvFile(tmp_path)
    file.write(_csv_text())
    dm = _csv_manager(tmp_path, file)
    dm.load("TST.DE")
    file.write("fara,coloana\n1,2\n")  # reexportat greșit
    file.reads = 0
    with caplog.at_level("WARNING", logger="data_manager"):
        results = [dm.load("TST.DE") for _ in range(4)]
    assert all(r.stale and r.warning for r in results)  # avertismentul rămâne pe fiecare rezultat
    assert file.reads == 1, "fișierul stricat e recitit la fiecare încărcare"
    assert len([r for r in caplog.records if "TST.DE" in r.getMessage()]) == 1
    dm.forget_failures("TST.DE")  # o cerere explicită a utilizatorului
    assert dm.load("TST.DE").stale and file.reads == 2
    file.write(_csv_text(2.0))  # reexportat corect: se citește imediat, fără să aștepte memoria eșecului
    fixed = dm.load("TST.DE")
    assert not fixed.stale and file.reads == 3 and fixed.frame["Close"].iloc[0] == pytest.approx(200.0)
    assert dm.load("TST.DE").source == "cache"


def test_r8_a_folder_that_cannot_be_listed_does_not_stop_the_analysis(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    import services

    file = _CsvFile(tmp_path)
    file.write(_csv_text())
    dm = _csv_manager(tmp_path, file)
    before = dm.load("TST.DE").frame

    def denied(self: Any, symbol: str, suffix: str = ".csv") -> Path | None:
        raise PermissionError(13, "Permission denied", str(file.folder))

    monkeypatch.setattr(type(file.provider), "_find", denied)
    again = dm.load("TST.DE")
    assert len(again.frame) == len(before) and dm.is_fresh("TST.DE")
    assert services.reads_csv(dm, "ALT.DE") is False


def test_r8_the_errors_of_the_csv_never_show_a_full_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from data_manager import CsvProvider, ProviderError, SymbolNotFoundError
    from sanitize import PATH_RE

    folder = tmp_path / "folder privat"
    folder.mkdir()
    for name in ("TST.DE.csv", "TST.DE_dividends.csv"):
        (folder / name).write_text(_csv_text(), encoding="utf-8")
    provider = CsvProvider(folder)

    def denied(path: Any, *a: Any, **k: Any) -> Any:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(pd, "read_csv", denied)
    for call in (lambda: provider.fetch("TST.DE", None, None, "1d"), lambda: provider.fetch_dividends("TST.DE"),
                 lambda: provider.fetch("LIPSA.DE", None, None, "1d")):
        with pytest.raises((ProviderError, SymbolNotFoundError)) as err:
            call()
        text = str(err.value)
        assert str(tmp_path) not in text and not PATH_RE.search(text), text
        assert "TST.DE" in text or "LIPSA.DE" in text

    def no_listing(self: Any, symbol: str, suffix: str = ".csv") -> Path | None:
        raise PermissionError(13, "Permission denied", str(folder))

    monkeypatch.setattr(CsvProvider, "_find", no_listing)
    for call in (lambda: provider.fetch("TST.DE", None, None, "1d"), lambda: provider.fetch_dividends("TST.DE")):
        with pytest.raises(ProviderError) as err:
            call()
        assert str(tmp_path) not in str(err.value) and "TST.DE" in str(err.value)


def test_r8_a_file_rewritten_while_it_is_read_is_read_again(tmp_path: Path) -> None:
    """Amprenta = fișierul de DINAINTEA citirii: o rescriere în timpul ei nu se pierde."""
    file = _CsvFile(tmp_path)
    file.write(_csv_text())
    dm = _csv_manager(tmp_path, file)
    real = type(file.provider).fetch
    state = {"done": False}

    def racing(self: Any, symbol: str, start: Any, end: Any, interval: str) -> Any:
        out = real(self, symbol, start, end, interval)
        if not state["done"]:
            state["done"] = True
            file.write(_csv_text(2.0))  # exportul nou se termină imediat după citire
        return out

    type(file.provider).fetch = racing  # type: ignore[method-assign]
    assert dm.load("TST.DE").frame["Close"].iloc[0] == pytest.approx(100.0)
    assert not dm.is_fresh("TST.DE")
    assert dm.load("TST.DE").frame["Close"].iloc[0] == pytest.approx(200.0)
    assert dm.is_fresh("TST.DE")


def test_r8_a_scaled_price_is_not_labelled_with_the_subunit() -> None:
    """Cu ``--price-scale 0.01`` prețurile afișate nu mai sunt în „ZAc”: eticheta nu inventează o unitate."""
    from currency import resolve_currency

    quote = resolve_currency("ZZ.JO", None, "ZAc").quote
    assert quote.price_label(None) == "ZAc" and quote.price_label(1.0) == "ZAc"
    for scale in (0.01, 100.0):
        label = quote.price_label(scale)
        assert str(label) != "ZAc" and not str(label).startswith("ZAc"), label  # r9: „(preț ZAc × 0,01)”


@pytest.fixture()
def rows_dir(tmp_path: Path) -> Path:
    """Profilul EXEMPLU cu două rânduri inventate: în ZAR și într-o subunitate (``ZAC``)."""
    import shutil

    root = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", root / "example")
    csv = root / "example" / "instruments.csv"
    rows = [f"{sym},cfd,{cur},EXEMPLU fictiv / fictitious EXAMPLE,acțiuni,,25,0.002,,,,-0.00043,-0.00014,,"
            f"08:15 - 16:45 Lu - Vi,false,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values"
            for sym, cur in (("ZZQR.DE", "ZAR"), ("ZZQC.DE", "ZAC"))]
    csv.write_text(csv.read_text(encoding="utf-8").rstrip("\n") + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return root


def _currency_row(res: Any) -> Any:
    return next(p for p in res.provenance if p.field == "currency")


def test_r8_the_provenance_of_an_unconverted_currency_names_its_real_source(rows_dir: Path) -> None:
    from broker import load_broker, resolve_instrument_config

    prof = load_broker("example", rows_dir)
    manual = _currency_row(resolve_instrument_config("ZZQR.DE", prof, kind="cfd", quote_currency="ZZZ"))
    assert manual.origin == "manual" and "symbols.toml" in str(manual.detail)
    same = _currency_row(resolve_instrument_config("ZZQC.DE", prof, kind="cfd", quote_currency="ZAC"))
    assert same.origin == "manual" and "symbols.toml" in str(same.detail)  # și când e egală cu rândul
    row = _currency_row(resolve_instrument_config("ZZQC.DE", prof, kind="cfd"))
    assert row.origin == "csv" and "symbols.toml" not in str(row.detail) and "metadatele" not in str(row.detail)
    other = _currency_row(resolve_instrument_config("ZZQC.DE", prof, kind="shares"))
    assert other.origin == "csv" and "metadatele" not in str(other.detail), other.detail  # rândul CFD al aceluiași simbol
    source = _currency_row(resolve_instrument_config("ZZQR.DE", prof, kind="cfd", source_currency="ZAc"))
    assert source.origin == "implicit" and "metadatele" in str(source.detail)


@pytest.mark.parametrize("lang,unknown", [("ro", "nu e cunoscută"), ("en", "is not known")])
def test_r8_an_unconverted_currency_is_never_called_unknown(rows_dir: Path, lang: str, unknown: str) -> None:
    import display_currency as dcur
    from broker import load_broker, resolve_instrument_config
    from currency import QuoteCurrency, resolve_currency

    with i18n.using(lang):
        res = resolve_instrument_config("ZZQR.DE", load_broker("example", rows_dir), kind="cfd", source_currency="ZAc")
        fee = [str(w) for w in res.warnings if "ZZQR.DE" in str(w)]
        assert fee and any("ZAc" in w for w in fee)
        assert not any(unknown in w for w in fee), fee
        choice = dcur.instrument_display(resolve_currency("ZZ.JO", None, "ZAc").quote, None)
        assert choice.display is None and "ZAc" in str(dcur.reason_text(choice))
        assert "ZAc" in str(dcur.status_text(dcur.DisplayChoice.from_dict(choice.to_dict()), "instrument"))
        plain = dcur.instrument_display(QuoteCurrency(None), None)
        assert plain.reason == "unknown" and "ZAc" not in str(dcur.reason_text(plain))


# --------------------------------------------------------------------------- #
# r9 — runda 4: folderul CSV în texte, moneda neconvertită (rest), textul grilei, mecanica fără poziție
# --------------------------------------------------------------------------- #
def test_r9_the_csv_errors_do_not_name_the_folder_either(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Folderul poate fi chiar numele utilizatorului; jurnalul masca doar calea întreagă."""
    from data_manager import CsvProvider, ProviderError, SymbolNotFoundError

    folder = tmp_path / "Zzpopescu"
    folder.mkdir()
    provider = CsvProvider(folder)
    with pytest.raises(SymbolNotFoundError) as err:
        provider.fetch("LIPSA.DE", None, None, "1d")
    assert "LIPSA.DE.csv" in str(err.value) and "Zzpopescu" not in str(err.value)

    def denied(self: Any, symbol: str, suffix: str = ".csv") -> Path | None:
        raise PermissionError(13, "Permission denied", str(folder))

    monkeypatch.setattr(CsvProvider, "_find", denied)
    with pytest.raises(ProviderError) as err2:
        provider.fetch("TST.DE", None, None, "1d")
    assert "TST.DE.csv" in str(err2.value) and "Zzpopescu" not in str(err2.value)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r9_without_a_conversion_fee_the_unconverted_code_is_still_named(rows_dir: Path, lang: str) -> None:
    from broker import load_broker, resolve_instrument_config

    toml = rows_dir / "example" / "profile.toml"
    text = toml.read_text(encoding="utf-8")
    start = text.index("[fx_fee]")
    toml.write_text(text[:start] + text[text.index("\n[", start + 5) + 1:], encoding="utf-8")  # fără regula de conversie
    with i18n.using(lang):
        res = resolve_instrument_config("ZZQR.DE", load_broker("example", rows_dir), kind="cfd", source_currency="ZAc")
        fee = [p for p in res.provenance if p.value == "0" and "ZAc" in str(p.detail)]
        assert fee, [(p.label, p.value, str(p.detail)) for p in res.provenance]
        unknown = str(i18n.t("broker.resolve_instrument.moneda_necunoscuta"))
        assert not any(unknown in str(p.detail) for p in res.provenance)


def test_r9_the_label_of_a_scaled_price_names_the_code_in_the_readers_language() -> None:
    from currency import resolve_currency

    quote = resolve_currency("ZZ.JO", None, "ZAc").quote
    with i18n.using("ro"):
        label = quote.price_label(0.01)
        assert "ZAc" in str(label) and "necunoscut" not in str(label) and str(label) != "ZAc"
    assert str(i18n.relang(label, "en")) != str(label)  # promptul în cealaltă limbă îl reface
    assert "0.01" in str(i18n.relang(label, "en")) and "0,01" in str(label)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r9_the_price_currency_help_lists_every_converted_code(lang: str) -> None:
    import currency

    text = str(i18n.tr(lang, "app.page_list.quote_currency_help"))
    for code in currency.KNOWN_CODES:
        assert code in text, code
    assert "ZAc" in text


def _grid(hold: tuple[str, ...], sampled: bool, **extra: Any) -> Any:
    import levels_grid

    stats = levels_grid.CellStats(0.3, 0.5, 0.2, 10.0, 1.0, 0.5, 0.1)
    cell = levels_grid.GridCell(2.0, 1.0, 95.0, 105.0, {m: stats for m in hold})
    return levels_grid.LevelsGrid("1y", 0.01, 100.0, (2.0,), (1.0,), (cell,), {m: stats for m in hold}, True, 400,
                                  sampled, **extra)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r9_the_grid_text_names_only_the_models_that_ran(lang: str) -> None:
    import levels_grid
    from simulation import model_labels

    with i18n.using(lang):
        labels = model_labels()
        both = str(levels_grid.grid_lines(_grid(("gbm", "bootstrap", "garch"), True), labels)[0])
        assert "GBM" in both and "GARCH" in both
        no_garch = str(levels_grid.grid_lines(_grid(("gbm", "bootstrap"), True), labels)[0])
        assert "GBM" in no_garch and "GARCH" not in no_garch
        only_boot = str(levels_grid.grid_lines(_grid(("bootstrap",), True), labels)[0])
        assert "GBM" not in only_boot and "GARCH" not in only_boot and "Open / High / Low" in only_boot


def _cfd_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str, capital: float,
             lot: float = 1.0) -> tuple[str, str]:
    """Raportul și promptul unei analize CFD, ca text."""
    import simulation
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [_Cents("EUR", 100.0)])
    last = float(dm.load("ZZQB.DE").frame["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=200, seed=5)
    with i18n.using(lang):
        res = run_full_analysis(
            "ZZQB.DE", dm, levels=TradeLevels(None, last * 1.15, last * 0.93), capital=capital,
            sim_config=sim, risk_config=risk, out_dir=tmp_path / "o", copy_prompt=False, lot_size=lot,
            sensitivity=False, replay=False, data_age=False,
            instrument=InstrumentConfig("cfd", spread_pct=0.002, financing_annual_rate=0.06, leverage=5.0))
        return res.html_path.read_text(encoding="utf-8"), res.prompt


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_r9_nothing_is_called_simulated_when_the_position_is_zero(lang: str, tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    rule = "închidere forțată la equity" if lang == "ro" else "forced close-out at equity"
    word = "simulată" if lang == "ro" else "simulated"
    html, prompt = _cfd_run(tmp_path, monkeypatch, lang, 50.0)  # riscul e sub o unitate: poziția 0
    for text in (html, prompt):
        lines = [x for x in re.split(r"</p>|</li>|\n", text) if rule in x.lower()
                 or rule.replace("închidere forțată", "închiderea forțată") in x.lower()]
        assert lines, "regula brokerului a dispărut"
        assert not any(word in x for x in lines), lines
    _, prompt2 = _cfd_run(tmp_path / "b", monkeypatch, lang, 10_000.0)  # cu poziție: ca înainte
    assert any(rule in x.lower() and word in x for x in prompt2.splitlines())
