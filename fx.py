"""fx.py — cursul valutar pentru sumele din moneda contului (EUR), pentru instrumentele cotate în altă monedă.

Prețurile, nivelurile și simularea rămân în moneda instrumentului; doar SUMELE (capitalul, bugetul de risc, poziția,
costurile, marja, valoarea așteptată) sunt în moneda contului, convertite cu un curs spot FIX pe tot orizontul:
``ExecutionPlan.fx_rate`` = câte unități din moneda contului valorează 1 unitate din moneda instrumentului (ex. 1 GBP =
1.15 EUR). Riscul valutar (variația cursului pe orizont) NU e modelat — spus explicit peste tot.

Data cursului e păstrată (``FxRate.as_of``) și comparată cu data prețurilor: peste :data:`FX_STALE_DAYS` zile (sau
dacă actualizarea perechii a eșuat) cursul e marcat „VECHI” în antet, cu un avertisment. Misiunea 22 (E2): și peste
pragul de zile lucrătoare de la ultima închidere a perechii până azi (``fresh_days``, configurabil: Setări → Avansat /
``--fx-fresh-days``, implicit :data:`FX_FRESH_DAYS`); un curs proaspăt face avertismentul de conversie informativ
(:func:`fx_notice` începe atunci cu „Conversie automată:”), unul vechi îl lasă „înșală”. :func:`fx_sensitivity` =
efectul unei mișcări de ±10% a cursului asupra P&L-ului în EUR (acțiuni / ETF: toată valoarea poziției e în moneda
instrumentului; CFD: doar rezultatul tranzacției) — o sensibilitate, NU o simulare a cursului.

Cursul: ``--fx-rate`` (prioritar) sau ultima închidere a perechii Yahoo ``<instrument><cont>=X`` (ex. ``GBPEUR=X``),
încărcată prin ``DataManager`` ca orice simbol (descărcată la prima folosire, apoi din cache, actualizată incremental;
dacă actualizarea eșuează se folosește ultima valoare din cache și sursa o spune). Fără curs → :class:`FxError` (mesaj
clar, nu o estimare). Instrumentele în moneda contului sau cu monedă necunoscută nu sunt convertite (rezultate identice cu
înainte; la moneda necunoscută rămâne avertismentul existent).
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from currency import QuoteCurrency, detect_currency, rate_text
from data_manager import CsvProvider, DataManager, DataManagerError, SourceUnavailableError
from i18n import concat, hint, join, lazy_texts, num, t

ACCOUNT_CURRENCY = "EUR"
#: Un curs mai vechi decât prețurile cu peste atâtea zile calendaristice e marcat „VECHI”.
FX_STALE_DAYS = 5
#: Misiunea 22 (E2): valoarea IMPLICITĂ a pragului „curs proaspăt” — ultima închidere a perechii de cel mult atâtea zile
#: lucrătoare (până azi). Pragul folosit vine din configurare (``AnalysisParams.fx_fresh_days``, ``--fx-fresh-days``).
FX_FRESH_DAYS = 3
#: Misiunea 22 (E4): un curs introdus manual care diferă de ultimul curs din cache cu STRICT peste atât (relativ) primește
#: un avertisment (un curs inversat, 1 EUR = ? USD, diferă cu ~25%; un curs în pence, de 100 de ori). Nu se refuză.
FX_MANUAL_TOLERANCE = 0.10
#: Mișcarea cursului din sensibilitate (±10%).
FX_MOVE = 0.10


class FxError(ValueError):
    """Cursul nu poate fi stabilit (perechea nu se poate încărca, valoare invalidă, cont în altă monedă)."""


@dataclass(frozen=True)
class FxRate:
    """1 unitate din moneda instrumentului = ``rate`` unități din moneda contului (spot, fix pe orizont)."""

    base: str
    quote: str
    rate: float
    source: str
    as_of: dt.date | None = None  # data închiderii perechii (None = curs dat de tine)
    stale: bool = False  # actualizarea a eșuat, mai vechi decât prețurile cu peste FX_STALE_DAYS sau peste fresh_days
    age_days: int | None = None  # câte zile e mai vechi decât prețurile
    update_failed: bool = False
    business_age: int | None = None  # zile lucrătoare de la închiderea perechii până azi (sau până la data prețurilor)
    fresh_days: int = FX_FRESH_DAYS  # pragul „curs proaspăt” folosit (din configurare)
    manual: bool = False  # introdus manual (--fx-rate / câmpul „Curs valutar” din „Analiză”)
    manual_warning: str | None = None  # E4: cursul introdus diferă mult de ultimul curs din cache (sau None)
    local_warning: str | None = None  # misiunea 38 (E5): CSV-ul perechii nu s-a putut citi (cursul salvat) sau None

    @property
    def label(self) -> str:
        return concat(f"1 {self.base} = ", rate_text(self.rate), f" {self.quote}")

    @property
    def fresh(self) -> bool:
        """Misiunea 22 (E2): curs introdus manual sau o închidere recentă (nu „VECHI”) → avertismentul de conversie e
        informativ."""
        return not self.stale

    @property
    def stale_reason(self) -> str:
        """De ce e „VECHI” (actualizarea eșuată, mai vechi decât prețurile, peste pragul de zile lucrătoare)."""
        if self.age_days is not None and self.age_days > FX_STALE_DAYS:
            return t("fx.label_with_date.de_zile_mai", age_days=self.age_days)
        if self.update_failed:
            return t("fx.label_with_date.actualizarea_a_esuat")
        return t("fx.stale.business", business=self.business_age or 0, limit=self.fresh_days)

    @property
    def label_with_date(self) -> str:
        """„1 USD = 0.9200 EUR (Yahoo USDEUR=X, închiderea din 31.12.2025)” + „ — VECHI (31.12.2025; …)”, dacă e cazul."""
        text = concat(self.label, " (", self.source, ")")
        if self.stale:  # misiunea 22 (E3): „VECHI (<data>; motivul)”
            text += (t("fx.label_with_date.vechi_date", date=self.as_of, why=self.stale_reason)
                     if self.as_of is not None else t("fx.label_with_date.vechi", why=self.stale_reason))
        return text

    def checked_against(self, prices_as_of: Any, today: dt.date | None = None,
                        fresh_days: int | None = None) -> "FxRate":
        """Același curs, cu vârsta față de data prețurilor și marcajul „vechi” (un curs dat de tine nu are dată).

        Misiunea 22 (E2): ``business_age`` = zilele lucrătoare de la închiderea perechii până la ``today`` (azi, când
        verificarea vârstei e activă; altfel data prețurilor); peste ``fresh_days`` (configurarea, implicit
        :data:`FX_FRESH_DAYS`) cursul e „VECHI”."""
        limit = self.fresh_days if fresh_days is None else int(fresh_days)
        if limit < 1:  # închiderea de azi a perechii nu există încă în timpul zilei → cel puțin 1
            raise ValueError(t("fx.fresh_days_invalid", value=limit))
        if self.as_of is None or prices_as_of is None:
            return replace(self, fresh_days=limit)
        prices = pd.Timestamp(prices_as_of).date()
        age = (prices - self.as_of).days
        ref = today or prices
        business = max(0, int(np.busday_count(self.as_of + dt.timedelta(days=1), ref + dt.timedelta(days=1))))
        return replace(self, age_days=age, business_age=business, fresh_days=limit,
                       stale=self.update_failed or age > FX_STALE_DAYS or business > limit)


def pair_symbol(base: str, quote: str = ACCOUNT_CURRENCY) -> str:
    """Simbolul Yahoo al perechii: ``GBPEUR=X`` = câți EUR valorează 1 GBP."""
    return f"{base}{quote}=X"


def cached_rate(base: str, manager: DataManager | None, quote: str = ACCOUNT_CURRENCY) -> tuple[float, dt.date] | None:
    """Misiunea 22 (E4): ultimul curs din cache (``DataManager.peek``, FĂRĂ rețea) și data lui, sau ``None``."""
    if manager is None:
        return None
    try:
        frame = manager.peek(pair_symbol(base, quote))
    except (DataManagerError, OSError, ValueError):  # un cache stricat nu oprește verificarea
        return None
    if frame is None or "Close" not in frame:
        return None
    close = frame["Close"].dropna()
    if close.empty or not math.isfinite(float(close.iloc[-1])) or float(close.iloc[-1]) <= 0:
        return None
    return float(close.iloc[-1]), pd.Timestamp(close.index[-1]).date()


def manual_check(manual: float, base: str, quote: str = ACCOUNT_CURRENCY,
                 reference: tuple[float, dt.date] | None = None) -> str | None:
    """Misiunea 22 (E4): avertismentul pentru un curs introdus manual care diferă de ultimul curs din cache cu STRICT
    peste :data:`FX_MANUAL_TOLERANCE` (relativ; +1e-12 pentru virgula mobilă), altfel ``None``. Același text sub
    câmpul din „Analiză” și în registrul de avertismente al analizei (linia de comandă și aplicația)."""
    if reference is None or not math.isfinite(manual) or manual <= 0:
        return None
    ref, when = reference
    diff = manual / ref - 1.0
    if abs(diff) <= FX_MANUAL_TOLERANCE + 1e-12:
        return None
    return t("fx.manual_check.differs", label=concat(f"1 {base} = ", rate_text(manual), f" {quote}"),
             p1=abs(diff) * 100, ref=concat(f"1 {base} = ", rate_text(ref), f" {quote}"), date=when, base=base, quote=quote,
             tol=FX_MANUAL_TOLERANCE * 100)


def fx_for(symbol: str, manager: DataManager | None, manual: float | None = None,
           account: str = ACCOUNT_CURRENCY, as_of: Any = None,
           currency: QuoteCurrency | None = None) -> FxRate | None:
    """Cursul pentru ``symbol``; ``None`` dacă instrumentul e în moneda contului sau moneda lui nu e cunoscută.

    ``currency`` = moneda rezolvată de :func:`currency.resolve_currency` (rândul brokerului înaintea sufixului,
    misiunea 35); fără ea, moneda din simbol (:func:`detect_currency`), ca înainte.

    Raises:
        FxError: cont în altă monedă decât EUR, curs manual invalid sau perechea nu se poate încărca.
    """
    if account != ACCOUNT_CURRENCY:
        raise FxError(t("fx.fx_for.conversia_valutara_e", account_currency=ACCOUNT_CURRENCY, account=account))
    cur = currency if currency is not None else detect_currency(symbol)
    if cur.code is None or cur.code == account:
        return None
    if manual is not None:  # misiunea 22 (E4): „introdus manual”, prioritar față de cache și descărcare
        if not math.isfinite(manual) or manual <= 0:
            raise FxError(t("fx.fx_for.fx_rate_trebuie", code=cur.code, account=account, manual=manual,
                            field=hint("fx_rate_field")))
        warning = manual_check(float(manual), cur.code, account, cached_rate(cur.code, manager, account))
        return FxRate(cur.code, account, float(manual), hint("fx_manual_source"), manual=True,
                      manual_warning=warning)
    pair = pair_symbol(cur.code, account)
    # misiunea 22 (E3): ce faci când lipsește cursul — în linia de comandă --fx-rate, în aplicație fără linia de comandă
    missing = hint("fx_rate_missing", code=cur.code, account=account)
    if manager is None:
        raise FxError(t("fx.fx_for.cursul_nu_poate", pair=pair, code=cur.code, account=account, hint=missing))
    try:
        # fără internet, cu perechea în cache: ultima valoare din cache (``loaded.stale``) → „VECHI (<data>; …)”
        loaded = manager.load(pair)
    except SourceUnavailableError as exc:  # fără internet: nu „curs inexistent” (misiunea 15, A13-08)
        raise FxError(t("fx.fx_for.sursa_indisponibila", pair=pair, code=cur.code, account=account,
                        hint=hint("fx_rate_offline", code=cur.code, account=account))) from exc
    except DataManagerError as exc:
        raise FxError(t("fx.fx_for.cursul_nu_e", pair=pair, exc=exc, code=cur.code, account=account,
                        hint=missing)) from exc
    frame = loaded.frame
    close = frame["Close"].dropna() if "Close" in frame else None
    if close is None or close.empty or not math.isfinite(float(close.iloc[-1])) or float(close.iloc[-1]) <= 0:
        raise FxError(t("fx.fx_for.cursul_nu_are", pair=pair, code=cur.code, account=account, hint=missing))
    failed = t("fx.fx_for.actualizarea_cursului_a") if loaded.stale else ""
    # sursa reală a perechii (misiunea 39, r1): un CSV al ei nu e „Yahoo”
    csv = getattr(manager, "price_source", lambda s: None)(pair) == CsvProvider.name
    source = t("fx.fx_for.csv_inchiderea_din" if csv else "fx.fx_for.yahoo_inchiderea_din", pair=pair,
               index=close.index[-1], failed=failed)
    rate = FxRate(cur.code, account, float(close.iloc[-1]), source, as_of=pd.Timestamp(close.index[-1]).date(),
                  stale=bool(loaded.stale), update_failed=bool(loaded.stale),
                  local_warning=loaded.warning if loaded.local_file else loaded.source_note)
    return rate.checked_against(as_of)


def fx_stale_notice(fx: FxRate | None) -> str | None:
    """„Curs valutar vechi: …” (o singură dată, sus) sau ``None``."""
    if fx is None or not fx.stale:
        return None
    if fx.age_days is not None and fx.age_days > FX_STALE_DAYS:
        why = t("fx.fx_stale_notice.e_cu_de", age_days=fx.age_days, fx_stale_days=FX_STALE_DAYS)
    elif fx.update_failed:
        why = t("fx.fx_stale_notice.actualizarea_perechii_a")
    else:  # misiunea 22 (E2): peste pragul de zile lucrătoare de la ultima închidere
        why = t("fx.fx_stale_notice.business", business=fx.business_age or 0, limit=fx.fresh_days)
    return (t("fx.fx_stale_notice.curs_valutar_vechi", label=fx.label, source=fx.source, why=why, quote=fx.quote,
              hint=hint("fx_rate")))


@dataclass(frozen=True)
class FxSensitivity:
    """Efectul unei mișcări a cursului (±``move``) asupra P&L-ului mediu în moneda contului, la orizontul ``horizon``."""

    pair: str  # „EURUSD”
    horizon: str
    basis: str  # „valoarea poziției la ieșire” (acțiuni / ETF) sau „rezultatul tranzacției” (CFD)
    exposed: float  # suma expusă, EUR (mediana modelelor)
    up: float  # efectul în EUR dacă moneda contului se apreciază cu ``move`` (ex. EURUSD +10%)
    down: float  # dacă se depreciază cu ``move``
    move: float = FX_MOVE
    label: str = field(default_factory=lambda: t("fx.fx_sensitivity_label"))
    outcomes: tuple[tuple[str, float], ...] = ()  # CFD: rezultatul brut mediu la țintă / la stop (EUR), mediana modelelor


def fx_sensitivity(execution: Any, horizon: str, fx: FxRate | None, move: float = FX_MOVE) -> FxSensitivity | None:
    """±``move`` pe cursul EUR/moneda instrumentului, aplicat la ieșire. Acțiuni / ETF: toată valoarea poziției la ieșire
    e în moneda instrumentului; CFD: doar rezultatul (marja stă în EUR). Fără simulare a cursului; separat de riscul
    instrumentului (aceleași ieșiri, aceleași costuri)."""
    if fx is None or execution is None:
        return None
    stats = [by_h[horizon] for by_h in execution.stats.values() if horizon in by_h]
    if not stats or any(s.mean_gross is None for s in stats):
        return None
    outcomes: list[tuple[str, float]] = []
    if execution.instrument.is_cfd:
        basis, exposed = t("fx.fx_sensitivity.rezultatul_tranzactiei"), float(np.median([s.mean_gross for s in stats]))
        plan = execution.plan  # cu derivă zero rezultatul MEDIU e ≈ 0: efectul real e pe rezultatele concrete
        for name, ratio in ((t("fx.fx_sensitivity.la_tinta"), plan.target_ratio),
                            (t("fx.fx_sensitivity.la_stop"), plan.stop_ratio)):
            if ratio is not None:
                outcomes.append((name, plan.notional * (ratio - 1.0)))
    else:
        basis = t("fx.fx_sensitivity.valoarea_pozitiei_la")
        exposed = float(np.median([s.mean_exit_value for s in stats]))
    return FxSensitivity(f"{fx.quote}{fx.base}", horizon, basis, exposed,
                         exposed * (1 / (1 + move) - 1), exposed * (1 / (1 - move) - 1), move, outcomes=tuple(outcomes))


def _eur(x: float) -> str:
    """Sumă cu semn, fără „-0.00”."""
    return num(0.0 if abs(x) < 0.005 else x, '+,.2f')


def fx_sensitivity_lines(s: FxSensitivity | None) -> list[str]:
    """Textul secțiunii „Risc valutar (sensibilitate, nu simulare)” (raport, prompt, consolă)."""
    if s is None:
        return []
    pct = concat(num(s.move * 100, 'g'), "%")
    lines = [t("fx.fx_sensitivity_lines.euro_mai_puternic", pair=s.pair, pct=pct, up=_eur(s.up), down=_eur(s.down),
               horizon=s.horizon, basis=s.basis, exposed=_eur(s.exposed))]
    if s.outcomes:
        parts = join("; ", [t("fx.fx_sensitivity_lines.eur_brut_eur", name=name, v=_eur(v),
                              eur=_eur(v * (1 / (1 + s.move) - 1)), eur2=_eur(v * (1 / (1 - s.move) - 1)))
                            for name, v in s.outcomes])
        lines.append(t("fx.fx_sensitivity_lines.la_cfd_rezultatul", pair=s.pair, pct=pct, parts=parts))
    return lines + [
        t("fx.fx_sensitivity_lines.cursul_nu_e")]


def fx_notice(fx: FxRate, cur: QuoteCurrency) -> str:
    """Avertismentul de la începutul raportului / promptului / consolei / aplicației, în locul celui „1 GBP = 1 EUR”.

    Misiunea 22 (E2): cu un curs proaspăt (sau introdus manual) textul începe cu „Conversie automată:” → gravitatea
    „informativ” (``alerts.RULES``, aceeași cheie ``currency``); cu un curs vechi rămâne textul de dinainte („înșală”),
    lângă avertismentul „Curs valutar vechi”. Registrul se reface din text în raport și în prompt, deci gravitatea e
    decisă aici, o singură dată."""
    key = "fx.fx_notice.fresh" if fx.fresh else "fx.fx_notice.instrumentul_e_cotat"
    return t(key, label=cur.label, quote=fx.quote, label2=fx.label, source=fx.source, t=t("fx.fx_risk_note"))


def fx_scope_line(fx: FxRate) -> str:
    """Linia din metodologie."""
    return (t("fx.fx_scope_line.cursul_valutar_sumele", quote=fx.quote, label=fx.label, source=fx.source,
              base=fx.base, t=t("fx.fx_risk_note")))


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "FX_RISK_NOTE": "fx.fx_risk_note",
    "FX_SENSITIVITY_LABEL": "fx.fx_sensitivity_label",
})


__all__ = ["ACCOUNT_CURRENCY", "cached_rate", "fx_for", "FX_FRESH_DAYS", "FX_MANUAL_TOLERANCE", "FX_MOVE", "fx_notice",
           "fx_scope_line", "fx_sensitivity", "fx_sensitivity_lines", "FX_STALE_DAYS", "fx_stale_notice", "FxError",
           "FxRate", "FxSensitivity", "manual_check", "pair_symbol"]
