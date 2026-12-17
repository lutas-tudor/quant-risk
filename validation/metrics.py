"""Metricile validării (``PREREGISTRATION.md`` 7): funcții pure pe vectori, fără date reale (testate pe date sintetice).

Bootstrap-ul e pe CLUSTERE (instrument × lună): o reeșantionare trage clusterele cu întoarcere; vectorizat prin ponderi
multinomiale (``W @ sume_pe_cluster``).
"""

from __future__ import annotations

import hashlib
import math
from collections import OrderedDict
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import pandas as pd

EPS = 1e-4  # log-loss: probabilitățile Monte Carlo pot fi exact 0 sau 1
N_BOOT = 1000


# --------------------------------------------------------------------------- #
# Bootstrap pe clustere
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Clusters:
    codes: np.ndarray  # indicele clusterului fiecărui eveniment
    k: int
    weights: np.ndarray  # (N_BOOT, k): de câte ori apare fiecare cluster în fiecare reeșantionare

    def sums(self, x: np.ndarray) -> np.ndarray:
        """Suma lui ``x`` pe cluster (vector de lungime k)."""
        return np.bincount(self.codes, weights=np.asarray(x, dtype=float), minlength=self.k)

    def boot(self, x: np.ndarray) -> np.ndarray:
        """Suma lui ``x`` în fiecare reeșantionare (vector de lungime N_BOOT)."""
        return self.weights @ self.sums(x)

    @cached_property
    def boot_ones(self) -> np.ndarray:
        """``boot(1)`` = numărul de evenimente din fiecare reeșantionare: același la fiecare apel, deci calculat o dată
        (același calcul, aceleași valori). Doar de citit."""
        return self.boot(np.ones(self.codes.size))


#: Ultimele reeșantionări calculate (cheia = conținutul etichetelor, n_boot, seed): evaluările cer de sute de ori aceleași
#: clustere (același subset de evenimente pe fiecare prag / mod), iar ``multinomial`` pe k ~ 5 000 de clustere costă
#: ~0,2 s. Aceleași argumente → aceleași ponderi (generatorul e determinist), deci rezultatul e identic bit cu bit.
#: Puține intrări: apelurile repetate sunt consecutive, iar o intrare are ~8 · n_boot · k octeți.
_CLUSTER_CACHE: OrderedDict[tuple[str, int, int, int], Clusters] = OrderedDict()
CLUSTER_CACHE_SIZE = 4


def clusters(labels: pd.Series | np.ndarray, n_boot: int = N_BOOT, seed: int = 20261029) -> Clusters:
    """Reeșantionările pe clustere. Obiectul întors poate fi partajat între apeluri (memorizat): se citește, nu se
    modifică."""
    text = pd.Series(labels).astype(str)
    # ``tolist`` = aceleași șiruri ca iterarea seriei, convertite o dată de pyarrow (iterarea crea un scalar pe element)
    key = (hashlib.sha256("\x1f".join(text.tolist()).encode("utf-8")).hexdigest(), len(text), n_boot, seed)
    hit = _CLUSTER_CACHE.get(key)
    if hit is not None:
        _CLUSTER_CACHE.move_to_end(key)
        return hit
    codes, uniq = pd.factorize(text)
    k = len(uniq)
    rng = np.random.default_rng(seed)
    weights = rng.multinomial(k, np.full(k, 1.0 / k), size=n_boot).astype(float)
    out = Clusters(np.asarray(codes), k, weights)
    _CLUSTER_CACHE[key] = out
    while len(_CLUSTER_CACHE) > CLUSTER_CACHE_SIZE:
        _CLUSTER_CACHE.popitem(last=False)
    return out


def ci(samples: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    s = np.asarray(samples, dtype=float)
    s = s[np.isfinite(s)]
    if not s.size:
        return (math.nan, math.nan)
    a = (1 - level) / 2 * 100
    return float(np.percentile(s, a)), float(np.percentile(s, 100 - a))


def n_effective(y: np.ndarray, cl: Clusters, boot_y: np.ndarray | None = None,
                boot_n: np.ndarray | None = None) -> float:
    """n × Var_iid(medie) / Var_cluster(medie) pentru frecvența realizată (dimensiunea efectivă a eșantionului).

    ``boot_y`` / ``boot_n`` = ``cl.boot(y)`` / ``cl.boot(1)`` deja calculate de apelant (aceleași valori, fără a le
    recalcula)."""
    y = np.asarray(y, dtype=float)
    n = y.size
    p = y.mean()
    var_iid = p * (1 - p) / n
    means = (cl.boot(y) if boot_y is None else boot_y) / (cl.boot_ones if boot_n is None else boot_n)
    var_cl = float(np.var(means, ddof=1))
    return float(min(n, n * var_iid / var_cl)) if var_cl > 0 else float(n)  # zgomotul bootstrap-ului poate da > n


# --------------------------------------------------------------------------- #
# Probabilități binare
# --------------------------------------------------------------------------- #
def brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((np.asarray(p, float) - np.asarray(y, float)) ** 2))


