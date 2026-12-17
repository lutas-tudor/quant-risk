"""Misiunea 39 (E2): ``main.py --no-clipboard`` și ``QUANT_RISK_CLIPBOARD=off``.

Un agent a rulat ``main.py --headless`` și a suprascris clipboard-ul utilizatorului (misiunea 37). Cu opțiunea sau cu variabila,
promptul se salvează (și se tipărește la ``--headless``), iar clipboard-ul nu e atins; fără ele, comportamentul vechi.
``pyperclip.copy`` e o dublură în fiecare test (``conftest`` refuză orice alt apel).
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyperclip
import pytest

import i18n
import main as app_main
import services
from controller import AnalysisController
from data_manager import DataManager, DataManagerConfig
from main import ChartApp, build_controller, build_parser

ROOT = Path(__file__).resolve().parents[1]


def _frame(n: int = 700) -> pd.DataFrame:
    c = 100 * np.exp(np.cumsum(np.random.default_rng(8).normal(0, 0.011, n)))
    return pd.DataFrame({"Open": c, "High": c * 1.004, "Low": c * 0.996, "Close": c, "Adj Close": c, "Volume": 1e6},
                        index=pd.bdate_range("2021-01-01", periods=n))


class Source:
    name = "s"

    def fetch(self, symbol: str, start: Any, end: Any, interval: str) -> pd.DataFrame:
        df = _frame()
        return df if start is None else df[df.index >= pd.Timestamp(start)]


@pytest.fixture
def box(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(pyperclip, "copy", calls.append)
    return calls


@pytest.fixture
def argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, box: list[str]) -> list[str]:
    monkeypatch.setattr(app_main, "YFinanceProvider", Source)
    return ["SYN.DE", "--cache-dir", str(tmp_path / "c"), "--paths", "300", "--fallback-file", str(tmp_path / "p.txt")]


def saved(tmp_path: Path) -> Path:
    return tmp_path / "p.txt"


TEXTS = {"ro": ("fără clipboard", "copiat", "INDISPONIBIL", "nu s-a salvat"),  # i18n: date
         "en": ("no clipboard", "copied", "UNAVAILABLE", "was not saved")}


# ------------------------------------------------------------------------- opțiunea
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_headless_with_the_option_prints_and_saves_the_prompt(argv: list[str], box: list[str], tmp_path: Path, lang: str,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    with i18n.using(lang):
        assert app_main.main([*argv, "--headless", "--no-clipboard"]) == 0
    out = capsys.readouterr().out
    assert box == []
    text = saved(tmp_path).read_text(encoding="utf-8")
    assert len(text) > 1000 and text.strip() in out
    off, copied, unavailable, unsaved = TEXTS[lang]
    first = out.splitlines()[0]
    assert off in first and "p.txt" in first
    assert copied not in first and unavailable not in first and unsaved not in first


class FakeTopbar(dict):  # type: ignore[type-arg]
    def switcher(self, name: str, options: Any, default: str, func: Any) -> None:
        self[name] = type("W", (), {"value": default})()

    def button(self, name: str, text: str, func: Any) -> None: ...

    def textbox(self, name: str, text: str) -> None:
        self[name] = type("W", (), {"value": text, "set": lambda s, v: setattr(s, "value", v)})()


class FakeEvent:
    def __init__(self) -> None:
        self.handler: Any = None

    def __iadd__(self, f: Any) -> FakeEvent:
        self.handler = f
        return self


class FakeChart:
    def __init__(self) -> None:
        self.topbar = FakeTopbar()
        self.events = type("E", (), {"click": FakeEvent(), "search": FakeEvent()})()

    def __getattr__(self, name: str) -> Any:
        return lambda *a, **k: type("X", (), {"delete": lambda s: None})()


def click(ctl: AnalysisController) -> str:
    chart = FakeChart()
    app = ChartApp(ctl, chart)
    app.setup("SYN.DE")
    chart.events.click.handler(chart, _frame().index[-1].timestamp(), 0.0)
    return chart.topbar["status"].value


def test_a_click_on_the_chart_with_the_option(argv: list[str], box: list[str], tmp_path: Path) -> None:
    status = click(build_controller(build_parser().parse_args([*argv, "--no-clipboard"])))
    assert box == [] and "fără clipboard; prompt salvat în" in status
    assert saved(tmp_path).read_text(encoding="utf-8")


def test_without_the_option_nothing_changes(argv: list[str], box: list[str], tmp_path: Path) -> None:
    """Martorul: clipboard-ul primește promptul, niciun fișier scris (grafic și ``--headless``)."""
    status = click(build_controller(build_parser().parse_args(argv)))
    assert len(box) == 1 and "prompt copiat în clipboard" in status
    assert app_main.main([*argv, "--headless"]) == 0
    assert len(box) == 2 and len(box[1]) > 1000
    assert not saved(tmp_path).exists()


def test_a_prompt_that_cannot_be_saved_is_not_called_saved(argv: list[str], box: list[str], tmp_path: Path) -> None:
    saved(tmp_path).mkdir()  # calea e un folder
    status = click(build_controller(build_parser().parse_args([*argv, "--no-clipboard"])))
    assert box == [] and "nu s-a salvat" in status and "prompt salvat în" not in status


# ------------------------------------------------------------------------- variabila
@pytest.mark.parametrize("value,off", [("off", True), ("OFF", True), (" off ", True), ("0", True), ("no", True), ("false", True),
                                       ("", False), ("on", False), ("1", False)])
def test_the_variable_is_the_same_as_the_option(argv: list[str], box: list[str], tmp_path: Path, value: str, off: bool,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_CLIPBOARD", value)
    assert app_main.main([*argv, "--headless"]) == 0
    assert (box == []) is off and saved(tmp_path).exists() is off


def test_the_variable_covers_the_controller_the_library_and_the_app_button(tmp_path: Path, box: list[str],
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_CLIPBOARD", "off")
    ctl = AnalysisController(DataManager(DataManagerConfig(cache_dir=tmp_path / "c"), [Source()]),
                             fallback_path=tmp_path / "p.txt")
    ctl.load_symbol("SYN.DE")
    out = ctl.analyze_at(_frame().index[-1])
    assert out.ok and not out.copied and "fără clipboard" in out.message
    ok, reason = services.copy_to_clipboard("x")
    assert not ok and "QUANT_RISK_CLIPBOARD=off" in str(reason)
    assert box == []


def test_analyze_with_the_variable_says_saved_not_unavailable(tmp_path: Path, box: list[str], monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    import analyze
    import simulation

    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 8000.0)
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: DataManager(
        DataManagerConfig(cache_dir=tmp_path / "c"), [Source()]))
    monkeypatch.setenv("QUANT_RISK_CLIPBOARD", "off")
    code = analyze.main(["SYN.DE", "--paths", "300", "--models", "gbm", "--horizons", "3m", "--no-journal", "--no-replay",
                         "--no-sensitivity", "--out-dir", str(tmp_path / "rep"), "--cache-dir", str(tmp_path / "c")])
    captured = capsys.readouterr()
    out = captured.out
    assert code == 0, out + captured.err
    assert box == []
    assert "Prompt salvat în:" in out and "indisponibil" not in out.lower()


def test_the_suite_does_not_depend_on_the_user_s_variable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import importlib.util
    import os

    # nu ``import conftest``: într-o sesiune comună cu validation/tests sunt două module cu acest nume
    spec = importlib.util.spec_from_file_location("suite_conftest", Path(__file__).with_name("conftest.py"))
    conftest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conftest)
    monkeypatch.setenv("QUANT_RISK_CLIPBOARD", "off")
    conftest._isolate_user_config_into(monkeypatch, tmp_path / "again")
    assert "QUANT_RISK_CLIPBOARD" not in os.environ


# ------------------------------------------------------------------------- static
def test_every_copy_in_the_product_can_be_switched_off() -> None:
    """Fiecare funcție din produs care copiază verifică întâi ``clipboard_off`` (exact două locuri)."""
    found = []
    for path in [*ROOT.glob("*.py"), *(ROOT / "brokers").rglob("*.py")]:
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(fn, ast.FunctionDef):
                continue
            calls = {ast.unparse(c.func) for c in ast.walk(fn) if isinstance(c, ast.Call)}
            if "pyperclip.copy" in calls:
                found.append((path.name, fn.name))
                assert "clipboard_off" in calls, (path.name, fn.name)
    assert sorted(found) == [("prompt_generator.py", "generate_and_copy"), ("services.py", "copy_to_clipboard")]
