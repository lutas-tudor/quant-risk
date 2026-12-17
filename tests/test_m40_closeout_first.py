"""Misiunea 40 (E1, F1): CFD cu închiderea forțată înaintea stopului.

„Pe scurt” spunea „Cam 64 din 100 de scenarii … ating ținta înainte de stop” (cifra PREȚULUI) și tăia propoziția despre
închiderea forțată, deși brokerul închidea poziția în 89 din 100 de scenarii; pragul de echilibru era comparat cu aceeași
cifră, iar nota probabilităților mici număra ieșirea la stop (0% tocmai din cauza închiderii). Cifrele nu se schimbă.
"""
from __future__ import annotations

import dataclasses
import html
import re
from typing import Any

import pytest

import i18n
import instrument
import pipeline
import scan
import simulation
import tail_note
from data_manager import DataManager, DataManagerConfig
from expectancy import expectancy, horizon_threshold_sentence, model_median
from instrument import ExecutionPlan, InstrumentConfig
from sizing import TradeLevels
from test_m39_margin_thresholds import Provider

CFD = InstrumentConfig("cfd", leverage=30, margin_closeout_level=0.5, financing_daily_rate=0.0003, spread_pct=0.001)
#: Formele vechi: cifra prețului ca rezultat și comparațiile cu pragul.  # i18n: date
OLD = {"ro": r"scenarii simulate pe [^.;]* ating ținta înainte de stop|(sub|peste) prag cu|setup-ul e (peste|sub) prag",  # i18n: date
       "en": r"scenarios simulated over [^.;]* reach the target before the stop|(below|above) the threshold by|"
             r"setup is (above|below) the threshold"}


def plan(stop: float, notional: float = 40_000.0, capital: float = 10_000.0, swap: float = 0.0) -> ExecutionPlan:
    cfg = dataclasses.replace(CFD, financing_daily_rate=swap or None, spread_pct=0.0)
    return ExecutionPlan(instrument=cfg, capital=capital, units=notional / 100.0, spot=100.0, target_ratio=1.12,
                         stop_ratio=stop, periods_per_year=252)


def test_the_stop_beyond_the_close_out_is_decided_from_the_inputs() -> None:
    """Închiderea la x* = (N − F) / (N·k): N 40.000, F 10.000, k = 1 − 0,5/30 → 0,7627 × S0."""
    x = (40_000 - 10_000) / (40_000 * (1 - 0.5 / 30))
    assert not instrument.stop_beyond_closeout(plan(x + 0.001))
    assert instrument.stop_beyond_closeout(plan(x - 0.001)) and instrument.stop_beyond_closeout(plan(x))
    swapped = plan(x + 0.001, swap=0.0003)  # swap-ul unui an urcă prețul închiderii peste stop
    assert not instrument.stop_beyond_closeout(swapped) and instrument.stop_beyond_closeout(swapped, bars=252)
    assert not instrument.stop_beyond_closeout(plan(x - 0.001, notional=2_000.0))  # închiderea de neatins
    assert not instrument.stop_beyond_closeout(dataclasses.replace(plan(0.5), stop_ratio=None))
    shares = dataclasses.replace(plan(0.5), instrument=InstrumentConfig("shares"))
    assert not instrument.stop_beyond_closeout(shares)


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    mp = pytest.MonkeyPatch()
    mp.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    tmp = tmp_path_factory.mktemp("m40e1")
    dm = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [Provider()])
    dm.load("TST.DE")
    out: dict[str, Any] = {"dm": dm, "tmp": tmp}
    for name, notional, lang in (("L30", 290_000.0, "ro"), ("L30_en", 290_000.0, "en"), ("L5", 50_000.0, "ro"),
                                 ("martor", 2_000.0, "ro")):
        with i18n.using(lang):
            sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"6m": 0.5, "1y": 1.0}, n_paths=400,
                                                       models=("gbm", "bootstrap"), levels_mode="intraday")
            lev = 5 if name == "L5" else 30
            out[name] = pipeline.run_full_analysis(
                "TST.DE", dm, levels=TradeLevels(None, 112.0, 75.0), capital=10_000.0, notional=notional,
                sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp / name, instrument=dataclasses.replace(CFD, leverage=lev),
                copy_prompt=False, archive=False, replay=False, prompt_lang=lang)
    mp.undo()
    return out


def flat(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"data:image[^\"']+", "", text))).split())


