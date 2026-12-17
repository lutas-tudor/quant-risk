"""instrument.py — costurile și mecanica poziției pentru CFD, acțiuni reale și ETF-uri (long, EUR, o poziție).

Simularea (``simulation.py``) produce traiectorii de preț; aici le „executăm” ca pe o poziție reală:

* intrare la ultima închidere plus jumătate de spread, ieșire minus jumătate de spread (``spread_pct`` = spread-ul
  bid–ask complet ca fracție din preț), comision la intrare și la ieșire;
* pe închideri: ieșire la PRIMA închidere dincolo de țintă/stop (gap-ul peste stop se plătește integral), altfel la
  orizont; intraday (``touch``): ieșire exact la nivelul atins în pas (sau la prețul dat: Open la gap, în istoric și la
  bootstrap-ul cu excursii eșantionate);
* doar CFD: finanțare zilnică pe calendar (``financing_annual_rate / 365`` × zile calendaristice pe bară × valoarea
  poziției, deci și weekendurile) și închidere forțată când equity ≤ ``margin_closeout_level`` × marja curentă;
* acțiuni/ETF: fără levier, fără finanțare, fără închidere forțată; pierderea maximă = suma investită.

Opțional (de regulă din profilul brokerului, ``broker.py``; toate nesetate = comportamentul de mai sus, identic):
spread diferit la intrare / ieșire / ieșire în stres (stop, închidere forțată), finanțare ca rată ZILNICĂ pe zilele
taxate ale convenției (calendar sau zile lucrătoare), comision cu plafon lunar de rulaj (doar partea peste plafon
plătește tariful de peste plafon), taxă de conversie valutară (pe rezultatul tranzacției sau pe valoarea fiecărei
tranzacții), taxe locale (procent / fix / trepte pe valoare, la cumpărare și/sau vânzare), pas de cantitate și valoare
minimă a tranzacției.

O singură funcție, :func:`execute_paths`, face execuția pentru toate tipurile; diferențele vin numai din
:class:`InstrumentConfig`. Costurile vin de la utilizator (CLI, ``instrument.toml``) sau din profilul unui broker
(``broker.py``, fișiere în ``brokers/``); valorile din ``instrument.example.toml`` sunt EXEMPLE, nu tarife reale.
"""

from __future__ import annotations

import argparse
import math
import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from sizing import TradeLevels, size_position
from currency import rate_text
import datahome
import display_currency as dcur
import i18n
from i18n import hint, lazy_texts, num, pct, t as _t

INSTRUMENT_KINDS: tuple[str, ...] = ("cfd", "shares", "etf")


def kind_label(kind: str) -> str:
    """„CFD” / „acțiuni reale” / „ETF” în limba curentă (un tip necunoscut rămâne cum e)."""
    return _t(f"instrument.kind.{kind}") if kind in INSTRUMENT_KINDS else kind


#: Tipul „automat” la adăugarea în listă: CFD pentru :func:`cfd_only_market`, altfel acțiuni reale (misiunea 15).
AUTO_KIND = "auto"


def cfd_only_market(symbol: str) -> str | None:
    """``"index"`` (``^GSPC``), ``"forex"`` (``EURUSD=X``), ``"crypto"`` (``BTC-USD`` / ``-EUR`` / ``-USDT``),
    ``"futures"`` (``GC=F``, ``CL=F``) sau ``None``: un indice, o pereche valutară, un cripto sau un contract futures nu
    se cumpără ca acțiune / ETF — la broker există doar ca CFD (misiunea 15, A13-23: intrau în listă ca „acțiuni
    reale”, cu costuri de acțiuni și fără levier; misiunea 30: și contractele futures, care deveneau „acțiuni”).
    Numele brokerului legate (``DE40``) trec prin seria Yahoo (``^GDAXI``)."""
    from data_manager import to_yahoo_symbol
    from data_quality import is_crypto_symbol

    yahoo = to_yahoo_symbol(symbol)
    if yahoo.startswith("^"):
        return "index"
    if yahoo.upper().endswith("=X"):
        return "forex"
    if yahoo.upper().endswith("=F"):
        return "futures"
    return "crypto" if is_crypto_symbol(yahoo) else None


def resolve_kind(symbol: str, kind: str) -> str:
    """Tipul de salvat: ``auto`` → CFD pentru indici / valute / cripto, altfel acțiuni reale.

    Raises:
        ValueError: acțiuni reale sau ETF pentru un indice / o pereche valutară / un cripto (mesajul spune de ce).
    """
    market = cfd_only_market(symbol)
    if kind == AUTO_KIND:
        return "cfd" if market else "shares"
    if market and kind != "cfd":
        raise ValueError(_t("instrument.resolve_kind.cfd_only", symbol=symbol.strip().upper(),
                            market=_t(f"instrument.market.{market}"), kind=kind_label(kind)))
    return kind


DEFAULT_KIND = "shares"
DEFAULT_LEVERAGE = 5.0
DEFAULT_CLOSEOUT = 0.5
FRACTIONAL_LOT = 0.0001
#: Capitalul folosit când utilizatorul nu dă ``--capital`` (doar comisioanele minime/fixe depind de el).
NOMINAL_CAPITAL = 10_000.0
DEFAULT_CONFIG_FILE = Path("instrument.toml")
CFD_ONLY: tuple[str, ...] = ("leverage", "financing_annual_rate", "margin_closeout_level", "financing_daily_rate",
                              "swap_days_per_year")
TAX_SIDES: tuple[str, ...] = ("buy", "sell", "both")
FX_FEE_BASES: tuple[str, ...] = ("pnl", "value")
#: Zilele taxate pe an ale convenției de swap (media pe an; zilele din săptămână nu sunt simulate individual).
SWAP_DAYS_PER_YEAR: dict[str, float] = {"calendar": 365.0, "business_triple": 364.0, "business": 260.0}
ETF_ONLY: tuple[str, ...] = ("ter_annual",)
#: Codurile de ieșire din :func:`execute_paths`.
EXIT_HORIZON, EXIT_TARGET, EXIT_STOP, EXIT_CLOSEOUT = 0, 1, 2, 3

#: Pragul „gap sever”: pierdere mai mare de atâtea ori decât pierderea planificată la stop (cu costuri).
SEVERE_GAP = 1.5



def not_configured(financing: bool) -> str:
    """Mesajul „costurile nu sunt configurate” (cu finanțarea în listă la CFD)."""
    return _t("instrument.not_configured", fin=_t("instrument.not_configured_fin") if financing else "",
              hint=hint("costs"))


@dataclass(frozen=True)
class TaxCharge:
    """O taxă locală pe o tranzacție (rezolvată din profilul brokerului pentru simbol; sumele în moneda instrumentului).

    Attributes:
        name: Numele afișat (ex. „FTT Franța”).
        side: ``buy`` (la cumpărare), ``sell`` (la vânzare) sau ``both``.
        pct: Fracție din valoarea tranzacției (0.004 = 0,4%).
        fixed: Sumă fixă per tranzacție.
        above: Taxa se aplică doar dacă valoarea tranzacției este STRICT peste acest prag (``None`` = mereu).
        tiers: Trepte ``(limită superioară exclusivă, taxă fixă)`` crescătoare; ultima limită poate fi ``inf``.
        condition: Condiția pe care programul NU o poate verifica (ex. capitalizare > 1 mld EUR): taxa se aplică
            oricum (conservator), iar condiția apare în raport.
    """

    name: str
    side: str = "buy"
    pct: float = 0.0
    fixed: float = 0.0
    above: float | None = None
    tiers: tuple[tuple[float, float], ...] = ()
    condition: str = ""

    def __post_init__(self) -> None:
        if self.side not in TAX_SIDES:
            raise ValueError(_t("instrument.check.taxa_side_trebuie", name=self.name, tax_sides=', '.join(TAX_SIDES)))
        if not (math.isfinite(self.pct) and 0 <= self.pct < 0.05):
            raise ValueError(_t("instrument.check.taxa_pct_trebuie", name=self.name))
        if not (math.isfinite(self.fixed) and self.fixed >= 0):
            raise ValueError(_t("instrument.check.taxa_fixed_trebuie", name=self.name))
        if self.above is not None and not (math.isfinite(self.above) and self.above >= 0):
            raise ValueError(_t("instrument.check.taxa_above_trebuie", name=self.name))
        uppers = [u for u, _ in self.tiers]
        if any(b <= a for a, b in zip(uppers, uppers[1:])) or any(fee < 0 or upper <= 0 for upper, fee in self.tiers):
            raise ValueError(_t("instrument.check.taxa_treptele_trebuie", name=self.name))

    def amount(self, value: float | np.ndarray) -> float | np.ndarray:
        """Taxa pentru tranzacții de valoare ``value`` (vectorizat)."""
        v = np.asarray(value, dtype=float)
        out = v * self.pct + self.fixed
        if self.tiers:
            uppers = np.array([u for u, _ in self.tiers])
            fees = np.array([fee for _, fee in self.tiers])
            idx = np.minimum(np.searchsorted(uppers, v, side="right"), len(fees) - 1)  # v < limită → treapta ei
            out = out + fees[idx]
        if self.above is not None:
            out = np.where(v > self.above, out, 0.0)
        return float(out) if np.ndim(out) == 0 else out

    def describe(self) -> str:
        parts = []
        if self.pct:
            parts.append(_t("instrument.describe.din_valoare", p1=self.pct * 100))
        if self.fixed:
            parts.append(_t("instrument.describe.fix", fixed=self.fixed))
        if self.tiers:
            parts.append(_t("instrument.describe.taxa_fixa_pe"))
        side = _t({"buy": "instrument.describe.la_cumparare", "sell": "instrument.describe.la_vanzare",
                   "both": "instrument.describe.la_cumparare_si"}[self.side])
        text = i18n.concat(self.name, ": ", i18n.join(" + ", parts) if parts else "0", " ", side)
        if self.above is not None:
            text += _t("instrument.describe.doar_peste", above=self.above)
        if self.condition:
            text += _t("instrument.describe.conditie_neverificata_ap", condition=self.condition)
        return text


