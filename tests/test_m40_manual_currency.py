"""Misiunea 40 (E5, F3): o monedă setată manual pe care metadatele sursei o contrazic nu dădea niciun semn (doar „Conversie
automată … 1 USD = 0,8906 EUR”), deși cantitatea și sumele în EUR se calculau cu ea. Acum avertismentul „înșală” (regula
``currency_mismatch``), la fel în analiză (raport, prompt), scanare / „Comparare”; ordinea de rezolvare și cifrele rămân
aceleași. Fără metadate sau la coincidență: nimic.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import alerts
import currency
import repo_layout
import i18n
import simulation
from currency import resolve_currency

HAS_STREAMLIT = importlib.util.find_spec("streamlit") is not None
if HAS_STREAMLIT:
    import test_streamlit_app

    env = test_streamlit_app.env  # fixtura aplicației (foldere izolate)


@pytest.fixture(autouse=True)
def _memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)


# --------------------------------------------------------------------------- #
# Regula (currency): un singur loc
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_manual_value_the_source_contradicts_misleads(lang: str) -> None:
    rc = resolve_currency("SAP.DE", None, "EUR", manual="USD")
    assert (rc.quote.code, rc.source) == ("USD", "manual")  # ordinea M36 neschimbată: valoarea manuală decide
    with i18n.using(lang):
        text = currency.data_warning("SAP.DE", rc)
        assert text is not None and "USD" in text and "EUR" in text
        assert alerts.classify(str(text)) == ("currency_mismatch", alerts.MISLEADS)


def test_the_unit_counts_like_for_the_suffix() -> None:
    assert currency.data_warning("ZZGB.L", resolve_currency("ZZGB.L", None, "GBp", manual="GBP")) is not None
    assert currency.data_warning("ZZGB.L", resolve_currency("ZZGB.L", None, "GBP", manual="GBp")) is not None


def test_a_source_code_the_program_does_not_convert_is_named_like_next_to_a_row() -> None:
    """Ca la rând (M37 r7: rândul EUR + sursa CZK = ``row_data``), valoarea manuală lângă un cod neconvertit."""
    rc = resolve_currency("SAP.DE", None, "CZK", manual="EUR")
    assert rc.quote.code == "EUR" and rc.unconverted is None
    text = currency.data_warning("SAP.DE", rc)
    assert text is not None and "CZK" in text and "EUR" in text


def test_a_row_that_agrees_with_the_manual_value_does_not_hide_the_source() -> None:
    """Fără valoare manuală, rândul USD + sursa EUR dă deja ``row_data``; aceeași valoare scrisă manual nu-l mai ascunde."""
    assert currency.data_warning("ZZ.DE", resolve_currency("ZZ.DE", "USD", "EUR")) is not None
    assert currency.data_warning("ZZ.DE", resolve_currency("ZZ.DE", "USD", "EUR", manual="USD")) is not None


@pytest.mark.parametrize(("symbol", "row", "source", "manual"), [
    ("SAP.DE", None, None, "USD"),     # fără metadate (cache vechi, CSV): nimic, ca azi
    ("SAP.DE", None, "EUR", "EUR"),    # coincidență
    ("VOD.L", None, "GBp", "GBp"),
    ("ZZQU.UK", "USD", None, "USD"),
    ("ZZQU.UK", "USD", "USD", "USD"),
    ("SAP.DE", None, "EUR", None),     # fără valoare manuală
])
def test_nothing_without_metadata_or_when_they_agree(symbol: str, row: str | None, source: str | None,
                                                     manual: str | None) -> None:
    assert currency.data_warning(symbol, resolve_currency(symbol, row, source, manual)) is None


def test_the_row_text_stays_the_same() -> None:
    """Rândul brokerului care contrazice valoarea manuală: același text ca azi (primul), chiar dacă și sursa o contrazice."""
    rc = resolve_currency("SAP.DE", "EUR", "EUR", manual="USD")
    expected = i18n.t("currency.data_warning.manual_row", symbol="SAP.DE", used="USD", row="EUR",
                      hint=i18n.hint("quote_currency"))
    assert rc.data_conflicts[0] == "manual_row" and str(currency.data_warning("SAP.DE", rc)) == str(expected)


def test_an_unconverted_manual_value_keeps_only_its_blocking_warning() -> None:
    rc = resolve_currency("SAP.DE", None, "EUR", manual="ZZZ")
    assert rc.unconverted == "ZZZ" and currency.data_warning("SAP.DE", rc) is None


# --------------------------------------------------------------------------- #
# Analiza (raport, prompt) și scanarea / „Comparare”: același text, cifrele identice
# --------------------------------------------------------------------------- #
class Provider:
    name = "synthetic"

    def __init__(self, source_currency: str | None) -> None:
        self.source_currency = source_currency

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range(end="2026-11-06", periods=900)
        c = np.exp(np.cumsum(np.random.default_rng(7).normal(0, 0.012, len(idx)))) * 200.0
        df = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Adj Close": c,
                           "Volume": 1e6}, index=idx)
        if self.source_currency:
            df.attrs["source_currency"] = self.source_currency
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def _analysis(tmp: Path, source: str | None):  # type: ignore[no-untyped-def]
    from data_manager import DataManager, DataManagerConfig
    from fx import fx_for
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    dm = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [Provider(source)])
    last = float(dm.load("ZZD.DE").frame["Close"].iloc[-1])
    assert dm.cached_currency("ZZD.DE") == source
    rc = resolve_currency("ZZD.DE", None, dm.cached_currency("ZZD.DE"), "USD")
    fx = fx_for("ZZD.DE", None, 0.9, "EUR", currency=rc.quote)
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"6m": 0.5}, n_paths=300, seed=5)
    return run_full_analysis("ZZD.DE", dm, levels=TradeLevels(None, last * 1.12, last * 0.94), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp / "o", copy_prompt=False,
                             sensitivity=False, replay=False, fx=fx, quote_currency="USD",
                             instrument=InstrumentConfig("shares"))


def _currency_alerts(res):  # type: ignore[no-untyped-def]
    return [a for a in res.alerts.items if a.key == "currency_mismatch"]


def test_the_analysis_shows_it_once_in_report_and_prompt_and_the_figures_do_not_move(tmp_path: Path) -> None:
    told = _analysis(tmp_path / "eur", "EUR")
    quiet = _analysis(tmp_path / "none", None)  # fără metadate: nimic, ca azi
    found = _currency_alerts(told)
    assert len(found) == 1 and found[0].severity == alerts.MISLEADS and not _currency_alerts(quiet)
    html = Path(told.html_path).read_text(encoding="utf-8")
    prompt = told.prompt
    assert found[0].text in prompt and "moneda prețurilor e incertă" in html
    # cifrele: aceeași cantitate, același risc, aceeași simulare (avertismentul e doar text)
    assert (told.sizing.shares, told.sizing.risk_amount) == (quiet.sizing.shares, quiet.sizing.risk_amount)
    assert told.currency == quiet.currency


def test_the_scan_and_compare_note(tmp_path: Path) -> None:
    import scan
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider("EUR")])
    dm.load("ZZD.DE")
    item = scan.ScanItem("ZZD.DE", "ZZD.DE", "ZZD.DE")
    rows = {}
    for manual in (None, "USD"):
        settings = scan.ScanSettings(horizons={"6m": 0.5}, focus="6m", n_paths=200, target_pct=0.12, stop_pct=0.06,
                                     instrument=InstrumentConfig("shares"), capital=10000.0,
                                     quote_currency=lambda s, m=manual: m)
        rows[manual] = scan.analyze_scan_item(item, dm, settings)
    hits = [n for n in rows["USD"].notes if "moneda prețurilor e incertă" in str(n)]
    assert len(hits) == 1 and not [n for n in rows[None].notes if "moneda prețurilor e incertă" in str(n)]


# --------------------------------------------------------------------------- #
# „Listă”: același text, ca un st.warning (misiunea 40, E5)
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not HAS_STREAMLIT, reason="fără streamlit")
@pytest.mark.parametrize("case", ["contrazisa", "fara_valoare_manuala", "de_acord"])
def test_the_list_page_warns_with_the_same_text(env: dict, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    import services
    from store import Store
    from test_m39_form_currency import seed
    from test_streamlit_app import run_app

    seed(env["data"], "ZZD.DE", 200.0, "EUR")
    if case != "fara_valoare_manuala":
        services.save_quote_currency(env["data"], "ZZD.DE", "USD" if case == "contrazisa" else "EUR")
    Store(env["data"] / "watchlist.sqlite").add_item("ZZD.DE", "shares", None, None, 180.0, "", "now", None)
    at = run_app()
    assert not at.exception, [e.value for e in at.exception]
    with i18n.using("ro"), i18n.using_surface("app"):  # indicația din aplicație (coloana din „Listă”)
        expected = currency.data_warning("ZZD.DE", resolve_currency("ZZD.DE", None, "EUR", manual="USD"))
    warnings = [w.value for w in at.warning]
    if case == "contrazisa":
        assert expected is not None and warnings.count(str(expected)) == 1, warnings
    else:
        assert not any("moneda prețurilor e incertă" in w for w in warnings), warnings  # i18n: date


# --------------------------------------------------------------------------- #
# Revizuirea E5
# --------------------------------------------------------------------------- #
def _list_paths(tmp: Path):  # type: ignore[no-untyped-def]
    import services

    return services.AppPaths(data_dir=tmp / "data", reports_dir=tmp / "r", instrument_toml=tmp / "instrument.toml",
                             brokers_dir=tmp / "brokers")


def _items(*pairs: tuple[str, str]):  # type: ignore[no-untyped-def]
    from types import SimpleNamespace

    return [SimpleNamespace(symbol=s, instrument_kind=k) for s, k in pairs]


def test_the_list_does_not_read_the_broker_row_of_items_without_a_manual_value(tmp_path: Path,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """Fără nicio monedă setată manual nu există avertisment posibil: rândul brokerului (o citire a profilului, ~1–2 s, și
    la fiecare clic când profilul nu se încarcă) nu se mai caută pentru fiecare element al listei."""
    import services

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(services, "_row_currency", lambda s, k, *a, **kw: calls.append((s, k)) or "EUR")
    monkeypatch.setattr(services, "cached_source_currency", lambda s, p: "EUR")
    paths = _list_paths(tmp_path)
    items = _items(("ZZA.DE", "shares"), ("ZZB.DE", "cfd"), ("ZZC.DE", "etf"))
    assert services.manual_currency_warnings(items, services.AnalysisParams(), paths, {}) == []
    assert calls == []
    services.save_quote_currency(paths.data_dir, "ZZB.DE", "USD")  # doar elementul cu valoare manuală
    assert len(services.manual_currency_warnings(items, services.AnalysisParams(), paths, {})) == 1
    assert calls == [("ZZB.DE", "cfd")]


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize(("symbol", "source", "manual", "data"), [
    ("SAP.DE", "EUR", "USD", "EUR"),
    ("ZZGB.L", "GBp", "GBP", None),   # unitatea: aceeași etichetă ca în restul raportului
    ("ZZGB.L", "GBP", "GBp", None),
    ("SAP.DE", "CZK", "EUR", "CZK"),  # un cod neconvertit al sursei, numit ca atare
])
def test_the_manual_data_text_is_exactly_the_catalog_text(lang: str, symbol: str, source: str, manual: str,
                                                          data: str | None) -> None:
    """Revizuirea E5: textul exact (valoarea manuală pe locul „used”, sursa pe locul „data”), nu doar codurile undeva."""
    rc = resolve_currency(symbol, None, source, manual=manual)
    with i18n.using(lang):
        used = currency._shown(rc.quote)
        shown = data if data is not None else currency._shown(currency.parse_currency(source))
        expected = i18n.t("currency.data_warning.manual_data", symbol=symbol, used=used, data=shown,
                          hint=i18n.hint("quote_currency"))
        assert str(currency.data_warning(symbol, rc)) == str(expected)
        assert used != shown


def test_the_list_names_the_kind_when_one_symbol_gets_different_warnings(tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Revizuirea E5: același simbol ca CFD (rândul EUR) și ca acțiuni (fără rând) dă două texte diferite; fiecare spune
    tipul elementului. Un singur text pentru toate tipurile simbolului rămâne fără tip."""
    import instrument
    import services

    monkeypatch.setattr(services, "_row_currency", lambda s, k, *a, **kw: "EUR" if k == "cfd" else None)
    monkeypatch.setattr(services, "cached_source_currency", lambda s, p: "EUR")
    paths = _list_paths(tmp_path)
    services.save_quote_currency(paths.data_dir, "SAP.DE", "USD")
    with i18n.using("ro"):
        out = [str(w) for w in services.manual_currency_warnings(
            _items(("SAP.DE", "shares"), ("SAP.DE", "cfd")), services.AnalysisParams(), paths, {})]
        assert len(out) == 2, out
        assert sum(instrument.kind_label("cfd") in w for w in out) == 1
        assert sum(instrument.kind_label("shares") in w for w in out) == 1
        # sursa de acord cu valoarea manuală: doar CFD-ul are dezacord (rândul), tot cu tipul numit
        monkeypatch.setattr(services, "cached_source_currency", lambda s, p: "USD")
        one = [str(w) for w in services.manual_currency_warnings(
            _items(("SAP.DE", "shares"), ("SAP.DE", "cfd")), services.AnalysisParams(), paths, {})]
        assert len(one) == 1 and instrument.kind_label("cfd") in one[0], one
        # un singur tip în listă: textul analizei, neschimbat
        alone = services.manual_currency_warnings(_items(("SAP.DE", "cfd")), services.AnalysisParams(), paths, {})
        rc = resolve_currency("SAP.DE", "EUR", "USD", manual="USD")
        assert [str(w) for w in alone] == [str(currency.data_warning("SAP.DE", rc))]


