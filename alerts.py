"""alerts.py — avertismentele unei analize: o singură listă, fără repetiții, cu gravitate și ordonată după ea.

Avertismentele vin din multe locuri (prețul de start, capitalul, moneda, costurile brokerului, dimensionarea,
simularea, fereastra de risc). :func:`build_alerts` le adună O DATĂ, le clasează după :data:`RULES` și le numerotează
(A1, A2, …) în ordinea gravității:

* :data:`BLOCKS` — „blochează decizia”: cifrele nu descriu o tranzacție executabilă sau lipsește un dat esențial
  (doar închidere, fără stop, poziție 0 sau neexecutabilă, sub valoarea minimă, niciun model, date expirate);
* :data:`MISLEADS` — „înșală”: cifrele există, dar pot fi citite greșit (cont exemplu, spread minim în loc de cel
  real, curs valutar vechi sau lipsă, volatilitate recentă diferită, rate presupuse …);
* :data:`INFO` — „informativ” (și estimarea grosieră a vitezei „rapid”, implicită: misiunea 14, A13-15; conversia
  valutară cu un curs proaspăt: misiunea 22).

Ce lipsește din setări (capitalul, spread-ul real — :data:`MISSING_SETTINGS`) devine UN avertisment, cu părțile
numerotate (misiunea 14, A13-15: 4–6 avertismente „înșală” de rutină la fiecare analiză ascundeau pe cele importante);
:meth:`Alerts.get` / :meth:`Alerts.see` găsesc avertismentul comasat și după cheile părților.

Un text necunoscut regulilor e „informativ” (misiunea 29, I6: înainte „înșală” — eticheta gravă pusă automat pe
avertismente fără nicio acțiune posibilă producea oboseală; un avertisment care poate înșela primește o regulă
explicită în :data:`RULES`). Raportul și promptul afișează lista o singură dată, sus; secțiunile trimit la ea cu
:meth:`Alerts.see` („vezi avertismentul A3”).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from i18n import join, lazy_texts, shown_template, t, template

#: Gravitățile (identificatori, la fel în orice limbă); textul afișat: :func:`severity_label` / :func:`severity_title`.
BLOCKS = "blocks"
MISLEADS = "misleads"
INFO = "info"
SEVERITY_ORDER: tuple[str, ...] = (BLOCKS, MISLEADS, INFO)


def severity_label(severity: str) -> str:
    """„blochează decizia” / „înșală” / „informativ” în limba curentă (o valoare necunoscută rămâne cum e)."""
    return t(f"alerts.severity.{severity}") if severity in SEVERITY_ORDER else severity


def severity_title(severity: str) -> str:
    """Titlul grupului din raport („Blochează decizia” / „Pot înșela” / „Informativ”)."""
    return t(f"alerts.severity_title.{severity}") if severity in SEVERITY_ORDER else severity


#: Constantele de text (în limba curentă la fiecare citire): ``alerts.SEVERITY_TITLES[BLOCKS]``.
__getattr__ = lazy_texts(__name__, {"SEVERITY_TITLES": lambda: {s: severity_title(s) for s in SEVERITY_ORDER}})

#: (cheie, gravitate, potrivire, cheile din catalog) — prima regulă care se potrivește câștigă. Potrivirea:
#: ``starts`` = textul începe cu unul dintre prefixe, ``has`` = expresia regulată apare în text (fără majuscule).
#: Prefixele sunt în catalog (``alerts.match.*``), în fiecare limbă la fel ca începutul avertismentului din modulul
#: care îl scrie; ``tests/test_i18n_reports.py`` verifică pe rulările de referință că ambele limbi dau aceleași chei.
RULES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    # primul: textul comasat conține părțile lui, pe care regulile „has” de mai jos le-ar recunoaște (misiunea 14)
    ("missing_settings", MISLEADS, "starts", ("alerts.match.missing_settings",)),
    # datele (misiunea 15, A13-09 / A13-10): vârsta ultimei bare și conținutul seriei
    ("data_expired", BLOCKS, "starts", ("alerts.match.data_expired",)),
    ("data_stale", MISLEADS, "starts", ("alerts.match.data_stale",)),
    ("data_local", MISLEADS, "has",  # misiunea 38 (E5): CSV-ul nu s-a putut citi sau are conținut stricat / gol
     ("alerts.match.data_local", "alerts.match.data_local_broken")),
    ("data_source", MISLEADS, "has", ("alerts.match.data_source",)),  # misiunea 39 (E4): seria reconstruită din altă sursă
    ("data_unread", MISLEADS, "has", ("alerts.match.data_unread",)),  # misiunea 41 (N1): CSV-ul dat, necitit
    ("data_csv_gone", MISLEADS, "has", ("alerts.match.data_csv_gone",)),  # misiunea 40 (E4, F5): CSV-ul plecat, fără rețea
    ("data_jump", MISLEADS, "starts", ("alerts.match.data_jump",)),
    # misiunea 36 (D2): un split 2:1 / 3:1 rămas neajustat în cache (sub saltul ×3, cu volumul mutat)
    ("data_split", MISLEADS, "starts", ("alerts.match.data_split",)),
    ("data_gap", MISLEADS, "starts", ("alerts.match.data_gap",)),
    ("data_weekend", MISLEADS, "starts", ("alerts.match.data_weekend",)),
    ("data_dropped", MISLEADS, "starts", ("alerts.match.data_dropped",)),
    # misiunea 35 (K22): prețurile din --csv-dir fără serie de dividende; sursa online nu e întrebată
    ("dividends_csv", INFO, "starts", ("alerts.match.dividends_csv",)),
    ("dividends_stale", INFO, "starts", ("alerts.match.dividends_stale",)),  # misiunea 38 (E4)
    ("dividends_contradicted", INFO, "starts", ("alerts.match.dividends_contradicted",)),  # misiunea 39 (E5)
    ("close_only", BLOCKS, "starts", ("alerts.match.close_only",)),
    ("closeout_at_entry", BLOCKS, "starts", ("alerts.match.closeout_at_entry",)),  # misiunea 40 (E2)
    ("not_executable", BLOCKS, "has", ("alerts.match.not_executable",)),
    ("no_stop", BLOCKS, "starts", ("alerts.match.no_stop",)),
    # misiunea 36 (E8): înaintea regulii generale (același început de text): cauza e expunerea dată
    ("zero_position_explicit", BLOCKS, "starts", ("alerts.match.zero_position_explicit",)),
    ("zero_position", BLOCKS, "starts", ("alerts.match.zero_position", "alerts.match.risk_budget")),
    ("min_trade_value", BLOCKS, "has", ("alerts.match.min_trade_value",)),
    ("min_order", BLOCKS, "starts", ("alerts.match.min_order",)),  # misiunea 30: sub ordinul minim în loturi
    ("no_model", BLOCKS, "starts", ("alerts.match.no_model",)),
    ("allocation", BLOCKS, "starts", ("alerts.match.allocation",)),
    ("capital_example", MISLEADS, "starts", ("alerts.match.capital_example",)),
    ("capital_limited", MISLEADS, "starts", ("alerts.match.capital_limited",)),
    ("capital_large", MISLEADS, "starts", ("alerts.match.capital_large",)),  # misiunea 41 (F6): zerouri în plus?
    ("start_market", MISLEADS, "starts", ("alerts.match.start_market",)),
    ("start_limit", MISLEADS, "starts", ("alerts.match.start_limit",)),
    ("rough", INFO, "starts", ("alerts.match.rough",)),  # misiunea 14: implicitul „rapid”, nu o capcană de citire
    ("vol", MISLEADS, "starts", ("alerts.match.vol",)),
    ("spread_floor", MISLEADS, "has", ("alerts.match.spread_floor",)),
    ("spread_unknown", MISLEADS, "has", ("alerts.match.spread_unknown",)),
    # misiunea 31: costul CFD subestimat (swap 0) și un document expirat al brokerului înșală; restul rămân informative
    # misiunea 36 (E3, K1): și CFD-ul fără profil cu finanțarea 0 (aceeași cheie: un singur avertisment)
    ("swap_unknown", MISLEADS, "has", ("alerts.match.swap_unknown", "alerts.match.no_financing")),
    ("document_expired", MISLEADS, "has", ("alerts.match.document_expired",)),
    # misiunea 22 (E2): conversia cu un curs proaspăt (sau introdus manual) e informativă; cu un curs vechi sau fără
    # curs (monedă necunoscută) rămâne „înșală” — aceeași cheie, deci trimiterile „vezi avertismentul A…” rămân
    # misiunea 37 (E6): o monedă pe care programul nu o convertește — sumele în EUR și numărul de unități sunt greșite
    ("currency_unconverted", BLOCKS, "starts", ("alerts.match.currency_unconverted",)),
    ("currency", INFO, "starts", ("alerts.match.currency_fresh",)),
    ("currency", MISLEADS, "starts", ("alerts.match.currency",)),
    ("fx_stale", MISLEADS, "starts", ("alerts.match.fx_stale",)),
    ("fx_manual", MISLEADS, "starts", ("alerts.match.fx_manual",)),  # misiunea 22 (E4): departe de ultimul curs
    # misiunea 35 (D1): rândul brokerului spune altă monedă decât sufixul (ETF londonez în USD): se folosește rândul
    # misiunea 36 (E9): și conflictele în care intră valoarea manuală sau metadatele sursei (aceeași cheie)
    ("currency_mismatch", MISLEADS, "has", ("alerts.match.currency_mismatch", "alerts.match.currency_data")),
    ("pence", MISLEADS, "has", ("alerts.match.pence",)),
    ("margin_use", MISLEADS, "starts", ("alerts.match.margin_use",)),
    # misiunea 21: levierul folosit față de tabelul de marje al brokerului (peste = înșală, sub = prudent)
    ("leverage_above_table", MISLEADS, "has", ("alerts.match.leverage_above_table",)),
    ("leverage_below_table", INFO, "has", ("alerts.match.leverage_below_table",)),
    ("dividend_asymmetry", MISLEADS, "starts", ("alerts.match.dividend_asymmetry",)),
    ("assumed_rate", MISLEADS, "has", ("alerts.match.assumed_rate",)),
    ("cfd_gap", INFO, "starts", ("alerts.match.cfd_gap",)),
    # misiunea 30: seria Yahoo legată de alt contract decât CFD-ul brokerului (indicele cash față de futures …)
    ("basis", INFO, "has", ("alerts.match.basis",)),
    # misiunea 30 (B6): avertizarea confirmată = pragul de restricție la deschidere din profil, nu Margin Call
    ("margin_level_naming", INFO, "has", ("alerts.match.warning_is_open_restriction",)),
    ("shares_not_payable", INFO, "starts", ("alerts.match.shares_not_payable",)),
    ("grid_selection", MISLEADS, "starts", ("alerts.match.grid_selection",)),
    ("bootstrap_bias", MISLEADS, "starts", ("alerts.match.bootstrap_bias",)),
    ("stop_vs_dividend", MISLEADS, "starts", ("alerts.match.stop_vs_dividend",)),
    ("etf_ter", INFO, "starts", ("alerts.match.etf_ter",)),
    ("model_skipped", INFO, "has", ("alerts.match.model_skipped",)),
    ("risk_window", INFO, "starts", ("alerts.match.risk_window",)),
    ("sizing_info", INFO, "starts", ("alerts.match.effective_risk", "alerts.match.rounded_quantity")),
    # misiunea 35 (C2): expunerea dată explicit riscă la stop peste bugetul de risc
    ("explicit_over_budget", MISLEADS, "starts", ("alerts.match.explicit_over_budget",)),
)


#: Misiunea 30 (B3): avertismentele lăsate „informativ” INTENȚIONAT (fără regulă în :data:`RULES`), cu motivul.
#: ``tests/test_m30_alert_rules.py`` caută în cod fiecare text pus într-o listă de avertismente: unul fără regulă și
#: fără loc aici face testul să pice — gravitatea unui avertisment nou se decide explicit, nu din neatenție.
#: Misiunea 31 (decizia autorului): swap-ul necunoscut cu 0 folosit și documentul expirat au acum reguli („înșală”,
#: ``swap_unknown`` / ``document_expired``); restul rămân informative.
INTENTIONAL_INFO: dict[str, str] = {
    "app.spread_inputs.spread_ul_actiunii": "a label passed to services.apply_quote; the warning is quotes.*",
    "broker.instrument_for_args.tipul_instrumentului_nu": "the default kind is named in the header and the costs",
    "instrument.instrument_from_args.tipul_instrumentului_nu": "the default kind is named in the header and the costs",
    "broker.resolve_instrument.datele_de_cost": "cost data older than the threshold; the date is in the header",
    "broker.resolve_instrument.nu_are_data": "a document without a date; the provenance table shows it",
    "broker.resolve_instrument.valorile_confirmate_in": "old account confirmations; the date is in the header",
    "broker.resolve_instrument.finantarea_long_setata": "a manual financing rate far from the table (both shown)",
    "broker.resolve_instrument.moneda_lui_nu": "the conversion fee applied conservatively; the currency alert misleads",
    "broker.resolve_instrument.moneda_neconvertita": "the conversion fee applied conservatively; the currency alert blocks",
    "broker.resolve_instrument.nu_e_in": "the instrument is missing from the specification file (to decide)",
    "broker.resolve_instrument.profilul_nu_are": "the profile has no per-instrument table for the kind",
    "fx.fx_risk_note": "a part of the conversion notice (rule 'currency')",
    "history_replay.replay.datele_nu_au": "the replay without High/Low equals the close-only replay (said there)",
    "history_replay.replay.preturi_lipsa_sau": "missing prices ignored in the replay only",
    "pipeline.withholding_notice.retinerea_pe_dividend": "the dividend withholding status (assumed / unconfirmed)",
    "services.cost_notice.costurile_pentru_nu": "the app notice that costs are not configured (net = gross)",
    "services.cost_notice.profilul_nu_are": "the app notice that the profile has no rules for the kind",
    "simulation.run.istoric_mai_scurt": "a shorter calibration history; the window is in the header",
    "simulation.run.pretul_curent_este": "a level already crossed at the start (the probabilities say it)",
    "simulation.run.pretul_de_intrare": "an entry far from the start price (the basis section explains S0)",
}

#: Avertismentele „ce lipsește din setări”, comasate într-unul singur când sunt cel puțin două (misiunea 14, A13-15).
MISSING_SETTINGS: tuple[str, ...] = ("capital_example", "spread_floor", "spread_unknown")


def _matches(kind: str, keys: tuple[str, ...], text: str) -> bool:
    # misiunea 17 (A13-43): șabloanele cu etichetele brokerului active, ca textul afișat („real shares” → eticheta)
    if kind == "starts":
        return text.startswith(tuple(shown_template(k) for k in keys))
    return any(_search(k, text) for k in keys)


def _search(key: str, text: str) -> bool:
    try:
        return re.search(shown_template(key), text, re.I) is not None
    except re.error:  # o etichetă de broker cu caractere speciale: șablonul fără ea
        return re.search(template(key), text, re.I) is not None


def classify(text: str) -> tuple[str, str]:
    """``(cheie, gravitate)``; textele necunoscute regulilor → ``("altele", INFO)`` (misiunea 29, I6)."""
    for key, severity, kind, keys in RULES:
        if _matches(kind, keys, text):
            return key, severity
    return "altele", INFO


@dataclass(frozen=True)
class Alert:
    key: str
    severity: str
    text: str
    ref: str  # „A1”, „A2”, …
    merged: tuple[str, ...] = ()  # cheile părților unui avertisment comasat (:data:`MISSING_SETTINGS`)

    @property
    def label(self) -> str:
        """Gravitatea în limba curentă."""
        return severity_label(self.severity)


@dataclass(frozen=True)
class Alerts:
    items: tuple[Alert, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.items)

    @property
    def texts(self) -> tuple[str, ...]:
        return tuple(a.text for a in self.items)

    def get(self, key: str) -> Alert | None:
        return next((a for a in self.items if a.key == key or key in a.merged), None)

    def ref(self, key: str) -> str | None:
        a = self.get(key)
        return a.ref if a is not None else None

    def see(self, key: str) -> str:
        """„vezi avertismentul A3” (gol dacă avertismentul nu există)."""
        r = self.ref(key)
        return t("alerts.see", ref=r) if r else ""

    def by_severity(self) -> list[tuple[str, list[Alert]]]:
        return [(s, [a for a in self.items if a.severity == s]) for s in SEVERITY_ORDER
                if any(a.severity == s for a in self.items)]

    def lines(self) -> list[str]:
        """„[gravitate] A1. text” — formatul din prompt și din consolă."""
        return [t("alerts.line", severity=severity_label(a.severity), ref=a.ref, text=a.text) for a in self.items]


def build_alerts(texts: Iterable[str | None]) -> Alerts:
    """Lista finală: fără goluri și repetiții (același text o singură dată), ordonată stabil după gravitate."""
    seen: set[str] = set()
    raw: list[tuple[str, str, str]] = []
    for text in texts:
        if not text or not text.strip():
            continue
        text = text if text == text.strip() else text.strip()  # un text deja curat rămâne i18n.Text (relang)
        if text in seen:
            continue
        seen.add(text)
        key, severity = classify(text)
        raw.append((key, severity, text))
    merged: dict[str, tuple[str, ...]] = {}
    missing = [x for x in raw if x[0] in MISSING_SETTINGS]
    if len(missing) > 1:  # ce lipsește din setări: un singur avertisment, în locul primei părți
        items = join(" ", [t("alerts.missing_item", n=i, text=x[2]) for i, x in enumerate(missing, start=1)])
        at = raw.index(missing[0])
        raw = [x for x in raw if x not in missing]
        raw.insert(at, ("missing_settings", MISLEADS, t("alerts.missing_settings", items=items)))
        merged["missing_settings"] = tuple(x[0] for x in missing)
    raw.sort(key=lambda x: SEVERITY_ORDER.index(x[1]))  # sort stabil: ordinea din fiecare grup se păstrează
    return Alerts(tuple(Alert(k, s, text, f"A{i}", merged.get(k, ())) for i, (k, s, text) in enumerate(raw, start=1)))
