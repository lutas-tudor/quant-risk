"""Misiunea 8, etapa 2: „Pe scurt” / “In plain words”.

Variantele (cu / fără stop, CFD / acțiuni reale, EV negativ / pozitiv, modele în dezacord, poziție limitată de capital,
documente vechi) pe intrări controlate; regulile textului (cel mult 8 propoziții, sub 25 de cuvinte, fără recomandări,
ultima propoziție = nu e sfat financiar); pe cele șase setup-uri, în ambele limbi: instantaneul textului și fiecare
număr din rezumat găsit în raport.
"""

from __future__ import annotations

import datetime as dt
import html
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import expectancy
import i18n
import plain_summary as ps
from alerts import BLOCKS, INFO, MISLEADS, Alert, Alerts
from expectancy import Expectancy, HorizonEV
from i18n import t
from instrument import InstrumentConfig

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS = Path(__file__).resolve().parent / "data" / "plain"
#: Cuvinte de verdict / recomandare (cuvinte întregi, fără diacritice și cu ele).
VERDICT = {
    "ro": ("recomand", "recomandăm", "ar trebui", "merită", "evită", "evitați", "cumpără", "cumpărați", "vinde",
           "vindeți", "bun", "bună", "rău", "proastă", "excelent", "sigur", "garantat", "oportunitate", "avantajos",
           "profitabil", "atractiv"),
    "en": ("recommend", "should", "worth", "avoid", "buy", "sell", "good", "bad", "great", "excellent", "safe",
           "guaranteed", "opportunity", "attractive", "profitable"),
}


def fake(stop: bool = True, kind: str = "cfd", ev: float = -41.2, thr: float | None = 0.382, ptf: float = 0.25,
         costs: tuple[float, float, float] = (8.0, 32.7, 1.0), closeout: float = 0.0,
         models: tuple[float, ...] = (0.25, 0.26, 0.24), alerts: Alerts | None = None,
         data_date: dt.date | None = None, target: bool = True, move: float | None = 0.0842,
         execution: bool = True) -> dict[str, Any]:
    """Intrări minimale pentru ``build_summary`` (aceleași câmpuri ca rezultatele reale); ``move`` =
    ``ExecutionReport.cost_move``; ``execution=False`` = fără plan de execuție (``expectancy`` → ``None``)."""
    lv = SimpleNamespace(entry=100.0, target=120.0 if target else None, stop=92.0 if stop else None)
    names = ("gbm", "bootstrap", "garch")[:len(models)]
    sim = SimpleNamespace(levels=lv, horizon_labels=("1y",), models={
        n: SimpleNamespace(horizons={"1y": SimpleNamespace(prob_target_first=p if stop and target else None)})
        for n, p in zip(names, models)})
    stats = {n: {"1y": SimpleNamespace(mean_cost_spread=costs[0], mean_financing=costs[1], mean_cost_other=costs[2])}
             for n in names}
    ex = SimpleNamespace(plan=SimpleNamespace(instrument=InstrumentConfig(kind), price_label="EUR"),
                         stats=stats, median_over_models=lambda hz, attr: closeout, cost_move=lambda hz: move)
    both = stop and target
    exp = Expectancy(None, [HorizonEV("1y", ptf if both else None, 0.6, ev, ev / 10_000, None,
                                      threshold_net=thr if both else None)], 10_000.0, 100.0 if stop else None)
    if not execution:
        ex, exp = None, None
    sources = SimpleNamespace(data_date=data_date) if data_date else None
    return dict(sim=sim, execution=ex, alerts=alerts, cost_sources=sources, exp=exp)


def summary(monkeypatch: pytest.MonkeyPatch, lang: str = "ro", **kw: Any) -> ps.PlainSummary:
    inputs = fake(**kw)
    monkeypatch.setattr(expectancy, "expectancy", lambda sim, execution: inputs["exp"])
    with i18n.using(lang):
        out = ps.build_summary(inputs["sim"], inputs["execution"], inputs["alerts"], inputs["cost_sources"], "1y",
                               today=dt.date(2026, 10, 29))
    assert out is not None
    return out


