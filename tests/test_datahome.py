"""Folderul de date separat de cod (misiunea 7.4, etapa 2): căile, schema, migrările, datele versiunii anterioare."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import datahome
from datahome import HOME_ENV, LAYOUT, SCHEMA_FILE, SCHEMA_VERSION


def test_without_the_home_variable_nothing_changes() -> None:
    env: dict[str, str] = {}
    assert datahome.apply_env(env) is None
    assert env == {}


def test_the_home_variable_points_every_old_variable_into_the_data_folder(tmp_path: Path) -> None:
    env = {HOME_ENV: str(tmp_path / "date")}
    base = datahome.apply_env(env)
    assert base == (tmp_path / "date").resolve()
    for var, rel in LAYOUT.items():
        assert Path(env[var]) == (base if rel == "." else base / rel), var
    for sub in datahome.SUBDIRS:
        assert (base / sub).is_dir()
    assert json.loads((base / SCHEMA_FILE).read_text(encoding="utf-8"))["schema"] == SCHEMA_VERSION


def test_an_explicit_variable_keeps_priority_over_the_data_folder(tmp_path: Path) -> None:
    env = {HOME_ENV: str(tmp_path / "date"), "QUANT_RISK_RUNS_DIR": str(tmp_path / "alt")}
    datahome.apply_env(env)
    assert env["QUANT_RISK_RUNS_DIR"] == str(tmp_path / "alt")


def test_the_app_paths_follow_the_data_folder(tmp_path: Path) -> None:
    from services import AppPaths

    env = {HOME_ENV: str(tmp_path / "date")}
    base = datahome.apply_env(env)
    paths = AppPaths.resolve([], env)
    assert paths.data_dir == base and paths.watchlist_db == base / "watchlist.sqlite"
    assert paths.brokers_dir == base / "brokers" and paths.reports_dir == base / "reports"
    assert paths.instrument_toml == base / "instrument.toml"


def test_migrations_run_in_order_and_record_the_schema(tmp_path: Path) -> None:
    datahome.ensure(tmp_path)
    calls = []
    steps = {1: lambda p: calls.append(1), 2: lambda p: calls.append(2)}
    assert datahome.migrate(tmp_path, steps, target=3) == [2, 3]
    assert calls == [1, 2] and datahome.read_schema(tmp_path) == 3
    assert datahome.migrate(tmp_path, steps, target=3) == []  # a doua oară: nimic


def test_data_from_a_newer_program_is_refused_with_a_clear_message(tmp_path: Path) -> None:
    datahome.write_schema(tmp_path, SCHEMA_VERSION + 1)
    with pytest.raises(datahome.DataHomeError, match="versiune mai nouă"):
        datahome.ensure(tmp_path)


def test_the_migration_registry_is_an_empty_skeleton_for_schema_one() -> None:
    assert SCHEMA_VERSION == 1 and datahome.MIGRATIONS == {}


def test_copy_needs_confirmation(tmp_path: Path) -> None:
    prev = datahome.PreviousData(tmp_path, tmp_path, "vechi", "0.9.1", ("lista",))
    with pytest.raises(ValueError, match="confirmarea"):
        datahome.copy_previous(prev, tmp_path / "nou", confirmed=False)


def test_unrelated_folders_are_not_scanned(tmp_path: Path) -> None:
    other = tmp_path / "altceva"
    (other / "data").mkdir(parents=True)
    (other / "app.py").write_text("", encoding="utf-8")
    (other / "version.py").write_text('__version__ = "0.9.1"\n', encoding="utf-8")
    (other / "instrument.toml").write_text("", encoding="utf-8")
    app = tmp_path / "quant_risk_0.9.2"
    app.mkdir()
    assert datahome.find_previous(app) == []


def test_conftest_isolates_tests_from_a_data_folder_set_on_the_machine() -> None:
    assert HOME_ENV not in os.environ


# --------------------------------------------------------------------------- #
# 2.3: o versiune 0.9.x cu profil și rulări, apoi versiunea următoare lângă ea
# --------------------------------------------------------------------------- #
def _legacy_install(folder: Path) -> None:
    """O instalare 0.9.1 (datele lângă cod), cu datele create prin aceleași funcții pe care le folosea 0.9.1."""
    import profile_wizard
    import run_archive
    from store import Store

    (folder / "data").mkdir(parents=True)
    (folder / "app.py").write_text("", encoding="utf-8")
    (folder / "version.py").write_text('__version__ = "0.9.1"\n', encoding="utf-8")
    store = Store(folder / "data" / "watchlist.sqlite")
    store.add_item("SAP.DE", "cfd", None, 240.0, 188.0, "teză", "watch")
    store.set_setting("analysis_params", {"broker": "brokerul_meu"})
    profile_wizard.create_profile(folder / "brokers", profile_wizard.ProfileAnswers(
        name="brokerul_meu", account_currency="EUR", leverage_cfd=5.0, closeout_level=0.5, margin_warning_level=1.3))
    (folder / "brokers" / "example").mkdir(parents=True)  # profilul fictiv livrat: nu e al utilizatorului
    (folder / "brokers" / "example" / "profile.toml").write_text("[profile]\n", encoding="utf-8")
    report = folder / "reports" / "r.html"
    report.parent.mkdir()
    report.write_text("<html>raport</html>", encoding="utf-8")
    prompt = report.with_suffix(".txt")
    prompt.write_text("prompt", encoding="utf-8")
    run_archive.archive_run("SAP.DE", report, prompt, {"symbol": "SAP.DE"}, directory=folder / "out" / "runs")
    (folder / "instrument.toml").write_text("[cfd]\nspread_pct = 0.002\n", encoding="utf-8")
    (folder / "logs").mkdir()
    (folder / "logs" / "quant_risk.log").write_text("vechi\n", encoding="utf-8")


def _check_new_home(home: Path) -> None:
    import run_archive
    from broker import load_broker
    from services import AppPaths, load_params
    from store import Store

    env = {HOME_ENV: str(home)}
    datahome.apply_env(env)
    paths = AppPaths.resolve([], env)
    assert load_broker("brokerul_meu", paths.brokers_dir).platform.leverage_cfd == 5.0  # type: ignore[union-attr]
    assert not (paths.brokers_dir / "example").exists()  # doar profilele utilizatorului
    store = Store(paths.watchlist_db)
    assert [i.symbol for i in store.list_items()] == ["SAP.DE"]
    assert load_params(store)[0].broker == "brokerul_meu"
    rows = run_archive.read_index(env["QUANT_RISK_RUNS_DIR"])
    assert [r["symbol"] for r in rows] == ["SAP.DE"]
    assert paths.instrument_toml.read_text(encoding="utf-8").startswith("[cfd]")
    assert datahome.read_schema(home) == SCHEMA_VERSION


def test_an_old_0_9_1_install_next_to_the_new_version_is_found_and_copied(tmp_path: Path) -> None:
    downloads = tmp_path / "Descărcări"
    old = downloads / "quant_risk_beta_0.9.1" / "quant_risk"  # „Extrage tot” pune arhiva în folderul ei
    _legacy_install(old)
    new_root = downloads / "quant_risk_beta_0.9.2_pilot" / "quant_risk_0.9.2"
    (new_root / "program").mkdir(parents=True)
    found = datahome.find_previous(new_root)
    assert len(found) == 1 and found[0].layout == "vechi" and found[0].version == "0.9.1"
    assert "profilele de broker: brokerul_meu" in found[0].contents and "rulările" in found[0].contents
    copied = datahome.copy_previous(found[0], new_root / "data", confirmed=True)
    assert "brokers/brokerul_meu" in copied and "logs" not in copied
    _check_new_home(new_root / "data")
    assert (old / "data" / "watchlist.sqlite").is_file() and (old / "brokers" / "brokerul_meu").is_dir()


def test_a_0_9_2_data_folder_moves_to_the_next_version_too(tmp_path: Path) -> None:
    v091 = tmp_path / "quant_risk"
    _legacy_install(v091)
    v092 = tmp_path / "quant_risk_0.9.2"
    (v092 / "program").mkdir(parents=True)
    (v092 / "program" / "version.py").write_text('__version__ = "0.9.2"\n', encoding="utf-8")
    datahome.copy_previous(datahome.find_previous(v092)[0], v092 / "data", confirmed=True)
    (v092 / "data" / "logs" / "install.log").write_text("x\n", encoding="utf-8")
    v093 = tmp_path / "quant_risk_0.9.3"
    (v093 / "program").mkdir(parents=True)
    found = {p.version: p for p in datahome.find_previous(v093)}
    assert found["0.9.2"].layout == "date" and found["0.9.1"].layout == "vechi"
    copied = datahome.copy_previous(found["0.9.2"], v093 / "data", confirmed=True)
    assert "logs" not in copied and not (v093 / "data" / "logs" / "install.log").exists()
    _check_new_home(v093 / "data")


def test_a_data_folder_set_by_variable_is_shared_by_both_versions(tmp_path: Path) -> None:
    """Folderul de date indicat (QUANT_RISK_HOME) e același pentru orice versiune: nimic de copiat."""
    shared = tmp_path / "datele_mele"
    env_old, env_new = {HOME_ENV: str(shared)}, {HOME_ENV: str(shared)}
    datahome.apply_env(env_old)
    from store import Store

    Store(Path(env_old["QUANT_RISK_DATA_DIR"]) / "watchlist.sqlite").add_item("ASML.AS", "shares", None, 900.0, 700.0)
    datahome.apply_env(env_new)
    assert [i.symbol for i in Store(Path(env_new["QUANT_RISK_DATA_DIR"]) / "watchlist.sqlite").list_items()] == \
        ["ASML.AS"]
