"""Misiunea 30 (B6), varianta publică: pragurile de marjă ale unui broker din ``margin_levels.toml`` lângă preset.

Presetul EXEMPLU al documentației (``docs/examples/preset_example``) plus un ``margin_levels.toml`` cu praguri INVENTATE
(1,6 / 1,1 / 0,35 — nu sunt valorile niciunui broker). Se verifică ordinea: manual > ``platform.toml`` > pragurile
presetului (originea ``xstation``) > valorile generice. Testul cu pragurile XTB reale stă în ``tests/test_xtb_m30_margins.py``
(privat, citește presetul livrat).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import broker
import repo_layout

NAME = "exemplu"
SYMBOL = "EXEMPLU1.XX"
LEVELS = ('[margin_levels]\nsource = "EXAMPLE: invented thresholds"\ndate = 2026-05-03\n'
          "open_restriction_level = 1.6\nmargin_call_level = 1.1\nstop_out_level = 0.35\n")


@pytest.fixture
def brokers_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "adapters"
    preset = root / NAME / broker.PRESET_DIRNAME
    shutil.copytree(repo_layout.public_doc("docs/examples/preset_example"), preset,
                    ignore=shutil.ignore_patterns("README.md"))
    (preset / broker.MARGIN_LEVELS_FILE).write_text(LEVELS, encoding="utf-8")
    monkeypatch.setattr(broker, "ADAPTERS_DIR", root)
    monkeypatch.delenv(broker.PRESET_ENV, raising=False)
    (tmp_path / "brokers" / NAME).mkdir(parents=True)
    return tmp_path / "brokers"


def test_the_preset_levels_are_loaded_and_used(brokers_dir: Path) -> None:
    prof = broker.load_broker(NAME, brokers_dir)
    levels = prof.margin_levels
    assert levels is not None and levels.source == "EXAMPLE: invented thresholds"
    assert (levels.open_restriction_level, levels.margin_call_level, levels.stop_out_level) == (1.6, 1.1, 0.35)
    res = broker.resolve_instrument_config(SYMBOL, prof, kind="cfd")
    assert res.config.margin_closeout_level == 0.35 and res.margin_warning_level == 1.1
    assert sum(f.origin == "xstation" for f in res.provenance) == 3  # Stop Out, Margin Call, restricția


def test_your_account_and_manual_values_keep_priority(brokers_dir: Path) -> None:
    (brokers_dir / NAME / broker.PLATFORM_FILE).write_text(
        '[confirmed]\nsource = "contul meu"\ndate = 2026-05-05\n'
        "margin_closeout_level = 0.45\nmargin_warning_level = 0.95\n", encoding="utf-8")
    prof = broker.load_broker(NAME, brokers_dir)
    res = broker.resolve_instrument_config(SYMBOL, prof, kind="cfd")
    assert res.config.margin_closeout_level == 0.45 and res.margin_warning_level == 0.95
    manual = broker.resolve_instrument_config(SYMBOL, prof, {"margin_closeout_level": 0.4}, kind="cfd")
    assert manual.config.margin_closeout_level == 0.4


def test_the_preset_levels_win_over_the_generic_defaults(brokers_dir: Path) -> None:
    prof = broker.load_broker(NAME, brokers_dir)
    res = broker.resolve_instrument_config(SYMBOL, prof, kind="cfd",
                                           generic={"margin_warning_level": 1.0, "margin_closeout_level": 0.5})
    assert res.config.margin_closeout_level == 0.35 and res.margin_warning_level == 1.1


def test_without_the_preset_the_generic_defaults_are_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.PRESET_ENV, "off")
    root = tmp_path / "brokers"
    shutil.copytree(Path(__file__).resolve().parents[1] / "brokers" / "example", root / "example")
    prof = broker.load_broker("example", root)
    assert prof.margin_levels is None
    res = broker.resolve_instrument_config("SAP.DE", prof, kind="cfd")
    assert res.margin_warning_level is None and not any(f.origin == "xstation" for f in res.provenance)
    app_res = broker.resolve_instrument_config("SAP.DE", prof, kind="cfd",
                                               generic={"margin_warning_level": 1.0, "margin_closeout_level": 0.5})
    assert app_res.margin_warning_level == 1.0
