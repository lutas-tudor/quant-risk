"""prompt_generator.py — transformă un RiskReport într-un prompt „grounded" pentru LLM.

Promptul conține exclusiv cifre calculate local (nicio apelare de LLM în cod) și
este copiat în clipboard prin ``pyperclip``; utilizatorul îl lipește manual în
Claude/Gemini. Dacă clipboard-ul nu este disponibil (ex. Linux fără xclip/xsel),
textul este salvat opțional într-un fișier de rezervă.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from typing import Any, Sequence
from datetime import datetime
from pathlib import Path

import pyperclip


from history_replay import episode_line, recent_lines
from history_replay import ReplayResult, SimulationComparison, replay_lines, replay_tables
from breakeven_drift import BreakevenDrift, breakeven_lines, breakeven_table
from currency import QuoteCurrency
from i18n import num, pct, t as _t
from expectancy import (expectancy, expectancy_lines, expectancy_table, expectancy_table_notes, reward_risk,
                         reward_risk_text)
from alerts import Alerts, build_alerts
from run_header import drift_tag
from instrument import (
    NOMINAL_CAPITAL,
    ExecutionReport,
    InstrumentConfig,
    execution_table,
    position_lines,
    scope_lines,
)
from level_context import LevelContext, context_lines, context_table
from broker import ResolvedInstrument, provenance_lines, provenance_table
from cost_checks import SpreadFloorCheck, below_floor_warning, spread_floor_lines
from vol_check import VolSensitivity, vol_sensitivity_lines
from shares_compare import SharesComparison, grid_lines, grid_table, method_lines
from shares_compare import comparison_lines as shares_lines
from shares_compare import comparison_table as shares_table
import levels_text
from level_modes import (closeout_lines_for, mode_label, mode_lines, mode_rows, mode_table, replay_mode_lines,
                         replay_mode_table, replay_pair)
from risk_engine import MonteCarloResult, RiskReport
from sensitivity import Sensitivity, closeout_at, scenario_label, sensitivity_lines, table_rows
from simulation import MODEL_ORDER, SimulationReport, mc_note
from sizing import PositionSizing
import sensitivity
import simulation
import history_replay
import disclaimer

logger = logging.getLogger(__name__)


class PromptGenerationError(ValueError):
    """Intrare invalidă pentru generarea promptului."""


@dataclass(frozen=True)
class PromptConfig:
    """Opțiuni de formatare a promptului.

    Attributes:
        focus_horizon: Eticheta orizontului principal de interes (ex. ``"1y"``);
            dacă nu există în raport, este ignorată.
        decimals: Zecimale pentru procente.
        include_methodology_note: Include secțiunea cu limitările modelului.
    """

    focus_horizon: str | None = "1y"
    decimals: int = 2
    include_methodology_note: bool = True


@dataclass(frozen=True)
class PromptResult:
    """Rezultatul generării și copierii promptului (``skipped`` = copierea e oprită: ``--no-clipboard`` sau variabila)."""

    text: str
    copied: bool
    error: str | None = None
    fallback_path: Path | None = None
    skipped: bool = False


#: Misiunea 39 (E2): ``QUANT_RISK_CLIPBOARD=off`` = programul nu scrie în clipboard (ca ``--no-clipboard``).
CLIPBOARD_ENV = "QUANT_RISK_CLIPBOARD"
CLIPBOARD_OFF = ("off", "0", "no", "false")


def clipboard_off() -> bool:
    """Variabila de mediu oprește scrierea în clipboard."""
    return os.environ.get(CLIPBOARD_ENV, "").strip().lower() in CLIPBOARD_OFF


# --------------------------------------------------------------------------- #
# Formatare numerică
# --------------------------------------------------------------------------- #
def _finite(x: float | None) -> bool:
    return x is not None and math.isfinite(x)


def _pct(x: float | None, decimals: int = 2, signed: bool = True) -> str:
    return pct(x, decimals, signed)  # ca restul programului: „—” lipsă, fără „-0,00%” (A13-39, A13-45)


def _num(x: float | None, decimals: int = 2) -> str:
    if not _finite(x):
        return "—"
    assert x is not None
    return num(x, f',.{decimals}f')


def _bars(n: int, periods_per_year: int) -> str:
    """„120 bare (~0.48 ani)" — dă LLM-ului scara temporală."""
    return _t("prompt.bars.bare_ani", n=n, p1=n / periods_per_year)


