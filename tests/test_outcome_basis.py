"""Etapa A2 (misiunea 4): baza fiecărei mărimi. EV net = Σ P(rezultat) · P&L mediu(rezultat) peste rezultatele țintă,
stop, orizont (expirare) și închidere forțată; pragul de echilibru folosește ACELEAȘI costuri ca EV (P&L-ul mediu
simulat al ieșirilor la țintă și la stop, cu swap-ul acumulat până la ieșire), deci EV(p_BE) = 0. Înainte, pragul
folosea ieșirea exactă la niveluri FĂRĂ finanțare, iar EV-ul o includea."""

from __future__ import annotations

from pathlib import Path

import pytest

import analyze
from data_manager import DataManager, DataManagerConfig
from expectancy import expectancy
from tests.test_start_price import Provider, run


@pytest.fixture()
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DataManager:
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: dm)
    return dm


def outcomes(s) -> list[tuple[float, float]]:  # type: ignore[no-untyped-def]
    return [(s.prob_exit_target, s.mean_pnl_target), (s.prob_exit_stop, s.mean_pnl_stop),
            (s.prob_exit_horizon, s.mean_pnl_horizon), (s.prob_closeout or 0.0, s.mean_pnl_closeout)]


def test_ev_is_the_sum_over_outcomes(tmp_path: Path, manager) -> None:  # type: ignore[no-untyped-def]
    res = run(tmp_path, "--entry", "208")
    for by_h in res.execution.stats.values():
        for s in by_h.values():
            parts = outcomes(s)
            assert sum(p for p, _ in parts) == pytest.approx(1.0, abs=1e-12)
            assert s.ev_eur == pytest.approx(sum(p * (m or 0.0) for p, m in parts), rel=1e-9, abs=1e-9)
            costs = s.mean_cost_spread + s.mean_financing + s.mean_cost_other
            assert s.mean_gross - costs == pytest.approx(s.ev_eur, rel=1e-9, abs=1e-9)  # liniile de cost


def test_threshold_uses_the_same_costs_as_ev(tmp_path: Path, manager) -> None:  # type: ignore[no-untyped-def]
    res = run(tmp_path, "--entry", "208")
    exp = expectancy(res.simulation, res.execution)
    for h in exp.horizons:
        per_model = []
        for by_h in res.execution.stats.values():
            s = by_h[h.horizon]
            win, loss = s.mean_pnl_target, -s.mean_pnl_stop
            p = loss / (win + loss)
            assert p * win - (1 - p) * loss == pytest.approx(0.0, abs=1e-9)  # EV(p_BE) = 0 pe rezultatele rezolvate
            per_model.append(p)
        assert h.threshold_net == pytest.approx(sorted(per_model)[1])  # mediana celor trei modele
    # cu finanțare (CFD 7%/an), pragul la 1y e peste cel fără finanțare (ieșirea exactă la niveluri)
    assert exp.get("1y").threshold_net > exp.threshold.net


@pytest.mark.slow
def test_report_and_prompt_state_the_basis_and_the_outcome_table(tmp_path: Path, manager) -> None:  # type: ignore[no-untyped-def]
    res = run(tmp_path, "--entry", "208")
    html = res.html_path.read_text(encoding="utf-8")
    for text in (res.prompt, html):
        assert "Baza calculului" in text
        assert "aceleași costuri ca EV" in text
        for head in ("P(țintă)", "P(stop)", "P(orizont)", "P&amp;L mediu la țintă" if text is html else "P&L mediu la țintă",
                     "Spread (mediu, EUR)", "Swap / finanțare (medie, EUR)"):  # M27: moneda în antet
            assert head in text, head
