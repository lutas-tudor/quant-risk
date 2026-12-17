"""cost_checks.py — costurile analizei comparate cu datele brokerului, pe ACELEAȘI traiectorii simulate.

Spread sub minimul brokerului: aceeași poziție (aceleași unități), executată pe aceleași traiectorii cu spread-ul ridicat
la minim (``broker.with_spread_floor``), fără o nouă simulare. Se raportează break-even-ul după costuri, costul la
intrare și valoarea așteptată netă la orizontul de referință (EUR și R) cu cele două spread-uri, plus diferența.
R e mereu R-ul analizei (pierderea planificată la stop cu costurile folosite), ca diferențele să fie comparabile.
"""

from __future__ import annotations

from dataclasses import dataclass

from broker import ResolvedInstrument, effective_spreads, pct_text, spread_text
from instrument import ExecutionReport, fmt_pct, fmt_signed
import display_currency as dcur
import i18n
from i18n import t


@dataclass(frozen=True)
class SpreadFloorCheck:
    """Analiza curentă vs aceeași analiză cu spread-ul la minimul brokerului (aceleași traiectorii)."""

    floor: float
    current: str  # spread-ul folosit, ca text („0.1%” sau „intrare …, ieșire …”)
    horizon: str
    break_even_now: float
    break_even_floor: float
    break_even_h_now: float | None  # CFD: cu finanțarea până la orizont
    break_even_h_floor: float | None
    entry_cost_now: float
    entry_cost_floor: float
    ev_eur_now: float | None
    ev_eur_floor: float | None
    r_unit: float | None  # R-ul analizei, EUR

    @property
    def diff_eur(self) -> float | None:
        if self.ev_eur_now is None or self.ev_eur_floor is None:
            return None
        return self.ev_eur_floor - self.ev_eur_now

    def in_r(self, eur: float | None) -> float | None:
        return None if eur is None or not self.r_unit else eur / self.r_unit


def spread_floor_check(res: ResolvedInstrument, main: ExecutionReport, floor_rep: ExecutionReport,
                       horizon: str) -> SpreadFloorCheck | None:
    """Comparația, dacă spread-ul efectiv e sub minim și există ambele execuții."""
    if res.spread_floor is None or not res.spread_below_floor:
        return None
    return SpreadFloorCheck(
        floor=res.spread_floor, current=spread_text(effective_spreads(main.instrument)), horizon=horizon,
        break_even_now=main.break_even_pct, break_even_floor=floor_rep.break_even_pct,
        break_even_h_now=main.break_even_by_horizon.get(horizon),
        break_even_h_floor=floor_rep.break_even_by_horizon.get(horizon),
        entry_cost_now=main.plan.entry_cost, entry_cost_floor=floor_rep.plan.entry_cost,
        ev_eur_now=main.median_over_models(horizon, "ev_eur"), ev_eur_floor=floor_rep.median_over_models(horizon, "ev_eur"),
        r_unit=main.planned_loss_at_stop,
    )


def _r(x: float | None) -> str:
    return "—" if x is None else f"{fmt_signed(x)} R"  # fără „-0,00” în ambele limbi (A13-45)


def _eur(x: float | None) -> str:
    """Sumă cu semn și moneda de afișare (misiunea 27), refăcută în alt context din rețetă."""
    return "—" if x is None else i18n.concat(fmt_signed(dcur.money(x)), " ", dcur.CUR)


def spread_floor_lines(check: SpreadFloorCheck | None) -> list[str]:
    """Linia de sensibilitate „cu spread-ul la minimul brokerului” (raport, prompt, consolă, aplicație)."""
    if check is None:
        return []
    be_h = ""
    if check.break_even_h_now is not None and check.break_even_h_floor is not None:
        be_h = (t("cost_checks.spread_floor_lines.cu_finantarea_pana", horizon=check.horizon,
                  break_even_h_floor=fmt_pct(check.break_even_h_floor, 2, True),
                  break_even_h_now=fmt_pct(check.break_even_h_now, 2, True)))
    return [
        t("cost_checks.spread_floor_lines.cu_spread_ul", floor=pct_text(check.floor), current=check.current,
          break_even_floor=fmt_pct(check.break_even_floor, 2, True),
          break_even_now=fmt_pct(check.break_even_now, 2, True), be_h=be_h,
          entry_cost_floor=dcur.money(check.entry_cost_floor), entry_cost_now=dcur.money(check.entry_cost_now),
          cur=dcur.CUR, horizon=check.horizon, ev_eur_floor=_eur(check.ev_eur_floor),
          r=_r(check.in_r(check.ev_eur_floor)), ev_eur_now=_eur(check.ev_eur_now),
          r2=_r(check.in_r(check.ev_eur_now)), diff_eur=_eur(check.diff_eur), r3=_r(check.in_r(check.diff_eur))),
    ]


def below_floor_warning(res: ResolvedInstrument | None) -> str | None:
    """Avertismentul „spread sub minimul brokerului” din rezolvare (pentru secțiunea de costuri)."""
    if res is None or not res.spread_below_floor:
        return None
    marker = t("broker.below_floor_marker")
    return next((w for w in res.warnings if marker in w), None)


__all__ = ["SpreadFloorCheck", "below_floor_warning", "spread_floor_check", "spread_floor_lines"]
