"""Misiunea 36 (E8): două mărunțișuri din ``out/m35_de_decis.md``, acceptate de autor.

1. Tabelul analizei în lot („Analizează toate”) nu marca rândurile analizate înaintea unei editări: acum rândul
   devine „vechi” cu aceeași amprentă a parametrilor ca analiza aleasă (misiunea 35, A1). AppTest, date sintetice.
2. „Pe scurt” la o expunere dată sub prețul unei unități spunea „cu riscul și capitalul date, cantitatea iese 0”;
   cauza reală e expunerea dată. Doar text; fără cifre.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import simulation  # noqa: E402
import test_streamlit_app  # noqa: E402
from alerts import BLOCKS  # noqa: E402
from data_manager import DataManager, DataManagerConfig  # noqa: E402
from instrument import InstrumentConfig  # noqa: E402
from pipeline import build_configs, run_full_analysis  # noqa: E402
from sizing import TradeLevels  # noqa: E402
from store import Store  # noqa: E402
from test_streamlit_app import FAST, run_app, settle  # noqa: E402

env = test_streamlit_app.env


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setitem(services.SPEED_PATHS, "precis", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


# --------------------------------------------------------------------------- #
# 1. Tabelul analizei în lot
# --------------------------------------------------------------------------- #
def _batch_results(at) -> list[str]:  # type: ignore[no-untyped-def]
    col = i18n.t("col.result")
    return [v for df in at.dataframe if col in df.value.columns for v in df.value[col].tolist()]


def test_batch_rows_turn_outdated_after_an_edit(env: dict[str, Path]) -> None:
    store = Store(env["data"] / "watchlist.sqlite")
    p = env["prices"]["SAP.DE"]  # type: ignore[index]
    item = services.add_item(store, "SAP.DE", "shares", None, p * 1.2, p * 0.9, "", "now")
    at = run_app()
    at.button(key="analysis_run_now").click().run()
    settle(at)
    assert not at.exception, [e.value for e in at.exception]
    analyzed, outdated = i18n.t("app.page_analysis.analyzed"), i18n.t("app.page_analysis.batch_outdated")
    assert _batch_results(at) == [analyzed]
    at.run()
    assert _batch_results(at) == [analyzed]  # fără editare: rămâne „analizat”
    store.update_item(item.id, target=round(p * 1.3, 2))  # ce scrie „Salvează modificările” din „Listă”
    at.run()
    assert _batch_results(at) == [outdated]


# --------------------------------------------------------------------------- #
# 2. „Pe scurt”: expunerea dată sub prețul unei unități
# --------------------------------------------------------------------------- #
class Provider:
    name = "synthetic"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2019-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(11).normal(0.0002, 0.014, len(idx))))
        c = c / c[-1] * 100.0
        df = pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": c,
                           "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def _run(tmp: Path, levels: TradeLevels, **kw):  # type: ignore[no-untyped-def]
    dm = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [Provider()])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, seed=5)
    return run_full_analysis("TST.XX", dm, levels=levels, capital=10_000.0, sim_config=sim_cfg, risk_config=risk_cfg,
                             out_dir=tmp / "o", copy_prompt=False, sensitivity=False, replay=False,
                             instrument=InstrumentConfig("shares", spread_pct=0.001, fractional_shares=False), **kw)


@pytest.mark.parametrize("case", ["stop_notional", "no_stop_allocation"])
def test_plain_summary_names_the_given_exposure_as_the_cause(tmp_path: Path, case: str) -> None:
    if case == "stop_notional":
        res = _run(tmp_path, TradeLevels(None, 115.0, 93.0), notional=40.0)  # 40 EUR < prețul unei acțiuni (~100)
    else:
        res = _run(tmp_path, TradeLevels(None, 115.0, None), allocation=0.004)  # 40 EUR din 10.000
    blocked = [a for a in res.alerts.items if a.severity == BLOCKS]
    assert blocked and blocked[0].key == "zero_position_explicit", [a.key for a in blocked]
    reason = i18n.t("plain.blocked_reason.zero_position_explicit")
    assert any(str(reason) in s for s in res.plain_summary.sentences), res.plain_summary.sentences
    assert not any(str(i18n.t("plain.blocked_reason.zero_position")) in s for s in res.plain_summary.sentences)


def test_risk_sizing_to_zero_keeps_the_old_reason(tmp_path: Path) -> None:
    """Dimensionarea după risc (fără expunere dată) care iese 0 păstrează motivul de până acum."""
    res = _run(tmp_path, TradeLevels(None, 115.0, 93.0), risk_fraction=0.0001)  # 1 EUR de risc < 7 EUR pe acțiune
    blocked = [a for a in res.alerts.items if a.severity == BLOCKS]
    assert blocked and blocked[0].key == "zero_position"


# --------------------------------------------------------------------------- #
# Revizuirea M36 (r6): pagina „Feedback” în ediția publică (fără generarea pachetului)
# --------------------------------------------------------------------------- #
def test_r6_the_public_feedback_page_has_no_pack_button(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_edition", "public")
    at = run_app()
    assert not at.exception, [e.value for e in at.exception]
    assert not any(b.label == "Generează pachetul de feedback" for b in at.button)
    assert any("deschide un issue" in i.value for i in at.info)
    monkeypatch.setattr(i18n, "_edition", "pilot")
    at = run_app()
    assert any(b.label == "Generează pachetul de feedback" for b in at.button)  # pilotul: ca înainte
