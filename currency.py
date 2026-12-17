"""currency.py — moneda de cotare a unui instrument: din rândul brokerului, altfel din sufixul simbolului.

Misiunea 35 (D1 din auditul M34): :func:`resolve_currency` e funcția UNICĂ folosită de analiză, scanare, „Comparare”,
linia de comandă și aplicație. Rândul brokerului (``ResolvedInstrument.currency``) are prioritate față de sufix: un ETF
londonez cotat în USD (``VUAA.UK``, rândul USD) nu mai e „GBP în pence” (cursul GBP × 0,01 dădea o poziție de ~75× prea
mare). Un rând care contrazice sufixul dă avertismentul :func:`mismatch_warning` („înșală”).

Misiunea 36 (E9): ordinea completă = valoarea manuală (``symbols.toml`` în folderul de date, coloana „Moneda
prețurilor” din „Listă”, ``--quote-currency``) > rândul brokerului > metadatele sursei (moneda raportată de Yahoo în
același răspuns, păstrată în cache: „GBp” = pence, „GBP” = lire) > legăturile > sufixul. Rândul dă moneda, iar
metadatele de acord cu el dau unitatea (un ETF londonez în lire cu rândul GBP nu mai e „în pence”, ~100× greșit).
Metadatele nu sunt presupuse corecte (Yahoo etichetează greșit unele ETF-uri londoneze): un conflict între surse
dă avertismentul :func:`data_warning` („înșală”). Un cod pe care programul nu-l poate converti e ignorat.

Contul utilizatorului e în EUR, iar proiectul nu descarcă și nu inventează cursuri de schimb. Pentru un instrument cotat
în altă monedă, sumele „în EUR” din rapoarte (poziție, costuri, P&L) sunt calculate ca și cum o unitate din moneda de
cotare ar valora 1 EUR, deci sunt aproximative; :func:`currency_warning` o spune explicit. Randamentele și
probabilitățile (fracții) nu depind de monedă.

Reguli (după maparea în simbol Yahoo, ``AAPL.US`` → ``AAPL``, ``VOD.UK`` → ``VOD.L``):

* ``.DE .PA .AS .MI .MC .BR .LS .HE .VI`` → EUR; ``.L`` → GBP, cotat în pence (GBp); ``.SW`` → CHF; ``.ST`` → SEK;
  ``.CO`` → DKK; ``.OL`` → NOK; ``.WA`` → PLN;
* ``.US`` (stil XTB) sau fără sufix → USD; crypto ``-USD`` → USD, ``-EUR`` → EUR (misiunea 15, A13-11: BTC-EUR era
  „monedă necunoscută”); o clasă de acțiuni americană fără bursă (``BRK-B``, ``BF-B``: o singură literă după cratimă)
  → USD;
* orice altceva (alt sufix, indici ``^…``, cursuri ``…=X``, contracte ``…=F``, ``-USDT`` — un stablecoin, nu chiar
  USD) → monedă necunoscută;
* înaintea sufixului (misiunea 30): un simbol legat de un instrument al brokerului (``symbol_links``: ``^GDAXI`` ↔
  ``DE40``, ``EURUSD=X`` ↔ ``EURUSD``) are moneda rândului brokerului (EUR, USD; ``^FTSE`` în GBP, puncte, nu pence).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

import datahome
import symbol_links
from data_manager import to_yahoo_symbol
from i18n import hint, lazy_texts, num, t

#: Sufix Yahoo → codul monedei.
SUFFIX_CURRENCY: dict[str, str] = {
    **{s: "EUR" for s in (".DE", ".PA", ".AS", ".MI", ".MC", ".BR", ".LS", ".HE", ".VI")},
    ".L": "GBP", ".SW": "CHF", ".ST": "SEK", ".CO": "DKK", ".OL": "NOK", ".WA": "PLN",
}
#: Sufixul cripto Yahoo → moneda (``BTC-EUR`` → EUR).
CRYPTO_CURRENCY: dict[str, str] = {"-USD": "USD", "-EUR": "EUR"}
#: Clasa de acțiuni americană în notația Yahoo (``BRK-B``): fără sufix de bursă, o literă după cratimă.
US_SHARE_CLASS = re.compile(r"[A-Z0-9]{1,6}-[A-Z]")


@dataclass(frozen=True)
class QuoteCurrency:
    """Moneda de cotare.

    Attributes:
        code: Codul ISO (``EUR``, ``GBP``…) sau ``None`` dacă nu poate fi stabilită sigur.
        minor_unit: Prețurile sunt în subunitate (pence la Londra: 100 pence = 1 GBP).
    """

    code: str | None
    minor_unit: bool = False

    @property
    def known(self) -> bool:
        return self.code is not None

    @property
    def is_eur(self) -> bool:
        return self.code == "EUR"

    @property
    def label(self) -> str:
        """Pentru text: ``EUR``, ``GBP (prețuri în pence)``, ``monedă necunoscută``."""
        if self.code is None:
            return t("currency.unknown")
        return t("currency.label.preturi_in_pence", code=self.code) if self.minor_unit else self.code

    def price_label(self, scale: float | None = None) -> str:
        """Eticheta unui preț: ``GBP`` dacă prețurile în pence au fost convertite (``scale`` 0.01), altfel ``GBp``."""
        if self.code is None:
            return "(" + t("currency.unknown") + ")"  # nu f-string: se reface în limba promptului (misiunea 38, E3)
        if self.minor_unit:
            return self.code if scale is not None and abs(scale - 0.01) < 1e-12 else "GBp"
        return self.code


@dataclass(frozen=True, eq=False)
class NotConverted(QuoteCurrency):
    """O monedă (sau subunitate) pe care programul nu o convertește: se poartă ca una necunoscută (fără curs), dar textele
    îi spun codul (misiunea 37, r7). Egală cu ``QuoteCurrency(None)``."""

    raw: str = ""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, QuoteCurrency) and (self.code, self.minor_unit) == (other.code, other.minor_unit)

    def __hash__(self) -> int:
        return hash((self.code, self.minor_unit))

    @property
    def label(self) -> str:
        return t("currency.not_converted", code=self.raw)

    def price_label(self, scale: float | None = None) -> str:
        """Codul, cât timp prețurile sunt cele ale sursei; prețurile înmulțite cu o scară (``--price-scale 0.01``) nu mai
        sunt în el: „(preț ZAc × 0,01)”, nici „ZAc”, nici „monedă necunoscută” (r8–r9)."""
        return self.raw if scale is None or abs(scale - 1.0) < 1e-12 else t("currency.scaled_price", code=self.raw,
                                                                            scale=scale)


def detect_currency(symbol: str) -> QuoteCurrency:
    """Moneda de cotare din sufixul simbolului (vezi docstring-ul modulului); necunoscută dacă nu e sigură."""
    raw = symbol.strip().upper()
    if not raw:
        return QuoteCurrency(None)
    linked = symbol_links.currency_of(raw)  # misiunea 30: tabelul brokerului înaintea sufixului
    if linked is not None:
        return QuoteCurrency(linked)
    if raw.endswith(".US"):
        return QuoteCurrency("USD")
    yahoo = to_yahoo_symbol(raw)
    for crypto, code in CRYPTO_CURRENCY.items():
        if yahoo.endswith(crypto):
            return QuoteCurrency(code)
    if yahoo.startswith("^") or "=" in yahoo:
        return QuoteCurrency(None)
    base, dot, suffix = yahoo.rpartition(".")
    if not dot:
        return QuoteCurrency("USD") if "-" not in yahoo or US_SHARE_CLASS.fullmatch(yahoo) else QuoteCurrency(None)
    code = SUFFIX_CURRENCY.get("." + suffix)
    if code is None:
        return QuoteCurrency(None)
    return QuoteCurrency(code, minor_unit=code == "GBP")


#: Misiunea 37 (E6): monedele pe care mecanismul de curs existent le ia la fel ca pe celelalte (``<COD>EUR=X`` din aceeași
#: sursă, ``fx.fx_for``): fără cerere de alt tip.
EXTRA_CODES: tuple[str, ...] = ("CAD", "JPY", "HKD", "AUD", "NZD", "SGD")
#: Misiunea 36 (E9): monedele pe care programul le poate converti (cele ale sufixelor, USD, EUR și
#: :data:`EXTRA_CODES`); o monedă a sursei sau o valoare manuală în afara lor nu se convertește și blochează decizia
#: (:func:`unconverted_warning`): fără curs, sumele ar fi „ca și cum 1 unitate = 1 EUR”.
KNOWN_CODES: frozenset[str] = frozenset({*SUFFIX_CURRENCY.values(), "USD", "EUR", *EXTRA_CODES})
#: Subunitățile pe care le raportează sursa sau rândul brokerului (cenți ZAR, agorot ILS, cenți USD, fils KWD): sutimi
#: ale unei monede pe care programul nu le convertește (altfel prețul ar fi de ~100×).
SUBUNIT_CODES: frozenset[str] = frozenset({"ZAc", "ILA", "USX", "KWF", "ZAC"})
#: Formele cu subunitate (Yahoo: „GBp” = pence; „GBX” e aceeași unitate în alte surse).
MINOR_FORMS: dict[str, str] = {"GBp": "GBP", "GBX": "GBP"}
#: Alegerile câmpului „Moneda prețurilor” (``auto`` = fără valoare manuală).
MANUAL_CHOICES: tuple[str, ...] = ("auto", "GBp", "GBP", "USD", "EUR", *EXTRA_CODES)
#: Fișierul valorilor manuale, în folderul de date; secțiunea și cheia (simbolul, cu majuscule).
SYMBOLS_FILE = "symbols.toml"
MANUAL_SECTION = "quote_currency"


def is_cents_form(raw: str) -> bool:
    """„USd”, „EUr”, „ZAc”: două majuscule și o literă mică (sutimi ale monedei), nu o monedă scrisă normal („Usd”)."""
    return raw not in MINOR_FORMS and re.fullmatch(r"[A-Z]{2}[a-z]", raw) is not None


def is_subunit(text: str) -> bool:
    """O subunitate pe care programul nu o convertește (ZAc, ILA, USX, KWF, „USd” …)."""
    return text in SUBUNIT_CODES or is_cents_form(text)


def parse_currency(text: str | None) -> QuoteCurrency | None:
    """„GBp” → GBP în pence, „GBP” → lire, „USD” …; gol, necunoscut sau o monedă pe care programul n-o convertește →
    ``None`` (sursa e ignorată)."""
    raw = str(text or "").strip()
    if not raw:
        return None
    if raw in MINOR_FORMS:
        return QuoteCurrency(MINOR_FORMS[raw], minor_unit=True)
    code = raw.upper()
    if code == "GBX":
        return QuoteCurrency("GBP", minor_unit=True)
    if is_cents_form(raw):  # „USd”, „EUr”: forma cu cenți, nu moneda (misiunea 37, E6)
        return None
    return QuoteCurrency(code) if code in KNOWN_CODES else None


def parse_manual(text: str | None) -> str | None:
    """Valoarea manuală dată (câmpul din „Listă”, ``--quote-currency``, ``symbols.toml``): forma ei canonică sau
    ``None`` pentru „auto” / gol.

    Raises:
        ValueError: o valoare pe care programul n-o cunoaște (mesaj cu alegerile)."""
    raw = str(text or "").strip()
    if not raw or raw.lower() == "auto":
        return None
    q = parse_currency(raw)
    if q is None:
        raise ValueError(t("currency.manual_invalid", value=raw, choices=", ".join(MANUAL_CHOICES)))
    return "GBp" if q.minor_unit else str(q.code)


def symbols_path(folder: Path | str | None = None) -> Path:
    """``symbols.toml`` din folderul de date (``folder``; implicit :func:`datahome.data_dir`)."""
    return Path(folder) / SYMBOLS_FILE if folder is not None else datahome.data_dir() / SYMBOLS_FILE


def symbol_key(symbol: str) -> str:
    """Cheia unui simbol în ``symbols.toml``: forma Yahoo cu majuscule (``ZZGB.UK`` = ``zzgb.l`` = ``ZZGB.L``), ca
    valoarea să fie găsită oricum e scris simbolul (Listă, scanare, TradingView) — revizuirea M36, r5."""
    return to_yahoo_symbol(symbol.strip().upper()).upper()


def manual_table(folder: Path | str | None = None) -> dict[str, str]:
    """Valorile manuale din ``symbols.toml``, cu cheile canonice (:func:`symbol_key`) și doar valorile text; un
    fișier lipsă sau stricat → gol."""
    try:
        data = tomllib.loads(symbols_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    table = data.get(MANUAL_SECTION)
    if not isinstance(table, dict):
        return {}
    return {symbol_key(str(k)): v for k, v in table.items() if isinstance(v, str)}


def manual_currency(symbol: str, folder: Path | str | None = None) -> str | None:
    """Valoarea manuală a simbolului din ``symbols.toml`` (după cheia canonică): forma canonică; o valoare necunoscută
    scrisă de mână rămâne ca atare (misiunea 37, E6: :func:`resolve_currency` o semnalează, nu o ignoră); un fișier
    lipsă sau stricat → ``None`` (moneda se stabilește automat)."""
    value = manual_table(folder).get(symbol_key(symbol))
    try:
        return parse_manual(value) if value is not None else None
    except ValueError:
        return value.strip() or None


@dataclass(frozen=True)
class ResolvedCurrency:
    """Moneda folosită de cifre și de unde vine (misiunea 35; misiunea 36: și metadatele sursei, valoarea manuală).

    Attributes:
        quote: Moneda și unitatea cu care se calculează (cursul, pence, etichetele prețurilor).
        suffix: Ce spune doar simbolul (:func:`detect_currency`: legătura cu brokerul, apoi sufixul).
        source: ``manual``, ``row`` (rândul brokerului), ``source`` (metadatele sursei), ``link``, ``suffix`` sau
            ``unknown``.
        row: Codul din rândul brokerului (``None`` fără rând).
        data: Moneda raportată de sursă (``None`` fără ea sau necunoscută).
        manual: Valoarea manuală (forma canonică, ``None`` fără ea).
        unconverted: Codul pe care programul nu-l convertește (misiunea 37, E6: rândul, sursa sau valoarea manuală); cu
            el sumele în EUR și cantitatea sunt greșite (``None`` dacă moneda se convertește sau nu se știe nimic).
    """

    quote: QuoteCurrency
    suffix: QuoteCurrency
    source: str
    row: str | None = None
    data: QuoteCurrency | None = None
    manual: str | None = None
    unconverted: str | None = None
    #: Ce raportează sursa când programul nu o convertește, lângă un rând care decide (doar pentru avertisment).
    raw_data: str | None = None

    @property
    def conflict(self) -> bool:
        """Rândul brokerului spune altă monedă decât un sufix CUNOSCUT (o monedă care nu se convertește are avertismentul
        ei, misiunea 37)."""
        return (self.unconverted is None and self.source == "row" and self.suffix.code is not None
                and self.quote.code != self.suffix.code)

    @property
    def data_conflicts(self) -> tuple[str, ...]:
        """Misiunea 36 (E9): dezacordurile în care intră valoarea manuală sau metadatele sursei (cel cu sufixul, fără
        ele, rămâne :attr:`conflict`): ``manual_row``, ``row_data`` (codul), ``data_suffix`` (codul sau unitatea)."""
        if self.unconverted is not None:  # un singur avertisment pentru un fapt
            return ()
        if self.source == "manual":
            out = ["manual_row"] if self.row is not None and self.row != self.quote.code else []  # primul: textul M36
            # misiunea 40 (E5): și moneda raportată de sursă (codul sau unitatea), sau un cod pe care nu-l convertim
            if (self.raw_data is not None if self.data is None
                    else (self.data.code, self.data.minor_unit) != (self.quote.code, self.quote.minor_unit)):
                out.append("manual_data")
            return tuple(out)
        out = []
        if self.row is not None and (self.raw_data is not None
                                     or (self.data is not None and self.data.code != self.row)):
            out.append("row_data")
        if (self.row is None and self.data is not None and self.suffix.code is not None
                and (self.data.code, self.data.minor_unit) != (self.suffix.code, self.suffix.minor_unit)):
            out.append("data_suffix")
        return tuple(out)


def resolve_currency(symbol: str, row_currency: str | None = None, source_currency: str | None = None,
                     manual: str | None = None) -> ResolvedCurrency:
    """Moneda instrumentului: ``manual`` > rândul brokerului (``row_currency``) > metadatele sursei
    (``source_currency``, din cache) > :func:`detect_currency` (legătura, apoi sufixul).

    Un rând de acord cu sufixul dă exact rezultatul sufixului (VOD.L / VOD.UK cu rândul GBP rămân „GBP în pence”), iar
    cu metadatele de acord cu el unitatea lor (un ETF în lire); un rând diferit dă moneda lui, fără subunitate (pence
    doar pentru GBP la Londra). Fără rând, metadatele (cunoscute) bat sufixul. Fără metadate și fără valoare manuală,
    rezultatul e exact cel din misiunea 35.
    """
    suffix = detect_currency(symbol)
    row = (row_currency or "").strip().upper() or None
    raw_source = (source_currency or "").strip()
    data = parse_currency(source_currency)
    man = parse_currency(manual) if manual else None
    canon = ("GBp" if man.minor_unit else man.code) if man is not None else None
    if man is not None:  # misiunea 40 (E5): codul neconvertit al sursei rămâne doar pentru avertisment (ca la rând)
        other = raw_source if raw_source and data is None else None
        return ResolvedCurrency(man, suffix, "manual", row, data, canon, raw_data=other)
    # misiunea 37 (E6): o valoare manuală pe care programul n-o convertește (scrisă de mână în symbols.toml)
    if manual is not None and str(manual).strip():
        text = str(manual).strip()
        return ResolvedCurrency(NotConverted(None, raw=text), suffix, "manual", row, data, None, text)
    if row is not None and is_subunit(row):  # rândul e o subunitate (ZAC, ILA, USX …): nu se convertește
        return ResolvedCurrency(NotConverted(None, raw=row), suffix, "row", row, data, None, row)
    if row is not None:
        # o subunitate raportată de sursă lângă un rând (ZAR + „ZAc”): rândul e moneda, dar prețul e în sutimi (nu se
        # poate converti: ar ieși de ~100×)
        if raw_source and data is None and is_subunit(raw_source):
            return ResolvedCurrency(NotConverted(None, raw=raw_source), suffix, "row", row, data, None, raw_source)
        if data is not None and data.code == row:
            return ResolvedCurrency(data, suffix, "row", row, data)
        # altă monedă raportată de sursă, pe care programul n-o convertește (EUR pe rând, CZK în sursă): rândul decide,
        # dar dezacordul se spune, ca la o monedă știută
        other = raw_source if raw_source and data is None and raw_source.upper() != row else None
        if row != suffix.code:
            return ResolvedCurrency(QuoteCurrency(row), suffix, "row", row, data, raw_data=other)
        return ResolvedCurrency(suffix, suffix, "row", row, data, raw_data=other)
    if data is not None:
        return ResolvedCurrency(data, suffix, "source", None, data)
    if raw_source:  # sursa spune o monedă pe care programul n-o convertește (CZK, ZAc …): nu presupunem sufixul
        return ResolvedCurrency(NotConverted(None, raw=raw_source), suffix, "source", None, None, None, raw_source)
    linked = symbol_links.currency_of(symbol.strip().upper()) is not None
    return ResolvedCurrency(suffix, suffix, "link" if linked else "suffix" if suffix.code else "unknown")


def mismatch_warning(symbol: str, resolved: ResolvedCurrency) -> str | None:
    """Avertismentul „moneda din rândul brokerului (USD) diferă de cea dedusă din sufix (GBP) …” sau ``None``."""
    if not resolved.conflict:
        return None
    return t("currency.row_vs_suffix", symbol=symbol.strip().upper(), row=resolved.quote.code,
             suffix=resolved.suffix.code)


def _shown(q: QuoteCurrency | None) -> str:
    return q.label if q is not None else t("currency.unknown")


def data_warning(symbol: str, resolved: ResolvedCurrency) -> str | None:
    """Misiunea 36 (E9): avertismentul „înșală” când valoarea manuală sau metadatele sursei nu se potrivesc cu rândul
    brokerului / sufixul (aceeași regulă ``currency_mismatch`` ca :func:`mismatch_warning`), sau ``None``."""
    kinds = resolved.data_conflicts
    if not kinds:
        return None
    sym = symbol.strip().upper()
    common = {"symbol": sym, "used": _shown(resolved.quote), "hint": hint("quote_currency")}
    if kinds[0] == "manual_row":
        return t("currency.data_warning.manual_row", row=resolved.row, **common)
    if kinds[0] == "manual_data":  # misiunea 40 (E5)
        return t("currency.data_warning.manual_data", data=resolved.raw_data or _shown(resolved.data), **common)
    if kinds[0] == "row_data":
        return t("currency.data_warning.row_data", data=resolved.raw_data or _shown(resolved.data), **common)
    return t("currency.data_warning.data_suffix", suffix=_shown(resolved.suffix), **common)


def decided_by(resolved: ResolvedCurrency) -> str | None:
    """Revizuirea M36 (r5): sursa care a schimbat moneda față de ce spune doar simbolul — ``manual`` sau ``source``
    (metadatele, și când rândul dă codul, iar ele unitatea); ``None`` = rezultatul obișnuit (rândul, sufixul), deci
    antetul rămâne cel de dinainte."""
    if resolved.source == "manual":
        return "manual"
    if resolved.data is None or resolved.quote != resolved.data:
        return None
    if resolved.source == "source":
        return "source" if resolved.quote != resolved.suffix else None
    # rândul a dat codul: metadatele contează doar dacă au schimbat unitatea față de ce ar fi dat rândul singur (r7)
    alone = resolved.suffix if resolved.row == resolved.suffix.code else QuoteCurrency(resolved.row)
    return "source" if resolved.quote != alone else None


def source_label(source: str) -> str:
    """De unde vine moneda, pentru antetul raportului (``manual`` / ``row`` / ``source`` / ``link`` / ``suffix``)."""
    return t(f"currency.source.{source}")


def rate_text(rate: float) -> str:
    """Cursul afișat: 4 zecimale, ca înainte; sub 0,01 (JPY, KRW …) 6, ca 4 cifre semnificative să rămână."""
    return num(rate, ".4f" if abs(rate) >= 0.01 else ".6f")


def unconverted_warning(symbol: str, resolved: ResolvedCurrency) -> str | None:
    """Misiunea 37 (E6): moneda de cotare nu se convertește în EUR — sumele și numărul de unități sunt greșite (blochează
    decizia); ``None`` dacă se convertește sau nu se știe nimic despre ea (avertismentul vechi rămâne)."""
    if resolved.unconverted is None:
        return None
    return t("currency.unconverted", symbol=symbol.strip().upper(), code=resolved.unconverted,
             hint=hint("quote_currency"))


def currency_warning(cur: QuoteCurrency) -> str | None:
    """Avertismentul pentru un instrument care nu e cotat în EUR (``None`` pentru EUR); fără curs."""
    if cur.is_eur:
        return None
    rate = f"1 {cur.code} = 1 EUR" if cur.code else t("currency.currency_warning.1_unitate_de")
    return (t("currency.currency_warning.instrumentul_e_cotat", label=cur.label, rate=rate))


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "UNKNOWN": "currency.unknown",
})
