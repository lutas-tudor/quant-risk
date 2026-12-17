"""Misiunea 38 (E2): ce spun textele despre verificarea închiderii forțate = ce face codul, în fiecare mod.

Raportul intraday spunea „Închiderea forțată CFD se verifică la închideri” (fals din misiunea 4: pragul de marjă e verificat
și între închideri, iar în rejucare pe Low-ul barei).
"""
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import i18n
import level_modes
import levels_text
from instrument import EXIT_CLOSEOUT, EXIT_STOP, EXIT_TARGET, InstrumentConfig, build_plan, execute_paths
from sizing import TradeLevels

ROOT = Path(__file__).resolve().parents[1]
#: Fraza falsă, în ambele limbi.  # i18n: date
OLD = {"ro": r"închider\w* forțat\w*[^.;]{0,40}se verifică la închideri",  # i18n: date
       "en": r"close-out[^.;]{0,40}is checked at the closes"}
NAME = {"ro": "închiderea forțată", "en": "forced close-out"}  # i18n: date


def _plan(target: float | None = 1.30, stop: float | None = 0.75):  # type: ignore[no-untyped-def]
    """CFD cu expunere mare: pragul de marjă e la ~0,864 × prețul de start."""
    cfg = InstrumentConfig("cfd", leverage=5.0, margin_closeout_level=0.5)
    levels = TradeLevels(None, None if target is None else 100.0 * target, None if stop is None else 100.0 * stop)
    plan, _ = build_plan(cfg, 100.0, levels, 252, capital=10_000.0, units=450.0)
    assert plan is not None
    return plan


def _exit(plan, closes, **touch):  # type: ignore[no-untyped-def]
    ratio = np.array([closes], dtype=float)
    arrays = {k: (None if v is None else np.array([v], dtype=float if k in ("low", "open") else bool))
              for k, v in touch.items()}
    out = execute_paths(ratio, plan, {"h": ratio.shape[1]}, arrays or None)["h"]
    return int(out["exit_code"][0]), float(out["exit_ratio"][0])


def _about(text: str, lang: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.;])\s", text) if NAME[lang] in s.lower()]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_intraday_methodology_says_how_the_code_checks_the_close_out(lang: str) -> None:
    plan = _plan()
    # martorul: ce face codul. Pragul atins doar în timpul barei (Low sub el, închiderea peste) închide poziția la prag;
    # o bară deschisă sub prag, la Open; stopul sau ținta atinse în aceeași bară se numără înaintea ei
    x = _exit(plan, [0.95, 1.0], low=[0.80, 0.99], open=[0.97, 0.99], target=None, stop=None)
    assert x[0] == EXIT_CLOSEOUT and 0.85 < x[1] < 0.88
    assert _exit(plan, [0.95, 1.0], low=[0.79, 0.99], open=[0.80, 0.99], target=None, stop=None) == (EXIT_CLOSEOUT, 0.80)
    code, _ = _exit(plan, [0.95, 1.0], low=[0.70, 0.99], open=[0.97, 0.99], target=None, stop=[True, False])
    assert code == EXIT_STOP
    code, _ = _exit(plan, [1.31, 1.0], low=[0.80, 0.99], open=[0.97, 0.99], target=[True, False], stop=None)
    assert code == EXIT_TARGET
    with i18n.using(lang):
        text = " ".join(_about(levels_text.methodology("intraday"), lang))
    assert not re.search(OLD[lang], text.lower()), text
    words = (("în timpul zilei", "între două închideri", "Low", "Open", "se numără stopul sau ținta") if lang == "ro"  # i18n: date
             else ("during the day", "between two closes", "Low", "Open", "the stop or the target is counted"))
    full = str(i18n.tr(lang, "levels_text.methodology.tinta_stop_se_verifica_intraday"))
    for word in words:
        assert word in full, word


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_close_methodology_says_how_the_code_checks_the_close_out(lang: str) -> None:
    plan = _plan()
    assert _exit(plan, [0.70, 1.0]) == (EXIT_CLOSEOUT, 0.70)  # martor: aceeași închidere sub stop și sub prag → forțată
    with i18n.using(lang):
        lines = _about(levels_text.methodology("close"), lang)
    assert lines, "metodologia pe închideri nu spune nimic despre închiderea forțată"
    text = " ".join(lines)
    assert ("numai la închideri" if lang == "ro" else "only at the closes") in text  # i18n: date
    assert "Low" not in text


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_no_catalog_text_says_that_the_close_out_is_checked_only_at_the_closes(lang: str) -> None:
    data = json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    assert not [k for k, v in data.items() if re.search(OLD[lang], v.lower())]