def check_rules(s: ps.PlainSummary, lang: str) -> None:
    assert 2 <= len(s.sentences) <= ps.MAX_TOTAL
    assert len(s.ids) == len(s.sentences) and s.ids[-1] == "not_advice"
    assert all(ps.word_count(x) <= ps.word_limit(i) for x, i in zip(s.sentences, s.ids)), \
        [(ps.word_count(x), x) for x in s.sentences]
    with i18n.using(lang):
        assert s.sentences[-1] == t("plain.not_advice")
    low = s.text.lower()
    assert not [w for w in VERDICT[lang] if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", low)], s.text
    for f in s.facts:
        assert f.shown in s.text


ALERTS = Alerts((Alert("a", BLOCKS, "x", "A1"), Alert("b", BLOCKS, "y", "A2"), Alert("c", MISLEADS, "z", "A3"),
                 Alert("capital_limited", MISLEADS, "w", "A4")))


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_cfd_with_stop_explains_target_stop_and_ev_and_names_the_largest_cost(monkeypatch: pytest.MonkeyPatch,
                                                                                lang: str) -> None:
    s = summary(monkeypatch, lang)
    check_rules(s, lang)
    with i18n.using(lang):
        assert s.sentences[0] == t("plain.levels", target=i18n.num(120.0), stop=i18n.num(92.0), unit="EUR")
        assert t("target_first_note.plain", n="25", horizon=ps.horizon_words("1y")) in s.sentences
        assert t("plain.ev_loss", amount="41", horizon=ps.horizon_words("1y"), cur="EUR") in s.sentences
        assert t("plain.breakeven", n="38") in s.sentences
        assert t("plain.cost_financing", amount="33", cur="EUR") in s.sentences  # finanțarea e cel mai mare cost
    assert not any("closeout" in x or "închide forțat" in x for x in s.sentences)  # sub prag: nu se menționează


def test_ev_positive_zero_and_no_stop_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    with i18n.using("ro"):
        assert t("plain.ev_gain", amount="12", horizon="1 an", cur="EUR") in summary(monkeypatch, ev=12.4).sentences
        assert t("plain.ev_zero", horizon="1 an") in summary(monkeypatch, ev=0.2).sentences
        s = summary(monkeypatch, stop=False, thr=None)
        assert t("plain.no_stop") in s.sentences and s.sentences[0].startswith("Ținta")
        assert not any("stopul (" in x for x in s.sentences)  # fără stop: nu se inventează un nivel
    check_rules(s, "ro")


def test_real_shares_have_no_closeout_sentence_and_cfd_closeout_only_above_threshold(
        monkeypatch: pytest.MonkeyPatch) -> None:
    with i18n.using("en"):
        assert t("plain.shares_no_closeout") in summary(monkeypatch, "en", kind="shares").sentences
        assert t("plain.closeout", n="7") in summary(monkeypatch, "en", closeout=0.07).sentences
        assert not any("closes the position" in x for x in summary(monkeypatch, "en", closeout=0.01).sentences)


def test_warnings_disagreeing_models_capital_and_stale_documents(monkeypatch: pytest.MonkeyPatch) -> None:
    s = summary(monkeypatch, "en", alerts=ALERTS, models=(0.18, 0.25, 0.33), data_date=dt.date(2026, 1, 15))
    check_rules(s, "en")
    with i18n.using("en"):
        # decizia blocată (misiunea 12.3): numărul, primul avertisment și motivul lui, imediat după niveluri
        assert s.sentences[1] == t("plain.blocked_many", n="2", ref="A1", reason=t("plain.blocked_reason.other"))
        assert not any("mislead" in x for x in s.sentences)  # cu decizia blocată, numărul celorlalte nu mai apare
        assert t("plain.capital_limited") in s.sentences
        # peste 8 propoziții (+ reperul geometric, misiunea 14): cele mai puțin importante (modelele în dezacord,
        # documentele vechi) sunt tăiate
        full = ps.MAX_SENTENCES + sum(1 for i in s.ids if i in ps.UNCOUNTED)  # misiunea 15: și orizontul scurt
        assert len(s.sentences) == full and not any("disagree" in x or "dated" in x for x in s.sentences)
        assert t("plain.models_disagree", lo="18", hi="33") in summary(monkeypatch, "en",
                                                                       models=(0.18, 0.25, 0.33)).sentences
    assert any(f.kind == "count" and f.report_text == "A2" for f in s.facts)  # al doilea avertisment care blochează
    assert any(f.kind == "ref" and f.shown == "A1" for f in s.facts)
    one = summary(monkeypatch, "ro", alerts=Alerts((Alert("i", INFO, "x", "A1"),)), data_date=dt.date(2026, 1, 15))
    with i18n.using("ro"):
        assert t("plain.alerts_info_one") in one.sentences
        assert t("plain.stale_documents", date="15.01.2026") in one.sentences


def test_horizon_words_and_default_view() -> None:
    with i18n.using("ro"):
        assert [ps.horizon_words(x) for x in ("1m", "3m", "1y", "2y")] == ["1 lună", "3 luni", "1 an", "2 ani"]
    with i18n.using("en"):
        assert [ps.horizon_words(x) for x in ("1m", "3m", "1y", "2y")] == ["1 month", "3 months", "1 year", "2 years"]
    assert [ps.default_view(n) for n in (0, 2, 3, 10)] == ["simple", "simple", "detailed", "detailed"]


def test_glossary_has_eight_to_ten_terms_in_both_languages() -> None:
    for lang in ("ro", "en"):
        with i18n.using(lang):
            terms = ps.glossary()
        assert 8 <= len(terms) <= 10 and all(a and b for a, b in terms)


# --------------------------------------------------------------------------- #
# Pe cele șase setup-uri (aceleași ca rapoartele engleze), în ambele limbi
# --------------------------------------------------------------------------- #
def _six() -> list[tuple[str, list[str]]]:
    from test_i18n import english_runs

    return english_runs()


@pytest.mark.slow
@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("name, argv", _six())
def test_summary_on_six_setups_matches_snapshot_and_report(name: str, argv: list[str], lang: str, tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    import analyze
    from test_i18n import run_english

    captured: dict[str, Any] = {}
    original = analyze.run

    def keep(args: Any, out: Any = print) -> Any:
        captured["result"] = original(args, out)
        return captured["result"]

    monkeypatch.setattr(analyze, "run", keep)
    report, _ = run_english(name, argv, tmp_path, monkeypatch, lang=lang)
    s = captured["result"].plain_summary
    assert s is not None
    check_rules(s, lang)
    text = html.unescape(re.sub(r"<[^>]+>", " ", report))
    for f in s.facts:  # fiecare număr din rezumat apare, în forma lui din tabele, în raport
        assert f.report_text in text, (f, name, lang)
    assert '<section class="plain">' in report and "qrView(" in report
    snap = SNAPSHOTS / f"{name}_{lang}.txt"
    if os.environ.get("QUANT_RISK_UPDATE_SNAPSHOTS"):
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_text("\n".join(s.sentences) + "\n", encoding="utf-8")
    assert snap.read_text(encoding="utf-8") == "\n".join(s.sentences) + "\n"
