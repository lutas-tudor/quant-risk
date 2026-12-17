"""M37 E2: canarul monedei Yahoo (structura yfinance folosită de M36) și vizibilitatea ei la rulare.

Canarul rulează în alt proces (``conftest`` înlocuiește ``yfinance`` în procesul testelor), cu rețeaua blocată, pe
``yfinance``-ul REAL din mediu: dacă structura internă se schimbă, testul pică aici, nu la primul ETF londonez."""
from __future__ import annotations

import importlib.metadata
import json
import logging
import os
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

import data_manager
from data_manager import DataManager, DataManagerConfig, YFinanceProvider
from i18n import t
from test_m36_quote_currency import fake_yfinance
from tools import installer

ROOT = Path(__file__).resolve().parents[1]

#: Santinela de rețea a procesului-copil: orice conexiune (socket, DNS, curl_cffi) e o eroare înregistrată.
_GUARD = """
import json, socket, sys
EVENTS = []
def _deny(*a, **k):
    EVENTS.append(str(a)[:80])
    raise OSError("network blocked")
socket.socket.connect = _deny
socket.socket.connect_ex = _deny
socket.getaddrinfo = _deny
import curl_cffi.requests.session as _cs
_cs.Session.request = _deny
sys.path.insert(0, {root!r})
import source_probe
"""


def _child(tmp_path: Path, body: str) -> dict:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    code = _GUARD.format(root=str(ROOT)) + body + "\nprint(json.dumps({'result': R, 'events': EVENTS}))\n"
    done = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=180)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


# --------------------------------------------------------------------------- #
# Canarul: structura yfinance din mediu
# --------------------------------------------------------------------------- #
def test_the_installed_yfinance_still_offers_the_source_currency(tmp_path: Path) -> None:
    assert importlib.metadata.version("yfinance")  # lipsa pachetului = eșec, nu test sărit
    got = _child(tmp_path, "r = source_probe.probe()\nR = [r.status, r.currency, r.version]")
    status, currency, version = got["result"]
    assert status == "ok", f"structura yfinance {version} s-a schimbat: {got}"
    assert currency == source_probe_expected() and version == importlib.metadata.version("yfinance")
    assert got["events"] == []  # nicio conexiune


def source_probe_expected() -> str:
    import source_probe

    return source_probe.EXPECTED


@pytest.mark.parametrize("change", ["no_attribute", "not_a_dict", "no_key", "other_value"])
def test_a_changed_structure_is_reported_as_missing(tmp_path: Path, change: str) -> None:
    body = """
import types
def change(tk):
    kind = {change!r}
    if kind == "no_attribute":
        tk._price_history = types.SimpleNamespace()
    elif kind == "not_a_dict":
        class M:
            def get(self, *a): return "GBp"
        tk._price_history = types.SimpleNamespace(_history_metadata=M())
    elif kind == "no_key":
        tk._price_history = types.SimpleNamespace(_history_metadata={{"x": 1}})
    else:
        tk._price_history = types.SimpleNamespace(_history_metadata={{"currency": "XYZ"}})
r = source_probe.probe(after=change)
R = r.status
""".format(change=change)
    assert _child(tmp_path, body)["result"] == "missing"


# --------------------------------------------------------------------------- #
# La rulare: un mesaj o singură dată, în jurnal; niciun mesaj când sursa nu are doar moneda acelui simbol
# --------------------------------------------------------------------------- #
def _manager(tmp: Path) -> DataManager:
    return DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [YFinanceProvider(retries=1, sleep=lambda s: None)])


@pytest.fixture()
def _reset_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data_manager, "_source_currency_reported", False, raising=False)


def _count(caplog: pytest.LogCaptureFixture) -> int:
    text = t("data_manager.source_currency_unavailable")
    return sum(r.name == "data_manager" and text in r.getMessage() for r in caplog.records)


def test_a_changed_structure_is_logged_once_per_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       caplog: pytest.LogCaptureFixture, _reset_once: None) -> None:
    calls: list[str] = []
    fake_yfinance(monkeypatch, None, calls, with_meta=False)
    with caplog.at_level(logging.WARNING):
        dm = _manager(tmp_path)
        assert dm.load("AAA.L").source_currency is None
        assert dm.load("BBB.L").source_currency is None
    assert _count(caplog) == 1


def test_an_unknown_currency_for_one_symbol_is_not_a_changed_structure(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch,
                                                                        caplog: pytest.LogCaptureFixture,
                                                                        _reset_once: None) -> None:
    calls: list[str] = []
    fake_yfinance(monkeypatch, "GBp", calls)
    ticker = sys.modules["yfinance"].Ticker  # type: ignore[attr-defined]
    original = ticker.history

    def history(self: object, **kwargs: object) -> object:
        df = original(self, **kwargs)
        self._price_history._history_metadata = {"currency": None}  # cheia există, Yahoo n-are moneda simbolului
        return df

    monkeypatch.setattr(ticker, "history", history)
    with caplog.at_level(logging.WARNING):
        _manager(tmp_path).load("AAA.L")
    assert _count(caplog) == 0


def test_the_currency_itself_gives_no_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             caplog: pytest.LogCaptureFixture, _reset_once: None) -> None:
    fake_yfinance(monkeypatch, "GBp", [])
    with caplog.at_level(logging.WARNING):
        assert _manager(tmp_path).load("AAA.L").source_currency == "GBp"
    assert _count(caplog) == 0


def test_two_threads_log_it_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
                                 _reset_once: None) -> None:
    fake_yfinance(monkeypatch, None, [], with_meta=False)
    dm = _manager(tmp_path)
    with caplog.at_level(logging.WARNING):
        threads = [threading.Thread(target=dm.load, args=(s,)) for s in ("CC.L", "DD.L")]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    assert _count(caplog) == 1


# --------------------------------------------------------------------------- #
# doctor.txt
# --------------------------------------------------------------------------- #
def test_the_doctor_check_runs_the_probe_in_the_app_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub = tmp_path / "probe.py"
    stub.write_text("print('missing')\n", encoding="utf-8")
    places = types.SimpleNamespace(python=Path(sys.executable), app=tmp_path)
    monkeypatch.setattr(installer, "PROBE_FILE", "probe.py")
    assert installer.source_currency_check(places) == "missing"
    assert installer.source_currency_check(types.SimpleNamespace(python=tmp_path / "x.exe", app=tmp_path)) == ""


def test_the_doctor_check_is_empty_when_the_probe_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "bad.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    monkeypatch.setattr(installer, "PROBE_FILE", "bad.py")
    assert installer.source_currency_check(types.SimpleNamespace(python=Path(sys.executable), app=tmp_path)) == ""
