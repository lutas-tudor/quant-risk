"""Consistența textelor cu metoda de verificare a țintei/stopului (``levels_text``).

Raportul, promptul și consola sunt generate în ambele moduri (pe date sintetice cu OHLC reale) și verificate în trei
feluri: (1) frazele INTERZISE per mod nu apar nicăieri; (2) în afara secțiunii de comparație „intraday vs pe închideri”
nu apare deloc cealaltă metodă („pe închideri” în modul intraday, „intraday” în modul pe închideri); (3) frazele
centrale ale metodei efective chiar apar (tabelul simulărilor, tabelul net, rejucarea, limitările, metodologia).
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import analyze
import levels_text
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from sizing import TradeLevels

COMPARISON_HEADING = "Ținta și stopul: intraday vs pe închideri"

#: Fraze care afirmă metoda „pe închideri” — interzise când metoda efectivă e intraday.
FORBIDDEN = {
    "intraday": ["nu intraday", "se verifică pe închideri", "se măsoară pe închideri", "(pe închideri)",
                 "ieșire la prima închidere dincolo", "gap inclus", "ținta/stopul: pe închideri",
                 "metoda folosită: pe închideri", "verificate doar pe închideri", "doar pe închideri (nu și",
                 "gap-urile peste nivel intră", "închiderea forțată cfd se verifică la închideri"],  # misiunea 38 (E2)
    #: Fraze care afirmă metoda intraday — interzise când metoda efectivă e pe închideri.
    "close": ["pod brownian", "podului brownian", "(intraday)", "se verifică intraday", "verificate intraday",
              "ținta/stopul: intraday", "metoda folosită: intraday", "exact la nivel când e atins", "brownian sau High/Low"],
}
#: Cealaltă metodă, căutată în afara secțiunii de comparație.
OTHER_METHOD = {"intraday": "pe închideri", "close": "intraday"}


class OhlcProvider:
    name = "ohlc"

    def fetch(self, symbol, start, end, interval):
        rng = np.random.default_rng(5)
        idx = pd.bdate_range("2018-01-01", periods=1700)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, len(idx))))
        prev = np.r_[close[0], close[:-1]]
        open_ = prev * np.exp(rng.normal(0, 0.004, len(idx)))
        high = np.maximum(np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.007, len(idx)))), close)
        low = np.minimum(np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.007, len(idx)))), close)
        df = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Adj Close": close,
                           "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


@pytest.fixture(scope="module")
def outputs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    """Raportul (text), promptul și consola, pentru fiecare mod."""
    tmp = tmp_path_factory.mktemp("levels_text")
    manager = DataManager(DataManagerConfig(cache_dir=tmp / "cache"), [OhlcProvider()])
    spot = float(manager.load("TXT.DE").frame["Adj Close"].iloc[-1])
    out: dict[str, dict[str, Any]] = {}
    for mode in ("intraday", "close"):
        sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300,
                                          levels_mode=mode)
        res = run_full_analysis(
            "TXT.DE", manager, levels=TradeLevels(spot, spot * 1.15, spot * 0.92), capital=10_000, sim_config=sim_cfg,
            risk_config=risk_cfg, out_dir=tmp / mode, copy_prompt=False,
            instrument=InstrumentConfig("cfd", spread_pct=0.002, financing_annual_rate=0.07),
        )
        assert res.replay is not None and res.replay.levels_mode == mode
        out[mode] = {"html": html_text(res.html_path.read_text(encoding="utf-8")), "prompt": res.prompt,
                     "sim": res.simulation}
    return out


def html_text(page: str) -> str:
    """Textul vizibil al raportului, cu titlurile ``<h2>`` păstrate ca „## …” (pentru împărțirea pe secțiuni)."""
    page = re.sub(r"<style>.*?</style>", " ", page, flags=re.S)
    page = re.sub(r"<h2>(.*?)</h2>", lambda m: f"\n## {m.group(1)}\n", page, flags=re.S)
    page = re.sub(r"<(li|p|tr|div)[^>]*>", "\n", page)
    return html.unescape(re.sub(r"<[^>]+>", " ", page))


