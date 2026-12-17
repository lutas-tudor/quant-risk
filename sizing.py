"""sizing.py — dimensionarea poziției din bugetul de risc (calcul aritmetic, nu recomandare).

Regula: pierderea la stop = ``risk_fraction`` din capital.
    unități = capital * risk_fraction / (intrare - stop), rotunjit în jos la multiplu de ``lot_size``
Opțional se limitează expunerea totală (``max_position_fraction`` din capital).
``lot_size`` = 1 pentru acțiuni întregi; fracționar (ex. 0.0001) pentru crypto/acțiuni fracționare.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from i18n import num, t


@dataclass(frozen=True)
class TradeLevels:
    """Nivelurile unui scenariu de tranzacție (toate opționale, în moneda instrumentului).

    Attributes:
        entry: Prețul de intrare (pentru dimensionare și raport risc/recompensă).
        target: Ținta de profit.
        stop: Nivelul de invalidare (stop).
    """

    entry: float | None = None
    target: float | None = None
    stop: float | None = None

    def __post_init__(self) -> None:
        for name in ("entry", "target", "stop"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(t("sizing.check.trebuie_sa_fie", name=name))
        if self.target is not None and self.stop is not None and self.stop >= self.target:
            raise ValueError(t("sizing.check.stop_trebuie_sa"))
        if self.entry is not None:
            if self.stop is not None and self.stop >= self.entry:
                raise ValueError(t("sizing.check.stop_trebuie_sa_2"))
            if self.target is not None and self.target <= self.entry:
                raise ValueError(t("sizing.check.tinta_trebuie_sa"))

    @property
    def reward_risk(self) -> float | None:
        """Raportul (țintă - intrare) / (intrare - stop); ``None`` dacă lipsesc niveluri."""
        if self.entry is None or self.target is None or self.stop is None:
            return None
        return (self.target - self.entry) / (self.entry - self.stop)


@dataclass(frozen=True)
class PositionSizing:
    """Rezultatul dimensionării.

    Attributes:
        shares: Cantitatea (multiplu de ``lot_size``, rotunjită în jos).
        notional: Valoarea poziției (acțiuni × intrare).
        position_fraction: Valoarea poziției ca fracție din capital.
        risk_amount: Pierderea efectivă dacă se atinge stopul.
        risk_fraction_actual: ``risk_amount`` ca fracție din capital.
        capped: ``True`` dacă numărul de acțiuni a fost redus de ``max_position_fraction``.
        lot_size: Pasul de cantitate folosit (1 = acțiuni întregi).
        warnings: Avertismente pentru utilizator (ex. bugetul nu acoperă nici un lot).
    """

    shares: float
    notional: float
    position_fraction: float
    risk_amount: float
    risk_fraction_actual: float
    capped: bool
    lot_size: float = 1.0
    warnings: tuple[str, ...] = ()
    #: Pasul cantității e presupus (nici profilul brokerului, nici linia de comandă nu l-au dat; misiunea 15, A13-32).
    step_assumed: bool = False
    #: Misiunea 31: ``False`` = cantitatea nu e în acțiuni (CFD pe indice / valută / marfă / cripto / futures): „unități”
    #: și la pasul 1 (ex. un pas de lot care face exact o unitate).
    share_units: bool = True

    @property
    def step_note(self) -> str:
        """„ (pas presupus 0,0001, neconfirmat de documentele brokerului)” sau gol."""
        if not self.step_assumed:
            return ""
        return t("sizing.step_assumed", step=num(self.lot_size, f".{_lot_decimals(self.lot_size)}f"))

    @property
    def quantity_text(self) -> str:
        """Cantitatea pentru afișare: ``"2 acțiuni"`` sau ``"0.0121 unități"`` (+ :attr:`step_note`). Un pas peste 1
        (misiunea 30: 1.000 de unități la EURUSD, 0,01 loturi × 100.000) nu e de acțiuni → „unități”."""
        if self.share_units and self.lot_size == 1 and float(self.shares).is_integer():
            return t("sizing.quantity_text.actiuni", shares=int(self.shares)) + self.step_note
        decimals = _lot_decimals(self.lot_size)
        if decimals == 0 and float(self.shares) == 1:
            return t("sizing.quantity_text.unitate") + self.step_note
        return t("sizing.quantity_text.unitati", shares=self.shares, lot_size=decimals) + self.step_note


def _lot_decimals(lot_size: float) -> int:
    """Numărul de zecimale ale pasului de lot (0.0001 → 4, 1 → 0)."""
    text = f"{lot_size:.10f}".rstrip("0").rstrip(".")  # calcul intern: formatul fix, nu cel al limbii
    return len(text.split(".")[1]) if "." in text else 0


def size_position(
    capital: float,
    levels: TradeLevels,
    risk_fraction: float = 0.01,
    max_position_fraction: float = 1.0,
    lot_size: float = 1.0,
    leverage: float = 1.0,
) -> PositionSizing:
    """Calculează câte acțiuni/unități respectă bugetul de risc.

    Args:
        capital: Capitalul disponibil (> 0).
        levels: Trebuie să conțină ``entry`` și ``stop``.
        risk_fraction: Fracția din capital riscată la stop (0 < f <= 1).
        max_position_fraction: Plafonul valorii poziției ca fracție din capital (0 < f <= 1).
        lot_size: Pasul minim de cantitate (> 0); 1 = acțiuni întregi.
        leverage: Levierul (>= 1). Plafonul valorii poziției = capital × max_position_fraction × leverage
            (la CFD marja permite expunere peste capital; la acțiuni/ETF leverage = 1, plafonul = capitalul).

    Raises:
        ValueError: parametri invalizi sau niveluri lipsă.
    """
    if not math.isfinite(capital) or capital <= 0:
        raise ValueError(t("sizing.size_position.capital_trebuie_sa"))
    if not 0 < risk_fraction <= 1:
        raise ValueError(t("sizing.size_position.risk_fraction_trebuie"))
    if not 0 < max_position_fraction <= 1:
        raise ValueError(t("sizing.size_position.max_position_fraction"))
    if not math.isfinite(lot_size) or lot_size <= 0:
        raise ValueError(t("sizing.size_position.lot_size_trebuie"))
    if not math.isfinite(leverage) or leverage < 1:
        raise ValueError(t("sizing.size_position.leverage_trebuie_sa"))
    if levels.entry is None or levels.stop is None:
        raise ValueError(t("sizing.size_position.dimensionarea_cere_pretu"))

    decimals = _lot_decimals(lot_size)

    def lots(amount: float) -> float:
        # +1e-9: 0.3 / 0.1 = 2.9999999999999996 nu trebuie să piardă un lot
        return round(math.floor(amount / lot_size + 1e-9) * lot_size, decimals)

    risk_budget = capital * risk_fraction
    risk_per_share = levels.entry - levels.stop
    by_risk = lots(risk_budget / risk_per_share)
    max_notional = capital * max_position_fraction * leverage
    by_cap = lots(max_notional / levels.entry)
    shares = max(0.0, min(by_risk, by_cap))
    notional = shares * levels.entry
    risk_amount = shares * risk_per_share
    warnings: tuple[str, ...] = ()
    if shares == 0 and by_risk > 0:
        warnings = (
            t("sizing.size_position.plafonul_de_expunere", max_notional=max_notional, lot_size=lot_size,
              p1=lot_size * levels.entry),
        )
    elif shares == 0:
        warnings = (
            t("sizing.size_position.bugetul_de_risc", risk_budget=risk_budget, lot_size=lot_size,
              p1=lot_size * risk_per_share),
        )
    return PositionSizing(
        shares=shares,
        notional=notional,
        position_fraction=notional / capital,
        risk_amount=risk_amount,
        risk_fraction_actual=risk_amount / capital,
        capped=by_cap < by_risk,
        lot_size=lot_size,
        warnings=warnings,
    )
