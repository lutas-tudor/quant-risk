"""Misiunea 12: nota despre probabilitățile mici (``tail_note.py``; regula domeniului din misiunea 12.1 în
``test_m12_1_domain.py``).

Pragul pe valoarea AFIȘATĂ (4,9% da, 5,0% nu); nota o dată în raport, trimiterile scurte exact în secțiunile care arată o
probabilitate de stop / avertizare de marjă / închidere forțată sub 5% (verificat pe tabelele randate); „Pe scurt” (cel
mult 8 propoziții); ambele limbi complete; fiecare cifră citată apare în ``validation/out/BARIERE.md``; constantele sunt
cele din fișierul evaluării; fără „None” și fără diacritice stricate.
"""

from __future__ import annotations

import datetime as dt
import html
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import i18n
import plain_summary as ps
import tail_note as tn
from data_manager import DataManager, DataManagerConfig
from i18n import t
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]
BARIERE = ROOT / "validation" / "out" / "BARIERE.md"
SMALL_CSV = ROOT / "validation" / "out" / "barrier" / "principal" / "small_probabilities.csv"
#: Caractere care apar doar când UTF-8 e citit greșit (diacritice stricate) sau înlocuitorul Unicode.
MOJIBAKE = ("Ã", "Å", "È", "Ä", "Â", "�")
#: Cuvinte excluse din textele notei (fără promisiuni, fără recomandări).
#: „garanție” / “guarantee” apar doar în fraza cerută („nu ca pe o garanție că riscul e mic”): se interzice
#: participiul („garantat” / “guaranteed”), ca în cerință.
FORBIDDEN = {"ro": (r"garantat\w*", r"sigur\w*", r"va", r"vor", r"recomand\w*", r"ar trebui", r"evit\w*", r"cumpăr\w*",
                    r"plafon\w*"),
             "en": (r"guaranteed", r"sure", r"certain(ly)?", r"will", r"should", r"recommend\w*", r"avoid",
                    r"buy", r"ceiling")}
#: Evaluări tipice: în domeniu (un mecanism / toate trei), amestec, doar în afara domeniului.
CASES = (tn.Assessment({"basis": True}, ("stop",)), tn.Assessment({"basis": True}, tn.MECHANISMS),
         tn.Assessment({"basis": True, "levels": False}, ("stop", "closeout"), ("stop",)),
         tn.Assessment({"levels": False}, (), ("stop", "margin_warning", "closeout"), ("closeout", "1m", 0.012)))


def _texts(lang: str) -> list[str]:
    with i18n.using(lang):
        return [*(x for a in CASES for x in (*tn.block_sentences(a), tn.plain_sentence(a))), tn.ref_text(True),
                tn.ref_text(False), *tn.about_lines(), t("tail_note.title"), t("tail_note.about_title")]


# --------------------------------------------------------------------------- #
# Pragul și constantele
# --------------------------------------------------------------------------- #
def test_threshold_is_on_the_displayed_value() -> None:
    assert tn.is_small(0.049) and tn.is_small(0.0494) and tn.is_small(0.0) and tn.is_small(1e-9)
    assert not tn.is_small(0.05) and not tn.is_small(0.0496)  # 4,96% se afișează „5,0%”
    assert not tn.is_small(None) and not tn.is_small(float("nan")) and not tn.is_small(0.2)
    assert tn.shown(0.0494) == 0.049 and tn.shown(0.0496) == 0.05


