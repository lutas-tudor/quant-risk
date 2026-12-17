"""Teste pentru services.py (logica interfeței) cu provider de date fals — fără rețea, fără Streamlit."""

from __future__ import annotations

import tomllib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import services
from data_manager import DataManager, DataManagerConfig, SymbolNotFoundError
from instrument import InstrumentConfig
from services import AnalysisParams, AppPaths, ItemAnalysis, ItemFailure
from store import Store, StoreError

FAST = AnalysisParams(horizons="3m,1y", focus="1y", n_paths=300, replay_step=10)


class FakeProvider:
    """Serii deterministe per simbol; ``BAD*`` nu există."""

    name = "fake"

    def fetch(self, symbol, start, end, interval):
        if symbol.upper().startswith("BAD"):
            raise SymbolNotFoundError(f"{symbol} nu există")
        seed = sum(map(ord, symbol))
        rng = np.random.default_rng(seed)
        idx = pd.bdate_range("2018-01-01", "2026-10-15")
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.011 + (seed % 5) * 0.002, len(idx))))
        df = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Adj Close": close,
                           "Volume": 1.0}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def paths(tmp_path: Path) -> AppPaths:
    return AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                    instrument_toml=tmp_path / "instrument.toml")


@pytest.fixture()
def manager(paths: AppPaths) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=paths.cache_dir), [FakeProvider()])


@pytest.fixture()
def store(paths: AppPaths) -> Store:
    return Store(paths.watchlist_db)


def last_price(manager: DataManager, symbol: str) -> float:
    return float(manager.load(symbol).frame["Adj Close"].iloc[-1])


# ------------------------------- căi și parametri ------------------------------- #
def test_app_paths_env_and_args_precedence(tmp_path: Path) -> None:
    env = {"QUANT_RISK_DATA_DIR": str(tmp_path / "d1"), "QUANT_RISK_REPORTS_DIR": str(tmp_path / "r1")}
    p = AppPaths.resolve(["--reports-dir", str(tmp_path / "r2"), "--csv-dir", str(tmp_path / "csv")], env)
    assert p.data_dir == tmp_path / "d1" and p.reports_dir == tmp_path / "r2" and p.csv_dir == tmp_path / "csv"
    assert p.watchlist_db == tmp_path / "d1" / "watchlist.sqlite" and p.cache_dir == tmp_path / "d1" / "cache"
    assert AppPaths.resolve([], {}) == AppPaths()
    assert p.with_reports_dir(None) is p and p.with_reports_dir(str(tmp_path / "x")).reports_dir == tmp_path / "x"


def test_params_validation_and_roundtrip(store: Store) -> None:
    assert AnalysisParams.from_dict(FAST.to_dict()) == FAST
    for bad in (dict(focus="2y"), dict(horizons="x"), dict(capital=-1), dict(risk_fraction=0), dict(max_position=2),
                dict(replay_step=0), dict(models=("nope",)), dict(n_paths=5)):
        with pytest.raises(ValueError):
            AnalysisParams(**{**FAST.to_dict(), **bad}).validate()
    assert services.load_params(store) == (AnalysisParams(), None)
    services.save_params(store, FAST)
    assert services.load_params(store) == (FAST, None)
    store.set_setting(services.PARAMS_KEY, {**FAST.to_dict(), "focus": "5y"})
    params, warning = services.load_params(store)
    assert params == AnalysisParams() and "invalide" in warning
    assert AnalysisParams.from_dict({**FAST.to_dict(), "necunoscut": 1}) == FAST  # chei vechi/necunoscute ignorate


