"""risk_engine.py — motor local de risc cantitativ.

Responsabilități:
  * metrici de risc istorice pe o fereastră selectată (VaR, CVaR, drawdown,
    skewness, kurtosis, volatilitate, Sharpe) — VaR / CVaR empirice (aceeași probă), restul prin ``quantstats``;
  * durata „sub apă" (underwater) și datele peak/trough ale drawdown-ului maxim;
  * simulare Monte Carlo Geometric Brownian Motion (GBM) cu variate antitetice,
    procesată pe blocuri (chunked) pentru memorie constantă.

Modulul nu face I/O de rețea și nu depinde de UI. Intrarea este o serie de
prețuri (sau un DataFrame OHLCV) indexată cronologic.

Convenții:
  * randamentele sunt exprimate ca fracții (``-0.05`` = -5%);
  * VaR / CVaR / drawdown sunt NEGATIVE (pierdere = număr negativ);
  * „bară" = o observație din serie (zi, oră etc.); orizonturile se convertesc
    în bare prin ``periods_per_year``.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Literal, Mapping

import numpy as np
import pandas as pd
import i18n
from i18n import num, t

logger = logging.getLogger(__name__)

DriftMode = Literal["historical", "zero", "risk_free"]
CalibrationSource = Literal["window", "full_history"]

#: Orizonturi implicite, în ani (3 luni, 1 an, 3 ani).
DEFAULT_HORIZONS: Mapping[str, float] = {"3m": 0.25, "1y": 1.0, "3y": 3.0}

#: Percentilele raportate pentru distribuția Monte Carlo.
PERCENTILES: tuple[int, ...] = (5, 50, 95)


# --------------------------------------------------------------------------- #
# Excepții
# --------------------------------------------------------------------------- #
class RiskEngineError(Exception):
    """Clasa de bază pentru erorile motorului de risc."""


class InvalidPriceDataError(RiskEngineError):
    """Datele de preț lipsesc, sunt malformate sau conțin valori invalide."""


class InsufficientDataError(RiskEngineError):
    """Fereastra selectată are prea puține observații pentru metrici fiabile."""


# --------------------------------------------------------------------------- #
# Configurație
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RiskEngineConfig:
    """Parametrii motorului de risc.

    Attributes:
        periods_per_year: Bare pe an (252 acțiuni/ETF zilnic; 365 crypto zilnic).
        confidence: Nivelul de încredere pentru VaR/CVaR (ex. 0.99).
        risk_free_rate: Rata fără risc anualizată (fracție), pentru Sharpe și
            pentru ``drift_mode="risk_free"``.
        mc_paths: Numărul de traiectorii Monte Carlo (100–100.000).
        horizons: Orizonturi Monte Carlo ``{etichetă: ani}``.
        drift_mode: Driftul GBM — ``"zero"`` (martingal, recomandat: nu
            extrapolează randamentul ferestrei), ``"historical"`` (media
            log-randamentelor calibrării) sau ``"risk_free"``.
        mc_calibration: ``"window"`` calibrează σ/μ pe fereastra selectată;
            ``"full_history"`` pe tot istoricul disponibil până la finalul ferestrei.
        seed: Seed pentru reproductibilitate (``None`` = nedeterminist).
        min_obs: Numărul minim de randamente în fereastră.
        chunk_size: Traiectorii simulate simultan (limitează memoria).
    """

    periods_per_year: int = 252
    confidence: float = 0.99
    risk_free_rate: float = 0.0
    mc_paths: int = 5000
    horizons: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    drift_mode: DriftMode = "zero"
    mc_calibration: CalibrationSource = "window"
    seed: int | None = 42
    min_obs: int = 20
    chunk_size: int = 2000

    def __post_init__(self) -> None:
        if self.periods_per_year <= 0:
            raise ValueError(t("risk_engine.check.periods_per_year"))
        if not 0.5 < self.confidence < 1.0:
            raise ValueError(t("risk_engine.check.confidence_trebuie_sa"))
        if not 100 <= self.mc_paths <= 100_000:
            raise ValueError(t("risk_engine.check.mc_paths_trebuie"))
        if not self.horizons or any(h <= 0 for h in self.horizons.values()):
            raise ValueError(t("risk_engine.check.horizons_trebuie_sa"))
        if self.drift_mode not in ("historical", "zero", "risk_free"):
            raise ValueError(t("risk_engine.check.drift_mode_invalid", drift_mode=self.drift_mode))
        if self.mc_calibration not in ("window", "full_history"):
            raise ValueError(t("risk_engine.check.mc_calibration_invalid", mc_calibration=self.mc_calibration))
        if self.min_obs < 5:
            raise ValueError(t("risk_engine.check.min_obs_trebuie"))
        if self.chunk_size < 2:
            raise ValueError(t("risk_engine.check.chunk_size_trebuie"))


# --------------------------------------------------------------------------- #
# Rezultate
# --------------------------------------------------------------------------- #
#: Observații minime în coadă ca media empirică să fie o estimare (misiunea 37, E10): la 252 de bare și 95% sunt 13;
#: eroarea standard relativă a mediei cozii e ~25% la 10 observații (Student-t ν = 3) și 40–65% la 1–3.
MIN_TAIL_OBS = 10


@dataclass(frozen=True)
class TailMetrics:
    """Metrici de coadă pe fereastra selectată (randamente per bară).

    ``cvar`` (cifra principală) = ``cvar_hist``: media empirică a randamentelor egale cu ``var_hist`` (cuantila
    empirică) sau sub ea, pe aceeași probă (misiunea 37, E10; înainte era cel gaussian al ``quantstats``, mai blând
    la cozi groase). ``var_param`` / ``cvar_param`` = perechea gaussiană, doar ca linie de comparație etichetată.
    """

    confidence: float
    var_param: float
    cvar: float
    var_hist: float
    cvar_hist: float
    n_tail_obs: int
    skewness: float
    excess_kurtosis: float
    #: CVaR-ul gaussian (``quantstats``, parametric): doar comparație.
    cvar_param: float = float("nan")

    @property
    def cvar_reliable(self) -> bool:
        """Destule observații în coadă (:data:`MIN_TAIL_OBS`) ca media să nu fie doar câteva zile."""
        return self.n_tail_obs >= MIN_TAIL_OBS


@dataclass(frozen=True)
class DrawdownStats:
    """Drawdown maxim și durate sub apă pe fereastră."""

    max_drawdown: float
    peak_date: pd.Timestamp
    trough_date: pd.Timestamp
    recovered: bool
    longest_underwater_bars: int
    current_underwater_bars: int
    current_drawdown: float


@dataclass(frozen=True)
class McCalibration:
    """Parametrii efectiv folosiți la simularea GBM."""

    source: CalibrationSource
    drift_mode: DriftMode
    mu_log_per_bar: float
    sigma_per_bar: float
    n_calibration_obs: int
    n_paths: int
    seed: int | None


@dataclass(frozen=True)
class MonteCarloResult:
    """Distribuția simulată pentru un orizont.

    ``terminal_price`` / ``terminal_return`` mapează percentila (5/50/95) la
    valoare. ``cvar_return`` este media randamentelor finale din coada
    ``1 - confidence``. ``tail_max_drawdown`` este percentila 5 a drawdown-ului
    maxim pe traiectorie (scenariul prost, 1 din 20).
    """

    label: str
    horizon_bars: int
    n_paths: int
    start_price: float
    terminal_price: Mapping[int, float]
    terminal_return: Mapping[int, float]
    mean_return: float
    prob_loss: float
    cvar_return: float
    median_max_drawdown: float
    tail_max_drawdown: float
    prob_mdd_worse_than_20pct: float


@dataclass(frozen=True)
class RiskReport:
    """Raportul complet pentru o fereastră selectată."""

    start: pd.Timestamp
    end: pd.Timestamp
    n_returns: int
    periods_per_year: int
    start_price: float
    end_price: float
    window_high: float
    window_low: float
    total_return: float
    std_per_bar: float
    annualized_vol: float
    sharpe: float
    tail: TailMetrics
    drawdown: DrawdownStats
    monte_carlo: tuple[MonteCarloResult, ...]
    mc_calibration: McCalibration
    warnings: tuple[str, ...]


# --------------------------------------------------------------------------- #
# Utilitare interne
# --------------------------------------------------------------------------- #
def _to_float(value: object) -> float:
    """Convertește defensiv în float; ``nan`` dacă nu e posibil."""
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float("nan")


def _longest_true_run(mask: np.ndarray) -> int:
    """Lungimea celei mai lungi secvențe consecutive de ``True``."""
    if mask.size == 0 or not mask.any():
        return 0
    padded = np.concatenate(([False], mask, [False])).astype(np.int8)
    edges = np.diff(padded)
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    return int((ends - starts).max())


def _trailing_true_run(mask: np.ndarray) -> int:
    """Câte valori ``True`` consecutive există la finalul măștii."""
    if mask.size == 0:
        return 0
    reversed_mask = mask[::-1]
    if reversed_mask.all():
        return int(reversed_mask.size)
    return int(np.argmin(reversed_mask))


def _quantstats():  # type: ignore[no-untyped-def]
    """``quantstats`` la prima analiză, nu la importul modulului (misiunea 15, A13-25): trage după el seaborn și
    scipy.stats (~1,8 s cu fișierele în cache, mult mai mult la prima pornire), iar prima pagină a aplicației nu are
    nevoie de el. Aceleași funcții, deci aceleași cifre."""
    import quantstats

    return quantstats


def _drawdown_stats(window: pd.Series) -> DrawdownStats:
    """Calculează drawdown-ul maxim (via quantstats), datele și duratele sub apă."""
    qs = _quantstats()
    running_max = window.cummax()
    dd = window / running_max - 1.0
    trough_date = pd.Timestamp(dd.idxmin())
    peak_date = pd.Timestamp(window.loc[:trough_date].idxmax())

    mdd_qs = _to_float(qs.stats.max_drawdown(window))
    mdd = mdd_qs if math.isfinite(mdd_qs) else float(dd.min())

    recovered = bool((window.loc[trough_date:] >= window.loc[peak_date]).any())
    underwater = (dd < 0).to_numpy()
    return DrawdownStats(
        max_drawdown=mdd,
        peak_date=peak_date,
        trough_date=trough_date,
        recovered=recovered,
        longest_underwater_bars=_longest_true_run(underwater),
        current_underwater_bars=_trailing_true_run(underwater),
        current_drawdown=float(dd.iloc[-1]),
    )


def _tail_metrics(returns: pd.Series, confidence: float) -> TailMetrics:
    """VaR / CVaR (empirice, pe aceeași probă) + skew / kurtosis și perechea gaussiană via quantstats."""
    qs = _quantstats()
    r = returns.to_numpy(dtype=float)

    var_param = _to_float(qs.stats.value_at_risk(returns, sigma=1, confidence=confidence))
    cvar_param = _to_float(qs.stats.cvar(returns, sigma=1, confidence=confidence, method="parametric"))
    skew = _to_float(qs.stats.skew(returns))
    kurt = _to_float(qs.stats.kurtosis(returns))  # excess (Fisher)

    var_hist = float(np.quantile(r, 1.0 - confidence))
    # coada = randamentele ≤ VaR; cu multe randamente egale chiar la cuantilă (o serie suspendată sau fixată) ar fi toată
    # fereastra, deci se păstrează cel mult numărul de bare pe care îl dă cuantila fără egalități (misiunea 37, r7)
    ordered = np.sort(r)
    cap = int(math.floor((1.0 - confidence) * (r.size - 1) + 1e-9)) + 1
    tail = ordered[:min(int(np.searchsorted(ordered, var_hist, side="right")), cap)]
    cvar_hist = float(tail.mean()) if tail.size else var_hist

    # Fallback pe calcul propriu dacă quantstats nu returnează valori finite (perechea gaussiană rămâne doar comparație).
    if not math.isfinite(var_param):
        var_param = var_hist
    if not math.isfinite(skew):
        skew = float(pd.Series(r).skew())
    if not math.isfinite(kurt):
        kurt = float(pd.Series(r).kurt())

    return TailMetrics(
        confidence=confidence,
        var_param=var_param,
        cvar=cvar_hist,
        var_hist=var_hist,
        cvar_hist=cvar_hist,
        n_tail_obs=int(tail.size),
        skewness=skew,
        excess_kurtosis=kurt,
        cvar_param=cvar_param,
    )


def simulate_gbm_paths(
    s0: float,
    mu_log: float,
    sigma: float,
    steps: int,
    n_paths: int,
    rng: np.random.Generator,
    chunk_size: int = 2000,
) -> tuple[np.ndarray, np.ndarray]:
    """Simulează GBM discret cu variate antitetice; returnează (preț final, MDD).

    Fiecare pas: ``log S_t = log S_{t-1} + mu_log + sigma * Z`` cu ``Z ~ N(0, 1)``;
    ``mu_log`` este driftul LOGARITMIC per bară (deja ajustat cu ``-σ²/2`` unde e
    cazul). Perechile ``(Z, -Z)`` reduc varianța estimatorilor. Traiectoriile se
    generează pe blocuri de ``chunk_size`` pentru a limita memoria.

    Args:
        s0: Prețul inițial (> 0).
        mu_log: Drift log per bară.
        sigma: Deviația standard per bară (> 0).
        steps: Numărul de bare simulate.
        n_paths: Numărul de traiectorii.
        rng: Generator numpy.
        chunk_size: Traiectorii per bloc.

    Returns:
        ``(terminal_prices, max_drawdowns)``, ambele de lungime ``n_paths``;
        drawdown-urile sunt <= 0 și iau în calcul prețul inițial ca vârf de start.
    """
    if s0 <= 0 or sigma <= 0 or steps < 1 or n_paths < 1:
        raise ValueError(t("risk_engine.simulate_gbm_paths.parametri_gbm_invalizi"))

    terminal = np.empty(n_paths, dtype=np.float64)
    max_dd = np.empty(n_paths, dtype=np.float64)
    done = 0
    while done < n_paths:
        m = min(chunk_size, n_paths - done)
        half = (m + 1) // 2
        z = rng.standard_normal((half, steps))
        z = np.concatenate([z, -z], axis=0)[:m]
        log_paths = np.cumsum(mu_log + sigma * z, axis=1)
        prices = s0 * np.exp(log_paths)
        running_peak = np.maximum(np.maximum.accumulate(prices, axis=1), s0)
        max_dd[done:done + m] = (prices / running_peak - 1.0).min(axis=1)
        terminal[done:done + m] = prices[:, -1]
        done += m
    return terminal, max_dd


def _summarize_mc(
    label: str,
    steps: int,
    s0: float,
    terminal: np.ndarray,
    max_dd: np.ndarray,
    confidence: float,
) -> MonteCarloResult:
    """Agregă traiectoriile simulate într-un :class:`MonteCarloResult`."""
    returns = terminal / s0 - 1.0
    pct_price = np.percentile(terminal, PERCENTILES)
    pct_ret = np.percentile(returns, PERCENTILES)
    q = float(np.quantile(returns, 1.0 - confidence))
    tail = returns[returns <= q]
    return MonteCarloResult(
        label=label,
        horizon_bars=steps,
        n_paths=int(terminal.size),
        start_price=s0,
        terminal_price={p: float(v) for p, v in zip(PERCENTILES, pct_price)},
        terminal_return={p: float(v) for p, v in zip(PERCENTILES, pct_ret)},
        mean_return=float(returns.mean()),
        prob_loss=float((returns < 0).mean()),
        cvar_return=float(tail.mean()) if tail.size else q,
        median_max_drawdown=float(np.median(max_dd)),
        tail_max_drawdown=float(np.percentile(max_dd, 5)),
        prob_mdd_worse_than_20pct=float((max_dd <= -0.20).mean()),
    )


def extract_close(prices: pd.Series | pd.DataFrame) -> pd.Series:
    """Serie de preț curată (numerică, pozitivă, sortată, fără duplicate) dintr-o serie sau un OHLCV.

    Folosește ``Adj Close`` dacă există, altfel ``Close``. Reutilizată de modulele de simulare.

    Raises:
        InvalidPriceDataError: intrare invalidă.
    """
    return RiskEngine._extract_close(prices)


# --------------------------------------------------------------------------- #
# Motorul de risc
# --------------------------------------------------------------------------- #
class RiskEngine:
    """Calculează un :class:`RiskReport` pentru o fereastră de preț.

    Exemplu::

        engine = RiskEngine(RiskEngineConfig(mc_paths=5000, seed=7))
        report = engine.analyze(df, start="2025-03-01", end="2025-09-30")
        report = engine.analyze_at(df, at="2025-09-30", lookback_bars=252)
    """

    def __init__(self, config: RiskEngineConfig | None = None) -> None:
        self.config = config or RiskEngineConfig()

    # ------------------------------ API public ------------------------------ #
    def analyze(
        self,
        prices: pd.Series | pd.DataFrame,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
    ) -> RiskReport:
        """Analizează intervalul ``[start, end]`` (inclusiv), ex. o selecție pe grafic.

        Randamentele sunt calculate DOAR din barele ferestrei (prima bară are rol
        de bază); ``total_return`` = ultimul preț / primul preț - 1.

        Args:
            prices: Serie de prețuri de închidere sau DataFrame OHLCV (se preferă
                ``Adj Close``, apoi ``Close``) cu index temporal.
            start: Începutul ferestrei (``None`` = de la început).
            end: Sfârșitul ferestrei (``None`` = până la final).

        Raises:
            InvalidPriceDataError: date de preț invalide.
            InsufficientDataError: fereastră prea scurtă sau fără variație.
            ValueError: ``start`` > ``end``.
        """
        close = self._extract_close(prices)
        return self._analyze_clean(close, self._to_timestamp(start), self._to_timestamp(end))

    def analyze_at(
        self,
        prices: pd.Series | pd.DataFrame,
        at: str | pd.Timestamp,
        lookback_bars: int = 252,
    ) -> RiskReport:
        """Analizează ``lookback_bars`` bare care se termină la lumânarea ``at``.

        Pentru click pe o singură lumânare: contextul de risc este fereastra
        anterioară ei. Dacă ``at`` nu coincide cu o bară, se folosește ultima
        bară cu timestamp <= ``at``.
        """
        if lookback_bars < self.config.min_obs:
            raise ValueError(t("risk_engine.analyze_at.lookback_bars_trebuie", min_obs=self.config.min_obs))
        close = self._extract_close(prices)
        ts = self._to_timestamp(at)
        assert ts is not None
        pos = int(close.index.searchsorted(ts, side="right")) - 1
        if pos < 0:
            raise InsufficientDataError(t("risk_engine.analyze_at.nu_exista_date"))
        first = max(0, pos - lookback_bars)
        return self._analyze_clean(close, close.index[first], close.index[pos])

    # ----------------------------- Implementare ----------------------------- #
    def _analyze_clean(
        self,
        close: pd.Series,
        start: pd.Timestamp | None,
        end: pd.Timestamp | None,
    ) -> RiskReport:
        cfg = self.config
        if start is not None and end is not None and start > end:
            raise ValueError(t("risk_engine.analyze_clean.start_trebuie_sa"))

        window = close.loc[start:end]
        if window.size < cfg.min_obs + 1:
            raise InsufficientDataError(
                t("risk_engine.analyze_clean.fereastra_are_bare", size=window.size, p1=cfg.min_obs + 1)
            )

        returns = window.pct_change().dropna()
        std_bar = float(returns.std(ddof=1))
        if not math.isfinite(std_bar) or std_bar <= 0:
            raise InsufficientDataError(t("risk_engine.analyze_clean.deviatia_standard_a"))

        tail = _tail_metrics(returns, cfg.confidence)
        drawdown = _drawdown_stats(window)
        sharpe = _to_float(
            _quantstats().stats.sharpe(returns, rf=cfg.risk_free_rate, periods=cfg.periods_per_year)
        )

        mc_results, calibration = self._run_monte_carlo(close, window)

        return RiskReport(
            start=pd.Timestamp(window.index[0]),
            end=pd.Timestamp(window.index[-1]),
            n_returns=int(returns.size),
            periods_per_year=cfg.periods_per_year,
            start_price=float(window.iloc[0]),
            end_price=float(window.iloc[-1]),
            window_high=float(window.max()),
            window_low=float(window.min()),
            total_return=float(window.iloc[-1] / window.iloc[0] - 1.0),
            std_per_bar=std_bar,
            annualized_vol=std_bar * math.sqrt(cfg.periods_per_year),
            sharpe=sharpe,
            tail=tail,
            drawdown=drawdown,
            monte_carlo=tuple(mc_results),
            mc_calibration=calibration,
            warnings=tuple(self._collect_warnings(int(returns.size), tail, calibration)),
        )

    def _run_monte_carlo(
        self, close: pd.Series, window: pd.Series
    ) -> tuple[list[MonteCarloResult], McCalibration]:
        """Calibrează GBM și simulează pentru fiecare orizont configurat."""
        cfg = self.config
        calib_prices = close.loc[: window.index[-1]] if cfg.mc_calibration == "full_history" else window
        log_ret = np.log(calib_prices.to_numpy(dtype=float))
        log_ret = np.diff(log_ret)
        if log_ret.size < cfg.min_obs:
            raise InsufficientDataError(t("risk_engine.run_monte_carlo.prea_putine_observatii"))

        sigma = float(np.std(log_ret, ddof=1))
        if not math.isfinite(sigma) or sigma <= 0:
            raise InsufficientDataError(t("risk_engine.run_monte_carlo.volatilitate_de_calibrar"))

        if cfg.drift_mode == "historical":
            mu_log = float(np.mean(log_ret))
        elif cfg.drift_mode == "zero":
            mu_log = -0.5 * sigma**2
        else:  # risk_free
            mu_log = cfg.risk_free_rate / cfg.periods_per_year - 0.5 * sigma**2

        s0 = float(window.iloc[-1])
        rng = np.random.default_rng(cfg.seed)
        results: list[MonteCarloResult] = []
        horizons = sorted(
            ((label, max(1, round(years * cfg.periods_per_year))) for label, years in cfg.horizons.items()),
            key=lambda item: item[1],
        )
        for label, steps in horizons:
            terminal, max_dd = simulate_gbm_paths(
                s0, mu_log, sigma, steps, cfg.mc_paths, rng, cfg.chunk_size
            )
            results.append(_summarize_mc(label, steps, s0, terminal, max_dd, cfg.confidence))

        calibration = McCalibration(
            source=cfg.mc_calibration,
            drift_mode=cfg.drift_mode,
            mu_log_per_bar=mu_log,
            sigma_per_bar=sigma,
            n_calibration_obs=int(log_ret.size),
            n_paths=cfg.mc_paths,
            seed=cfg.seed,
        )
        return results, calibration

    def _collect_warnings(
        self, n_returns: int, tail: TailMetrics, calibration: McCalibration
    ) -> list[str]:
        """Avertismente de fiabilitate statistică, destinate utilizatorului/LLM."""
        out: list[str] = []
        conf_pct = i18n.concat(num(self.config.confidence * 100, 'g'), "%")  # rețeta: promptul în altă limbă
        if n_returns < 60:
            out.append(t("risk_engine.collect_warnings.fereastra_scurta_randame", n_returns=n_returns))
        if not tail.cvar_reliable:
            out.append(
                t("risk_engine.collect_warnings.cvar_empiric_se", conf_pct=conf_pct, n_tail_obs=tail.n_tail_obs,
                  minimum=MIN_TAIL_OBS)
            )
        if tail.excess_kurtosis > 3:
            out.append(
                t("risk_engine.collect_warnings.kurtosis_in_exces", excess_kurtosis=tail.excess_kurtosis)
            )
        if calibration.n_calibration_obs < 120:
            out.append(
                t("risk_engine.collect_warnings.calibrarea_monte_carlo",
                  n_calibration_obs=calibration.n_calibration_obs)
            )
        return out

    # ------------------------------ Validare ------------------------------- #
    @staticmethod
    def _to_timestamp(value: str | pd.Timestamp | None) -> pd.Timestamp | None:
        if value is None:
            return None
        ts = pd.Timestamp(value)
        return ts.tz_localize(None) if ts.tzinfo is not None else ts

    @staticmethod
    def _extract_close(prices: pd.Series | pd.DataFrame) -> pd.Series:
        """Extrage și curăță seria de preț: numerică, pozitivă, sortată, fără duplicate."""
        if isinstance(prices, pd.DataFrame):
            cols = {str(c).strip().lower(): c for c in prices.columns}
            key = next((k for k in ("adj close", "adj_close", "close") if k in cols), None)
            if key is None:
                raise InvalidPriceDataError(
                    t("risk_engine.extract_close.dataframe_ul_trebuie")
                )
            series = prices[cols[key]]
        elif isinstance(prices, pd.Series):
            series = prices
        else:
            raise InvalidPriceDataError(t("risk_engine.extract_close.intrarea_trebuie_sa"))

        series = pd.to_numeric(series, errors="coerce").dropna()
        if not isinstance(series.index, pd.DatetimeIndex):
            raise InvalidPriceDataError(t("risk_engine.extract_close.indexul_trebuie_sa"))
        if series.index.tz is not None:
            series.index = series.index.tz_localize(None)
        series = series[~series.index.duplicated(keep="last")].sort_index()
        if series.empty:
            raise InvalidPriceDataError(t("risk_engine.extract_close.seria_de_pret"))
        if not np.isfinite(series.to_numpy()).all() or (series <= 0).any():
            raise InvalidPriceDataError(t("risk_engine.extract_close.preturile_trebuie_sa"))
        series.name = "close"
        return series.astype(float)
