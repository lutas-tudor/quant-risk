"""Intrarea departe de ultimul preț (misiunea 3, etapa 5a → înlocuită în misiunea 4, etapa A1 de modul de intrare
explicit). Cifrele SAP.DE din exemplul utilizatorului: intrare 202, ultimul preț 207,75, stop 188, capital 10 000,
risc 1%. Înainte: dimensionarea pornea de la 202, simularea de la 207,75, iar pierderea la stop ieșea 145 EUR față de
bugetul de 100 EUR (avertisment). Acum: fără mod → eroare care cere modul; ``limit`` → totul pornește de la 202
(pierderea la stop ≈ bugetul); ``market`` → totul pornește de la 207,75."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
from data_manager import DataManager, DataManagerConfig

LAST = 207.75


class Provider:
    """Prețuri sintetice cu ultima închidere exact 207,75."""

    name = "p"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2019-01-01", periods=1500)
        close = np.exp(np.cumsum(np.random.default_rng(11).normal(0.0002, 0.012, len(idx))))
        close = close / close[-1] * LAST
        return pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                             "Adj Close": close, "Volume": 1e6}, index=idx)


@pytest.fixture()
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DataManager:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: dm)
    return dm


def args(tmp_path: Path, entry: str, *extra: str) -> list[str]:
    return ["SAP.DE", "--entry", entry, "--target", "240", "--stop", "188", "--capital", "10000", "--risk", "0.01",
            "--instrument", "cfd", "--spread-pct", "0.003", "--paths", "200", "--horizons", "3m,1y", "--no-replay",
            "--no-sensitivity", "--no-journal", "--no-clipboard", "--out-dir", str(tmp_path), *extra]


def test_far_entry_without_a_mode_is_refused_with_both_options(tmp_path: Path, manager: DataManager,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    assert analyze.main(args(tmp_path, "202")) == 1
    err = capsys.readouterr().err
    assert "Intrarea 202,00 diferă cu -2,8% de prețul pieței 207,75" in err
    assert "--entry-mode market" in err and "--entry-mode limit" in err


@pytest.mark.slow
def test_limit_order_sizes_and_simulates_from_the_limit(tmp_path: Path, manager: DataManager,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    res = analyze.run(analyze.build_parser().parse_args(args(tmp_path, "202", "--entry-mode", "limit")),
                      out=lambda _: None)
    assert res.simulation.spot == pytest.approx(202.0)
    loss = res.execution.planned_loss_at_stop
    assert 100.0 < loss < 105.0  # bugetul de 100 EUR + spread-ul la intrare și la ieșire (înainte: ~145 EUR)
    notice = next(n for n in res.notices if n.startswith("Ordin limită"))
    assert "condiționate de umplerea ordinului limită la 202,00 EUR" in notice
    assert notice in res.prompt and "Ordin limită: rezultatele sunt condiționate" in res.html_path.read_text(
        encoding="utf-8")
    assert analyze.main(args(tmp_path / "c", "202", "--entry-mode", "limit")) == 0
    assert "Atenție [înșală] A1. Ordin limită" in capsys.readouterr().out  # consola


@pytest.mark.slow
def test_entry_close_to_the_market_needs_no_mode(tmp_path: Path, manager: DataManager) -> None:
    res = analyze.run(analyze.build_parser().parse_args(args(tmp_path, "207")), out=lambda _: None)  # −0,36%
    assert res.entry_mode == "market" and res.simulation.spot == pytest.approx(LAST)
    assert not any(n.startswith(("Ordin limită", "Intrare la piață")) for n in res.notices[:0])
