"""run_header.py — antetul obligatoriu al raportului și al promptului (misiunea 4, D2 / D5).

Pe un singur ecran: ce instrument, de la ce preț, cu ce derivă, cu ce volatilitate pe model și pe ce fereastră, ce
costuri (swap efectiv pe an, spread și sursa lui), ce cotație, câte traiectorii și ce sămânță. Fiecare rând are o
etichetă de natură — :data:`KIND_DATA` (date de piață sau intrări: prețuri, cotație, documente de broker, setări),
:data:`KIND_CALC` (calculat local din istoric / simulare) sau :data:`KIND_ASSUMED` (ipoteză: deriva, un cost lipsă
înlocuit cu 0 sau cu minimul brokerului). Același conținut în raport și în prompt (``header_items``).

``facts_block`` = blocul fix din prompt cu faptele pe care un asistent AI NU are voie să le ghicească (tipul
instrumentului, sursa costurilor, fără TER sau alte costuri inventate) și legenda etichetelor.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import display_currency as dcur
import target_first_note
import version
import i18n
from i18n import concat, deferred, join, lazy_texts, pct, t

#: Natura unui rând (identificatori, afișați ca „[date]” / „[calculat]” / „[presupus]” în limba curentă).
KIND_DATA = "date"
KIND_CALC = "calculat"
KIND_ASSUMED = "presupus"
KINDS = (KIND_DATA, KIND_CALC, KIND_ASSUMED)
DRIFT_MODES = ("zero", "historical", "risk_free")


def kind_label(kind: str) -> str:
    """Eticheta scurtă a naturii („date” / „calculat” / „presupus”), în limba curentă."""
    return t(f"run_header.kind.{kind}") if kind in KINDS else kind


def drift_text(mode: str) -> str:
    """Deriva simulării, explicată („zero — reper fără avantaj …”)."""
    return t(f"run_header.drift.{mode}") if mode in DRIFT_MODES else mode


#: Constantele de text (în limba curentă la fiecare citire; vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "KIND_TEXT": lambda: {k: t(f"run_header.kind_text.{k}") for k in KINDS},
    "DRIFT_TEXT": lambda: {m: drift_text(m) for m in DRIFT_MODES},
    "ZERO_DRIFT_TAG": "run_header.zero_drift_tag",
})


@dataclass(frozen=True)
class HeaderItem:
    """Un rând al antetului. ``value`` = textul complet (promptul, consola, rândul din tabel); ``short`` = forma
    condensată pentru tabelul din raportul HTML, cu ``value`` la cerere (misiunea 28: lista lungă a dividendelor
    lățea tabelul); ``None`` = același text peste tot."""

    label: str
    value: str
    kind: str
    short: str | None = None

    def text(self) -> str:
        return t("run_header.item_text", label=self.label, value=self.value, kind=kind_label(self.kind))


def drift_tag(mode: str) -> str:
    """„ — reper fără avantaj (derivă zero)” pentru titlurile rezultatelor cu derivă zero; altfel gol."""
    return t("run_header.drift_tag", tag=t("run_header.zero_drift_tag")) if mode == "zero" else ""


def _pct(x: float, d: int = 2) -> str:
    return pct(x, d)


def sigma_text(sim: Any) -> str:
    """σ anual pe model: GBM = calibrarea, bootstrap = varianța efectivă a blocurilor, GARCH = acum → termen lung."""
    ppy = sim.config.periods_per_year
    vol = float(sim.calibration.get("vol_annual", float("nan")))
    parts = []
    for name, m in sim.models.items():
        d = m.details or {}
        if name == "gbm":
            parts.append(concat(m.label, " ", _pct(vol, 1)))
        elif name == "bootstrap":
            ratio = d.get("effective_var_ratio", 1.0)
            parts.append(t("run_header.sigma_bootstrap", label=m.label, vol=_pct(vol * math.sqrt(ratio), 1)))
        elif name == "garch":
            cur, lr = d.get("garch_current_vol_period"), d.get("garch_long_run_vol_period")
            if cur is not None and lr is not None:
                parts.append(t("run_header.sigma_garch", label=m.label, now=_pct(cur * math.sqrt(ppy), 1),
                               long=_pct(lr * math.sqrt(ppy), 1)))
            else:
                parts.append(m.label)
        else:
            parts.append(m.label)
    return t("run_header.sigma_line", models=join(" · ", parts))


def _price_in_display(amount: float, unit: str) -> str:
    """„ (= 305,87 EUR)” lângă prețul de start: prețul în moneda contului, sau în moneda de afișare (misiunea 27).
    Când prețul e deja în moneda afișată (ex. 343,44 USD afișat în USD) paranteza ar repeta prețul și lipsește; la
    pence (GBp) rămâne, în lire."""
    shown = dcur.current()
    if not shown.is_account and unit == shown.code:
        return ""
    return t("run_header.price_eur", eur=dcur.money(amount), cur=dcur.CUR)


def header_items(sim: Any, start: Any, instrument: Any = None, plan: Any = None, cost_sources: Any = None,
                 unit: str = "", window: tuple[Any, Any] | None = None, alerts: Any = None,
                 extra: Any = (), currency_item: Any = None, fx_rate: float | None = None,
                 source_item: Any = None) -> list[HeaderItem]:
    """Rândurile antetului. ``window`` = (prima, ultima dată) a ferestrei de calibrare."""
    u = " " + unit if unit else ""  # păstrează rețeta textului (misiunea 38, E3)
    cfg = sim.config
    items = []
    kind = instrument.label if instrument is not None else t("run_header.no_instrument")
    if instrument is not None and instrument.full_margin:  # misiunea 21: marja 100% = fără levier
        kind = concat(kind, t("run_header.cfd_no_leverage"))
    elif instrument is not None and instrument.is_cfd:
        kind = concat(kind, t("run_header.cfd_leverage", leverage=instrument.effective_leverage))
    items.append(HeaderItem(t("run_header.label.instrument"), kind, KIND_DATA))
    if start is not None:
        import basis  # import local: basis importă instrument / simulare
        entry = t("run_header.your_entry", entry=start.entry, unit=u) if start.entry is not None else ""
        # prețul și în moneda contului (în moneda de afișare, fără repetiție când prețul e deja în ea, misiunea 27)
        eur = deferred(_price_in_display, start.price * fx_rate, unit) if fx_rate else ""
        items.append(HeaderItem(t("run_header.label.start"),
                                t("run_header.start_value", price=start.price, unit=u, eur=eur,
                                  mode=basis.mode_label(start.mode), source=start.source, entry=entry), KIND_DATA))
        q = start.quote
        items.append(HeaderItem(t("run_header.label.bid_ask"),
                                t("run_header.bid_ask", bid=q.bid, ask=q.ask, unit=u) if q is not None
                                else t("run_header.no_quote"), KIND_DATA))
    else:
        items.append(HeaderItem(t("run_header.label.start"), t("run_header.start_last_close", price=sim.spot),
                                KIND_DATA))
    if currency_item is not None:
        items.append(currency_item)
    items.append(HeaderItem(t("run_header.label.drift"), drift_text(cfg.drift_mode), KIND_ASSUMED))
    n = int(sim.calibration.get("n_returns", 0))
    span = t("run_header.window_span", first=window[0], last=window[1]) if window is not None else ""
    items.append(HeaderItem(t("run_header.label.sigma"), sigma_text(sim), KIND_CALC))
    items.append(HeaderItem(t("run_header.label.window"),
                            t("run_header.window", years=cfg.calibration_years, span=span, n=n), KIND_DATA))
    if source_item is not None:  # misiunea 40 (E4, F8): de unde vin prețurile
        items.append(source_item)
    if instrument is not None:
        spread_src, spread_kind = t("run_header.spread_configured"), KIND_DATA
        if cost_sources is not None:
            fs = next((f for f in cost_sources.provenance if f.field == "spread"), None)
            if fs is not None:
                spread_src = concat(fs.origin_label, " — ", fs.detail) if fs.detail else fs.origin_label
                spread_kind = KIND_ASSUMED if fs.origin in ("minim", "implicit", "derivat") else KIND_DATA
        elif instrument.spread_entry == 0:
            spread_src, spread_kind = t("run_header.spread_unconfigured"), KIND_ASSUMED
        items.append(HeaderItem(t("run_header.label.spread"),
                                t("run_header.spread", entry=_pct(instrument.spread_entry, 3),
                                  exit=_pct(instrument.spread_exit, 3), source=spread_src), spread_kind))
        if instrument.is_cfd and plan is not None:
            swap = plan.daily_financing * plan.periods_per_year
            items.append(HeaderItem(t("run_header.label.swap_long"), t("run_header.swap", swap=_pct(swap)),
                                    KIND_DATA if swap else KIND_ASSUMED))
        elif not instrument.is_cfd:
            items.append(HeaderItem(t("run_header.label.swap"), t("run_header.swap_none"), KIND_DATA))
    status = getattr(cost_sources, "profile_status", "") if cost_sources is not None else ""
    if status:  # misiunea 7.4: data documentelor și confirmarea valorilor din cont, în fiecare raport
        items.append(HeaderItem(t("run_header.label.profile"), status, KIND_DATA))
    items += list(extra)  # ex. „Dividende în orizont” (pipeline.dividend_header)
    see = alerts.see("rough") if alerts is not None else ""
    rough = t("run_header.rough_see", see=see) if see else (t("run_header.rough") if cfg.n_paths < 20_000 else "")
    items.append(HeaderItem(t("run_header.label.paths"), t("run_header.paths", n=cfg.n_paths, rough=rough,
                                                           seed=cfg.seed), KIND_DATA))
    items.append(HeaderItem(t("run_header.label.program"), version.version_text(), KIND_DATA))  # versiunea unică
    return items


def facts_block(instrument: Any, cost_sources: Any, drift_mode: str) -> list[str]:
    """Faptele fixe din prompt: ce NU are voie să ghicească un asistent AI."""
    from instrument import financing_unknown

    if instrument is None:
        kind = t("run_header.facts.kind_none")
    else:
        kind = (t(f"run_header.facts.kind_{instrument.kind}") if instrument.kind in ("cfd", "shares", "etf")
                else instrument.kind)
    if cost_sources is not None:
        src = t("run_header.facts.src_profile", broker=cost_sources.broker_label)
    elif instrument is not None:
        src = i18n.surface_text("run_header.facts.src_local")
    else:
        src = t("run_header.facts.src_none")
    return [
        t("run_header.facts.kind", kind=kind),
        t("run_header.facts.costs", src=src),
        *([t("run_header.facts.no_financing")] if financing_unknown(instrument, cost_sources) else []),  # M36 (K2)
        t("run_header.facts.ter"),
        t("run_header.facts.labels", data=kind_label(KIND_DATA), calc=kind_label(KIND_CALC),
          assumed=kind_label(KIND_ASSUMED)),
        t("run_header.facts.drift", drift=drift_text(drift_mode)),
        target_first_note.facts_line(),  # misiunea 14 (A13-01, A13-29): limitele validării, ca fapt
    ]


def must_be_true_lines(breakeven: Any, exp: Any, focus: str | None, drift_mode: str) -> list[str]:
    """„Ce trebuie să fie adevărat”, la începutul raportului și al promptului: deriva de echilibru (creșterea medie a
    prețului la care EV net = 0), apoi pragul pentru P(țintă înainte de stop). Fără CAGR-ul simbolului (misiunea 14,
    A13-14): lângă deriva necesară invita la extrapolarea trendului; el rămâne în secțiunea derivei de echilibru, cu
    nota despre bias-ul de selecție."""
    from breakeven_drift import breakeven_lines
    from expectancy import EXPIRY_NO_COMPARE
    from instrument import fmt_pct

    drift = t("run_header.drift_short.zero") if drift_mode == "zero" else drift_mode
    out: list[str] = []
    if breakeven is not None and breakeven.horizons:
        out += breakeven_lines(breakeven, focus)[:1]
    if exp is not None and exp.horizons:
        labels = [h.horizon for h in exp.horizons]
        h = exp.get(focus) if focus in labels else exp.horizons[-1]
        if exp.threshold is not None and h.closeout_first is not None:  # misiunea 40 (E1): închiderea forțată întâi
            thr = h.threshold_net if h.threshold_net is not None else exp.threshold.net
            out.append(t("run_header.must.threshold_closeout", horizon=h.horizon, closeout=fmt_pct(h.prob_closeout),
                         p=fmt_pct(h.prob_target_first), drift=drift, threshold=fmt_pct(thr)))
        elif exp.threshold is not None and h.mostly_expires:  # misiunea 36 (K3): pragul ignoră expirările
            thr = h.threshold_net if h.threshold_net is not None else exp.threshold.net
            out.append(t("run_header.must.threshold_expiry", horizon=h.horizon, expiry=fmt_pct(h.prob_expiry),
                         limit=fmt_pct(EXPIRY_NO_COMPARE, 0), p=fmt_pct(h.prob_target_first), drift=drift,
                         threshold=fmt_pct(thr)))
        elif exp.threshold is not None:
            thr = h.threshold_net if h.threshold_net is not None else exp.threshold.net
            out.append(t("run_header.must.threshold", horizon=h.horizon, threshold=fmt_pct(thr),
                         p=fmt_pct(h.prob_target_first), drift=drift))
        else:
            out.append(t("run_header.must.no_levels", horizon=h.horizon, ev=dcur.money(h.ev_eur), drift=drift,
                         cur=dcur.CUR))
    if not out:
        out.append(t("run_header.must.nothing", drift=drift))
    return out