@pytest.mark.parametrize("name,lang", [("L30", "ro"), ("L30_en", "en"), ("L5", "ro")])
def test_in_plain_words_the_forced_close_out_comes_first(runs: dict[str, Any], name: str, lang: str) -> None:
    res = runs[name]
    ex = res.execution
    co, hit = ex.median_over_models("1y", "prob_closeout"), ex.median_over_models("1y", "prob_exit_target")
    assert co > 0.5 and instrument.stop_beyond_closeout(ex.plan, 252)
    ids, sentences = res.plain_summary.ids, [str(s) for s in res.plain_summary.sentences]
    assert "closeout_first" in ids and "breakeven" not in ids and len(sentences) <= 8, ids
    first = sentences[ids.index("closeout_first")]
    with i18n.using(lang):
        assert ("nu poate fi atins înaintea închiderii forțate" if lang == "ro"
                else "cannot be reached before the forced close-out") in first, first  # i18n: date
        assert f" {round(co * 100)} " in first + " " and f" {round(hit * 100)} " in first + " ", (first, co, hit)
        target = sentences[ids.index("target_first")]
        assert target.startswith("Prețul atinge ținta" if lang == "ro" else "The price reaches the target"), target  # i18n: date
    assert ids.index("closeout_first") < ids.index("cfd_position")
    page, prompt = flat(res.html_path.read_text(encoding="utf-8")), " ".join(res.prompt.split())
    for text in (page, prompt):
        assert not re.search(OLD[lang], text), re.search(OLD[lang], text)


def test_no_figure_moves(runs: dict[str, Any]) -> None:
    """Doar textele: aceeași analiză, aceleași cifre (ieșiri, EV, prag) — comparate cu un calcul de dinainte de text."""
    res = runs["L30"]
    exp = expectancy(res.simulation, res.execution)
    h = exp.get("1y")
    assert h.prob_target_first == pytest.approx(model_median([m.horizons["1y"].prob_target_first
                                                              for m in res.simulation.models.values()]))
    assert h.threshold_net is not None and h.ev_eur == pytest.approx(res.execution.median_over_models("1y", "ev_eur"))


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_threshold_is_not_compared_anywhere(runs: dict[str, Any], lang: str) -> None:
    res = runs["L30"]
    exp = expectancy(res.simulation, res.execution)
    with i18n.using(lang):
        for h in exp.horizons:
            text = str(horizon_threshold_sentence(exp.threshold, h, exp.n_paths))
            assert not re.search(OLD[lang], text), text
        from run_header import must_be_true_lines

        must = " ".join(str(x) for x in must_be_true_lines(None, exp, "1y", "zero"))
        assert not re.search(OLD[lang], must), must
        from key_figures import key_figures

        cards = {str(k.label): str(k.note) for k in key_figures(res.simulation, res.execution, "1y")}
        note = next(v for k, v in cards.items() if k == str(i18n.t("key_figures.threshold")))
        assert ("închide forțat" if lang == "ro" else "closes the position") in note, note  # i18n: date
        if res.sensitivity is not None:
            from sensitivity import sensitivity_lines

            text = " ".join(str(x) for x in sensitivity_lines(res.sensitivity, "1y", closeout_first=True))
            assert not re.search(OLD[lang], text), text


def test_the_small_probabilities_note_does_not_count_the_stop_exit(runs: dict[str, Any]) -> None:
    res = runs["L30"]
    shown = tail_note.section_values(res.simulation, res.execution, focus="1y")
    for section, values in shown.items():  # stopul nu poate fi atins înaintea închiderii: nicio cifră de stop
        assert not [x for x in values if x.mechanism == "stop"], (section, values)


def test_the_witness_far_from_the_close_out_is_unchanged(runs: dict[str, Any]) -> None:
    res = runs["martor"]
    ex = res.execution
    assert ex.median_over_models("1y", "prob_closeout") == 0.0 and not instrument.stop_beyond_closeout(ex.plan, 252)
    ids = res.plain_summary.ids
    assert "closeout_first" not in ids and "target_first" in ids
    target = str(res.plain_summary.sentences[ids.index("target_first")])
    assert re.search(OLD["ro"], target), target  # forma de dinainte, neschimbată
    exp = expectancy(res.simulation, ex)
    assert re.search(r"(sub|peste) prag cu", str(horizon_threshold_sentence(exp.threshold, exp.get("1y"), exp.n_paths)))  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_without_a_stop_the_close_out_sentence_is_not_cut(runs: dict[str, Any], lang: str) -> None:
    mp = pytest.MonkeyPatch()
    mp.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    with i18n.using(lang):
        sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"6m": 0.5, "1y": 1.0}, n_paths=400,
                                                   models=("gbm", "bootstrap"), levels_mode="intraday")
        res = pipeline.run_full_analysis("TST.DE", runs["dm"], levels=TradeLevels(None, 112.0, None), capital=10_000.0,
                                         notional=290_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                                         out_dir=runs["tmp"] / f"fara_stop_{lang}", instrument=CFD, copy_prompt=False,
                                         archive=False, replay=False, sensitivity=False, prompt_lang=lang)
    mp.undo()
    assert res.execution.median_over_models("1y", "prob_closeout") > 0.5
    ids = res.plain_summary.ids
    assert "closeout_first" in ids and len(res.plain_summary.sentences) <= 8
    first = str(res.plain_summary.sentences[ids.index("closeout_first")])
    assert ("stop" not in first.lower()), first  # fără stop: nu „înaintea stopului”


