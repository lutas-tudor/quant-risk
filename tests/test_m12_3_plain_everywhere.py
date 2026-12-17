"""Misiunea 12.3: „Pe scurt” în TOATE analizele și break-even-ul cu eticheta lui.

Înainte, ``plain_summary.build_summary`` întorcea ``None`` fără țintă (regula din misiunea 8, documentată doar în cod):
la un CFD fără țintă și fără stop (IQQ4.DE, A1 „blochează decizia”) nu apăreau nici „Pe scurt”, nici comutatorul
„Simplu / Detaliat”, nici în raport, nici în aplicație. Acum rezumatul există în orice analiză; cu decizia blocată, o
propoziție spune de ce, în limbaj simplu, fără recomandare. Propoziția despre probabilitățile mici nu se taie
niciodată. „Break-even după costuri” (doar intrarea și ieșirea) spune că e fără finanțare pe orizont; la CFD, lângă
el, mișcarea care acoperă toate costurile medii ale EV (aceleași coloane ca „Baza calculului”).
"""

from __future__ import annotations

import datetime as dt
import html
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import expectancy
import i18n
import plain_summary as ps
import tail_note as tn
from alerts import BLOCKS, MISLEADS, RULES, Alert, Alerts
from data_manager import DataManager, DataManagerConfig
from i18n import t
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels
from test_plain_summary import VERDICT, check_rules, fake

LANGS = ["ro", "en"]
NO_STOP = Alerts((Alert("no_stop", BLOCKS, "x", "A1"), Alert("capital_example", MISLEADS, "y", "A2")))


def summary(monkeypatch: pytest.MonkeyPatch, lang: str, tail: Any = None, **kw: Any) -> ps.PlainSummary:
    inputs = fake(**kw)
    monkeypatch.setattr(expectancy, "expectancy", lambda sim, execution: inputs["exp"])
    with i18n.using(lang):
        out = ps.build_summary(inputs["sim"], inputs["execution"], inputs["alerts"], inputs["cost_sources"], "1y",
                               today=dt.date(2026, 10, 31), tail=tail)
    assert out is not None
    check_rules(out, lang)
    return out


