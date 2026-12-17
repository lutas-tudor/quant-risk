"""data_quality.py — verificările de calitate a datelor unei analize (misiunea 15, constatările A13-09 și A13-10).

Doar AVERTISMENTE: nicio cifră calculată nu se schimbă. Se verifică seria pe care se calibrează simularea (ultimii
``calibration_years`` ani) și vârsta ultimei bare:

* salt zilnic |log r| > ln 3 al prețului ajustat (×3 sau ÷3 într-o bară, :data:`JUMP_LOG`): aproape mereu o eroare de
  date — split neajustat 1:3 sau mai mare, preț greșit —, nu o mișcare reală; umflă volatilitatea calibrată (în audit,
  un split 1:10 neajustat dădea 105% în loc de 23%). ``backtest_universe.validate_close`` folosește ln 20, prea larg
  pentru un split 1:10;
* lacună de peste :data:`GAP_BUSINESS_DAYS` 10 zile lucrătoare între două bare (sărbătorile dau cel mult 3–4):
  randamentul peste pauză intră în calibrare ca o singură bară;
* rânduri de sâmbătă / duminică la un instrument care nu se tranzacționează în weekend (orice simbol care nu e cripto
  după sufix, :func:`is_crypto_symbol`); cu cel puțin :data:`WEEKEND_SHARE` din barele ultimilor
  :data:`WEEKEND_WINDOW_DAYS` zile în weekend seria e zilnică pe calendar (:func:`is_calendar_daily`), deci 365 de bare
  pe an (``pipeline.periods_per_year_for``, A13-11);
* rândurile eliminate la curățare pentru preț ≤ 0 (``data_manager.DROPPED_ATTR``);
* vârsta datelor: peste :data:`STALE_BUSINESS_DAYS` 5 zile lucrătoare de la ultima bară → „înșală”; peste
  :data:`EXPIRED_DAYS` 30 de zile calendaristice → „blochează decizia” (prețul de start nu mai e prețul pieței).

„Azi” = data calculatorului; variabila ``QUANT_RISK_TODAY`` (AAAA-LL-ZZ) îl fixează (rulări reproductibile), iar
valoarea ``off`` oprește verificarea vârstei (suita de teste: datele sintetice au date fixe, deci verificarea ar depinde
de ziua rulării; testele vârstei dau data explicit).
"""

from __future__ import annotations

import datetime as dt
import math
import os
from typing import Sequence

import numpy as np

import clock
import pandas as pd

from data_manager import CsvProvider, to_yahoo_symbol
from i18n import date as fmt_date
from i18n import concat, hint, join, num, t

#: |log r| zilnic peste ln 3 = prețul ×3 sau ÷3 într-o bară.
JUMP_LOG = math.log(3.0)
#: Misiunea 36 (D2): un split rămas neajustat în cache (sursa l-a ajustat după ce barele noi erau deja salvate; cache-ul
#: incremental compară doar barele suprapuse). Rapoartele căutate sub saltul ×3 (cele mai mari sunt deja „Date
#: suspecte”, :data:`JUMP_LOG`): 2:1 și 3:1, și inversele. Toleranța pe raportul prețului într-o bară.
SPLIT_RATIOS: tuple[float, ...] = (2.0, 3.0)
SPLIT_TOLERANCE = 0.025
#: Revizuirea M36 (r2): cu volumul mutat ca la un split, toleranța pe preț e mai largă — o zi de split are și ea o
#: mișcare proprie (±3–5% la acțiunile volatile). Măsurat pe 120 de serii reale, tot istoricul: un singur caz (o
#: scădere reală de −52% cu volumul ×2,5), în afara oricărei ferestre de calibrare de azi.
SPLIT_TOLERANCE_VOLUME = 0.08
#: Bare cu volum pozitiv necesare de o parte și de alta ca volumul să decidă (o bară parțială nu decide).
SPLIT_VOLUME_MIN_BARS = 3
#: Barele de o parte și de alta pe care se compară volumul median (un split înmulțește numărul de acțiuni).
SPLIT_VOLUME_BARS = 20
#: Zile lucrătoare lipsă între două bare peste care seria are o lacună.
GAP_BUSINESS_DAYS = 10
#: Fracția barelor în weekend (pe ultimii ``WEEKEND_WINDOW_DAYS``) de la care seria e zilnică pe calendar (cripto are
#: 2/7 ≈ 29%; o acțiune cu câteva rânduri greșite rămâne sub prag).
WEEKEND_SHARE = 0.15
WEEKEND_WINDOW_DAYS = 730
#: Sufixele cripto Yahoo (tranzacționare și în weekend): 365 de bare pe an.
CRYPTO_SUFFIXES: tuple[str, ...] = ("-USD", "-EUR", "-USDT")
#: Vârsta datelor: „înșală” peste atâtea zile lucrătoare, „blochează decizia” peste atâtea zile calendaristice.
STALE_BUSINESS_DAYS = 5
EXPIRED_DAYS = 30
#: Câte date se dau ca exemplu într-un avertisment.
MAX_LISTED = 3
TODAY_ENV = clock.TODAY_ENV
#: ``off`` = fără verificarea vârstei prețurilor (testele, cu ziua fixată pentru restul verificărilor).
DATA_AGE_ENV = "QUANT_RISK_DATA_AGE"