@dataclass(frozen=True)
class InstrumentConfig:
    """Tipul instrumentului și costurile lui (toate fracțiile sunt pe tranzacție, nu în procente).

    Attributes:
        kind: ``"cfd"``, ``"shares"`` sau ``"etf"``.
        spread_pct: Spread-ul bid–ask complet ca fracție din preț (0.001 = 0,1%); jumătate la intrare, jumătate la ieșire.
        commission_pct / commission_min_eur: Comision procentual din valoarea tranzacției, cu minim per tranzacție.
        commission_fixed_eur: Comision fix per tranzacție. Dacă sunt date și procentul (sau minimul) și fixul, se
            aplică maximul dintre ele; altfel cel setat.
        fractional_shares: Cantități fracționare (pas 0.0001). Implicit True la CFD, False la acțiuni/ETF.
        price_scale: Unitatea prețului: valoare în monedă = preț cotat × price_scale (0.01 pentru pence pe Londra).
        leverage / financing_annual_rate / margin_closeout_level: Doar CFD (implicit 5, 0, 0.5).
        ter_annual: Doar ETF, informativ (TER-ul e deja în prețul ETF-ului; nu se scade a doua oară).
        spread_entry_pct / spread_exit_pct / spread_stress_pct: Spread-ul complet la intrare, la ieșirea normală
            (țintă, expirare) și la ieșirea în stres (stop, închidere forțată); nesetat → ``spread_pct`` (stresul →
            spread-ul de ieșire). Jumătate din fiecare se plătește la tranzacția respectivă.
        financing_daily_rate: Doar CFD: costul ZILNIC al poziției long ca fracție din valoare (pozitiv = cost,
            negativ = credit), pe ``swap_days_per_year`` zile taxate pe an (implicit 365, calendar). Exclude
            ``financing_annual_rate``; o rată anuală r pe calendar e echivalentă cu r/365 pe zi.
        commission_threshold_eur / commission_pct_above / commission_min_above_eur / monthly_turnover_eur: Plafonul
            lunar de rulaj: partea unei tranzacții sub plafon plătește comisionul de bază, partea peste plafon
            ``commission_pct_above`` cu minimul ``commission_min_above_eur``; ``monthly_turnover_eur`` = rulajul deja
            făcut în luna curentă (intrarea și ieșirea sunt presupuse în aceeași lună).
        fx_fee_pct / fx_fee_on: Taxa de conversie valutară (doar când moneda instrumentului diferă de a contului):
            ``pnl`` = pe rezultatul tranzacției (CFD: |diferența de valoare la prețurile de execuție| + comisioanele,
            fără finanțare și taxe locale — :meth:`ExecutionPlan.exit_costs`), ``value`` = pe valoarea fiecărei
            tranzacții (acțiuni reale, la cumpărare și la vânzare); nesetat ``fx_fee_on`` → ``pnl`` la CFD, ``value``
            altfel.
        taxes: Taxele locale (:class:`TaxCharge`), din profilul brokerului.
        lot_step: Pasul cantității (ex. 1 = unități întregi, 0.01); are prioritate față de ``fractional_shares``.
        min_trade_value: Valoarea minimă a unei tranzacții (avertisment dacă poziția e mai mică).
    """

    kind: str = DEFAULT_KIND
    spread_pct: float = 0.0
    commission_pct: float | None = None
    commission_min_eur: float | None = None
    commission_fixed_eur: float | None = None
    fractional_shares: bool | None = None
    price_scale: float | None = None
    leverage: float | None = None
    financing_annual_rate: float | None = None
    margin_closeout_level: float | None = None
    ter_annual: float | None = None
    spread_entry_pct: float | None = None
    spread_exit_pct: float | None = None
    spread_stress_pct: float | None = None
    financing_daily_rate: float | None = None
    swap_days_per_year: float | None = None
    commission_threshold_eur: float | None = None
    commission_pct_above: float | None = None
    commission_min_above_eur: float | None = None
    monthly_turnover_eur: float | None = None
    fx_fee_pct: float | None = None
    fx_fee_on: str | None = None
    taxes: tuple[TaxCharge, ...] = ()
    lot_step: float | None = None
    min_trade_value: float | None = None

    def __post_init__(self) -> None:
        if self.kind not in INSTRUMENT_KINDS:
            raise ValueError(_t("instrument.check.tip_de_instrument", kind=self.kind,
                                instrument_kinds=', '.join(INSTRUMENT_KINDS)))
        f = field_name  # misiunea 17 (A13-47): opțiunea (--leverage) / eticheta din Setări, nu numele intern
        if not (math.isfinite(self.spread_pct) and 0 <= self.spread_pct < 0.2):
            raise ValueError(_t("instrument.check.spread_pct_trebuie", field=f("spread_pct")))
        if self.commission_pct is not None and not 0 <= self.commission_pct < 0.1:
            raise ValueError(_t("instrument.check.commission_pct_trebuie", field=f("commission_pct")))
        for name in ("commission_min_eur", "commission_fixed_eur"):
            value = getattr(self, name)
            if value is not None and not (math.isfinite(value) and value >= 0):
                raise ValueError(_t("instrument.check.trebuie_sa_fie", name=f(name)))
        if self.price_scale is not None and not (math.isfinite(self.price_scale) and self.price_scale > 0):
            raise ValueError(_t("instrument.check.price_scale_trebuie", field=f("price_scale")))
        if self.kind != "cfd":
            bad = [n for n in CFD_ONLY if getattr(self, n) is not None]
            if bad:
                raise ValueError(_t("instrument.check.se_aplica_doar", bad=', '.join(f(n) for n in bad),
                                    kind=self.kind))
        if self.kind != "etf" and self.ter_annual is not None:
            raise ValueError(_t("instrument.check.ter_annual_se", field=f("ter_annual"), kind=self.kind))
        if self.leverage is not None and not (math.isfinite(self.leverage) and 1 <= self.leverage <= 100):
            raise ValueError(_t("instrument.check.leverage_trebuie_sa", field=f("leverage")))
        if self.financing_annual_rate is not None and not 0 <= self.financing_annual_rate < 1:
            raise ValueError(_t("instrument.check.financing_annual_rate", field=f("financing_annual_rate")))
        if self.margin_closeout_level is not None and not 0 < self.margin_closeout_level <= 1:
            raise ValueError(_t("instrument.check.margin_closeout_level", field=f("margin_closeout_level")))
        if self.ter_annual is not None and not 0 <= self.ter_annual < 0.05:
            raise ValueError(_t("instrument.check.ter_annual_trebuie", field=f("ter_annual")))
        for name in ("spread_entry_pct", "spread_exit_pct", "spread_stress_pct"):
            value = getattr(self, name)
            if value is not None and not (math.isfinite(value) and 0 <= value < 0.2):
                raise ValueError(_t("instrument.check.trebuie_sa_fie_2", name=f(name)))
        if self.financing_daily_rate is not None:
            if not (math.isfinite(self.financing_daily_rate) and abs(self.financing_daily_rate) < 0.01):
                raise ValueError(_t("instrument.check.financing_daily_rate", field=f("financing_daily_rate")))
            if self.financing_annual_rate is not None:
                raise ValueError(_t("instrument.check.da_finantarea_fie", annual=f("financing_annual_rate"),
                                    daily=f("financing_daily_rate")))
        if self.swap_days_per_year is not None and not 200 <= self.swap_days_per_year <= 366:
            raise ValueError(_t("instrument.check.swap_days_per", field=f("swap_days_per_year")))
        for name in ("commission_threshold_eur", "commission_min_above_eur", "monthly_turnover_eur", "min_trade_value"):
            value = getattr(self, name)
            if value is not None and not (math.isfinite(value) and value >= 0):
                raise ValueError(_t("instrument.check.trebuie_sa_fie", name=f(name)))
        if self.commission_pct_above is not None and not 0 <= self.commission_pct_above < 0.1:
            raise ValueError(_t("instrument.check.commission_pct_above", field=f("commission_pct_above")))
        if self.fx_fee_pct is not None and not (math.isfinite(self.fx_fee_pct) and 0 <= self.fx_fee_pct < 0.05):
            raise ValueError(_t("instrument.check.fx_fee_pct", field=f("fx_fee_pct")))
        if self.fx_fee_on is not None and self.fx_fee_on not in FX_FEE_BASES:
            raise ValueError(_t("instrument.check.fx_fee_on", field=f("fx_fee_on"),
                                fx_fee_bases=', '.join(FX_FEE_BASES)))
        if self.lot_step is not None and not (math.isfinite(self.lot_step) and 0 < self.lot_step <= 1_000_000):
            raise ValueError(_t("instrument.check.lot_step_trebuie", field=f("lot_step")))
        if not all(isinstance(t, TaxCharge) for t in self.taxes):
            raise ValueError(_t("instrument.check.taxes_trebuie_sa"))

    # ------------------------------ valori efective ------------------------------ #
    @property
    def is_cfd(self) -> bool:
        return self.kind == "cfd"

    @property
    def label(self) -> str:
        return kind_label(self.kind)

    @property
    def effective_leverage(self) -> float:
        return (self.leverage or DEFAULT_LEVERAGE) if self.is_cfd else 1.0

    @property
    def full_margin(self) -> bool:
        """CFD cu marjă 100% (levier 1, ex. o grupă „100%” dintr-un tabel de marje): poziția se plătește integral."""
        return self.is_cfd and math.isclose(self.effective_leverage, 1.0)

    @property
    def closeout_level(self) -> float | None:
        return (self.margin_closeout_level or DEFAULT_CLOSEOUT) if self.is_cfd else None

    @property
    def financing_rate(self) -> float:
        """Rata anuală echivalentă (informativ; pentru rata zilnică: rată × zile taxate pe an)."""
        if not self.is_cfd:
            return 0.0
        if self.financing_daily_rate is not None:
            return self.financing_daily_rate * self.swap_days
        return self.financing_annual_rate or 0.0

    @property
    def swap_days(self) -> float:
        return self.swap_days_per_year or SWAP_DAYS_PER_YEAR["calendar"]

    def financing_per_bar(self, periods_per_year: int) -> float:
        """Fracția din valoarea poziției plătită pe bară (zile taxate pe bară × rata zilnică)."""
        if not self.is_cfd:
            return 0.0
        if self.financing_daily_rate is not None:
            return self.financing_daily_rate * self.swap_days / periods_per_year
        return (self.financing_annual_rate or 0.0) / 365 * (365 / periods_per_year)

    @property
    def spread_entry(self) -> float:
        return self.spread_pct if self.spread_entry_pct is None else self.spread_entry_pct

    @property
    def spread_exit(self) -> float:
        return self.spread_pct if self.spread_exit_pct is None else self.spread_exit_pct

    @property
    def spread_stress(self) -> float:
        return self.spread_exit if self.spread_stress_pct is None else self.spread_stress_pct

    @property
    def fx_base(self) -> str:
        return self.fx_fee_on or ("pnl" if self.is_cfd else "value")

    @property
    def has_fx_fee(self) -> bool:
        return bool(self.fx_fee_pct)

    @property
    def scale(self) -> float:
        return self.price_scale or 1.0

    @property
    def fractional(self) -> bool:
        return self.fractional_shares if self.fractional_shares is not None else self.is_cfd

    @property
    def lot_size(self) -> float:
        if self.lot_step is not None:
            return self.lot_step
        return FRACTIONAL_LOT if self.fractional else 1.0

    @property
    def has_commission(self) -> bool:
        return any(v is not None and v > 0 for v in (self.commission_pct, self.commission_min_eur,
                                                     self.commission_fixed_eur, self.commission_pct_above,
                                                     self.commission_min_above_eur))

    @property
    def has_costs(self) -> bool:
        spreads = (self.spread_pct, self.spread_entry, self.spread_exit, self.spread_stress)
        return (any(s > 0 for s in spreads) or self.has_commission or self.financing_rate != 0 or self.has_fx_fee
                or bool(self.taxes))

    # --------------------------------- costuri ---------------------------------- #
    def commission(self, value: float | np.ndarray, prior: float = 0.0) -> float | np.ndarray:
        """Comisionul unei tranzacții de valoare ``value`` (EUR), vectorizat.

        Procentual cu minim; fix; sau maximul dintre ele când sunt setate ambele. Cu plafon lunar
        (``commission_threshold_eur``): ``prior`` = rulajul lunii înaintea tranzacției; partea de sub plafon plătește
        comisionul de bază, partea de peste plafon ``commission_pct_above`` cu minimul ``commission_min_above_eur``
        (ex. 45 000 + 7 500 cu plafon 50 000 → 2 500 peste plafon → max(2 500 × 0,25%, 8) = 8).
        """
        if self.commission_threshold_eur is None:
            return self._base_commission(value)
        v = np.asarray(value, dtype=float)
        below = np.clip(self.commission_threshold_eur - prior, 0.0, v)
        above = v - below
        base = np.where(below > 0, self._base_commission(below), 0.0)
        over = np.where(above > 0, np.maximum(above * (self.commission_pct_above or 0.0),
                                              self.commission_min_above_eur or 0.0), 0.0)
        out = base + over
        return float(out) if np.ndim(out) == 0 else out

    def _base_commission(self, value: float | np.ndarray) -> float | np.ndarray:
        v = np.asarray(value, dtype=float)
        pct_set = self.commission_pct is not None or self.commission_min_eur is not None
        pct = np.maximum(v * (self.commission_pct or 0.0), self.commission_min_eur or 0.0)
        if pct_set and self.commission_fixed_eur is not None:
            out = np.maximum(pct, self.commission_fixed_eur)
        elif self.commission_fixed_eur is not None:
            out = np.full_like(v, self.commission_fixed_eur)
        elif pct_set:
            out = pct
        else:
            out = np.zeros_like(v)
        return float(out) if out.ndim == 0 else out

    def tax(self, value: float | np.ndarray, side: str) -> float | np.ndarray:
        """Suma taxelor locale pentru o tranzacție ``side`` (``buy``/``sell``) de valoare ``value``."""
        total: float | np.ndarray = 0.0
        for charge in self.taxes:
            if charge.side in (side, "both"):
                total = total + charge.amount(value)
        return total

    def cost_lines(self) -> list[str]:
        """Descrierea costurilor folosite (raport, prompt)."""
        if self.full_margin:  # misiunea 21: marja 100% (tabelul de marje) = CFD fără levier, nu o eroare
            lev = _t("instrument.cost_lines.cfd_no_leverage")
        elif self.is_cfd:
            lev = _t("instrument.cost_lines.levier_1", effective_leverage=self.effective_leverage)
        else:
            lev = _t("instrument.cost_lines.fara_levier")
        lines = [_t("instrument.cost_lines.instrument", label=self.label) + lev]
        if self.spread_entry_pct is None and self.spread_exit_pct is None and self.spread_stress_pct is None:
            lines.append(_t("instrument.cost_lines.spread_din_pret", p1=self.spread_pct * 100))
        else:
            lines.append(_t("instrument.cost_lines.spread_la_intrare", p1=self.spread_entry * 100,
                            p2=self.spread_exit * 100, p3=self.spread_stress * 100))
        parts = []
        if self.commission_pct is not None or self.commission_min_eur is not None:
            parts.append(_t("instrument.cost_lines.din_valoare_minim", p1=(self.commission_pct or 0) * 100,
                            p2=self.commission_min_eur or 0))
        if self.commission_fixed_eur is not None:
            parts.append(_t("instrument.cost_lines.fix_eur", commission_fixed_eur=self.commission_fixed_eur))
        joiner = _t("instrument.cost_lines.sau") if len(parts) == 2 else ""
        both = _t("instrument.cost_lines.se_aplica_maximul") if len(parts) == 2 else ""
        lines.append(_t("instrument.cost_lines.comision_per_tranzactie")
                     + (joiner.join(parts) + both if parts else "0"))
        if self.commission_threshold_eur is not None:
            lines.append(_t("instrument.cost_lines.plafon_lunar_de",
                            commission_threshold_eur=self.commission_threshold_eur,
                            p1=(self.commission_pct_above or 0) * 100, p2=self.commission_min_above_eur or 0,
                            p3=self.monthly_turnover_eur or 0))
        if self.is_cfd and self.financing_daily_rate is not None:
            lines.append(_t("instrument.cost_lines.finantare_overnight_pe", p1=self.financing_daily_rate * 100,
                            p2='cost' if self.financing_daily_rate >= 0 else 'credit', swap_days=self.swap_days,
                            p3=self.financing_rate * 100))
        elif self.is_cfd:
            lines.append(_t("instrument.cost_lines.finantare_overnight_anua", p1=self.financing_rate * 100))
        if self.kind == "etf" and self.ter_annual is not None:
            lines.append(_t("instrument.cost_lines.ter_anual_informativ", p1=self.ter_annual * 100))
        if self.has_fx_fee:
            base = (_t("instrument.cost_lines.rezultatul_tranzactiei") if self.fx_base == "pnl"
                    else _t("instrument.cost_lines.valoarea_fiecarei_tranza"))
            lines.append(_t("instrument.cost_lines.taxa_de_conversie", p1=self.fx_fee_pct * 100, base=base))
        lines += [_t("instrument.cost_lines.taxa_locala", describe=t.describe()) for t in self.taxes]
        if self.lot_step is not None:
            lines.append(_t("instrument.cost_lines.cantitate_pas", lot_step=self.lot_step))
        else:
            lines.append(_t("instrument.cost_lines.cantitate") + (_t("instrument.cost_lines.fractionara_pas_0")
                                                                   if self.fractional
                                                                   else _t("instrument.cost_lines.unitati_intregi")))
        if self.min_trade_value is not None:
            lines.append(_t("instrument.cost_lines.valoare_minima_per", min_trade_value=self.min_trade_value))
        if self.scale != 1:
            lines.append(_t("instrument.cost_lines.scara_pretului_pret", scale=self.scale))
        return lines

    def mechanic_lines(self, simulated: bool = True) -> list[str]:
        """Regulile brokerului simulate, care nu sunt costuri (misiunea 37, E5): închiderea forțată la CFD. Fără poziție
        (``simulated`` fals, r9) rămâne regula, dar nu se spune că e simulată."""
        key = "instrument.mechanic_lines.closeout" if simulated else "instrument.mechanic_lines.closeout_rule"
        return [_t(key, p1=self.closeout_level * 100)] if self.is_cfd else []


# --------------------------------------------------------------------------- #
# Citire: TOML + CLI (CLI are prioritate)
# --------------------------------------------------------------------------- #
#: Opțiune CLI → câmp din ``InstrumentConfig``.
CLI_FIELDS: dict[str, str] = {
    "leverage": "leverage",
    "spread_pct": "spread_pct",
    "commission_pct": "commission_pct",
    "commission_min": "commission_min_eur",
    "commission_fixed": "commission_fixed_eur",
    "financing_rate": "financing_annual_rate",
    "closeout": "margin_closeout_level",
    "price_scale": "price_scale",
    "fractional": "fractional_shares",
    "ter": "ter_annual",
    "spread_entry": "spread_entry_pct",
    "spread_exit": "spread_exit_pct",
    "spread_stress": "spread_stress_pct",
    "financing_daily": "financing_daily_rate",
    "fx_fee": "fx_fee_pct",
    "monthly_turnover": "monthly_turnover_eur",
}
#: Câmp → eticheta lui din pagina Setări (cheia din catalog), pentru mesajele de validare din aplicație.
FIELD_APP_LABELS: dict[str, str] = {
    "spread_pct": "app.page_settings.spread_bid_ask",
    "commission_pct": "app.page_settings.comision_procentual_frac",
    "commission_min_eur": "app.page_settings.comision_minim_eur",
    "commission_fixed_eur": "app.page_settings.comision_fix_eur",
    "price_scale": "app.page_settings.scara_pretului_0",
    "leverage": "app.common.leverage",
    "financing_annual_rate": "app.page_settings.finantare_anuala_fractie",
    "margin_closeout_level": "app.page_settings.inchidere_fortata_fracti",
    "ter_annual": "app.page_settings.ter_anual_fractie",
}


