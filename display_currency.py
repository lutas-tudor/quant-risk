"""display_currency.py — moneda în care se AFIȘEAZĂ sumele analizei: a contului sau a instrumentului (misiunea 27).

Doar afișare. Calculele (simularea, execuția, costurile, EV-ul) rămân în moneda contului; aici se schimbă numai
textul: o sumă în moneda contului (:class:`Money`) se scrie în moneda de afișare a contextului (:func:`displaying`),
cu eticheta ei (:data:`CUR` în șabloane: ``"{ev} {cur}"``). În afara contextului (raportul obișnuit, promptul,
consola) totul rămâne în moneda contului, caracter cu caracter ca înainte.

Conversia are o singură funcție, :func:`to_instrument` (inversa :func:`to_account`, testate dus-întors), cu ACELAȘI
curs ca analiza (``fx.FxRate.rate``: cursul introdus manual are prioritate), pe unitatea principală a monedei (GBP,
nu pence). Taxa de conversie a brokerului nu se adaugă a doua oară: e deja în sumele contului, ca orice cost.

Textele deja calculate (avertismente, „Pe scurt”, antetul) se refac în moneda de afișare din rețetele lor, ca pentru
limba promptului (``i18n.relang_deep`` în :func:`displaying`): o :class:`Money` din parametrii unei rețete se
formatează la refacere în moneda contextului de atunci.
"""

from __future__ import annotations

import contextlib
import contextvars
from dataclasses import dataclass
from typing import Any, Iterator

#: Moneda contului: singura în care se calculează (``fx.ACCOUNT_CURRENCY``, ``wizard.NON_EUR_MESSAGE``).
ACCOUNT = "EUR"
#: Pozițiile comutatorului „Sume afișate în”: moneda contului (implicit) / moneda instrumentului.
MODES: tuple[str, ...] = ("account", "instrument")
DEFAULT_MODE = "account"


@dataclass(frozen=True)
class DisplayCurrency:
    """Moneda de afișare: ``code`` (eticheta de lângă sume) și ``rate`` = câte unități din moneda contului valorează
    o unitate din moneda afișată (moneda contului: 1)."""

    code: str = ACCOUNT
    rate: float = 1.0

    def __post_init__(self) -> None:
        if not (self.rate > 0 and self.rate != float("inf")):
            raise ValueError(f"rate {self.rate!r}")

    @property
    def is_account(self) -> bool:
        return self.code == ACCOUNT


ACCOUNT_DISPLAY = DisplayCurrency()
_current: contextvars.ContextVar[DisplayCurrency] = contextvars.ContextVar("quant_risk_display_currency",
                                                                           default=ACCOUNT_DISPLAY)


def to_instrument(amount: float, rate: float) -> float:
    """O sumă din moneda contului în moneda instrumentului: ``amount / rate`` (``rate`` = moneda contului pentru 1
    unitate din moneda instrumentului, cursul analizei). SINGURA conversie a afișării."""
    return float(amount) / rate


def to_account(amount: float, rate: float) -> float:
    """Inversa lui :func:`to_instrument` (verificarea dus-întors din teste)."""
    return float(amount) * rate


def current() -> DisplayCurrency:
    """Moneda de afișare a contextului (implicit moneda contului)."""
    return _current.get()


@contextlib.contextmanager
def displaying(display: DisplayCurrency | None) -> Iterator[DisplayCurrency]:
    """Temporar, sumele (:class:`Money`) și eticheta :data:`CUR` sunt în ``display`` (``None`` = moneda contului)."""
    token = _current.set(display or ACCOUNT_DISPLAY)
    try:
        yield _current.get()
    finally:
        _current.reset(token)


def shown(amount: float) -> float:
    """Valoarea afișată a unei sume din moneda contului, în moneda contextului."""
    return to_instrument(amount, current().rate)


class Money(float):
    """O sumă în moneda contului care se scrie în moneda de afișare a contextului.

    E un ``float`` (aceeași valoare în calcule, aceleași comparații), doar formatarea (``format``, ``i18n.num``,
    șabloanele cu specificație, ex. ``{ev:+,.2f}``) trece prin :func:`shown`. Rețetele ``i18n`` o păstrează, deci un
    text refăcut în alt context își convertește sumele."""

    def __format__(self, spec: str) -> str:
        return format(shown(float(self)), spec)

    def __reduce__(self) -> tuple[Any, ...]:
        return (Money, (float(self),))

    def __repr__(self) -> str:
        return f"Money({float(self)!r})"


