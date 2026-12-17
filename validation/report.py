"""Etapa 6 a validării: ``validation/out/VALIDARE.md`` și ``validation/out/validare.html`` (cu graficele încorporate).

Citește rezultatele din ``validation/out/dev`` și (după evaluarea unică) ``validation/out/test``. Textul e generat din
cifre (aceleași fraze pentru orice rezultat), plus notele de diagnostic scrise după rezultate
(``validation/out/notes.md``, dacă există). Rulare: ``python validation/report.py``.
"""

from __future__ import annotations

import base64
import html
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import vconfig
from vconfig import FAMILY_NAMES, HORIZONS, OUT_DIR

FIG_DIR = OUT_DIR / "figures"
BLUE, ORANGE, GREEN, GREY = "#1f5fa8", "#e07b00", "#2e8b57", "#888888"
Block = tuple


# --------------------------------------------------------------------------- #
# Formatare (română)
# --------------------------------------------------------------------------- #
def num(x: float | None, d: int = 2) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "—"
    s = f"{x:,.{d}f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return "0" + s[2:] if s.startswith("-0") and float(x) == 0 else s


def pct(x: float | None, d: int = 1) -> str:
    return "—" if x is None or not math.isfinite(x) else num(100 * x, d) + "%"


def pp(x: float | None, d: int = 1) -> str:
    return "—" if x is None or not math.isfinite(x) else ("+" if x >= 0 else "") + num(100 * x, d) + " pp"


def yn(ok: bool) -> str:
    return "**DA**" if ok else "**NU**"


def completed_evaluations(lock: dict) -> list[dict]:
    """Evaluările terminate ale testului (lacătele vechi, fără câmpul ``completed``, contează ca terminate)."""
    return [e for e in lock["evaluations"] if e.get("completed", True)]


def load(split: str) -> dict | None:
    d = OUT_DIR / split
    if not (d / "metrics.json").is_file():
        return None
    res = json.loads((d / "metrics.json").read_text(encoding="utf-8"))
    res["dir"] = d
    res["strata"] = pd.read_csv(d / "strata.csv")
    res["percentiles"] = pd.read_csv(d / "percentiles.csv")
    return res


# --------------------------------------------------------------------------- #
# Grafice
# --------------------------------------------------------------------------- #
def _plt():  # type: ignore[no-untyped-def]
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})
    return plt


