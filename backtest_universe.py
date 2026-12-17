"""backtest_universe.py — universuri predefinite de simboluri europene pentru backtest, pe categorii.

Scopul: a verifica dacă o concluzie de calibrare (ex. „deriva zero e prea pesimistă”) rezistă pe simboluri diferite,
nu doar pe cele care au crescut. Categoriile sunt ALESE MANUAL în octombrie 2026, după ce s-a întâmplat 2015–2026:

* ``castigatori`` — simbolurile backtestului inițial, alese după câștigurile de azi;
* ``in_urma`` — acțiuni cu randament ajustat 2015→2026 slab sau negativ (inclusiv Casino, aproape dispărută);
* ``etf`` — ETF-uri UCITS pe Xetra: acțiuni europene, obligațiuni, sectoare;
* ``diverse`` — mari companii europene din sectoare diferite (cu randamente foarte diferite).

Universul ``mixt`` le reunește (~23 de simboluri). Fiecare simbol a fost verificat la alegere (descărcare yfinance,
istoric din 2010 sau mai devreme pentru calibrarea pe 5 ani), dar :func:`validate_close` repetă verificarea la fiecare
rulare: un simbol care nu se descarcă, are istoric prea scurt sau un salt de preț suspect (unitate greșită, split
neajustat) e sărit cu motiv, fără să oprească restul.

Limite care rămân (și apar în raport): alegerea pe baza rezultatelor cunoscute e tot bias de selecție (doar că e
făcut vizibil, pe categorii); companiile dispărute sau delistate complet lipsesc (bias de supraviețuire) — Casino e
singurul caz aproape-dispărut încă listat.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from i18n import lazy_texts, t

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Category:
    """O categorie de simboluri (eticheta și descrierea, în limba curentă, apar în rapoarte și în aplicație)."""

    key: str
    symbols: tuple[str, ...]

    @property
    def label(self) -> str:
        return t(f"backtest_universe.category.{self.key}")

    @property
    def description(self) -> str:
        return t(f"backtest_universe.category_desc.{self.key}")


CATEGORIES: dict[str, Category] = {c.key: c for c in (
    Category("castigatori", ("SAP.DE", "ASML.AS", "EUNL.DE")),
    Category("in_urma", ("DBK.DE", "BAYN.DE", "TEF.MC", "VOD.L", "VOW3.DE", "LHA.DE", "UBI.PA", "CO.PA")),
    Category("etf", ("EXSA.DE", "EUNH.DE", "EUN5.DE", "EXV1.DE", "EXH1.DE", "EXV4.DE")),
    Category("diverse", ("SIE.DE", "TTE.PA", "NESN.SW", "ENEL.MI", "INGA.AS", "ORA.PA")),
)}
#: Eticheta simbolurilor care nu fac parte din niciun univers (ex. un backtest pe simboluri date manual).
UNCATEGORIZED = "altele"


def category_labels() -> dict[str, str]:
    """Etichetele categoriilor (plus „alte simboluri”), în limba curentă."""
    return {**{k: c.label for k, c in CATEGORIES.items()}, UNCATEGORIZED: t("backtest_universe.category.altele")}

UNIVERSES: dict[str, tuple[str, ...]] = {
    **{k: c.symbols for k, c in CATEGORIES.items()},
    "mixt": tuple(s for c in CATEGORIES.values() for s in c.symbols),
}


#: Un randament zilnic cu |log r| peste acest prag (×20 sau ÷20 într-o bară) e tratat ca eroare de date.
MAX_ABS_LOG_RETURN = math.log(20.0)
#: Câte date de analiză cu orizontul cel mai lung complet trebuie să rămână pentru ca un simbol să fie folosit.
MIN_EVALUABLE_DATES = 12


def universe_symbols(name: str) -> list[str]:
    """Simbolurile unui univers.

    Raises:
        ValueError: universul nu există.
    """
    if name not in UNIVERSES:
        raise ValueError(t("backtest_universe.universe_symbols.univers_necunoscut_optiu", name=name,
                           universes=', '.join(UNIVERSES)))
    return list(UNIVERSES[name])


def category_of(symbol: str) -> str:
    """Cheia categoriei unui simbol (``altele`` dacă nu e în niciun univers)."""
    s = symbol.strip().upper()
    for key, cat in CATEGORIES.items():
        if s in (x.upper() for x in cat.symbols):
            return key
    return UNCATEGORIZED


@dataclass(frozen=True)
class Validation:
    """Rezultatul verificării unui simbol: ``start`` = prima dată de analiză folosibilă, sau ``reason`` = de ce e sărit."""

    symbol: str
    start: pd.Timestamp | None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.reason is None


def validate_close(
    symbol: str,
    close: pd.Series,
    start: pd.Timestamp,
    end: pd.Timestamp | None,
    calibration_years: float,
    longest_horizon_years: float,
) -> Validation:
    """Verifică un istoric înainte de backtest, DOAR pe perioada folosită (calibrare + analiză + evaluare).

    * Prima dată de analiză = ``max(start, prima bară + fereastra de calibrare)``: fiecare simulare are fereastra
      completă de calibrare (altfel datele de început ar fi calibrate pe mai puțin istoric decât restul).
    * Cel puțin :data:`MIN_EVALUABLE_DATES` luni de analiză trebuie să aibă și orizontul cel mai lung complet.
    * Niciun salt zilnic de peste ×20 (:data:`MAX_ABS_LOG_RETURN`) în perioada folosită — semn de unitate greșită
      (pence/lire) sau split neajustat; salturile mai vechi decât fereastra nu contează.
    """
    s = pd.Series(close, dtype=float).dropna()
    if isinstance(s.index, pd.DatetimeIndex) and s.index.tz is not None:
        s = s.tz_localize(None)
    s = s[s > 0]
    if s.size < 2:
        return Validation(symbol, None, t("backtest_universe.validate_close.fara_preturi_valide"))
    window = pd.DateOffset(days=round(calibration_years * 365.25))
    first_ok = s.index[0] + window
    eff_start = max(pd.Timestamp(start), first_ok)
    last = s.index[-1] if end is None else min(s.index[-1], pd.Timestamp(end))
    horizon = pd.DateOffset(days=round(longest_horizon_years * 365.25))
    if eff_start + pd.DateOffset(months=MIN_EVALUABLE_DATES) + horizon > s.index[-1] or eff_start > last:
        return Validation(symbol, None, t("backtest_universe.validate_close.istoric_insuficient_date",
                                          index=s.index[0], calibration_years=calibration_years, eff_start=eff_start))
    used = s.loc[eff_start - window: last + horizon]  # calibrare + analiză + evaluare
    lr = np.diff(np.log(used.to_numpy()))
    if lr.size:
        k = int(np.argmax(np.abs(lr)))
        if abs(lr[k]) > MAX_ABS_LOG_RETURN:
            factor = math.exp(abs(lr[k]))
            return Validation(symbol, None, t("backtest_universe.validate_close.salt_de_pret", factor=factor,
                                              index=used.index[k + 1]))
    return Validation(symbol, eff_start)


def symbol_notes() -> dict:
    """Observații pe simbol, din verificarea de la alegere (octombrie 2026) (în limba curentă)."""
    return {
        'VOD.L': t("backtest_universe.symbol_notes.vod_l"),
        'CO.PA': t("backtest_universe.symbol_notes.co_pa"),
        'INGA.AS': t("backtest_universe.symbol_notes.inga_as"),
        'ENEL.MI': t("backtest_universe.symbol_notes.enel_mi"),
    }


def selection_notes() -> tuple[str, ...]:
    """Notele de metodă care trebuie să însoțească orice rezultat pe aceste universuri (în limba curentă)."""
    return (
        t("backtest_universe.selection_notes.0"),
        t("backtest_universe.selection_notes.1"),
        t("backtest_universe.selection_notes.2"),
    )


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "CATEGORY_LABELS": category_labels,
    "SYMBOL_NOTES": symbol_notes,
    "SELECTION_NOTES": selection_notes,
})