def test_constants_are_the_evaluation_file() -> None:
    s = pd.read_csv(SMALL_CSV)
    m = s[s.model == "median"]
    for (h, lo), b in tn.CALIBRATION.items():
        row = m[(m.horizon == h) & np.isclose(m.bin_low, lo)].iloc[0]
        for f in ("predicted", "observed", "observed_low", "observed_high", "n_eff"):
            assert getattr(b, f) == pytest.approx(getattr(row, f), abs=1e-12), (h, lo, f)
    cells = pd.read_csv(SMALL_CSV.parent / "cells.csv")
    ref = cells[(cells.run == "w5_zero") & (cells.model == "median") & (cells.horizon == "H120")
                & np.isclose(cells.depth, 0.10) & (cells["mode"] == "intraday")].iloc[0]
    assert tn.REFERENCE_CELL == pytest.approx((ref.predicted, ref.observed), abs=1e-12)
    no = pd.read_csv(SMALL_CSV.parent / "small_probabilities_no2020.csv")
    no = no[(no.model == "median") & np.isclose(no.bin_low, 0.0)]
    assert set(tn.CALIBRATION_NO2020) == set(no.horizon)
    for h, b in tn.CALIBRATION_NO2020.items():
        row = no[no.horizon == h].iloc[0]
        for f in ("predicted", "observed", "observed_low", "observed_high", "n_eff"):
            assert getattr(b, f) == pytest.approx(getattr(row, f), abs=1e-12), (h, f)
    st = pd.read_csv(SMALL_CSV.parent / "strata.csv")
    for per, h, value in (("2020", "H60", tn.RATIO_2020), ("2023–2026", "H250", tn.RATIO_2023)):
        x = st[(st.model == "median") & (st.strat == per) & (st.horizon == h) & np.isclose(st.depth, 0.25)].iloc[0]
        assert value == pytest.approx(x.ratio, abs=1e-12)
    rel = pd.read_csv(SMALL_CSV.parent / "reliability.csv")
    r = rel[(rel.model == "median") & (rel.horizon == "H120") & np.isclose(rel.depth, 0.20)].sort_values("mean_pred")
    assert tn.DECILE_LOW == pytest.approx((r.iloc[0].mean_pred, r.iloc[0].observed), abs=1e-12)
    assert tn.DECILE_HIGH == pytest.approx((r.iloc[-1].mean_pred, r.iloc[-1].observed), abs=1e-12)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_every_figure_quoted_is_in_bariere_md(lang: str) -> None:
    """Fiecare procent, raport (×) sau număr mare din texte apare în BARIERE.md (în formatul românesc al raportului);
    frecvențele naturale („din 100 … cam 4–7”, „în medie 2”) sunt rotunjirile cifrelor de acolo."""
    bariere = BARIERE.read_text(encoding="utf-8")
    text = " ".join(_texts(lang))
    to_ro = (lambda x: x) if lang == "ro" else (lambda x: x.replace(",", "\0").replace(".", ",").replace("\0", "."))
    figures = re.findall(r"×\d+[.,]\d+|\d+(?:[.,]\d+)?%|\d{1,3}(?:[.,]\d{3})+", text)
    assert len(figures) > 25
    for fig in figures:
        assert to_ro(fig) in bariere, fig
    f = tn.frequencies()
    lo, hi = (int(x) for x in f["range"].split("–"))
    observed = [tn.CALIBRATION[(h, 0.0)].observed for h in ("H60", "H120", "H250")]
    assert (lo, hi) == (round(min(observed) * 100), round(max(observed) * 100)) == (4, 7)
    assert f["pred"] == "2" and f"{tn.CALIBRATION[('all', 0.0)].predicted * 100:.1f}".replace(".", ",") + "%" in bariere
    assert tn.SOURCE == "validation/out/BARIERE.md" and "31.10.2026" in bariere


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_texts_are_complete_short_and_plain(lang: str) -> None:
    with i18n.using(lang):
        note = tn.note_sentences()
        refs = (tn.ref_text(True), tn.ref_text(False))
        plains = [tn.plain_sentence(a) for a in CASES]
        outside = tn.outside_sentence(("stop",))
    assert len(note) <= 3 and all(s.endswith(".") for s in note)
    assert all(len(r) < 50 for r in refs) and refs[0] != refs[1]  # sub pragul testului frazelor repetate (test_alerts)
    assert all(ps.word_count(x) <= ps.word_limit("small_probabilities") for x in plains)
    assert "100" in note[1] and "4–7" in note[1]  # frecvențe naturale
    both = "4–7" if lang == "ro" else "4 to 7"  # „Pe scurt”: ambele laturi (prezis 2 din 100, realizat 4–7)
    assert all(both in x and " 2 " in x for x in plains[:3]) and both not in plains[3]
    assert not any(c.isdigit() for c in outside)  # nota din raport, în afara domeniului: fără cifre
    # „Pe scurt”, în afara domeniului (misiunea 14, A13-06): valoarea numită (mecanismul, când, cât), fără cifrele
    # testului istoric; fără o valoare de numit, nimic
    with i18n.using(lang):
        named = tn.example_text(CASES[3].example)
    assert named in plains[3] and both not in plains[3] and " 2 " not in plains[3]
    assert tn.plain_sentence(tn.Assessment({"levels": False}, (), ("stop",))) == ""
    for s in _texts(lang):
        assert s and "None" not in s and "{" not in s and not any(m in s for m in MOJIBAKE), s
        low = s.lower()
        for w in FORBIDDEN[lang]:
            assert not re.search(rf"(?<![\w-]){w}(?![\w-])", low), (w, s)
    keys = [k for k in i18n.catalog("ro") if k.startswith("tail_note.")]
    assert len(keys) == 36 and keys ==[k for k in i18n.catalog("en") if k.startswith("tail_note.")]
    for k in ("tail_note.note_1", "tail_note.note_2", "tail_note.note_3", "tail_note.ref", "tail_note.ref_outside",
              "tail_note.plain", "tail_note.plain_named", "tail_note.outside", "tail_note.outside_rest",
              "tail_note.title", "tail_note.source", "tail_note.about_title", "tail_note.about_domain",
              "tail_note.about_2020",
              *(f"tail_note.about_{i}" for i in range(1, 7)),
              *(f"tail_note.mech_{f}.{m}" for f in ("of", "for") for m in tn.MECHANISMS)):
        assert k in keys, k