def fig_reliability(res: dict, split: str) -> Path:
    plt = _plt()
    fig, axes = plt.subplots(2, 2, figsize=(9.5, 7.5), gridspec_kw={"height_ratios": [3, 1]})
    for j, h in enumerate(HORIZONS):
        ax = axes[0, j]
        dec = pd.read_csv(res["dir"] / f"reliability_decile_{h}.csv")
        eq = pd.read_csv(res["dir"] / f"reliability_equal_{h}.csv")
        big = eq[eq.n >= 50]
        # limitele cuprind și punctele intervalelor egale (altfel unul ieșea din grafic, sub legendă)
        lo = max(0.0, float(min(dec.mean_pred.min(), dec.ci_low.min(), big.mean_pred.min(), big.observed.min())) - 0.05)
        hi = min(1.0, float(max(dec.mean_pred.max(), dec.ci_high.max(), big.mean_pred.max(), big.observed.max())) + 0.05)
        ax.plot([lo, hi], [lo, hi], color=GREY, lw=1, ls="--", label="calibrare perfectă")
        ax.errorbar(dec.mean_pred, dec.observed, yerr=[dec.observed - dec.ci_low, dec.ci_high - dec.observed],
                    fmt="o", color=BLUE, capsize=3, label="decile (IC 95%, bootstrap pe clustere)")
        ax.plot(big.mean_pred, big.observed, "s", color=ORANGE, ms=5, label="intervale egale (n ≥ 50)")
        ax.set_xlim(lo, hi), ax.set_ylim(lo, hi)
        ax.set_xlabel("P(țintă întâi) prezisă"), ax.set_ylabel("frecvența realizată")
        ax.set_title(f"{h}: mediana modelelor, deriva zero, 5 ani, V1")
        ax.legend(fontsize=7, loc="lower right")
        sh = res["primary"][h]["sharpness"]
        ax2 = axes[1, j]
        edges = np.array(sh["edges"])
        ax2.bar(edges[:-1], sh["counts"], width=np.diff(edges), align="edge", color=BLUE, alpha=0.7)
        ax2.set_yscale("symlog")
        ax2.set_xlim(lo, hi), ax2.set_xlabel("P(țintă întâi) prezisă"), ax2.set_ylabel("vederi")
        ax2.set_title("claritatea (histograma predicțiilor)", fontsize=8)
    fig.tight_layout()
    path = FIG_DIR / f"reliability_{split}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def fig_strata(res: dict, split: str) -> Path:
    plt = _plt()
    st = res["strata"]
    st = st[st.dimensiune.isin(["toate", "familie", "regim", "tip", "regiune", "an"])].copy()
    fig, axes = plt.subplots(1, 2, figsize=(10, 0.28 * len(st) / 2 + 1.5), sharey=True)
    for j, h in enumerate(HORIZONS):
        g = st[st.horizon == h].reset_index(drop=True)
        labels = [f"{r.dimensiune}: {FAMILY_NAMES.get(r.strat, r.strat) if r.dimensiune == 'familie' else r.strat}"
                  for r in g.itertuples()]
        y = np.arange(len(g))[::-1]
        ax = axes[j]
        ax.axvline(0, color=GREY, lw=1)
        ax.errorbar(g["diff"] * 100, y, xerr=[(g["diff"] - g["diff_low"]) * 100, (g["diff_high"] - g["diff"]) * 100],
                    fmt="o", color=BLUE, capsize=2)
        ax.set_yticks(y, labels, fontsize=7)
        ax.set_xlabel("realizat − prezis (pp), IC 95%")
        ax.set_title(h)
    fig.tight_layout()
    path = FIG_DIR / f"strata_{split}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def fig_predictors(res: dict, split: str) -> Path:
    plt = _plt()
    st = res["strata"]
    g = st[st.dimensiune.isin(["toate", "predictor / rulare / variantă"])].copy()
    g = g[g.strat.str.contains("V1") | (g.dimensiune == "toate")]
    g.loc[g.dimensiune == "toate", "strat"] = "median · w5_zero · V1 (principal)"
    fig, axes = plt.subplots(1, 2, figsize=(10, 0.3 * len(g) / 2 + 1.5), sharey=True)
    for j, h in enumerate(HORIZONS):
        gh = g[g.horizon == h].sort_values("strat").reset_index(drop=True)
        y = np.arange(len(gh))[::-1]
        ax = axes[j]
        ax.axvline(0, color=GREY, lw=1)
        ax.errorbar(gh["diff"] * 100, y, xerr=[(gh["diff"] - gh["diff_low"]) * 100,
                                               (gh["diff_high"] - gh["diff"]) * 100], fmt="o", color=ORANGE,
                    capsize=2)
        ax.set_yticks(y, gh.strat, fontsize=7)
        ax.set_xlabel("realizat − prezis (pp), IC 95%")
        ax.set_title(f"{h}: modele, derive, ferestre")
    fig.tight_layout()
    path = FIG_DIR / f"predictors_{split}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def fig_pit(res: dict, split: str) -> Path:
    plt = _plt()
    pc = res["percentiles"]
    fig, axes = plt.subplots(1, 2, figsize=(9.5, 3.2))
    for j, h in enumerate(HORIZONS):
        row = pc[(pc.predictor == "amestec") & (pc.run == "w5_zero") & (pc.horizon == h)].iloc[0]
        counts = np.array(json.loads(row.pit_counts) if isinstance(row.pit_counts, str) else row.pit_counts, float)
        ax = axes[j]
        ax.bar(np.arange(10) / 10, counts / counts.sum() * 10, width=0.1, align="edge", color=GREEN, alpha=0.8)
        ax.axhline(1, color=GREY, ls="--", lw=1)
        ax.set_xlabel("PIT al randamentului realizat"), ax.set_ylabel("densitate (1 = uniform)")
        ax.set_title(f"{h}: amestecul modelelor, deriva zero (PIT mediu {num(row.pit_mean, 3)})", fontsize=10)
    fig.tight_layout()
    path = FIG_DIR / f"pit_{split}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def fig_mean_return(res: dict, split: str) -> Path | None:
    plt = _plt()
    fig, axes = plt.subplots(1, 2, figsize=(9.5, 3.4))
    found = False
    for j, h in enumerate(HORIZONS):
        f = res["dir"] / f"mean_return_w5_historical_{h}.csv"
        if not f.is_file():
            continue
        t = pd.read_csv(f)
        found = True
        ax = axes[j]
        lim = float(np.nanmax(np.abs(np.r_[t.predicted, t.ci_low, t.ci_high]))) * 1.1
        ax.plot([-lim, lim], [-lim, lim], color=GREY, ls="--", lw=1)
        ax.errorbar(t.predicted * 100, t.realized * 100, yerr=[(t.realized - t.ci_low) * 100,
                                                              (t.ci_high - t.realized) * 100], fmt="o", color=BLUE,
                    capsize=3)
        ax.set_xlabel("randamentul mediu prezis (%), deriva istorică"), ax.set_ylabel("realizat (%)")
        ax.set_title(f"{h}: decile ale predicției")
    fig.tight_layout()
    path = FIG_DIR / f"mean_return_{split}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path if found else None


