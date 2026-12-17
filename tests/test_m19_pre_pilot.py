"""Misiunea 19 — corecțiile dinaintea pilotului (constatările majore din verificarea M18).

1. „Pe scurt”: o valoare așteptată în marja zgomotului simulării (|EV| < 2 erori Monte Carlo) nu mai e „câștigă /
   pierde cam X EUR” (M18: „câștigă cam 7 EUR” cu EV +7 ± 15), ci „aproape pe zero (în marja zgomotului simulării)” —
   aceeași propoziție în raport, aplicație și Markdown.
2. „Comparare”: coloana P(țintă înainte de stop) are eticheta „reper geometric” și explicația din analiză.
3. Demo-ul (date sintetice cu date fixe) nu mai începe cu „Date expirate … decizia e blocată”.
4. Garda de memorie: cât ar trebui, cât e liber și ce să alegi, nu „O valoare nu e acceptată”.
5. Asistentul „Alt broker”: tabelul instrumentelor la pasul „Verifică”, „Continuă” la „Costuri” (fără fundătură).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

import pytest

import expectancy
import i18n
import plain_summary as ps
import simulation
from errors import friendly
from i18n import t
from pipeline import build_configs
from test_plain_summary import check_rules, fake

LANGS = ["ro", "en"]
ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# 1. „Pe scurt”: EV în marja zgomotului simulării
# --------------------------------------------------------------------------- #
def summary_with_se(monkeypatch: pytest.MonkeyPatch, lang: str, ev: float, se: float, **kw: Any) -> ps.PlainSummary:
    inputs = fake(ev=ev, **kw)
    h = inputs["exp"].horizons[0]
    inputs["exp"].horizons[0] = dataclasses.replace(h, ev_se=se)
    monkeypatch.setattr(expectancy, "expectancy", lambda sim, execution: inputs["exp"])
    with i18n.using(lang):
        out = ps.build_summary(inputs["sim"], inputs["execution"], inputs["alerts"], inputs["cost_sources"], "1y",
                               today=dt.date(2026, 11, 4))
    assert out is not None
    check_rules(out, lang)
    return out


def ev_sentence(s: ps.PlainSummary) -> str:
    return s.sentences[s.ids.index("ev")]


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("ev", [-12.0, 12.0])
def test_ev_below_two_standard_errors_reads_as_noise_and_above_keeps_the_amount(monkeypatch: pytest.MonkeyPatch,
                                                                                lang: str, ev: float) -> None:
    se = abs(ev) / 1.9  # |EV| = 1,9 erori standard: în zgomot
    noise = summary_with_se(monkeypatch, lang, ev, se)
    with i18n.using(lang):
        horizon = ps.horizon_words("1y")
        assert ev_sentence(noise) == t("plain.ev_noise", horizon=horizon)
        assert ("aproape pe zero (în marja zgomotului simulării)" if lang == "ro"
                else "roughly breaks even (within the simulation's noise)") in ev_sentence(noise)
        assert "12" not in ev_sentence(noise) and not [f for f in noise.facts if f.value == abs(ev)]  # fără sumă
        clear = summary_with_se(monkeypatch, lang, ev, abs(ev) / 2.1)  # 2,1 erori standard: semnul se vede
        assert ev_sentence(clear) == t("plain.ev_gain" if ev > 0 else "plain.ev_loss", amount="12", horizon=horizon, cur="EUR")
    assert ps.ev_in_noise(ev, se) and not ps.ev_in_noise(ev, abs(ev) / 2.1)
    assert not ps.ev_in_noise(ev, abs(ev) / 2.0)  # exact 2 erori standard: nu mai e „în zgomot” (pragul e strict)


@pytest.mark.parametrize("lang", LANGS)
def test_noise_without_costs_and_zero_drift_is_the_model_tautology(monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    """Fără costuri și cu deriva zero, un EV în zgomot e tautologia modelului (înainte doar sub 0,5 EUR)."""
    s = summary_with_se(monkeypatch, lang, -3.0, 2.0, costs=(0.0, 0.0, 0.0))
    with i18n.using(lang):
        assert ev_sentence(s) == t("plain.ev_zero_tautology", costs=ps.no_costs_phrase(None))
        far = summary_with_se(monkeypatch, lang, -3.0, 1.0, costs=(0.0, 0.0, 0.0))  # 3 erori standard
        assert ev_sentence(far) == t("plain.ev_loss_no_costs", amount="3", horizon=ps.horizon_words("1y"), cur="EUR",
                                     costs=ps.no_costs_phrase(None))


def test_unknown_error_keeps_the_old_wording(monkeypatch: pytest.MonkeyPatch) -> None:
    s = summary_with_se(monkeypatch, "ro", -12.0, None)  # type: ignore[arg-type]
    with i18n.using("ro"):
        assert ev_sentence(s) == t("plain.ev_loss", amount="12", horizon=ps.horizon_words("1y"), cur="EUR")


@pytest.mark.slow
@pytest.mark.parametrize("lang", LANGS)
def test_noise_sentence_is_the_same_in_report_app_and_markdown(lang: str,
                                                               tmp_path_factory: pytest.TempPathFactory) -> None:
    """O analiză reală (acțiuni cu spread 0,1%, 300 de traiectorii) cu EV-ul în zgomot: aceeași propoziție în
    raportul HTML, în rezumatul aplicației și în Markdown."""
    import services
    from report_markdown import report_markdown
    from test_m14_audit_a import run

    argv = ["SAP.DE", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "10000",
            "--spread-pct", "0.001"]
    r = run("m19_shares_noise", lang, tmp_path_factory, argv=argv)
    res = r.result
    h = expectancy.expectancy(res.simulation, res.execution).get("1y")
    assert ps.ev_in_noise(h.ev_eur, h.ev_se), (h.ev_eur, h.ev_se)  # cazul cerut: EV în marja zgomotului
    with i18n.using(lang):
        sentence = t("plain.ev_noise", horizon=ps.horizon_words("1y"))
        app = services.summarize_result(res, "1y")["plain"]
        md = report_markdown(res.prompt, "SAP.DE", plain=app)
    assert sentence in res.plain_summary.sentences and sentence in app
    assert sentence in r.text and f"- {sentence}" in md


# --------------------------------------------------------------------------- #
# 4. Garda de memorie
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", LANGS)
def test_memory_refusal_says_how_much_is_needed_what_is_free_and_what_to_choose(lang: str) -> None:
    precise, _ = build_configs(periods_per_year=252, horizons={"2y": 2.0}, n_paths=simulation.DECISION_PATHS)
    fast, _ = build_configs(periods_per_year=252, horizons={"2y": 2.0}, n_paths=simulation.ROUGH_PATHS)
    need = simulation.estimate_memory_mb(simulation.DECISION_PATHS, 504)
    with i18n.using(lang), i18n.using_surface("app"):
        with pytest.raises(simulation.MemoryLimitError) as info:
            simulation.check_memory(precise, available_mb=1200.0)  # estimarea simulată: 1,2 GB liberi
        exc = info.value
        assert (exc.need_mb, exc.free_mb, exc.n_paths, exc.horizon) == (need, 1200.0, simulation.DECISION_PATHS, "2y")
        f = friendly(exc)
        text = f.text()
        assert f.kind == "memorie" and f.title == t("errors.memorie.title")
        assert t("errors.valoare.title") not in text  # înainte: „O valoare nu e acceptată”
        assert t("errors.memorie.need_free", need=need / 1024, free=1200 / 1024) in text
        assert "≈" + i18n.num(need / 1024, ",.1f") + " GB" in text and i18n.num(1.2, ",.1f") + " GB" in text
        assert t("hint.memory_fast.app") in text  # „rapid” sau un orizont mai scurt
        with pytest.raises(simulation.MemoryLimitError) as info:
            simulation.check_memory(fast, available_mb=500.0)
        text = friendly(info.value).text()
        # 5.000 de traiectorii: „rapid” n-ar folosi mai puține → doar orizontul (fără „rapid e deja ales”)
        assert t("hint.memory_horizon.app") in text and t("hint.memory_fast.app") not in text
    with i18n.using(lang), i18n.using_surface("cli"):  # linia de comandă: opțiunile, nu câmpurile
        with pytest.raises(simulation.MemoryLimitError) as info:
            simulation.check_memory(precise, available_mb=1200.0)
        assert "--fast" in friendly(info.value).text() and "--horizons" in friendly(info.value).text()
        # mesajul excepției (Setări, scan.py, „Sărite”) spune doar ce e adevărat oriunde: orizontul sau traiectoriile
        generic = str(info.value)
        assert "--fast" not in generic and "rapid" not in generic and "fast" not in generic
        assert ("numărul de traiectorii" if lang == "ro" else "number of paths") in generic


@pytest.mark.parametrize("lang", LANGS)
def test_settings_refusal_does_not_point_to_the_precision_of_the_analysis_page(lang: str) -> None:
    """Salvarea Setărilor cu prea multe traiectorii: „rapid” din pagina „Analiză” nu schimbă valoarea salvată."""
    from dataclasses import replace

    import services

    with i18n.using(lang), i18n.using_surface("app"):
        with pytest.raises(simulation.MemoryLimitError) as info:
            replace(services.AnalysisParams(), horizons="5y", focus="5y", n_paths=100_000).validate()
        text = str(info.value)
        assert t("hint.memory_fast.app") not in text and ("Precizie" if lang == "ro" else "Precision") not in text
        assert ("numărul de traiectorii" if lang == "ro" else "number of paths") in text
        assert re.search(r"\d de pași" if lang == "ro" else r"\d steps", text)  # „1.260 de pași” (A13-30)


def test_memory_over_the_fixed_cap_names_the_limit_not_the_free_memory() -> None:
    big, _ = build_configs(periods_per_year=252, horizons={"5y": 5.0}, n_paths=100_000)
    with i18n.using("ro"):
        with pytest.raises(simulation.MemoryLimitError) as info:
            simulation.check_memory(big, available_mb=64_000.0)  # memorie liberă multă, peste plafonul programului
        text = friendly(info.value).text()
        assert t("errors.memorie.need_limit", need=info.value.need_mb / 1024,
                 limit=simulation.MEMORY_CAP_MB / 1024) in text
        # o excepție refăcută doar din mesaj (alt proces): mesajul, întreg, tot ca „memorie”
        bare = simulation.MemoryLimitError(str(info.value))
        assert friendly(bare).kind == "memorie" and str(info.value) in friendly(bare).text()


# --------------------------------------------------------------------------- #
# 3. Demo-ul fără „date vechi / expirate”
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_demo_is_not_blocked_by_the_age_of_its_synthetic_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import demo
    import pipeline
    from data_manager import CsvProvider, DataManager, DataManagerConfig
    from sizing import TradeLevels

    monkeypatch.delenv("QUANT_RISK_DATA_AGE", raising=False)  # verificarea vârstei pornită, ca la utilizator
    monkeypatch.setenv("QUANT_RISK_TODAY", "2026-11-04")
    res = demo.run_demo(tmp_path / "demo", n_paths=300)
    keys = {a.key for a in res.alerts.items}
    assert not keys & {"data_expired", "data_stale"}, keys
    html = res.html_path.read_text(encoding="utf-8")
    assert demo.DEMO_BANNER in html  # nota „date de probă” rămâne
    # martorul: aceleași date, analiza obișnuită → „Date expirate” (verificarea e activă în test)
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [CsvProvider(demo.SAMPLES_DIR)])
    last = float(manager.load(demo.DEMO_SYMBOL).frame["Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1y": 1.0}, n_paths=300, seed=42)
    ref = pipeline.run_full_analysis(demo.DEMO_SYMBOL, manager, levels=TradeLevels(last, last * 1.12, last * 0.94),
                                     sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "ref",
                                     copy_prompt=False, journal_db=None, archive=False, replay=False,
                                     sensitivity=False)
    assert "data_expired" in {a.key for a in ref.alerts.items}


@pytest.mark.slow
@pytest.mark.parametrize("lang", LANGS)
def test_readme_demo_command_is_sample_data_without_the_age_block(lang: str, tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """Comanda din README (`analyze.py DEMO.DE --csv-dir samples …`): nota „date de probă”, fără A1 „Date expirate”."""
    import analyze
    import demo

    monkeypatch.delenv("QUANT_RISK_DATA_AGE", raising=False)
    monkeypatch.setenv("QUANT_RISK_TODAY", "2026-11-04")
    monkeypatch.chdir(ROOT)
    code = analyze.main(["DEMO.DE", "--csv-dir", "samples", "--target", "95", "--stop", "80", "--instrument", "shares",
                         "--spread-pct", "0.001", "--fast", "--paths", "300", "--horizons", "3m,1y", "--no-replay",
                         "--no-sensitivity", "--cache-dir", str(tmp_path / "cache"), "--out-dir", str(tmp_path / "o"),
                         "--no-clipboard", "--no-journal", "--lang", lang])
    out = capsys.readouterr().out
    assert code == 0, out
    html = next((tmp_path / "o").glob("DEMO.DE_*.html")).read_text(encoding="utf-8")
    with i18n.using(lang):
        expired = i18n.template("data_quality.expired", lang).split("{")[0].strip()
        assert str(t("demo.sample_note")).split(" — ")[0] in html
    assert expired not in html and expired not in out
    assert demo.is_sample("demo.de", ROOT / "samples") and not demo.is_sample("DEMO.DE", tmp_path)
    assert not demo.is_sample("SAP.DE", ROOT / "samples") and not demo.is_sample("DEMO.DE", None)


# --------------------------------------------------------------------------- #
# 2. și 4. „Comparare” și 5. asistentul „Alt broker” (AppTest)
# --------------------------------------------------------------------------- #
streamlit = pytest.importorskip("streamlit")

import services  # noqa: E402
import test_m74_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import click, run_app, texts, write_csv  # noqa: E402
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env  # fixtura (directoarele aplicației în tmp_path, date sintetice)
first_run = test_m74_app.first_run  # fixtura (folder de date gol, ca la prima pornire)


def compare_frame_proto(at: Any) -> Any:
    frames = [df for df in at.dataframe if "CVaR %" in df.value.columns]
    assert frames, [df.value.columns.tolist() for df in at.dataframe]
    return frames[0]


@pytest.mark.slow
def test_compare_column_says_geometric_reference_with_the_card_explanation(env: dict[str, Path]) -> None:
    import target_first_note

    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "cfd", p, p * 1.2, p * 0.9, "", "now")
    at = run_app()
    click(at, "Compară")
    frame = compare_frame_proto(at)
    col = t("col.target_first_pct")
    assert col in frame.value.columns  # numele coloanei rămâne (sortarea și formatul pe nume)
    config = json.loads(frame.proto.columns)[col]  # column_config: eticheta afișată și tooltip-ul
    with i18n.using("ro"):
        # misiunea 41 (F8): eticheta scurtă; numele întreg al coloanei, în tooltip
        assert config["label"] == f"{t('col.target_first_short')} — {target_first_note.card_tag_short('zero')}"
        assert col in config["help"]
        assert target_first_note.card_note("zero") in config["help"]
        assert target_first_note.card_tag("zero")[1:] in config["help"]
    assert "format" not in config and "type_config" not in config  # Styler-ul dă formatul limbii


@pytest.mark.slow
def test_compare_skips_only_the_item_that_does_not_fit_and_names_the_settings_paths(
        env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """SAP.DE (252 de bare pe an) încape, BTC-EUR (365) nu: SAP.DE e comparat, BTC-EUR la „Sărite” cu cât ar
    trebui, cât e liber și traiectoriile din Setări — fără „rapid”, pe care „Comparare” nu-l folosește."""
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    btc = write_csv(env["csv"], "BTC-EUR", 7)
    services.add_item(store, "SAP.DE", "cfd", p, p * 1.2, p * 0.9, "", "now")
    services.add_item(store, "BTC-EUR", "cfd", btc, btc * 1.2, btc * 0.9, "", "now")
    fits, too_big = (simulation.estimate_memory_mb(300, 252), simulation.estimate_memory_mb(300, 365))
    assert fits < 417.0 < too_big  # FAST: 300 de traiectorii, orizontul cel mai lung 1y
    at = run_app()
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 417.0)  # estimarea simulată a memoriei libere
    click(at, "Compară")
    frame = compare_frame_proto(at).value
    assert set(frame[t("col.symbol")]) == {"SAP.DE"}
    warnings = [w.value for w in at.warning if "BTC-EUR" in w.value]
    with i18n.using("ro"):
        assert len(warnings) == 1 and str(t("errors.memorie.title")) in warnings[0], warnings
        assert "Setări → Avansat" in warnings[0] and "300 de traiectorii pe model" in warnings[0]
        assert "Precizie" not in warnings[0] and str(t("errors.valoare.title")) not in warnings[0]


@pytest.mark.slow
def test_other_broker_has_no_dead_end_between_costs_and_check(first_run: dict[str, Path]) -> None:
    """M18: încărcarea tabelului apărea doar după „Înapoi” de la „Verifică”, iar „Costuri” n-avea „Continuă”."""
    at = click(test_m74_app.full_setup(run_app()), "Aleg: Alt broker")
    click(at, "Continuă")  # EUR
    at.text_input(key="wz_c_name").set_value("Brokerul Meu")
    set_num(at, "wz_c_spread_floor_cfd_pct", 0.2)
    click(at, "Creează profilul")
    body = texts(at)
    assert "Instrumente în tabel: 0" in body  # pasul „Verifică”
    assert "Opțional: tabelul instrumentelor (CSV)" in body and "pasul „Costuri”" in body  # încărcarea, aici
    assert any(b.label == "Continuă: confirmă din contul tău" for b in at.button)
    click(at, "← Înapoi")
    body = texts(at)
    assert "Profilul „brokerul_meu” e creat" in body  # nu mai „există deja”
    assert not [w for w in at.text_input if w.key == "wz_c_name"]  # formularul nu mai apare
    click(at, "Continuă: verifică profilul")
    assert "Instrumente în tabel: 0" in texts(at)


@pytest.mark.slow
def test_uploading_the_instrument_table_at_the_check_step_refreshes_the_count(
        first_run: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """„Încarcă tabelul” la „Verifică”: mesajul, apoi rezumatul refăcut cu numărul nou de instrumente (AppTest nu
    încarcă fișiere: ``st.file_uploader`` dă fișierul testului). Un tabel greșit: mesajul fără calea folderului."""
    import csv
    import io

    import streamlit as st

    rows = list(csv.DictReader(io.StringIO((ROOT / "brokers" / "example" / "instruments.csv").read_text("utf-8"))))
    for r in rows:
        r["source"] = ""  # profilul nou n-are [[documents]]: sursa rămâne goală
    good = io.StringIO()
    writer = csv.DictWriter(good, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    upload: dict[str, bytes] = {}

    class Uploaded:
        def __init__(self, data: bytes) -> None:
            self.data = data

        def getvalue(self) -> bytes:
            return self.data

    original = st.file_uploader

    def fake_uploader(label: str, *args: Any, key: str | None = None, **kwargs: Any) -> Any:
        if key == "wz_csv" and "wz_csv" in upload:
            return Uploaded(upload["wz_csv"])
        return original(label, *args, key=key, **kwargs)

    monkeypatch.setattr(st, "file_uploader", fake_uploader)
    at = click(test_m74_app.full_setup(run_app()), "Aleg: Alt broker")
    click(at, "Continuă")
    at.text_input(key="wz_c_name").set_value("Brokerul Meu")
    click(at, "Creează profilul")
    assert "Instrumente în tabel: 0" in texts(at)
    upload["wz_csv"] = (ROOT / "brokers" / "example" / "instruments.csv").read_bytes()  # sursele exemplului: greșit
    at.run()
    click(at, "Încarcă tabelul")
    errors = [e.value for e in at.error]
    assert any("Tabelul nu e în formatul așteptat" in e and "instruments.csv rândul 2" in e for e in errors), errors
    assert not any(str(first_run["home"]) in e or str(first_run["brokers"]) in e for e in errors)  # fără cale
    upload["wz_csv"] = good.getvalue().encode("utf-8")
    at.run()
    click(at, "Încarcă tabelul")
    body = texts(at)
    assert f"Tabel încărcat: {len(rows)} instrumente." in body and f"Instrumente în tabel: {len(rows)}" in body
    assert any(b.label == "Continuă: confirmă din contul tău" for b in at.button)


def test_instruments_csv_from_the_check_step_is_counted(tmp_path: Path) -> None:
    """Ce face butonul „Încarcă tabelul” de la „Verifică”: tabelul verificat, apoi rezumatul îl numără."""
    import shutil

    import wizard

    brokers = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "brokerul_meu")
    (brokers / "brokerul_meu" / "instruments.csv").unlink()
    assert wizard.check_other(brokers, "brokerul_meu").instruments == 0
    data = (ROOT / "brokers" / "example" / "instruments.csv").read_bytes()
    n = wizard.store_instruments_csv(data, brokers / "brokerul_meu", brokers, "brokerul_meu")
    assert n > 0 and wizard.check_other(brokers, "brokerul_meu").instruments == n
    assert re.search(r"\d", str(n))
