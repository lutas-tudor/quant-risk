"""Misiunea 17 — interfața: Setări „Avansat” (A13-46), demo-ul vizibil (A13-24), notele de calitate a datelor în
„Comparare” / scanare (A13-09 / A13-10), arhiva rulărilor (A13-49). În română și în engleză unde e text.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import i18n
import run_archive
from i18n import t

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# Notele de calitate a datelor în coloana „Note” (scanare și „Comparare”)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("symbol, key", [("SPLIT.DE", "data_quality.jump"), ("GAP.DE", "data_quality.gap"),
                                         ("WKND.DE", "data_quality.weekend_rows"), ("OLD.DE", "data_quality.expired")])
def test_a13_09_10_data_warnings_reach_the_scan_notes(symbol: str, key: str, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: analiza individuală avertiza (misiunea 15), dar „Comparare” / scanarea arătau rândul fără nicio notă."""
    import scan
    from test_m15_data import make_csvs, manager_for

    monkeypatch.setenv("QUANT_RISK_TODAY", "2026-10-31")
    monkeypatch.delenv("QUANT_RISK_DATA_AGE")  # vârsta prețurilor pornită (conftest o oprește)
    make_csvs(tmp_path / "csv")
    items, _ = scan.prepare_symbols([symbol])
    with i18n.using("ro"):
        row = scan.analyze_scan_item(items[0], manager_for(tmp_path / "csv", tmp_path),
                                     scan.ScanSettings(n_paths=200, models=("gbm",)))
    assert isinstance(row, scan.ScanRow), row
    first = i18n.template(key, "ro").split("{")[0]
    assert any(n.startswith(first) for n in row.notes), row.notes


def test_a13_09_clean_series_adds_no_scan_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scan
    from test_m15_data import make_csvs, manager_for

    monkeypatch.setenv("QUANT_RISK_TODAY", "2026-10-31")
    monkeypatch.delenv("QUANT_RISK_DATA_AGE")
    make_csvs(tmp_path / "csv")
    items, _ = scan.prepare_symbols(["BASE.DE"])
    row = scan.analyze_scan_item(items[0], manager_for(tmp_path / "csv", tmp_path),
                                 scan.ScanSettings(n_paths=200, models=("gbm",)))
    assert not [n for n in row.notes if n.startswith(("Date", "Data"))]


# --------------------------------------------------------------------------- #
# A13-49 — arhiva rulărilor: limita, mesajul, ștergerea doar cu confirmare
# --------------------------------------------------------------------------- #
def _fake_runs(base: Path, n: int) -> list[Path]:
    base.mkdir(parents=True, exist_ok=True)
    dirs = []
    for i in range(n):
        d = base / f"20261101_{100000 + i:06d}_SAP.DE_abcdef{i:02d}"
        d.mkdir()
        (d / "report.html").write_text("x" * 1000, encoding="utf-8")
        dirs.append(d)
    (base / run_archive.INDEX_NAME).write_text(
        ",".join(run_archive.INDEX_COLUMNS) + "\n" + "".join(f"{d.name[:15]},SAP.DE,h,{d.name}" + "," * 11 + "\n"
                                                           for d in dirs), encoding="utf-8")
    return dirs