# --------------------------------------------------------------------------- #
# Conținut
# --------------------------------------------------------------------------- #
def criteria_table(res: dict) -> Block:
    head = ["Criteriu", *HORIZONS]
    names = {"C1": "C1 calibrarea medie (±3 pp)", "C2": "C2 panta 0,8–1,25", "C3": "C3 ECE ≤ 0,03",
             "C4": "C4 BSS > 0 față de rata de bază", "C5": "C5 percentile (P5–P95 85–95%, PIT 0,45–0,55)"}
    by_h = {c["horizon"]: c for c in res["criteria"]}
    rows = [[names[k]] + [f"{yn(by_h[h][k][0])} — {by_h[h][k][1]}" for h in HORIZONS] for k in names]
    return ("table", head, rows)


def scores_table(res: dict) -> Block:
    head = ["Mărime", *HORIZONS]
    p = res["primary"]
    def row(label, fn):  # type: ignore[no-untyped-def]
        return [label] + [fn(p[h]) for h in HORIZONS]
    rows = [
        row("Vederi evaluate / n efectiv (clustere instrument × lună)", lambda s: f"{num(s['n'], 0)} / {num(s['n_eff'], 0)}"),
        row("Frecvența realizată a țintei întâi", lambda s: pct(s["observed"])),
        row("Predicția medie", lambda s: pct(s["predicted"])),
        row("Realizat − prezis (IC 95%)", lambda s: f"{pp(s['diff'])} ({pp(s['diff_low'])} … {pp(s['diff_high'])})"),
        row("Stopul întâi: realizat − prezis", lambda s: pp(s["stop_diff"])),
        row("Brier", lambda s: num(s["murphy_brier"], 4)),
        row("… fiabilitate / rezoluție / incertitudine", lambda s: f"{num(s['murphy_reliability'], 4)} / "
            f"{num(s['murphy_resolution'], 4)} / {num(s['murphy_uncertainty'], 4)}"),
        row("BSS față de rata de bază din dezvoltare (IC 95%)",
            lambda s: f"{num(s['bss_base'], 3)} ({num(s['bss_base_low'], 3)} … {num(s['bss_base_high'], 3)})"),
        row("BSS față de rata de bază a eșantionului (informativ)", lambda s: num(s["bss_own"], 3)),
        row("BSS față de predicția geometrică 1/3", lambda s: num(s["bss_geo"], 3)),
        row("Log-loss", lambda s: num(s["log_loss"], 4)),
        row("AUC (informativ, în afara preînregistrării; 0,5 = nu ordonează)",
            lambda s: num(s.get("auc"), 3)),
        row("ECE (10 intervale egale)", lambda s: num(s["ece"], 3)),
        row("Panta de calibrare (IC 95%)", lambda s: f"{num(s['slope'], 2)} ({num(s['slope_low'], 2)} … "
            f"{num(s['slope_high'], 2)})"),
        row("Interceptul (panta fixată la 1)", lambda s: num(s["intercept"], 3)),
        row("Brier multiclasă (țintă / stop / niciunul)", lambda s: num(s["multiclass_brier"], 4)),
        row("Claritatea: abaterea standard a predicțiilor", lambda s: num(s["sharpness"]["std"], 3)),
    ]
    return ("table", head, rows)


def percentiles_table(res: dict) -> Block:
    pc = res["percentiles"]
    head = ["Predictor", "Rulare", "Orizont", "n", "Acoperire P5–P95", "peste P95", "sub P5", "PIT mediu"]
    rows = []
    for r in pc.sort_values(["horizon", "run", "predictor"]).itertuples():
        if r.run not in ("w5_zero", "w5_moderate", "w5_historical"):
            continue
        rows.append([r.predictor, r.run, r.horizon, num(float(r.n), 0), pct(r.coverage), pct(r.above_p95), pct(r.below_p5),
                     num(r.pit_mean, 3)])
    return ("table", head, rows)


def strata_table(res: dict, dims: tuple[str, ...]) -> Block:
    st = res["strata"]
    head = ["Strat", "Orizont", "n", "n efectiv", "Realizat", "Prezis", "Diferența (IC 95%)", "ECE", "BSS (dezv.)"]
    rows = []
    for r in st[st.dimensiune.isin(dims)].itertuples():
        name = FAMILY_NAMES.get(r.strat, r.strat) if r.dimensiune == "familie" else r.strat
        rows.append([f"{r.dimensiune}: {name}", r.horizon, num(float(r.n), 0), num(r.n_eff, 0), pct(r.observed),
                     pct(r.predicted), f"{pp(r.diff)} ({pp(r.diff_low)} … {pp(r.diff_high)})", num(r.ece, 3),
                     num(r.bss_base, 3)])
    return ("table", head, rows)


