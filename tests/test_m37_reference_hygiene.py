"""M37 E1: rulările de referință nu citesc folderul de date al utilizatorului; cataloagele văd variantele publice."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pandas as pd
import pytest

import currency
import datahome
import i18n
from data_manager import DataManager, DataManagerConfig
from tools import snapshot_run

SYMBOL = "SYN.L"  # sufix londonez: fără altă informație, prețul e în pence


class _Seeded:
    name = "seeded"

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        rng = np.random.default_rng(3)
        idx = pd.bdate_range("2019-01-01", periods=900)
        close = 5000 * np.exp(np.cumsum(rng.normal(0, 0.012, len(idx))))
        return pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


def _leaves(obj: Any, path: str = "") -> Iterator[tuple[str, float]]:
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return
    if isinstance(obj, (int, float)):
        yield path, float(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _leaves(v, f"{path}[{i}]")


@pytest.fixture()
def cache(tmp_path: Path) -> Path:
    folder = tmp_path / "cache"
    DataManager(DataManagerConfig(cache_dir=folder), [_Seeded()]).load(SYMBOL)
    return folder


def _run(cache: Path, out: Path, **kw: Any) -> dict[str, Any]:
    last = float(DataManager(DataManagerConfig(cache_dir=cache), [_Seeded()]).load(SYMBOL).frame["Close"].iloc[-1])
    code = snapshot_run.run_one(cache, out, "SYN", [
        SYMBOL, "--target", f"{last * 1.12:.4f}", "--stop", f"{last * 0.94:.4f}", "--capital", "10000", "--paths", "200",
        "--horizons", "3m", "--no-replay", "--no-sensitivity", "--no-bootstrap-check", "--instrument", "cfd",
        "--spread-pct", "0.001", "--instrument-config", "{empty}", "--fx-rate", "1.15"], **kw)
    assert code == 0
    return json.loads((out / "SYN.json").read_text(encoding="utf-8"))


def _numbers(data: dict[str, Any]) -> dict[str, float]:
    return {p: v for p, v in _leaves({k: v for k, v in data.items() if k not in ("_args", "archive")})}


def _write_manual(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "symbols.toml").write_text(f'[quote_currency]\n"{SYMBOL}" = "GBP"\n', encoding="utf-8")


# --------------------------------------------------------------------------- #
# snapshot_run: folderul de date explicit
# --------------------------------------------------------------------------- #
def test_a_symbols_toml_in_the_default_folder_does_not_change_a_reference_run(cache: Path, tmp_path: Path) -> None:
    base = _run(cache, tmp_path / "a")
    _write_manual(datahome.data_dir())
    assert currency.manual_currency(SYMBOL) == "GBP"  # martorul: fișierul chiar schimbă o rulare obișnuită
    again = _run(cache, tmp_path / "b")
    assert base["currency"]["minor_unit"] is True and again["currency"]["minor_unit"] is True
    assert _numbers(base) == _numbers(again)


def test_the_same_with_the_folder_relative_to_the_current_directory(cache: Path, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    base = _run(cache, tmp_path / "a")
    monkeypatch.delenv("QUANT_RISK_DATA_DIR", raising=False)
    monkeypatch.delenv("QUANT_RISK_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    _write_manual(tmp_path / "data")
    assert currency.manual_currency(SYMBOL) == "GBP"
    again = _run(cache, tmp_path / "b")
    assert _numbers(base) == _numbers(again)


def test_an_explicit_data_folder_is_used(cache: Path, tmp_path: Path) -> None:
    base = _run(cache, tmp_path / "a")
    _write_manual(tmp_path / "ales")
    chosen = _run(cache, tmp_path / "b", data_dir=tmp_path / "ales")
    assert base["currency"]["minor_unit"] is True and chosen["currency"]["minor_unit"] is False
    assert _numbers(base) != _numbers(chosen)


def test_the_environment_is_restored_also_after_a_failed_run(cache: Path, tmp_path: Path) -> None:
    before = os.environ.get("QUANT_RISK_DATA_DIR")
    _run(cache, tmp_path / "a")
    assert os.environ.get("QUANT_RISK_DATA_DIR") == before
    code = snapshot_run.run_one(cache, tmp_path / "bad", "BAD", ["NUEXISTA.XX", "--no-replay"])
    assert code != 0 and os.environ.get("QUANT_RISK_DATA_DIR") == before


def test_standard_runs_pass_the_data_folder_to_the_child_process(tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    class _Done:
        stdout = stderr = ""
        returncode = 0

    def fake_run(cmd: list[str], **_: Any) -> _Done:
        seen.append(list(cmd))
        return _Done()

    monkeypatch.setattr(snapshot_run.subprocess, "run", fake_run)
    snapshot_run.run_standard(tmp_path, tmp_path / "out", ["SAP.DE"], 1, data_dir=tmp_path / "gol")
    assert seen and "--data-dir" in seen[0]
    assert Path(seen[0][seen[0].index("--data-dir") + 1]) == (tmp_path / "gol").resolve()


# --------------------------------------------------------------------------- #
# i18n: variantele __public în all_templates și în rezerva pentru o cheie lipsă
# --------------------------------------------------------------------------- #
@pytest.fixture()
def catalogs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Catalog inventat: ``x.k`` are variantă; ``y`` are variantă în ambele limbi; ``z`` nu are variantă."""
    ro = {"x.k": "pilot x ro", "x.k__public": "public x ro", "y": "pilot y ro", "y__public": "public y ro",
          "z": "z ro"}
    en = {"y": "pilot y en", "y__public": "public y en", "z": "z en"}  # x.k lipsește în engleză
    monkeypatch.setattr(i18n, "_catalogs", {"ro": ro, "en": en})
    monkeypatch.setattr(i18n, "_missing_logged", set())


