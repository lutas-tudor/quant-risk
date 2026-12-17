"""Misiunea 39 (E3): ce spun textele despre gap-uri, Open și „exact la nivel” = ce face codul, pe fiecare model și mod.

Bootstrap-ul cu excursii eșantionate (implicit, când datele au High/Low) verifică nivelurile pe Open / High / Low ale zilei
eșantionate și iese la Open dacă ziua deschide dincolo de nivel; textele spuneau „doar în istoric”, „exact la nivel”.
"""
from __future__ import annotations

import dataclasses
import html
import inspect
import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import i18n
import level_modes
import levels_text
import scan
import services
import simulation
from broker import load_broker
from data_manager import DataManager, DataManagerConfig
from instrument import EXIT_STOP, EXIT_TARGET, InstrumentConfig, build_plan, make_path_hook, summarize_execution
from pipeline import build_configs, run_full_analysis
from repo_layout import public_doc
from simulation import SimulationConfig, Simulator
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]
#: Frazele false (toate cataloagele, în orice cheie).  # i18n: date
OLD = {"ro": r"doar în istoric|ieșirile intraday simulate sunt exact la nivel|gap-urile peste nivel intră doar în|"  # i18n: date
             r"pod brownian în simulare, High/Low în istoric",  # i18n: date
       "en": r"history only|only in the history|simulated intraday exits are exactly|gaps through a level only enter|"
             r"Brownian bridge in the simulation, High/Low in the history"}