def recal_table(split_dir: Path) -> Block | None:
    f = split_dir / "recalibration.csv"
    if not f.is_file():
        return None
    t = pd.read_csv(f)
    head = ["Orizont", "Harta (potrivită pe dezvoltare)", "Diferența realizat − prezis", "ECE", "Panta", "Brier",
            "BSS (dezv.)"]
    rows = [[r.horizon, r.harta, pp(r.diff), num(r.ece, 3), num(r.slope, 2), num(r.murphy_brier, 4),
             num(r.bss_base, 3)] for r in t.itertuples()]
    return ("table", head, rows)


def classification_table(split_dir: Path) -> Block:
    head = ["Orizont", "Prag", "Pozitive prezise", "Precizie", "Sensibilitate", "Acuratețe", "Rata de bază"]
    rows = []
    for h in HORIZONS:
        c = pd.read_csv(split_dir / f"classification_{h}.csv").iloc[0]
        rows.append([h, "P(țintă întâi) ≥ 1/3", pct(c.share_positive), pct(c.precision), pct(c.recall),
                     pct(c.accuracy), pct(c.base_rate)])
    return ("table", head, rows)


def build(dev: dict, test: dict | None, lock: dict | None) -> list[Block]:
    timing = json.loads((OUT_DIR / "timing.json").read_text(encoding="utf-8"))
    quality = pd.read_csv(vconfig.WORK_DIR / "universe_final.csv")
    kept = quality[quality.kept]
    main = test or dev
    title_split = "testul final" if test else "dezvoltarea (testul final încă neevaluat)"
    blocks: list[Block] = [("h1", "Validarea predictivă a motorului quant_risk"),
                           ("p", f"Raport generat din cifre; rezultatele principale sunt pe **{title_split}**. "
                                 "Preînregistrarea (criteriile, împărțirea, regulile) e fixată la tag-ul `val-prereg`, "
                                 "înaintea oricărei date.")]
    blocks += summary(main, test)
    notes = OUT_DIR / "notes.md"
    if notes.is_file():
        blocks.append(("raw", notes.read_text(encoding="utf-8")))
    blocks += [("h2", "Ce s-a testat"), ("ul", [
        f"**{len(kept)} instrumente** ({int((kept.kind == 'stock').sum())} acțiuni mari, "
        f"{int((kept.kind == 'etf').sum())} ETF-uri; {int((kept.region == 'US').sum())} SUA, "
        f"{int((kept.region == 'EU').sum())} Europa), date zilnice Yahoo până la 28.10.2026.",
        "Evenimente mecanice long, intrare la deschiderea zilei de după semnal: A pseudoaleator, B spargerea maximului "
        "de 20 de zile, C închiderea sub minimul de 20 de zile; stop / țintă la 1,5 / 3 ATR (V1) și 1 / 2 ATR (V2); "
        "orizonturi de 60 și 120 de zile de tranzacționare.",
        f"Dezvoltare: intrări 01.11.2016–31.10.2022 ({num(dev['n_events'], 0)} de evenimente evaluabile la predictorul "
        f"principal); test final: intrări din 01.11.2022 "
        + (f"({num(test['n_events'], 0)} de evenimente evaluabile)." if test else "(neevaluat încă)."),
        "Motorul aplicației neschimbat (GBM, bootstrap, GJR-GARCH; ținta / stopul și în timpul zilei), calibrat DOAR pe "
        "barele de dinaintea intrării; probabilități brute, fără costuri.",
        f"{num(timing['chosen_paths'], 0)} de traiectorii pe model (eroarea Monte Carlo ~0,9 pp pe model la p ≈ 1/3).",
    ])]
    if test:
        blocks += [("h2", "Criteriile preînregistrate (testul final, evaluat o singură dată)"), criteria_table(test)]
        if lock:
            done = completed_evaluations(lock)
            retries = len(lock["evaluations"]) - len(done)
            first = done[0] if done else lock["evaluations"][0]
            blocks.append(("p", f"Lacătul testului: evaluarea la {first['evaluated_at']} (commit {first['git_head']}); "
                                f"evaluări terminate: {len(done)}"
                                + (" — **a doua evaluare a fost forțată**" if len(done) > 1 else "")
                                + (f"; încercări oprite de o eroare înaintea rezultatelor: {retries}" if retries else "")
                                + "."))
    blocks += [("h2", "Criteriile pe dezvoltare (repetiție, nu rezultatul final)"), criteria_table(dev)]
    blocks += [("h2", f"Scorurile predictorului principal — {title_split}"),
               ("p", "Predictorul principal: mediana celor trei modele, deriva zero, fereastra de 5 ani, varianta V1, "
                     "toate familiile; rata de bază de referință vine din dezvoltare (pe familie, variantă, orizont)."),
               scores_table(main),
               ("img", fig_reliability(main, "test" if test else "dev"),
                "Diagrama de fiabilitate (benzi prin bootstrap pe clustere instrument × lună) și claritatea.")]
    blocks += [("h2", "Unde se potrivește și unde nu"),
               ("img", fig_strata(main, "test" if test else "dev"), "Realizat − prezis pe straturi (IC 95%)."),
               strata_table(main, ("toate", "familie", "regim", "tip", "regiune")),
               ("h3", "Pe ani"), strata_table(main, ("an",)),
               ("img", fig_predictors(main, "test" if test else "dev"),
                "Modelele, derivele și ferestrele (varianta V1)."),
               ("h3", "Modele, derive, ferestre, variante"), strata_table(main, ("predictor / rulare / variantă",))]
    blocks += [("h2", "Percentilele randamentului la orizont"), percentiles_table(main),
               ("img", fig_pit(main, "test" if test else "dev"), "Histograma PIT (uniformă = calibrată).")]
    mr = fig_mean_return(main, "test" if test else "dev")
    if mr:
        blocks += [("h2", "Randamentul mediu prezis față de cel realizat"), ("img", mr,
                   "Deriva istorică (singura care dă predicții diferite de zero); decile, IC prin bootstrap pe clustere.")]
    if test:
        rc = recal_table(test["dir"])
        if rc:
            blocks += [("h2", "Recalibrare opțională (potrivită pe dezvoltare, evaluată pe test)"), rc,
                       ("p", "Hărțile NU sunt aplicate în aplicație; decizia aparține autorului.")]
    blocks += [("h2", "Extra: clasificarea la pragul 1/3 (nu e metrica principală)"),
               classification_table(main["dir"])]
    blocks += [("h2", "Limite"), ("ul", [
        "**Survivorship bias:** universul e ales după componența de azi; instrumentele delistate sau prăbușite lipsesc.",
        "**Dependență:** evenimentele se suprapun în timp între instrumente și familii; intervalele folosesc bootstrap pe "
        "clustere instrument × lună, dar corelația între instrumente în aceeași lună (piața) nu e eliminată complet.",
        "**Reguli mecanice:** setup-urile utilizatorului (discreționare) pot avea altă calibrare.",
        "**Regimuri:** 2016–2026 conține o piață predominant crescătoare cu câteva crize scurte; alte regimuri pot da "
        "alte rezultate.",
        "**Orizonturi și instrumente:** doar 60 și 120 de zile, bare zilnice, long, acțiuni și ETF-uri mari.",
        "**Netestat aici:** costurile, spread-ul, finanțarea și închiderea forțată CFD, dimensionarea, dividendele în "
        "numerar, intrările short.",
        "**Intrarea la deschidere:** simularea pornește de la S0 = Open-ul zilei de intrare, dar primul pas e tratat ca "
        "o zi întreagă de volatilitate (aproximare).",
        "Nicio afirmație de tip „validat definitiv”: rezultatul spune cum s-au comportat probabilitățile pe aceste "
        "evenimente, în această perioadă.",
    ])]
    blocks += [("h2", "Abateri de la preînregistrare"), ("ul", [
        "Numărul de traiectorii: prima estimare (un singur proces, eficiență paralelă presupusă 80%) indica 5 000; "
        "măsurarea paralelă pe 400 de evenimente a arătat ~16 h pe acest procesor (i7-1255U, nuclee hibride, 15 W), "
        "deci, după aceeași regulă (cel mai mare număr care încape în ~10 h), 3 000. Decizie luată din timp, înaintea "
        "oricărei predicții folosite în rezultate.",
        "ROG.SW nu a returnat date la Yahoo (două încercări) → scos prin filtrul de date; universul final are 103 "
        "instrumente.",
    ] + ([f"Testul final a fost evaluat de {len(completed_evaluations(lock))} ori."]
         if lock and len(completed_evaluations(lock)) > 1 else [])),
               ("h2", "Paragraf propus pentru „Despre și limite” (de aprobat de autor)"), ("raw", draft(main, test))]
    blocks += [("h2", "Reproducere"), ("code", "\n".join([
        "python validation/data.py            # datele (o dată, cu rețea)",
        "python validation/events.py          # evenimentele și rezultatul real",
        "python validation/timing.py          # cronometrarea (alegerea traiectoriilor)",
        f"python validation/predict.py --paths {timing['chosen_paths']} --workers 10 --split dev",
        f"python validation/predict.py --paths {timing['chosen_paths']} --workers 10 --split test",
        "python validation/evaluate.py --split dev",
        "python validation/evaluate.py --split test --final   # O SINGURĂ DATĂ",
        "python validation/report.py",
        "python validation/run_smoke.py       # verificarea rapidă după o schimbare de model (300 de evenimente, ~1 min)",
    ]))]
    return blocks


