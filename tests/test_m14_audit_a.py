"""Misiunea 14 — corecțiile din audit, lotul A (``out/audit_m13/REGISTRU.md``).

Fiecare test reproduce constatarea din registru (id-ul în nume), în română și în engleză acolo unde e text. Analizele
reale rulează pe prețuri SINTETICE (``test_i18n.SyntheticProvider``), fără rețea, o singură dată pe modul și limbă.
"""

from __future__ import annotations

import contextlib
import html
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import i18n
import repo_layout
from i18n import t

ROOT = Path(__file__).resolve().parents[1]
_RUNS: dict[tuple[str, str], SimpleNamespace] = {}

#: Setup-urile rulate (``+20`` / ``-8`` = procente față de ultimul preț, ca în ``test_i18n.english_runs``).
SETUPS: dict[str, list[str]] = {
    "cfd_stop": ["SAP.DE", "--instrument", "cfd", "--target", "+20", "--stop", "-8", "--capital", "10000",
                 "--broker", "example"],
    "cfd_usd": ["AAPL.US", "--instrument", "cfd", "--target", "+20", "--stop", "-8", "--capital", "10000",
                "--fx-rate", "0.9", "--broker", "example", "--compare-shares"],
}


def text_of(page: str) -> str:
    """Textul vizibil al unui raport HTML, cu spațiile comasate."""
    page = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page))).strip()


def run(name: str, lang: str, tmp_path_factory: pytest.TempPathFactory, argv: list[str] | None = None,
        scale: float = 1.0, brokers: Path | None = None) -> SimpleNamespace:
    """O analiză reală pe prețuri sintetice (o dată pe nume și limbă): raportul, promptul, consola și rezultatul."""
    key = (name, lang)
    if key in _RUNS:
        return _RUNS[key]
    import analyze
    from data_manager import DataManager, DataManagerConfig
    from test_i18n import SyntheticProvider

    argv = argv or SETUPS[name]
    tmp = tmp_path_factory.mktemp(f"{name}_{lang}")
    manager = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [SyntheticProvider()])
    last = float(manager.load(argv[0]).frame["Adj Close"].iloc[-1]) * scale
    args = [argv[0]] + [f"{last * (1 + float(a) / 100):.4f}" if re.fullmatch(r"[+-]\d+", a) else a for a in argv[1:]]
    captured: dict[str, Any] = {}
    original = analyze.run

    def keep(a: Any, out: Any = print) -> Any:
        captured["result"] = original(a, out)
        return captured["result"]

    buffer = io.StringIO()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
        mp.setattr(analyze, "run", keep)
        with contextlib.redirect_stdout(buffer):
            code = analyze.main([*args, "--brokers-dir", str(brokers or ROOT / "brokers"), "--paths", "300", "--horizons",
                                 "3m,1y", "--replay-step", "20", "--out-dir", str(tmp / "out"), "--no-clipboard",
                                 "--no-journal", "--lang", lang])
    assert code == 0, buffer.getvalue()
    report = next((tmp / "out").glob("*.html")).read_text(encoding="utf-8")
    prompt = next((tmp / "out").glob("*_prompt.txt")).read_text(encoding="utf-8")
    _RUNS[key] = SimpleNamespace(report=report, text=text_of(report), prompt=prompt, console=buffer.getvalue(),
                                 result=captured["result"])
    return _RUNS[key]


