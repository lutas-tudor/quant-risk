"""main.py — aplicația grafică (lightweight-charts) legată de pipeline-ul de risc.

Utilizare::

    python main.py AAPL.US                  # grafic; click pe lumânare → prompt în clipboard
    python main.py SAP.DE --lookback 126    # fereastră de 126 bare la click
    python main.py AAPL.US --headless       # fără grafic: analizează ultima bară, afișează promptul
    python main.py AAPL.US --confidence 0.99  # VaR / CVaR la 99% (implicit 95%)

În grafic:
  * mod ``Candle``  — click pe o lumânare: analizează ultimele N bare până la ea;
  * mod ``Interval`` — două click-uri (început, sfârșit);
  * meniul ``Lookback`` schimbă N; ``Reset`` anulează selecția;
  * caseta de căutare (tastează simbolul + Enter) încarcă alt instrument.
După fiecare analiză promptul este în clipboard: Ctrl+V în Claude/Gemini. Cu ``--no-clipboard`` (sau variabila
``QUANT_RISK_CLIPBOARD=off``) clipboard-ul nu e atins: promptul se salvează în ``--fallback-file``.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from console import ensure_utf8_stdio
from controller import CHART_CONFIDENCE, AnalysisController, AnalysisOutcome, SelectionMode
from data_manager import (
    PERIODS_PER_YEAR,
    SUPPORTED_INTERVALS,
    CsvProvider,
    DataManager,
    DataManagerConfig,
    DataManagerError,
    SymbolNotFoundError,
    YFinanceProvider,
    load_notes,
    not_found_message,
)
from prompt_generator import PromptConfig
from risk_engine import RiskEngineConfig
import datahome
from i18n import t

logger = logging.getLogger(__name__)

LOOKBACK_CHOICES: tuple[int, ...] = (63, 126, 252, 504, 756)
DEFAULT_CHART_BARS = 1260  # ~5 ani de bare zilnice
SPAN_COLOR = "rgba(41, 98, 255, 0.18)"
START_COLOR = "#f0b90b"
END_COLOR = "#2962ff"


def js_safe(text: str, limit: int = 180) -> str:
    """Curăță un text înainte de a-l injecta într-un șir JavaScript al bibliotecii.

    Biblioteca interpolează textul direct în cod JS (``innerText = "..."``), deci
    ghilimelele, backslash-urile, backtick-urile și newline-urile l-ar sparge.
    """
    cleaned = re.sub(r"[\\\"'`$\r\n\t]+", " ", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned[: limit - 1] + "…" if len(cleaned) > limit else cleaned


class ChartApp:
    """Leagă un obiect chart (``lightweight_charts.Chart`` sau echivalent) de controller."""

    def __init__(
        self,
        controller: AnalysisController,
        chart: Any,
        lookbacks: Sequence[int] = LOOKBACK_CHOICES,
        chart_bars: int | None = DEFAULT_CHART_BARS,
    ) -> None:
        self.controller = controller
        self.chart = chart
        self.chart_bars = chart_bars
        self.lookbacks = tuple(sorted({*lookbacks, controller.lookback_bars}))
        self._span: Any = None
        self._marker_ids: list[str] = []

    # ------------------------------- Pornire -------------------------------- #
    def setup(self, symbol: str) -> None:
        """Creează controalele, înregistrează evenimentele și încarcă simbolul inițial."""
        chart = self.chart
        chart.topbar.switcher(
            "mode", tuple(m.value for m in SelectionMode), default=self.controller.mode.value, func=self._on_mode
        )
        # Switcher, nu menu: meniul bibliotecii afișează mereu prima opțiune, nu valoarea implicită.
        chart.topbar.switcher(
            "lookback",
            tuple(str(n) for n in self.lookbacks),
            default=str(self.controller.lookback_bars),
            func=self._on_lookback,
        )
        chart.topbar.button("reset", "Reset", func=self._on_reset)
        chart.topbar.textbox("status", t("main.setup.se_pregateste"))
        chart.events.click += self._on_click
        chart.events.search += self._on_search
        self.load(symbol)

    def load(self, symbol: str) -> None:
        """Încarcă un simbol și redesenează graficul."""
        symbol = symbol.strip()
        if not symbol:
            return
        self._status(t("main.load.se_incarca", symbol=symbol))
        try:
            result = self.controller.load_symbol(symbol)
        except SymbolNotFoundError:
            logger.warning(t("main.load.simbol_negasit_s"), symbol)
            self._status(js_safe(not_found_message(symbol)))
            return
        except (DataManagerError, ValueError) as exc:
            logger.warning(t("main.load.incarcare_esuata_pentru"), symbol, exc)
            self._status(t("main.load.eroare_la_incarcare", symbol=symbol, exc=exc))
            return
        self._clear_overlays()
        shown = self.controller.chart_frame(self.chart_bars)
        self.chart.set(shown)
        self.chart.watermark(js_safe(symbol), color="rgba(150, 150, 170, 0.25)")
        self.chart.fit()
        last = result.frame.index[-1]
        note = "".join(f" | {x}" for x in load_notes(result))
        self._status(
            t("main.load.grafic_din_bare", symbol=symbol, shown=len(shown), frame=len(result.frame), last=last,
              note=note)
        )

    # ------------------------------ Evenimente ------------------------------ #
    def _on_click(self, chart: Any, time: float | None, price: float | None) -> None:
        self._render(self.controller.handle_click(time))

    def _on_search(self, chart: Any, text: str) -> None:
        self.load(text)

    def _on_mode(self, chart: Any) -> None:
        self.controller.set_mode(chart.topbar["mode"].value)
        self._clear_overlays()
        self._status(
            t("main.on_mode.mod_candle_click")
            if self.controller.mode is SelectionMode.CANDLE
            else t("main.on_mode.mod_interval_click")
        )

    def _on_lookback(self, chart: Any) -> None:
        try:
            self.controller.set_lookback(int(chart.topbar["lookback"].value))
        except ValueError as exc:
            self._status(t("main.on_lookback.eroare", exc=exc))
            return
        self._status(t("main.on_lookback.lookback_bare", lookback_bars=self.controller.lookback_bars))

    def _on_reset(self, chart: Any) -> None:
        self.controller.reset_selection()
        self._clear_overlays()
        self._status(t("main.on_reset.selectie_resetata"))

    # ------------------------------- Afișare -------------------------------- #
    def _render(self, outcome: AnalysisOutcome) -> None:
        if not outcome.ok:
            self._status(outcome.message)
            return
        self._clear_overlays()
        if outcome.pending and outcome.start is not None:
            self._marker_ids.append(
                self.chart.marker(outcome.start, "below", "circle", START_COLOR, "start")
            )
        elif outcome.start is not None and outcome.end is not None:
            self._span = self.chart.vertical_span(outcome.start, outcome.end, color=SPAN_COLOR)
            self._marker_ids.append(
                self.chart.marker(outcome.end, "above", "arrow_down", END_COLOR, t("main.render.analiza"))
            )
        self._status(outcome.message)

    def _clear_overlays(self) -> None:
        if self._span is not None:
            self._span.delete()
            self._span = None
        for marker_id in self._marker_ids:
            self.chart.remove_marker(marker_id)
        self._marker_ids.clear()

    def _status(self, text: str) -> None:
        self.chart.topbar["status"].set(js_safe(text))


# --------------------------------------------------------------------------- #
# Linie de comandă
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=t("main.build_parser.analiza_cantitativa_de"))
    p.add_argument("symbol", nargs="?", default="AAPL.US", help=t("main.build_parser.simbol_ex_aapl"))
    p.add_argument("--interval", choices=SUPPORTED_INTERVALS, default="1d", help=t("main.build_parser.intervalul_barelor"))
    p.add_argument("--lookback", type=int, default=252, help=t("main.build_parser.bare_analizate_la"))
    p.add_argument("--chart-bars", type=int, default=DEFAULT_CHART_BARS,
                   help=t("main.build_parser.cate_bare_recente"))
    p.add_argument("--paths", type=int, default=5000, help=t("main.build_parser.traiectorii_monte_carlo"))
    p.add_argument("--drift", choices=("zero", "historical", "risk_free"), default="zero")
    p.add_argument("--calibration", choices=("window", "full_history"), default="window",
                   help=t("main.build_parser.calibrarea_monte_carlo"))
    p.add_argument("--periods", type=int, default=None, help=t("main.build_parser.bare_pe_an"))
    p.add_argument("--rf", type=float, default=0.0, help=t("main.build_parser.rata_fara_risc"))
    p.add_argument("--confidence", type=float, default=CHART_CONFIDENCE, help=t("main.build_parser.confidence"))
    p.add_argument("--focus", default="1y", help=t("main.build_parser.orizontul_principal_in"))
    p.add_argument("--notes", default=None, help=t("main.build_parser.context_suplimentar_adau"))
    p.add_argument("--cache-dir", default=str(datahome.cache_dir()), help=t("main.build_parser.directorul_cache_ului"))
    p.add_argument("--csv-dir", default=None, help=t("main.build_parser.director_cu_fisiere"))
    p.add_argument("--fallback-file", default="last_prompt.txt", help=t("main.build_parser.unde_se_salveaza"))
    p.add_argument("--no-clipboard", action="store_true", help=t("main.build_parser.no_clipboard"))
    p.add_argument("--headless", action="store_true", help=t("main.build_parser.fara_grafic_analizeaza"))
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def build_controller(args: argparse.Namespace) -> AnalysisController:
    """Construiește controller-ul din argumentele CLI."""
    providers = ([CsvProvider(args.csv_dir)] if args.csv_dir else []) + [YFinanceProvider()]
    manager = DataManager(DataManagerConfig(cache_dir=Path(args.cache_dir), interval=args.interval), providers)
    engine_config = RiskEngineConfig(
        periods_per_year=args.periods or PERIODS_PER_YEAR[args.interval],
        mc_paths=args.paths,
        drift_mode=args.drift,
        mc_calibration=args.calibration,
        risk_free_rate=args.rf,
        confidence=args.confidence,
    )
    return AnalysisController(
        manager,
        engine_config=engine_config,
        prompt_config=PromptConfig(focus_horizon=args.focus),
        lookback_bars=args.lookback,
        fallback_path=args.fallback_file,
        extra_context=args.notes,
        copy_prompt=not args.no_clipboard,
    )


def run_headless(controller: AnalysisController, symbol: str, out: Callable[[str], None] = print) -> int:
    """Pipeline fără UI: date → risc → prompt (în clipboard) pe ultima bară."""
    try:
        result = controller.load_symbol(symbol)
        outcome = controller.analyze_at(result.frame.index[-1])
    except (DataManagerError, ValueError) as exc:
        out(t("main.run_headless.eroare", exc=exc))
        return 1
    for warning in load_notes(result):
        out(t("main.run_headless.avertisment", warning=warning))
    out(outcome.message)
    if outcome.report is None:
        return 1
    out("\n" + controller.build_prompt(outcome.report))
    return 0


def _default_chart_factory() -> Any:
    """Creează fereastra reală (import tardiv: testele nu au nevoie de bibliotecă)."""
    from lightweight_charts import Chart

    return Chart(title="quant_risk", width=1280, height=780, toolbox=False)


def run_ui(
    controller: AnalysisController,
    symbol: str,
    chart_factory: Callable[[], Any] | None = None,
    chart_bars: int | None = DEFAULT_CHART_BARS,
) -> int:
    """Pornește fereastra cu grafic (blochează până la închidere)."""
    try:
        chart = (chart_factory or _default_chart_factory)()
    except ImportError:
        print(t("main.run_ui.lipseste_lightweight_cha"), file=sys.stderr)
        return 2
    app = ChartApp(controller, chart, chart_bars=chart_bars)
    app.setup(symbol)
    chart.show(block=True)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        controller = build_controller(args)
    except ValueError as exc:
        print(t("main.main.argumente_invalide", exc=exc), file=sys.stderr)
        return 2
    if args.headless:
        return run_headless(controller, args.symbol)
    return run_ui(controller, args.symbol, chart_bars=args.chart_bars)


if __name__ == "__main__":
    sys.exit(main())
