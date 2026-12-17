"""Fixturi comune: testele nu depind de fișierele utilizatorului din folderul proiectului.

``instrument.toml`` din folderul curent este citit implicit de CLI-uri (``instrument_from_args``); dacă
utilizatorul îl are (ex. copiat din ``instrument.example.toml``), testele care verifică ieșirea „fără costuri”
ar vedea costurile lui. Fiecare test vede deci un fișier implicit inexistent; testele care au nevoie de TOML
își scriu propriul fișier și îl dau explicit cu ``--instrument-config``.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import clipboard_guard
import data_guard
import instrument
import simulation
from medium_split import medium_ids

REPO = Path(__file__).resolve().parents[1]

#: Misiunea 43 (E4): memoria liberă văzută de garda de memorie (``simulation.check_memory``) în TOATE testele — peste
#: plafonul fix ``MEMORY_CAP_MB``, deci limita e plafonul, aceeași pe orice mașină. Înainte, ~100 de fișiere de test
#: rulau simulări cu memoria liberă REALĂ: sub încărcarea suitei (0,5 GB liberi) „precis” și „rapid” erau refuzate.
#: Testele gărzii își dau singure memoria (``available_mb=`` sau ``monkeypatch``, care o suprascrie pe aceasta).
PINNED_FREE_MB = 8000.0
_REAL_AVAILABLE_MEMORY_MB = simulation.available_memory_mb

clipboard_guard.install()  # misiunea 38 (E1): la import, înaintea colectării și a oricărui fixture


@pytest.fixture(autouse=True)
def _guard_clipboard():  # type: ignore[no-untyped-def]
    """Un apel neașteptat la clipboard-ul real (și unul înghițit de produs, dintr-un fir sau dintr-un fixture pe modul)
    pică testul (``clipboard_guard``)."""
    yield
    clipboard_guard.check()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Ce a rămas după ultimul test (un fir de fundal, sfârșitul unui modul, un fișier fără teste)."""
    calls = clipboard_guard.take()
    if calls:
        print("\nclipboard-ul real atins în afara unui test:\n" + "\n".join(calls))
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def _block_yahoo_dividends(monkeypatch: pytest.MonkeyPatch) -> None:
    import data_manager

    monkeypatch.setattr(data_manager.YFinanceProvider, "fetch_dividends", lambda self, symbol: None)


