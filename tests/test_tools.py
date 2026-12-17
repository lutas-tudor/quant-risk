"""Uneltele de verificare: ``tools/snapshot_run.py`` (rulare offline, cifrele în JSON) și ``tools/diff_runs.py``."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from data_manager import DataManager, DataManagerConfig, ProviderError
from tools import diff_runs, snapshot_run


# --------------------------------------------------------------------------- #
# diff_runs
# --------------------------------------------------------------------------- #
def test_flatten_paths_and_compare() -> None:
    a = {"x": {"y": [1, 2.5, {"z": "t"}], "e": {}}, "k": True}
    assert diff_runs.flatten(a) == {"x/y[0]": 1, "x/y[1]": 2.5, "x/y[2]/z": "t", "x/e": {}, "k": True}
    b = {"x": {"y": [1, 2.5000001, {"z": "u"}]}, "n": None, "k": True}
    d = diff_runs.compare_json(a, b, "r")
    assert d.only_a == ["x/e"] and d.only_b == ["n"]
    assert [c[0] for c in d.changed] == ["x/y[1]", "x/y[2]/z"]
    assert d.count == 4
    tolerant = diff_runs.compare_json(a, b, "r", tol=1e-6)
    assert [c[0] for c in tolerant.changed] == ["x/y[2]/z"]


def test_same_is_exact_by_default() -> None:
    assert diff_runs.same(0.1 + 0.2, 0.30000000000000004)
    assert not diff_runs.same(0.1 + 0.2, 0.3)
    assert diff_runs.same(0.1 + 0.2, 0.3, tol=1e-12)
    assert diff_runs.same(float("nan"), float("nan"))
    assert not diff_runs.same(True, 1) and diff_runs.same(False, False)
    assert diff_runs.same(None, None) and not diff_runs.same(None, 0)


def test_text_diff_ignores_generation_time_and_paths(tmp_path: Path) -> None:
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("Generat la: 2026-10-21 01:00\nEV 1y: -19.81\nRaport: C:/x/a.html\n", encoding="utf-8")
    b.write_text("Generat la: 2026-10-21 02:00\nEV 1y: -19.81\nRaport: C:/y/b.html\n", encoding="utf-8")
    assert diff_runs.text_diff(a, b) == []
    b.write_text("Generat la: 2026-10-21 02:00\nEV 1y: -20.00\nLinie nouă\n", encoding="utf-8")
    assert diff_runs.text_diff(a, b) == ["-EV 1y: -19.81", "+EV 1y: -20.00", "+Linie nouă"]


def _write_run(root: Path, name: str, data: dict, prompt: str = "") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    if prompt:
        (root / name).mkdir(exist_ok=True)
        (root / name / f"{name}_20261021_prompt.txt").write_text(prompt, encoding="utf-8")


def test_main_lists_every_difference_and_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    _write_run(a, "SAP.DE", {"ev": [1.0, 2.0], "label": "x"}, "Generat la: 1\nlinia A\n")
    _write_run(b, "SAP.DE", {"ev": [1.0, 2.0], "label": "x"}, "Generat la: 2\nlinia A\n")
    assert diff_runs.main([str(a), str(b), "--text"]) == 0
    assert "SAP.DE: identic" in capsys.readouterr().out
    _write_run(b, "SAP.DE", {"ev": [1.0, 2.5], "label": "x", "new": 3}, "Generat la: 2\nlinia B\n")
    _write_run(a, "VOD.L", {"ev": 1})
    assert diff_runs.main([str(a), str(b), "--text"]) == 1
    out = capsys.readouterr().out
    assert "ev[1]: 2.0 → 2.5" in out and "doar în B: new" in out and "lipsește în B" in out
    assert "-linia A" in out and "+linia B" in out
    # două fișiere cu nume diferite (ex. configurația goală vs instrument.toml)
    assert diff_runs.main([str(a / "SAP.DE.json"), str(b / "SAP.DE.json")]) == 1
    assert "SAP.DE → SAP.DE" in capsys.readouterr().out
    assert diff_runs.main([str(tmp_path / "lipsă"), str(b)]) == 2


# --------------------------------------------------------------------------- #
# snapshot_run
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _Inner:
    values: np.ndarray
    when: dt.date
    path: Path = Path("x")


@dataclass(frozen=True)
class _Outer:
    inner: _Inner
    table: dict = field(default_factory=dict)
    prompt: str = "nu intră în JSON"


def test_to_jsonable_summarizes_arrays_and_skips_paths_and_prompt() -> None:
    obj = _Outer(_Inner(np.array([1.0, np.nan, 3.0]), dt.date(2026, 10, 21)),
                 {"s": pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-01-01", "2026-01-02"])), 2: np.int64(4)})
    got = snapshot_run.to_jsonable(obj)
    assert got["inner"] == {"values": {"shape": [3], "n_nonfinite": 1, "sum": 4.0, "min": 1.0, "max": 3.0},
                            "when": "2026-10-21", "path": None}
    assert got["table"]["2"] == 4 and got["table"]["s"]["sum"] == 3.0
    assert got["table"]["s"]["index"] == ["2026-01-01 00:00:00", "2026-01-02 00:00:00"]
    assert "prompt" not in got
    assert snapshot_run.array_summary(np.array([True, False, True])) == {"shape": [3], "true": 2}
    assert snapshot_run.array_summary(np.array([])) == {"shape": [0]}


def test_offline_provider_never_downloads() -> None:
    with pytest.raises(ProviderError, match="offline"):
        snapshot_run.OfflineProvider().fetch("SAP.DE")


class _Seeded:
    name = "seeded"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(3)
        idx = pd.bdate_range("2019-01-01", periods=900)
        close = 50 * np.exp(np.cumsum(rng.normal(0, 0.012, len(idx))))
        return pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


def test_run_one_offline_writes_json_report_and_console(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    DataManager(DataManagerConfig(cache_dir=cache), [_Seeded()]).load("SYN.DE")  # cache-ul „copiat”
    import analyze

    before = (analyze.run, analyze.build_data_manager)
    out = tmp_path / "out"
    last = float(DataManager(DataManagerConfig(cache_dir=cache), [_Seeded()]).load("SYN.DE").frame["Close"].iloc[-1])
    code = snapshot_run.run_one(cache, out, "SYN", ["SYN.DE", "--entry", f"{last:.4f}", "--target",
                                                    f"{last * 1.12:.4f}", "--stop", f"{last * 0.94:.4f}",
                                                    "--capital", "10000", "--paths", "200", "--horizons", "3m",
                                                    "--no-replay", "--no-sensitivity", "--instrument", "cfd",
                                                    "--instrument-config", "{empty}"])
    assert code == 0
    assert (analyze.run, analyze.build_data_manager) == before  # nimic nu rămâne înlocuit după rulare
    data = json.loads((out / "SYN.json").read_text(encoding="utf-8"))
    assert data["_args"][0] == "SYN.DE" and data["symbol"] == "SYN.DE"
    assert set(data["simulation"]["models"]) == {"gbm", "bootstrap", "garch"}
    assert "prompt" not in data
    assert (out / "SYN" / "console.txt").read_text(encoding="utf-8").startswith("Notă:")
    assert list((out / "SYN").glob("*_prompt.txt")) and list((out / "SYN").glob("*.html"))
    assert (out / snapshot_run.EMPTY_CONFIG).is_file()


# --------------------------------------------------------------------------- #
# smoke_streamlit
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_wait_port_closed_waits_for_a_late_release_and_reports_a_held_port() -> None:
    import socket
    import threading

    from tools import smoke_streamlit

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    try:
        assert smoke_streamlit.wait_port_closed(port, seconds=0.6) is None  # încă ocupat: eșec, nu „eliberat”
        threading.Timer(0.5, server.close).start()  # eliberat puțin mai târziu (ca procesul-copil pe Windows)
        waited = smoke_streamlit.wait_port_closed(port, seconds=10)
        assert waited is not None and 0.25 <= waited < 5
    finally:
        server.close()
    assert smoke_streamlit.wait_port_closed(port, seconds=0) == pytest.approx(0, abs=0.1)  # sonda refuzată nu contează