def money(amount: float | None) -> Money | None:
    """``amount`` ca :class:`Money` (``None`` rămâne ``None``)."""
    return None if amount is None else Money(amount)


#: De ce sumele rămân în moneda contului chiar cu „moneda instrumentului” aleasă (cheile ``display_currency.reason.*``).
REASONS: tuple[str, ...] = ("same", "unknown", "not_converted", "no_rate", "stale")


@dataclass(frozen=True)
class DisplayChoice:
    """Moneda instrumentului pentru o analiză: ``display`` (codul și cursul analizei) sau ``None`` cu ``reason``
    (:data:`REASONS`); ``rate_label`` = cursul cu data și sursa, pentru textul de lângă sume."""

    display: DisplayCurrency | None
    reason: str | None = None
    code: str | None = None  # moneda instrumentului (GBP și la prețuri în pence), dacă e cunoscută
    rate_label: str = ""

    @property
    def available(self) -> bool:
        return self.display is not None

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.display.code if self.display else self.code,
                "rate": self.display.rate if self.display else None, "reason": self.reason,
                "rate_label": self.rate_label}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "DisplayChoice":
        data = data or {}
        rate, code = data.get("rate"), data.get("code")
        display = DisplayCurrency(str(code), float(rate)) if rate and code else None
        return cls(display, data.get("reason"), code, str(data.get("rate_label") or ""))


def instrument_display(currency: Any, fx: Any) -> DisplayChoice:
    """Moneda instrumentului pentru afișare, cu ACELAȘI curs ca analiza (``fx.FxRate``: cursul introdus manual are
    prioritate, pe unitatea principală — GBP la prețurile în pence). Fără ea (``display`` = ``None``): instrumentul e
    în moneda contului (``same``), moneda nu e cunoscută (``unknown``) sau programul nu o convertește
    (``not_converted``, ``code`` = codul ei: ZAc, CZK …), cursul lipsește (``no_rate``) sau e „VECHI” (``stale``) —
    atunci nu se inventează un curs, sumele rămân în moneda contului."""
    code = getattr(currency, "code", None)
    if code is None:
        raw = getattr(currency, "raw", "")  # currency.NotConverted (misiunea 37, r8)
        return DisplayChoice(None, "not_converted", raw) if raw else DisplayChoice(None, "unknown")
    if code == ACCOUNT:
        return DisplayChoice(None, "same", code)
    if fx is None:
        return DisplayChoice(None, "no_rate", code)
    label = str(getattr(fx, "label_with_date", "") or "")
    if getattr(fx, "stale", False):
        return DisplayChoice(None, "stale", code, label)
    return DisplayChoice(DisplayCurrency(code, float(fx.rate)), None, code, label)


def reason_text(choice: DisplayChoice) -> str:
    """De ce sumele rămân în moneda contului (``""`` când moneda instrumentului se poate folosi)."""
    from i18n import t

    if choice.reason is None:
        return ""
    return t(f"display_currency.reason.{choice.reason}", code=choice.code or "", rate=choice.rate_label,
             account=ACCOUNT)


def status_text(choice: DisplayChoice, mode: str) -> str:
    """Rândul de lângă sume: în ce monedă sunt și de ce (comutatorul pe ``mode``, :data:`MODES`)."""
    from i18n import t

    if mode != "instrument":
        return t("display_currency.status.account", account=ACCOUNT)
    if choice.display is None:
        return t("display_currency.status.fallback", account=ACCOUNT, reason=reason_text(choice))
    return t("display_currency.status.instrument", code=choice.display.code, rate=choice.rate_label,
             account=ACCOUNT)


class _Code:
    """Codul monedei de afișare a contextului, pentru șabloane: ``t(cheie, ev=money(x), cur=CUR)`` → ``"… EUR"``.
    Un singur obiect; rețetele îl păstrează, deci un text refăcut primește codul contextului de atunci."""

    def __format__(self, spec: str) -> str:
        return format(current().code, spec)

    def __str__(self) -> str:
        return current().code

    def __repr__(self) -> str:
        return "CUR"

    def __reduce__(self) -> str:
        return "CUR"


CUR = _Code()


__all__ = ["ACCOUNT", "ACCOUNT_DISPLAY", "CUR", "DEFAULT_MODE", "DisplayChoice", "DisplayCurrency", "MODES", "Money",
           "REASONS", "current", "displaying", "instrument_display", "money", "reason_text", "shown", "status_text",
           "to_account", "to_instrument"]