def today() -> dt.date | None:
    """Data de azi pentru vârsta prețurilor: :func:`clock.today` (``QUANT_RISK_TODAY`` o fixează, AAAA-LL-ZZ);
    ``QUANT_RISK_TODAY=off`` sau ``QUANT_RISK_DATA_AGE=off`` → ``None``, fără verificarea vârstei."""
    if os.environ.get(TODAY_ENV, "").strip().lower() == "off" or os.environ.get(DATA_AGE_ENV, "").lower() == "off":
        return None
    return clock.today()


def is_crypto_symbol(symbol: str) -> bool:
    """Cripto după sufixul Yahoo (``BTC-USD``, ``BTC-EUR``, ``ETH-USDT``)."""
    return to_yahoo_symbol(symbol).upper().endswith(CRYPTO_SUFFIXES)


def weekend_share(index: pd.DatetimeIndex, window_days: int = WEEKEND_WINDOW_DAYS) -> float:
    """Fracția barelor de sâmbătă / duminică în ultimele ``window_days`` zile ale seriei."""
    if len(index) == 0:
        return 0.0
    recent = index[index >= index[-1] - pd.Timedelta(days=window_days)]
    return float((recent.dayofweek >= 5).mean()) if len(recent) else 0.0


def is_calendar_daily(frame: pd.DataFrame | None) -> bool:
    """Seria zilnică are bare și în weekend (cel puțin :data:`WEEKEND_SHARE`): 365 de bare pe an."""
    return frame is not None and weekend_share(pd.DatetimeIndex(frame.index)) >= WEEKEND_SHARE


def _window(frame: pd.DataFrame, years: float) -> pd.DataFrame:
    start = frame.index[-1] - pd.Timedelta(days=int(round(years * 365.25)))
    return frame.loc[frame.index >= start]


def _dates(values: Sequence[pd.Timestamp | str]) -> str:
    shown = [fmt_date(pd.Timestamp(v).date()) for v in list(values)[:MAX_LISTED]]
    more = t("data_quality.more", n=len(values) - MAX_LISTED) if len(values) > MAX_LISTED else ""
    return join(", ", shown) + more


def jumps(frame: pd.DataFrame, years: float) -> list[tuple[pd.Timestamp, float]]:
    """(data, factorul prețului ajustat față de bara anterioară) pentru fiecare |log r| > ln 3 din fereastră."""
    close = _window(frame, years)["Adj Close"].astype(float)
    lr = np.log(close).diff()
    big = lr[lr.abs() > JUMP_LOG]
    return [(pd.Timestamp(d), float(math.exp(v))) for d, v in big.items()]


