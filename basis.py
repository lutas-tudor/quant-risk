"""basis.py — prețul de start al analizei și baza fiecărei mărimi (raport, prompt, consolă, aplicație).

Un singur preț de start **P0** pentru tot: simularea (S0), dimensionarea după risc, R, pragul de echilibru, valoarea
așteptată, nivelurile de marjă și antetul. Modul de intrare:

* ``market`` — intrare acum: P0 = prețul mediu al cotației bid/ask date (altfel ultima închidere); execuția plătește
  jumătatea de spread la intrare, deci o cumpărare la piață ajunge la ask;
* ``limit`` — ordin limită de cumpărare la intrarea dată: P0 = intrarea; rezultatele sunt CONDIȚIONATE de umplere
  (probabilitatea și momentul umplerii nu sunt modelate). Un ordin limită peste prețul pieței se execută imediat, deci
  e refuzat (folosește ``market``).

Fără mod explicit: intrarea lipsă sau la cel mult :data:`ENTRY_TOLERANCE` (1%) de prețul pieței → ``market``; altfel
eroare care cere modul (fără amestecuri: înainte, dimensionarea pornea de la intrare, iar simularea, R și EV de la
ultima închidere).

Baza mărimilor (:func:`basis_lines`, :func:`outcome_table`): P(țintă înainte de stop) = probabilitatea de preț pe
traiectorii pornite din P0, fără costuri; pragul de echilibru p_BE = L̄ / (W̄ + L̄), cu W̄ / L̄ = P&L-ul net mediu al
ieșirilor la țintă / stop din simulare (cu ACELEAȘI costuri ca EV: spread, swap acumulat până la ieșire, comisioane,
taxe, conversie); EV net = Σ P(rezultat) · P&L mediu(rezultat) peste țintă, stop, orizont și închidere forțată.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

import display_currency as dcur
from i18n import lazy_texts, num, surface, t
from instrument import fmt_ev
from quotes import Quote

#: Abaterea relativă a intrării față de prețul pieței peste care modul de intrare trebuie ales explicit.
ENTRY_TOLERANCE = 0.01
ENTRY_MODES: tuple[str, ...] = ("market", "limit")


def mode_label(mode: str) -> str:
    """„intrare la piață” / „ordin limită” în limba curentă."""
    return t(f"basis.mode.{mode}") if mode in ENTRY_MODES else mode


def outcome_head_base() -> list[str]:
    """Primele coloane ale tabelului rezultatelor."""
    return [t("basis.head.horizon"), t("basis.head.p_target"), t("basis.head.p_stop"), t("basis.head.p_horizon")]


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {"MODE_LABELS": lambda: {m: mode_label(m) for m in ENTRY_MODES},
                                    "OUTCOME_HEAD_BASE": outcome_head_base})


@dataclass(frozen=True)
class StartPrice:
    """Prețul de start P0 (în moneda utilizatorului) și de unde vine."""

    price: float
    mode: str
    market: float  # prețul pieței: prețul mediu al cotației sau ultima închidere
    source: str  # „prețul mediu al cotației bid/ask …” / „ultima închidere”
    entry: float | None = None  # intrarea dată de utilizator
    quote: Quote | None = None

    @property
    def gap(self) -> float | None:
        """Abaterea intrării date față de prețul pieței (``None`` fără intrare)."""
        return None if self.entry is None else self.entry / self.market - 1

    def notice(self, unit: str = "") -> str | None:
        """Avertismentul de sus: intrarea dată nefolosită (piață) sau rezultate condiționate de umplere (limită)."""
        u = " " + unit if unit else ""  # păstrează rețeta textului (misiunea 38, E3)
        if self.mode == "limit":
            return (t("basis.notice.ordin_limita_rezultatele_sunt_conditiona", price=self.price, u=u,
                      market=self.market, source=self.source, p1=self.gap * 100))
        if self.entry is not None and abs(self.entry / self.price - 1) > 1e-9:
            return (t("basis.notice.intrare_la_piata_intrarea_data", entry=self.entry, u=u, price=self.price,
                      source=self.source)
                    + (t("basis.notice.cu_cumpararea_la_ask", ask=self.quote.ask) if self.quote is not None else "") + ".")
        return None

    def basis_line(self, unit: str = "") -> str:
        u = " " + unit if unit else ""
        if self.mode == "limit":
            return (t("basis.basis_line.pretul_de_start_s0_al", price=self.price, u=u, market=self.market,
                      source=self.source))
        fill = (t("basis.basis_line.cumpararea_plateste_jumatatea_de_spread", ask=self.quote.ask) if self.quote is not None
                else t("basis.basis_line.cumpararea_plateste_jumatatea_de_spread_2"))
        return t("basis.basis_line.pretul_de_start_s0_al_2", price=self.price, u=u, source=self.source, fill=fill)


class EntryChoiceError(ValueError):
    """Misiunea 29: intrarea nu se poate folosi fără o alegere a utilizatorului (departe de piață fără mod, ordin
    limită fără intrare sau peste piață). Mesajul e deja în limbaj simplu, pentru locul curent (``i18n.surface``):
    opțiunile ``--entry-mode`` doar în linia de comandă, „Mod de intrare” în aplicație."""


class LevelOrderError(ValueError):
    """Misiunea 29: stopul nu e sub prețul de intrare sau ținta nu e peste el (poziții doar long); mesaj simplu."""


def _surface_text(key: str, **params: object) -> str:
    """Textul ``<cheie>`` în linia de comandă, ``<cheie>_app`` în aplicație (fără opțiuni de linie de comandă)."""
    return t(f"{key}_app" if surface() == "app" else key, **params)


def resolve_start(entry: float | None, last: float, quote: Quote | None = None, mode: str | None = None) -> StartPrice:
    """Prețul de start din intrarea dată, ultima închidere (moneda utilizatorului), cotație și modul ales. Regula de
    refuz (intrare la peste :data:`ENTRY_TOLERANCE` de piață fără mod ales) rămâne; misiunea 29 a schimbat doar
    mesajele (:class:`EntryChoiceError`, câte unul pentru linia de comandă și pentru aplicație).

    Raises:
        ValueError: mod necunoscut; :class:`EntryChoiceError`: intrare departe de piață fără mod, ordin limită fără
            intrare sau peste piață.
    """
    if mode is not None and mode not in ENTRY_MODES:
        raise ValueError(t("basis.resolve_start.modul_de_intrare_trebuie_sa", entry_modes=', '.join(ENTRY_MODES),
                           mode=mode))
    market = quote.mid if quote is not None else last
    source = (t("basis.resolve_start.pretul_mediu_al_cotatiei_bid", bid=quote.bid, ask=quote.ask) if quote is not None
              else t("basis.resolve_start.ultima_inchidere"))
    if entry is not None and not (math.isfinite(entry) and entry > 0):
        raise ValueError(t("basis.resolve_start.intrarea_trebuie_sa_fie_un", entry=entry))
    if mode is None:
        if entry is None or abs(entry / market - 1) <= ENTRY_TOLERANCE + 1e-12:
            mode = "market"
        else:
            raise EntryChoiceError(
                _surface_text("basis.resolve_start.intrarea_difera_cu_de_pretul", entry=entry,
                              p1=(entry / market - 1) * 100, market=market, source=source))
    if mode == "limit":
        if entry is None:
            raise EntryChoiceError(_surface_text("basis.resolve_start.ordinul_limita_are_nevoie_de"))
        if entry > market * (1 + 1e-9):
            raise EntryChoiceError(_surface_text("basis.resolve_start.un_ordin_limita_de_cumparare", entry=entry,
                                                 market=market))
        return StartPrice(entry, "limit", market, source, entry, quote)
    return StartPrice(market, "market", market, source, entry, quote)


# --------------------------------------------------------------------------- #
# Baza mărimilor și tabelul rezultatelor
# --------------------------------------------------------------------------- #
def basis_lines(start: StartPrice | None, unit: str, levels_mode_text: str, has_levels: bool, has_execution: bool,
                r_text: str | None = None) -> list[str]:
    """Ce înseamnă fiecare cifră și de unde pornește (raport și prompt)."""
    out = [start.basis_line(unit)] if start is not None else []
    if has_levels:
        out.append(t("basis.basis_lines.p_tinta_inainte_de_stop", levels_mode_text=levels_mode_text))
    if has_execution:
        if has_levels:
            out.append(t("basis.basis_lines.pragul_de_echilibru_dupa_costuri"))
        out.append(t("basis.basis_lines.ev_net_p_rezultat_p"))
    if r_text:
        out.append(r_text)
    return out


def _p(x: float | None, n: int = 0) -> str:
    if x is None:
        return "—"
    se = math.sqrt(max(x * (1 - x), 0.0) / n) if n else None
    return num(x * 100, ".1f") + "%" + (f" ± {num(se * 100, '.1f')}" if se is not None else "")


def _eur(x: float | None) -> str:
    return "—" if x is None else num(dcur.money(x), "+,.2f")  # în moneda de afișare (misiunea 27)


def _cost(x: float | None) -> str:
    """Un cost mediu din tabel, cu semnul minus (``−x``); un cost zero (afișat) e „0,00”, nu „-0,00” (misiunea 30, B4:
    la acțiunile reale swap-ul e 0, iar ``−0.0`` se scria „-0,00”)."""
    value = dcur.money(-(x or 0.0))
    if abs(dcur.shown(float(value))) < 0.005:
        return num(0.0, ",.2f")
    return num(value, "+,.2f")


def _ev(ev: float | None, se: float | None) -> str:
    """EV ± eroarea Monte Carlo, fără cenți când eroarea e de cel puțin 1 EUR (``instrument.fmt_ev``)."""
    return "—" if ev is None else fmt_ev(dcur.money(ev), dcur.money(se))


def outcome_table(stats_by_model: Mapping[str, Mapping[str, object]], horizons: Sequence[str], is_cfd: bool,
                  se_by_h: Mapping[str, float] | None = None, n_paths: int = 0) -> tuple[list[str], list[list[str]]]:
    """Pe orizont (mediana modelelor): probabilitățile rezultatelor, P&L-ul mediu al fiecăruia, liniile de cost și EV.

    ``stats_by_model`` = ``ExecutionReport.stats``; ``se_by_h`` = eroarea Monte Carlo a EV (cea mai mare pe modele).
    """
    import numpy as np

    def med(h: str, attr: str) -> float | None:
        vals = [getattr(by_h[h], attr) for by_h in stats_by_model.values() if h in by_h]
        vals = [v for v in vals if v is not None]
        return float(np.median(vals)) if vals else None

    k = "basis.outcome_table."
    head = outcome_head_base() + ([t(k + "p_inchidere_fortata")] if is_cfd else []) + [
        t(k + "p_l_mediu_la_tinta", cur=dcur.CUR), t(k + "p_l_mediu_la_stop", cur=dcur.CUR),
        t(k + "p_l_mediu_la_orizont", cur=dcur.CUR)] + (
        [t(k + "p_l_mediu_la_inchidere", cur=dcur.CUR)] if is_cfd else []) + [
        t(k + "brut_mediu_fara_costuri", cur=dcur.CUR), t(k + "spread_mediu", cur=dcur.CUR),
        t(k + "swap_finantare_medie", cur=dcur.CUR), t(k + "alte_costuri_medii", cur=dcur.CUR),
        t(k + "ev_net_eur", cur=dcur.CUR)]
    rows = []
    for h in horizons:
        row = [h, _p(med(h, "prob_exit_target"), n_paths), _p(med(h, "prob_exit_stop"), n_paths),
               _p(med(h, "prob_exit_horizon"), n_paths)]
        if is_cfd:
            row.append(_p(med(h, "prob_closeout"), n_paths))
        row += [_eur(med(h, "mean_pnl_target")), _eur(med(h, "mean_pnl_stop")), _eur(med(h, "mean_pnl_horizon"))]
        if is_cfd:
            row.append(_eur(med(h, "mean_pnl_closeout")))
        fin = med(h, "mean_financing")
        se = (se_by_h or {}).get(h)
        ev = med(h, "ev_eur")
        row += [_eur(med(h, "mean_gross")), _cost(med(h, "mean_cost_spread")), _cost(fin),
                _cost(med(h, "mean_cost_other")), _ev(ev, se)]
        rows.append(row)
    return head, rows


def basis_parts(start: StartPrice | None, sim, execution) -> tuple[list[str], tuple[list[str], list[list[str]]] | None]:  # type: ignore[no-untyped-def]
    """Liniile „Baza calculului” și tabelul rezultatelor pentru o analiză (raport și prompt folosesc aceleași)."""
    import levels_text
    from expectancy import reward_risk

    lv = sim.levels
    has_levels = lv.target is not None and lv.stop is not None
    unit = execution.plan.price_label if execution is not None else ""
    rr = reward_risk(lv.target, lv.stop, sim.spot, None)
    r_text = None
    if rr is not None:
        r_text = (t("basis.basis_parts.r_recompensa_risc_tinta_s0", from_spot=rr.from_spot)
                  + (t("basis.basis_parts.ev_in_unitati_r_1")
                     if execution is not None else "."))
    lines = basis_lines(start, unit, levels_text.short(sim.config.levels_mode), has_levels, execution is not None, r_text)
    if has_levels and execution is not None:
        mode = sim.config.levels_mode
        lines.append(t("basis.basis_parts.pretul_iesirii_la_stop", mode=levels_text.stop_exit_short(mode, sim),
                       stop_in_the_dip=levels_text.STOP_IN_THE_DIP))
    if execution is not None:
        plan = execution.plan
        lines.append(t("basis.basis_parts.dividendele_pretul_ajustat_le_crediteaza") + (
            t("basis.basis_parts.retinerea_brokerului_se_scade_la") if plan.dividend_events else
            t("basis.basis_parts.retinerea_brokerului_pe_an_din", p1=plan.dividend_tax_rate * 100) if plan.dividend_tax_rate else
            t("basis.basis_parts.nicio_retinere_nu_e_scazuta")))
    if execution is None:
        return lines, None
    se = {}
    for h in sim.horizon_labels:
        vals = [by_h[h].ev_se for by_h in execution.stats.values() if h in by_h and by_h[h].ev_se is not None]
        if vals:
            se[h] = max(vals)
    lines.append(t("basis.basis_parts.ev_net_eroarea_monte_carlo"))
    return lines, outcome_table(execution.stats, sim.horizon_labels, execution.instrument.is_cfd, se,
                                sim.config.n_paths)


__all__ = ["ENTRY_MODES", "ENTRY_TOLERANCE", "StartPrice", "basis_lines", "basis_parts", "mode_label",
           "outcome_head_base", "outcome_table", "resolve_start"]