def field_name(name: str) -> str:
    """Numele unui câmp în mesajele de validare (misiunea 17, A13-47): în linia de comandă opțiunea
    (``--leverage``), în aplicație eticheta din Setări („Levier”); altfel (sau fără opțiune / etichetă) cheia din
    ``instrument.toml`` / din profilul brokerului."""
    if i18n.surface() == "app" and name in FIELD_APP_LABELS:
        return _t("common.quoted", text=_t(FIELD_APP_LABELS[name]))
    option = next((o for o, f in CLI_FIELDS.items() if f == name), None)
    if i18n.surface() == "cli" and option is not None:
        return "--" + option.replace("_", "-")
    return name


#: Câmpuri care vin doar din profilul brokerului (nu din instrument.toml / CLI).
PROFILE_ONLY_FIELDS: tuple[str, ...] = ("taxes",)
_CONFIG_FIELDS = set(InstrumentConfig.__dataclass_fields__) - {"kind", *PROFILE_ONLY_FIELDS}


def load_toml_sections(path: Path | str) -> dict[str, dict[str, Any]]:
    """Secțiunile ``[cfd]``, ``[shares]``, ``[etf]`` din ``instrument.toml``.

    Raises:
        ValueError: fișier ilizibil, secțiune sau cheie necunoscută.
    """
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(_t("instrument.load_toml_sections.nu_pot_citi", path=path, exc=exc)) from exc
    unknown = set(data) - set(INSTRUMENT_KINDS)
    if unknown:
        raise ValueError(_t("instrument.load_toml_sections.sectiuni_necunoscute_per", path=path,
                            unknown=sorted(unknown), instrument_kinds=', '.join(INSTRUMENT_KINDS)))
    for kind, section in data.items():
        bad = set(section) - _CONFIG_FIELDS
        if bad:
            raise ValueError(_t("instrument.load_toml_sections.chei_necunoscute_permise", path=path, kind=kind,
                                bad=sorted(bad), p1=', '.join(sorted(_CONFIG_FIELDS))))
    return data


def where_text(field: str) -> str:
    """Misiunea 32 (A2): „Unde găsești valoarea: …” la finalul ajutorului unei opțiuni (textul generic din
    ``where_help``, același ca „Unde găsesc asta?” din aplicație)."""
    import where_help

    return " " + where_help.cli_text(field)


def add_instrument_args(p: argparse.ArgumentParser) -> None:
    """Opțiunile de instrument, comune pentru analyze.py și scan.py."""
    g = p.add_argument_group(_t("instrument.args.instrument_si_costuri"))
    g.add_argument("--instrument", choices=INSTRUMENT_KINDS, default=None, help=_t("instrument.args.tipul_implicit",
                                                                                   default_kind=DEFAULT_KIND))
    g.add_argument("--instrument-config", default=None,
                   help=_t("instrument.args.fisier_toml_cu", default_config_file=DEFAULT_CONFIG_FILE))
    g.add_argument("--leverage", type=float, default=None, help=_t("instrument.args.doar_cfd_implicit",
                                                                   default_leverage=DEFAULT_LEVERAGE)
                   + where_text("leverage"))
    g.add_argument("--spread-pct", type=float, default=None,
                   help=_t("instrument.args.spread_bid_ask") + where_text("spread"))
    g.add_argument("--commission-pct", type=float, default=None, help=_t("instrument.args.comision_procentual_per")
                   + where_text("commission_pct"))
    g.add_argument("--commission-min", type=float, default=None, help=_t("instrument.args.comision_minim_per")
                   + where_text("commission_min"))
    g.add_argument("--commission-fixed", type=float, default=None, help=_t("instrument.args.comision_fix_per")
                   + where_text("commission_fixed"))
    g.add_argument("--financing-rate", type=float, default=None, help=_t("instrument.args.doar_cfd_finantare")
                   + where_text("financing"))
    g.add_argument("--closeout", type=float, default=None,
                   help=_t("instrument.args.doar_cfd_inchidere", default_closeout=DEFAULT_CLOSEOUT) + where_text("margin_closeout"))
    g.add_argument("--price-scale", type=float, default=None, help=_t("instrument.args.0_01_daca"))
    g.add_argument("--fractional", action=argparse.BooleanOptionalAction, default=None,
                   help=_t("instrument.args.cantitati_fractionare_im") + where_text("lot_step"))
    g.add_argument("--ter", type=float, default=None, help=_t("instrument.args.doar_etf_ter") + where_text("ter"))
    g.add_argument("--spread-entry", type=float, default=None, help=_t("instrument.args.spread_complet_la"))
    g.add_argument("--spread-exit", type=float, default=None, help=_t("instrument.args.spread_complet_la_2"))
    g.add_argument("--spread-stress", type=float, default=None,
                   help=_t("instrument.args.spread_complet_la_3"))
    g.add_argument("--financing-daily", type=float, default=None,
                   help=_t("instrument.args.doar_cfd_cost") + where_text("swap"))
    g.add_argument("--fx-fee", type=float, default=None,
                   help=_t("instrument.args.taxa_de_conversie") + where_text("fx_fee"))
    g.add_argument("--monthly-turnover", type=float, default=None,
                   help=_t("instrument.args.rulajul_deja_facut") + where_text("monthly_turnover"))
    g.add_argument("--broker", default=None,
                   help=_t("instrument.args.profilul_de_broker"))
    g.add_argument("--brokers-dir", default=str(datahome.brokers_dir()), help=_t("instrument.args.directorul_cu_profile"))
    g.add_argument("--broker-max-age-days", type=int, default=None,
                   help=_t("instrument.args.avertisment_daca_datele"))


def default_config_file() -> Path:
    """``instrument.toml`` implicit: ``QUANT_RISK_INSTRUMENT_TOML`` (folderul de date, misiunea 14), altfel
    :data:`DEFAULT_CONFIG_FILE` din folderul curent."""
    env = os.environ.get("QUANT_RISK_INSTRUMENT_TOML")
    return Path(env) if env else DEFAULT_CONFIG_FILE


def manual_values_from_args(args: argparse.Namespace) -> tuple[str, dict[str, Any], dict[str, str], str]:
    """Valorile date EXPLICIT de utilizator: ``(tip, {câmp: valoare}, {câmp: de unde}, sursa TOML)``.

    Ordinea: secțiunea tipului din TOML, peste care CLI (prioritar). Folosit direct de :func:`instrument_from_args` și,
    cu un broker, ca suprascrieri manuale în ``broker.resolve_instrument_config``.
    """
    kind = getattr(args, "instrument", None) or DEFAULT_KIND
    config = getattr(args, "instrument_config", None)
    path = Path(config) if config else default_config_file()
    values: dict[str, Any] = {}
    origin: dict[str, str] = {}
    source = ""
    if config or path.is_file():
        section = load_toml_sections(path).get(kind, {})
        values.update(section)
        # misiunea 18 (blocant): proveniența = numele fișierului; calea absolută (cu numele utilizatorului Windows)
        # ajungea în bannerul costurilor, deci în prompt și în raport
        origin.update({k: path.name for k in section})
        source = _t("instrument.manual_values_from.din", path=path.name) if values else ""
    for option, name in CLI_FIELDS.items():
        value = getattr(args, option, None)
        if value is not None:
            values[name] = value
            origin[name] = _t("instrument.manual_values_from.linia_de_comanda")
    for name, text in (getattr(args, "origin_overrides", None) or {}).items():  # ex. spread-ul calculat din bid/ask
        if name in origin:
            origin[name] = text
    return kind, values, origin, source


def toml_section_values(args: argparse.Namespace, kind: str) -> tuple[dict[str, Any], dict[str, str]]:
    """Doar secțiunea ``[kind]`` din TOML (fără opțiunile CLI, care aparțin instrumentului analizat), cu sursa."""
    config = getattr(args, "instrument_config", None)
    path = Path(config) if config else default_config_file()
    if not (config or path.is_file()):
        return {}, {}
    section = load_toml_sections(path).get(kind, {})
    return dict(section), {k: f"{path.name} [{kind}]" for k in section}  # fără calea absolută (misiunea 18)


def instrument_from_args(args: argparse.Namespace) -> tuple[InstrumentConfig, list[str]]:
    """Construiește configurația din TOML (secțiunea tipului) + CLI (prioritar). Întoarce și mesajele de afișat
    o singură dată (ex. costuri neconfigurate). Pentru un profil de broker (``--broker``) vezi
    ``broker.instrument_for_args``.

    Raises:
        ValueError: valori invalide sau fișier TOML greșit.
    """
    kind, values, _, source = manual_values_from_args(args)
    cfg = InstrumentConfig(kind=kind, **values)
    notices = []
    if args.instrument is None:
        notices.append(_t("instrument.instrument_from_args.tipul_instrumentului_nu", default_kind=DEFAULT_KIND,
                          label=cfg.label, source=source))
    if not cfg.has_costs:
        notices.append(not_configured(cfg.is_cfd))
    return cfg, notices


def config_to_section(cfg: InstrumentConfig) -> dict[str, Any]:
    """Câmpurile setate ale configurației (fără ``kind``), pentru o secțiune ``[cfd]`` / ``[shares]`` / ``[etf]``."""
    out: dict[str, Any] = {}
    for name in InstrumentConfig.__dataclass_fields__:
        value = getattr(cfg, name)
        if name == "kind" or name in PROFILE_ONLY_FIELDS or value is None or (name == "spread_pct" and value == 0):
            continue
        out[name] = value
    return out


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(_t("instrument.toml_value.toml_nu_accepta"))
        return repr(value)
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def dump_toml_sections(sections: Mapping[str, Mapping[str, Any]], header: str = "") -> str:
    """Textul TOML pentru secțiunile date (în ordinea ``cfd``, ``shares``, ``etf``); citit înapoi de
    :func:`load_toml_sections` (testat dus-întors)."""
    lines = [f"# {line}" if line else "#" for line in header.splitlines()]
    for kind in INSTRUMENT_KINDS:
        if kind not in sections:
            continue
        if lines:
            lines.append("")
        lines.append(f"[{kind}]")
        lines += [f"{key} = {_toml_value(value)}" for key, value in sections[kind].items()]
    return "\n".join(lines) + "\n"


def symbol_notes(symbol: str, cfg: InstrumentConfig, currency: Any = None) -> list[str]:
    """Avertismente care depind de simbol (ex. Londra cotează în pence). ``currency`` = moneda rezolvată
    (misiunea 35): un rând al brokerului în USD / EUR la ``.L`` nu e în pence, deci fără nota despre pence."""
    if currency is not None and not currency.minor_unit:
        return []
    if symbol.strip().upper().endswith(".L") and cfg.price_scale is None:
        return [_t("instrument.symbol_notes.preturile_de_pe", symbol=symbol, hint=hint("price_scale"))]
    return []


def swap_days_label(days: float) -> str | None:
    """Convenția de zile taxate pe an (``SWAP_DAYS_PER_YEAR``), în cuvinte (``None`` pentru alt număr)."""
    key = {365.0: "calendar", 364.0: "business_triple", 260.0: "business"}.get(float(days))
    return _t(f"instrument.swap_days.{key}") if key else None


def financing_unknown(cfg: InstrumentConfig | None, cost_sources: Any = None) -> bool:
    """Misiunea 36 (E3, K1): un CFD a cărui finanțare overnight lipsește din calcul (rata 0, neconfigurată): fără
    profil nicio rată dată (``financing_annual_rate`` și ``financing_daily_rate`` lipsă; un 0 dat explicit e o rată
    cunoscută — revizuirea M36, r4); cu profil doar swap-ul necunoscut din tabel
    (``ResolvedInstrument.financing_unknown``), nu un swap 0 dat de broker. Cifrele „după costuri” sunt atunci
    optimiste pentru pozițiile ținute peste noapte."""
    if cfg is None or not cfg.is_cfd or cfg.financing_rate != 0:
        return False
    if cost_sources is not None:
        return bool(getattr(cost_sources, "financing_unknown", False))
    return cfg.financing_annual_rate is None and cfg.financing_daily_rate is None


def financing_convention(cfg: InstrumentConfig) -> str:
    """Cum se aplică finanțarea overnight a unui CFD (metodologia raportului și a promptului)."""
    if cfg.financing_rate == 0:  # revizuirea M36 (r4): un 0 dat (explicit / din profil) nu e „neconfigurat”
        if cfg.financing_annual_rate is not None or cfg.financing_daily_rate is not None:
            return _t("instrument.financing_convention.zero_set")
        return _t("instrument.financing_convention.finantarea_overnight_a")
    if cfg.financing_daily_rate is not None:
        days = cfg.swap_days
        return _t("instrument.financing_convention.finantarea_cfd_rata", days=days,
                  days2=swap_days_label(days) or _t("instrument.financing_convention.conventia_data"))
    return _t("instrument.financing_convention.finantarea_cfd_rata_2")


def scope_lines(cfg: InstrumentConfig | None, currency_label: str | None = "EUR",
                fx_line: str | None = None, simulated: bool = True) -> list[str]:
    """Ce intră și ce nu intră în cifre (metodologia raportului și a promptului), după configurația reală.

    ``currency_label`` = moneda de cotare (``currency.QuoteCurrency.label``); ``EUR`` = fără conversie necesară;
    ``fx_line`` = linia cursului folosit (``fx.fx_scope_line``) când sumele au fost convertite; ``simulated`` = există o
    poziție simulată (fără ea, nicio linie despre închiderea forțată „simulată”, r9).
    """
    if cfg is None:
        costs = _t("instrument.scope_lines.costurile_nu_sunt")
    elif cfg.has_costs or cfg.is_cfd:
        parts = [_t("instrument.scope_lines.spread")
                 if cfg.spread_pct or cfg.spread_entry or cfg.spread_exit or cfg.spread_stress
                 else None,
                 _t("instrument.scope_lines.commission") if cfg.has_commission else None,
                 # misiunea 36 (K2): „finanțare overnight” printre costurile incluse doar când nu e 0 (altfel linia
                 # de mai jos spune că lipsește); închiderea forțată are linia ei (misiunea 37, E5)
                 _t("instrument.scope_lines.finantare_overnight")
                 if cfg.is_cfd and cfg.financing_rate != 0 else None,
                 _t("instrument.scope_lines.taxa_de_conversie") if cfg.has_fx_fee else None,
                 _t("instrument.scope_lines.taxe_locale") if cfg.taxes else None]
        if cfg.is_cfd and not any(parts):
            costs = _t("instrument.scope_lines.cfd_no_costs")  # revizuirea M36 (r4): costurile CFD sunt 0
        else:
            costs = (_t("instrument.scope_lines.costurile_instrumentului", label=cfg.label,
                        p1=', '.join(x for x in parts if x)))
    else:
        costs = (i18n.surface_text("instrument.scope_lines.costurile_nu_sunt_2", label=cfg.label))
    unknown = _t("instrument.scope_lines.moneda_necunoscuta")
    fx = fx_line or (_t("instrument.scope_lines.instrumentul_e_cotat") if currency_label == "EUR" else
                     _t("instrument.scope_lines.cursul_valutar_nu", p1=currency_label or unknown))
    return [
        costs,
        *([financing_convention(cfg)] if cfg is not None and cfg.is_cfd else []),
        *([_t("instrument.scope_lines.closeout_mechanic", p1=cfg.closeout_level * 100)]
          if cfg is not None and cfg.is_cfd and simulated else []),  # misiunea 37 (E5): mecanica brokerului, nu un cost
        _t("instrument.scope_lines.impozitele_personale_ale"),
        i18n.surface_text("instrument.scope_lines.dividendele_simularea_lu"),
        fx,
    ]


