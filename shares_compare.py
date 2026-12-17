"""shares_compare.py — același setup ca CFD-ul analizat, executat ca ACȚIUNI REALE, pe aceleași traiectorii.

La CFD, finanțarea overnight (de ordinul câtorva procente pe an) domină costul pe orizonturi lungi; acțiunile reale
nu au finanțare, levier sau închidere forțată, dar cer capitalul întreg și au alte costuri (comision cu plafon lunar,
taxa de conversie pe valoarea tranzacțiilor, taxe locale). Comparația folosește:

* aceleași traiectorii simulate (aceeași sămânță), aceleași niveluri, aceeași metodă de verificare a ținta/stopului și
  ACEEAȘI cantitate (deci același risc la stop) — o variantă executată în același hook ca CFD-ul (``pipeline``), fără
  o nouă simulare; analiza CFD rămâne identică;
* costurile acțiunilor reale: din profilul brokerului (``[commission.shares]``, ``[fx_fee] shares``, ``[[taxes]]``)
  sau din ``instrument.toml`` ``[shares]``; spread-ul de piață, nepublicat, e estimat ca spread-ul CFD minus markup-ul
  brokerului inclus în spread (dacă e cunoscut), altfel egal cu spread-ul CFD;
* R = R-ul analizei CFD (pierderea planificată la stop), ca diferențele în R să fie comparabile.

Nu sunt modelate: impozitul pe câștig și pe dividende, lista emitenților supuși FTT (taxele „posibil aplicabile” se
aplică implicit, cu avertisment), cursul valutar (taxa de conversie doar dacă moneda instrumentului ≠ moneda contului),
rulajul lunar real (dacă nu e dat, se presupune 0, deci sub plafonul de comision).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping, Sequence

from broker import (
    BrokerProfile, DividendRule, SharesDividendPolicy, WithholdingRate, FieldSource, ManualOverride,
    ResolvedInstrument, country_of, pct_text, resolve_instrument_config,
    withholding_status_label,
)
import i18n
from i18n import all_templates, format_value, hint, lazy_texts, num, t, t as _t
from dividends import DividendYield
from expectancy import model_median
from instrument import (
    ExecutionPlan,
    ExecutionReport,
    InstrumentConfig,
    break_even_ratio,
    execute_paths,
    fmt_pct,
    fmt_r,
    fmt_signed,
    median_at_stop,
)
from simulation import SimulationReport
import broker
import display_currency as dcur

SHARES = "shares"
#: Categoriile din tabelul instrumentelor care au un corespondent „acțiune reală” (valori din ``instruments.csv``,
#: scrise de importatori: date, nu text afișat).
STOCK_CATEGORIES: tuple[str, ...] = ("acțiuni", "etf", "")  # i18n: date
#: Sub această diferență de EV (EUR) variantele sunt considerate la egalitate.
TIE_EUR = 0.005


@dataclass(frozen=True)
class SharesVariant:
    """Configurația „acțiuni reale” folosită în comparație și de unde vin costurile ei."""

    config: InstrumentConfig
    source: str
    spread_note: str
    resolved: ResolvedInstrument | None = None

    @property
    def warnings(self) -> tuple[str, ...]:
        return self.resolved.warnings if self.resolved is not None else ()


def broker_supports_shares(broker: BrokerProfile) -> bool:
    """Profilul are reguli pentru acțiuni reale (comision, taxă de conversie sau taxe locale)."""
    return SHARES in broker.commission or SHARES in broker.fx_fee or any(SHARES in t.kinds for t in broker.taxes)


def instrument_supports_shares(symbol: str, cfd_res: ResolvedInstrument | None) -> bool:
    """CFD-ul e pe o acțiune / un ETF (nu pe indice, valută, marfă sau cripto) cu bursă cunoscută."""
    spec = cfd_res.spec if cfd_res is not None else None
    if spec is not None:
        return spec.category.strip().lower() in STOCK_CATEGORIES and country_of(symbol) is not None
    return country_of(symbol) is not None


def _market_spreads(cfd: InstrumentConfig, floor: float | None) -> tuple[dict[str, Any], str]:
    """Spread-urile de piață estimate pentru acțiunile reale, din spread-urile CFD."""
    if floor is None:
        fields = {"spread_pct": cfd.spread_pct, "spread_entry_pct": cfd.spread_entry_pct,
                  "spread_exit_pct": cfd.spread_exit_pct, "spread_stress_pct": cfd.spread_stress_pct}
        return ({k: v for k, v in fields.items() if v is not None},
                _t("shares_compare.market_spreads.spread_ul_actiunilor", spread_pct=pct_text(cfd.spread_pct)))

    def market(x: float | None) -> float | None:
        return None if x is None else max(0.0, x - floor)
    fields = {"spread_pct": market(cfd.spread_pct), "spread_entry_pct": market(cfd.spread_entry_pct),
              "spread_exit_pct": market(cfd.spread_exit_pct), "spread_stress_pct": market(cfd.spread_stress_pct)}
    est = fields["spread_pct"] or 0.0
    note = (_t("shares_compare.market_spreads.spread_ul_de", spread_pct=pct_text(cfd.spread_pct),
               floor=pct_text(floor), est=pct_text(est)))
    if est == 0:
        note += (_t("shares_compare.market_spreads.cfd_ul_foloseste", unknown_market=broker.UNKNOWN_MARKET))
    return {k: v for k, v in fields.items() if v is not None}, note


#: Spread-ul CFD și cel al acțiunii, date amândouă: abaterea relativă (față de markup) a diferenței lor de la
#: markup-ul brokerului peste care citirea pare greșită (spread-ul CFD include markup-ul).
SPREAD_PAIR_TOLERANCE = 0.30


def apply_spread_inputs(cfd_res: ResolvedInstrument, shares_spread: float | None,
                        origin: str | None = None) -> ResolvedInstrument:
    """Spread-ul acțiunii reale dat de utilizator (cum îl vezi în platformă, fără markup), aplicat CFD-ului:

    * doar acțiunea dată (CFD-ul fără spread manual) → CFD = acțiunea + markup-ul brokerului (origine „derivat”);
    * amândouă date → rămân ca atare; avertisment dacă |(CFD − acțiune) − markup| > 30% din markup (posibilă eroare
      de citire);
    * markup necunoscut → CFD-ul rămâne cum a fost rezolvat, cu avertisment.
    """
    origin = origin or _t("shares_compare.apply_spread_inputs.linia_de_comanda")
    if shares_spread is None:
        return cfd_res
    floor = cfd_res.spread_floor
    row = next((f for f in cfd_res.provenance if f.field == "spread"), None)
    name = cfd_res.broker_label
    if row is not None and row.origin == "manual":
        if floor is None or floor <= 0:
            return cfd_res
        gap = cfd_res.config.spread_pct - shares_spread
        rel = abs(gap - floor) / floor
        if rel <= SPREAD_PAIR_TOLERANCE + 1e-12:
            return cfd_res
        msg = (_t("shares_compare.apply_spread_inputs.spread_ul_cfd", name=name,
                  spread_pct=pct_text(cfd_res.config.spread_pct), shares_spread=pct_text(shares_spread),
                  gap=pct_text(gap), floor=pct_text(floor), p1=rel * 100, p2=SPREAD_PAIR_TOLERANCE * 100))
        return replace(cfd_res, warnings=cfd_res.warnings + (msg,),
                       short_notes=cfd_res.short_notes + (_t("shares_compare.apply_spread_inputs.spread_cfd_actiune"),))
    if floor is None:
        msg = (_t("shares_compare.apply_spread_inputs.markup_ul_brokerului", name=name,
                  shares_spread=pct_text(shares_spread), hint=hint("cfd_spread")))
        return replace(cfd_res, warnings=cfd_res.warnings + (msg,))
    value = shares_spread + floor
    cfg = replace(cfd_res.config, spread_pct=value, spread_entry_pct=None, spread_exit_pct=None, spread_stress_pct=None)
    prov = tuple(FieldSource("Spread", pct_text(value), "derivat_cfd",
                             _t("shares_compare.apply_spread_inputs.spread_ul_actiunii", origin=origin,
                                floor=pct_text(floor)), field="spread")
                 if f.field == "spread" else f for f in cfd_res.provenance)
    floor_words = all_templates("broker.marker.spread_real") + all_templates("broker.marker.spread_used")
    warnings = tuple(w for w in cfd_res.warnings if not any(x in w for x in floor_words))
    short = tuple(s for s in cfd_res.short_notes if not s.startswith("spread "))  # notele minimului / sub minim
    override = ManualOverride("shares_spread_pct", shares_spread, origin, shares_spread == 0)
    return replace(cfd_res, config=cfg, provenance=prov, warnings=warnings, short_notes=short, spread_is_floor=False,
                   spread_below_floor=False, overrides=cfd_res.overrides + (override,))


def shares_variant(symbol: str, cfd: InstrumentConfig, cfd_res: ResolvedInstrument | None,
                   broker: BrokerProfile | None, manual: Mapping[str, Any] | None = None,
                   manual_origin: Mapping[str, str] | None = None, *, max_age_days: int | None = None,
                   today: dt.date | None = None, shares_spread: float | None = None,
                   shares_spread_origin: str | None = None, quote_currency: str | None = None,
                   source_currency: str | None = None) -> SharesVariant | None:
    """Varianta „acțiuni reale” pentru un CFD (``None`` dacă instrumentul sau brokerul nu o suportă).

    ``manual`` = valorile date explicit pentru acțiuni (``instrument.toml [shares]``, rulajul lunar); au prioritate.
    ``shares_spread`` = spread-ul de piață al acțiunii dat de utilizator (prioritar); altfel spread-ul CFD − markup.
    Cantitatea și scara prețului sunt cele ale CFD-ului (același risc la stop).
    """
    if not cfd.is_cfd:
        return None
    manual = dict(manual or {})
    manual_origin = dict(manual_origin or {})
    if shares_spread is not None:
        for key in ("spread_entry_pct", "spread_exit_pct", "spread_stress_pct"):
            manual.pop(key, None)
        manual["spread_pct"] = shares_spread
        manual_origin["spread_pct"] = shares_spread_origin or _t("shares_compare.shares_variant.linia_de_comanda")
    spread_given = any(k in manual for k in ("spread_pct", "spread_entry_pct", "spread_exit_pct", "spread_stress_pct"))
    floor = cfd_res.spread_floor if cfd_res is not None else None
    market, note = _market_spreads(cfd, floor)
    if spread_given:
        source = manual_origin.get("spread_pct") or next(iter(manual_origin.values()),
                                                          _t("shares_compare.shares_variant.instrument_toml_shares"))
        note = _t("shares_compare.shares_variant.spread_ul_actiunilor", source=source)
    if broker is not None:
        if not broker_supports_shares(broker) or not instrument_supports_shares(symbol, cfd_res):
            return None
        kw: dict[str, Any] = {"kind": SHARES, "override_origin": manual_origin or {}, "today": today,
                              # revizuirea M36 (r7): aceeași monedă ca partea CFD (valoarea manuală, moneda sursei)
                              "quote_currency": quote_currency, "source_currency": source_currency}
        if max_age_days is not None:
            kw["max_age_days"] = max_age_days
        res = resolve_instrument_config(symbol, broker, manual, **kw)
        cfg = res.config
        if not spread_given:
            cfg = replace(cfg, spread_pct=0.0, spread_entry_pct=None, spread_exit_pct=None, spread_stress_pct=None)
            cfg = replace(cfg, **market)
            prov = [FieldSource("Spread", pct_text(cfg.spread_pct), "derivat",
                                _t("shares_compare.shares_variant.cfd_minus_markup"), note, field="spread")
                    if f.field == "spread" else f for f in res.provenance]
            unknown = all_templates("broker.marker.spread_unknown")
            warnings = tuple(w for w in res.warnings if not any(m in w for m in unknown))  # înlocuit de estimare
            res = replace(res, config=cfg, provenance=tuple(prov), warnings=warnings)
        cfg = replace(cfg, price_scale=cfd.price_scale)
        res = replace(res, config=cfg)
        return SharesVariant(cfg, _t("shares_compare.shares_variant.profilul", display_name=broker.display_name), note,
                             res)
    values = {k: v for k, v in manual.items() if k in InstrumentConfig.__dataclass_fields__ and k != "kind"}
    if not spread_given:
        values.update(market)
    values["price_scale"] = cfd.price_scale
    cfg = InstrumentConfig(SHARES, **values)
    source = (_t("shares_compare.shares_variant.instrument_toml_shares") if manual
              else _t("shares_compare.shares_variant.fara_costuri_configurate"))
    return SharesVariant(cfg, source, note)


# --------------------------------------------------------------------------- #
# Comparația
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class VariantStats:
    """O variantă la un orizont (mediana modelelor; procente pe capitalul contului)."""

    ev_eur: float | None
    ev_pct: float | None
    net_p5: float | None
    net_median: float | None
    net_p95: float | None
    prob_net_loss: float | None
    return_on_committed: float | None  # EV net / capitalul angajat (marja la CFD, valoarea poziției la acțiuni)
    median_at_stop: bool = False  # mediana netă = pierderea la stop (aceeași regulă ca tabelul net al analizei)


@dataclass(frozen=True)
class ComparisonRow:
    horizon: str
    years: float
    cfd: VariantStats
    shares: VariantStats
    r_unit: float | None

    @property
    def diff_eur(self) -> float | None:
        if self.cfd.ev_eur is None or self.shares.ev_eur is None:
            return None
        return self.shares.ev_eur - self.cfd.ev_eur

    def in_r(self, eur: float | None) -> float | None:
        return None if eur is None or not self.r_unit else eur / self.r_unit

    @property
    def cheaper(self) -> str:
        """Varianta mai ieftină: ``"cfd"`` / ``"shares"`` / ``"tie"`` (``"—"`` fără cifre)."""
        d = self.diff_eur
        if d is None:
            return "—"
        if abs(d) < TIE_EUR:
            return "tie"
        return "shares" if d > 0 else "cfd"

    @property
    def cheaper_label(self) -> str:
        return t(f"shares_compare.cheaper.{self.cheaper}") if self.cheaper != "—" else "—"


@dataclass(frozen=True)
class FreeCapitalRate:
    """Rata de echilibru a capitalului liber la un orizont: r* = (EV acțiuni − EV CFD) / (capital acțiuni − marjă CFD)
    / durata medie în poziție. Dacă banii eliberați de CFD ar aduce mai mult de r* pe an, CFD-ul ar costa mai puțin."""

    horizon: str
    rate: float | None  # None: CFD-ul are deja EV net mai mare (nu există un prag pozitiv)
    diff_eur: float  # EV acțiuni − EV CFD
    extra_capital: float  # capitalul angajat în plus la acțiuni
    years: float  # durata medie în poziție (ani)


@dataclass(frozen=True)
class DividendInfo:
    """Dividendele: randamentul și ce reține brokerul la CFD / la acțiuni reale (reținerea intră în EV, misiunea 4)."""

    dividend_yield: DividendYield
    cfd_rule: DividendRule | None
    shares_policy: SharesDividendPolicy | None
    country: str | None
    position_value: float  # valoarea poziției (cantitate × ultimul preț), EUR
    broker_known: bool = True  # False: fără profil de broker (ratele nu se cunosc)
    cfd_withholding: WithholdingRate | None = None  # reținerea la CFD long (din documente)
    shares_withholding: WithholdingRate | None = None  # reținerea la acțiuni reale (documente / platform.toml)
    projected: tuple[Any, ...] = ()  # dividendele proiectate în orizont (``dividends.ProjectedDividend``)


@dataclass(frozen=True)
class GridPoint:
    """Un punct al grilei spread-ului de piață (mediana modelelor, la orizontul grilei)."""

    market: float  # spread-ul de piață (dus-întors)
    cfd_spread: float  # = spread-ul de piață + markup-ul brokerului
    break_even_cfd: float
    break_even_shares: float
    ev_cfd: float | None
    ev_shares: float | None

    @property
    def diff(self) -> float | None:
        return None if self.ev_cfd is None or self.ev_shares is None else self.ev_shares - self.ev_cfd


@dataclass(frozen=True)
class SpreadGrid:
    """Sensibilitatea la spread-ul de piață: CFD = grila + markup, acțiuni reale = grila, pe aceleași traiectorii."""

    horizon: str
    markup: float
    markup_known: bool
    r_unit: float | None
    points: tuple[GridPoint, ...]
    #: Cea mai mare variație, pe un singur model, a diferenței acțiuni − CFD pe toată grila (EUR). Diferența din tabel
    #: e între medianele modelelor, care se pot schimba de la un punct la altul chiar dacă pe fiecare model diferența e
    #: constantă.
    model_diff_range: float | None = None

    @property
    def diff_range(self) -> float | None:
        diffs = [p.diff for p in self.points if p.diff is not None]
        return max(diffs) - min(diffs) if diffs else None


@dataclass(frozen=True)
class SharesComparison:
    """CFD vs acțiuni reale pentru același setup, pe aceleași traiectorii."""

    rows: tuple[ComparisonRow, ...]
    focus: str
    variant: SharesVariant
    cfd_plan: ExecutionPlan
    shares_plan: ExecutionPlan
    capital: float
    max_position_fraction: float
    loss_at_stop_cfd: float | None
    loss_at_stop_shares: float | None
    break_even_cfd: float
    break_even_cfd_by_h: Mapping[str, float]
    break_even_shares: float
    crossing_bars: float | None  # la preț constant: barele după care acțiunile devin mai ieftine (None = niciodată)
    cost_cfd_fixed: float
    cost_shares_fixed: float
    financing_per_bar: float
    periods_per_year: int
    rf: float
    rf_note: str
    rf_config: float = 0.0  # rata fără risc din configurare (lângă r*)
    free_capital: tuple[FreeCapitalRate, ...] = ()
    grid: SpreadGrid | None = None
    dividends: DividendInfo | None = None
    #: Revizuirea M36 (r4): finanțarea CFD lipsește din calcul (``instrument.financing_unknown``): comparația în timp
    #: nu se poate face, iar EV-ul CFD e optimist (pus de ``pipeline``).
    cfd_financing_unknown: bool = False

    @property
    def committed_cfd(self) -> float:
        """Capitalul angajat la CFD = marja inițială."""
        return self.cfd_plan.notional / self.cfd_plan.instrument.effective_leverage

    @property
    def committed_shares(self) -> float:
        """Capitalul angajat la acțiuni reale = valoarea poziției cu costurile de intrare (:func:`committed_cash`)."""
        return committed_cash(self.shares_plan)

    @property
    def limit(self) -> float:
        return self.capital * self.max_position_fraction

    @property
    def executable(self) -> bool:
        return self.committed_shares <= self.limit + 1e-9

    def row(self, horizon: str) -> ComparisonRow | None:
        return next((r for r in self.rows if r.horizon == horizon), None)


def committed_cash(plan: ExecutionPlan) -> float:
    """Numerarul care iese din cont la intrare: valoarea poziției (cu jumătatea de spread) + comisionul + taxele + taxa
    de conversie pe valoare (execuția o contabilizează la ieșire, dar la acțiuni reale se plătește la cumpărare)."""
    cfg = plan.instrument
    fx = (cfg.fx_fee_pct or 0.0) * plan.entry_value if cfg.has_fx_fee and cfg.fx_base == "value" else 0.0
    return plan.entry_value + plan.entry_commission + plan.entry_tax + fx


def _stats(rep: ExecutionReport, horizon: str, committed: float) -> VariantStats:
    ev = rep.median_over_models(horizon, "ev_eur")
    median = rep.median_over_models(horizon, "net_median")
    return VariantStats(
        ev_eur=ev, ev_pct=rep.median_over_models(horizon, "net_mean"),
        net_p5=rep.median_over_models(horizon, "net_p5"), net_median=median,
        net_p95=rep.median_over_models(horizon, "net_p95"),
        prob_net_loss=rep.median_over_models(horizon, "prob_net_loss"),
        return_on_committed=None if ev is None or committed <= 0 else ev / committed,
        median_at_stop=median_at_stop(rep.median_over_models(horizon, "prob_exit_stop"), median, rep),
    )


def free_capital_rates(rows: Sequence[ComparisonRow], cfd: ExecutionReport, committed_shares: float,
                       committed_cfd: float, periods_per_year: int) -> tuple[FreeCapitalRate, ...]:
    """r* pe fiecare orizont; nimic dacă acțiunile nu cer capital în plus sau durata medie în poziție e 0."""
    extra = committed_shares - committed_cfd
    out = []
    for r in rows:
        bars = cfd.median_over_models(r.horizon, "mean_bars_held")
        diff = r.diff_eur
        # misiunea 18: la egalitate (ca ``ComparisonRow.cheaper``) nimic — înainte „CFD-ul are deja EV mai mare (+0,00)”
        if diff is None or abs(diff) < TIE_EUR or extra <= 0 or not bars:
            continue
        years = bars / periods_per_year
        out.append(FreeCapitalRate(r.horizon, diff / extra / years if diff > 0 else None, diff, extra, years))
    return tuple(out)


def build_comparison(cfd: ExecutionReport, shares: ExecutionReport, sim: SimulationReport, variant: SharesVariant,
                     *, focus: str, max_position_fraction: float = 1.0, risk_free_rate: float = 0.0,
                     rf_note: str = "", rf_config: float = 0.0, grid: SpreadGrid | None = None) -> SharesComparison:
    """Comparația pe orizonturi + pragul la preț constant (costurile fixe ale acțiunilor vs finanțarea CFD), rata de
    echilibru a capitalului liber (r*) și, dacă e dată, grila spread-ului de piață."""
    cfd_plan, shares_plan = cfd.plan, shares.plan
    r_unit = cfd.planned_loss_at_stop
    years = {h: steps / sim.config.periods_per_year for h, steps in sim.config.horizon_steps().items()}
    committed_cfd = cfd_plan.notional / cfd_plan.instrument.effective_leverage
    committed_shares = committed_cash(shares_plan)
    rows = tuple(ComparisonRow(h, years[h], _stats(cfd, h, committed_cfd), _stats(shares, h, committed_shares), r_unit)
                 for h in sim.horizon_labels)
    cost_cfd = -cfd_plan.pnl_at(1.0)
    cost_shares = -shares_plan.pnl_at(1.0)
    fin = cfd_plan.daily_financing * cfd_plan.notional  # EUR pe bară, la preț constant
    if cost_cfd >= cost_shares and fin >= 0:
        crossing: float | None = 0.0
    elif fin <= 0:
        crossing = None
    else:
        crossing = (cost_shares - cost_cfd) / fin
    return SharesComparison(
        rows=rows, focus=focus if focus in years else sim.horizon_labels[-1], variant=variant, cfd_plan=cfd_plan,
        shares_plan=shares_plan, capital=cfd_plan.capital, max_position_fraction=max_position_fraction,
        loss_at_stop_cfd=r_unit, loss_at_stop_shares=shares.planned_loss_at_stop,
        break_even_cfd=cfd.break_even_pct, break_even_cfd_by_h=dict(cfd.break_even_by_horizon),
        break_even_shares=break_even_ratio(shares_plan) - 1, crossing_bars=crossing, cost_cfd_fixed=cost_cfd,
        cost_shares_fixed=cost_shares, financing_per_bar=fin, periods_per_year=sim.config.periods_per_year,
        rf=risk_free_rate, rf_note=rf_note, rf_config=rf_config,
        free_capital=free_capital_rates(rows, cfd, committed_shares, committed_cfd, sim.config.periods_per_year),
        grid=grid,
    )


# --------------------------------------------------------------------------- #
# Sensibilitatea la spread-ul de piață (aceleași traiectorii)
# --------------------------------------------------------------------------- #
#: Grila spread-ului de piață, dus-întors (jumătate la intrare, jumătate la ieșire): CFD = grila + markup-ul
#: brokerului, acțiuni reale = grila. Documentele dau doar markup-ul; spread-ul de piață e necunoscut.
MARKET_SPREAD_GRID: tuple[float, ...] = (0.0, 0.0005, 0.001, 0.002, 0.004)
#: Cheia analizorului în ``ModelResult.analysis`` (``pipeline.combine_analyzers``).
GRID_KEY = "spread_grid"


def _market_config(cfg: InstrumentConfig, spread: float) -> InstrumentConfig:
    return replace(cfg, spread_pct=spread, spread_entry_pct=None, spread_exit_pct=None, spread_stress_pct=None)


def make_grid_analyzer(plan_fn: Callable[[], ExecutionPlan | None], shares_fn: Callable[[], InstrumentConfig | None],
                       markup: float, horizon: str):  # type: ignore[no-untyped-def]
    """``simulation.PathAnalyzer``: EV-ul mediu (EUR) la ``horizon`` pe traiectoriile modelului, pentru fiecare punct al
    grilei, la CFD și la acțiuni reale; aceeași cantitate și aceleași atingeri ale nivelurilor ca analiza."""
    def analyze(ratio, horizon_steps, drift_step, var_step, ppy, touch_fn=None):  # type: ignore[no-untyped-def]
        plan, shares = plan_fn(), shares_fn()
        if plan is None or shares is None or horizon not in horizon_steps:
            return None
        steps = {horizon: horizon_steps[horizon]}
        touch = touch_fn(ratio) if touch_fn is not None else None
        out: dict[float, tuple[float, float]] = {}
        for m in MARKET_SPREAD_GRID:
            evs = [float(execute_paths(ratio, replace(plan, instrument=cfg), steps, touch)[horizon]["pnl"].mean())
                   for cfg in (_market_config(plan.instrument, m + markup), _market_config(shares, m))]
            out[m] = (evs[0], evs[1])
        return out
    return analyze


def summarize_grid(sim: SimulationReport, plan: ExecutionPlan, shares: InstrumentConfig, markup: float,
                   markup_known: bool, horizon: str, r_unit: float | None) -> SpreadGrid | None:
    """Mediana modelelor pe fiecare punct al grilei + break-even-ul de preț (fără finanțare) al fiecărei variante."""
    per_model = [m.analysis[GRID_KEY] for m in sim.models.values()
                 if isinstance(m.analysis, Mapping) and m.analysis.get(GRID_KEY)]
    if not per_model:
        return None
    points = []
    for m in MARKET_SPREAD_GRID:
        cfd_plan = replace(plan, instrument=_market_config(plan.instrument, m + markup))
        sh_plan = replace(plan, instrument=_market_config(shares, m))
        points.append(GridPoint(m, m + markup, break_even_ratio(cfd_plan) - 1, break_even_ratio(sh_plan) - 1,
                                model_median([pm[m][0] for pm in per_model if m in pm]),
                                model_median([pm[m][1] for pm in per_model if m in pm])))
    ranges = []
    for pm in per_model:
        diffs = [pm[m][1] - pm[m][0] for m in MARKET_SPREAD_GRID if m in pm]
        if diffs:
            ranges.append(max(diffs) - min(diffs))
    return SpreadGrid(horizon, markup, markup_known, r_unit, tuple(points), max(ranges) if ranges else None)


# --------------------------------------------------------------------------- #
# Text (raport, prompt, consolă, aplicație)
# --------------------------------------------------------------------------- #
def _eur(x: float | None) -> str:
    """Sumă cu semn în moneda de afișare (misiunea 27), fără „-0,00” (``instrument.fmt_signed``)."""
    return "—" if x is None else fmt_signed(dcur.money(x))


def _join(items: Sequence[str]) -> str:
    items = [format_value(x) for x in items]  # un orizont în zile („120d”) apare în cuvinte (misiunea 12.4)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + _t("shares_compare.join.si") + items[-1]


def _rate(x: float) -> str:
    return t("common.per_year", value=f"{num(x * 100, '.1f')}%")


def free_capital_cell(cmp: SharesComparison, horizon: str) -> str:
    fc = next((f for f in cmp.free_capital if f.horizon == horizon), None)
    if fc is None:
        return "—"
    return _rate(fc.rate) if fc.rate is not None else _t("shares_compare.free_capital_cell.cfd_ul_are")


def comparison_table(cmp: SharesComparison) -> tuple[list[str], list[list[str]]]:
    """EV net pe orizonturi: CFD, acțiuni reale, diferența (EUR și R), varianta mai ieftină și r*."""
    rows = []
    for r in cmp.rows:
        rows.append([r.horizon, _eur(r.cfd.ev_eur), _eur(r.shares.ev_eur), _eur(r.diff_eur), fmt_r(r.in_r(r.cfd.ev_eur)),
                     fmt_r(r.in_r(r.shares.ev_eur)), fmt_r(r.in_r(r.diff_eur)), r.cheaper_label,
                     free_capital_cell(cmp, r.horizon)])
    return list(comparison_head()), rows


def free_capital_line(cmp: SharesComparison) -> str | None:
    """Fraza calculată pentru r* la orizontul principal (descriptivă: nu presupune dobânda brokerului)."""
    fc = next((f for f in cmp.free_capital if f.horizon == cmp.focus), None)
    if fc is None:
        return None
    # misiunea 14 (A13-48): aceeași rată ca la costul de oportunitate (rata configurată sau, dacă e 0, cea a
    # sensibilității), cu nota ei — nu rata configurată de 0% lângă 2% folosit în rândul următor
    rf = _rate(cmp.rf) + cmp.rf_note
    if fc.rate is None:
        return (_t("shares_compare.free_capital_line.la_cfd_ul", horizon=fc.horizon, diff_eur=_eur(fc.diff_eur),
                   rf=rf, cur=dcur.CUR))
    return (_t("shares_compare.free_capital_line.rata_de_echilibru", horizon=fc.horizon, rate=_rate(fc.rate), rf=rf,
               diff_eur=_eur(fc.diff_eur), extra_capital=dcur.money(fc.extra_capital), p1=fc.years * 365,
               years=fc.years, cur=dcur.CUR))


def grid_table(grid: SpreadGrid) -> tuple[list[str], list[list[str]]]:
    """Sensibilitatea la spread-ul de piață: break-even-ul de preț și EV-ul net al ambelor variante."""
    h = grid.horizon
    k = "shares_compare.grid_table."
    head = [_t(k + "spread_de_piata"), _t(k + "cfd_spread"), _t(k + "break_even_cfd"), _t(k + "break_even_actiuni"),
            _t(k + "ev_net_cfd", h=h, cur=dcur.CUR), _t(k + "ev_net_actiuni", h=h, cur=dcur.CUR),
            _t(k + "diferenta_actiuni_cfd", cur=dcur.CUR),
            _t(k + "ev_cfd_r"), _t(k + "ev_actiuni_r")]
    rows = []
    for p in grid.points:
        rows.append([pct_text(p.market), pct_text(p.cfd_spread), fmt_pct(p.break_even_cfd, 2, True),
                     fmt_pct(p.break_even_shares, 2, True), _eur(p.ev_cfd), _eur(p.ev_shares), _eur(p.diff),
                     fmt_r(_in_r(p.ev_cfd, grid.r_unit)), fmt_r(_in_r(p.ev_shares, grid.r_unit))])
    return head, rows


def _in_r(x: float | None, unit: float | None) -> float | None:
    return None if x is None or not unit else x / unit


#: Sub această variație (EUR) a diferenței pe toată grila, diferența e „practic independentă” de spread-ul de piață.
GRID_FLAT_EUR = 0.005


def grid_lines(grid: SpreadGrid) -> list[str]:
    """Ce arată grila, cu variația REALĂ (în EUR) a diferenței acțiuni − CFD între primul și ultimul punct."""
    first, last = grid.points[0], grid.points[-1]
    markup = (_t("shares_compare.grid_lines.plus_markup_ul", markup=pct_text(grid.markup)) if grid.markup_known
              else _t("shares_compare.grid_lines.markup_ul_brokerului"))
    lines = [_t("shares_compare.grid_lines.spread_ul_de", market=pct_text(first.market),
                market2=pct_text(last.market), markup=markup)]
    rng = grid.diff_range
    if rng is not None and first.diff is not None and last.diff is not None:
        text = (_t("shares_compare.grid_lines.diferenta_actiuni_cfd", horizon=grid.horizon, rng=dcur.money(rng),
                   cur=dcur.CUR,
                   market=pct_text(first.market), market2=pct_text(last.market), diff=_eur(first.diff),
                   diff2=_eur(last.diff), ev_cfd=_eur(first.ev_cfd), ev_cfd2=_eur(last.ev_cfd),
                   ev_shares=_eur(first.ev_shares), ev_shares2=_eur(last.ev_shares)))
        per_model = grid.model_diff_range
        if rng < GRID_FLAT_EUR:
            text += _t("shares_compare.grid_lines.spread_ul_de_2")
        elif per_model is not None and per_model < GRID_FLAT_EUR:
            text += (_t("shares_compare.grid_lines.spread_ul_de_3", rng=dcur.money(rng), cur=dcur.CUR))
        else:
            text += (_t("shares_compare.grid_lines.spread_ul_de_4",
                        p1=dcur.money(per_model if per_model is not None else rng), cur=dcur.CUR))
        lines.append(text)
    lines.append(_t("shares_compare.grid_lines.break_even_ul", break_even_cfd=fmt_pct(first.break_even_cfd, 2, True),
                    break_even_cfd2=fmt_pct(last.break_even_cfd, 2, True),
                    break_even_shares=fmt_pct(first.break_even_shares, 2, True),
                    break_even_shares2=fmt_pct(last.break_even_shares, 2, True)))
    return lines


def distribution_table(cmp: SharesComparison) -> tuple[list[str], list[list[str]]]:
    """Distribuția netă (% din capitalul contului) și randamentul pe capitalul angajat, pe variantă și orizont.

    Mediana care e, de fapt, pierderea la stop e marcată „(= stop)” (regula tabelului net al analizei); cifra rămâne,
    pentru că pierderea la stop diferă între variante (costuri diferite).
    """
    head = [_t("common.horizon"), _t("shares_compare.distribution_table.variant"),
            _t("shares_compare.distribution_table.ev_net_cont"),
            _t("shares_compare.distribution_table.p5_net"), _t("shares_compare.distribution_table.mediana_neta"),
            _t("shares_compare.distribution_table.p95_net"), _t("shares_compare.distribution_table.p_pierdere_neta"),
            _t("shares_compare.distribution_table.randament_pe_capitalul")]
    rows = []
    for r in cmp.rows:
        for name, s in (("CFD", r.cfd), (_t("shares_compare.distribution_table.actiuni_reale"), r.shares)):
            median = fmt_pct(s.net_median, 1, True) + (" (= stop)" if s.median_at_stop else "")
            rows.append([r.horizon, name, fmt_pct(s.ev_pct, 2, True), fmt_pct(s.net_p5, 1, True),
                         median, fmt_pct(s.net_p95, 1, True), fmt_pct(s.prob_net_loss),
                         fmt_pct(s.return_on_committed, 1, True)])
    return head, rows


def _money(x: float) -> str:
    """Sumă pozitivă în moneda de afișare (misiunea 27), fără „-0.00”."""
    return num(dcur.money(max(x, 0.0) + 0.0), ',.2f')


def _crossing_text(cmp: SharesComparison) -> str:
    days = None if cmp.crossing_bars is None else cmp.crossing_bars * 365 / cmp.periods_per_year
    per_day = cmp.financing_per_bar * cmp.periods_per_year / 365
    fixed = (_t("shares_compare.crossing_text.costuri_fixe_intrare", cost_shares_fixed=_money(cmp.cost_shares_fixed),
                cost_cfd_fixed=_money(cmp.cost_cfd_fixed), p1=dcur.money(per_day), cur=dcur.CUR))
    # misiunea 18: aceleași costuri fixe, fără finanțare — înainte „acțiunile reale sunt mai ieftine” lângă 0,00 / 0,00
    if abs(cmp.cost_shares_fixed - cmp.cost_cfd_fixed) < TIE_EUR and abs(per_day) < TIE_EUR:
        return _t("shares_compare.crossing_text.la_pret_constant_egal", fixed=fixed)
    if days is None:
        return _t("shares_compare.crossing_text.la_pret_constant", fixed=fixed)
    if days == 0:
        return _t("shares_compare.crossing_text.la_pret_constant_2", fixed=fixed)
    return (_t("shares_compare.crossing_text.la_pret_constant_3", days=days, crossing_bars=cmp.crossing_bars,
               fixed=fixed))


def comparison_lines(cmp: SharesComparison) -> list[str]:
    """Concluzia calculată, capitalul angajat, executabilitatea, pierderea la stop, break-even-ul și nota opțională."""
    cheaper_cfd = [r.horizon for r in cmp.rows if r.cheaper == "cfd"]
    cheaper_sh = [r.horizon for r in cmp.rows if r.cheaper == "shares"]
    parts = []
    if cheaper_cfd:
        parts.append(_t("shares_compare.comparison_lines.cfd_ul_la", cheaper_cfd=_join(cheaper_cfd)))
    if cheaper_sh:
        parts.append(_t("shares_compare.comparison_lines.actiunile_reale_la", cheaper_sh=_join(cheaper_sh)))
    lines = [_t("shares_compare.comparison_lines.mai_ieftin_ev")
             + ("; ".join(parts) or _t("shares_compare.comparison_lines.la_egalitate")) + "."]
    switch = next((b for a, b in zip(cmp.rows, cmp.rows[1:]) if a.cheaper != b.cheaper and "tie" not in
                   (a.cheaper, b.cheaper)), None)
    if switch is not None:
        lines[0] = lines[0][:-1] + _t("shares_compare.comparison_lines.diferenta_isi_schimba",
                                      horizon=switch.horizon)
    lines.append(_t("shares_compare.crossing_text.no_financing") if cmp.cfd_financing_unknown
                 else _crossing_text(cmp))
    f = cmp.row(cmp.focus)
    if f is not None:
        lines.append(_t("shares_compare.comparison_lines.la_ev_net", focus=cmp.focus, ev_eur=_eur(f.cfd.ev_eur),
                        fmt_r=fmt_r(f.in_r(f.cfd.ev_eur)), ev_eur2=_eur(f.shares.ev_eur),
                        fmt_r2=fmt_r(f.in_r(f.shares.ev_eur)), diff_eur=_eur(f.diff_eur),
                        fmt_r3=fmt_r(f.in_r(f.diff_eur)), cur=dcur.CUR))
    # misiunea 18 (blocant): fără stop nu există „același risc la stop” și nici o pierdere planificată (era „0,00 EUR”)
    no_stop = cmp.cfd_plan.stop_ratio is None
    committed = dict(committed_cfd=dcur.money(cmp.committed_cfd), p1=cmp.committed_cfd / cmp.capital * 100,
                     committed_shares=dcur.money(cmp.committed_shares), p2=cmp.committed_shares / cmp.capital * 100,
                     units=cmp.shares_plan.units, cur=dcur.CUR)
    lines.append(_t("shares_compare.comparison_lines.capital_angajat_fara_stop", **committed) if no_stop else
                 _t("shares_compare.comparison_lines.capital_angajat_cfd", **committed))
    if not cmp.executable:
        lines.append(_t("shares_compare.comparison_lines.neexecutabil_la_acest",
                        committed_shares=dcur.money(cmp.committed_shares), limit=dcur.money(cmp.limit),
                        cur=dcur.CUR))
    breakeven = dict(break_even_shares=fmt_pct(cmp.break_even_shares, 2, True),
                     break_even_cfd=fmt_pct(cmp.break_even_cfd, 2, True))
    lines.append((_t("shares_compare.comparison_lines.fara_stop_break_even", **breakeven) if no_stop else
                  _t("shares_compare.comparison_lines.pierderea_planificata_la",
                     p1=dcur.money(cmp.loss_at_stop_cfd or 0), p2=dcur.money(cmp.loss_at_stop_shares or 0),
                     cur=dcur.CUR, **breakeven))
                 + (_t("shares_compare.comparison_lines.cu_finantarea_la", focus=cmp.focus,
                       fmt_pct=fmt_pct(cmp.break_even_cfd_by_h[cmp.focus], 2, True))
                    if cmp.focus in cmp.break_even_cfd_by_h else "") + ".")
    if f is not None:
        lines.append(_t("shares_compare.comparison_lines.randament_pe_capitalul", focus=cmp.focus,
                        return_on_committed=fmt_pct(f.cfd.return_on_committed, 1, True),
                        return_on_committed2=fmt_pct(f.shares.return_on_committed, 1, True)))
        rate_line = free_capital_line(cmp)
        if rate_line is not None:
            lines.append(rate_line)
        opp_sh = cmp.committed_shares * cmp.rf * f.years
        opp_cfd = cmp.committed_cfd * cmp.rf * f.years
        same = _t("shares_compare.comparison_lines.same_rate") if rate_line is not None else cmp.rf_note
        lines.append(_t("shares_compare.comparison_lines.optional_nu_inclus", focus=cmp.focus, rf=fmt_pct(cmp.rf, 1),
                        rf_note=same, opp_sh=dcur.money(opp_sh), opp_cfd=dcur.money(opp_cfd), cur=dcur.CUR))
    if cmp.dividends is not None:
        lines += dividend_lines(cmp.dividends)
    return lines


def unknown_cfd(cost_sources: Any = "") -> WithholdingRate:
    """Reținerea CFD necunoscută (rata 0, neconfirmată), cu motivul în limba curentă. Misiunea 40 (E7, F17): cu
    ``cost_sources`` dat (``None`` = fără profil), motivul real — fără profil, profilul fără nicio regulă, nicio regulă
    pentru piață, sau regula pieței cere categoria (rândul CFD lipsă, rândul fără categorie, altă categorie); fără
    argument, motivul general (adevărat în toate)."""
    if isinstance(cost_sources, str):
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd"))
    if cost_sources is None:
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd_no_profile"))
    gap = getattr(cost_sources, "dividend_gap", "category")  # revizuirea E7: cauza, din profil
    if not gap:
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd"))
    if gap == "none":
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd_no_rules"))
    if gap == "market":
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd_market"))
    if gap == "unknown_market":
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd_unknown_market"))
    spec = getattr(cost_sources, "spec", None)
    if spec is None:
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd_no_row", symbol=cost_sources.symbol))
    if not getattr(spec, "category", None):
        return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd_no_category",
                                                     symbol=cost_sources.symbol))
    return WithholdingRate(0.0, "neconfirmat", t("shares_compare.unknown_cfd_category", category=spec.category))


def unknown_shares() -> WithholdingRate:
    """Reținerea pe acțiunile reale necunoscută (rata 0, neconfirmată), cu motivul în limba curentă."""
    return WithholdingRate(0.0, "neconfirmat", i18n.surface_text("shares_compare.unknown_shares"))


def dividend_lines(info: DividendInfo) -> list[str]:
    """Randamentul din dividende și, pe rânduri separate, reținerea pe fiecare parte (CFD / acțiuni reale) cu starea
    ei (documentat / presupus / neconfirmat) și sursa."""
    y = info.dividend_yield
    head = _t("shares_compare.dividend_lines.dividende",
              p1=_t("shares_compare.dividend_lines.randament") if y.known else '',
              label=y.label) + (f"; {y.note}" if y.known and y.note else "")
    if not info.broker_known:
        return [head + _t("shares_compare.dividend_lines.ratele_retinute_pe")]
    if not y.known:
        head += _t("shares_compare.dividend_lines.nicio_retinere_scazuta")
    elif info.projected:
        head += _t("shares_compare.dividend_lines.retinerea_se_scade")
    else:
        head += _t("shares_compare.dividend_lines.fara_date_ex")
    cfd = info.cfd_withholding or unknown_cfd()
    shares = info.shares_withholding or unknown_shares()
    return [head, _t("shares_compare.dividend_lines.retinerea_dividendului_c", text=cfd.text()),
            _t("shares_compare.dividend_lines.retinerea_dividendului_a",
                                                                     text=shares.text())]


def dividend_asymmetry_notice(info: DividendInfo | None) -> str | None:
    """Avertismentul (o singură dată) când reținerile diferă între părți: în ce direcție înclină comparația și cât."""
    if info is None or not info.broker_known or not info.dividend_yield.known or not info.dividend_yield.value:
        return None
    cfd = info.cfd_withholding or unknown_cfd()
    shares = info.shares_withholding or unknown_shares()
    if abs(cfd.rate - shares.rate) < 1e-12:
        return None
    favored = (_t("shares_compare.dividend_asymmetry.actiunile_reale") if shares.rate < cfd.rate
               else _t("shares_compare.dividend_asymmetry.the_cfd"))
    diff = abs(cfd.rate - shares.rate) * info.dividend_yield.value * info.position_value
    text = (_t("shares_compare.dividend_asymmetry.dividende_asimetrice_ret", p1=cfd.rate * 100,
               status=withholding_status_label(cfd.status), p2=shares.rate * 100,
               status2=withholding_status_label(shares.status), favored=favored, diff=dcur.money(diff), cur=dcur.CUR))
    if shares.rate == 0 and shares.status == "neconfirmat":
        text += _t("shares_compare.dividend_asymmetry.actiunile_reale_nu")
    return text


def method_lines(cmp: SharesComparison) -> list[str]:
    """Ce include și ce nu include comparația (metodologie)."""
    v = cmp.variant
    lines = [
        _t("shares_compare.method_lines.costurile_actiunilor_rea", source=v.source, spread_note=v.spread_note),
        _t("shares_compare.method_lines.aceleasi_traiectorii_sim"),
        _t("shares_compare.method_lines.nu_sunt_modelate"),
    ]
    cfg = v.config
    if cfg.commission_threshold_eur is not None:
        lines.append(_t("shares_compare.method_lines.plafonul_lunar_de",
                        commission_threshold_eur=cfg.commission_threshold_eur, p1=cfg.monthly_turnover_eur or 0)
                     + (_t("shares_compare.method_lines.presupus_0_adica", hint=hint("turnover"))
                        if not cfg.monthly_turnover_eur else "") + ".")
    if cfg.lot_size >= 1 and abs(cmp.shares_plan.units - round(cmp.shares_plan.units)) > 1e-9:
        lines.append(_t("shares_compare.method_lines.cantitatea_e_fractionara", units=cmp.shares_plan.units))
    lines += list(v.warnings)
    if cmp.dividends is not None:
        lines.append(t("dividends.method_note"))
    return lines


def comparison_head() -> tuple[str, ...]:
    """COMPARISON_HEAD (în limba curentă)."""
    return (
        _t("shares_compare.comparison_head.0"),
        _t("shares_compare.comparison_head.1", cur=dcur.CUR),
        _t("shares_compare.comparison_head.2", cur=dcur.CUR),
        _t("shares_compare.comparison_head.3", cur=dcur.CUR),
        _t("shares_compare.comparison_head.4"),
        _t("shares_compare.comparison_head.5"),
        _t("shares_compare.comparison_head.6"),
        _t("shares_compare.comparison_head.7"),
        _t("shares_compare.comparison_head.8"),
    )


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "COMPARISON_HEAD": comparison_head,
})


__all__ = ["apply_spread_inputs", "broker_supports_shares", "build_comparison", "committed_cash", "comparison_head",
           "comparison_lines", "comparison_table", "ComparisonRow", "distribution_table", "dividend_lines",
           "DividendInfo", "free_capital_line", "FreeCapitalRate", "GRID_KEY", "grid_lines", "grid_table",
           "GridPoint", "instrument_supports_shares", "make_grid_analyzer", "MARKET_SPREAD_GRID", "method_lines",
           "shares_variant", "SharesComparison", "SharesVariant", "SpreadGrid", "summarize_grid", "VariantStats"]