# --------------------------------------------------------------------------- #
# A13-01 — P(țintă înainte de stop) e un reper geometric; limitele validării M9
# --------------------------------------------------------------------------- #
def test_a13_01_constants_are_the_final_test_metrics() -> None:
    import target_first_note as tfn

    if not (ROOT / tfn.SOURCE).is_file():  # pachetul pentru testeri nu conține validation/ (make_dist.DEV_DIRS)
        pytest.skip("validation/ lipsește")
    m = json.loads((ROOT / tfn.SOURCE).read_text(encoding="utf-8"))
    p = m["primary"]["H120"]
    assert m["split"] == "test" and m["n_events"] == tfn.N_EVENTS and m["n_instruments"] == tfn.N_INSTRUMENTS
    assert int(p["n"]) == tfn.H120_N
    assert (p["observed"], p["predicted"], p["auc"]) == (tfn.H120_OBSERVED, tfn.H120_PREDICTED, tfn.H120_AUC)
    # aceleași cifre ca paragraful propus în VALIDARE.md (format românesc)
    validare = (ROOT / "validation" / "out" / "VALIDARE.md").read_text(encoding="utf-8")
    with i18n.using("ro"):
        par = tfn.params()
    for v in (par["n_events"], par["observed"], par["predicted"], par["n120"], f"AUC {par['auc']}", "01.11.2022"):
        assert v in validare, v


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_01_card_is_a_geometric_reference_with_the_m9_sentence(lang: str,
                                                                   tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: cardul „P(țintă înainte de stop) … 34,7% ± 0,7 pp — mediana modelelor ± eroarea Monte Carlo”, fără
    nicio mențiune că la derivă zero cifra e geometria nivelurilor și că testul istoric n-a găsit separare."""
    import key_figures
    import target_first_note as tfn

    r = run("cfd_stop", lang, tmp_path_factory)
    with i18n.using(lang):
        card = key_figures.key_figures(r.result.simulation, r.result.execution, "1y")[0]
        assert card.label == t("key_figures.p_target_first_tag", horizon="1y", tag=t("target_first_note.card_tag"))
        assert tfn.card_note("zero") in card.note and t("key_figures.mc_note") in card.note
        want = {"ro": ("reper geometric (derivă zero)", "testul istoric (M9) n-a găsit că separă setup-urile bune"),
                "en": ("geometric reference (zero drift)", "the historical test (M9) did not find that it separates")}
        for piece in want[lang]:
            assert piece in r.text, piece  # în raport, sus
        assert tfn.card_note("zero") in r.text
        # „±” explicat: sub cifrele-cheie și sub tabelul simulărilor
        assert t("key_figures.mc_note") in r.text
        assert {"ro": "Măsoară doar zgomotul din numărul de scenarii",
                "en": "It measures only the noise from the number of scenarios"}[lang] in r.text


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_01_ev_has_no_cents_when_the_monte_carlo_error_is_at_least_one_euro(
        lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: „−29,19 EUR ± 1,92” — cenții sugerau o precizie pe care simularea nu o are."""
    import instrument
    import key_figures
    from expectancy import expectancy

    with i18n.using(lang):
        assert instrument.fmt_ev(-29.19, 1.92) == i18n.num(-29.0, "+,.0f") + " ± 2"
        assert instrument.fmt_ev(-0.6, 0.45) == i18n.num(-0.6, "+,.2f") + " ± " + i18n.num(0.45, ",.2f")
        assert instrument.fmt_ev(12.5, None) == i18n.num(12.5, "+,.2f")
        assert instrument.ev_decimals(1.0) == 0 and instrument.ev_decimals(0.999) == 2  # limita: exact 1 EUR
    r = run("cfd_stop", lang, tmp_path_factory)
    with i18n.using(lang):
        ev_card = next(c for c in key_figures.key_figures(r.result.simulation, r.result.execution, "1y")
                       if c.label == t("key_figures.ev", horizon="1y"))
    se = next(h for h in expectancy(r.result.simulation, r.result.execution).horizons if h.horizon == "1y").ev_se
    assert se is not None and se >= 1.0  # 300 de traiectorii: eroarea e de câțiva EUR
    assert re.fullmatch(r"[+−-][\d.,]+ EUR ± \d+", ev_card.value), ev_card.value
    assert not re.search(r"\d[.,]\d\d EUR ± ", ev_card.value)
    assert ev_card.value in r.text


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_01_plain_words_say_the_figure_is_geometric(lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    import target_first_note as tfn

    r = run("cfd_stop", lang, tmp_path_factory)
    s = r.result.plain_summary
    i = s.ids.index("target_first")
    assert "target_geometric" not in s.ids  # misiunea 17: reperul e în aceeași propoziție cu frecvența
    with i18n.using(lang):
        geometric = str(t("target_first_note.plain", n="{n}", horizon="{h}")).split("; ", 1)[1]
        assert s.sentences[i].endswith(geometric)
    assert s.sentences[i] in r.text
    with i18n.using(lang):  # cu altă derivă: doar testul istoric, fără „derivă zero”
        other = tfn.plain_sentence("historical", n="17", horizon="1 an")
    assert {"ro": "derivă zero", "en": "zero drift"}[lang] not in other


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_01_and_a13_29_prompt_facts_and_task(lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul A13-29: SARCINA cerea AI-ului să evalueze dacă profilul „justifică expunerea” și „condiții … care ar
    impune reducerea/închiderea poziției”; promptul nu conținea limitele validării (A13-01)."""
    import target_first_note as tfn

    r = run("cfd_stop", lang, tmp_path_factory)
    facts = r.prompt.split(i18n.template("prompt.build.fapte_pe_care", lang), 1)[1].split("\n## ", 1)[0]
    with i18n.using(lang):
        assert tfn.facts_line() in facts
    task_head = i18n.template("prompt.section_task.sarcina", lang)
    task = r.prompt.split(task_head, 1)[1]
    for old in {"ro": ("justifică expunerea", "reducerea/închiderea poziției", "Catalizatori"),
                "en": ("justify the exposure", "reducing or closing the position", "Macro catalysts")}[lang]:
        assert old not in r.prompt, old
    for new_key in ("prompt.section_task.1_catalizatori_macro", "prompt.section_task.2_asimetria_risc",
                    "prompt.section_task.3_conditii_de", "prompt.section_task.ofera_scenarii_si",
                    "prompt.section_task.reper_geometric"):
        assert i18n.template(new_key, lang) in task, new_key


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_01_about_page_has_the_validation_paragraph(lang: str) -> None:
    import about

    with i18n.using(lang):
        lines = about.TARGET_FIRST_LINES
        text = " ".join(lines)
    assert len(lines) == 2
    want = {"ro": ("reper geometric", "7.635", "40,7%", "33,2%", "AUC 0,49", "01.11.2022", "7.156"),
            "en": ("geometric reference", "7,635", "40.7%", "33.2%", "AUC 0.49", "2022-11-01", "7,156")}[lang]
    for piece in want:
        assert piece in text, piece


#: README-urile după așezare (misiunea 23): exportul public are README.md englez și README.ro.md român.
READMES = repo_layout.READMES


@pytest.mark.parametrize("name, lang", [*READMES, ("GHID_TESTER.md", "ro"), ("GHID_TESTER.en.md", "en")])
def test_a13_01_docs_no_longer_say_the_probabilities_were_verified_as_pessimistic(name: str, lang: str) -> None:
    """Defectul: README spunea „Probabilitățile au fost verificate pe istoric … au fost pesimiste”."""
    text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
    for old in ("au fost verificate pe istoric", "pesimiste într-o perioadă", "were checked against history",
                "pessimistic during a period"):
        assert old not in text, old
    want = {"ro": ("reper geometric", "testul istoric (M9", "n-a găsit că separă setup-urile bune de cele proaste"),
            "en": ("geometric reference", "the historical test (M9",
                   "did not find that it separates good setups from bad ones")}[lang]
    for piece in want:
        assert piece.lower() in text.lower(), piece
    if name.startswith("README"):
        figures = {"ro": ("7.635", "40,7%", "33,2%", "AUC 0,49"), "en": ("7,635", "40.7%", "33.2%", "AUC 0.49")}[lang]
        for piece in figures:
            assert piece in text, piece


# --------------------------------------------------------------------------- #
# Etapa 2 — coerența între suprafețe
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_02_console_threshold_is_the_report_threshold(lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: consola spunea „pragul 36,2% … sub prag cu 1,5 pp” (pragul static, fără swap), raportul 43,2% și
    8,6 pp, cu aceeași etichetă „aceleași costuri ca EV”."""
    from expectancy import expectancy, expectancy_lines

    r = run("cfd_stop", lang, tmp_path_factory)
    exp = expectancy(r.result.simulation, r.result.execution)
    with i18n.using(lang):
        report_line = expectancy_lines(exp, "1y")[0]
    assert report_line in r.text
    assert report_line in r.console.splitlines()
    static = exp.threshold.net
    assert abs(static - exp.get("1y").threshold_net) > 1e-6  # CFD cu swap: cele două praguri diferă
    with i18n.using(lang):
        assert i18n.pct(static) not in report_line or i18n.pct(static) == i18n.pct(exp.get("1y").threshold_net)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_03_plain_words_give_the_levels_in_pounds_with_price_scale(lang: str,
                                                                      tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: VOD.L cu --price-scale 0.01 — „Ținta … e 140,00 GBP, iar stopul … e 113,00 GBP” (prețurile în pence
    cu eticheta lirei), în timp ce restul raportului spunea 1,40 / 1,13 GBP."""
    argv = ["VOD.L", "--instrument", "cfd", "--target", "+15", "--stop", "-7", "--price-scale", "0.01", "--capital",
            "10000", "--fx-rate", "1.15", "--broker", "example"]
    r = run("pence", lang, tmp_path_factory, argv, scale=0.01)
    lv = r.result.simulation.levels  # în pence (unitatea datelor)
    first = r.result.plain_summary.sentences[0]
    with i18n.using(lang):
        target, stop = i18n.num(lv.target * 0.01, ",.2f"), i18n.num(lv.stop * 0.01, ",.2f")
        assert first == t("plain.levels", target=target, stop=stop, unit="GBP")
        assert i18n.num(lv.target, ",.2f") not in first  # nu valoarea în pence
    assert f"{stop} GBP" in r.text.split(first, 1)[1]  # stopul, cu unitatea, apare și în dimensionare


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_16_hold_to_horizon_loss_probability_is_labelled(lang: str,
                                                            tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: „P(pierdere) la 1y 55,7%” (ținut până la orizont, fără țintă / stop) lângă „P(pierdere netă)” 57–65%
    cu ieșirile reale, fără să spună că ignoră nivelurile."""
    r = run("cfd_stop", lang, tmp_path_factory)
    want = {"ro": ("dacă ții până la orizont fără țintă și stop", "ținând până la orizont (fără țintă / stop)"),
            "en": ("if you hold to the horizon with no target and no stop", "holding to the horizon (no target / stop)")}
    for piece in want[lang]:
        assert piece in r.text, piece
    with i18n.using(lang):
        assert {"ro": "ținut până la orizont", "en": "held to the horizon"}[lang] in t(
            "app.render_analysis.p_pierdere_la", s="1y")


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_17_console_prints_the_concrete_currency_outcomes(lang: str,
                                                             tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: consola tipărea doar „EURUSD +10%: +0,00 EUR; EURUSD −10%: +0,00 EUR” (rezultatul mediu ≈ 0 al
    CFD-ului), raportul și rezultatele concrete la țintă / la stop (±20 EUR)."""
    from fx import fx_sensitivity, fx_sensitivity_lines

    r = run("cfd_usd", lang, tmp_path_factory)
    with i18n.using(lang):
        lines = fx_sensitivity_lines(fx_sensitivity(r.result.execution, "1y", r.result.fx))
    assert len(lines) == 3
    concrete = lines[1]  # „La CFD rezultatul mediu e ≈ 0 …; pe rezultatele concrete …: la țintă …; la stop …”
    assert concrete in r.text and concrete in r.console
    assert lines[0] in r.console and lines[2] in r.console


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_48_one_risk_free_rate_in_the_shares_comparison(lang: str,
                                                           tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: „(rata fără risc din configurare: 0,0%/an (neconfigurată))” și imediat „… la rata fără risc de
    2,0% (configurarea are 0%; …)”."""
    from shares_compare import comparison_lines

    r = run("cfd_usd", lang, tmp_path_factory)
    cmp = r.result.shares_comparison
    assert cmp is not None and cmp.rf_config == 0 and cmp.rf > 0
    with i18n.using(lang):
        lines = comparison_lines(cmp)
        rate = i18n.pct(cmp.rf, 1)
        zero = i18n.pct(0.0, 1)
    rf_lines = [x for x in lines if rate in x]
    assert len(rf_lines) == 2, lines  # rata de echilibru și costul de oportunitate: aceeași rată
    assert not any(zero + "/" in x for x in lines)
    assert sum(i18n.template("pipeline.run_full_analysis.configurarea_are_0", lang).strip() in x for x in lines) == 1


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_14_no_cagr_next_to_the_required_drift(lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: „Ce trebuie să fie adevărat” punea deriva necesară lângă CAGR-ul trecut al simbolului ales (bias de
    selecție); rejucarea spunea „Simularea e mai pesimistă decât istoricul” fără nota."""
    import history_replay
    from breakeven_drift import breakeven_lines

    r = run("cfd_stop", lang, tmp_path_factory)
    must = r.result.must_be_true
    with i18n.using(lang):
        lines = breakeven_lines(r.result.breakeven, "1y")
        cagr = next(x for x in lines if x.startswith(i18n.template(
            "breakeven_drift.breakeven_lines.cagr_ul_pretului", lang).split("{")[0]))
    assert cagr not in must and lines[0] in must
    assert {"ro": "bias de selecție", "en": "selection bias"}[lang] in cagr and cagr in r.text
    block = r.prompt.split(i18n.template("prompt.build.ce_trebuie_sa", lang), 1)[1].split("\n#", 1)[0]
    assert lines[0] in block and cagr not in block  # promptul: același bloc, fără CAGR
    assert cagr in r.prompt  # CAGR-ul rămâne în secțiunea derivei de echilibru
    note = i18n.template("history_replay.compare_with.selection_note", lang).strip()
    cmp = r.result.replay_comparison
    assert cmp is not None
    assert (note in cmp.sentence) == (cmp.diff_target <= -history_replay.CLOSE_PP)


# --------------------------------------------------------------------------- #
# Etapa 3 — „Pe scurt” și avertismentele
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_05_plain_words_without_costs_do_not_say_after_costs(lang: str, monkeypatch: pytest.MonkeyPatch,
                                                                tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: fără profil și fără costuri, „În medie, după costuri, tranzacția iese aproape pe zero” și „ar fi nevoie
    ca cel puțin 42 din 100” lângă „Prag de echilibru 42,5% — fără costuri configurate”: EV ≈ 0 și P ≈ prag doar din
    construcția modelului (deriva zero, niciun cost)."""
    import plain_summary
    from test_plain_summary import summary

    after = {"ro": "după costuri", "en": "after costs"}[lang]
    flat = summary(monkeypatch, lang, costs=(0.0, 0.0, 0.0), ev=0.1)  # deriva zero, niciun cost, EV ≈ 0
    with i18n.using(lang):
        why = plain_summary.no_costs_phrase(None)  # misiunea 29 (I7): fără profil = „fără costuri configurate”
        assert t("plain.ev_zero_tautology", costs=why) in flat.sentences
        assert t("plain.breakeven_no_costs", n="38", costs=why) in flat.sentences
    assert not any(after in x for x in flat.sentences)
    loss = summary(monkeypatch, lang, costs=(0.0, 0.0, 0.0), ev=-12.0)
    with i18n.using(lang):
        assert t("plain.ev_loss_no_costs", amount="12", horizon=i18n.horizon_words("1y"), cur="EUR",
                 costs=plain_summary.no_costs_phrase(None)) in loss.sentences
    with_costs = summary(monkeypatch, lang)  # cu costuri: „după costuri” rămâne
    assert any(after in x for x in with_costs.sentences)
    # pe o analiză reală, acțiuni fără niciun cost configurat
    r = run("shares_no_costs", lang, tmp_path_factory,
            ["SAP.DE", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "10000"])
    s = r.result.plain_summary
    assert not any(after in x for x in s.sentences), s.sentences
    ev = s.sentences[s.ids.index("ev")]
    # misiunea 29 (I7): fără profil de broker, motivul exact — nimic configurat (nu „fără costuri în calcul”)
    assert {"ro": "fără costuri configurate", "en": "with no costs configured"}[lang] in ev


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_06_small_chances_are_named_next_to_a_large_closeout(lang: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: „În cam 52 din 100 de scenarii, brokerul închide forțat poziția.” urmat de „… șansele mici de
    închidere forțată pot fi în realitate mai mari”, fără să spună care valori mici (prima lună, primele bare)."""
    import tail_note as tn
    from test_m12_3_plain_everywhere import summary  # ca test_plain_summary.summary, plus ``tail``

    named = tn.Assessment({"basis": False}, (), ("closeout",), ("closeout", "1m", 0.012))
    s = summary(monkeypatch, lang, closeout=0.52, tail=named)
    with i18n.using(lang):
        assert t("plain.closeout", n="52") in s.sentences
        sentence = t("tail_note.plain_named", example=tn.example_text(named.example))
        assert sentence in s.sentences
        assert {"ro": "închiderea forțată în 1 lună (1 din 100)",
                "en": "a forced close-out within 1 month (1 in 100)"}[lang] in sentence
        first_bars = tn.example_text(("stop", "5b", 0.003))
    assert {"ro": "stopul în primele 5 zile (sub 1 din 100)",
            "en": "the stop within the first 5 days (under 1 in 100)"}[lang] == first_bars
    old = {"ro": "șansele mici de închidere forțată", "en": "small chances of a forced close-out"}[lang]
    assert not any(old in x for x in s.sentences)
    # nicio valoare de numit (doar valori pe model): propoziția lipsește
    unnamed = summary(monkeypatch, lang, closeout=0.52, tail=tn.Assessment({"costs": False}, (), ("closeout",)))
    assert "small_probabilities" not in unnamed.ids


def test_a13_06_assessment_names_the_largest_median_value_outside_the_domain() -> None:
    import tail_note as tn

    values = {"costs": (tn.Shown(0.049, "stop", False, "1y", median=False),),  # pe model: nu se numește
              "levels": (tn.Shown(0.01, "stop", False, "5b"), tn.Shown(0.03, "stop", False, "21b")),
              "basis": (tn.Shown(0.02, "closeout", False, "1m"), tn.Shown(0.4, "closeout", False, "1y"))}
    a = tn.assess(values)
    assert a.example == ("stop", "21b", 0.03)
    grid = tn.assess({**values, "levels_grid": (tn.Shown(0.045, "stop", False, "1y"),)})  # alt stop: nu se numește
    assert grid.example == ("stop", "21b", 0.03)
    assert tn.Assessment.from_dict(a.to_dict()) == a  # rezumatul aplicației (JSON)


def _alert_texts(lang: str) -> tuple[str, str, str]:
    """Capitalul lipsă, spread-ul minim și estimarea grosieră, cu textele reale ale programului."""
    with i18n.using(lang):
        capital = t("pipeline.capital_notice.capital_nespecificat_cif", cap="10.000", how="", hint=i18n.hint("capital"),
                    cur="EUR")
        floor = t("broker.resolve_instrument.spread_ul_real", name="X", symbol="SAP.DE", pct="0,15%",
                  hint=i18n.hint("spread_floor"))
        rough = t("pipeline.run_full_analysis.estimare_grosiera_traiec", n_paths=5000, decision_paths=20000, p1=2.0)
    return capital, floor, rough


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_15_missing_settings_become_one_warning_and_the_rough_estimate_is_informational(lang: str) -> None:
    """Defectul: fiecare analiză tipică avea 4–6 avertismente „pot înșela” (estimarea grosieră a vitezei implicite,
    capitalul gol, spread-ul minim), iar cele importante se pierdeau printre ele."""
    from alerts import INFO, MISLEADS, build_alerts

    capital, floor, rough = _alert_texts(lang)
    with i18n.using(lang):
        a = build_alerts([rough, capital, "Volatilitatea recentă diferă mult", floor])
    # misiunea 29 (I6): textul românesc al volatilității, în engleză, nu are regulă → „informativ”, după „rough”
    assert [x.key for x in a.items] == (["missing_settings", "rough", "altele"] if lang == "en"
                                        else ["missing_settings", "vol", "rough"])
    merged = a.items[0]
    assert merged.severity == MISLEADS and merged.merged == ("capital_example", "spread_floor")
    assert str(capital) in merged.text and str(floor) in merged.text
    assert a.get("capital_example") is merged and a.see("spread_floor").endswith(merged.ref)
    assert a.get("rough").severity == INFO
    with i18n.using(lang):
        single = build_alerts([capital, rough])  # o singură parte: rămâne avertismentul ei
    assert [x.key for x in single.items] == ["capital_example", "rough"]
    # promptul în altă limbă refăcut din texte (pipeline): avertismentul comasat rămâne comasat
    other = "en" if lang == "ro" else "ro"
    with i18n.using(other):
        redone = build_alerts([i18n.relang(x, other) for x in a.texts])
    assert redone.items[0].key == "missing_settings"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_22_hints_name_the_app_field_in_the_app_and_the_option_on_the_command_line(lang: str) -> None:
    """Defectul: în rapoartele generate din aplicație „dă --capital (în aplicație: capitalul din pagina Setări)”,
    „dă bid/ask (--bid/--ask) sau --spread-pct”."""
    flag = re.compile(r"(?<![\w-])--[a-z]")
    cli = _alert_texts(lang)[:2]
    with i18n.using_surface("app"):
        app = _alert_texts(lang)[:2]
        with i18n.using(lang):
            app_hints = [i18n.hint(k) for k in ("capital", "spread", "spread_floor", "spread_unknown", "no_allocation",
                                                "cfd_no_stop", "costs", "price_scale", "fx_rate", "cfd_spread",
                                                "turnover", "levels_close")]
    assert all(flag.search(x) for x in cli)
    assert not any(flag.search(x) for x in app) and not any(flag.search(str(x)) for x in app_hints)
    # misiunea 29 (I2): capitalul are un singur loc în aplicație, Setările
    assert {"ro": "capitalul în Setări", "en": "the capital in Settings"}[lang] in app[0]
    assert i18n.surface() == "cli"  # implicit: linia de comandă
    for k in i18n.catalog("ro"):  # fiecare indicație are ambele variante, în ambele limbi
        if k.startswith("hint.") and k.endswith(".cli"):
            assert k[:-4] + ".app" in i18n.catalog("ro") and k[:-4] + ".app" in i18n.catalog("en")


# --------------------------------------------------------------------------- #
# Etapa 4 — aplicația: nivelurile față de preț, procentele din formulare
# --------------------------------------------------------------------------- #
def _synthetic_manager(tmp: Path):  # type: ignore[no-untyped-def]
    from data_manager import DataManager, DataManagerConfig
    from test_i18n import SyntheticProvider

    return DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [SyntheticProvider()])


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_04_compare_skips_a_target_below_the_price_instead_of_showing_100_percent(lang: str,
                                                                                      tmp_path: Path) -> None:
    """Defectul: AAPL cu ținta 300 și stopul 200, prețul 344,63 — „Analiză” îl refuza, „Comparare” îi dădea
    „P(țintă înainte de stop) 100,0%”, sortat printre celelalte."""
    import scan
    from scan import ScanItem, ScanSettings, Skipped, analyze_scan_item

    manager = _synthetic_manager(tmp_path)
    last = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    settings = ScanSettings(n_paths=200, horizons={"1y": 1.0}, focus="1y")
    with i18n.using(lang):
        low = analyze_scan_item(ScanItem("SAP.DE", "SAP.DE", "SAP.DE", target=last * 0.9, stop=last * 0.8), manager, settings)
        high_stop = analyze_scan_item(ScanItem("SAP.DE", "SAP.DE", "SAP.DE", target=last * 1.2, stop=last * 1.05), manager,
                                      settings)
        ok = analyze_scan_item(ScanItem("SAP.DE", "SAP.DE", "SAP.DE", target=last * 1.2, stop=last * 0.9), manager, settings)
        want_low = str(t("scan.levels.target_not_above", target=last * 0.9, price=last))
        want_stop = str(t("scan.levels.stop_not_below", stop=last * 1.05, price=last))
    assert isinstance(low, Skipped) and low.reason == want_low
    assert isinstance(high_stop, Skipped) and high_stop.reason == want_stop
    assert not isinstance(ok, Skipped)
    assert scan.ScanRow is type(ok)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_04_adding_a_target_below_the_last_price_warns(lang: str, tmp_path: Path) -> None:
    import services
    from store import Store

    manager = _synthetic_manager(tmp_path)
    last = float(manager.load("SAP.DE").frame["Close"].iloc[-1])
    store = Store(tmp_path / "w.sqlite")
    bad = services.add_item(store, "SAP.DE", "shares", None, round(last * 0.9, 2), round(last * 0.8, 2))
    good = services.add_item(store, "SAP.DE", "cfd", None, round(last * 1.2, 2), round(last * 0.9, 2))
    with_entry = services.add_item(store, "SAP.DE", "etf", round(last * 0.7, 2), round(last * 0.9, 2),
                                   round(last * 0.6, 2))
    with i18n.using(lang):
        warnings = services.level_warnings(bad, manager)
        assert warnings == [t("services.level_warnings.target", target=round(last * 0.9, 2), price=last)]
    assert services.level_warnings(good, manager) == [] and services.level_warnings(with_entry, manager) == []


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_21_profile_wizard_questions_take_percentages(lang: str) -> None:
    """Defectul: asistentul de broker cerea procente (0,2 = 0,2%), Setări → „Profil de broker nou” fracții (0,2 →
    adus la maximul 0,05 = 5% comision; spread 0,2 = 20% acceptat)."""
    import profile_wizard as pw

    replies = iter(["X", "5", "50", "130", "0,12", "5", "0,1", "0,32", "0,32", "0,2"])  # valori inventate
    a = pw.ProfileAnswers(name="x", account_currency="EUR")
    with i18n.using(lang):
        asked = []
        pw.ask(a, read=lambda q: asked.append(q) or next(replies), write=lambda _: None)
        labels = {f: label for f, label, _ in pw.questions()}
    assert (a.closeout_level, a.margin_warning_level) == (0.5, 1.3)
    assert (a.commission_shares_pct, a.commission_cfd_pct, a.spread_floor_cfd_pct) == (0.0012, 0.001, 0.002)
    for f in pw.PERCENT_FIELDS:
        assert "%" in labels[f], labels[f]
    # limitele: 5% comision e maximul; 6% e refuzat, cu limitele în procente (ca eticheta)
    assert pw.from_form("commission_shares_pct", 5.0) == 0.05 and not pw.validate(
        pw.ProfileAnswers(name="xx", account_currency="EUR", commission_shares_pct=0.05))
    with i18n.using(lang):
        problems = pw.validate(pw.ProfileAnswers(name="xx", account_currency="EUR", commission_shares_pct=0.06))
    assert len(problems) == 1 and "6.0" in problems[0] and "0–5" in problems[0]  # nu 0,06 / 0–0,05


# --------------------------------------------------------------------------- #
# Etapa 5 — confidențialitate, liniile de comandă din pachet, instalarea
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_18_no_local_path_in_the_prompt_or_the_report(lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul: calea absolută a ``instruments.csv`` (cu numele utilizatorului Windows) în fiecare raport și prompt
    cu un profil fără specificații pentru acțiuni reale."""
    import shutil

    import sanitize

    brokers = tmp_path_factory.mktemp(f"brokers_{lang}")
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    csv = brokers / "example" / "instruments.csv"
    rows = csv.read_text(encoding="utf-8").splitlines()
    csv.write_text("\n".join([rows[0]] + [r for r in rows[1:] if ",shares," not in r]) + "\n", encoding="utf-8")
    r = run("no_share_specs", lang, tmp_path_factory, ["SAP.DE", "--instrument", "shares", "--target", "+20", "--stop",
                                                      "-8", "--capital", "10000", "--broker", "example"],
            brokers=brokers)
    # misiunea 30 (B4): avertismentul există, fără cale (nici relativă), ca „nu e în fișierul de specificații …”
    with i18n.using(lang):
        phrase = str(i18n.template("broker.resolve_instrument.profilul_nu_are")).split("(")[1].split(")")[0]
    assert phrase in r.prompt and phrase in r.text and "brokers/example/instruments.csv" not in r.prompt
    for page in (r.prompt, r.text):
        assert str(brokers) not in page and str(brokers).replace("\\", "/") not in page
        assert not sanitize.PATH_RE.findall(page), sanitize.PATH_RE.findall(page)[:3]


def test_a13_19_feedback_pack_hides_the_tickers_typed_by_the_tester(tmp_path: Path) -> None:
    """Defectul: „Fără sume, căi absolute sau simboluri”, dar erorile yfinance din jurnal aveau simbolurile încercate
    (XXXXZZ, BTCUSD, ȘTEFAN.RO, TWTR) — sanitizarea știa doar simbolurile din listă / jurnal."""
    import importlib
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    review_pack = importlib.import_module("review_pack")
    log = tmp_path / "quant_risk.log"
    log.write_text("\n".join([
        "2026-11-01 01:36:14 ERROR yfinance: HTTP Error 404: {\"quoteSummary\":{\"result\":null,\"error\":{\"code\":"
        "\"Not Found\",\"description\":\"Quote not found for symbol: XXXXZZ\"}}}",
        "2026-11-01 01:36:14 ERROR yfinance: $XXXXZZ: possibly delisted; no timezone found",
        "2026-11-01 01:36:43 ERROR yfinance: $BTCUSD: possibly delisted; no timezone found",
        "2026-11-01 01:36:52 ERROR yfinance: $ȘTEFAN.RO: possibly delisted; no timezone found",
        "2026-11-01 01:37:11 ERROR yfinance: Failed to get ticker 'TWTR' reason: Expecting value",
        "2026-11-01 01:37:12 ERROR yfinance: ['ABCD']: YFTzMissingError('possibly delisted')",
    ]) + "\n", encoding="utf-8")
    text = review_pack.build_pack(tmp_path / "data", tmp_path / "runs", log, tmp_path / "brokers",
                                  tmp_path / "instrument.toml")
    for ticker in ("XXXXZZ", "BTCUSD", "ȘTEFAN", "TWTR", "ABCD"):
        assert ticker not in text, ticker
    assert "possibly delisted" in text  # mesajul rămâne, doar simbolul e ascuns


def test_a13_20_command_lines_in_the_package_use_the_app_data_folder(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: în pachet, ``analyze.py`` rulat din ``program/`` (comanda din README) crea ``program/data`` (cache și
    jurnal noi), ``program/reports``… și citea profilele din ``program/brokers``, nu din ``data/brokers``."""
    import analyze
    import datahome

    pkg = tmp_path / "quant_risk_0.9.5"
    (pkg / "program").mkdir(parents=True)
    (pkg / "START_AICI.bat").write_text("@echo off\r\n", encoding="ascii")
    assert datahome.package_home(pkg / "program") == pkg / "data"
    assert datahome.package_home(ROOT) is None  # repo / teste: nimic
    env: dict[str, str] = {}
    assert datahome.init_cli(env, code_dir=pkg / "program") == (pkg / "data").resolve()
    data = (pkg / "data").resolve()
    assert env[datahome.HOME_ENV] == str(pkg / "data")
    assert env["QUANT_RISK_BROKERS_DIR"] == str(data / "brokers") and env["QUANT_RISK_REPORTS_DIR"] == str(data / "reports")
    assert not (pkg / "data").exists()  # nu creează nimic
    assert datahome.init_cli({}, code_dir=ROOT) is None  # în repo nu face nimic
    for var, value in env.items():
        monkeypatch.setenv(var, value)
    args = analyze.build_parser().parse_args(["SAP.DE"])  # implicitele = folderul de date al aplicației
    assert Path(args.brokers_dir) == data / "brokers" and Path(args.out_dir) == data / "reports"
    assert Path(args.cache_dir) == data / "cache" and Path(args.journal_db) == data / "journal.sqlite"
    import instrument

    assert instrument.default_config_file() == data / "instrument.toml"
    if not repo_layout.PUBLIC_LAYOUT:  # ghidul pilotului (pachetul); README-ul public descrie clona git
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        assert "din folderul `program`" in readme


def test_a13_33_doctor_before_the_first_install_does_not_compare_the_system_python(tmp_path: Path,
                                                                                   monkeypatch: pytest.MonkeyPatch
                                                                                   ) -> None:
    """Defectul: înainte de instalare, doctor.txt spunea „25 din 75 la versiunea cerută; lipsesc (34): …” (pachetele
    Python-ului de sistem), „instalare INCOMPLETĂ sau veche” și „răspunde (HTTP 404)”."""
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import installer

    app = tmp_path / "program"
    app.mkdir()
    (app / "requirements-lock.txt").write_text("numpy==0.0.1\n", encoding="utf-8")
    places = installer.Places(tmp_path, app, tmp_path / "data", None)
    monkeypatch.setattr(installer.sys, "prefix", installer.sys.base_prefix)  # Python-ul de pe calculator, fără .venv
    for lang in ("ro", "en"):
        with i18n.using(lang):
            lines = installer.doctor_lines(places, {}, url_check=lambda url: installer._t(
                "installer.check_url.raspunde_http_2", code=404))
            text = "\n".join(str(x) for x in lines)
            assert t("installer.doctor_lines.venv_not_yet") in text and t("installer.doctor_lines.packages_not_yet") in text
            for old in ("installer.doctor_lines.incompleta_sau_veche", "installer.doctor_lines.lipsesc"):
                assert i18n.template(old, lang).split("{")[0].strip() not in text, old
            assert {"ro": "rețeaua merge", "en": "the network works"}[lang] in text
            assert "404" not in text  # misiunea 29 (C9): codul HTTP arăta a eroare; rețeaua merge = „răspunde ✓”


def test_a13_34_install_figures_are_the_same_everywhere() -> None:
    """Defectul: „circa 200 MB” (START_AICI.bat), „circa 180 MB” (installer, README, GHID), „153 MB descărcați” (măsurat);
    „5–10 minute” (GHID) față de „2–10 minute” (README, CITESTE)."""
    readmes = [name for name, _ in READMES]  # misiunea 23: README-urile după așezare
    texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in
             ("START_AICI.bat", *readmes, "GHID_TESTER.md", "GHID_TESTER.en.md", "CITESTE_ma.txt")}
    for lang in ("ro", "en"):
        texts[f"catalog_{lang}"] = "\n".join(v for k, v in i18n.catalog(lang).items() if k.startswith("installer."))
    joined = "\n".join(texts.values())
    for old in ("200 MB", "180 MB", "5–10 minute", "5–10 minutes"):
        assert old not in joined, old
    assert "175 MB" in texts["START_AICI.bat"] and "175 MB" in texts["catalog_ro"] and "175 MB" in texts["catalog_en"]
    for name in (*readmes, "GHID_TESTER.md", "GHID_TESTER.en.md", "catalog_ro", "catalog_en"):
        assert "155 MB" in texts[name], name
    for name in (*readmes, "GHID_TESTER.md", "GHID_TESTER.en.md", "CITESTE_ma.txt"):
        assert "2–10" in texts[name], name
    assert "2-10" in texts["START_AICI.bat"]


def test_a13_34_health_check_result_line_is_also_in_english_before_the_language_is_chosen(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: „Analiză de probă (date sintetice DEMO.DE): OK în 7 s.” apărea doar în română, între linii bilingve."""
    import subprocess
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import installer

    out = io.StringIO()
    con = installer.Console(tmp_path / "install.log", out=out, lang=None)
    places = installer.Places(tmp_path, tmp_path, tmp_path / "data", None)
    monkeypatch.setattr(installer.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, "Analiză de probă (date sintetice DEMO.DE): OK în 6 s.\n", ""))
    assert installer.health_check(places, con)
    lines = out.getvalue().splitlines()
    assert any(x.startswith("Analiză de probă (date sintetice DEMO.DE): OK în") for x in lines)
    assert any(x.startswith("Sample analysis (synthetic data DEMO.DE): OK in") for x in lines)