def instrument_warnings(cfg: InstrumentConfig) -> list[str]:
    """Avertismentele de fond ale tipului (TER, gap la CFD). Dividendele și impozitele sunt spuse o singură dată, în
    metodologie (:func:`scope_lines`)."""
    out = []
    if cfg.kind == "etf":
        ter = (_t("instrument.instrument_warnings.ter_ul_de", p1=cfg.ter_annual * 100) if cfg.ter_annual is not None
               else _t("instrument.instrument_warnings.ter_unknown"))
        out.append(_t("instrument.instrument_warnings.etf_este_deja", ter=ter))
    if cfg.is_cfd:
        out.append(_t("instrument.instrument_warnings.cfd_un_gap"))
    return out


# --------------------------------------------------------------------------- #
# Execuția traiectoriilor
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ExecutionPlan:
    """Poziția executată pe fiecare traiectorie (toate sumele în EUR).

    Attributes:
        capital: Capitalul contului (baza randamentului net; la CFD, equity-ul pentru închiderea forțată).
        units: Cantitatea (> 0).
        spot: Prețul mediu de start în EUR (închiderea × ``price_scale``).
        target_ratio / stop_ratio: Nivelurile împărțite la prețul de start (``None`` dacă lipsesc).
        periods_per_year: Bare pe an (pentru zilele calendaristice pe bară la finanțare).
        nominal_capital: ``True`` dacă ``capital`` e :data:`NOMINAL_CAPITAL` (utilizatorul nu l-a dat).
        risk_fraction: Riscul la stop după care a fost dimensionată poziția (``None`` = expunere pe tot capitalul).
        price_label: Moneda prețurilor (``EUR``, ``GBP``…, ``currency.QuoteCurrency.price_label``); sumele din cont
            sunt în EUR.
        margin_warning_level: Doar CFD: nivelul equity / marjă la care platforma avertizează (ex. 1.3); doar
            informativ (P(avertizare de marjă)), nu schimbă ieșirile.
        fx_rate: Câți EUR valorează 1 unitate din moneda instrumentului (``fx.py``; curs spot, fix pe orizont).
            1 = fără conversie (instrument în EUR, sau calculul vechi „1 unitate = 1 EUR”). ``spot`` rămâne în moneda
            instrumentului; sumele (``notional`` și tot ce derivă din el) sunt în EUR.
    """

    instrument: InstrumentConfig
    capital: float
    units: float
    spot: float
    target_ratio: float | None
    stop_ratio: float | None
    periods_per_year: int
    nominal_capital: bool = False
    risk_fraction: float | None = None
    price_label: str = "EUR"
    fx_rate: float = 1.0
    margin_warning_level: float | None = None
    #: Taxa reținută pe dividend, pe an, ca fracție din valoarea poziției (= rata reținută × randamentul din dividende).
    #: Prețul ajustat creditează dividendul BRUT; brokerul păstrează această parte (CFD long: din echivalentul
    #: dividendului). Se scade zilnic din P&L, ca swap-ul, deci intră în EV și în pragul de echilibru (misiunea 4).
    dividend_tax_rate: float = 0.0
    #: Reținerea pe dividend la datele ex-dividend proiectate (misiunea 5): ``(bara, EUR reținuți pe unitate)``; bara =
    #: indexul închiderii (1 = prima) din ziua ex-dividend. Are prioritate față de ``dividend_tax_rate`` (uniform).
    dividend_events: tuple[tuple[int, float], ...] = ()
    #: Cum a fost aleasă cantitatea: ``risk`` (după riscul la stop), ``explicit`` (expunerea dată de utilizator),
    #: ``conservative`` (CFD fără stop: 1× capitalul, fără levier — propunere afișată) sau ``all_capital`` (acțiuni
    #: fără stop: tot capitalul permis).
    sizing_basis: str = "risk"

    @property
    def notional(self) -> float:
        return self.units * self.spot * self.fx_rate

    @property
    def entry_value(self) -> float:
        return self.notional * (1 + self.instrument.spread_entry / 2)

    @property
    def turnover(self) -> float:
        """Rulajul lunii înaintea intrării (pentru plafonul de comision)."""
        return self.instrument.monthly_turnover_eur or 0.0

    @property
    def entry_commission(self) -> float:
        return float(self.instrument.commission(self.entry_value, self.turnover))

    @property
    def entry_tax(self) -> float:
        return float(self.instrument.tax(self.entry_value, "buy"))

    @property
    def entry_cost(self) -> float:
        """Jumătatea de spread + comisionul (+ taxele locale) la intrare (EUR)."""
        return self.notional * self.instrument.spread_entry / 2 + self.entry_commission + self.entry_tax

    @property
    def daily_financing(self) -> float:
        """Fracția din valoarea poziției plătită pe bară (zile taxate pe bară × rata zilnică)."""
        return self.instrument.financing_per_bar(self.periods_per_year)

    def exit_costs(self, exit_value: float | np.ndarray) -> float | np.ndarray:
        """Comisionul + taxele + taxa de conversie la ieșire.

        Taxa de conversie: ``pnl`` = pe rezultatul tranzacției, adică |valoarea la ieșire − valoarea la intrare| la
        prețurile de execuție (cu spread-ul), plus comisioanele (convertite cu același markup); finanțarea (swap-ul) și
        taxele locale se convertesc fără markup (conform documentelor brokerului), deci nu intră în bază. ``value`` = pe
        valoarea fiecărei tranzacții (la cumpărare și la vânzare), contabilizată la ieșire."""
        cfg = self.instrument
        commission = cfg.commission(exit_value, self.turnover + self.entry_value)
        out = commission
        if cfg.taxes:
            out = out + cfg.tax(exit_value, "sell")
        if cfg.has_fx_fee:
            if cfg.fx_base == "pnl":
                result = np.abs(np.asarray(exit_value) - self.entry_value)
                out = out + cfg.fx_fee_pct * (result + self.entry_commission + commission)  # type: ignore[operator]
            else:
                out = out + cfg.fx_fee_pct * (self.entry_value + np.asarray(exit_value))  # type: ignore[operator]
        return out

    def pnl_at(self, exit_ratio: float, bars_held: int = 0, stress: bool = False) -> float:
        """PnL net (EUR) la ieșirea la ``exit_ratio`` × preț de start, după ``bars_held`` nopți cu preț constant.

        ``stress`` = ieșire la stop (spread-ul de stres, dacă e setat)."""
        cfg = self.instrument
        s2 = (cfg.spread_stress if stress else cfg.spread_exit) / 2
        exit_value = self.notional * exit_ratio * (1 - s2)
        financing = self.daily_financing * self.notional * bars_held
        if cfg.commission_threshold_eur is None and not cfg.taxes and not cfg.has_fx_fee:  # expresia de dinainte
            return float(exit_value - self.entry_value - cfg.commission(self.entry_value)
                         - cfg.commission(exit_value) - financing)
        before = exit_value - self.entry_value - self.entry_commission - self.entry_tax - financing
        return float(before - self.exit_costs(exit_value))


def _lower_kind(kind: str) -> str:
    """Eticheta tipului cu literă mică, în limba curentă (pentru ``i18n.deferred``: se reface în limba promptului)."""
    return kind_label(kind).lower()


def build_plan(
    instrument: InstrumentConfig,
    spot_quote: float,
    levels: TradeLevels | None,
    periods_per_year: int,
    *,
    capital: float | None = None,
    units: float | None = None,
    max_position_fraction: float = 1.0,
    risk_fraction: float = 0.01,
    price_label: str = "EUR",
    sized_by_risk: float | None = None,
    fx_rate: float = 1.0,
    margin_warning_level: float | None = None,
    dividend_tax_rate: float = 0.0,
    notional: float | None = None,
    dividend_events: tuple[tuple[int, float], ...] = (),
    sizing_basis: str | None = None,
    allocation: float | None = None,
    quote_unit: float = 1.0,
) -> tuple[ExecutionPlan | None, list[str]]:
    """Planul de execuție. ``levels`` sunt în moneda utilizatorului (aceeași unitate ca ``spot_quote × price_scale``);
    ``fx_rate`` = EUR pentru 1 unitate din moneda instrumentului (dimensionarea și sumele sunt în EUR).

    ``quote_unit`` (misiunea 22, E5) = unitatea principală a monedei pentru 1 unitate a prețului (0,01 = prețuri în
    pence fără ``--price-scale 0.01``): valoarea poziției se compară cu ``min_trade_value`` (dată de broker în GBP) în
    aceeași unitate. Nu schimbă nimic altceva.

    Fără ``units``: ``notional`` (EUR, expunerea dată explicit) are prioritate; altfel, cu stop, poziția e dimensionată
    după risc (``risk_fraction`` din capital pierdut la stop, intrare = prețul de start, plafon capital ×
    ``max_position_fraction`` × levier); fără stop, un CFD primește o expunere CONSERVATOARE de capital ×
    ``max_position_fraction`` (fără levier; misiunea 4 — înainte: expunerea maximă permisă de levier, marjă ~100% din
    capital), cu avertisment, iar acțiunile / ETF-urile tot capitalul permis. Fără ``capital`` se folosește
    :data:`NOMINAL_CAPITAL` (cont exemplu). ``sized_by_risk`` = riscul cu care au fost calculate ``units`` date din afară.
    """
    warnings: list[str] = []
    spot = spot_quote * instrument.scale
    nominal = capital is None
    base = NOMINAL_CAPITAL if nominal else float(capital)
    lv = levels or TradeLevels()
    basis = "risk" if sized_by_risk is not None else "explicit"
    if units is None and notional is None and allocation is not None:
        if not (math.isfinite(allocation) and 0 < allocation <= 1):
            raise ValueError(_t("instrument.build_plan.alocarea_trebuie_sa", allocation=allocation))
        notional = base * allocation
    self_sized = units is None  # cantitatea calculată aici (nu dată din afară) → plafonată la capital
    if units is None and notional is not None:
        if not (math.isfinite(notional) and notional > 0):
            raise ValueError(_t("instrument.build_plan.expunerea_notional_trebu", notional=notional))
        lot = instrument.lot_size
        units = math.floor(notional / (spot * fx_rate) / lot + 1e-9) * lot
        basis, sized_by_risk = "explicit", None
    if units is None:
        lot = instrument.lot_size
        if lv.stop is not None and lv.stop < spot:  # dimensionare după risc, nu tot capitalul (în EUR)
            sized = size_position(base, TradeLevels(entry=spot * fx_rate, stop=lv.stop * fx_rate), risk_fraction,
                                  max_position_fraction, lot, instrument.effective_leverage)
            units, sized_by_risk = sized.shares, risk_fraction
            basis = "risk"
            warnings += list(sized.warnings)
        elif not instrument.is_cfd:  # acțiuni / ETF fără stop: nu tot contul implicit (misiunea 5, 2.4)
            warnings.append(
                _t("instrument.build_plan.fara_stop_nu", no_allocation_prefix=_t("alerts.match.allocation"),
                   lower=i18n.deferred(_lower_kind, instrument.kind), hint=hint("no_allocation")))
            return None, warnings
        else:
            value = base * max_position_fraction  # fără levier: CFD-ul nu mai ia implicit expunerea maximă
            units = math.floor(value / (spot * fx_rate * (1 + instrument.spread_entry / 2)) / lot + 1e-9) * lot
            basis = "conservative"
            if instrument.is_cfd:
                exposure = units * spot * fx_rate
                lev_max = base * max_position_fraction * instrument.effective_leverage
                warnings.append(
                    _t("instrument.build_plan.un_cfd_nu", no_stop_prefix=_t("alerts.match.no_stop"),
                       exposure=dcur.money(exposure), p1=dcur.money(exposure / instrument.effective_leverage),
                       p2=exposure / instrument.effective_leverage / base * 100, lev_max=dcur.money(lev_max),
                       hint=hint("cfd_no_stop"), cur=dcur.CUR))
    if self_sized and units > 0:  # totalul plătit la intrare ≤ capital (× plafonul poziției), rotunjit în jos la lot
        budget = base * max_position_fraction
        afford = max_affordable_units(instrument, spot * fx_rate, budget, instrument.lot_size)
        if units > afford + 1e-12:
            risk_eur = afford * (spot - lv.stop) * fx_rate if lv.stop is not None and lv.stop < spot else None
            warnings.append(capital_limited_notice(instrument, units, afford, spot * fx_rate, budget, base, risk_eur,
                                                   sized_by_risk))
            units = afford
    if units <= 0:
        # misiunea 36 (E8): cu o expunere dată sub prețul unei unități cauza e expunerea, nu riscul / capitalul
        below = notional is not None and math.floor(notional / (spot * fx_rate) / instrument.lot_size + 1e-9) <= 0
        warnings.append(_t("instrument.build_plan.zero_units_exposure" if below
                           else "instrument.build_plan.pozitia_calculata_este"))
        return None, warnings
    value_major = units * spot * quote_unit  # misiunea 22 (E5): în GBP și la prețurile în pence
    if instrument.min_trade_value is not None and value_major < instrument.min_trade_value:
        warnings.append(_t("instrument.build_plan.valoarea_pozitiei_e", p1=value_major,
                           min_trade_value=instrument.min_trade_value))
    plan = ExecutionPlan(
        instrument=instrument, capital=base, units=float(units), spot=spot,
        target_ratio=None if lv.target is None else lv.target / spot,
        stop_ratio=None if lv.stop is None else lv.stop / spot,
        periods_per_year=periods_per_year, nominal_capital=nominal, risk_fraction=sized_by_risk,
        price_label=price_label, fx_rate=fx_rate,
        margin_warning_level=margin_warning_level if instrument.is_cfd else None,
        dividend_tax_rate=dividend_tax_rate, dividend_events=tuple(dividend_events),
        sizing_basis=sizing_basis or basis,
    )
    return plan, warnings