def test_all_templates_sees_the_public_variant_of_the_current_edition(catalogs: None,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_edition", "public")
    got = i18n.all_templates("y")
    assert "public y ro" in got and "public y en" in got
    assert i18n.template("y", "ro") in got  # exact textul afișat acum
    monkeypatch.setattr(i18n, "_edition", "pilot")
    assert i18n.all_templates("z") == ("z ro", "z en")  # fără variantă: exact ca înainte


def test_all_templates_recognises_the_text_written_by_the_other_edition(catalogs: None,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_edition", "pilot")
    assert {"pilot y ro", "public y ro", "pilot y en", "public y en"} <= set(i18n.all_templates("y"))


def test_a_key_missing_in_one_language_falls_back_to_the_public_variant(catalogs: None,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_edition", "public")
    assert i18n.template("x.k", "en") == "public x ro"
    monkeypatch.setattr(i18n, "_edition", "pilot")
    assert i18n.template("x.k", "en") == "pilot x ro"
    assert i18n.template("nu.exista") == "nu.exista"


def test_a_key_missing_in_one_language_is_not_offered_as_a_template(catalogs: None,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_edition", "pilot")
    assert "x.k" not in i18n.all_templates("x.k")  # cheia literală nu e un șablon


def test_no_key_has_an_app_variant_that_hides_the_public_one() -> None:
    """``surface_text`` alege întâi ``<cheie>_app``: o cheie cu ``_app`` și ``__public`` are și ``_app__public``."""
    for lang in i18n.LANGS:
        cat = i18n.catalog(lang)
        for key in cat:
            if key.endswith("_app") and key[: -len("_app")] + i18n.EDITION_SUFFIX in cat:
                assert key + i18n.EDITION_SUFFIX in cat, key


# --------------------------------------------------------------------------- #
# M46 (E3): ediția publică nu se numește „pilot” în asistentul de broker
# --------------------------------------------------------------------------- #
def test_m46_the_public_edition_has_no_pilot_label_for_a_received_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """„Am primit un profil de la altcineva (pilot)”: în ediția publică fără „(pilot)”, în ambele limbi; ediția
    pilotului rămâne cum era."""
    key = "app.wizard_broker.am_primit_un"
    monkeypatch.setattr(i18n, "_edition", "public")
    for lang in i18n.LANGS:
        shown = i18n.template(key, lang)
        assert "pilot" not in shown.lower(), (lang, shown)
        assert shown.strip() and shown == i18n.catalog(lang).get(key + i18n.EDITION_SUFFIX), (lang, shown)
    monkeypatch.setattr(i18n, "_edition", "pilot")
    assert [i18n.template(key, lang).endswith("(pilot)") for lang in i18n.LANGS] == [True] * len(i18n.LANGS)
