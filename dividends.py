"""dividends.py — randamentul din dividende și datele ex-dividend (misiunea 5, etapa 3).

**Sursa principală:** seria de dividende în NUMERAR a sursei de date (``DataManager.load_dividends``: sumă brută pe
acțiune, pe data ex-dividend). Randamentul = suma brută din ultimele 12 luni / ultimul preț (:func:`cash_dividend_yield`);
la prețurile în subunități (pence la Londra) unitatea sumelor e verificată (Yahoo dă uneori dividendele în lire): o
serie de ~100 de ori prea mică față de preț e convertită × 100, spus în text. Datele ex-dividend de anul trecut sunt
proiectate în orizont (aceeași lună și zi, aceeași sumă, :func:`project_events`), iar reținerea brokerului se scade la
acele date (``ExecutionPlan.dividend_events``), nu uniform pe an. Creditul brut e în prețul ajustat: la data ex-dividend
prețul ajustat nu scade, echivalent cu încasarea dividendului brut în acea zi.

**Rezervă** (fără serie în numerar, sau când „fără dividende” al sursei e contrazis de prețuri:
:func:`contradicts_no_dividends`, misiunea 39): estimarea din prețul ajustat, marcată „estimat din preț ajustat”:

Prețul ajustat (``Adj Close``) include dividendele brute: la fiecare dată ex-dividend, raportul f = Adj Close / Close
crește cu factorul 1 / (1 − D / Close_{t−1}), deci dividendul se recuperează ca D = Close_{t−1} × (1 − f_{t−1} / f_t).
Randamentul pe ultimele 12 luni (TTM) = suma dividendelor din ultimele 365 de zile / ultimul preț (neajustat).
E o ESTIMARE din prețul ajustat, înainte de taxe: se afișează doar între 0 și :data:`MAX_YIELD` (altfel „yield
necunoscut”); un salt al raportului de peste :data:`MAX_DIVIDEND_JUMP` dintr-o zi nu e un dividend (ex. un split
neajustat în ``Close``) și e ignorat. ``--dividend-yield-pct`` (sau valoarea dată de utilizator) are prioritate.

Reținerile (taxa pe echivalentul dividendului la CFD long, reținerea la sursă la acțiuni reale) vin din profilul
brokerului (``broker.DividendRule``), niciodată din cod; cifrele nete ale analizei NU le scad (prețul ajustat le include
brute), deci sunt supraestimate cu suma reținută — spus explicit în text.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from i18n import lazy_texts, t

#: Peste acest randament (fracție pe an) estimarea e considerată nesigură: „yield necunoscut”.
MAX_YIELD = 0.15
#: Un salt zilnic al raportului Adj Close / Close mai mare de atât (fracție din preț) nu e tratat ca dividend.
MAX_DIVIDEND_JUMP = 0.25
#: Sub acest salt (fracție din preț), diferența e zgomot de rotunjire, nu dividend.
MIN_DIVIDEND_JUMP = 1e-6
TTM_DAYS = 365
CASH_SOURCE = "numerar"
#: Sub acest randament, la prețuri în subunități, seria e probabil în unitatea mare (lire față de pence).
MINOR_UNIT_SUSPECT = 0.0015


@dataclass(frozen=True)
class DividendEvent:
    """Un dividend: data ex-dividend și suma brută pe acțiune (în unitatea prețului)."""

    ex_date: pd.Timestamp
    amount: float


@dataclass(frozen=True)
class ProjectedDividend:
    """Un dividend proiectat în orizont: aceeași lună și zi ca anul trecut, aceeași sumă; ``bar`` = indexul barei
    (1 = prima bară după ultima închidere) în care cade data ex-dividend."""

    ex_date: pd.Timestamp
    amount: float
    bar: int


@dataclass(frozen=True)
class DividendYield:
    """Randamentul din dividende folosit în text: valoarea (sau ``None`` = necunoscut) și de unde vine."""

    value: float | None
    source: str  # "numerar" | "manual" | "estimat" | "necunoscut"
    n_dividends: int = 0
    note: str = ""
    events: tuple[DividendEvent, ...] = ()  # ultimele 12 luni (doar din seria în numerar)
    unit: str = ""  # unitatea sumelor (ex. „GBp (pence)”)

    @property
    def known(self) -> bool:
        return self.value is not None

    @property
    def label(self) -> str:
        if self.value is None:
            return t("dividends.label.yield_necunoscut") + (f" ({self.note})" if self.note else "")
        what = {"manual": t("dividends.label.dat_de_tine"),
                CASH_SOURCE: t("dividends.cash_label")}.get(self.source, t("dividends.estimate_label"))
        return t("dividends.label.pe_an", p1=self.value * 100, what=what)


def _ratio_jumps(frame: pd.DataFrame, close: pd.Series) -> pd.Series:
    """Saltul zilnic al raportului Adj Close / Close, ca fracție din preț (= D / Close_{t−1} la o dată ex-dividend)."""
    factor = (pd.to_numeric(frame["Adj Close"], errors="coerce") / close).replace([np.inf, -np.inf], np.nan)
    return 1 - factor.shift(1) / factor


def dividends_from_prices(frame: pd.DataFrame) -> pd.Series:
    """Dividendele (în unitatea prețului) deduse din salturile raportului Adj Close / Close, pe datele ex-dividend."""
    if "Adj Close" not in frame or "Close" not in frame:
        return pd.Series(dtype=float)
    close = pd.to_numeric(frame["Close"], errors="coerce")
    drop = _ratio_jumps(frame, close)
    ok = drop.between(MIN_DIVIDEND_JUMP, MAX_DIVIDEND_JUMP)
    return (drop[ok] * close.shift(1)[ok]).astype(float)


#: Zile între ultima dată ex-dividend a seriei și un dividend din prețuri, sub care e același dividend.
SAME_EVENT_DAYS = 5


def misses_dividend(series: pd.Series, frame: pd.DataFrame | None) -> bool:
    """Prețurile ajustate arată un dividend după ultimul din ``series`` (o serie salvată înaintea lui; misiunea 38, E4)."""
    if frame is None or not len(series):
        return False
    last = pd.Timestamp(series.index[-1]) + pd.Timedelta(days=SAME_EVENT_DAYS)
    implied = dividends_from_prices(frame)
    return bool(len(implied) and (implied.index > last).any())


#: Cel mai mic salt crezut dividend ÎMPOTRIVA unui „fără dividende” al sursei (fracție din preț), și de câte ori trebuie
#: să depășească cel mai mare salt în JOS al ferestrei: un dividend doar urcă raportul, deci saltul în jos e zgomotul seriei.
#: Măsurat pe 103 instrumente (misiunea 39): zgomotul ≤ 2,2e-6, cel mai mic dividend 2,0e-5; prețuri rotunjite la 2
#: zecimale: 842 de alarme false din 2.291 de ferestre cu prag fix, 0 cu K = 5.
CONTRADICTION_JUMP = 1e-5
CONTRADICTION_NOISE = 5.0


def contradicts_no_dividends(series: pd.Series, frame: pd.DataFrame | None) -> bool:
    """Sursa nu are niciun dividend în ultimele 12 luni (serie goală sau mai veche), dar prețurile ajustate arată unul în
    aceleași 12 luni (misiunea 39, E5). Fără Adj Close, cu Adj = Close sau doar cu un split neajustat de peste 4:3:
    ``False``; un split mai mic (sau un dividend în acțiuni) neajustat în Close arată ca un dividend."""
    if frame is None or frame.empty or "Adj Close" not in frame or "Close" not in frame \
            or not isinstance(frame.index, pd.DatetimeIndex):
        return False
    start = frame.index[-1] - pd.Timedelta(days=TTM_DAYS)
    # fără limită de sus: la bare săptămânale data ex e după eticheta ultimei bare
    if len(series) and (series.index > start).any():
        return False
    jumps = _ratio_jumps(frame, pd.to_numeric(frame["Close"], errors="coerce"))
    jumps = jumps[jumps.index > start].dropna()
    if jumps.empty:
        return False
    least = max(CONTRADICTION_JUMP, CONTRADICTION_NOISE * max(0.0, -float(jumps.min())))
    found = jumps[jumps.between(least, MAX_DIVIDEND_JUMP)]
    if len(series):  # o dată ex pe o zi nebursieră, la marginea ferestrei: saltul e al unui dividend din serie
        days = pd.DatetimeIndex(series.index)
        near = pd.Timedelta(days=SAME_EVENT_DAYS)
        found = found[[not (abs(days - t) <= near).any() for t in found.index]]
    return bool(len(found))


def ttm_yield(frame: pd.DataFrame, minor_unit: bool = False) -> DividendYield:
    """Randamentul pe ultimele 12 luni estimat din prețul ajustat (0 ≤ yield ≤ :data:`MAX_YIELD`, altfel necunoscut);
    ``minor_unit`` (prețuri în pence) → necunoscut, cu motivul."""
    if minor_unit:
        return DividendYield(None, "necunoscut", note=t("dividends.minor_unit_note"))
    if frame is None or frame.empty or "Adj Close" not in frame or "Close" not in frame:
        return DividendYield(None, "necunoscut", note=t("dividends.ttm_yield.fara_pret_ajustat"))
    close = pd.to_numeric(frame["Close"], errors="coerce").dropna()
    if close.empty or not isinstance(close.index, pd.DatetimeIndex):
        return DividendYield(None, "necunoscut", note=t("dividends.ttm_yield.fara_preturi_datate"))
    end = close.index[-1]
    if close.index[0] > end - pd.Timedelta(days=TTM_DAYS):
        return DividendYield(None, "necunoscut", note=t("dividends.ttm_yield.istoric_mai_scurt"))
    divs = dividends_from_prices(frame)
    recent = divs[divs.index > end - pd.Timedelta(days=TTM_DAYS)]
    value = float(recent.sum() / close.iloc[-1]) if close.iloc[-1] > 0 else None
    if value is None or not np.isfinite(value) or value < 0 or value > MAX_YIELD:
        return DividendYield(None, "necunoscut", len(recent), t("dividends.ttm_yield.estimarea_din_pretul"))
    return DividendYield(value, "estimat", len(recent))


def cash_dividend_yield(series: pd.Series, frame: pd.DataFrame, minor_unit: bool = False,
                        unit: str = "") -> DividendYield:
    """Randamentul din seria de dividende în numerar: suma brută pe ultimele 12 luni / ultimul preț (neajustat).

    ``minor_unit`` (prețuri în pence): dacă randamentul iese sub :data:`MINOR_UNIT_SUSPECT` dar × 100 ar fi plauzibil,
    sumele sunt în unitatea mare (lire) → convertite × 100 (spus în ``note``)."""
    close = pd.to_numeric(frame["Close"], errors="coerce").dropna() if frame is not None and "Close" in frame else None
    if close is None or close.empty:
        return DividendYield(None, "necunoscut", note=t("dividends.cash_dividend_yield.fara_preturi"))
    end, last = close.index[-1], float(close.iloc[-1])
    s = pd.Series(series, dtype=float)
    if s.empty or not isinstance(s.index, pd.DatetimeIndex):
        return DividendYield(None, "necunoscut", note=t("dividends.cash_dividend_yield.seria_de_dividende"))
    recent = s[(s.index > end - pd.Timedelta(days=TTM_DAYS)) & (s.index <= end)]
    if last <= 0:
        return DividendYield(None, "necunoscut", note=t("dividends.cash_dividend_yield.pret_nevalid"))
    value = float(recent.sum() / last)
    note = ""
    if minor_unit and 0 < value < MINOR_UNIT_SUSPECT and value * 100 <= MAX_YIELD:
        recent = recent * 100
        value *= 100
        note = t("dividends.cash_dividend_yield.sursa_da_dividendele")
    if not np.isfinite(value) or value < 0 or value > MAX_YIELD:
        return DividendYield(None, "necunoscut", len(recent), t("dividends.cash_dividend_yield.dividendele_in_numerar"))
    events = tuple(DividendEvent(pd.Timestamp(d), float(a)) for d, a in recent.items())
    return DividendYield(value, CASH_SOURCE, len(recent), note, events,
                         unit or (t("dividends.cash_dividend_yield.gbp_pence") if minor_unit else ""))


def bars_until(as_of: pd.Timestamp, date: pd.Timestamp, periods_per_year: int) -> int:
    """Indexul barei (1 = prima după ``as_of``) în care cade ``date``: zile lucrătoare la 252 de bare pe an, altfel
    zile calendaristice scalate."""
    if periods_per_year <= 260:
        start = (as_of + pd.Timedelta(days=1)).date()
        return int(np.busday_count(start, (date + pd.Timedelta(days=1)).date()))
    return max(1, int(round((date - as_of).days * periods_per_year / 365.25)))


def project_events(events: tuple[DividendEvent, ...], as_of: pd.Timestamp, horizon_years: float,
                   periods_per_year: int) -> tuple[ProjectedDividend, ...]:
    """Dividendele de anul trecut proiectate în orizont: aceeași lună și zi (+1, +2 … ani), aceeași sumă."""
    end = as_of + pd.Timedelta(days=round(365.25 * horizon_years))
    out = []
    for e in events:
        for k in range(1, int(np.ceil(horizon_years)) + 2):
            d = pd.Timestamp(e.ex_date) + pd.DateOffset(years=k)
            if as_of < d <= end:
                out.append(ProjectedDividend(d, e.amount, max(1, bars_until(as_of, d, periods_per_year))))
    return tuple(sorted(out, key=lambda p: p.ex_date))


def dividend_yield(frame: pd.DataFrame | None, manual: float | None = None,
                   minor_unit: bool = False, cash: pd.Series | None = None, unit: str = "") -> DividendYield:
    """Valoarea dată de utilizator (prioritară), altfel seria în numerar a sursei, altfel estimarea din prețul ajustat
    (marcată „estimat din preț ajustat”)."""
    if manual is not None:
        return DividendYield(float(manual), "manual")
    if cash is not None and frame is not None:
        y = cash_dividend_yield(cash, frame, minor_unit, unit)
        if y.known:
            return y
    if frame is None:
        return DividendYield(None, "necunoscut", note=t("dividends.dividend_yield.fara_date"))
    return ttm_yield(frame, minor_unit)


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "ESTIMATE_LABEL": "dividends.estimate_label",
    "CASH_LABEL": "dividends.cash_label",
    # MINOR_UNIT_NOTE: De ce prețurile în subunități (pence la Londra) nu dau o estimare: la VOD.L, ajustarea Yahoo fol
    "MINOR_UNIT_NOTE": "dividends.minor_unit_note",
    # METHOD_NOTE: Nota din metodologie: prețul ajustat și reținerile pe dividende
    "METHOD_NOTE": "dividends.method_note",
})


__all__ = ["bars_until", "cash_dividend_yield", "CASH_SOURCE", "contradicts_no_dividends", "dividend_yield",
           "DividendEvent", "dividends_from_prices", "DividendYield", "MAX_DIVIDEND_JUMP", "MAX_YIELD", "misses_dividend", "project_events",
           "ProjectedDividend", "ttm_yield"]