def execute_paths(ratio: np.ndarray, plan: ExecutionPlan, horizon_steps: Mapping[str, int],
                  touch: Mapping[str, np.ndarray | None] | None = None) -> dict[str, dict[str, np.ndarray]]:
    """Execută poziția pe fiecare traiectorie — aceeași logică pentru CFD, acțiuni și ETF.

    Args:
        ratio: ``(n, T)`` preț / preț de start la închiderile 1..T.
        plan: Poziția și instrumentul.
        horizon_steps: ``{orizont: pași}``.
        touch: ``None`` = ținta/stopul verificate doar pe închideri (ieșire la închidere, gap plătit). Altfel modul
            intraday: ``{"target", "stop"}`` = ``(n, T)`` booleene „nivel atins în pasul t” (la închidere sau între
            închideri) și opțional ``{"target_exit", "stop_exit"}`` = prețul de ieșire (raport) în acel pas — implicit
            exact nivelul; rejucarea istorică și bootstrap-ul cu excursii eșantionate dau Open-ul când bara deschide
            dincolo de nivel. Stopul are prioritate
            când ambele sunt atinse în același pas (conservator); închiderea forțată CFD (verificată la închidere și,
            cu ``closeout_u`` / ``low``, între închideri) contează doar dacă în acel pas nu s-a atins un nivel — în afara
            pragului egal cu levierul (:func:`closeout_kind`), care închide la începutul pasului.
            ``"close_levels": True`` (misiunea 38, E8: grila unei analize fără niveluri) = ținta/stopul doar pe închideri,
            ca la ``None``, dar închiderea forțată și între închideri (înaintea nivelului din același pas).

    Returns:
        ``{orizont: {"net_return", "pnl", "exit_code", "exit_ratio", "financing", "bars_held"}}`` (per traiectorie;
        randamentul net e pe capitalul contului; ``financing`` în EUR; ``bars_held`` = bare până la ieșire, 1..pași).
    """
    cfg = plan.instrument
    n, T = ratio.shape
    s_in = cfg.spread_entry / 2
    s_out, s_stress = cfg.spread_exit / 2, cfg.spread_stress / 2
    notional = plan.notional
    entry_value = plan.entry_value
    entry_commission = plan.entry_commission
    entry_tax = plan.entry_tax

    events = np.zeros((n, T), dtype=bool)
    none = np.zeros((n, T), dtype=bool)
    on_closes = touch is None or bool(touch.get("close_levels"))  # nivelurile doar pe închideri
    if on_closes:
        hit_t = ratio >= plan.target_ratio if plan.target_ratio is not None else none
        hit_s = ratio <= plan.stop_ratio if plan.stop_ratio is not None else none
    else:
        hit_t = touch.get("target") if plan.target_ratio is not None and touch.get("target") is not None else none
        hit_s = touch.get("stop") if plan.stop_ratio is not None and touch.get("stop") is not None else none
        hit_t, hit_s = hit_t[:, :T], hit_s[:, :T]  # type: ignore[index]
    events |= hit_t | hit_s
    # finanțare plătită dacă ieșim la închiderea j (0-based): nopțile de la închiderile 0..j (prețul curent la fiecare)
    if cfg.is_cfd and plan.daily_financing != 0:
        overnight = np.cumsum(np.hstack([np.ones((n, 1)), ratio[:, :-1]]), axis=1)
        financing = plan.daily_financing * notional * overnight
    else:
        financing = np.zeros((n, T))
    if plan.dividend_events:  # la data ex-dividend: doar pozițiile încă deschise în acea zi plătesc reținerea
        step = np.zeros(T)
        for bar, per_unit in plan.dividend_events:
            if 1 <= bar <= T:
                step[bar - 1] += per_unit * plan.units
        div_tax = np.broadcast_to(np.cumsum(step), (n, T))
    elif plan.dividend_tax_rate:  # fără date ex-dividend: pe valoarea fiecărei închideri, uniform pe an
        div_tax = plan.dividend_tax_rate / plan.periods_per_year * notional * np.cumsum(ratio, axis=1)
    else:
        div_tax = None
    first_warn = warn_at_start = None
    co_exit = None  # închiderea forțată intraday: prețul ieșirii (raport) — bariera, sau Open-ul la gap
    if cfg.is_cfd:
        # equity = partea fixă (capital − costuri de intrare − swap − reținerea pe dividend) + valoarea × (raport − 1)
        fixed = plan.capital - (notional * s_in + entry_commission + entry_tax) - financing - (
            div_tax if div_tax is not None else 0.0)
        equity = fixed + notional * (ratio - 1)
        margin = notional * ratio / cfg.effective_leverage

        def at_closes(level: float) -> np.ndarray:
            if _margin_slope(level, cfg.effective_leverage) == 0.0:  # nu depinde de preț: fără diferența a două numere egale
                return np.broadcast_to(fixed - notional <= MARGIN_REST * notional, ratio.shape).copy()
            return equity <= level * margin

        closeout = at_closes(cfg.closeout_level)
        if _reached_at_entry(plan, cfg.closeout_level):  # misiunea 39 (E1): închisă în prima bară
            closeout[:, 0] = True
        intraday_hit = _margin_barrier_touch(touch, ratio, notional, fixed, cfg.effective_leverage)
        if intraday_hit is not None:
            hit, x_co = intraday_hit(cfg.closeout_level, _reached_at_entry(plan, cfg.closeout_level))
            closeout = closeout | hit
            opens = touch.get("open") if touch is not None else None
            co_exit = np.maximum(x_co, 0.0) if opens is None else np.where(opens <= x_co, opens, x_co)
        events |= closeout
        if plan.margin_warning_level:  # doar informativ: prima închidere cu equity ≤ nivelul de avertizare × marja
            warn = at_closes(plan.margin_warning_level)
            if intraday_hit is not None:  # aceeași uniformă / același Low: orice închidere forțată e și avertizată
                warn = warn | intraday_hit(plan.margin_warning_level)[0]
            warn_at_start = _reached_at_step_start(plan, ratio, fixed, touch)
            first_warn = np.where(warn.any(axis=1), warn.argmax(axis=1), T)
            if _reached_at_entry(plan, plan.margin_warning_level):  # avertizată înaintea primei bare
                first_warn = np.full(n, -1)
    else:
        closeout = np.zeros((n, T), dtype=bool)  # acțiuni/ETF: nicio închidere forțată, oricât ar scădea

    first = np.where(events.any(axis=1), events.argmax(axis=1), T)
    rows = np.arange(n)
    out: dict[str, dict[str, np.ndarray]] = {}
    for label, steps in horizon_steps.items():
        exited = first < steps
        col = np.where(exited, first, steps - 1)
        mid = ratio[rows, col]
        code = np.full(n, EXIT_HORIZON, dtype=np.int8)
        if on_closes:
            code[exited & hit_t[rows, col]] = EXIT_TARGET
            code[exited & hit_s[rows, col]] = EXIT_STOP
            code[exited & closeout[rows, col]] = EXIT_CLOSEOUT  # forțată are prioritate la aceeași închidere
            if co_exit is not None:  # verificată și între închideri: la barieră (la Open, dacă bara deschide sub ea)
                mid = np.where(code == EXIT_CLOSEOUT, co_exit[rows, col], mid)
        else:  # intraday: nivelul atins în timpul pasului se numără înaintea închiderii forțate din același pas
            at_t, at_s = exited & hit_t[rows, col], exited & hit_s[rows, col]
            code[at_t] = EXIT_TARGET
            code[at_s] = EXIT_STOP  # același pas → stop (conservator)
            first_at = exited & ~at_t & ~at_s
            if cfg.is_cfd and closeout_kind(plan) is not None:  # prag = levier: la ÎNCEPUTUL pasului, înaintea nivelului
                first_at = exited
            code[first_at & closeout[rows, col]] = EXIT_CLOSEOUT
            if co_exit is not None:  # închiderea forțată intraday: la barieră (la Open, dacă bara deschide sub ea)
                mid = np.where(code == EXIT_CLOSEOUT, co_exit[rows, col], mid)
            t_exit = touch.get("target_exit")
            s_exit = touch.get("stop_exit")
            if plan.target_ratio is not None:  # fără nivel (doar închiderea forțată intraday): nimic de înlocuit
                mid = np.where(code == EXIT_TARGET,
                               plan.target_ratio if t_exit is None else t_exit[rows, col], mid)  # type: ignore[index]
            if plan.stop_ratio is not None:
                mid = np.where(code == EXIT_STOP, plan.stop_ratio if s_exit is None else s_exit[rows, col], mid)  # type: ignore[index]
        fin = financing[rows, col]
        if s_stress != s_out:  # ieșirile la stop / închidere forțată plătesc spread-ul de stres
            stressed = (code == EXIT_STOP) | (code == EXIT_CLOSEOUT)
            s_exit = np.where(stressed, s_stress, s_out)
        else:
            s_exit = s_out
        exit_value = notional * mid * (1 - s_exit)
        div_c = div_tax[rows, col] if div_tax is not None else 0.0
        if cfg.commission_threshold_eur is None and not cfg.taxes and not cfg.has_fx_fee:
            pnl = exit_value - entry_value - entry_commission - cfg.commission(exit_value) - fin - div_c
        else:
            before = exit_value - entry_value - entry_commission - entry_tax - fin - div_c
            pnl = before - plan.exit_costs(exit_value)
        out[label] = {"net_return": pnl / plan.capital, "pnl": pnl, "exit_code": code, "exit_ratio": mid,
                      "financing": fin, "bars_held": (col + 1).astype(np.int32),
                      # rezultatul brut la prețul de ieșire (fără costuri) și spread-ul plătit (intrare + ieșire)
                      "gross": notional * (mid - 1.0), "cost_spread": notional * s_in + notional * mid * s_exit,
                      "dividend_tax": np.broadcast_to(np.asarray(div_c, dtype=float), (n,)).copy()}
        if first_warn is not None:  # avertizarea văzută până la ieșire (la închiderea ieșirii doar dacă nivelul
            # țintei/stopului nu a fost atins în timpul pasului, ca la închiderea forțată)
            at_exit = first_warn == col
            if not on_closes:
                before_level = (code != EXIT_TARGET) & (code != EXIT_STOP)
                if warn_at_start is not None:  # avertizare cel puțin egală cu levierul, atinsă la începutul pasului
                    before_level |= warn_at_start[rows, col]
                at_exit &= before_level
            out[label]["margin_warned"] = (first_warn < col) | at_exit
    return out


#: Toleranța relativă a egalității prag = levier (:func:`_margin_slope`).
MARGIN_TOL = 1e-12
#: Rezerva peste pragul de marjă sub care pragul e tratat ca atins (fracție din valoarea poziției): la levier 1 e restul
#: rotunjirii cantității (platforma arată deja 100,00%); la levier mai mare poate fi și o marjă aleasă chiar sub capital —
#: textele spun suma, nu o cauză (misiunea 40, revizuirea E2).
MARGIN_REST = 1e-4
#: Rezerva peste prag de la care textele o spun cu suma ei (afișată cu 2 zecimale); sub ea, „nu trece de prag”.
RESERVE_SHOWN = 0.005


def _margin_slope(level: float, leverage: float) -> float:
    """``k = 1 − prag / levier``: pragul „equity ≤ prag × marja curentă” e atins când ``N·k·r ≤ N − F`` (``F`` = partea fixă
    a equity-ului, ``N`` = valoarea poziției, ``r`` = preț / preț de start). ``k > 0``: barieră de JOS; ``0.0`` (prag = levier):
    NU depinde de preț, îl ating doar costurile; ``k < 0`` (avertizare peste levier): barieră de SUS — marja cerută crește
    mai repede decât equity-ul (misiunea 39, E1)."""
    k = 1.0 - level / leverage
    return k if abs(k) > MARGIN_TOL else 0.0


def _reached_at_entry(plan: "ExecutionPlan", level: float | None) -> bool:
    """Un prag atins deja la intrare (equity după costurile de intrare ≤ prag × marja inițială + MARGIN_REST × valoarea), la
    orice levier (misiunea 40, E2; înainte doar la un prag cel puțin egal cu levierul, misiunea 39)."""
    lev = plan.instrument.effective_leverage
    if not level:
        return False
    return plan.capital - plan.entry_cost <= level * plan.notional / lev + MARGIN_REST * plan.notional


def closeout_kind(plan: "ExecutionPlan") -> str | None:
    """„entry” = pragul de închidere forțată e atins deja la intrare, la orice levier (misiunea 40, E2): poziția se închide
    în prima bară; „costs” = pragul e egal cu levierul (100% la levier 1), deci nu depinde de preț și îl ating costurile;
    ``None`` = pragul are un preț (sub levier) și nu e atins la intrare."""
    cfg = plan.instrument
    if not cfg.is_cfd:
        return None
    try:
        reached = _reached_at_entry(plan, cfg.closeout_level)
    except AttributeError:  # dublurile din teste fără capital / costuri: ca înainte, doar pragul
        reached = False
    if reached:
        return "entry"
    return None if _margin_slope(cfg.closeout_level, cfg.effective_leverage) > 0 else "costs"


def at_leverage(plan: "ExecutionPlan") -> bool:
    """Pragul de închidere forțată e cel puțin egal cu levierul (misiunea 39): nu are un preț de jos."""
    cfg = plan.instrument
    return cfg.is_cfd and _margin_slope(cfg.closeout_level, cfg.effective_leverage) <= 0


def closeout_at_entry_text(plan: "ExecutionPlan | None") -> str | None:
    """Misiunea 40 (E2): avertismentul care blochează decizia când pragul de închidere forțată e atins deja la intrare
    (la orice levier); ``None`` altfel."""
    if plan is None or not plan.instrument.is_cfd or closeout_kind(plan) != "entry":
        return None
    cfg = plan.instrument
    equity = plan.capital - plan.entry_cost
    required = cfg.closeout_level * plan.notional / cfg.effective_leverage
    if equity - required >= RESERVE_SHOWN:  # o rezervă afișată (sub :data:`MARGIN_REST` din valoarea poziției)
        return _t("instrument.closeout_at_entry_rest", reserve=dcur.money(equity - required),
                  required=dcur.money(required), p1=cfg.closeout_level * 100, tol=MARGIN_REST * 100, cur=dcur.CUR)
    return _t("instrument.closeout_at_entry", equity=dcur.money(equity), required=dcur.money(required),
              p1=cfg.closeout_level * 100, cur=dcur.CUR)


def _reached_at_step_start(plan: "ExecutionPlan", ratio: np.ndarray, fixed: np.ndarray,
                           touch: Mapping[str, np.ndarray | None] | None) -> np.ndarray | None:
    """Avertizarea cel puțin egală cu levierul, atinsă la ÎNCEPUTUL pasului (costurile nopții, închiderea anterioară sau
    Open-ul peste barieră), deci înaintea unui nivel din același pas; ``None`` sub levier."""
    level, lev = plan.margin_warning_level, plan.instrument.effective_leverage
    if not level or (k := _margin_slope(level, lev)) > 0:
        return None
    reserve = np.broadcast_to(fixed - plan.notional, ratio.shape)
    if k == 0.0:
        return reserve <= MARGIN_REST * plan.notional
    x = reserve / (plan.notional * -k)
    start = np.hstack([np.ones((ratio.shape[0], 1)), ratio[:, :-1]])
    opens = touch.get("open") if touch is not None else None
    reached = (x <= 0) | (start >= x)
    return reached if opens is None else reached | (opens[:, :ratio.shape[1]] >= x)


