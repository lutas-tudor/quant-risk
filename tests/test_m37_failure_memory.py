"""M37 E3: o actualizare eșuată e ținută minte în rularea curentă (o încercare, un avertisment), cu expirare scurtă.

Santinela de rețea: providerul fals numără apelurile; ``fail`` îl face să pice (nicio conexiune reală)."""
from __future__ import annotations

import logging
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from data_manager import (
    DataManager, DataManagerConfig, ProviderError, SourceUnavailableError, SymbolNotFoundError,
)
from test_data_manager import Clock, FakeProvider

WARNING_KEY = "data_manager.load.actualizarea_a_esuat"


def _manager(tmp: Path, clock: Clock | None = None, **cfg: object) -> tuple[DataManager, FakeProvider, Clock]:
    prov, clock = FakeProvider(), clock or Clock()
    dm = DataManager(DataManagerConfig(cache_dir=tmp / "cache", history_start="2000-01-01", **cfg), [prov], clock)
    return dm, prov, clock


def _expire(clock: Clock) -> None:
    clock.now += timedelta(hours=13)


# --------------------------------------------------------------------------- #
# Actualizarea unui cache expirat
# --------------------------------------------------------------------------- #
def test_n_loads_with_the_source_down_make_one_attempt_and_one_warning(tmp_path: Path,
                                                                       caplog: pytest.LogCaptureFixture) -> None:
    dm, prov, clock = _manager(tmp_path)
    good = dm.load("TEST.US").frame
    _expire(clock)
    prov.fail, n0 = True, len(prov.calls)
    with caplog.at_level(logging.WARNING):
        results = [dm.load("TEST.US") for _ in range(6)]
    assert len(prov.calls) - n0 == 1  # o singură încercare
    logged = [r for r in caplog.records if r.name == "data_manager"]
    assert len(logged) == 1  # un singur avertisment în jurnal
    for r in results:  # dar fiecare apelant știe că datele sunt vechi
        assert r.stale and r.warning and r.source == "cache"
        assert r.frame.equals(good)


def test_the_remembered_failure_expires_after_minutes_not_hours(tmp_path: Path) -> None:
    dm, prov, clock = _manager(tmp_path)
    dm.load("TEST.US")
    _expire(clock)
    prov.fail = True
    dm.load("TEST.US")
    n = len(prov.calls)
    clock.now += timedelta(minutes=1)
    dm.load("TEST.US")
    assert len(prov.calls) == n  # încă în memorie
    clock.now += timedelta(minutes=dm.config.failure_memory_minutes + 0.1)
    prov.fail = False
    fresh = dm.load("TEST.US")
    assert len(prov.calls) == n + 1 and not fresh.stale and fresh.warning is None  # rețeaua revenită e observată
    assert dm.load("TEST.US").source == "cache"  # apoi cache-ul e proaspăt


def test_a_remembered_failure_is_reset_by_an_explicit_request(tmp_path: Path) -> None:
    dm, prov, clock = _manager(tmp_path)
    dm.load("TEST.US")
    _expire(clock)
    prov.fail = True
    dm.load("TEST.US")
    n = len(prov.calls)
    dm.forget_failures("TEST.US")
    dm.load("TEST.US")
    assert len(prov.calls) == n + 1  # cerere explicită: se încearcă din nou
    prov.fail = False
    dm.load("TEST.US", force_refresh=True)
    assert len(prov.calls) == n + 2 and not dm.load("TEST.US").stale


def test_a_clock_going_backwards_does_not_freeze_the_memory(tmp_path: Path) -> None:
    dm, prov, clock = _manager(tmp_path)
    dm.load("TEST.US")
    _expire(clock)
    prov.fail = True
    dm.load("TEST.US")
    n = len(prov.calls)
    clock.now -= timedelta(minutes=30)  # ceasul calculatorului dat înapoi (cache-ul rămâne expirat)
    dm.load("TEST.US")
    assert len(prov.calls) == n + 1


def test_zero_minutes_switches_the_memory_off(tmp_path: Path) -> None:
    dm, prov, clock = _manager(tmp_path, failure_memory_minutes=0.0)
    dm.load("TEST.US")
    _expire(clock)
    prov.fail, n = True, len(prov.calls)
    for _ in range(3):
        assert dm.load("TEST.US").stale
    assert len(prov.calls) == n + 3
    with pytest.raises(ValueError):
        DataManagerConfig(cache_dir=tmp_path, failure_memory_minutes=-1.0)


