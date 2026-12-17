"""Misiunea 22 — monede: fraza de la pasul 2 al asistentului (E1), gravitatea avertismentului de curs (E2), cursul lipsă
în aplicație (E3), câmpul „Curs valutar” (E4), valoarea minimă la acțiunile din Londra (E5). Fără rețea; interfața în
``tests/test_m22_app.py``."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import repo_layout

import alerts
import fx
import i18n
import services
import wizard
from currency import currency_warning, detect_currency
from data_manager import DataManager, DataManagerConfig, SourceUnavailableError, SymbolNotFoundError
from instrument import InstrumentConfig
from fx import FX_FRESH_DAYS, FxError, FxRate, fx_for, fx_notice, fx_stale_notice
from store import Store
from sizing import TradeLevels
from tests.test_fx_usd import RATE, US_SHARES, manager
from wizard import WizardState

ROOT = Path(__file__).resolve().parents[1]
NOTE_RO = ("Moneda contului tău XTB, nu a acțiunilor pe care le analizezi. Acțiunile în USD, GBP, CHF sunt convertite "
           "automat.")
NOTE_EN = ("The currency of your XTB account, not of the shares you analyze. Shares in USD, GBP, CHF are converted "
           "automatically.")


# --------------------------------------------------------------------------- #
# E1 — pasul 2: moneda contului, nu a acțiunilor
# --------------------------------------------------------------------------- #
def test_the_account_note_is_the_requested_sentence_in_both_languages() -> None:
    with i18n.using("ro"):
        assert wizard.account_note("XTB") == NOTE_RO
        assert wizard.account_note(None).startswith("Moneda contului tău de tranzacționare, nu a acțiunilor")
    with i18n.using("en"):
        assert wizard.account_note("XTB") == NOTE_EN
        assert wizard.account_note(None).startswith("The currency of your trading account, not of the shares")
    assert wizard.broker_display_name("xtb") == "XTB" and wizard.broker_display_name("other") is None


def test_the_installation_guide_has_the_same_sentence() -> None:
    ro = " ".join((ROOT / "GHID_TESTER.md").read_text(encoding="utf-8").split())
    en = " ".join((ROOT / "GHID_TESTER.en.md").read_text(encoding="utf-8").split())
    if repo_layout.PUBLIC_LAYOUT:  # misiunea 33: ghidul exportului public, fără datele XTB incluse
        assert NOTE_RO.replace("contului tău XTB", "contului tău de tranzacționare") in ro
        assert NOTE_EN.replace("your XTB account", "your trading account") in en
        return
    assert NOTE_RO in ro and NOTE_EN in en


def test_the_non_eur_message_says_instruments_are_converted_not_that_dollars_are_needed() -> None:
    assert WizardState().blocked is None and WizardState(currency="EUR").blocked is None  # nu se blochează mai devreme
    with i18n.using("ro"):
        msg = WizardState(currency="usd").blocked
        assert msg is not None and "doar conturi în EUR" in msg and "convertite automat" in msg
        assert "contului tău, nu a acțiunilor" in msg and "USD" in msg and "demo" in msg
        assert "adaug" not in msg.lower() and "dolari" not in msg.lower()
    with i18n.using("en"):
        msg = WizardState(currency="usd").blocked
        assert msg is not None and "only handles EUR accounts" in msg and "converted to EUR automatically" in msg


def test_settings_show_the_account_currency_without_a_field(tmp_path: Path) -> None:
    store = Store(tmp_path / "w.sqlite")
    assert services.account_currency(store) is None
    services.save_wizard_state(store, WizardState(currency="eur", completed=True))
    assert services.account_currency(store) == "EUR"


# --------------------------------------------------------------------------- #
# E2 — gravitatea avertismentului de conversie: proaspăt / vechi / lipsă / manual
# --------------------------------------------------------------------------- #
FRI = dt.date(2026, 11, 6)
USD = detect_currency("AAPL.US")


def rate(as_of: dt.date | None = FRI, update_failed: bool = False, manual: bool = False) -> FxRate:
    return FxRate("USD", "EUR", 0.8906, "Yahoo USDEUR=X", as_of=as_of, stale=update_failed,
                  update_failed=update_failed, manual=manual)


@pytest.mark.parametrize("today,limit,fresh", [
    (dt.date(2026, 11, 9), 3, True),    # luni: 1 zi lucrătoare de la închiderea de vineri
    (dt.date(2026, 11, 11), 3, True),   # miercuri: 3 — exact pragul, încă proaspăt
    (dt.date(2026, 11, 12), 3, False),  # joi: 4 > 3
    (dt.date(2026, 11, 12), 4, True),   # același curs, alt prag din configurare
    (dt.date(2026, 11, 8), 1, True),    # duminică: weekendul nu se numără
])
def test_freshness_counts_business_days_until_today_against_the_configured_limit(today: dt.date, limit: int,
                                                                                  fresh: bool) -> None:
    fx = rate().checked_against(pd.Timestamp(FRI), today=today, fresh_days=limit)
    assert fx.fresh is fresh and fx.fresh_days == limit
    assert ("VECHI" in fx.label_with_date) is not fresh


def test_without_today_the_age_is_counted_until_the_price_date() -> None:
    fx = rate().checked_against(pd.Timestamp("2026-11-12"))  # verificarea vârstei oprită: față de prețuri
    assert fx.business_age == 4 and not fx.fresh and fx.fresh_days == FX_FRESH_DAYS
    assert rate().checked_against(pd.Timestamp("2026-11-11")).fresh


def test_the_limit_must_be_at_least_one_business_day() -> None:
    with pytest.raises(ValueError, match="cel puțin 1"):
        rate().checked_against(pd.Timestamp(FRI), fresh_days=0)


def test_a_fresh_rate_makes_the_conversion_notice_informative_in_both_languages() -> None:
    fx = rate().checked_against(pd.Timestamp(FRI), today=dt.date(2026, 11, 9))
    for lang, start in (("ro", "Conversie automată: instrumentul e cotat în USD"),
                        ("en", "Automatic conversion: the instrument is quoted in USD")):
        with i18n.using(lang):
            text = fx_notice(fx, USD)
            assert text.startswith(start) and alerts.classify(text) == ("currency", alerts.INFO)
            assert fx_stale_notice(fx) is None
    assert alerts.build_alerts([fx_notice(fx, USD)]).see("currency")  # trimiterea din metodologie rămâne


def test_a_stale_rate_keeps_the_misleading_notice_and_says_why_with_the_date() -> None:
    fx = rate().checked_against(pd.Timestamp(FRI), today=dt.date(2026, 11, 13))  # 5 zile lucrătoare
    with i18n.using("ro"):
        assert alerts.classify(fx_notice(fx, USD)) == ("currency", alerts.MISLEADS)
        assert fx_notice(fx, USD).startswith("Instrumentul e cotat în USD")  # textul de dinainte
        stale = fx_stale_notice(fx)
        assert stale is not None and "de acum 5 zile lucrătoare (limita pentru un curs proaspăt: 3)" in stale
        assert alerts.classify(stale) == ("fx_stale", alerts.MISLEADS)
        assert "VECHI (06.11.2026; 5 zile lucrătoare de la ultima închidere, limita: 3)" in fx.label_with_date
    with i18n.using("en"):
        assert alerts.classify(fx_notice(fx, USD)) == ("currency", alerts.MISLEADS)
        assert "STALE (2026-11-06;" in fx.label_with_date


def test_a_failed_update_is_stale_even_when_recent() -> None:
    fx = rate(update_failed=True).checked_against(pd.Timestamp(FRI), today=dt.date(2026, 11, 9))
    assert not fx.fresh and "actualizarea a eșuat" in fx.label_with_date
    assert alerts.classify(fx_notice(fx, USD))[1] == alerts.MISLEADS


def test_no_rate_and_a_manual_rate() -> None:
    unknown = detect_currency("^IXIC")  # fără curs: textul „1 unitate = 1 EUR”, înșală, ca înainte
    assert alerts.classify(currency_warning(unknown)) == ("currency", alerts.MISLEADS)
    manual = FxRate("USD", "EUR", 0.89, "introdus manual", manual=True).checked_against(pd.Timestamp(FRI))
    assert manual.fresh and alerts.classify(fx_notice(manual, USD)) == ("currency", alerts.INFO)


def _run(tmp_path: Path, fx_end: str, fresh_days: int | None = None):  # type: ignore[no-untyped-def]
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    dm = manager(tmp_path, fx_end)
    fx = fx_for("AAPL.US", dm, as_of=pd.Timestamp("2025-12-31"))
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, seed=3)
    return run_full_analysis("AAPL.US", dm, levels=TradeLevels(230.0, 270.0, 210.0), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "o", copy_prompt=False,
                             sensitivity=False, replay=False, instrument=US_SHARES, fx=fx, fx_fresh_days=fresh_days,
                             runs_dir=tmp_path / "runs")


def _figures(res) -> list[float]:  # type: ignore[no-untyped-def]
    out = [res.sizing.shares, res.execution.plan.fx_rate]
    for by_h in res.execution.stats.values():
        out += [by_h["3m"].ev_eur, by_h["3m"].mean_gross, by_h["3m"].prob_net_loss]
    return out


def test_the_pipeline_uses_the_configured_limit_and_the_figures_do_not_change(tmp_path: Path) -> None:
    # perechea închide vineri 26.12, prețurile miercuri 31.12: 3 zile lucrătoare (5 calendaristice, sub FX_STALE_DAYS)
    fresh = _run(tmp_path / "a", "2025-12-26")
    stale = _run(tmp_path / "b", "2025-12-26", fresh_days=2)
    assert fresh.alerts.get("currency").severity == alerts.INFO and fresh.alerts.get("fx_stale") is None
    assert stale.alerts.get("currency").severity == alerts.MISLEADS and stale.alerts.get("fx_stale") is not None
    assert _figures(fresh) == _figures(stale)  # doar gravitatea și marcajul; cifrele identice
    page = fresh.html_path.read_text(encoding="utf-8")
    assert "Conversie automată:" in page and "Conversie automată:" in fresh.prompt
    assert RATE == fresh.execution.plan.fx_rate


def test_with_the_age_check_on_the_limit_counts_until_today(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUANT_RISK_DATA_AGE", raising=False)
    monkeypatch.setenv("QUANT_RISK_TODAY", "2026-01-06")  # 4 zile lucrătoare după 31.12.2025
    res = _run(tmp_path, "2025-12-31")
    assert res.alerts.get("currency").severity == alerts.MISLEADS
    alert = res.alerts.get("fx_stale")
    assert alert is not None and "de acum 4 zile lucrătoare" in alert.text


def test_the_cli_has_the_limit_with_the_default_from_the_configuration() -> None:
    import analyze

    p = analyze.build_parser()
    assert p.parse_args(["AAPL.US"]).fx_fresh_days == FX_FRESH_DAYS
    assert p.parse_args(["AAPL.US", "--fx-fresh-days", "5"]).fx_fresh_days == 5
    assert "--fx-fresh-days" in p.format_help()  # textul de ajutor se formatează (fără „%” simplu)


# --------------------------------------------------------------------------- #
# E3 — cursul lipsă: în aplicație fără linia de comandă; fără internet, ultimul curs din cache marcat „VECHI”
# --------------------------------------------------------------------------- #
FLAG = re.compile(r"(?<![\w-])--[a-z]")


class FxOnly:
    """Doar perechea USDEUR=X (până la 31.12.2025); ``online=False`` = sursa nu răspunde (fără internet)."""

    name = "fals"

    def __init__(self) -> None:
        self.online = True

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        if not self.online:
            raise SourceUnavailableError("fără rețea")
        if symbol != "USDEUR=X":
            raise SymbolNotFoundError(symbol)
        idx = pd.bdate_range("2025-01-01", "2025-12-31")
        c = np.full(len(idx), RATE)
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 0.0}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def _dm(tmp_path: Path, provider: FxOnly) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp_path / "cache", max_age_hours=0), [provider])


def test_offline_with_the_pair_in_cache_uses_the_last_rate_marked_stale_with_its_date(tmp_path: Path) -> None:
    provider = FxOnly()
    dm = _dm(tmp_path, provider)
    assert fx_for("AAPL.US", dm).fresh  # online: descărcat, proaspăt
    provider.online = False
    fx = fx_for("AAPL.US", dm, as_of=pd.Timestamp("2025-12-31"))
    assert fx is not None and fx.rate == RATE and fx.update_failed and not fx.fresh
    with i18n.using("ro"):
        assert "VECHI (31.12.2025; actualizarea a eșuat)" in fx.label_with_date
        with i18n.using_surface("app"):
            notice = fx_stale_notice(fx)
        assert notice is not None and alerts.classify(notice) == ("fx_stale", alerts.MISLEADS)
        assert not FLAG.search(notice) and "linia de comandă" not in notice
        assert alerts.classify(fx_notice(fx, USD))[1] == alerts.MISLEADS
    assert FLAG.search(fx_stale_notice(fx))  # în linia de comandă: --fx-rate


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_without_any_rate_the_app_message_has_no_command_line_advice(tmp_path: Path, lang: str) -> None:
    provider = FxOnly()
    provider.online = False
    cases = [lambda: fx_for("AAPL.US", None),  # nicio sursă
             lambda: fx_for("AAPL.US", _dm(tmp_path / "off", provider)),  # fără internet, nimic în cache
             lambda: fx_for("NESN.SW", _dm(tmp_path / "missing", FxOnly()))]  # perechea CHFEUR=X inexistentă
    with i18n.using(lang):
        for case in cases:
            with i18n.using_surface("app"):
                with pytest.raises(FxError) as app:
                    case()
            with pytest.raises(FxError) as cli:
                case()
            assert not FLAG.search(str(app.value)), str(app.value)
            assert FLAG.search(str(cli.value))  # în linia de comandă rămâne --fx-rate


def test_the_app_analysis_stops_with_a_clear_message_without_the_command_line(tmp_path: Path) -> None:
    from tests.test_streamlit_app import FAST

    store = Store(tmp_path / "w.sqlite")
    item = services.add_item(store, "NESN.SW", "shares", None, 110.0, 90.0, "", "watch")
    with i18n.using("ro"), i18n.using_surface("app"):
        with pytest.raises(FxError) as info:
            services.analyze_item(store, item, _dm(tmp_path, FxOnly()), services.AppPaths.resolve([]), FAST)
    msg = str(info.value)
    assert msg.startswith("Nu pot converti sumele în EUR: cursul CHFEUR=X nu e disponibil")
    assert not FLAG.search(msg) and "linia de comandă" not in msg


# --------------------------------------------------------------------------- #
# E4 — cursul introdus manual: prioritar, „introdus manual”, verificat față de ultimul curs din cache
# --------------------------------------------------------------------------- #
REF = (0.8906, dt.date(2026, 11, 6))


@pytest.mark.parametrize("value,warned", [
    (0.8906, False), (0.8906 * 1.10, False), (0.8906 * 0.90, False),  # exact pragul: fără avertisment
    (0.8906 * 1.1001, True), (0.8906 * 0.8999, True),
    (1 / 0.8906, True),  # inversat: 1 EUR = ? USD
    (89.06, True),  # de 100 de ori (altă unitate)
])
def test_the_manual_rate_is_checked_against_the_last_cached_rate(value: float, warned: bool) -> None:
    with i18n.using("ro"):
        text = fx.manual_check(value, "USD", "EUR", REF)
        assert (text is not None) is warned
        if text:
            assert text.startswith("Cursul introdus manual (1 USD = ") and "06.11.2026" in text
            assert "1 EUR = ? USD" in text and alerts.classify(text) == ("fx_manual", alerts.MISLEADS)
    assert fx.manual_check(1.5, "USD", "EUR", None) is None  # nimic în cache: nimic de comparat


def test_the_manual_rate_wins_over_the_cache_without_downloading(tmp_path: Path) -> None:
    provider = FxOnly()
    dm = _dm(tmp_path, provider)
    dm.load("USDEUR=X")  # perechea e în cache (0,92)
    provider.online = False  # orice descărcare ar eșua
    manual = fx_for("AAPL.US", dm, 0.95)
    assert manual.rate == 0.95 and manual.manual and manual.fresh and manual.manual_warning is None
    assert manual.source == "introdus manual (--fx-rate)"
    with i18n.using_surface("app"):
        app = fx_for("AAPL.US", dm, 0.75)
    assert app.source == "introdus manual în pagina „Analiză”" and app.manual_warning is not None
    assert services.fx_field_info("AAPL.US", dm) == services.FxFieldInfo("USD", (RATE, dt.date(2025, 12, 31)))
    assert services.fx_field_info("SAP.DE", dm) is None and services.fx_field_info("^IXIC", dm) is None


@pytest.mark.parametrize("surface,field", [("cli", "--fx-rate"), ("app", "„Curs valutar”")])
def test_a_non_positive_manual_rate_is_refused_naming_the_field(surface: str, field: str) -> None:
    with i18n.using("ro"), i18n.using_surface(surface):
        with pytest.raises(FxError, match="trebuie să fie pozitiv") as info:
            fx_for("AAPL.US", None, 0.0)
    assert str(info.value).startswith(field)
    info_field = services.FxFieldInfo("USD", REF)
    assert info_field.warning(None) is None and "pozitiv" in info_field.warning(0.0)
    assert info_field.warning(0.89) is None and info_field.warning(1.12) is not None


def test_the_app_analysis_uses_the_entered_rate_with_its_provenance(tmp_path: Path) -> None:
    from tests.test_streamlit_app import FAST

    dm = manager(tmp_path / "dm")  # USDEUR=X = 0,92
    dm.load("USDEUR=X")
    store = Store(tmp_path / "w.sqlite")
    item = services.add_item(store, "AAPL.US", "shares", 230.0, 270.0, 210.0, "", "watch")
    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                              instrument_toml=tmp_path / "instrument.toml", brokers_dir=tmp_path / "brokers")
    with i18n.using("ro"), i18n.using_surface("app"):
        a = services.analyze_item(store, item, dm, paths, FAST, overrides={services.FX_RATE_KEY: 0.80,
                                                                           services.MODE_KEY: "limit"})
    res = a.result
    assert res.fx is not None and res.fx.rate == 0.80 and res.execution.plan.fx_rate == 0.80
    assert res.alerts.get("fx_manual").severity == alerts.MISLEADS  # 13% față de 0,92 din cache
    assert res.alerts.get("currency").severity == alerts.INFO  # curs introdus = nu e vechi
    head = {h.label: h.value for h in res.header}
    assert "1 USD = 0,8000 EUR (introdus manual în pagina „Analiză”)" in head["Monedă"]
    assert "Cursul introdus manual" in res.html_path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# E5 — valoarea minimă per tranzacție la acțiunile din Londra: pence vs GBP în aceeași unitate
# --------------------------------------------------------------------------- #
LSE_CFD = InstrumentConfig("cfd", spread_pct=0.0018, leverage=5.0, fx_fee_pct=0.0032, fx_fee_on="pnl",
                           min_trade_value=80.0)  # un minim inventat: 80 GBP


def test_build_plan_compares_the_minimum_in_the_major_unit() -> None:
    from instrument import build_plan

    units = 41  # 41 × 122 pence = 5.002 pence = 50,02 GBP < 80 GBP
    lv_pence = TradeLevels(122.0, 140.0, 113.0)
    old, w_old = build_plan(LSE_CFD, 122.0, lv_pence, 252, capital=10_000, units=units)  # unitatea 1 (înainte)
    assert old is not None and not any("sub valoarea minimă" in w for w in w_old)  # 5.002 „≥ 80”: defectul
    plan, w = build_plan(LSE_CFD, 122.0, lv_pence, 252, capital=10_000, units=units, quote_unit=0.01)
    scaled_cfg = InstrumentConfig(**{**LSE_CFD.__dict__, "price_scale": 0.01})
    scaled, w_scaled = build_plan(scaled_cfg, 122.0, TradeLevels(1.22, 1.40, 1.13), 252, capital=10_000, units=units)
    for warnings in (w, w_scaled):
        hit = [x for x in warnings if "sub valoarea minimă" in x]
        assert len(hit) == 1 and "(50,02)" in hit[0] and "(80,00)" in hit[0]
    assert plan is not None and scaled is not None
    assert (plan.units, plan.notional) == (old.units, old.notional)  # doar avertismentul: cifrele la fel


@pytest.mark.parametrize("symbol", ["VOD.L", "BARC.L"])
@pytest.mark.parametrize("scale", [None, 0.01])
def test_london_shares_get_the_same_minimum_check_with_and_without_price_scale(tmp_path: Path, symbol: str,
                                                                               scale: float | None) -> None:
    from pipeline import build_configs, run_full_analysis
    from tests.test_fx_conversion import Provider

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    cfg = InstrumentConfig(**{**LSE_CFD.__dict__, "price_scale": scale})
    p = float(dm.load(symbol).frame["Adj Close"].iloc[-1]) * (scale or 1.0)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=200, seed=8)

    def run(capital: float):  # type: ignore[no-untyped-def]
        return run_full_analysis(symbol, dm, levels=TradeLevels(p, p * 1.15, p * 0.93), capital=capital,
                                 lot_size=cfg.lot_size, sim_config=sim_cfg, risk_config=risk_cfg,
                                 out_dir=tmp_path / "o", copy_prompt=False, sensitivity=False, replay=False,
                                 instrument=cfg, fx=fx_for(symbol, dm), runs_dir=tmp_path / "runs")

    small = run(500.0)  # 1% risc = 5 EUR, stop la 7% → ~71 EUR ≈ 62 GBP < 80 GBP
    plan = small.execution.plan
    value_gbp = plan.units * plan.spot * (0.01 if scale is None else 1.0)
    assert value_gbp < 80.0 and small.alerts.get("min_trade_value") is not None
    large = run(10_000.0)  # ~1.430 EUR ≈ 1.240 GBP: peste minim, fără avertisment
    assert large.alerts.get("min_trade_value") is None