def _margin_barrier_touch(touch: Mapping[str, np.ndarray | None] | None, ratio: np.ndarray, notional: float,
                          fixed: np.ndarray, leverage: float):  # type: ignore[no-untyped-def]
    """Atingerea între închideri a pragului de marjă (``None`` = doar pe închideri, ca înainte).

    Pragul „equity ≤ nivel × marja curentă” e, la partea fixă a equity-ului de la închiderea pasului, o barieră de preț
    x* = (valoare − parte fixă) / (valoare × (1 − nivel / levier)) (raport față de prețul de start). Simulare
    (``closeout_u`` + ``var``): corecția podului brownian între două închideri, P = exp(−2·a·c/σ²), aceeași formulă ca la
    stop (``simulation.bridge_touch``); rejucare (``low``): Low-ul real al barei ≤ x*. Întoarce ``f(nivel) → (atins,
    x*)``. Un prag cel puțin egal cu levierul nu e o barieră de jos (:func:`_margin_slope`): al doilea tablou e atunci
    prețul de la începutul pasului (închiderea anterioară; +inf pe bare, deci ieșirea la Open)."""
    if touch is None or (touch.get("closeout_u") is None and touch.get("low") is None):
        return None
    n, T = ratio.shape
    u, low = touch.get("closeout_u"), touch.get("low")
    if u is not None:
        var = touch.get("var")
        var = var[:, :T] if var is not None and not np.isscalar(var) else var  # type: ignore[index]
        log_r = np.log(ratio)
        prev_r = np.hstack([np.zeros((n, 1)), log_r[:, :-1]])
        from simulation import u_below_exp  # local: ``simulation`` importă risk_engine (quantstats)

    def not_below(k: float) -> tuple[np.ndarray, np.ndarray]:
        prev = np.hstack([np.ones((n, 1)), ratio[:, :-1]])
        start = prev if u is not None or touch.get("open") is None else np.full_like(ratio, np.inf)
        reserve = np.broadcast_to(fixed - notional, ratio.shape)  # equity-ul rămas peste valoarea poziției
        if k == 0.0:
            return reserve <= MARGIN_REST * notional, start
        x = reserve / (notional * -k)  # atins la raport ≥ x (≤ 0: la orice preț)
        beyond = (x <= 0) | (prev >= x)
        if u is None:  # pe bare: bariera de sus e atinsă de High (Open-ul e cel mult High-ul)
            high = touch.get("high")
            return (beyond if high is None else beyond | (high[:, :T] >= x)), start
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            b = np.log(np.maximum(x, 1e-300))
            a_d, c_d = b - prev_r, b - log_r
            p = a_d * -2.0 * c_d / var
            below = u_below_exp(u[:, :T], p)  # type: ignore[index]
        return beyond | ((a_d > 0) & (c_d > 0) & below), start

    def hit(level: float, at_entry: bool = False) -> tuple[np.ndarray, np.ndarray]:
        k = _margin_slope(level, leverage)
        if k <= 0.0:
            return not_below(k)
        if at_entry:  # misiunea 40 (E2): atins la intrare — la începutul primei bare, ca la levier 1 (``not_below``)
            touched, barrier = below_barrier(level, k)
            prev = np.hstack([np.ones((n, 1)), ratio[:, :-1]])
            start = prev if u is not None or touch.get("open") is None else np.full_like(ratio, np.inf)
            touched, barrier = touched.copy(), np.array(barrier, dtype=float, copy=True)
            touched[:, 0], barrier[:, 0] = True, start[:, 0]
            return touched, barrier
        return below_barrier(level, k)

    def below_barrier(level: float, k: float) -> tuple[np.ndarray, np.ndarray]:
        x = (notional - fixed) / (notional * k)
        if np.shape(x) != ratio.shape:  # ``fixed`` are deja forma (n, T) când există finanțare (zerouri sau swap)
            x = x * np.ones_like(ratio)
        if u is None:
            return low[:, :T] <= x, x  # type: ignore[index]
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            b = np.log(np.maximum(x, 1e-300))
            a_d, c_d = prev_r - b, log_r - b
            inside = (a_d > 0) & (c_d > 0) & (x > 0)
            p = np.multiply(a_d, -2.0)  # = -2.0 * a_d * c_d / var, aceeași ordine a operațiilor, într-un tablou
            p *= c_d
            p /= var
            below = u_below_exp(u[:, :T], p)  # = u < exp(p), exponențiala doar unde poate decide  # type: ignore[index]
        # în afara podului P = 0 și u ≥ 0 nu e niciodată < 0: masca dă același rezultat ca ``where(..., 0.0)``
        return inside & below, x

    return hit


def make_path_hook(plan: ExecutionPlan):  # type: ignore[no-untyped-def]
    """``PathHook`` pentru ``Simulator.run`` (vezi ``simulation.PathHook``); în modul intraday primește ``touch``."""
    return lambda ratio, horizon_steps, touch=None: execute_paths(ratio, plan, horizon_steps, touch)


# --------------------------------------------------------------------------- #
# Rezultate agregate
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ExecutionStats:
    """Un model la un orizont, după costuri (randamente pe capital; sume în EUR)."""

    net_p5: float
    net_median: float
    net_p95: float
    net_mean: float
    prob_net_loss: float
    prob_exit_target: float
    prob_exit_stop: float
    prob_closeout: float | None
    mean_financing: float | None
    prob_loss_beyond_plan: float | None
    mean_stop_slippage: float | None
    prob_loss_beyond_severe: float | None = None  # pierdere > SEVERE_GAP × pierderea planificată la stop
    ev_eur: float | None = None  # valoarea așteptată netă per tranzacție (media P&L-ului pe traiectorii), EUR
    ev_r: float | None = None  # aceeași, în unități R (R = pierderea planificată la stop, cu costuri)
    mean_bars_held: float | None = None  # durata medie în poziție (bare până la ieșire sau la orizont)
    prob_margin_warning: float | None = None  # CFD cu nivel de avertizare: equity ≤ nivel × marjă pe parcurs
    # baza EV (misiunea 4): EV = Σ P(rezultat) · P&L mediu(rezultat) = brut mediu − costurile medii
    prob_exit_horizon: float | None = None  # expirare la orizont, fără niciun nivel și fără închidere forțată
    mean_pnl_target: float | None = None  # P&L net mediu al ieșirilor la țintă (None fără astfel de ieșiri)
    mean_pnl_stop: float | None = None
    mean_pnl_horizon: float | None = None
    mean_pnl_closeout: float | None = None
    mean_gross: float | None = None  # rezultatul brut mediu (la prețul de ieșire, fără costuri)
    mean_cost_spread: float | None = None  # spread-ul mediu plătit (intrare + ieșire)
    mean_cost_other: float | None = None  # comisioane, taxe, conversie valutară și taxa pe dividend, medii
    mean_dividend_tax: float | None = None  # taxa pe dividend reținută (parte din ``mean_cost_other``), medie
    ev_se: float | None = None  # eroarea Monte Carlo a EV (deviația standard a P&L-ului / √n)
    mean_exit_value: float | None = None  # valoarea poziției la prețul de ieșire, fără costuri (EUR), medie
    gross_se: float | None = None  # eroarea Monte Carlo a rezultatului brut mediu (martorul GBM, misiunea 5)

    @property
    def ev_pct(self) -> float:
        """Valoarea așteptată netă ca fracție din capital (= media randamentului net)."""
        return self.net_mean


@dataclass(frozen=True)
class Threshold:
    """Pragul de echilibru pentru P(țintă înainte de stop) dacă fiecare tranzacție se încheie la țintă sau la stop.

    ``gross`` = 1/(1+R), R = (țintă − start)/(start − stop); ``net`` = L/(W+L) cu W = câștigul net la ieșirea exact la
    țintă și L = pierderea netă la ieșirea exact la stop (spread, comisioane; fără finanțarea CFD, care îl crește în
    timp). Expirările (niciun nivel atins) nu intră în prag; ele apar în valoarea așteptată.
    """

    reward_risk: float
    gross: float
    net: float
    win_eur: float
    loss_eur: float


def outcome_threshold(s: ExecutionStats) -> float | None:
    """Pragul de echilibru din ieșirile simulate, cu aceleași costuri ca EV: p_BE = L̄ / (W̄ + L̄), W̄ / L̄ = P&L-ul net
    mediu al ieșirilor la țintă / stop (cu swap-ul acumulat până la ieșire). ``None`` fără ieșiri la țintă sau la stop."""
    if s.mean_pnl_target is None or s.mean_pnl_stop is None:
        return None
    win, loss = s.mean_pnl_target, -s.mean_pnl_stop
    if win <= 0:
        return 1.0  # nici ieșirea la țintă nu câștigă după costuri
    if loss <= 0:
        return 0.0
    return loss / (win + loss)


def breakeven_threshold(plan: ExecutionPlan) -> Threshold | None:
    """Pragul pentru planul dat (``None`` fără țintă și stop sau cu niveluri de partea greșită a prețului)."""
    tr, sr = plan.target_ratio, plan.stop_ratio
    if tr is None or sr is None or not (tr > 1 > sr):
        return None
    reward_risk = (tr - 1) / (1 - sr)
    win, loss = plan.pnl_at(tr), -plan.pnl_at(sr, stress=True)
    net = 1.0 if win <= 0 else loss / (win + loss)
    return Threshold(reward_risk, 1 / (1 + reward_risk), net, win, loss)


@dataclass(frozen=True)
class ExecutionReport:
    """Tot ce arată secțiunea „Costuri” din raport și prompt."""

    plan: ExecutionPlan
    stats: dict[str, dict[str, ExecutionStats]]
    break_even_pct: float
    break_even_by_horizon: dict[str, float]
    planned_loss_at_stop: float | None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def instrument(self) -> InstrumentConfig:
        return self.plan.instrument

    @property
    def threshold(self) -> Threshold | None:
        return breakeven_threshold(self.plan)

    def threshold_at(self, horizon: str) -> float | None:
        """Pragul de echilibru la ``horizon`` cu aceleași costuri ca EV (:func:`outcome_threshold`), mediana modelelor."""
        vals = [outcome_threshold(s[horizon]) for s in self.stats.values() if horizon in s]
        vals = [v for v in vals if v is not None]
        return float(np.median(vals)) if vals else None

    def cost_move(self, horizon: str) -> float | None:
        """Mișcarea de preț care acoperă costurile medii ale EV la ``horizon`` (:func:`cost_move`); la CFD e chiar
        :attr:`break_even_by_horizon` (misiunea 12.4: o singură cifră pentru „break-even cu finanțarea”)."""
        return cost_move(self.plan, self.stats, horizon)

    def median_over_models(self, horizon: str, attr: str) -> float | None:
        """Mediana modelelor — convenția tuturor cifrelor agregate din rapoarte, prompt, aplicație și scanare."""
        vals = [getattr(s[horizon], attr) for s in self.stats.values() if horizon in s]
        vals = [v for v in vals if v is not None]
        return float(np.median(vals)) if vals else None


def break_even_ratio(plan: ExecutionPlan, bars_held: int = 0) -> float:
    """Prețul de ieșire (ca multiplu al prețului de start) la care PnL-ul net este 0, după costuri."""
    lo, hi = 0.5, 3.0
    if plan.pnl_at(lo, bars_held) > 0:
        return lo
    for _ in range(80):  # PnL crește strict cu prețul de ieșire: bisecție
        mid = (lo + hi) / 2
        if plan.pnl_at(mid, bars_held) < 0:
            lo = mid
        else:
            hi = mid
    return hi


def cost_move(plan: ExecutionPlan, stats: Mapping[str, Mapping[str, ExecutionStats]], horizon: str) -> float | None:
    """Mișcarea de preț care acoperă costurile medii ale EV la ``horizon`` (misiunea 12.3): (spread + swap /
    finanțare + alte costuri) / valoarea poziției, fiecare termen = mediana modelelor, exact coloanele „Baza
    calculului” (alte costuri = comisioane, taxe, conversie și reținerea pe dividend). Spre deosebire de
    :attr:`ExecutionReport.break_even_pct` (doar intrarea și ieșirea), conține tot ce scade EV-ul. Din misiunea 12.4
    e și break-even-ul „cu finanțarea pe orizont” al CFD-urilor (înainte: finanțarea la preț constant, fără reținerea
    pe dividend — a doua cifră pentru aceeași idee)."""
    if plan.notional <= 0:
        return None
    parts = []
    for attr in ("mean_cost_spread", "mean_financing", "mean_cost_other"):
        vals = [getattr(s[horizon], attr) for s in stats.values() if horizon in s]
        vals = [v for v in vals if v is not None]
        parts.append(float(np.median(vals)) if vals else None)
    if all(p is None for p in parts):
        return None
    return sum(p or 0.0 for p in parts) / plan.notional


def summarize_execution(models: Mapping[str, Any], plan: ExecutionPlan, horizon_steps: Mapping[str, int],
                        warnings: Sequence[str] = ()) -> ExecutionReport:
    """Agregă ``ModelResult.path_outputs`` (din :func:`execute_paths`) pe model și orizont."""
    cfg = plan.instrument
    planned = None if plan.stop_ratio is None else -plan.pnl_at(plan.stop_ratio, stress=True)  # ieșire exact la stop
    stats: dict[str, dict[str, ExecutionStats]] = {}
    for name, model in models.items():
        stats[name] = {}
        for label, arr in model.path_outputs.items():
            net, code, pnl = arr["net_return"], arr["exit_code"], arr["pnl"]
            at_stop = code == EXIT_STOP

            def cond_mean(mask: np.ndarray) -> float | None:
                return float(pnl[mask].mean()) if mask.any() else None

            gross = arr.get("gross")
            spread = arr.get("cost_spread")
            fin = arr["financing"]
            stats[name][label] = ExecutionStats(
                net_p5=float(np.percentile(net, 5)),
                net_median=float(np.median(net)),
                net_p95=float(np.percentile(net, 95)),
                net_mean=float(net.mean()),
                prob_net_loss=float((net < 0).mean()),
                prob_exit_target=float((code == EXIT_TARGET).mean()),
                prob_exit_stop=float(at_stop.mean()),
                prob_closeout=float((code == EXIT_CLOSEOUT).mean()) if cfg.is_cfd else None,
                mean_financing=float(arr["financing"].mean()) if cfg.is_cfd else None,
                # pierdere peste cea planificată la stop (gap peste stop; la CFD și finanțarea acumulată)
                # pe închideri zilnice aproape orice ieșire la stop trece puțin de nivel; „sever” = gap real
                prob_loss_beyond_plan=None if planned is None else float((-pnl > planned * (1 + 1e-9) + 1e-9).mean()),
                prob_loss_beyond_severe=None if planned is None else float((-pnl > SEVERE_GAP * planned).mean()),
                mean_stop_slippage=(float((plan.stop_ratio - arr["exit_ratio"][at_stop]).mean())
                                    if planned is not None and at_stop.any() else None),
                ev_eur=float(pnl.mean()),
                ev_r=float(pnl.mean() / planned) if planned else None,
                mean_bars_held=float(arr["bars_held"].mean()) if "bars_held" in arr else None,
                prob_margin_warning=float(arr["margin_warned"].mean()) if "margin_warned" in arr else None,
                prob_exit_horizon=float((code == EXIT_HORIZON).mean()),
                mean_pnl_target=cond_mean(code == EXIT_TARGET),
                mean_pnl_stop=cond_mean(at_stop),
                mean_pnl_horizon=cond_mean(code == EXIT_HORIZON),
                mean_pnl_closeout=cond_mean(code == EXIT_CLOSEOUT),
                mean_gross=float(gross.mean()) if gross is not None else None,
                mean_cost_spread=float(spread.mean()) if spread is not None else None,
                mean_cost_other=(float((gross - pnl - spread - fin).mean())
                                 if gross is not None and spread is not None else None),
                ev_se=float(pnl.std(ddof=1) / np.sqrt(pnl.size)) if pnl.size > 1 else None,
                mean_dividend_tax=float(arr["dividend_tax"].mean()) if "dividend_tax" in arr else None,
                mean_exit_value=plan.notional + float(gross.mean()) if gross is not None else None,
                gross_se=(float(gross.std(ddof=1) / np.sqrt(gross.size)) if gross is not None and gross.size > 1
                          else None),
            )
    by_h = {label: m for label in horizon_steps if (m := cost_move(plan, stats, label)) is not None} if cfg.is_cfd else {}
    return ExecutionReport(plan, stats, break_even_ratio(plan) - 1, by_h, planned, tuple(warnings))