def split_suspects(frame: pd.DataFrame, years: float) -> list[tuple[pd.Timestamp, float, float | None]]:
    """(data, raportul prețului ajustat față de bara anterioară, raportul volumului median după / înainte sau
    ``None``) pentru fiecare bară din fereastră care arată ca un split neajustat (misiunea 36, D2).

    Prețul: ≈ 1/k (split) sau ≈ k (split invers) pentru k din :data:`SPLIT_RATIOS`, la cel mult
    :data:`SPLIT_TOLERANCE`, sub saltul ×3. Volumul, când e informativ (cel puțin :data:`SPLIT_VOLUME_MIN_BARS` bare
    cu volum pozitiv de fiecare parte, nu constant): mediana pe :data:`SPLIT_VOLUME_BARS` bare după / înainte cel puțin
    √k (la splitul invers cel mult 1/√k), cu toleranța pe preț :data:`SPLIT_TOLERANCE_VOLUME` — o scădere reală de
    50% fără schimbarea volumului nu e semnalată. Fără volum informativ decide doar prețul (spus în mesaj)."""
    win = _window(frame, years)
    close = win["Adj Close"].astype(float).to_numpy()
    if len(close) < 2:
        return []
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = close[1:] / close[:-1]
    volume = win["Volume"].astype(float).to_numpy() if "Volume" in win else None
    out: list[tuple[pd.Timestamp, float, float | None]] = []
    ok = np.isfinite(ratio) & (ratio > 0)
    safe = np.where(ok, ratio, 1.0)
    near = np.zeros(len(ratio), dtype=bool)  # revizuirea r7: volumul se calculează doar lângă un raport de split
    for k in SPLIT_RATIOS:
        near |= (np.abs(safe * k - 1) <= SPLIT_TOLERANCE_VOLUME) | (np.abs(safe / k - 1) <= SPLIT_TOLERANCE_VOLUME)
    for i in np.flatnonzero(ok & near):
        r = float(ratio[i])
        if abs(math.log(r)) > JUMP_LOG:
            continue  # deja „Date suspecte” (jumps)
        at = i + 1  # bara cu saltul
        shift: float | None = None
        if volume is not None:  # doar barele cu volum pozitiv (o bară fără tranzacții nu face volumul neinformativ)
            before = volume[max(0, at - SPLIT_VOLUME_BARS):at]
            after = volume[at:at + SPLIT_VOLUME_BARS]
            before, after = before[before > 0], after[after > 0]
            near = np.concatenate([before, after])
            if len(before) >= SPLIT_VOLUME_MIN_BARS and len(after) >= SPLIT_VOLUME_MIN_BARS and np.ptp(near) > 0:
                shift = float(np.median(after) / np.median(before))
        for k in SPLIT_RATIOS:
            forward = abs(r * k - 1)  # splitul: prețul ÷ k
            reverse = abs(r / k - 1)  # splitul invers: prețul × k
            if shift is None:  # fără volum de comparat: doar prețul, cu toleranța strânsă
                hit = min(forward, reverse) <= SPLIT_TOLERANCE
            else:  # volumul mutat în sensul splitului (≥ √k la split, ≤ 1/√k la splitul invers)
                hit = ((forward <= SPLIT_TOLERANCE_VOLUME and shift >= math.sqrt(k))
                       or (reverse <= SPLIT_TOLERANCE_VOLUME and shift <= 1 / math.sqrt(k)))
            if hit:
                out.append((pd.Timestamp(win.index[at]), r, shift))
                break
    return out


def gaps(frame: pd.DataFrame, years: float) -> list[tuple[pd.Timestamp, pd.Timestamp, int]]:
    """(bara dinainte, bara de după, zile lucrătoare lipsă) pentru fiecare lacună de peste 10 zile lucrătoare."""
    idx = pd.DatetimeIndex(_window(frame, years).index)
    if len(idx) < 2:
        return []
    days = idx.values.astype("datetime64[D]")
    missing = np.busday_count(days[:-1] + np.timedelta64(1, "D"), days[1:])
    return [(idx[i], idx[i + 1], int(missing[i])) for i in np.flatnonzero(missing > GAP_BUSINESS_DAYS)]


def _factor_text(factor: float) -> str:
    return concat("×", num(factor, '.1f')) if factor >= 1 else concat("÷", num(1 / factor, '.1f'))