def without_comparison(text: str) -> str:
    """Textul fără secțiunea de comparație „intraday vs pe închideri” (singura care le numește pe amândouă)."""
    parts = re.split(r"(?m)^## ", text)
    kept = [p for p in parts if not p.startswith(COMPARISON_HEADING)]
    assert len(kept) == len(parts) - 1, "secțiunea de comparație lipsește"
    return "## ".join(kept)


@pytest.mark.parametrize("mode", ["intraday", "close"])
@pytest.mark.parametrize("kind", ["html", "prompt"])
def test_no_phrase_contradicts_the_method(outputs: dict[str, dict[str, str]], mode: str, kind: str) -> None:
    text = outputs[mode][kind]
    low = text.lower()
    found = [p for p in FORBIDDEN[mode] if p.lower() in low]
    assert not found, f"{kind} ({mode}): fraze care contrazic metoda: {found}"
    rest = without_comparison(text).lower()
    other = OTHER_METHOD[mode]
    hits = [m.start() for m in re.finditer(re.escape(other), rest)]
    context = [rest[max(0, i - 80):i + 80] for i in hits[:3]]
    assert not hits, f"{kind} ({mode}): „{other}” în afara secțiunii de comparație: {context}"


@pytest.mark.parametrize("mode", ["intraday", "close"])
def test_central_method_phrases_are_present(outputs: dict[str, dict[str, Any]], mode: str) -> None:
    page, prompt, sim = outputs[mode]["html"], outputs[mode]["prompt"], outputs[mode]["sim"]
    flat = " ".join(page.split())
    assert levels_text.methodology(mode) in flat  # „Metodologie și limite”
    assert levels_text.net_table_note(mode, sim) in flat  # introducerea tabelului net
    assert levels_text.replay_exit(mode) in flat  # setup-ul rejucării
    assert f"între modele {levels_text.qualifier(mode)}." in flat  # „Ce spun simulările”
    assert levels_text.label(mode) in flat  # antetul
    assert levels_text.simulation_note(mode, sim) in prompt  # rândul de lângă tabelul simulărilor
    assert levels_text.limitation(mode) in prompt  # „Limitările modelului”
    assert levels_text.net_table_note(mode, sim) in prompt
    assert levels_text.replay_exit(mode) in prompt


@pytest.mark.slow
@pytest.mark.parametrize("mode", ["intraday", "close"])
def test_console_follows_the_method(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str], mode: str) -> None:
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [OhlcProvider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    p = float(manager.load("TXT.DE").frame["Adj Close"].iloc[-1])
    assert analyze.main(["TXT.DE", "--entry", f"{p:.2f}", "--target", f"{p * 1.15:.2f}", "--stop", f"{p * 0.92:.2f}",
                         "--capital", "10000", "--instrument", "cfd", "--spread-pct", "0.002", "--paths", "200",
                         "--horizons", "1y", "--levels-mode", mode, "--out-dir", str(tmp_path), "--no-clipboard",
                         "--no-journal", "--no-sensitivity"]) == 0
    out = capsys.readouterr().out
    assert f"Ținta/stopul: {levels_text.label(mode)}" in out
    found = [p for p in FORBIDDEN[mode] if p.lower() in out.lower()]
    assert not found, found


def test_texts_differ_per_mode_and_reject_unknown_modes() -> None:
    for fn in (levels_text.simulation_note, levels_text.simulation_exit, levels_text.replay_exit,
               levels_text.limitation, levels_text.methodology, levels_text.scan_note, levels_text.probability_help,
               levels_text.label, levels_text.qualifier, levels_text.threshold_scope):
        assert fn("close") != fn("intraday")
        with pytest.raises(ValueError, match="metodă necunoscută"):
            fn("hourly")
    intraday = " ".join(f("intraday") for f in (levels_text.methodology, levels_text.replay_exit))
    for needed in ("brownian", "High/Low", "la Open", "alunecare", "aceeași bară", "stopul"):
        assert needed in intraday, needed
    assert "gap" in levels_text.methodology("close") and "brownian" not in levels_text.methodology("close")