#: Peste această fracție din capital, marja inițială produce un avertisment la începutul analizei.
MARGIN_USE_WARNING = 0.30


def margin_use_notice(plan: ExecutionPlan | None) -> str | None:
    """Avertismentul „marja folosită > 30% din capital” (doar CFD)."""
    if plan is None or not plan.instrument.is_cfd or plan.capital <= 0:
        return None
    margin = plan.notional / plan.instrument.effective_leverage
    if margin / plan.capital <= MARGIN_USE_WARNING + 1e-12:
        return None
    args = dict(margin=dcur.money(margin), p1=margin / plan.capital * 100, capital=dcur.money(plan.capital),
                p2=MARGIN_USE_WARNING * 100, cur=dcur.CUR)
    ml = margin_levels(plan)
    co = ml.closeout_at.kind if ml is not None and ml.closeout_at is not None else None
    warn = ml.warning_at.kind if ml is not None and ml.warning_at is not None else None
    falls = ml is not None and ml.closeout_price is not None  # închiderea forțată are un preț de jos: o scădere o atinge
    if co is None and warn is None:
        return _t("instrument.margin_use_notice.marja_initiala_eur", **args)
    # misiunea 39 (E1): pragul e cel puțin egal cu levierul, deci nu îl atinge o scădere a prețului; cauza spune care prag
    # e atins și de ce — avertizarea e doar informativă, închiderea forțată încheie poziția
    if co == "entry":
        key = "entry" if at_leverage(plan) else "entry_price"  # misiunea 40 (E2): sub levier pragul ține de preț
    elif warn == "entry":
        key = "warn_entry_costs" if co == "costs" else "warn_entry_fall" if falls else "warn_entry"
    elif co == "costs":
        key = "costs_up" if warn == "up" else "costs"
    else:
        key = "up" if warn == "up" else "warn_costs"
    return _t("instrument.margin_use_notice.prag_la_levier", cause=_t(f"instrument.margin_use_notice.cause.{key}"), **args)


#: Constantele de text, în limba curentă la fiecare citire (``instrument.NO_STOP_PREFIX``; vezi ``i18n.lazy_texts``):
#: MARGIN_CAPITAL_NOTE = nota despre capital la CFD (nivelul de marjă se calculează pe soldul contului);
#: NO_STOP_PREFIX = începutul avertismentului pentru un CFD fără stop (sus în raport, prompt, consolă, aplicație);
#: NO_ALLOCATION_PREFIX = acțiuni / ETF fără stop și fără alocare: nu se dimensionează (misiunea 5, 2.4);
#: CAPITAL_LIMITED_PREFIX = cantitatea redusă ca totalul plătit la intrare să încapă în capital (misiunea 5, 2.2).
#: Prefixele sunt aceleași chei ca regulile din ``alerts`` (clasarea avertismentelor).
__getattr__ = lazy_texts(__name__, {
    "MARGIN_CAPITAL_NOTE": "instrument.margin_capital_note",
    "NO_STOP_PREFIX": "alerts.match.no_stop",
    "NO_ALLOCATION_PREFIX": "alerts.match.allocation",
    "CAPITAL_LIMITED_PREFIX": "alerts.match.capital_limited",
    "KIND_LABELS": lambda: {k: kind_label(k) for k in INSTRUMENT_KINDS},
    "SWAP_DAYS_LABELS": lambda: {d: swap_days_label(d) for d in SWAP_DAYS_PER_YEAR.values()},
})


def entry_cash(plan: "ExecutionPlan | None" = None, *, cfg: "InstrumentConfig | None" = None,
               units: float | None = None, spot_eur: float | None = None) -> float:
    """Ce plătește contul la intrare (EUR), pentru un plan sau pentru ``(cfg, units, spot_eur)``.

    Acțiuni / ETF: valoarea cu jumătatea de spread + comisionul + taxele locale la cumpărare (FTT, timbru) + taxa de
    conversie pe valoare. CFD: marja (valoarea / levier) + costurile de intrare (jumătatea de spread, comision, taxe)
    + conversia pe valoare, dacă brokerul o ia pe valoare.
    """
    if plan is not None:
        cfg, units, spot_eur = plan.instrument, plan.units, plan.spot * plan.fx_rate
    assert cfg is not None and units is not None and spot_eur is not None
    value = units * spot_eur
    with_spread = value * (1 + cfg.spread_entry / 2)
    commission = float(cfg.commission(with_spread, cfg.monthly_turnover_eur or 0.0)) if units > 0 else 0.0
    tax = float(cfg.tax(with_spread, "buy")) if units > 0 else 0.0
    fx = (cfg.fx_fee_pct or 0.0) * with_spread if cfg.has_fx_fee and cfg.fx_base == "value" else 0.0
    if cfg.is_cfd:
        return value / cfg.effective_leverage + value * cfg.spread_entry / 2 + commission + tax + fx
    return with_spread + commission + tax + fx


def max_affordable_units(cfg: "InstrumentConfig", spot_eur: float, budget: float, lot: float = 1.0) -> float:
    """Cea mai mare cantitate, multiplu de ``lot``, cu :func:`entry_cash` ≤ ``budget`` (căutare binară: costul crește
    cu cantitatea, inclusiv cu comision minim, plafoane lunare sau taxe pe trepte)."""
    if not (budget > 0 and spot_eur > 0 and lot > 0):
        return 0.0
    decimals = max(0, -int(math.floor(math.log10(lot)))) if lot < 1 else 0

    def units(k: int) -> float:
        return round(k * lot, decimals + 2)

    per_unit = spot_eur / (cfg.effective_leverage if cfg.is_cfd else 1.0)
    hi = int(math.floor(budget / per_unit / lot + 1e-9)) + 1
    if entry_cash(cfg=cfg, units=units(1), spot_eur=spot_eur) > budget:
        return 0.0
    lo = 1  # invariant: lo încape, hi nu (sau nu a fost verificat)
    while entry_cash(cfg=cfg, units=units(hi), spot_eur=spot_eur) <= budget:
        lo, hi = hi, hi * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if entry_cash(cfg=cfg, units=units(mid), spot_eur=spot_eur) <= budget:
            lo = mid
        else:
            hi = mid
    return units(lo)


def capital_limited_notice(cfg: "InstrumentConfig", requested: float, units: float, spot_eur: float, budget: float,
                           capital: float, risk_eur: float | None, risk_fraction: float | None) -> str:
    """„Limitat de capital: …” — cât cerea dimensionarea, cât încape, riscul efectiv asumat (EUR și % din cont)."""
    asked = entry_cash(cfg=cfg, units=requested, spot_eur=spot_eur)
    paid = entry_cash(cfg=cfg, units=units, spot_eur=spot_eur)
    what = (_t("instrument.capital_limited.marja_costurile_de") if cfg.is_cfd else
            _t("instrument.capital_limited.valoarea_spread_comision"))
    text = (_t("instrument.capital_limited.dimensionarea_cerea_adic",
               capital_limited_prefix=_t("alerts.match.capital_limited"),
               requested=format_quantity(requested, cfg), asked=dcur.money(asked), what=what,
               budget=dcur.money(budget), units=format_quantity(units, cfg), paid=dcur.money(paid), cur=dcur.CUR))
    if risk_eur is not None:
        planned = (_t("instrument.capital_limited.in_loc_de", p1=risk_fraction * 100) if risk_fraction is not None
                   else "")
        text += (_t("instrument.capital_limited.riscul_efectiv_asumat", risk_eur=dcur.money(risk_eur),
                    p1=risk_eur / capital * 100, planned=planned, cur=dcur.CUR))
    return text


@dataclass(frozen=True)
class MarginThreshold:
    """Un prag cel puțin egal cu levierul (:func:`_margin_slope` ≤ 0), deci fără un preț de jos: ``entry`` = atins deja la
    intrare (``equity`` ≤ ``required``); ``costs`` = nu depinde de preț, îl ating costurile când ajung la ``reserve``;
    ``up`` = la CREȘTEREA la ``price``."""

    kind: str
    price: float | None = None
    reserve: float = 0.0
    equity: float = 0.0
    required: float = 0.0


@dataclass(frozen=True)
class MarginLevels:
    """Prețurile la care equity-ul (capital − costurile de intrare + rezultatul) ajunge la pragul de avertizare /
    închidere forțată × marja curentă (marja = valoarea poziției la prețul curent / levier). ``None`` = nu poate fi
    atins (capitalul acoperă și pierderea totală) sau, cu ``*_at``, pragul e cel puțin egal cu levierul (misiunea 39, E1).
    ``*_1y`` = după un an de swap la preț constant."""

    margin: float
    margin_pct: float
    closeout_price: float | None
    warning_price: float | None
    closeout_price_1y: float | None
    spot: float
    closeout_at: MarginThreshold | None = None
    warning_at: MarginThreshold | None = None

    def drop(self, price: float | None) -> float | None:
        return None if price is None else 1.0 - price / self.spot


#: Misiunea 40 (E1): P(închidere forțată) de la care ea domină rezultatul poziției (aceeași valoare ca
#: ``plain_summary.CLOSEOUT_MENTION``, pragul de la care „Pe scurt” o pomenește): sub ea, P(țintă înainte de stop) a prețului
#: diferă de ieșirile reale ale poziției cu mai puțin de 2 din 100.
CLOSEOUT_SIGNIFICANT = 0.02
#: Revizuirea E1: „stopul nu poate fi atins” doar cu mediana P(ieșire la stop) sub atât (0,0% afișat) — intraday stopul are
#: prioritate în pasul în care sunt atinse amândouă, deci un stop chiar sub prețul închiderii forțate tot dă ieșiri la stop.
STOP_UNREACHED = 0.0005


def stop_beyond_closeout(plan: Any, bars: int = 0) -> bool:
    """CFD cu stop: stopul e la sau sub prețul închiderii forțate — la intrare (``bars`` 0) sau după swap-ul a ``bars`` bare
    la preț constant (aceeași formulă ca :func:`margin_levels`). Atunci stopul nu poate fi atins înaintea închiderii
    forțate. Pragul cel puțin egal cu levierul (misiunea 39) nu e o barieră de preț: ``False``."""
    try:
        cfg = plan.instrument
        if not cfg.is_cfd or plan.stop_ratio is None or not plan.units:
            return False
        lev = cfg.effective_leverage
        if _margin_slope(cfg.closeout_level, lev) <= 0:
            return False
        base = plan.capital - plan.entry_cost - plan.daily_financing * plan.notional * bars
        price = (plan.notional - base) / (plan.units * plan.fx_rate * (1.0 - cfg.closeout_level / lev))
        return bool(price > 0 and plan.stop_ratio * plan.spot <= price + 1e-12)
    except AttributeError:  # dublurile din teste
        return False


def closeout_first(execution: Any, horizon: str, steps: int | None = None) -> str | None:
    """Închiderea forțată vine înaintea stopului (misiunea 40, E1): doar cu mediana P(închidere forțată) ≥
    :data:`CLOSEOUT_SIGNIFICANT` la orizont; atunci ``"stop"`` = stopul e dincolo de închidere LA INTRARE
    (:func:`stop_beyond_closeout`; cu swap-ul un cost, închiderea doar urcă) și simularea nu dă ieșiri la stop (mediana sub
    :data:`STOP_UNREACHED`), altfel ``"often"``; ``None`` sub prag. Atunci P(țintă înainte de stop) a prețului nu e un
    rezultat al poziției și nu se compară cu pragul de echilibru. ``steps`` nu mai schimbă decizia (revizuirea E1: un stop
    trecut dincolo doar de swap-ul orizontului e atins înainte)."""
    plan = getattr(execution, "plan", None)
    if plan is None or not getattr(getattr(plan, "instrument", None), "is_cfd", False):
        return None
    co = execution.median_over_models(horizon, "prob_closeout")
    if co is None or co < CLOSEOUT_SIGNIFICANT:
        return None
    if stop_beyond_closeout(plan, 0):
        stop_exit = execution.median_over_models(horizon, "prob_exit_stop")
        if stop_exit is not None and stop_exit < STOP_UNREACHED:
            return "stop"
    return "often"


def margin_levels(plan: ExecutionPlan) -> MarginLevels | None:
    """Prețurile de avertizare și de închidere forțată pentru un CFD long (formula exactă cu marja la prețul curent:
    p* = (valoarea − (capital − costuri de intrare − swap)) / (cantitate × curs × (1 − nivel / levier))). La un nivel cel
    puțin egal cu levierul formula nu dă un preț de jos: vezi :class:`MarginThreshold`."""
    cfg = plan.instrument
    if not cfg.is_cfd or plan.units <= 0:
        return None
    lev = cfg.effective_leverage
    per_price = plan.units * plan.fx_rate  # EUR pentru 1 unitate de preț
    base = plan.capital - plan.entry_cost

    def price(level: float | None, swap: float = 0.0) -> float | None:
        if level is None or _margin_slope(level, lev) <= 0 or _reached_at_entry(plan, level):
            return None
        p = (plan.notional - (base - swap)) / (per_price * (1.0 - level / lev))
        return p if p > 0 else None

    def at_or_above_leverage(level: float | None) -> MarginThreshold | None:
        if level is None:
            return None
        k = _margin_slope(level, lev)
        equity, required = base, level * plan.notional / lev
        if _reached_at_entry(plan, level):  # la orice levier (misiunea 40, E2)
            return MarginThreshold("entry", reserve=max(0.0, equity - required), equity=equity, required=required)
        if k > 0:
            return None
        if k == 0.0:
            return MarginThreshold("costs", reserve=equity - required)
        return MarginThreshold("up", (plan.notional - equity) / (per_price * k))

    swap_1y = plan.daily_financing * plan.notional * plan.periods_per_year
    margin = plan.notional / lev
    return MarginLevels(margin, margin / plan.capital, price(cfg.closeout_level), price(plan.margin_warning_level),
                        price(cfg.closeout_level, swap_1y), plan.spot, at_or_above_leverage(cfg.closeout_level),
                        at_or_above_leverage(plan.margin_warning_level))


def _flat_closeout_bar(plan: ExecutionPlan) -> int | None:
    """Bara în care poziția se închide forțat la preț constant, în cel mult un an (``None`` = nu se închide): aceeași
    execuție ca în simulare, deci cu toate costurile ei (swap, reținere pe dividend) și cu restul :data:`MARGIN_REST`."""
    bars = int(plan.periods_per_year)
    out = execute_paths(np.ones((1, bars)), replace(plan, target_ratio=None, stop_ratio=None), {"1y": bars})["1y"]
    return int(out["bars_held"][0]) if out["exit_code"][0] == EXIT_CLOSEOUT else None