def test_the_documents_do_not_say_a_source_code_blocks_when_a_converted_value_is_set() -> None:
    """Revizuirea E5: cu o monedă setată care se convertește, un cod neconvertit al sursei dă doar „moneda e incertă”."""
    limits = repo_layout.public_doc("docs/LIMITATIONS.md").read_text(encoding="utf-8")  # și în exportul public (r1)
    flat = " ".join(limits.split())
    assert "reported by the source are converted; any other code, and subunits such as ZAc or ILA, are not: a " \
           "warning then blocks" not in flat
    assert "the currency used" in flat and "only gives the warning" in flat
    for lang, fragment in (("ro", "dacă e moneda folosită"), ("en", "if it is the currency used")):
        with i18n.using(lang):
            assert fragment in str(i18n.t("app.page_list.quote_currency_help"))


# --------------------------------------------------------------------------- #
# Verificarea reparațiilor E5
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("order", [("ZZV.UK", "ZZV.L"), ("ZZV.L", "ZZV.UK")])
def test_the_list_warning_does_not_depend_on_the_order_of_two_spellings(tmp_path: Path, order: tuple[str, str],
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Același instrument scris în două feluri (forma XTB și forma Yahoo, aceeași cheie în ``symbols.toml``), același tip:
    elementul a cărui sursă contrazice valoarea manuală își păstrează avertismentul, oricare e ordinea în listă."""
    import services

    monkeypatch.setattr(services, "_row_currency", lambda s, k, *a, **kw: None)
    monkeypatch.setattr(services, "cached_source_currency", lambda s, p: "GBp" if s.endswith(".UK") else None)
    paths = _list_paths(tmp_path)
    services.save_quote_currency(paths.data_dir, "ZZV.UK", "GBP")
    out = services.manual_currency_warnings(_items(*[(s, "shares") for s in order]), services.AnalysisParams(),
                                            paths, {})
    assert len(out) == 1 and "ZZV.UK" in str(out[0]), out


def test_one_text_common_to_all_kinds_of_a_symbol_is_shown_once_without_a_kind() -> None:
    """Promisiunea reparației E5: acțiuni + ETF cu același text (niciun rând) → un singur avertisment, textul analizei."""
    import services

    paths = None  # nefolosit: funcțiile de mai jos sunt înlocuite
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(services, "_row_currency", lambda s, k, *a, **kw: None)
        mp.setattr(services, "cached_source_currency", lambda s, p: "EUR")
        mp.setattr(currency, "manual_table", lambda folder=None: {"SAP.DE": "USD"})
        mp.setattr(currency, "manual_currency", lambda symbol, folder=None: "USD")
        from types import SimpleNamespace

        out = services.manual_currency_warnings(_items(("SAP.DE", "shares"), ("SAP.DE", "etf")),
                                                services.AnalysisParams(), SimpleNamespace(data_dir=paths), {})
    expected = currency.data_warning("SAP.DE", resolve_currency("SAP.DE", None, "EUR", manual="USD"))
    assert [str(w) for w in out] == [str(expected)] and not str(out[0]).startswith("(")


def test_the_limitations_say_a_broker_row_does_not_lift_the_block_of_a_subunit() -> None:
    """Verificarea reparațiilor E5: rândul brokerului EUR / USD lângă o sursă ZAc / USd blochează decizia (M37); doar
    valoarea setată are prioritate și față de o subunitate."""
    flat = " ".join(repo_layout.public_doc("docs/LIMITATIONS.md").read_text(encoding="utf-8").split())  # r1
    assert "(or a broker's row) that is converted comes first" not in flat
    assert "a subunit (ZAc, USd) still blocks" in flat
    rc = resolve_currency("SAP.DE", "EUR", "ZAc")
    assert rc.unconverted == "ZAc"
    rc = resolve_currency("SAP.DE", "EUR", "CZK")
    assert rc.unconverted is None and currency.data_warning("SAP.DE", rc) is not None
