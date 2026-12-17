"""Misiunea 43 (E4): ``test_m26_view::test_the_same_with_the_precise_speed`` a picat o dată în suita completă („analiza
precisă nepornită sub încărcare”). Cauza (reprodusă determinist): „precis” = 20.000 de traiectorii trece prin garda de
memorie (``simulation.check_memory``); cu memoria liberă mică (sub încărcarea suitei), analiza e refuzată și nu ajunge în
sesiune. Testul nu fixa memoria liberă (ca testul jurnalului scanării, M41 E5).
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import simulation  # noqa: E402
import test_m26_view  # noqa: E402

env = test_m26_view.env


@pytest.mark.slow
def test_the_precise_view_check_does_not_depend_on_the_free_memory(env: dict[str, Path],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 300.0)  # ca sub încărcarea suitei complete
    test_m26_view.check_new_user_views(env, False, "precis")


def test_every_test_sees_the_same_free_memory() -> None:
    """E4, partea a doua: ~100 de fișiere de test rulau simulări cu memoria liberă REALĂ (garda refuză sub încărcare). Acum
    memoria liberă e fixată pentru toată sesiunea (``conftest.PINNED_FREE_MB``), peste plafonul fix al gărzii."""
    assert simulation.available_memory_mb() == 8000.0
    precise = simulation.SimulationConfig(horizons={"2y": 2.0}, n_paths=20_000)
    assert simulation.check_memory(precise) < simulation.MEMORY_CAP_MB  # „precis” pe 2 ani: niciodată refuzat în teste