H_LABEL = {"H60": "60 de zile", "H120": "120 de zile"}
NO_SEPARATION_AUC = 0.55  # sub acest AUC la ambele orizonturi textul spune „nu separă” (descriere, nu criteriu)
WEAK_SEPARATION_AUC = 0.60


def verdicts(res: dict) -> tuple[bool, bool, bool]:
    """(bine calibrat = C1–C3, util = C4, percentile = C5), fiecare la AMBELE orizonturi (preînregistrarea 8)."""
    crit = res["criteria"]
    return (all(c["C1"][0] and c["C2"][0] and c["C3"][0] for c in crit), all(c["C4"][0] for c in crit),
            all(c["C5"][0] for c in crit))


def separation(res: dict) -> str:
    """„none” / „weak” / „some” după AUC-ul predictorului principal (cel mai mare dintre orizonturi)."""
    a = max(res["primary"][h].get("auc", float("nan")) for h in HORIZONS)
    return "none" if a < NO_SEPARATION_AUC else "weak" if a < WEAK_SEPARATION_AUC else "some"


def summary(main: dict, test: dict | None) -> list[Block]:
    """„Pe scurt”: verdictul preînregistrat și cifrele din care vine (generat, deci textul urmează cifrele)."""
    which = "testul final (evaluat o singură dată)" if test else "dezvoltare (testul final încă neevaluat)"
    cal, useful, pctl = verdicts(main)
    p = main["primary"]
    items = [f"Rezultatele de mai jos sunt pe **{which}**: {num(main['n_events'], 0)} de evenimente pe "
             f"{main['n_instruments']} instrumente; n efectiv (clustere instrument × lună) "
             f"{num(p['H60']['n_eff'], 0)} la 60 de zile și {num(p['H120']['n_eff'], 0)} la 120 de zile.",
             f"**Bine calibrat** (C1–C3 la ambele orizonturi): {yn(cal)}. **Util** (C4: BSS > 0 față de rata de bază "
             f"din dezvoltare, la ambele orizonturi): {yn(useful)}. **Percentilele** (C5): {yn(pctl)}."]
    for h in HORIZONS:
        s = p[h]
        items.append(f"La {H_LABEL[h]}: ținta a fost atinsă întâi în {pct(s['observed'])} din cazuri, motorul a prezis "
                     f"în medie {pct(s['predicted'])} (realizat − prezis {pp(s['diff'])}, IC 95% {pp(s['diff_low'])} … "
                     f"{pp(s['diff_high'])}); stopul întâi: {pct(s['stop_observed'])} realizat față de "
                     f"{pct(s['stop_predicted'])} prezis.")
    sep = separation(main)
    sep_text = {"none": "probabilitățile nu separă evenimentele care ating ținta de cele care ating stopul",
                "weak": "probabilitățile separă slab evenimentele care ating ținta de cele care ating stopul",
                "some": "probabilitățile separă parțial evenimentele care ating ținta de cele care ating stopul"}[sep]
    sh = p["H60"]["sharpness"]
    items.append(f"Discriminarea: AUC {num(p['H60'].get('auc'), 3)} la 60 de zile și {num(p['H120'].get('auc'), 3)} la "
                 f"120 de zile (0,5 = nicio separare); 80% dintre predicții între {pct(sh['p10'])} și {pct(sh['p90'])} "
                 f"la 60 de zile; rezoluția Brier {num(p['H60']['murphy_resolution'], 4)} / "
                 f"{num(p['H120']['murphy_resolution'], 4)} față de incertitudinea "
                 f"{num(p['H60']['murphy_uncertainty'], 3)} → {sep_text}.")
    items.append(f"Scorul Brier relativ (BSS): față de rata de bază din dezvoltare {num(p['H60']['bss_base'], 3)} / "
                 f"{num(p['H120']['bss_base'], 3)}, față de raportul geometric 1/3 {num(p['H60']['bss_geo'], 3)} / "
                 f"{num(p['H120']['bss_geo'], 3)} (60 / 120 de zile; sub 0 = mai slab decât reperul).")
    pc = main["percentiles"]
    mix = pc[(pc.predictor == "amestec") & (pc.run == "w5_zero")].set_index("horizon")
    items.append("Percentilele randamentului (amestecul modelelor, deriva zero): acoperirea P5–P95 "
                 + " / ".join(f"{pct(mix.loc[h, 'coverage'])}" for h in HORIZONS) + ", peste P95 "
                 + " / ".join(f"{pct(mix.loc[h, 'above_p95'])}" for h in HORIZONS) + ", sub P5 "
                 + " / ".join(f"{pct(mix.loc[h, 'below_p5'])}" for h in HORIZONS) + ", PIT mediu "
                 + " / ".join(f"{num(mix.loc[h, 'pit_mean'], 3)}" for h in HORIZONS) + " (60 / 120 de zile).")
    return [("h2", "Pe scurt"), ("ul", items)]


