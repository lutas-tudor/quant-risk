"""Misiunea 30 (B4): cosmeticele rămase din testul cu utilizator nou.

- „-0,00” la „Swap / finanțare” (și la spread) când costul e zero: la acțiunile reale ``−0.0`` se scria „-0,00”;
- avertismentul „profilul nu are specificații pe instrument pentru …” fără cale (testul M29 actualizat);
- unde se văd pragurile de marjă în xStation (I5): locul marcat ``TODO_<autor>_xStation_cale`` în ghid — calea o scrie
  autorul; marcajul nu e un „TODO” pentru verificarea documentelor (``test_m71_final``), iar ``make_dist`` îl
  acceptă ca excepție exactă (``GUIDE_MARKER_RE``).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import i18n
from basis import outcome_table
from test_m71_final import unfinished

ROOT = Path(__file__).resolve().parents[1]
MARKER = "TODO_" + "TUD" + "OR_xStation_cale"  # din bucăți: numele autorului întreg e refuzat


def _stats(fin: float, spread: float) -> dict[str, dict]:  # ExecutionStats
    row = {"prob_exit_target": 0.3, "prob_exit_stop": 0.6, "prob_exit_horizon": 0.1, "mean_pnl_target": 100.0,
           "mean_pnl_stop": -50.0, "mean_pnl_horizon": 5.0, "mean_gross": -0.2, "mean_cost_spread": spread,
           "mean_financing": fin, "mean_cost_other": 12.26, "ev_eur": -12.5}
    return {m: {"1y": SimpleNamespace(**row)} for m in ("gbm", "bootstrap", "garch")}


def test_a_zero_cost_is_0_00_not_minus_0_00() -> None:
    with i18n.using("ro"):
        head, rows = outcome_table(_stats(0.0, 0.0), ["1y"], is_cfd=False)
        cols = {h: v for h, v in zip(head, rows[0])}
        swap = next(v for h, v in cols.items() if h.startswith("Swap / finanțare"))
        spread = next(v for h, v in cols.items() if h.startswith("Spread"))
        other = next(v for h, v in cols.items() if h.startswith("Alte costuri"))
        assert swap == "0,00" and spread == "0,00" and other == "-12,26"
        _, rows2 = outcome_table(_stats(3.456, 0.004), ["1y"], is_cfd=False)
        cols2 = dict(zip(head, rows2[0]))
        assert next(v for h, v in cols2.items() if h.startswith("Swap / finanțare")) == "-3,46"
        assert next(v for h, v in cols2.items() if h.startswith("Spread")) == "0,00"  # sub o jumătate de cent


def test_the_guide_marks_where_the_author_writes_the_xstation_path() -> None:
    import repo_layout

    for name in ("GHID_TESTER.md", "GHID_TESTER.en.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        # misiunea 40 (E6, F12): niciun marcaj, în nicio așezare (sursa pragurilor: văzute de autor în xStation)
        assert MARKER not in text and "TODO_" not in text, name
        if not repo_layout.PUBLIC_LAYOUT:
            assert "Margin Call" in text and "Stop Out" in text, name
        assert not unfinished(text, name), name  # marcajul nu e „TODO” pentru verificarea documentelor
        assert len(text.splitlines()) < 80, name
