"""„Unde găsesc asta?” (misiunea 32, A2): de unde își ia utilizatorul fiecare valoare din contul sau platforma
brokerului.

Un singur registru (:data:`FIELDS`): id-ul câmpului → ce face programul când câmpul rămâne gol. Textele afișate stau
în cataloage (``locales/ro.json`` / ``en.json``):

* ``where.<id>`` — textul GENERIC, valabil la orice broker (una-două fraze: unde se vede valoarea);
* ``where.missing.<variantă>`` — fraza de final, aleasă după efectul REAL al câmpului gol (ce scrie raportul).
  „lasă implicitul; raportul îl marchează «implicit generic — verifică la broker»” doar unde raportul chiar are
  această etichetă (pragurile de marjă, rulajul); altfel fraza adevărată (necunoscut, 0, curs automat …). Etichetele
  vin din ``broker.origin_labels``, deci textul și raportul nu se pot despărți.

Textele unui broker anume (calea exactă din platforma lui) stau DOAR în adaptorul lui:
``brokers/adapters/<broker>/help.toml`` (``[where.<limbă>]``, cheile = id-urile de aici). Un câmp gol sau un marcaj
(``TODO_…_xStation_cale_<id>``, scris de autor ca să știe ce mai are de completat) = textul nu e cunoscut: se arată
doar textul generic. Un marcaj nu ajunge niciodată la utilizator (testat).

Doar biblioteca standard + ``i18n`` (fără pandas / Streamlit): îl folosesc aplicația și liniile de comandă.
"""

from __future__ import annotations

import html
import re
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import i18n
from i18n import t

#: Adaptoarele livrate cu programul (aceeași cale ca ``broker.ADAPTERS_DIR``; aici fără importul lui ``broker``).
ADAPTERS_DIR = Path(__file__).resolve().parent / "brokers" / "adapters"
HELP_FILE = "help.toml"
#: Marcajul unui text încă nescris (autorul îl înlocuiește cu calea din platformă).
MARKER_RE = re.compile(r"TODO_\w[\w.\-]*?_xStation_cale", re.I)  # orice nume, ca gărzile pachetului (M40 E6)

#: Ce face programul cu un câmp gol (cheia frazei de final ``where.missing.<variantă>``).
MISSING_VARIANTS: tuple[str, ...] = (
    "generic",          # eticheta „implicit generic — verifică la broker” (origin_labels.generic)
    "generic_value",    # valoarea din profil, altfel cea generică, eticheta „implicit generic” (origin_labels.implicit)
    "unknown_spread",   # profilul, altfel spread 0 „0 (necunoscut)” + avertisment
    "unknown_swap",     # profilul, altfel finanțare 0 + avertismentul „swap necunoscut”
    "zero_rule",        # regula din profil, altfel 0 și raportul spune că profilul nu are regula
    "derived",          # spread-ul acțiunii = spread CFD − markup (origin_labels.derivat)
    "no_floor",         # fără minim: nicio comparație cu minimul brokerului
    "automatic",        # cursul descărcat automat
    "example_account",  # contul exemplu (NOMINAL_CAPITAL), spus în avertismente
    "required",         # fără valoare nu pornesc analizele reale
    "optional_order",   # levierul rămâne cel din profil / generic
    "optional_quote",   # spread-ul vine din câmpul de deasupra sau din profil
    "optional_docs",    # costurile din profil sau necunoscute, raportul spune ce lipsește
    "lot_default",      # „implicit”: fracțiuni la CFD, unități întregi la acțiuni; pasul presupus e notat
    "info",             # doar informativ (TER-ul)
    "symbol",           # mesajul de eroare arată formatele acceptate
)


@dataclass(frozen=True)
class Field:
    """Un câmp cu o valoare din contul / platforma brokerului."""

    id: str
    missing: str

    def __post_init__(self) -> None:
        if self.missing not in MISSING_VARIANTS:
            raise ValueError(f"where_help: {self.id}: {self.missing}")