def draft(main: dict, test: dict | None) -> str:
    """Paragraful propus pentru „Despre și limite” (română + engleză, de aprobat de autor), generat din cifre."""
    s = main["primary"]["H120"]
    cal, _, _ = verdicts(main)
    sep = separation(main)
    a = num(s.get("auc"), 2)
    a_en = "—" if not math.isfinite(s.get("auc", float("nan"))) else f"{s['auc']:.2f}"
    pct_en = lambda x: f"{100 * x:.1f}%"  # noqa: E731
    where = ("Pe ultimii patru ani (intrări din 01.11.2022, evaluați o singură dată)" if test
             else "Pe 2016–2022 (dezvoltare)")
    where_en = ("Over the last four years (entries from 1 Nov 2022, evaluated once)" if test
                else "Over 2016–2022 (development)")
    sep_ro = {"none": f"Probabilitățile au fost aproape aceleași pentru toate setup-urile și nu le-au deosebit pe cele "
                      f"care au atins ținta de cele care au atins stopul (AUC {a}; 0,5 = nicio separare): folosește-le "
                      "ca reper, nu ca semnal de calitate a setup-ului.",
              "weak": f"Probabilitățile au deosebit slab setup-urile care au atins ținta de cele care au atins stopul "
                      f"(AUC {a}; 0,5 = nicio separare).",
              "some": f"Probabilitățile au deosebit parțial setup-urile care au atins ținta de cele care au atins "
                      f"stopul (AUC {a}; 0,5 = nicio separare)."}[sep]
    sep_en = {"none": f"The probabilities were almost the same for every setup and did not tell apart the ones that hit "
                      f"the target from the ones that hit the stop (AUC {a_en}; 0.5 = no separation): use them as a "
                      "reference point, not as a signal of setup quality.",
              "weak": f"The probabilities separated weakly the setups that hit the target from the ones that hit the "
                      f"stop (AUC {a_en}; 0.5 = no separation).",
              "some": f"The probabilities partly separated the setups that hit the target from the ones that hit the "
                      f"stop (AUC {a_en}; 0.5 = no separation)."}[sep]
    ro = (f"> **Cât de bine prezice motorul „ținta înainte de stop”.** Am comparat probabilitățile motorului cu "
          f"rezultatul real a {num(main['n_events'], 0)} de setup-uri mecanice (long, stop / țintă la 1,5 / 3 ATR) pe "
          f"{main['n_instruments']} acțiuni și ETF-uri mari din SUA și Europa, cu parametrii estimați doar din trecut. "
          f"{where}, ținta a fost atinsă întâi în {pct(s['observed'])} din cele {num(s['n'], 0)} de setup-uri cu 120 de "
          f"zile de tranzacționare complete; "
          f"motorul, cu deriva zero, a prezis în medie {pct(s['predicted'])}. {sep_ro} Calibrarea a fost "
          f"{'în' if cal else 'în afara'} pragurilor fixate dinainte. Testul nu acoperă costurile, setup-urile "
          "discreționare, instrumentele delistate și alte perioade de piață.\n")
    en = (f"> **How well the engine predicts “target before stop”.** We compared the engine's probabilities with the "
          f"actual outcome of {main['n_events']:,} mechanical setups (long, stop / target at 1.5 / 3 ATR) on "
          f"{main['n_instruments']} large US and European stocks and ETFs, with parameters estimated from the past only. "
          f"{where_en}, the target was hit first in {pct_en(s['observed'])} of the {int(s['n']):,} setups with 120 "
          f"complete trading days; the "
          f"engine, with zero drift, predicted {pct_en(s['predicted'])} on average. {sep_en} Calibration was "
          f"{'within' if cal else 'outside'} the thresholds fixed in advance. The test does not cover costs, "
          "discretionary setups, delisted instruments or other market periods.\n")
    return ro + "\n" + en