@pytest.fixture(autouse=True)
def _no_network_dividends(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fără rețea în teste: sursa Yahoo nu dă dividende (``None`` = fără informație → estimarea din prețul ajustat);
    testele de dividende își folosesc propriul provider cu ``fetch_dividends``."""
    _block_yahoo_dividends(monkeypatch)


#: Ziua fixată a testelor (misiunea 17, A13-38): vârsta documentelor de cost și a cotațiilor nu se mai schimbă singură
#: după 30 / 90 de zile (instantaneele „Pe scurt”, profilul exemplu cu ``retrieved_at`` 15.01.2026).
TEST_TODAY = "2026-11-01"


def _fix_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_TODAY", TEST_TODAY)
    monkeypatch.setenv("QUANT_RISK_DATA_AGE", "off")


@pytest.fixture(autouse=True)
def _fixed_clock_without_data_age(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ziua e fixată (``clock.today`` = :data:`TEST_TODAY`); vârsta PREȚURILOR (misiunea 15, A13-10) e oprită, pentru
    că datele sintetice au date fixe (``QUANT_RISK_DATA_AGE=off``); testele ei o pornesc explicit."""
    _fix_clock(monkeypatch)


_LOOPBACK = ("localhost", "127.", "::1", "0.0.0.0", "")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fără rețea (misiunea 17, A13-38): orice conexiune în afara calculatorului e refuzată (doar loopback: serverele
    pornite de teste), iar ``yfinance`` e înlocuit cu un modul care refuză orice cerere (biblioteca lui de rețea,
    curl_cffi, nu trece prin ``socket``). Testele care simulează Yahoo își pun propriul modul ``yfinance``."""
    _block_network(monkeypatch)


def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    import errno
    import socket
    import sys
    import types

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def local(address: object) -> bool:
        host = address[0] if isinstance(address, tuple) and address else address
        return isinstance(host, str) and (host.startswith(_LOOPBACK[1]) or host in _LOOPBACK)

    unix = getattr(socket, "AF_UNIX", None)  # misiunea 23 (Linux): socket-urile locale ale sistemului sunt permise

    def connect(self: socket.socket, address: object) -> None:
        if not (local(address) or (unix is not None and self.family == unix)):
            raise OSError(errno.ENETUNREACH, f"network blocked in tests: {address}")
        return real_connect(self, address)

    def connect_ex(self: socket.socket, address: object) -> int:
        allowed = local(address) or (unix is not None and self.family == unix)
        return real_connect_ex(self, address) if allowed else errno.ENETUNREACH

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)

    class _BlockedTicker:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def __getattr__(self, name: str) -> object:
            raise RuntimeError("yfinance blocked in tests (no network)")

    fake = types.ModuleType("yfinance")
    fake.Ticker = _BlockedTicker  # type: ignore[attr-defined]
    fake.download = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("yfinance blocked in tests"))  # type: ignore
    monkeypatch.setitem(sys.modules, "yfinance", fake)


def _isolate_outputs(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    monkeypatch.setenv("QUANT_RISK_RUNS_DIR", str(folder / "runs"))
    monkeypatch.setenv("QUANT_RISK_LOG_DIR", str(folder / "logs"))  # jurnalul programului (console.setup_file_log)
    import sanitize

    monkeypatch.setattr(sanitize, "_REGISTERED", set())  # simbolurile ascunse în jurnal: per test, nu globale


@pytest.fixture(autouse=True)
def _isolate_run_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fiecare analiză se arhivează (``run_archive``): în teste, într-un director temporar, nu în ``out/runs``."""
    _isolate_outputs(monkeypatch, tmp_path)


@pytest.fixture(autouse=True)
def _romanian_by_default(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Testele vechi verifică textele românești: limba e română (și „aleasă”, deci aplicația nu arată ecranul de
    alegere a limbii); testele de limbă o schimbă explicit. După fiecare test, limba revine la română."""
    import i18n

    monkeypatch.setenv(i18n.LANG_ENV, "ro")
    i18n.set_language("ro")
    yield
    i18n.set_language("ro")


@pytest.fixture(autouse=True)
def _isolate_user_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate_user_config_into(monkeypatch, tmp_path)


def _isolate_user_config_into(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(instrument, "DEFAULT_CONFIG_FILE", tmp_path / "instrument-implicit-inexistent.toml")
    # un folder de date setat pe calculator (START_AICI.bat, misiunea 7.4) nu trebuie să mute căile testelor
    import datahome

    monkeypatch.delenv(datahome.HOME_ENV, raising=False)
    for var in ("QUANT_RISK_INSTRUMENT_TOML", "QUANT_RISK_LAUNCHER", "QUANT_RISK_CLIPBOARD"):
        monkeypatch.delenv(var, raising=False)
    # revizuirea M36 (r6): rapoartele și pachetul de feedback într-un folder al testului (înainte: variabilele șterse,
    # deci implicit reports/ și feedback/ ale folderului curent, adică ale repo-ului)
    monkeypatch.setenv("QUANT_RISK_REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("QUANT_RISK_FEEDBACK_DIR", str(tmp_path / "feedback"))
    # misiunea 25: scurtăturile (Desktop / meniul Start) doar în folderul temporar al testului, niciodată cele reale
    import shortcuts

    monkeypatch.setenv(shortcuts.DESKTOP_ENV, str(tmp_path / "Desktop"))
    monkeypatch.setenv(shortcuts.START_ENV, str(tmp_path / "Start Menu" / "Programs"))
    # misiunea 17 (A13-38): profilele implicite = o copie a exemplului fictiv și a șablonului, nu brokers/ din repo
    # (acolo poate fi profilul XTB real al autorului, ignorat de git)
    brokers = tmp_path / "brokers_default"
    for name in ("example", "_template"):
        shutil.copytree(REPO / "brokers" / name, brokers / name)
    monkeypatch.setenv("QUANT_RISK_BROKERS_DIR", str(brokers))


@pytest.fixture(autouse=True)
def _guard_real_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Misiunea 8.1: folderul de date al fiecărui test e unul temporar (``QUANT_RISK_DATA_DIR``; cache-ul și jurnalul
    implicite derivă din el), iar un fișier nou, modificat sau șters în ``data/`` al proiectului face testul să cadă."""
    monkeypatch.setenv("QUANT_RISK_DATA_DIR", str(tmp_path / "data"))
    before = data_guard.snapshot(data_guard.REAL_DATA_DIR)
    yield
    data_guard.check_unchanged(data_guard.REAL_DATA_DIR, before)


@pytest.fixture(scope="session", autouse=True)
def _session_isolation(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """Misiunea 36 (E1): aceeași izolare ca fixture-urile pe funcție de mai sus, pentru TOATĂ sesiunea.

    Fixture-urile ``scope="module"`` / ``"session"`` ale testelor rulează ÎNAINTEA celor pe funcție: fără acest fixture
    vedeau folderele reale (``out/runs``, ``logs/``, ``data/``, ``reports/`` relative la folderul curent), rețeaua,
    ``instrument.toml`` și profilele din ``brokers/`` ale repo-ului. Fixture-urile pe funcție rămân neschimbate (fiecare
    test își are în continuare folderul lui)."""
    import i18n

    folder = tmp_path_factory.mktemp("session_isolation")
    mp = pytest.MonkeyPatch()
    _block_yahoo_dividends(mp)
    _fix_clock(mp)
    _block_network(mp)
    _isolate_outputs(mp, folder)
    _isolate_user_config_into(mp, folder)
    mp.setenv("QUANT_RISK_DATA_DIR", str(folder / "data"))
    mp.setenv(i18n.LANG_ENV, "ro")
    i18n.set_language("ro")
    # misiunea 36 (E2): textele pilotului (în exportul public există edition.toml; testele ediției o fixează explicit)
    mp.setattr(i18n, "_edition", "pilot")
    mp.setattr(simulation, "available_memory_mb", lambda: PINNED_FREE_MB)  # misiunea 43 (E4), vezi PINNED_FREE_MB
    yield
    mp.undo()


@pytest.fixture
def real_available_memory_mb():  # type: ignore[no-untyped-def]
    """Misiunea 43 (E4): funcția REALĂ a memoriei libere (testele care o verifică pe ea, nu garda)."""
    return _REAL_AVAILABLE_MEMORY_MB


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--skip-medium", action="store_true", default=False,
                     help="sare testele „medium” (tests/medium_tests.txt): suita rapidă")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    ids = medium_ids()
    skipped = []
    for item in items:
        if item.nodeid in ids:
            item.add_marker(pytest.mark.medium)
            skipped.append(item)
    if config.getoption("--skip-medium") and skipped:
        config.hook.pytest_deselected(items=skipped)
        items[:] = [i for i in items if i.nodeid not in ids]