def test_exact_texts_requested_for_the_note_and_plain_words() -> None:
    """Textele cerute în misiunea 12.1, cuvânt cu cuvânt (mecanismul adaptat: aici stop + închidere forțată)."""
    import about

    a = tn.Assessment({"basis": True}, ("stop", "closeout"))
    with i18n.using("ro"):
        # misiunea 17 (A13-30): „din 100 de șanse” (regula „de” după numere ≥ 20, în textul cerut în 12.1)
        assert tn.plain_sentence(a) == ("În testul istoric, când modelul a dat în medie 2 din 100 de șanse de stop sau "
                                        "de închidere forțată, în realitate s-a întâmplat în cam 4–7 din 100 de cazuri.")
        assert tn.note_sentences()[2] == ("Probabil riscul real e mai mare decât cifra afișată; tratează cifra ca pe "
                                          "un minim, nu ca pe o garanție că riscul e mic.")
        assert "cam 4–7 (cu 2020 inclus)" in tn.note_sentences()[1] and "60–252 de zile" in tn.note_sentences()[1]
        assert ("Fără 2020, la 60 de zile probabilitățile mici nu au fost subestimate" in tn.about_lines()[5]
                and "la 120 și 250 de zile au fost" in tn.about_lines()[5])
        assert tn.outside_sentence(("stop", "closeout")) == (
            "Calibrarea istorică nu acoperă acest caz; probabilitățile mici de stop sau de închidere forțată pot fi "
            "subestimate.")
    with i18n.using("en"):
        assert tn.plain_sentence(a) == ("In the historical test, when the model gave about 2 in 100 for the stop or a "
                                        "forced close-out, it actually happened in about 4 to 7 cases out of 100.")
        assert tn.note_sentences()[2] == ("The real risk is probably higher than the figure shown; treat it as a "
                                          "minimum, not as a guarantee that the risk is small.")
        assert "touch frequency was overestimated" in tn.about_lines()[1]
        assert "about 4–7 happened (2020 included)" in tn.note_sentences()[1] and "60–252 days" in tn.note_sentences()[1]
        assert ("Without 2020, at 60 days small probabilities were not underestimated" in tn.about_lines()[5]
                and "at 120 and 250 days they were" in tn.about_lines()[5])
        assert "was accurate from −10% downward" in " ".join(about.KNOWN_LIMITS)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_mechanisms_named_are_only_those_of_the_analysis(lang: str) -> None:
    """La acțiuni reale (doar stop) textul nu pomenește marja sau închiderea forțată; la CFD le numește pe cele date."""
    with i18n.using(lang):
        words = {m: t(f"tail_note.mech_of.{m}") for m in tn.MECHANISMS}
        shares = [*tn.block_sentences(tn.Assessment({"basis": True}, ("stop",), ("stop",))),
                  tn.plain_sentence(tn.Assessment({"basis": True}, ("stop",))),
                  tn.plain_sentence(tn.Assessment({"levels": False}, (), ("stop",)))]
        cfd = tn.block_sentences(tn.Assessment({"basis": True}, ("closeout",), ("stop", "margin_warning")))
        stop_word = t("tail_note.mech_for.stop")
    for x in shares:
        assert words["margin_warning"] not in x and words["closeout"] not in x, x
    assert words["closeout"] in cfd[0] and stop_word not in cfd[0]  # nota cu cifre: doar închiderea forțată
    assert words["stop"] in cfd[-1] and words["margin_warning"] in cfd[-1] and words["closeout"] not in cfd[-1]