def _asymmetry(mc: MonteCarloResult) -> float | None:
    """Raport P95 / |P5| al randamentului final; ``None`` dacă P5 >= 0."""
    p5, p95 = mc.terminal_return[5], mc.terminal_return[95]
    if p5 >= 0 or not math.isfinite(p5) or not math.isfinite(p95):
        return None
    return p95 / abs(p5)


# --------------------------------------------------------------------------- #
# Generator
# --------------------------------------------------------------------------- #
class PromptGenerator:
    """Construiește promptul structurat și îl pune în clipboard.

    Exemplu::

        gen = PromptGenerator(fallback_path=Path("last_prompt.txt"))
        result = gen.generate_and_copy(report, ticker="AAPL.US")
        if not result.copied:
            print(result.error)
    """

    def __init__(
        self,
        config: PromptConfig | None = None,
        fallback_path: Path | str | None = None,
    ) -> None:
        self.config = config or PromptConfig()
        self.fallback_path = Path(fallback_path) if fallback_path else None

    # ------------------------------ API public ------------------------------ #
    def build(
        self,
        report: RiskReport,
        ticker: str,
        extra_context: str | None = None,
        simulation: SimulationReport | None = None,
        sizing: PositionSizing | None = None,
        instrument: InstrumentConfig | None = None,
        execution: ExecutionReport | None = None,
        replay: ReplayResult | None = None,
        replay_comparison: SimulationComparison | None = None,
        sensitivity: Sensitivity | None = None,
        notices: Sequence[str] = (),
        level_context: LevelContext | None = None,
        currency: QuoteCurrency | None = None,
        sizing_example: bool = False,
        breakeven: BreakevenDrift | None = None,
        replay_alt: ReplayResult | None = None,
        execution_close: ExecutionReport | None = None,
        cost_sources: ResolvedInstrument | None = None,
        spread_floor_check: SpreadFloorCheck | None = None,
        vol_sensitivity: VolSensitivity | None = None,
        shares_comparison: SharesComparison | None = None,
        cost_banner: Sequence[str] = (),
        fx_line: str | None = None,
        start: Any = None,
        header: Sequence[Any] = (),
        facts: Sequence[str] = (),
        must_be_true: Sequence[str] = (),
        alerts: Alerts | None = None,
        fx_lines: Sequence[str] = (),
        levels_grid: Any = None,
        bootstrap_check: Any = None,
        net_caveat: str | None = None,
        data_note: str | None = None,
    ) -> str:
        """Returnează textul promptului (fără a-l copia).

        Dacă ``simulation`` este dat, tabelul Monte Carlo GBM simplu este înlocuit cu
        rezultatele celor 3 modele pe toate orizonturile (+ nivelurile țintă/stop și ``sizing``).

        Args:
            report: Raportul de risc calculat de :class:`risk_engine.RiskEngine`.
            ticker: Simbolul instrumentului (ex. ``"AAPL.US"``).
            extra_context: Notițe libere ale utilizatorului (teză, mărime poziție,
                preț de intrare etc.), adăugate într-o secțiune separată.

        Raises:
            PromptGenerationError: ticker gol sau raport fără scenarii Monte Carlo.
        """
        K = "prompt.build."  # cheile din catalog ale funcției
        ticker = ticker.strip()
        if not ticker:
            raise PromptGenerationError(_t(K + "tickerul_nu_poate"))
        if not report.monte_carlo:
            raise PromptGenerationError(_t(K + "raportul_nu_contine"))

        sections = ["\n".join(cost_banner)] if cost_banner else []  # sursa costurilor: prima, înaintea avertismentelor
        if data_note:  # date de probă (demo): înaintea oricărui alt text
            sections.insert(0, data_note)
        if alerts is None:  # apel direct: registrul din avertismente + simulare + fereastra de risc + dimensionare
            window = _t(K + "fereastra_de_risc", start=report.start, end=report.end)
            alerts = build_alerts(list(notices) + list(simulation.warnings if simulation is not None else [])
                                  + [window + w for w in report.warnings]
                                  + list(sizing.warnings if sizing is not None else []))
        self._alerts = alerts
        self._must_be_true = tuple(must_be_true)
        sections += [self._section_notices(alerts)] if alerts else []
        self._net_caveat = net_caveat
        if header:  # antetul obligatoriu, faptele fixe și „ce trebuie să fie adevărat”, înaintea cifrelor
            sections.append("\n".join([_t(K + "antet_ce_s")] + [f"- {h.text()}" for h in header]))
        if facts:
            sections.append("\n".join([_t(K + "fapte_pe_care")] + [f"- {x}" for x in facts]))
        if must_be_true:
            sections.append("\n".join([_t(K + "ce_trebuie_sa")] + [f"- {x}" for x in must_be_true]))
        sections += [
            self._section_context(report, ticker),
            self._section_tail(report),
            self._section_simulation(simulation, sizing, sizing_example, vol_sensitivity) if simulation
            else self._section_monte_carlo(report),
        ]
        if simulation is not None:
            sections.append(self._section_basis(start, simulation, execution))
        if instrument is not None:
            sections.append(self._section_costs(instrument, execution, simulation, cost_sources, spread_floor_check))
        if cost_sources is not None:
            sections.append(self._section_cost_sources(cost_sources))
        if fx_lines:
            sections.append("\n".join([_t(K + "risc_valutar_sensibilita")] + [f"- {x}" for x in fx_lines]))
        if shares_comparison is not None:
            sections.append(self._section_shares(shares_comparison))
        if breakeven is not None and breakeven.horizons:
            sections.append(self._section_breakeven(breakeven))
        if bootstrap_check is not None:
            from bootstrap_checks import widths_table
            head, rows = widths_table(bootstrap_check)
            lines = [_t(K + "bootstrap_martorul_gbm")] + [f"- {x}" for x in bootstrap_check.lines]
            lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            lines += ["| " + " | ".join(r) + " |" for r in rows]
            sections.append("\n".join(lines))
        if levels_grid is not None and simulation is not None:
            from levels_grid import GRID_LABEL, grid_lines, grid_table
            head, rows = grid_table(levels_grid, execution.plan.price_label if execution is not None else "")
            lines = [_t(K + "grila_de_niveluri", grid_label=GRID_LABEL)]
            lines += [f"- {x}" for x in grid_lines(levels_grid, {n: m.label for n, m in simulation.models.items()})]
            lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            lines += ["| " + " | ".join(r) + " |" for r in rows]
            sections.append("\n".join(lines))
        if simulation is not None:
            modes = self._section_level_modes(simulation, execution, execution_close, replay, replay_alt)
            if modes:
                sections.append(modes)
        if level_context is not None and level_context.distances:
            sections.append(self._section_levels(level_context))
        if sensitivity is not None and sensitivity.rows:
            sections.append(self._section_sensitivity(sensitivity, closeout_at(sensitivity, execution, simulation,
                                                                               self.config.focus_horizon)))
        if replay is not None:
            sections.append(self._section_replay(replay, replay_comparison, report))
        if self.config.include_methodology_note:
            sections.append(self._section_methodology(report, instrument, currency,
                                                      simulation.config.levels_mode if simulation else "close", fx_line,
                                                      execution is not None))
        if extra_context and extra_context.strip():
            sections.append(_t(K + "context_suplimentar_de") + extra_context.strip())
        sections.append(self._section_task(report, ticker))
        sections.append(_t(K + "nota", not_advice=disclaimer.NOT_ADVICE))
        return "\n\n".join(sections) + "\n"

    def generate_and_copy(
        self,
        report: RiskReport,
        ticker: str,
        extra_context: str | None = None,
        simulation: SimulationReport | None = None,
        sizing: PositionSizing | None = None,
        instrument: InstrumentConfig | None = None,
        execution: ExecutionReport | None = None,
        replay: ReplayResult | None = None,
        replay_comparison: SimulationComparison | None = None,
        sensitivity: Sensitivity | None = None,
        notices: Sequence[str] = (),
        level_context: LevelContext | None = None,
        currency: QuoteCurrency | None = None,
        sizing_example: bool = False,
        breakeven: BreakevenDrift | None = None,
        replay_alt: ReplayResult | None = None,
        execution_close: ExecutionReport | None = None,
        cost_sources: ResolvedInstrument | None = None,
        spread_floor_check: SpreadFloorCheck | None = None,
        vol_sensitivity: VolSensitivity | None = None,
        shares_comparison: SharesComparison | None = None,
        cost_banner: Sequence[str] = (),
        fx_line: str | None = None,
        start: Any = None,
        header: Sequence[Any] = (),
        facts: Sequence[str] = (),
        must_be_true: Sequence[str] = (),
        alerts: Alerts | None = None,
        fx_lines: Sequence[str] = (),
        levels_grid: Any = None,
        bootstrap_check: Any = None,
        net_caveat: str | None = None,
        data_note: str | None = None,
        copy: bool = True,
    ) -> PromptResult:
        """Construiește promptul și îl copiază în clipboard (``copy=False`` sau ``QUANT_RISK_CLIPBOARD=off``: doar îl
        salvează în ``fallback_path``, dacă e setat).

        Nu aruncă excepții din cauza clipboard-ului: în caz de eșec returnează
        ``copied=False`` cu mesajul de eroare și, dacă ``fallback_path`` este
        setat, salvează textul în fișier.
        """
        text = self.build(report, ticker, extra_context, simulation, sizing, instrument, execution, replay,
                          replay_comparison, sensitivity, notices, level_context, currency, sizing_example, breakeven,
                          replay_alt, execution_close, cost_sources, spread_floor_check, vol_sensitivity,
                          shares_comparison, cost_banner, fx_line, start, header, facts, must_be_true, alerts,
                          fx_lines, levels_grid, bootstrap_check, net_caveat, data_note)
        if not copy or clipboard_off():
            return PromptResult(text=text, copied=False, fallback_path=self._save_fallback(text), skipped=True)
        try:
            pyperclip.copy(text)
            logger.info(_t("prompt.generate_and_copy.prompt_copiat_in"), len(text))
            return PromptResult(text=text, copied=True)
        except (pyperclip.PyperclipException, OSError) as exc:
            logger.warning(_t("prompt.generate_and_copy.clipboard_indisponibil_s"), exc)
            saved = self._save_fallback(text)
            return PromptResult(text=text, copied=False, error=str(exc), fallback_path=saved)

    # ------------------------------ Secțiuni -------------------------------- #
    @staticmethod
    def _section_basis(start: Any, simulation: SimulationReport, execution: ExecutionReport | None) -> str:
        from basis import basis_parts

        lines, table = basis_parts(start, simulation, execution)
        out = [_t("prompt.section_basis.baza_calculului")] + [f"- {x}" for x in lines]
        if table is not None:
            head, rows = table
            out += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            out += ["| " + " | ".join(r) + " |" for r in rows]
        return "\n".join(out)

    def _section_context(self, r: RiskReport, ticker: str) -> str:
        d = self.config.decimals
        return "\n".join(
            [
                _t("prompt.section_context.context_cantitativ_calcu"),
                _t("prompt.section_context.generat_la", now=datetime.now()),
                _t("prompt.section_context.foloseste_exclusiv_cifre"),
                "",
                _t("prompt.section_context.instrument_si_interval"),
                _t("prompt.section_context.ticker", ticker=ticker),
                _t("prompt.section_context.interval_analizat", start=r.start, end=r.end,
                   n_returns=_bars(r.n_returns, r.periods_per_year)),
                _t("prompt.section_context.pret_la_inceputul", start_price=_num(r.start_price),
                   end_price=_num(r.end_price), window_low=_num(r.window_low), window_high=_num(r.window_high)),
                _t("prompt.section_context.randament_total_pe", total_return=_pct(r.total_return, d)),
                _t("prompt.section_context.deviatie_standard_per", std_per_bar=_pct(r.std_per_bar, d, signed=False),
                   annualized_vol=_pct(r.annualized_vol, d, signed=False)),
                _t("prompt.section_context.sharpe_anualizat_interva", sharpe=_num(r.sharpe)),
            ]
        )

    def _section_tail(self, r: RiskReport) -> str:
        d = self.config.decimals
        t = r.tail
        dd = r.drawdown
        conf = f"{num(t.confidence * 100, 'g')}%"
        recovered = _t("prompt.section_tail.da_pretul_a") if dd.recovered else _t("prompt.section_tail.nu_inca_sub")
        lines = [
            _t("prompt.section_tail.risc_de_coada"),
            # misiunea 37 (E10): perechea empirică, pe aceeași probă; gaussianul doar ca linie de comparație
            _t("prompt.section_tail.var_main", conf=conf, var_hist=_pct(t.var_hist, d)),
            _t("prompt.section_tail.cvar_main" if t.cvar_reliable else "prompt.section_tail.cvar_main_few",
               conf=conf, cvar=_pct(t.cvar, d), n_tail_obs=t.n_tail_obs),
            _t("prompt.section_tail.comparison_normal", conf=conf, var_param=_pct(t.var_param, d),
               cvar_param=_pct(t.cvar_param, d)),
            _t("prompt.section_tail.max_drawdown_pe", max_drawdown=_pct(dd.max_drawdown, d), peak_date=dd.peak_date,
               trough_date=dd.trough_date, recovered=recovered),
            _t("prompt.section_tail.durata_maxima_sub",
               longest_underwater_bars=_bars(dd.longest_underwater_bars, r.periods_per_year),
               current_underwater_bars=_bars(dd.current_underwater_bars, r.periods_per_year),
               current_drawdown=_pct(dd.current_drawdown, d)),
            _t("prompt.section_tail.skewness_kurtosis_in", skewness=_num(t.skewness),
               excess_kurtosis=_num(t.excess_kurtosis)),
        ]
        return "\n".join(lines)  # avertismentele de fiabilitate statistică: în registrul de sus

    def _section_monte_carlo(self, r: RiskReport) -> str:
        d = self.config.decimals
        c = r.mc_calibration
        conf = f"{num(r.tail.confidence * 100, 'g')}%"
        header = (
            _t("prompt.section_monte_carlo.simulare_monte_carlo", n_paths=c.n_paths, source=c.source,
               sigma_per_bar=_pct(c.sigma_per_bar, 3, signed=False), drift_mode=c.drift_mode,
               end_price=_num(r.end_price))
        )
        table = [
            _t("prompt.section_monte_carlo.orizont_p5_mediana", conf=conf),
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for mc in r.monte_carlo:
            asym = _asymmetry(mc)
            table.append(
                _t("prompt.section_monte_carlo.bare", label=mc.label, horizon_bars=mc.horizon_bars,
                   pct=_pct(mc.terminal_return[5], d), num=_num(mc.terminal_price[5]),
                   pct2=_pct(mc.terminal_return[50], d), num2=_num(mc.terminal_price[50]),
                   pct3=_pct(mc.terminal_return[95], d), num3=_num(mc.terminal_price[95]),
                   prob_loss=_pct(mc.prob_loss, 1, signed=False), cvar_return=_pct(mc.cvar_return, d),
                   median_max_drawdown=_pct(mc.median_max_drawdown, d),
                   tail_max_drawdown=_pct(mc.tail_max_drawdown, d),
                   prob_mdd_worse_than_20pct=_pct(mc.prob_mdd_worse_than_20pct, 1, signed=False),
                   p1=_num(asym) if asym is not None else 'n/a')
            )
        return header + "\n\n" + "\n".join(table)

    def _section_sensitivity(self, sens: Sensitivity, closeout_first: bool = False) -> str:
        """Aceleași cifre ca secțiunea din raport: scenariile de derivă pe orizonturi + constatările factuale."""
        K = "prompt.section_sensitivity."  # cheile din catalog ale funcției
        scen = "; ".join(scenario_label(s, sens.rates) for s in sens.scenarios)
        lines = [_t(K + "sensibilitate_la_ipoteza"),
                 _t(K + "aceleasi_modele_si", scen=scen)]
        head, rows = table_rows(sens)
        lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        lines += ["| " + " | ".join(r) + " |" for r in rows]
        lines += [""] + [f"- {x}" for x in sensitivity_lines(sens, self.config.focus_horizon, closeout_first)]
        lines += [f"- {sensitivity.BACKTEST_NOTE}"]
        return "\n".join(lines)

    def _section_replay(self, result: ReplayResult, cmp: SimulationComparison | None,
                        risk: RiskReport | None = None) -> str:
        lines = [_t("prompt.section_replay.istoric_acelasi_setup")]
        if not result.ok:
            return "\n".join(lines + [f"- {result.message or _t('prompt.section_replay.rejucarea_nu_are')}"])
        text = replay_lines(result)
        lines += [f"- {line}" for line in text[:2]]
        for caption, head, rows in replay_tables(result):
            lines += ["", f"{caption}:", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            lines += ["| " + " | ".join(r) + " |" for r in rows]
        lines.append("")
        if cmp is not None:
            lines.append(_t("prompt.section_replay.comparatie_cu_simularea", sentence=cmp.sentence))
        lines += [f"- {line}" for line in text[2:]]
        recent = recent_lines(result)
        if recent:
            lines += ["", f"### {history_replay.RECENT_TITLE}"] + [f"- {line}" for line in recent]
        episode = episode_line(risk.drawdown.max_drawdown, risk.start, risk.end) if risk is not None else None
        if episode:
            lines.append(f"- {episode}")
        return "\n".join(lines)

    def _section_costs(
        self, cfg: InstrumentConfig, rep: ExecutionReport | None, sim: SimulationReport | None,
        cost_sources: ResolvedInstrument | None = None, floor_check: SpreadFloorCheck | None = None,
    ) -> str:
        K = "prompt.section_costs."  # cheile din catalog ale funcției
        lines = [_t(K + "instrument_si_costuri", label=cfg.label)] \
            + [f"- {line}" for line in (*cfg.cost_lines(), *cfg.mechanic_lines(rep is not None))]
        below = below_floor_warning(cost_sources)
        if below:
            lines.append(_t(K + "avertisment", below=below))
        lines += [f"- {x}" for x in spread_floor_lines(floor_check)]
        if rep is not None:
            lines += [f"- {line}" for line in position_lines(rep)]
            horizons = sim.horizon_labels if sim else list(next(iter(rep.stats.values())))
            head, rows = execution_table(rep, horizons, simulation.MODEL_LABELS)
            mode = sim.config.levels_mode if sim is not None else "close"
            lines += ["", _t(K + "rezultate_nete_pe", capital=rep.plan.capital,
                             mode=levels_text.net_table_note(mode, sim)), "",
                      "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            lines += ["| " + " | ".join(r) + " |" for r in rows]
            exp = expectancy(sim, rep) if sim is not None else None
            if exp is not None and exp.horizons:
                head, rows = expectancy_table(exp)
                caveat = getattr(self, "_net_caveat", None)
                lines += ["", _t(K + "valoarea_asteptata_si",
                                 drift_mode=drift_tag(sim.config.drift_mode))
                          + (f" ({caveat})" if caveat else "")] + [
                    f"- {x}" for x in expectancy_lines(exp, self.config.focus_horizon)]
                lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
                lines += ["| " + " | ".join(r) + " |" for r in rows]
                lines += [f"- {x}" for x in expectancy_table_notes(exp)]  # † și „—” (misiunea 15, A13-27)
        return "\n".join(lines)

    @staticmethod
    def _section_shares(cmp: SharesComparison) -> str:
        K = "prompt.section_shares."  # cheile din catalog ale funcției
        head, rows = shares_table(cmp)
        lines = [_t(K + "cfd_vs_actiuni")] + [f"- {x}" for x in shares_lines(cmp)]
        lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(r) + " |" for r in rows]
        if cmp.grid is not None:
            ghead, grows = grid_table(cmp.grid)
            lines += ["",
                      _t(K + "sensibilitate_la_spreadu")] + [f"- {x}" for x in grid_lines(cmp.grid)]
            lines += ["", "| " + " | ".join(ghead) + " |", "|" + "---|" * len(ghead)]
            lines += ["| " + " | ".join(r) + " |" for r in grows]
        lines += [""] + [f"- {x}" for x in method_lines(cmp)]
        return "\n".join(lines)

    @staticmethod
    def _section_cost_sources(res: ResolvedInstrument) -> str:
        head, rows = provenance_table(res)
        lines = [_t("prompt.section_cost_sources.costuri_broker_si")] + [f"- {x}" for x in provenance_lines(res)]
        lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        lines += ["| " + " | ".join(c.replace("|", "/") for c in r) + " |" for r in rows]
        return "\n".join(lines)

    def _fx_reference(self) -> str | None:
        alerts = getattr(self, "_alerts", None)
        see = (alerts.see("currency") or alerts.see("currency_unconverted")) if alerts is not None else ""
        return _t("prompt.fx_reference.cursul_valutar", see=see) if see else None

    @staticmethod
    def _section_notices(alerts: Alerts) -> str:
        return "\n".join([_t("prompt.section_notices.avertismente_citeste_ina")]
                         + [f"- {x}" for x in alerts.lines()])

    def _section_breakeven(self, be: BreakevenDrift) -> str:
        head, rows = breakeven_table(be)
        lines = [_t("prompt.section_breakeven.deriva_de_echilibru")]
        lines += [f"- {x}" for x in breakeven_lines(be, self.config.focus_horizon)
                  if x not in getattr(self, "_must_be_true", ())]  # cele din „CE TREBUIE SĂ FIE ADEVĂRAT” nu se repetă
        lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        lines += ["| " + " | ".join(r) + " |" for r in rows]
        return "\n".join(lines)

    def _section_level_modes(self, sim: SimulationReport, execution: ExecutionReport | None,
                             execution_close: ExecutionReport | None, replay: ReplayResult | None,
                             replay_alt: ReplayResult | None) -> str:
        K = "prompt.section_level_modes."  # cheile din catalog ale funcției
        lv = sim.levels
        co = closeout_lines_for(execution, execution_close, replay, replay_alt, self.config.focus_horizon, sim)
        if lv.target is None and lv.stop is None:
            return "\n".join([_t(K + "inchiderea_fortata_intra")] + [f"- {x}" for x in co]) if co else ""
        lines = [_t(K + "tinta_si_stopul", levels_mode=mode_label(sim.config.levels_mode))]
        rows = mode_rows(sim, execution, execution_close)
        if rows:
            head, body = mode_table(rows)
            lines += [f"- {x}" for x in mode_lines(rows, self.config.focus_horizon, sim)]
            lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(b) + " |" for b in body]
        pair = replay_pair(replay, replay_alt)
        if len(pair) == 2:
            head, body = replay_mode_table(pair)
            lines += [""] + [f"- {x}" for x in replay_mode_lines(pair)]
            lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(b) + " |" for b in body]
        if co:
            lines += [""] + [f"- {x}" for x in co]
        return "\n".join(lines) if len(lines) > 1 else ""

    @staticmethod
    def _section_levels(ctx: LevelContext) -> str:
        head, rows = context_table(ctx)
        lines = [_t("prompt.section_levels.nivelurile_tinta_stop")] + [f"- {x}" for x in context_lines(ctx)]
        lines += ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        lines += ["| " + " | ".join(r) + " |" for r in rows]
        return "\n".join(lines)

    def _section_simulation(self, sim: SimulationReport, sizing: PositionSizing | None,
                            sizing_example: bool = False, vol_sensitivity: VolSensitivity | None = None) -> str:
        K = "prompt.section_simulation."  # cheile din catalog ale funcției
        d = self.config.decimals
        cfg, lv = sim.config, sim.levels
        lo, hi = min(cfg.fan_percentiles), max(cfg.fan_percentiles)
        lines = [
            _t(K + "simulari_multi_model", n_paths=cfg.n_paths, drift_mode=cfg.drift_mode,
               drift_mode2=drift_tag(cfg.drift_mode), calibration_years=cfg.calibration_years, spot=_num(sim.spot),
               as_of=sim.as_of, levels_mode=mode_label(cfg.levels_mode)),
            _t(K + "modele") + ", ".join(m.label for m in sim.models.values())
            + _t(K + "valorile_sunt_randamente",
                 levels_mode=levels_text.simulation_note(cfg.levels_mode, sim)),
        ]
        if lv.target is not None or lv.stop is not None or lv.entry is not None:
            rr = reward_risk(lv.target, lv.stop, sim.spot, lv.entry)
            lines.append(
                _t(K + "niveluri_intrare_tinta", entry=_num(lv.entry), target=_num(lv.target),
                   stop=_num(lv.stop))
                + (f"; {reward_risk_text(rr)}. {_t('expectancy.rr_note') if rr.from_entry is not None else ''}".rstrip()
                   if rr else ".")
            )
        if sizing is not None:
            lines.append(
                (_t(K + "pozitie_exemplu_capital", nominal_capital=NOMINAL_CAPITAL) if sizing_example else
                 _t(K + "pozitie_calculata")) + _t(K + "din_capital_risc",
                                             quantity_text=sizing.quantity_text,
                                             position_fraction=_pct(sizing.position_fraction, 1, signed=False),
                                             risk_fraction_actual=_pct(sizing.risk_fraction_actual, 2, signed=False))
            )
        has_lv = lv.target is not None and lv.stop is not None
        head = _t(K + "orizont_model_p", lo=lo, hi=hi, p1=cfg.confidence * 100,
                  p2=cfg.drawdown_threshold * 100)
        sep = "|---|---|---|---|---|---|---|---|---|"
        if has_lv:
            head += _t(K + "p_tinta_p")
            sep += "---|---|---|"
        rows = [head, sep]
        for label in sim.horizon_labels:
            for name in (m for m in MODEL_ORDER if m in sim.models):
                h = sim.models[name].horizons[label]
                row = (
                    f"| {label} | {sim.models[name].label} | {_pct(h.percentiles[lo], d)} | {_pct(h.median, d)} "
                    f"| {_pct(h.percentiles[hi], d)} | {_pct(h.prob_loss, 1, signed=False)} | {_pct(h.cvar, d)} "
                    f"| {_pct(h.mdd_p5, d)} | {_pct(h.prob_drawdown, 1, signed=False)} |"
                )
                if has_lv:
                    row += (
                        f" {_pct(h.prob_hit_target, 1, signed=False)} | {_pct(h.prob_hit_stop, 1, signed=False)} "
                        f"| {_pct(h.prob_target_first, 1, signed=False)} |"
                    )
                rows.append(row)
        rows.append("")
        rows.append(mc_note(cfg.n_paths))
        g = sim.models.get("garch")
        if g is not None:
            ppy = cfg.periods_per_year
            lines.append(
                _t(K + "garch_volatilitate_curen",
                   pct=_pct(g.details['garch_current_vol_period'] * math.sqrt(ppy), 1, signed=False),
                   pct2=_pct(g.details['garch_long_run_vol_period'] * math.sqrt(ppy), 1, signed=False))
            )
        lines += vol_sensitivity_lines(vol_sensitivity)
        return "\n".join(lines) + "\n\n" + "\n".join(rows)

    def _section_methodology(self, r: RiskReport, instrument: InstrumentConfig | None = None,
                             currency: QuoteCurrency | None = None, levels_mode: str = "close",
                             fx_line: str | None = None, simulated: bool = True) -> str:
        return "\n".join(
            [
                _t("prompt.section_methodology.limitarile_modelului_tin"),
                _t("prompt.section_methodology.gbm_presupune_log"),
                _t("prompt.section_methodology.var_cvar"),
                _t("prompt.section_methodology.distributia_simulata_nu",
                   levels_mode=levels_text.limitation(levels_mode)),
                *[f"- {x}" for x in scope_lines(instrument, currency.label if currency is not None else "EUR",
                                                 self._fx_reference() or fx_line, simulated)],
                _t("prompt.section_methodology.drift_zero_inseamna")
                if r.mc_calibration.drift_mode != "historical"
                else _t("prompt.section_methodology.drift_historical_extrapo"),
            ]
        )

    def _section_task(self, r: RiskReport, ticker: str) -> str:
        focus = self.config.focus_horizon
        labels = {mc.label for mc in r.monte_carlo}
        focus_line = (
            _t("prompt.section_task.orizontul_principal_de", focus=focus) if focus and focus in labels else
            _t("prompt.section_task.orizont_de_interes")
        )
        return "\n".join(
            [
                _t("prompt.section_task.sarcina"),
                _t("prompt.section_task.actioneaza_ca_analist", ticker=ticker, focus_line=focus_line),
                _t("prompt.section_task.pornind_de_la"),
                "",
                _t("prompt.section_task.1_catalizatori_macro"),
                _t("prompt.section_task.2_asimetria_risc"),
                _t("prompt.section_task.3_conditii_de"),
                "",
                _t("prompt.section_task.reguli_de_raspuns"),
                _t("prompt.section_task.daca_nu_ai"),
                _t("prompt.section_task.marcheaza_nivelul_de"),
                _t("prompt.section_task.ofera_scenarii_si"),  # misiunea 14 (A13-29): fără recomandare
                _t("prompt.section_task.reper_geometric"),
                _t("prompt.section_task.structureaza_raspunsul_p"),
            ]
        )

    # ------------------------------- Fallback ------------------------------- #
    def _save_fallback(self, text: str) -> Path | None:
        if self.fallback_path is None:
            return None
        try:
            self.fallback_path.parent.mkdir(parents=True, exist_ok=True)
            self.fallback_path.write_text(text, encoding="utf-8")
            logger.info(_t("prompt.save_fallback.prompt_salvat_in"), self.fallback_path)
            return self.fallback_path
        except OSError as exc:
            logger.error(_t("prompt.save_fallback.nu_s_a"), exc)
            return None