def test_a13_49_default_keeps_200_and_nothing_is_deleted_without_confirmation(tmp_path: Path,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(run_archive.KEEP_ENV, raising=False)
    assert run_archive.keep_limit() == run_archive.DEFAULT_KEEP == 200
    dirs = _fake_runs(tmp_path / "runs", 5)
    assert run_archive.over_limit_message(tmp_path / "runs") is None
    victims = run_archive.prune_runs(tmp_path / "runs", keep=3)
    assert victims == dirs[:2] and all(d.is_dir() for d in dirs)  # fără confirmare: doar lista
    gone = run_archive.prune_runs(tmp_path / "runs", keep=3, confirm=True)
    assert gone == dirs[:2] and not any(d.exists() for d in gone) and all(d.is_dir() for d in dirs[2:])
    assert [r["dir"] for r in run_archive.read_index(tmp_path / "runs")] == [d.name for d in dirs[2:]]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_49_over_the_limit_says_so_with_the_way_out(lang: str, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_runs(tmp_path / "runs", 4)
    monkeypatch.setenv(run_archive.KEEP_ENV, "2")
    with i18n.using(lang):
        msg = run_archive.over_limit_message(tmp_path / "runs")
        assert msg is not None and "prune_runs.py --apply" in msg
        with i18n.using_surface("app"):
            assert str(t("hint.runs_prune.app")) in run_archive.over_limit_message(tmp_path / "runs")


def test_a13_49_cli_tool_shows_then_applies(tmp_path: Path) -> None:
    import subprocess
    import sys

    dirs = _fake_runs(tmp_path / "runs", 4)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    cmd = [sys.executable, str(ROOT / "tools" / "prune_runs.py"), "--runs-dir", str(tmp_path / "runs"), "--keep", "1",
           "--lang", "ro"]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    assert out.returncode == 0 and "Ar fi șterse 3 rulări" in out.stdout and all(d.is_dir() for d in dirs)
    out = subprocess.run(cmd + ["--apply"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    assert out.returncode == 0 and "Șterse: 3 rulări." in out.stdout and [d.exists() for d in dirs] == [0, 0, 0, 1]


# --------------------------------------------------------------------------- #
# Interfața (AppTest)
# --------------------------------------------------------------------------- #
streamlit = pytest.importorskip("streamlit")

import test_streamlit_app  # noqa: E402
from test_streamlit_app import click, run_app  # noqa: E402
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

env = test_streamlit_app.env  # fixtura (directoarele aplicației în tmp_path, date sintetice)
ADVANCED_KEYS = ("p_paths", "p_models", "p_drift", "p_cal", "p_rf", "p_conf", "p_seed", "p_replay_step",
                 "p_levels_mode", "p_sensitivity", "p_moderate")


def _expander_keys(node: object) -> set[str]:
    keys = set()
    for child in getattr(node, "children", {}).values():
        key = getattr(child, "key", None)
        if key:
            keys.add(key)
        keys |= _expander_keys(child)
    return keys


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_46_expert_settings_are_in_a_closed_advanced_section(env: dict[str, Path],
                                                                 monkeypatch: pytest.MonkeyPatch, lang: str) -> None:
    """Defectul: derivă („historical”), sămânță, CVaR, calibrare, traiectorii în aceeași listă cu capitalul și limba."""
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    at = run_app()
    with i18n.using(lang):
        title, warning = str(t("app.page_settings.advanced")), str(t("app.page_settings.advanced_warning"))
    advanced = [e for e in at.expander if e.label == title]
    assert len(advanced) == 1 and not advanced[0].proto.expanded
    inside = _expander_keys(advanced[0])
    assert set(ADVANCED_KEYS) <= inside
    assert not {"p_capital", "p_risk", "p_horizons", "p_focus"} & inside  # setările de bază rămân la vedere
    assert warning in [w.value for w in advanced[0].warning]
    assert "historical" in warning


def test_a13_46_saving_still_reads_the_advanced_fields(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    import services
    from store import Store

    at = run_app()
    set_num(at, "p_seed", 7)
    click(at, str(t("app.page_settings.salveaza_parametrii")))
    assert services.load_params(Store(env["data"] / "watchlist.sqlite"))[0].seed == 7


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_41_multiselect_placeholder_is_translated(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                      lang: str) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    at = run_app()
    with i18n.using(lang):
        expected = str(t("app.common.choose_options"))
    placeholders = {m.proto.placeholder for m in at.multiselect}
    assert placeholders == {expected}


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_49_archive_section_deletes_only_after_the_tick(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch,
                                                            lang: str) -> None:
    import services
    from store import Store

    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    runs = Path(os.environ[run_archive.ENV_VAR])
    dirs = _fake_runs(runs, 5)
    services.save_runs_keep(Store(env["data"] / "watchlist.sqlite"), 3)
    at = run_app()
    with i18n.using(lang):
        delete = str(t("app.archive.delete", n=2))
        with i18n.using_surface("app"):
            note = str(run_archive.over_limit_message(None, 3))
    assert note in [i.value for i in at.info]  # anunțul de sus, cu drumul spre Setări
    button = next(b for b in at.button if b.key == "archive_delete")
    assert button.label == delete and button.disabled
    assert all(d.is_dir() for d in dirs)
    next(c for c in at.checkbox if c.key.startswith("archive_confirm_")).check()
    at.run()
    next(b for b in at.button if b.key == "archive_delete").click()
    at.run()
    assert [d.exists() for d in dirs] == [False, False, True, True, True]