def gap_frame(n: int = 900, seed: int = 5, real: bool = True) -> pd.DataFrame:
    """Serie cu gap-uri de deschidere mari (Open-ul sare des peste nivel)."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n)
    g, d = rng.normal(0, 0.011, n), rng.normal(0, 0.010, n)
    close = 100 * np.exp(np.cumsum(g + d))
    op = np.r_[100.0, close[:-1]] * np.exp(g)
    hi = np.maximum(op, close) * np.exp(np.abs(rng.normal(0, 0.004, n)))
    lo = np.minimum(op, close) * np.exp(-np.abs(rng.normal(0, 0.004, n)))
    if not real:
        op = hi = lo = close
    return pd.DataFrame({"Open": op, "High": hi, "Low": lo, "Close": close, "Adj Close": close, "Volume": 1e6}, index=idx)


def run(models: tuple[str, ...] = ("gbm", "bootstrap", "garch"), excursion: str = "sampled", mode: str = "intraday",
        real: bool = True) -> tuple[Any, Any]:
    f = gap_frame(real=real)
    s0 = float(f["Close"].iloc[-1])
    lv = TradeLevels(None, s0 * 1.06, s0 * 0.95)
    plan, _ = build_plan(InstrumentConfig("shares"), s0, lv, 252, capital=10_000.0, units=50.0)
    cfg = SimulationConfig(n_paths=400, seed=1, horizons={"3m": 0.25}, levels_mode=mode, models=models,
                           bootstrap_excursion=excursion)
    return Simulator(cfg).run(f, lv, path_hook=make_path_hook(plan)), plan


def gap_share(sim: Any, plan: Any, model: str) -> float:
    """Ponderea ieșirilor la țintă / stop care NU sunt exact la nivel."""
    o = sim.models[model].path_outputs["3m"]
    at = (o["exit_code"] == EXIT_STOP) | (o["exit_code"] == EXIT_TARGET)
    level = np.where(o["exit_code"] == EXIT_STOP, plan.stop_ratio, plan.target_ratio)
    return float((np.abs(o["exit_ratio"] - level)[at] > 1e-12).mean())


def call(fn: Any, *args: Any, **kw: Any) -> str:
    """Parametrii noi sunt dați doar dacă funcția îi are (roșu înainte de reparație, fără TypeError)."""
    return str(fn(*args, **{k: v for k, v in kw.items() if k in inspect.signature(fn).parameters}))


def texts(sim: Any) -> dict[str, str]:
    rows = [level_modes.ModeRow("3m", (0.4, 0.5, 0.4), (0.41, 0.52, 0.4), 0.0, 0.0)]
    lines = level_modes.mode_lines(rows, "3m", **({"sim": sim} if "sim" in inspect.signature(
        level_modes.mode_lines).parameters else {}))
    return {"note": call(levels_text.simulation_note, "intraday", sim=sim),
            "exit": call(levels_text.net_table_note, "intraday", sim=sim),
            "stop": call(levels_text.stop_exit_short, "intraday", sim=sim),
            "ev": str(lines[1]), "touches": str(lines[-1])}


@pytest.fixture(scope="module")
def sims() -> dict[str, Any]:
    return {"both": run(), "bridge": run(excursion="bridge"), "no_hl": run(real=False),
            "gbm_garch": run(models=("gbm", "garch")), "bootstrap": run(models=("bootstrap",)), "close": run(mode="close")}


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_no_text_denies_the_opens_of_the_bootstrap(lang: str, sims: dict[str, Any]) -> None:
    sim, plan = sims["both"]
    assert gap_share(sim, plan, "bootstrap") > 0.1  # martorul: bootstrap-ul cu excursii eșantionate iese la Open
    assert gap_share(sim, plan, "gbm") == gap_share(sim, plan, "garch") == 0.0  # podul brownian: exact la nivel
    data = json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    assert not [k for k, v in data.items() if re.search(OLD[lang], v)]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_lines_say_what_each_model_does(lang: str, sims: dict[str, Any]) -> None:
    with i18n.using(lang):
        both = texts(sims["both"][0])
        for name, text in both.items():
            assert "bootstrap" in text.lower() and "Open" in text, (name, text)
        for name in ("note", "exit", "stop", "touches"):
            assert "GBM" in both[name] and "GARCH" in both[name], (name, both[name])
        only = texts(sims["bootstrap"][0])
        for name, text in only.items():
            assert "Open" in text and "brown" not in text.lower() and "GBM" not in text, (name, text)
        for case in ("bridge", "no_hl", "gbm_garch"):
            sim, plan = sims[case]
            assert all(gap_share(sim, plan, m) == 0.0 for m in sim.models), case  # fără Open în simulare
            for name, text in texts(sim).items():
                assert "bootstrap" not in text.lower(), (case, name, text)
                if name != "stop":  # „stop” vorbește și despre rejucare
                    assert "Open" not in text, (case, name, text)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_what_the_gaps_do_to_the_threshold(lang: str, sims: dict[str, Any]) -> None:
    def reports(case: str) -> tuple[Any, dict[str, Any]]:
        sim, plan = sims[case]
        each = {m: summarize_execution({m: r}, plan, sim.config.horizon_steps()) for m, r in sim.models.items()}
        return summarize_execution(sim.models, plan, sim.config.horizon_steps()), each

    close, each = reports("close")  # pe închideri: la toate modelele
    assert all(abs(r.threshold_at("3m") - r.threshold.net) > 1e-6 for r in each.values())
    both, each = reports("both")  # intraday: doar la bootstrap; pragul afișat = mediana modelelor, fără gap-uri
    assert abs(each["bootstrap"].threshold_at("3m") - both.threshold.net) > 1e-6
    assert both.threshold_at("3m") == pytest.approx(both.threshold.net, abs=1e-9)
    with i18n.using(lang):
        text = str(levels_text.threshold_scope("close"))
        assert ("intră și în prag" if lang == "ro" else "also enter the threshold") in text, text  # i18n: date
        text = str(levels_text.threshold_scope("intraday"))
        assert ("intră în pragul lui" if lang == "ro" else "enter its own threshold") in text, text  # i18n: date
        # condițional: textul e același și fără bootstrap sau fără excursii eșantionate (revizuirea globală)
        assert ("la bootstrap-ul cu excursii eșantionate" if lang == "ro" else "with the bootstrap on sampled excursions") in text  # i18n: date
        assert ("mediana modelelor" if lang == "ro" else "the median across models") in text, text  # i18n: date
        for key in ("basis.basis_lines.pragul_de_echilibru_dupa_costuri", "expectancy.threshold_sentence.pragul_de_echilibru_2"):
            raw = i18n.catalog(lang)[key]
            assert ("exact la niveluri" if lang == "ro" else "exactly at the levels") in raw, (key, raw)  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_new_texts_are_true_for_weekly_bars_and_partial_data(lang: str) -> None:
    """Bara eșantionată (nu „ziua”: datele pot fi săptămânale); scanarea spune regula de 50% a excursiilor."""
    cat = i18n.catalog(lang)
    keys = [k for k in cat if k.endswith(("intraday_both", "intraday_sampled", "intraday_bootstrap", "_open", "atingerile_both",
                                          "atingerile_sampled")) and k.startswith(("levels_text.", "level_modes.mode_lines"))]
    assert len(keys) == 11
    for k in keys + ["level_modes.closeout_mode_lines.start_sampled"]:  # și textul E1 (revizuirea globală)
        assert not re.search(r"zilei eșantionate|ziua (eșantionată )?deschide|sampled day|day sampled|the day opens", cat[k]), (k, cat[k])  # i18n: date
    for k in ("levels_text.scan_note.intraday_bootstrap", "levels_text.scan_exit.intraday_bootstrap"):
        assert ("cel puțin jumătate" if lang == "ro" else "at least half") in cat[k]  # i18n: date


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_bar_that_opens_beyond_the_target_is_not_called_a_stop(lang: str) -> None:
    """Open ≥ țintă și Low ≤ stop: codul iese la țintă, la Open; textele spun „altfel” înaintea regulii „se numără stopul”."""
    op, lo, hi = np.array([[0.07]]), np.array([[-0.06]]), np.array([[0.08]])
    touch = simulation.Simulator._touches(np.array([[1.0]]), 1.05, 0.95, 0.0004, None, None, {"open": op, "low": lo, "high": hi})
    assert touch["target"][0, 0] and not touch["stop"][0, 0]
    cat = i18n.catalog(lang)
    word = "altfel, " if lang == "ro" else "otherwise"
    for key in ("levels_text.methodology.tinta_stop_se_verifica_intraday", "levels_text.replay_exit.iesire_cand_high_low_ul"):
        assert word in cat[key], (key, cat[key])


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_scan_notes_follow_the_models(lang: str) -> None:
    with i18n.using(lang):
        for models, has in ((("gbm", "bootstrap", "garch"), True), (("gbm", "garch"), False)):
            s = scan.ScanSettings(models=models, target_pct=0.1, stop_pct=0.05,
                                  instrument=InstrumentConfig("cfd", spread_pct=0.002))
            for text in (scan._levels_note(s), scan._instrument_note(s)):
                assert ("bootstrap" in text.lower()) is has and ("Open" in text) is has, text
            text = scan._instrument_note(dataclasses.replace(s, broker=load_broker("example", ROOT / "brokers")))  # cu profil
            assert ("bootstrap" in text.lower()) is has and ("Open" in text) is has, text
        s = scan.ScanSettings(levels_mode="close", target_pct=0.1)
        assert "Open" not in scan._levels_note(s)


def test_the_documents_say_the_same() -> None:
    limits = " ".join(public_doc("docs/LIMITATIONS.md").read_text(encoding="utf-8").split())
    assert "appear only in the history" not in limits
    tehnic = " ".join((ROOT / "docs" / "TEHNIC.md").read_text(encoding="utf-8").split())
    assert "ieșirea e EXACT la stop" not in tehnic  # i18n: date


class Prices:
    name = "ohlc"

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        f = gap_frame(1500)
        return f if start is None else f[f.index >= start]


def test_the_report_and_the_prompt_of_another_language_agree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Analiză întreagă (bootstrap pe Open eșantionat): raport român, prompt englez, aceleași fapte, nicio frază veche."""
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Prices()])
    spot = float(manager.load("TXT.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25}, n_paths=300, levels_mode="intraday")
    res = run_full_analysis("TXT.DE", manager, levels=TradeLevels(spot, spot * 1.06, spot * 0.95), capital=10_000,
                            sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / "rep", copy_prompt=False,
                            prompt_lang="en", archive=False,
                            instrument=InstrumentConfig("cfd", spread_pct=0.002, financing_annual_rate=0.07))
    page = html.unescape(re.sub(r"<[^>]+>", " ", res.html_path.read_text(encoding="utf-8")))
    page, prompt = " ".join(page.split()), " ".join(res.prompt.split())
    assert not re.search(OLD["ro"], page) and not re.search(OLD["en"], prompt)
    assert res.execution.stats["bootstrap"]["3m"].mean_stop_slippage > 0  # cifra e în tabel, deci textul o explică
    assert res.execution.stats["gbm"]["3m"].mean_stop_slippage == pytest.approx(0.0, abs=1e-12)
    for text, words in ((page, ("la GBM și GARCH", "Open-ul barei eșantionate")),  # i18n: date
                        (prompt, ("for GBM and GARCH", "the Open of the sampled bar"))):
        assert all(w in text for w in words), words
    assert "la GBM și GARCH" not in prompt  # i18n: date
    # secțiunea „intraday vs pe închideri”: exact liniile cu raportul simulării, pe fiecare suprafață (revizuirea globală)
    rows = level_modes.mode_rows(res.simulation, res.execution, res.execution_close)

    def told(lang: str, sim: Any = None) -> list[str]:
        with i18n.using(lang):
            return [" ".join(str(x).split()) for x in level_modes.mode_lines(rows, "3m", sim)]
    with i18n.using("ro"):
        summary = [" ".join(str(x).split()) for x in services.summarize_result(res, "3m")["mode_lines"]]
    for k in (1, -1):  # linia EV și cea a atingerilor: cu raportul simulării, nu fraza fără Open
        right, wrong = told("ro", res.simulation)[k], told("ro")[k]
        assert right != wrong and right in page and wrong not in page and right in summary and wrong not in summary
        assert told("en", res.simulation)[k] in prompt and told("en")[k] not in prompt
