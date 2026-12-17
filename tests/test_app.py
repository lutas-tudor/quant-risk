"""Teste pentru controller și main (fără GUI, fără rețea: provider fals + chart fals)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pyperclip
import pytest

import main as app_main
from controller import AnalysisController, SelectionMode
from data_manager import DataManager, DataManagerConfig, ProviderError
from main import ChartApp, build_controller, build_parser, js_safe, run_headless, run_ui
from risk_engine import RiskEngineConfig


class SynthProvider:
    name = "synth"

    def __init__(self, adj: float = 1.0) -> None:
        rng = np.random.default_rng(11)
        idx = pd.bdate_range("2023-01-02", periods=600)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, len(idx))))
        self.df = pd.DataFrame(
            {"Open": close * 0.998, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1e6},
            index=idx,
        )
        self.df["Adj Close"] = close * adj
        self.fail = False

    def fetch(self, symbol, start, end, interval):
        if self.fail:
            raise ProviderError("offline")
        return self.df if start is None else self.df[self.df.index >= pd.Timestamp(start)]


@pytest.fixture
def clipboard(monkeypatch):
    box: list[str] = []
    monkeypatch.setattr(pyperclip, "copy", box.append)
    return box


@pytest.fixture
def ctl(tmp_path, clipboard):
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SynthProvider(adj=0.9)])
    c = AnalysisController(dm, RiskEngineConfig(mc_paths=300, seed=1), lookback_bars=120)
    c.load_symbol("TEST.US")
    return c


def epoch(ts: str) -> float:
    return pd.Timestamp(ts).timestamp()


# ------------------------------- Controller -------------------------------- #
def test_candle_click_analyzes_lookback_and_copies(ctl, clipboard):
    day = ctl._frame.index[300]
    out = ctl.handle_click(day.timestamp())
    assert out.ok and out.copied and out.end == day and out.report.n_returns == 120
    assert len(clipboard) == 1 and "TEST.US" in clipboard[0] and "CVaR" in clipboard[0]
    assert "clipboard" in out.message


def test_click_between_bars_snaps_to_previous_bar(ctl):
    day = ctl._frame.index[300]
    out = ctl.handle_click(day.timestamp() + 12 * 3600)  # în weekend/între bare
    assert out.ok and out.end == day


def test_click_outside_data(ctl):
    assert not ctl.handle_click(None).ok
    before_first = ctl._frame.index[0].timestamp() - 86400 * 30
    assert "înainte de prima bară" in ctl.handle_click(before_first).message


def test_interval_mode_two_clicks_in_any_order(ctl, clipboard):
    ctl.set_mode(SelectionMode.INTERVAL)
    a, b = ctl._frame.index[400], ctl._frame.index[250]
    first = ctl.handle_click(a.timestamp())
    assert first.ok and first.pending and first.start == a and not clipboard
    second = ctl.handle_click(b.timestamp())
    assert second.ok and (second.start, second.end) == (b, a) and len(clipboard) == 1
    assert ctl.pending_start is None


def test_interval_too_short_reports_error_and_resets(ctl):
    ctl.set_mode("Interval")
    a = ctl._frame.index[300]
    ctl.handle_click(a.timestamp())
    out = ctl.handle_click(ctl._frame.index[305].timestamp())
    assert not out.ok and "bare" in out.message
    assert ctl.pending_start is None


def test_mode_change_and_reset_clear_pending(ctl):
    ctl.set_mode(SelectionMode.INTERVAL)
    ctl.handle_click(ctl._frame.index[300].timestamp())
    assert ctl.pending_start is not None
    ctl.reset_selection()
    assert ctl.pending_start is None
    ctl.handle_click(ctl._frame.index[300].timestamp())
    ctl.set_mode(SelectionMode.CANDLE)
    assert ctl.pending_start is None
    with pytest.raises(ValueError):
        ctl.set_mode("Nope")


def test_lookback_validation(ctl):
    with pytest.raises(ValueError):
        ctl.set_lookback(5)
    ctl.set_lookback(200)
    assert ctl.lookback_bars == 200


def test_clipboard_failure_is_reported_not_raised(ctl, monkeypatch, tmp_path):
    def boom(_: str) -> None:
        raise pyperclip.PyperclipException("fără clipboard")

    monkeypatch.setattr(pyperclip, "copy", boom)
    target = tmp_path / "p.txt"
    ctl._generator.fallback_path = target
    out = ctl.handle_click(ctl._frame.index[300].timestamp())
    assert out.ok and not out.copied and "CLIPBOARD INDISPONIBIL" in out.message and target.exists()


def test_chart_frame_is_adjusted_and_consistent_with_analysis(ctl):
    cf = ctl.chart_frame()
    assert list(cf.columns) == ["date", "open", "high", "low", "close", "volume"]
    raw = ctl._frame
    assert np.allclose(cf["close"], raw["Adj Close"]) and np.allclose(cf["close"], raw["Close"] * 0.9)
    assert (cf["high"] >= cf["low"]).all()


@pytest.mark.parametrize("unit", ["ns", "us", "ms", "s"])
def test_chart_times_are_correct_epoch_seconds_for_any_pandas_resolution(ctl, unit):
    """Regresie: lightweight-charts calculează ``astype('int64') // 10**9`` (presupune ns).

    Cu pandas 3 indexul are implicit unitatea 'us', iar fără conversie toate barele
    ajungeau în 1970 (grafic gol, click-uri greșite).
    """
    ctl._frame = ctl._frame.copy()
    ctl._frame.index = ctl._frame.index.as_unit(unit)
    cf = ctl.chart_frame()
    lib_seconds = cf["date"].astype("int64") // 10**9  # exact formula bibliotecii
    expected = pd.Series([t.timestamp() for t in ctl._frame.index], dtype="int64")
    assert (lib_seconds.to_numpy() == expected.to_numpy()).all()
    assert lib_seconds.is_unique and lib_seconds.is_monotonic_increasing
    assert lib_seconds.iloc[-1] > 1.7e9  # anul 2023+, nu 1970


def test_click_roundtrip_matches_chart_times(ctl):
    """Un click are exact timpul trimis graficului → se mapează înapoi pe aceeași bară."""
    cf = ctl.chart_frame()
    bar = ctl._frame.index[333]
    sent = int(cf["date"].astype("int64").iloc[333] // 10**9)
    out = ctl.handle_click(float(sent))
    assert out.ok and out.end == bar


def test_no_symbol_loaded_gives_clean_errors(tmp_path):
    c = AnalysisController(DataManager(DataManagerConfig(cache_dir=tmp_path), [SynthProvider()]))
    assert not c.handle_click(1.0).ok
    assert not c.analyze_at("2024-01-01").ok
    with pytest.raises(RuntimeError):
        c.chart_frame()


def test_load_symbol_error_keeps_previous_state(ctl):
    ctl.data_manager.providers[0].fail = True
    with pytest.raises(ProviderError):
        ctl.load_symbol("OTHER.US")
    assert ctl.symbol == "TEST.US" and ctl.handle_click(ctl._frame.index[300].timestamp()).ok


# --------------------------------- Interfață ------------------------------- #
class _Widget:
    def __init__(self, value=None, func=None):
        self.value, self.func, self.text = value, func, ""

    def set(self, text):
        self.text = text


class _Topbar:
    def __init__(self):
        self.w: dict[str, _Widget] = {}

    def switcher(self, name, options, default=None, align="left", func=None):
        self.w[name] = _Widget(default, func)

    def menu(self, *args, **kwargs):
        raise AssertionError("menu() afișează mereu prima opțiune (bug în bibliotecă); se folosește switcher()")

    def button(self, name, text, separator=True, align="left", toggle=False, func=None):
        self.w[name] = _Widget(False, func)

    def textbox(self, name, initial_text="", align="left", func=None):
        self.w[name] = _Widget(initial_text, func)
        self.w[name].text = initial_text

    def __getitem__(self, k):
        return self.w[k]


class _Span:
    def __init__(self):
        self.deleted = False

    def delete(self):
        self.deleted = True


class _Ev:
    """Imită JSEmitter: ``chart.events.click += handler`` păstrează handlerul."""

    def __init__(self):
        self.handler = None

    def __iadd__(self, other):
        self.handler = other
        return self


class FakeChart:
    def __init__(self):
        self.topbar = _Topbar()
        self.events = type("E", (), {"click": _Ev(), "search": _Ev()})()
        self.data = None
        self.spans: list[_Span] = []
        self.markers: dict[str, tuple] = {}
        self.shown = False

    def set(self, df):
        self.data = df

    def watermark(self, text, **kw):
        self.wm = text

    def fit(self):
        pass

    def vertical_span(self, start, end=None, color="", round=False):
        s = _Span()
        s.args = (start, end)
        self.spans.append(s)
        return s

    def marker(self, time=None, position="below", shape="arrow_up", color="", text=""):
        mid = f"m{len(self.markers)}{len(self.spans)}"
        self.markers[mid] = (time, text)
        return mid

    def remove_marker(self, mid):
        self.markers.pop(mid)

    def show(self, block=False):
        self.shown = block


@pytest.fixture
def ui(ctl):
    chart = FakeChart()
    a = ChartApp(ctl, chart)
    a.setup("TEST.US")
    return a, chart


def test_setup_wires_widgets_events_and_data(ui):
    a, chart = ui
    assert set(chart.topbar.w) == {"mode", "lookback", "reset", "status"}
    assert chart.events.click.handler and chart.events.search.handler
    assert chart.data is not None and len(chart.data) == 600 and chart.wm == "TEST.US"
    assert "600 de bare" in chart.topbar["status"].text  # „de” după numere ≥ 20 (misiunea 17, A13-30)
    assert chart.topbar["lookback"].value == "120"


def test_chart_shows_only_recent_bars_but_analysis_uses_full_history(ctl, clipboard):
    chart = FakeChart()
    a = ChartApp(ctl, chart, chart_bars=100)
    a.setup("TEST.US")
    assert len(chart.data) == 100 and "100 din 600" in chart.topbar["status"].text
    assert chart.data["date"].iloc[-1] == ctl._frame.index[-1]
    assert len(ctl._frame) == 600
    chart.events.click.handler(chart, ctl._frame.index[300].timestamp(), 1.0)  # înainte de fereastra afișată
    assert clipboard


def test_chart_frame_max_bars_validation(ctl):
    assert len(ctl.chart_frame(50)) == 50 and len(ctl.chart_frame()) == 600
    with pytest.raises(ValueError):
        ctl.chart_frame(0)


def test_click_draws_span_and_marker_and_replaces_previous(ui, clipboard):
    a, chart = ui
    idx = a.controller._frame.index
    chart.events.click.handler(chart, idx[300].timestamp(), 100.0)
    assert len(chart.spans) == 1 and len(chart.markers) == 1 and len(clipboard) == 1
    assert "copiat" in chart.topbar["status"].text
    chart.events.click.handler(chart, idx[400].timestamp(), 100.0)
    assert chart.spans[0].deleted and not chart.spans[1].deleted and len(chart.markers) == 1


def test_interval_flow_in_ui(ui, clipboard):
    a, chart = ui
    chart.topbar["mode"].value = "Interval"
    chart.topbar["mode"].func(chart)
    idx = a.controller._frame.index
    chart.events.click.handler(chart, idx[200].timestamp(), 1.0)
    assert len(chart.markers) == 1 and not chart.spans and not clipboard
    chart.events.click.handler(chart, idx[350].timestamp(), 1.0)
    assert len(chart.spans) == 1 and len(clipboard) == 1


def test_reset_lookback_and_search(ui):
    a, chart = ui
    chart.topbar["lookback"].value = "504"
    chart.topbar["lookback"].func(chart)
    assert a.controller.lookback_bars == 504
    chart.events.click.handler(chart, a.controller._frame.index[300].timestamp(), 1.0)
    chart.topbar["reset"].func(chart)
    assert not chart.markers and chart.spans[0].deleted
    chart.events.search.handler(chart, "OTHER.US")
    assert a.controller.symbol == "OTHER.US"


def test_failed_search_keeps_chart_and_reports(ui):
    a, chart = ui
    a.controller.data_manager.providers[0].fail = True
    chart.events.search.handler(chart, "BAD.US")
    assert a.controller.symbol == "TEST.US" and "Eroare" in chart.topbar["status"].text


def test_js_safe_removes_chars_that_break_js():
    s = js_safe('Eroare: "x" \\ `y` ${z}\nlinie\t2')
    assert not any(ch in s for ch in '"\\`$\n\t\'')
    assert len(js_safe("a" * 500)) <= 180


# ----------------------------------- CLI ----------------------------------- #
def test_parser_defaults_and_controller_build(tmp_path):
    args = build_parser().parse_args(["SAP.DE", "--cache-dir", str(tmp_path), "--paths", "500", "--interval", "1wk"])
    assert args.chart_bars == 1260
    c = build_controller(args)
    assert c.engine_config.periods_per_year == 52 and c.engine_config.mc_paths == 500 and c.lookback_bars == 252
    with pytest.raises(ValueError):
        build_controller(build_parser().parse_args(["X", "--paths", "5"]))


def test_main_rejects_invalid_args(capsys):
    assert app_main.main(["X", "--paths", "5", "--headless"]) == 2
    assert "Argumente invalide" in capsys.readouterr().err


def test_headless_pipeline(ctl, clipboard):
    lines: list[str] = []
    assert run_headless(ctl, "TEST.US", lines.append) == 0
    assert clipboard and any("CONTEXT CANTITATIV" in ln for ln in lines)
    ctl.data_manager.providers[0].fail = True
    ctl.data_manager.clear_cache()
    assert run_headless(ctl, "NEW.US", lines.append) == 1


def test_run_ui_uses_factory_and_blocks(ctl):
    chart = FakeChart()
    assert run_ui(ctl, "TEST.US", lambda: chart) == 0 and chart.shown is True


def test_run_ui_without_library_returns_2(ctl, monkeypatch, capsys):
    def no_lib():
        raise ImportError("lightweight_charts")

    monkeypatch.setattr(app_main, "_default_chart_factory", no_lib)
    assert run_ui(ctl, "TEST.US") == 2
    assert "lightweight-charts" in capsys.readouterr().err
