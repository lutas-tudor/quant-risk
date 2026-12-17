"""Misiunea 39 (E5): „fără dividende” spus de sursă, dar contrazis de prețurile ajustate.

O serie goală explicită folosea deja estimarea din preț, fără nicio notă; una negoală fără nimic în ultimele 12 luni dădea
„0,00% pe an (dividende în numerar, din sursa de date)”, deci nicio reținere pe dividend.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import alerts
import dividends
import i18n
import pipeline
import simulation
from currency import resolve_currency
from data_manager import DIVIDENDS_ANSWERED, CsvProvider, DataManager, DataManagerConfig, ProviderError
from instrument import InstrumentConfig

ROOT = Path(__file__).resolve().parents[1]
IDX = pd.bdate_range("2020-01-06", "2026-10-30")
CLOSE = 100 * np.exp(np.cumsum(np.random.default_rng(3).normal(0.0, 0.012, len(IDX))))
PAID = {"2025-11-14": 2.0, "2026-05-15": 2.0}
OLD = {"2023-05-15": 1.5, "2024-05-15": 1.5}


def frame(paid: dict[str, float] | None = None, close: np.ndarray | None = None) -> pd.DataFrame:
    """Prețuri cu Adj Close ajustat ca la Yahoo (înmulțit cu 1 − D / închiderea dinaintea datei ex)."""
    c = np.asarray(CLOSE if close is None else close, dtype=float)
    adj = c.copy()
    for day, amount in (paid or {}).items():
        i = int(IDX.searchsorted(pd.Timestamp(day)))
        adj[:i] *= 1 - amount / c[i - 1]
    return pd.DataFrame({"Open": c, "High": c * 1.004, "Low": c * 0.996, "Close": c, "Adj Close": adj, "Volume": 1e6}, index=IDX)


def answer(values: dict[str, float]) -> pd.Series:
    s = pd.Series(list(values.values()), index=pd.to_datetime(list(values)), dtype=float)
    s.attrs[DIVIDENDS_ANSWERED] = True
    return s


class Source:
    name = "fals"

    def __init__(self, prices: pd.DataFrame, out: Any) -> None:
        self.prices, self.out, self.calls = prices, out, 0

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        return self.prices if start is None else self.prices[self.prices.index >= pd.Timestamp(start)]

    def fetch_dividends(self, symbol: str) -> Any:
        self.calls += 1
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


def manager(tmp_path: Path, source: Any, **config: Any) -> DataManager:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=None, **config), [source])
    dm.load("SAP.DE")
    return dm


def applied(dm: DataManager, symbol: str = "SAP.DE", **kw: Any) -> tuple[Any, str | None]:
    """``(randamentul, nota)`` ca în analiză și în scanare."""
    f = dm.load("SAP.DE").frame
    out = pipeline.apply_dividends(None, dm, "SAP.DE", f, InstrumentConfig("cfd"), None,
                                   resolve_currency(symbol, None, None, None).quote, None, 1.0, **kw)
    return out[0], out[-1]


def note() -> str:
    return str(i18n.t("alerts.match.dividends_contradicted"))


# ------------------------------------------------------------------------- cazul contrazis
def test_an_explicit_empty_answer_is_told_and_the_estimate_stays(tmp_path: Path) -> None:
    got, text = applied(manager(tmp_path, Source(frame(PAID), answer({}))))
    assert text is not None and text.startswith(note())
    assert got.source == "estimat" and got == dividends.ttm_yield(frame(PAID)) and got.value > 0.015


def test_a_series_without_anything_in_twelve_months_is_not_zero_percent(tmp_path: Path) -> None:
    got, text = applied(manager(tmp_path, Source(frame(OLD | PAID), answer(OLD))))
    assert got.source == "estimat" and got.value == pytest.approx(4.0 / CLOSE[-1], rel=0.01)
    assert text is not None and text.startswith(note())


def test_the_confirmed_empty_answer_already_in_the_cache_is_told_too(tmp_path: Path) -> None:
    source = Source(frame(PAID), answer({}))
    dm = manager(tmp_path, source)
    dm.load_dividends("SAP.DE")
    calls, source.out = source.calls, ProviderError("jos")
    assert str(applied(dm)[1]).startswith(note()) and source.calls == calls  # cache proaspăt: nicio cerere
    meta = tmp_path / "c" / "SAP.DE__dividends.meta.json"
    data = json.loads(meta.read_text("utf-8"))
    data["fetched_at"] = "2026-01-01T00:00:00+00:00"
    meta.write_text(json.dumps(data), "utf-8")
    assert applied(dm)[1] is None  # gol vechi și sursa jos: nu se știe ce ar răspunde


def test_prices_in_pence_give_no_estimate_only_the_note(tmp_path: Path) -> None:
    for out in (answer({}), answer(OLD)):
        got, text = applied(manager(tmp_path / str(len(out)), Source(frame(OLD | PAID), out)), symbol="VOD.L")
        assert not got.known and text is not None and text.startswith(note())
        assert str(text) == str(i18n.t("pipeline.dividends_contradicted_unknown"))


# ------------------------------------------------------------------------- fără alarme false
def _rounded(paid: dict[str, float] | None) -> pd.DataFrame:
    f = frame(paid)
    f[["Close", "Adj Close"]] = (f[["Close", "Adj Close"]] * 0.37).round(2)  # preț mic, 2 zecimale, raport ≠ 1
    return f


def _float32(paid: dict[str, float] | None) -> pd.DataFrame:
    f = frame(paid)
    f["Adj Close"] = f["Adj Close"].astype(np.float32).astype(float)
    f["Close"] = f["Close"].astype(np.float32).astype(float)
    return f


def _split(ratio: float) -> pd.DataFrame:
    f = frame()
    i = len(f) - 60
    f.iloc[:i, f.columns.get_loc("Close")] = f["Close"].iloc[:i] * ratio  # Close neajustat pentru split
    return f


def _bad_bar() -> pd.DataFrame:
    f = frame()
    f.iloc[-40, f.columns.get_loc("Close")] *= 1.03  # o bară stricată care revine
    return f


NO_DIVIDENDS = {"capitalizare": frame(), "float32": _float32(OLD), "rotunjit": _rounded(OLD), "split": _split(2.0),
                "bara_stricata": _bad_bar()}


@pytest.mark.parametrize("name", sorted(NO_DIVIDENDS))
@pytest.mark.parametrize("out", [{}, OLD], ids=["gol", "vechi"])
def test_a_real_no_dividends_is_left_alone(tmp_path: Path, name: str, out: dict[str, float]) -> None:
    """ETF de capitalizare (Adj = Close), prețuri neajustate, un split neajustat, zgomotul float32 / al rotunjirii."""
    f = NO_DIVIDENDS[name]
    got, text = applied(manager(tmp_path, Source(f, answer(out))))
    assert text is None
    want = dividends.dividend_yield(f, cash=answer(out), unit="EUR")
    assert (got.value, got.source) == (want.value, want.source)


def test_without_the_adjusted_price_nothing_is_contradicted() -> None:
    f = frame(PAID).drop(columns="Adj Close")
    assert not dividends.contradicts_no_dividends(answer({}), f)
    assert not dividends.contradicts_no_dividends(answer({}), None)
    assert not dividends.contradicts_no_dividends(answer({}), frame(PAID).iloc[:0])


def test_the_true_series_the_manual_value_and_a_failed_update_are_unchanged(tmp_path: Path) -> None:
    got, text = applied(manager(tmp_path / "a", Source(frame(PAID), answer(PAID))))
    assert (got.source, got.n_dividends, text) == (dividends.CASH_SOURCE, 2, None)
    got, text = applied(manager(tmp_path / "b", Source(frame(PAID), answer({}))), dividend_yield_pct=0.01)
    assert (got.value, got.source, text) == (0.01, "manual", None)
    source = Source(frame(PAID), answer(OLD))
    dm = manager(tmp_path / "c", source, max_age_hours=0.0)
    dm.load_dividends("SAP.DE")
    source.out = ProviderError("jos")  # actualizare eșuată: nota M38, nu aceasta
    assert str(applied(dm)[1]).startswith(str(i18n.t("alerts.match.dividends_stale")))


def test_one_dividend_in_the_window_is_not_no_dividends(tmp_path: Path) -> None:
    """O serie PARȚIALĂ nu e „fără dividende” (rămâne ca înainte; vezi m39_de_decis)."""
    got, text = applied(manager(tmp_path, Source(frame(PAID), answer({"2025-11-14": 2.0}))))
    assert got.source == dividends.CASH_SOURCE and text is None


@pytest.mark.parametrize("amount,seen", [(5e-5, True), (2e-6, False)])
def test_the_threshold(amount: float, seen: bool) -> None:
    """Un dividend de 0,005% din preț (tip NVDA) e văzut; un salt de mărimea zgomotului float32, nu."""
    f = frame({"2026-05-15": amount * CLOSE[IDX.searchsorted(pd.Timestamp("2026-05-15")) - 1]})
    assert dividends.contradicts_no_dividends(answer({}), f) is seen


def test_an_ex_date_at_the_edge_of_the_window_is_in_the_series() -> None:
    """Data ex pe o zi nebursieră, la marginea celor 12 luni: seria o are, deci nu e „fără dividende”."""
    edge = IDX[-1] - pd.Timedelta(days=365)
    f = frame({str((edge + pd.Timedelta(days=1)).date()): 2.0})
    assert not dividends.contradicts_no_dividends(answer({str((edge - pd.Timedelta(days=1)).date()): 2.0}), f)


def test_a_date_just_outside_the_window_does_not_switch_the_check_off() -> None:
    """Revizuirea: o dată ex de acum 366–370 de zile făcea seria „recentă” pentru toată fereastra."""
    old = {str((IDX[-1] - pd.Timedelta(days=368)).date()): 2.0}
    f = frame(old | {"2026-10-28": 2.0})
    assert dividends.contradicts_no_dividends(answer(old), f)
    assert not dividends.contradicts_no_dividends(answer(old), frame(old))


def test_weekly_bars_do_not_contradict_a_series_that_has_the_dividend() -> None:
    """La 1wk eticheta barei e luni, iar data ex e după ea: seria are dividendul."""
    f = frame(OLD | {"2026-10-28": 2.0})
    weekly = f.resample("W-MON", label="left", closed="left").last()
    weekly.index = pd.DatetimeIndex(weekly.index)
    assert weekly.index[-1] < pd.Timestamp("2026-10-28")
    assert not dividends.contradicts_no_dividends(answer(OLD | {"2026-10-28": 2.0}), weekly)
    assert dividends.contradicts_no_dividends(answer(OLD), weekly)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_note_speaks_of_the_last_answer(lang: str) -> None:
    """Răspunsul poate fi din cache (sub 12 ore): nota nu spune că sursa a fost întrebată acum."""
    with i18n.using(lang):
        for key in ("estimate", "unknown"):
            text = str(i18n.t(f"pipeline.dividends_contradicted_{key}"))
            assert ("ultimul răspuns al sursei" if lang == "ro" else "the source's last answer") in text, text  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("fresh", [True, False])
@pytest.mark.parametrize("paid", [PAID, {"2026-10-28": 2.0}])
def test_your_own_file_is_named_not_the_source(tmp_path: Path, lang: str, fresh: bool, paid: dict[str, float]) -> None:
    """Revizuirea globală: seria contrazisă vine din fișierul propriu (Yahoo nici nu e întrebat), dar nota da vina pe „sursă”."""
    folder = tmp_path / "Zzprivat"
    folder.mkdir()
    rows = "".join(f"{day},{amount}\n" for day, amount in OLD.items())
    (folder / "SAP.DE_dividends.csv").write_text("Date,Dividends\n" + rows, encoding="utf-8")
    source = Source(frame(OLD | paid), answer(OLD | paid))
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=None), [CsvProvider(folder), source])
    dm.load("SAP.DE")
    if fresh:
        dm.load_dividends("SAP.DE")  # a doua oară vine din cache
    with i18n.using(lang):
        _, text = applied(dm)
        assert source.calls == 0 and text is not None and str(text).startswith(note())
        assert "SAP.DE_dividends.csv" in str(text) and "Zzprivat" not in str(text)
        # seria vine de la ultima citire a fișierului (cel mult 12 ore): nota nu afirmă ce e în el acum
        assert ("la ultima citire" if lang == "ro" else "when it was last read") in str(text), text
        assert ("la următoarea actualizare a dividendelor" if lang == "ro" else "at the next update of the dividends") in str(text)  # i18n: date
        for word in ("ultimul răspuns al sursei", "the source's last answer"):  # i18n: date
            assert word not in str(text), text
        assert alerts.classify(str(text)) == ("dividends_contradicted", alerts.INFO)
        (folder / "SAP.DE_dividends.csv").unlink()  # șters: răspunde sursa prețurilor
        got, text = applied(dm)
        assert text is None and source.calls == 1 and got.source != "estimat"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_your_own_file_at_prices_that_give_no_estimate(tmp_path: Path, lang: str) -> None:
    """Prețuri în pence: nicio estimare din preț, deci nota nu spune că se folosește una."""
    folder = tmp_path / "Zzprivat"
    folder.mkdir()
    (folder / "SAP.DE_dividends.csv").write_text("Date,Dividends\n2023-05-15,1.5\n", encoding="utf-8")
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=None),
                     [CsvProvider(folder), Source(frame(OLD | PAID), answer(OLD))])
    with i18n.using(lang):
        got, text = applied(dm, "VOD.L")  # moneda prețurilor: pence
        assert not got.known and "SAP.DE_dividends.csv" in str(text)
        assert str(text) == str(i18n.t("pipeline.dividends_contradicted_own_unknown", file="SAP.DE_dividends.csv"))
        assert alerts.classify(str(text)) == ("dividends_contradicted", alerts.INFO)


# ------------------------------------------------------------------------- capăt la capăt
def analyse(tmp_path: Path, out: Any, name: str, kind: str = "cfd", broker: bool = True, prompt_lang: str | None = None) -> Any:
    from broker import load_broker, resolve_instrument_config
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    f = frame(OLD | PAID)
    res = resolve_instrument_config("SAP.DE", load_broker("example", ROOT / "brokers"), kind=kind)
    last = float(f["Close"].iloc[-1])
    sim, risk = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=5, models=("gbm",))
    return run_full_analysis("SAP.DE", manager(tmp_path / name, Source(f, out)),
                             levels=TradeLevels(None, last * 1.2, last * 0.9), capital=10_000.0, sim_config=sim, risk_config=risk,
                             out_dir=tmp_path / name, copy_prompt=False, archive=False, replay=False, sensitivity=False,
                             data_age=False, instrument=res.config, cost_sources=res if broker else None,
                             prompt_lang=prompt_lang)


def ev(res: Any) -> float:
    return res.execution.stats["gbm"]["1y"].ev_eur


@pytest.mark.parametrize("prompt_lang", ["ro", "en"])
def test_the_figures_and_the_note_of_a_whole_analysis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prompt_lang: str) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    none = analyse(tmp_path, None, "fara")  # sursa nu știe: estimarea
    empty = analyse(tmp_path, answer({}), "gol", prompt_lang=prompt_lang)
    old = analyse(tmp_path, answer(OLD), "vechi", prompt_lang=prompt_lang)
    assert none.execution.plan.dividend_tax_rate > 0
    assert ev(empty) == ev(none) == ev(old)  # aceeași estimare, aceeași reținere
    for res in (empty, old):
        found = [a for a in res.alerts.items if a.key == "dividends_contradicted"]
        assert len(found) == 1 and found[0].severity == alerts.INFO
        with i18n.using(prompt_lang):
            assert res.prompt.count(note()) == 1
        assert res.html_path.read_text(encoding="utf-8").count(note()) == 1
    assert not [a for a in none.alerts.items if a.key == "dividends_contradicted"]


def test_without_a_broker_rate_only_the_note_appears(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    assert ev(analyse(tmp_path, answer(OLD), "a", "shares", broker=False)) == ev(analyse(tmp_path, answer(PAID | OLD), "b",
                                                                                         "shares", broker=False))


def test_the_scan_row_says_it_once_and_only_with_a_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scan
    from broker import load_broker

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    for name, broker in (("cu", load_broker("example", ROOT / "brokers")), ("fara", None)):
        source = Source(frame(OLD | PAID), answer(OLD))
        dm = manager(tmp_path / name, source)
        settings = scan.ScanSettings(n_paths=200, horizons={"1y": 1.0}, models=("gbm",), broker=broker,
                                     instrument=InstrumentConfig("cfd"), target_pct=0.2, stop_pct=0.1)
        row = scan.analyze_scan_item(scan.ScanItem("SAP.DE", "SAP.DE", "SAP.DE", ("SAP.DE",)), dm, settings)
        assert isinstance(row, scan.ScanRow), row
        assert sum(note() in str(n) for n in row.notes) == (1 if broker else 0)
        assert source.calls == (1 if broker else 0)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_rule_is_informative_in_both_languages(lang: str) -> None:
    with i18n.using(lang):
        for key in ("estimate", "unknown"):
            text = i18n.t(f"pipeline.dividends_contradicted_{key}")
            assert alerts.classify(str(text)) == ("dividends_contradicted", alerts.INFO)
