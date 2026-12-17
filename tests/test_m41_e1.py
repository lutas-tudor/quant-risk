"""Misiunea 41 (E1): F5 („rulajul din luna aceasta”), F6 (capitalul neobișnuit de mare) și nota capitalului.

F6: un capital de 1e12 (o greșeală de tastare: zerouri în plus) se salva și se folosea fără niciun semnal. Acum: un
avertisment NEBLOCANT peste :data:`input_checks.CAPITAL_WARN_ABOVE` (10.000.000 în moneda contului), definit într-un
singur loc (``input_checks.capital_warning``), arătat în Setări lângă mesajul de succes, în nota „Capital: …” din
„Analiză” / „Listă”, în linia de comandă și ca avertisment numerotat („înșală”) în raport. Zero, negativ și nefinit rămân
erori (``check_capital``), neschimbate. Câmpurile numerice în afara limitelor (F4) sunt în misiunea 42.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

import analyze
import i18n
import input_checks
import services
from alerts import MISLEADS, classify
from i18n import t

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# F5 — „din luna aceasta”
# --------------------------------------------------------------------------- #
def test_f5_no_romanian_text_says_de_luna_aceasta() -> None:
    ro = json.loads((ROOT / "locales" / "ro.json").read_text(encoding="utf-8"))
    assert [k for k, v in ro.items() if "de luna aceasta" in v.lower()] == []
    with i18n.using("ro"):
        assert str(t("app.turnover.amount_field", cur="EUR")).startswith("Rulajul din luna aceasta")
        assert "din luna aceasta" in str(t("wizard.problems.rulajul_de_luna"))


# --------------------------------------------------------------------------- #
# Nota capitalului: unde se schimbă și ce înseamnă gol
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang, words", [("ro", ("„Setări”", "„Analiză”", "„Capital”")),
                                         ("en", ("“Settings”", "“Analysis”", "“Capital”"))])
@pytest.mark.parametrize("capital", [None, 25_000.0])
def test_capital_note_names_tab_section_and_field(lang: str, words: tuple[str, ...], capital: float | None) -> None:
    params = replace(services.AnalysisParams(), capital=capital)
    with i18n.using(lang):
        line = str(services.capital_line(params))
        example = str(t("services.capital_line.example_word"))
    for w in words:
        assert w in line, (w, line)
    assert example in line  # gol = contul exemplu, spus și când capitalul e completat
    # revizuirea E1: „Analiză” e și secțiunea, și fila — fila spusă explicit; fără „in in” în engleză
    assert ("filele „Analiză” și „Listă”" if lang == "ro" else "the “Analysis” and “List” tabs") in line
    assert " in in " not in line


# --------------------------------------------------------------------------- #
# F6 — capitalul foarte mare
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("capital, warned", [(None, False), (10_000.0, False), (10_000_000.0, False),
                                             (10_000_000.01, True), (1e12, True)])
def test_f6_threshold_is_strict_and_in_one_place(capital: float | None, warned: bool) -> None:
    assert input_checks.CAPITAL_WARN_ABOVE == 10_000_000.0
    assert (input_checks.capital_warning(capital) is not None) is warned
    assert input_checks.check_capital(capital) == []  # nu e o eroare


@pytest.mark.parametrize("capital", [0.0, -100.0, float("nan"), float("inf")])
def test_f6_non_positive_and_non_finite_stay_errors_without_the_warning(capital: float) -> None:
    assert input_checks.check_capital(capital) != []
    assert input_checks.capital_warning(capital) is None


@pytest.mark.parametrize("lang, shown", [("ro", "1.000.000.000.000"), ("en", "1,000,000,000,000")])
def test_f6_warning_shows_the_amount_and_is_classified_misleading(lang: str, shown: str) -> None:
    with i18n.using(lang):
        text = input_checks.capital_warning(1e12)
        assert shown in str(text)
        assert classify(str(text)) == ("capital_large", MISLEADS)
        line = str(services.capital_line(replace(services.AnalysisParams(), capital=1e12)))
        short = str(t("validation.capital_warning_short"))
    # revizuirea E1: în nota capitalului doar forma scurtă (fraza lungă e deja avertismentul numerotat al paginii)
    assert short in line and str(text) not in line and len(short) < 50


@pytest.mark.parametrize("lang, shown", [("ro", "10.000.000,01"), ("en", "10,000,000.01")])
def test_f6_just_above_the_limit_is_not_shown_equal_to_it(lang: str, shown: str) -> None:
    with i18n.using(lang):
        assert shown in str(input_checks.capital_warning(10_000_000.01))


def _cli(tmp: Path, *extra: str) -> list[str]:
    return ["DEMO.DE", "--csv-dir", str(ROOT / "samples"), "--cache-dir", str(tmp / "cache"), "--out-dir",
            str(tmp / "out"), "--no-journal", "--no-clipboard", "--fast", "--no-replay", "--no-sensitivity",
            "--instrument", "shares", "--spread-pct", "0.001", "--target-pct", "0.1", "--stop-pct", "0.05", *extra]


def test_f6_command_line_and_report_carry_the_warning(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert analyze.main(_cli(tmp_path, "--capital", "1000000000000")) == 0
    out = capsys.readouterr()
    expected = str(input_checks.capital_warning(1e12))
    assert expected in out.out + out.err
    html = next((tmp_path / "out").glob("*.html")).read_text(encoding="utf-8")
    assert expected in html


def test_f6_normal_capital_has_no_warning(tmp_path: Path) -> None:
    result = analyze.run(analyze.build_parser().parse_args(_cli(tmp_path, "--capital", "25000")))
    assert result.alerts.get("capital_large") is None
    result = analyze.run(analyze.build_parser().parse_args(_cli(tmp_path, "--capital", "1e12")))
    alert = result.alerts.get("capital_large")
    assert alert is not None and alert.severity == MISLEADS


# --------------------------------------------------------------------------- #
# Aplicația: Setări (succes + avertisment), nota din „Listă”
# --------------------------------------------------------------------------- #
streamlit = pytest.importorskip("streamlit")
import test_streamlit_app  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, click, run_app  # noqa: E402
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env


@pytest.mark.parametrize("lang", ["ro", "en"])
@pytest.mark.parametrize("capital, warned", [(1e12, True), (25_000.0, False)])
def test_f6_settings_save_succeeds_and_warns(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch, lang: str,
                                             capital: float, warned: bool) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, FAST)
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    services.add_item(store, "SAP.DE", "shares", None, p * 1.1, p * 0.9, "", "now")  # nota apare lângă un element
    at = run_app()
    with i18n.using(lang):
        set_num(at, "p_capital", capital)
        click(at, t("app.page_settings.salveaza_parametrii"))
        success = str(t("app.page_settings.parametrii_au_fost"))
        warning = str(input_checks.capital_warning(1e12))
        short = str(t("validation.capital_warning_short"))
    assert services.load_params(store)[0].capital == capital
    assert any(success in s.value for s in at.success)
    assert any(warning in w.value for w in at.warning) is warned
    assert any(short in c.value for c in at.caption) is warned  # nota „Capital: …” din „Listă” / „Analiză”
