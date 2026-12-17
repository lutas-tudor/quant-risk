"""Etapa A1 (misiunea 4): un singur preț de start P0 pentru TOT — simularea (S0), dimensionarea, R, pragul, EV,
nivelurile de marjă și antetul. Exemplul din review: intrare 202, țintă 240, stop 188, ultimul preț 207,75, cotație
bid 206,12 / ask 206,71 (inventată). Înainte: dimensionarea pornea de la 202, simularea de la 207,75, iar R = 1,63 / P = 37,5%
veneau din 207,75 (amestec). Acum: modul de intrare e explicit când intrarea diferă de piață cu peste 1%:
``market`` = intrare acum (P0 = prețul mediu al cotației sau ultima închidere; execuția plătește jumătatea de spread,
adică ask-ul), ``limit`` = ordin limită (P0 = intrarea; rezultatele sunt condiționate de umplere)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import analyze
from data_manager import DataManager, DataManagerConfig
from i18n import format_value as fv  # formatul afișat (limba română în teste)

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


def run(tmp_path: Path, *extra: str):  # type: ignore[no-untyped-def]
    args = analyze.build_parser().parse_args([
        "SAP.DE", "--target", "240", "--stop", "188", "--capital", "10000", "--risk", "0.01", "--instrument", "cfd",
        "--spread-pct", "0.003", "--financing-rate", "0.07", "--paths", "400", "--horizons", "3m,1y", "--no-replay",
        "--no-sensitivity", "--no-journal", "--no-clipboard", "--out-dir", str(tmp_path), *extra])
    return analyze.run(args, out=lambda _: None)


def entry_price(res) -> float:  # type: ignore[no-untyped-def]
    return res.sizing.notional / res.sizing.shares


def test_entry_far_from_the_market_needs_an_explicit_mode(tmp_path: Path, manager: DataManager) -> None:
    with pytest.raises(ValueError, match="--entry-mode"):
        run(tmp_path, "--entry", "202")  # −2,8% față de 207,75, fără mod: nu se amestecă


def test_entry_close_to_the_market_uses_one_price_for_everything(tmp_path: Path, manager: DataManager) -> None:
    res = run(tmp_path, "--entry", "208.5")  # +0,36%: intrare la piață, P0 = ultima închidere
    p0 = res.simulation.spot
    assert p0 == pytest.approx(LAST)
    assert entry_price(res) == pytest.approx(p0) and res.execution.plan.spot == pytest.approx(p0)
    assert res.start_price == pytest.approx(p0) and res.entry_mode == "market"
    # pierderea la stop (fără costuri) = bugetul de risc: aceeași bază pentru dimensionare și simulare
    assert res.sizing.risk_amount == pytest.approx(100.0, rel=2e-3)
    assert res.execution.planned_loss_at_stop < 100.0 * 1.06  # + costurile la intrare și la ieșire


def test_market_mode_starts_at_the_quote_mid_and_fills_at_the_ask(tmp_path: Path, manager: DataManager) -> None:
    res = run(tmp_path, "--entry", "202", "--entry-mode", "market", "--bid", "206.12", "--ask", "206.71")
    mid = (206.12 + 206.71) / 2
    assert res.simulation.spot == pytest.approx(mid) and entry_price(res) == pytest.approx(mid)
    plan = res.execution.plan
    assert plan.entry_value / plan.units == pytest.approx(206.71, rel=1e-9)  # cumpărarea la piață = ask
    rr = (240 - mid) / (mid - 188)
    assert f"R = {fv(rr, '.2f')}" in res.prompt and "R = 1,63" not in res.prompt
    assert any("intrarea dată (202,00 EUR) nu e folosită" in n for n in res.notices)


def test_limit_mode_starts_at_the_limit_price_and_is_conditional_on_the_fill(tmp_path: Path,
                                                                             manager: DataManager) -> None:
    res = run(tmp_path, "--entry", "202", "--entry-mode", "limit")
    assert res.simulation.spot == pytest.approx(202.0) and entry_price(res) == pytest.approx(202.0)
    assert res.entry_mode == "limit"
    assert any("condiționate de umplerea ordinului limită la 202,00 EUR" in n for n in res.notices)
    assert "R = 2,71" in res.prompt  # (240 − 202) / (202 − 188)
    assert res.sizing.risk_amount == pytest.approx(100.0, rel=2e-3)


def test_a_buy_limit_above_the_market_is_refused(tmp_path: Path, manager: DataManager) -> None:
    with pytest.raises(ValueError, match="se execută imediat"):
        run(tmp_path, "--entry", "215", "--entry-mode", "limit")


def test_the_start_basis_is_written_in_report_and_prompt(tmp_path: Path, manager: DataManager) -> None:
    res = run(tmp_path, "--entry", "202", "--entry-mode", "limit")
    html = res.html_path.read_text(encoding="utf-8")
    for text in (res.prompt, html):
        assert "Prețul de start (S0) al simulării: 202,00" in text
        assert "ordin limită" in text
