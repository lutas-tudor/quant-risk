"""Misiunea 15 — corecțiile din audit, lotul B: analiza în fundal, tipul din simbol, orizonturile, pasul cantității.

Fiecare test reproduce constatarea din registru (``out/audit_m13/REGISTRU.md``, id-ul în nume), în română și în
engleză acolo unde e text. Fără rețea și fără Streamlit (paginile: ``tests/test_m15_app.py``).
"""

from __future__ import annotations

import re
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import i18n
import jobs
import services
from data_manager import DataManager, DataManagerConfig
from i18n import t
from instrument import InstrumentConfig
from services import AnalysisParams, AppPaths, ItemAnalysis
from store import Store

LANGS = ["ro", "en"]
FAST = AnalysisParams(horizons="1m,3m,1y", focus="1y", n_paths=300, replay_step=10)


class FakeProvider:
    """Serii deterministe per simbol (ca în ``test_services``)."""

    name = "fake"

    def fetch(self, symbol, start, end, interval):  # noqa: ANN001
        rng = np.random.default_rng(sum(map(ord, symbol)))
        idx = pd.bdate_range("2018-01-01", "2026-10-15")
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.013, len(idx))))
        df = pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                           "Adj Close": close, "Volume": 1.0}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture()
def paths(tmp_path: Path) -> AppPaths:
    return AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                    instrument_toml=tmp_path / "instrument.toml")


@pytest.fixture()
def manager(paths: AppPaths) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=paths.cache_dir), [FakeProvider()])


def _figures(a: ItemAnalysis) -> dict:
    sim = a.result.simulation
    out = {m: {h: (s.percentiles, s.prob_loss, s.prob_target_first, s.prob_stop_first) for h, s in r.horizons.items()}
           for m, r in sim.models.items()}
    ex = a.result.execution
    return {"sim": out, "ev": {m: {h: st.ev_eur for h, st in by_h.items()} for m, by_h in ex.stats.items()},
            "summary": {k: a.summary[k] for k in ("prob_loss", "prob_target_first", "mdd_p5", "break_even_pct")}}


# --------------------------------------------------------------------------- #
# A13-07 — analiza în fundal: aceleași cifre, limba păstrată, anularea
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", LANGS)
def test_a13_07_background_analysis_gives_the_same_figures_as_the_script_thread(lang: str, paths: AppPaths,
                                                                               manager: DataManager) -> None:
    """Același element, aceiași parametri, aceeași sămânță: în firul scriptului (vechi) și în fundal (nou)."""
    store = Store(paths.watchlist_db)
    p = float(manager.load("SAP.DE").frame["Close"].iloc[-1])
    item = store.add_item("SAP.DE", "cfd", None, p * 1.15, p * 0.92, "", "now")
    configs = {"cfd": InstrumentConfig("cfd", leverage=5, spread_pct=0.001, financing_annual_rate=0.06)}
    with i18n.using(lang):
        old = services.analyze_many(store, [item], manager, paths, FAST, configs)[0]
        job = jobs.Job("analysis", item.symbol, (item.id,)).start(
            lambda j: services.analyze_many(store, [item], manager, paths, FAST, configs, sim_progress=j.progress))
    assert job.wait(240) and job.error is None and not job.cancelled
    new = job.result[0]
    assert isinstance(old, ItemAnalysis) and isinstance(new, ItemAnalysis)
    assert _figures(new) == _figures(old)
    def bare(prompt: str, path: Path) -> str:  # fără cale și fără ora generării (minutul se poate schimba)
        return re.sub(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}|\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}", "<ora>",
                      prompt.replace(str(path), ""))

    assert bare(new.prompt, new.html_path) == bare(old.prompt, old.html_path)  # aceeași limbă în fir
    assert job.fraction > 0.5 and job.text  # progresul a ajuns în obiect


def test_a13_07_cancel_stops_at_the_next_progress_point_even_through_except_exception() -> None:
    """``Cancelled`` trece prin ``except Exception`` (secțiunile opționale, lotul), deci anularea nu devine „eșuat”."""
    seen: list[int] = []

    def work(job: jobs.Job) -> str:
        for k in range(200):
            try:
                job.progress(k / 200, f"pas {k}")
            except Exception:  # noqa: BLE001 - ca în pipeline / services.analyze_many
                seen.append(-1)
            seen.append(k)
            time.sleep(0.01)
        return "gata"

    job = jobs.Job("analysis", "X").start(work)
    while not seen:
        time.sleep(0.005)
    job.cancel()
    assert job.wait(10)
    assert job.cancelled and job.result is None and job.error is None
    assert -1 not in seen and len(seen) < 200