#: Registrul câmpurilor (inventarul misiunii 32, ``out/m32_inventar_campuri.md``), în ordinea în care apar.
FIELDS: dict[str, Field] = {f.id: f for f in (
    Field("account_currency", "required"),
    Field("capital", "example_account"),
    Field("margin_warning", "generic"),
    Field("margin_closeout", "generic"),
    Field("leverage", "generic_value"),
    Field("order_margin", "optional_order"),
    Field("order_value", "optional_order"),
    Field("monthly_turnover", "generic"),
    Field("documents", "optional_docs"),
    Field("commission_pct", "zero_rule"),
    Field("commission_min", "zero_rule"),
    Field("commission_fixed", "zero_rule"),
    Field("spread", "unknown_spread"),
    Field("spread_floor", "no_floor"),
    Field("shares_spread", "derived"),
    Field("bid_ask", "optional_quote"),
    Field("swap", "unknown_swap"),
    Field("financing", "unknown_swap"),
    Field("fx_fee", "zero_rule"),
    Field("fx_rate", "automatic"),
    Field("lot_step", "lot_default"),
    Field("ter", "info"),
    Field("symbol", "symbol"),
)}


#: Câmpurile asistentului de profil (``profile_wizard.QUESTION_BOUNDS``) și ale formularului „Costuri” al asistentului
#: de broker → id-ul ajutorului.
PROFILE_FIELDS: dict[str, str] = {
    "leverage_cfd": "leverage", "closeout_level": "margin_closeout", "margin_warning_level": "margin_warning",
    "commission_shares_pct": "commission_pct", "commission_shares_min": "commission_min",
    "commission_cfd_pct": "commission_pct", "fx_fee_shares_pct": "fx_fee", "fx_fee_cfd_pct": "fx_fee",
    "spread_floor_cfd_pct": "spread_floor",
}


def _field(field_id: str) -> Field:
    if field_id not in FIELDS:
        raise KeyError(f"where_help: unknown field {field_id!r}")  # mesaj pentru programator, nu pentru utilizator
    return FIELDS[field_id]


def generic_text(field_id: str) -> str:
    """Textul generic al câmpului (orice broker), în limba curentă."""
    return t(f"where.{_field(field_id).id}")


def missing_text(field_id: str) -> str:
    """Fraza de final: ce face programul când câmpul rămâne gol (cu etichetele reale ale raportului)."""
    variant = _field(field_id).missing
    params: dict[str, object] = {}
    if variant in ("generic", "generic_value", "derived", "optional_order"):
        params = {"generic": t("broker.origin_labels.generic"), "implicit": t("broker.origin_labels.implicit"),
                  "derived": t("broker.origin_labels.derivat")}
    elif variant == "unknown_spread":
        params = {"unknown": t("broker.resolve_instrument.0_necunoscut")}
    elif variant == "example_account":
        from instrument import NOMINAL_CAPITAL  # leneș: instrument trage numpy (liniile de comandă îl au deja)

        params = {"nominal": NOMINAL_CAPITAL}
    return t(f"where.missing.{variant}", **params)


@lru_cache(maxsize=16)
def _read(path: str, mtime_ns: int) -> dict:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}  # un fișier stricat = doar textele generice (ajutorul nu oprește aplicația)


def broker_file(broker: str | None, adapters_dir: Path | str | None = None) -> Path | None:
    """``help.toml`` al adaptorului brokerului (``None`` fără broker sau fără fișier)."""
    if not broker:
        return None
    path = Path(adapters_dir or ADAPTERS_DIR) / str(broker).strip().lower() / HELP_FILE
    return path if path.is_file() else None


def _broker_data(broker: str | None, adapters_dir: Path | str | None = None) -> dict:
    path = broker_file(broker, adapters_dir)
    if path is None:
        return {}
    return _read(str(path), path.stat().st_mtime_ns)