# --------------------------------------------------------------------------- #
# „Pe scurt”
# --------------------------------------------------------------------------- #
def _plain(small: tn.Assessment | None, lang: str = "ro", closeout: float = 0.0,
           kind: str = "cfd") -> ps.PlainSummary:
    from expectancy import Expectancy, HorizonEV
    import expectancy

    from alerts import MISLEADS, Alert, Alerts

    alerts = Alerts((Alert("a", MISLEADS, "x", "A1"),))
    lv = SimpleNamespace(entry=100.0, target=120.0, stop=92.0)
    sim = SimpleNamespace(levels=lv, models={n: SimpleNamespace(horizons={"1y": SimpleNamespace(prob_target_first=0.3)})
                                             for n in ("gbm", "bootstrap", "garch")})
    stats = {n: {"1y": SimpleNamespace(mean_cost_spread=8.0, mean_financing=30.0, mean_cost_other=1.0)}
             for n in ("gbm", "bootstrap", "garch")}
    execution = SimpleNamespace(plan=SimpleNamespace(instrument=InstrumentConfig(kind), price_label="EUR"),
                                stats=stats, median_over_models=lambda hz, attr: closeout)
    exp = Expectancy(None, [HorizonEV("1y", 0.3, 0.6, -20.0, -0.002, None, threshold_net=0.4)], 10_000.0, 100.0)
    original = expectancy.expectancy
    expectancy.expectancy = lambda s, e: exp  # type: ignore[assignment]
    try:
        with i18n.using(lang):
            out = ps.build_summary(sim, execution, alerts, None, "1y", today=dt.date(2026, 10, 31), tail=small)
    finally:
        expectancy.expectancy = original  # type: ignore[assignment]
    assert out is not None
    return out


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_plain_summary_mentions_small_probabilities_only_when_shown(lang: str) -> None:
    inside = tn.Assessment({"basis": True}, ("stop",))
    outside = tn.Assessment({"levels": False}, (), ("stop",), ("stop", "5b", 0.02))
    with_note, without, no_figures = _plain(inside, lang), _plain(None, lang), _plain(outside, lang)
    with i18n.using(lang):
        sentence, qualitative = tn.plain_sentence(inside), tn.plain_sentence(outside)
        note = tn.note_sentences(("stop",))[1]
        assert sentence in with_note.sentences and sentence not in without.sentences
        assert qualitative in no_figures.sentences and sentence not in no_figures.sentences
        assert with_note.sentences[-1] == t("plain.not_advice")
    assert len(with_note.sentences) <= ps.MAX_TOTAL
    tail_facts = [f for f in with_note.facts if f.report_text == note]
    assert sorted(f.shown for f in tail_facts) == ["2", "4", "7"]  # ambele laturi: prezis și realizat, din notă
    assert not [f for f in no_figures.facts if f.report_text == note]  # fără cifre în afara domeniului
    full = _plain(inside, lang, closeout=0.03)  # cu închiderea forțată menționată: tot cel mult 8 propoziții
    assert len(full.sentences) <= ps.MAX_TOTAL and sentence in full.sentences


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_plain_summary_keeps_the_no_leverage_sentence_and_cuts_by_documented_priority(lang: str) -> None:
    """Acțiuni reale cu lista plină: rămân „nu există levier” și probabilitățile mici; se taie avertismentele care pot
    înșela (prioritatea 7, cea mai mare dintre cele prezente); ordinea = :data:`plain_summary.PRIORITY`."""
    s = _plain(tn.Assessment({"basis": True}, ("stop",)), lang, kind="shares")
    with i18n.using(lang):
        assert t("plain.shares_no_closeout") in s.sentences
    assert s.ids == ("levels", "target_first", "ev", "breakeven", "cost", "shares_no_closeout",
                     "small_probabilities", "not_advice")
    assert [ps.PRIORITY[i] for i in s.ids[:-1]] == sorted(ps.PRIORITY[i] for i in s.ids[:-1])
    assert ps.PRIORITY["shares_no_closeout"] == ps.PRIORITY["closeout"] < ps.PRIORITY["small_probabilities"]
    assert ps.PRIORITY["small_probabilities"] < ps.PRIORITY["alerts_misleads"] < ps.PRIORITY["stale_documents"]
    assert "alerts_blocks" in ps.NEVER_CUT and set(ps.PRIORITY) >= set(ps.NEVER_CUT)