def log_loss(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(np.asarray(p, float), EPS, 1 - EPS)
    y = np.asarray(y, float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def bin_edges(p: np.ndarray, kind: str, n_bins: int = 10) -> np.ndarray:
    """Marginile intervalelor: ``equal`` (0…1 în pași egali) sau ``decile`` (cuantilele predicțiilor)."""
    if kind == "equal":
        return np.linspace(0.0, 1.0, n_bins + 1)
    edges = np.unique(np.quantile(np.asarray(p, float), np.linspace(0, 1, n_bins + 1)))
    edges[0], edges[-1] = 0.0, 1.0
    return edges


def assign(p: np.ndarray, edges: np.ndarray) -> np.ndarray:
    return np.clip(np.searchsorted(edges, np.asarray(p, float), side="right") - 1, 0, len(edges) - 2)


def murphy(p: np.ndarray, y: np.ndarray, n_bins: int = 10) -> dict[str, float]:
    """Descompunerea Murphy pe intervale egale: Brier ≈ fiabilitate − rezoluție + incertitudine (+ rest în interval)."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    b = assign(p, bin_edges(p, "equal", n_bins))
    n, obar = y.size, y.mean()
    rel = res = 0.0
    for k in np.unique(b):
        m = b == k
        nk = m.sum()
        rel += nk / n * (p[m].mean() - y[m].mean()) ** 2
        res += nk / n * (y[m].mean() - obar) ** 2
    unc = obar * (1 - obar)
    bs = brier(p, y)
    return {"brier": bs, "reliability": float(rel), "resolution": float(res), "uncertainty": float(unc),
            "within_bin": float(bs - (rel - res + unc))}


def ece(p: np.ndarray, y: np.ndarray, n_bins: int = 10) -> float:
    p, y = np.asarray(p, float), np.asarray(y, float)
    b = assign(p, bin_edges(p, "equal", n_bins))
    return float(sum((b == k).sum() / y.size * abs(p[b == k].mean() - y[b == k].mean()) for k in np.unique(b)))


def reliability(p: np.ndarray, y: np.ndarray, cl: Clusters, kind: str = "decile", n_bins: int = 10) -> pd.DataFrame:
    """Diagrama de fiabilitate: pe interval, predicția medie, frecvența realizată și banda de 95% (bootstrap pe
    clustere al frecvenței realizate din interval)."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    edges = bin_edges(p, kind, n_bins)
    b = assign(p, edges)
    rows = []
    for k in range(len(edges) - 1):
        m = b == k
        if not m.any():
            continue
        boot_n, boot_y = cl.boot(m.astype(float)), cl.boot(np.where(m, y, 0.0))
        with np.errstate(invalid="ignore", divide="ignore"):
            freq = boot_y / boot_n
        lo, hi = ci(freq)
        rows.append({"bin": k, "lo_edge": edges[k], "hi_edge": edges[k + 1], "n": int(m.sum()),
                     "mean_pred": float(p[m].mean()), "observed": float(y[m].mean()), "ci_low": lo, "ci_high": hi})
    return pd.DataFrame(rows)


def calibration_line(p: np.ndarray, y: np.ndarray, groups: np.ndarray) -> dict[str, float]:
    """Panta și interceptul de calibrare: logistică y ~ a + b·logit(p) (panta) și y ~ a + offset(logit p) (interceptul
    cu panta fixată la 1); intervale de 95% cu erori robuste pe clustere."""
    import statsmodels.api as sm

    p = np.clip(np.asarray(p, float), EPS, 1 - EPS)
    y = np.asarray(y, float)
    x = np.log(p / (1 - p))
    codes = pd.factorize(pd.Series(groups).astype(str))[0]
    out: dict[str, float] = {}
    try:
        fit = sm.GLM(y, sm.add_constant(x), family=sm.families.Binomial()).fit(cov_type="cluster",
                                                                              cov_kwds={"groups": codes})
        b, ci_ab = fit.params[1], fit.conf_int()
        out.update(slope=float(b), slope_low=float(ci_ab[1][0]), slope_high=float(ci_ab[1][1]))
        fit0 = sm.GLM(y, np.ones((y.size, 1)), family=sm.families.Binomial(), offset=x).fit(
            cov_type="cluster", cov_kwds={"groups": codes})
        out.update(intercept=float(fit0.params[0]), intercept_low=float(fit0.conf_int()[0][0]),
                   intercept_high=float(fit0.conf_int()[0][1]))
    except Exception:  # noqa: BLE001 - o regresie care nu converge nu oprește raportul
        out.update(slope=math.nan, slope_low=math.nan, slope_high=math.nan, intercept=math.nan,
                   intercept_low=math.nan, intercept_high=math.nan)
    return out


def skill(p: np.ndarray, y: np.ndarray, ref: np.ndarray, cl: Clusters) -> dict[str, float]:
    """Brier skill score față de predicția de referință ``ref`` (vector), cu IC prin bootstrap pe clustere."""
    se, se_ref = (np.asarray(p, float) - y) ** 2, (np.asarray(ref, float) - y) ** 2
    bss = 1 - se.mean() / se_ref.mean()
    boot = 1 - cl.boot(se) / cl.boot(se_ref)
    lo, hi = ci(boot)
    return {"bss": float(bss), "bss_low": lo, "bss_high": hi}


def calibration_in_the_large(p: np.ndarray, y: np.ndarray, cl: Clusters) -> dict[str, float]:
    """Frecvența realizată − predicția medie, cu IC prin bootstrap pe clustere."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    n = cl.boot(np.ones(y.size))
    diff = (cl.boot(y) - cl.boot(p)) / n
    lo, hi = ci(diff)
    return {"observed": float(y.mean()), "predicted": float(p.mean()), "diff": float(y.mean() - p.mean()),
            "diff_low": lo, "diff_high": hi}


def sharpness(p: np.ndarray, n_bins: int = 50) -> dict[str, object]:
    p = np.asarray(p, float)
    counts, edges = np.histogram(p, bins=n_bins, range=(0, 1))
    return {"std": float(p.std()), "p10": float(np.percentile(p, 10)), "p90": float(np.percentile(p, 90)),
            "counts": counts.tolist(), "edges": edges.tolist()}


def classification(p: np.ndarray, y: np.ndarray, threshold: float) -> dict[str, float]:
    p, y = np.asarray(p, float), np.asarray(y, bool)
    pred = p >= threshold
    tp, fp = int((pred & y).sum()), int((pred & ~y).sum())
    fn, tn = int((~pred & y).sum()), int((~pred & ~y).sum())
    n = y.size
    return {"threshold": threshold, "tp": tp, "fp": fp, "fn": fn, "tn": tn, "accuracy": (tp + tn) / n,
            "precision": tp / (tp + fp) if tp + fp else math.nan, "recall": tp / (tp + fn) if tp + fn else math.nan,
            "base_rate": float(y.mean()), "share_positive": float(pred.mean())}


def auc(p: np.ndarray, y: np.ndarray) -> float:
    """Aria sub curba ROC (Mann-Whitney, ranguri medii la egalități): 0,5 = predicțiile nu ordonează deloc rezultatele.
    Informativă, în afara criteriilor preînregistrate (adăugată la diagnosticul dezvoltării)."""
    from scipy.stats import rankdata

    p, y = np.asarray(p, float), np.asarray(y, float)
    n1 = float(y.sum())
    n0 = float(y.size) - n1
    if n1 == 0 or n0 == 0:
        return math.nan
    r = rankdata(p)
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def multiclass_brier(p_target: np.ndarray, p_stop: np.ndarray, outcome: np.ndarray) -> float:
    """Brier pentru cele trei rezultate (ținta întâi / stopul întâi / niciunul), suma pe clase, media pe evenimente."""
    pt, ps = np.asarray(p_target, float), np.asarray(p_stop, float)
    pn = np.clip(1 - pt - ps, 0, 1)
    o = np.asarray(outcome)
    return float(np.mean((pt - (o == "target")) ** 2 + (ps - (o == "stop")) ** 2 + (pn - (o == "neither")) ** 2))


def binary_summary(p: np.ndarray, y: np.ndarray, groups: np.ndarray, base_ref: np.ndarray, cl: Clusters | None = None,
                   geometric: float = 1 / 3) -> dict[str, float]:
    """Setul de metrici pentru un strat (fără diagrame)."""
    cl = cl or clusters(groups)
    out: dict[str, float] = {"n": float(len(y)), "n_eff": n_effective(y, cl)}
    out.update(calibration_in_the_large(p, y, cl))
    out.update({f"murphy_{k}": v for k, v in murphy(p, y).items()})
    out["ece"] = ece(p, y)
    out["log_loss"] = log_loss(p, y)
    out["auc"] = auc(p, y)
    refs = {"base": base_ref, "geo": np.full(len(y), geometric),
            "own": np.full(len(y), float(np.mean(y)))}  # own = rata de bază a eșantionului evaluat (informativ)
    for tag, ref in refs.items():  # bss_<tag>, bss_<tag>_low, bss_<tag>_high
        out.update({k.replace("bss", f"bss_{tag}", 1): v for k, v in skill(p, y, ref, cl).items()})
    out.update(calibration_line(p, y, groups))
    return out


# --------------------------------------------------------------------------- #
# Percentile și randamente
# --------------------------------------------------------------------------- #
def coverage(p5: np.ndarray, p95: np.ndarray, r: np.ndarray, cl: Clusters) -> dict[str, float]:
    inside = ((np.asarray(r) >= np.asarray(p5)) & (np.asarray(r) <= np.asarray(p95))).astype(float)
    above = (np.asarray(r) > np.asarray(p95)).astype(float)
    below = (np.asarray(r) < np.asarray(p5)).astype(float)
    n = cl.boot(np.ones(inside.size))
    lo, hi = ci(cl.boot(inside) / n)
    return {"coverage": float(inside.mean()), "coverage_low": lo, "coverage_high": hi,
            "above_p95": float(above.mean()), "below_p5": float(below.mean())}


def pit_summary(pit: np.ndarray, cl: Clusters, n_bins: int = 10) -> dict[str, object]:
    pit = np.asarray(pit, float)
    n = cl.boot(np.ones(pit.size))
    lo, hi = ci(cl.boot(pit) / n)
    counts, _ = np.histogram(pit, bins=n_bins, range=(0, 1))
    return {"pit_mean": float(pit.mean()), "pit_low": lo, "pit_high": hi, "pit_counts": counts.tolist()}


def mean_return_table(pred: np.ndarray, real: np.ndarray, cl: Clusters, n_bins: int = 10) -> pd.DataFrame:
    """Randamentul mediu prezis vs realizat pe decile ale predicției (IC prin bootstrap pe clustere)."""
    pred, real = np.asarray(pred, float), np.asarray(real, float)
    edges = np.unique(np.quantile(pred, np.linspace(0, 1, n_bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    b = np.clip(np.searchsorted(edges, pred, side="right") - 1, 0, len(edges) - 2)
    rows = []
    for k in range(len(edges) - 1):
        m = b == k
        if not m.any():
            continue
        boot = cl.boot(np.where(m, real, 0.0)) / cl.boot(m.astype(float))
        lo, hi = ci(boot)
        rows.append({"bin": k, "n": int(m.sum()), "predicted": float(pred[m].mean()), "realized": float(real[m].mean()),
                     "ci_low": lo, "ci_high": hi})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Recalibrare (potrivită pe dezvoltare, aplicată pe test)
# --------------------------------------------------------------------------- #
def fit_isotonic(p: np.ndarray, y: np.ndarray):  # type: ignore[no-untyped-def]
    """Harta izotonică (PAV, ``scipy.optimize.isotonic_regression``): funcție p → p recalibrat (interpolare liniară)."""
    from scipy.optimize import isotonic_regression

    order = np.argsort(np.asarray(p, float))
    xs, ys = np.asarray(p, float)[order], np.asarray(y, float)[order]
    fitted = isotonic_regression(ys).x
    by_x = pd.Series(fitted).groupby(xs).mean()  # predicțiile egale primesc aceeași valoare
    ux, uy = by_x.index.to_numpy(dtype=float), by_x.to_numpy(dtype=float)
    return lambda q: np.interp(np.asarray(q, float), ux, uy)


def fit_platt(p: np.ndarray, y: np.ndarray):  # type: ignore[no-untyped-def]
    """Platt: logistică y ~ a + b·logit(p), aplicată ca funcție p → p recalibrat."""
    import statsmodels.api as sm

    pc = np.clip(np.asarray(p, float), EPS, 1 - EPS)
    x = np.log(pc / (1 - pc))
    a, b = sm.GLM(np.asarray(y, float), sm.add_constant(x), family=sm.families.Binomial()).fit().params

    def apply(q):  # type: ignore[no-untyped-def]
        qc = np.clip(np.asarray(q, float), EPS, 1 - EPS)
        return 1 / (1 + np.exp(-(a + b * np.log(qc / (1 - qc)))))

    apply.params = (float(a), float(b))  # type: ignore[attr-defined]
    return apply
