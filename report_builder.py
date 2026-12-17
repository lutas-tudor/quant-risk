"""report_builder.py — raport HTML autonom (un singur fișier) cu simulările pe orizonturi de timp.

Graficele sunt făcute cu matplotlib și încorporate ca PNG base64, deci fișierul se poate muta,
trimite sau deschide oriunde, fără internet. Paleta categorică (un model = o culoare, în ordine
fixă) a fost validată cu ``validate_palette.js``; identitatea nu depinde doar de culoare:
legendă + etichete directe + tabel cu aceleași cifre.
"""

from __future__ import annotations

import base64
import html
import io
import re
from dataclasses import dataclass

from alerts import BLOCKS, MISLEADS, Alerts, build_alerts, severity_title
from run_header import kind_label, drift_tag
from datetime import datetime
from typing import TYPE_CHECKING, Any, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from instrument import (  # noqa: E402
    ExecutionReport,
    InstrumentConfig,
    execution_table,
    scope_lines,
    format_quantity,
    position_lines,
)
from history_replay import episode_line, recent_lines, recent_table
from history_replay import OUTCOMES, ReplayResult, SimulationComparison, comparison_table, replay_lines, replay_tables
from risk_engine import RiskReport  # noqa: E402
from simulation import MODEL_ORDER, SimulationReport, mc_note
import levels_text  # noqa: E402
from broker import ResolvedInstrument, provenance_lines, provenance_table  # noqa: E402
from cost_checks import SpreadFloorCheck, below_floor_warning, spread_floor_lines  # noqa: E402
from vol_check import VolSensitivity, vol_sensitivity_lines  # noqa: E402
from shares_compare import SharesComparison, distribution_table, grid_lines, grid_table, method_lines  # noqa: E402
from shares_compare import comparison_lines as shares_lines  # noqa: E402
from shares_compare import comparison_table as shares_table  # noqa: E402
from sizing import PositionSizing  # noqa: E402
import simulation
import history_replay
import i18n
from i18n import hint, lazy_texts, num, t as _t
import disclaimer
import display_currency as dcur
import tail_note

if TYPE_CHECKING:  # sensitivity.py importă din acest modul (ajutoarele de grafic): import doar pentru tipuri
    from breakeven_drift import BreakevenDrift
    from currency import QuoteCurrency
    from level_context import LevelContext
    from sensitivity import Sensitivity

MODEL_COLORS = {"gbm": "#2a78d6", "bootstrap": "#eb6834", "garch": "#1baf7a"}
INK, INK2, MUTED, GRID, SURFACE = "#1a1a1a", "#4a4a4a", "#767676", "#e6e6e3", "#fcfcfb"
NEG, POS = "#c0392b", "#2a78d6"
#: Rezultatele rejucării istorice: țintă (albastru), stop (roșu), expirat (gri neutru).
OUTCOME_COLORS = {"target": POS, "stop": NEG, "expired": "#9a9a96"}
HISTORY_YEARS = 3.0  # graficul de istoric: aceeași durată pentru acțiuni (252 bare/an) și crypto (365)


def _pct(x: float | None, d: int = 1, signed: bool = True) -> str:
    """Fracție → procent; sub jumătate din ultima zecimală afișată → zero (fără „-0.0%”)."""
    if x is None or not np.isfinite(x):
        return "—"
    x = 0.0 if abs(x) < 0.5 * 10 ** -(d + 2) else x
    return f"{num(x * 100, f'+.{d}f')}%" if signed else f"{num(x * 100, f'.{d}f')}%"


def _px(x: float) -> str:
    return num(x, ',.2f')


def _style(ax: plt.Axes) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8, length=2)
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def _png(fig: plt.Figure) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _img(b64: str, alt: str) -> str:
    return f'<img alt="{html.escape(alt)}" src="data:image/png;base64,{b64}">'


# --------------------------------------------------------------------------- #
# Grafice
# --------------------------------------------------------------------------- #
def chart_history(close: pd.Series, bars: int = 756) -> str:
    """Preț (ultimele ``bars`` bare) și drawdown-ul de sub el (drawdown față de vârful din grafic)."""
    s = close.iloc[-bars:]
    dd = s / s.cummax() - 1
    fig, (a, b) = plt.subplots(2, 1, figsize=(9, 4.2), sharex=True, gridspec_kw={"height_ratios": [3, 1.3]})
    a.plot(s.index, s.values, color=INK2, linewidth=1.4)
    b.fill_between(dd.index, dd.values * 100, 0, color=NEG, alpha=0.25, linewidth=0)
    b.plot(dd.index, dd.values * 100, color=NEG, linewidth=1.0)
    a.set_title(_t("report_builder.chart_history.istoric_pret_ajustat"), loc="left", fontsize=10, color=INK)
    a.set_ylabel(_t("report_builder.chart_history.pret"), fontsize=8, color=MUTED)
    b.set_ylabel("Drawdown %", fontsize=8, color=MUTED)
    for ax in (a, b):
        _style(ax)
    fig.tight_layout()
    return _png(fig)