def test_a_stop_just_below_the_close_out_is_not_called_unreachable(runs: dict[str, Any]) -> None:
    """Revizuirea E1: stopul cu 0,4% sub prețul închiderii forțate — intraday, stopul are prioritate în pasul în care ambele
    sunt atinse, deci o parte din poziții ies la stop: „nu poate fi atins” era fals."""
    mp = pytest.MonkeyPatch()
    mp.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    sim_cfg, risk_cfg = pipeline.build_configs(periods_per_year=252, horizons={"6m": 0.5, "1y": 1.0}, n_paths=400,
                                               models=("gbm", "bootstrap"), levels_mode="intraday")
    res = pipeline.run_full_analysis("TST.DE", runs["dm"], levels=TradeLevels(None, 112.0, 88.5), capital=10_000.0,
                                     notional=50_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                                     out_dir=runs["tmp"] / "aproape", instrument=dataclasses.replace(CFD, leverage=5),
                                     copy_prompt=False, archive=False, replay=False, sensitivity=False)
    mp.undo()
    ex = res.execution
    assert instrument.stop_beyond_closeout(ex.plan, 0)
    assert ex.median_over_models("1y", "prob_exit_stop") > 0.0  # ieșiri reale la stop
    assert instrument.closeout_first(ex, "1y", 252) != "stop"
    plain = " ".join(str(x) for x in res.plain_summary.sentences)
    assert "nu poate fi atins" not in plain, plain  # i18n: date


def test_the_scan_and_compare_rows_say_it(runs: dict[str, Any]) -> None:
    mp = pytest.MonkeyPatch()
    mp.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    s = scan.ScanSettings(horizons={"6m": 0.5, "1y": 1.0}, focus="1y", n_paths=300, seed=1, target_pct=0.12, stop_pct=0.25,
                          instrument=CFD, models=("gbm",), risk_fraction=1.0, max_position_fraction=1.0)
    row = scan.analyze_scan_item(scan.ScanItem("TST.DE", "TST.DE", "TST.DE", ("TST.DE",)), runs["dm"], s)
    mp.undo()
    assert isinstance(row, scan.ScanRow), row
    assert row.prob_closeout > 0.05
    text = " ".join(str(n) for n in row.notes)
    assert "nu poate fi atins înaintea închiderii forțate" in text and "a prețului" in text, row.notes  # i18n: date


# ------------------------------------------------------------------------- din revizuirea E1
def fake(plan_: ExecutionPlan, closeout: float, stop_exit: float) -> Any:
    from types import SimpleNamespace

    values = {"prob_closeout": closeout, "prob_exit_stop": stop_exit}
    return SimpleNamespace(plan=plan_, median_over_models=lambda h, name: values.get(name))


