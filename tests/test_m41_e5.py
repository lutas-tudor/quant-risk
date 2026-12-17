"""Misiunea 41 (E5): ``test_journal::test_scan_journals_only_with_flag`` pica uneori în suita completă („jurnalul gol”).

Cauza (reprodusă determinist): scanarea trece prin garda de memorie (``simulation.check_memory``, orizontul implicit 2y);
sub încărcare, cu sub ~0,5 GB liberi, ambele simboluri ajung la „Sărite”, deci nimic nu se scrie în jurnal. Produsul
face ce trebuie; testul nu fixa memoria liberă, ca celelalte teste ale scanării. 30 de rulări izolate: 30 trecute.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import simulation
import test_journal


def test_the_scan_journal_test_does_not_depend_on_the_free_memory(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 300.0)  # ca sub încărcarea suitei complete
    test_journal.test_scan_journals_only_with_flag(tmp_path)
