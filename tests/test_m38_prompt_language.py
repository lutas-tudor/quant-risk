"""Misiunea 38 (E3): niciun text în limba greșită — promptul cerut în altă limbă decât raportul e identic cu cel al unui
raport în limba lui; override-urile, eticheta monedei necunoscute, documentele, cursul, dividendele se refac.

Un text își pierde rețeta (``i18n.Text``) într-un f-string sau în ``"".join``: rămâne în limba în care a fost scris.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

import analyze
import i18n
import simulation
from broker import (ManualOverride, PlatformConfirmation, cost_banner_lines, effective_spreads, load_broker, pct_text,
                    resolve_instrument_config, spread_text)
from currency import QuoteCurrency
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from quotes import make_quote
from test_i18n import SyntheticProvider, profile_strings, romanian_lines

ROOT = Path(__file__).resolve().parents[1]
CLI = "instrument.manual_values_from.linia_de_comanda"


# --------------------------------------------------------------------------- #
# Bucățile: fiecare text se reface în cealaltă limbă
# --------------------------------------------------------------------------- #
def _cli_origin() -> Any:
    return i18n.t(CLI)


@pytest.mark.parametrize("there,back", [("ro", "en"), ("en", "ro")])
@pytest.mark.parametrize("key,value", [("leverage", 20.0), ("spread_pct", 0.0033), ("commission_min_eur", 3.0),
                                       ("financing_daily_rate", 0.00025), ("margin_closeout_level", 0.4),
                                       ("monthly_turnover_eur", 60_000.0), ("fx_fee_pct", 0.0032)])
def test_a_manual_override_is_rebuilt_in_the_other_language(key: str, value: float, there: str, back: str) -> None:
    for same in (False, True):
        for origin in (_cli_origin, lambda: make_quote(206.12, 206.71).origin(_cli_origin()), lambda: "instrument.toml"):
            with i18n.using(there):
                text = ManualOverride(key, value, origin(), same).text
            with i18n.using(back):
                want = str(ManualOverride(key, value, origin(), same).text)
            assert str(i18n.relang(text, back)) == want


def _resolved() -> Any:
    return resolve_instrument_config(
        "SAP.DE", load_broker("example", ROOT / "brokers"), kind="cfd",
        user_overrides={"leverage": 20.0, "spread_pct": 0.00333, "financing_daily_rate": 0.0002, "commission_min_eur": 3.0,
                        "margin_closeout_level": 0.4},
        override_origin={"leverage": i18n.t(CLI), "spread_pct": make_quote(206.12, 206.71).origin(i18n.t(CLI)),
                         "financing_daily_rate": i18n.t(CLI), "commission_min_eur": i18n.t(CLI),
                         "margin_closeout_level": i18n.t(CLI)})


@pytest.mark.parametrize("there,back", [("ro", "en"), ("en", "ro")])
def test_the_whole_resolution_is_rebuilt_in_the_other_language(there: str, back: str) -> None:
    """Bannerul, proveniența, avertismentele, documentele."""
    with i18n.using(there):
        res = _resolved()
        banner, prov = cost_banner_lines(res, res), [(p.label, p.value, p.detail, p.note) for p in res.provenance]
        warnings = list(res.warnings)
    with i18n.using(back):
        ref = _resolved()
        want = ([str(x) for x in cost_banner_lines(ref, ref)],
                [tuple(str(x) for x in (p.label, p.value, p.detail, p.note)) for p in ref.provenance],
                [str(x) for x in ref.warnings])
    got = ([str(x) for x in i18n.relang_deep(banner, back)],
           [tuple(str(i18n.relang(x, back)) for x in row) for row in prov],
           [str(i18n.relang(x, back)) for x in warnings])
    assert got == want


def test_the_unknown_currency_label_is_rebuilt() -> None:
    with i18n.using("ro"):
        label = QuoteCurrency(None).price_label()
        assert str(label) == "(monedă necunoscută)"
    assert str(i18n.relang(label, "en")) == "(unknown currency)"


def _document() -> Any:
    docs = load_broker("example", ROOT / "brokers").documents
    return next(iter(docs.values() if hasattr(docs, "values") else docs))


def test_percentages_documents_and_confirmations_are_rebuilt() -> None:
    with i18n.using("ro"):
        pct = pct_text(0.00333)
        doc = _document().describe()
        seen = PlatformConfirmation("platforma", dt.date(2026, 10, 21)).describe()
    with i18n.using("en"):
        want = (str(pct_text(0.00333)), str(_document().describe()))
    assert (str(i18n.relang(pct, "en")), str(i18n.relang(doc, "en"))) == want
    assert "21.10.2026" in str(seen) and "2026-10-21" in str(i18n.relang(seen, "en"))


def test_the_spread_names_are_english_in_english() -> None:
    cfg = InstrumentConfig("cfd", spread_pct=0.001, spread_entry_pct=0.001, spread_exit_pct=0.0015, spread_stress_pct=0.0031)
    with i18n.using("en"):
        text = str(spread_text(effective_spreads(cfg)))
        assert "entry" in text and "stress" in text and "intrare" not in text and "stres " not in text + " "
        res = resolve_instrument_config("SAP.DE", load_broker("example", ROOT / "brokers"), kind="cfd",
                                        user_overrides={"spread_entry_pct": 0.0001, "financing_annual_rate": 0.9})
        for line in [*res.warnings, *(p.value for p in res.provenance), *(p.note for p in res.provenance)]:
            assert not re.search(r"\b(intrare|stres|mult)\b", str(line)), line
    with i18n.using("ro"):
        assert "intrare" in str(spread_text(effective_spreads(cfg))) and "stres" in str(spread_text(effective_spreads(cfg)))


# --------------------------------------------------------------------------- #
# Detectorul, cap la cap: promptul nu depinde de limba raportului
# --------------------------------------------------------------------------- #
class Provider(SyntheticProvider):
    """Datele sintetice din ``test_i18n``, plus un salt / split / o lacună (JMP) și dividende (DIV)."""

    def fetch(self, symbol: str, interval: str, start: Any = None, end: Any = None) -> pd.DataFrame:
        df = super().fetch(symbol, interval, None, None)
        if symbol.startswith("JMP"):
            for c in ("Open", "High", "Low", "Close", "Adj Close"):
                df.loc[df.index[1500:], c] = df.loc[df.index[1500:], c] * 4.0
                df.loc[df.index[1800:], c] = df.loc[df.index[1800:], c] / 2.0
            df = df.drop(df.index[1600:1620])
        if symbol.startswith("NEW"):  # o listare recentă: GARCH e sărit (sub 250 de randamente)
            df = df.iloc[-200:]
        return df[(df.index >= start) if start is not None else slice(None)]

    def fetch_dividends(self, symbol: str) -> pd.Series | None:
        if symbol.startswith("DIV"):
            return pd.Series([2.0, 1.5, 2.1, 1.6], index=pd.DatetimeIndex(["2024-03-15", "2024-09-16", "2025-03-14",
                                                                           "2025-09-15"]))
        return None


BROKER = ["--broker", "example"]
#: Configurațiile detectorului: nivelurile „+20” / „-8” sunt procente, „=0.999” fracții din ultimul preț.
CONFIGS: dict[str, list[str]] = {
    "overrides": ["SAP.DE", "--instrument", "cfd", "--target", "+20", "--stop", "-8", "--capital", "10000", *BROKER,
                  "--leverage", "20", "--closeout", "0.4", "--financing-rate", "0.07", "--commission-min", "3",
                  "--monthly-turnover", "60000", "--compare-shares"],
    "unknown_currency": ["FOO.XX", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "10000",
                         "--spread-pct", "0.001"],
    "quotes": ["SAP.DE", "--instrument", "cfd", "--target", "+20", "--stop", "-8", "--capital", "10000", *BROKER, "--bid",
               "=0.999", "--ask", "=1.001", "--shares-bid", "=0.9995", "--shares-ask", "=1.0005", "--levels-grid"],
    "usd": ["AAPL.US", "--instrument", "cfd", "--target", "+20", "--stop", "-8", *BROKER, "--fx-rate", "0.9",
            "--shares-spread-pct", "0.0005"],
    "dividends": ["DIV.DE", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "10000", *BROKER],
    "jumps": ["JMP.DE", "--instrument", "shares", "--target", "+20", "--stop", "-8"],
    "unknown_limit": ["FOO.XX", "--instrument", "cfd", "--stop", "-8", "--entry-mode", "limit", "--entry", "-3", *BROKER,
                      "--capital", "2000", "--levels-grid"],
    "spreads": ["DIV.DE", "--instrument", "cfd", "--target", "+20", "--capital", "3000", *BROKER, "--notional", "9000",
                "--spread-entry", "0.001", "--spread-exit", "0.0015", "--spread-stress", "0.0031"],
    "pence": ["VOD.L", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "500", "--fx-rate",
              "1.15", "--dividend-yield-pct", "0.05"],
    "etf_limit_close": ["EXSA.DE", "--instrument", "etf", "--target", "+15", "--stop", "-6", "--capital", "10000", *BROKER,
                        "--entry-mode", "limit", "--entry", "-3", "--ter", "0.002", "--levels-mode", "close"],
    "no_costs": ["^GSPC", "--instrument", "cfd", "--target", "+20", "--capital", "10000", "--leverage", "20",
                 "--spread-pct", "0.001", "--financing-rate", "0.06"],
    # revizuirea E3: taxa locală, pasul de cantitate, „Fără alocare”, un model sărit
    "tax_fractional": ["MC.PA", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "10000", *BROKER,
                       "--fractional"],
    "no_allocation": ["SAP.DE", "--instrument", "shares", "--capital", "10000", *BROKER],
    "skipped_model": ["NEW.DE", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "10000"],
}
FAST = ("overrides", "unknown_currency")


def _prompt(tmp_path: Path, manager: DataManager, name: str, lang: str, prompt_lang: str) -> tuple[str, str]:
    argv = CONFIGS[name]
    last = float(manager.load(argv[0]).frame["Adj Close"].iloc[-1])
    args = []
    for a in argv:
        if re.fullmatch(r"[+-]\d+", a):
            a = f"{last * (1 + float(a) / 100):.2f}"
        elif re.fullmatch(r"=\d\.\d+", a):
            a = f"{last * float(a[1:]):.4f}"
        args.append(a)
    out = tmp_path / f"{lang}_{prompt_lang}"
    empty = tmp_path / "gol.toml"
    empty.write_text("", encoding="utf-8")
    code = analyze.main([*args, "--instrument-config", str(empty), "--paths", "300", "--horizons", "3m,1y", "--no-replay",
                         "--no-sensitivity", "--out-dir", str(out), "--no-clipboard", "--no-journal", "--lang", lang,
                         "--prompt-lang", prompt_lang])
    assert code == 0
    prompt = next(out.glob("*_prompt.txt")).read_text(encoding="utf-8")
    return re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d(:\d\d)?|\d\d\.\d\d\.\d{4} \d\d:\d\d(:\d\d)?", "<ora>", prompt), str(out)


@pytest.mark.parametrize("name", [n if n in FAST else pytest.param(n, marks=pytest.mark.slow) for n in CONFIGS])
def test_the_prompt_does_not_depend_on_the_language_of_the_report(name: str, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    prompts = {(a, b): _prompt(tmp_path, manager, name, a, b)[0] for a in ("ro", "en") for b in ("ro", "en")}
    for lang, other in (("en", "ro"), ("ro", "en")):
        good, got = prompts[lang, lang].splitlines(), prompts[other, lang].splitlines()
        wrong = [(a, b) for a, b in zip(good, got) if a != b]
        assert not wrong, f"{len(wrong)} rânduri ale promptului {lang} rămân din raportul {other}: {wrong[:3]}"
        assert len(good) == len(got)
    data = profile_strings(ROOT / "brokers")
    assert not romanian_lines(prompts["en", "en"], data), romanian_lines(prompts["en", "en"], data)[:10]
    shutil.rmtree(tmp_path / "cache", ignore_errors=True)


@pytest.mark.parametrize("there,back", [("ro", "en"), ("en", "ro")])
def test_the_app_writes_the_prompt_in_the_chosen_language(there: str, back: str, tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """Drumul aplicației (Setări → limba promptului): valorile din ``instrument.toml`` și răspunsul despre rulaj."""
    import dataclasses

    import services
    from store import Store

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    brokers = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    paths = services.AppPaths(data_dir=tmp_path / "data", brokers_dir=brokers, reports_dir=tmp_path / "rep")
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    manager = DataManager(DataManagerConfig(cache_dir=paths.cache_dir), [Provider()])
    last = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    prompts = {}
    for lang in (there, back):
        with i18n.using(lang):
            store = Store(tmp_path / f"{lang}.sqlite")
            added = store.add_item("SAP.DE", "cfd", target=round(last * 1.2, 2), stop=round(last * 0.92, 2))
            item = added if hasattr(added, "symbol") else store.get_item(added)
            params = dataclasses.replace(services.AnalysisParams(), broker="example", capital=10_000.0, journal=False,
                                         replay=False, sensitivity=False, horizons="1y", turnover_mode="amount",
                                         monthly_turnover=60_000.0, prompt_lang=back, n_paths=300)
            out = services.analyze_item(store, item, manager, paths, params,
                                        InstrumentConfig("cfd", leverage=10.0, commission_min_eur=2.5))
            prompts[lang] = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d(:\d\d)?|\d\d\.\d\d\.\d{4} \d\d:\d\d(:\d\d)?", "<ora>", out.prompt)
    good, got = prompts[back].splitlines(), prompts[there].splitlines()
    wrong = [(a, b) for a, b in zip(good, got) if a != b]
    assert not wrong and len(good) == len(got), f"{len(wrong)} rânduri: {wrong[:3]}"


# --------------------------------------------------------------------------- #
# Nota scanării fără profil: expunerea reală
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang,false_text,true_text", [("ro", "pe tot capitalul", "1× capitalul"),
                                                       ("en", "on all the capital", "1× the capital")])
def test_the_scan_note_without_a_profile_says_the_real_exposure(lang: str, false_text: str, true_text: str) -> None:
    import scan

    cfg = InstrumentConfig("cfd", leverage=20.0, spread_pct=0.001)
    with i18n.using(lang):
        note = str(scan._instrument_note(scan.ScanSettings(instrument=cfg)))
        assert false_text not in note and true_text in note
        # levierul schimbă totuși marja, închiderea forțată și plafonul poziției: rămâne scris
        assert "20:1" in note and ("marja" in note if lang == "ro" else "margin" in note)  # i18n: date
        full = str(scan._instrument_note(scan.ScanSettings(instrument=InstrumentConfig("cfd", leverage=1.0, spread_pct=0.001))))
        assert "1×" not in full and "100%" in full  # marja 100%: chiar tot capitalul, fără levier (text neschimbat)
        shares = str(scan._instrument_note(scan.ScanSettings(instrument=InstrumentConfig("shares", spread_pct=0.001))))
        assert "1×" not in shares
    # martorul: expunerea pe care o folosește scanarea fără stop = 1× capitalul, oricât ar fi levierul
    from instrument import build_plan

    plan, _ = build_plan(cfg, 100.0, None, 252, capital=10_000.0, allocation=1.0)
    assert plan is not None and plan.notional == pytest.approx(10_000.0)