def test_unreachable_is_decided_on_entry_and_by_the_simulated_exits() -> None:
    """„Nu poate fi atins” doar cu stopul dincolo de închidere LA INTRARE și fără ieșiri la stop în simulare (intraday,
    stopul are prioritate în pasul în care ambele sunt atinse); închiderea sub 2%: nicio afirmație."""
    x = (40_000 - 10_000) / (40_000 * (1 - 0.5 / 30))
    beyond = plan(x - 0.01)
    assert instrument.closeout_first(fake(beyond, 0.6, 0.0), "1y", 252) == "stop"
    assert instrument.closeout_first(fake(beyond, 0.22, 0.31), "1y", 252) == "often"  # stopul chiar sub închidere
    assert instrument.closeout_first(fake(beyond, 0.004, 0.0), "1y", 252) is None  # închiderea neglijabilă
    swapped = plan(x + 0.001, swap=0.0003)  # dincolo doar după swap-ul unui an
    assert instrument.closeout_first(fake(swapped, 0.3, 0.54), "1y", 252) == "often"
    assert instrument.closeout_first(fake(swapped, 0.6, 0.0), "1y", 252) == "often"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_app_summary_does_not_compare_either(runs: dict[str, Any], lang: str) -> None:
    import services

    res = runs["L30"]
    assert res.sensitivity is not None
    with i18n.using(lang):
        lines = " ".join(str(x) for x in services.summarize_result(res, "1y")["sensitivity_lines"])
        assert not re.search(OLD[lang], lines), lines
        assert str(i18n.t("sensitivity.sensitivity_lines.no_compare_closeout")) in lines, lines


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_must_be_true_and_ev_table_say_it_positively(runs: dict[str, Any], lang: str) -> None:
    from expectancy import expectancy_table
    from run_header import must_be_true_lines

    res = runs["L30"]
    exp = expectancy(res.simulation, res.execution)
    with i18n.using(lang):
        must = " ".join(str(x) for x in must_be_true_lines(None, exp, "1y", "zero"))
        assert ("nu se compară" if lang == "ro" else "is not compared") in must, must  # i18n: date
        assert ("trebuie să fie cel puțin pragul" if lang == "ro"  # i18n: date
                else "must be at least the break-even threshold") not in must, must
        head, rows = expectancy_table(exp)
        col = head.index(str(i18n.t("expectancy.expectancy_table.fata_de_pragul")))
        for row in rows:
            assert row[col] == "—", (head, row)


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("label", ["1y", "6m", "1.5y", "0.4762y", "120d"])
def test_the_price_sentence_fits_the_word_limit(lang: str, label: str) -> None:
    import plain_summary as ps
    import target_first_note

    with i18n.using(lang):
        for drift in ("zero", "historical"):
            text = str(target_first_note.plain_sentence(drift, n="64", horizon=i18n.horizon_words(label), price=True))
            assert ps.word_count(text) <= ps.word_limit("target_first"), (ps.word_count(text), text)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_table_note_states_the_rule(lang: str) -> None:
    """Revizuirea E1: nota tabelului EV spunea încă „stopul e dincolo de ea sau …” (regula de dinainte de revizuire)."""
    with i18n.using(lang):
        note = str(i18n.t("expectancy.note_closeout", limit="2%"))
    assert ("dincolo de ea" if lang == "ro" else "beyond it") not in note, note  # i18n: date
    assert "2%" in note


# ------------------------------------------------------------------------- runda globală (r1)
def test_the_english_plain_sentence_names_the_position() -> None:
    """Runda globală (r1): în engleză „about N in 100 reach the target” avea alt subiect decât în română (poziția)."""
    with i18n.using("en"):
        for key in ("plain.closeout_first", "plain.closeout_before_stop", "plain.closeout_first_no_stop"):
            text = str(i18n.t(key, n=89, n_target=11))
            assert "in 100 reach the target" not in text and "reaches the target" in text, (key, text)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_ev_note_alone_has_no_also(lang: str) -> None:
    """Runda globală (r1): nota „—” a închiderii forțate, singură sub tabel, nu spune „și când” / „also when”."""
    from types import SimpleNamespace

    import expectancy

    only = SimpleNamespace(threshold=0.5, horizons=[SimpleNamespace(short=False, mostly_expires=False,
                                                                    closeout_first="often", prob_target_first=0.6)])
    both = SimpleNamespace(threshold=0.5, horizons=[*only.horizons, SimpleNamespace(
        short=False, mostly_expires=True, closeout_first=None, prob_target_first=0.6)])
    also = {"ro": " și când", "en": " also when"}[lang]  # i18n: date
    with i18n.using(lang):
        alone = [str(x) for x in expectancy.expectancy_table_notes(only)]
        two = [str(x) for x in expectancy.expectancy_table_notes(both)]
    assert len(alone) == 1 and also not in alone[0], alone
    assert len(two) == 2 and also in two[1], two


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_scan_note_does_not_cite_a_column_that_compare_has_not(lang: str) -> None:
    """Runda globală (r1): nota de rând citează „Țintă înainte de stop”, coloana din HTML-ul scanării, și în „Comparare”."""
    column = {"ro": "„Țintă înainte de stop”", "en": "“Target before stop”"}[lang]  # i18n: date
    with i18n.using(lang):
        for key in ("scan.analyze_one.closeout_first_often", "scan.analyze_one.closeout_first_stop"):
            text = str(i18n.t(key, closeout="74,5%", horizon="1y"))
            assert column not in text and "P(" in text, (key, text)


def test_the_limitations_give_the_2_in_100_rule() -> None:
    import repo_layout

    flat = " ".join(repo_layout.public_doc("docs/LIMITATIONS.md").read_text(encoding="utf-8").split())
    assert "at least 2 in 100 scenarios" in flat and "(or the stop is beyond it)" not in flat  # r2
