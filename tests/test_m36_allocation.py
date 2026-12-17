"""Misiunea 36 (E7): ``--allocation-pct`` lângă un stop e refuzat (decizia autorului, din ``out/m35_de_decis.md``).

Alocarea din cont e pentru analiza FĂRĂ stop; cu un stop poziția se dimensionează după risc (``--risk``) sau după o
expunere dată (``--notional`` / ``--margin``). Până acum combinația era ignorată în tăcere (dimensionarea după risc).
Refuzul vine înaintea oricărei încărcări de date, cu cod de ieșire ≠ 0, ca celelalte intrări greșite; biblioteca
(``run_full_analysis``) refuză și ea. Fără stop, ``--allocation-pct`` merge ca înainte. Date sintetice (``samples/``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

import analyze
from data_manager import DataManager, DataManagerConfig
from pipeline import run_full_analysis
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]


def _cli(tmp: Path, *extra: str) -> list[str]:
    return ["DEMO.DE", "--csv-dir", str(ROOT / "samples"), "--cache-dir", str(tmp / "cache"), "--out-dir",
            str(tmp / "out"), "--no-journal", "--no-clipboard", "--fast", "--no-replay", "--no-sensitivity",
            "--instrument", "shares", "--spread-pct", "0.001", *extra]


@pytest.mark.parametrize("stop", [["--stop", "0.01", "--target", "1000000"], ["--stop-pct", "0.05", "--target-pct", "0.1"]])
def test_allocation_next_to_a_stop_is_refused_before_any_data(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                              stop: list[str]) -> None:
    assert analyze.main(_cli(tmp_path, *stop, "--allocation-pct", "0.5")) == 1
    err = capsys.readouterr().err
    assert "--allocation-pct" in err and "stop" in err and "Traceback" not in err
    assert not (tmp_path / "cache").exists()  # refuzat înaintea încărcării datelor


def test_allocation_without_a_stop_works_as_before(tmp_path: Path) -> None:
    result = analyze.run(analyze.build_parser().parse_args(_cli(tmp_path, "--target-pct", "0.1",
                                                                 "--allocation-pct", "0.5")))
    assert result.execution is not None and result.execution.plan.sizing_basis == "explicit"
    assert result.execution.plan.notional == pytest.approx(0.5 * 10_000, rel=0.05)  # contul exemplu × alocarea


def test_the_library_refuses_the_combination_too(tmp_path: Path) -> None:
    class Recorder:
        name = "recorder"
        calls = 0

        def fetch(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            Recorder.calls += 1
            raise AssertionError("nicio încărcare de date")

    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Recorder()])
    with pytest.raises(ValueError, match="--allocation-pct"):
        run_full_analysis("TST.XX", dm, levels=TradeLevels(None, 120.0, 90.0), allocation=0.5, out_dir=tmp_path / "o",
                          copy_prompt=False)
    assert Recorder.calls == 0