def bias_exits(plan: Any) -> str:
    """Misiunea 41 (E4): ce ieșiri pot rata revenirea după scăderi a bootstrap-ului — ``cfd`` (stop / închidere
    forțată; și fără plan, ca în dublurile din teste: textul de dinainte), ``shares`` (doar stopul: acțiunile / ETF-urile
    nu au închidere forțată), ``no_stop`` (acțiuni fără stop: doar ținta)."""
    instrument = getattr(plan, "instrument", None)
    if plan is None or instrument is None or getattr(instrument, "is_cfd", True):
        return "cfd"
    return "no_stop" if getattr(plan, "stop_ratio", None) is None else "shares"


def closed_at_open(plan: "ExecutionPlan | None", stats: Any, sim: Any) -> bool:
    """Pragul egal cu levierul, iar aproape toate pozițiile bootstrap-ului se închid forțat în primele bare, la Open-ul barei
    eșantionate: rezultatul lui brut nu mai depinde de traiectorie, doar de acel Open. Fără excursii eșantionate sau pe
    închideri nu există niciun Open în simulare."""
    if plan is None or sim is None or sim.config.levels_mode != "intraday" or closeout_kind(plan) is None:
        return False
    boot = sim.models.get("bootstrap")
    return (boot is not None and (boot.details or {}).get("excursion") == 1.0 and (stats.prob_closeout or 0.0) >= 0.99
            and stats.mean_bars_held is not None and stats.mean_bars_held <= 2.0)


def margin_lines(plan: ExecutionPlan, with_margin: bool = True) -> list[str]:
    """Textul prețurilor de marjă (raport și prompt); ``with_margin=False`` = fără fraza marjei folosite (când e deja
    spusă alături)."""
    ml = margin_levels(plan)
    if ml is None:
        return []
    cfg, unit = plan.instrument, plan.price_label

    def at(p: float | None, th: MarginThreshold | None = None) -> str:
        if th is not None:
            if th.kind == "entry" and th.reserve >= RESERVE_SHOWN:  # aceeași regulă ca avertismentul
                return _t("instrument.at.la_intrare_rest", reserve=dcur.money(th.reserve), tol=MARGIN_REST * 100,
                          cur=dcur.CUR)
            if th.kind == "entry":
                return _t("instrument.at.la_intrare", equity=dcur.money(th.equity), required=dcur.money(th.required),
                          cur=dcur.CUR)
            if th.kind == "costs":
                return _t("instrument.at.doar_costuri", reserve=dcur.money(th.reserve), cur=dcur.CUR)
            return _t("instrument.at.la_o_crestere", p1=th.price, unit=unit, p2=(th.price / ml.spot - 1) * 100)
        return (_t("instrument.at.nu_poate_fi") if p is None else
                _t("instrument.at.la_o_scadere", p1=p, unit=unit, p2=ml.drop(p) * 100))

    parts = ([_t("instrument.margin_lines.marja_folosita_eur", margin=dcur.money(ml.margin), p1=ml.margin_pct * 100,
                 cur=dcur.CUR)]
             if with_margin else [])
    if plan.margin_warning_level is not None:
        parts.append(_t("instrument.margin_lines.avertizarea_de_marja", p1=plan.margin_warning_level * 100,
                        warning_price=at(ml.warning_price, ml.warning_at)))
    after = (_t("instrument.margin_lines.dupa_un_an", closeout_price_1y=at(ml.closeout_price_1y))
             if ml.closeout_price_1y != ml.closeout_price else "")
    # misiunea 40 (E7, F15): prețul „după un an de swap” peste S0 nu e o scădere — la preț constant, swap-ul consumă rezerva
    over = ml.closeout_price_1y is not None and ml.closeout_price_1y > ml.spot
    if over:
        after = ""
    reserve = False
    if ((ml.closeout_at is not None and ml.closeout_at.kind == "costs") or over) \
            and (n := _flat_closeout_bar(plan)) is not None:
        reserve = True
        withheld = (any(1 <= bar <= n and amount > 0 for bar, amount in plan.dividend_events) if plan.dividend_events
                    else plan.dividend_tax_rate > 0)
        key = ("both" if withheld else "swap") if plan.daily_financing > 0 else "withholding"
        what = _t(f"instrument.margin_lines.rezerva_ce.{key}")
        after = (_t("instrument.margin_lines.rezerva_prima_bara", what=what) if n == 1 else
                 _t("instrument.margin_lines.rezerva_bare", what=what, n=n))
    computed = (_t("instrument.margin_lines.calculate_fara_swap")  # „nu poate fi atins” lângă rezervă: fără swap (E7)
                if ml.closeout_price is not None or ml.warning_price is not None or (reserve and ml.closeout_at is None)
                else "")
    parts.append(_t("instrument.margin_lines.inchiderea_fortata_equit", p1=cfg.closeout_level * 100,
                    closeout_price=at(ml.closeout_price, ml.closeout_at), computed=computed, after=after))
    return [" ".join(parts)]


def format_quantity(units: float, cfg: InstrumentConfig) -> str:
    word = ("unitati" if cfg.is_cfd or cfg.fractional else "actiuni" if cfg.kind == "shares" else "unitati_de_etf")
    if cfg.fractional:
        return _t(f"instrument.format_quantity.{word}", n=num(units, ",.4f"))
    return _t(f"instrument.format_quantity.{word}", n=num(int(round(units)), ","))


# --------------------------------------------------------------------------- #
# Text comun pentru raport și prompt (aceleași cifre în ambele)
# --------------------------------------------------------------------------- #
def fmt_signed(x: float | None, d: int = 2) -> str:
    """Sumă cu semn și separator de mii (``+1.234,50`` / ``+1,234.50`` după limbă), fără „-0,00” (zeroizat sub
    jumătate de unitate afișată). O ``display_currency.Money`` se scrie în moneda de afișare (misiunea 27); rețeta
    reface și zeroizarea, pe valoarea afișată."""
    if x is None or not np.isfinite(x):
        return "—"
    return i18n.deferred(_signed_text, x, d)


def _signed_text(x: float, d: int) -> str:
    value = dcur.shown(x) if isinstance(x, dcur.Money) else float(x)
    value = 0.0 if abs(value) < 0.5 * 10 ** -d else value
    return num(value, f"+,.{d}f")


#: Eroarea Monte Carlo (EUR) de la care EV-ul se afișează fără cenți (misiunea 14, A13-01): cu ± 1 EUR sau mai mult,
#: cenții ar sugera o precizie pe care simularea nu o are.
EV_WHOLE_SE = 1.0


def ev_decimals(se: float | None) -> int:
    """Zecimalele unui EV: 0 când eroarea Monte Carlo e cel puțin :data:`EV_WHOLE_SE`, altfel 2. O
    ``display_currency.Money`` se compară în moneda de afișare (misiunea 27)."""
    if isinstance(se, dcur.Money):
        se = dcur.shown(se)
    return 0 if se is not None and np.isfinite(se) and se >= EV_WHOLE_SE else 2


def fmt_ev(ev: float | None, se: float | None, with_se: bool = True) -> str:
    """EV-ul cu semn și, la cerere, „± eroarea Monte Carlo”, cu zecimalele din :func:`ev_decimals` (aceeași regulă în
    cifrele-cheie, tabele, raport, prompt, consolă)."""
    return i18n.deferred(_ev_text, ev, se, with_se)


def _ev_text(ev: float | None, se: float | None, with_se: bool) -> str:
    d = ev_decimals(se)
    text = fmt_signed(ev, d)
    if with_se and se is not None and np.isfinite(se) and text != "—":
        shown = dcur.shown(se) if isinstance(se, dcur.Money) else float(se)
        text += f" ± {num(shown, f',.{d}f')}"
    return text


def fmt_pct(x: float | None, d: int = 1, signed: bool = False) -> str:
    """Fracție → text procentual („—” pentru lipsă), fără „-0,0%”; comun raportului și promptului (``i18n.pct``)."""
    if x is None or not np.isfinite(x):
        return "—"
    return pct(float(x), d, signed)


def position_lines(rep: ExecutionReport) -> list[str]:
    """Poziția simulată, costul de intrare, break-even-ul și pierderea planificată la stop."""
    plan, cfg = rep.plan, rep.instrument
    cap = _t("instrument.position_lines.capital_eur", capital=dcur.money(plan.capital), cur=dcur.CUR) + (
        _t("instrument.position_lines.cont_exemplu_capital") if plan.nominal_capital else "")
    sizing = (_t("instrument.position_lines.dimensionata_pentru_risc", p1=plan.risk_fraction * 100)
              if plan.risk_fraction is not None else {"explicit": _t("instrument.position_lines.expunerea_data_de"),
                    "conservative": _t("instrument.position_lines.expunere_conservatoare_d"),
                    }.get(plan.sizing_basis, _t("instrument.position_lines.tot_capitalul_permis")))
    lines = [
        _t("instrument.position_lines.pozitie_simulata_la",
           p1=_t("instrument.position_lines.exemplu") if plan.nominal_capital else '',
           units=format_quantity(plan.units, cfg), spot=plan.spot, price_label=plan.price_label,
           notional=dcur.money(plan.notional), cur=dcur.CUR)
        + (_t("instrument.position_lines.cu_1_eur", price_label=plan.price_label, fx_rate=rate_text(plan.fx_rate))
           if plan.fx_rate != 1.0 else "")
        + _t("instrument.position_lines.capitalul_de", p1=plan.notional / plan.capital, cap=cap, sizing=sizing),
    ]
    if cfg.is_cfd:
        margin = plan.notional / cfg.effective_leverage
        warn = (_t("instrument.position_lines.avertizarea_de_marja", p1=plan.margin_warning_level * 100)
                if plan.margin_warning_level else "")
        lines.append(_t("instrument.position_lines.marja_initiala_eur", margin=dcur.money(margin),
                        p1=margin / plan.capital * 100, p2=cfg.closeout_level * 100, warn=warn, cur=dcur.CUR)
                     + _t("instrument.margin_capital_note"))
        lines += margin_lines(plan, with_margin=False)
    lines.append(_t("instrument.position_lines.cost_la_intrare",
                    p1=_t("instrument.position_lines.taxe_locale") if cfg.taxes else '',
                    entry_cost=dcur.money(plan.entry_cost), cur=dcur.CUR))
    be = _t("instrument.position_lines.break_even_dupa", p1=rep.break_even_pct * 100,
            p2=plan.spot * (1 + rep.break_even_pct), price_label=plan.price_label)
    if rep.break_even_by_horizon:  # CFD: toate costurile medii ale EV (:func:`cost_move`, misiunea 12.4)
        be += _t("instrument.position_lines.cu_finantarea_pe") + i18n.join(
            ", ", [_t("instrument.position_lines.horizon_value", horizon=h, value=0.0 if abs(v) < 5e-5 else v * 100)
                   for h, v in rep.break_even_by_horizon.items()])
    lines.append(be + ".")
    if rep.planned_loss_at_stop is not None:
        lines.append(_t("instrument.position_lines.pierdere_planificata_la",
                        planned_loss_at_stop=dcur.money(rep.planned_loss_at_stop),
                        p1=rep.planned_loss_at_stop / plan.capital * 100, cur=dcur.CUR))
    return lines


def median_is_stop_loss(s: ExecutionStats, rep: ExecutionReport) -> bool:
    """Mediana netă e, de fapt, pierderea la stop (stopul atins în peste jumătate din cazuri sau mediana la ±10% din R)."""
    return median_at_stop(s.prob_exit_stop, s.net_median, rep)


def median_at_stop(prob_exit_stop: float | None, net_median: float | None, rep: ExecutionReport) -> bool:
    """Regula din :func:`median_is_stop_loss` pe valori date (ex. mediana modelelor, în comparația cu acțiunile)."""
    planned = rep.planned_loss_at_stop
    if planned is None or net_median is None:
        return False
    r = planned / rep.plan.capital
    return (prob_exit_stop is not None and prob_exit_stop > 0.5) or abs(net_median + r) <= 0.1 * r


def fmt_r(x: float | None) -> str:
    """EV în unități R (``+0,25 R`` / ``+0.25 R``), fără „-0,00 R”."""
    if x is None or not np.isfinite(x):
        return "—"
    x = 0.0 if abs(x) < 0.005 else float(x)
    return num(x, "+.2f") + " R"


def execution_table(rep: ExecutionReport, horizon_order: Sequence[str], model_labels: Mapping[str, str]
                    ) -> tuple[list[str], list[list[str]]]:
    """Antetul și rândurile tabelului „după costuri” (coloanele CFD doar la CFD).

    Valoarea așteptată netă (EV) = media P&L-ului pe traiectorii, cu ieșirile reale (țintă / stop / expirare, cu metoda
    nivelurilor a analizei, vezi ``levels_text``);
    în R când există stop. Mediana netă apare doar când nu e chiar pierderea la stop (:func:`median_is_stop_loss`).
    """
    cfg = rep.instrument
    has_stop = rep.plan.stop_ratio is not None
    k = "instrument.execution_table."
    head = [_t(k + "horizon"), _t(k + "model"), _t(k + "ev_net_capital")] + (
        [_t(k + "ev_net_r")] if has_stop else []) + [
        _t(k + "p5_net"), _t(k + "mediana_neta"), _t(k + "p95_net"), _t(k + "p_pierdere_neta"),
        _t(k + "iesire_la_tinta"), _t(k + "iesire_la_stop")]
    warn = cfg.is_cfd and rep.plan.margin_warning_level is not None
    if cfg.is_cfd:
        head += [_t(k + "p_inchidere_fortata")] + ([_t(k + "p_avertizare_de")] if warn else []) + [
            _t(k + "finantare_medie_eur", cur=dcur.CUR)]
    if has_stop:
        head += [_t(k + "p_pierdere_plan", severe_gap=SEVERE_GAP), _t(k + "alunecare_medie_sub")]
    rows = []
    for h in horizon_order:
        for name, by_h in rep.stats.items():
            s = by_h.get(h)
            if s is None:
                continue
            median = "= stop" if median_is_stop_loss(s, rep) else fmt_pct(s.net_median, 1, True)
            row = [h, model_labels.get(name, name), fmt_pct(s.ev_pct, 2, True)] + ([fmt_r(s.ev_r)] if has_stop else []) + [
                fmt_pct(s.net_p5, 1, True), median, fmt_pct(s.net_p95, 1, True), fmt_pct(s.prob_net_loss),
                fmt_pct(s.prob_exit_target), fmt_pct(s.prob_exit_stop)]
            if cfg.is_cfd:
                row += [fmt_pct(s.prob_closeout)] + ([fmt_pct(s.prob_margin_warning)] if warn else []) + [
                    num(dcur.money(s.mean_financing), ",.2f")]
            if has_stop:
                row += [fmt_pct(s.prob_loss_beyond_severe), fmt_pct(s.mean_stop_slippage, 2)]
            rows.append(row)
    return head, rows
