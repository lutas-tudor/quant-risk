"""Misiunea 10, etapa 4: ``validation/out/BARIERE.md`` și ``validation/out/bariere.html`` (grafice încorporate).

Citește ``validation/out/barrier/<set>/`` (``barrier_evaluate.py``). Textul e generat din cifre, cu aceleași fraze pentru
orice rezultat; diagnosticul scris de mână (``validation/out/barrier/notes.md``, dacă există) e inserat ca atare.

Rulare: ``python validation/barrier_report.py``.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from vconfig import OUT_DIR
from report import BLUE, GREEN, GREY, ORANGE, _plt, num, pct, pp, to_html, to_md
from barrier_events import DEPTHS, HORIZONS, TAIL_DEPTH
from barrier_evaluate import BARRIER_OUT, PRIMARY_RUN, RATIO_OVER, RATIO_UNDER, SMALL_MIN_DEPTH

FIG_DIR = OUT_DIR / "figures"
MODEL_LABEL = {"gbm": "GBM", "bootstrap": "bootstrap", "garch": "GJR-GARCH", "median": "mediana modelelor"}
MODEL_COLOR = {"gbm": BLUE, "bootstrap": ORANGE, "garch": GREEN, "median": "#222222"}
RUN_LABEL = {"w1_zero": "1 an, derivă zero", "w3_zero": "3 ani, derivă zero", "w5_zero": "5 ani, derivă zero",
             "w5_historical": "5 ani, derivă istorică"}
H_LABEL = {"H60": "60 de zile", "H120": "120 de zile", "H250": "250 de zile"}
MARK = {"subestimează": "↑", "supraestimează": "↓", "abatere mică": "·", "în limite": "", "date insuficiente": "?"}
#: identificatorii din evenimente → eticheta din raport
STRAT_LABEL = {"etf": "ETF", "stock": "acțiuni"}
#: traiectoriile pe model ale rulării principale (``predict.log``: „traiectorii/model 3000”)
PATHS_USED = 3000
Block = tuple


def minus(text: str) -> str:
    """Semnul minus tipografic în cifrele formatate (ca în „−10%”)."""
    return text.replace("-", "−")


def dpct(d: float) -> str:
    return num(100 * d, 1 if round(d * 1000) % 10 else 0) + "%"


def ratio_text(r: float) -> str:
    return "—" if r is None or not math.isfinite(r) else "×" + num(r, 2)


def load(which: str) -> dict | None:
    d = BARRIER_OUT / which
    if not (d / "metrics.json").is_file():
        return None
    res = json.loads((d / "metrics.json").read_text(encoding="utf-8"))
    strata = pd.read_csv(d / "strata.csv")
    strata["strat"] = strata.strat.map(lambda s: STRAT_LABEL.get(s, s))
    res.update(dir=d, cells=pd.read_csv(d / "cells.csv"), strata=strata,
               bridge=pd.read_csv(d / "bridge.csv"), reliability=pd.read_csv(d / "reliability.csv"))
    small = d / "small_probabilities.csv"
    res["small"] = pd.read_csv(small) if small.is_file() else None
    no2020 = d / "small_probabilities_no2020.csv"
    res["small_no2020"] = pd.read_csv(no2020) if no2020.is_file() else None
    return res


def cell(c: pd.DataFrame, run: str, model: str, h: str, d: float, mode: str = "intraday") -> pd.Series:
    sel = c[(c.run == run) & (c.model == model) & (c.horizon == h) & np.isclose(c.depth, d) & (c["mode"] == mode)]
    return sel.iloc[0]


# --------------------------------------------------------------------------- #
# Grafice
# --------------------------------------------------------------------------- #
def fig_levels(res: dict, tag: str) -> Path:
    """Frecvența realizată (cu IC) și predicțiile pe modele, pe praguri, la fiecare orizont (intraday, 5 ani, zero)."""
    plt = _plt()
    c = res["cells"]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6), sharey=True)
    for ax, h in zip(axes, HORIZONS):
        base = c[(c.run == PRIMARY_RUN) & (c.horizon == h) & (c["mode"] == "intraday")]
        real = base[base.model == "median"].sort_values("depth")
        x = 100 * real.depth
        ax.errorbar(x, 100 * real.observed, yerr=[100 * (real["diff"] - real.diff_low), 100 * (real.diff_high - real["diff"])],
                    fmt="o", color="black", capsize=3, label="realizat (IC 95% al diferenței)", zorder=5)
        for m in ("gbm", "bootstrap", "garch", "median"):
            s = base[base.model == m].sort_values("depth")
            ax.plot(100 * s.depth, 100 * s.predicted, "-" if m == "median" else "--", color=MODEL_COLOR[m],
                    lw=1.6 if m == "median" else 1.1, label=f"prezis: {MODEL_LABEL[m]}")
        ax.set_yscale("log")
        ax.set_title(H_LABEL[h])
        ax.set_xlabel("scăderea până la barieră (%)")
    axes[0].set_ylabel("P(atinge bariera) (%), scară log")
    axes[-1].legend(fontsize=7, loc="lower left")
    fig.tight_layout()
    path = FIG_DIR / f"barrier_levels_{tag}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def fig_ratio(res: dict, tag: str, by: str) -> Path:
    """Raportul realizat / prezis pe praguri: pe modele (fereastra de 5 ani) sau pe ferestre (mediana)."""
    plt = _plt()
    c = res["cells"]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4), sharey=True)
    for ax, h in zip(axes, HORIZONS):
        base = c[(c.horizon == h) & (c["mode"] == "intraday")]
        groups = ([(m, base[(base.run == PRIMARY_RUN) & (base.model == m)], MODEL_LABEL[m], MODEL_COLOR[m])
                   for m in ("gbm", "bootstrap", "garch", "median")] if by == "model" else
                  [(r, base[(base.run == r) & (base.model == "median")], RUN_LABEL[r], col)
                   for r, col in zip(("w1_zero", "w3_zero", "w5_zero", "w5_historical"), (ORANGE, GREEN, BLUE, GREY))])
        for key, s, label, color in groups:
            s = s.sort_values("depth")
            ax.plot(100 * s.depth, s.ratio, "o-", color=color, ms=3, lw=1.2, label=label)
            if key in ("median", "w5_zero"):
                ax.fill_between(100 * s.depth, s.ratio_low, s.ratio_high, color=color, alpha=0.12, lw=0)
        ax.axhline(1.0, color=GREY, lw=1)
        ax.axhspan(RATIO_OVER, RATIO_UNDER, color=GREY, alpha=0.08, lw=0)
        ax.set_title(H_LABEL[h])
        ax.set_xlabel("scăderea până la barieră (%)")
    axes[0].set_ylabel("realizat / prezis\n(> 1 = motorul subestimează)")
    axes[-1].legend(fontsize=7)
    fig.tight_layout()
    path = FIG_DIR / f"barrier_ratio_{by}_{tag}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def fig_strata(res: dict, tag: str, d: float, h: str) -> Path:
    plt = _plt()
    st = res["strata"]
    s = st[(st.model == "median") & (st.horizon == h) & np.isclose(st.depth, d)].copy()
    s["label"] = s.dimensiune + ": " + s.strat
    s = s.iloc[::-1]
    fig, ax = plt.subplots(figsize=(7.5, 0.3 * len(s) + 1.2))
    y = np.arange(len(s))
    ok = s.ratio.notna()
    ax.errorbar(s.ratio[ok], y[ok.to_numpy()], xerr=[(s.ratio - s.ratio_low)[ok], (s.ratio_high - s.ratio)[ok]],
                fmt="o", color=BLUE, capsize=2)
    ax.axvline(1.0, color=GREY, lw=1)
    ax.axvspan(RATIO_OVER, RATIO_UNDER, color=GREY, alpha=0.08, lw=0)
    ax.set_yticks(y)
    ax.set_yticklabels(s.label, fontsize=7)
    ax.set_xlabel("realizat / prezis (IC 95%)")
    ax.set_title(f"Bariera −{dpct(d)}, {H_LABEL[h]}: mediana modelelor, 5 ani, derivă zero, intraday", fontsize=9)
    fig.tight_layout()
    path = FIG_DIR / f"barrier_strata_{tag}_{round(d * 1000)}_{h}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def fig_reliability(res: dict, tag: str, h: str) -> Path:
    plt = _plt()
    r = res["reliability"]
    depths = sorted(r.depth.unique())
    fig, axes = plt.subplots(1, len(depths), figsize=(3.7 * len(depths), 3.5))
    for ax, d in zip(np.atleast_1d(axes), depths):
        hi = 0.0
        for m in ("gbm", "bootstrap", "garch", "median"):
            s = r[(r.model == m) & (r.horizon == h) & np.isclose(r.depth, d)]
            if m == "median":
                ax.errorbar(s.mean_pred, s.observed, yerr=[s.observed - s.ci_low, s.ci_high - s.observed], fmt="o",
                            color=MODEL_COLOR[m], capsize=2, ms=4, label=MODEL_LABEL[m])
            else:
                ax.plot(s.mean_pred, s.observed, "s", color=MODEL_COLOR[m], ms=3, alpha=0.8, label=MODEL_LABEL[m])
            hi = max(hi, float(np.nanmax([s.mean_pred.max(), s.ci_high.max()])) if len(s) else 0.0)
        hi = min(1.0, hi * 1.08)
        ax.plot([0, hi], [0, hi], color=GREY, ls="--", lw=1)
        ax.set_xlim(0, hi), ax.set_ylim(0, hi)
        ax.set_title(f"bariera −{dpct(d)}, {H_LABEL[h]}")
        ax.set_xlabel("P prezisă (decile)")
    np.atleast_1d(axes)[0].set_ylabel("frecvența realizată")
    np.atleast_1d(axes)[-1].legend(fontsize=7, loc="upper left")
    fig.tight_layout()
    path = FIG_DIR / f"barrier_reliability_{tag}_{h}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------- #
# Tabele
# --------------------------------------------------------------------------- #
def primary_table(c: pd.DataFrame, run: str = PRIMARY_RUN, model: str = "median", mode: str = "intraday") -> Block:
    head = ["Scădere"] + [f"{H_LABEL[h]}: realizat / prezis" for h in HORIZONS] + \
           [f"{h}: raport (IC 95%) · verdict" for h in HORIZONS]
    rows = []
    for d in DEPTHS:
        r = [f"−{dpct(d)}"]
        cs = [cell(c, run, model, h, d, mode) for h in HORIZONS]
        r += [f"{pct(x.observed)} / {pct(x.predicted)}" for x in cs]
        r += [f"{ratio_text(x.ratio)} ({num(x.ratio_low, 2)}…{num(x.ratio_high, 2)}) · {x.verdict}" for x in cs]
        rows.append(r)
    return ("table", head, rows)


def matrix_table(c: pd.DataFrame, h: str, rows_spec: list[tuple[str, str]], mode: str = "intraday") -> Block:
    """Raportul realizat / prezis cu semnul verdictului (↑ subestimează, ↓ supraestimează, · abatere mică)."""
    head = ["Model · rulare"] + [f"−{dpct(d)}" for d in DEPTHS]
    rows = []
    for model, run in rows_spec:
        r = [f"{MODEL_LABEL[model]} · {RUN_LABEL[run]}"]
        for d in DEPTHS:
            x = cell(c, run, model, h, d, mode)
            r.append(f"{ratio_text(x.ratio)}{MARK[x.verdict]}")
        rows.append(r)
    return ("table", head, rows)


def bridge_table(b: pd.DataFrame, h: str) -> Block:
    head = ["Model", "Scădere", "Prezis: pe închideri → intraday", "Realizat: pe închideri → intraday",
            "Creșterea intraday: prezisă / realizată", "Diferența (IC 95%)"]
    rows = []
    s = b[(b.run == PRIMARY_RUN) & (b.horizon == h)]
    for m in ("gbm", "bootstrap", "garch", "median"):
        for d in (0.05, 0.10, TAIL_DEPTH, 0.25):
            x = s[(s.model == m) & np.isclose(s.depth, d)].iloc[0]
            rows.append([MODEL_LABEL[m], f"−{dpct(d)}", f"{pct(x.pred_close)} → {pct(x.pred_intraday)}",
                         f"{pct(x.real_close)} → {pct(x.real_intraday)}", f"{pp(x.pred_gap)} / {pp(x.real_gap)}",
                         minus(f"{pp(x.gap_diff)} ({pp(x.gap_diff_low)} … {pp(x.gap_diff_high)})")])
    return ("table", head, rows)


def bin_text(lo: float, hi: float) -> str:
    """„sub 5%” / „5–10%” (intervalele tabelului probabilităților mici)."""
    return f"sub {dpct(hi)}" if lo == 0 else f"{num(100 * lo, 0)}–{dpct(hi)}"


def small_table(s: pd.DataFrame, model: str = "median") -> Block:
    """Misiunea 12: frecvența realizată pe intervale de probabilitate prezisă (barierele ≥ 10%)."""
    head = ["Probabilitate prezisă", "Orizont", "n (intrări distincte)", "n efectiv", "Prezis (media)",
            "Realizat (IC 95%)", "Raport (IC 95%)"]
    rows = []
    sel = s[s.model == model]
    for (lo, hi), g in sel.groupby(["bin_low", "bin_high"], sort=True):
        for x in g.itertuples():
            rows.append([bin_text(lo, hi), "60–250 de zile (comasat)" if x.horizon == "all" else H_LABEL[x.horizon],
                         f"{num(float(x.n), 0)} ({num(float(x.n_events), 0)})", num(float(x.n_eff), 0),
                         pct(x.predicted), f"{pct(x.observed)} ({pct(x.observed_low)}…{pct(x.observed_high)})",
                         f"{ratio_text(x.ratio)} ({num(x.ratio_low, 2)}…{num(x.ratio_high, 2)})"])
    return ("table", head, rows)


def small_models_table(s: pd.DataFrame) -> Block:
    """Același tabel pe modele, comasat pe orizonturi (în aplicație, tabelul complet arată fiecare model)."""
    head = ["Model", "Probabilitate prezisă", "n", "n efectiv", "Prezis (media)", "Realizat (IC 95%)", "Raport"]
    rows = []
    for m in ("gbm", "bootstrap", "garch", "median"):
        for x in s[(s.model == m) & (s.horizon == "all")].itertuples():
            rows.append([MODEL_LABEL[m], bin_text(x.bin_low, x.bin_high), num(float(x.n), 0), num(float(x.n_eff), 0),
                         pct(x.predicted), f"{pct(x.observed)} ({pct(x.observed_low)}…{pct(x.observed_high)})",
                         ratio_text(x.ratio)])
    return ("table", head, rows)


def small_section(res: dict) -> list[Block]:
    """Misiunea 12: secțiunea „Probabilitățile mici”, sursa notei din aplicație (adăugată; restul raportului neschimbat)."""
    s = res.get("small")
    if s is None or s.empty:
        return []
    depths = ", ".join("−" + dpct(d) for d in DEPTHS if d >= SMALL_MIN_DEPTH - 1e-9)
    return [("h2", "Probabilitățile mici: frecvența realizată pe intervale de probabilitate prezisă"),
            ("p", "Adăugat în misiunea 12 (31.10.2026) din aceleași predicții, fără predicții noi. Predictorul "
                  "aplicației (mediana modelelor, fereastra de 5 ani, derivă zero, intraday — setările implicite), "
                  f"barierele de cel puțin {dpct(SMALL_MIN_DEPTH)} ({depths}), orizonturile 60, 120 și 250 de zile. Un rând = o intrare la un prag și un orizont, cu probabilitatea "
                  "prezisă în interval; aceeași intrare poate apărea la mai multe praguri și orizonturi, de aceea IC 95% "
                  "și n efectiv vin din bootstrap pe clustere instrument × lună (toate rândurile unui cluster "
                  "împreună). Aceeași perioadă (2016–2026), aceleași instrumente și aceleași limite ca restul "
                  "raportului."),
            small_table(s),
            ("p", "Pe modele (comasat pe orizonturi):"),
            small_models_table(s),
            *no2020_section(s, res.get("small_no2020"))]


def no2020_section(s: pd.DataFrame, x: pd.DataFrame | None) -> list[Block]:
    """Misiunea 12.2: intervalul „sub 5%” al predictorului aplicației fără 2020 (control; cifra principală rămâne cu
    2020), pe orizonturi și comasat, cu IC 95% pe clustere și n efectiv."""
    if x is None or x.empty:
        return []
    head = ["Orizont", "Cu 2020: prezis / realizat (IC 95%)", "Fără 2020: n (intrări)", "n efectiv", "Prezis (media)",
            "Realizat (IC 95%)", "Raport (IC 95%)"]
    rows = []
    for h in ("H60", "H120", "H250", "all"):
        a = s[(s.model == "median") & (s.horizon == h) & (s.bin_low == 0.0)]
        b = x[(x.model == "median") & (x.horizon == h) & (x.bin_low == 0.0)]
        if a.empty or b.empty:
            continue
        a, b = a.iloc[0], b.iloc[0]
        rows.append(["60–250 de zile (comasat)" if h == "all" else H_LABEL[h],
                     f"{pct(a.predicted)} / {pct(a.observed)} ({pct(a.observed_low)}…{pct(a.observed_high)})",
                     f"{num(float(b.n), 0)} ({num(float(b.n_events), 0)})", num(float(b.n_eff), 0), pct(b.predicted),
                     f"{pct(b.observed)} ({pct(b.observed_low)}…{pct(b.observed_high)})",
                     f"{ratio_text(b.ratio)} ({num(b.ratio_low, 2)}…{num(b.ratio_high, 2)})"])
    return [("p", "Fără 2020 (misiunea 12.2, aceleași predicții, aceeași funcție pe rândurile din afara lui 2020; "
                  "clusterele subsetului). Intervalul „sub 5%”, predictorul aplicației; prima coloană = cifrele cu "
                  "2020, cele din tabelul de mai sus. Fără 2020, la 60 de zile probabilitățile mici nu au fost "
                  "subestimate; la 120 și 250 de zile au fost."),
            ("table", head, rows)]


def strata_table(st: pd.DataFrame, depths: tuple[float, ...], h: str) -> Block:
    head = ["Regim", "Scădere", "n", "Realizat", "Prezis", "Raport (IC 95%)", "Verdict"]
    rows = []
    s = st[(st.model == "median") & (st.horizon == h)]
    for (dim, strat), g in s.groupby(["dimensiune", "strat"], sort=False):
        for d in depths:
            x = g[np.isclose(g.depth, d)]
            if x.empty:
                continue
            x = x.iloc[0]
            rows.append([f"{dim}: {strat}", f"−{dpct(d)}", num(float(x.n), 0), pct(x.observed), pct(x.predicted),
                         f"{ratio_text(x.ratio)} ({num(x.ratio_low, 2)}…{num(x.ratio_high, 2)})", x.verdict])
    return ("table", head, rows)


# --------------------------------------------------------------------------- #
# Textul generat
# --------------------------------------------------------------------------- #
def verdict_counts(c: pd.DataFrame, run: str, model: str, mode: str = "intraday",
                   tails: bool | None = None) -> dict[str, int]:
    s = c[(c.run == run) & (c.model == model) & (c["mode"] == mode)]
    if tails is not None:
        s = s[(s.depth >= TAIL_DEPTH - 1e-9) == tails]
    return s.verdict.value_counts().to_dict()


def counts_text(counts: dict[str, int]) -> str:
    order = ("subestimează", "supraestimează", "abatere mică", "în limite", "date insuficiente")
    return ", ".join(f"{counts[k]} {k}" for k in order if counts.get(k))


def summary(res: dict) -> list[Block]:
    c, b, st = res["cells"], res["bridge"], res["strata"]
    ref = cell(c, PRIMARY_RUN, "median", "H120", 0.10)
    items = [f"**{num(res['n_events'], 0)} de intrări** pseudoaleatoare pe {res['n_instruments']} instrumente; pe celula "
             f"de referință (−10%, 120 de zile) n = {num(float(ref.n), 0)}, n efectiv {num(ref.n_eff, 0)} (clustere "
             "instrument × lună). Fiecare celulă: 8 praguri × 3 orizonturi × intraday / pe închideri."]
    for h in HORIZONS:
        parts = []
        for d in DEPTHS:
            x = cell(c, PRIMARY_RUN, "median", h, d)
            parts.append(f"−{dpct(d)}: {pct(x.observed)} / {pct(x.predicted)} ({ratio_text(x.ratio)})")
        items.append(f"**{H_LABEL[h]}**, realizat / prezis (mediana modelelor, 5 ani, derivă zero, intraday): "
                     + "; ".join(parts) + ".")
    for model in ("gbm", "bootstrap", "garch", "median"):
        body, tail = verdict_counts(c, PRIMARY_RUN, model, tails=False), verdict_counts(c, PRIMARY_RUN, model, tails=True)
        items.append(f"**{MODEL_LABEL[model]}** (5 ani, derivă zero, intraday) — praguri sub {dpct(TAIL_DEPTH)}: "
                     f"{counts_text(body)} (din 15 celule: 5 praguri × 3 orizonturi); cozile (≥ {dpct(TAIL_DEPTH)}): "
                     f"{counts_text(tail)} (din 9 celule).")
    for run in ("w1_zero", "w3_zero"):
        tail = verdict_counts(c, run, "median", tails=True)
        items.append(f"Fereastra **{RUN_LABEL[run]}** (mediana): cozile {counts_text(tail)}; corpul "
                     f"{counts_text(verdict_counts(c, run, 'median', tails=False))}.")
    hist = cell(c, "w5_historical", "median", "H120", 0.10)
    items.append(f"Deriva istorică (diagnostic) la −10% / 120 de zile: prezis {pct(hist.predicted)} față de "
                 f"{pct(ref.predicted)} cu deriva zero; realizat {pct(ref.observed)} ({ratio_text(hist.ratio)} față de "
                 f"{ratio_text(ref.ratio)}). Cozile cu deriva istorică: "
                 f"{counts_text(verdict_counts(c, 'w5_historical', 'median', tails=True))}.")
    br = b[(b.run == PRIMARY_RUN) & (b.model == "median") & (b.horizon == "H120") & np.isclose(b.depth, 0.10)].iloc[0]
    items.append(f"Atingerea între închideri (−10%, 120 de zile, mediana): prezisă +{num(100 * br.pred_gap, 1)} pp față "
                 f"de închideri, realizată +{num(100 * br.real_gap, 1)} pp (diferența "
                 + minus(f"{pp(br.gap_diff)}, IC {pp(br.gap_diff_low)} … {pp(br.gap_diff_high)})."))
    under = st[(st.model == "median") & (st.depth >= TAIL_DEPTH - 1e-9) & (st.verdict == "subestimează")]
    if len(under):
        worst = under.sort_values("ratio", ascending=False).head(4)
        items.append("Regimurile în care mediana subestimează cozile (≥ " + dpct(TAIL_DEPTH) + ", 5 ani, intraday): "
                     + "; ".join(f"{r.dimensiune}: {r.strat}, −{dpct(r.depth)} la {H_LABEL[r.horizon]} "
                                 f"{pct(r.observed)} față de {pct(r.predicted)} ({ratio_text(r.ratio)})"
                                 for r in worst.itertuples()) + ".")
    else:
        items.append(f"În niciun regim mediana nu subestimează cozile (≥ {dpct(TAIL_DEPTH)}) după regula preînregistrată.")
    over = st[(st.model == "median") & (st.depth >= TAIL_DEPTH - 1e-9) & (st.verdict == "supraestimează")]
    if len(over):
        best = over.sort_values("ratio").head(4)
        items.append("Regimurile în care mediana supraestimează cozile: "
                     + "; ".join(f"{r.dimensiune}: {r.strat}, −{dpct(r.depth)} la {H_LABEL[r.horizon]} "
                                 f"{pct(r.observed)} față de {pct(r.predicted)} ({ratio_text(r.ratio)})"
                                 for r in best.itertuples()) + ".")
    return [("h2", "Pe scurt"), ("ul", items)]


def build(res: dict, secondary: dict | None) -> list[Block]:
    tag = res["set"]
    c, b, st = res["cells"], res["bridge"], res["strata"]
    blocks: list[Block] = [
        ("h1", "Calibrarea probabilității de atingere a unei bariere în jos"),
        ("p", "Raport generat din cifre. Preînregistrarea (`validation/BARRIER_PREREGISTRATION.md`, tag `m10-prereg`) a "
              "fixat pragurile, orizonturile, metricile și regula verdictului înaintea oricărei predicții. Aceasta e "
              "calibrarea logicii de stop, avertizare de marjă și închidere forțată din aplicație: toate trei sunt o "
              "barieră de preț verificată cu același mecanism de atingere (pod brownian între închideri la GBM și "
              "GJR-GARCH, Low-ul zilei eșantionate la bootstrap).")]
    blocks += summary(res)
    notes = BARRIER_OUT / "notes.md"
    if notes.is_file():
        blocks.append(("raw", notes.read_text(encoding="utf-8")))
    blocks += [("h2", "Regula verdictului (preînregistrată)"), ("ul", [
        "**subestimează** (↑): IC 95% al diferenței realizat − prezis peste 0 și raportul realizat / prezis ≥ "
        f"{num(RATIO_UNDER, 2)} — motorul dă o probabilitate prea mică, deci cozile reale sunt mai groase;",
        f"**supraestimează** (↓): IC sub 0 și raportul ≤ {num(RATIO_OVER, 2)};",
        "**abatere mică** (·): IC exclude 0, dar raportul e între cele două praguri; **în limite**: IC conține 0;",
        "**date insuficiente** (?): sub 20 de atingeri reale sau așteptate.",
    ])]
    blocks += [("h2", "Predictorul principal: mediana modelelor, 5 ani, derivă zero, intraday"), primary_table(c),
               ("img", fig_levels(res, tag), "Frecvența realizată (intraday) și predicțiile fiecărui model, scară log.")]
    blocks += [("h2", "Pe modele (fereastra de 5 ani, derivă zero, intraday)"),
               ("img", fig_ratio(res, tag, "model"), "Raportul realizat / prezis; banda gri = 0,8–1,25; umbra = IC "
                                                       "95% al medianei.")]
    for h in HORIZONS:
        blocks += [("h3", H_LABEL[h]), matrix_table(c, h, [(m, PRIMARY_RUN) for m in ("gbm", "bootstrap", "garch",
                                                                                     "median")])]
    blocks += [("h2", "Pe fereastra de calibrare (1, 3, 5 ani) și cu deriva istorică"),
               ("img", fig_ratio(res, tag, "window"), "Mediana modelelor pe ferestre; deriva istorică = diagnostic.")]
    spec = [(m, r) for m in ("gbm", "bootstrap", "garch", "median") for r in ("w1_zero", "w3_zero", "w5_zero",
                                                                               "w5_historical")]
    for h in HORIZONS:
        blocks += [("h3", H_LABEL[h]), matrix_table(c, h, spec)]
    blocks += [("h2", "Doar pe închideri (fără atingerile din timpul zilei)"),
               ("p", "Aceeași comparație, cu bariera verificată doar la închideri, în realitate și în simulare."),
               primary_table(c, mode="close")]
    blocks += [("h2", "Atingerea între închideri: prezisă față de realizată"),
               ("p", "Cât adaugă verificarea intraday față de închideri: în simulare (podul brownian / Low-ul eșantionat) "
                     "și în realitate (Low-ul zilei), pe aceleași evenimente."), bridge_table(b, "H120")]
    blocks += [("h2", "Pe regimuri (mediana modelelor, 5 ani, derivă zero, intraday)")]
    for d, h in ((0.10, "H120"), (0.20, "H250")):
        blocks.append(("img", fig_strata(res, tag, d, h), f"Bariera −{dpct(d)} la {H_LABEL[h]}."))
    for h in HORIZONS:
        blocks += [("h3", H_LABEL[h]), strata_table(st, (0.05, 0.10, TAIL_DEPTH, 0.25), h)]
    blocks += [("h2", "Diagramele de fiabilitate"),
               ("img", fig_reliability(res, tag, "H120"), "Decile ale predicției (5 ani, derivă zero, intraday), 120 "
                                                           "de zile; benzile = IC 95% al medianei."),
               ("img", fig_reliability(res, tag, "H250"), "La fel, 250 de zile.")]
    blocks += small_section(res)
    disc = c[(c.run == PRIMARY_RUN) & (c["mode"] == "intraday")]
    blocks += [("h2", "Ordonarea (AUC) și scorul Brier"), ("table",
               ["Model", "Orizont", "AUC la −5% / −10% / −20%", "BSS față de constanta eșantionului −5% / −10% / −20%"],
               [[MODEL_LABEL[m], H_LABEL[h],
                 " / ".join(num(cell(c, PRIMARY_RUN, m, h, d).auc, 3) for d in (0.05, 0.10, 0.20)),
                 minus(" / ".join(num(cell(c, PRIMARY_RUN, m, h, d).bss_constant, 3) for d in (0.05, 0.10, 0.20)))]
                for m in ("gbm", "bootstrap", "garch", "median") for h in HORIZONS if len(disc)])]
    if secondary is not None:
        sc = secondary["cells"]
        blocks += [("h2", f"Setul secundar: intrări după semnal (familiile B și C, {num(secondary['n_events'], 0)} de "
                          "evenimente)"), primary_table(sc)]
    blocks += [("h2", "Ce înseamnă pentru marjă și închiderea forțată"), ("ul", [
        "În aplicație, avertizarea de marjă și închiderea forțată CFD sunt praguri de equity care, la o poziție dată, "
        "devin o barieră de preț sub intrare (`instrument._margin_barrier_touch`: x* = (valoare − parte fixă) / "
        "(valoare × (1 − nivel / levier))); P(închidere forțată) e deci P(atinge x*), adică exact mărimea măsurată aici.",
        "Raportul realizat / prezis de la scăderea x* și orizontul tranzacției arată în ce direcție greșește "
        "probabilitatea de închidere forțată afișată de aplicație pentru instrumente și perioade ca acestea.",
        "Nu sunt testate aici: finanțarea și costurile care mută x* în timp, levierul și marja reale, instrumentele "
        "mici, cripto, valutele și short-ul.",
    ])]
    blocks += [("h2", "Limite"), ("ul", [
        "**Survivorship bias:** universul e componența de azi; instrumentele delistate sau prăbușite lipsesc, deci "
        "frecvența reală a scăderilor mari e probabil subestimată în eșantion.",
        "**Un singur regim dominant:** 2016–2026 predominant crescătoare (cu 2020 și 2022); deriva zero face motorul "
        "pesimist pe direcție, ceea ce împinge spre „supraestimează” la barierele în jos — rularea cu deriva istorică "
        "separă efectul.",
        "**Dependență:** intrările se suprapun în timp între instrumente; IC folosesc clustere instrument × lună, dar "
        "corelația din aceeași lună (piața) nu e eliminată complet.",
        "**Intrarea la Open:** primul pas al simulării e o zi întreagă.",
        "Nicio afirmație de tip „validat definitiv”.",
    ])]
    blocks += [("h2", "Reproducere"), ("code", "\n".join([
        "python validation/barrier_events.py                       # rezultatul real (fără rețea)",
        f"python validation/barrier_predict.py --paths {PATHS_USED} --workers 10 --set principal   # predicțiile "
        "(reluabil; ~5,6 h)",
        "python validation/barrier_evaluate.py --set principal     # metricile (~5 min)",
        "python validation/barrier_report.py                       # acest raport",
        "python -m pytest validation/tests -q",
    ]))]
    return blocks


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    res = load("principal")
    if res is None:
        raise SystemExit("lipsește validation/out/barrier/principal/metrics.json (rulează barrier_evaluate.py)")
    blocks = build(res, load("secundar"))
    (OUT_DIR / "BARIERE.md").write_text(to_md(blocks), encoding="utf-8")
    (OUT_DIR / "bariere.html").write_text(to_html(blocks), encoding="utf-8")
    print(f"scris: {OUT_DIR / 'BARIERE.md'} și bariere.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
