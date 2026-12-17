"""drift_compare.py — compararea derivelor (zero / rata fără risc / istorică) pe backtestul walk-forward.

Pornește de la predicțiile din jurnal (``source=backtest``) evaluate de :func:`journal.evaluate` — aceeași logică de
evaluare, fără duplicare — și le grupează pe derivă × categorie × model × orizont:

* acoperirea P5–P95 (ideal 90%) și P25–P75 (ideal 50%), PIT mediu (ideal 0,50), ieșirile peste P95 / sub P5;
* calibrarea P(pierdere): media prezisă vs frecvența realizată;
* eroarea mediană a medianei prezise: mediana lui (randament realizat − P50 simulat); pozitiv = realizatul a fost
  peste mediana simulată (simulare pesimistă pe direcție), negativ = sub ea.

Comparația folosește DOAR punctele (simbol, dată, model, orizont) prezente la toate derivele: aceleași date și
aceleași semințe, deci diferențele vin numai din derivă. Ferestrele aceluiași simbol se suprapun (o analiză pe lună cu
orizont de un an), așa că raportul dă și un **n efectiv** aproximativ (puncte non-suprapuse, vezi :func:`effective_n`)
și nu calculează intervale de încredere. Raportul descrie; nu alege o derivă și nu schimbă valorile implicite.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Callable, Iterable, Sequence

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from backtest_universe import CATEGORIES, UNCATEGORIZED, category_of
from data_manager import DataManager, DataManagerError
from journal import (
    BACKTEST_SOURCE, COVERAGE_HIGH, COVERAGE_LOW, MIN_N, PIT_BIAS, AnalysisFilter, EvaluatedPrediction,
    SkippedEvaluation, db_label, drifts_in, evaluate)
from report_builder import CSS, GRID, INK, MUTED, _img, _pct, _png, _style
from risk_engine import RiskEngineError, extract_close
from simulation import MODEL_ORDER, MODEL_VERSION
import simulation
import disclaimer
import i18n
from i18n import lazy_texts, num, t
import backtest_universe
import journal

#: Valoarea „toate” pentru categorie sau model (agregat).
ALL = "toate"
DRIFT_COLORS: dict[str, str] = {"zero": "#2a78d6", "risk_free": "#8e6bbf", "historical": "#eb6834"}
#: Sub atâtea puncte non-suprapuse o celulă e „insuficientă”, oricât de multe evaluări ar avea.
MIN_EFFECTIVE_N = 10
#: Diferențele de la care spunem că derivele „diferă clar” într-o celulă.
CLEAR_COVERAGE_GAP = 0.05
CLEAR_PIT_GAP = 0.05


def effective_n(points: Iterable[tuple[str, pd.Timestamp, pd.Timestamp]]) -> int:
    """Numărul aproximativ de observații independente în timp: ``(simbol, început, sfârșit)`` → puncte non-suprapuse.

    Pe fiecare simbol, în ordinea datelor, un punct se numără doar dacă începe la sau după sfârșitul ferestrei
    ultimului punct numărat (selecție lacomă = numărul maxim de ferestre disjuncte). Totalul e suma pe simboluri.
    """
    by_symbol: dict[str, set[tuple[pd.Timestamp, pd.Timestamp]]] = defaultdict(set)
    for symbol, start, end in points:
        by_symbol[symbol.upper()].add((pd.Timestamp(start), pd.Timestamp(end)))
    total = 0
    for windows in by_symbol.values():
        last_end: pd.Timestamp | None = None
        for start, end in sorted(windows, key=lambda w: (w[1], w[0])):  # după sfârșit: optim pentru intervale
            if last_end is None or start >= last_end:
                total += 1
                last_end = end
    return total


@dataclass(frozen=True)
class DriftCell:
    """Agregatul unei celule derivă × categorie (sau simbol) × model × orizont.

    ``model`` / ``category`` pot fi :data:`ALL`; ``symbol`` e setat doar pe rândurile „pe simbol”.
    ``insufficient`` = mai puțin de ``min_n`` puncte (simbol, dată) distincte sau de ``min_eff`` puncte non-suprapuse.
    """

    drift: str
    category: str
    model: str
    horizon: str
    years: float
    n: int
    n_points: int
    n_eff: int
    coverage_90: float
    coverage_50: float
    mean_pit: float
    above_95: float
    below_5: float
    loss_predicted: float
    loss_realized: float
    median_error: float
    insufficient: bool
    symbol: str | None = None


def make_cell(
    es: Sequence[EvaluatedPrediction], drift: str, category: str, model: str, horizon: str,
    min_n: int, min_eff: int, symbol: str | None = None,
) -> DriftCell:
    points = {(e.symbol.upper(), e.as_of, e.end_date) for e in es}
    n_points = len({(s, a) for s, a, _ in points})
    n_eff = effective_n(points)
    return DriftCell(
        drift=drift, category=category, model=model, horizon=horizon, years=es[0].years, n=len(es),
        n_points=n_points, n_eff=n_eff,
        coverage_90=float(np.mean([e.in_90 for e in es])), coverage_50=float(np.mean([e.in_50 for e in es])),
        mean_pit=float(np.mean([e.pit for e in es])), above_95=float(np.mean([e.above_95 for e in es])),
        below_5=float(np.mean([e.below_5 for e in es])),
        loss_predicted=float(np.mean([e.prob_loss for e in es])),
        loss_realized=float(np.mean([e.realized_return < 0 for e in es])),
        median_error=float(np.median([e.realized_return - e.predicted_median for e in es])),
        insufficient=n_points < min_n or n_eff < min_eff, symbol=symbol,
    )


def common_points(evaluated: Sequence[EvaluatedPrediction]) -> tuple[list[EvaluatedPrediction], int]:
    """Păstrează doar (simbol, dată, model, orizont) evaluate la TOATE derivele prezente; întoarce și câte au căzut."""
    drifts = drifts_in(evaluated)
    if len(drifts) < 2:
        return list(evaluated), 0
    keys: dict[str, set[tuple[str, pd.Timestamp, str, str]]] = defaultdict(set)
    for e in evaluated:
        keys[e.drift_mode].add((e.symbol.upper(), e.as_of, e.model, e.horizon))
    common = set.intersection(*(keys[d] for d in drifts))
    kept = [e for e in evaluated if (e.symbol.upper(), e.as_of, e.model, e.horizon) in common]
    return kept, len(evaluated) - len(kept)


def _horizons(evaluated: Sequence[EvaluatedPrediction]) -> list[str]:
    years: dict[str, float] = {}
    for e in evaluated:
        years.setdefault(e.horizon, e.years)
    return sorted(years, key=years.__getitem__)


def build_cells(
    evaluated: Sequence[EvaluatedPrediction], categorize: Callable[[str], str], min_n: int, min_eff: int
) -> tuple[list[DriftCell], list[DriftCell]]:
    """Celulele (derivă × categorie/„toate” × model/„toate” × orizont) și cele pe simbol (toate modelele)."""
    groups: dict[tuple[str, str, str, str], list[EvaluatedPrediction]] = defaultdict(list)
    by_symbol: dict[tuple[str, str, str], list[EvaluatedPrediction]] = defaultdict(list)
    for e in evaluated:
        cat = categorize(e.symbol)
        for c in (cat, ALL):
            for m in (e.model, ALL):
                groups[(e.drift_mode, c, m, e.horizon)].append(e)
        by_symbol[(e.drift_mode, e.symbol.upper(), e.horizon)].append(e)
    cells = [make_cell(es, d, c, m, h, min_n, min_eff) for (d, c, m, h), es in groups.items()]
    symbols = [make_cell(es, d, categorize(s), ALL, h, min_n, min_eff, symbol=s) for (d, s, h), es in by_symbol.items()]
    return cells, symbols


@dataclass
class DriftComparison:
    """Rezultatul comparației pe derive (vezi :func:`compare_drifts`)."""

    db: str
    n_analyses: int
    evaluated: list[EvaluatedPrediction]
    cells: list[DriftCell]
    symbol_cells: list[DriftCell]
    drifts: list[str]
    horizons: list[str]
    categories: list[str]
    risk_free_rates: list[float]
    dropped_uncommon: int
    pending: int
    skipped: list[SkippedEvaluation]
    symbol_returns: dict[str, tuple[pd.Timestamp, pd.Timestamp, float]]
    min_n: int = MIN_N
    min_eff: int = MIN_EFFECTIVE_N
    generated_at: datetime = field(default_factory=datetime.now)

    def cell(self, drift: str, category: str = ALL, model: str = ALL, horizon: str | None = None) -> DriftCell | None:
        h = horizon or (self.horizons[0] if self.horizons else None)
        for c in self.cells:
            if (c.drift, c.category, c.model, c.horizon) == (drift, category, model, h):
                return c
        return None

    @property
    def symbols(self) -> list[str]:
        return sorted({c.symbol for c in self.symbol_cells if c.symbol},
                      key=lambda s: (_category_order(category_of(s)), s))


def _category_order(key: str) -> int:
    keys = list(CATEGORIES) + [UNCATEGORIZED]
    return keys.index(key) if key in keys else len(keys)


def compare_drifts(
    db: Path | str,
    manager_for: Callable[[str], DataManager],
    *,
    filt: AnalysisFilter | None = None,
    symbols: Sequence[str] | None = None,
    calibration_years: float | None = None,
    min_n: int = MIN_N,
    min_eff: int = MIN_EFFECTIVE_N,
    categorize: Callable[[str], str] = category_of,
) -> DriftComparison:
    """Evaluează analizele din jurnal (toate derivele) și le compară pe aceleași puncte.

    ``filt`` alege analizele (implicit sursa ``backtest``); ``symbols`` / ``calibration_years`` îl restrâng. Deriva
    nu se filtrează niciodată: toate derivele găsite intră în comparație.

    Raises:
        JournalError: jurnalul nu poate fi citit.
    """
    filt = replace(filt or AnalysisFilter(sources=(BACKTEST_SOURCE,)), drift_mode=None)
    if symbols:
        filt = replace(filt, symbols=tuple(symbols))
    if calibration_years is not None:
        filt = replace(filt, calibration_years=calibration_years)
    rep = evaluate(db, manager_for, min_n=min_n, filt=filt,
                   source_label=t("drift_compare.compare_drifts.backtest_walk_forward"))
    kept, dropped = common_points(rep.evaluated)
    cells, symbol_cells = build_cells(kept, categorize, min_n, min_eff)
    present = {categorize(e.symbol) for e in kept}
    categories = sorted(present, key=_category_order)
    rates = sorted({e.risk_free_rate for e in kept if e.drift_mode == "risk_free" and e.risk_free_rate is not None})
    return DriftComparison(
        db=str(db), n_analyses=rep.n_analyses, evaluated=kept, cells=cells, symbol_cells=symbol_cells,
        drifts=drifts_in(kept), horizons=_horizons(kept), categories=categories, risk_free_rates=rates,
        dropped_uncommon=dropped, pending=len(rep.pending), skipped=rep.skipped,
        symbol_returns=_symbol_returns(kept, manager_for), min_n=min_n, min_eff=min_eff,
    )


def _symbol_returns(evaluated: Sequence[EvaluatedPrediction], manager_for: Callable[[str], DataManager]
                    ) -> dict[str, tuple[pd.Timestamp, pd.Timestamp, float]]:
    """Variația prețului ajustat al fiecărui simbol de la prima dată de analiză la ultima bară evaluată."""
    span: dict[str, tuple[pd.Timestamp, pd.Timestamp]] = {}
    for e in evaluated:
        s = e.symbol.upper()
        a, b = span.get(s, (e.as_of, e.end_date))
        span[s] = (min(a, e.as_of), max(b, e.end_date))
    out: dict[str, tuple[pd.Timestamp, pd.Timestamp, float]] = {}
    names = {e.symbol.upper(): e.symbol for e in evaluated}
    for s, (a, b) in span.items():
        try:
            close = extract_close(manager_for("1d").load(names[s]).frame)
        except (DataManagerError, RiskEngineError, ValueError):
            continue
        if isinstance(close.index, pd.DatetimeIndex) and close.index.tz is not None:
            close = close.tz_localize(None)
        window = close.loc[a:b]
        if window.size >= 2:
            out[s] = (a, b, float(window.iloc[-1] / window.iloc[0] - 1))
    return out


# --------------------------------------------------------------------------- #
# Constatări
# --------------------------------------------------------------------------- #
def drift_label(d: str) -> str:
    return drift_labels().get(d, d)


def _cap(text: str) -> str:
    """Prima literă mare, restul neschimbat („ETF-uri” rămâne „ETF-uri”, nu „Etf-uri”)."""
    return text[:1].upper() + text[1:]


def category_heading(cat: str) -> str:
    """Eticheta unei categorii la începutul constatărilor și în titlurile secțiunilor („Toate simbolurile”, „ETF-uri”)."""
    return t("drift_compare.category_heading.toate_simbolurile") if cat == ALL else _cap(backtest_universe.CATEGORY_LABELS.get(cat, cat))


def _direction(pit: float) -> str:
    """``"pessimistic"`` / ``"optimistic"`` / ``"neutral"`` (identificatori; textul: ``drift_compare.direction.*``)."""
    if pit > 0.5 + PIT_BIAS:
        return "pessimistic"
    if pit < 0.5 - PIT_BIAS:
        return "optimistic"
    return "neutral"


def findings(comp: DriftComparison) -> list[str]:
    """Constatări factuale: pe categorie și orizont, ce derivă are acoperirea cea mai apropiată de 90% și unde
    diferă clar; apoi, pe derivă, unde a fost prea pesimistă / fără deplasare / prea optimistă (PIT mediu)."""
    K = "drift_compare.findings."  # cheile din catalog ale funcției
    out: list[str] = []
    if len(comp.drifts) < 2:
        out.append(t(K + "jurnalul_contine_o"))
    where: dict[str, dict[str, list[str]]] = {d: defaultdict(list) for d in comp.drifts}
    for cat in [ALL, *comp.categories]:
        label = category_heading(cat)
        for h in comp.horizons:
            cells = [c for d in comp.drifts if (c := comp.cell(d, cat, ALL, h)) is not None]
            ok = [c for c in cells if not c.insufficient]
            if not ok:
                if cells:
                    out.append(t(K + "date_insuficiente_n", label=label, h=h,
                                 max=max(c.n_eff for c in cells)))
                continue
            for c in ok:
                where[c.drift][_direction(c.mean_pit)].append(f"{backtest_universe.CATEGORY_LABELS.get(cat, cat) if cat != ALL else 'toate'}"
                                                              f" {h}")
            if len(ok) < 2:
                continue
            best = min(ok, key=lambda c: abs(c.coverage_90 - 0.90))
            values = ", ".join(f"{drift_label(c.drift)} {_pct(c.coverage_90, 1, False)} (PIT {num(c.mean_pit, '.2f')})"
                               for c in ok)
            gap_cov = max(c.coverage_90 for c in ok) - min(c.coverage_90 for c in ok)
            gap_pit = max(c.mean_pit for c in ok) - min(c.mean_pit for c in ok)
            cov_txt, pit_txt = t(K + "pana_la_pp", p1=gap_cov * 100), t(K + "pana_la",
                                                                    gap_pit=gap_pit)
            if gap_cov >= CLEAR_COVERAGE_GAP and gap_pit >= CLEAR_PIT_GAP:
                tail = t(K + "derivele_difera_clar", cov_txt=cov_txt, pit_txt=pit_txt)
            elif gap_pit >= CLEAR_PIT_GAP:
                tail = (t(K + "derivele_difera_clar_2", pit_txt=pit_txt, cov_txt=cov_txt))
            elif gap_cov >= CLEAR_COVERAGE_GAP:
                tail = t(K + "derivele_difera_clar_3", cov_txt=cov_txt, pit_txt=pit_txt)
            else:
                tail = t(K + "diferentele_sunt_mici", cov_txt=cov_txt, pit_txt=pit_txt)
            out.append(t(K + "n_ef_acoperirea", label=label, h=h, n_eff=best.n_eff,
                         drift=drift_label(best.drift), values=values, tail=tail))
    for d in comp.drifts:
        parts = []
        for key, text in (("pessimistic", t("drift_compare.direction.pessimistic")),
                          ("neutral", t("drift_compare.direction.neutral")),
                          ("optimistic", t("drift_compare.direction.optimistic"))):
            if where[d].get(key):
                parts.append(f"{text}: {', '.join(where[d][key])}")
        if parts:
            out.append(t(K + "deriva", d=drift_label(d)) + "; ".join(parts) + ".")
    out += _symbol_findings(comp) + _year_findings(comp)
    return out


def _symbol_findings(comp: DriftComparison) -> list[str]:
    """Pe simbol, la orizontul cel mai lung: unde a fost fiecare derivă prea optimistă / prea pesimistă (mediile pe
    categorie pot ascunde simboluri la care o derivă greșește mult în ambele sensuri)."""
    K = "drift_compare.symbol_findings."  # cheile din catalog ale funcției
    if not comp.horizons:
        return []
    h = comp.horizons[-1]
    out = []
    for d in comp.drifts:
        cells = sorted((c for c in comp.symbol_cells if c.drift == d and c.horizon == h and not c.insufficient),
                       key=lambda c: c.mean_pit)
        if not cells:
            continue
        opt = [f"{c.symbol} {num(c.mean_pit, '.2f')}" for c in cells if _direction(c.mean_pit) == "optimistic"]
        pes = [f"{c.symbol} {num(c.mean_pit, '.2f')}" for c in reversed(cells) if _direction(c.mean_pit) == "pessimistic"]
        out.append(t(K + "pe_simbol_deriva", d=drift_label(d), h=h, cells=len(cells),
                     p1=0.5 - PIT_BIAS, opt=len(opt)) + (f" — {', '.join(opt)}" if opt else "")
                   + t(K + "prea_pesimista_pit", p1=0.5 + PIT_BIAS, pes=len(pes))
                   + (f" — {', '.join(pes)}" if pes else "") + ".")
    return out


def _year_findings(comp: DriftComparison) -> list[str]:
    """Cât de mult variază PIT-ul mediu de la an la an (anii cu cel puțin ``min_n`` puncte), la orizontul cel mai lung:
    o derivă bună „în medie” poate fi rezultatul unor ani foarte optimiști compensați de ani foarte pesimiști."""
    K = "drift_compare.year_findings."  # cheile din catalog ale funcției
    if not comp.horizons or not comp.evaluated:
        return []
    h = comp.horizons[-1]
    df = pd.DataFrame([(e.drift_mode, e.as_of.year, e.pit, e.symbol.upper(), e.as_of) for e in comp.evaluated
                       if e.horizon == h], columns=["drift", "year", "pit", "symbol", "as_of"])
    parts = []
    for d in comp.drifts:
        sub = df[df.drift == d]
        points = sub.groupby("year").apply(lambda x: len(set(zip(x.symbol, x.as_of))), include_groups=False)
        pits = sub.groupby("year")["pit"].mean()[points >= comp.min_n]
        if len(pits) >= 2:
            parts.append(t(K + "intre_si", d=drift_label(d), min=pits.min(),
                           idxmin=pits.idxmin(), max=pits.max(), idxmax=pits.idxmax()))
    if not parts:
        return []
    return [t(K + "pe_ani_la", h=h) + "; ".join(parts) + t(K + "anii_nu_sunt")]


# --------------------------------------------------------------------------- #
# Grafice
# --------------------------------------------------------------------------- #
def _coverage_floor(values: Iterable[float]) -> float:
    """Limita de jos a axei acoperirii: sub cea mai mică valoare, rotunjită la 10, între 0 și 80."""
    vals = [v for v in values if np.isfinite(v)]
    return float(min(80.0, max(0.0, math.floor((min(vals) - 3) / 10) * 10))) if vals else 0.0


def chart_coverage_by_category(comp: DriftComparison) -> str | None:
    """Acoperirea P5–P95 pe categorie, câte un punct per derivă, un panou per orizont (celulele insuficiente lipsesc).

    Puncte, nu bare: axa e restrânsă la zona datelor ca diferențele de câteva puncte să se vadă, iar o bară cu axa
    tăiată ar exagera vizual diferențele.
    """
    K = "drift_compare.chart_coverage_by."  # cheile din catalog ale funcției
    if not comp.cells:
        return None
    cats = [ALL, *comp.categories]
    fig, axes = plt.subplots(1, len(comp.horizons), figsize=(4.4 * len(comp.horizons), 3.4), sharey=True,
                             squeeze=False)
    width = 0.6 / max(1, len(comp.drifts))
    floor = _coverage_floor(c.coverage_90 * 100 for c in comp.cells if c.model == ALL and not c.insufficient)
    for ax, h in zip(axes[0], comp.horizons):
        ax.axhspan(COVERAGE_LOW * 100, COVERAGE_HIGH * 100, color=GRID, alpha=0.7, linewidth=0)
        ax.axhline(90, color=MUTED, linewidth=0.8, linestyle=":")
        for j, d in enumerate(comp.drifts):
            xs, ys = [], []
            for i, cat in enumerate(cats):
                c = comp.cell(d, cat, ALL, h)
                if c is not None and not c.insufficient:
                    xs.append(i + (j - (len(comp.drifts) - 1) / 2) * width)
                    ys.append(c.coverage_90 * 100)
            ax.plot(xs, ys, "o", color=DRIFT_COLORS.get(d, MUTED), markersize=6, label=drift_label(d))
        for i in range(1, len(cats)):
            ax.axvline(i - 0.5, color=GRID, linewidth=0.8)
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels(["toate" if c == ALL else backtest_universe.CATEGORY_LABELS.get(c, c) for c in cats], rotation=25,
                           ha="right", fontsize=7.5)
        ax.set_ylim(floor, 101)
        ax.set_xlim(-0.5, len(cats) - 0.5)
        ax.set_title(t(K + "acoperire_p5_p95", h=h), loc="left", fontsize=9, color=INK)
        _style(ax)
    axes[0][0].set_ylabel(t(K + "realizat_in_p5"), fontsize=8, color=MUTED)
    handles, labels = axes[0][0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.0), fontsize=8, frameon=False,
                   ncol=len(labels))
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    return _png(fig)


def chart_coverage_by_year(comp: DriftComparison) -> str | None:
    """Acoperirea P5–P95 pe anul calendaristic al analizei (toate simbolurile și modelele), o linie per derivă.

    Anii cu mai puțin de ``min_n`` puncte (simbol, dată) au marcaj gol: prea puține date ca să conteze.
    """
    K = "drift_compare.chart_coverage_by."  # cheile din catalog ale funcției
    if not comp.evaluated:
        return None
    df = pd.DataFrame([(e.as_of.year, e.drift_mode, e.horizon, e.in_90, e.symbol.upper(), e.as_of)
                       for e in comp.evaluated], columns=["year", "drift", "horizon", "in90", "symbol", "as_of"])
    fig, axes = plt.subplots(1, len(comp.horizons), figsize=(4.4 * len(comp.horizons), 3.2), sharey=True,
                             squeeze=False)
    floor = _coverage_floor(df.groupby(["drift", "horizon", "year"])["in90"].mean() * 100)
    for ax, h in zip(axes[0], comp.horizons):
        ax.axhspan(COVERAGE_LOW * 100, COVERAGE_HIGH * 100, color=GRID, alpha=0.7, linewidth=0)
        ax.axhline(90, color=MUTED, linewidth=0.8, linestyle=":")
        sub = df[df.horizon == h]
        for d in comp.drifts:
            g = sub[sub.drift == d].groupby("year")
            cov = g["in90"].mean() * 100
            pts = g.apply(lambda x: len(set(zip(x.symbol, x.as_of))), include_groups=False)
            if cov.empty:
                continue
            color = DRIFT_COLORS.get(d, MUTED)
            ax.plot(cov.index, cov.to_numpy(), color=color, linewidth=1.5, label=drift_label(d))
            full = (pts.reindex(cov.index) >= comp.min_n).to_numpy()
            years, values = cov.index.to_numpy(), cov.to_numpy()
            ax.plot(years[full], values[full], "o", color=color, markersize=3.5)
            ax.plot(years[~full], values[~full], "o", markerfacecolor="white", markeredgecolor=color, markersize=3.5)
        ax.set_title(t(K + "acoperire_p5_p95_2", h=h), loc="left", fontsize=9, color=INK)
        ax.set_ylim(floor, 101)
        ax.set_xlabel(t(K + "anul_analizei"), fontsize=8, color=MUTED)
        _style(ax)
    axes[0][0].set_ylabel(t(K + "realizat_in_p5"), fontsize=8, color=MUTED)
    handles, labels = axes[0][0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.0), fontsize=8, frameon=False,
                   ncol=len(labels))
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    return _png(fig)


def chart_pit_by_drift(comp: DriftComparison) -> str | None:
    """Histogramele PIT (10 coșuri, 1 = uniform) pe derivă (rânduri) și orizont (coloane), toate modelele."""
    if not comp.evaluated:
        return None
    rows, cols = comp.drifts, comp.horizons
    fig, axes = plt.subplots(len(rows), len(cols), figsize=(3.5 * len(cols), 2.2 * len(rows)), sharex=True,
                             sharey=True, squeeze=False)
    bins = np.linspace(0, 1, 11)
    top = 1.0
    for i, d in enumerate(rows):
        for j, h in enumerate(cols):
            ax = axes[i][j]
            vals = np.array([e.pit for e in comp.evaluated if e.drift_mode == d and e.horizon == h])
            if vals.size:
                dens = np.histogram(vals, bins=bins)[0] / vals.size * 10
                top = max(top, float(dens.max()))
                ax.bar(bins[:-1], dens, width=0.1, align="edge", color=DRIFT_COLORS.get(d, MUTED), alpha=0.85,
                       linewidth=0)
                ax.axvline(float(vals.mean()), color=INK, linewidth=0.9)
            ax.axhline(1.0, color=INK, linewidth=0.8, linestyle="--")
            mean = t("drift_compare.chart_pit_by_drift.pit_mediu", mean=vals.mean()) if vals.size else ""
            ax.set_title(f"{drift_label(d)} · {h} (n={vals.size}{mean})", loc="left", fontsize=8, color=INK)
            _style(ax)
    for ax in axes.ravel():
        ax.set_ylim(0, top * 1.1)
    for ax in axes[-1]:
        ax.set_xlabel("PIT", fontsize=8, color=MUTED)
    fig.tight_layout()
    return _png(fig)


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #
def _ins(c: DriftCell) -> str:
    return t("drift_compare.ins.span_class_ins", n_eff=c.n_eff)


def _err(x: float) -> str:
    return _pct(x, 1, True)


def summary_lines(comp: DriftComparison) -> list[str]:
    K = "drift_compare.summary_lines."  # cheile din catalog ale funcției
    lines = [t(K + "jurnal_analize_de", db=db_label(comp.db), n_analyses=comp.n_analyses,
               p1=', '.join(drift_label(d) for d in comp.drifts) or '—')]
    if "risk_free" in comp.drifts:
        rates = ", ".join(f"{num(r * 100, '.2f')}%" for r in comp.risk_free_rates) or t(K + "necunoscuta")
        lines.append(t(K + "rata_fara_risc", rates=rates))
    lines.append(t(K + "evaluari_comparate_model", evaluated=len(comp.evaluated),
                   symbols=len(comp.symbols))
                 + (t(K + "evaluari_fara_pereche", dropped_uncommon=comp.dropped_uncommon)
                    if comp.dropped_uncommon else "."))
    if comp.pending:
        lines.append(t(K + "orizonturi_inca_in", pending=comp.pending))
    return lines


def _summary_table(comp: DriftComparison) -> str:
    K = "drift_compare.summary_table."  # cheile din catalog ale funcției
    head = [t("drift_compare.head.category"), t("common.horizon"), t("drift_compare.head.n_eff")]
    for d in comp.drifts:
        head += [f"{drift_label(d)} · P5–P95", f"{drift_label(d)} · PIT", t(K + "eroare_mediana",
                                                                            d=drift_label(d))]
    rows = []
    for cat in [ALL, *comp.categories]:
        for h in comp.horizons:
            cells = {d: comp.cell(d, cat, ALL, h) for d in comp.drifts}
            if not any(cells.values()):
                continue
            n_eff = max((c.n_eff for c in cells.values() if c), default=0)
            tds = []
            for d in comp.drifts:
                c = cells[d]
                if c is None:
                    tds += ["<td>—</td>"] * 3
                elif c.insufficient:
                    tds += [f'<td colspan="3">{_ins(c)}</td>']
                else:
                    tds += [f"<td>{_pct(c.coverage_90, 1, False)}</td>", f"<td>{num(c.mean_pit, '.2f')}</td>",
                            f"<td>{_err(c.median_error)}</td>"]
            label = "toate" if cat == ALL else backtest_universe.CATEGORY_LABELS.get(cat, cat)
            rows.append(f'<tr{" class=first" if h == comp.horizons[0] else ""}><td class="l">{escape(label)}</td>'
                        f"<td>{escape(h)}</td><td>{n_eff}</td>{''.join(tds)}</tr>")
    return ('<div class="scroll"><table><thead><tr>' + "".join(f"<th>{escape(x)}</th>" for x in head)
            + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def _detail_table(comp: DriftComparison, cat: str) -> str:
    K = "drift_compare.detail_table."  # cheile din catalog ale funcției
    head = [t("common.horizon"), t("common.model"), t(K + "deriva"), "n", t("drift_compare.head.n_eff"),
            t(K + "p5_p95_ideal"), t(K + "p25_p75_ideal"),
            t(K + "pit_mediu_ideal"), t(K + "peste_p95_sub"), t(K + "p_pierdere_prezis"), t(K + "eroare_mediana")]
    rows = []
    models = [m for m in MODEL_ORDER if any(c.model == m for c in comp.cells)] + [ALL]
    for h in comp.horizons:
        first = True
        for m in models:
            for d in comp.drifts:
                c = comp.cell(d, cat, m, h)
                if c is None:
                    continue
                label = t(K + "toate_modelele") if m == ALL else simulation.MODEL_LABELS.get(m, m)
                cls = ' class="first"' if first else ""
                first = False
                lead = (f'<tr{cls}><td>{escape(h)}</td><td class="l">{escape(label)}</td><td class="l">{escape(drift_label(d))}</td><td>{c.n}</td><td>{c.n_eff}</td>')
                if c.insufficient:
                    rows.append(lead + f'<td colspan="6">{_ins(c)}</td></tr>')
                    continue
                rows.append(lead + f"<td>{_pct(c.coverage_90, 1, False)}</td><td>{_pct(c.coverage_50, 1, False)}</td>"
                            f"<td>{num(c.mean_pit, '.2f')}</td><td>{_pct(c.above_95, 1, False)} / {_pct(c.below_5, 1, False)}</td>"
                            f"<td>{_pct(c.loss_predicted, 1, False)} → {_pct(c.loss_realized, 1, False)}</td>"
                            f"<td>{_err(c.median_error)}</td></tr>")
    return ('<div class="scroll"><table><thead><tr>' + "".join(f"<th>{escape(x)}</th>" for x in head)
            + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def _symbol_table(comp: DriftComparison) -> str:
    K = "drift_compare.symbol_table."  # cheile din catalog ale funcției
    head = [t("drift_compare.head.symbol"), t("drift_compare.head.category"), t(K + "pret_in_perioada"),
            t("common.horizon"), t("drift_compare.head.n_eff")]
    for d in comp.drifts:
        head += [f"{drift_label(d)} · P5–P95", f"{drift_label(d)} · PIT"]
    rows = []
    for s in comp.symbols:
        ret = comp.symbol_returns.get(s.upper())
        ret_txt = f"{_pct(ret[2], 0, True)} ({ret[0]:%Y}–{ret[1]:%Y})" if ret else "—"
        for k, h in enumerate(comp.horizons):
            cells = {d: next((c for c in comp.symbol_cells if c.symbol == s and c.drift == d and c.horizon == h), None)
                     for d in comp.drifts}
            present = [c for c in cells.values() if c]
            if not present:
                continue
            tds = []
            for d in comp.drifts:
                c = cells[d]
                if c is None:
                    tds += ["<td>—</td>"] * 2
                elif c.insufficient:
                    tds += [f'<td colspan="2">{_ins(c)}</td>']
                else:
                    tds += [f"<td>{_pct(c.coverage_90, 1, False)}</td>", f"<td>{num(c.mean_pit, '.2f')}</td>"]
            lead = (f'<td class="l"><b>{escape(s)}</b></td><td class="l">{escape(backtest_universe.CATEGORY_LABELS.get(present[0].category, present[0].category))}</td><td>{escape(ret_txt)}</td>' if k == 0 else '<td></td><td></td><td></td>')
            rows.append(f'<tr{" class=first" if k == 0 else ""}>{lead}<td>{escape(h)}</td>'
                        f"<td>{max(c.n_eff for c in present)}</td>{''.join(tds)}</tr>")
    return ('<div class="scroll"><table><thead><tr>' + "".join(f"<th>{escape(x)}</th>" for x in head)
            + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def build_drift_html(
    comp: DriftComparison,
    *,
    title: str | None = None,
    intro: Sequence[str] = (),
    skipped_symbols: Sequence[tuple[str, str]] = (),
) -> str:
    """Raport HTML autonom (fără resurse externe), în stilul rapoartelor existente."""
    K = "drift_compare.build_drift_html."  # cheile din catalog ale funcției
    title = title or t("drift_compare.html_title")
    stamp = i18n.datetime(comp.generated_at)  # formatul limbii (A13-45)
    notes = [*backtest_universe.SELECTION_NOTES, journal.OVERLAP_NOTE]
    parts = [
        f"<h1>{escape(title)}</h1>",
        t(K + "div_class_sub", stamp=stamp, model_version=MODEL_VERSION, min_n=comp.min_n,
          min_eff=comp.min_eff),
        "<ul>" + "".join(f"<li>{escape(x)}</li>" for x in [*intro, *summary_lines(comp)]) + "</ul>",
        t(K + "div_class_warn", escape=escape(t("drift_compare.historical_warning"))),
        t(K + "div_class_warn_2")
        + "".join(f"<li>{escape(x)}</li>" for x in notes) + "</ul></div>",
    ]
    if not comp.evaluated:
        parts.append(t(K + "p_class_sub"))
    else:
        lines = findings(comp)
        parts.append(t(K + "h2_constatari_h2") + "".join(f"<li>{escape(x)}</li>" for x in lines) + "</ul>")
        parts.append(t(K + "h2_rezumat_pe",
                       escape=escape(t("drift_compare.effective_n_note")))
                     + _summary_table(comp))
        for heading, note, chart, alt in (
            (t(K + "acoperirea_pe_categorie"), t(K + "banda_gri_85"),
             chart_coverage_by_category(comp), t(K + "acoperire_p5_p95")),
            (t(K + "acoperirea_pe_ani"), t(K + "toate_simbolurile_un", min_n=comp.min_n),
             chart_coverage_by_year(comp), t(K + "acoperire_p5_p95_2")),
            (t(K + "histograma_pit_pe"), t(K + "linia_intrerupta_uniform"),
             chart_pit_by_drift(comp), t(K + "histograme_pit_pe")),
        ):
            if chart:
                parts.append(f'<h2>{heading}</h2><p class="sub">{escape(note)}</p>' + _img(chart, alt))
        parts.append(t(K + "h2_detalii_pe"))
        for cat in [ALL, *comp.categories]:
            label = category_heading(cat)
            desc = "" if cat not in CATEGORIES else f" — {CATEGORIES[cat].description}"
            parts.append(f"<details{' open' if cat == ALL else ''}><summary><b>{escape(label)}</b>{escape(desc)}</summary>{_detail_table(comp, cat)}</details>")
        parts.append(t(K + "h2_pe_simbol")
                     + _symbol_table(comp))
        notes_sym = [f"{s}: {backtest_universe.SYMBOL_NOTES[s]}" for s in comp.symbols if s in backtest_universe.SYMBOL_NOTES]
        if notes_sym:
            parts.append("<ul>" + "".join(f"<li>{escape(x)}</li>" for x in notes_sym) + "</ul>")
    if skipped_symbols:
        parts.append(t(K + "h2_simboluri_sarite") + "".join(
            f"<li><b>{escape(s)}</b>: {escape(r)}</li>" for s, r in skipped_symbols) + "</ul>")
    if comp.skipped:
        parts.append(t(K + "p_class_sub_2", skipped=len(comp.skipped)))
    parts.append(
        t(K + "div_class_disc")
    )
    extra = '.ins{color:#8a5a00;font-style:italic}.warn.big{font-size:14px;border-left-width:5px}details{margin:8px 0}summary{cursor:pointer;margin:6px 0}.warn ul{margin:4px 0}'
    return (
        t(K + "doctype_html_html", stamp=stamp, css=CSS, extra=extra,
          not_advice_html=disclaimer.NOT_ADVICE_HTML, parts=''.join(parts))
    )


def format_comparison(comp: DriftComparison) -> str:
    """Textul pentru consolă: rezumatul și constatările."""
    out = summary_lines(comp) + ["", t("drift_compare.historical_warning"), ""]
    out += [f"- {x}" for x in findings(comp)] if comp.evaluated else [t("drift_compare.format_comparison.nicio_predictie_evaluata")]
    return "\n".join(out)


def drift_labels() -> dict:
    """DRIFT_LABELS (în limba curentă)."""
    return {
        'zero': t("drift_compare.drift_labels.zero"),
        "risk_free": t("drift_compare.drift_labels.risk_free"),
        "historical": t("drift_compare.drift_labels.historical"),
    }


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "DRIFT_LABELS": drift_labels,
    "HISTORICAL_WARNING": "drift_compare.historical_warning",
    "EFFECTIVE_N_NOTE": "drift_compare.effective_n_note",
})