def test_a13_07_errors_are_kept_for_the_page() -> None:
    def boom(job: jobs.Job) -> None:
        raise ValueError("date lipsă")

    job = jobs.Job("analysis", "X").start(boom)
    assert job.wait(5) and isinstance(job.error, ValueError) and not job.cancelled


@pytest.mark.parametrize("lang", LANGS)
def test_a13_07_wait_message_no_longer_claims_the_interface_does_not_freeze_when_a_click_stops_it(lang: str) -> None:
    """Defectul: „Interfața nu se blochează” lângă „Un clic pe orice buton sau câmp oprește analiza”."""
    with i18n.using(lang):
        background = str(services.wait_message(20_000))
        sync = str(services.wait_message(5_000, background=False))
        old_claim = {"ro": "nu se blochează", "en": "does not freeze"}[lang]
        click_stops = {"ro": "oprește analiza (rezultatul ei se pierde)", "en": "stops the analysis (its result"}[lang]
    assert old_claim not in background and old_claim not in sync
    assert click_stops not in background
    assert t("app.job.cancel", ) in background or {"ro": "Anulează", "en": "Cancel"}[lang] in background


# --------------------------------------------------------------------------- #
# A13-23 — tipul din simbol: indici, valute, cripto doar ca CFD
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("symbol, market", [("^GSPC", "index"), ("EURUSD=X", "forex"), ("BTC-USD", "crypto"),
                                            ("BTC-EUR", "crypto"), ("ETH-USDT", "crypto"), ("SAP.DE", None),
                                            ("AAPL.US", None), ("BRK-B", None)])
def test_a13_23_market_from_the_symbol(symbol: str, market: str | None) -> None:
    import instrument

    assert instrument.cfd_only_market(symbol) == market
    assert instrument.resolve_kind(symbol, "auto") == ("cfd" if market else "shares")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("symbol, kind", [("^GSPC", "shares"), ("EURUSD=X", "etf"), ("BTC-EUR", "shares")])
def test_a13_23_real_shares_are_refused_for_indices_fx_and_crypto(symbol: str, kind: str, lang: str,
                                                                   paths: AppPaths) -> None:
    """Defectul: ^GSPC și EURUSD=X intrau în listă ca „acțiuni reale” și erau calculate ca acțiuni."""
    import instrument

    store = Store(paths.watchlist_db)
    with i18n.using(lang):
        with pytest.raises(ValueError) as info:
            services.add_item(store, symbol, kind)
        assert str(info.value).startswith(symbol) and instrument.kind_label("cfd") in str(info.value)
        assert str(t(f"instrument.market.{instrument.cfd_only_market(symbol)}")) in str(info.value)
    assert store.list_items() == []
    item = services.add_item(store, symbol, "auto")
    assert item.instrument_kind == "cfd"


@pytest.mark.parametrize("lang", LANGS)
def test_a13_23_changing_the_type_in_the_list_is_refused_too(lang: str, paths: AppPaths,
                                                            manager: DataManager) -> None:
    store = Store(paths.watchlist_db)
    item = services.add_item(store, "^GSPC", "auto")
    with i18n.using(lang):
        original = services.list_editor_frame(services.list_frame([item], manager, {}))
        edited = original.copy()
        edited.loc[0, t("col.type")] = "shares"
        updated, errors = services.apply_list_edits(store, original, edited)
    assert updated == [] and len(errors) == 1 and "^GSPC" in errors[0]
    assert store.list_items()[0].instrument_kind == "cfd"


# --------------------------------------------------------------------------- #
# A13-26 — limitele orizonturilor și memoria
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("text, key", [("1d", "too_short"), ("4d", "too_short"), ("0.2m", "too_short"),
                                       ("61m", "too_long"), ("30y", "too_long"), ("1300d", "too_long"),
                                       ("-1m", "not_positive"), ("0y", "not_positive")])
