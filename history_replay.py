"""history_replay.py — același setup (țintă +X%, stop −Y%, orizont H bare) rejucat pe istoricul real.

Pentru fiecare bară din istoric ca intrare (la închidere, din ``step`` în ``step`` bare), se urmăresc barele
următoare: pe închideri, ieșire la PRIMA închidere dincolo de țintă sau stop (gap-ul se plătește integral); intraday, vezi
mai jos; altfel la expirarea
orizontului de ``H`` bare. Execuția folosește exact funcția din simulare (:func:`instrument.execute_paths`): regula de
ieșire, costurile, finanțarea și închiderea forțată la CFD sunt aceleași ca în cifrele simulate.

Convenții și limite:

* grila de intrări e ancorată la cea mai recentă intrare cu fereastră completă; intrările din ultimele ``H`` bare
  nu au fereastră completă și NU sunt incluse (altfel s-ar număra doar ieșirile rapide — deplasare sistematică);
* randamente ca fracții, drawdown NEGATIV (măsurat pe închideri, de la intrare până la ieșire);
* intrările vecine se suprapun (aceleași zile apar în multe ferestre), deci nu sunt observații independente; numărul
  de intrări non-suprapuse (distanță ≥ ``H`` bare) e raportat ca verificare. Nu se calculează intervale de încredere;
* prețurile sunt cele ajustate (``Adj Close``): randamentele includ dividendele, ca în simulare.

Modul ``intraday`` (``levels_mode``) folosește High/Low/Open reale ale fiecărei bare, ajustate cu factorul
Adj Close / Close: stopul e atins dacă Low ≤ stop, ținta dacă High ≥ țintă. Dacă bara DESCHIDE dincolo de nivel
(Open ≤ stop sau Open ≥ țintă) ieșirea e la Open (gap), altfel exact la nivel; execuția reală (alunecarea) poate fi
mai rea. Dacă ambele niveluri sunt atinse în aceeași bară, ordinea nu se cunoaște: stopul e considerat primul
(conservator), iar cazurile sunt numărate („ambigue”). Fără High/Low reale (ex. date doar cu închideri), modul
intraday coincide cu cel pe închideri și rezultatul o spune.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Sequence

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

import display_currency as dcur
import levels_text
from instrument import (
    EXIT_CLOSEOUT,
    EXIT_HORIZON,
    EXIT_STOP,
    EXIT_TARGET,
    ExecutionPlan,
    InstrumentConfig,
    execute_paths,
    fmt_pct,
)
from simulation import MODEL_ORDER, SimulationReport
import simulation
from i18n import lazy_texts, num, t as _t

DEFAULT_STEP = 5
#: Sub-perioadele raportate: (etichetă, ani înapoi de la ultima dată a datelor; ``None`` = tot istoricul).
#: Etichetele sunt identificatori (la fel în orice limbă); textul afișat vine din :func:`period_label`.
REPLAY_PERIODS: tuple[tuple[str, float | None], ...] = (
    ("3y", 3.0),
    ("5y", 5.0),
    ("all", None),
)
FULL_HISTORY = "all"
OUTCOMES: tuple[str, ...] = ("target", "stop", "expired")


def period_label(label: str) -> str:
    """„ultimii 3 ani” / „ultimii 5 ani” / „tot istoricul” în limba curentă (o etichetă proprie rămâne cum e)."""
    return _t(f"history_replay.period.{label}") if label in ("3y", "5y", "all") else label


def outcome_labels() -> dict[str, str]:
    """Rezultatele rejucării (țintă / stop / expirat), în limba curentă."""
    return {o: _t(f"history_replay.outcome.{o}") for o in OUTCOMES}
#: Sub această diferență (fracție = puncte procentuale / 100) simularea și istoricul sunt descrise ca „apropiate”.
CLOSE_PP = 0.02


@dataclass(frozen=True)
class ReplaySetup:
    """Setup-ul rejucat: niveluri relative la prețul de intrare și orizontul în bare.

    Attributes:
        target_pct: Ținta ca fracție peste prețul de intrare (0.20 = +20%).
        stop_pct: Stopul ca fracție sub prețul de intrare (0.10 = −10%).
        horizon_bars: Orizontul maxim ``H`` (bare).
        step: Distanța dintre două intrări consecutive (bare).
        horizon_label: Eticheta orizontului simulat corespunzător (ex. ``"1y"``), pentru comparație.
    """

    target_pct: float
    stop_pct: float
    horizon_bars: int
    step: int = DEFAULT_STEP
    horizon_label: str | None = None

    def __post_init__(self) -> None:
        if not (math.isfinite(self.target_pct) and self.target_pct > 0):
            raise ValueError(_t("history_replay.check.target_pct_trebuie"))
        if not (math.isfinite(self.stop_pct) and 0 < self.stop_pct < 1):
            raise ValueError(_t("history_replay.check.stop_pct_trebuie"))
        if self.horizon_bars < 1:
            raise ValueError(_t("history_replay.check.horizon_bars_trebuie"))
        if self.step < 1:
            raise ValueError(_t("history_replay.check.step_trebuie_sa"))

    @classmethod
    def from_levels(
        cls,
        spot: float,
        target: float,
        stop: float,
        horizon_bars: int,
        step: int = DEFAULT_STEP,
        horizon_label: str | None = None,
    ) -> ReplaySetup:
        """Niveluri absolute → fracții față de ultimul preț (aceeași unitate pentru toate trei).

        Raises:
            ValueError: ținta nu e peste preț sau stopul nu e sub preț (setup-ul nu se poate rejuca).
        """
        if not (math.isfinite(spot) and spot > 0):
            raise ValueError(_t("history_replay.from_levels.pretul_de_referinta"))
        if target <= spot:
            raise ValueError(_t("history_replay.from_levels.tinta_nu_este", target=target, spot=spot))
        if stop >= spot:
            raise ValueError(_t("history_replay.from_levels.stopul_nu_este", stop=stop, spot=spot))
        return cls(target / spot - 1, 1 - stop / spot, horizon_bars, step, horizon_label)

    @property
    def target_ratio(self) -> float:
        return 1 + self.target_pct

    @property
    def stop_ratio(self) -> float:
        return 1 - self.stop_pct

    def describe(self) -> str:
        label = f" ({self.horizon_label})" if self.horizon_label else ""
        return (_t("history_replay.describe.tinta_stop_fata", p1=self.target_pct * 100, p2=self.stop_pct * 100,
                   horizon_bars=self.horizon_bars, label=label, step=self.step))


@dataclass(frozen=True)
class NetStats:
    """Randamentul net (după costuri) al aceluiași setup, pe capitalul contului."""

    instrument_label: str
    capital: float
    median: float
    mean: float
    p_loss: float
    p_closeout: float | None
    mean_financing: float | None


@dataclass(frozen=True)
class OutcomeStats:
    """Rezultatele pe o sub-perioadă (după data intrării). Câmpurile sunt ``None`` dacă nu există intrări.

    Attributes:
        n / n_independent: Intrări (toate / non-suprapuse, distanță ≥ H bare).
        p_target / p_stop / p_expired: Frecvența primului rezultat (brut, fără costuri).
        independent: Aceleași frecvențe pe intrările non-suprapuse (verificare).
        median_bars_target / median_bars_stop: Bare până la rezultat (mediană), doar pe intrările cu acel rezultat.
        stop_exit_return_median: Randamentul median la ieșirea pe stop (sub −stop dacă au fost gap-uri).
        expiry_return_median / expiry_return_mean: Randamentul la expirare, pe intrările expirate.
        mdd_median / mdd_p5: Drawdown-ul maxim pe parcurs (NEGATIV); P5 = cele mai rele 5%.
        net: Randamentul net (cu instrumentul și costurile analizei), dacă există un plan.
    """

    label: str
    first_entry: pd.Timestamp | None
    last_entry: pd.Timestamp | None
    n: int
    n_independent: int
    p_target: float | None = None
    p_stop: float | None = None
    p_expired: float | None = None
    independent: tuple[float, float, float] | None = None
    median_bars_target: float | None = None
    median_bars_stop: float | None = None
    stop_exit_return_median: float | None = None
    expiry_return_median: float | None = None
    expiry_return_mean: float | None = None
    mdd_median: float | None = None
    mdd_p5: float | None = None
    net: NetStats | None = None
    n_ambiguous: int = 0  # intraday: ieșiri pe stop în bare care au atins și ținta (ordine necunoscută)
    n_gap: int = 0  # intraday: ieșiri la Open, cu bara deschisă dincolo de nivel


@dataclass(frozen=True)
class RecentStats:
    """Intrările din ultimele H bare (fără fereastră completă), verificate pe datele EXISTENTE cu aceeași metodă.

    NU se amestecă în statisticile principale: rezolvate sunt până acum doar intrările care au atins repede un nivel
    (ceea ce favorizează nivelul mai apropiat de intrare), iar cele încă deschise nu au un rezultat final.

    Attributes:
        n: Intrări (aceeași grilă ca rejucarea, continuată după ultima intrare cu fereastră completă).
        n_target / n_stop / n_open: Rezolvate la țintă, rezolvate la stop, încă deschise (niciun nivel atins).
        open_return_median: Randamentul curent median al celor deschise (ultima închidere / prețul de intrare − 1).
        min_bars / max_bars: Barele disponibile după intrare (cea mai recentă / cea mai veche intrare).
        levels_mode: Metoda cu care au fost verificate (aceeași ca rejucarea principală).
    """

    n: int
    first_entry: pd.Timestamp | None = None
    last_entry: pd.Timestamp | None = None
    n_target: int = 0
    n_stop: int = 0
    n_open: int = 0
    open_return_median: float | None = None
    min_bars: int = 0
    max_bars: int = 0
    levels_mode: str = "close"


@dataclass(frozen=True)
class ReplayResult:
    """Rejucarea completă. Dacă ``message`` e setat, rejucarea nu a putut fi făcută (motivul e în mesaj)."""

    setup: ReplaySetup | None
    n_bars: int
    data_start: pd.Timestamp | None
    data_end: pd.Timestamp | None
    periods: tuple[OutcomeStats, ...] = ()
    by_year: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=list(OUTCOMES)), repr=False)
    bars_to_target: np.ndarray = field(default_factory=lambda: np.array([], dtype=int), repr=False)
    bars_to_stop: np.ndarray = field(default_factory=lambda: np.array([], dtype=int), repr=False)
    message: str | None = None
    warnings: tuple[str, ...] = ()
    levels_mode: str = "close"
    recent: RecentStats | None = None
    #: Misiunea 40 (E4, F8): „unadjusted” = prețurile n-au coloana Adj Close (CSV), deci nu sunt ajustate cu dividendele.
    prices: str = "adjusted"

    @property
    def ok(self) -> bool:
        return self.message is None and any(p.n for p in self.periods)

    def period(self, label: str) -> OutcomeStats | None:
        """Sub-perioada după identificator („3y”, „5y”, „all”) sau după eticheta afișată („ultimii 3 ani”)."""
        return next((p for p in self.periods if label in (p.label, period_label(p.label))), None)

    @property
    def full(self) -> OutcomeStats | None:
        return self.period(FULL_HISTORY)


def _independent_mask(positions: np.ndarray, gap: int) -> np.ndarray:
    """Selecție greedy (de la cea mai veche): păstrează o intrare dacă e la ≥ ``gap`` bare de ultima păstrată."""
    keep = np.zeros(positions.size, dtype=bool)
    last = -math.inf
    for k, pos in enumerate(positions):
        if pos - last >= gap:
            keep[k] = True
            last = pos
    return keep


def _median(x: np.ndarray) -> float | None:
    return float(np.median(x)) if x.size else None


def _freqs(codes: np.ndarray) -> tuple[float, float, float]:
    return (float((codes == EXIT_TARGET).mean()), float((codes == EXIT_STOP).mean()),
            float((codes == EXIT_HORIZON).mean()))


def replay(
    close: pd.Series,
    setup: ReplaySetup,
    *,
    plan: ExecutionPlan | None = None,
    periods_per_year: int = 252,
    periods: Sequence[tuple[str, float | None]] = REPLAY_PERIODS,
    ohlc: pd.DataFrame | None = None,
    levels_mode: str = "close",
) -> ReplayResult:
    """Rejucă setup-ul pe ``close`` (prețuri ajustate, ordonate în timp).

    Args:
        close: Seria de închideri.
        ohlc: Datele brute cu ``Open``/``High``/``Low``/``Close`` (și ``Adj Close``), pentru ``levels_mode="intraday"``.
        levels_mode: ``close`` (nivelurile doar pe închideri) sau ``intraday`` (High/Low/Open, vezi docstring-ul modulului).
        setup: Nivelurile relative și orizontul.
        plan: Planul de execuție al analizei (instrument, capital, cantitate) pentru randamentul net; nivelurile lui
            sunt înlocuite cu cele din ``setup``. ``None`` = doar rezultate brute.
        periods_per_year: Bare pe an (pentru planul brut; finanțarea folosește ``plan.periods_per_year``).
        periods: Sub-perioadele raportate.

    Returns:
        ``ReplayResult``; cu istoric prea scurt, ``message`` explică motivul (fără excepție).
    """
    s = pd.Series(close, dtype=float)
    if not s.index.is_monotonic_increasing or s.index.has_duplicates:  # ordinea în timp e esențială aici
        s = s[~s.index.duplicated(keep="last")].sort_index()
    values = s.to_numpy()
    valid = np.isfinite(values) & (values > 0)
    warnings: list[str] = []
    if not valid.all():
        warnings.append(_t("history_replay.replay.preturi_lipsa_sau", int=int((~valid).sum())))
        s = s[valid]
    index = pd.DatetimeIndex(s.index)
    if index.tz is not None:
        index = index.tz_localize(None)
    h = setup.horizon_bars
    n_bars = len(s)
    if n_bars < h + 1:
        return ReplayResult(
            setup, n_bars, index[0] if n_bars else None, index[-1] if n_bars else None,
            message=(_t("history_replay.replay.istoric_prea_scurt", n_bars=n_bars, p1=h + 1, h=h)),
            warnings=tuple(warnings),
        )

    c = s.to_numpy()
    last_entry = n_bars - 1 - h
    entries = np.arange(last_entry, -1, -setup.step)[::-1]  # ancorat la cea mai recentă intrare completă
    windows = sliding_window_view(c, h + 1)[entries]
    ratio = windows[:, 1:] / windows[:, :1]

    touch, ambiguous, gap = None, None, None
    bars_ohlc = None
    mode = levels_mode
    if levels_mode == "intraday":
        bars_ohlc = _adjusted_ohlc(ohlc, s.index)
        if bars_ohlc is None:
            warnings.append(_t("history_replay.replay.datele_nu_au"))
            mode = "close"
        else:
            touch, ambiguous, gap = _intraday_touch(bars_ohlc, entries, h, windows[:, :1], setup)
    gross_plan = ExecutionPlan(InstrumentConfig("shares"), capital=1.0, units=1.0, spot=1.0,
                               target_ratio=setup.target_ratio, stop_ratio=setup.stop_ratio,
                               periods_per_year=periods_per_year)
    gross = execute_paths(ratio, gross_plan, {"H": h}, touch)["H"]
    code, bars, exit_ratio = gross["exit_code"], gross["bars_held"], gross["exit_ratio"]
    rows = np.arange(entries.size)
    at_exit = bars - 1
    amb_exit = (ambiguous[rows, at_exit] & (code == EXIT_STOP)) if ambiguous is not None else np.zeros(entries.size, bool)
    gap_exit = (gap[rows, at_exit] & ((code == EXIT_STOP) | (code == EXIT_TARGET))) if gap is not None \
        else np.zeros(entries.size, bool)

    # drawdown maxim pe parcurs, de la intrare până la ieșire inclusiv
    running_max = np.maximum.accumulate(np.hstack([np.ones((entries.size, 1)), ratio]), axis=1)[:, 1:]
    dd = ratio / running_max - 1
    dd[np.arange(h)[None, :] >= bars[:, None]] = 0.0
    mdd = np.minimum(dd.min(axis=1), 0.0)

    net = None
    net_plan = None
    if plan is not None:
        net_plan = replace(plan, target_ratio=setup.target_ratio, stop_ratio=setup.stop_ratio)
        net = execute_paths(ratio, net_plan, {"H": h}, touch)["H"]

    entry_dates = index[entries]
    end = index[-1]
    stats = []
    for label, years in periods:
        if years is None:
            mask = np.ones(entries.size, dtype=bool)
        else:
            mask = np.asarray(entry_dates >= end - pd.Timedelta(days=round(years * 365.25)))
        st = _period_stats(label, mask, entries, entry_dates, code, bars, exit_ratio, mdd, net, net_plan, h)
        stats.append(replace(st, n_ambiguous=int(amb_exit[mask].sum()), n_gap=int(gap_exit[mask].sum())))

    years_idx = entry_dates.year
    by_year = pd.DataFrame(
        {name: pd.Series(code == value).groupby(years_idx).sum().astype(int)
         for name, value in (("target", EXIT_TARGET), ("stop", EXIT_STOP), ("expired", EXIT_HORIZON))}
    )
    by_year.index.name = "an"
    recent = _recent_entries(c, index, last_entry, setup, bars_ohlc if mode == "intraday" else None, mode,
                             periods_per_year)
    return ReplayResult(
        setup=setup, n_bars=n_bars, data_start=index[0], data_end=end, periods=tuple(stats), by_year=by_year,
        bars_to_target=bars[code == EXIT_TARGET].copy(), bars_to_stop=bars[code == EXIT_STOP].copy(),
        warnings=tuple(warnings), levels_mode=mode, recent=recent,
    )


def _recent_entries(c: np.ndarray, index: pd.Index, last_entry: int, setup: ReplaySetup,
                    bars_ohlc: dict[str, np.ndarray] | None, mode: str, periods_per_year: int) -> RecentStats:
    """Intrările de după ultima fereastră completă (aceeași grilă), cu barele disponibile până la ultima închidere.

    Fiecare intrare e executată ca în rejucarea principală (``execute_paths``, aceeași metodă a nivelurilor), dar cu
    orizontul = barele existente: ieșirea la țintă/stop = rezolvată; altfel = încă deschisă (fără rezultat final).
    """
    n_bars = c.size
    positions = np.arange(last_entry + setup.step, n_bars - 1, setup.step)
    if positions.size == 0:
        return RecentStats(0, levels_mode=mode)
    plan = ExecutionPlan(InstrumentConfig("shares"), capital=1.0, units=1.0, spot=1.0,
                         target_ratio=setup.target_ratio, stop_ratio=setup.stop_ratio, periods_per_year=periods_per_year)
    codes, open_returns = [], []
    for e in positions:
        steps = n_bars - 1 - int(e)
        ratio = (c[e + 1:] / c[e])[None, :]
        touch = None
        if bars_ohlc is not None:
            o, hi, lo = (bars_ohlc[k][e + 1:][None, :] / c[e] for k in ("open", "high", "low"))
            touch, _, _ = _touch_from_ratios(o, hi, lo, setup)
        code = int(execute_paths(ratio, plan, {"H": steps}, touch)["H"]["exit_code"][0])
        codes.append(code)
        if code not in (EXIT_TARGET, EXIT_STOP):
            open_returns.append(c[-1] / c[e] - 1)
    codes_arr = np.array(codes)
    return RecentStats(
        n=int(positions.size), first_entry=index[positions[0]], last_entry=index[positions[-1]],
        n_target=int((codes_arr == EXIT_TARGET).sum()), n_stop=int((codes_arr == EXIT_STOP).sum()),
        n_open=len(open_returns), open_return_median=float(np.median(open_returns)) if open_returns else None,
        min_bars=int(n_bars - 1 - positions[-1]), max_bars=int(n_bars - 1 - positions[0]), levels_mode=mode,
    )


def _adjusted_ohlc(ohlc: pd.DataFrame | None, index: pd.Index) -> dict[str, np.ndarray] | None:
    """Open/High/Low ajustate cu factorul Adj Close / Close, aliniate la ``index``; ``None`` fără High/Low reale."""
    if ohlc is None:
        return None
    cols = {c.lower(): c for c in ohlc.columns}
    if not {"open", "high", "low", "close"} <= set(cols):
        return None
    frame = ohlc[~ohlc.index.duplicated(keep="last")].sort_index().reindex(index)
    close_raw = frame[cols["close"]].to_numpy(dtype=float)
    adj = frame[cols["adj close"]].to_numpy(dtype=float) if "adj close" in cols else close_raw
    with np.errstate(invalid="ignore", divide="ignore"):
        factor = np.where(close_raw > 0, adj / close_raw, np.nan)
    out = {k: frame[cols[k]].to_numpy(dtype=float) * factor for k in ("open", "high", "low")}
    high, low = out["high"], out["low"]
    if not np.isfinite(high).any() or not (np.nan_to_num(high - low) > 1e-12 * np.nan_to_num(np.abs(adj))).any():
        return None  # High = Low = Close peste tot: nu există informație intraday
    close_adj = np.where(np.isfinite(adj), adj, np.nan)
    # bare fără OHLC valide: se comportă ca pe închideri (High = Low = Open = Close)
    for k in ("open", "high", "low"):
        out[k] = np.where(np.isfinite(out[k]) & (out[k] > 0), out[k], close_adj)
    out["high"] = np.maximum(out["high"], close_adj)
    out["low"] = np.minimum(out["low"], close_adj)
    return out


def _intraday_touch(bars: dict[str, np.ndarray], entries: np.ndarray, h: int, entry_close: np.ndarray,
                    setup: ReplaySetup) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray]:
    """Atingerile intraday pe ferestrele de intrare: (touch pentru ``execute_paths``, bare ambigue, bare cu gap)."""
    def win(x: np.ndarray) -> np.ndarray:
        return sliding_window_view(x, h + 1)[entries][:, 1:] / entry_close

    return _touch_from_ratios(win(bars["open"]), win(bars["high"]), win(bars["low"]), setup)


def _touch_from_ratios(o: np.ndarray, hi: np.ndarray, lo: np.ndarray, setup: ReplaySetup
                       ) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray]:
    """Atingerile din Open/High/Low (ca rapoarte față de prețul de intrare): gap la Open, ambiguitate → stop."""
    tr, sr = setup.target_ratio, setup.stop_ratio
    gap_stop, gap_target = o <= sr, o >= tr
    stop = (lo <= sr) & ~gap_target  # deschiderea peste țintă vine prima
    target = (hi >= tr) & ~gap_stop  # deschiderea sub stop vine prima
    ambiguous = stop & target & ~gap_stop & ~gap_target
    touch = {"stop": stop, "target": target, "stop_exit": np.where(gap_stop, o, sr),
             "target_exit": np.where(gap_target, o, tr),
             # închiderea forțată CFD: atinsă de Low, ieșire la barieră sau la Open (gap); High: avertizarea peste levier
             "low": lo, "open": o, "high": hi}
    return touch, ambiguous, gap_stop | gap_target


def _period_stats(
    label: str,
    mask: np.ndarray,
    entries: np.ndarray,
    entry_dates: pd.DatetimeIndex,
    code: np.ndarray,
    bars: np.ndarray,
    exit_ratio: np.ndarray,
    mdd: np.ndarray,
    net: dict[str, np.ndarray] | None,
    net_plan: ExecutionPlan | None,
    horizon: int,
) -> OutcomeStats:
    n = int(mask.sum())
    if n == 0:
        return OutcomeStats(label, None, None, 0, 0)
    c = code[mask]
    ind = _independent_mask(entries[mask], horizon)
    p_target, p_stop, p_expired = _freqs(c)
    stop_ret = exit_ratio[mask][c == EXIT_STOP] - 1
    expiry_ret = exit_ratio[mask][c == EXIT_HORIZON] - 1
    net_stats = None
    if net is not None and net_plan is not None:
        r = net["net_return"][mask]
        is_cfd = net_plan.instrument.is_cfd
        net_stats = NetStats(
            instrument_label=net_plan.instrument.label, capital=net_plan.capital,
            median=float(np.median(r)), mean=float(r.mean()), p_loss=float((r < 0).mean()),
            p_closeout=float((net["exit_code"][mask] == EXIT_CLOSEOUT).mean()) if is_cfd else None,
            mean_financing=float(net["financing"][mask].mean()) if is_cfd else None,
        )
    dates = entry_dates[mask]
    return OutcomeStats(
        label=label, first_entry=dates[0], last_entry=dates[-1], n=n, n_independent=int(ind.sum()),
        p_target=p_target, p_stop=p_stop, p_expired=p_expired, independent=_freqs(c[ind]),
        median_bars_target=_median(bars[mask][c == EXIT_TARGET]),
        median_bars_stop=_median(bars[mask][c == EXIT_STOP]),
        stop_exit_return_median=_median(stop_ret),
        expiry_return_median=_median(expiry_ret),
        expiry_return_mean=float(expiry_ret.mean()) if expiry_ret.size else None,
        mdd_median=float(np.median(mdd[mask])), mdd_p5=float(np.percentile(mdd[mask], 5)),
        net=net_stats,
    )


# --------------------------------------------------------------------------- #
# Integrare cu analiza: orizontul din simulare și comparația
# --------------------------------------------------------------------------- #
def choose_horizon(sim: SimulationReport, requested: str | None, focus: str | None) -> str:
    """Orizontul rejucat: cel cerut; altfel orizontul focus, dacă e simulat; altfel cel mai lung.

    Raises:
        ValueError: orizontul cerut nu e printre orizonturile simulate.
    """
    labels = sim.horizon_labels
    if requested is not None:
        if requested not in labels:
            raise ValueError(_t("history_replay.choose_horizon.orizontul_de_rejucare", requested=requested,
                                labels=', '.join(labels)))
        return requested
    return focus if focus in labels else labels[-1]


def replay_for_analysis(
    close: pd.Series,
    sim: SimulationReport,
    *,
    step: int = DEFAULT_STEP,
    horizon_label: str | None = None,
    focus: str | None = None,
    plan: ExecutionPlan | None = None,
    frame: pd.DataFrame | None = None,
    levels_mode: str | None = None,
) -> ReplayResult:
    """Rejucarea pentru o analiză: nivelurile simulării (unitatea datelor), orizontul în aceleași bare ca simularea.

    ``levels_mode`` implicit = cel al simulării (aceeași metodă pe ambele părți ale comparației); ``frame`` = OHLC.

    Niveluri imposibile pentru rejucare (ținta sub preț, stopul peste preț) dau un rezultat cu ``message``, nu excepție.

    Raises:
        ValueError: ``horizon_label`` nu e simulat.
    """
    label = choose_horizon(sim, horizon_label, focus)
    steps = sim.config.horizon_steps()[label]
    lv = sim.levels
    if lv.target is None or lv.stop is None:
        return ReplayResult(None, len(close), None, None,
                            message=_t("history_replay.replay_for_analysis.rejucarea_are_nevoie"))
    try:
        setup = ReplaySetup.from_levels(sim.spot, lv.target, lv.stop, steps, step, label)
    except ValueError as exc:
        return ReplayResult(None, len(close), None, None,
                            message=_t("history_replay.replay_for_analysis.rejucarea_nu_se",
                                                                     exc=exc))
    return replay(close, setup, plan=plan, periods_per_year=sim.config.periods_per_year, ohlc=frame,
                  levels_mode=levels_mode or sim.config.levels_mode)


@dataclass(frozen=True)
class SimulationComparison:
    """Frecvențele simulate vs istorice la același orizont (țintă primul, stop primul, niciunul)."""

    horizon_label: str
    by_model: dict[str, tuple[float, float, float]]
    sim_mean: tuple[float, float, float]
    history: tuple[float, float, float]
    history_label: str
    history_n: int
    diff_target: float  # simulat − istoric, la P(țintă înainte de stop)
    sentence: str


def compare_with_simulation(result: ReplayResult, sim: SimulationReport) -> SimulationComparison | None:
    """Comparația factuală la orizontul rejucării (``None`` dacă lipsesc datele pentru ea)."""
    setup = result.setup
    full = result.full
    if setup is None or setup.horizon_label is None or full is None or not full.n or not result.ok:
        return None
    label = setup.horizon_label
    by_model: dict[str, tuple[float, float, float]] = {}
    for name in (m for m in MODEL_ORDER if m in sim.models):
        h = sim.models[name].horizons.get(label)
        if h is None or h.prob_target_first is None or h.prob_stop_first is None:
            return None
        by_model[name] = (h.prob_target_first, h.prob_stop_first, 1 - h.prob_target_first - h.prob_stop_first)
    if not by_model:
        return None
    sim_mean = (
        float(np.median([v[0] for v in by_model.values()])),  # mediana modelelor, ca în restul raportului
        float(np.median([v[1] for v in by_model.values()])),
        float(np.median([v[2] for v in by_model.values()])),
    )
    hist = (float(full.p_target or 0.0), float(full.p_stop or 0.0), float(full.p_expired or 0.0))
    diff = sim_mean[0] - hist[0]
    pp = abs(diff) * 100
    head = (_t("history_replay.compare_with.p_tinta_inainte", label=label, p1=sim_mean[0] * 100, p2=hist[0] * 100,
               label2=period_label(full.label), n=full.n))
    if abs(diff) < CLOSE_PP:
        verdict = _t("history_replay.compare_with.simularea_si_istoricul", pp=pp)
    elif diff > 0:
        verdict = _t("history_replay.compare_with.simularea_e_mai", pp=pp)
    else:
        verdict = _t("history_replay.compare_with.simularea_e_mai_2", pp=pp)
    stop_part = (_t("history_replay.compare_with.la_stop_simulat", p1=sim_mean[1] * 100, p2=hist[1] * 100,
                    p3=sim_mean[2] * 100, p4=hist[2] * 100))
    if abs(diff) >= CLOSE_PP and diff < 0:  # misiunea 14 (A13-14): istoricul a bătut simularea → bias de selecție
        stop_part = stop_part + _t("history_replay.compare_with.selection_note")
    return SimulationComparison(
        horizon_label=label, by_model=by_model, sim_mean=sim_mean, history=hist,
        history_label=full.label, history_n=full.n, diff_target=diff,
        sentence=_t("history_replay.compare_with.sentence", verdict=verdict, head=head, stop_part=stop_part),
    )


# --------------------------------------------------------------------------- #
# Text comun pentru raport și prompt (aceleași cifre în ambele)
# --------------------------------------------------------------------------- #
def _bars(x: float | None) -> str:
    return "—" if x is None else num(x, '.0f')


def replay_lines(result: ReplayResult) -> list[str]:
    """Descrierea setup-ului, a datelor și avertismentul de suprapunere."""
    if result.setup is None or not result.ok:
        return [result.message or _t("history_replay.replay_lines.rejucarea_nu_are")]
    s = result.setup
    lines = [
        _t("history_replay.replay_lines.setup", describe=s.describe(),
           levels_mode=levels_text.replay_exit(result.levels_mode)),
        _t("history_replay.replay_lines." + ("date_bare_neajustate" if result.prices == "unadjusted"
                                             else "date_bare_preturi"),
           data_start=result.data_start, data_end=result.data_end, n_bars=result.n_bars, horizon_bars=s.horizon_bars),
        _t("history_replay.overlap_note", step=s.step, h=s.horizon_bars),
    ]
    for p in result.periods:
        if p.n and p.independent is not None:
            t, st, e = p.independent
            few = _t("history_replay.replay_lines.prea_putine_pentru") if p.n_independent < 30 else ""
            lines.append(_t("history_replay.replay_lines.verificare_pe_intrari", label=period_label(p.label),
                            n_independent=p.n_independent, t=fmt_pct(t), st=fmt_pct(st), e=fmt_pct(e)) + few + ".")
    lines.extend(result.warnings)
    return lines


#: Drawdown-ul din fereastra de risc de la care ultimul an e semnalat ca episod ieșit din comun.
EPISODE_DRAWDOWN = 0.30


def recent_lines(result: ReplayResult) -> list[str]:
    """Blocul „Intrări recente”: câte s-au rezolvat la țintă / stop și câte sunt încă deschise (gol fără intrări)."""
    r = result.recent
    if r is None or not r.n or result.setup is None:
        return []
    s = result.setup
    open_txt = (_t("history_replay.recent_lines.randamentul_curent_media",
                   open_return_median=fmt_pct(r.open_return_median, 1, True))
                if r.open_return_median is not None else "")
    return [
        _t("history_replay.recent_lines.intrari_din_o", n=r.n, first_entry=r.first_entry, last_entry=r.last_entry,
           step=s.step, min_bars=r.min_bars, max_bars=r.max_bars, horizon_bars=s.horizon_bars,
           levels_mode=levels_text.short(r.levels_mode), n_target=r.n_target, n_stop=r.n_stop, n_open=r.n_open,
           open_txt=open_txt),
        _t("history_replay.recent_caveat"),
    ]


def recent_table(result: ReplayResult) -> tuple[list[str], list[list[str]]] | None:
    r = result.recent
    if r is None or not r.n:
        return None
    head = [_t("history_replay.recent_table.intrari_recente"), _t("history_replay.recent_table.rezolvate_la_tinta"),
            _t("history_replay.recent_table.rezolvate_la_stop"), _t("history_replay.recent_table.inca_deschise"),
            _t("history_replay.recent_table.randament_curent_median")]
    return head, [[str(r.n), str(r.n_target), str(r.n_stop), str(r.n_open),
                   fmt_pct(r.open_return_median, 1, True)]]


def episode_line(max_drawdown: float | None, start: pd.Timestamp | None, end: pd.Timestamp | None,
                 threshold: float = EPISODE_DRAWDOWN) -> str | None:
    """Fraza factuală despre un drawdown ieșit din comun în fereastra de risc (``None`` sub prag)."""
    if max_drawdown is None or start is None or end is None or max_drawdown >= -threshold:
        return None
    return (_t("history_replay.episode_line.in_fereastra_de", start=start, end=end,
               max_drawdown=fmt_pct(max_drawdown, 1, True), p1=threshold * 100))


def replay_tables(result: ReplayResult) -> list[tuple[str, list[str], list[list[str]]]]:
    """Tabelele pe sub-perioade, ca ``(titlu, antet, rânduri)``: rezultatele (cu net și, la CFD, închiderea forțată)
    și timpul/amplitudinea. Două tabele înguste în loc de unul lat (se citesc fără derulare orizontală)."""
    nets = [p.net for p in result.periods if p.net is not None]
    has_net = bool(nets)
    has_cfd = any(n.p_closeout is not None for n in nets)
    head1 = [_t("history_replay.replay_tables.perioada_intrari"), _t("history_replay.replay_tables.intrari"),
             _t("history_replay.replay_tables.non_overlapping"), _t("history_replay.replay_tables.tinta"),
             _t("common.stop"), _t("history_replay.replay_tables.expired")]
    if has_net:
        head1 += [_t("history_replay.replay_tables.net_median"), _t("history_replay.replay_tables.p_pierdere_neta")]
    if has_cfd:
        head1 += [_t("history_replay.replay_tables.inchidere_fortata"),
                  _t("history_replay.replay_tables.finantare_eur", cur=dcur.CUR)]
    head2 = [_t("history_replay.replay_tables.perioada"), _t("history_replay.replay_tables.bare_pana_la"),
             _t("history_replay.replay_tables.bare_pana_la_2"), _t("history_replay.replay_tables.randament_la_stop"),
             _t("history_replay.replay_tables.randament_la_expirare"),
             _t("history_replay.replay_tables.mdd_median"), "MDD P5"]
    rows1: list[list[str]] = []
    rows2: list[list[str]] = []
    for p in result.periods:
        if not p.n:
            rows1.append([period_label(p.label), "0"] + ["—"] * (len(head1) - 2))
            rows2.append([period_label(p.label)] + ["—"] * (len(head2) - 1))
            continue
        span = _t("history_replay.replay_tables.span", label=period_label(p.label), first=p.first_entry,
                  last=p.last_entry)
        row = [span, str(p.n), str(p.n_independent), fmt_pct(p.p_target), fmt_pct(p.p_stop), fmt_pct(p.p_expired)]
        if has_net:
            row += [fmt_pct(p.net.median, 2, True), fmt_pct(p.net.p_loss)] if p.net else ["—", "—"]
        if has_cfd:
            row += ([fmt_pct(p.net.p_closeout), num(dcur.money(p.net.mean_financing), ',.2f')]
                    if p.net and p.net.p_closeout is not None else ["—", "—"])
        rows1.append(row)
        rows2.append([period_label(p.label), _bars(p.median_bars_target), _bars(p.median_bars_stop),
                      fmt_pct(p.stop_exit_return_median, 1, True), fmt_pct(p.expiry_return_median, 1, True),
                      fmt_pct(p.mdd_median, 1, True), fmt_pct(p.mdd_p5, 1, True)])
    return [
        (_t("history_replay.replay_tables.primul_rezultat_frecvent", cur=dcur.CUR), head1, rows1),
        (_t("history_replay.replay_tables.timp_si_amplitudine"),
         head2, rows2),
    ]


def comparison_table(cmp: SimulationComparison) -> tuple[list[str], list[list[str]]]:
    """Simulat (pe model și media) vs istoric, la același orizont."""
    head = [_t("history_replay.comparison_table.sursa"), _t("history_replay.comparison_table.tinta_inainte_de"),
            _t("history_replay.comparison_table.stop_inainte_de"),
            _t("history_replay.comparison_table.niciunul_expirat")]
    rows = [[simulation.MODEL_LABELS.get(name, name), *(fmt_pct(v) for v in vals)] for name,
            vals in cmp.by_model.items()]
    rows.append([_t("history_replay.comparison_table.simulat_mediana_modelelo"), *(fmt_pct(v) for v in cmp.sim_mean)])
    rows.append([_t("history_replay.comparison_table.istoric_intrari", history_label=period_label(cmp.history_label),
                    history_n=cmp.history_n), *(fmt_pct(v) for v in cmp.history)])
    return head, rows


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "OUTCOME_LABELS": outcome_labels,
    "RECENT_TITLE": "history_replay.recent_title",
    "RECENT_CAVEAT": "history_replay.recent_caveat",
})