def test_load_params_when_store_is_broken(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked.sqlite"
    blocked.mkdir()
    params, warning = services.load_params(Store(blocked))
    assert params == AnalysisParams() and "nu pot fi citite" in warning


# ------------------------------- instrumente ------------------------------- #
def test_instrument_configs_missing_invalid_and_saved(paths: AppPaths) -> None:
    configs, notes = services.load_instrument_configs(paths.instrument_toml)
    assert configs["cfd"] == InstrumentConfig("cfd") and "nu există" in notes[0]
    assert services.cost_notice(configs["shares"]) and services.cost_notice(InstrumentConfig("etf", spread_pct=0.001)) is None
    new = {"cfd": InstrumentConfig("cfd", spread_pct=0.001, leverage=5.0, financing_annual_rate=0.07),
           "shares": InstrumentConfig("shares", commission_pct=0.001, commission_min_eur=5.0),
           "etf": InstrumentConfig("etf", commission_fixed_eur=2.0, ter_annual=0.002)}
    text = services.save_instrument_configs(paths.instrument_toml, new, overwrite=False).text  # misiunea 35: + copia
    assert tomllib.loads(text)["cfd"]["leverage"] == 5.0
    loaded, notes = services.load_instrument_configs(paths.instrument_toml)
    assert loaded == new and notes == []
    with pytest.raises(FileExistsError):
        services.save_instrument_configs(paths.instrument_toml, configs, overwrite=False)  # fără confirmare
    assert services.load_instrument_configs(paths.instrument_toml)[0] == new  # neatins
    services.save_instrument_configs(paths.instrument_toml, configs, overwrite=True)
    assert services.load_instrument_configs(paths.instrument_toml)[0] == configs
    paths.instrument_toml.write_text("[shares]\nleverage = 3\n", encoding="utf-8")  # levier la acțiuni = invalid
    fallback, notes = services.load_instrument_configs(paths.instrument_toml)
    assert fallback["shares"] == InstrumentConfig("shares") and "[shares]" in notes[0]


# ------------------------------- lista ------------------------------- #
def test_parse_symbol_and_add_item(store: Store) -> None:
    assert services.parse_symbol(" sap.de ") == "SAP.DE" and services.parse_symbol("XETR:SAP") == "SAP.DE"
    with pytest.raises(ValueError, match="ambiguu"):
        services.parse_symbol("EURONEXT:ASML")
    with pytest.raises(ValueError):
        services.parse_symbol("TSX:RY")
    with pytest.raises(ValueError):
        services.parse_symbol("")
    item = services.add_item(store, "NASDAQ:AAPL", "shares", 100, 120, 90, "teză", "now")
    assert item.symbol == "AAPL" and item.status == "now"


def test_cached_quote_and_distances(manager: DataManager, store: Store) -> None:
    assert services.cached_quote(manager, "SAP.DE") is None  # nimic în cache încă → fără rețea, None
    price = last_price(manager, "SAP.DE")
    q = services.cached_quote(manager, "SAP.DE", today=pd.Timestamp("2026-10-20"))
    assert q.price == pytest.approx(price) and q.as_of == pd.Timestamp("2026-10-15") and q.age_days == 5
    item = store.add_item("SAP.DE", "shares", entry=105, target=110, stop=90)
    d = services.distance_to_levels(100.0, item)
    assert d == pytest.approx({"entry": 0.05, "target": 0.10, "stop": -0.10})
    assert services.distance_to_levels(None, item) == {"entry": None, "target": None, "stop": None}


def test_list_frame_uses_price_scale(manager: DataManager, store: Store) -> None:
    price = last_price(manager, "VOD.L")
    item = store.add_item("VOD.L", "shares", target=round(price * 0.012, 2))  # nivel în lire, datele „în pence”
    configs = {"shares": InstrumentConfig("shares", price_scale=0.01)}
    frame = services.list_frame([item], manager, configs, today=pd.Timestamp("2026-10-16"))
    assert list(frame.columns) == services.LIST_COLUMNS
    row = frame.iloc[0]
    assert row["Ultimul preț"] == pytest.approx(price * 0.01) and row["Vârsta datelor (zile)"] == 1
    assert row["Până la țintă %"] == pytest.approx(20.0, abs=0.6)


def test_apply_list_edits_saves_valid_rows_and_reports_invalid(manager: DataManager, store: Store) -> None:
    a = store.add_item("SAP.DE", "shares", 200, 240, 180)
    b = store.add_item("ASML.AS", "cfd", 1400, 1700, 1300)
    original = services.list_frame([a, b], manager, {})
    edited = original.copy()
    edited.loc[edited["id"] == a.id, "Țintă"] = 250.0
    edited.loc[edited["id"] == a.id, "Teză"] = "nouă"
    edited.loc[edited["id"] == b.id, "Stop"] = 1800.0  # stop peste țintă → invalid
    updated, errors = services.apply_list_edits(store, original, edited)
    assert updated == [a.id] and len(errors) == 1 and "ASML.AS" in errors[0]
    assert store.get_item(a.id).target == 250 and store.get_item(a.id).thesis == "nouă"
    assert store.get_item(b.id).stop == 1300
    assert services.apply_list_edits(store, original, original) == ([], [])


# ------------------------------- analiză ------------------------------- #
@pytest.mark.slow
def test_analyze_item_writes_report_history_and_journal(paths: AppPaths, manager: DataManager, store: Store) -> None:
    p = last_price(manager, "SAP.DE")
    item = store.add_item("SAP.DE", "shares", p, p * 1.2, p * 0.9, "teza mea", "now")
    a = services.analyze_item(store, item, manager, paths, FAST, InstrumentConfig("shares"))
    # raportul din reports/ („ultima rulare” pentru simbol și dată); elementul folosește copia rulării (misiunea 18)
    assert isinstance(a, ItemAnalysis) and a.result.html_path.parent == paths.reports_dir
    assert a.html_path.is_file() and a.html_path.read_bytes() == a.result.html_path.read_bytes()
    assert "teza mea" in a.prompt and a.store_warning is None
    s = a.summary
    assert s["focus"] == "1y" and 0 < s["prob_loss"] < 1 and 0 < s["prob_target_first"] < 1 and s["mdd_p5"] < 0
    assert s["break_even_pct"] == 0 and s["replay_target"] is not None and s["instrument"] == "shares"
    assert any("nu sunt configurate" in n for n in a.notes)
    runs = store.list_runs(item.id)
    assert len(runs) == 1 and runs[0].params["instrument"]["kind"] == "shares" and runs[0].summary["focus"] == "1y"
    assert store.get_item(item.id).last_report_path == str(a.html_path)
    assert paths.journal_db.exists()


def test_analyze_item_store_failure_is_a_warning(paths: AppPaths, manager: DataManager, store: Store,
                                                 tmp_path: Path) -> None:
    item = store.add_item("SAP.DE", "etf")
    broken = Store(store.path)

    def fail(*a, **k):  # type: ignore[no-untyped-def]
        raise StoreError("disc plin")

    broken.record_run = fail  # type: ignore[method-assign]
    a = services.analyze_item(broken, item, manager, paths, FAST)
    assert a.html_path.exists() and a.run is None and "disc plin" in a.store_warning


@pytest.mark.slow
def test_analyze_many_continues_after_failure(paths: AppPaths, manager: DataManager, store: Store) -> None:
    p = last_price(manager, "ASML.AS")
    items = [store.add_item("BAD.XX", "shares"), store.add_item("ASML.AS", "cfd", p, p * 1.2, p * 0.9),
             store.add_item("EUNL.DE", "etf")]
    seen: list[str] = []
    configs = {"cfd": InstrumentConfig("cfd", spread_pct=0.001), "shares": InstrumentConfig("shares"),
               "etf": InstrumentConfig("etf")}
    out = services.analyze_many(store, items, manager, paths, FAST, configs, lambda k, n, it: seen.append(it.symbol))
    assert seen == ["BAD.XX", "ASML.AS", "EUNL.DE"]
    assert isinstance(out[0], ItemFailure) and "nu există" in out[0].reason
    assert isinstance(out[1], ItemAnalysis) and out[1].summary["instrument"] == "cfd"
    assert isinstance(out[2], ItemAnalysis) and out[2].summary["prob_target_first"] is None  # fără niveluri


# ------------------------------- comparare, istoric, calibrare ------------------------------- #
def test_compare_items_uses_scan_logic(manager: DataManager, store: Store) -> None:
    p = last_price(manager, "SAP.DE")
    items = [store.add_item("SAP.DE", "shares", p, p * 1.2, p * 0.9), store.add_item("EUNL.DE", "etf"),
             store.add_item("BAD.XX", "shares")]
    configs = {"shares": InstrumentConfig("shares"), "etf": InstrumentConfig("etf", commission_fixed_eur=2.0),
               "cfd": InstrumentConfig("cfd")}
    res = services.compare_items(items, manager, FAST, configs)
    assert [i.symbol for i, _ in res.rows] in (["SAP.DE", "EUNL.DE"], ["EUNL.DE", "SAP.DE"])
    probs = [r.prob_loss for _, r in res.rows]
    assert probs == sorted(probs) and res.skipped[0][0].symbol == "BAD.XX" and res.focus == "1y"
    frame = services.compare_frame(res)
    assert {"Simbol", "P(pierdere) %", "P(țintă înainte de stop) %", "Mediană netă %"} <= set(frame.columns)
    assert "P(închidere forțată) %" not in frame.columns  # niciun CFD → coloana goală dispare
    by_desc = services.compare_items(items[:2], manager, FAST, configs, sort_key="vol", descending=True)
    vols = [r.vol_annual for _, r in by_desc.rows]
    assert vols == sorted(vols, reverse=True)


@pytest.mark.slow
def test_history_frame_and_calibration(paths: AppPaths, manager: DataManager, store: Store) -> None:
    assert services.evaluate_journal(paths) is None  # jurnalul nu există încă
    item = store.add_item("SAP.DE", "shares")
    services.analyze_item(store, item, manager, paths, FAST)
    services.analyze_item(store, item, manager, paths, FAST)
    frame = services.history_frame(store.list_runs(item.id))
    assert len(frame) == 2 and {"Rulat la", "P(pierdere) %", "Raport"} <= set(frame.columns)
    rep = services.evaluate_journal(paths, manager_for=lambda interval: manager)
    assert rep is not None and rep.n_analyses == 1 and not rep.evaluated  # aceeași cheie → suprascrisă; orizont netrecut
    assert services.evaluate_journal(paths, "backtest", manager_for=lambda i: manager).n_analyses == 0


def test_existing_reports_sorted(paths: AppPaths) -> None:
    assert services.existing_reports(paths) == []
    paths.reports_dir.mkdir(parents=True)
    old = paths.reports_dir / "backtest_20260101_1000.html"
    new = paths.reports_dir / "journal_eval_20260102_1000.html"
    other = paths.reports_dir / "SAP.DE_20260101.html"
    for i, f in enumerate((old, new, other)):
        f.write_text("x", encoding="utf-8")
        import os
        os.utime(f, (1_700_000_000 + i, 1_700_000_000 + i))
    assert services.existing_reports(paths) == [new, old]


def test_clipboard_and_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    copied: list[str] = []
    monkeypatch.setattr(services.pyperclip, "copy", copied.append)
    assert services.copy_to_clipboard("abc") == (True, None) and copied == ["abc"]

    def boom(text: str) -> None:
        raise services.pyperclip.PyperclipException("fără clipboard")

    monkeypatch.setattr(services.pyperclip, "copy", boom)
    ok, reason = services.copy_to_clipboard("abc")
    assert not ok and "fără clipboard" in reason
    opened: list[str] = []
    monkeypatch.setattr(services.webbrowser, "open", lambda uri: opened.append(uri) or True)
    assert not services.open_in_browser(tmp_path / "lipsă.html")
    f = tmp_path / "r.html"
    f.write_text("x", encoding="utf-8")
    assert services.open_in_browser(f) and opened[0].startswith("file:")


def test_local_time_converts_utc_for_display() -> None:
    from datetime import datetime, timezone

    import i18n

    utc = datetime(2026, 10, 15, 20, 14, 5, tzinfo=timezone.utc)
    local = utc.astimezone()
    expected = local.strftime("%d.%m.%Y %H:%M:%S")  # formatul limbii (testele rulează în română)
    assert services.local_time(utc.isoformat()) == expected
    assert services.local_time(utc.isoformat(), seconds=False) == expected[:16]
    with i18n.using("en"):
        assert services.local_time(utc.isoformat()) == local.strftime("%Y-%m-%d %H:%M:%S")
    # pentru graficul istoricului: ordinea alfabetică = ordinea în timp, în orice limbă
    assert services.local_time(utc.isoformat(), sortable=True) == local.strftime("%Y-%m-%d %H:%M:%S")
    assert services.local_time(None) == "" and services.local_time("nu e o dată") == "nu e o dată"


# --------------------------------------------------------------------------- #
# Câmpurile numerice ale interfeței (etapa 1 a misiunii 3)
# --------------------------------------------------------------------------- #
def test_numeric_field_gives_one_type_for_value_and_limits() -> None:
    # regresie: `leverage = 5` din instrument.toml (int) lângă limite float → StreamlitMixedNumericTypesError
    f = services.numeric_field(5, 1.0, 100.0)
    assert (f.value, f.min_value, f.max_value, f.note) == (5.0, 1.0, 100.0, None)
    assert all(type(v) is float for v in (f.value, f.min_value, f.max_value))
    g = services.numeric_field(5000.0, 100, 100_000, 500, integer=True)
    assert (g.value, g.min_value, g.max_value, g.step) == (5000, 100, 100_000, 500)
    assert all(type(v) is int for v in (g.value, g.min_value, g.max_value, g.step))
    assert type(services.numeric_field(0, 0.0, 0.099, 0.0001).value) is float  # commission_pct = 0 (int)


def test_numeric_field_clamps_and_says_so() -> None:
    above = services.numeric_field(0.0995, 0.0, 0.099)  # valid pentru InstrumentConfig (< 0.1), peste câmp
    assert above.value == 0.099 and "peste maximul acestui câmp (0.099)" in above.note
    below = services.numeric_field(-5, 0, None, integer=True)
    assert below.value == 0 and "sub minimul acestui câmp (0)" in below.note
    assert services.numeric_field(100_000, 1, 3650, integer=True).value == 3650
    inside = services.numeric_field(0.5, 0.01, 1.0)
    assert inside.value == 0.5 and inside.note is None
    rounded = services.numeric_field(5.4, 1, 60, integer=True)
    assert rounded.value == 5 and "nu e întreagă" in rounded.note


@pytest.mark.parametrize("raw", [None, float("nan"), float("inf"), True, "abc"])
def test_numeric_field_missing_or_invalid_values(raw: object) -> None:
    empty = services.numeric_field(raw, 0.0, 1.0)
    assert empty.value is None
    assert (empty.note is None) == (raw is None)  # o valoare primită și aruncată e spusă
    fallback = services.numeric_field(raw, 0.0, 1.0, allow_none=False, default=0.25)
    assert fallback.value == 0.25 and type(fallback.value) is float
    assert services.numeric_field(raw, 100, 1000, integer=True, allow_none=False).value == 100  # fără default: minimul
    assert services.numeric_field("0.5", 0.0, 1.0).value == 0.5  # text numeric (setări vechi)


def test_params_from_sqlite_get_the_field_types() -> None:
    params = AnalysisParams.from_dict({"capital": 10000, "risk_free_rate": 0, "max_position": 1, "n_paths": 5000.0,
                                       "seed": 7, "replay_step": 5.0, "broker_max_age_days": 90})
    assert type(params.capital) is float and type(params.risk_free_rate) is float
    assert type(params.max_position) is float and type(params.n_paths) is int and type(params.replay_step) is int
    assert AnalysisParams.from_dict({"capital": None}).capital is None
    with pytest.raises(ValueError, match="întreg"):
        AnalysisParams.from_dict({"n_paths": 5000.5})


def test_saved_params_with_ints_load_without_a_warning(tmp_path: Path) -> None:
    store = Store(tmp_path / "w.sqlite")
    store.set_setting(services.PARAMS_KEY, {"horizons": "3m,1y", "focus": "1y", "n_paths": 300, "capital": 10000,
                                            "risk_free_rate": 0, "moderate_drift": 0, "calibration_years": 5})
    params, warning = services.load_params(store)
    assert warning is None and params.capital == 10000.0 and type(params.capital) is float



# --------------------------------------------------------------------------- #
# Profilul implicit și avertismentul „costuri neconfigurate” (misiunea 3, etapa 2)
# --------------------------------------------------------------------------- #
MINI_PROFILE = """
[profile]
name = "mini"
display_name = "Mini"
account_currency = "EUR"
valid_from = 2026-03-02
retrieved_at = 2026-03-20
source = "test"

[commission.cfd]
pct = 0.0
min = 0.0
"""


def make_profile(root: Path, name: str, text: str = MINI_PROFILE) -> None:
    (root / name).mkdir(parents=True)
    (root / name / "profile.toml").write_text(text.replace('name = "mini"', f'name = "{name}"'), encoding="utf-8")


def test_default_broker_is_the_only_real_profile(tmp_path: Path) -> None:
    paths = AppPaths(brokers_dir=tmp_path)
    assert services.default_broker(paths) is None  # niciun profil
    make_profile(tmp_path, "example")
    assert services.default_broker(paths) is None  # profilul fictiv nu e ales niciodată
    make_profile(tmp_path, "xtb")
    assert services.default_broker(paths) == "xtb"
    params, note = services.with_default_broker(AnalysisParams(), paths)
    assert params.broker == "xtb" and "'xtb' e folosit implicit" in note
    assert services.with_default_broker(AnalysisParams(broker=""), paths) == (AnalysisParams(broker=""), None)
    assert services.with_default_broker(AnalysisParams(broker="example"), paths)[0].broker == "example"
    make_profile(tmp_path, "altul")
    assert services.default_broker(paths) is None  # două profile reale: alegerea rămâne în Setări


def test_cost_notice_only_without_profile_rules_for_the_kind(tmp_path: Path) -> None:
    make_profile(tmp_path, "mini")
    paths = AppPaths(brokers_dir=tmp_path, instrument_toml=tmp_path / "lipsa.toml")
    params = AnalysisParams(broker="mini", broker_max_age_days=3650)
    cfd = services.resolve_costs("SAP.DE", "cfd", None, params, paths)
    etf = services.resolve_costs("SAP.DE", "etf", None, params, paths)
    assert services.profile_covers_kind(cfd) and not services.profile_covers_kind(etf)
    assert services.cost_notice(cfd.config, cfd) is None  # regula de comision CFD (0) vine din profil
    assert "nu are reguli de cost pentru ETF" in services.cost_notice(etf.config, etf)
    assert "nu sunt configurate" in services.cost_notice(InstrumentConfig("etf"))  # fără profil
    _, notes = services.load_instrument_configs(paths.instrument_toml, "mini")
    assert notes == [f"{paths.instrument_toml} nu există: fără valori manuale; costurile vin din profilul de broker 'mini'."]
    _, notes = services.load_instrument_configs(paths.instrument_toml)
    assert "rezultatele nete sunt brute" in notes[0]


@pytest.mark.slow
def test_cfd_without_stop_uses_the_exposure_field_or_the_conservative_default(
        paths: AppPaths, manager: DataManager, store: Store) -> None:
    # misiunea 4 (C1): câmpul „Expunere fără stop” din „Analiză” ajunge în analiză prin cheia NOTIONAL_KEY
    p = last_price(manager, "SAP.DE")
    item = store.add_item("SAP.DE", "cfd", None, p * 1.2, None, "", "now")
    params = AnalysisParams(**{**FAST.to_dict(), "capital": 10_000.0})
    cfd = InstrumentConfig("cfd", leverage=5.0)
    default = services.analyze_item(store, item, manager, paths, params, cfd)
    plan = default.result.execution.plan
    assert plan.sizing_basis == "conservative" and plan.notional <= 10_000.0
    assert default.summary["notices"][0].startswith("Fără stop")
    given = services.analyze_item(store, item, manager, paths, params, cfd, overrides={services.NOTIONAL_KEY: 20_000.0})
    plan = given.result.execution.plan
    assert plan.sizing_basis == "explicit" and plan.notional == pytest.approx(20_000.0, rel=0.01)
    assert not any(n.startswith("Fără stop") for n in given.summary["notices"])


def test_compare_frame_shows_type_and_status_in_the_interface_language(store: Store) -> None:
    import i18n
    from types import SimpleNamespace

    item = store.add_item("SAP.DE", "shares", status="now")
    row = SimpleNamespace(symbol="SAP.DE", price=200.0, vol_annual=0.2, mdd_window=-0.1, p5=-0.2, median=0.01,
                          p95=0.3, prob_loss=0.45, cvar=-0.25, mdd_p5=-0.3, p5_model_spread=None,
                          prob_target_first=None, net_median=None, net_prob_loss=None, prob_closeout=None, notes=[],
                          price_scale=1.0)
    result = services.CompareResult([(item, row)], [], "1y")
    for lang, kind, status in (("ro", "acțiuni reale", "acum"), ("en", "real shares", "now")):
        with i18n.using(lang):
            frame = services.compare_frame(result)
            assert frame[i18n.t("col.type")].tolist() == [kind] and frame[i18n.t("col.status")].tolist() == [status]
