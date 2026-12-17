"""Misiunea 36 (E4): S2 + K3 din auditul M34 — garda „majoritatea tranzacțiilor expiră”.

Peste ``expectancy.EXPIRY_NO_COMPARE`` (50%) din tranzacții expiră la orizont fără țintă și fără stop, iar pragul de
echilibru L / (W + L) ține seama doar de ieșirile la țintă și la stop: comparația P(țintă înainte de stop) cu pragul
nu mai spune nimic. Cifrele-cheie, consola și „Pe scurt” aveau garda (misiunea 15); „Ce trebuie să fie adevărat” (K3)
și sensibilitatea (S2) comparau totuși. Aceeași funcție peste tot (``expectancy.mostly_expires``). Fără cifre noi.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import i18n
from data_manager import DataManager, DataManagerConfig
import expectancy as ex
from expectancy import EXPIRY_NO_COMPARE, expectancy
from instrument import InstrumentConfig, fmt_pct
from pipeline import build_configs, run_full_analysis
from prompt_generator import PromptConfig
from sensitivity import sensitivity_lines
from sizing import TradeLevels


class Provider:
    name = "synthetic"

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        idx = pd.bdate_range("2019-01-01", "2026-10-30")
        c = np.exp(np.cumsum(np.random.default_rng(11).normal(0.0002, 0.014, len(idx))))
        c = c / c[-1] * 100.0
        df = pd.DataFrame({"Open": c, "High": c * 1.006, "Low": c * 0.994, "Close": c, "Adj Close": c,
                           "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """Același setup (țintă +15%, stop −7%): la 1m majoritatea tranzacțiilor expiră, la 1y nu."""
    tmp = tmp_path_factory.mktemp("expiry")
    dm = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [Provider()])
    out = {}
    for focus in ("1m", "1y"):
        sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1m": 1 / 12, "1y": 1.0}, n_paths=500,
                                          seed=5)
        out[focus] = run_full_analysis(
            "TST.DE", dm, levels=TradeLevels(100.0, 115.0, 93.0), capital=10_000.0, sim_config=sim_cfg,
            risk_config=risk_cfg, out_dir=tmp / focus, copy_prompt=False, sensitivity=True, replay=False,
            instrument=InstrumentConfig("cfd", spread_pct=0.001, financing_annual_rate=0.07),
            prompt_config=PromptConfig(focus_horizon=focus))
    return out


def _h(res, label):  # type: ignore[no-untyped-def]
    return expectancy(res.simulation, res.execution).get(label)


def test_the_guard_is_one_function() -> None:
    assert ex.mostly_expires(EXPIRY_NO_COMPARE + 0.001) and not ex.mostly_expires(EXPIRY_NO_COMPARE)
    assert not ex.mostly_expires(None)


def test_the_setup_mostly_expires_at_1m_but_not_at_1y(runs) -> None:  # type: ignore[no-untyped-def]
    assert _h(runs["1m"], "1m").mostly_expires and not _h(runs["1y"], "1y").mostly_expires


def test_k3_must_be_true_does_not_compare_when_most_trades_expire(runs) -> None:  # type: ignore[no-untyped-def]
    res = runs["1m"]
    h = _h(res, "1m")
    compared = i18n.t("run_header.must.threshold", horizon="1m", threshold=fmt_pct(h.threshold_net),
                      p=fmt_pct(h.prob_target_first), drift=i18n.t("run_header.drift_short.zero"))
    text = "\n".join(map(str, res.must_be_true))
    assert str(compared) not in text
    assert fmt_pct(h.prob_expiry) in text and "expir" in text
    assert str(compared) not in res.prompt  # același text în prompt


def test_k3_must_be_true_still_compares_when_most_trades_resolve(runs) -> None:  # type: ignore[no-untyped-def]
    res = runs["1y"]
    h = _h(res, "1y")
    compared = i18n.t("run_header.must.threshold", horizon="1y", threshold=fmt_pct(h.threshold_net),
                      p=fmt_pct(h.prob_target_first), drift=i18n.t("run_header.drift_short.zero"))
    assert str(compared) in "\n".join(map(str, res.must_be_true))


def test_s2_sensitivity_does_not_compare_when_most_trades_expire(runs) -> None:  # type: ignore[no-untyped-def]
    lines = "\n".join(sensitivity_lines(runs["1m"].sensitivity, "1m"))
    for verdict in ("sensitivity.sensitivity_lines.setup_ul_e", "sensitivity.sensitivity_lines.setup_ul_e_2"):
        assert str(i18n.t(verdict)) not in lines, verdict
    assert "expir" in lines
    yearly = "\n".join(sensitivity_lines(runs["1y"].sensitivity, "1y"))
    assert any(str(i18n.t(k)) in yearly for k in ("sensitivity.sensitivity_lines.setup_ul_e",
                                                   "sensitivity.sensitivity_lines.setup_ul_e_2")) or \
        "peste prag în scenariile" in yearly


def test_s2_scenario_expiry_is_the_same_figure_as_the_key_figures(runs) -> None:  # type: ignore[no-untyped-def]
    """Cu deriva zero, scenariul „zero” refolosește traiectoriile principale: aceeași P(expirare) ca cifrele-cheie."""
    res = runs["1m"]
    row = res.sensitivity.row("zero", "1m")
    assert row.prob_expiry == pytest.approx(_h(res, "1m").prob_expiry, abs=1e-12)