def test_an_adjustment_that_cannot_be_downloaded_is_remembered_too(tmp_path: Path) -> None:
    dm, prov, clock = _manager(tmp_path)
    dm.load("TEST.US")
    _expire(clock)
    prov.adj = 0.5  # dividend: zona suprapusă se schimbă → descărcare completă
    original = prov.fetch

    def fetch(symbol, start, end, interval):  # type: ignore[no-untyped-def]
        if start is not None and start.year == 2000:
            prov.calls.append(start)
            raise ProviderError("serviciu indisponibil")
        return original(symbol, start, end, interval)

    prov.fetch = fetch  # type: ignore[method-assign]
    n = len(prov.calls)
    for _ in range(3):
        assert dm.load("TEST.US").stale
    assert len(prov.calls) - n == 2  # actualizarea + descărcarea completă, o singură dată


def test_concurrent_loads_log_the_failure_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    dm, prov, clock = _manager(tmp_path)
    dm.load("TEST.US")
    _expire(clock)
    prov.fail, n = True, len(prov.calls)
    with caplog.at_level(logging.WARNING):
        threads = [threading.Thread(target=dm.load, args=("TEST.US",)) for _ in range(5)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    assert len(prov.calls) - n == 1
    assert len([r for r in caplog.records if r.name == "data_manager"]) == 1


# --------------------------------------------------------------------------- #
# Fără cache: descărcarea
# --------------------------------------------------------------------------- #
def test_a_failed_first_download_is_not_repeated_in_the_same_run(tmp_path: Path) -> None:
    dm, prov, _ = _manager(tmp_path)
    prov.fail = True
    errors = []
    for _ in range(3):
        with pytest.raises(ProviderError) as info:
            dm.load("NEW.US")
        errors.append(str(info.value))
    assert len(prov.calls) == 1 and len(set(errors)) == 1


def test_the_kind_of_error_is_kept(tmp_path: Path) -> None:
    dm, prov, _ = _manager(tmp_path)

    def missing(symbol, start, end, interval):  # type: ignore[no-untyped-def]
        prov.calls.append(start)
        raise SymbolNotFoundError("nu există")

    prov.fetch = missing  # type: ignore[method-assign]
    for _ in range(2):
        with pytest.raises(SymbolNotFoundError):
            dm.load("NONE.US")
    assert len(prov.calls) == 1
    prov.fetch = lambda *a: (_ for _ in ()).throw(SourceUnavailableError("fără internet"))  # type: ignore[method-assign]
    dm.forget_failures()
    for _ in range(2):
        with pytest.raises(SourceUnavailableError):
            dm.load("NONE.US")


def test_a_failed_update_does_not_block_a_first_download(tmp_path: Path) -> None:
    dm, prov, clock = _manager(tmp_path)
    dm.load("TEST.US")
    _expire(clock)
    prov.fail = True
    assert dm.load("TEST.US").stale
    dm.clear_cache("TEST.US")  # utilizatorul a șters cache-ul: următoarea încărcare trebuie să încerce
    prov.fail = False
    assert dm.load("TEST.US").source == "fake"


def test_the_remembered_failure_is_not_a_result_of_another_symbol(tmp_path: Path) -> None:
    dm, prov, _ = _manager(tmp_path)
    prov.fail = True
    with pytest.raises(ProviderError):
        dm.load("AAA.US")
    with pytest.raises(ProviderError):
        dm.load("BBB.US")
    assert len(prov.calls) == 2


# --------------------------------------------------------------------------- #
# Linia de comandă: aceleași cifre, o singură încercare (înainte: 4 cu --target-pct)
# --------------------------------------------------------------------------- #
def test_a_cli_run_with_an_expired_cache_and_the_source_down_asks_once(tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    import analyze
    import simulation

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)
    prov, clock = FakeProvider(500), Clock()
    cfg = DataManagerConfig(cache_dir=tmp_path / "cache", history_start="2000-01-01")
    DataManager(cfg, [prov], clock).load("TEST.DE")
    _expire(clock)
    calls = len(prov.calls)
    prov.fail = True
    managers = [DataManager(cfg, [prov], clock)]
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: managers[0])
    args = ["TEST.DE", "--target-pct", "0.1", "--stop-pct", "0.05", "--capital", "10000", "--paths", "200",
            "--horizons", "3m", "--no-replay", "--no-sensitivity", "--no-bootstrap-check", "--instrument", "shares",
            "--no-journal", "--no-clipboard", "--out-dir", str(tmp_path / "o"), "--cache-dir", str(cfg.cache_dir)]
    assert analyze.main(args) == 0
    assert len(prov.calls) - calls == 1
