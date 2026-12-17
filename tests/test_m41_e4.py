"""Misiunea 41 (E4): rămășițele rundei A2 — texte, documente și două note de date (fără cifre schimbate).

C1 CHANGELOG: poziția propoziției închiderii forțate în „Pe scurt” (după frecvența țintei a prețului, nu „imediat după
niveluri”). C2 ``docs/TEHNIC.md``: comenzile `python …` sunt pentru clona git; în pachet `.\run_python.bat`. C3 tabelul EV la
un CFD cu închiderea forțată înaintea stopului: P(expirare) e a prețului → „—” și fără „P(expirare fără niciun nivel)”.
C5 numele fișierului CSV o singură dată. C6 „pragul nu poate fi atins”. N1 un CSV dat peste un cache proaspăt de la altă sursă
nu e citit — acum o notă (datele folosite neschimbate). N2 nota „sursa s-a schimbat” doar în rularea care a reconstruit seria.
Bootstrap la acțiuni: „ratată de ieșirea la stop” (fără „închiderea forțată”, care nu există la acțiuni).
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import alerts
import repo_layout
import data_manager as D
import i18n
import pipeline
from expectancy import Expectancy, HorizonEV, expectancy_lines, expectancy_table
from i18n import t
from test_m38_csv_source import Clock, Csv, Net
from test_m39_csv_deleted import mixed
from test_m40_csv_source import csv_text, folder
from test_m40_gbm_control import stats

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------------- C1
#: Verificarea finală: în exportul public `CHANGELOG.md` e cel public, iar cele două ale pilotului nu există.
PILOT_ONLY = pytest.mark.skipif(repo_layout.PUBLIC_LAYOUT, reason="CHANGELOG-urile pilotului nu sunt în exportul public")


@pytest.mark.parametrize("path, new, old", [
    pytest.param("CHANGELOG.md", "vine imediat după frecvența țintei", "forțate vine imediat după niveluri", marks=PILOT_ONLY),
    pytest.param("CHANGELOG.en.md", "comes right after the target frequency", "sentence comes right after the levels",
                 marks=PILOT_ONLY),
    ("public", "right after the price's target frequency", "says so right after the levels")])
def test_c1_the_changelog_says_where_the_close_out_sentence_really_is(path: str, new: str, old: str) -> None:
    file = repo_layout.public_doc("CHANGELOG.md") if path == "public" else ROOT / path
    text = " ".join(file.read_text(encoding="utf-8").split())
    assert new in text and old not in text


# ------------------------------------------------------------------------- C2
def test_c2_tehnic_says_the_package_uses_run_python_before_the_first_command() -> None:
    text = (ROOT / "docs" / "TEHNIC.md").read_text(encoding="utf-8")
    run = text.index("## Rulare")
    first = re.search(r"^python ", text[run:], flags=re.M)
    assert first is not None
    assert "run_python.bat" in text[run:run + first.start()]


# ------------------------------------------------------------------------- C3
def _exp(closeout_first: str | None) -> Expectancy:
    h = HorizonEV("1y", 0.30, 0.10, 10.0, 0.001, None, prob_expiry=0.082, closeout_first=closeout_first,
                  prob_closeout=0.9 if closeout_first else 0.0)
    return Expectancy(None, [h], 10_000.0, None)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_c3_with_the_close_out_first_the_price_expiry_is_not_shown_as_the_positions(lang: str) -> None:
    with i18n.using(lang):
        suffix = str(t("expectancy.expectancy_lines.p_expirare_fara", prob_expiry="8,2%")).split("8")[0]
        text = " ".join(str(x) for x in expectancy_lines(_exp("often"), "1y"))
        head, rows = expectancy_table(_exp("often"))
        col = head.index(str(t("expectancy.expectancy_table.p_expirare")))
        assert suffix not in text and rows[0][col] == "—"
        assert str(t("expectancy.close_out_word")) in text  # ieșirile poziției includ închiderea forțată
        # martorul: fără închiderea forțată înaintea stopului, textul și cifra de dinainte
        witness = " ".join(str(x) for x in expectancy_lines(_exp(None), "1y"))
        head2, rows2 = expectancy_table(_exp(None))
        assert suffix in witness and rows2[0][col] != "—"


# ------------------------------------------------------------------------- C5
def test_c5_the_file_name_is_said_once(tmp_path: Path) -> None:
    bad = folder(tmp_path, b"\xff\xfe\x00garbage\x00\x00")
    dm = D.DataManager(D.DataManagerConfig(cache_dir=tmp_path / "c"), [Csv(bad), Net()], Clock())
    with pytest.raises(D.LocalFileError) as exc:
        dm.load("TST.DE")
    assert str(exc.value).count("TST.DE.csv") == 1, str(exc.value)


# ------------------------------------------------------------------------- C6
def test_c6_the_level_cannot_be_reached_agrees_with_any_subject() -> None:
    with i18n.using("ro"):
        assert str(t("instrument.at.nu_poate_fi")).startswith("pragul nu poate fi atins")
    with i18n.using("en"):
        assert str(t("instrument.at.nu_poate_fi")).startswith("the level cannot be reached")


# ------------------------------------------------------------------------- N1
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_n1_a_csv_given_over_fresh_prices_of_another_source_is_named(tmp_path: Path, lang: str) -> None:
    clock = Clock()
    cache = tmp_path / "c"
    D.DataManager(D.DataManagerConfig(cache_dir=cache), [Net()], clock).load("TST.DE")  # prețurile „Yahoo”, proaspete
    csv = Csv(folder(tmp_path, csv_text().encode()))
    dm = D.DataManager(D.DataManagerConfig(cache_dir=cache), [csv, Net()], clock)
    with i18n.using(lang):
        got = dm.load("TST.DE")
        note = str(got.unread_note)
        assert "TST.DE.csv" in note and "--refresh" in note, note
        assert alerts.classify(note)[0] == "data_unread"
        assert note in [str(n) for n in D.load_notes(got)]
    assert csv.reads == 0 and got.source == "cache"  # datele folosite: neschimbate


def test_n1_no_note_without_a_csv_or_with_a_csv_cache(tmp_path: Path) -> None:
    clock = Clock()
    cache = tmp_path / "c"
    D.DataManager(D.DataManagerConfig(cache_dir=cache), [Net()], clock).load("TST.DE")
    assert D.DataManager(D.DataManagerConfig(cache_dir=cache), [Net()], clock).load("TST.DE").unread_note is None
    other = tmp_path / "o"
    f = folder(tmp_path, csv_text().encode())
    D.DataManager(D.DataManagerConfig(cache_dir=other), [Csv(f), Net()], clock).load("TST.DE")
    assert D.DataManager(D.DataManagerConfig(cache_dir=other), [Csv(f), Net()], clock).load("TST.DE").unread_note is None


# ------------------------------------------------------------------------- N2
def test_n2_the_source_change_is_told_only_by_the_run_that_rebuilt(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    case.path.unlink()
    assert case.dm.load("TST.DE").source_note  # rularea care a reconstruit: spus (și la a doua încărcare)
    assert case.dm.load("TST.DE").source_note
    later = D.DataManager(D.DataManagerConfig(cache_dir=case.dm.config.cache_dir), [case.csv, case.net], case.clock)
    assert later.load("TST.DE").source_note is None  # o rulare nouă doar citește prețurile salvate
    case.clock.now += dt.timedelta(minutes=1)
    assert D.DataManager(D.DataManagerConfig(cache_dir=case.dm.config.cache_dir), [case.csv, case.net],
                         case.clock).load("TST.DE").warning is None


# ------------------------------------------------------------------------- bootstrap la acțiuni
def _ex(is_cfd: bool, stop: float | None = 0.9) -> SimpleNamespace:
    plan = SimpleNamespace(instrument=SimpleNamespace(is_cfd=is_cfd), stop_ratio=stop)
    return SimpleNamespace(plan=plan, stats={"gbm": {"1y": stats(-0.47, 1.86)}, "bootstrap": {"1y": stats(-65.44, 13.74)}})


@pytest.mark.parametrize("lang, cfd_word", [("ro", "închiderea forțată"), ("en", "forced close-out")])
def test_bootstrap_bias_for_shares_does_not_mention_the_forced_close_out(lang: str, cfd_word: str) -> None:
    with i18n.using(lang):
        shares = str(pipeline.bootstrap_bias_notice(_ex(False), "1y", "zero", None))
        cfd = str(pipeline.bootstrap_bias_notice(_ex(True), "1y", "zero", None))
        no_stop = str(pipeline.bootstrap_bias_notice(_ex(False, None), "1y", "zero", None))
        assert alerts.classify(shares)[0] == alerts.classify(cfd)[0] == "bootstrap_bias"  # potrivirea e pe limba curentă
    assert cfd_word in cfd and cfd_word not in shares and cfd_word not in no_stop
    assert "stop" in shares and "stop" not in no_stop.split("(")[1].split(")")[0]


# ------------------------------------------------------------------------- revizuirea E4
def test_review_the_cli_hint_names_the_tools_that_have_refresh() -> None:
    """main.py arată și el nota (graficul, --headless), dar nu are --refresh: indicația spune unde există."""
    with i18n.using("ro"):
        assert "analyze.py" in str(t("hint.csv_unread.cli")) and "scan.py" in str(t("hint.csv_unread.cli"))
    with i18n.using("en"):
        assert "analyze.py" in str(t("hint.csv_unread.cli")) and "scan.py" in str(t("hint.csv_unread.cli"))


def test_review_another_run_refreshing_soon_after_does_not_repeat_the_note(tmp_path: Path) -> None:
    case = mixed(tmp_path)
    case.path.unlink()
    assert case.dm.load("TST.DE").source_note  # rularea care a reconstruit
    other = D.DataManager(D.DataManagerConfig(cache_dir=case.dm.config.cache_dir), [case.csv, case.net], case.clock)
    assert other.load("TST.DE", force_refresh=True).source_note is None  # sursa n-a schimbat-o descărcarea ei
    assert case.dm.load("TST.DE", force_refresh=True).source_note  # a doua descărcare a aceleiași rulări: tot spus


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_review_no_stop_shares_bias_text_does_not_blame_an_exit_for_missing_rebounds(lang: str) -> None:
    with i18n.using(lang):
        no_stop = str(pipeline.bootstrap_bias_notice(_ex(False, None), "1y", "zero", None))
        missed = str(t("expectancy.close_out_word"))
    assert ("ratată" if lang == "ro" else "missed") not in no_stop and missed not in no_stop  # i18n: date


@PILOT_ONLY
def test_review_the_changelog_says_the_price_only_once() -> None:
    text = " ".join((ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split())
    assert text.count("a prețului”") == 1
    en = " ".join((ROOT / "CHANGELOG.en.md").read_text(encoding="utf-8").split())
    assert en.count("called the price's") == 1