def chart_fans(sim: SimulationReport) -> str:
    """Banda de scenarii în timp, câte un panou per model (aceeași scară pe y)."""
    models = [sim.models[m] for m in MODEL_ORDER if m in sim.models]
    fig, axes = plt.subplots(1, len(models), figsize=(4.2 * len(models), 3.8), sharey=True, squeeze=False)
    lo_p, hi_p = min(sim.config.fan_percentiles), max(sim.config.fan_percentiles)
    inner = sorted(sim.config.fan_percentiles)
    for ax, m in zip(axes[0], models):
        color = MODEL_COLORS[m.name]
        y = m.fan.years
        ax.fill_between(y, m.fan.prices[lo_p], m.fan.prices[hi_p], color=color, alpha=0.14, linewidth=0)
        if len(inner) >= 4:
            ax.fill_between(y, m.fan.prices[inner[1]], m.fan.prices[inner[-2]], color=color, alpha=0.24, linewidth=0)
        ax.plot(y, m.fan.prices[50 if 50 in m.fan.prices else inner[len(inner) // 2]], color=color, linewidth=2)
        ax.axhline(sim.spot, color=MUTED, linewidth=0.8, linestyle=":")
        if sim.levels.target is not None:
            ax.axhline(sim.levels.target, color=POS, linewidth=1.0, linestyle="--")
            ax.text(y[-1], sim.levels.target, _t("report_builder.chart_fans.tinta"), fontsize=7, color=INK2,
                    va="bottom", ha="right")
        if sim.levels.stop is not None:
            ax.axhline(sim.levels.stop, color=NEG, linewidth=1.0, linestyle="--")
            ax.text(y[-1], sim.levels.stop, " stop", fontsize=7, color=INK2, va="top", ha="right")
        ax.set_title(m.label, loc="left", fontsize=9, color=INK)
        ax.set_xlabel("ani", fontsize=8, color=MUTED)
        ax.text(y[-1], m.fan.prices[hi_p][-1], f"P{num(hi_p, 'g')}", fontsize=7, color=INK2, ha="right", va="bottom")
        ax.text(y[-1], m.fan.prices[lo_p][-1], f"P{num(lo_p, 'g')}", fontsize=7, color=INK2, ha="right", va="top")
        _style(ax)
    axes[0][0].set_ylabel(_t("report_builder.chart_fans.pret"), fontsize=8, color=MUTED)
    fig.suptitle(
        _t("report_builder.chart_fans.banda_de_scenarii", lo_p=lo_p, hi_p=hi_p),
        x=0.01, ha="left", fontsize=10, color=INK,
    )
    fig.tight_layout()
    return _png(fig)


def chart_distributions(sim: SimulationReport, labels: Sequence[str] | None = None, marks: bool = False) -> str:
    """Distribuția randamentului final per orizont, modelele suprapuse.

    ``labels`` = orizonturile desenate (implicit toate, graficul din „Detaliat”); ``marks`` = liniile intrării (S0),
    stopului și țintei pe axa randamentului (graficul din „Simplu”, misiunea 27: același grafic, un singur orizont)."""
    labels = sim.horizon_labels if labels is None else list(labels)
    cols = min(len(labels), 3)
    rows = int(np.ceil(len(labels) / cols))
    size = SIMPLE_CHART_SIZE if marks else (4.0 * cols, 2.9 * rows)
    fig, axes = plt.subplots(rows, cols, figsize=size, squeeze=False)
    for ax in axes.ravel()[len(labels):]:
        ax.axis("off")
    for ax, label in zip(axes.ravel(), labels):
        allr = np.concatenate([m.horizons[label].returns for m in sim.models.values()])
        lo, hi = np.percentile(allr, [0.5, 99.5])
        bins = np.linspace(lo, hi, 60)
        for name in MODEL_ORDER:
            if name not in sim.models:
                continue
            dens, edges = np.histogram(sim.models[name].horizons[label].returns, bins=bins, density=True)
            ax.plot((edges[:-1] + edges[1:]) / 2 * 100, dens / 100, color=MODEL_COLORS[name], linewidth=1.6,
                    label=sim.models[name].label)
        ax.axvline(0, color=MUTED, linewidth=0.8)
        if marks:
            _level_marks(ax, sim, lo, hi)
        ax.set_title(_t("report_builder.chart_distributions.orizont", label=label), loc="left", fontsize=9, color=INK)
        ax.set_xlabel(_t("report_builder.chart_distributions.randament_final"), fontsize=8, color=MUTED)
        ax.set_yticks([])
        _style(ax)
        ax.grid(False, axis="y")
    handles, lbls = axes.ravel()[0].get_legend_handles_labels()
    fig.legend(handles, lbls, loc="upper right", fontsize=8, frameon=False,
               ncol=len(lbls))
    fig.suptitle(_t("report_builder.chart_distributions.distributia_randamentulu"), x=0.01, ha="left", fontsize=10,
                 color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    return _png(fig)


#: Dimensiunea graficului din „Simplu” (un singur orizont, mai lat decât un panou din „Detaliat”).
SIMPLE_CHART_SIZE = (7.2, 3.3)
#: Înălțimile etichetelor liniilor (fracții din axă), ca etichetele apropiate să nu se suprapună.
_MARK_HEIGHTS = (0.97, 0.86, 0.75)


def _level_marks(ax: plt.Axes, sim: SimulationReport, lo: float, hi: float) -> None:
    """Intrarea (S0 = 0%), stopul și ținta ca linii verticale pe axa randamentului final (%), cu etichete; axa se
    lărgește cât să le cuprindă. Fără niveluri: doar intrarea."""
    K = "report_builder.simple_chart."
    marks = [(0.0, INK2, ":", _t(K + "entry"))]
    if sim.levels.stop is not None:
        marks.append((sim.levels.stop / sim.spot - 1.0, NEG, "--", _t(K + "stop")))
    if sim.levels.target is not None:
        marks.append((sim.levels.target / sim.spot - 1.0, POS, "--", _t(K + "target")))
    xs = [x * 100 for x, *_ in marks]
    left, right = min(lo * 100, *xs), max(hi * 100, *xs)
    pad = 0.05 * (right - left if right > left else 1.0)
    ax.set_xlim(left - pad, right + pad)
    for (x, color, style, text), y in zip(marks, _MARK_HEIGHTS):
        ax.axvline(x * 100, color=color, linewidth=1.3, linestyle=style)
        # misiunea 29 (C12): eticheta stopului (sub intrare) stă la STÂNGA liniei lui, spre exterior — scrisă la dreapta
        # trecea peste linia intrării când stopul e aproape; intrarea și ținta rămân la dreapta liniilor lor
        outward = x < 0
        ax.text(x * 100, y, f"{text} " if outward else f" {text}", transform=ax.get_xaxis_transform(), fontsize=8,
                color=color, ha="right" if outward else "left", va="top",
                bbox={"facecolor": SURFACE, "edgecolor": "none", "alpha": 0.85, "pad": 1.0})


def simple_horizon(sim: SimulationReport, focus: str | None) -> str | None:
    """Orizontul graficului din „Simplu”: cel principal, altfel ultimul (aceeași regulă ca cifrele-cheie)."""
    labels = list(sim.horizon_labels)
    if not labels:
        return None
    return focus if focus in labels else labels[-1]


def simple_chart(sim: SimulationReport, focus: str | None) -> str:
    """Graficul din „Simplu” (misiunea 27): distribuția randamentului final la orizontul principal, cu intrarea,
    stopul și ținta (PNG base64; ``""`` fără orizonturi). Același grafic în raport și în aplicație."""
    hz = simple_horizon(sim, focus)
    return chart_distributions(sim, [hz], marks=True) if hz is not None else ""


def simple_chart_caption(drift_mode: str | None) -> str:
    """Eticheta de sub graficul din „Simplu”: cu deriva zero „reper fără avantaj, nu o prognoză”; cu altă derivă
    eticheta spune ce derivă a presupus simularea (textul nu poate numi „fără avantaj” o simulare cu derivă)."""
    return _t(f"report_builder.simple_chart.caption_{drift_mode or 'zero'}")


def _simple_figure(inp: ReportInputs) -> str:
    """Graficul din „Simplu”, vizibil doar în „Simplu” (în „Detaliat” e graficul complet al distribuțiilor)."""
    if inp.plain is None:
        return ""
    b64 = inp.simple_chart if inp.simple_chart is not None else simple_chart(inp.simulation, inp.focus)
    if not b64:
        return ""
    alt = _t("report_builder.simple_chart.alt", horizon=simple_horizon(inp.simulation, inp.focus))
    caption = simple_chart_caption(inp.simulation.config.drift_mode)
    return (f'<figure class="simple-only">{_img(b64, alt)}<figcaption>{html.escape(caption)}</figcaption>'
            "</figure>")


def chart_probabilities(sim: SimulationReport) -> str:
    """Probabilități în funcție de timp: pierdere, drawdown mare, atingerea țintei/stopului."""
    K = "report_builder.chart_probabilities."  # cheile din catalog ale funcției
    labels = sim.horizon_labels
    years = [next(iter(sim.models.values())).horizons[k].years for k in labels]
    panels: list[tuple[str, str]] = [
        ("prob_loss", _t(K + "p_pierdere_la")),
        ("prob_drawdown", _t(K + "p_drawdown_pe", p1=sim.config.drawdown_threshold * 100))]
    if sim.levels.target is not None:
        panels.append(("prob_hit_target", _t(K + "p_atinge_tinta")))
    if sim.levels.stop is not None:
        panels.append(("prob_hit_stop", _t(K + "p_atinge_stopul")))
    cols = 2
    rows = int(np.ceil(len(panels) / cols))
    fig, axes = plt.subplots(rows, cols, figsize=(8.6, 2.9 * rows), squeeze=False)
    for ax in axes.ravel()[len(panels):]:
        ax.axis("off")
    for ax, (attr, title) in zip(axes.ravel(), panels):
        for name in MODEL_ORDER:
            if name not in sim.models:
                continue
            vals = [getattr(sim.models[name].horizons[k], attr) * 100 for k in labels]
            ax.plot(years, vals, color=MODEL_COLORS[name], linewidth=1.8, marker="o", markersize=3.5,
                    label=sim.models[name].label)
        ax.set_title(title, loc="left", fontsize=9, color=INK)
        ax.set_xlabel("ani", fontsize=8, color=MUTED)
        ax.set_ylabel("%", fontsize=8, color=MUTED)
        ax.set_ylim(bottom=0)
        _style(ax)
    handles, lbls = axes.ravel()[0].get_legend_handles_labels()
    fig.legend(handles, lbls, loc="upper right", fontsize=8, frameon=False,
               ncol=len(lbls))
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    return _png(fig)


def chart_replay(result: ReplayResult) -> str:
    """Rejucarea istorică: rezultatul pe anul intrării (100% stivuit) și barele până la rezultat."""
    by = result.by_year
    fig, (a, b) = plt.subplots(1, 2, figsize=(10, 3.6), gridspec_kw={"width_ratios": [1.7, 1]})
    totals = by.sum(axis=1).replace(0, np.nan)
    frac = by.div(totals, axis=0).fillna(0.0)
    x = np.arange(len(by))
    bottom = np.zeros(len(by))
    for name in OUTCOMES:
        a.bar(x, frac[name].to_numpy() * 100, bottom=bottom * 100, width=0.82, color=OUTCOME_COLORS[name],
              label=history_replay.OUTCOME_LABELS[name], linewidth=0)
        bottom += frac[name].to_numpy()
    every = max(1, int(np.ceil(len(by) / 14)))
    a.set_xticks(x[::every])
    a.set_xticklabels([str(y) for y in by.index[::every]], rotation=0)
    a.set_ylim(0, 100)
    a.set_ylabel(_t("report_builder.chart_replay.din_intrarile_anului"), fontsize=8, color=MUTED)
    a.set_title(_t("report_builder.chart_replay.primul_rezultat_dupa"), loc="left", fontsize=9, color=INK)
    a.legend(loc="upper left", bbox_to_anchor=(0, -0.12), ncol=3, fontsize=8,
             frameon=False)
    _style(a)
    a.grid(False, axis="x")
    h = result.setup.horizon_bars if result.setup else 1
    bins = np.linspace(0, h, min(30, h) + 1)
    for name, data in (("target", result.bars_to_target), ("stop", result.bars_to_stop)):
        if data.size:  # contururi, nu umplere: două distribuții suprapuse rămân lizibile
            b.hist(data, bins=bins, color=OUTCOME_COLORS[name], histtype="step", linewidth=1.8,
                   label=f"{history_replay.OUTCOME_LABELS[name]} ({data.size})")
    if result.bars_to_target.size or result.bars_to_stop.size:
        b.legend(fontsize=8, frameon=False)
    b.set_title(_t("report_builder.chart_replay.bare_pana_la"), loc="left", fontsize=9, color=INK)
    b.set_xlabel(_t("report_builder.chart_replay.bare_de_la"), fontsize=8, color=MUTED)
    b.set_yticks([])
    _style(b)
    b.grid(False, axis="y")
    fig.tight_layout()
    return _png(fig)


def _html_table(head: list[str], rows: list[list[str]], left_cols: int = 1) -> str:
    return (
        '<div class="scroll"><table><thead><tr>'
        + "".join(f"<th{' class=r' if i >= left_cols else ''}>{html.escape(h)}</th>" for i,
                  h in enumerate(head))
        + '</tr></thead><tbody>'
        + "".join("<tr>" + "".join(f"<td{' class=l' if i < left_cols else ''}>{html.escape(c)}</td>"
                                   for i, c in enumerate(r)) + "</tr>" for r in rows)
        + '</tbody></table></div>'
    )


def _sensitivity(inp: ReportInputs) -> str:
    """Secțiunea „Cât depinde rezultatul de ipoteza de derivă” (scenariile zero / rata fără risc / moderat)."""
    K = "report_builder.sensitivity."  # cheile din catalog ale funcției
    sens = inp.sensitivity
    if sens is None or not sens.rows:
        return ""
    from sensitivity import (BACKTEST_NOTE, chart_sensitivity, closeout_at, scenario_label, sensitivity_lines,
                             table_rows)

    head, rows = table_rows(sens)
    body = []
    for i, row in enumerate(rows):
        first = i == 0 or row[0] != rows[i - 1][0]
        cells = "".join(f'<td{" class=l" if j == 1 else ""}>{html.escape(c if (j or first) else "")}</td>'
                        for j, c in enumerate(row))
        body.append(f'<tr{" class=first" if first else ""}>{cells}</tr>')
    scen = "; ".join(scenario_label(s, sens.rates) for s in sens.scenarios)
    charts = chart_sensitivity(sens)
    return (
        _t(K + "h2_cat_depinde", scen=html.escape(scen),
           escape=html.escape(simulation.LEVELS_MODE_LABELS.get(inp.simulation.config.levels_mode, "")))
        + "".join(f"<li>{html.escape(x)}</li>" for x in sensitivity_lines(
            sens, inp.focus, closeout_at(sens, inp.execution, inp.simulation, inp.focus)))
        + f'</ul><div class="warn">{html.escape(BACKTEST_NOTE)}</div>'
        + ('<div class="pair">' + "".join(f'<div>{_img(c, _t(K + "probabilitati_pe_orizont"))}</div>'
                                         for c in charts) + '</div>' if charts else "")
        + '<div class="scroll"><table><thead><tr>' + "".join(f"<th>{html.escape(h)}</th>" for h in head)
        + '</tr></thead><tbody>' + "".join(body) + '</tbody></table></div>'
    )


def _basis(inp: ReportInputs) -> str:
    """Secțiunea „Baza calculului”: prețul de start, ce înseamnă fiecare mărime și rezultatele pe tip de ieșire."""
    from basis import basis_parts

    lines, table = basis_parts(inp.start, inp.simulation, inp.execution)
    if not lines:
        return ""
    out = _t("report_builder.basis.h2_baza_calculului") + "".join(f"<li>{html.escape(x)}</li>" for x in lines) + "</ul>"
    if table is not None:
        out += _html_table(*table) + _t("report_builder.basis.p_class_sub")
    return out


def _expectancy(inp: ReportInputs) -> str:
    """Secțiunea „Valoarea așteptată și pragul de echilibru” (doar cu plan de execuție)."""
    K = "report_builder.expectancy."  # cheile din catalog ale funcției
    from expectancy import expectancy, expectancy_lines, expectancy_table, expectancy_table_notes

    exp = expectancy(inp.simulation, inp.execution)
    if exp is None or not exp.horizons:
        return ""
    head, rows = expectancy_table(exp)
    return (
        _t(K + "h2_valoarea_asteptata",
           escape=html.escape(drift_tag(inp.simulation.config.drift_mode)),
           p1=html.escape(f' ({inp.net_caveat})') if inp.net_caveat else '')
        + "".join(f"<li>{html.escape(x)}</li>" for x in expectancy_lines(exp, inp.focus)) + "</ul>"
        + _html_table(head, rows)
        + "".join(f'<p class="sub">{html.escape(x)}</p>' for x in expectancy_table_notes(exp))
        + _t(K + "p_class_sub", escape=html.escape(simulation.LEVELS_MODE_LABELS.get(inp.simulation.config.levels_mode,
                                                                                      "")))
    )


def _breakeven(inp: ReportInputs) -> str:
    """Secțiunea „Ce creștere ai nevoie ca să ieși pe zero” (deriva de echilibru)."""
    K = "report_builder.breakeven."  # cheile din catalog ale funcției
    be = inp.breakeven
    if be is None or not be.horizons:
        return ""
    from breakeven_drift import DRIFT_RANGE, breakeven_lines, breakeven_table

    head, rows = breakeven_table(be)
    lo, hi = DRIFT_RANGE
    return (
        _t(K + "h2_ce_crestere") + "".join(f"<li>{html.escape(x)}</li>" for x in breakeven_lines(be, inp.focus)
                         if x not in inp.must_be_true)  # cele de sus („Ce trebuie să fie adevărat”) nu se repetă
        + "</ul>" + _html_table(head, rows)
        + _t(K + "p_class_sub", p1=lo * 100, p2=hi * 100,
             escape=html.escape(simulation.LEVELS_MODE_LABELS.get(inp.simulation.config.levels_mode, '')))
    )


def report_alerts(inp: ReportInputs) -> Alerts:
    """Registrul raportului: cel dat de pipeline sau, pentru apeluri directe, construit din avertismente + simulare +
    fereastra de risc (o singură dată fiecare)."""
    if inp.alerts is not None:
        return inp.alerts
    window = (_t("report_builder.report_alerts.fereastra_de_risc", start=inp.risk.start, end=inp.risk.end)
              if inp.risk is not None else "")
    return build_alerts(list(inp.notices) + list(inp.simulation.warnings)
                        + [window + w for w in (inp.risk.warnings if inp.risk is not None else [])]
                        + list(inp.sizing.warnings if inp.sizing is not None else []))


def fx_reference(alerts: Alerts) -> str | None:
    """În metodologie, cursul valutar trimite la avertismentul de sus (același lucru nu se spune de două ori)."""
    see = alerts.see("currency") or alerts.see("currency_unconverted")  # misiunea 37: moneda care nu se convertește
    return _t("report_builder.fx_reference.cursul_valutar", see=see) if see else None


def _alerts_block(alerts: Alerts) -> str:
    """Avertismentele, o singură dată, grupate și ordonate după gravitate."""
    K = "report_builder.alerts_block."  # cheile din catalog ale funcției
    if not alerts:
        return ""
    cls = {BLOCKS: "warn big stop", MISLEADS: "warn big"}
    parts = [_t(K + "h2_avertismente_h2")]
    for severity, items in alerts.by_severity():
        parts.append(f"<h3>{html.escape(severity_title(severity))}</h3>")
        parts += [f'<div class="{cls.get(severity, "warn")}"><b>{a.ref} · {html.escape(a.label)}:</b> '
                  f'{html.escape(a.text)}</div>' for a in items]
    return "".join(parts)


def _bootstrap_check(inp: ReportInputs) -> str:
    """„Bootstrap: martorul GBM și lățimea blocului” (și atingerile stopului față de istoric)."""
    from bootstrap_checks import widths_table

    chk = inp.bootstrap_check
    if chk is None:
        return ""
    head, rows = widths_table(chk)
    return (_t("report_builder.bootstrap_check.h2_bootstrap_martorul")
            + "".join(f"<li>{html.escape(x)}</li>" for x in chk.lines) + "</ul>" + _html_table(head, rows))


def _levels_grid(inp: ReportInputs) -> str:
    """Grila de niveluri — „grilă mecanică, nu recomandare”, în ordinea grilei (nu după EV)."""
    from levels_grid import GRID_LABEL, grid_lines, grid_table

    g = inp.levels_grid
    if g is None:
        return ""
    head, rows = grid_table(g, inp.execution.plan.price_label if inp.execution is not None else "")
    labels = {n: m.label for n, m in inp.simulation.models.items()}
    return (_t("report_builder.levels_grid.h2_grila_de", grid_label=html.escape(GRID_LABEL))
            + "".join(f"<li>{html.escape(x)}</li>" for x in grid_lines(g, labels)) + "</ul>" + _html_table(head, rows))


def _run_header(inp: ReportInputs) -> str:
    """Antetul obligatoriu: instrument, preț de start, cotație, derivă, σ pe model, fereastra, costuri, traiectorii."""
    if not inp.header:
        return ""
    return _t("report_builder.run_header.h2_antet_h2") + header_table(inp.header)


def header_table(items: Sequence[Any]) -> str:
    """Tabelul „Antet” (misiunea 28): mărime / valoare / tip, cu lățimi fixe pe coloane, totul aliniat la stânga și
    textul frânt pe rânduri (``table.kv`` în CSS). Înainte folosea ``_html_table``, funcția tabelelor numerice:
    valorile aliniate la dreapta și fără frângere, deci o singură valoare lungă (profilul brokerului, lista
    dividendelor) lățea tot tabelul, iar valorile scurte ieșeau din zona vizibilă. Un rând cu forma condensată
    (``HeaderItem.short``, ex. dividendele) arată condensatul și textul complet la cerere."""
    head = "".join(f'<th scope="col">{html.escape(_t(k))}</th>' for k in (
        "report_builder.run_header.marime", "report_builder.run_header.value", "report_builder.run_header.kind"))
    rows = []
    for h in items:
        short = getattr(h, "short", None)
        value = html.escape(h.value) if not short else (
            html.escape(short) + f'<details class="more"><summary>{html.escape(_t("report_builder.run_header.full"))}'
            f"</summary>{html.escape(h.value)}</details>")
        rows.append(f'<tr><th scope="row">{html.escape(h.label)}</th><td>{value}</td>'
                    f'<td class="kind">{html.escape(kind_label(h.kind))}</td></tr>')
    return ('<div class="scroll"><table class="kv"><colgroup><col class="k"><col><col class="t"></colgroup>'
            f"<thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>")


def _key_figures(inp: ReportInputs) -> str:
    """Rândul de cifre-cheie (``key_figures``): aceleași clase pentru orice valoare, fără culori de semafor."""
    if inp.execution is None:
        return ""
    from key_figures import key_figures

    figs = key_figures(inp.simulation, inp.execution, inp.focus, inp.cost_sources)
    if not figs:
        return ""
    return ('<div class="keyfigs">' + "".join(
        f'<div class="kf"><div class="k">{html.escape(f.label)}</div><div class="v">{html.escape(f.value)}</div>'
        f'<div class="s">{html.escape(f.note)}</div></div>' for f in figs) + '</div>')


DETAILS_JS = ("function qrDetails(o){document.querySelectorAll('details.sec').forEach(function(d){d.open=o;});}"
              "window.addEventListener('beforeprint',function(){qrDetails(true);});")
#: Comutatorul „Simplu / Detaliat”: în „Simplu” se ascund cifrele-cheie și detaliile (rămân rezumatul și
#: avertismentele); fără JavaScript se vede tot.
VIEW_JS = ("function qrView(v){document.body.classList.toggle('simple',v==='simple');"
           "document.querySelectorAll('.viewbar button').forEach(function(b){"
           "b.setAttribute('aria-pressed',String(b.dataset.view===v));});}")
#: Apelul care alege modul la deschidere, scris o singură dată, la sfârșitul raportului (``qrView('simple');``); în
#: butoanele comutatorului apelul n-are „;”, deci nu se potrivește.
VIEW_CALL = re.compile(r"qrView\('(simple|detailed)'\);")
#: În copia din aplicație, comutatorul raportului e ascuns: modul îl alege comutatorul aplicației (misiunea 26).
EMBED_CSS = "<style>.viewbar{display:none!important}</style>"


def initial_view(page: str) -> str | None:
    """Modul în care se deschide un raport („simple” / „detailed”), sau ``None`` fără comutator."""
    calls = VIEW_CALL.findall(page)
    return calls[-1] if calls else None


def embedded(page: str, view: str) -> str:
    """Copia raportului pusă în pagina aplicației (misiunea 26): se deschide pe modul aplicației, iar comutatorul
    raportului e ascuns.

    Aplicația are un singur comutator, deasupra „Pe scurt”. Un clic în cadrul HTML nu poate ajunge înapoi la
    aplicație, deci două comutatoare ar putea arăta moduri diferite (graficele ascunse sub „Detaliat”). Fișierul de pe
    disc (descărcat sau deschis în browser) rămâne neschimbat, cu modul lui de la generare. Un raport fără comutator
    (fără „Pe scurt”) se întoarce așa cum e: se vede deja tot.
    """
    from plain_summary import VIEWS

    if view not in VIEWS:
        raise ValueError(view)
    calls = list(VIEW_CALL.finditer(page))
    if not calls:
        return page
    last = calls[-1]
    page = page[:last.start()] + f"qrView('{view}');" + page[last.end():]
    head = page.find("</head>")
    return page[:head] + EMBED_CSS + page[head:] if head >= 0 else EMBED_CSS + page


def _plain(inp: ReportInputs) -> str:
    """„Pe scurt”: propozițiile rezumatului, „Ce înseamnă?” și comutatorul „Simplu / Detaliat”."""
    from plain_summary import VIEWS, glossary

    p = inp.plain
    if p is None:
        return ""
    terms = "".join(f"<dt>{html.escape(term)}</dt><dd>{html.escape(text)}</dd>" for term, text in glossary())
    buttons = "".join(f'<button type="button" data-view="{v}" onclick="qrView(\'{v}\')">'
                      f'{html.escape(_t(f"plain.mode_{v}"))}</button>' for v in VIEWS)
    return (f'<section class="plain"><h2>{html.escape(_t("plain.title"))}</h2>'
            + "".join(f"<p>{html.escape(s)}</p>" for s in p.sentences)
            + f'<details class="gloss"><summary>{html.escape(_t("plain.glossary_title"))}</summary><dl>{terms}</dl>'
            + f'</details><div class="viewbar" role="group"><span>{html.escape(_t("plain.mode_label"))}:</span>'
            + buttons + "</div></section>")


def _tail_note(small: tail_note.Assessment) -> str:
    """Nota despre probabilitățile mici, o singură dată (sub cifrele-cheie, în „Detaliat”): cu cifre pentru valorile din
    domeniul testului istoric, fraza fără cifre pentru celelalte; nimic fără valori sub 5%."""
    if not small:
        return ""
    return (f'<div class="tailnote" id="tail-note"><b>{html.escape(_t("tail_note.title"))}.</b> '
            + " ".join(html.escape(s) for s in tail_note.block_sentences(small)) + "</div>")


def _tail_ref(section: str, small: tail_note.Assessment) -> str:
    """Trimiterea scurtă de la finalul unei secțiuni care arată o astfel de probabilitate sub 5% (la nota cu cifre dacă
    secțiunea are o valoare în domeniu, altfel la fraza fără cifre)."""
    if section not in small.sections:
        return ""
    text = tail_note.ref_text(small.sections[section])
    return f'<p class="sub tailref"><a href="#tail-note">{html.escape(text)}</a></p>'


def _collapsible(part: str) -> str:
    """O secțiune de detalii ca ``<details>``: titlul = primul ``<h2>`` (rămâne ``<h2>`` în ``<summary>``)."""
    start = part.find("<h2")
    if start < 0:
        return part
    end = part.find("</h2>", start)
    if end < 0:
        return part
    end += len("</h2>")
    return (f'<details class="sec"><summary>{part[start:end]}</summary>{part[:start]}{part[end:]}</details>')


def _must_be_true(inp: ReportInputs) -> str:
    if not inp.must_be_true:
        return ""
    return (_t("report_builder.must_be_true.section_class_mustbe")
            + "".join(f"<li>{html.escape(x)}</li>" for x in inp.must_be_true) + '</ul></section>')


def _levels_modes(inp: ReportInputs) -> str:
    """Secțiunea „Ținta și stopul: intraday vs pe închideri” (simulare și istoric, una lângă alta)."""
    from level_modes import (closeout_lines_for, mode_label, mode_lines, mode_rows, mode_table, replay_mode_lines,
                             replay_mode_table, replay_pair)

    sim = inp.simulation
    co = closeout_lines_for(inp.execution, inp.execution_close, inp.replay, inp.replay_alt, inp.focus, sim)
    co_html = "<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in co) + "</ul>" if co else ""
    if sim.levels.target is None and sim.levels.stop is None:
        return _t("report_builder.levels_modes.h2_inchiderea_fortata", co_html=co_html) if co else ""
    rows = mode_rows(sim, inp.execution, inp.execution_close)
    pair = replay_pair(inp.replay, inp.replay_alt)
    parts = [_t("report_builder.levels_modes.h2_tinta_si", escape=html.escape(mode_label(sim.config.levels_mode)))]
    if rows:
        head, body = mode_table(rows)
        parts.append("<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in mode_lines(rows, inp.focus, sim)) + "</ul>"
                     + _html_table(head, body))
    elif sim.config.levels_mode == "close":
        parts.append(_t("report_builder.levels_modes.p_class_sub", hint=hint("levels_close")))
    if len(pair) == 2:
        head, body = replay_mode_table(pair)
        parts.append("<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in replay_mode_lines(pair)) + "</ul>"
                     + _html_table(head, body))
    if co_html:
        parts.append(co_html)
    return "".join(parts) if len(parts) > 1 else ""


def _levels(inp: ReportInputs) -> str:
    """Secțiunea „Nivelurile tale față de volatilitate”."""
    K = "report_builder.levels."  # cheile din catalog ale funcției
    ctx = inp.level_context
    if ctx is None or not ctx.distances:
        return ""
    from level_context import context_lines, context_table

    head, rows = context_table(ctx)
    return (
        _t(K + "h2_nivelurile_tale") + "".join(f"<li>{html.escape(x)}</li>" for x in context_lines(ctx)) + "</ul>"
        + _html_table(head, rows)
        + _t(K + "p_class_sub")
    )


def _replay(inp: ReportInputs) -> str:
    """Secțiunea „Istoric: același setup rejucat pe date reale”."""
    K = "report_builder.replay."  # cheile din catalog ale funcției
    result = inp.replay
    if result is None:
        return ""
    title = _t(K + "h2_istoric_acelasi")
    if not result.ok:
        return title + f'<p class="sub">{html.escape(result.message or _t(K + "rejucarea_nu_are"))}</p>'
    lines = replay_lines(result)
    overlap = lines[2]
    parts = [
        title,
        "<ul>" + "".join(f"<li>{html.escape(line)}</li>" for line in lines[:2]) + "</ul>",
        f'<div class="warn">{html.escape(overlap)}</div>',
    ]
    for caption, head, rows in replay_tables(result):
        parts.append(f'<p class="sub">{html.escape(caption)}</p>' + _html_table(head, rows))
    cmp = inp.replay_comparison
    if cmp is not None:
        ch, cr = comparison_table(cmp)
        parts.append(_t(K + "p_b_comparatie", sentence=html.escape(cmp.sentence)) + _html_table(ch, cr))
    parts.append("<ul>" + "".join(f"<li>{html.escape(line)}</li>" for line in lines[3:]) + "</ul>")
    parts.append(_img(chart_replay(result), _t(K + "rejucarea_istorica_rezul")))
    recent = recent_lines(result)
    if recent:
        table = recent_table(result)
        parts.append(f"<h3>{html.escape(history_replay.RECENT_TITLE)}</h3><p>{html.escape(recent[0])}</p>"
                     + (_html_table(*table) if table else "") + f'<div class="warn">{html.escape(recent[1])}</div>')
    risk = inp.risk
    episode = episode_line(risk.drawdown.max_drawdown, risk.start, risk.end) if risk is not None else None
    if episode:
        parts.append(f"<p>{html.escape(episode)}</p>")
    return "".join(parts)


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ReportInputs:
    """Tot ce intră în raport.

    Attributes:
        symbol: Simbolul afișat.
        close: Seria de preț ajustat (pentru graficul de istoric).
        simulation: Rezultatul simulării.
        risk: Raportul de risc istoric (opțional).
        sizing / capital / risk_fraction: Dimensionarea poziției (opțional).
        notes: Notițe ale utilizatorului (teza).
        generated_at: Momentul generării (implicit acum).
        instrument / execution / instrument_notes: Tipul instrumentului, rezultatele după costuri și avertismentele
            lui (secțiunea „Instrument și costuri”; lipsește fără ``instrument``).
        replay / replay_comparison: Rejucarea istorică a aceluiași setup și comparația cu simularea (opțional).
        sensitivity / focus: Rezultatele pe scenarii de derivă și orizontul de referință al textului (opțional).
        notices: Avertismente afișate vizibil la începutul raportului (capital nespecificat, monedă).
        level_context: Nivelurile țintă/stop față de volatilitate (opțional).
        currency: Moneda de cotare (pentru metodologie); ``None`` = netestată.
        capital_example: Capitalul afișat e contul exemplu (capital nespecificat).
    """

    symbol: str
    close: pd.Series
    simulation: SimulationReport
    risk: RiskReport | None = None
    sizing: PositionSizing | None = None
    capital: float | None = None
    risk_fraction: float | None = None
    notes: str | None = None
    generated_at: datetime | None = None
    instrument: InstrumentConfig | None = None
    execution: ExecutionReport | None = None
    instrument_notes: tuple[str, ...] = ()
    replay: ReplayResult | None = None
    replay_comparison: SimulationComparison | None = None
    sensitivity: Sensitivity | None = None
    focus: str | None = "1y"
    notices: tuple[str, ...] = ()
    level_context: LevelContext | None = None
    currency: QuoteCurrency | None = None
    capital_example: bool = False
    breakeven: BreakevenDrift | None = None
    replay_alt: ReplayResult | None = None
    execution_close: ExecutionReport | None = None
    cost_sources: ResolvedInstrument | None = None
    spread_floor_check: SpreadFloorCheck | None = None
    vol_sensitivity: VolSensitivity | None = None
    shares_comparison: SharesComparison | None = None
    cost_banner: tuple[str, ...] = ()  # sursa costurilor (profil + data, override-uri manuale): sub titlu
    fx_line: str | None = None  # cursul folosit pentru sumele în EUR (metodologie)
    fx_rate: float = 1.0  # EUR pentru 1 unitate a prețurilor date (pentru prețurile din dimensionare)
    header: tuple[Any, ...] = ()  # antetul obligatoriu (``run_header.header_items``)
    must_be_true: tuple[str, ...] = ()  # „Ce trebuie să fie adevărat” (deriva de echilibru, pragul)
    alerts: Alerts | None = None  # registrul de avertismente; ``None`` = construit din ``notices`` + simulare + risc
    fx_lines: tuple[str, ...] = ()  # „Risc valutar (sensibilitate, nu simulare)”
    levels_grid: Any = None  # ``levels_grid.LevelsGrid`` (opțional)
    bootstrap_check: Any = None  # ``bootstrap_checks.BootstrapCheck`` (opțional)
    net_caveat: str | None = None  # ex. „cifre nete optimiste — spread necunoscut” (titlul secțiunii EV)
    data_note: str | None = None  # banda „date de probă” (demo), prima în raport
    start: Any = None  # ``basis.StartPrice``: prețul de start P0 și modul de intrare
    plain: Any = None  # ``plain_summary.PlainSummary``: „Pe scurt”, primul bloc (în ambele moduri de afișare)
    view: str = "detailed"  # modul de afișare la deschidere: „simple” (doar rezumatul și avertismentele) / „detailed”
    simple_chart: str | None = None  # graficul din „Simplu” (PNG base64, ``simple_chart``); ``None`` = desenat aici
    display_status: str | None = None  # „Sume afișate în USD …” (raportul în moneda instrumentului, misiunea 27)


def _shares(inp: ReportInputs) -> str:
    """Secțiunea „CFD sau acțiuni reale?” (același setup, aceleași traiectorii)."""
    cmp = inp.shares_comparison
    if cmp is None:
        return ""
    lines = shares_lines(cmp)
    head, rows = shares_table(cmp)
    dhead, drows = distribution_table(cmp)
    marker = tuple(tpl.split(":")[0]  # „NEEXECUTABIL” / „NOT EXECUTABLE”, în orice limbă
                   for tpl in i18n.all_templates("shares_compare.comparison_lines.neexecutabil_la_acest"))
    warn = [x for x in lines if x.startswith(marker)]
    rest = [x for x in lines if not x.startswith(marker)]
    return (_t("report_builder.shares.h2_cfd_sau")
            + "".join(f'<div class="warn big">{html.escape(x)}</div>' for x in warn)
            + "<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in rest) + "</ul>"
            + _html_table(head, rows)
            + _t("report_builder.shares.p_class_sub") + _html_table(dhead, drows, left_cols=2)
            + _grid(cmp)
            + _t("report_builder.shares.p_class_sub_2") + html.escape("; ".join(
                x for x in cmp.variant.config.cost_lines()[1:]
                if not x.startswith(i18n.all_templates("instrument.cost_lines.cantitate"))))
            + "</p><ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in method_lines(cmp)) + "</ul>")


def _grid(cmp: SharesComparison) -> str:
    """Sensibilitatea la spread-ul de piață (aceleași traiectorii): tabelul și variația reală a diferenței."""
    if cmp.grid is None:
        return ""
    head, rows = grid_table(cmp.grid)
    return (_t("report_builder.grid.h3_sensibilitate_la")
            + "".join(f"<li>{html.escape(x)}</li>" for x in grid_lines(cmp.grid)) + "</ul>" + _html_table(head, rows))


def _cards(inp: ReportInputs) -> str:
    K = "report_builder.cards."  # cheile din catalog ale funcției
    sim, risk = inp.simulation, inp.risk
    items = [
        (_t(K + "ultimul_pret"), _px(sim.spot), f"{sim.as_of:%Y-%m-%d}"),
        (_t(K + "volatilitate_anualizata"), _pct(sim.calibration["vol_annual"], 1, False),
         _t(K + "randamente", int=int(sim.calibration['n_returns']))
         + (_t(K + "fereastra_de_risc", annualized_vol=_pct(risk.annualized_vol, 1, False))
            if risk is not None else "")),
        (_t(K + "skew_kurtosis_in"),
         f"{num(sim.calibration['skew'], '+.2f')} / {num(sim.calibration['excess_kurtosis'], '.1f')}",
         _t(K + "calibrare_ani_0", calibration_years=sim.config.calibration_years)),
    ]
    if risk is not None:
        cur = risk.drawdown.current_drawdown
        items += [
            # Fereastra de risc (ex. ultimul an), NU tot istoricul: graficul „Istoric” poate arăta un drawdown mai adânc.
            (_t(K + "max_drawdown_fereastra"), _pct(risk.drawdown.max_drawdown),
             _t(K + "acum_la_varf") if cur >= 0 else _t(K + "acum_fata_de", cur=_pct(cur))),
            (_t(K + "cvar_1_bara", p1=risk.tail.confidence * 100), _pct(risk.tail.cvar, 2),
             _t(K + "tail_mean", n=risk.tail.n_tail_obs) if risk.tail.cvar_reliable
             else _t(K + "tail_few", n=risk.tail.n_tail_obs)),
            (_t(K + "sharpe_fereastra"), num(risk.sharpe, '.2f'),
             f"{risk.start:%Y-%m} → {risk.end:%Y-%m}"),
        ]
    from expectancy import reward_risk

    lv = inp.simulation.levels
    rr = reward_risk(lv.target, lv.stop, sim.spot, lv.entry)
    if rr is not None:
        sub = _t(K + "fata_de_pretul", spot=_px(rr.spot))
        items.append((_t(K + "r_recompensa_risc"), num(rr.from_spot, '.2f'), sub))
    return '<div class="cards">' + "".join(
        f'<div class="card"><div class="k">{html.escape(k)}</div><div class="v">{html.escape(v)}</div>'
        f'<div class="s">{html.escape(s)}</div></div>'
        for k, v, s in items
    ) + '</div>'


def _swatch(name: str) -> str:
    return f'<span class="sw" style="background:{MODEL_COLORS[name]}"></span>'


def _table(sim: SimulationReport) -> str:
    K = "report_builder.table."  # cheile din catalog ale funcției
    cfg = sim.config
    lo, hi = min(cfg.fan_percentiles), max(cfg.fan_percentiles)
    has_t, has_s = sim.levels.target is not None, sim.levels.stop is not None
    head = [_t("common.horizon"), _t("common.model"), f"P{num(lo, 'g')}", _t(K + "mediana"), f"P{num(hi, 'g')}",
            _t(K + "p_pierdere"), f"CVaR {num(cfg.confidence * 100, 'g')}%",
            "MDD P5", f"P(MDD≤-{num(cfg.drawdown_threshold * 100, 'g')}%)"]
    head += [f"P(≥{num(x * 100, 'g')}%)" for x in cfg.gain_thresholds[:1]]
    head += [f"P(≤-{num(x * 100, 'g')}%)" for x in cfg.loss_thresholds[:1]]
    if has_t:
        head.append(_t(K + "p_tinta"))
    if has_s:
        head.append("P(stop)")
    if has_t and has_s:
        head.append(_t(K + "tinta_inainte_de"))
    rows = []
    for label in sim.horizon_labels:
        for k, name in enumerate(m for m in MODEL_ORDER if m in sim.models):
            h = sim.models[name].horizons[label]
            cells = [
                f'<th rowspan="{len(sim.models)}" class="hz">{html.escape(label)}</th>' if k == 0 else "",
                f"<td class='l'>{_swatch(name)}{html.escape(sim.models[name].label)}</td>",
                f"<td>{_pct(h.percentiles[lo])}</td>", f"<td>{_pct(h.median)}</td>", f"<td>{_pct(h.percentiles[hi])}</td>",
                f"<td>{_pct(h.prob_loss, 1, False)}</td>", f"<td>{_pct(h.cvar)}</td>", f"<td>{_pct(h.mdd_p5)}</td>",
                f"<td>{_pct(h.prob_drawdown, 1, False)}</td>",
                f"<td>{_pct(next(iter(h.prob_gain.values())), 1, False)}</td>",
                f"<td>{_pct(next(iter(h.prob_loss_beyond.values())), 1, False)}</td>",
            ]
            if has_t:
                cells.append(f"<td>{_pct(h.prob_hit_target, 1, False)}</td>")
            if has_s:
                cells.append(f"<td>{_pct(h.prob_hit_stop, 1, False)}</td>")
            if has_t and has_s:
                cells.append(f"<td>{_pct(h.prob_target_first, 1, False)}</td>")
            rows.append(f'<tr class="{"first" if k == 0 else ""}">' + "".join(cells) + "</tr>")
    return (
        '<div class="scroll"><table><thead><tr>' + "".join(f"<th>{html.escape(h)}</th>" for h in head)
        + '</tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>'
        + f'<p class="sub">{html.escape(mc_note(cfg.n_paths))}</p>'
    )


def _findings(sim: SimulationReport) -> list[str]:
    """Observații factuale generate din cifre (fără recomandări)."""
    K = "report_builder.findings."  # cheile din catalog ale funcției
    out: list[str] = []
    labels = sim.horizon_labels
    lo, hi = min(sim.config.fan_percentiles), max(sim.config.fan_percentiles)
    for label in (labels[-1], labels[len(labels) // 2]):
        sp_lo, sp_hi = sim.spread(label, lo), sim.spread(label, hi)
        if sp_lo and sp_hi:
            out.append(
                _t(K + "la_scenariul_prost", label=label, lo=lo, pct=_pct(sp_lo[0]),
                   pct2=_pct(sp_lo[1]), hi=hi, pct3=_pct(sp_hi[0]), pct4=_pct(sp_hi[1]))
            )
        if labels[-1] == labels[len(labels) // 2]:
            break
    ref = labels[-1]
    worst = max(sim.models.values(), key=lambda m: m.horizons[ref].prob_loss)
    best = min(sim.models.values(), key=lambda m: m.horizons[ref].prob_loss)
    out.append(
        _t(K + "p_pierdere_la", ref=ref, prob_loss=_pct(best.horizons[ref].prob_loss, 0, False),
           label=best.label, prob_loss2=_pct(worst.horizons[ref].prob_loss, 0, False), label2=worst.label)
        if sim.config.drift_mode == "zero"
        else _t(K + "p_pierdere_la_2", ref=ref,
                prob_loss=_pct(best.horizons[ref].prob_loss, 0, False), label=best.label,
                prob_loss2=_pct(worst.horizons[ref].prob_loss, 0, False), label2=worst.label)
    )
    g = sim.models.get("garch")
    if g is not None:
        cur, lr = g.details["garch_current_vol_period"], g.details["garch_long_run_vol_period"]
        ppy = sim.config.periods_per_year
        out.append(
            _t(K + "garch_volatilitatea_cure", pct=_pct(cur * np.sqrt(ppy), 0, False),
               pct2=_pct(lr * np.sqrt(ppy), 0, False),
               p1=(_t(K + "regim_de_volatilitate") if cur > lr * 1.15 else
                   _t(K + "regim_de_volatilitate_2") if cur < lr * 0.85 else _t(K + "aproape_de_media")),
               details=g.details['garch_persistence'])
        )
    lv = sim.levels
    if lv.target is not None and lv.stop is not None:
        h = {name: m.horizons[ref] for name, m in sim.models.items()}
        vals = [x.prob_target_first for x in h.values()]
        out.append(
            _t(K + "cu_tinta_si", target=_px(lv.target), stop=_px(lv.stop), ref=ref,
               pct=_pct(min(vals), 0, False), pct2=_pct(max(vals), 0, False),
               levels_mode=levels_text.qualifier(sim.config.levels_mode))
        )
    return out


def _costs(inp: ReportInputs) -> str:
    """Secțiunea „Instrument și costuri” (marjă și finanțare doar la CFD)."""
    K = "report_builder.costs."  # cheile din catalog ale funcției
    cfg = inp.instrument
    if cfg is None:
        return ""
    parts = [_t(K + "h2_instrument_si", label=html.escape(cfg.label)),
             "<ul>" + "".join(f"<li>{html.escape(line)}</li>" for line in cfg.cost_lines()) + "</ul>",
             *(f'<p class="sub">{html.escape(line)}</p>' for line in cfg.mechanic_lines(inp.execution is not None))]
    below = below_floor_warning(inp.cost_sources)
    if below:
        parts.append(f'<div class="warn big">{html.escape(below)}</div>')
    parts += [f'<p class="sub">{html.escape(x)}</p>' for x in spread_floor_lines(inp.spread_floor_check)]
    # avertismentele instrumentului sunt în registrul de sus (o singură dată)
    rep = inp.execution
    if rep is not None:
        parts.append("<ul>" + "".join(f"<li>{html.escape(line)}</li>" for line in position_lines(rep)) + "</ul>")
        head, rows = execution_table(rep, inp.simulation.horizon_labels, simulation.MODEL_LABELS)
        parts.append(
            _t(K + "p_class_sub_2",
               capital=dcur.money(rep.plan.capital), cur=dcur.CUR) + (_t(K + "si_finantare") if cfg.is_cfd else "")
            + "; "
            + html.escape(levels_text.net_table_note(inp.simulation.config.levels_mode, inp.simulation))
            + '.</p><div class="scroll"><table><thead><tr>' + "".join(f"<th>{html.escape(h)}</th>" for h in head)
            + '</tr></thead><tbody>'
            + "".join("<tr>" + "".join(f"<td{' class=l' if i == 1 else ''}>{html.escape(c)}</td>"
                                       for i, c in enumerate(r))
                      + "</tr>" for r in rows)
            + '</tbody></table></div>'
        )
    return "".join(parts)


def _cost_sources(inp: ReportInputs) -> str:
    """Secțiunea „Costuri: broker și proveniență” (doar cu un profil de broker)."""
    res = inp.cost_sources
    if res is None:
        return ""
    head, rows = provenance_table(res)
    wraps = ("wrap", "wrap", "wrap", "wrap src", "wrap")  # textele lungi se rup pe rânduri, nu lățesc tabelul
    table = ('<div class="scroll"><table><thead><tr>' + "".join(f'<th class="l">{html.escape(h)}</th>' for h in head)
             + '</tr></thead><tbody>'
             + "".join("<tr>" + "".join(f'<td class="{wraps[i]}">{html.escape(c)}</td>' for i, c in enumerate(r))
                       + "</tr>" for r in rows) + '</tbody></table></div>')
    return (_t("report_builder.cost_sources.h2_costuri_broker")
            + "<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in provenance_lines(res)) + "</ul>"
            + table
            + _t("report_builder.cost_sources.p_class_sub"))


def _sizing(inp: ReportInputs) -> str:
    K = "report_builder.sizing."  # cheile din catalog ale funcției
    s = inp.sizing
    if s is None or inp.capital is None:
        return ""
    cap = _t(K + "limitat_de_plafonul") if s.capped else ""
    example = _t(K + "exemplu_capital_nespecif") if inp.capital_example else ""
    # prețul de intrare și stopul, în moneda dată de utilizator (dimensionarea e în EUR: împărțit la curs)
    entry = s.notional / s.shares / inp.fx_rate if s.shares else None
    stop = entry - s.risk_amount / s.shares / inp.fx_rate if entry is not None else None
    ex = inp.execution
    converted = inp.fx_rate != 1.0  # cu curs: prețurile în moneda instrumentului (etichetate)
    px_unit = f" {ex.plan.price_label}" if converted and ex is not None else ""
    eur = f" {dcur.CUR}"  # sumele, mereu cu moneda (de afișare, misiunea 27)
    at_entry = _t(K + "la_intrarea_ta", entry=_px(entry),
                  px_unit=px_unit) if entry is not None else ""
    note = ""
    if ex is not None and ex.planned_loss_at_stop is not None and entry is not None \
            and abs(entry / ex.plan.spot - 1) > 1e-9:
        note = (_t(K + "cifrele_nete_pragul", spot=_px(ex.plan.spot), px_unit=px_unit,
                   planned_loss_at_stop=_px(dcur.money(ex.planned_loss_at_stop)), cur=dcur.CUR))
    return (
        _t(K + "h2_dimensionarea_pozitie",
           example=example)  # avertismentele dimensionării: în registrul de sus
        # misiunea 35 (C2): fără risc țintă (``risk_fraction`` None) poziția vine din expunerea dată de utilizator
        + _t(K + ("p_capital_risc" if inp.risk_fraction is not None else "p_capital_expunere"),
             capital=_px(dcur.money(inp.capital)), eur=eur,
             p1=_t(K + "cont_exemplu") if inp.capital_example else '', risk_fraction=_pct(inp.risk_fraction, 2, False),
             escape=html.escape(format_quantity(s.shares, inp.instrument) + s.step_note if inp.instrument
                                else s.quantity_text),
             cap=cap, at_entry=at_entry, notional=_px(dcur.money(s.notional)),
             position_fraction=_pct(s.position_fraction, 1, False),
             p2='' if stop is None else ' ' + _px(stop) + px_unit, risk_amount=_px(dcur.money(s.risk_amount)),
             risk_fraction_actual=_pct(s.risk_fraction_actual, 2, False), note=html.escape(note))
    )


CSS = f"""
:root{{color-scheme:light;--ink:{INK};--ink2:{INK2};--muted:{MUTED};--grid:{GRID};--bg:{SURFACE};}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:1040px;margin:0 auto;padding:24px 16px 64px}}
h1{{font-size:24px;margin:0 0 4px}} h2{{font-size:17px;margin:32px 0 8px}}
.sub{{color:var(--muted);font-size:13px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:16px 0}}
.card{{border:1px solid var(--grid);border-radius:8px;padding:10px 12px;background:#fff}}
.k{{font-size:12px;color:var(--muted)}} .v{{font-size:20px;font-weight:600}} .s{{font-size:11px;color:var(--muted)}}
img{{max-width:100%;height:auto;display:block;margin:8px 0}}
.pair{{display:flex;flex-wrap:wrap;gap:8px}} .pair>div{{flex:1 1 380px;min-width:0}}
.scroll{{overflow-x:auto}} table{{border-collapse:collapse;font-size:12.5px;min-width:100%;background:#fff}}
th,td{{padding:5px 6px;text-align:right;border-bottom:1px solid var(--grid);white-space:nowrap}}
.scroll table:not(.kv) tbody td:first-child,.scroll table:not(.kv) thead th:first-child{{position:sticky;left:0;
background:#fff;box-shadow:1px 0 0 var(--grid)}} .scroll table:not(.kv) thead th:first-child{{z-index:2}}
thead th{{color:var(--ink2);font-weight:600;position:sticky;top:0;background:#fff;white-space:normal;vertical-align:bottom}}
td.l,th.hz,thead th:nth-child(-n+2){{text-align:left}} th.hz{{vertical-align:top;font-size:14px}}
thead th.r{{text-align:right}} thead th.l{{text-align:left}}
td.wrap{{white-space:normal;text-align:left;vertical-align:top}} td.wrap.src{{min-width:220px;color:var(--muted)}}
tr.first td,tr.first th{{border-top:2px solid var(--grid)}}
table.kv{{table-layout:fixed;width:100%;min-width:0}} table.kv col.k{{width:24%}} table.kv col.t{{width:6.5em}}
table.kv th,table.kv td{{white-space:normal;text-align:left;vertical-align:top;overflow-wrap:anywhere}}
table.kv tbody th{{font-weight:400;color:var(--ink2)}} table.kv td.kind{{color:var(--muted)}}
table.kv details.more summary{{cursor:pointer;color:var(--muted);font-size:12px}}
@media (max-width:560px){{table.kv col.k{{width:34%}} table.kv col.t{{width:5.5em}}}}
.sw{{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}}
ul{{padding-left:20px}} li{{margin:4px 0}}
.warn{{border-left:3px solid #b7791f;background:#fff8e6;padding:8px 12px;margin:8px 0;font-size:13px}}
.warn.big{{font-size:14px;border-left-width:5px}}
.warn.stop{{border-left-color:#c53030;background:#fdecec;font-size:15px}}
.banner{{border-left:3px solid #2b6cb0;background:#eef4fb;padding:6px 12px;margin:8px 0;font-size:13px}}
.tailnote{{border-left:3px solid #6b7280;background:#f4f4f2;padding:8px 12px;margin:8px 0;font-size:13px}}
.tailref a{{color:var(--muted)}}
.disc{{margin-top:32px;font-size:12px;color:var(--muted);border-top:1px solid var(--grid);padding-top:12px}}
.demo{{border:2px dashed #6b7280;background:#f3f4f6;padding:10px 14px;margin:0 0 14px;font-size:15px;font-weight:600}}
.keyfigs{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin:16px 0}}
.kf{{border:1px solid var(--grid);border-radius:8px;padding:10px 12px;background:#fff}}
.kf .v{{font-size:19px;font-weight:600;color:var(--ink)}}
details.sec{{border-top:1px solid var(--grid);padding:2px 0}}
details.sec>summary{{cursor:pointer;list-style:revert}} details.sec>summary>h2{{display:inline;font-size:17px;margin:0}}
details.sec[open]>summary{{margin-bottom:8px}}
.dtools{{margin:28px 0 8px;font-size:13px;color:var(--muted)}}
.dtools button{{font:inherit;font-size:12px;margin-left:6px;cursor:pointer}}
@media print{{.dtools{{display:none}}}}
.plain{{border:1px solid var(--grid);border-radius:8px;padding:12px 16px;margin:16px 0;background:#fff}}
.plain h2{{margin:0 0 6px}} .plain p{{margin:6px 0;font-size:15.5px}}
.gloss{{margin-top:8px;font-size:13px}} .gloss summary{{cursor:pointer;color:var(--ink2)}}
.gloss dt{{font-weight:600;margin-top:6px}} .gloss dd{{margin:0;color:var(--ink2)}}
.viewbar{{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:10px;font-size:13px;color:var(--muted)}}
.viewbar button{{font:inherit;cursor:pointer;padding:3px 12px;border:1px solid var(--grid);border-radius:6px;
background:#fff;color:var(--ink)}}
.viewbar button[aria-pressed=true]{{border-color:var(--ink2);font-weight:600}}
body.simple .detail-only{{display:none}}
body:not(.simple) .simple-only{{display:none}}
.simple-only{{margin:12px 0 4px}} .simple-only figcaption{{font-size:13px;color:var(--ink2)}}
@media print{{body.simple .detail-only{{display:block}} .viewbar{{display:none}} .simple-only{{display:none}}}}
"""


def build_report_html(inp: ReportInputs) -> str:
    """Construiește raportul HTML complet (șir de caractere)."""
    K = "report_builder.build_report_html."  # cheile din catalog ale funcției
    sim = inp.simulation
    stamp = i18n.datetime(inp.generated_at or datetime.now())
    cfg = sim.config
    models_txt = ", ".join(m.label for m in sim.models.values())
    parts = [
        _t(K + "h1_simulari_pe", symbol=html.escape(inp.symbol)),
        _t(K + "div_class_sub", as_of=sim.as_of, stamp=stamp, n_paths=cfg.n_paths,
           drift_mode=cfg.drift_mode, escape=html.escape(drift_tag(cfg.drift_mode)),
           calibration_years=cfg.calibration_years, seed=cfg.seed,
           escape2=html.escape(simulation.LEVELS_MODE_LABELS.get(cfg.levels_mode, cfg.levels_mode))),
    ]
    if inp.data_note:
        parts.insert(0, f'<div class="demo">{html.escape(inp.data_note)}</div>')
    if inp.display_status:  # misiunea 27: moneda sumelor, sus, înaintea oricărei sume
        parts.append(f'<div class="banner currency">{html.escape(inp.display_status)}</div>')
    for line in inp.cost_banner:
        parts.append(f'<div class="banner">{html.escape(line)}</div>')
    # Sus: „Pe scurt” (cu comutatorul), apoi cifrele-cheie și „Ce trebuie să fie adevărat” (doar în „Detaliat”),
    # avertismentele numerotate (mereu). Restul = detalii, fiecare secțiune pliabilă (_collapsible), doar în „Detaliat”.
    parts.append(_plain(inp))
    parts.append(_simple_figure(inp))  # misiunea 27: un grafic și în „Simplu” (ascuns în „Detaliat”)
    plain_end = len(parts)
    small = tail_note.assess_analysis(inp, inp.focus)

    def with_ref(part: str, section: str) -> str:  # trimiterea scurtă doar la secțiunile afișate
        return part + _tail_ref(section, small) if part else part

    parts.append(_key_figures(inp))
    parts.append(_tail_note(small))  # nota despre probabilitățile mici: o dată, lângă cifrele-cheie („Detaliat”)
    parts.append(_must_be_true(inp))
    parts.append(_alerts_block(report_alerts(inp)))
    top = len(parts)
    parts.append(_run_header(inp))
    parts.append(_t(K + "h2_piata_si") + _cards(inp))
    if inp.notes and inp.notes.strip():
        parts.append(_t(K + "h2_notitele_tale", escape=html.escape(inp.notes.strip())))
    findings = _findings(sim) + vol_sensitivity_lines(inp.vol_sensitivity)
    parts.append(_t(K + "h2_ce_spun", escape=html.escape(drift_tag(cfg.drift_mode)))
                 + "".join(f"<li>{html.escape(t)}</li>" for t in findings) + "</ul>")
    parts.append(with_ref(_basis(inp), "basis"))
    parts.append(_sizing(inp))
    parts.append(with_ref(_costs(inp), "costs"))
    parts.append(_cost_sources(inp))
    parts.append(_expectancy(inp))
    if inp.fx_lines:
        parts.append(_t(K + "h2_risc_valutar")
                     + "".join(f"<li>{html.escape(x)}</li>" for x in inp.fx_lines) + "</ul>")
    parts.append(_shares(inp))
    parts.append(_breakeven(inp))
    parts.append(with_ref(_levels_grid(inp), "levels_grid"))
    parts.append(with_ref(_bootstrap_check(inp), "bootstrap"))
    parts.append(with_ref(_levels_modes(inp), "levels_modes"))
    parts.append(with_ref(_levels(inp), "levels"))
    history_bars = int(round(HISTORY_YEARS * cfg.periods_per_year))
    parts.append(
        _t(K + "h2_istoric_ultimii", history_years=HISTORY_YEARS)
        + _img(chart_history(inp.close, history_bars), _t(K + "istoric_pret_si"))
    )
    parts.append(_t(K + "h2_banda_de") + _img(chart_fans(sim), _t(K + "banda_de_scenarii")))
    parts.append(with_ref(_t(K + "h2_probabilitati_in")
                          + _img(chart_probabilities(sim), _t(K + "probabilitati_pe_orizont")), "charts"))
    parts.append(_t(K + "h2_distributia_randament") + _img(chart_distributions(sim), _t(K + "distributii_per_orizont")))
    parts.append(with_ref(_t(K + "h2_tabel_complet") + _table(sim), "table"))
    parts.append(_sensitivity(inp))
    parts.append(with_ref(_replay(inp), "replay"))
    parts.append(
        _t(K + "h2_metodologie_si", models_txt=html.escape(models_txt),
           block_length=cfg.block_length, escape=html.escape(levels_text.methodology(cfg.levels_mode, inp.execution)))
        + "".join(f"<li>{html.escape(x)}</li>" for x in scope_lines(
            inp.instrument, inp.currency.label if inp.currency is not None else "EUR",
            fx_reference(report_alerts(inp)) or inp.fx_line, inp.execution is not None))
        + _t(K + "li_niciun_model")
    )
    details = [_collapsible(p) for p in parts[top:] if p]
    body = "\n".join([p for p in parts[:plain_end] if p]
                     + ['<div class="detail-only">'] + [p for p in parts[plain_end:top - 1] if p] + ["</div>"]
                     + [parts[top - 1]]  # avertismentele: în ambele moduri
                     + ['<div class="detail-only">', _t("report_builder.details_toolbar")] + details + ["</div>"]
                     + [_t(K + "div_class_disc")])
    view = inp.view if inp.plain is not None else "detailed"
    return (
        _t(K + "doctype_html_html", symbol=html.escape(inp.symbol), css=CSS,
           not_advice_html=disclaimer.NOT_ADVICE_HTML, body=body,
           details_js=DETAILS_JS + VIEW_JS + f"qrView('{view}');")
    )


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    # DETAILS_TOOLBAR: Butoanele care deschid / închid toate secțiunile pliabile (și tipărirea le deschide pe toate)
    "DETAILS_TOOLBAR": "report_builder.details_toolbar",
})