def _sim(**excursion: float | None) -> Any:
    """Doar ce citește linia: modelele rulate și, la bootstrap, excursia eșantionată."""
    return SimpleNamespace(models={k: SimpleNamespace(details={"excursion": v}) for k, v in excursion.items()})


def _line(lang: str, sim: Any) -> str:
    stats = {"1y": SimpleNamespace(prob_closeout=0.06)}
    close = {"1y": SimpleNamespace(prob_closeout=0.05)}
    ex = [SimpleNamespace(stats={"m": s}, median_over_models=lambda h, attr, s=s: getattr(s[h], attr)) for s in (stats, close)]
    with i18n.using(lang):
        args = (ex[0], ex[1], None, None, "1y", sim)
        n = len(inspect.signature(level_modes.closeout_lines_for).parameters)
        return str(level_modes.closeout_lines_for(*args[:n])[0])


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_comparison_line_says_what_each_model_does(lang: str) -> None:
    """Bootstrap-ul cu High/Low verifică Low-ul zilei eșantionate (ieșire la Open, dacă ziua deschide sub prag); cu podul
    brownian (``--bootstrap-excursion bridge`` sau date fără High/Low) e ca celelalte."""
    both = _line(lang, _sim(gbm=None, bootstrap=1.0, garch=None))
    assert "bootstrap" in both.lower() and "Low" in both and "Open" in both and "GBM" in both and "GARCH" in both
    bridge = _line(lang, _sim(gbm=None, bootstrap=None, garch=None))
    assert "Low" not in bridge and "Open" not in bridge and "bootstrap" not in bridge.lower()
    assert ("podului brownian" if lang == "ro" else "Brownian-bridge") in bridge  # i18n: date
    skipped = _line(lang, _sim(gbm=None, bootstrap=1.0))
    assert "GBM" in skipped and "GARCH" not in skipped
    only = _line(lang, _sim(bootstrap=1.0))
    assert "Low" in only and "Open" in only and "GBM" not in only and "brown" not in only.lower()


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_replay_without_high_low_is_described_as_the_code_does_it(lang: str) -> None:
    """Rejucarea pe date fără High/Low: închiderea forțată la închidere, cu prioritate față de stop (martorul pe cod)."""
    assert _exit(_plan(), [0.70, 1.0]) == (EXIT_CLOSEOUT, 0.70)
    full = str(i18n.tr(lang, "levels_text.methodology.tinta_stop_se_verifica_intraday"))
    last = full.rstrip(".").split(". ")[-1]
    words = (("Fără High/Low reale", "la prețul acelei închideri", "are prioritate") if lang == "ro"  # i18n: date
             else ("Without real High/Low", "at that closing price", "takes priority"))
    for word in words:
        assert word in last, (word, last)
    assert full.count("High/Low") == 2  # o singură excepție, la sfârșit (nu în mijlocul frazelor despre Low)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_new_sentences_do_not_repeat_and_belong_to_their_mode(lang: str) -> None:
    with i18n.using(lang):
        intraday, close = str(levels_text.methodology("intraday")), str(levels_text.methodology("close"))
    new = _about(intraday, lang)
    assert new and not any(s in close for s in new)
    assert "intraday" not in " ".join(_about(close, lang)).lower()