def test_a13_26_horizons_outside_the_limits_are_refused(text: str, key: str, lang: str) -> None:
    """Defectul: 30y ocupa > 3,8 GB, 1d trecea fără notă, -1m dădea eroarea argparse."""
    import analyze

    with i18n.using(lang):
        with pytest.raises(ValueError) as info:
            analyze.parse_horizons(text)
        start = str(t(f"analyze.parse_horizons.{key}", token=text, bars=5, years=5.0))[:18]
    assert str(info.value).startswith(start)


def test_a13_26_limits_themselves_are_accepted() -> None:
    import analyze

    assert analyze.parse_horizons("5d,5y,60m,1260d") == {"5d": 5 / 252, "5y": 5.0, "60m": 5.0, "1260d": 5.0}


@pytest.mark.parametrize("lang", LANGS)
def test_a13_26_negative_horizon_on_the_command_line_reaches_the_clear_message(lang: str, capsys) -> None:  # noqa: ANN001
    import analyze

    code = analyze.main(["SAP.DE", "--horizons", "-1m", "--lang", lang, "--no-clipboard", "--no-journal"])
    out = capsys.readouterr()
    with i18n.using(lang):
        expected = str(t("analyze.parse_horizons.not_positive", token="-1m"))
    assert code != 0 and expected in out.out + out.err
    assert "expected one argument" not in out.err


@pytest.mark.parametrize("lang", LANGS)
def test_a13_26_memory_is_estimated_and_refused_before_running(lang: str) -> None:
    import simulation
    from pipeline import build_configs

    small, _ = build_configs(periods_per_year=252, horizons={"2y": 2.0}, n_paths=20_000)
    assert simulation.check_memory(small, available_mb=16_000) < simulation.MEMORY_CAP_MB
    big, _ = build_configs(periods_per_year=252, horizons={"5y": 5.0}, n_paths=100_000)
    with i18n.using(lang):
        with pytest.raises(simulation.MemoryLimitError) as info:
            simulation.check_memory(big, available_mb=16_000)
        assert "GB" in str(info.value) and "1" in str(info.value)
        with pytest.raises(simulation.MemoryLimitError):  # memoria liberă prea mică pentru o analiză altfel permisă
            simulation.check_memory(small, available_mb=1_000)
    # Setări: doar plafonul fix (memoria liberă se verifică la rulare)
    with pytest.raises(ValueError):
        replace(FAST, horizons="5y", focus="5y", n_paths=100_000).validate()
    assert replace(FAST, horizons="1m,2y", focus="2y", n_paths=20_000).validate()


def test_a13_26_memory_estimate_covers_the_measured_peaks() -> None:
    """Vârfurile măsurate (Windows, setul de lucru, analiză CFD completă cu acțiunile reale): estimarea e deasupra."""
    import simulation

    measured = {(5000, 504): 797, (5000, 1260): 1501, (20000, 504): 2228, (20000, 1260): 5108}  # MB (raport M15)
    for (paths, steps), mb in measured.items():
        assert simulation.estimate_memory_mb(paths, steps) >= mb


# --------------------------------------------------------------------------- #
# A13-27 — orizonturile sub 60 de bare și expirările
# --------------------------------------------------------------------------- #
def _h(**kw):  # type: ignore[no-untyped-def]
    from expectancy import HorizonEV

    base = dict(horizon="1m", prob_target_first=0.12, prob_stop_first=0.26, ev_eur=-5.0, ev_pct=-0.0005, ev_r=-0.05,
                prob_expiry=0.62, threshold_net=0.45, steps=21)
    base.update(kw)
    return HorizonEV(**base)


@pytest.mark.parametrize("lang", LANGS)
def test_a13_27_mostly_expiring_horizon_is_not_compared_with_the_threshold(lang: str) -> None:
    """Defectul: la 1m, 62% din tranzacții expiră, dar fraza spunea „sub prag cu 33,7 pp”."""
    from expectancy import horizon_threshold_sentence
    from instrument import Threshold

    th = Threshold(gross=0.4, net=0.45, reward_risk=1.5, win_eur=150.0, loss_eur=100.0)
    with i18n.using(lang):
        text = str(horizon_threshold_sentence(th, _h(), 300))
        below = str(t("expectancy.threshold_sentence.sub_prag"))
        mark = str(t("expectancy.short_mark", bars=60)).strip(" ()")
        long_text = str(horizon_threshold_sentence(th, _h(horizon="1y", steps=252, prob_expiry=0.2), 300))
    assert below not in text and "62" in text and mark in text
    assert below in long_text and mark not in long_text


