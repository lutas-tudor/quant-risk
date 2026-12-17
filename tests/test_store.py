"""Teste pentru store.py: lista de urmărire persistentă (SQLite, fără rețea)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import i18n
import store
from store import DuplicateItemError, ItemNotFoundError, Store, StoreError


@pytest.fixture()
def st(tmp_path: Path) -> Store:
    return Store(tmp_path / "data" / "watchlist.sqlite")


def test_schema_created_with_version(st: Store) -> None:
    st.list_items()
    with sqlite3.connect(st.path) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"items", "runs", "settings"} <= tables


def test_add_get_list_and_normalization(st: Store) -> None:
    a = st.add_item(" sap.de ", "shares", 201, 241, 181, "  teză  ", "now")
    b = st.add_item("EUNL.DE", "etf", status="watch")
    c = st.add_item("ASML.AS", "cfd", target=1757, stop=1318, status="archived")
    assert a.symbol == "SAP.DE" and a.thesis == "teză" and a.levels.reward_risk == pytest.approx(2.0)
    assert st.get_item(b.id) == b and b.entry is None
    assert [i.symbol for i in st.list_items()] == ["SAP.DE", "EUNL.DE", "ASML.AS"]  # now, watch, archived
    assert [i.id for i in st.list_items(["watch", "archived"])] == [b.id, c.id] and st.list_items([]) == []
    assert "#1 SAP.DE (acțiuni reale) — intrare 201,00 / țintă 241,00 / stop 181,00" == a.label
    with i18n.using("en"):
        assert "#1 SAP.DE (real shares) — entry 201.00 / target 241.00 / stop 181.00" == a.label


@pytest.mark.parametrize("kw", [
    dict(symbol="  "), dict(instrument_kind="futures"), dict(status="maybe"),
    dict(entry=100, target=90),  # ținta sub intrare
    dict(entry=100, stop=110),  # stopul peste intrare
    dict(target=100, stop=120), dict(entry=-5),
])
def test_validation(st: Store, kw: dict) -> None:
    args = dict(symbol="SAP.DE", instrument_kind="shares", status="watch") | kw
    with pytest.raises(ValueError):
        st.add_item(**args)
    assert st.list_items() == []


def test_dedup_active_only(st: Store) -> None:
    a = st.add_item("SAP.DE", "shares", 201, 241, 181)
    with pytest.raises(DuplicateItemError):
        st.add_item("sap.de", "shares", 201.0, 241.0, 181.0)
    st.add_item("SAP.DE", "cfd", 201, 241, 181)  # alt tip → alt setup
    st.add_item("SAP.DE", "shares", 201, 250, 181)  # alte niveluri → alt setup
    st.set_status(a.id, "archived")
    again = st.add_item("SAP.DE", "shares", 201, 241, 181)  # arhivatul nu mai blochează
    with pytest.raises(DuplicateItemError):
        st.set_status(a.id, "watch")  # dezarhivarea ar crea o dublură activă
    assert st.get_item(again.id).status == "watch"


def test_update_validates_and_keeps_other_fields(st: Store) -> None:
    a = st.add_item("SAP.DE", "shares", 201, 241, 181, "teză")
    b = st.update_item(a.id, target=260.0, thesis="nouă")
    assert (b.entry, b.target, b.stop, b.thesis, b.status) == (201, 260, 181, "nouă", "watch")
    assert b.updated_at >= a.updated_at
    with pytest.raises(ValueError):
        st.update_item(a.id, stop=300.0)
    with pytest.raises(ValueError):
        st.update_item(a.id, colour="red")
    assert st.get_item(a.id).target == 260  # actualizarea invalidă nu a schimbat nimic
    with pytest.raises(ItemNotFoundError):
        st.update_item(999, thesis="x")
    cleared = st.update_item(a.id, entry=None, target=float("nan"))
    assert cleared.entry is None and cleared.target is None and cleared.stop == 181


def test_runs_and_last_analysis(st: Store, tmp_path: Path) -> None:
    a = st.add_item("SAP.DE", "shares", 201, 241, 181)
    r1 = st.record_run(a.id, tmp_path / "r1.html", tmp_path / "p1.txt", {"prob_loss": 0.55}, {"n_paths": 5000},
                       ran_at="2026-10-15T10:00:00+00:00")
    st.record_run(a.id, tmp_path / "r2.html", None, {"prob_loss": 0.52, "nested": {"x": 1}}, {"n_paths": 2000},
                  ran_at="2026-10-16T10:00:00+00:00")
    runs = st.list_runs(a.id)
    assert [r.summary["prob_loss"] for r in runs] == [0.55, 0.52] and runs[0] == r1
    assert runs[1].summary["nested"] == {"x": 1} and runs[1].prompt_path is None
    item = st.get_item(a.id)
    assert item.last_analyzed_at == "2026-10-16T10:00:00+00:00" and item.last_report_path.endswith("r2.html")
    with pytest.raises(ItemNotFoundError):
        st.record_run(999, None, None, {}, {})
    st.delete_item(a.id)
    with sqlite3.connect(st.path) as con:
        assert con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0  # ștergere în cascadă
    with pytest.raises(ItemNotFoundError):
        st.delete_item(a.id)


def test_settings_roundtrip(st: Store) -> None:
    assert st.get_setting("params", {"x": 1}) == {"x": 1}
    st.set_setting("params", {"n_paths": 5000, "models": ["gbm", "garch"], "capital": None})
    st.set_setting("params", {"n_paths": 2000})
    assert st.get_setting("params") == {"n_paths": 2000}


def test_database_failures_become_store_errors(tmp_path: Path) -> None:
    blocked = tmp_path / "dir.sqlite"
    blocked.mkdir()  # un director în locul fișierului
    with pytest.raises(StoreError):
        Store(blocked).list_items()
    garbage = tmp_path / "garbage.sqlite"
    garbage.write_bytes(b"not an SQLite database" * 100)
    with pytest.raises(StoreError):
        Store(garbage).list_items()


def test_newer_schema_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "future.sqlite"
    with sqlite3.connect(path) as con:
        con.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreError, match="mai nouă"):
        Store(path).list_items()


def test_failed_migration_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "w.sqlite"
    monkeypatch.setitem(store._MIGRATIONS, 1, store._MIGRATIONS[1] + "\nCREATE TABLE items (x);")  # eșuează la final
    with pytest.raises(StoreError):
        Store(path).list_items()
    with sqlite3.connect(path) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0] == 0


def test_failed_open_releases_the_file(tmp_path: Path) -> None:
    """Regresie: o bază coruptă / prea nouă lăsa conexiunea deschisă cât trăia excepția → pe Windows fișierul rămânea
    blocat (nu putea fi șters sau înlocuit din aplicație)."""
    garbage = tmp_path / "garbage.sqlite"
    garbage.write_bytes(b"not an SQLite database" * 100)
    with pytest.raises(StoreError) as broken:
        Store(garbage).list_items()
    future = tmp_path / "future.sqlite"
    with sqlite3.connect(future) as con:
        con.execute("PRAGMA user_version = 99")
    con.close()
    with pytest.raises(StoreError) as too_new:
        Store(future).list_items()
    assert broken.value and too_new.value  # excepțiile (și cadrele lor) sunt încă vii aici
    garbage.unlink()
    future.unlink()