# --------------------------------------------------------------------------- #
# Rezumatul pe intrări controlate
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", LANGS)
def test_cfd_without_target_and_stop_has_a_summary_that_says_why_the_decision_is_blocked(
        monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    s = summary(monkeypatch, lang, target=False, stop=False, thr=None, alerts=NO_STOP)
    assert s.ids == ("levels", "alerts_blocks", "ev", "cost_move", "cost", "not_advice")
    with i18n.using(lang):
        assert s.sentences[0] == t("plain.levels_none")
        assert s.sentences[1] == t("plain.blocked", ref="A1", reason=t("plain.blocked_reason.no_stop"))
        assert t("plain.cost_move", pct="8%", horizon=ps.horizon_words("1y")) in s.sentences
        assert t("plain.no_stop") not in s.sentences  # motivul blocării o spune deja
    with i18n.using(lang):
        assert any(f.kind == "pct" and f.shown == "8%" and f.report_text == i18n.pct(0.0842, 2) for f in s.facts)


@pytest.mark.parametrize("lang", LANGS)
def test_stop_without_target_names_the_stop_and_the_cost_move_but_no_target_figures(
        monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    s = summary(monkeypatch, lang, target=False, thr=None)
    with i18n.using(lang):
        assert s.sentences[0] == t("plain.levels_no_target", stop=i18n.num(92.0, ",.2f"), unit="EUR")
    assert "target_first" not in s.ids and "breakeven" not in s.ids and "cost_move" in s.ids
    # la acțiuni reale nu există finanțare: fără propoziția mișcării (break-even-ul fără finanțare e complet)
    assert "cost_move" not in summary(monkeypatch, lang, kind="shares", target=False, thr=None).ids


@pytest.mark.parametrize("lang", LANGS)
def test_without_an_execution_plan_the_summary_keeps_levels_reason_and_gross_frequency(
        monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    blocked = Alerts((Alert("zero_position", BLOCKS, "x", "A1"),))
    s = summary(monkeypatch, lang, execution=False, alerts=blocked)
    assert s.ids == ("levels", "alerts_blocks", "target_first", "not_advice")  # reperul în target_first (M17)
    with i18n.using(lang):
        assert s.sentences[1] == t("plain.blocked", ref="A1", reason=t("plain.blocked_reason.zero_position"))
        assert t("target_first_note.plain", n="25", horizon=ps.horizon_words("1y")) in s.sentences  # mediana: 0,25


@pytest.mark.parametrize("lang", LANGS)
def test_every_blocking_rule_has_a_plain_reason_without_advice_and_within_the_word_limit(lang: str) -> None:
    blocking = {key for key, severity, _, _ in RULES if severity == BLOCKS}
    assert blocking == set(ps.BLOCKED_REASONS)
    with i18n.using(lang):
        for key in (*ps.BLOCKED_REASONS, "other", "unknown"):
            reason = ps.blocked_reason(key)
            assert reason == t(f"plain.blocked_reason.{key if key != 'unknown' else 'other'}")
            for sentence in (t("plain.blocked", ref="A1", reason=reason),
                             t("plain.blocked_many", n="2", ref="A1", reason=reason)):
                assert ps.word_count(sentence) <= ps.word_limit("alerts_blocks"), sentence
                low = sentence.lower()
                assert not [w for w in VERDICT[lang] if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", low)]


@pytest.mark.parametrize("lang", LANGS)
def test_small_probability_sentence_is_never_cut_and_comes_after_more_essential_ones(
        monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    """Lista plină (decizia blocată, închiderea forțată, modele în dezacord, poziție limitată, documente vechi): înainte
    se tăia propoziția despre probabilitățile mici (prioritatea 6,5, cea mai mare dintre cele care se pot tăia); acum
    se taie, în ordine, ce e mai puțin esențial, apoi închiderea forțată."""
    alerts = Alerts((Alert("no_stop", BLOCKS, "x", "A1"), Alert("capital_limited", MISLEADS, "y", "A2")))
    small = tn.Assessment({"basis": True}, ("stop",))
    s = summary(monkeypatch, lang, tail=small, alerts=alerts, closeout=0.07, models=(0.18, 0.25, 0.33),
                data_date=dt.date(2026, 1, 15))
    assert s.ids == ("levels", "alerts_blocks", "target_first", "ev", "breakeven", "cost",
                     "small_probabilities", "not_advice")
    with i18n.using(lang):
        assert tn.plain_sentence(small) in s.sentences
    outside = tn.Assessment({"levels": False}, (), ("stop",), ("stop", "5b", 0.02))
    assert "small_probabilities" in summary(monkeypatch, lang, tail=outside, alerts=alerts, closeout=0.07,
                                            models=(0.18, 0.25, 0.33), data_date=dt.date(2026, 1, 15)).ids
    assert ps.NEVER_CUT >= {"levels", "alerts_blocks", "small_probabilities"}
    assert len(ps.NEVER_CUT) < ps.MAX_SENTENCES - 1


# --------------------------------------------------------------------------- #
# Pe analize reale (date sintetice): raport, Markdown, cifrele
# --------------------------------------------------------------------------- #
class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2016-01-01", periods=2600)
        rng = np.random.default_rng(5)
        c = 120 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, len(idx))))
        return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Adj Close": c,
                             "Volume": 1e6}, index=idx)


CFD = InstrumentConfig("cfd", spread_pct=0.003, leverage=5.0, margin_closeout_level=0.5, financing_annual_rate=0.07)


def analysis(tmp_path: Path, lang: str, levels: TradeLevels, instrument: InstrumentConfig, models=None,
             **kw: Any) -> Any:  # type: ignore[no-untyped-def]
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    extra = {"models": models} if models else {}
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, seed=4,
                                      **extra)
    with i18n.using(lang):
        return run_full_analysis("X.DE", manager, sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / lang,
                                 copy_prompt=False, replay=False, sensitivity=False, levels=levels,
                                 instrument=instrument, **kw)


def page_text(res: Any) -> str:
    page = res.html_path.read_text(encoding="utf-8")
    return html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S)))


@pytest.mark.parametrize("lang", LANGS)
def test_blocked_cfd_without_levels_shows_the_summary_in_report_and_markdown(tmp_path: Path, lang: str) -> None:
    from report_markdown import report_markdown

    res = analysis(tmp_path, lang, TradeLevels(), CFD)
    s = res.plain_summary
    assert s is not None and s.ids[:2] == ("levels", "alerts_blocks") and "cost_move" in s.ids
    page = res.html_path.read_text(encoding="utf-8")
    assert '<section class="plain">' in page and "qrView(" in page  # rezumatul și comutatorul „Simplu / Detaliat”
    text = page_text(res)
    for f in s.facts:  # fiecare număr din rezumat apare, în forma lui din tabele, în raport
        assert f.report_text in text, f
    with i18n.using(lang):
        assert s.sentences[1] == t("plain.blocked", ref=res.alerts.ref("no_stop"),
                                   reason=t("plain.blocked_reason.no_stop"))
        md = report_markdown(res.prompt, "X.DE", plain=s.sentences)
        assert f"## {t('plain.title')}" in md and s.sentences[1] in md