def test_plain_summary_never_cuts_a_blocking_warning() -> None:
    import expectancy
    from alerts import BLOCKS, Alert, Alerts
    from expectancy import Expectancy, HorizonEV

    lv = SimpleNamespace(entry=100.0, target=120.0, stop=92.0)
    sim = SimpleNamespace(levels=lv, models={n: SimpleNamespace(horizons={"1y": SimpleNamespace(prob_target_first=p)})
                                             for n, p in zip(("gbm", "bootstrap", "garch"), (0.1, 0.3, 0.5))})
    stats = {n: {"1y": SimpleNamespace(mean_cost_spread=8.0, mean_financing=30.0, mean_cost_other=1.0)}
             for n in ("gbm", "bootstrap", "garch")}
    execution = SimpleNamespace(plan=SimpleNamespace(instrument=InstrumentConfig("cfd"), price_label="EUR"),
                                stats=stats, median_over_models=lambda hz, attr: 0.03)
    exp = Expectancy(None, [HorizonEV("1y", 0.3, 0.6, -20.0, -0.002, None, threshold_net=0.4)], 10_000.0, 100.0)
    original = expectancy.expectancy
    expectancy.expectancy = lambda s, e: exp  # type: ignore[assignment]
    try:
        out = ps.build_summary(sim, execution, Alerts((Alert("b", BLOCKS, "x", "A1"),)), None, "1y",
                               today=dt.date(2026, 10, 31), tail=tn.Assessment({"basis": True}, ("stop",)))
    finally:
        expectancy.expectancy = original  # type: ignore[assignment]
    assert out is not None and len(out.sentences) == ps.MAX_SENTENCES + sum(1 for i in out.ids if i in ps.UNCOUNTED)
    # 9 candidați (nivelurile, avertismentul, ținta … închiderea forțată, probabilitățile mici, modelele în dezacord): se
    # taie de la capăt, dar avertismentul care blochează și probabilitățile mici rămân (misiunea 12.3: înainte se tăia
    # propoziția despre probabilitățile mici) — cad modelele în dezacord, apoi închiderea forțată
    assert "alerts_blocks" in out.ids and "small_probabilities" in out.ids
    assert "models_disagree" not in out.ids and "closeout" not in out.ids


# --------------------------------------------------------------------------- #
# Raportul: nota o dată, trimiterile exact în secțiunile cu valori sub 5% (pe tabelele randate)
# --------------------------------------------------------------------------- #
class Provider:
    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2016-01-01", periods=2600)
        rng = np.random.default_rng(5)
        c = 120 * np.exp(np.cumsum(rng.normal(0.0002, 0.015, len(idx))))
        return pd.DataFrame({"Open": c, "High": c * 1.012, "Low": c * 0.988, "Close": c, "Adj Close": c,
                             "Volume": 1e6}, index=idx)


def _cells(fragment: str, tag: str) -> list[str]:
    return [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(rf"<{tag}[^>]*>(.*?)</{tag}>", fragment, re.S)]


def _small_in_tables(section: str, labels: set[str]) -> bool | None:
    """``True`` / ``False`` = tabelele secțiunii au coloane relevante și (nu) au o valoare afișată sub 5%; ``None`` =
    nicio coloană relevantă."""
    found = None
    for table in re.findall(r"<table.*?</table>", section, re.S):
        head = _cells(re.search(r"<thead>.*?</thead>", table, re.S).group(0), "th")
        cols = [i for i, h in enumerate(head) if h in labels]
        if not cols:
            continue
        found = bool(found)
        for row in re.findall(r"<tbody>.*?</tbody>", table, re.S)[0].split("</tr>"):
            cells = _cells(row, "t[dh]")
            for i in cols:
                if i < len(cells):
                    m = re.match(r"([\d.,]+)%", cells[i])
                    if m and float(m.group(1).replace(".", "").replace(",", ".")) < 5.0:
                        found = True
    return found


