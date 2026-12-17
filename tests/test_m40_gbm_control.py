"""Misiunea 40 (E3): martorul GBM spunea „≈ 0 în eroarea Monte Carlo” la orice z (+19,6 la un CFD cu pragul la intrare, +11,4 la
deriva istorică) — fraza era fixă în catalog, z-ul doar se tipărea. Acum martorul e „≈ 0” doar la |brut| ≤ 3 erori standard
(``bootstrap_checks.CONTROL_SE``, aceeași convenție ca avertismentul înclinării), la derivă zero; altfel textul spune că pică,
iar la altă derivă că nu se aplică. Fără simulări: ``run_checks`` primește statistici fixe. Cifrele nu se schimbă."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import alerts
import bootstrap_checks
import i18n
import pipeline
from instrument import fmt_signed

CLAIM = {"ro": "≈ 0 în eroarea Monte Carlo", "en": "≈ 0 within the Monte Carlo error"}  # i18n: date
NOT_DRIFT = {"ro": "nu din derivă", "en": "not from drift"}  # i18n: date
FAILS = {"ro": "martorul pică", "en": "the control fails"}  # i18n: date
CONTROL = {"ro": "Martor GBM", "en": "GBM control"}  # i18n: date


def stats(gross: float, se: float) -> SimpleNamespace:
    return SimpleNamespace(mean_gross=gross, gross_se=se, prob_closeout=0.94, mean_bars_held=3.0)


def control_line(monkeypatch: pytest.MonkeyPatch, lang: str, gross: float, se: float, drift: str = "zero",
                 at_open: bool = False) -> str:
    w = SimpleNamespace(prob_exit_target=0.02, prob_exit_stop=0.0, ev_eur=-150.0, ev_se=13.0, prob_closeout=0.98)
    monkeypatch.setattr(bootstrap_checks, "auto_block_length", lambda prices, sim: 2)
    monkeypatch.setattr(bootstrap_checks, "_bootstrap_run", lambda *a, **k: SimpleNamespace(models={}))
    monkeypatch.setattr(bootstrap_checks, "summarize_execution",
                        lambda models, plan, steps: SimpleNamespace(stats={"bootstrap": {"1y": w}}))
    monkeypatch.setattr(bootstrap_checks, "closed_at_open", lambda *a: at_open)
    cfg = SimpleNamespace(horizon_steps=lambda: {"1y": 252}, drift_mode=drift, levels_mode="intraday",
                          bootstrap_excursion="sampled")
    sim = SimpleNamespace(models={"gbm": None, "bootstrap": None}, config=cfg)
    execution = SimpleNamespace(stats={"gbm": {"1y": stats(gross, se)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})
    with i18n.using(lang):
        chk = bootstrap_checks.run_checks(None, sim, execution, None, None, "1y")
        return str(chk.lines[0])


def old_line(lang: str, gross: float, se: float, at_open: bool = False) -> str:
    """Textul de la m40-start (același șablon, aceiași parametri)."""
    key = "martor_gbm_at_open" if at_open else "martor_gbm_martingal"
    with i18n.using(lang):
        return str(i18n.t(f"bootstrap_checks.run_checks.{key}", horizon="1y", mean_gross=fmt_signed(gross), gse=se,
                          fmt_signed=fmt_signed(gross / se if se else 0, 1), mean_gross2=fmt_signed(-65.44), bse=13.74,
                          fmt_signed2=fmt_signed(-65.44 / 13.74, 1), cur="EUR"))


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("at_open", [False, True])
def test_inside_three_standard_errors_the_text_is_unchanged(monkeypatch: pytest.MonkeyPatch, lang: str,
                                                            at_open: bool) -> None:
    """|z| afișat ≤ 3,0 (și egalitatea; 3,04 se afișează 3,0) la derivă zero: textul de dinainte, bit cu bit."""
    for gross, se in ((-0.47, 1.86), (5.52 * 3, 5.52), (-5.52 * 3, 5.52), (5.52 * 3.04, 5.52), (0.0, 0.0), (0.0, 1.0)):
        line = control_line(monkeypatch, lang, gross, se, at_open=at_open)
        assert line == old_line(lang, gross, se, at_open), (gross, se, line)
        assert CLAIM[lang] in line


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_beyond_three_standard_errors_the_control_fails(monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    """Cazul F2 (SAP.DE CFD, levier 5, --closeout 1.0): +380,78 ± 19,40 EUR, z +19,6; și imediat peste prag (z afișat 3,1)."""
    for gross, se, z in ((380.78, 19.40, "+19,6" if lang == "ro" else "+19.6"),
                         (-5.52 * 3.06, 5.52, "-3,1" if lang == "ro" else "-3.1")):
        line = control_line(monkeypatch, lang, gross, se)
        assert CLAIM[lang] not in line and NOT_DRIFT[lang] not in line, line
        assert line.startswith(CONTROL[lang]) and FAILS[lang] in line and f"z {z}" in line, line


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_zero_error_with_a_gross_result_is_not_zero(monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    """SE 0 cu brut 5 EUR: înainte „z +0,0 — ≈ 0”."""
    line = control_line(monkeypatch, lang, 5.0, 0.0)
    assert CLAIM[lang] not in line and FAILS[lang] in line and "z +0" not in line, line


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("gross,se", [(23.65, 2.08), (0.3, 2.0)])
def test_away_from_zero_drift_there_is_no_martingale_claim(monkeypatch: pytest.MonkeyPatch, lang: str, gross: float,
                                                           se: float) -> None:
    """--drift historical: GBM nu e martingal; brutul +23,65 ± 2,08 (z +11,4) nu poate fi „≈ 0 … nu din derivă”."""
    line = control_line(monkeypatch, lang, gross, se, drift="historical")
    assert CLAIM[lang] not in line and NOT_DRIFT[lang] not in line and FAILS[lang] not in line, line
    assert line.startswith(CONTROL[lang]), line


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_bias_warning_does_not_blame_the_bootstrap_when_gbm_itself_fails(lang: str) -> None:
    rebound = {"ro": "bootstrap-ul are o înclinare", "en": "the bootstrap has a path-dependent bias"}[lang]  # i18n: date
    ex = SimpleNamespace(plan=None, stats={"gbm": {"1y": stats(380.78, 19.40)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})
    with i18n.using(lang):
        text = str(pipeline.bootstrap_bias_notice(ex, "1y", "zero", None))
        assert rebound not in text and "Open" not in text, text
        assert alerts.classify(text) == ("bootstrap_bias", alerts.MISLEADS), text
        ok = SimpleNamespace(plan=None, stats={"gbm": {"1y": stats(-0.47, 1.86)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})
        assert rebound in str(pipeline.bootstrap_bias_notice(ok, "1y", "zero", None))  # martorul trece: textul de dinainte


# ------------------------------------------------------------------------- din revizuirea E3
#: Textul de la m40-e2 (înghețat aici, nu citit din catalogul curent): martorul care trece rămâne bit cu bit.
FROZEN = {
    "ro": "Martor GBM (martingal, aceeași configurație, aceleași ieșiri și costuri): rezultatul brut mediu la 1y -0,47 ± 1,86"  # i18n: date
          " EUR (z -0,3) — ≈ 0 în eroarea Monte Carlo; bootstrap: -65,44 ± 13,74 EUR (z -4,8). Un brut bootstrap departe de 0"  # i18n: date
          " vine din dependența de traiectorie (revenirea după scăderi, păstrată în blocuri, e ratată de ieșirile la stop /"  # i18n: date
          " închidere forțată), nu din derivă.",  # i18n: date
    "en": "GBM control (martingale, same configuration, same exits and costs): mean gross result at 1y -0.47 ± 1.86 EUR (z"
          " -0.3) — ≈ 0 within the Monte Carlo error; bootstrap: -65.44 ± 13.74 EUR (z -4.8). A bootstrap gross result far"
          " from 0 comes from path dependence (the rebound after falls, kept within blocks, is missed by exits at the stop /"
          " forced close-out), not from drift."}


def line_with(monkeypatch: pytest.MonkeyPatch, lang: str, gross: float, se: float, drift: str, rf: float) -> str:
    w = SimpleNamespace(prob_exit_target=0.02, prob_exit_stop=0.0, ev_eur=-150.0, ev_se=13.0, prob_closeout=0.98)
    monkeypatch.setattr(bootstrap_checks, "auto_block_length", lambda prices, sim: 2)
    monkeypatch.setattr(bootstrap_checks, "_bootstrap_run", lambda *a, **k: SimpleNamespace(models={}))
    monkeypatch.setattr(bootstrap_checks, "summarize_execution",
                        lambda models, plan, steps: SimpleNamespace(stats={"bootstrap": {"1y": w}}))
    monkeypatch.setattr(bootstrap_checks, "closed_at_open", lambda *a: False)
    cfg = SimpleNamespace(horizon_steps=lambda: {"1y": 252}, drift_mode=drift, risk_free_rate=rf, levels_mode="intraday",
                          bootstrap_excursion="sampled")
    sim = SimpleNamespace(models={"gbm": None, "bootstrap": None}, config=cfg)
    execution = SimpleNamespace(stats={"gbm": {"1y": stats(gross, se)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})
    with i18n.using(lang):
        return str(bootstrap_checks.run_checks(None, sim, execution, None, None, "1y").lines[0])


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_passing_control_is_the_frozen_old_text(monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    assert control_line(monkeypatch, lang, -0.47, 1.86) == FROZEN[lang]
    assert line_with(monkeypatch, lang, -0.47, 1.86, "risk_free", 0.0) == FROZEN[lang]  # rata fără risc 0 = derivă zero


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_failing_control_names_no_false_frequency_and_no_chance_at_zero_error(monkeypatch: pytest.MonkeyPatch,
                                                                                   lang: str) -> None:
    line = control_line(monkeypatch, lang, 380.78, 19.40)
    assert "370" not in line, line
    flat = control_line(monkeypatch, lang, 5.0, 0.0)  # toate traiectoriile au același brut: nu poate fi întâmplarea
    assert ("întâmplare" if lang == "ro" else "chance") not in flat, flat  # i18n: date
    assert ("toate traiectoriile" if lang == "ro" else "all paths") in flat, flat  # i18n: date
    assert CLAIM[lang] in control_line(monkeypatch, lang, 1e-7, 0.0)  # zgomot de virgulă mobilă: zero


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_bias_warning_names_no_sure_cause(lang: str) -> None:
    ex = SimpleNamespace(plan=None, stats={"gbm": {"1y": stats(31.0, 10.0)}, "bootstrap": {"1y": stats(-300.0, 10.0)}})
    with i18n.using(lang):
        text = str(pipeline.bootstrap_bias_notice(ex, "1y", "zero", None))
    sure = {"ro": "cauza nu e bootstrap-ul", "en": "the cause is not the bootstrap"}[lang]  # i18n: date
    named = {"ro": "martorul GBM", "en": "GBM control"}[lang]  # i18n: date
    alone = {"ro": "nu se poate atribui doar bootstrap-ului", "en": "cannot be put down to the bootstrap alone"}[lang]  # i18n: date
    assert sure not in text and named not in text and alone in text, text


def test_the_bias_warning_at_a_zero_risk_free_rate() -> None:
    """--drift risk_free cu rata 0 e deriva zero: avertismentul înclinării nu mai e suprimat."""
    ex = SimpleNamespace(plan=None, stats={"gbm": {"1y": stats(-0.47, 1.86)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})
    sim = SimpleNamespace(config=SimpleNamespace(drift_mode="risk_free", risk_free_rate=0.0), models={})
    assert pipeline.bootstrap_bias_notice(ex, "1y", "risk_free", sim) is not None
    sim.config.risk_free_rate = 0.02
    assert pipeline.bootstrap_bias_notice(ex, "1y", "risk_free", sim) is None


def test_limitations_say_what_the_warning_does_when_the_control_fails() -> None:
    import repo_layout

    text = " ".join(repo_layout.public_doc("docs/LIMITATIONS.md").read_text(encoding="utf-8").split())
    assert "unless the GBM control itself fails" not in text
    assert "the difference is not put down to the bootstrap alone" in text


# ------------------------------------------------------------------------- verificarea reparațiilor E3
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_at_a_zero_risk_free_rate_the_warning_names_the_rate(lang: str) -> None:
    """„la derivă zero” lângă eticheta „rata fără risc”: avertismentul spune că rata e 0."""
    ex = SimpleNamespace(plan=None, stats={"gbm": {"1y": stats(-0.47, 1.86)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})
    sim = SimpleNamespace(config=SimpleNamespace(drift_mode="risk_free", risk_free_rate=0.0), models={})
    with i18n.using(lang):
        text = str(pipeline.bootstrap_bias_notice(ex, "1y", "risk_free", sim))
        zero = str(pipeline.bootstrap_bias_notice(ex, "1y", "zero", None))
    assert ("rata fără risc 0" if lang == "ro" else "risk-free rate 0") in text, text  # i18n: date
    assert ("rata fără risc" if lang == "ro" else "risk-free rate") not in zero, zero  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_at_zero_error_the_warning_does_not_invoke_chance_and_shows_the_gross(monkeypatch: pytest.MonkeyPatch,
                                                                               lang: str) -> None:
    ex = SimpleNamespace(plan=None, stats={"gbm": {"1y": stats(0.003, 0.0)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})
    with i18n.using(lang):
        text = str(pipeline.bootstrap_bias_notice(ex, "1y", "zero", None))
    assert ("întâmplare" if lang == "ro" else "chance") not in text and "(z —)" not in text, text  # i18n: date
    line = control_line(monkeypatch, lang, 0.003, 0.0)
    shown = "+0,003" if lang == "ro" else "+0.003"
    assert shown in line and shown in text, (line, text)  # brutul afișat nu e „+0,00” lângă „NU e ≈ 0”


def test_the_docstring_states_the_zero_error_rule() -> None:
    assert "brutul afișat e 0,00" not in (bootstrap_checks.gbm_control.__doc__ or "")  # i18n: date
