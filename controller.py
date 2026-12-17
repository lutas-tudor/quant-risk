"""controller.py — logica aplicației, fără dependențe de interfața grafică.

Leagă pipeline-ul complet: date (``DataManager``) → risc (``RiskEngine``) →
prompt în clipboard (``PromptGenerator``). Interfața (``main.py``) doar transmite
evenimente (click) și afișează rezultatul; astfel toată logica se testează fără GUI.

Moduri de selecție:
  * ``CANDLE``  — un click pe o lumânare analizează ``lookback_bars`` bare care se
    termină la acea lumânare;
  * ``INTERVAL`` — primul click fixează începutul, al doilea sfârșitul intervalului.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import pandas as pd

from data_manager import PERIODS_PER_YEAR, DataManager, LoadResult
from prompt_generator import PromptConfig, PromptGenerationError, PromptGenerator
from risk_engine import (
    InsufficientDataError,
    RiskEngine,
    RiskEngineConfig,
    RiskEngineError,
    RiskReport,
)
from i18n import pct, t

logger = logging.getLogger(__name__)


class SelectionMode(str, Enum):
    """Cum se interpretează click-urile pe grafic."""

    CANDLE = "Candle"
    INTERVAL = "Interval"


@dataclass(frozen=True)
class AnalysisOutcome:
    """Rezultatul unui click / unei analize, gata de afișat.

    Attributes:
        ok: ``False`` dacă a apărut o eroare (vezi ``message``).
        message: Text scurt pentru bara de stare a UI.
        start: Începutul intervalului analizat (sau al selecției în curs).
        end: Sfârșitul intervalului analizat; ``None`` cât timp selecția e incompletă.
        copied: ``True`` dacă promptul a ajuns în clipboard.
        report: Raportul de risc (``None`` la eroare sau selecție incompletă).
        pending: ``True`` dacă s-a fixat doar începutul (mod INTERVAL).
    """

    ok: bool
    message: str
    start: pd.Timestamp | None = None
    end: pd.Timestamp | None = None
    copied: bool = False
    report: RiskReport | None = None
    pending: bool = False


def _pct(x: float) -> str:
    return pct(x, 1, signed=True)  # separatorul limbii (A13-45)


#: Nivelul VaR / CVaR al graficului, ca în restul programului (misiunea 38, E6). La 99% ferestrele oferite au 1–8 observații
#: în coadă, deci cifra era mereu „nesigură”; rămâne opțional (``main.py --confidence 0.99``).
CHART_CONFIDENCE = 0.95


class AnalysisController:
    """Stare și acțiuni ale aplicației pentru simbolul curent.

    Exemplu::

        ctl = AnalysisController(DataManager())
        ctl.load_symbol("AAPL.US")
        outcome = ctl.analyze_at(pd.Timestamp("2026-06-30"))   # + prompt în clipboard
    """

    def __init__(
        self,
        data_manager: DataManager,
        engine_config: RiskEngineConfig | None = None,
        prompt_config: PromptConfig | None = None,
        lookback_bars: int = 252,
        fallback_path: Path | str | None = None,
        extra_context: str | None = None,
        copy_prompt: bool = True,
    ) -> None:
        self.data_manager = data_manager
        self.copy_prompt = copy_prompt  # False: --no-clipboard (misiunea 39, E2)
        self.engine_config = engine_config or RiskEngineConfig(
            periods_per_year=PERIODS_PER_YEAR[data_manager.config.interval], confidence=CHART_CONFIDENCE
        )
        self.extra_context = extra_context
        self._generator = PromptGenerator(prompt_config, fallback_path)
        self._engine = RiskEngine(self.engine_config)
        self._lock = threading.RLock()
        self._symbol: str | None = None
        self._frame: pd.DataFrame | None = None
        self._mode = SelectionMode.CANDLE
        self._pending_start: pd.Timestamp | None = None
        self._lookback = 0
        self.set_lookback(lookback_bars)

    # ------------------------------ Proprietăți ----------------------------- #
    @property
    def symbol(self) -> str | None:
        return self._symbol

    @property
    def mode(self) -> SelectionMode:
        return self._mode

    @property
    def lookback_bars(self) -> int:
        return self._lookback

    @property
    def pending_start(self) -> pd.Timestamp | None:
        return self._pending_start

    # ------------------------------ Configurare ----------------------------- #
    def set_mode(self, mode: SelectionMode | str) -> None:
        """Schimbă modul de selecție și anulează orice selecție incompletă."""
        with self._lock:
            self._mode = SelectionMode(mode)
            self._pending_start = None

    def set_lookback(self, bars: int) -> None:
        """Numărul de bare analizate la click pe o lumânare (>= ``min_obs`` + 1)."""
        minimum = self.engine_config.min_obs + 1
        if bars < minimum:
            raise ValueError(t("controller.set_lookback.lookback_bars_trebuie", minimum=minimum))
        with self._lock:
            self._lookback = int(bars)

    def reset_selection(self) -> None:
        with self._lock:
            self._pending_start = None

    # -------------------------------- Date ---------------------------------- #
    def load_symbol(self, symbol: str, *, force_refresh: bool = False) -> LoadResult:
        """Încarcă (din cache sau rețea) datele simbolului și resetează selecția.

        Raises:
            DataManagerError / ValueError: vezi :meth:`DataManager.load`.
        """
        self.data_manager.forget_failures(symbol)  # misiunea 37: căutarea simbolului e o cerere explicită (reîncearcă)
        result = self.data_manager.load(symbol, force_refresh=force_refresh)
        with self._lock:
            self._symbol = symbol.strip()
            self._frame = result.frame
            self._pending_start = None
        return result

    def chart_frame(self, max_bars: int | None = None) -> pd.DataFrame:
        """Date pentru grafic: OHLC ajustat (``Adj Close / Close``) + volum.

        Se afișează prețuri ajustate ca graficul să coincidă cu cifrele din prompt
        (care se calculează pe ``Adj Close``). Coloane: date, open, high, low,
        close, volume.

        Args:
            max_bars: Afișează doar ultimele ``max_bars`` bare (``None`` = tot).
                Analiza folosește oricum tot istoricul încărcat; limitarea doar
                ține graficul lizibil și rapid.

        Raises:
            RuntimeError: dacă nu a fost încărcat niciun simbol.
            ValueError: ``max_bars`` < 1.
        """
        if max_bars is not None and max_bars < 1:
            raise ValueError(t("controller.chart_frame.max_bars_trebuie"))
        frame = self._require_frame()
        if max_bars is not None:
            frame = frame.iloc[-max_bars:]
        factor = frame["Adj Close"] / frame["Close"]
        out = pd.DataFrame(
            {
                # lightweight-charts face ``astype('int64') // 10**9`` presupunând NANOsecunde;
                # pandas 3 folosește implicit microsecunde → timpi greșiți (1970) și grafic gol.
                "date": pd.DatetimeIndex(frame.index).as_unit("ns"),
                "open": (frame["Open"] * factor).to_numpy(),
                "high": (frame["High"] * factor).to_numpy(),
                "low": (frame["Low"] * factor).to_numpy(),
                "close": frame["Adj Close"].to_numpy(),
                "volume": frame["Volume"].to_numpy(),
            }
        )
        return out

    # ------------------------------- Acțiuni -------------------------------- #
    def handle_click(self, epoch_seconds: float | None) -> AnalysisOutcome:
        """Procesează un click pe grafic (timp UNIX în secunde, cum îl dă biblioteca).

        ``None`` (click în afara datelor) returnează o eroare informativă.
        """
        if epoch_seconds is None:
            return AnalysisOutcome(False, t("controller.handle_click.click_in_afara"))
        try:
            clicked = self._snap(pd.Timestamp(epoch_seconds, unit="s"))
        except (RuntimeError, RiskEngineError) as exc:
            return AnalysisOutcome(False, str(exc))

        with self._lock:
            if self._mode is SelectionMode.CANDLE:
                return self.analyze_at(clicked)
            if self._pending_start is None:
                self._pending_start = clicked
                return AnalysisOutcome(
                    True,
                    t("controller.handle_click.inceput_click_pe", clicked=clicked),
                    start=clicked,
                    pending=True,
                )
            start, end = sorted((self._pending_start, clicked))
            self._pending_start = None
            return self.analyze_range(start, end)

    def analyze_at(self, at: pd.Timestamp | str) -> AnalysisOutcome:
        """Analizează ``lookback_bars`` bare care se termină la ``at``."""
        with self._lock:
            return self._run(lambda frame: self._engine.analyze_at(frame, at=at, lookback_bars=self._lookback))

    def analyze_range(self, start: pd.Timestamp | str, end: pd.Timestamp | str) -> AnalysisOutcome:
        """Analizează intervalul ``[start, end]`` (inclusiv)."""
        with self._lock:
            return self._run(lambda frame: self._engine.analyze(frame, start=start, end=end))

    def build_prompt(self, report: RiskReport) -> str:
        """Textul promptului pentru ``report`` (identic cu cel din clipboard)."""
        return self._generator.build(report, self._symbol or "", self.extra_context)

    # ------------------------------ Interne --------------------------------- #
    def _require_frame(self) -> pd.DataFrame:
        if self._frame is None or self._symbol is None:
            raise RuntimeError(t("controller.require_frame.nu_este_incarcat"))
        return self._frame

    def _snap(self, ts: pd.Timestamp) -> pd.Timestamp:
        """Cea mai apropiată bară cu timestamp <= ``ts``."""
        idx = self._require_frame().index
        pos = int(idx.searchsorted(ts, side="right")) - 1
        if pos < 0:
            raise InsufficientDataError(t("controller.snap.click_inainte_de"))
        return pd.Timestamp(idx[pos])

    def _run(self, compute) -> AnalysisOutcome:  # type: ignore[no-untyped-def]
        try:
            frame = self._require_frame()
            report = compute(frame)
            result = self._generator.generate_and_copy(report, self._symbol or "", self.extra_context,
                                                       copy=self.copy_prompt)
        except (RuntimeError, ValueError, RiskEngineError, PromptGenerationError) as exc:
            logger.warning(t("controller.run.analiza_esuata_s"), exc)
            return AnalysisOutcome(False, t("controller.run.eroare", exc=exc))

        summary = (
            t("controller.run.randament_cvar_mdd", symbol=self._symbol, start=report.start, end=report.end,
              total_return=_pct(report.total_return), p1=report.tail.confidence * 100,
              cvar=_pct(report.tail.cvar) + ("" if report.tail.cvar_reliable
                                            else t("controller.run.cvar_few", n=report.tail.n_tail_obs)),
              max_drawdown=_pct(report.drawdown.max_drawdown))
        )
        if result.copied:
            message = t("controller.run.prompt_copiat_in", summary=summary)
        elif result.skipped:  # misiunea 39 (E2): --no-clipboard / QUANT_RISK_CLIPBOARD=off
            message = (t("controller.run.no_clipboard", summary=summary, path=result.fallback_path)
                       if result.fallback_path else t("controller.run.no_clipboard_unsaved", summary=summary))
        else:
            where = t("controller.run.salvat_in", fallback_path=result.fallback_path) if result.fallback_path else ""
            message = t("controller.run.clipboard_indisponibil", summary=summary, where=where)
        return AnalysisOutcome(
            True, message, start=report.start, end=report.end, copied=result.copied, report=report
        )