@pytest.mark.slow
def test_report_note_once_and_refs_exactly_where_tables_show_values_below_5_percent(tmp_path: Path) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1m": 1 / 12, "3m": 0.25, "1y": 1.0},
                                      n_paths=400, seed=3)
    res = run_full_analysis("SAP.DE", manager, sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "r",
                            copy_prompt=False, levels=TradeLevels(p, p * 1.25, p * 0.85), capital=10_000.0,
                            instrument=InstrumentConfig("cfd", spread_pct=0.002, leverage=5.0, margin_closeout_level=0.5))
    page = res.html_path.read_text(encoding="utf-8")
    small = tn.assess_analysis(res, "1y")
    assert small, "analiza de test trebuie să aibă probabilități sub 5%"
    note = " ".join(html.escape(s) for s in tn.block_sentences(small))
    assert page.count('id="tail-note"') == 1 and page.count(note) == 1
    assert tn.plain_sentence(small) in res.plain_summary.sentences
    labels = {t("basis.head.p_stop"), t("basis.outcome_table.p_inchidere_fortata"),
              t("instrument.execution_table.iesire_la_stop"), t("instrument.execution_table.p_inchidere_fortata"),
              t("instrument.execution_table.p_avertizare_de"), t("bootstrap_checks.widths_table.p_stop_intai"),
              t("bootstrap_checks.widths_table.p_inchidere_fortata"), "P(stop)", t("levels_grid.grid_table.p_stop_intai"),
              t("level_modes.mode_table.p_stop_inchideri"), t("level_modes.mode_table.p_stop_intraday")}
    checked = 0
    for summary, body in re.findall(r'<details class="sec"><summary>(.*?)</summary>(.*?)</details>', page, re.S):
        title = html.unescape(re.sub(r"<[^>]+>", "", summary)).strip()
        expected = _small_in_tables(body, labels)
        has_ref = "tailref" in body
        if expected is True:
            assert has_ref, title
            checked += 1
        elif expected is False and not re.search(r"<li>[^<]*P\((stop|închidere|avertizare)", body):
            assert not has_ref, title  # tabele cu valori relevante, toate de cel puțin 5%, fără alte linii relevante
    assert checked >= 2
    with i18n.using("ro"):
        refs = page.count(html.escape(tn.ref_text(True))) + page.count(html.escape(tn.ref_text(False)))
        assert refs == page.count('class="sub tailref"') == len(set(small.sections) - {"key_figures"})
    assert "None" not in re.sub(r"<(script|style)[^>]*>.*?</\1>", "", page, flags=re.S)


def test_report_shows_note_and_ref_at_4_9_but_not_at_5_0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pragul cerut, pe raportul randat: aceeași analiză, valorile secțiunii „Baza calculului” forțate la 4,9% / 5,0%
    (în domeniu); 4,9% în afara domeniului → fraza fără cifre și trimiterea ei."""
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=200, seed=1)
    pages = {}
    for value, inside in ((0.049, True), (0.05, True), (0.0491, False)):
        monkeypatch.setattr(tn, "section_values", lambda *a, value=value, inside=inside, **k: {
            "basis": (tn.Shown(value, "stop", inside, "3m"), tn.Shown(0.3, "stop", inside, "3m"))})
        res = run_full_analysis("SAP.DE", manager, sim_config=sim_cfg, risk_config=risk_cfg,
                                out_dir=tmp_path / f"r{value}", copy_prompt=False, replay=False, sensitivity=False,
                                levels=TradeLevels(p, p * 1.2, p * 0.9), capital=10_000.0,
                                instrument=InstrumentConfig("shares", spread_pct=0.001))
        pages[value] = (res.html_path.read_text(encoding="utf-8"), res.plain_summary)
    shown, hidden, outside = pages[0.049], pages[0.05], pages[0.0491]
    ref = 'class="sub tailref"'
    a_in = tn.Assessment({"basis": True}, ("stop",))
    a_out = tn.Assessment({"basis": False}, (), ("stop",), ("stop", "3m", 0.0491))  # valoarea numită (misiunea 14)
    with i18n.using("ro"):
        assert 'id="tail-note"' in shown[0] and ref in shown[0] and tn.plain_sentence(a_in) in shown[1].sentences
        assert html.escape(tn.note_sentences(("stop",))[1]) in shown[0] and html.escape(tn.ref_text(True)) in shown[0]
        assert 'id="tail-note"' not in hidden[0] and ref not in hidden[0]
        assert not any(x in hidden[1].sentences for x in (tn.plain_sentence(a_in), tn.plain_sentence(a_out)))
        assert html.escape(tn.outside_sentence(("stop",))) in outside[0]
        assert html.escape(tn.ref_text(False)) in outside[0]
        assert html.escape(tn.note_sentences(("stop",))[1]) not in outside[0]  # fără cifre în afara domeniului
        assert tn.plain_sentence(a_out) in outside[1].sentences


def test_markdown_report_carries_the_note() -> None:
    from report_markdown import report_markdown

    with i18n.using("en"):
        md = report_markdown("## X\nabc", "SAP.DE", [["a", "b", "c"]], plain=["p."], note=tn.note_sentences())
        assert f"**{t('tail_note.title')}.** " + " ".join(tn.note_sentences()) in md
        assert "Small probabilities" not in report_markdown("## X\nabc", "SAP.DE", [["a", "b", "c"]])
