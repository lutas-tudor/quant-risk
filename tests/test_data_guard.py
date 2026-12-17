"""Misiunea 8.1: testele nu scriu în folderul real de date (``data/``).

Fixtura autouse ``conftest._guard_real_data`` dă fiecărui test un folder de date temporar prin ``QUANT_RISK_DATA_DIR``;
valorile implicite ale CLI-urilor și ale bibliotecii (cache, jurnal, limba) derivă din el. După test, un fișier nou,
modificat sau șters în ``data/`` face testul să cadă.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import data_guard
import datahome
import i18n


def _inside(path: Path, folder: Path) -> bool:
    return path.resolve().is_relative_to(folder.resolve())


def test_the_guard_runs_for_every_test(request: pytest.FixtureRequest) -> None:
    assert "_guard_real_data" in request.fixturenames


def test_every_default_data_path_points_to_the_temporary_folder(tmp_path: Path) -> None:
    import analyze
    import backtest
    import journal
    import main
    import scan
    import services
    from data_manager import DataManagerConfig

    data = tmp_path / "data"
    assert i18n.data_dir() == data and datahome.data_dir() == data
    assert datahome.cache_dir() == data / "cache" and datahome.journal_db() == data / "journal.sqlite"
    assert DataManagerConfig().cache_dir == data / "cache"
    assert journal.default_db() == data / "journal.sqlite"
    assert services.AppPaths.resolve([]).data_dir == data
    a = analyze.build_parser().parse_args(["SAP.DE"])
    assert Path(a.cache_dir) == data / "cache" and Path(a.journal_db) == data / "journal.sqlite"
    assert Path(scan.build_parser().parse_args(["--symbols", "SAP.DE"]).cache_dir) == data / "cache"
    ev = journal.build_parser().parse_args(["evaluate"])
    assert Path(ev.cache_dir) == data / "cache" and Path(ev.db) == data / "journal.sqlite"
    b = backtest.build_parser().parse_args(["SAP.DE"])
    assert Path(b.cache_dir) == data / "cache" and Path(b.db) == data / "journal.sqlite"
    assert Path(main.build_parser().parse_args(["SAP.DE"]).cache_dir) == data / "cache"
    assert not _inside(datahome.cache_dir(), data_guard.REAL_DATA_DIR)


def test_defaults_without_the_variable_stay_the_old_relative_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fără variabilă (repo, CLI): exact căile de dinainte, relative la folderul curent."""
    monkeypatch.delenv("QUANT_RISK_DATA_DIR")
    assert datahome.data_dir() == Path("data") and datahome.cache_dir() == Path("data") / "cache"
    assert datahome.journal_db() == Path("data") / "journal.sqlite"


def test_snapshot_reports_new_modified_and_deleted_files(tmp_path: Path) -> None:
    folder = tmp_path / "real"
    (folder / "cache").mkdir(parents=True)
    (folder / "journal.sqlite").write_bytes(b"1")
    (folder / "cache" / "OLD__1d.parquet").write_bytes(b"x")
    before = data_guard.snapshot(folder)
    assert data_guard.changes(before, data_guard.snapshot(folder)) == []
    (folder / "cache" / "DEMO.DE__1d.parquet").write_bytes(b"new")
    (folder / "journal.sqlite").write_bytes(b"12")
    (folder / "cache" / "OLD__1d.parquet").unlink()
    assert data_guard.changes(before, data_guard.snapshot(folder)) == [
        "nou: cache/DEMO.DE__1d.parquet", "modificat: journal.sqlite", "șters: cache/OLD__1d.parquet"]
    assert data_guard.snapshot(tmp_path / "missing") == {}


def test_a_write_into_the_guarded_folder_fails_the_test(tmp_path: Path) -> None:
    folder = tmp_path / "real"
    folder.mkdir()
    before = data_guard.snapshot(folder)
    data_guard.check_unchanged(folder, before)  # nimic scris → nimic
    (folder / "language.txt").write_text("en", encoding="ascii")
    with pytest.raises(pytest.fail.Exception, match="nou: language.txt"):
        data_guard.check_unchanged(folder, before)


@pytest.mark.slow
def test_analyze_without_cache_dir_writes_only_into_the_temporary_folder(tmp_path: Path) -> None:
    """Greșeala din misiunea 8: ``analyze.py`` pe ``samples/DEMO.DE.csv`` fără ``--cache-dir`` scria în ``data/cache``."""
    import analyze

    samples = Path(__file__).resolve().parents[1] / "samples"
    # întâi căile: cu redirecționarea stricată, testul se oprește AICI, înainte să scrie ceva în folderul real
    parsed = analyze.build_parser().parse_args(["DEMO.DE"])
    for path in (parsed.cache_dir, parsed.journal_db):
        assert _inside(Path(path), tmp_path), f"{path} nu e în folderul temporar al testului"
    before = data_guard.snapshot(data_guard.REAL_DATA_DIR)
    code = analyze.main(["DEMO.DE", "--csv-dir", str(samples), "--out-dir", str(tmp_path / "out"), "--paths", "200",
                         "--horizons", "1m", "--no-clipboard", "--no-replay", "--no-sensitivity", "--capital", "10000"])
    assert code == 0
    assert (tmp_path / "data" / "cache" / "DEMO.DE__1d.parquet").is_file()
    assert (tmp_path / "data" / "journal.sqlite").is_file()  # jurnalul implicit, tot în folderul temporar
    assert data_guard.changes(before, data_guard.snapshot(data_guard.REAL_DATA_DIR)) == []
