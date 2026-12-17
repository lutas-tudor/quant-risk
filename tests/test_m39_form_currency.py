"""Misiunea 39 (E6): „Preț acum” din formularul de niveluri („Listă” și asistent) cu moneda rezolvată, ca în „Analiză”.

``level_form`` primea ``currency_for`` (misiunea 35), dar nu-l dădea lui ``form_price``: eticheta era mereu cea a
simbolului — și la un simbol cu rând de broker. Valori inventate (profilul ``example``), fără rețea.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import test_m74_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from data_manager import CURRENCY_ATTR, DataManager, DataManagerConfig, SymbolNotFoundError  # noqa: E402
from i18n import t  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, run_app  # noqa: E402
from num_fields import num_value  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env
first_run = test_m74_app.first_run
ROOT = Path(test_streamlit_app.APP).resolve().parents[0]
ROW = (",EXEMPLU fictiv / fictitious EXAMPLE,etf,,25,0.002,,,,-0.00043,-0.00014,,08:15 - 16:45 Lu - Vi,false,,,swap,,,"
       "EXEMPLU: valori fictive / EXAMPLE: fictitious values")


class Provider:
    name = "fals"

    def __init__(self, symbol: str, last: float, source: str | None) -> None:
        self.symbol, self.last, self.source, self.calls = symbol, last, source, 0

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        if symbol != self.symbol:
            raise SymbolNotFoundError(symbol)
        self.calls += 1
        idx = pd.bdate_range("2021-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.01, len(idx))))
        c = c / c[-1] * self.last
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)
        if self.source:
            df.attrs[CURRENCY_ATTR] = self.source
        return df


def seed(data: Path, symbol: str, last: float, source: str | None) -> None:
    DataManager(DataManagerConfig(cache_dir=data / "cache"), [Provider(symbol, last, source)]).load(symbol)


def example(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, *rows: str) -> None:
    """Profilul EXEMPLU + rânduri inventate (simbol,tip,monedă); ales în parametri."""
    brokers = env["data"].parent / "brokers"
    if not (brokers / "example").is_dir():
        shutil.copytree(Path(test_streamlit_app.__file__).resolve().parents[1] / "brokers" / "example", brokers / "example")
    csv = brokers / "example" / "instruments.csv"
    csv.write_text(csv.read_text(encoding="utf-8").rstrip("\n") + "\n" + "".join(r + ROW + "\n" for r in rows),
                   encoding="utf-8")
    monkeypatch.setenv("QUANT_RISK_BROKERS_DIR", str(brokers))
    use(env, "example")


def use(env: dict[str, Path], broker: str) -> None:
    services.save_params(Store(env["data"] / "watchlist.sqlite"), replace(FAST, broker=broker, broker_max_age_days=100000))


def type_symbol(at: Any, symbol: str, kind: str, prefix: str = "add") -> Any:
    at.selectbox(key=f"{prefix}_kind").set_value(kind)
    at.text_input(key=f"{prefix}_symbol").input(symbol)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def lines(at: Any) -> list[str]:
    start = str(t("app.levels.price_now", price=1.0, u="", date=pd.Timestamp("2026-10-30"))).split("**")[0]
    return [m.value for m in at.markdown if m.value.startswith(start)]


def shown(price: float, unit: str) -> str:
    return str(t("app.levels.price_now", price=price, u=f" {unit}", date=pd.Timestamp("2026-10-30")))


# simbol, preț, moneda sursei, manual, profil cu rândul, tip → prețul și eticheta
CASES = {
    "sursa": ("ZZSRC", 50.0, "EUR", None, None, "shares", "EUR"),
    "manual": ("ZZMAN.DE", 50.0, None, "USD", None, "shares", "USD"),
    "lire": ("ZZGB.L", 42.0, "GBP", None, None, "etf", "GBP"),
    "rand": ("ZZQU.UK", 110.0, None, None, "ZZQU.UK,cfd,USD", "cfd", "USD"),
    "neconvertita": ("ZZJ.JO", 9000.0, "ZAc", None, None, "shares", "ZAc"),
    "martor_de": ("ZZD.DE", 200.0, "EUR", None, None, "shares", "EUR"),
    "martor_pence": ("ZZV.L", 120.0, "GBp", None, None, "shares", "GBp"),
    "martor_scara": ("VOD.L", 120.0, "GBp", None, "", "shares", "GBP"),
    "martor_necunoscuta": ("ZZK.KS", 70.0, None, None, None, "shares", "(monedă necunoscută)"),
}


@pytest.mark.parametrize("case", list(CASES))
def test_the_form_and_the_analysis_show_the_same_currency(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                          case: str) -> None:
    symbol, last, source, manual, row, kind, unit = CASES[case]
    if row is not None:
        example(env, monkeypatch, *([row] if row else []))
    seed(env["data"], symbol, last, source)
    if manual:
        services.save_quote_currency(env["data"], symbol, manual)
    price = last * (0.01 if case == "martor_scara" else 1.0)
    at = type_symbol(run_app(), symbol, kind)
    assert lines(at) == [shown(price, unit)]
    Store(env["data"] / "watchlist.sqlite").add_item(symbol, kind, None, None, price * 0.9, "", "now", None)
    at.run()
    assert lines(at) == [shown(price, unit)] * 2  # formularul și pagina „Analiză”
    assert num_value(at, "add_entry") == pytest.approx(round(price, 4))  # cifra: neschimbată


def test_the_label_follows_a_change_without_retyping_the_symbol(env: dict[str, Path],
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    example(env, monkeypatch, "ZZQU.UK,cfd,USD", "ZZQU.UK,etf,EUR")
    use(env, "")
    seed(env["data"], "ZZQU.UK", 110.0, None)
    at = type_symbol(run_app(), "ZZQU.UK", "cfd")
    assert lines(at) == [shown(110.0, "GBp")]  # fără profil: sufixul
    use(env, "example")  # Setări
    at.run()
    assert lines(at) == [shown(110.0, "USD")]
    at.selectbox(key="add_kind").set_value("etf")
    at.run()
    assert lines(at) == [shown(110.0, "EUR")]
    table = env["data"].parent / "brokers" / "example" / "instruments.csv"  # tabelul reimportat: același broker
    text = table.read_text(encoding="utf-8")
    table.write_text(text.replace("ZZQU.UK,etf,EUR", "ZZQU.UK,etf,USD") + "\n", encoding="utf-8")
    at.run()
    assert lines(at) == [shown(110.0, "USD")]
    services.save_quote_currency(env["data"], "ZZQU.UK", "GBP")  # coloana „Moneda prețurilor”
    at.run()
    assert lines(at) == [shown(110.0, "GBP")]


def test_the_first_download_in_the_form_already_gives_the_source_currency(env: dict[str, Path],
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline

    provider = Provider("ZZNEW", 50.0, "EUR")
    monkeypatch.setattr(pipeline, "build_data_manager", lambda cache, interval="1d", csv=None: DataManager(
        DataManagerConfig(cache_dir=cache), [provider]))
    at = type_symbol(run_app(), "ZZNEW", "shares")
    assert lines(at) == [shown(50.0, "EUR")] and provider.calls == 1
    at.run()
    assert lines(at) == [shown(50.0, "EUR")] and provider.calls == 1  # nicio cerere în plus


def test_the_profile_is_not_read_again_while_the_form_is_filled_and_a_failed_read_is_not_kept(
        env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    example(env, monkeypatch, "ZZQU.UK,cfd,USD")
    seed(env["data"], "ZZQU.UK", 110.0, None)
    at = run_app()
    calls: list[int] = []
    original, broken = services.load_broker, [True]

    def counted(*a: Any, **k: Any) -> Any:
        calls.append(1)
        if broken[0]:
            raise services.BrokerError("example", ["blocat"])
        return original(*a, **k)

    monkeypatch.setattr(services, "load_broker", counted)
    type_symbol(at, "ZZQU.UK", "cfd")
    assert lines(at) == [shown(110.0, "GBp")]  # profilul nu se poate citi acum
    broken[0] = False
    at.run()
    assert lines(at) == [shown(110.0, "USD")]
    calls.clear()
    at.run()
    with_symbol = len(calls)
    at.text_input(key="add_symbol").input("")
    at.run()
    calls.clear()
    at.run()
    assert with_symbol == len(calls)  # simbolul scris în formular nu costă o citire a tabelului brokerului pe rulare


@pytest.mark.parametrize("first, then", [("ro", "en"), ("en", "ro")])
def test_the_unknown_currency_is_told_in_the_current_language(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                             first: str, then: str) -> None:
    seed(env["data"], "ZZK.KS", 70.0, None)
    monkeypatch.setenv("QUANT_RISK_LANG", first)
    at = type_symbol(run_app(), "ZZK.KS", "shares")
    monkeypatch.setenv("QUANT_RISK_LANG", then)
    at.run()
    with i18n.using(then):
        assert lines(at) == [shown(70.0, f"({t('currency.unknown')})")]


def test_the_wizard_form_shows_the_resolved_currency(first_run: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    import wizard

    home = first_run["home"]
    example({"data": home}, monkeypatch, "ZZQU.UK,cfd,USD")
    store = Store(home / "watchlist.sqlite")
    services.save_wizard_state(store, wizard.WizardState(step="done", choice="other", profile="example", currency="EUR"))
    data = Path(os.environ["QUANT_RISK_DATA_DIR"])
    seed(data, "ZZD.DE", 50.0, "USD")
    seed(data, "ZZQU.UK", 110.0, None)
    at = type_symbol(run_app(), "ZZD.DE", "shares", "wz_f")
    assert lines(at) == [shown(50.0, "USD")]
    type_symbol(at, "ZZQU.UK", "cfd", "wz_f")
    assert lines(at) == [shown(110.0, "USD")]


def test_the_row_currency_is_read_again_when_the_preset_table_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Amprenta memo-ului are și tabelul presetului livrat (o actualizare a programului cât rulează, alt folder de adaptoare)."""
    import broker
    from instrument import InstrumentConfig

    adapters = tmp_path / "adapters"
    src = Path(test_streamlit_app.__file__).resolve().parents[1] / "brokers" / "example"
    shutil.copytree(src, adapters / "zz" / "preset_ro")
    profile = adapters / "zz" / "preset_ro" / "profile.toml"
    monkeypatch.setattr(broker, "ADAPTERS_DIR", adapters)
    seen: list[str] = []

    def resolved(symbol: str, kind: str, *a: Any, **k: Any) -> Any:
        seen.append(symbol)
        return type("R", (), {"row_currency": "USD" if len(seen) == 1 else "EUR"})()

    monkeypatch.setattr(services, "resolve_costs", resolved)
    paths = services.AppPaths(data_dir=tmp_path / "d", reports_dir=tmp_path / "r", instrument_toml=tmp_path / "i.toml",
                              brokers_dir=tmp_path / "b")
    params = replace(FAST, broker="zz")
    configs = {"cfd": InstrumentConfig("cfd")}
    assert profile.is_file()

    def label() -> str:
        return services.item_currency("ZZQU.UK", "cfd", params, paths, configs).price_label(1.0)

    assert label() == "USD" and label() == "USD" and len(seen) == 1
    table = adapters / "zz" / "preset_ro" / "instruments.csv"
    table.write_text(table.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert label() == "EUR" and len(seen) == 2
