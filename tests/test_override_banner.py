"""Sursa unică de adevăr pentru costuri (etapa 3, misiunea 2): bannerul de override-uri, regula „un override
înlocuiește valoarea din profil, nu se adună cu ea” (I2) și calea fără broker neschimbată."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
import services
from broker import SAME_AS_DEFAULT, cost_banner, cost_banner_lines, load_broker, resolve_instrument_config
from data_manager import DataManager, DataManagerConfig
from instrument import ExecutionPlan, execute_paths
from services import AnalysisParams, AppPaths, SpreadDefault
from shares_compare import shares_variant
from store import WatchItem

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)


@pytest.fixture()
def with_markup(tmp_path: Path) -> Path:
    """Profilul example cu un minim de spread de 0,25% (valoare EXEMPLU) pe SAP.DE."""
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "example")
    path = root / "example" / "instruments.csv"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("SAP.DE,cfd,EUR,EXEMPLU fictiv / fictitious EXAMPLE,acțiuni,,15,0.0015,",
                                 "SAP.DE,cfd,EUR,EXEMPLU fictiv / fictitious EXAMPLE,acțiuni,,15,0.0025,", 1), encoding="utf-8")
    return root


class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(4)
        idx = pd.bdate_range("2018-01-01", periods=1500)
        close = 200 * np.exp(np.cumsum(rng.normal(0.0001, 0.012, len(idx))))
        return pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


# --------------------------------------------------------------------------- #
# Bannerul
# --------------------------------------------------------------------------- #
def test_banner_without_overrides() -> None:
    example = load_broker("example", BROKERS)
    res = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    assert res.overrides == ()
    assert cost_banner(res) == ("Costuri: profil Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data) (documente din 15.01.2026), fără "
                                "override-uri manuale.")


def test_banner_lists_overrides_with_source_and_marks_the_ones_equal_to_the_default(with_markup: Path) -> None:
    broker = load_broker("example", with_markup)
    manual = {"spread_pct": 0.0025, "leverage": 1.4, "margin_closeout_level": 0.7, "financing_annual_rate": 0.09,
              "monthly_turnover_eur": 45_000.0}
    origin = {"spread_pct": "linia de comandă", "leverage": "instrument.toml", "margin_closeout_level": "instrument.toml",
              "financing_annual_rate": "instrument.toml", "monthly_turnover_eur": "linia de comandă"}
    res = resolve_instrument_config("SAP.DE", broker, manual, kind="cfd", override_origin=origin, today=TODAY)
    by = {o.key: o for o in res.overrides}
    assert by["spread_pct"].same and by["leverage"].same and by["margin_closeout_level"].same  # = profilul
    assert not by["financing_annual_rate"].same  # 9%/an ≠ swap-ul din tabel
    assert by["monthly_turnover_eur"].same  # CFD-ul nu are plafon de comision: rulajul nu schimbă nimic aici
    text = cost_banner(res)
    assert text.startswith("Override-uri manuale active: spread 0,25% (linia de comandă) " + SAME_AS_DEFAULT)
    assert f"levier 1,4 (instrument.toml) {SAME_AS_DEFAULT}" in text
    assert "finanțare anuală 9% pe an (instrument.toml);" in text  # fără marcaj: schimbă cifrele
    assert text.endswith("Restul costurilor: profil Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data) (documente din 15.01.2026).")
    # rulajul lunar schimbă însă comisionul acțiunilor reale (plafonul lunar): linia separată a variantei
    sh = shares_variant("SAP.DE", res.config, res, broker, {"monthly_turnover_eur": 45_000.0},
                        {"monthly_turnover_eur": "linia de comandă"}, today=TODAY)
    lines = cost_banner_lines(res, sh.resolved)
    assert lines[1] == ("Acțiuni reale (comparația): override-uri manuale active: rulajul lunar 45.000,00 EUR "
                        "(linia de comandă).")


def test_override_replaces_the_profile_value_it_does_not_add_to_it(with_markup: Path) -> None:
    """I2: --spread-pct egal cu minimul (0,25%) = exact aceleași costuri ca fără override (break-even +0,25%, nu
    +0,50%); 0,125% din valoarea la intrare, 0,125% din valoarea la ieșire."""
    broker = load_broker("example", with_markup)
    plain = resolve_instrument_config("SAP.DE", broker, kind="cfd", today=TODAY).config
    manual = resolve_instrument_config("SAP.DE", broker, {"spread_pct": 0.0025}, kind="cfd", today=TODAY).config
    assert plain.spread_pct == manual.spread_pct == 0.0025
    plans = [ExecutionPlan(instrument=c, capital=10_000.0, units=7.0, spot=200.0, target_ratio=1.2, stop_ratio=0.93,
                           periods_per_year=252) for c in (plain, manual)]
    rng = np.random.default_rng(0)
    ratio = np.exp(np.cumsum(rng.normal(0, 0.012, (300, 252)), axis=1))
    a, b = (execute_paths(ratio, p, {"1y": 252})["1y"]["pnl"] for p in plans)
    assert np.array_equal(a, b)
    p = plans[1]
    assert p.entry_cost == pytest.approx(0.00125 * 7 * 200)  # 0,125% din valoarea la intrare
    exit_cost = 7 * 200 * 1.1 * 0.00125  # 0,125% din valoarea la ieșire (preț +10%)
    assert p.pnl_at(1.1) == pytest.approx(7 * 200 * 0.1 - p.entry_cost - exit_cost)
    assert (1 + 0.00125) / (1 - 0.00125) - 1 == pytest.approx(0.0025031, abs=1e-7)  # break-even ≈ +0,25%


@pytest.mark.slow
def test_cli_banner_first_in_console_report_and_prompt(with_markup: Path, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    toml = tmp_path / "instrument.toml"  # chei necomentate = override-uri active (cerința 3b)
    toml.write_text("[cfd]\nleverage = 1.4\nmargin_closeout_level = 0.7\n", encoding="utf-8")
    base = ["SAP.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.15:.2f}", "--stop", f"{p * 0.93:.2f}",
            "--capital", "10000", "--instrument", "cfd", "--broker", "example", "--brokers-dir", str(with_markup),
            "--broker-max-age-days", "100000", "--paths", "200", "--horizons", "3m", "--no-replay", "--no-sensitivity",
            "--no-journal", "--no-clipboard", "--no-compare-shares"]
    runs = {}
    for name, extra in (("plain", ["--instrument-config", str(tmp_path / "gol.toml")]),
                        ("toml", ["--instrument-config", str(toml)]),
                        ("flag", ["--instrument-config", str(tmp_path / "gol.toml"), "--spread-pct", "0.0025"])):
        (tmp_path / "gol.toml").write_text("", encoding="utf-8")
        out = tmp_path / name
        assert analyze.main(base + extra + ["--out-dir", str(out)]) == 0
        runs[name] = (capsys.readouterr().out, next(out.glob("*_prompt.txt")).read_text(encoding="utf-8"),
                      next(out.glob("*.html")).read_text(encoding="utf-8"))
    console, prompt, html = runs["plain"]
    plain = "Costuri: profil Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data) (documente din 15.01.2026), fără override-uri manuale."
    assert console.splitlines()[0] == plain and prompt.startswith(plain + "\n") and f'class="banner">{plain}' in html
    console, prompt, _ = runs["toml"]
    # misiunea 18: numele fișierului, nu calea absolută (bannerul ajunge în prompt și în raport)
    assert console.splitlines()[0].startswith(f"Override-uri manuale active: levier 1,4 ({toml.name}) {SAME_AS_DEFAULT}")
    assert str(tmp_path) not in prompt
    assert prompt.splitlines()[0] == console.splitlines()[0]
    console, _, _ = runs["flag"]
    assert console.splitlines()[0].startswith(f"Override-uri manuale active: spread 0,25% (linia de comandă) "
                                              f"{SAME_AS_DEFAULT}")
    # override-ul egal cu minimul nu schimbă nimic: aceeași linie de costuri ca fără el
    line = next(x for x in runs["plain"][0].splitlines() if x.startswith("Costuri (CFD): break-even fără finanțare pe orizont +0,25%"))
    assert line in runs["flag"][0]


def test_no_broker_path_has_no_banner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    argv = ["SAP.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.15:.2f}", "--stop", f"{p * 0.93:.2f}",
            "--instrument", "cfd", "--spread-pct", "0.0025", "--paths", "200", "--horizons", "3m", "--no-replay",
            "--no-sensitivity", "--no-journal", "--no-clipboard", "--out-dir", str(tmp_path / "o")]
    assert analyze.main(argv) == 0
    console = capsys.readouterr().out
    prompt = next((tmp_path / "o").glob("*_prompt.txt")).read_text(encoding="utf-8")
    for text in (console, prompt):
        assert "Override-uri manuale" not in text and "Costuri: profil" not in text


# --------------------------------------------------------------------------- #
# Câmpul de spread din pagina „Analiză” (logica, fără Streamlit)
# --------------------------------------------------------------------------- #
def test_spread_field_default_and_when_it_becomes_manual(with_markup: Path, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "data", tmp_path / "reports", tmp_path / "nu-exista.toml", None, with_markup)
    params = AnalysisParams(broker="example", broker_max_age_days=100_000)
    item = WatchItem(1, "SAP.DE", "cfd", 200.0, 240.0, 186.0, "", "now", "", "")
    default = services.spread_default(item, params, paths, {})
    assert isinstance(default, SpreadDefault) and default.value == 0.0025
    assert default.origin_label == "estimat: minimul brokerului (optimist)"
    assert default.label == f"Spread CFD (%) — {services.FLOOR_FIELD_LABEL}"  # misiunea 14: câmpul e în procente
    assert services.spread_override(default, 0.0025) == {} and services.spread_override(default, None) == {}
    assert services.spread_override(default, 0.004) == {"spread_pct": 0.004}
    res = services.resolve_costs("SAP.DE", "cfd", None, params, paths, extra={"spread_pct": 0.004})
    row = next(f for f in res.provenance if f.label == "Spread")
    assert (row.origin, row.detail) == ("manual", services.ANALYSIS_PAGE)
    assert len(res.overrides) == 1 and not res.overrides[0].same
    assert cost_banner(res).startswith("Override-uri manuale active: spread 0,4% (pagina Analiză).")
    assert services.spread_default(item, AnalysisParams(), paths, {}) is None  # fără broker: niciun câmp
