"""simulation.py — simulări Monte Carlo multi-model, rezultate în funcție de orizontul de timp.

Trei modele independente pornesc din același preț (ultima închidere) și aceeași
calibrare (ultimii ``calibration_years`` ani), ca să se vadă cât de mult depinde
răspunsul de ipotezele modelului:

* ``gbm``       — mișcare browniană geometrică (volatilitate constantă, șocuri normale);
* ``bootstrap`` — bootstrap staționar pe blocuri din randamentele istorice (păstrează cozile
                  groase și gruparea volatilității, fără ipoteză de distribuție);
* ``garch``     — GJR-GARCH(1,1) cu inovații Student-t (``arch``): volatilitate variabilă,
                  efect de levier, revenire la media pe termen lung. Nivelul pe termen lung
                  este fixat la varianța eșantionului (variance targeting, vezi ``_garch_shocks``).

Toate modelele folosesc șocuri cu medie zero + o derivă comună (``drift_mode``), deci
diferențele dintre ele vin din forma distribuției și din dinamica volatilității, nu din
estimarea mediei. Rezultatele sunt scenarii condiționate de istoric, nu predicții.

Deriva „zero” ține prețul MEDIU constant (E[S_T] = S0) prin compensatorul Jensen al fiecărui model (misiunea 4):
GBM −σ²/2 pe pas; bootstrap −σ²_ef/2, cu σ²_ef = varianța efectivă a procesului pe blocuri (γ0 + 2·Σ (1−p)^k·γ_k,
autocovarianțele circulare ponderate cu probabilitatea de a rămâne în același bloc; cu pași independenți σ²_ef = σ²);
GJR-GARCH −σ_t²/2 cu varianța condiționată a FIECĂRUI pas (exact pentru inovații condițional normale). Înainte,
bootstrap-ul și GARCH foloseau σ² pe un pas / pe termen lung: bootstrap-ul pierdea ~0,6%/an pe SAP.DE (autocorelație
negativă), GARCH câștiga după un șoc de volatilitate. Podul brownian folosește în continuare varianța pe un pas.

Sensibilitatea la derivă (``Simulator.run(scenarios=...)``): aceleași șocuri, alte derive. Deriva e aditivă în
log-randament, deci traiectoria unui scenariu = traiectoria principală × exp(Δ·t), unde Δ = diferența de derivă pe pas;
generatorii aleatori nu sunt atinși, iar rezultatele cu deriva aleasă rămân identice.

Ținta și stopul (``levels_mode``): ``close`` = atinse doar dacă o ÎNCHIDERE trece de nivel (comportamentul istoric);
``intraday`` = și între două închideri consecutive, cu corecția de barieră a podului brownian: dacă ambele capete ale
pasului sunt de aceeași parte a nivelului B, probabilitatea ca prețul să fi atins B între ele este
P = exp(−2·ln(B/S_t)·ln(B/S_t+1) / σ²_pas), cu σ²_pas al modelului (GBM: varianța calibrată; bootstrap: varianța
empirică a ferestrei; GARCH: varianța condiționată a acelui pas). Un uniform din generatorul SEPARAT al nivelurilor
(derivat din seed) decide atingerea; rezultatele pe închideri rămân identice. Stop și țintă în același pas → stop
(conservator). În ``intraday``, cu podul brownian ieșirea e exact la nivel: un pas pornește de la o închidere de partea
bună a nivelului, deci nu există gap peste nivel. Bootstrap-ul cu excursii eșantionate (implicit, când datele au High/Low)
verifică nivelurile pe Open / High / Low ale zilei eșantionate și iese la Open dacă ziua deschide dincolo de nivel (gap), ca
rejucarea istorică; modul ``close`` rămâne limita pesimistă pentru gap-uri.

Convenții: randamente ca fracții; ``max_drawdown`` NEGATIV; lovirea țintei/stopului se
măsoară după ``levels_mode``; orizont în ani → pași = ``round(ani * periods_per_year)``.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

import numpy as np
import pandas as pd

from risk_engine import extract_close
from sizing import TradeLevels
from i18n import lazy_texts, t as _t

logger = logging.getLogger(__name__)

#: Versiunea modelelor, salvată în jurnal (``journal.py``) ca evaluarea să nu amestece rezultate
#: produse de modele diferite. Se incrementează la orice schimbare care modifică distribuțiile.
MODEL_VERSION = "3"  # 2 (misiunea 4): compensatorii derivei zero; 3 (misiunea 5): excursia intraday eșantionată la bootstrap

#: Traiectorii per model pentru rapoartele folosite la decizie (CLI, aplicație); sub acest număr, raportul spune
#: „estimare grosieră” (ex. opțiunea rapidă de 5 000).
DECISION_PATHS = 20_000
ROUGH_PATHS = 5_000


def mc_prob_se(p: float | None, n: int) -> float | None:
    """Eroarea Monte Carlo (o deviație standard) a unei probabilități estimate din ``n`` traiectorii: √(p(1−p)/n)."""
    if p is None or n <= 0:
        return None
    return math.sqrt(max(p * (1.0 - p), 0.0) / n)


def mc_note(n: int) -> str:
    """Fraza de sub tabelele de probabilități: eroarea cea mai mare (la 50%) pentru ``n`` traiectorii/model."""
    worst = mc_prob_se(0.5, n) or 0.0
    return (_t("simulation.mc_note.eroarea_monte_carlo", p1=worst * 100, n=n))


#: Fluxul separat de uniforme pentru închiderea forțată intraday (pod brownian pe bariera de marjă): prețurile,
#: ținta și stopul rămân identice cu cele fără el.
CLOSEOUT_STREAM = 0x0C1

MODEL_ORDER: tuple[str, ...] = ("gbm", "bootstrap", "garch")
DEFAULT_HORIZONS: dict[str, float] = {"1m": 1 / 12, "3m": 0.25, "6m": 0.5, "1y": 1.0, "2y": 2.0}
DRIFT_MODES = ("zero", "historical", "risk_free")
#: Cum se verifică ținta/stopul: doar pe închideri sau și între închideri (pod brownian; bootstrap: Open / High / Low
#: eșantionate), vezi docstring-ul modulului.
LEVELS_MODES = ("close", "intraday")
#: Fluxul generatorului folosit pentru atingerile intraday (separat de șocuri: rezultatele pe închideri nu se schimbă).
BRIDGE_STREAM = 0x1D7
#: Fluxul uniformelor pentru un nivel pe care analiza nu-l are (grila de niveluri cu o analiză doar cu stop / doar cu
#: țintă, misiunea 37, E8): separat de :data:`BRIDGE_STREAM`, deci cifrele analizei nu se schimbă.
GRID_BRIDGE_STREAM = 0x3A9
#: Scenariile sensibilității la derivă: ``zero`` (preț mediu constant), ``risk_free`` (crește cu rata fără risc),
#: ``moderat`` (crește cu o rată anuală fixă, IPOTEZĂ, nu predicție). Deriva istorică nu intră: extrapolează trecutul.
SCENARIO_ORDER: tuple[str, ...] = ("zero", "risk_free", "moderat")
#: Rata fără risc a scenariului ``risk_free`` când setările au rf = 0 (altfel scenariul ar coincide cu ``zero``).
DEFAULT_SCENARIO_RF = 0.02
#: Creșterea anuală așteptată a prețului în scenariul ``moderat`` (ipoteză).
DEFAULT_MODERATE_DRIFT = 0.05
FAN_GRID_POINTS = 60
#: Barele pentru „probabilitatea ca stopul/ținta să fie atinse în primele N bare” (``ModelResult.first_hit_by_bars``).
HIT_BARS: tuple[int, ...] = (5, 10, 21)
MIN_GARCH_OBS = 250
MIN_OBS = 60


class SimulationError(Exception):
    """Eroare de bază a modulului de simulare."""


class ModelUnavailableError(SimulationError):
    """Un model nu poate fi calibrat/rulat (e sărit, nu oprește celelalte modele)."""


class MemoryLimitError(ValueError):
    """Analiza ar depăși memoria permisă (misiunea 15, A13-26): refuzată ÎNAINTE de rulare, cu ce se poate schimba.

    Misiunea 19: cifrele rămân pe excepție (``need_mb``, ``free_mb`` — ``None`` când memoria liberă nu e citită —,
    ``limit_mb``, ``n_paths``, ``horizon``), ca mesajul din aplicație (``errors.friendly``, „Comparare”) să spună cât
    ar trebui, cât e liber și ce să alegi, nu „o valoare nu e acceptată”. Argumentele au valori implicite: o excepție
    trimisă între procese se reface doar din mesaj."""

    def __init__(self, message: str = "", need_mb: float | None = None, free_mb: float | None = None,
                 limit_mb: float | None = None, n_paths: int | None = None, horizon: str | None = None) -> None:
        super().__init__(message)
        self.need_mb, self.free_mb, self.limit_mb = need_mb, free_mb, limit_mb
        self.n_paths, self.horizon = n_paths, horizon


def memory_choice(n_paths: int | None) -> str:
    """Ce să alegi când analiza din pagina „Analiză” (sau ``analyze.py``) nu încape: „rapid” (``--fast``) sau un
    orizont mai scurt; doar orizontul când „rapid” n-ar folosi mai puține traiectorii (misiunea 19: înainte „rapid”
    era recomandat și atunci). Setările, „Comparare” și ``scan.py`` au alt sfat (mesajul excepției / al paginii)."""
    from i18n import hint

    return hint("memory_fast" if n_paths is None or n_paths > ROUGH_PATHS else "memory_horizon")


#: Memoria unei analize (misiunea 15, A13-26), măsurată pe Windows (vârful setului de lucru al unei analize CFD complete,
#: cu comparația cu acțiunile reale): ~190 de octeți pe traiectorie × pas al celui mai lung orizont plus ~330 MB fix
#: (bibliotecile, datele); acțiunile ~145 de octeți. Estimarea folosește 200 de octeți și 400 MB (acoperitor). Înainte,
#: 30 de ani cu 5.000 de traiectorii depășeau 3,8 GB în 2 minute pe un laptop cu 1,6 GB liberi.
MEMORY_BYTES_PER_CELL = 200
MEMORY_BASE_MB = 400.0
#: Analiza e refuzată peste acest plafon sau peste memoria fizică liberă (când se poate citi): atunci calculatorul ar
#: începe să folosească discul în loc de memorie și s-ar bloca. Estimarea e deja acoperitoare, deci fără altă marjă.
MEMORY_CAP_MB = 6000.0
MEMORY_FREE_SHARE = 1.0


def estimate_memory_mb(n_paths: int, steps: int) -> float:
    """Memoria estimată (MB) pentru ``n_paths`` traiectorii pe model și ``steps`` pași ai celui mai lung orizont."""
    return MEMORY_BASE_MB + MEMORY_BYTES_PER_CELL * float(n_paths) * float(steps) / 2**20


def meminfo_available_mb(path: str = "/proc/meminfo") -> float | None:
    """Linux: ``MemAvailable`` din ``/proc/meminfo`` (MB) — memoria utilizabilă, cu cache-ul care se poate elibera, ca
    ``ullAvailPhys`` pe Windows (misiunea 23). ``SC_AVPHYS_PAGES`` (MemFree) o subestima cu mulți GB."""
    try:
        with open(path, encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return float(line.split()[1]) / 1024  # kB → MB
    except (OSError, ValueError, IndexError):
        return None
    return None


def available_memory_mb() -> float | None:
    """Memoria fizică liberă acum (MB), dacă sistemul o spune (Windows: GlobalMemoryStatusEx; Linux: MemAvailable din
    /proc/meminfo, altfel sysconf)."""
    import os
    import sys

    try:
        if sys.platform == "win32":
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = _Status()
            status.dwLength = ctypes.sizeof(_Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullAvailPhys / 2**20
            return None
        available = meminfo_available_mb()
        if available is not None:
            return available
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**20
    except (AttributeError, OSError, ValueError):
        return None


def check_memory(cfg: SimulationConfig, available_mb: float | None = None, *, use_free: bool = True) -> float:
    """Memoria estimată (MB) a simulării cu ``cfg``; refuz peste plafon sau peste memoria liberă (``use_free``).

    Raises:
        MemoryLimitError: cu memoria estimată, traiectoriile, pașii și ce se poate schimba.
    """
    steps_by_h = cfg.horizon_steps()
    label = max(steps_by_h, key=steps_by_h.get)
    need = estimate_memory_mb(cfg.n_paths, steps_by_h[label])
    free = (available_memory_mb() if available_mb is None else available_mb) if use_free else None
    limit = MEMORY_CAP_MB if free is None else min(MEMORY_CAP_MB, MEMORY_FREE_SHARE * free)
    if need > limit:
        free_text = _t("simulation.check_memory.free", free=free / 1024) if free is not None else ""
        # mesajul spune ce e adevărat oriunde apare (analiză, Setări, „Comparare”, scan.py): orizontul sau numărul de
        # traiectorii; ce anume să alegi spune locul care știe (``errors.memory_error``, „Comparare”), misiunea 19
        raise MemoryLimitError(_t("simulation.check_memory.too_much", need=need / 1024, paths=cfg.n_paths,
                                  steps=steps_by_h[label], horizon=label, limit=limit / 1024, free=free_text),
                               need_mb=need, free_mb=free, limit_mb=limit, n_paths=cfg.n_paths, horizon=label)
    return need


# --------------------------------------------------------------------------- #
# Configurare
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SimulationConfig:
    """Parametrii simulării.

    Attributes:
        horizons: ``{etichetă: ani}``.
        n_paths: Traiectorii per model.
        models: Subset din ``MODEL_ORDER``.
        calibration_years: Fereastra de istoric pentru calibrare.
        drift_mode: ``zero`` (preț așteptat constant), ``risk_free`` (crește cu rf) sau
            ``historical`` (media log-randamentelor din fereastră — optimist/pesimist după perioadă).
        risk_free_rate: Anual, fracție.
        block_length: Lungimea medie a blocului la bootstrap.
        fan_percentiles: Percentilele benzii de scenarii (0–100).
        confidence: Nivelul pentru VaR/CVaR terminal.
        gain_thresholds / loss_thresholds: Praguri (fracții pozitive) pentru P(câștig ≥ x) / P(pierdere ≥ x).
        drawdown_threshold: Prag pentru P(drawdown ≤ -x) pe parcurs.
        periods_per_year: 252 zilnic, 52 săptămânal, 12 lunar.
        chunk_size: Traiectorii generate o dată (memorie).
        seed: Reproductibilitate.
        levels_mode: ``close`` (ținta/stopul doar pe închideri) sau ``intraday`` (și între închideri: pod brownian sau, la
            bootstrap, Open / High / Low eșantionate).
    """

    horizons: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    n_paths: int = 5000
    models: tuple[str, ...] = MODEL_ORDER
    calibration_years: float = 5.0
    drift_mode: str = "zero"
    risk_free_rate: float = 0.0
    block_length: int = 10
    #: Bootstrap, nivelurile intraday: ``sampled`` = excursia Open/High/Low eșantionată din ACEEAȘI zi ca randamentul
    #: (dacă datele au High/Low reale), ``bridge`` = podul brownian (varianta veche, și rezerva fără High/Low).
    bootstrap_excursion: str = "sampled"
    fan_percentiles: tuple[float, ...] = (5, 25, 50, 75, 95)
    confidence: float = 0.95
    gain_thresholds: tuple[float, ...] = (0.10, 0.20)
    loss_thresholds: tuple[float, ...] = (0.10, 0.20)
    drawdown_threshold: float = 0.20
    periods_per_year: int = 252
    chunk_size: int = 2000
    seed: int = 42
    levels_mode: str = "close"

    def __post_init__(self) -> None:
        if not self.horizons or any(v <= 0 for v in self.horizons.values()):
            raise ValueError(_t("simulation.check.horizons_cel_putin"))
        if self.n_paths < 100:
            raise ValueError(_t("simulation.check.n_paths_trebuie"))
        bad = [m for m in self.models if m not in MODEL_ORDER]
        if bad or not self.models:
            raise ValueError(_t("simulation.check.models_valori_permise", model_order=MODEL_ORDER,
                                models=self.models))
        if self.drift_mode not in DRIFT_MODES:
            raise ValueError(_t("simulation.check.drift_mode_trebuie", drift_modes=DRIFT_MODES))
        if self.levels_mode not in LEVELS_MODES:
            raise ValueError(_t("simulation.check.levels_mode_trebuie", levels_modes=LEVELS_MODES))
        if self.calibration_years <= 0:
            raise ValueError(_t("simulation.check.calibration_years_trebui"))
        if self.block_length < 1:
            raise ValueError(_t("simulation.check.block_length_trebuie"))
        if self.bootstrap_excursion not in BOOTSTRAP_EXCURSIONS:
            raise ValueError(_t("simulation.check.bootstrap_excursion_treb",
                                bootstrap_excursions=BOOTSTRAP_EXCURSIONS))
        if not 0.5 < self.confidence < 1:
            raise ValueError(_t("simulation.check.confidence_trebuie_sa"))
        if not self.fan_percentiles or any(not 0 < p < 100 for p in self.fan_percentiles):
            raise ValueError(_t("simulation.check.fan_percentiles_trebuie"))
        if self.periods_per_year < 1 or self.chunk_size < 2:
            raise ValueError(_t("simulation.check.periods_per_year"))
        if not 0 < self.drawdown_threshold < 1:
            raise ValueError(_t("simulation.check.drawdown_threshold_trebu"))

    def horizon_steps(self) -> dict[str, int]:
        """Pași per orizont, sortat crescător."""
        steps = {k: max(1, round(v * self.periods_per_year)) for k, v in self.horizons.items()}
        return dict(sorted(steps.items(), key=lambda kv: kv[1]))


# --------------------------------------------------------------------------- #
# Rezultate
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class HorizonStats:
    """Statistici ale unui model la un orizont.

    Attributes:
        label: Eticheta orizontului (ex. ``1y``).
        years / steps: Durata.
        percentiles: ``{p: randament terminal}``.
        mean / median: Randament terminal.
        prob_loss: P(randament < 0).
        prob_gain: ``{prag: P(randament >= prag)}``.
        prob_loss_beyond: ``{prag: P(randament <= -prag)}``.
        var / cvar: La ``confidence`` pe randamentul terminal (NEGATIVE).
        mdd_median / mdd_p5: Max drawdown pe parcurs (median; percentila 5 = scenariul prost).
        prob_drawdown: P(max drawdown <= -drawdown_threshold) la acest orizont.
        prob_hit_target / prob_hit_stop: P(atinge nivelul cel puțin o dată până la orizont); ``None`` dacă nivelul lipsește.
        prob_target_first: P(atinge ținta ÎNAINTE de stop, până la orizont); ``None`` dacă lipsește un nivel.
        returns: Eșantionul de randamente terminale (pentru histograme).
        prob_stop_first: P(atinge stopul ÎNAINTE de țintă, până la orizont); ``None`` dacă lipsește un nivel.
            Împreună cu ``prob_target_first``: P(niciunul până la orizont) = 1 − cele două.
    """

    label: str
    years: float
    steps: int
    percentiles: dict[float, float]
    mean: float
    median: float
    prob_loss: float
    prob_gain: dict[float, float]
    prob_loss_beyond: dict[float, float]
    var: float
    cvar: float
    mdd_median: float
    mdd_p5: float
    prob_drawdown: float
    prob_hit_target: float | None
    prob_hit_stop: float | None
    prob_target_first: float | None
    returns: np.ndarray = field(repr=False, compare=False)
    prob_stop_first: float | None = None
    #: În modul ``intraday``: aceleași mărimi verificate doar pe închideri, pentru comparație
    #: ``(P(țintă), P(stop), P(țintă înainte de stop), P(stop înainte de țintă))``; ``None`` în modul ``close``.
    close_levels: tuple[float | None, float | None, float | None, float | None] | None = None


@dataclass(frozen=True)
class ScenarioStats:
    """Rezultatul unui model la un orizont într-un scenariu de derivă (aceleași șocuri ca simularea principală).

    ``prob_target_first`` / ``prob_stop_first`` sunt ``None`` fără țintă și stop.
    """

    median: float
    p5: float
    p95: float
    prob_loss: float
    prob_target_first: float | None
    prob_stop_first: float | None


def scenario_rates(risk_free_rate: float, moderate: float = DEFAULT_MODERATE_DRIFT) -> dict[str, float]:
    """Ratele anuale ale scenariilor (:data:`SCENARIO_ORDER`); rf = 0 în setări → :data:`DEFAULT_SCENARIO_RF`.

    Raises:
        ValueError: rată nefinită sau ≤ −100%.
    """
    rates = {"zero": 0.0, "risk_free": risk_free_rate if risk_free_rate > 0 else DEFAULT_SCENARIO_RF,
             "moderat": moderate}
    for key, r in rates.items():
        if not math.isfinite(r) or not -1 < r <= 1:
            raise ValueError(_t("simulation.scenario_rates.rata_scenariului_trebuie", key=key, r=r))
    return rates


@dataclass(frozen=True)
class FanChart:
    """Banda de scenarii în timp: ``prices[p]`` = prețul la percentila ``p`` pentru fiecare pas."""

    steps: np.ndarray
    years: np.ndarray
    prices: dict[float, np.ndarray]


@dataclass(frozen=True)
class ModelResult:
    """Rezultatul complet al unui model.

    ``path_outputs`` = ``{orizont: {nume: valoare per traiectorie}}`` produse de ``path_hook`` (gol fără hook).
    """

    name: str
    label: str
    horizons: dict[str, HorizonStats]
    fan: FanChart
    details: dict[str, float]
    path_outputs: dict[str, dict[str, np.ndarray]] = field(default_factory=dict, repr=False, compare=False)
    #: ``{scenariu: {orizont: ScenarioStats}}`` (gol fără ``scenarios``).
    scenarios: dict[str, dict[str, ScenarioStats]] = field(default_factory=dict)
    #: Ca ``path_outputs``, pe scenariu: ``{scenariu: {orizont: {nume: valoare per traiectorie}}}``.
    scenario_outputs: dict[str, dict[str, dict[str, np.ndarray]]] = field(default_factory=dict, repr=False,
                                                                          compare=False)
    #: ``{"stop"/"target": {N: P(nivel atins în primele N bare; intraday: și între închideri)}}`` pentru N din :data:`HIT_BARS`.
    first_hit_by_bars: dict[str, dict[int, float]] = field(default_factory=dict)
    #: Rezultatul ``path_analyzer`` (``None`` fără analizor).
    analysis: object = field(default=None, repr=False, compare=False)
    #: În modul ``intraday``: ieșirile hook-ului cu ținta/stopul verificate doar pe închideri (comparație); altfel gol.
    close_path_outputs: dict[str, dict[str, np.ndarray]] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True)
class SimulationReport:
    """Rezultatul simulării pentru toate modelele.

    Attributes:
        spot: Prețul de start (ultima închidere).
        as_of: Data ultimei bare.
        levels: Nivelurile țintă/stop/intrare.
        config: Configurația folosită.
        models: Modelele rulate cu succes.
        skipped: ``{model: motiv}`` pentru cele sărite.
        calibration: Rezumatul calibrării (vol. istorică anualizată, n observații etc.).
        warnings: Avertismente pentru utilizator.
    """

    spot: float
    as_of: pd.Timestamp
    levels: TradeLevels
    config: SimulationConfig
    models: dict[str, ModelResult]
    skipped: dict[str, str]
    calibration: dict[str, float]
    warnings: list[str]
    #: Ratele anuale ale scenariilor de derivă rulate (gol dacă sensibilitatea a fost oprită).
    scenario_rates: dict[str, float] = field(default_factory=dict)

    @property
    def horizon_labels(self) -> list[str]:
        return list(self.config.horizon_steps())

    def spread(self, label: str, percentile: float) -> tuple[float, float] | None:
        """(min, max) între modele pentru percentila ``percentile`` la orizontul ``label``."""
        vals = [m.horizons[label].percentiles[percentile] for m in self.models.values()]
        return (min(vals), max(vals)) if vals else None


# --------------------------------------------------------------------------- #
# Generatoare de șocuri (zero-mean, log-randamente per pas) -> (n, H)
# --------------------------------------------------------------------------- #
ShockFn = Callable[[np.random.Generator, int, int], np.ndarray]
#: ``hook(ratio, horizon_steps) -> {orizont: {nume: array(n)}}``: primește traiectoriile unui bloc
#: (``ratio`` = preț / preț de start la închiderile 1..T, forma ``(n, T)``) și ``{orizont: pași}``.
#: Nu are acces la generatorul aleator, deci nu schimbă rezultatele brute (ex. ``instrument.execute_paths``).
PathHook = Callable[[np.ndarray, Mapping[str, int]], Mapping[str, Mapping[str, np.ndarray]]]
#: ``analyzer(ratio, horizon_steps, drift_step, var_step, periods_per_year[, touch_fn=]) -> orice``: primește TOATE
#: traiectoriile unui model (``(n_paths, T)``, după simulare), deriva pe pas folosită și varianța pe pas a modelului;
#: în modul ``intraday`` și ``touch_fn(ratio) -> {"target", "stop"}`` (atingerile pe traiectorii deplasate, cu aceleași
#: uniforme; un nivel pe care analiza nu-l are, cerut explicit, primește altele, dintr-un flux separat). La o analiză fără
#: niveluri ``touch_fn`` (``has_levels`` fals) ajunge doar la un analizor marcat ``touch_without_levels`` (grila de
#: niveluri, misiunea 38): dă doar închiderea forțată între închideri. Rezultatul ajunge în ``ModelResult.analysis``;
#: traiectoriile sunt eliberate după apel.
PathAnalyzer = Callable[[np.ndarray, Mapping[str, int], float, float, int], object]


def _gbm_shocks(sigma: float) -> ShockFn:
    def draw(rng: np.random.Generator, n: int, steps: int) -> np.ndarray:
        half = (n + 1) // 2
        z = rng.standard_normal((half, steps))
        return sigma * np.vstack([z, -z])[:n]  # variate antitetice

    return draw


BOOTSTRAP_EXCURSIONS = ("sampled", "bridge")


@dataclass(frozen=True)
class Excursions:
    """Excursia intraday a fiecărei zile, în log față de închiderea ACELEIAȘI zile: ``open`` = log(Open/Close),
    ``low`` = log(Low/Close) ≤ 0, ``high`` = log(High/Close) ≥ 0 (raporte din aceeași zi, deci valabile și pe prețul
    ajustat)."""

    open: np.ndarray
    low: np.ndarray
    high: np.ndarray


def bootstrap_excursions(frame: Any) -> Excursions | None:
    """Excursiile din Open/High/Low/Close; ``None`` dacă lipsesc sau nu sunt reale (High = Low = Close pe majoritatea
    zilelor, ex. date doar de închidere) — atunci rămâne podul brownian."""
    if not isinstance(frame, pd.DataFrame) or not {"Open", "High", "Low", "Close"} <= set(frame.columns):
        return None
    f = frame[["Open", "High", "Low", "Close"]].astype(float)
    c = f["Close"]
    real = ((f["High"] > c * (1 + 1e-9)) | (f["Low"] < c * (1 - 1e-9))).mean()
    if not np.isfinite(real) or real < 0.5:
        return None
    with np.errstate(divide="ignore", invalid="ignore"):
        op = np.log(f["Open"] / c)
        lo = np.minimum(np.log(f["Low"] / c), 0.0)
        hi = np.maximum(np.log(f["High"] / c), 0.0)
    clean = lambda s: np.nan_to_num(s.to_numpy(dtype=float), nan=0.0, posinf=0.0, neginf=0.0)  # noqa: E731
    return Excursions(pd.Series(clean(op), index=f.index), pd.Series(clean(lo), index=f.index),
                      pd.Series(clean(hi), index=f.index))


def _bootstrap_shocks(demeaned: np.ndarray, block_length: int, exc: Excursions | None = None) -> ShockFn:
    """Bootstrap staționar pe blocuri; cu ``exc``, ziua eșantionată aduce și excursia ei (``draw.last_exc``)."""
    m = demeaned.size
    restart = 1.0 / block_length

    def draw(rng: np.random.Generator, n: int, steps: int) -> np.ndarray:
        out = np.empty((n, steps))
        days = np.empty((n, steps), dtype=np.int64) if exc is not None else None
        idx = rng.integers(0, m, size=n)
        out[:, 0] = demeaned[idx]
        if days is not None:
            days[:, 0] = idx
        for t in range(1, steps):
            jump = rng.random(n) < restart
            idx = np.where(jump, rng.integers(0, m, size=n), (idx + 1) % m)
            out[:, t] = demeaned[idx]
            if days is not None:
                days[:, t] = idx
        if days is not None:
            draw.last_exc = {"open": exc.open[days], "low": exc.low[days], "high": exc.high[days]}  # type: ignore[attr-defined]
        return out

    return draw


def bootstrap_effective_var(demeaned: np.ndarray, block_length: int) -> float:
    """Varianța pe pas a sumei randamentelor în bootstrap-ul staționar (pe termen lung): γ0 + 2·Σ_k (1−p)^k·γ_k, cu γ_k
    autocovarianțele circulare ale seriei (eșantionarea continuă circular în bloc) și p = 1/lungimea medie a blocului."""
    d = np.asarray(demeaned, dtype=float)
    m = d.size
    spec = np.fft.rfft(d, n=m)
    acov = np.fft.irfft(spec * np.conj(spec), n=m) / m  # autocovarianțe circulare
    q = 1.0 - 1.0 / block_length
    if q <= 0.0:
        return float(acov[0])
    k_max = min(m - 1, int(math.ceil(math.log(1e-10) / math.log(q))))
    k = np.arange(1, k_max + 1)
    total = float(acov[0] + 2.0 * np.sum(q**k * acov[1:k_max + 1]))
    return max(total, 1e-6 * float(acov[0]))


def bridge_touch(prev_log: np.ndarray, log: np.ndarray, barrier_log: float, var: np.ndarray | float, u: np.ndarray,
                 below: bool) -> np.ndarray:
    """Nivelul atins în fiecare pas: la închidere SAU între închideri (pod brownian), ``(n, T)`` booleene.

    ``prev_log`` / ``log`` = log(preț/start) la începutul / sfârșitul pasului; ``below`` = nivel sub preț (stop).
    Cu ambele capete de aceeași parte, P(atins) = exp(−2·a·c/σ²), a și c = distanțele capetelor de la nivel (în log);
    nivelul e atins dacă ``u < P``. Formula nu depinde de deriva pasului (podul brownian e același).
    """
    a = prev_log - barrier_log
    c = log - barrier_log
    if not below:
        np.negative(a, out=a)
        np.negative(c, out=c)
    crossed = c <= 0
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        # −2·a·c/σ², aceleași operații în aceeași ordine ca ``-2.0 * a * c / var``, într-un singur tablou
        p = np.multiply(a, -2.0)
        p *= c
        p /= var
        hit = u_below_exp(u, p)
    # în afara podului P = 0, iar u ≥ 0 nu e niciodată < 0 → masca; „c > 0” nu mai trebuie: cu c ≤ 0 pasul e oricum
    # atins (``crossed``), iar cu c = NaN, P = NaN și u < NaN e fals — același rezultat ca ``(a > 0) & (c > 0)``
    return crossed | ((a > 0) & hit)


#: ``u_below_exp``: sub EXP_CUT, exp(x) < e^−7 ≈ 0,000912 < U_FLOOR, deci ``u < exp(x)`` e fals pentru orice u ≥ U_FLOOR.
EXP_CUT = -7.0
U_FLOOR = 1e-3


def u_below_exp(u: np.ndarray, x: np.ndarray) -> np.ndarray:
    """``u < np.exp(x)`` element cu element, EXACT, cu exponențiala calculată doar unde poate decide (``x`` e suprascris).

    Unde x < EXP_CUT și u ≥ U_FLOOR rezultatul e fals oricum (exp(x) < U_FLOOR ≤ u); acolo ``x`` rămâne negativ și
    ``u < x`` e tot fals (u ≥ 0). NaN rămâne NaN (fals în ambele variante). Restul (inclusiv orice u < U_FLOOR, ex. u = 0)
    primește exponențiala obișnuită. Departe de nivel (majoritatea pașilor) exponențiala nu se mai calculează."""
    need = x >= EXP_CUT
    need |= u < U_FLOOR
    np.exp(x, out=x, where=need)
    return u < x


class _TouchBase:
    """Partea atingerilor care NU depinde de nivel, pentru un raport ``(n, T)``: ``log`` = log(raport), ``prev`` = log
    la începutul fiecărui pas (pod brownian) sau, cu excursiile bootstrap-ului (``exc``), ``lo`` / ``op`` / ``hi`` =
    Low / Open / High ale pașilor (``hi`` doar la cerere: nivelurile fără țintă nu au nevoie de el). Calculată o dată
    și refolosită pentru oricâte niveluri; aceleași operații ca înainte, deci aceleași valori."""

    __slots__ = ("log", "prev", "exc", "lo", "op", "_hi")

    def __init__(self, ratio: np.ndarray, exc: Mapping[str, np.ndarray] | None) -> None:
        self.log = np.log(ratio)
        self.exc = exc
        self.prev = self.lo = self.op = self._hi = None
        if exc is not None:
            T = ratio.shape[1]
            self.lo = np.exp(self.log + exc["low"][:, :T])
            self.op = np.exp(self.log + exc["open"][:, :T])
        else:
            prev = np.empty_like(self.log)  # = hstack([zerouri, log[:, :-1]])
            prev[:, 0] = 0.0
            prev[:, 1:] = self.log[:, :-1]
            self.prev = prev

    @property
    def hi(self) -> np.ndarray:
        if self._hi is None:
            self._hi = np.exp(self.log + self.exc["high"][:, :self.log.shape[1]])  # type: ignore[index]
        return self._hi


def _garch_shocks(log_returns: np.ndarray) -> tuple[ShockFn, dict[str, float], float]:
    """Calibrează GJR-GARCH(1,1)-t. Întoarce (generator, detalii, varianța pe pas pe termen lung)."""
    if log_returns.size < MIN_GARCH_OBS:
        raise ModelUnavailableError(
            _t("simulation.garch_shocks.garch_are_nevoie", min_garch_obs=MIN_GARCH_OBS, size=log_returns.size)
        )
    try:
        from arch import arch_model
    except ImportError as exc:  # pragma: no cover - depinde de mediu
        raise ModelUnavailableError(_t("simulation.garch_shocks.pachetul_arch_nu")) from exc

    pct = log_returns * 100.0
    try:
        res = arch_model(pct, mean="Zero", vol="GARCH", p=1, o=1, q=1, dist="t", rescale=False).fit(
            disp="off", show_warning=False
        )
    except Exception as exc:  # noqa: BLE001 - arch aruncă tipuri variate
        raise ModelUnavailableError(_t("simulation.garch_shocks.calibrarea_garch_a", exc=exc)) from exc

    p = res.params
    omega_mle, alpha, gamma, beta = (float(p["omega"]), float(p["alpha[1]"]), float(p["gamma[1]"]), float(p["beta[1]"]))
    persistence = alpha + beta + gamma / 2.0
    if not np.isfinite(persistence) or persistence >= 0.9999:
        raise ModelUnavailableError(_t("simulation.garch_shocks.garch_nestationar_persis", persistence=persistence))
    # Variance targeting: varianța pe termen lung = varianța eșantionului (aceeași ca la GBM/bootstrap).
    # Liber, MLE cu Student-t cu ν mic poate pune ω/(1 − persistență) mult peste orice an observat
    # (BTC-USD 2021–2026: 78% anualizat vs 51% eșantion, maxim anual 64%), iar la 1–2 ani GARCH
    # ajunge să compare alt nivel de volatilitate, nu altă dinamică. Păstrăm α, γ, β, ν din MLE.
    long_run_var_pct = float(np.var(pct, ddof=1))
    omega = long_run_var_pct * (1.0 - persistence)
    var_t = long_run_var_pct  # refiltrăm varianța condițională cu ω țintit (start: nivelul pe termen lung)
    for r in pct[:-1]:
        var_t = omega + (alpha + (gamma if r < 0 else 0.0)) * r * r + beta * var_t
    last_var = var_t
    last_ret = float(pct[-1])
    # misiunea 37 (E9): volatilitatea „curentă” = prognoza la un pas, cu ultimul randament — cea cu care pornește
    # simularea (înainte se afișa σ_T, fără ultima zi: după o zi mare, mult prea mică)
    next_var = omega + (alpha + (gamma if last_ret < 0 else 0.0)) * last_ret**2 + beta * last_var
    long_run_var = long_run_var_pct / 1e4
    details = {
        "garch_alpha": alpha,
        "garch_gamma": gamma,
        "garch_beta": beta,
        "garch_persistence": persistence,
        "garch_nu": float(p["nu"]),
        "garch_current_vol_period": math.sqrt(next_var) / 100.0,
        "garch_long_run_vol_period": math.sqrt(long_run_var),
        "garch_long_run_vol_mle_period": math.sqrt(omega_mle / (1.0 - persistence)) / 100.0 if omega_mle > 0 else float("nan"),
    }

    nu = float(p["nu"])
    scale = math.sqrt((nu - 2.0) / nu)  # t standardizat la varianță 1

    def draw(rng: np.random.Generator, n: int, steps: int) -> np.ndarray:
        # Recursia GJR-GARCH(1,1) simulată direct cu generatorul nostru (reproductibilă);
        # ``arch.forecast(method="simulation")`` ignoră random_state în unele versiuni.
        # Șocul întors include −(σ_t² − σ²_lung)/2: cu deriva comună −σ²_lung/2, compensatorul total e −σ_t²/2 pe pas
        # (prețul mediu constant și când varianța de azi diferă de cea pe termen lung).
        out = np.empty((n, steps))
        step_var = np.empty((n, steps))
        var = np.full(n, next_var)
        for t in range(steps):
            step_var[:, t] = var
            eps = np.sqrt(var) * rng.standard_t(nu, size=n) * scale
            out[:, t] = eps
            var = omega + (alpha + gamma * (eps < 0)) * eps**2 + beta * var
        draw.last_var = step_var / 1e4  # type: ignore[attr-defined]  # varianța fiecărui pas (pod brownian)
        return out / 100.0 - 0.5 * (step_var / 1e4 - long_run_var)

    return draw, details, long_run_var


# --------------------------------------------------------------------------- #
# Simulatorul
# --------------------------------------------------------------------------- #
#: ``progress(fracție 0…1, text)``: progresul simulării, pentru interfață (nu influențează cifrele).
ProgressFn = Callable[[float, str], None]


class Simulator:
    """Rulează modelele și calculează statisticile pe orizonturi.

    Exemplu::

        report = Simulator(SimulationConfig(n_paths=5000)).run(prices, TradeLevels(100, 130, 90))
    """

    def __init__(self, config: SimulationConfig | None = None) -> None:
        self.config = config or SimulationConfig()

    def run(
        self,
        prices: pd.Series | pd.DataFrame,
        levels: TradeLevels | None = None,
        path_hook: PathHook | None = None,
        scenarios: Mapping[str, float] | None = None,
        path_analyzer: PathAnalyzer | None = None,
        start_price: float | None = None,
        progress: ProgressFn | None = None,
        analysis_only: bool = False,
    ) -> SimulationReport:
        """Calibrează și simulează.

        ``progress(fracție 0…1, text)`` (opțional) e apelat după fiecare bloc de traiectorii al fiecărui model; nu
        atinge generatorul, deci cifrele sunt identice cu sau fără el.

        ``analysis_only`` (doar cu ``path_analyzer``, fără ``path_hook`` și ``scenarios``): se calculează DOAR
        rezultatul analizorului (``ModelResult.analysis``), pe exact aceleași traiectorii și uniforme; statisticile pe
        orizonturi, banda și loviturile nu se calculează (``horizons`` / ``first_hit_by_bars`` goale, ``fan`` gol).
        Pentru rulările repetate ale validării; aplicația nu îl folosește.

        ``start_price`` (opțional) = prețul de start S0 al traiectoriilor, în unitatea datelor (implicit ultima
        închidere): prețul de execuție al analizei (prețul mediu al cotației la intrarea la piață, sau limita unui ordin
        limită). Calibrarea folosește tot istoricul; modelele lucrează pe randamente, deci doar nivelul de pornire se
        schimbă.

        ``path_hook`` (opțional) se aplică fiecărui bloc de traiectorii; rezultatele lui ajung în
        ``ModelResult.path_outputs`` (folosit pentru costurile și mecanica instrumentului).

        ``scenarios`` (opțional) = ``{nume: rată anuală}``: pentru fiecare, aceleași șocuri cu deriva la care prețul
        mediu crește cu acea rată (ca ``risk_free``, cu corecția Jensen) → ``ModelResult.scenarios``. Rezultatele
        principale nu se schimbă (nici generatorul, nici traiectoriile principale nu sunt atinse).

        ``path_analyzer`` (opțional) primește, pentru fiecare model, toate traiectoriile după simulare
        (:data:`PathAnalyzer`); memoria lor se eliberează după apel.

        Raises:
            SimulationError: date insuficiente sau niciun model disponibil.
            InvalidPriceDataError: preț invalid.
        """
        cfg = self.config
        levels = levels or TradeLevels()
        rates = dict(scenarios or {})
        for key, r in rates.items():
            if not math.isfinite(r) or r <= -1:
                raise ValueError(_t("simulation.run.rata_scenariului_trebuie", key=key, r=r))
        if analysis_only and (path_analyzer is None or path_hook is not None or rates):
            raise ValueError(_t("simulation.run.analysis_only"))
        close = extract_close(prices)
        window = max(MIN_OBS + 1, int(round(cfg.calibration_years * cfg.periods_per_year)) + 1)
        close = close.iloc[-window:]
        if close.size < MIN_OBS + 1:
            raise SimulationError(_t("simulation.run.prea_putine_date", size=close.size, p1=MIN_OBS + 1))

        log_ret = np.diff(np.log(close.to_numpy(dtype=float)))
        last_close = float(close.iloc[-1])
        self._excursions = None  # aliniate cu ``log_ret`` (zilele 1..n ale ferestrei)
        if cfg.bootstrap_excursion == "sampled" and cfg.levels_mode == "intraday":
            exc = bootstrap_excursions(prices)
            if exc is not None:
                days = close.index[1:]
                self._excursions = Excursions(*(np.nan_to_num(s.reindex(days).to_numpy(dtype=float))
                                                for s in (exc.open, exc.low, exc.high)))
        if start_price is not None and not (math.isfinite(start_price) and start_price > 0):
            raise ValueError(_t("simulation.run.pretul_de_start", start_price=start_price))
        spot = float(start_price) if start_price is not None else last_close
        ppy = cfg.periods_per_year
        sigma = float(np.std(log_ret, ddof=1))
        mu_log = float(np.mean(log_ret))
        warnings: list[str] = []
        if close.size < window:
            warnings.append(
                _t("simulation.run.istoric_mai_scurt", p1=close.size - 1, p2=window - 1)
            )
        for name, level, bad in (
            (_t("simulation.run.tinta"), levels.target, levels.target is not None and spot >= levels.target),
            ("stop", levels.stop, levels.stop is not None and spot <= levels.stop),
        ):
            if bad:
                warnings.append(_t("simulation.run.pretul_curent_este", spot=spot, name=name, level=level))
        if levels.entry is not None and abs(levels.entry / spot - 1) > 0.05:
            warnings.append(
                _t("simulation.run.pretul_de_intrare", entry=levels.entry, spot=spot)
            )

        seeds = np.random.SeedSequence(cfg.seed).spawn(len(MODEL_ORDER))
        results: dict[str, ModelResult] = {}
        skipped: dict[str, str] = {}
        active = [n for n in MODEL_ORDER if n in cfg.models]
        for i, name in enumerate(MODEL_ORDER):
            if name not in cfg.models:
                continue
            k = active.index(name)
            self._progress = (None if progress is None else
                              (lambda done, k=k, label=model_labels()[name]:
                               progress((k + done) / len(active), _t("simulation.run.din_traiectorii", label=label,
                                                                     p1=done * 100))))
            rng = np.random.default_rng(seeds[i])
            try:
                shock, details, var_step, comp_var = self._build_model(name, log_ret, sigma)
                drift = self._drift(cfg, mu_log, comp_var)
                deltas = {k: (math.log1p(r) / cfg.periods_per_year - 0.5 * comp_var) - drift for k, r in rates.items()}
                results[name] = self._simulate(name, shock, drift, spot, levels, rng, details, path_hook, deltas,
                                               path_analyzer, var_step, i, comp_var, analysis_only)
            except ModelUnavailableError as exc:
                reason = exc.args[0] if exc.args else str(exc)  # textul cu rețeta lui, nu excepția (misiunea 38, E3)
                skipped[name] = reason
                warnings.append(_t("simulation.run.modelul_sarit", p1=model_labels()[name], exc=reason))
                logger.warning(_t("simulation.run.model_s_sarit"), name, exc)
            if progress is not None:
                progress((k + 1) / len(active), _t("simulation.run.gata", p1=model_labels()[name]))
        self._progress = None
        if not results:
            raise SimulationError(_t("simulation.run.niciun_model_nu") + "; ".join(skipped.values()))

        calibration = {
            "n_returns": float(log_ret.size),
            "vol_annual": sigma * math.sqrt(ppy),
            "mean_log_return_annual": mu_log * ppy,
            "skew": float(pd.Series(log_ret).skew()),
            "excess_kurtosis": float(pd.Series(log_ret).kurt()),
        }
        return SimulationReport(
            spot=spot,
            as_of=pd.Timestamp(close.index[-1]),
            levels=levels,
            config=cfg,
            models=results,
            skipped=skipped,
            calibration=calibration,
            warnings=warnings,
            scenario_rates=rates,
        )

    # ------------------------------ Interne --------------------------------- #
    def _build_model(self, name: str, log_ret: np.ndarray,
                     sigma: float) -> tuple[ShockFn, dict[str, float], float, float]:
        """``(șocuri, detalii, varianța pe un pas (pod brownian), varianța compensatorului derivei)``."""
        if name == "gbm":
            return _gbm_shocks(sigma), {"vol_period": sigma}, sigma**2, sigma**2
        demeaned = log_ret - log_ret.mean()
        if name == "bootstrap":
            var1 = float(np.var(demeaned))
            eff = bootstrap_effective_var(demeaned, self.config.block_length)
            exc = getattr(self, "_excursions", None)
            details = {"block_length": float(self.config.block_length), "effective_var_ratio": eff / var1}
            if exc is not None:
                details["excursion"] = 1.0  # excursia intraday eșantionată din aceeași zi (nu podul brownian)
            return _bootstrap_shocks(demeaned, self.config.block_length, exc), details, var1, eff
        shock, details, long_run_var = _garch_shocks(log_ret)
        return shock, details, long_run_var, long_run_var  # compensatorul condiționat e în șocuri (−(σ_t² − σ²)/2)

    @staticmethod
    def _drift(cfg: SimulationConfig, mu_log: float, var_step: float) -> float:
        """Derivă log per pas. ``zero``/``risk_free`` corectate Jensen (-σ²/2) ca E[S] să urmeze mediul ales."""
        if cfg.drift_mode == "historical":
            return mu_log
        base = 0.0 if cfg.drift_mode == "zero" else math.log1p(cfg.risk_free_rate) / cfg.periods_per_year
        return base - 0.5 * var_step

    def _simulate(
        self,
        name: str,
        shock: ShockFn,
        drift: float,
        spot: float,
        levels: TradeLevels,
        rng: np.random.Generator,
        details: dict[str, float],
        path_hook: PathHook | None = None,
        deltas: Mapping[str, float] | None = None,
        path_analyzer: PathAnalyzer | None = None,
        var_step: float = 0.0,
        bridge_index: int = 0,
        comp_var: float | None = None,
        analysis_only: bool = False,
    ) -> ModelResult:
        cfg = self.config
        hsteps = cfg.horizon_steps()
        labels = list(hsteps)
        idx = np.array([hsteps[k] for k in labels]) - 1  # coloane 0-based
        max_steps = max(hsteps.values())
        grid = np.unique(
            np.concatenate([np.linspace(1, max_steps, min(FAN_GRID_POINTS, max_steps)).round().astype(int), idx + 1])
        )
        t_ratio = None if levels.target is None else levels.target / spot
        s_ratio = None if levels.stop is None else levels.stop / spot
        sentinel = max_steps + 1

        terminal, mdds, fan_cols, first_t, first_s = [], [], [], [], []
        hooked: list[Mapping[str, Mapping[str, np.ndarray]]] = []
        intraday = cfg.levels_mode == "intraday" and (t_ratio is not None or s_ratio is not None)
        brng = np.random.default_rng(np.random.SeedSequence([cfg.seed, BRIDGE_STREAM, bridge_index])) if intraday else None
        # grila unei analize fără niveluri (misiunea 38, E8): aceleași uniforme / Low eșantionat ale închiderii forțate
        keep_aux = intraday or (cfg.levels_mode == "intraday"
                                and bool(getattr(path_analyzer, "touch_without_levels", False)))
        # închiderea forțată intraday (CFD): uniforme separate, chiar și fără țintă / stop
        co_bridge = cfg.levels_mode == "intraday" and path_hook is not None
        crng = (np.random.default_rng(np.random.SeedSequence([cfg.seed, CLOSEOUT_STREAM, bridge_index]))
                if co_bridge else None)
        first_t_close: list[np.ndarray] = []  # în modul intraday: aceleași lovituri doar pe închideri (comparație)
        first_s_close: list[np.ndarray] = []
        hooked_close: list[Mapping[str, Mapping[str, np.ndarray]]] = []
        kept_aux: list[tuple[np.ndarray | None, np.ndarray | None, np.ndarray | float]] = []
        # scenariile cu derivă diferită: traiectoria × exp(Δ·t) pe aceleași șocuri; Δ = 0 → refolosește principala
        shifted = {k: np.exp(d * np.arange(1, max_steps + 1)) for k, d in (deltas or {}).items() if d != 0.0}
        sc_term: dict[str, list[np.ndarray]] = {k: [] for k in shifted}
        sc_ft: dict[str, list[np.ndarray]] = {k: [] for k in shifted}
        sc_fs: dict[str, list[np.ndarray]] = {k: [] for k in shifted}
        sc_hooked: dict[str, list[Mapping[str, Mapping[str, np.ndarray]]]] = {k: [] for k in shifted}
        kept: list[np.ndarray] = []  # doar pentru ``path_analyzer``
        remaining = cfg.n_paths
        while remaining > 0:
            n = min(cfg.chunk_size, remaining)
            remaining -= n
            if getattr(self, "_progress", None) is not None and remaining < cfg.n_paths - n:
                self._progress((cfg.n_paths - remaining - n) / cfg.n_paths)  # blocul anterior s-a terminat
            ratio = np.exp(np.cumsum(drift + shock(rng, n, max_steps), axis=1))
            if not np.isfinite(ratio).all():
                raise ModelUnavailableError(_t("simulation.simulate.simularea_a_produs"))
            if analysis_only:  # aceleași extrageri ca mai jos (șocuri, apoi uniformele stopului și ale țintei), fără statistici
                v = getattr(shock, "last_var", None)
                v = var_step if v is None else v
                exc = getattr(shock, "last_exc", None) if cfg.levels_mode == "intraday" else None
                kept.append(ratio)
                if keep_aux:
                    u_s = brng.random((n, max_steps)) if brng is not None and s_ratio else None
                    u_t = brng.random((n, max_steps)) if brng is not None and t_ratio else None
                    kept_aux.append((u_t, u_s, v, None, exc))  # fără hook nu există uniformele închiderii forțate
                continue
            terminal.append(ratio[:, idx] - 1.0)
            run_max = np.maximum(np.maximum.accumulate(ratio, axis=1), 1.0)
            mdds.append(np.minimum.accumulate(ratio / run_max - 1.0, axis=1)[:, idx])
            fan_cols.append(ratio[:, grid - 1])
            ft_c = self._first_hit(ratio >= t_ratio, sentinel) if t_ratio else None
            fs_c = self._first_hit(ratio <= s_ratio, sentinel) if s_ratio else None
            touch = None
            v = getattr(shock, "last_var", None)
            v = var_step if v is None else v
            exc = getattr(shock, "last_exc", None) if cfg.levels_mode == "intraday" else None
            u_c = crng.random((n, max_steps)) if crng is not None and exc is None else None
            u_t = u_s = None
            if intraday:
                assert brng is not None
                u_s = brng.random((n, max_steps)) if s_ratio else None
                u_t = brng.random((n, max_steps)) if t_ratio else None
                touch = self._touches(ratio, t_ratio, s_ratio, v, u_t, u_s, exc)
                first_t.append(self._first_hit(touch["target"], sentinel) if t_ratio else None)
                first_s.append(self._first_hit(touch["stop"], sentinel) if s_ratio else None)
                first_t_close.append(ft_c)
                first_s_close.append(fs_c)
            else:
                first_t.append(ft_c)
                first_s.append(fs_c)
            if u_c is not None:  # bariera de marjă între închideri (instrument.execute_paths)
                touch = {**(touch or {"target": None, "stop": None}), "closeout_u": u_c, "var": v}
            elif exc is not None and path_hook is not None and touch is None:  # fără niveluri: Low-ul eșantionat
                touch = self._touches(ratio, None, None, v, None, None, exc)
            if path_hook is not None:
                if touch is None:
                    hooked.append(path_hook(ratio, hsteps))
                else:
                    hooked.append(path_hook(ratio, hsteps, touch=touch))
                    hooked_close.append(path_hook(ratio, hsteps))
            if path_analyzer is not None:
                kept.append(ratio)
                if keep_aux:
                    kept_aux.append((u_t, u_s, v, u_c, exc))
            for k, growth in shifted.items():
                r_k = ratio * growth
                sc_term[k].append(r_k[:, idx] - 1.0)
                touch_k = self._touches(r_k, t_ratio, s_ratio, v, u_t, u_s, exc) if intraday else None
                if u_c is not None:
                    touch_k = {**(touch_k or {"target": None, "stop": None}), "closeout_u": u_c, "var": v}
                if t_ratio:
                    sc_ft[k].append(self._first_hit(touch_k["target"] if touch_k else r_k >= t_ratio, sentinel))
                if s_ratio:
                    sc_fs[k].append(self._first_hit(touch_k["stop"] if touch_k else r_k <= s_ratio, sentinel))
                if path_hook is not None:
                    sc_hooked[k].append(path_hook(r_k, hsteps) if touch_k is None
                                        else path_hook(r_k, hsteps, touch=touch_k))

        def analyze() -> object:
            if path_analyzer is None:
                return None
            all_paths = np.vstack(kept)
            kept.clear()
            if keep_aux:
                out = path_analyzer(all_paths, hsteps, drift, var_step if comp_var is None else comp_var,
                                    cfg.periods_per_year,
                                    touch_fn=self._touch_fn(kept_aux, t_ratio, s_ratio, bridge_index))
            else:
                out = path_analyzer(all_paths, hsteps, drift, var_step if comp_var is None else comp_var,
                                    cfg.periods_per_year)
            kept_aux.clear()
            return out

        if analysis_only:
            empty = np.zeros(0)
            return ModelResult(name=name, label=model_labels()[name], horizons={},
                               fan=FanChart(steps=empty, years=empty, prices={}),
                               details=dict(details, drift_period=drift), analysis=analyze())

        term = np.vstack(terminal)
        mdd = np.vstack(mdds)
        fan_ratio = np.vstack(fan_cols)
        ft = np.concatenate(first_t) if t_ratio else None
        fs = np.concatenate(first_s) if s_ratio else None
        ft_close = np.concatenate(first_t_close) if intraday and t_ratio else None
        fs_close = np.concatenate(first_s_close) if intraday and s_ratio else None

        stats: dict[str, HorizonStats] = {}
        for j, label in enumerate(labels):
            steps = hsteps[label]
            r = term[:, j]
            q = float(np.quantile(r, 1 - cfg.confidence))
            tail = r[r <= q]
            stats[label] = HorizonStats(
                label=label,
                years=steps / cfg.periods_per_year,
                steps=steps,
                percentiles={p: float(np.percentile(r, p)) for p in cfg.fan_percentiles},
                mean=float(r.mean()),
                median=float(np.median(r)),
                prob_loss=float((r < 0).mean()),
                prob_gain={x: float((r >= x).mean()) for x in cfg.gain_thresholds},
                prob_loss_beyond={x: float((r <= -x).mean()) for x in cfg.loss_thresholds},
                var=q,
                cvar=float(tail.mean()) if tail.size else q,
                mdd_median=float(np.median(mdd[:, j])),
                mdd_p5=float(np.percentile(mdd[:, j], 5)),
                prob_drawdown=float((mdd[:, j] <= -cfg.drawdown_threshold).mean()),
                prob_hit_target=None if ft is None else float((ft <= steps).mean()),
                prob_hit_stop=None if fs is None else float((fs <= steps).mean()),
                prob_target_first=(
                    None
                    if ft is None or fs is None
                    else float(((ft <= steps) & (ft < fs)).mean())
                ),
                returns=r,
                prob_stop_first=(
                    None
                    if ft is None or fs is None
                    else float(((fs <= steps) & self._stop_before(fs, ft, intraday)).mean())
                ),
                close_levels=self._level_probs(ft_close, fs_close, steps) if intraday else None,
            )

        full_grid = np.concatenate([[0], grid])
        prices = {
            p: spot * np.concatenate([[1.0], np.percentile(fan_ratio, p, axis=0)]) for p in cfg.fan_percentiles
        }
        fan = FanChart(steps=full_grid, years=full_grid / cfg.periods_per_year, prices=prices)
        details = dict(details, drift_period=drift)
        path_outputs = self._merge_hooked(hooked)
        scenarios: dict[str, dict[str, ScenarioStats]] = {}
        scenario_outputs: dict[str, dict[str, dict[str, np.ndarray]]] = {}
        for k in deltas or {}:
            if k in shifted:
                scenarios[k] = self._scenario_stats(
                    np.vstack(sc_term[k]), hsteps, labels,
                    np.concatenate(sc_ft[k]) if t_ratio else None, np.concatenate(sc_fs[k]) if s_ratio else None,
                    intraday)
                scenario_outputs[k] = self._merge_hooked(sc_hooked[k])
            else:  # aceeași derivă ca simularea principală: exact aceleași traiectorii
                scenarios[k] = self._scenario_stats(term, hsteps, labels, ft, fs, intraday)
                scenario_outputs[k] = path_outputs
        first_hits = {key: {k: float((arr <= k).mean()) for k in HIT_BARS if k <= max_steps}
                      for key, arr in (("stop", fs), ("target", ft)) if arr is not None}
        analysis = analyze()
        return ModelResult(name=name, label=model_labels()[name], horizons=stats, fan=fan, details=details,
                           path_outputs=path_outputs, scenarios=scenarios, scenario_outputs=scenario_outputs,
                           first_hit_by_bars=first_hits, analysis=analysis,
                           close_path_outputs=self._merge_hooked(hooked_close))

    @staticmethod
    def _touches(ratio: np.ndarray, t_ratio: float | None, s_ratio: float | None, var: np.ndarray | float,
                 u_t: np.ndarray | None, u_s: np.ndarray | None,
                 exc: Mapping[str, np.ndarray] | None = None) -> dict[str, np.ndarray | None]:
        """Ținta / stopul atinse în fiecare pas (închidere sau pod brownian), cu uniformele date (aceleași pe scenarii).

        Cu ``exc`` (bootstrap, excursia eșantionată din aceeași zi): Low / High / Open ale pasului = închiderea
        simulată × raportul zilei eșantionate; atins = Low ≤ stop / High ≥ țintă; deschiderea dincolo de nivel = gap,
        ieșire la Open; stop și țintă în aceeași bară → stop (ca rejucarea). Cheile ``low`` / ``open`` fac ca și
        închiderea forțată CFD să fie verificată pe Low-ul eșantionat (``high``: avertizarea peste levier, misiunea 39)."""
        return Simulator._touches_at(_TouchBase(ratio, exc), t_ratio, s_ratio, var, u_t, u_s)

    @staticmethod
    def _touches_at(base: "_TouchBase", t_ratio: float | None, s_ratio: float | None, var: np.ndarray | float,
                    u_t: np.ndarray | None, u_s: np.ndarray | None) -> dict[str, np.ndarray | None]:
        """:meth:`_touches` pe partea independentă de nivel deja calculată (``base``)."""
        if base.exc is not None:
            lo, op = base.lo, base.op
            out: dict[str, np.ndarray | None] = {"target": None, "stop": None, "low": lo, "open": op, "high": base.hi}
            gap_s = op <= s_ratio if s_ratio else None
            gap_t = op >= t_ratio if t_ratio else None
            if s_ratio:
                stop = lo <= s_ratio
                out["stop"] = stop & ~gap_t if gap_t is not None else stop
                out["stop_exit"] = np.where(gap_s, op, s_ratio)
            if t_ratio:
                target = base.hi >= t_ratio
                out["target"] = target & ~gap_s if gap_s is not None else target
                out["target_exit"] = np.where(gap_t, op, t_ratio)
            return out
        log, prev = base.log, base.prev
        return {
            "target": None if t_ratio is None or u_t is None else bridge_touch(prev, log, math.log(t_ratio), var, u_t, False),
            "stop": None if s_ratio is None or u_s is None else bridge_touch(prev, log, math.log(s_ratio), var, u_s, True),
        }

    def _touch_fn(self, aux: list[tuple[np.ndarray | None, np.ndarray | None, np.ndarray | float]],
                  t_ratio: float | None, s_ratio: float | None, bridge_index: int = 0):  # type: ignore[no-untyped-def]
        """Pentru ``path_analyzer``: atingerile pe traiectorii DEPLASATE (alte derive), cu aceleași uniforme. Un nivel cerut
        explicit (``levels``) pe care analiza NU îl are (ex. grila cu o analiză doar cu stop) primește uniforme dintr-un
        flux separat (:data:`GRID_BRIDGE_STREAM`, misiunea 37, E8), generate o dată, la cerere: nimic din analiză nu se
        schimbă, iar fără ele nivelul nu era verificat niciodată între închideri (P(țintă întâi) = 0 la GBM / GARCH).

        ``touch_fn.prepare(ratio)`` întoarce ``f(levels)`` = ``touch_fn(ratio, levels)`` cu partea independentă de nivel
        (log, pasul anterior, Low / Open / High eșantionate) calculată o singură dată — pentru mai multe niveluri pe
        aceleași traiectorii (pragurile validării, grila de niveluri). Aceleași valori, bit cu bit.

        ``prepare(ratio[r0:r1], rows=slice(r0, r1))`` lucrează pe un bloc de rânduri (uniformele, varianța și excursiile
        aceluiași bloc): toate operațiile sunt pe element / pe rând, deci blocurile puse cap la cap dau exact rezultatul
        pe toată matricea, cu tablouri care încap în cache."""
        u_t = np.vstack([a[0] for a in aux]) if t_ratio is not None else None
        u_s = np.vstack([a[1] for a in aux]) if s_ratio is not None else None
        matrix = not np.isscalar(aux[0][2]) if aux else False
        var = np.vstack([a[2] for a in aux]) if matrix else (aux[0][2] if aux else 0.0)
        u_c = np.vstack([a[3] for a in aux]) if aux and aux[0][3] is not None else None
        exc = ({k: np.vstack([a[4][k] for a in aux]) for k in ("open", "low", "high")}
               if aux and len(aux[0]) > 4 and aux[0][4] is not None else None)
        shape = next((u.shape for u in (u_t, u_s) if u is not None), None)  # (traiectorii, pași)
        missing: dict[int, np.ndarray] = {}  # 0 = ținta, 1 = stopul

        def fresh(kind: int) -> np.ndarray | None:
            """Uniformele unui nivel pe care analiza nu-l are (reproductibile pe sămânță, model și nivel)."""
            if exc is not None or shape is None:
                return None  # cu excursii eșantionate nu e nevoie de uniforme
            if kind not in missing:
                seq = np.random.SeedSequence([self.config.seed, GRID_BRIDGE_STREAM, bridge_index, kind])
                missing[kind] = np.random.default_rng(seq).random(shape)
            return missing[kind]

        def prepare(ratio: np.ndarray, rows: slice | None = None):  # type: ignore[no-untyped-def]
            T = ratio.shape[1]
            r = slice(None) if rows is None else rows
            var_t = var[r, :T] if matrix else var  # type: ignore[index]
            base = _TouchBase(ratio, None if exc is None else {k: a[r, :T] for k, a in exc.items()})

            def at(levels: tuple[float | None, float | None] | None = None) -> dict[str, np.ndarray | None]:
                t, s = (t_ratio, s_ratio) if levels is None else levels
                ut, us = u_t, u_s
                if levels is not None:  # doar nivelurile cerute explicit; ``levels=None`` = exact ale analizei
                    ut = fresh(0) if u_t is None and t is not None else u_t
                    us = fresh(1) if u_s is None and s is not None else u_s
                out = self._touches_at(base, t, s, var_t,
                                       None if ut is None or t is None else ut[r, :T],
                                       None if us is None or s is None else us[r, :T])
                if u_c is not None:
                    out.update(closeout_u=u_c[r, :T], var=var_t)
                return out
            return at

        def touch_fn(ratio: np.ndarray, levels: tuple[float | None, float | None] | None = None
                     ) -> dict[str, np.ndarray | None]:
            """``levels`` = ``(țintă, stop)`` ca rapoarte (grila de niveluri): aceleași uniforme, alte niveluri."""
            return prepare(ratio)(levels)
        touch_fn.prepare = prepare  # type: ignore[attr-defined]
        touch_fn.has_levels = t_ratio is not None or s_ratio is not None  # type: ignore[attr-defined]
        return touch_fn

    @staticmethod
    def _stop_before(fs: np.ndarray, ft: np.ndarray, ties_to_stop: bool) -> np.ndarray:
        """Stopul înaintea țintei; în modul intraday, același pas → stop (conservator; pe închideri nu există egalitate)."""
        return fs <= ft if ties_to_stop else fs < ft

    def _level_probs(self, ft: np.ndarray | None, fs: np.ndarray | None, steps: int
                     ) -> tuple[float | None, float | None, float | None, float | None]:
        """(P(țintă), P(stop), P(țintă înainte de stop), P(stop înainte de țintă)) din primele lovituri (pe închideri)."""
        both = ft is not None and fs is not None
        return (
            None if ft is None else float((ft <= steps).mean()),
            None if fs is None else float((fs <= steps).mean()),
            float(((ft <= steps) & (ft < fs)).mean()) if both else None,  # type: ignore[operator]
            float(((fs <= steps) & (fs < ft)).mean()) if both else None,  # type: ignore[operator]
        )

    @staticmethod
    def _merge_hooked(hooked: list[Mapping[str, Mapping[str, np.ndarray]]]) -> dict[str, dict[str, np.ndarray]]:
        """Lipește ieșirile hook-ului de pe blocuri: ``{orizont: {nume: array}}``."""
        if not hooked:
            return {}
        return {label: {key: np.concatenate([chunk[label][key] for chunk in hooked]) for key in hooked[0][label]}
                for label in hooked[0]}

    @staticmethod
    def _scenario_stats(term: np.ndarray, hsteps: Mapping[str, int], labels: list[str], ft: np.ndarray | None,
                        fs: np.ndarray | None, ties_to_stop: bool = False) -> dict[str, ScenarioStats]:
        """Statisticile unui scenariu, cu aceleași definiții ca ``HorizonStats`` (percentile, ținta/stopul pe închideri)."""
        out = {}
        for j, label in enumerate(labels):
            steps = hsteps[label]
            r = term[:, j]
            both = ft is not None and fs is not None
            out[label] = ScenarioStats(
                median=float(np.median(r)), p5=float(np.percentile(r, 5)), p95=float(np.percentile(r, 95)),
                prob_loss=float((r < 0).mean()),
                prob_target_first=float(((ft <= steps) & (ft < fs)).mean()) if both else None,  # type: ignore[operator]
                prob_stop_first=(float(((fs <= steps) & ((fs <= ft) if ties_to_stop else (fs < ft))).mean())  # type: ignore[operator]
                                 if both else None),
            )
        return out

    @staticmethod
    def _first_hit(hit: np.ndarray, sentinel: int) -> np.ndarray:
        """Primul pas (1-based) în care ``hit`` e adevărat; ``sentinel`` dacă niciodată."""
        return np.where(hit.any(axis=1), hit.argmax(axis=1) + 1, sentinel)


def model_labels() -> dict:
    """MODEL_LABELS (în limba curentă)."""
    return {
        'gbm': _t("simulation.model_labels.gbm"),
        'bootstrap': _t("simulation.model_labels.bootstrap"),
        'garch': _t("simulation.model_labels.garch"),
    }


def levels_mode_labels() -> dict:
    """LEVELS_MODE_LABELS (în limba curentă)."""
    return {
        'close': _t("simulation.levels_mode_labels.close"),
        'intraday': _t("simulation.levels_mode_labels.intraday"),
    }


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "MODEL_LABELS": model_labels,
    "LEVELS_MODE_LABELS": levels_mode_labels,
})
