"""plain_summary.py — „Pe scurt”: rezumatul analizei în limbaj simplu, generat determinist din cifre (fără AI).

Apare în capul raportului și în pagina „Analiză”, deasupra cifrelor-cheie (comutatorul „Simplu / Detaliat”).
Reguli (misiunea 8, etapa 2):

* frecvențe naturale („din 100 de scenarii simulate, cam 36 ating ținta înainte de stop”), nu doar procente;
* cel mult :data:`MAX_SENTENCES` propoziții (+ :data:`UNCOUNTED`, cel mult :data:`MAX_TOTAL`), fiecare sub
  :data:`MAX_WORDS` cuvinte (excepția: propoziția despre
  probabilitățile mici, cu textul cerut, :data:`WORD_LIMITS`); ordinea și ce se taie când nu încap = :data:`PRIORITY`;
* ținta, stopul și valoarea așteptată se explică pe scurt la prima apariție;
* după frecvența țintei: la derivă zero cifra e un reper geometric, iar testul istoric n-a găsit că separă setup-urile
  (misiunea 14, ``target_first_note``; nu se taie);
* cel mai mare cost și ce ar trebui să fie adevărat pentru echilibru;
* apare în ORICE analiză (misiunea 12.3): fără țintă / stop o spune, iar dacă decizia e blocată, spune de ce
  (:func:`blocked_reason`, fără recomandare); fără plan de execuție lipsesc doar propozițiile în cifre nete;
* închiderea forțată doar peste :data:`CLOSEOUT_MENTION`; numărul avertismentelor cu gravitatea cea mai mare;
* când raportul arată o probabilitate de stop / avertizare de marjă / închidere forțată sub 5%: frecvența prezisă și
  cea realizată în testul istoric, doar în domeniul testului, altfel o frază fără cifre (``tail_note``, misiunile 12 și
  12.1) — și mențiunea scurtă a modului „Simplu”;
* fără recomandări și fără cuvinte-verdict (bun, rău, cumpără, evită …), fără culori;
* ultima propoziție: nu este sfat financiar, iar modelul are limite.

Fiecare număr din text are un :class:`Fact` cu valoarea și forma lui din raport (aceeași funcție de formatare ca
tabelele), ca testele să verifice că rezumatul nu spune altceva decât raportul.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

import clock
import display_currency as dcur

from alerts import BLOCKS, SEVERITY_ORDER
from i18n import date as fmt_date
from i18n import horizon_words as i18n_horizon_words
from i18n import num, pct, t
from expectancy import TESTED_MIN_BARS

MAX_SENTENCES = 8
#: Propozițiile care nu ocupă unul dintre cele :data:`MAX_SENTENCES` locuri: orizontul scurt (misiunea 15, A13-27).
#: Reperul geometric (misiunea 14, atunci tot în afara celor 8) e din misiunea 17 în aceeași propoziție cu frecvența
#: țintei (``target_first``): apăreau mereu împreună, deci „Pe scurt” revine la 8 propoziții cu aceleași informații și
#: aceeași regulă de tăiere (frecvența cu reperul nu se taie, ca reperul înainte).
UNCOUNTED = frozenset({"short_horizon"})
MAX_TOTAL = MAX_SENTENCES + len(UNCOUNTED)
MAX_WORDS = 25
#: Limitele care diferă de :data:`MAX_WORDS`: propoziția despre probabilitățile mici are textul cerut de autor (misiunea
#: 12.1, ~30 de cuvinte cu un mecanism, mai mult cu trei); decizia blocată cu mai multe avertismente are numărul lor,
#: trimiterea și motivul (misiunea 12.3, până la 31 de cuvinte în engleză). Misiunea 17: fraza cerută pentru șansele mici
#: în afara testului („nu știm cât de bine sunt calibrate …”) are, cu exemplul numit, până la 38 de cuvinte în engleză.
#: Frecvența țintei cu reperul geometric (misiunea 17): cele două propoziții de până atunci (~15 + ~35 de cuvinte).
WORD_LIMITS = {"small_probabilities": 40, "alerts_blocks": 32, "target_first": 55, "closeout_first": 32}
#: Prioritatea fiecărei propoziții (mică = mai importantă): ordinea afișării și, când sunt mai multe decât încap (ultima
#: e mereu „nu este sfat financiar”), ce se taie — de la prioritatea cea mai mare. Închiderea forțată (CFD) și „la
#: acțiuni reale nu există levier” sunt alternative, cu aceeași prioritate (misiunea 12.1: propoziția despre levier
#: rămâne); la fel pragul de echilibru și, la un CFD fără țintă sau fără stop, mișcarea care acoperă costurile medii
#: (misiunea 12.3). La acțiuni reale cu lista plină rămân „nu există levier” și cel mai mare cost, iar numărul
#: avertismentelor (afișate oricum sus) cade — decizia autorului, misiunea 12.2. Decizia blocată vine imediat după
#: niveluri (misiunea 12.3: „Pe scurt” apare în toate analizele, cu motivul blocării). :data:`NEVER_CUT` nu se taie
#: niciodată: nivelurile, decizia blocată și propoziția despre probabilitățile mici (misiunea 12.3: când nota se
#: aplică, apare în „Pe scurt” în ambele moduri; altfel, cu decizia blocată și lista plină, ar fi fost prima tăiată).
#: Cu pragul de închidere forțată egal cu levierul (misiunea 39: costurile singure încheie poziția, sau de la intrare),
#: închiderea forțată vine imediat după poziție și nu se taie. Când ea vine înaintea stopului (misiunea 40, E1:
#: ``instrument.closeout_first``), propoziția ei (``closeout_first``) vine imediat după țintă, cu ieșirile reale la țintă.
PRIORITY = {"levels": 1, "alerts_blocks": 1.5, "target_first": 2, "closeout_first": 2.05, "cfd_position": 2.5,
            "closeout_at_leverage": 2.55,
            "short_horizon": 2.6,
            "ev": 3, "breakeven": 4,
            "cost_move": 4,
            "cost": 5, "no_financing": 5, "closeout": 6, "shares_no_closeout": 6, "small_probabilities": 6.5, "alerts_misleads": 7,
            "alerts_info": 7, "no_stop": 7.5, "capital_limited": 7.6, "models_disagree": 8, "stale_documents": 8.5}
NEVER_CUT = frozenset({"levels", "alerts_blocks", "target_first", "closeout_first", "closeout_at_leverage",
                       "small_probabilities"})
#: Avertismentele care blochează decizia cu motiv propriu în „Pe scurt” (cheile ``alerts.RULES`` cu gravitatea
#: „blochează”; ``plain.blocked_reason.<cheie>``); oricare altul → ``plain.blocked_reason.other``.
BLOCKED_REASONS: tuple[str, ...] = ("close_only", "closeout_at_entry", "not_executable", "no_stop", "zero_position",
                                    "zero_position_explicit", "min_trade_value",
                                    "min_order", "no_model", "allocation", "data_expired",
                                    "currency_unconverted")
#: P(închidere forțată) de la care rezumatul o menționează.
CLOSEOUT_MENTION = 0.02  # = instrument.CLOSEOUT_SIGNIFICANT (test)
#: Valoarea așteptată sub atâtea erori standard Monte Carlo (în valoare absolută) e „aproape pe zero, în marja
#: zgomotului simulării” (misiunea 19): înainte „câștigă cam 7 EUR” apărea și cu EV +7 ± 15.
EV_NOISE_SE = 2.0
#: Diferența dintre modele (P(țintă înainte de stop), max − min) de la care rezumatul spune că nu sunt de acord.
DISAGREE_PP = 0.10
#: Vârsta documentelor de cost (zile) peste care rezumatul spune că pot fi depășite (ca ``broker.DEFAULT_MAX_AGE_DAYS``).
STALE_DAYS = 90
#: Câte analize se arată implicit în modul „Simplu” (primele rulări); apoi „Detaliat”.
FIRST_RUNS_SIMPLE = 3
VIEWS: tuple[str, ...] = ("simple", "detailed")
#: Termenii din „Ce înseamnă?” (cheile ``plain.glossary.<termen>`` / ``plain.glossary_def.<termen>``).
GLOSSARY_TERMS: tuple[str, ...] = ("target", "stop", "scenario", "ev", "breakeven", "costs", "financing", "closeout",
                                   "drift", "percentiles")


@dataclass(frozen=True)
class Fact:
    """Un număr din rezumat: cum apare acolo (``shown``), valoarea și forma lui în raport (``report_text``)."""

    shown: str
    value: float
    report_text: str
    kind: str  # „frequency” (din 100), „eur”, „price”, „pct” (procent rotunjit), „count”, „ref” (A1 …), „date”


@dataclass(frozen=True)
class PlainSummary:
    sentences: tuple[str, ...]
    facts: tuple[Fact, ...]
    #: Identificatorul fiecărei propoziții (cheile :data:`PRIORITY`; ultima = ``not_advice``).
    ids: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return " ".join(self.sentences)


def word_limit(sentence_id: str) -> int:
    return WORD_LIMITS.get(sentence_id, MAX_WORDS)


def default_view(previous_runs: int) -> str:
    """„Simplu” la primele :data:`FIRST_RUNS_SIMPLE` analize, apoi „Detaliat”."""
    return "simple" if previous_runs < FIRST_RUNS_SIMPLE else "detailed"


def horizon_words(label: str) -> str:
    """„1y” → „1 an” / „1 year”, „3m” → „3 luni” / „3 months”, „120d” → „120 de zile”, „0.4762y” → „cam 6 luni” (în
    limba curentă, :func:`i18n.horizon_words`); altfel eticheta ca atare."""
    return i18n_horizon_words(label)


def _freq(p: float) -> int:
    """Probabilitate → „din 100” (rotunjit)."""
    return int(round(float(p) * 100))


def glossary() -> list[tuple[str, str]]:
    """„Ce înseamnă?”: (termen, explicație) în limba curentă."""
    return [(t(f"plain.glossary.{k}"), t(f"plain.glossary_def.{k}")) for k in GLOSSARY_TERMS]


def word_count(sentence: str) -> int:
    return len(re.findall(r"[^\s—–]+", sentence))


def ev_in_noise(ev: float, se: float | None) -> bool:
    """|EV| < :data:`EV_NOISE_SE` erori standard Monte Carlo (misiunea 19); fără eroare cunoscută → ``False``."""
    return se is not None and se > 0 and abs(ev) < EV_NOISE_SE * se


def blocked_reason(key: str) -> str:
    """Motivul unui avertisment care blochează decizia, în limbaj simplu, fără recomandare (misiunea 12.3); o cheie
    necunoscută → motivul general."""
    return t(f"plain.blocked_reason.{key if key in BLOCKED_REASONS else 'other'}")


def no_costs_phrase(cost_sources: Any) -> Any:
    """Misiunea 29 (I7): de ce cifrele nete nu au costuri, pe cazuri — „comision 0%, spread necunoscut” (profilul are
    regula de comision, 0 sub plafon, dar spread-ul acțiunii nu e cunoscut), „spread și comision necunoscute”, „fără
    costuri configurate” (fără profil de broker) sau, doar când costurile chiar sunt zero, „fără costuri în calcul”."""
    if cost_sources is None:
        return t("plain.costs.none_configured")
    prov = list(getattr(cost_sources, "provenance", ()) or ())
    spread_unknown = any(f.field == "spread" and f.origin == "implicit" for f in prov)
    commission_rule = any(str(f.field).startswith("section:commission") for f in prov)
    if spread_unknown:
        return t("plain.costs.commission_zero_spread_unknown" if commission_rule else "plain.costs.spread_unknown")
    return t("plain.costs.zero")


def build_summary(sim: Any, execution: Any, alerts: Any = None, cost_sources: Any = None, focus: str | None = None,
                  today: dt.date | None = None, tail: Any = None, unit: str = "",
                  scale: float = 1.0) -> PlainSummary | None:
    """Rezumatul unei analize — pentru ORICE analiză (misiunea 12.3: și fără țintă, fără stop, fără plan de execuție
    sau cu decizia blocată; înainte ``None`` fără țintă, deci „Pe scurt” și comutatorul „Simplu / Detaliat” lipseau).
    ``None`` doar fără niciun orizont simulat. Fără plan de execuție lipsesc doar propozițiile în cifre nete (EV,
    costuri, închiderea forțată).

    ``tail`` = ``tail_note.Assessment`` al analizei (probabilitățile de stop / avertizare de marjă / închidere forțată
    afișate sub 5%, în domeniul testului istoric sau în afara lui); ``None`` / gol = nicio astfel de valoare. ``unit`` =
    moneda prețurilor, folosită doar fără plan de execuție (altfel ``plan.price_label``); ``scale`` = unitatea datelor →
    moneda utilizatorului (0.01 pentru pence cu ``--price-scale``; altfel ``instrument.scale`` al planului)."""
    import target_first_note
    from basis import _eur
    from expectancy import expectancy, model_median
    from instrument import closeout_kind, financing_unknown, fmt_ev, fmt_pct

    lv = sim.levels
    exp = expectancy(sim, execution)
    h = None
    if exp is not None and exp.horizons:
        labels = [x.horizon for x in exp.horizons]
        h = exp.get(focus) if focus in labels else exp.horizons[-1]
        hz = h.horizon
    else:
        labels = list(getattr(sim, "horizon_labels", ()) or ())
        if not labels:
            return None
        hz = focus if focus in labels else labels[-1]
    plan = execution.plan if execution is not None else None
    cfg = plan.instrument if plan is not None else None
    unit = plan.price_label if plan is not None else unit
    # misiunea 14 (A13-03): nivelurile simulării sunt în unitatea datelor (pence la .L); textul are moneda utilizatorului
    scale = cfg.scale if cfg is not None else float(scale)
    pending: list[Fact] = []  # numerele propoziției în lucru
    out: list[tuple[str, str, tuple[Fact, ...]]] = []  # (identificator, propoziție, numerele ei)

    def fact(shown: str, value: float, report_text: str, kind: str) -> str:
        pending.append(Fact(shown, float(value), report_text, kind))
        return shown

    def push(sentence_id: str, sentence: str) -> None:
        out.append((sentence_id, sentence, tuple(pending)))
        pending.clear()

    def price(value: float) -> str:
        return fact(num(value, ",.2f"), value, num(value, ",.2f"), "price")

    # 1. nivelurile, cu explicația lor (prețurile din tabelul simulărilor / constatări, același format)
    if lv.target is not None and lv.stop is not None:
        push("levels", t("plain.levels", target=price(lv.target * scale), stop=price(lv.stop * scale), unit=unit))
    elif lv.target is not None:
        push("levels", t("plain.levels_no_stop", target=price(lv.target * scale), unit=unit))
    elif lv.stop is not None:
        push("levels", t("plain.levels_no_target", stop=price(lv.stop * scale), unit=unit))
    else:
        push("levels", t("plain.levels_none"))
    # 1b. decizia blocată (misiunea 12.3): de ce, în limbaj simplu, imediat după niveluri; nu se taie niciodată
    blocking = [a for a in alerts.items if a.severity == BLOCKS] if alerts else []
    if blocking:
        first = blocking[0]
        ref = fact(first.ref, 0.0, first.ref, "ref")
        if len(blocking) == 1:
            push("alerts_blocks", t("plain.blocked", ref=ref, reason=blocked_reason(first.key)))
        else:
            n = fact(str(len(blocking)), len(blocking), blocking[-1].ref, "count")
            push("alerts_blocks", t("plain.blocked_many", n=n, ref=ref, reason=blocked_reason(first.key)))
    # 2. frecvența naturală a țintei înainte de stop (din simulare: există și fără plan de execuție)
    ptf = h.prob_target_first if h is not None else (
        model_median([m.horizons[hz].prob_target_first for m in sim.models.values() if hz in m.horizons])
        if lv.target is not None and lv.stop is not None else None)
    if ptf is not None:
        shown = fact(str(_freq(ptf)), ptf, fmt_pct(ptf), "frequency")
        # misiunea 14 (A13-01): ce înseamnă cifra — la derivă zero un reper geometric; testul istoric n-a găsit că
        # separă setup-urile (nu se taie: fără el, frecvența s-ar citi ca șansa setup-ului). Misiunea 17: în aceeași
        # propoziție cu frecvența
        push("target_first", target_first_note.plain_sentence(target_first_note.drift_mode_of(sim), n=shown,
                                                              price=h is not None and h.closeout_first is not None,
                                                              horizon=horizon_words(hz)))
    # misiunea 15 (A13-27): un orizont principal sub 60 de bare e în afara testului istoric (60 și 120 de zile)
    steps = h.steps if h is not None else next((getattr(m.horizons[hz], "steps", None) for m in sim.models.values()
                                                if hz in m.horizons), None)
    if steps is not None and steps < TESTED_MIN_BARS:
        push("short_horizon", t("plain.short_horizon", horizon=horizon_words(hz), bars=TESTED_MIN_BARS))
    if h is not None and execution is not None:
        # costurile medii pe tipuri (mediana modelelor, ca tabelul „Baza calculului”): cel mai mare cost (5.) și,
        # fără niciun cost, formularea „fără costuri” în locul lui „după costuri” (misiunea 14, A13-05)
        costs = {}
        for attr, name in (("mean_cost_spread", "spread"), ("mean_financing", "financing"),
                           ("mean_cost_other", "other")):
            vals = [getattr(s[hz], attr) for s in execution.stats.values() if hz in s]
            vals = [v for v in vals if v is not None]
            if vals:
                costs[name] = float(np.median(vals))
        no_costs = not any(v >= 0.005 for v in costs.values())
        nc = "_no_costs" if no_costs else ""
        # misiunea 29 (I12): la CFD, mărimea poziției, marja folosită și levierul (în „Simplu” lipseau: erau doar în
        # cardul „Marjă folosită” și în secțiunile ascunse); aceleași cifre ca acel card
        if cfg.is_cfd and getattr(plan, "units", None) and getattr(plan, "capital", 0) > 0:
            from instrument import format_quantity

            lev = plan.instrument.effective_leverage
            margin = plan.notional / lev
            qty = format_quantity(plan.units, cfg)
            units = fact(qty, plan.units, qty, "count")
            shown_margin = fact(num(dcur.money(margin), ",.0f"), margin, num(dcur.money(margin), ",.2f"), "eur")
            share = margin / plan.capital * 100
            used = fact(num(share, ".1f") + "%", share, num(share, ".1f") + "%", "pct")
            key = "plain.cfd_position_full" if plan.instrument.full_margin else "plain.cfd_position"
            push("cfd_position", t(key, units=units, margin=shown_margin, cur=dcur.CUR, lev=num(lev, ".3g"),
                                   pct=used))
        # misiunea 29 (I7): DE CE nu sunt costuri — „comision 0%, spread necunoscut” nu e „fără costuri”
        why = {"costs": no_costs_phrase(cost_sources)} if no_costs else {}
        # 3. valoarea așteptată (în EUR, rotunjită), explicată; în marja zgomotului simulării (|EV| < 2 erori Monte
        # Carlo, misiunea 19) fără sumă și fără „câștigă / pierde”: semnul nu se poate deosebi de zgomot
        ev = h.ev_eur
        noise = ev_in_noise(ev, h.ev_se)
        sign = "noise" if noise else "loss" if ev <= -0.5 else "gain" if ev >= 0.5 else "zero"
        if no_costs and sign in ("zero", "noise") and target_first_note.drift_mode_of(sim) == "zero":
            push("ev", t("plain.ev_zero_tautology", **why))  # EV ≈ 0 prin construcție: deriva zero și niciun cost
        elif noise:
            push("ev", t(f"plain.ev_noise{nc}", horizon=horizon_words(hz), **why))
        else:
            # forma din raport (fără cenți cu eroarea MC ≥ 1); sumele în moneda de afișare (misiunea 27)
            ev_text = fmt_ev(dcur.money(ev), dcur.money(h.ev_se), with_se=False)
            amount = fact(num(dcur.money(abs(ev)), ",.0f"), abs(ev), ev_text, "eur")
            push("ev", t(f"plain.ev_{sign}{nc}", amount=amount, horizon=horizon_words(hz), cur=dcur.CUR, **why))
        # 4. ce trebuie să fie adevărat: pragul de echilibru, tot ca frecvență; la un CFD fără țintă sau fără stop,
        # mișcarea de preț care acoperă costurile medii ale EV (aceeași cifră ca în secțiunea costurilor)
        thr = h.threshold_net if h.threshold_net is not None else (exp.threshold.net if exp.threshold else None)
        plan = getattr(execution, "plan", None)
        at_leverage = closeout_kind(plan) if plan is not None else None  # misiunea 39: pragul de închidere = levierul
        if at_leverage == "entry":
            pass  # închisă forțat în prima bară: nicio poziție nu mai ajunge la țintă sau la stop, deci niciun prag
        elif h.closeout_first is not None and lv.stop is not None:
            pass  # misiunea 40 (E1): închiderea forțată vine înaintea stopului — pragul (ieșirile la țintă / stop) nu se aplică
        elif thr is not None and lv.stop is not None and h.mostly_expires:  # A13-27: pragul ignoră expirările
            shown = fact(str(_freq(h.prob_expiry)), h.prob_expiry, fmt_pct(h.prob_expiry), "frequency")
            push("breakeven", t("plain.breakeven_expiry", n=shown, horizon=horizon_words(hz)))
        elif thr is not None and lv.stop is not None:
            shown = fact(str(_freq(thr)), thr, fmt_pct(thr), "frequency")
            push("breakeven", t(f"plain.breakeven{nc}", n=shown, **why))
        elif cfg.is_cfd and (move := execution.cost_move(hz)) is not None and move >= 0.005:
            shown = fact(num(round(move * 100), ",") + "%", move, pct(move, 2), "pct")
            push("cost_move", t("plain.cost_move", pct=shown, horizon=horizon_words(hz)))
        # 5. cel mai mare cost; misiunea 36 (E3, K1): la un CFD fără finanțarea overnight, în locul lui rezerva —
        # „după costuri” e optimist, iar „cel mai mare cost e spread-ul” ar ascunde costul care lipsește (rata 0 →
        # finanțarea simulată e 0; una simulată nenulă înseamnă că finanțarea nu lipsește)
        if financing_unknown(cfg, cost_sources) and costs.get("financing", 0.0) < 0.005:
            push("no_financing", t("plain.no_financing"))
        elif costs:
            name, value = max(costs.items(), key=lambda kv: kv[1])
            if value >= 0.5:
                amount = fact(num(dcur.money(value), ",.0f"), value, _eur(-value), "eur")
                push("cost", t(f"plain.cost_{name}", amount=amount, cur=dcur.CUR))
        # 6. închiderea forțată (doar CFD, doar peste prag) sau, la acțiuni reale, lipsa ei
        if cfg.is_cfd:
            co = execution.median_over_models(hz, "prob_closeout")
            first = h.closeout_first if at_leverage is None else None
            if first is not None and co is not None:  # misiunea 40 (E1): sus, netăiată, cu ieșirile reale la țintă
                shown = fact(str(_freq(co)), co, fmt_pct(co), "frequency")
                hit = execution.median_over_models(hz, "prob_exit_target") if lv.target is not None else None
                n_target = fact(str(_freq(hit)), hit, fmt_pct(hit), "frequency") if hit is not None else None
                key = ("plain.closeout_before_stop" if first == "stop" else "plain.closeout_first") + (
                    "" if n_target is not None else "_no_target")
                if lv.stop is None and n_target is not None:  # revizuirea E1: fără stop, nu „înaintea stopului”
                    key = "plain.closeout_first_no_stop"
                push("closeout_first", t(key, n=shown, n_target=n_target) if n_target is not None else t(key, n=shown))
            elif co is not None and co >= CLOSEOUT_MENTION:
                shown = fact(str(_freq(co)), co, fmt_pct(co), "frequency")
                push("closeout" if at_leverage is None else "closeout_at_leverage", t("plain.closeout", n=shown))
        else:
            push("shares_no_closeout", t("plain.shares_no_closeout"))
    # 6b. probabilitățile mici (misiunile 12 și 12.1): prezis și realizat în testul istoric, doar în domeniul lui;
    # numerele trimit la nota din raport (aceleași cifre)
    if tail:
        import tail_note

        if tail.in_domain:
            f = tail_note.frequencies()
            real = [tail_note.CALIBRATION[(x, 0.0)].observed for x in ("H60", "H120", "H250")]
            note = tail_note.note_sentences(tail.inside)[1]
            fact(f["pred"], tail_note.CALIBRATION[("all", 0.0)].predicted, note, "frequency")
            fact(f["lo"], min(real), note, "frequency")
            fact(f["hi"], max(real), note, "frequency")
        sentence = tail_note.plain_sentence(tail)
        if sentence:  # în afara domeniului, fără o valoare de numit: propoziția lipsește (misiunea 14, A13-06)
            push("small_probabilities", sentence)
    # 7. fără avertismente care blochează: numărul celor cu gravitatea cea mai mare (cele care blochează au 1b)
    if alerts and not blocking:
        for sev in SEVERITY_ORDER[1:]:
            n_sev = sum(1 for a in alerts.items if a.severity == sev)
            if n_sev:  # doar gravitatea cea mai mare (MISLEADS, apoi INFO)
                # avertismentele sunt numerotate A1, A2 … în ordinea gravității: al n-lea are referința „An”
                shown = fact(str(n_sev), n_sev, [a.ref for a in alerts.items if a.severity == sev][-1], "count")
                push(f"alerts_{sev}", t(f"plain.alerts_{sev}" + ("_one" if n_sev == 1 else ""), n=shown))
                break
    # 8. variante: fără stop (dacă motivul blocării nu o spune deja), modele în dezacord, poziție limitată de capital,
    # documente vechi
    if lv.stop is None and not (blocking and blocking[0].key == "no_stop"):
        push("no_stop", t("plain.no_stop"))
    by_model = [m.horizons[hz].prob_target_first for m in sim.models.values()
                if hz in m.horizons and m.horizons[hz].prob_target_first is not None]
    if len(by_model) > 1 and max(by_model) - min(by_model) >= DISAGREE_PP:
        lo = fact(str(_freq(min(by_model))), min(by_model), fmt_pct(min(by_model)), "frequency")
        hi = fact(str(_freq(max(by_model))), max(by_model), fmt_pct(max(by_model)), "frequency")
        push("models_disagree", t("plain.models_disagree", lo=lo, hi=hi))
    if alerts is not None and alerts.get("capital_limited") is not None:
        explicit = getattr(getattr(execution, "plan", None), "sizing_basis", None) == "explicit"  # misiunea 35 (C2)
        push("capital_limited", t("plain.capital_limited_explicit" if explicit else "plain.capital_limited"))
    data_date = getattr(cost_sources, "data_date", None) if cost_sources is not None else None
    if data_date is not None and ((today or clock.today()) - data_date).days > STALE_DAYS:
        when = fmt_date(data_date)
        shown = fact(when, 0.0, when, "date")
        push("stale_documents", t("plain.stale_documents", date=shown))
    kept = sorted(out, key=lambda x: PRIORITY[x[0]])  # stabil: aceeași prioritate → ordinea de mai sus
    while sum(1 for x in kept if x[0] not in UNCOUNTED) > MAX_SENTENCES - 1:  # de la prioritatea cea mai mare
        cut = next((i for i in range(len(kept) - 1, -1, -1) if kept[i][0] not in NEVER_CUT), None)
        if cut is None:
            break
        del kept[cut]
    ids = tuple(x[0] for x in kept) + ("not_advice",)
    sentences = tuple(x[1] for x in kept) + (t("plain.not_advice"),)
    return PlainSummary(sentences, tuple(f for x in kept for f in x[2]), ids)


__all__ = ["BLOCKED_REASONS", "CLOSEOUT_MENTION", "DISAGREE_PP", "FIRST_RUNS_SIMPLE", "Fact", "GLOSSARY_TERMS",
           "MAX_SENTENCES", "MAX_TOTAL", "MAX_WORDS", "NEVER_CUT", "PRIORITY", "PlainSummary", "UNCOUNTED", "VIEWS",
           "WORD_LIMITS",
           "EV_NOISE_SE", "blocked_reason", "build_summary", "ev_in_noise",
           "default_view", "glossary", "horizon_words", "word_count", "word_limit"]
