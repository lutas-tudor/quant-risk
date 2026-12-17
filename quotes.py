"""quotes.py — spread-ul din cotațiile văzute în platformă (bid / ask), în locul unui procent scris de mână.

Spread-ul complet = (ask − bid) / prețul mediu, cu prețul mediu = (ask + bid) / 2. Exemplu (o cotație inventată):
Sell 206,12 / Buy 206,71 → 0,59 / 206,415 = 0,286%. Fără un preț de intrare dat, intrarea = prețul mediu
(execuția adaugă jumătatea de spread la intrare, deci o cumpărare la piață ajunge la ask). Dacă e dat și un spread în
procente care diferă cu peste :data:`SPREAD_TOLERANCE` (relativ) de cel din bid/ask, câștigă bid/ask, cu avertisment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from broker import pct_text
from i18n import concat, lazy_texts, num, t

#: Abaterea relativă peste care un spread dat în procente e considerat în contradicție cu bid/ask.
SPREAD_TOLERANCE = 0.10


@dataclass(frozen=True)
class Quote:
    """O cotație văzută în platformă: bid (Sell) și ask (Buy), cu ask > bid > 0."""

    bid: float
    ask: float

    @property
    def mid(self) -> float:
        return (self.ask + self.bid) / 2

    @property
    def spread_pct(self) -> float:
        """Spread-ul complet (bid–ask) ca fracție din prețul mediu."""
        return (self.ask - self.bid) / self.mid

    def describe(self) -> str:
        return t("quotes.describe.bid_ask_din", bid=self.bid, ask=self.ask, spread_pct=pct_text(self.spread_pct),
                 mid=self.mid)

    def origin(self, where: str) -> str:
        """Sursa pentru proveniență: „calculat din bid/ask 206.12 / 206.71, linia de comandă”."""
        return concat(t("quotes.from_quote"), " ", num(self.bid, 'g'), " / ", num(self.ask, 'g'), ", ", where)


def make_quote(bid: float | None, ask: float | None, names: tuple[str, str] = ("--bid", "--ask")) -> Quote | None:
    """Cotația din cele două valori (``None`` dacă lipsesc amândouă).

    Raises:
        ValueError: doar una dată, valori nenumerice / nepozitive sau ask ≤ bid.
    """
    if bid is None and ask is None:
        return None
    if bid is None or ask is None:
        raise ValueError(t("quotes.make_quote.si_se_dau", names=names[0], names2=names[1],
                           p1=names[0] if bid is None else names[1]))
    if not (math.isfinite(bid) and math.isfinite(ask) and ask > bid > 0):
        raise ValueError(t("quotes.make_quote.cotatia_trebuie_sa", names=names[0], bid=bid, names2=names[1], ask=ask))
    return Quote(float(bid), float(ask))


def spread_from_quote(quote: Quote, given: float | None, given_name: str) -> tuple[float, str | None]:
    """Spread-ul folosit (cel din bid/ask) și avertismentul când ``given`` (un spread dat în procente) diferă cu peste
    :data:`SPREAD_TOLERANCE` relativ."""
    spread = quote.spread_pct
    if given is not None and abs(given - spread) > SPREAD_TOLERANCE * spread + 1e-12:
        return spread, (t("quotes.spread_from_quote.difera_cu_peste", given_name=given_name, given=pct_text(given),
                          p1=SPREAD_TOLERANCE * 100, describe=quote.describe()))
    return spread, None


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    # FROM_QUOTE: Sursa spread-ului în tabelul de proveniență (originea rămâne „manual”: valoarea vine de la utilizator
    "FROM_QUOTE": "quotes.from_quote",
})


__all__ = ["make_quote", "Quote", "spread_from_quote", "SPREAD_TOLERANCE"]