# --------------------------------------------------------------------------- #
# Ieșiri
# --------------------------------------------------------------------------- #
def to_md(blocks: list[Block]) -> str:
    out = []
    for b in blocks:
        kind = b[0]
        if kind == "h1":
            out.append(f"# {b[1]}\n")
        elif kind == "h2":
            out.append(f"## {b[1]}\n")
        elif kind == "h3":
            out.append(f"### {b[1]}\n")
        elif kind == "p":
            out.append(f"{b[1]}\n")
        elif kind == "raw":
            out.append(b[1].rstrip() + "\n")
        elif kind == "ul":
            out.append("\n".join(f"- {x}" for x in b[1]) + "\n")
        elif kind == "code":
            out.append(f"```\n{b[1]}\n```\n")
        elif kind == "table":
            head, rows = b[1], b[2]
            out.append("| " + " | ".join(head) + " |\n|" + "---|" * len(head) + "\n"
                       + "\n".join("| " + " | ".join(r) + " |" for r in rows) + "\n")
        elif kind == "img":
            out.append(f"![{b[2]}](figures/{Path(b[1]).name})\n\n*{b[2]}*\n")
    return "\n".join(out)


def _inline(text: str) -> str:
    import re

    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
    return t


def to_html(blocks: list[Block]) -> str:
    parts = []
    for b in blocks:
        kind = b[0]
        if kind in ("h1", "h2", "h3"):
            parts.append(f"<{kind}>{_inline(b[1])}</{kind}>")
        elif kind == "p":
            parts.append(f"<p>{_inline(b[1])}</p>")
        elif kind == "raw":
            for para in b[1].strip().split("\n\n"):
                para = para.strip()
                if para.startswith("#"):
                    level = len(para) - len(para.lstrip("#"))
                    parts.append(f"<h{min(level + 1, 4)}>{_inline(para.lstrip('# '))}</h{min(level + 1, 4)}>")
                elif para.startswith("- "):
                    items = [x[2:] for x in para.split("\n") if x.startswith("- ")]
                    parts.append("<ul>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + "</ul>")
                elif para.startswith(">"):
                    parts.append(f"<blockquote>{_inline(para.lstrip('> ').replace(chr(10) + '> ', ' '))}</blockquote>")
                else:
                    parts.append(f"<p>{_inline(para)}</p>")
        elif kind == "ul":
            parts.append("<ul>" + "".join(f"<li>{_inline(x)}</li>" for x in b[1]) + "</ul>")
        elif kind == "code":
            parts.append(f"<pre>{html.escape(b[1])}</pre>")
        elif kind == "table":
            head, rows = b[1], b[2]
            parts.append("<div class='tw'><table><thead><tr>" + "".join(f"<th>{_inline(h)}</th>" for h in head)
                         + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r)
                                                           + "</tr>" for r in rows) + "</tbody></table></div>")
        elif kind == "img":
            data = base64.b64encode(Path(b[1]).read_bytes()).decode("ascii")
            parts.append(f"<figure><img src='data:image/png;base64,{data}' alt='{html.escape(b[2])}'>"
                         f"<figcaption>{_inline(b[2])}</figcaption></figure>")
    style = ("body{font-family:Segoe UI,Arial,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#222;"
             "line-height:1.45}table{border-collapse:collapse;font-size:12px;width:100%}th,td{border:1px solid #ddd;"
             "padding:4px 6px;text-align:left;vertical-align:top}th{background:#f3f5f8}.tw{overflow-x:auto}"
             "img{max-width:100%}figure{margin:12px 0}figcaption{font-size:12px;color:#555}blockquote{border-left:4px "
             "solid #1f5fa8;margin:8px 0;padding:4px 12px;background:#f6f9fd}pre{background:#f6f6f6;padding:8px;"
             "overflow-x:auto}")
    return ("<!doctype html><html lang='ro'><head><meta charset='utf-8'><meta name='viewport' "
            "content='width=device-width,initial-scale=1'><title>Validare quant_risk</title>"
            f"<style>{style}</style></head><body>" + "\n".join(parts) + "</body></html>")


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    dev = load("dev")
    if dev is None:
        raise SystemExit("lipsește validation/out/dev/metrics.json (rulează întâi evaluate.py --split dev)")
    test = load("test")
    lock_file = OUT_DIR / "final_test.lock"
    lock = json.loads(lock_file.read_text(encoding="utf-8")) if lock_file.is_file() else None
    blocks = build(dev, test, lock)
    (OUT_DIR / "VALIDARE.md").write_text(to_md(blocks), encoding="utf-8")
    (OUT_DIR / "validare.html").write_text(to_html(blocks), encoding="utf-8")
    print(f"scris: {OUT_DIR / 'VALIDARE.md'} și validare.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
