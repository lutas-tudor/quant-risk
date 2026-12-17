"""tail_note.py — nota despre probabilitățile mici de atingere (misiunea 12, domeniul în 12.1). Doar text: nicio cifră
calculată nu se schimbă.

Calibrarea din misiunea 10 (``validation/out/BARIERE.md``, secțiunea „Probabilitățile mici”) a arătat că, pentru barierele
fixe în jos de 10–25% (stopul, avertizarea de marjă și închiderea forțată au același mecanism de atingere), o
probabilitate afișată sub 5% s-a realizat mai des (în medie 1,7% prezis, 4,6% realizat), iar cele mari au fost prea mari.
Semnul erorii se schimbă cu regimul (2020 subestimat, 2023–2026 supraestimat), deci aplicația NU corectează cifrele:
lângă orice probabilitate de stop, de avertizare de marjă sau de închidere forțată afișată sub :data:`THRESHOLD`, o notă.
Nota are cifre DOAR în domeniul pe care s-a măsurat tabelul (:func:`covered`, ``out/m12_1_domeniu.md``); în afara lui,
o frază fără cifre.

* :func:`section_values` — valorile afișate de fiecare secțiune a raportului (aceleași selecții ca tabelele lor), fiecare
  cu mecanismul și verdictul „în domeniu”; :func:`assess` / :func:`assess_analysis` — secțiunile cu cel puțin o valoare
  AFIȘATĂ sub 5% (4,9% da, 5,0% nu) și mecanismele lor, în domeniu și în afara lui (:class:`Assessment`);
* :func:`block_sentences` — nota din raport și din aplicație („Detaliat”), o singură dată: cu cifre (cel mult 3
  propoziții, frecvențe naturale) și / sau fraza fără cifre; :func:`ref_text` — trimiterea scurtă din secțiuni (sub 50
  de caractere: o frază lungă repetată e interzisă de test);
* :func:`plain_sentence` („Pe scurt”, ambele moduri), :func:`about_lines` („Despre și limite”).

Cifrele din text sunt constantele de mai jos, copiate din fișierele evaluării; testul le compară cu fișierele și cu
``BARIERE.md``.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from i18n import date as fmt_date
from i18n import num, pct, t

#: Pragul: o probabilitate AFIȘATĂ (procent cu o zecimală, ca în tabele) sub 5% primește nota.
THRESHOLD = 0.05
#: Sursa cifrelor (fișierul din repo și data secțiunii „Probabilitățile mici”; predicțiile sunt din 30.10.2026).
SOURCE = "validation/out/BARIERE.md"
SOURCE_DATE = dt.date(2026, 10, 31)
N_ENTRIES = 7952
N_INSTRUMENTS = 103
PERIOD = "2016–2026"

# --------------------------------------------------------------------------- #
# Domeniul tabelului (out/m12_1_domeniu.md): ce s-a măsurat în misiunea 10
# --------------------------------------------------------------------------- #
#: Distanța barierei sub prețul de start S0 (pragurile 10 / 12,5 / 15 / 20 / 25%), capete incluse.
DOMAIN_DEPTH = (0.10, 0.25)
#: Orizontul în bare, capete incluse: 60–252 (252 = un an de tranzacționare; decizia autorului din misiunea 12.2 — testul
#: a măsurat 60, 120 și 250, iar orizontul de 1 an al aplicației are 252 de bare).
DOMAIN_BARS = (60, 252)
DOMAIN_BARS_PER_YEAR = 252
DOMAIN_DRIFT = "zero"
DOMAIN_WINDOW = 5.0
DOMAIN_MODE = "intraday"
DOMAIN_MODELS = frozenset({"gbm", "bootstrap", "garch"})
#: Toleranța capetelor distanței (1 − 0,9 = 0,0999…98 în virgulă mobilă e tot 10%).
DEPTH_TOL = 1e-9
#: Mecanismele (ordinea din text).
MECHANISMS = ("stop", "margin_warning", "closeout")
#: Setările care pot diferi de cele măsurate (identificatorii din :func:`setting_gaps`).
SETTINGS = ("drift", "window", "levels_mode", "bars_per_year", "models", "excursion")


@dataclass(frozen=True)
class BinStats:
    """Un interval de probabilitate prezisă: media prezisă, frecvența realizată și IC 95% pe clustere, n efectiv."""

    predicted: float
    observed: float
    observed_low: float
    observed_high: float
    n_eff: float


#: ``validation/out/barrier/principal/small_probabilities.csv`` (mediana modelelor, 5 ani, derivă zero, intraday,
#: barierele de 10–25%); cheia = (orizont sau „all” = 60–250 de zile comasat, limita de jos a intervalului).
CALIBRATION: dict[tuple[str, float], BinStats] = {
    ("all", 0.0): BinStats(0.0170955025685761, 0.0457109624890956, 0.0397016024067599, 0.0514648977972557,
                           4447.6266881404135),
    ("all", 0.05): BinStats(0.0735838341561136, 0.0794161837304142, 0.0721583480884991, 0.0865646001999195,
                            5162.626085193966),
    ("all", 0.1): BinStats(0.1492530473372781, 0.1278106508875739, 0.1204952830993208, 0.1361034051328808,
                           7288.985519752141),
    ("H60", 0.0): BinStats(0.017740971413209, 0.0375481673985124, 0.0320766237423787, 0.0432060417168512,
                           4480.902501690744),
    ("H120", 0.0): BinStats(0.0172485353420071, 0.0570645971239443, 0.0486325908860813, 0.0660581116481418,
                            2474.293580525808),
    ("H250", 0.0): BinStats(0.0123382678751258, 0.0706948640483383, 0.0526900402485882, 0.0889752589438197,
                            718.4468229327993),
}
#: Misiunea 12.2: intervalul „sub 5%” fără 2020 (``small_probabilities_no2020.csv``, mediana modelelor); cifra principală
#: a notei rămâne cea cu 2020 (:data:`CALIBRATION`).
CALIBRATION_NO2020: dict[str, BinStats] = {
    "H60": BinStats(0.0174746526412373, 0.0129767990562327, 0.0104172070756401, 0.0159194380157448,
                    6017.905681467878),
    "H120": BinStats(0.0172857969576719, 0.034970238095238, 0.0275403765872811, 0.0419598683629295,
                     2494.786817555879),
    "H250": BinStats(0.0124436307146027, 0.0639147802929427, 0.0452933311725143, 0.0836821963415931,
                     626.7147544533238),
    "all": BinStats(0.0169450422343902, 0.0234942060359098, 0.0197397607676861, 0.0274106103675448,
                    5647.488694548362),
}
#: Alte cifre ale calibrării citate în „Despre și limite” (``cells.csv``, ``reliability.csv``, ``strata.csv``).
REFERENCE_CELL = (0.4880729001584786, 0.3804807184363444)  # −10% în 120 de zile: prezis, realizat
DECILE_LOW = (0.0119793882978723, 0.0571808510638297)  # −20% în 120 de zile, decila cea mai mică: prezis, realizat
DECILE_HIGH = (0.4168418972332016, 0.2714097496706192)  # decila cea mai mare
RATIO_2020 = 4.697457631541862  # 2020, −25% în 60 de zile: realizat / prezis
RATIO_2023 = 0.3102252016215233  # 2023–2026, −25% în 250 de zile


def shown(p: float | None) -> float | None:
    """Valoarea așa cum apare în tabele (procent cu o zecimală), ca fracție; ``None`` pentru lipsă."""
    if p is None or not math.isfinite(p):
        return None
    return float(f"{float(p) * 100:.1f}") / 100


def is_small(p: float | None) -> bool:
    """Probabilitatea AFIȘATĂ e sub :data:`THRESHOLD` (4,9% da, 5,0% nu; lipsa nu)."""
    s = shown(p)
    return s is not None and 0.0 <= s < THRESHOLD


def _freq(p: float) -> int:
    return int(round(p * 100))


# --------------------------------------------------------------------------- #
# Regula domeniului
# --------------------------------------------------------------------------- #
def setting_gaps(sim: Any) -> tuple[str, ...]:
    """Setările analizei care diferă de cele pe care s-a măsurat tabelul (gol = toate aceleași): deriva zero, fereastra
    de 5 ani, intraday, 252 de bare pe an, toate cele trei modele (mediana lor) și excursiile bootstrap eșantionate din
    aceeași zi (implicitul aplicației, ca în misiunea 10; fără High/Low reale bootstrap-ul folosește podul brownian)."""
    cfg = sim.config
    models = getattr(sim, "models", {}) or {}
    boot = models.get("bootstrap")
    gaps = {
        "drift": cfg.drift_mode != DOMAIN_DRIFT,
        "window": abs(float(cfg.calibration_years) - DOMAIN_WINDOW) > 1e-9,
        "levels_mode": cfg.levels_mode != DOMAIN_MODE,
        "bars_per_year": int(cfg.periods_per_year) != DOMAIN_BARS_PER_YEAR,
        "models": set(models) != set(DOMAIN_MODELS),
        "excursion": boot is None or (getattr(boot, "details", None) or {}).get("excursion") != 1.0,
    }
    return tuple(k for k in SETTINGS if gaps[k])


def in_domain(depth: float | None, bars: int | None) -> bool:
    """Bariera la :data:`DOMAIN_DEPTH` sub S0 și orizontul în :data:`DOMAIN_BARS` (capetele incluse)."""
    return (depth is not None and bars is not None and math.isfinite(depth)
            and DOMAIN_DEPTH[0] - DEPTH_TOL <= depth <= DOMAIN_DEPTH[1] + DEPTH_TOL
            and DOMAIN_BARS[0] <= int(bars) <= DOMAIN_BARS[1])


def covered(gaps: tuple[str, ...], depth: float | None, bars: int | None, aggregate: str = "median",
            mode: str = DOMAIN_MODE) -> bool:
    """O valoare afișată e în domeniul tabelului: setările măsurate (``gaps`` gol), mediana modelelor, verificată
    intraday, bariera fixă (``depth`` = ``None`` pentru o barieră care se mută) în domeniu, orizontul în domeniu."""
    return not gaps and aggregate == "median" and mode == DOMAIN_MODE and in_domain(depth, bars)


@dataclass(frozen=True)
class Shown:
    """O probabilitate afișată: valoarea, mecanismul (:data:`MECHANISMS`), dacă e în domeniul tabelului, când (eticheta
    orizontului sau ``"<N>b"`` = în primele N bare) și dacă e mediana modelelor (misiunea 14: exemplul numit în „Pe
    scurt”, :attr:`Assessment.example`)."""

    p: float
    mechanism: str
    covered: bool
    when: str = ""
    median: bool = True


@dataclass(frozen=True)
class Assessment:
    """Probabilitățile sub 5% ale unei analize: ``sections`` = ``{secțiune: cel puțin o valoare în domeniu}`` (doar
    secțiunile care arată o valoare sub 5%), ``inside`` / ``outside`` = mecanismele valorilor sub 5% în domeniu / în
    afara lui (ordinea :data:`MECHANISMS`)."""

    sections: Mapping[str, bool] = field(default_factory=dict)
    inside: tuple[str, ...] = ()
    outside: tuple[str, ...] = ()
    #: Valoarea din afara domeniului numită în „Pe scurt” (misiunea 14, A13-06): ``(mecanism, când, p)`` — cea mai
    #: mare dintre valorile sub 5% ale medianei modelelor; ``None`` = nicio astfel de valoare (propoziția lipsește).
    example: tuple[str, str, float] | None = None

    def __bool__(self) -> bool:
        return bool(self.sections)

    @property
    def in_domain(self) -> bool:
        return bool(self.inside)

    def to_dict(self) -> dict[str, Any]:
        """Pentru rezumatul aplicației (JSON); textul se scrie la afișare, în limba curentă."""
        return {"sections": dict(self.sections), "inside": list(self.inside), "outside": list(self.outside),
                "example": list(self.example) if self.example else None}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> Assessment:
        data = data or {}
        ex = data.get("example")
        return cls({str(k): bool(v) for k, v in (data.get("sections") or {}).items()},
                   tuple(m for m in MECHANISMS if m in (data.get("inside") or ())),
                   tuple(m for m in MECHANISMS if m in (data.get("outside") or ())),
                   (str(ex[0]), str(ex[1]), float(ex[2])) if ex else None)


# --------------------------------------------------------------------------- #
# Ce afișează fiecare secțiune (aceleași selecții ca funcțiile de afișare)
# --------------------------------------------------------------------------- #
def section_values(sim: Any, execution: Any = None, execution_close: Any = None, level_context: Any = None,
                   levels_grid: Any = None, bootstrap_check: Any = None, replay_comparison: Any = None,
                   focus: str | None = None) -> dict[str, tuple[Shown, ...]]:
    """``{secțiune: probabilitățile de stop / avertizare de marjă / închidere forțată afișate în ea}``, fiecare cu
    mecanismul și verdictul „în domeniu” (:class:`Shown`).

    Secțiunile = cele ale raportului: ``key_figures`` (cifrele-cheie), ``basis`` („Baza calculului”), ``costs``
    (tabelul după costuri), ``levels_grid``, ``bootstrap``, ``levels_modes`` (intraday vs pe închideri), ``levels``
    (nivelurile față de volatilitate), ``charts`` (graficul probabilităților), ``table`` (tabelul complet), ``replay``
    (comparația cu istoricul, doar rândurile simulate). Fără stop, „ieșirea la stop” nu se numără (0% e structural); la
    fel o avertizare / închidere forțată afișată 0,0% când bariera ei e sub prețul zero la intrare.

    **Regula domeniului** (misiunea 12.1; ``out/m12_1_domeniu.md``): o valoare e în domeniu — deci nota ei are cifre —
    doar dacă (a) setările analizei sunt cele măsurate (:func:`setting_gaps`: derivă zero, fereastră 5 ani, intraday,
    252 de bare pe an, toate cele trei modele, excursiile bootstrap eșantionate); (b) valoarea e mediana modelelor
    (nu un singur model: tabelul după costuri, graficul, tabelul complet, bootstrap-ul, rândurile pe model ale
    comparației cu istoricul) și e verificată intraday (nu „pe închideri”); (c) bariera e FIXĂ și la
    :data:`DOMAIN_DEPTH` sub S0 — stopul; avertizarea și închiderea forțată doar fără finanțare și fără reținere pe
    dividend (altfel pragul de marjă se mută în timp, ce nu s-a verificat); (d) orizontul are :data:`DOMAIN_BARS` bare
    (60–252, capetele incluse: 1 an = 252 de bare e în domeniu; primele 5 / 10 / 21 de bare și 2 ani nu). Altfel valoarea
    primește doar fraza fără cifre."""
    import numpy as np

    gaps = setting_gaps(sim)
    steps = sim.config.horizon_steps()
    mode = sim.config.levels_mode
    out: dict[str, list[Shown]] = {}
    reach = {"stop": True, "margin_warning": True, "closeout": True}

    def add(section: str, p: Any, mechanism: str, depth: float | None, bars: int | None, aggregate: str = "median",
            value_mode: str | None = None, when: str = "") -> None:
        if p is None or not math.isfinite(p):
            return
        if not reach[mechanism] and shown(p) == 0.0:  # bariera de neatins: zero structural, nu o probabilitate mică
            return
        if mechanism == "stop" and stop_unreachable():  # misiunea 40 (E1): stopul nu poate fi atins înaintea închiderii
            return
        out.setdefault(section, []).append(
            Shown(float(p), mechanism, covered(gaps, depth, bars, aggregate, value_mode or mode), when,
                  aggregate == "median"))

    has_stop = sim.levels.stop is not None
    stop_depth = 1.0 - float(sim.levels.stop) / float(sim.spot) if has_stop else None

    def stop_unreachable() -> bool:  # aceeași decizie ca „Pe scurt”, la orizontul principal (revizuirea E1)
        from instrument import closeout_first

        if execution is None or not sim.horizon_labels:
            return False
        h = focus if focus in sim.horizon_labels else list(sim.horizon_labels)[-1]
        return closeout_first(execution, h) == "stop"
    labels = list(sim.horizon_labels)
    closeout_depth = warning_depth = None
    if execution is not None and labels:
        cfd = execution.instrument.is_cfd
        plan = execution.plan
        stop_exit = has_stop and plan.stop_ratio is not None
        if cfd:
            from instrument import margin_levels

            ml = margin_levels(plan)
            by_price = ("entry", "up")  # prag cel puțin egal cu levierul (misiunea 39): „costs” nu ține de preț
            reach["closeout"] = ml is not None and (ml.closeout_price is not None
                                                    or getattr(ml.closeout_at, "kind", "") in by_price)
            reach["margin_warning"] = ml is not None and (ml.warning_price is not None
                                                          or getattr(ml.warning_at, "kind", "") in by_price)
            fixed = (plan.daily_financing == 0 and not plan.dividend_tax_rate and not plan.dividend_events)
            if ml is not None and fixed:  # bariera fixă: fără swap și fără reținere pe dividend
                closeout_depth, warning_depth = ml.drop(ml.closeout_price), ml.drop(ml.warning_price)
        # cifrele-cheie (key_figures.key_figures): P(închidere forțată) la orizontul de referință, mediana modelelor
        from expectancy import expectancy
        from key_figures import _horizon

        exp = expectancy(sim, execution)
        if cfd and exp is not None and exp.horizons:
            h = exp.get(_horizon(sim, focus)) or exp.horizons[-1]
            add("key_figures", execution.median_over_models(h.horizon, "prob_closeout"), "closeout", closeout_depth,
                steps.get(h.horizon), when=h.horizon)

        # „Baza calculului” (basis.outcome_table): mediana modelelor pe orizont
        def med(h: str, attr: str) -> float | None:
            vals = [getattr(by_h[h], attr) for by_h in execution.stats.values() if h in by_h]
            vals = [v for v in vals if v is not None]
            return float(np.median(vals)) if vals else None

        from instrument import closeout_first

        # misiunea 40 (E1): închiderea forțată înaintea stopului — ieșirea la stop e mică tocmai din cauza ei, nu o
        # probabilitate mică de stop
        stop_exits = {h: stop_exit and closeout_first(execution, h, steps.get(h)) is None for h in labels}
        for h in labels:
            if stop_exits[h]:
                add("basis", med(h, "prob_exit_stop"), "stop", stop_depth, steps[h], when=h)
            if cfd:
                add("basis", med(h, "prob_closeout"), "closeout", closeout_depth, steps[h], when=h)
        # tabelul după costuri (instrument.execution_table): fiecare model × orizont
        warn = cfd and plan.margin_warning_level is not None
        for h in labels:
            for by_h in execution.stats.values():
                s = by_h.get(h)
                if s is None:
                    continue
                if stop_exits[h]:
                    add("costs", s.prob_exit_stop, "stop", stop_depth, steps[h], "model", when=h)
                if cfd:
                    add("costs", s.prob_closeout, "closeout", closeout_depth, steps[h], "model", when=h)
                if warn:
                    add("costs", s.prob_margin_warning, "margin_warning", warning_depth, steps[h], "model", when=h)
        # intraday vs pe închideri (level_modes.closeout_mode_lines): orizontul de referință, dacă linia apare
        if execution_close is not None:
            from level_modes import closeout_probs

            probs = closeout_probs(execution, execution_close)
            hz = (focus if focus in probs else list(probs)[-1]) if probs else None
            if hz is not None and max(probs[hz]) > 0:
                add("levels_modes", probs[hz][0], "closeout", closeout_depth, steps.get(hz), value_mode="intraday",
                    when=hz)
                add("levels_modes", probs[hz][1], "closeout", closeout_depth, steps.get(hz), value_mode="close",
                    when=hz)
    if has_stop:
        # level_modes.mode_table: P(stop) pe închideri și intraday, mediana modelelor pe orizont
        from level_modes import mode_rows

        for r in mode_rows(sim, execution, execution_close):
            add("levels_modes", r.close[1], "stop", stop_depth, steps.get(r.horizon), value_mode="close",
                when=r.horizon)
            add("levels_modes", r.intraday[1], "stop", stop_depth, steps.get(r.horizon), value_mode="intraday",
                when=r.horizon)
        # level_context: P(stop) la orizontul textului și în primele N bare (mediana modelelor)
        if level_context is not None and level_context.get("stop") is not None:
            from level_context import reference_horizon

            href = reference_horizon(level_context)
            if href is not None:
                ctx_mode = level_context.levels_mode
                add("levels", level_context.stop_hit_by_horizon.get(href), "stop", stop_depth, steps.get(href),
                    value_mode=ctx_mode, when=href)
                for n, p in level_context.stop_hit_by_bars.items():
                    add("levels", p, "stop", stop_depth, int(n), value_mode=ctx_mode, when=f"{int(n)}b")
        # graficul probabilităților și tabelul complet: P(atinge stopul) pe model × orizont
        for m in sim.models.values():
            for h in labels:
                if h in m.horizons:
                    add("charts", m.horizons[h].prob_hit_stop, "stop", stop_depth, steps[h], "model", when=h)
                    add("table", m.horizons[h].prob_hit_stop, "stop", stop_depth, steps[h], "model", when=h)
    if levels_grid is not None:  # fiecare celulă are stopul ei; mediana modelelor la orizontul grilei
        grid_mode = "intraday" if levels_grid.intraday else "close"
        for c in levels_grid.cells:
            add("levels_grid", c.median("p_stop_first"), "stop", 1.0 - c.stop_price / levels_grid.spot,
                steps.get(levels_grid.horizon), value_mode=grid_mode, when=levels_grid.horizon)
    if bootstrap_check is not None:  # bootstrap_checks.widths_table: doar modelul bootstrap, pe lățimi de bloc
        bars = steps.get(bootstrap_check.horizon)
        for w in bootstrap_check.widths:
            if has_stop:
                add("bootstrap", w.p_stop, "stop", stop_depth, bars, "model", when=bootstrap_check.horizon)
            add("bootstrap", w.p_closeout, "closeout", closeout_depth, bars, "model", when=bootstrap_check.horizon)
    if replay_comparison is not None:  # pe model și mediana modelelor, la orizontul rejucării
        bars = steps.get(replay_comparison.horizon_label)
        for v in replay_comparison.by_model.values():
            add("replay", v[1], "stop", stop_depth, bars, "model", when=replay_comparison.horizon_label)
        add("replay", replay_comparison.sim_mean[1], "stop", stop_depth, bars, when=replay_comparison.horizon_label)
    return {k: tuple(v) for k, v in out.items()}


def assess(values: Mapping[str, tuple[Shown, ...]]) -> Assessment:
    """Secțiunile cu cel puțin o valoare afișată sub prag și mecanismele lor, în domeniu și în afara lui."""
    sections: dict[str, bool] = {}
    inside: set[str] = set()
    outside: set[str] = set()
    named: list[Shown] = []  # valorile din afara domeniului care se pot numi: mediana modelelor, cu „când”
    for section, vals in values.items():
        small = [v for v in vals if is_small(v.p)]
        if small:
            sections[section] = any(v.covered for v in small)
            inside.update(v.mechanism for v in small if v.covered)
            outside.update(v.mechanism for v in small if not v.covered)
            if section != "levels_grid":  # grila are stopurile ei, nu stopul analizei: nu se numește „stopul”
                named += [v for v in small if not v.covered and v.median and v.when]
    best = max(named, key=lambda v: v.p, default=None)
    return Assessment(sections, tuple(m for m in MECHANISMS if m in inside),
                      tuple(m for m in MECHANISMS if m in outside),
                      (best.mechanism, best.when, best.p) if best is not None else None)


def assess_analysis(src: Any, focus: str | None) -> Assessment:
    """:func:`assess` pentru o analiză (``ReportInputs`` sau ``pipeline.AnalysisResult``: aceleași câmpuri) — raportul,
    „Pe scurt” și aplicația folosesc aceeași funcție, deci aceleași secțiuni. Comparația cu istoricul se afișează doar
    când rejucarea a reușit."""
    replay = getattr(src, "replay", None)
    cmp = getattr(src, "replay_comparison", None) if replay is not None and replay.ok else None
    return assess(section_values(src.simulation, getattr(src, "execution", None),
                                 getattr(src, "execution_close", None), getattr(src, "level_context", None),
                                 getattr(src, "levels_grid", None), getattr(src, "bootstrap_check", None),
                                 cmp, focus))


# --------------------------------------------------------------------------- #
# Textul (limba curentă)
# --------------------------------------------------------------------------- #
def frequencies() -> dict[str, str]:
    """Frecvențele naturale ale notei: media prezisă (din 100) și realizatul pe orizonturi (cel mai mic–cel mai mare)."""
    real = [CALIBRATION[(h, 0.0)].observed for h in ("H60", "H120", "H250")]
    lo, hi = _freq(min(real)), _freq(max(real))
    return {"pred": str(_freq(CALIBRATION[("all", 0.0)].predicted)), "lo": str(lo), "hi": str(hi),
            "range": f"{lo}–{hi}"}


def mechanism_text(mechanisms: tuple[str, ...], form: str = "of") -> str:
    """Mecanismele, legate cu „sau”: ``form`` = ``of`` („de stop”, “stop” înaintea substantivului) sau ``for`` („de
    stop”, “the stop”). Gol = stopul (o analiză cu valori sub 5% are cel puțin un mecanism)."""
    items = [t(f"tail_note.mech_{form}.{m}") for m in (mechanisms or ("stop",))]
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return t("tail_note.list_2", a=items[0], b=items[1])
    return t("tail_note.list_3", a=items[0], b=items[1], c=items[2])


def note_sentences(mechanisms: tuple[str, ...] = MECHANISMS) -> tuple[str, ...]:
    """Nota cu cifre: cel mult 3 propoziții, frecvențe naturale, fără recomandări; doar mecanismele date."""
    f = frequencies()
    return (t("tail_note.note_1", mechanisms=mechanism_text(mechanisms)),
            t("tail_note.note_2", pred=f["pred"], range=f["range"], period=PERIOD),
            t("tail_note.note_3"))


def outside_sentence(mechanisms: tuple[str, ...], after_note: bool = False) -> str:
    """Fraza fără cifre (în afara domeniului); ``after_note`` = după nota cu cifre („pentru celelalte valori …”)."""
    key = "tail_note.outside_rest" if after_note else "tail_note.outside"
    return t(key, mechanisms=mechanism_text(mechanisms))


def block_sentences(a: Assessment) -> tuple[str, ...]:
    """Nota de sub cifrele-cheie: cu cifre pentru valorile din domeniu, fraza fără cifre pentru celelalte."""
    if not a:
        return ()
    out = list(note_sentences(a.inside)) if a.in_domain else []
    if a.outside:
        out.append(outside_sentence(a.outside, after_note=a.in_domain))
    return tuple(out)


def ref_text(inside: bool = True) -> str:
    """Trimiterea scurtă de lângă o probabilitate sub 5% (sub 50 de caractere): la nota cu cifre sau la fraza fără."""
    return t("tail_note.ref" if inside else "tail_note.ref_outside")


def when_text(when: str) -> str:
    """„în 1 lună” / „în primele 5 zile” (``"<N>b"`` = primele N bare), în limba curentă."""
    from i18n import horizon_words

    if when.endswith("b") and when[:-1].isdigit():
        return t("tail_note.when_first_bars", days=horizon_words(f"{when[:-1]}d"))
    return t("tail_note.when_horizon", horizon=horizon_words(when))


def example_text(example: tuple[str, str, float]) -> str:
    """„stopul în primele 5 zile (2 din 100)”: mecanismul, când și frecvența afișată (rotunjită, din 100)."""
    mechanism, when, p = example
    n = _freq(shown(p) or 0.0)
    freq = t("tail_note.freq", n=n) if n >= 1 else t("tail_note.freq_below_one")
    return t("tail_note.example", mechanism=t(f"tail_note.mech_subject.{mechanism}"), when=when_text(when), freq=freq)


def plain_sentence(a: Assessment) -> str:
    """Propoziția din „Pe scurt” (și mențiunea scurtă a modului „Simplu”): frecvențele testului istoric, cu ambele
    laturi, doar în domeniu; altfel valoarea din afara domeniului numită — mecanismul, când, cât (misiunea 14, A13-06:
    „șansele mici” nenumite stăteau lângă „52 din 100”); fără o valoare de numit, ``""`` (propoziția lipsește, nota
    din raport rămâne)."""
    if a.in_domain:
        f = frequencies()
        return t("tail_note.plain", pred=f["pred"], lo=f["lo"], hi=f["hi"],
                 mechanisms=mechanism_text(a.inside, "for"))
    if a.example is None:
        return ""
    return t("tail_note.plain_named", example=example_text(a.example))


def source_text() -> str:
    return t("tail_note.source", date=fmt_date(SOURCE_DATE))  # fără calea: validation/ nu e în pachet (A13-42)


def no2020_params() -> dict[str, str]:
    """Cifrele „fără 2020” (misiunea 12.2), în formatul raportului: prezis, realizat, IC 95%, n efectiv, pe orizont."""
    out = {}
    for key, b in CALIBRATION_NO2020.items():
        k = key.lower().removeprefix("h")
        out.update({f"p{k}": pct(b.predicted), f"r{k}": pct(b.observed), f"lo{k}": pct(b.observed_low),
                    f"hi{k}": pct(b.observed_high), f"n{k}": num(b.n_eff, ",.0f")})
    return out


def about_lines() -> tuple[str, ...]:
    """„Despre și limite”: ce arată calibrarea, în ambele sensuri, cu cifrele din ``BARIERE.md``, domeniul și sursa."""
    a, b5, b10 = CALIBRATION[("all", 0.0)], CALIBRATION[("all", 0.05)], CALIBRATION[("all", 0.1)]
    h60, h120, h250 = (CALIBRATION[(h, 0.0)] for h in ("H60", "H120", "H250"))
    return (
        t("tail_note.about_1", n_entries=num(N_ENTRIES, ","), n_instruments=N_INSTRUMENTS, period=PERIOD),
        t("tail_note.about_2", pred=pct(REFERENCE_CELL[0]), real=pct(REFERENCE_CELL[1])),
        t("tail_note.about_3", pred=pct(a.predicted), real=pct(a.observed), lo=pct(a.observed_low),
          hi=pct(a.observed_high), n_eff=num(a.n_eff, ",.0f"), r60=pct(h60.observed), r120=pct(h120.observed),
          r250=pct(h250.observed)),
        t("tail_note.about_4", p5=pct(b5.predicted), r5=pct(b5.observed), p10=pct(b10.predicted),
          r10=pct(b10.observed), lo_p=pct(DECILE_LOW[0]), lo_r=pct(DECILE_LOW[1]), hi_p=pct(DECILE_HIGH[0]),
          hi_r=pct(DECILE_HIGH[1])),
        t("tail_note.about_5", r2020="×" + num(RATIO_2020, ".2f"), r2023="×" + num(RATIO_2023, ".2f")),
        t("tail_note.about_2020", **no2020_params()),
        t("tail_note.about_domain", d_lo=pct(DOMAIN_DEPTH[0], 0), d_hi=pct(DOMAIN_DEPTH[1], 0),
          b_lo=DOMAIN_BARS[0], b_hi=DOMAIN_BARS[1]),
        t("tail_note.about_6"),
        source_text(),
    )


__all__ = ["Assessment", "BinStats", "CALIBRATION", "CALIBRATION_NO2020", "DECILE_HIGH", "DECILE_LOW", "DEPTH_TOL",
           "DOMAIN_BARS", "DOMAIN_BARS_PER_YEAR", "DOMAIN_DEPTH", "DOMAIN_DRIFT", "DOMAIN_MODE", "DOMAIN_MODELS",
           "DOMAIN_WINDOW", "MECHANISMS", "N_ENTRIES", "N_INSTRUMENTS", "PERIOD", "RATIO_2020", "RATIO_2023",
           "REFERENCE_CELL", "SETTINGS", "SOURCE", "SOURCE_DATE", "Shown", "THRESHOLD", "about_lines", "assess",
           "assess_analysis", "block_sentences", "covered", "example_text", "frequencies", "in_domain", "is_small",
           "mechanism_text", "when_text",
           "no2020_params", "note_sentences", "outside_sentence", "plain_sentence", "ref_text", "section_values",
           "setting_gaps", "shown", "source_text"]