@pytest.mark.parametrize("lang", LANGS)
def test_a13_27_table_marks_short_horizons_and_explains(lang: str) -> None:
    from expectancy import Expectancy, expectancy_table, expectancy_table_notes
    from instrument import Threshold

    th = Threshold(gross=0.4, net=0.45, reward_risk=1.5, win_eur=150.0, loss_eur=100.0)
    exp = Expectancy(th, [_h(), _h(horizon="3m", steps=63, prob_expiry=0.3), _h(horizon="1y", steps=252,
                                                                                prob_expiry=0.1)], 10_000, 100.0)
    with i18n.using(lang):
        _, rows = expectancy_table(exp)
        notes = expectancy_table_notes(exp)
    assert rows[0][0] == "1m †" and rows[1][0] == "3m" and rows[2][0] == "1y"
    assert rows[0][2] == "—" and rows[1][2] != "—"
    assert len(notes) == 2 and notes[0].startswith("†")


def test_a13_27_sixty_bars_is_inside_the_test() -> None:
    assert not _h(steps=60).short and _h(steps=59).short
    assert not _h(prob_expiry=0.5).mostly_expires and _h(prob_expiry=0.5001).mostly_expires


# --------------------------------------------------------------------------- #
# A13-32 — pasul cantității
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", LANGS)
def test_a13_32_assumed_step_is_said_next_to_the_quantity(lang: str) -> None:
    from sizing import PositionSizing

    s = PositionSizing(4.0455, 1000.0, 0.1, 100.0, 0.01, False, lot_size=0.0001, step_assumed=True)
    with i18n.using(lang):
        expected = str(t("sizing.step_assumed", step=i18n.num(0.0001, ".4f")))
        assert s.quantity_text.endswith(expected) and i18n.num(0.0001, ".4f") in expected
    assert replace(s, step_assumed=False).step_note == ""


def test_a13_32_quantity_step_in_the_profile_is_used(tmp_path: Path) -> None:
    import shutil

    import broker

    root = Path(__file__).resolve().parents[1] / "brokers"
    shutil.copytree(root / "example", tmp_path / "example")
    profile = tmp_path / "example" / "profile.toml"
    profile.write_text(profile.read_text(encoding="utf-8").replace(
        "[defaults.cfd]\n", "[defaults.cfd]\nquantity_step = 0.01\n", 1), encoding="utf-8")
    loaded = broker.load_broker("example", tmp_path)
    res = broker.resolve_instrument_config("ZZZ.DE", loaded, {}, kind="cfd")  # lipsă din tabel: [defaults.cfd]
    assert res.config.lot_size == 0.01
    assert any("quantity_step" in (f.detail or "") for f in res.provenance)


# --------------------------------------------------------------------------- #
# A13-31 — Smart App Control în doctor.txt
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("state, key, advice", [(0, "off", False), (1, "on", True), (2, "evaluation", True),
                                                (None, "unknown", False)])
def test_a13_31_doctor_says_whether_smart_app_control_can_block_the_packages(lang: str, state: int | None, key: str,
                                                                            advice: bool, tmp_path: Path,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: modulele .pyd nesemnate pot fi blocate de Smart App Control, iar doctor.txt nu spunea nimic."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import installer

    monkeypatch.setattr(installer, "smart_app_control", lambda: state)
    app = tmp_path / "program"
    app.mkdir()
    (app / "requirements-lock.txt").write_text("numpy==0.0.1\n", encoding="utf-8")
    places = installer.Places(tmp_path, app, tmp_path / "data", None)
    with i18n.using(lang):
        text = "\n".join(str(x) for x in installer.doctor_lines(places, {}, url_check=lambda url: "ok"))
        assert str(t("installer.sac.title")) in text and str(t(f"installer.sac.{key}")) in text
        assert (str(t("installer.sac.what_to_do")) in text) == advice
    assert installer.SAC_VALUE == "VerifiedAndReputablePolicyState"