@pytest.mark.parametrize("lang", LANGS)
def test_shares_without_stop_and_allocation_still_have_a_summary(tmp_path: Path, lang: str) -> None:
    res = analysis(tmp_path, lang, TradeLevels(target=400.0), InstrumentConfig("shares", spread_pct=0.001))
    assert res.execution is None  # fără alocare: fără cifre nete
    s = res.plain_summary
    assert s is not None and s.ids[:2] == ("levels", "alerts_blocks") and "ev" not in s.ids
    with i18n.using(lang):
        assert s.sentences[0] == t("plain.levels_no_stop", target=i18n.num(400.0, ",.2f"), unit="EUR")  # cu moneda
        assert s.sentences[1] == t("plain.blocked", ref=res.alerts.ref("allocation"),
                                   reason=t("plain.blocked_reason.allocation"))
    assert '<section class="plain">' in res.html_path.read_text(encoding="utf-8")


@pytest.mark.parametrize("lang", LANGS)
def test_break_even_label_says_without_financing_and_cfd_shows_the_cost_move(tmp_path: Path, lang: str) -> None:
    res = analysis(tmp_path, lang, TradeLevels(), CFD)
    ex = res.execution
    text = page_text(res)
    with i18n.using(lang):
        label = t("instrument.position_lines.break_even_dupa", p1=ex.break_even_pct * 100,
                  p2=ex.plan.spot * (1 + ex.break_even_pct), price_label=ex.plan.price_label)
        assert label in text
        explicit = {"ro": "fără finanțare pe orizont", "en": "without financing over the horizon"}[lang]
        for key in ("instrument.position_lines.break_even_dupa", "app.render_analysis.break_even_dupa",
                    "app.render_analysis.cat_trebuie_sa", "services.history_columns.break_even",
                    "sensitivity.sensitivity_lines.break_even_ul", "analyze.main.costuri_break_even"):
            assert explicit in i18n.template(key), key
        moves = ", ".join(f"{h} {i18n.pct(ex.cost_move(h), 2)}" for h in ("3m", "1y"))
        assert t("instrument.position_lines.cu_finantarea_pe").strip() + " " + moves in " ".join(text.split())
        assert t("instrument.position_lines.cu_finantarea_pe").strip() in res.prompt
    # cu finanțare, mișcarea pe orizont e mult peste break-even-ul fără finanțare (ce lipsea din eticheta veche); din
    # misiunea 12.4 break-even-ul cu finanțarea pe orizont ESTE mișcarea (o singură cifră pentru aceeași idee)
    assert ex.cost_move("1y") > 10 * ex.break_even_pct > 0
    assert ex.cost_move("1y") == ex.break_even_by_horizon["1y"]


def test_cost_move_is_the_ev_costs_exactly(tmp_path: Path) -> None:
    """Un singur model: costurile medii = rezultatul brut mediu − EV (aceeași contabilitate ca „Baza calculului”); cu
    derivă zero și fără niveluri, −EV / valoarea poziției ≈ mișcarea (brutul mediu e aproape 0)."""
    res = analysis(tmp_path, "ro", TradeLevels(), CFD, models=("gbm",))
    ex = res.execution
    for h in ("3m", "1y"):
        st = ex.stats["gbm"][h]
        assert ex.cost_move(h) * ex.plan.notional == pytest.approx(st.mean_gross - st.ev_eur, rel=1e-9)
    assert -ex.stats["gbm"]["1y"].ev_eur / ex.plan.notional == pytest.approx(ex.cost_move("1y"), abs=0.01)
    shares = analysis(tmp_path / "s", "ro", TradeLevels(stop=300.0), InstrumentConfig("shares", spread_pct=0.001),
                      capital=10_000.0)
    assert shares.execution.instrument.kind == "shares"
    assert t("instrument.position_lines.cu_finantarea_pe").strip() not in page_text(shares)  # doar la CFD