def quality_notices(symbol: str, frame: pd.DataFrame, years: float, dropped: Sequence[str] = (),
                    source: str | None = None, incomplete: Sequence[str] = (), incomplete_last: bool = False,
                    file: str | None = None) -> list[str]:
    """Avertismentele despre conținutul datelor (salturi, lacune, weekend, rânduri eliminate), cu datele lor.
    ``source`` = sursa prețurilor: la CSV, „re-descarcă” nu ajută (se recitește același fișier), deci indicația
    cere reexportarea (misiunea 37, E4)."""
    out = []
    found = jumps(frame, years)
    if found:
        listed = join(", ", [concat(fmt_date(d.date()), " (", _factor_text(f), ")") for d, f in found[:MAX_LISTED]])
        more = t("data_quality.more", n=len(found) - MAX_LISTED) if len(found) > MAX_LISTED else ""
        out.append(t("data_quality.jump", n=len(found), listed=listed + more))
    splits = split_suspects(frame, years)  # misiunea 36 (D2)
    if splits:
        items = [t("data_quality.split_item", date=fmt_date(d.date()), factor=_factor_text(f), volume=num(v, ".1f"))
                 if v is not None else t("data_quality.split_item_no_volume", date=fmt_date(d.date()),
                                         factor=_factor_text(f)) for d, f, v in splits[:MAX_LISTED]]
        more = t("data_quality.more", n=len(splits) - MAX_LISTED) if len(splits) > MAX_LISTED else ""
        out.append(t("data_quality.split", listed=join(", ", items) + more,
                     hint=hint("refresh_csv" if source == CsvProvider.name else "refresh")))
    holes = gaps(frame, years)
    if holes:
        a, b, n = max(holes, key=lambda x: x[2])
        out.append(t("data_quality.gap", n_gaps=len(holes), start=a.date(), end=b.date(), days=n,
                     limit=GAP_BUSINESS_DAYS))
    if not is_crypto_symbol(symbol):
        recent = pd.DatetimeIndex(_window(frame, years).index)
        weekend = recent[recent.dayofweek >= 5]
        if len(weekend):
            key = "data_quality.weekend_calendar" if is_calendar_daily(frame) else "data_quality.weekend_rows"
            out.append(t(key, n=len(weekend), dates=_dates(list(weekend))))
    if dropped:
        out.append(t("data_quality.dropped", n=len(dropped), dates=_dates(sorted(dropped))))
    if incomplete:  # misiunea 40 (E4, F9): rândurile CSV ignorate la citire (fără dată, fără Close sau tăiate)
        known = sorted(d for d in incomplete if d != "?")
        shown = join(", ", [x for x in (_dates(known) if known else "",
                                        t("data_quality.no_date", n=len(incomplete) - len(known))
                                        if len(known) < len(incomplete) else "") if x])
        last = t("data_quality.incomplete_last", date=fmt_date(pd.Timestamp(frame.index[-1]).date())) \
            if incomplete_last else ""
        out.append(t("data_quality.incomplete", file=file or "CSV", n=len(incomplete), dates=shown, last=last))
    return out


def age_notice(last_bar: pd.Timestamp | dt.date, now: dt.date | None = None) -> str | None:
    """„Date vechi” (peste 5 zile lucrătoare, înșală) / „Date expirate” (peste 30 de zile, blochează decizia)."""
    last = pd.Timestamp(last_bar).date()
    now = now or today()
    if now is None:
        return None
    days = (now - last).days
    if days <= 0:
        return None
    if days > EXPIRED_DAYS:
        return t("data_quality.expired", last=last, days=days, limit=EXPIRED_DAYS)
    business = int(np.busday_count(last + dt.timedelta(days=1), now + dt.timedelta(days=1)))
    if business > STALE_BUSINESS_DAYS:
        return t("data_quality.stale", last=last, business=business, limit=STALE_BUSINESS_DAYS)
    return None


def notices(symbol: str, frame: pd.DataFrame, years: float, dropped: Sequence[str] = (),
            now: dt.date | None = None, check_age: bool = True, source: str | None = None,
            incomplete: Sequence[str] = (), incomplete_last: bool = False, file: str | None = None) -> list[str]:
    """Toate avertismentele despre date, în ordinea: vârsta, apoi conținutul. ``check_age=False``: fără vârstă
    (misiunea 19: demo-ul, pe date sintetice cu date fixe)."""
    age = age_notice(frame.index[-1], now) if check_age else None
    return ([age] if age else []) + quality_notices(symbol, frame, years, dropped, source, incomplete, incomplete_last,
                                                    file)


__all__ = ["CRYPTO_SUFFIXES", "EXPIRED_DAYS", "GAP_BUSINESS_DAYS", "JUMP_LOG", "STALE_BUSINESS_DAYS", "TODAY_ENV",
           "WEEKEND_SHARE", "WEEKEND_WINDOW_DAYS", "age_notice", "gaps", "is_calendar_daily", "is_crypto_symbol",
           "jumps", "notices", "quality_notices", "split_suspects", "today", "weekend_share"]