def is_marker(text: str) -> bool:
    """Textul e încă marcajul autorului (nescris), nu o cale reală."""
    return bool(MARKER_RE.search(text or ""))


def broker_text(field_id: str, broker: str | None, lang: str | None = None,
                adapters_dir: Path | str | None = None) -> str | None:
    """Calea din platforma brokerului pentru câmp, în limba dată (implicit cea curentă); ``None`` dacă lipsește, e
    goală sau e încă marcaj."""
    _field(field_id)
    data = _broker_data(broker, adapters_dir)
    value = ((data.get("where") or {}).get(lang or i18n.current()) or {}).get(field_id)
    if not isinstance(value, str) or not value.strip() or is_marker(value):
        return None
    return value.strip()


def broker_name(broker: str | None, adapters_dir: Path | str | None = None) -> str:
    """Numele afișat al brokerului din ``help.toml`` (``display_name``), altfel numele profilului."""
    data = _broker_data(broker, adapters_dir)
    name = data.get("display_name")
    return name.strip() if isinstance(name, str) and name.strip() else str(broker or "")


def paragraphs(field_id: str, broker: str | None = None, adapters_dir: Path | str | None = None) -> list[str]:
    """Textul ajutorului, pe paragrafe: generic, apoi (dacă e scris) calea la brokerul ales, apoi fraza de final."""
    out = [generic_text(field_id)]
    specific = broker_text(field_id, broker, adapters_dir=adapters_dir)
    if specific:
        out.append(t("where.broker_line", broker=broker_name(broker, adapters_dir), text=specific))
    out.append(missing_text(field_id))
    return out


def html_block(field_id: str, broker: str | None = None, adapters_dir: Path | str | None = None) -> str:
    """Blocul pliabil (``<details>``) afișat sub câmp. HTML, nu ``st.expander``: Streamlit nu permite expandere
    imbricate, iar multe câmpuri sunt deja într-un expander sau într-un formular."""
    body = "".join(f"<p>{html.escape(p)}</p>" for p in paragraphs(field_id, broker, adapters_dir))
    return (f'<details class="qr-where" data-field="{html.escape(field_id)}">'
            f"<summary>{html.escape(t('where.title'))}</summary>{body}</details>")


def cli_text(field_id: str) -> str:
    """Textul pentru ``--help`` (doar generic; ``%`` dublat pentru argparse)."""
    text = generic_text(field_id)
    return t("where.cli", text=text[:1].lower() + text[1:]).replace("%", "%%")


def pending_markers(broker: str, adapters_dir: Path | str | None = None) -> list[tuple[str, str]]:
    """``(limbă, id)`` pentru textele brokerului încă marcaj sau goale (lista „de completat”)."""
    data = _broker_data(broker, adapters_dir)
    out = []
    for lang, section in sorted((data.get("where") or {}).items()):
        for field_id, value in (section or {}).items():
            if field_id in FIELDS and (not isinstance(value, str) or not value.strip() or is_marker(value)):
                out.append((lang, field_id))
    return out


def unknown_keys(broker: str, adapters_dir: Path | str | None = None) -> list[str]:
    """Cheile din ``help.toml`` care nu sunt câmpuri din :data:`FIELDS` (greșeli de scriere)."""
    data = _broker_data(broker, adapters_dir)
    return sorted({f"{lang}.{k}" for lang, section in (data.get("where") or {}).items()
                   for k in (section or {}) if k not in FIELDS})


__all__ = ["ADAPTERS_DIR", "FIELDS", "Field", "HELP_FILE", "MARKER_RE", "MISSING_VARIANTS", "PROFILE_FIELDS", "broker_file",
           "broker_name", "broker_text", "cli_text", "generic_text", "html_block", "is_marker", "missing_text",
           "paragraphs", "pending_markers", "unknown_keys"]
