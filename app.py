"""app.py — interfața locală (Streamlit): listă de urmărire, analiză, comparare, istoric, calibrare, setări.

Pornire: ``run_app.bat`` sau ``streamlit run app.py``. Pentru directoare separate (teste, verificări):
``streamlit run app.py -- --data-dir D --reports-dir R --instrument-config F [--csv-dir C]`` sau variabilele
``QUANT_RISK_DATA_DIR`` / ``QUANT_RISK_REPORTS_DIR`` / ``QUANT_RISK_INSTRUMENT_TOML`` / ``QUANT_RISK_CSV_DIR``.

Aici e doar afișarea și starea sesiunii; tot ce calculează sau salvează e în ``services.py`` (testat separat).
Nimic nu pleacă din calculator: datele vin prin yfinance + cache-ul local, promptul ajunge doar în clipboard.
"""

from __future__ import annotations

import os
import sys

import streamlit as st

import i18n  # doar biblioteca standard: limba aleasă (language.txt), înaintea importurilor grele


def _loading_text() -> str:
    """Mesajul paginii de încărcare, în limba aleasă (încă nealeasă: în ambele limbi)."""
    lang = os.environ.get(i18n.LANG_ENV) or i18n.saved_language(i18n.data_dir())
    langs = [lang] if lang in i18n.LANGS else list(i18n.LANGS)
    return "  \n".join(str(i18n.tr(x, "app.loading")) for x in langs)


# Misiunea 15 (A13-25): la prima rulare a serverului importurile de mai jos (pandas, matplotlib, simularea) durează —
# după o instalare nouă ~1 minut, cât Windows și antivirusul verifică fișierele noi; pagina era goală tot acest timp.
# Mesajul apare înaintea lor și dispare după; la rulările următoare modulele sunt deja încărcate, iar slotul rămâne gol
# (același loc în pagină la fiecare rulare, deci tab-urile nu se mută în arbore).
_LOADING = st.empty()
#: Numele afișat (titlul paginii și al ferestrei de aplicație) și sigla (``tools/make_icon.py``).
APP_TITLE = "quant_risk"
APP_ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "quant_risk.png")


def page_icon() -> str:
    """Sigla ca iconiță a paginii; fără fișier (o copie incompletă), iconița generică de dinainte."""
    return APP_ICON if os.path.isfile(APP_ICON) else ":material/query_stats:"


# Misiunea 25: titlul și sigla se pun înaintea mesajului de încărcare (după slotul lui: testul M15 execută doar
# partea de dinaintea slotului, fără Streamlit pornit), ca fereastra să le aibă din prima secundă
# (altfel, la prima deschidere, bara de titlu arăta „app · Streamlit” cât se încarcă modulele).
st.set_page_config(page_title=APP_TITLE, page_icon=page_icon(), layout="wide")
if "services" not in sys.modules:
    _LOADING.info(_loading_text())

import contextlib
import copy
import functools
import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, Callable

import pandas as pd

import datahome
import display_currency as dcur
import jobs
import levels_text
import report_builder
import run_archive
import services
import tail_note
import target_first_note
from console import setup_file_log
from alerts import BLOCKS, INFO, severity_label
from broker import profile_status
import basis
from data_manager import DataManager, DataManagerError, load_notes
from instrument import INSTRUMENT_KINDS, NOMINAL_CAPITAL, InstrumentConfig
from drift_compare import ALL, build_drift_html, category_heading, drift_label, findings
from journal import JournalError, build_evaluation_html, interpretation_lines
from pipeline import build_data_manager
from scan import SORT_KEYS, default_descending
from services import AnalysisParams, AppPaths, ItemAnalysis, ItemFailure
from simulation import DECISION_PATHS, LEVELS_MODES, MODEL_ORDER
from store import STATUSES, DuplicateItemError, Store, StoreError, WatchItem, status_labels
from version import BETA_LABEL, __version__
from errors import friendly
from sanitize import register_symbols
import logging
import currency  # misiunea 36 (E9): alegerile coloanei „Moneda prețurilor”
from currency import rate_text
import instrument
import simulation
import broker
import drift_compare
from i18n import t

_LOADING.empty()

logger = logging.getLogger("app")

#: Tab-urile (identificatori; eticheta vine din catalog: ``app.tab.<id>``).
TAB_IDS = ("list", "analysis", "compare", "history", "calibration", "settings", "feedback", "about")
#: Criteriile de sortare din „Comparare” cu etichetă proprie în catalog (restul se afișează ca atare: CVaR, P5 ...).
_SORT_TEXT_KEYS = ("prob_loss", "median", "vol", "mdd", "ratio", "spread", "target", "target_first")


def sort_labels() -> dict[str, str]:
    """Etichetele criteriilor de sortare, în limba curentă."""
    out = {"cvar": "CVaR", "p5": "P5", "p95": "P95", "mdd_p5": "MDD P5", "stop": "P(stop)",
           "price": t("col.price"), "symbol": t("col.symbol")}
    out.update({k: t(f"app.sort.{k}") for k in _SORT_TEXT_KEYS})
    return out


def drift_labels() -> dict[str, str]:
    """Derivele din Setări (cheia salvată → eticheta în limba curentă)."""
    return {k: t(f"app.drift.{k}") for k in ("zero", "historical", "risk_free")}


# --------------------------------------------------------------------------- #
# Ajutoare
# --------------------------------------------------------------------------- #
@st.cache_resource(show_spinner=False)
def get_manager(cache_dir: str, csv_dir: str | None) -> DataManager:
    """Un singur DataManager per cache (lock-ul lui face încărcările sigure între reîncărcări)."""
    return build_data_manager(cache_dir, "1d", csv_dir)


def show_error(exc: BaseException, where: str) -> None:
    """O eroare ca mesaj în limbaj simplu (fără traceback în pagină); detaliile tehnice merg în jurnal (curățat)."""
    logger.error("%s: %s: %s", where, type(exc).__name__, exc, exc_info=exc)
    f = friendly(exc)
    st.error(f"**{f.title}** {f.action}")
    if f.detail:
        st.caption(t("app.show_error.detail", detail=f.detail))


def pct(x: float | None, d: int = 1) -> str:
    return i18n.pct(x, d)


def flash(page: str, kind: str, message: str) -> None:
    """Mesaj care rămâne vizibil după ``st.rerun()``, afișat doar în pagina care l-a emis."""
    st.session_state.setdefault(f"flash_{page}", []).append((kind, message))


def show_flash(page: str) -> None:
    for kind, message in st.session_state.pop(f"flash_{page}", []):
        getattr(st, kind)(message)


def state(key: str, default: Any) -> Any:
    if key not in st.session_state:
        st.session_state[key] = default
    return st.session_state[key]


def safe_items(store: Store, statuses: list[str] | None = None) -> list[WatchItem]:
    try:
        return store.list_items(statuses)
    except StoreError as exc:
        st.error(t("app.safe_items.lista_nu_poate", exc=exc))
        return []


def select_next(key: str, item_id: int) -> None:
    """Cere selectarea unui element la următoarea afișare a alegerii ``key`` (sigur și după ce widget-ul a fost creat
    în rularea curentă — Streamlit nu permite schimbarea lui direct atunci)."""
    st.session_state[f"{key}__next"] = item_id


def item_picker(label: str, items: list[WatchItem], key: str) -> WatchItem | None:
    """Alegere după id (selecția rămâne aceeași între reîncărcări; o valoare veche, ștearsă, revine la primul)."""
    if not items:
        return None
    by_id = {i.id: i for i in items}
    pending = st.session_state.pop(f"{key}__next", None)
    if pending in by_id:
        st.session_state[key] = pending
    if st.session_state.get(key) not in by_id:
        st.session_state[key] = next(iter(by_id))
    chosen = st.selectbox(label, list(by_id), format_func=lambda i: by_id[i].label, key=key)
    return by_id[chosen]


def target_first_help(drift: str, levels_mode: str) -> str:
    """Explicația lui P(țintă înainte de stop): eticheta întreagă („reper geometric (derivă zero)”), fraza cardului și
    metoda nivelurilor — aceeași în cardul analizei și în coloana din „Comparare” (misiunea 19)."""
    full = target_first_note.card_tag(drift)
    return ((f"{full[:1].upper()}{full[1:]}: " if full else "") + target_first_note.card_note(drift) + ". "
            + levels_text.probability_help(levels_mode))


def styled(frame: pd.DataFrame) -> Any:
    """Tabelul cu numerele în formatul limbii (misiunea 8.1): un ``pandas.Styler`` peste valorile numerice — doar
    textul afișat se schimbă, sortarea pe coloană rămâne numerică. Fără ``format`` în ``column_config`` pe aceste
    coloane: el ar avea prioritate (Streamlit) și ar readuce punctul zecimal."""
    shown, formats = services.display_frame(frame)  # misiunea 12: lipsurile numerice „—”, nu „None”
    if not formats:
        return frame
    return shown.style.format({col: functools.partial(services.format_display, spec=spec)
                               for col, spec in formats.items()})


def file_actions(path: Path | None, key: str, prompt_path: Path | None = None, name: str | None = None,
                 report_suffix: str = "") -> None:
    """Deschide în browser + descarcă (raportul și, opțional, promptul); ``name`` = numele descărcărilor (fără
    extensie), altfel ``services.download_name``; ``report_suffix`` = doar la raport (ex. ``_USD``, misiunea 27)."""
    if path is None or not path.is_file():
        st.caption(t("app.file_actions.raportul_nu_mai"))
        return
    cols = st.columns(3)
    if cols[0].button(t("app.file_actions.deschide_in_browser"), key=f"{key}_open"):
        if not services.open_in_browser(path):
            st.warning(t("app.file_actions.browserul_nu_a"))
    cols[1].download_button(t("app.file_actions.descarca_raportul_html"), path.read_bytes(),
                            file_name=f"{name}{report_suffix}.html" if name else services.download_name(path),
                            mime="text/html",
                            key=f"{key}_dl", help=t("app.file_actions.fisier_autonom_se"))
    if prompt_path is not None and prompt_path.is_file():
        cols[2].download_button(t("app.file_actions.descarca_promptul"), prompt_path.read_bytes(),
                                file_name=f"{name}_prompt.txt" if name else services.download_name(prompt_path),
                                mime="text/plain", key=f"{key}_dlp")


#: Misiunea 42: registrul câmpurilor numerice respinse în rularea de acum a scriptului (``{cheie: mesaj}``), golit la
#: începutul fiecărei rulări (``_main``); porțile butoanelor îl citesc (:func:`fields_ok`).
NUM_REJECTED = "_num_rejected"
_LANG_SUFFIX = "__lang"  # limba în care e scris textul unui câmp numeric (la schimbarea limbii, textul e rescris)
_LANG_TEXT = "__langtext"  # textul respins în limba lui, păstrat la schimbarea limbii (doar el, nu o editare)
_SEEN = "__seen"  # limba aplicației la ultima afișare a câmpului (o schimbare de limbă între două afișări)
_SHOWN = "__shown"  # misiunea 43: ultimul text scris în câmp de program (ecoul doar după o editare a utilizatorului)
NUM_REJECTED_IN = "_num_rejected_in"  # misiunea 43: {cheie: [id-urile expanderelor care conțin câmpul]}, pe rulare
NUM_REJECTED_LAST = "_num_rejected_last"  # misiunea 43: NUM_REJECTED_IN din rularea ANTERIOARĂ (expanderele)
_SECTION = "_num_section"  # misiunea 43: expanderele în care se desenează acum (id, nume), pentru registru
_OPENED = "_num_opened"  # misiunea 43: expanderele deschise pentru un câmp respins — rămân deschise toată sesiunea
_OPEN_NOW = "_num_open_now"  # misiunea 43: expanderele desenate deschise în rularea de acum
_LOADED = "_num_loaded"  # misiunea 43: prima rulare a sesiunii s-a terminat (vezi :func:`_open_rejected_at_load`)


@contextlib.contextmanager
def field_expander(label: str, *, sid: str, expanded: bool = False) -> Any:
    """Misiunea 43 (E3): un expander cu câmpuri numerice (``sid`` = id stabil, independent de limbă) — deschis dacă un
    câmp desenat în el a fost respins în rularea anterioară (într-un formular: la interacțiunea de după „Salvează”) și
    apoi deschis toată sesiunea: un expander fără cheie urmează proprietatea ``expanded`` (Streamlit 1.66), deci
    True → False l-ar închide sub utilizator după corectare. Câmpurile lui se află singure (registrul ține expanderele
    în care e desenat fiecare câmp), fără liste scrise de mână; numele lui intră în mesajul porții."""
    last = st.session_state.get(NUM_REJECTED_LAST) or {}
    opened = st.session_state.setdefault(_OPENED, set())
    if any(sid in sids for sids in last.values()):
        opened.add(sid)
    is_open = expanded or sid in opened
    if is_open:
        st.session_state.setdefault(_OPEN_NOW, set()).add(sid)
    stack = st.session_state.setdefault(_SECTION, [])
    with st.expander(label, expanded=is_open) as box:
        stack.append((sid, _field_label(str(label))))
        try:
            yield box
        finally:
            stack.pop()


def _open_rejected_at_load() -> None:
    """Misiunea 43 (revizuirea E3): la ÎNCĂRCAREA paginii (prima rulare a sesiunii), o valoare salvată respinsă dintr-un
    expander desenat închis îl deschide printr-o singură rulare în plus (nimic de pierdut: nicio acțiune în rularea
    asta). Mai târziu deschiderea vine din rularea anterioară (:func:`field_expander`), fără ``st.rerun``, ca mesajele
    unui buton să rămână pe ecran."""
    now = st.session_state.get(NUM_REJECTED_IN) or {}
    pending = {sid for sids in now.values() for sid in sids} - (st.session_state.get(_OPEN_NOW) or set())
    if pending:
        st.session_state.setdefault(_OPENED, set()).update(pending)
        st.rerun()


def _decimals(fmt: str | None) -> int | None:
    m = re.fullmatch(r"%\.(\d+)f", fmt or "")
    return int(m.group(1)) if m else None


def _field_label(label: str) -> str:
    """Numele câmpului în mesaj: eticheta fără explicația din paranteză („Capital (EUR; gol = …)” → „Capital”)."""
    return str(label).split(" (")[0].strip() or str(label)


def session_number(key: str) -> float | None:
    """Valoarea unui câmp numeric din ``session_state`` (textul citit în limba lui; un număr scris de cod, ca atare)."""
    v = st.session_state.get(key)
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    r = services.read_number(str(v), lang=st.session_state.get(key + _LANG_SUFFIX) or i18n.current())
    return float(r.value) if r.status == "value" else None


def fields_ok(*keys: str, prefix: str | None = None) -> bool:
    """Misiunea 42: poarta unui buton — niciun câmp numeric dintre ``keys`` (sau cu prefixul dat; fără argumente: niciunul)
    nu e respins în rularea de acum. Mesajul fiecărui câmp respins e deja sub el."""
    rejected = st.session_state.get(NUM_REJECTED) or {}
    if not keys and prefix is None:
        return not rejected
    return not any(k in rejected for k in keys) and not (
        prefix is not None and any(str(k).startswith(prefix) for k in rejected))


#: Revizuirea E3: câmpurile respinse din „Analiză”, pe element (``{id: [chei]}``), ținute între rulări: „Listă →
#: Analizează”, „Comparare” și benzile limbii nu citesc registrul paginii „Analiză” din aceeași rulare.
REJECTED_INPUTS = "_rejected_inputs"


def _rejected_names(keys: Any = None, prefix: str | None = None) -> str:
    """Numele câmpurilor respinse (din mesajul fiecăruia: „Capital: …” → „Capital”)."""
    rejected = st.session_state.get(NUM_REJECTED) or {}
    names = [str(name) for k, name in rejected.items()
             if (keys and k in keys) or (prefix is not None and str(k).startswith(prefix)) or (not keys and prefix is None)]
    return ", ".join(dict.fromkeys(names))


def gate(*keys: str, prefix: str | None = None, action: str = "save") -> bool:
    """Misiunea 42 (E3): poarta unui buton care citește câmpuri numerice — ``True`` dacă niciun câmp dintre ``keys`` /
    cu prefixul dat nu e respins în rularea de acum; altfel un mesaj lângă buton, cu numele câmpurilor (pot fi într-un
    expander închis), și ``False`` (nimic salvat / analiza nu pornește, niciun mesaj de succes). Se pune DUPĂ clic
    (``st.button(...) and gate(...)``), ca mesajul să apară doar la clic. ``action`` = ``save`` / ``run``."""
    if fields_ok(*keys, prefix=prefix):
        return True
    names = _rejected_names(keys, prefix)
    st.error(t("app.fields.fix_first_run" if action == "run" else "app.fields.fix_first", fields=names))
    return False


def blocked_items(items: list[WatchItem]) -> bool:
    """Revizuirea E3: un element cu un câmp respins în „Analiză” (ultima ei afișare) nu e analizat / comparat de alte
    butoane cu valorile de rezervă; mesajul numește elementul și câmpul. ``True`` = oprit."""
    held = st.session_state.get(REJECTED_INPUTS) or {}
    bad = [(i, held[i.id]) for i in items if held.get(i.id)]
    for item, names in bad:
        st.error(t("app.fields.item_rejected", symbol=item.label, fields=", ".join(names)))
    return bool(bad)


def num_input(where: Any, label: str, value: Any, *, key: str, min_value: float | None = None,
              max_value: float | None = None, step: float | None = None, integer: bool = False,
              allow_none: bool = True, default: float | None = None, min_exclusive: bool = False,
              percent: bool = False, format: str | None = None, **kwargs: Any) -> Any:
    """SINGURUL loc care creează câmpuri numerice (``where`` = ``st`` sau o coloană); nu folosi ``number_input``
    direct. Misiunea 42: un câmp TEXT (nu ``<input type="number">``, care pierdea în tăcere „20.000,5” → 20,0005, „1,5”
    → 15 și valorile din afara limitelor), citit prin ``services.read_number`` după limba APLICAȚIEI, indiferent de limba
    browserului. Valoarea salvată e arătată în formatul limbii; sub câmp: ce s-a citit („Citit: …”, când textul nu e
    chiar forma salvată) sau mesajul de respingere (câmpul, ce s-a scris, limitele). Un câmp respins intră în registrul
    rulării (porțile butoanelor, :func:`fields_ok`) și întoarce valoarea SALVATĂ — contractul ``float | None`` (``int``
    la ``integer``) rămâne. Gol = sensul de azi al câmpului (``None``); fără ``allow_none``, golul e respins. ``step`` nu mai
    are efect (butoanele +/− dispar); ``format`` dă zecimalele afișate."""
    lang = i18n.current()
    decimals = 0 if integer else _decimals(format)
    f = services.numeric_field(value, None, None, None, integer=integer, allow_none=allow_none, default=default)
    saved = f.value  # valoarea salvată, la tipul câmpului (fără aducere în interval: o valoare în afară e arătată și respinsă)
    shadow = key + _LANG_SUFFIX
    current = st.session_state.get(key)
    if key not in st.session_state or not isinstance(current, str):  # prima afișare sau un număr scris de cod
        number = saved if key not in st.session_state or isinstance(current, bool) else current
        st.session_state[key] = services.format_number(number, lang=lang, decimals=decimals, integer=integer)
        st.session_state[key + _SHOWN] = st.session_state[key]  # misiunea 43: textul scris de program (fără ecou)
        st.session_state[shadow] = lang
    elif (key + _LANG_TEXT in st.session_state and st.session_state.get(key + _SEEN) == lang
          and current != st.session_state[key + _LANG_TEXT]):  # runda 2: o editare după schimbare = limba de acum
        st.session_state[shadow] = lang
        st.session_state.pop(key + _LANG_TEXT, None)
    elif st.session_state.get(shadow) not in (None, lang):  # altă limbă: textul recitit în limba lui, rescris în cea nouă
        old = services.read_number(current, lang=st.session_state[shadow], integer=integer, percent=percent)
        if old.status == "value":
            program = st.session_state.get(key + _SHOWN) == current  # revizuirea E3: textul era al programului?
            st.session_state[key] = services.format_number(old.value, lang=lang, decimals=decimals, integer=integer)
            if program:
                st.session_state[key + _SHOWN] = st.session_state[key]
            else:  # textul tastat de utilizator, doar rescris în limba nouă: rămâne „ai scris …”, cu ecou
                st.session_state.pop(key + _SHOWN, None)
        if old.status != "rejected":  # revizuirea E2: un text respins rămâne în limba lui (vezi mai jos)
            st.session_state[shadow] = lang
        else:  # doar ACEST text; orice editare e scrisă în limba de acum (verificarea reparațiilor E2)
            # runda globală: ținut la schimbarea limbii (rescris la o nouă schimbare), nu la fiecare rulare
            if st.session_state.get(key + _SEEN) not in (None, lang) or key + _LANG_TEXT not in st.session_state:
                st.session_state[key + _LANG_TEXT] = current
    if f.note:  # valoarea salvată nu e un număr / nu e întreagă: spus sub câmp
        where.caption(f.note)
    raw = where.text_input(label, key=key, **kwargs)
    st.session_state[key + _SEEN] = lang
    name = _field_label(label)
    # misiunea 43: ecoul după ORICE editare (textul diferit de cel scris de program: valoarea salvată, precompletarea),
    # și la o formă canonică („0,825”); fără ecou la încărcarea paginii, când câmpul arată valoarea salvată
    written = st.session_state.get(key + _SHOWN)
    if written is None:
        written = services.format_number(saved, lang=lang, decimals=decimals, integer=integer)
    typed = raw.strip() != str(written).strip()
    if typed:  # verificarea E1: textul programului nu mai e în câmp → comparațiile următoare față de valoarea salvată
        st.session_state.pop(key + _SHOWN, None)
    # misiunea 43 (E3): textul scris de program (valoarea SALVATĂ) respins → „valoarea salvată … nu e acceptată”
    r = services.read_number(raw, lang=lang, lo=min_value, hi=max_value, lo_open=min_exclusive, integer=integer,
                             percent=percent, label=name, decimals=decimals, saved=not typed)
    text_lang = st.session_state.get(shadow) or lang
    if text_lang == lang:  # runda globală: textul ținut la o schimbare de limbă nu mai e valabil după ea
        st.session_state.pop(key + _LANG_TEXT, None)
    if text_lang != lang and raw != st.session_state.get(key + _LANG_TEXT):  # un text nou: limba de acum
        st.session_state[shadow] = lang
        st.session_state.pop(key + _LANG_TEXT, None)
        text_lang = lang
    if text_lang != lang:  # revizuirea E2: textul, respins în limba în care a fost scris, nu devine altă valoare acum
        before = services.read_number(raw, lang=text_lang, lo=min_value, hi=max_value, lo_open=min_exclusive,
                                      integer=integer, percent=percent, label=name, decimals=decimals)
        if r.status == "value" and not (before.status == "value" and before.value == r.value):
            r = services.NumberRead("rejected", None, r.text, t("services.read_number.lang_changed", label=name,
                                                                text=r.text, value=r.echo.split(": ", 1)[-1]))
        else:
            st.session_state[shadow] = lang
    if r.status == "empty" and not allow_none:
        r = services.NumberRead("rejected", None, r.text, t("services.read_number.required", label=name))
    if r.status == "rejected":
        section = list(st.session_state.get(_SECTION) or [])  # misiunea 43: și expanderul, pentru mesajul porții
        where_ = name
        for _sid, title in reversed(section):
            where_ = t("app.fields.in_section", section=title, field=where_)
        st.session_state.setdefault(NUM_REJECTED, {})[key] = str(where_)
        st.session_state.setdefault(NUM_REJECTED_IN, {})[key] = [sid for sid, _title in section]
        where.error(r.message)
        return saved
    if r.status == "value" and r.echo and typed:
        where.caption(r.echo)
    return r.value


def pct_input(where: Any, label: str, value: float | None, *, key: str, min_pct: float = 0.0,
              max_pct: float = 100.0, step: float = 0.01, decimals: int = 3, allow_none: bool = True,
              default: float | None = None, **kwargs: Any) -> float | None:
    """Câmp procentual (misiunea 14, A13-21): utilizatorul scrie procente (0,2 = 0,2%), eticheta spune „%”, iar
    valoarea întoarsă e fracția (0,002) folosită de configurații. ``value`` / ``default`` sunt fracții, limitele sunt în
    procente (ca textul). Trece prin :func:`num_input` (o valoare în afara limitelor e respinsă, cu mesaj; misiunea 42)."""
    shown = None if value is None else round(float(value) * 100, 10)
    base = None if default is None else round(float(default) * 100, 10)
    v = num_input(where, label, shown, key=key, min_value=min_pct, max_value=max_pct, step=step,
                  allow_none=allow_none, default=base, format=f"%.{decimals}f", percent=True, **kwargs)
    return None if v is None else round(float(v) / 100, 12)


def where_block(container: Any, field: str, broker: str | None = None) -> None:
    """Misiunea 32 (A2): „Unde găsesc asta?” sub câmp — textul generic, calea la brokerul ales (din adaptorul lui, doar
    dacă e scrisă; un marcaj nu se arată) și ce face raportul cu valoarea lipsă (``where_help``). Un bloc HTML
    ``<details>``, nu ``st.expander``: multe câmpuri sunt deja într-un expander, iar Streamlit nu le imbrică."""
    import where_help

    container.markdown(where_help.html_block(field, broker), unsafe_allow_html=True)


def help_broker_of(ws: Any) -> str | None:
    """Brokerul asistentului pentru ajutorul „Unde găsesc asta?”: profilul ales, XTB la alegerea XTB sau la
    „Început rapid” cu presetul XTB, altfel niciunul (doar textul generic)."""
    import wizard

    if ws.profile:
        return ws.profile
    if ws.choice == "xtb" or (ws.quick and wizard.preset_available(wizard.XTB_PROFILE)):
        return wizard.XTB_PROFILE
    return None


def embed_html(html: str, height: int) -> None:
    """Afișează un document HTML complet (raport) într-un cadru cu înălțime fixă și derulare proprie.

    ``st.iframe`` înlocuiește ``components.v1.html``, marcat de Streamlit pentru eliminare; textul e pus direct în
    cadru (``srcdoc``), nu servit ca fișier.
    """
    st.iframe(html, height=height)


def kind_option(kind: str) -> str:
    """Eticheta unei opțiuni de tip la adăugare: „Automat (din simbol)” sau tipul (misiunea 15, A13-23)."""
    return t("app.page_list.kind_auto") if kind == instrument.AUTO_KIND else instrument.KIND_LABELS[kind]


#: Câmpurile formularului de niveluri (misiunea 29), după prefix: ``add_…`` în „Listă”, ``wz_f_…`` în asistent.
LEVEL_FORM_KEYS = ("symbol", "kind", "status", "mode", "entry", "target", "stop", "thesis", "price", "prefill",
                   "choice", "sent", "levels_for")  # misiunea 41 (F3): pentru ce simbol s-au scris nivelurile


def reset_level_form(prefix: str) -> None:
    for name in LEVEL_FORM_KEYS:
        st.session_state.pop(f"{prefix}_{name}", None)


def _resolved_kind(symbol: str, kind: str) -> str:
    try:
        return instrument.resolve_kind(services.parse_symbol(symbol), kind)
    except ValueError:
        return kind


def _price_scale(configs: dict[str, InstrumentConfig], symbol: str, kind: str,
                 scale_for: Callable[[str, str], float] | None = None) -> float:
    try:
        parsed = services.parse_symbol(symbol)
        resolved = instrument.resolve_kind(parsed, kind)
    except ValueError:
        return 1.0
    if scale_for is not None:  # misiunea 38 (E7): scara din rândul brokerului, ca în „Analiză”
        return scale_for(parsed, resolved)
    cfg = configs.get(resolved)
    return cfg.scale if cfg is not None else 1.0


def form_price(prefix: str, manager: DataManager, configs: dict[str, InstrumentConfig], symbol: str,
               kind: str, currency_for: Callable[[str, str], Any] | None = None,
               scale_for: Callable[[str, str], float] | None = None) -> services.PriceNow | None:
    """Prețul de acum lângă intrare (misiunea 29, B1): simbolul se verifică o singură dată (cache sau o descărcare,
    aceeași ca la adăugare), rezultatul rămâne în sesiune cât timp simbolul nu se schimbă. Prețul și eticheta se iau din nou
    din cache când moneda rezolvată diferă de cea afișată (tipul, brokerul, moneda manuală, limba; misiunea 39, E6); un mesaj
    de eroare nu se reîncearcă (ar cere rețeaua)."""
    raw = (symbol or "").strip()
    if not raw:
        st.caption(t("app.levels.price_wait"))
        return None
    scale = _price_scale(configs, raw, kind, scale_for)
    key = f"{prefix}_price"
    cur_fn = None
    if currency_for is not None:  # misiunea 35 (D1): moneda rândului brokerului, ca în „Analiză”
        resolved_kind = _resolved_kind(raw, kind)
        cur_fn = lambda s: currency_for(s, resolved_kind)  # noqa: E731
    cached = st.session_state.get(key)
    if (cached is None or cached[0] != (raw.upper(), scale)
            or (cur_fn is not None and not isinstance(cached[1], str)
                and cur_fn(cached[1].symbol).price_label(scale) != cached[1].unit)):  # moneda rezolvată s-a schimbat
        try:
            with st.spinner(t("app.page_list.verific_daca_are", p1=raw)):
                found: Any = services.price_now(manager, raw, scale, cur_fn)
        except (ValueError, DataManagerError) as exc:  # SymbolLookupError e un ValueError
            found = friendly(exc).text(with_detail=False) if isinstance(exc, DataManagerError) else str(exc)
        cached = ((raw.upper(), scale), found)
        st.session_state[key] = cached
    found = cached[1]
    if isinstance(found, str):
        st.error(found)
        return None
    st.markdown(t("app.levels.price_now", price=found.price, u=f" {found.unit}", date=found.as_of))
    if (alias := services.typed_alias_note(raw)) is not None:  # misiunea 30: DE40 → ^GDAXI
        st.caption(alias)
    if (shadow := services.shadowed_note(raw)) is not None:  # misiunea 31: numele e la Yahoo o acțiune, marfa = futures
        st.caption(shadow)
    return found


def _float(x: Any) -> float | None:
    return None if x is None else float(x)


def _same_proposal(pending: tuple[dict[str, Any], services.PreparedLevels], symbol: str, kind: str, mode: str,
                   entry: Any, target: Any, stop: Any) -> bool:
    """Propunerea „Cum analizez?” e încă pentru ce arată formularul (misiunea 41, F3)."""
    values, prepared = pending
    return ((values["symbol"] or "").strip().upper() == (symbol or "").strip().upper() and values["kind"] == kind
            and (prepared.mode, prepared.entry, prepared.target, prepared.stop)
            == (mode, _float(entry), _float(target), _float(stop)))


def levels_note(prefix: str, price: services.PriceNow | None, entry: Any, target: Any, stop: Any,
                mode: str = "market") -> None:
    """Misiunea 41 (F3): nivelurile scrise pentru un simbol rămân în câmpuri când simbolul se schimbă (nu se șterg —
    pot fi chiar cele dorite); o notă spune pentru ce simbol au fost scrise și prețul celui nou, până se schimbă un
    nivel. Intrarea precompletată la piață nu contează (urmează singură prețul)."""
    if price is None:
        return
    # revizuirea E3: la ordin limită intrarea nu mai urmează prețul — contează și când e cea precompletată
    manual_entry = (None if entry is None or (mode == "market" and entry == st.session_state.get(f"{prefix}_prefill"))
                    else _float(entry))
    levels = (manual_entry, _float(target), _float(stop))
    if levels == (None, None, None):
        st.session_state.pop(f"{prefix}_levels_for", None)
        return
    key = f"{prefix}_levels_for"
    seen = st.session_state.get(key)
    if seen is None or seen[1] != levels:  # niveluri noi / schimbate: sunt pentru simbolul de acum
        st.session_state[key] = (price.symbol, levels)
    elif seen[0] != price.symbol:
        st.warning(t("app.levels.levels_for_other", old=seen[0], new=price.symbol, price=price.price,
                     u=f" {price.unit}"))


def lookup_error(prefix: str, symbol: str, exc: Exception) -> None:
    """Eroarea adăugării. Misiunea 41 (F7): „instrument negăsit” deja afișat sub câmp (același text, același simbol)
    nu se mai repetă; un text nou (ex. întâi „sursă indisponibilă”, acum „negăsit”) se arată și înlocuiește pe cel
    vechi la câmp."""
    key = f"{prefix}_price"
    cached = st.session_state.get(key)
    same_symbol = cached is not None and cached[0][0] == (symbol or "").strip().upper()
    if same_symbol and isinstance(cached[1], str) and cached[1] == str(exc):  # și un simbol invalid (revizuirea E3)
        return
    if isinstance(exc, services.SymbolLookupError) and same_symbol:
        st.session_state[key] = (cached[0], str(exc))
    st.error(str(exc))


def level_form(prefix: str, manager: DataManager, configs: dict[str, InstrumentConfig], *, submit: str,
               with_status: bool = False, with_thesis: bool = False,
               currency_for: Callable[[str, str], Any] | None = None,
               scale_for: Callable[[str, str], float] | None = None) -> dict[str, Any] | None:
    """Formularul de niveluri (misiunea 29, B1), comun „Listei” și asistentului: simbol, tip, prețul de acum, modul de
    intrare („La piață” implicit, intrarea precompletată cu prețul / „Ordin limită”), țintă, stop, „doar long”.

    Întoarce valorile gata de adăugat (``prepared`` = :class:`services.PreparedLevels`) după butonul ``submit`` sau
    după alegerea din propunerea „la piață / ordin limită”; altfel ``None``. Nimic nu se salvează aici."""
    if st.session_state.pop(f"{prefix}_reset", False):  # golit doar după o adăugare reușită
        reset_level_form(prefix)
    cols = st.columns([2, 1, 1] if with_status else [2, 1])
    symbol = cols[0].text_input(t("col.symbol"), key=f"{prefix}_symbol",
                                placeholder=t("app.page_list.sap_de_asml") if with_status
                                else t("app.wizard_done.sap_de_aapl"))
    where_block(cols[0], "symbol")
    sent_key = f"{prefix}_sent"  # misiunea 30 (I10): simbolul ultimei trimiteri
    sent = st.session_state.get(sent_key)
    if sent is not None and (symbol or "").strip().upper() != sent:  # alt simbol: tipul nu se moștenește
        st.session_state[f"{prefix}_kind"] = instrument.AUTO_KIND
        st.session_state.pop(sent_key, None)
    kind = cols[1].selectbox("Instrument", [instrument.AUTO_KIND, *INSTRUMENT_KINDS], index=0, format_func=kind_option,
                             key=f"{prefix}_kind", help=services.KIND_HELP + " " + t("app.page_list.kind_auto_help"))
    status = cols[2].selectbox(t("col.status"), ["watch", "now"], format_func=lambda s: status_labels()[s],
                               key=f"{prefix}_status") if with_status else "now"
    price = form_price(prefix, manager, configs, symbol, kind, currency_for=currency_for,  # misiunea 39 (E6)
                       scale_for=scale_for)
    mode = st.radio(t("app.levels.mode"), list(basis.ENTRY_MODES), horizontal=True, key=f"{prefix}_mode",
                    format_func=lambda m: t(f"app.levels.mode.{m}"), help=t("app.levels.mode_help"))
    entry_key = f"{prefix}_entry"
    if price is not None and mode == "market":  # intrarea precompletată cu prețul (și la schimbarea simbolului)
        # misiunea 42: câmpul ține text — se compară valoarea citită, iar precompletarea scrie textul în formatul limbii
        shown, prefilled = session_number(entry_key), st.session_state.get(f"{prefix}_prefill")
        text = st.session_state.get(entry_key)
        empty = text is None or (isinstance(text, str) and not text.strip())  # revizuirea E2: nu un text respins
        value = round(price.price, 4)
        if empty or (prefilled is not None and shown == prefilled and prefilled != value):
            st.session_state[entry_key] = services.format_number(value, decimals=4)
            st.session_state[entry_key + _SHOWN] = st.session_state[entry_key]  # precompletarea: nu e o editare
            st.session_state[entry_key + _LANG_SUFFIX] = i18n.current()
            st.session_state[f"{prefix}_prefill"] = value
    c4, c5, c6 = st.columns(3)
    entry = num_input(c4, t("col.entry"), None, min_value=0.0, format="%.4f", key=entry_key,
                      help=t("app.levels.entry_help"))
    target = num_input(c5, t("col.target"), None, min_value=0.0, format="%.4f", key=f"{prefix}_target")
    stop = num_input(c6, "Stop", None, min_value=0.0, format="%.4f", key=f"{prefix}_stop")
    levels_note(prefix, price, entry, target, stop, mode)  # misiunea 41 (F3)
    st.caption(t("app.levels.long_only"))
    thesis = st.text_area(t("app.page_list.teza_apare_in"), key=f"{prefix}_thesis", height=68) if with_thesis else ""
    values = {"symbol": symbol, "kind": kind, "status": status, "thesis": thesis}
    choice_key = f"{prefix}_choice"
    pending = st.session_state.get(choice_key)
    if pending is not None and not _same_proposal(pending, symbol, kind, mode, entry, target, stop):
        # misiunea 41 (F3): propunerea e pentru ce s-a trimis; alt simbol / tip / mod / niveluri → nu mai e valabilă
        # (înainte „Analizează la piață” adăuga simbolul VECHI cu nivelurile vechi, deși câmpul arăta altul)
        st.session_state.pop(choice_key, None)
    levels = (f"{prefix}_entry", f"{prefix}_target", f"{prefix}_stop")
    if st.button(submit, key=f"{prefix}_go", type="primary") and gate(*levels):
        st.session_state[sent_key] = (symbol or "").strip().upper()
        st.session_state.pop(choice_key, None)
        prepared = services.prepare_levels(mode, None if entry is None else float(entry),
                                           None if target is None else float(target),
                                           None if stop is None else float(stop), price)
        for msg in prepared.problems:
            st.error(msg)
        if prepared.ready:
            return {**values, "prepared": prepared}
        if prepared.choice is not None:
            st.session_state[choice_key] = (values, prepared)
    pending = st.session_state.get(choice_key)
    if pending is None:
        return None
    # revizuirea E3: simbolul / nivelurile sunt aceleași (verificat mai sus); teza și starea — cele de acum
    _, prepared = pending
    choice = prepared.choice
    with st.container(border=True):  # propunerea: nimic nu intră în listă până la alegere
        st.warning(choice.question())
        b1, b2, b3 = st.columns(3)
        market = b1.button(t("app.levels.choice.market", price=choice.price), key=f"{prefix}_ch_market",
                           type="primary") and gate(*levels)
        limit = (b2.button(t("app.levels.choice.limit", entry=choice.entry), key=f"{prefix}_ch_limit") and gate(*levels)
                 if choice.limit_possible else False)
        if not choice.limit_possible:
            b2.caption(t("app.levels.choice.no_limit"))
        if b3.button(t("app.levels.choice.edit"), key=f"{prefix}_ch_edit"):
            st.session_state.pop(choice_key, None)
            st.rerun()
    if not (market or limit):
        return None
    st.session_state.pop(choice_key, None)
    chosen = services.choose_entry(prepared, "market" if market else "limit")
    for msg in chosen.problems:
        st.error(msg)
    return {**values, "prepared": chosen} if chosen.ready else None


# --------------------------------------------------------------------------- #
# Pagini
# --------------------------------------------------------------------------- #
def page_list(store: Store, manager: DataManager, configs: dict[str, InstrumentConfig], paths: AppPaths,
              params: AnalysisParams) -> None:
    st.subheader(t("app.page_list.lista_de_urmarire"))
    scale_for = services.scale_lookup(params, paths, configs)  # misiunea 38 (E7)
    with st.container(border=True):  # misiunea 29 (B1): prețul de acum, modul de intrare, „doar long”
        values = level_form("add", manager, configs, submit=t("app.page_list.adauga_in_lista"), with_status=True,
                            with_thesis=True, scale_for=scale_for,
                            currency_for=lambda s, k: services.item_currency(s, k, params, paths, configs))
    if values is not None:
        p = values["prepared"]
        try:  # simbolul intră în listă doar dacă are date (cache sau o descărcare de test)
            with st.spinner(t("app.page_list.verific_daca_are",
                              p1=values["symbol"].strip() or t("app.common.the_symbol"))):
                item = services.add_item(store, values["symbol"], values["kind"], p.entry, p.target, p.stop,
                                         values["thesis"], values["status"], manager=manager, entry_mode=p.mode)
            flash("list", "success", t("app.page_list.adaugat", label=item.label))
            for w in services.level_warnings(item, manager, configs, scale_for):  # misiunea 14 (A13-04)
                flash("list", "warning", w)
            st.session_state["add_reset"] = True
            st.rerun()
        except DuplicateItemError as exc:
            st.warning(str(exc))
        except (ValueError, StoreError) as exc:  # include SymbolLookupError („instrument negăsit: …”)
            lookup_error("add", values["symbol"], exc)
        except Exception as exc:  # noqa: BLE001 - rețea căzută etc.: mesaj simplu
            show_error(exc, t("app.page_list.adaugare_in_lista"))

    show_flash("list")
    statuses = st.multiselect(t("app.page_list.arata_elementele"), list(STATUSES), default=["now", "watch"],
                              placeholder=t("app.common.choose_options"),
                              format_func=lambda s: status_labels()[s], key="list_filter")
    items = safe_items(store, statuses)
    if not items:
        st.info(t("app.page_list.lista_e_goala"))
        return
    frame = services.list_editor_frame(services.list_frame(items, manager, configs, data_dir=paths.data_dir,
                                                               scale_for=scale_for))
    disabled = ["id", t("col.symbol"), t("col.last_price"), t("col.data_age"), t("col.to_entry"), t("col.to_target"),
                t("col.to_stop"), t("col.last_analysis")]
    level_hint = t("app.page_list.level_hint", example=i18n.num(1234.5, ",.2f"))
    column_config = {
        "id": st.column_config.NumberColumn("id", width="small"),
        t("col.type"): st.column_config.SelectboxColumn(t("col.type"), options=list(INSTRUMENT_KINDS), required=True,
                                                        help=services.KIND_HELP, format_func=instrument.kind_label,
                                                        width="medium"),  # „acțiuni reale”: lățimea id-ului o tăia
        t("col.status"): st.column_config.SelectboxColumn(t("col.status"), options=list(STATUSES), required=True,
                                                          format_func=lambda s: status_labels()[s]),
        # nivelurile: text în formatul limbii (numerele editabile ar apărea cu punct zecimal în orice limbă)
        t("col.entry"): st.column_config.TextColumn(t("col.entry"), help=level_hint),
        t("col.target"): st.column_config.TextColumn(t("col.target"), help=level_hint),
        "Stop": st.column_config.TextColumn("Stop", help=level_hint),
        t("col.thesis"): st.column_config.TextColumn(t("col.thesis"), width="medium"),
        # misiunea 36 (E9): moneda prețurilor pe simbol (auto / GBp / GBP / USD / EUR), salvată în symbols.toml
        services.QUOTE_CURRENCY_COLUMN(): st.column_config.SelectboxColumn(
            services.QUOTE_CURRENCY_COLUMN(), options=list(currency.MANUAL_CHOICES), required=True,
            help=t("app.page_list.quote_currency_help")),
    }
    edited = st.data_editor(styled(frame), key="list_editor", hide_index=True, disabled=disabled,
                            column_config=column_config)
    st.caption(t("app.page_list.pretul_si_varsta"))
    for w in services.manual_currency_warnings(items, params, paths, configs):  # misiunea 40 (E5)
        st.warning(w)
    if st.button(t("app.page_list.salveaza_modificarile_di"), key="list_save"):
        updated, errors = services.apply_list_edits(store, frame, edited, data_dir=paths.data_dir)
        for e in errors:
            flash("list", "error", t("app.page_list.not_saved", error=e))
        flash("list", "success" if updated else "info",
              t("app.page_list.elemente_actualizate", updated=len(updated)) if updated
              else t("app.page_list.nicio_modificare_de"))
        st.rerun()

    cleanup_section(store, manager)
    st.markdown(t("app.page_list.actiuni_pe_un"))
    chosen = item_picker(t("app.common.item"), items, key="list_action_item")
    if chosen is None:
        return
    st.caption(services.capital_line(params))  # misiunea 29 (I2): același capital ca în „Analiză” (din Setări)
    params = speed_radio(st, "list_speed", params)  # misiunea 30 (I3): ca în „Analiză”, lângă buton
    show_flash("list_actions")  # misiunea 30 (I4): mesajele butonului „Analizează” lângă el, nu sus
    c1, c2, c3 = st.columns([1, 1, 2])
    if c1.button(t("app.page_list.analizeaza"), key="list_analyze", type="primary", disabled=job_busy(),
                 help=t("app.job.busy_hint") if job_busy() else None):
        run_one(store, chosen, manager, paths, params, configs, from_list=True)
    if c2.button(t("app.page_list.arhiveaza"), key="list_archive", disabled=chosen.status == "archived"):
        try:
            store.set_status(chosen.id, "archived")
            flash("list", "success", t("app.page_list.arhivat", label=chosen.label))
            st.rerun()
        except (ValueError, StoreError) as exc:
            st.error(str(exc))
    with c3:
        confirm = st.checkbox(t("app.page_list.confirm_stergerea_defini"), key="list_confirm_delete")
        if st.button(t("app.page_list.sterge"), key="list_delete", disabled=not confirm):
            try:
                store.delete_item(chosen.id)
                st.session_state.get("analyses", {}).pop(chosen.id, None)
                flash("list", "success", t("app.page_list.sters", label=chosen.label))
                st.rerun()
            except StoreError as exc:
                st.error(str(exc))


def turnover_question(container: Any, rule: Any, params: AnalysisParams, *, key: str, in_form: bool = False,
                      sync: bool = False, currency: str = "EUR", broker_name: str = "",
                      help_broker: str | None = None) -> tuple[str, float | None]:
    """Misiunea 20 (E5): „Rulajul tău din luna aceasta (toate conturile …) a depășit <plafon>?” — Nu (implicit: comision
    de bază până la plafon) / Da (procentul de peste, cu minimul, pe toată valoarea) / Introduc suma. Plafonul,
    procentul și minimul vin din profil (presetul XTB). Întoarce ``(răspuns, suma)``; suma doar la „Introduc suma”.

    ``sync``: cheile conțin răspunsul salvat — întrebarea apare și în Setări, și în „Analiză” (tab-urile rulează
    împreună), deci un răspuns schimbat într-un loc se vede și în celălalt."""
    labels = {"no": t("app.turnover.no"), "yes": t("app.turnover.yes"), "amount": t("app.turnover.amount")}
    options = list(labels)
    name = broker_name or params.broker or ""
    saved = f"_{params.turnover_answer}_{params.monthly_turnover:.0f}" if sync else ""
    common = {"threshold": rule.monthly_free_turnover, "cur": currency, "pct": (rule.pct_above or 0) * 100,
              "min": rule.min_above or 0, "base": (rule.pct or 0) * 100}
    answer = container.radio(t("app.turnover.question", broker=name, **common), options,
                             index=options.index(params.turnover_answer), format_func=labels.get, horizontal=True,
                             key=f"{key}_answer_{i18n.current()}{saved}", help=t("app.turnover.help", **common))
    amount = None
    if in_form or answer == "amount":  # într-un formular câmpul nu poate apărea la schimbarea răspunsului
        amount = num_input(container, t("app.turnover.amount_field" if not in_form else "app.turnover.amount_in_form",
                                        cur=currency),
                           params.monthly_turnover if params.turnover_answer == "amount" else None, min_value=0.0,
                           step=1000.0, format="%.0f", key=f"{key}{saved}")
    where_block(container, "monthly_turnover", help_broker if help_broker is not None else params.broker)
    return answer, None if amount is None else float(amount)


def settings_turnover_rule(params: AnalysisParams, paths: AppPaths) -> tuple[Any, Any] | None:
    """``(regula cu plafon lunar, profilul)`` al profilului salvat (acțiuni reale), pentru întrebarea din Setări;
    ``None`` fără ea."""
    if not params.broker:
        return None
    try:
        profile = services.load_broker(params.broker, paths.brokers_dir)
    except services.BrokerError:
        return None
    rule = services.turnover_rule(profile, "shares") or services.turnover_rule(profile, "etf")
    return None if rule is None else (rule, profile)


def analysis_turnover(store: Store, item: WatchItem, params: AnalysisParams, paths: AppPaths) -> AnalysisParams:
    """Întrebarea despre rulaj în pagina „Analiză”, doar unde contează: acțiuni / ETF și CFD cu comparația cu acțiuni
    reale, la un profil cu plafon lunar. Răspunsul e al contului (nu al elementului): se salvează în Setări."""
    kind = "shares" if item.instrument_kind == "cfd" else item.instrument_kind
    if not params.broker or (item.instrument_kind == "cfd" and not params.compare_shares):
        return params
    try:
        profile = services.load_broker(params.broker, paths.brokers_dir)
    except services.BrokerError:
        return params
    rule = services.turnover_rule(profile, kind)
    if rule is None:
        return params
    answer, amount = turnover_question(st, rule, params, key=f"an_turnover_{item.id}", sync=True,
                                       currency=profile.account_currency, broker_name=profile.display_name,
                                       help_broker=profile.name)
    if answer == "amount" and amount is None and fields_ok(prefix=f"an_turnover_{item.id}"):  # nu lângă un text respins
        st.caption(t("app.turnover.amount_missing"))
    new = params.with_turnover(answer, amount)
    if fields_ok(prefix=f"an_turnover_{item.id}") and (new.turnover_answer, new.monthly_turnover) != (  # misiunea 42
            params.turnover_answer, params.monthly_turnover):
        try:
            services.save_params(store, new)
        except (ValueError, StoreError) as exc:
            st.error(str(exc))
            return params
        st.rerun()  # Setări → Broker (randat în aceeași rulare) arată apoi răspunsul nou
    return new


def live_fields(item: WatchItem, broker: str | None = None) -> dict[str, float]:
    """Misiunea 20 (E6): swap-ul de azi (doar CFD) și comisionul exact, din xStation; goale = estimarea din profil.
    Swap-ul se scrie cu semnul din platformă (negativ = cost), ca în tabelul XTB; în configurație finanțarea are semnul
    invers (pozitiv = cost)."""
    out: dict[str, float] = {}
    if item.instrument_kind == "cfd":
        swap = pct_input(st, t("app.live.swap"), None, min_pct=-5.0, max_pct=5.0, step=0.001, decimals=5,
                         key=f"an_live_swap_{item.id}", help=t("app.live.swap_help"))
        where_block(st, "swap", broker)
        if swap is not None:
            out["financing_daily_rate"] = -float(swap)
    fee = num_input(st, t("app.live.commission"), None, min_value=0.0, max_value=100_000.0, format="%.2f",
                    key=f"an_live_fee_{item.id}", help=t("app.live.commission_help"))
    where_block(st, "commission_fixed", broker)
    if fee is not None:
        out["commission_fixed_eur"] = float(fee)
    return out


def fx_field(item: WatchItem, manager: DataManager | None, broker: str | None = None,
             currency: Any = None) -> float | None:
    """Misiunea 22 (E4): „Curs valutar (1 USD = ? EUR)”, opțional, doar la un instrument într-o monedă cunoscută ≠ EUR.
    Gol = cursul descărcat automat (sau din cache). Valoarea introdusă e prioritară, „introdus manual” în raport; o
    valoare ≤ 0 e ignorată, una departe de ultimul curs din cache primește avertismentul (nu e refuzată)."""
    info = services.fx_field_info(item.symbol, manager, currency)  # misiunea 35: moneda rândului brokerului
    if info is None:
        return None
    last = (t("app.live.fx_last", label=f"1 {info.base} = {rate_text(info.reference[0])} EUR",
              date=info.reference[1]) if info.reference else t("app.live.fx_none"))
    value = num_input(st, t("app.live.fx_rate", base=info.base), None, min_value=0.0, max_value=1_000_000.0,
                      format="%.4f", key=f"an_live_fx_{item.id}", help=t("app.live.fx_rate_help", base=info.base,
                                                                           last=last))
    where_block(st, "fx_rate", broker)
    problem = info.warning(None if value is None else float(value))
    if problem:
        st.warning(problem)
    return None if value is None or float(value) <= 0 else float(value)


def quote_fields(item: WatchItem, what: str, key: str, broker: str | None = None) -> Any:
    """Câmpurile opționale Bid / Ask; întoarce cotația validă (sau ``None``), cu mesaj pentru una greșită."""
    c1, c2 = st.columns(2)
    bid = num_input(c1, t("app.quote_fields.bid_sell_optional", what=what), None, min_value=0.0, format="%.4f",
                    key=f"an_{key}bid_{item.id}",
                    help=t("app.quote_help"))
    ask = num_input(c2, t("app.quote_fields.ask_buy_optional", what=what), None, min_value=0.0, format="%.4f",
                    key=f"an_{key}ask_{item.id}",
                    help=t("app.quote_help"))
    where_block(st, "bid_ask", broker)
    quote, error = services.quote_inputs(bid, ask, what)
    if error:
        st.warning(t("app.quote_fields.cotatia_nu_e", error=error))
    return quote


def spread_inputs(item: WatchItem | None, params: AnalysisParams, paths: AppPaths,
                  configs: dict[str, InstrumentConfig], manager: DataManager | None = None) -> None:
    """Spread-ul elementului ales, doar pentru analizele din această sesiune (nu se salvează în instrument.toml):
    pornește din valoarea rezolvată din profil și devine „manual” doar dacă e schimbat, sau vine din cotația bid/ask
    din platformă (câștigă față de câmp)."""
    if item is None:
        return
    default = None
    if params.broker:
        try:
            default = services.spread_default(item, params, paths, configs)
        except ValueError as exc:  # profil invalid: același mesaj apare și la analiză
            st.caption(t("app.spread_inputs.spread_ul_din", exc=exc))
    values: dict[str, Any] = {}
    warnings: list[str] = []
    # misiunea 20 (E6): datele live din xStation — cel mult trei câmpuri opționale, sub „Avansat”; neschimbate / goale =
    # estimarea din profil (presetul XTB), marcată „estimat” / „preset <dată>” în raport. Misiunea 23: fără presetul
    # livrat (exportul public) legenda nu mai pomenește „datele incluse”
    import wizard

    with field_expander(t("app.live.title"), sid=f"live_{item.id}"):
        st.caption(t("app.live.caption" if wizard.preset_available() else "app.live.caption_no_preset"))
        if default is not None:
            value = pct_input(st, default.label, default.value, max_pct=19.0, step=0.01, allow_none=True,
                              default=0.0, key=f"an_spread_{item.id}_{default.value:.6f}",
                              help=t("app.spread_inputs.fractie_0_003"))
            value = default.value if value is None else value  # runda globală M42: gol = valoarea din profil
            where_block(st, "spread", params.broker)
            values.update(services.spread_override(default, value))
        override = dict(values)
        values.update(live_fields(item, params.broker))
        rate = fx_field(item, manager, params.broker,  # misiunea 22 (E4): cursul introdus, prioritar față de cache
                        services.item_currency(item.symbol, item.instrument_kind, params, paths, configs))
        if rate is not None:
            values[services.FX_RATE_KEY] = rate
    # cotația bid / ask și acțiunea reală (comparația): câmpurile de dinainte, tot opționale, într-un loc separat
    with field_expander(t("app.live.quote_title"), sid=f"quote_{item.id}"):
        quote = quote_fields(item, "", "", params.broker)
        if quote is not None:
            warnings += [w for w in [services.apply_quote(values, quote)] if w]
            values[services.QUOTE_KEY] = (quote.bid, quote.ask)  # intrarea la piață pornește de la prețul mediu
        # spread-ul acțiunii (comparația): pornește din spread-ul CFD de mai sus − markup, deci urmează câmpul CFD
        shares = None
        if default is not None:
            shares = services.shares_spread_default(item, params, paths, configs, values.get("spread_pct"))
        shares_override: dict[str, float] = {}
        squote = None
        if shares is not None:
            svalue = pct_input(st, shares.label, shares.value, max_pct=19.0, step=0.01, allow_none=True,
                               default=0.0, key=f"an_shares_spread_{item.id}_{shares.value:.6f}",
                               help=t("app.spread_inputs.fractie_fara_markup"))
            where_block(st, "shares_spread", params.broker)
            svalue = shares.value if svalue is None else svalue  # gol = valoarea derivată din profil
            shares_override = services.spread_override(shares, svalue, services.SHARES_SPREAD_KEY)
            values.update(shares_override)
            squote = quote_fields(item, t("app.spread_inputs.actiune_reala"), "sh", params.broker)
            if squote is not None:
                warnings += [w for w in [services.apply_quote(values, squote, services.SHARES_SPREAD_KEY,
                                                              t("app.spread_inputs.spread_ul_actiunii"))] if w]
    if quote is not None:
        st.caption(t("app.spread_inputs.provenienta_spread_ului", analysis_page=quote.origin(services.ANALYSIS_PAGE),
                     describe=quote.describe()))
    elif default is not None:
        st.caption(t("app.spread_inputs.provenienta_spread_ului_2")
                   + services.spread_field_origin(default, override, shares_override))
    if squote is not None:
        st.caption(t("app.spread_inputs.provenienta_spread_ului_3",
                     analysis_page=squote.origin(services.ANALYSIS_PAGE), describe=squote.describe()))
    elif shares is not None:
        st.caption(t("app.spread_inputs.provenienta_spread_ului_4") + (t("app.spread_inputs.manual",
                                                             analysis_page=services.ANALYSIS_PAGE) if shares_override
                                                             else f"{shares.origin_label} — {shares.detail}"))
    for w in warnings:
        st.warning(w)
    state("spread_overrides", {})[item.id] = values


#: Analiza în curs (misiunea 15, A13-07): un ``jobs.Job`` ținut în sesiune; panoul de sus (:func:`job_panel`) îl citește
#: periodic. Înainte analiza rula în firul scriptului, iar orice clic o oprea fără mesaj.
JOB_KEY = "analysis_job"
#: Misiunea 30 (I4): tab-ul de arătat la următoarea rulare (id din :data:`TAB_IDS`), apoi șters.
TAB_NEXT = "tab_next"
JOB_POLL_SECONDS = 1.0


def analysis_job() -> jobs.Job | None:
    return st.session_state.get(JOB_KEY)


def job_busy() -> bool:
    """O analiză rulează în fundal: butoanele care ar porni alta sunt dezactivate până se termină sau e anulată."""
    job = analysis_job()
    return job is not None and not job.done


def start_analysis(store: Store, items: list[WatchItem], manager: DataManager, paths: AppPaths, params: AnalysisParams,
                   configs: dict[str, InstrumentConfig], *, batch: bool = False, source: str = "analysis") -> None:
    """Pornește analiza elementelor în fundal (``services.analyze_many``, aceleași argumente și aceeași sămânță ca
    înainte) și repornește pagina, ca panoul de progres să apară sus."""
    if blocked_items(list(items)):  # revizuirea E3: un câmp respins în „Analiză” nu e înlocuit cu valoarea de rezervă
        return
    overrides = copy.deepcopy(state("spread_overrides", {}))  # valorile paginii, fixate la pornire
    items = list(items)
    n = len(items)

    def work(job: jobs.Job) -> list[ItemAnalysis | ItemFailure]:
        current = [1]

        def item_progress(k: int, total: int, item: WatchItem) -> None:
            current[0] = k
            job.progress((k - 1) / total, t("app.job.item_progress", k=k, n=total, symbol=item.symbol))

        def sim_progress(fraction: float, text: str) -> None:
            k = current[0]
            job.progress(((k - 1) + min(max(fraction, 0.0), 1.0)) / n, f"{items[k - 1].symbol}: {text}")

        return services.analyze_many(store, items, manager, paths, params, configs, item_progress if batch else None,
                                     overrides=overrides, sim_progress=sim_progress)

    label = items[0].symbol if n == 1 else t("app.job.batch_label", n=n)
    st.session_state[JOB_KEY] = jobs.Job("batch" if batch else "analysis", label, tuple(i.id for i in items),
                                         meta={"source": source, "n_paths": params.n_paths}).start(work)
    st.rerun()


def start_demo(paths: AppPaths) -> None:
    """Demo-ul în fundal, ca analiza (rezultatul în ``demo_analysis``)."""
    def work(job: jobs.Job) -> ItemAnalysis:
        return services.run_demo_analysis(paths, progress=lambda f, msg: job.progress(f, f"Demo: {msg}"))

    st.session_state[JOB_KEY] = jobs.Job("demo", "Demo", meta={"source": "analysis", "n_paths": 0}).start(work)
    st.rerun()


def data_zone(item: WatchItem, manager: DataManager, busy: bool) -> None:
    """Misiunea 37 (E4): „Re-descarcă datele” = același drum ca --refresh (tot istoricul), doar la apăsare. La prețuri
    din CSV nu ajută (se recitește același fișier): un text în loc de buton."""
    if services.reads_csv(manager, item.symbol):
        st.caption(t("app.redownload.csv"))
        return
    if not st.button(t("app.redownload.button"), key=f"an_redownload_{item.id}", disabled=busy,
                     help=t("app.job.busy_hint") if busy else t("app.redownload.help")):
        return
    try:
        with st.spinner(t("app.redownload.spinner")):
            loaded = services.redownload(manager, item.symbol)
    except (DataManagerError, OSError, ValueError) as exc:
        flash("analysis", "error", friendly(exc).text())
    else:
        last = loaded.frame.index[-1]
        flash("analysis", "success", t("app.redownload.done", symbol=item.symbol, n=len(loaded.frame),
                                       date=i18n.date(last.date())))
        for note in load_notes(loaded):  # revizuirea E4 (N2): ex. sursa schimbată — spusă aici, la re-descărcare
            flash("analysis", "warning", note)
    st.rerun()


def lang_band(result: Any, key: str, disabled: bool = False) -> bool:
    """Misiunea 41 (F1): rezultatul ținut în sesiune e în altă limbă decât pagina → banda „Rezultatul e în română.
    Rulează din nou ca să-l vezi în engleză.” cu butonul care îl rulează din nou (aceleași setări, aceeași sămânță →
    aceleași cifre). Întoarce ``True`` la clic; apelantul nu mai afișează rezultatul vechi."""
    run = services.other_language(result)
    if run is None:
        return False
    now = t(f"app.lang_in.{i18n.current()}")
    st.warning(t("app.lang_band", run=t(f"app.lang_in.{run}"), now=now))
    return st.button(t("app.lang_rerun", now=now), key=key, disabled=job_busy() or disabled,
                     help=t("app.job.busy_hint") if job_busy() else None)


def batch_rows(results: list[ItemAnalysis | ItemFailure], outdated: frozenset[int] = frozenset(),
               by_data: frozenset[int] = frozenset()) -> pd.DataFrame:
    """Tabelul analizei în lot (simbol, rezultat, P(pierdere), P(țintă întâi), motiv). Misiunea 36 (E8): rândurile
    din ``outdated`` (id-urile elementelor editate după analiză, :func:`batch_outdated`) sunt marcate „vechi”;
    cele din ``by_data`` au datele re-descărcate (misiunea 37, E4)."""
    rows = []
    for r in results:
        if isinstance(r, ItemAnalysis):
            done = ("app.page_analysis.batch_outdated_data" if r.item.id in by_data else
                    "app.page_analysis.batch_outdated" if r.item.id in outdated else "app.page_analysis.analyzed")
            run = services.other_language(r)  # misiunea 41 (F1): aceleași cifre, textele în altă limbă
            shown = (t("app.page_analysis.batch_outdated_lang", run=t(f"app.lang_in.{run}"))
                     if run and done == "app.page_analysis.analyzed" else t(done))
            rows.append({t("col.symbol"): r.item.symbol, t("col.result"): shown,
                         t("col.prob_loss_pct"): services._pct_num(r.summary["prob_loss"]),
                         t("col.target_first_pct"): services._pct_num(r.summary["prob_target_first"]),
                         t("col.reason"): ""})
        else:
            rows.append({t("col.symbol"): r.item.symbol, t("col.result"): t("app.page_analysis.esuat"),
                         t("col.prob_loss_pct"): None, t("col.target_first_pct"): None,
                         t("col.reason"): r.reason})
    return pd.DataFrame(rows)


def batch_outdated(results: list[ItemAnalysis | ItemFailure], items: list[WatchItem], params: AnalysisParams,
                   configs: dict[str, InstrumentConfig], paths: AppPaths, reason: str | None = None) -> frozenset[int]:
    """Misiunea 36 (E8): elementele analizei în lot ale căror parametri s-au schimbat de atunci — aceeași amprentă ca
    analiza aleasă (``services.outdated_reason``, misiunea 35, A1). Un element șters sau arhivat nu se mai marchează.
    ``reason`` = doar rândurile vechi din acel motiv („data” = datele re-descărcate, misiunea 37, E4)."""
    by_id = {i.id: i for i in items}
    overrides = state("spread_overrides", {})
    found = {r.item.id: services.outdated_reason(r, by_id[r.item.id], params, overrides.get(r.item.id), configs, paths)
             for r in results if isinstance(r, ItemAnalysis) and r.item.id in by_id}
    return frozenset(i for i, why in found.items()  # „lang” nu e „vechi”: rândul spune limba (batch_rows)
                     if why is not None and why != "lang" and (reason is None or why == reason))


def finish_job(job: jobs.Job) -> None:
    """Preia o analiză terminată: rezultatele în sesiune, mesajul pe pagina care a pornit-o. O anulare cerută după
    ultimul punct de progres e tot anulare: rezultatul nu se afișează (fișierele raportului rămân pe disc)."""
    st.session_state.pop(JOB_KEY, None)
    page = job.meta.get("source", "analysis")
    where = "list_actions" if page == "list" else page  # misiunea 30 (I4): lângă butonul care a pornit analiza
    if job.cancelled or job.cancel_requested:
        flash(where, "info", t("app.job.cancelled", label=job.label))
        return
    if job.error is not None:
        flash(where, "error", t("app.job.failed", label=job.label, reason=friendly(job.error).text()))
        return
    if job.kind == "demo":
        st.session_state["demo_analysis"] = job.result
        return
    results = list(job.result or [])
    for r in results:
        if isinstance(r, ItemAnalysis):
            state("analyses", {})[r.item.id] = r
    if job.kind == "batch":  # misiunea 36 (E8): rezultatele, ca rândurile vechi să poată fi marcate la afișare
        st.session_state["batch"] = results
        return
    out = results[0]
    if isinstance(out, ItemFailure):  # motivul e deja un mesaj simplu, cu ce poți face (errors.friendly)
        flash(where, "error", t("app.run_one.analiza_nu_s", symbol=out.item.symbol, reason=out.reason))
        return
    select_next("analysis_item", out.item.id)
    if page == "list":  # misiunea 30 (I4): direct în „Analiză”, cu rezultatul (înainte: un mesaj în „Listă”)
        st.session_state[TAB_NEXT] = "analysis"


@st.fragment(run_every=JOB_POLL_SECONDS)
def job_panel() -> None:
    """Panoul analizei în curs (sus, deasupra tab-urilor): progresul, durata, „Anulează”; la sfârșit preia rezultatul
    și repornește pagina. Reîmprospătat la fiecare :data:`JOB_POLL_SECONDS`, fără restul paginii."""
    job = analysis_job()
    if job is None:
        return
    if job.done:
        finish_job(job)
        st.rerun()
        return
    with st.container(border=True):
        st.markdown(t("app.job.title", label=job.label, elapsed=job.elapsed))
        if job.meta.get("n_paths"):
            st.caption(services.wait_message(job.meta["n_paths"]))
        st.progress(job.fraction, text=job.text or t("app.job.starting"))
        if not job.cancel_requested and st.button(t("app.job.cancel"), key="job_cancel", icon=":material/cancel:"):
            job.cancel()  # efectiv la următorul punct de progres; panoul îl preia la următoarea reîmprospătare
        if job.cancel_requested:
            st.caption(t("app.job.cancelling"))


#: Misiunea 30 (I3): precizia aleasă (rapid / precis / din Setări), aceeași în „Listă” și în „Analiză”, pe sesiune.
SPEED_CHOICE = "speed_choice"
SPEED_OPTIONS: tuple[str | None, ...] = ("rapid", "precis", None)


def _keep_speed(key: str) -> None:
    st.session_state[SPEED_CHOICE] = st.session_state.get(key)


def speed_radio(container: Any, key: str, params: AnalysisParams) -> AnalysisParams:
    """Alegerea preciziei lângă butonul „Analizează” (implicit „rapid”, ``services.DEFAULT_SPEED``): două
    widget-uri (unul pe pagină), o singură valoare pe sesiune (:data:`SPEED_CHOICE`). Întoarce parametrii cu
    traiectoriile alese (``services.with_speed``)."""
    if SPEED_CHOICE not in st.session_state:
        st.session_state[SPEED_CHOICE] = services.DEFAULT_SPEED
    st.session_state[key] = st.session_state[SPEED_CHOICE]  # înaintea widget-ului: aceeași alegere peste tot
    speed = container.radio(t("app.page_analysis.precision"), list(SPEED_OPTIONS), horizontal=True, key=key,
                            format_func=lambda s: services.SPEED_LABELS.get(
                                s, t("app.page_analysis.din_setari_traiectorii", n_paths=params.n_paths)),
                            help=t("app.page_analysis.rapid_estimare_grosiera"), on_change=_keep_speed, args=(key,))
    return services.with_speed(params, speed)


def run_one(store: Store, item: WatchItem, manager: DataManager, paths: AppPaths, params: AnalysisParams,
            configs: dict[str, InstrumentConfig], from_list: bool = False) -> None:
    """Analiza unui element, în fundal (:func:`start_analysis`)."""
    start_analysis(store, [item], manager, paths, params, configs, source="list" if from_list else "analysis")


def run_one_now(store: Store, item: WatchItem, manager: DataManager, paths: AppPaths, params: AnalysisParams,
                configs: dict[str, InstrumentConfig]) -> None:
    """Analiza unui element în firul scriptului (prima analiză din asistent, „rapid”, ~40 s), cu bară de progres."""
    wait = st.info(services.wait_message(params.n_paths, background=False))
    bar = st.progress(0.0, text=t("app.run_one.date_si_calibrare", symbol=item.symbol))

    def sim_progress(fraction: float, text: str) -> None:
        bar.progress(min(max(fraction, 0.0), 1.0), text=f"{item.symbol}: {text}")

    out = services.analyze_many(store, [item], manager, paths, params, configs,
                                overrides=state("spread_overrides", {}), sim_progress=sim_progress)[0]
    bar.empty()
    wait.empty()
    if isinstance(out, ItemFailure):  # motivul e deja un mesaj simplu, cu ce poți face (errors.friendly)
        st.error(t("app.run_one.analiza_nu_s", symbol=item.symbol, reason=out.reason))
        return
    state("analyses", {})[item.id] = out
    select_next("analysis_item", item.id)


def render_analysis(a: ItemAnalysis) -> None:
    mode = currency_mode()
    s = a.shown_summary(mode)  # misiunea 27: sumele în moneda aleasă în antet (când se poate)
    kind = s.get("instrument") or a.item.instrument_kind
    st.markdown(t("app.render_analysis.date_pana_la", symbol=a.item.symbol, s=services.date_text(s.get("as_of")),
                  s2=s['focus']))
    broker_name = s.get("broker") or t("app.render_analysis.fara_profil_de")
    st.markdown(t("app.render_analysis.broker_tip", broker_name=broker_name, kind=services.kind_hint(kind)))
    status = currency_status(a, mode)
    if status:  # în ce monedă sunt sumele de mai jos și, dacă nu sunt în cea aleasă, de ce
        st.caption(status)
    for line in s.get("cost_banner") or []:  # sursa costurilor și override-urile manuale active, primele
        st.info(line)
    if a.item.id != services.DEMO_ITEM_ID and a.result.simulation.config.n_paths < DECISION_PATHS:
        st.info(services.PRECISE_HINT)  # prima analiză pornește pe „rapid”: decizia cere „precis”
    simple = plain_block(a, s)
    if simple:  # „Simplu”: rezumatul, graficul, avertismentele și acțiunile; cifrele în „Detaliat”
        simple_chart_block(a)
        show_alerts(s)
        analysis_actions(a, embed=False)
        return
    figs = s.get("key_figures") or []
    if figs:  # aceleași cinci cifre ca sus în raport, fără culori care depind de valoare
        for col, (label, value, note) in zip(st.columns(len(figs)), figs):
            box = col.container(border=True)  # nu st.metric: acela taie valorile lungi („-0.60 EUR ± 1…”)
            box.caption(label)
            box.markdown(f"**{value}**")
            if note:
                box.caption(note)
    tail = tail_note.Assessment.from_dict(s.get("tail"))
    if tail:  # nota despre probabilitățile mici (misiunile 12, 12.1): o dată, lângă cifrele-cheie; „Simplu” = „Pe scurt”
        st.info(f"**{t('tail_note.title')}.** " + " ".join(tail_note.block_sentences(tail)))
    if s.get("must_be_true"):
        st.markdown(t("app.render_analysis.ce_trebuie_sa") + "\n".join(f"- {x}" for x in s["must_be_true"]))
    show_alerts(s)
    cols = st.columns(5)
    cols[0].metric(t("app.render_analysis.p_pierdere_la", s=s['focus']), pct(s["prob_loss"]),
                   help=t("app.render_analysis.mediana_modelelor_probab"))
    drift = s.get("drift_mode") or "zero"  # misiunea 14 (A13-01): aceeași etichetă și frază ca cardul
    # misiunea 15: varianta scurtă în etichetă (st.metric taie eticheta lungă), eticheta întreagă și fraza în tooltip
    tag = target_first_note.card_tag_short(drift)
    cols[1].metric(t("app.render_analysis.p_tinta_inainte") + (f" — {tag}" if tag else ""), pct(s["prob_target_first"]),
                   help=target_first_help(drift, s.get("levels_mode") or "close"))
    cols[2].metric("MDD P5", pct(s["mdd_p5"]), help=t("app.render_analysis.drawdown_ul_pe"))
    cols[3].metric(t("app.render_analysis.volatilitate_anualizata"), pct(s["vol_annual"]),
                   help=t("app.render_analysis.din_fereastra_de"))
    cols[4].metric(t("app.render_analysis.break_even_dupa"), pct(s["break_even_pct"], 2),
                   help=t("app.render_analysis.cat_trebuie_sa"))
    if s.get("cost_move_pct") is not None:  # CFD: tot ce scade EV-ul la orizontul principal (misiunea 12.3)
        cols[4].caption(t("app.render_analysis.cost_move", horizon=s["focus"], pct=pct(s["cost_move_pct"], 2)))
    if s.get("cost_source_rows"):
        with st.expander(t("app.render_analysis.costuri_si_provenienta", p1=s.get('broker') or 'broker')):
            st.markdown("\n".join(f"- {x}" for x in s.get("cost_source_lines") or []))
            st.table(services.cost_source_frame(s["cost_source_rows"])
                     .set_index(t("app.render_analysis.cost_specificatie")))
    for line in s.get("spread_floor_lines") or []:
        st.warning(line)
    for line in s.get("vol_lines") or []:
        st.caption(line)
    if s.get("shares_rows"):
        with st.expander(t("app.render_analysis.compara_cu_actiuni"), expanded=True):
            st.markdown("\n".join(f"- {x}" for x in s.get("shares_lines") or []))
            st.table(services.shares_frame(s["shares_rows"]).set_index(t("col.horizon")))
            if s.get("grid_rows"):
                st.markdown(t("app.render_analysis.sensibilitate_la_spreadu")
                            + "\n".join(f"- {x}" for x in s["grid_lines"]))
                st.table(services.grid_frame(s["grid_head"], s["grid_rows"]).set_index(s["grid_head"][0]))
            st.caption(" ".join(s.get("shares_method") or []))
    if s.get("expectancy_lines"):
        st.markdown(t("app.render_analysis.valoarea_asteptata_si") + "\n".join(f"- {x}" for x in s["expectancy_lines"]))
    if s.get("mode_lines"):
        with st.expander(t("app.render_analysis.tinta_si_stopul")):
            st.markdown("\n".join(f"- {x}" for x in s["mode_lines"]))
            if "levels_modes" in tail.sections:
                st.caption(tail_note.ref_text(tail.sections["levels_modes"]))
    if s.get("breakeven_lines"):
        st.markdown(t("app.render_analysis.ce_crestere_ai") + "\n".join(f"- {x}" for x in s["breakeven_lines"]))
    if s.get("level_lines"):
        with st.expander(t("app.render_analysis.nivelurile_tale_fata"), expanded=True):
            st.markdown("\n".join(f"- {x}" for x in s["level_lines"]))
            if "levels" in tail.sections:
                st.caption(tail_note.ref_text(tail.sections["levels"]))
    if s.get("sensitivity"):
        st.markdown(t("app.render_analysis.sensibilitate_la_deriva", s=s['focus']))
        frame = services.sensitivity_frame(s)
        st.dataframe(styled(frame), hide_index=True)
        st.caption(" ".join(s.get("sensitivity_lines") or []))
    if s.get("replay_target") is not None:
        diff = s.get("replay_diff_pp")
        st.caption(t("app.render_analysis.rejucarea_istorica_a", pct=pct(s['replay_target']),
                     pct2=pct(s['replay_stop']))
                   + (t("app.render_analysis.simularea_fata_de", diff=diff) if diff is not None else "."))
    if s.get("replay_recent_lines"):
        st.caption(t("app.render_analysis.intrari_recente_fara")
                   + " ".join(s["replay_recent_lines"]))
    analysis_actions(a)


def currency_mode() -> str:
    """Moneda sumelor în sesiune (misiunea 27, o singură sursă): ultima alegere din comutatorul din antet
    (``currency_choice``), altfel implicitul din Setări (``currency_default``)."""
    return st.session_state.get("currency_choice") or st.session_state.get("currency_default", dcur.DEFAULT_MODE)


def choose_currency(key: str) -> None:
    """Clic pe comutatorul monedei: alegerea rămâne pentru restul sesiunii (toate analizele, raportul din pagină și
    descărcarea lui)."""
    value = st.session_state.get(key)
    if value in dcur.MODES:
        st.session_state["currency_choice"] = value
    else:
        st.session_state[key] = currency_mode()


def selected_analysis() -> ItemAnalysis | None:
    """Analiza elementului ales în „Analiză” (cea arătată acolo), dacă există în sesiune."""
    analyses = st.session_state.get("analyses") or {}
    return analyses.get(st.session_state.get("analysis_item"))


def currency_switch() -> None:
    """„Sume afișate în: moneda contului / moneda instrumentului” în antet (mereu prezent: un element care apare /
    dispare deasupra tab-urilor le-ar recrea). Dezactivat, pe „moneda contului”, cu motivul în indicație, când analiza
    aleasă în „Analiză” nu poate arăta moneda instrumentului (instrument în EUR, monedă necunoscută, fără curs, curs
    „VECHI”); preferința rămâne și revine la o analiză care o poate arăta."""
    a = selected_analysis()
    choice = a.display if a is not None else None
    blocked = choice is not None and choice.display is None
    key = f"currency_switch_{i18n.current()}"
    shown = dcur.DEFAULT_MODE if blocked else currency_mode()
    if st.session_state.get(key) != shown:
        st.session_state[key] = shown
    if blocked:
        reason = t("app.currency_switch.disabled", symbol=a.item.symbol, reason=dcur.reason_text(choice))
    else:
        reason = t("app.currency_switch.help")
    st.segmented_control(t("app.currency_switch.label"), list(dcur.MODES), required=True,
                         format_func=lambda v: t(f"app.currency_switch.{v}"), key=key, on_change=choose_currency,
                         args=(key,), disabled=blocked, help=reason)


def currency_status(a: ItemAnalysis, mode: str) -> str:
    """Rândul de deasupra sumelor: moneda lor (și cursul) sau de ce au rămas în moneda contului; nimic la un
    instrument în moneda contului afișat în moneda contului (nu e nimic de spus)."""
    choice = a.display
    if mode != "instrument" and choice.reason == "same":
        return ""
    if mode == "instrument" and not a.in_instrument_currency(mode) and choice.display is not None:
        mode = "account"  # analiză fără raportul în moneda instrumentului (ex. din demo): sumele sunt în EUR
    return dcur.status_text(choice, mode)


def simple_chart_block(a: ItemAnalysis) -> None:
    """Misiunea 27: graficul din „Simplu” — același PNG ca în raport (distribuția la orizontul principal, cu intrarea,
    stopul și ținta), cu aceeași etichetă dedesubt. O analiză fără orizonturi n-are grafic."""
    import base64

    png = getattr(a.result, "simple_chart", None)
    if png:
        st.image(base64.b64decode(png),
                 caption=report_builder.simple_chart_caption(a.result.simulation.config.drift_mode))


def show_alerts(s: dict[str, Any]) -> None:
    """Avertismentele: o singură dată, ordonate după gravitate, înaintea detaliilor (în ambele moduri)."""
    alerts = s.get("alerts") or [[None, "", n] for n in s.get("notices") or []]  # rulări vechi: doar textele
    for severity, ref, text in alerts:
        show = (st.error if severity == BLOCKS or text.startswith(broker.CLOSE_ONLY_PREFIX)
                else st.info if severity == INFO else st.warning)
        show(f"{ref} · {severity_label(severity)}: {text}" if severity else text)


def current_view() -> str:
    """Modul de afișare al sesiunii (misiunea 26, o singură sursă): ultima alegere explicită din comutator
    (``view_choice``), altfel valoarea implicită a sesiunii (``view_default``: Setări → Afișare, iar pe „automat”
    regula primelor analize, ``plain_summary.FIRST_RUNS_SIMPLE``)."""
    return st.session_state.get("view_choice") or st.session_state.get("view_default", "detailed")


def choose_view(key: str) -> None:
    """Clic pe comutator: alegerea rămâne pentru restul sesiunii, pentru toate analizele și pentru raportul din
    pagină. Fără selecție (n-ar trebui să apară, comutatorul e ``required``), rămâne modul de dinainte."""
    from plain_summary import VIEWS

    value = st.session_state.get(key)
    if value in VIEWS:
        st.session_state["view_choice"] = value
    else:
        st.session_state[key] = current_view()


def plain_block(a: ItemAnalysis, s: dict[str, Any] | None = None) -> bool:
    """„Pe scurt” deasupra cifrelor-cheie, cu „Ce înseamnă?” și comutatorul „Simplu / Detaliat” (implicit „Simplu”
    la primele analize). Întoarce ``True`` în modul „Simplu”.

    Comutatorul arată mereu modul sesiunii (:func:`current_view`), deci analiza următoare, alt element, demo-ul și
    cealaltă limbă pornesc din aceeași alegere; valoarea se pune înaintea creării widget-ului (fără ``default``)."""
    from plain_summary import VIEWS, glossary

    sentences = (s if s is not None else a.summary).get("plain") or []
    if not sentences:
        return False
    key = f"view_mode_{a.item.id}_{i18n.current()}"
    view = current_view()
    if st.session_state.get(key) != view:
        st.session_state[key] = view
    st.segmented_control(t("plain.mode_label"), list(VIEWS), required=True, format_func=lambda v: t(f"plain.mode_{v}"),
                         key=key, on_change=choose_view, args=(key,), help=t("plain.mode_help"))
    with st.container(border=True):
        st.markdown(f"**{t('plain.title')}**")
        st.markdown("\n".join(f"- {x}" for x in sentences))
        with st.expander(t("plain.glossary_title")):
            st.markdown("\n".join(f"- **{term}** — {text}" for term, text in glossary()))
    return view == "simple"


def analysis_actions(a: ItemAnalysis, embed: bool = True) -> None:
    """Notele, promptul (copiere, text), descărcările și, în „Detaliat”, raportul complet în pagină.

    Raportul din pagină se deschide pe „Detaliat”, modul în care e afișat (misiunea 26: înainte avea modul de la
    generare, „Simplu” la primele analize, deci graficele erau ascunse sub „Detaliat”); fișierul descărcat rămâne
    neschimbat."""
    for note in a.notes:
        st.warning(note)
    if a.store_warning:
        st.warning(a.store_warning)
    mode = currency_mode()
    html_path = a.shown_html_path(mode)  # misiunea 27: raportul în moneda aleasă (promptul rămâne în moneda contului)
    suffix = f"_{a.display.display.code}" if a.in_instrument_currency(mode) and a.display.display else ""
    c1, c2 = st.columns([1, 3])
    if c1.button(t("app.render_analysis.copiaza_promptul"), key=f"copy_{a.item.id}", type="primary"):
        ok, reason = services.copy_to_clipboard(a.prompt)
        if ok:
            st.success(t("app.render_analysis.promptul_e_in"))
        else:
            st.warning(t("app.render_analysis.clipboard_indisponibil_c", reason=reason))
            st.code(a.prompt, language=None)
    with c2:
        # copia ACESTEI rulări (misiunea 18: reports/<simbol>_<dată> e suprascris de alt element cu același simbol)
        file_actions(html_path, f"rep_{a.item.id}", a.prompt_path, name=a.result.html_path.stem,
                     report_suffix=suffix)
        st.download_button(t("app.render_analysis.descarca_raportul_markdo"), services.analysis_markdown(a),
                           file_name=f"{a.result.html_path.stem}.md", mime="text/markdown", key=f"md_{a.item.id}",
                           help=t("app.render_analysis.cifrele_cheie_antetul"))
    with st.expander(t("app.render_analysis.promptul_text")):
        st.code(a.prompt, language=None)
    if embed and html_path.is_file():  # analiza rămâne în sesiune, raportul poate fi șters între timp
        embed_html(report_builder.embedded(html_path.read_text(encoding="utf-8"), "detailed"), height=1500)


def demo_section(paths: AppPaths) -> None:
    """Modul demo: un raport complet pe date de probă incluse, fără internet, marcat „DATE DE PROBĂ”."""
    import demo

    a = st.session_state.get("demo_analysis")
    with st.container(border=True):
        c1, c2 = st.columns([3, 1])
        c1.markdown(t("app.demo_section.demo_un_raport"))
        if c2.button(t("app.demo_section.ruleaza_demo_ul") if a is None else t("app.demo_section.ruleaza_din_nou"),
                     key="demo_run", disabled=job_busy(), help=t("app.job.busy_hint") if job_busy() else None):
            start_demo(paths)
        if a is None:
            return
        if lang_band(a, "lang_rerun_demo"):  # misiunea 41 (F1)
            start_demo(paths)
        if services.other_language(a):
            return
        st.warning(demo.DEMO_BANNER)
        if st.button(t("app.demo_section.ascunde_demo_ul"), key="demo_hide"):
            st.session_state.pop("demo_analysis", None)
            st.rerun()
        render_analysis(a)


def entry_mode_choice(store: Store, item: WatchItem, manager: DataManager, configs: dict[str, InstrumentConfig],
                      currency: Any = None, scale_for: Callable[[str, str], float] | None = None) -> str | None:
    """„Analiză”: modul de intrare al elementului (misiunea 29, B1) — la piață / ordin limită, păstrat pe element (și
    „Analizează” din Listă îl folosește), cu prețul de acum din cache. Un element fără intrare e la piață; unul salvat
    înainte de misiunea 29 nu are mod (``None``): regula veche (piață la cel mult 1% de preț, altfel refuz)."""
    quote = services.cached_quote(manager, item.symbol)
    scale = _price_scale(configs, item.symbol, item.instrument_kind, scale_for)
    if quote is not None:
        unit = (currency or services.detect_currency(item.symbol)).price_label(scale)  # misiunea 35: rândul brokerului
        st.markdown(t("app.levels.price_now", price=quote.price * scale, u=f" {unit}", date=quote.as_of))
    if item.entry is None:
        st.caption(t("app.page_analysis.mode_market_only"))
        return "market"
    options = list(basis.ENTRY_MODES)
    mode = st.radio(t("app.levels.mode"), options, index=options.index(item.entry_mode) if item.entry_mode in options
                    else None, horizontal=True, key=f"an_mode_{item.id}",
                    format_func=lambda m: t(f"app.levels.mode.{m}"), help=t("app.levels.mode_help"))
    if mode is None:
        st.caption(t("app.page_analysis.mode_unset"))
        return None
    if mode != item.entry_mode:
        try:
            store.update_item(item.id, entry_mode=mode)
        except (ValueError, StoreError) as exc:
            st.error(str(exc))
    if quote is not None and mode == "limit" and item.entry > quote.price * scale * (1 + 1e-9):
        st.warning(t("app.levels.limit_above", entry=item.entry, price=quote.price * scale))
    return mode


def page_analysis(store: Store, manager: DataManager, configs: dict[str, InstrumentConfig], paths: AppPaths,
                  params: AnalysisParams) -> None:
    st.subheader(t("app.page_analysis.analiza"))
    show_flash("analysis")
    demo_section(paths)
    items = safe_items(store, ["now", "watch"])
    if not items:
        st.info(t("app.page_analysis.nu_exista_elemente"))
        return
    chosen = item_picker(t("app.common.item"), items, key="analysis_item")
    if chosen is not None:
        st.caption(t("app.page_analysis.tip_broker", instrument_kind=services.kind_hint(chosen.instrument_kind),
                     p1=params.broker or t("app.page_analysis.fara_profil_costurile")), help=services.KIND_HELP)
    spread_inputs(chosen, params, paths, configs, manager)
    if chosen is not None:
        params = analysis_turnover(store, chosen, params, paths)
        mode = entry_mode_choice(store, chosen, manager, configs,
                                 services.item_currency(chosen.symbol, chosen.instrument_kind, params, paths, configs),
                                 services.scale_lookup(params, paths, configs))
        entry_values = state("spread_overrides", {}).setdefault(chosen.id, {})
        if mode is None:
            entry_values.pop(services.MODE_KEY, None)
        else:
            entry_values[services.MODE_KEY] = mode
        if chosen.levels.stop is None:  # fără stop: alocarea explicită (acțiunile / ETF-urile o cer)
            cfd = chosen.instrument_kind == "cfd"
            a1, a2 = st.columns(2)
            exposure = num_input(a1, t("app.page_analysis.expunere_fara_stop" if cfd
                                       else "app.page_analysis.alocare_fara_stop"), None,
                                 min_value=0.0, format="%.2f", key=f"an_notional_{chosen.id}",
                                 help=t("app.page_analysis.fara_stop_un") if cfd else
                                      t("app.page_analysis.fara_stop_actiunile"))
            share = num_input(a2, t("app.page_analysis.sau_procent_din"), None, min_value=0.0, max_value=100.0,
                              format="%.1f", percent=True,
                              key=f"an_allocation_{chosen.id}", help=t("app.page_analysis.folosit_doar_daca"))
            entry_values.pop(services.NOTIONAL_KEY, None)
            entry_values.pop(services.ALLOCATION_KEY, None)
            if exposure:
                entry_values[services.NOTIONAL_KEY] = float(exposure)
            elif share:
                entry_values[services.ALLOCATION_KEY] = float(share) / 100.0
            elif not cfd:
                st.warning(t("app.page_analysis.fara_stop_si"))
    # misiunea 29 (I2): capitalul are un singur loc, Setările (salvat); aici doar se arată — înainte un câmp al
    # paginii, doar pentru sesiune, pe care „Analizează” din Listă îl ignora
    st.caption(services.capital_line(params))
    params = speed_radio(st, "an_speed", params)  # misiunea 30 (I3): aceeași alegere ca în „Listă”, lângă buton
    bad_capital: list[str] = []
    now_items = [i for i in items if i.status == "now"]
    # revizuirea E3: câmpurile respinse ale elementului AFIȘAT, ținute pentru celelalte butoane; doar el — textele altor
    # elemente sunt aruncate de Streamlit când „Analiză” trece la alt element (o intrare rămasă ar bloca fără motiv)
    rejected = st.session_state.get(NUM_REJECTED) or {}
    st.session_state[REJECTED_INPUTS] = {} if chosen is None else {chosen.id: list(dict.fromkeys(
        str(name) for k, name in rejected.items() if str(k).startswith("an_")))}
    busy = job_busy()  # misiunea 15 (A13-07): o singură analiză odată; restul paginii rămâne folosibil
    c1, c2 = st.columns(2)
    if c1.button(t("app.page_analysis.analizeaza_elementul_ale"), type="primary", key="analysis_run",
                 disabled=bool(bad_capital) or busy, help=t("app.job.busy_hint") if busy else None) and gate(prefix="an_", action="run"):
        run_one(store, chosen, manager, paths, params, configs)
    if c2.button(t("app.page_analysis.analizeaza_toate_element", now_items=len(now_items)), key="analysis_run_now",
                 disabled=not now_items or bool(bad_capital) or busy, help=t("app.job.busy_hint") if busy else None) and gate(prefix="an_", action="run"):
        start_analysis(store, now_items, manager, paths, params, configs, batch=True)
    if busy:
        st.caption(t("app.job.busy_hint"))
    if chosen is not None:
        data_zone(chosen, manager, busy)
    batch = st.session_state.get("batch")
    if batch:
        stale = batch_outdated(batch, items, params, configs, paths)
        by_data = batch_outdated(batch, items, params, configs, paths, reason="data")
        st.dataframe(styled(batch_rows(batch, stale, by_data)), hide_index=True)
    if chosen is None:
        return
    analysis = st.session_state.get("analyses", {}).get(chosen.id)
    reason = None if analysis is None else services.outdated_reason(  # misiunea 35 (A1) + 37 (E4): de ce e „veche”
        analysis, chosen, params, state("spread_overrides", {}).get(chosen.id), configs, paths)
    outdated = reason is not None
    if reason == "lang":  # misiunea 41 (F1): aceleași cifre, textele în altă limbă
        if lang_band(analysis, f"lang_rerun_{chosen.id}"):
            run_one(store, chosen, manager, paths, params, configs)
    elif outdated:
        st.warning(t("app.page_analysis.data_changed" if reason == "data" else "app.page_analysis.params_changed"))
    if analysis is None or outdated:
        if analysis is None:
            st.info(t("app.page_analysis.elementul_nu_a"))
        if chosen.last_report_path:
            st.caption(t("app.page_analysis.ultimul_raport_salvat", last_report_path=chosen.last_report_path,
                         last_analyzed_at=services.local_time(chosen.last_analyzed_at, seconds=False)))
            file_actions(Path(chosen.last_report_path), f"last_{chosen.id}",
                         Path(chosen.last_prompt_path) if chosen.last_prompt_path else None)
        return
    render_analysis(analysis)


def page_compare(store: Store, manager: DataManager, configs: dict[str, InstrumentConfig],
                 params: AnalysisParams, paths: AppPaths) -> None:
    st.subheader(t("app.tab.compare"))
    st.caption(t("app.page_compare.aceeasi_logica_ca"))
    items = safe_items(store, ["now", "watch"])
    if not items:
        st.info(t("app.page_compare.nu_exista_elemente"))
        return
    by_id = {i.id: i for i in items}
    # cheia depinde de elementele existente: după o adăugare/ștergere selecția revine la „toate”, altfel Streamlit ar
    # păstra vechea selecție și elementul nou n-ar intra în comparare
    chosen = st.multiselect(t("app.common.items"), list(by_id), default=list(by_id),
                            placeholder=t("app.common.choose_options"),
                            format_func=lambda i: by_id[i].label,
                            key="compare_items_" + "-".join(map(str, by_id)))
    c1, c2 = st.columns([2, 1])
    sort_key = c1.selectbox(t("app.page_compare.sortare_dupa"), list(SORT_KEYS),
                            index=list(SORT_KEYS).index("prob_loss"),
                            format_func=lambda k: sort_labels().get(k, k), key="compare_sort")
    descending = c2.toggle(t("app.page_compare.descrescator"), value=default_descending(sort_key),
                           key=f"compare_desc_{sort_key}")
    res = st.session_state.get("compare")
    # misiunea 41 (F1): aceeași comparare — elementele rezultatului (cele care mai există), nu selecția de acum
    again = [] if res is None else [i.id for i, _ in [*res.rows, *res.skipped] if i.id in by_id]
    rerun = res is not None and lang_band(res, "lang_rerun_compare", disabled=not again)
    if rerun:
        chosen = again
    if (st.button(t("app.page_compare.compara"), type="primary", key="compare_run", disabled=not chosen or job_busy(),
                  help=t("app.job.busy_hint") if job_busy() else None) or rerun) and not blocked_items(
            [by_id[i] for i in chosen]):  # revizuirea E3
        with st.spinner(t("app.page_compare.simulez_elemente", chosen=len(chosen))):
            try:
                st.session_state["compare"] = services.compare_items(
                    [by_id[i] for i in chosen], manager, params, configs, sort_key, descending, paths,
                    overrides=copy.deepcopy(state("spread_overrides", {})))  # misiunea 37 (E7): ca „Analiză”
                if rerun:  # misiunea 41 (F1): banda veche nu rămâne deasupra rezultatului nou
                    st.rerun()
            except services.BrokerError as exc:
                st.error(t("app.page_compare.profilul_brokerului_nu", exc=exc))
    res = st.session_state.get("compare")
    if res is None or services.other_language(res):
        return
    frame = services.compare_frame(res)
    if frame.empty:
        st.warning(t("app.page_compare.niciun_element_nu"))
    else:
        st.markdown(t("app.page_compare.orizont_principal", focus=res.focus))
        # misiunea 19: coloana P(țintă înainte de stop) cu eticheta și explicația din analiză („reper geometric” la
        # deriva zero); doar eticheta afișată și tooltip-ul — fără ``format``, ca Styler-ul să rămână (vezi ``styled``)
        # misiunea 41 (F8): eticheta scurtă (antetul lung lățea coloana); numele întreg și explicația, în tooltip
        col, tag = t("col.target_first_pct"), target_first_note.card_tag_short(res.drift_mode)
        short = t("col.target_first_short")
        config = {col: st.column_config.Column(label=short + (f" — {tag}" if tag else ""),
                                               help=col + (f" — {tag}" if tag else "") + "\n\n"
                                               + target_first_help(res.drift_mode, res.levels_mode))}
        st.dataframe(styled(frame), hide_index=True, width="stretch",
                     column_config=config if col in frame.columns else None)
    for item, reason in res.skipped:
        st.warning(t("app.page_compare.sarit", symbol=item.symbol, reason=reason))


def cleanup_section(store: Store, manager: DataManager) -> None:
    """Elementele vechi fără date (adăugate înainte de verificarea simbolului): găsite la cerere, șterse doar după
    confirmare (nimic automat)."""
    with st.expander(t("app.cleanup_section.curata_lista_elemente")):
        st.caption(t("app.cleanup_section.cauta_elementele_care"))
        if st.button(t("app.cleanup_section.cauta_elemente_fara"), key="cleanup_find"):
            st.session_state["cleanup_found"] = [i.id for i in services.items_without_data(store, manager)]
        found = st.session_state.get("cleanup_found")
        if found is None:
            return
        items = [i for i in safe_items(store) if i.id in set(found)]
        if not items:
            st.success(t("app.cleanup_section.niciun_element_fara"))
            return
        st.warning(t("app.cleanup_section.fara_date") + ", ".join(i.label for i in items))
        confirm = st.checkbox(t("app.cleanup_section.confirm_stergerea_celor", items=len(items)),
                              key="cleanup_confirm")
        if st.button(t("app.cleanup_section.sterge_elementele_fara"), key="cleanup_delete", disabled=not confirm):
            try:
                n = services.delete_items(store, [i.id for i in items])
                st.session_state.pop("cleanup_found", None)
                flash("list", "success", t("app.cleanup_section.sterse_elemente_fara", n=n))
                st.rerun()
            except StoreError as exc:
                st.error(str(exc))


def page_history(store: Store) -> None:
    st.subheader(t("app.tab.history"))
    try:  # doar simbolurile analizate cu succes (cele fără date sau neanalizate nu apar)
        items = services.analyzed_items(store)
    except StoreError as exc:
        st.error(t("app.page_history.lista_nu_poate", exc=exc))
        return
    if not items:
        st.info(t("app.page_history.nicio_analiza_reusita"))
        return
    chosen = item_picker(t("app.common.item"), items, key="history_item")
    if chosen is None:
        return
    try:
        runs = store.list_runs(chosen.id)
    except StoreError as exc:
        st.error(t("app.page_history.istoricul_nu_poate", exc=exc))
        return
    if not runs:
        st.info(t("app.page_history.elementul_nu_a"))
        return
    frame = services.history_frame(runs)
    st.dataframe(styled(frame.drop(columns=[t("col.report")])), hide_index=True)
    metric_cols = [c for c in (t("col.prob_loss_pct"), t("col.target_first_pct"), "MDD P5 %", t("col.volatility_pct"))
                   if c in frame and frame[c].notna().any()]
    if len(runs) >= 2 and metric_cols:
        # momentele ca etichete (nu axă continuă de timp): rulările apropiate nu produc diviziuni de milisecunde
        chart = frame[[t("col.ran_at"), *metric_cols]].copy()
        chart[t("col.ran_at")] = [services.local_time(r.ran_at, sortable=True) for r in runs]  # ordinea = timpul
        st.line_chart(chart, x=t("col.ran_at"), y=metric_cols,
                      x_label=t("app.page_history.rularea_ora_locala"), y_label="%")
    else:
        st.caption(t("app.page_history.graficul_evolutiei_apare"))
    by_id = {r.id: r for r in runs}
    run_id = st.selectbox(t("app.page_history.raportul_rularii"), list(by_id)[::-1],
                          format_func=lambda i: t("app.page_history.date_pana_la",
                                                  ran_at=services.local_time(by_id[i].ran_at),
                                                  p1=services.date_text(by_id[i].summary.get('as_of'))),
                          key="history_run")
    run = by_id[run_id]
    file_actions(Path(run.report_path) if run.report_path else None, f"hist_{run.id}",
                 Path(run.prompt_path) if run.prompt_path else None)


def page_calibration(paths: AppPaths, manager: DataManager) -> None:
    st.subheader(t("app.tab.calibration"))
    st.markdown(t("app.page_calibration.cat_de_bine"))
    reports = state("calib", {})
    for source, label in (("real", t("app.page_calibration.analize_reale_jurnal")),
                          ("backtest", t("app.page_calibration.backtest_walk_forward"))):
        with st.container(border=True):
            st.markdown(f"**{label}**")
            if st.button(t("app.page_calibration.evalueaza", lower=label.lower()), key=f"calib_run_{source}"):
                try:
                    with st.spinner(t("app.page_calibration.evaluating")):
                        reports[source] = services.evaluate_journal(paths, source, manager_for=lambda i: manager) \
                            or "missing"
                except JournalError as exc:
                    st.error(t("app.page_calibration.jurnalul_nu_poate", exc=exc))
            rep = reports.get(source)
            if rep is None:
                st.caption(t("app.page_calibration.apasa_butonul_pentru"))
            elif rep == "missing" or (not isinstance(rep, str) and rep.n_analyses == 0):
                if source == "real":
                    st.info(t("app.page_calibration.nu_exista_inca"))
                else:
                    st.info(t("app.page_calibration.nu_exista_inca_2"))
                    st.code(t("app.page_calibration.python_backtest_py", journal_db=paths.journal_db,
                              cache_dir=paths.cache_dir),
                            language="batch")
            else:
                assert not isinstance(rep, str)
                st.markdown(t("app.page_calibration.analize_pe_simboluri", n_analyses=rep.n_analyses,
                              n_symbols=rep.n_symbols, evaluated=len(rep.evaluated), pending=len(rep.pending)))
                lines = interpretation_lines(rep)
                if lines:
                    st.markdown("\n".join(f"- {line}" for line in lines))
                elif not rep.evaluated:
                    st.caption(t("app.page_calibration.nicio_predictie_nu"))
                with st.expander(t("app.page_calibration.raportul_complet_tabele")):
                    embed_html(build_evaluation_html(rep), height=1200)
    drift_comparison(paths, manager, reports)
    found = services.existing_reports(paths)
    if found:
        st.markdown(t("app.page_calibration.rapoarte_de_calibrare"))
        names = {p.name: p for p in found}
        name = st.selectbox(t("col.report"), list(names), key="calib_saved")
        file_actions(names[name], "calib_saved")


def drift_comparison(paths: AppPaths, manager: DataManager, reports: dict[str, Any]) -> None:
    """Caseta „Compararea derivelor”: același backtest cu derive diferite, pe categorii, modele și orizonturi."""
    with st.container(border=True):
        st.markdown(t("app.drift_comparison.compararea_derivelor_bac"))
        st.caption(t("app.drift_comparison.acelasi_walk_forward"))
        if st.button(t("app.drift_comparison.compara_derivele"), key="calib_run_drifts"):
            try:
                with st.spinner(t("app.page_calibration.evaluating")):
                    reports["drifts"] = services.compare_journal_drifts(paths, manager_for=lambda i: manager) \
                        or "missing"
            except JournalError as exc:
                st.error(t("app.drift_comparison.jurnalul_nu_poate", exc=exc))
        comp = reports.get("drifts")
        if comp is None:
            st.caption(t("app.drift_comparison.apasa_butonul_pentru"))
            return
        if comp == "missing" or len(comp.drifts) < 2 or not comp.evaluated:
            st.info(t("app.drift_comparison.nu_exista_inca"))
            st.code(t("app.drift_comparison.python_backtest_py", journal_db=paths.journal_db,
                      cache_dir=paths.cache_dir), language="batch")
            return
        st.warning(drift_compare.HISTORICAL_WARNING)
        c1, c2, c3 = st.columns(3)
        drift = c1.selectbox(t("col.drift"), [None, *comp.drifts], key="calib_drift",
                             format_func=lambda d: t("app.drift_comparison.toate_comparativ") if d is None
                             else drift_label(d))
        category = c2.selectbox(t("app.drift_comparison.category"), [ALL, *comp.categories], key="calib_category",
                                format_func=services.category_label)
        horizon = c3.selectbox(t("col.horizon"), comp.horizons, key="calib_horizon")
        frame = services.drift_frame(comp, drift, category, horizon)
        st.dataframe(styled(frame), hide_index=True)
        st.caption(t("app.drift_comparison.p5_p95_ideal", effective_n_note=drift_compare.EFFECTIVE_N_NOTE))
        lines = findings(comp)
        here = [x for x in lines if x.startswith(f"{category_heading(category)} · {horizon} ")]
        if here:
            st.markdown("\n".join(f"- {line}" for line in here))
        with st.expander(t("app.drift_comparison.toate_constatarile_categ")):
            st.markdown("\n".join(f"- {line}" for line in lines))
        with st.expander(t("app.drift_comparison.raportul_complet_tabele")):
            embed_html(build_drift_html(comp), height=1400)


def feedback_section(paths: AppPaths) -> None:
    """Pachetul de feedback pentru autor: generat, ARĂTAT, apoi salvat sau descărcat doar la cerere."""
    with st.expander(t("app.feedback_section.pachet_de_feedback"), expanded=True):
        st.caption(t("app.feedback_section.versiunile_antetul_si"))
        if st.button(t("app.feedback_section.genereaza_pachetul_de"), key="fb_build"):
            st.session_state["fb_text"] = services.feedback_pack(paths)
        text = st.session_state.get("fb_text")
        if not text:
            return
        st.code(text, language="markdown")
        c1, c2 = st.columns(2)
        if c1.button(t("app.feedback_section.salveaza_in_feedback"), key="fb_save"):
            st.success(t("app.feedback_section.salvat", text=services.save_feedback(text)))
        c2.download_button(t("app.feedback_section.descarca_feedback_md"), text, file_name="feedback.md",
                           mime="text/markdown",
                           key="fb_download")


def profile_wizard_form(paths: AppPaths) -> None:
    """Asistentul de profil: creează ``brokers/<nume>/`` din șablon cu valorile date; câmpul gol = necunoscut."""
    import profile_wizard as pw
    import where_help

    with field_expander(t("app.profile_wizard_form.profil_de_broker"), sid="profile_wizard",
                        expanded=not services.available_brokers(paths)):
        st.caption(t("app.profile_wizard_form.completeaza_ce_stii"))
        with st.form("wizard_form"):
            c1, c2, c3 = st.columns(3)
            name = c1.text_input(pw.short_label("name"), key="w_name", placeholder="brokerul_meu")
            display = c2.text_input(pw.short_label("display_name"), key="w_display")
            currency = c3.text_input(pw.short_label("account_currency"), key="w_currency", placeholder="EUR")
            where_block(c3, "account_currency")
            values: dict[str, float | None] = {}
            numeric = [(f, label, b) for f, label, b in pw.questions() if b is not None]
            for i in range(0, len(numeric), 3):
                for col, (field_name, label, (lo, hi)) in zip(st.columns(3), numeric[i:i + 3]):
                    if field_name in pw.PERCENT_FIELDS:  # misiunea 14 (A13-21): procente, ca asistentul de broker
                        values[field_name] = pct_input(col, label, None, min_pct=float(lo) * 100,
                                                       max_pct=float(hi) * 100, key=f"w_{field_name}")
                    else:
                        values[field_name] = num_input(col, label, None, min_value=float(lo), max_value=float(hi),
                                                       step=1.0, format="%.2f", key=f"w_{field_name}")
                    where_block(col, where_help.PROFILE_FIELDS[field_name])
            if st.form_submit_button(t("app.profile_wizard_form.creeaza_profilul")) and gate(prefix="w_"):
                answers = pw.ProfileAnswers(name=name.strip(), display_name=display.strip(),
                                            account_currency=currency.strip().upper(), **values)
                try:
                    path, missing = services.create_broker_profile(paths, answers)
                    flash("settings", "success",
                          t("app.profile_wizard_form.profilul_a_fost", name=answers.name, path=path,
                            p1=', '.join(missing) or t("profile_wizard.main.nothing")))
                    st.rerun()
                except (ValueError, services.BrokerError) as exc:
                    st.error(t("app.profile_wizard_form.profilul_nu_a", exc=exc))


def broker_settings(store: Store, paths: AppPaths, params: AnalysisParams) -> None:
    """Profilul de broker: alegere, rulaj lunar, pragul de actualitate și costurile rezolvate cu proveniența lor."""
    st.markdown(t("app.broker_settings.profil_de_broker"))
    import wizard

    # misiunea 22 (E1): moneda contului, doar afișată (se schimbă din asistent), cu aceeași frază ca la pasul 2
    note = wizard.account_note(wizard.broker_display_name(params.broker))
    cur = services.account_currency(store, params, paths)
    st.caption(t("app.broker_settings.account_currency", cur=cur, note=note) if cur else note)
    c1, c2, _ = st.columns(3)
    if c1.button(t("app.broker_settings.deschide_asistentul_de"), key="set_onboarding", type="primary",
                 help=t("app.broker_settings.alegi_sau_schimbi")):
        ws = services.wizard_state(store)
        ws.restart()
        wizard_save(store, ws)
    if params.broker and (paths.brokers_dir / params.broker / "profile.toml").is_file():
        try:
            c2.download_button(t("app.broker_settings.exporta_profilul_pentru"), wizard.export_profile(
                paths.brokers_dir / params.broker), file_name=f"profil_{params.broker}.zip", mime="application/zip",
                key="b_export", help=t("app.broker_settings.tabelele_de_costuri"))
        except (OSError, wizard.WizardError) as exc:
            c2.caption(t("app.broker_settings.exportul_nu_e", exc=exc))
    brokers = services.available_brokers(paths)
    st.caption(t("app.broker_settings.profilele_din_profile", brokers_dir=paths.brokers_dir))
    options = [""] + brokers
    current = params.broker if params.broker in brokers else ""
    with st.form("broker_form"):
        c1, c2, c3 = st.columns(3)
        chosen = c1.selectbox("Broker", options, index=options.index(current), key="b_broker",
                              format_func=lambda b: b or t("app.broker_settings.fara_profil_doar"))
        found = settings_turnover_rule(params, paths)
        if found is None:
            turnover = num_input(c2, t("app.broker_settings.rulaj_deja_facut"), params.monthly_turnover,
                                 min_value=0.0, step=1000.0, allow_none=False, default=0.0, format="%.0f",
                                 key="b_turnover", help=t("app.broker_settings.pentru_plafonul_lunar"))
            where_block(c2, "monthly_turnover", params.broker)
            answer = "amount" if turnover else "no"
        else:  # misiunea 20 (E5): întrebarea cu Nu / Da / Introduc suma (plafonul din profil)
            answer, turnover = turnover_question(c2, found[0], params, key="b_turnover", in_form=True, sync=True,
                                                 currency=found[1].account_currency,
                                                 broker_name=found[1].display_name, help_broker=found[1].name)
        # valoarea salvată poate depăși maximul câmpului (setată prin services): num_input o arată și o respinge (M42)
        max_age = num_input(c3, t("app.broker_settings.avertisment_pentru_date"), params.broker_max_age_days,
                            min_value=1, max_value=3650, step=30, integer=True, allow_none=False,
                            default=services.DEFAULT_MAX_AGE_DAYS, key="b_max_age")
        if st.form_submit_button(t("app.broker_settings.salveaza_brokerul")) and gate(prefix="b_"):
            try:
                if chosen:
                    services.load_broker(chosen, paths.brokers_dir)  # validează înainte de salvare
                services.save_params(store, replace(params, broker=chosen, broker_max_age_days=int(max_age))
                                     .with_turnover(answer, turnover))
                flash("settings", "success",
                      t("app.broker_settings.profilul_de_broker", p1=chosen or t("app.common.none")))
                st.rerun()
            except (ValueError, StoreError) as exc:
                st.error(str(exc))
    profile_wizard_form(paths)
    if params.broker and params.broker not in brokers:
        st.warning(t("app.broker_settings.profilul_salvat_nu", broker=params.broker, brokers_dir=paths.brokers_dir))
    if not params.broker or params.broker not in brokers:
        return
    with st.expander(t("app.broker_settings.costurile_din_profilul", broker=params.broker)):
        c1, c2 = st.columns([2, 1])
        symbol = c1.text_input(t("app.broker_settings.simbol_de_verificat"), value="SAP.DE", key="b_symbol")
        kind = c2.selectbox(t("app.broker_settings.tipul_de_verificat"), list(INSTRUMENT_KINDS),
                            format_func=lambda k: instrument.KIND_LABELS[k],
                            key="b_kind", help=services.KIND_HELP)
        configs, _ = services.load_instrument_configs(paths.instrument_toml)
        try:
            res = services.resolve_costs(services.parse_symbol(symbol), kind, configs.get(kind), params, paths)
        except ValueError as exc:
            st.error(str(exc))
            return
        if res is not None:
            st.markdown("\n".join(f"- {x}" for x in services.provenance_lines(res)))
            st.table(services.cost_source_frame(services.provenance_table(res)[1])
                     .set_index(t("app.broker_settings.cost_specificatie")))
            for w in res.warnings:
                (st.error if w.startswith(broker.CLOSE_ONLY_PREFIX) else st.warning)(w)


def archive_section(store: Store) -> None:
    """Setări → „Arhiva rulărilor” (misiunea 17, A13-49): limita (implicit 200) și ștergerea celor mai vechi rulări,
    doar cu bifa de confirmare."""
    with field_expander(t("app.archive.title"), sid="archive"):
        keep = services.runs_keep(store)
        status = run_archive.archive_status(None, keep)
        st.caption(t("app.archive.status", count=status.count, size=status.size_mb, directory=status.directory,
                     keep=keep))
        new_keep = num_input(st, t("app.archive.keep"), keep, min_value=1, max_value=100_000, step=10, integer=True,
                             allow_none=False, default=run_archive.DEFAULT_KEEP, key="archive_keep",
                             help=t("app.archive.keep_help"))
        if st.button(t("app.archive.save_keep"), key="archive_save") and gate("archive_keep"):
            services.save_runs_keep(store, int(new_keep))
            flash("settings", "success", t("app.archive.saved", keep=int(new_keep)))
            st.rerun()
        if status.over:
            confirm = st.checkbox(t("app.archive.confirm", n=status.over), key=f"archive_confirm_{status.count}")
            if st.button(t("app.archive.delete", n=status.over), key="archive_delete", disabled=not confirm):
                gone = run_archive.prune_runs(None, keep, confirm=True)
                flash("settings", "success", t("app.archive.deleted", n=len(gone)))
                st.rerun()


def page_settings(store: Store, paths: AppPaths, params: AnalysisParams,
                  configs: dict[str, InstrumentConfig]) -> None:
    st.subheader(t("app.page_settings.setari"))
    show_flash("settings")
    language_settings(store, paths, params)
    shortcut_settings()
    broker_settings(store, paths, params)
    st.markdown(t("app.page_settings.costuri_per_tip"))
    st.caption(t("app.page_settings.se_salveaza_in", instrument_toml=paths.instrument_toml)
               + (t("app.page_settings.cu_profilul_ales", broker=params.broker) if params.broker else ""))
    new: dict[str, InstrumentConfig] = {}
    shown: dict[str, tuple[str, ...]] = {}  # misiunea 35 (A3): cheile pe care pagina le arată, pe tipuri
    for kind in INSTRUMENT_KINDS:
        cfg = configs[kind]
        with field_expander(f"{instrument.KIND_LABELS[kind]} [{kind}]", sid=f"costs_{kind}"):
            c1, c2, c3 = st.columns(3)
            values: dict[str, Any] = {}
            values["spread_pct"] = pct_input(c1, t("app.page_settings.spread_bid_ask"), cfg.spread_pct, max_pct=19.0,
                                             allow_none=False, default=0.0, key=f"set_{kind}_spread")
            where_block(c1, "spread", params.broker)
            values["commission_pct"] = pct_input(c2, t("app.page_settings.comision_procentual_frac"),
                                                 cfg.commission_pct, max_pct=9.9, key=f"set_{kind}_cpct")
            where_block(c2, "commission_pct", params.broker)
            values["commission_min_eur"] = num_input(c3, t("app.page_settings.comision_minim_eur"),
                                                     cfg.commission_min_eur, min_value=0.0, format="%.2f",
                                                     key=f"set_{kind}_cmin")
            where_block(c3, "commission_min", params.broker)
            values["commission_fixed_eur"] = num_input(c1, t("app.page_settings.comision_fix_eur"),
                                                       cfg.commission_fixed_eur, min_value=0.0, format="%.2f",
                                                       key=f"set_{kind}_cfix")
            where_block(c1, "commission_fixed", params.broker)
            values["price_scale"] = num_input(c2, t("app.page_settings.scara_pretului_0"), cfg.price_scale,
                                              min_value=0.0001, format="%.4f", key=f"set_{kind}_scale")
            frac_options = ["default", "yes", "no"]
            frac = c3.selectbox(t("app.page_settings.cantitati_fractionare"), frac_options,
                                index=0 if cfg.fractional_shares is None else (1 if cfg.fractional_shares else 2),
                                format_func=lambda o: t(f"app.settings.frac.{o}"), key=f"set_{kind}_frac")
            where_block(c3, "lot_step", params.broker)
            values["fractional_shares"] = None if frac == "default" else frac == "yes"
            if kind == "cfd":
                values["leverage"] = num_input(c1, t("app.common.leverage"), cfg.leverage, min_value=1.0,
                                               max_value=100.0,
                                               format="%.1f", key="set_cfd_lev")
                where_block(c1, "leverage", params.broker)
                values["financing_annual_rate"] = pct_input(c2, t("app.page_settings.finantare_anuala_fractie"),
                                                            cfg.financing_annual_rate, max_pct=99.0, key="set_cfd_fin")
                where_block(c2, "financing", params.broker)
                values["margin_closeout_level"] = pct_input(c3, t("app.page_settings.inchidere_fortata_fracti"),
                                                            cfg.margin_closeout_level, min_pct=1.0, max_pct=100.0,
                                                            step=1.0, decimals=1, key="set_cfd_close")
                where_block(c3, "margin_closeout", params.broker)
            if kind == "etf":
                values["ter_annual"] = pct_input(c1, t("app.page_settings.ter_anual_fractie"), cfg.ter_annual,
                                                 max_pct=4.9, key="set_etf_ter")
                where_block(c1, "ter", params.broker)
            try:  # misiunea 35 (A3): peste configurația citită din fișier — cheile pe care pagina nu le arată rămân
                new[kind] = replace(cfg, **values)
                shown[kind] = tuple(values)
            except ValueError as exc:
                st.error(f"{instrument.KIND_LABELS[kind]}: {exc}")
    if len(new) == len(INSTRUMENT_KINDS):
        with st.expander(t("app.page_settings.previzualizare_instrumen")):
            st.code(services.instrument_toml_text(new), language="toml")
        exists = paths.instrument_toml.exists()
        confirm = st.checkbox(t("app.page_settings.confirm_suprascrierea_fi", instrument_toml=paths.instrument_toml),
                              key="set_confirm") if exists else True
        if st.button(t("app.page_settings.salveaza_costurile"), type="primary", key="set_save_costs",
                     disabled=not confirm) and gate(prefix="set_"):
            try:
                saved = services.save_instrument_configs(paths.instrument_toml, new, overwrite=confirm)
                msg = t("app.page_settings.costurile_au_fost", instrument_toml=paths.instrument_toml)
                if saved.backup is not None:  # misiunea 35 (A3): copia, cheile păstrate, fișierul invalid
                    msg = msg + " " + t("app.page_settings.saved_backup", backup=saved.backup.name)
                if saved.previous_invalid:
                    msg = msg + " " + t("app.page_settings.saved_invalid" if saved.previous_invalid == "sections"
                                        else "app.page_settings.saved_invalid_file")
                kept = services.kept_keys(new, shown)
                if kept:
                    msg = msg + " " + t("app.page_settings.saved_kept",
                                        keys="; ".join(f"[{k}] " + ", ".join(v) for k, v in kept.items()))
                flash("settings", "success", msg)
                st.rerun()
            except (FileExistsError, OSError) as exc:
                st.error(str(exc))

    st.markdown(t("app.page_settings.analiza"))
    with st.form("params_form"):
        c1, c2, c3 = st.columns(3)
        horizons = c1.text_input(t("app.page_settings.orizonturi_m_luni"), value=params.horizons, key="p_horizons",
                                 help=services.horizons_help())  # misiunea 15 (A13-26): limitele
        focus = c2.text_input(t("app.page_settings.orizont_principal"), value=params.focus, key="p_focus")
        capital = num_input(c3, t("app.page_settings.capital_eur_gol", nominal_capital=NOMINAL_CAPITAL), params.capital,
                            min_exclusive=True,
                            min_value=0.0, format="%.2f", key="p_capital",
                            help=t("app.page_settings.soldul_real_al"))
        where_block(c3, "capital", params.broker)
        risk = pct_input(c1, t("app.page_settings.risc_la_stop"), params.risk_fraction, min_pct=0.1,
                         max_pct=100.0, step=0.5, decimals=2, allow_none=False, default=AnalysisParams.risk_fraction,
                         key="p_risk")
        max_pos = pct_input(c2, t("app.page_settings.plafon_pozitie_fractie"), params.max_position, min_pct=1.0,
                            max_pct=100.0, step=5.0, decimals=1, allow_none=False, default=AnalysisParams.max_position,
                            key="p_maxpos")
        view_options = ["", "simple", "detailed"]
        view = c3.selectbox(t("app.settings.view"), view_options,
                            index=view_options.index(params.view if params.view in view_options else ""),
                            format_func=lambda v: t(f"plain.mode_{v}") if v else t("app.settings.view_auto"),
                            key="p_view")
        modes = list(dcur.MODES)
        display_currency = c3.selectbox(t("app.settings.display_currency"), modes,
                                        index=modes.index(params.display_currency if params.display_currency in modes
                                                          else dcur.DEFAULT_MODE),
                                        format_func=lambda v: t(f"app.currency_switch.{v}"),
                                        help=t("app.settings.display_currency_help"), key="p_display_currency")
        replay = c1.toggle(t("app.page_settings.rejucare_istorica_cu"), value=params.replay, key="p_replay")
        journal = c2.toggle(t("app.page_settings.salveaza_analizele_in"), value=params.journal, key="p_journal")
        compare_shares = c3.toggle(t("app.page_settings.compara_cu_actiuni"), value=params.compare_shares,
                                   key="p_compare_shares",
                                   help=t("app.page_settings.aceeasi_pozitie_executat"))
        grid = c1.toggle(t("app.page_settings.grila_de_niveluri"), value=params.levels_grid, key="p_levels_grid",
                         help=t("app.page_settings.pe_aceleasi_traiectorii"))
        reports_dir = st.text_input(t("app.page_settings.directorul_rapoartelor_g"), value=params.reports_dir or "",
                                    key="p_reports")
        # misiunea 17 (A13-46): reglajele de expert separate, închise implicit, cu avertisment (ex. deriva „historical”
        # face cifrele optimiste fără ca un începător să vadă de ce)
        with field_expander(t("app.page_settings.advanced"), sid="advanced"):
            st.warning(t("app.page_settings.advanced_warning"))
            a1, a2, a3 = st.columns(3)
            n_paths = num_input(a1, t("app.page_settings.traiectorii_per_model"), params.n_paths, min_value=100,
                                max_value=100_000, step=500,
                                integer=True, allow_none=False, default=AnalysisParams.n_paths, key="p_paths")
            models = a2.multiselect(t("app.common.models"), list(MODEL_ORDER), default=list(params.models),
                                    placeholder=t("app.common.choose_options"),
                                    format_func=lambda m: simulation.MODEL_LABELS[m], key="p_models")
            drifts = drift_labels()
            drift = a3.selectbox(t("col.drift"), list(drifts), index=list(drifts).index(params.drift_mode),
                                 format_func=lambda d: drifts[d], key="p_drift")
            calibration = num_input(a1, t("app.page_settings.calibrare_ani"), params.calibration_years, min_value=1.0,
                                    max_value=30.0,
                                    step=1.0, allow_none=False, default=AnalysisParams.calibration_years, key="p_cal")
            rf = pct_input(a2, t("app.page_settings.rata_fara_risc"), params.risk_free_rate, max_pct=20.0, step=0.5,
                           decimals=2, allow_none=False, default=AnalysisParams.risk_free_rate, key="p_rf")
            confidence = pct_input(a3, t("app.page_settings.incredere_cvar"), params.confidence, min_pct=80.0,
                                   max_pct=99.0, step=1.0, decimals=1, allow_none=False,
                                   default=AnalysisParams.confidence, key="p_conf")
            seed = num_input(a1, t("app.page_settings.samanta"), params.seed, min_value=0, step=1, integer=True,
                             allow_none=False,
                             default=AnalysisParams.seed, key="p_seed")
            replay_step = num_input(a2, t("app.page_settings.pasul_rejucarii_bare"), params.replay_step, min_value=1,
                                    max_value=60,
                                    integer=True, allow_none=False, default=AnalysisParams.replay_step,
                                    key="p_replay_step")
            levels_mode = a3.selectbox(t("app.page_settings.tinta_stopul_verificate"), list(LEVELS_MODES),
                                       key="p_levels_mode",
                                       index=list(LEVELS_MODES).index(params.levels_mode),
                                       format_func=lambda m: {"intraday": t("app.page_settings.intraday_implicit"),
                                                              "close": t("app.page_settings.doar_pe_inchideri")}[m])
            sens = a1.toggle(t("app.page_settings.sensibilitate_la_deriva"), value=params.sensitivity,
                             key="p_sensitivity")
            moderate = pct_input(a2, t("app.page_settings.deriva_moderata_fractie"), params.moderate_drift,
                                 min_pct=-50.0, max_pct=50.0, step=1.0, decimals=1, allow_none=False,
                                 default=AnalysisParams.moderate_drift, key="p_moderate")
            # misiunea 22 (E2): pragul „curs proaspăt” (gravitatea avertismentului de conversie), în configurare
            fx_fresh = num_input(a3, t("app.settings.fx_fresh_days"), params.fx_fresh_days, min_value=1, max_value=30,
                                 step=1, integer=True, allow_none=False, default=AnalysisParams.fx_fresh_days,
                                 key="p_fx_fresh", help=t("app.settings.fx_fresh_days_help"))
            # misiunea 29 (E2): pragurile de marjă generice (CFD), folosite doar fără valori confirmate din cont
            margin_warn = pct_input(a1, t("app.wizard_quick.warn"), params.margin_warning_generic, min_pct=1.0,
                                    max_pct=1000.0, step=1.0, decimals=0, allow_none=False,
                                    default=AnalysisParams.margin_warning_generic, key="p_margin_warn",
                                    help=t("app.wizard_quick.advanced_help"))
            where_block(a1, "margin_warning", params.broker)
            margin_close = pct_input(a2, t("app.wizard_quick.close"), params.margin_closeout_generic, min_pct=1.0,
                                     max_pct=100.0, step=1.0, decimals=0, allow_none=False,
                                     default=AnalysisParams.margin_closeout_generic, key="p_margin_close",
                                     help=t("app.wizard_quick.advanced_help"))
            where_block(a2, "margin_closeout", params.broker)
        submitted = st.form_submit_button(t("app.page_settings.salveaza_parametrii"), type="primary")
    if submitted and not gate(prefix="p_"):  # misiunea 42 (E3): niciun câmp al formularului respins (și capitalul)
        submitted = False
    if submitted and capital is not None and float(capital) <= 0:
        for msg in services.capital_problems(float(capital)):
            st.error(msg)
        submitted = False
    if submitted:
        try:
            new = AnalysisParams(
                horizons=horizons, focus=focus.strip().lower(), n_paths=int(n_paths), models=tuple(models),
                calibration_years=float(calibration), drift_mode=drift, risk_free_rate=float(rf),
                confidence=float(confidence), seed=int(seed), capital=None if not capital else float(capital),
                risk_fraction=float(risk), max_position=float(max_pos), replay=bool(replay),
                replay_step=int(replay_step), journal=bool(journal), reports_dir=reports_dir.strip() or None,
                sensitivity=bool(sens), moderate_drift=float(moderate), levels_mode=str(levels_mode),
                broker=params.broker, monthly_turnover=params.monthly_turnover, turnover_mode=params.turnover_mode,
                broker_max_age_days=params.broker_max_age_days, compare_shares=bool(compare_shares),
                levels_grid=bool(grid), prompt_lang=params.prompt_lang, view=str(view or ""),
                fx_fresh_days=int(fx_fresh), display_currency=str(display_currency),
                margin_warning_generic=float(margin_warn), margin_closeout_generic=float(margin_close),
            )
            services.save_params(store, new)
            if new.view != params.view:  # misiunea 26: Afișarea schimbată în Setări înlocuiește alegerea din sesiune;
                st.session_state.pop("view_choice", None)  # „automat” readuce regula primelor analize
                st.session_state["view_default"] = services.default_view(store, new)
            if new.display_currency != params.display_currency:  # misiunea 27: la fel pentru moneda sumelor
                st.session_state.pop("currency_choice", None)
                st.session_state["currency_default"] = new.display_currency
            flash("settings", "success", t("app.page_settings.parametrii_au_fost"))
            if (big := services.capital_warning(new.capital)) is not None:  # misiunea 41 (F6): salvat, dar semnalat
                flash("settings", "warning", big)
            st.rerun()
        except (ValueError, StoreError) as exc:
            st.error(str(exc))
    archive_section(store)
    st.caption(t("app.page_settings.date_rapoarte_jurnal", data_dir=paths.data_dir, reports_dir=paths.reports_dir,
                 journal_db=paths.journal_db))
    st.caption(t("app.page_settings.pachetul_de_feedback"))


def page_feedback(paths: AppPaths) -> None:
    """Feedback: lista de verificare a testerului, pachetul de feedback, șablonul A–H, canalul de trimitere."""
    import about

    st.subheader("Feedback")
    st.markdown(t("app.page_feedback.lista_de_verificare"))
    for k, item in enumerate(about.TESTER_CHECKLIST):
        st.checkbox(item, key=f"fb_check_{k}")
    if i18n.edition() != "public":  # misiunea 36 (E2): în repo-ul public pachetul nu are canal (un issue, fără el)
        feedback_section(paths)
    st.markdown(t("app.page_feedback.notele_tale_sablonul"))
    template = about.feedback_template_markdown(t("app.page_feedback.feedback_quant_risk"))
    st.code(template, language="markdown")
    st.download_button(t("app.page_feedback.descarca_sablonul_sablon"), template, file_name="SABLON_FEEDBACK.md",
                       mime="text/markdown", key="fb_template")
    st.info(t("app.page_feedback.trimite_notele_si", feedback_channel=about.FEEDBACK_CHANNEL))


def page_about() -> None:
    """Despre și limite: ce calculează, ce nu, sursa datelor, neafilierea, licența, telemetria, limitele."""
    import about

    st.subheader(t("app.page_about.despre_si_limite"))
    st.markdown(f"**{about.VERSION_TEXT}** · {services.DISCLAIMER}")
    st.markdown(t("app.page_about.ce_calculeaza") + "\n".join(f"- {x}" for x in about.WHAT_IT_COMPUTES))
    st.markdown(t("app.page_about.ce_nu_face") + "\n".join(f"- {x}" for x in about.WHAT_IT_DOES_NOT))
    st.markdown(t("app.page_about.sursa_datelor") + about.DATA_SOURCE)
    st.markdown(t("app.page_about.not_affiliated_title") + "\n" + about.NOT_AFFILIATED)
    st.markdown(t("app.page_about.licenta_acelasi_text"))
    st.code(about.LICENSE_TEXT, language=None)
    st.markdown(t("app.page_about.confidentialitate") + about.NO_TELEMETRY)
    st.markdown(t("app.page_about.limite_cunoscute") + "\n".join(f"- {x}" for x in about.KNOWN_LIMITS))
    st.markdown(t("target_first_note.about_title") + "\n\n".join(about.TARGET_FIRST_LINES))  # misiunea 14
    st.markdown(t("tail_note.about_title") + "\n".join(f"- {x}" for x in about.CALIBRATION_LINES))
    st.caption(t("app.page_about.istoricul_versiunilor_ch"))


# --------------------------------------------------------------------------- #
# Misiunea 7.4: asistentul de broker (prima pornire și Setări → Broker)
# --------------------------------------------------------------------------- #
def wizard_save(store: Store, ws: Any, rerun: bool = True) -> None:
    services.save_wizard_state(store, ws)
    if rerun:
        st.rerun()


def wizard_bar(ws: Any) -> None:
    import wizard

    marks = {"done": "✓ ", "current": "▶ ", "next": ""}
    parts = []
    for label, status in wizard.step_bar(ws):
        text = f"{marks[status]}{label}"
        parts.append(f"**{text}**" if status == "current" else (f":green[{text}]" if status == "done" else
                                                               f":gray[{text}]"))
    st.markdown(" → ".join(parts))
    i, n = ws.position()
    st.progress(i / n)


def wizard_nav(store: Store, ws: Any, back: bool = True, key: str = "") -> None:
    """„Înapoi” și „Închide asistentul” (asistentul se redeschide din Setări → Broker)."""
    c1, c2 = st.columns([1, 3])
    if back and c1.button(t("app.wizard_nav.inapoi"), key=f"wz_back_{key}"):
        ws.back()
        wizard_save(store, ws)
    if c2.button(t("app.wizard_nav.inchide_asistentul_il"), key=f"wz_close_{key}"):
        ws.completed = True
        wizard_save(store, ws)


def wizard_previous_data(store: Store, paths: AppPaths) -> None:
    """„Folosește datele din versiunea anterioară”: doar când pornești din START_AICI.bat și folderul de date e gol."""
    import datahome

    found = services.previous_data()
    if not found or services.home_has_user_data(paths, store):
        return
    with st.container(border=True):
        st.markdown(t("app.wizard_previous_data.foloseste_datele_din"))
        labels = {i: f"{p.label()}: {', '.join(p.contents)}" for i, p in enumerate(found)}
        pick = st.radio(t("app.wizard_previous_data.am_gasit_date"), list(labels), format_func=labels.get,
                        key="wz_prev_pick")
        ok = st.checkbox(t("app.wizard_previous_data.da_copiaza_aceste"), key="wz_prev_ok")
        if st.button(t("app.wizard_previous_data.copiaza_datele"), key="wz_prev_copy", disabled=not ok):
            home = datahome.home() or paths.data_dir
            try:
                copied = datahome.copy_previous(found[pick], home, confirmed=ok)
                flash("main", "success", t("app.wizard_previous_data.am_copiat_datele", copied=', '.join(copied)))
                st.rerun()
            except (OSError, ValueError, datahome.DataHomeError) as exc:
                st.error(t("app.wizard_previous_data.datele_nu_au", exc=exc))


def wizard_broker(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    import wizard

    if st.button(t("app.wizard_broker.back_to_quick"), key="wz_back_quick"):
        ws.quick, ws.step = True, "quick"  # misiunea 29 (E2): înapoi la „Început rapid”
        wizard_save(store, ws)
    for col, (title, text) in zip(st.columns(len(services.ONBOARDING_STEPS)), services.ONBOARDING_STEPS):
        col.markdown(f"**{title}**")
        col.caption(text)
    wizard_previous_data(store, paths)
    st.markdown(t("app.wizard_broker.1_ce_broker"))
    cards = (
        ("xtb", "XTB", t("app.wizard_broker.documentele_brokerului_s")),
        ("other", t("app.wizard_broker.alt_broker"), t("app.wizard_broker.completezi_costurile_int")),
        ("demo", t("app.wizard_broker.doar_demo"), t("app.wizard_broker.fara_broker_un")),
    )
    for col, (choice, title, text) in zip(st.columns(3), cards):
        with col.container(border=True):
            st.markdown(f"### {title}")
            st.caption(text)
            if choice == "xtb" and (info := wizard.preset_info()) is not None:  # misiunea 20: datele incluse
                st.caption(t("app.wizard_broker.preset_card", date=info.effective_from))
            if st.button(t("app.wizard_broker.pick", title=title), key=f"wz_pick_{choice}", type="primary"):
                ws.choice = choice
                ws.received = False
                if choice == "demo":
                    ws.step = "done"
                    services.save_params(store, replace(params, broker=""))
                else:
                    ws.profile = wizard.XTB_PROFILE if choice == "xtb" else None
                    ws.step = "currency"
                wizard_save(store, ws)
    existing = [b for b in services.available_brokers(paths) if b != services.EXAMPLE_PROFILE]
    if existing:
        with st.expander(t("app.wizard_broker.foloseste_un_profil")):
            name = st.selectbox(t("app.common.profile"), existing, key="wz_existing")
            if st.button(t("app.wizard_broker.foloseste_profilul"), key="wz_use_existing"):
                ws.choice, ws.profile, ws.step = ("xtb" if name == wizard.XTB_PROFILE else "other"), name, "check"
                st.session_state.pop("wz_summary", None)
                services.save_params(store, replace(params, broker=name))
                wizard_save(store, ws)
    with st.expander(t("app.wizard_broker.am_primit_un")):
        st.caption(t("app.wizard_broker.o_arhiva_zip"))
        up = st.file_uploader(t("app.wizard_broker.arhiva_profilului_zip"), type=["zip"], key="wz_received")
        replace_ok = st.checkbox(t("app.wizard_broker.inlocuieste_un_profil"), key="wz_received_replace")
        if up is not None and st.button(t("app.wizard_broker.importa_profilul_primit"), key="wz_received_go"):
            try:
                name = wizard.import_profile_archive(up.getvalue(), paths.brokers_dir, replace_existing=replace_ok)
                profile = services.load_broker(name, paths.brokers_dir)
                ws.choice = "xtb" if name == wizard.XTB_PROFILE else "other"
                ws.profile, ws.received, ws.currency, ws.step = name, True, profile.account_currency, "confirm"
                services.save_params(store, replace(params, broker=name))
                wizard_save(store, ws)
            except wizard.WizardError as exc:
                st.error(str(exc))
    if ws.choice is not None or existing:
        wizard_nav(store, ws, back=False, key="broker")


def wizard_currency(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    import wizard

    st.markdown(t("app.wizard_currency.moneda_contului_tau"))
    st.info(wizard.account_note(wizard.broker_display_name(ws.choice)))  # misiunea 22 (E1): contul, nu acțiunile
    code, blocked = currency_pick(ws, "wz_cur")  # misiunea 29 (E3): „doar EUR” la alegere, nu după „Continuă”
    if blocked:
        if st.button(t("app.wizard_currency.continua_cu_demo"), key="wz_cur_demo", type="primary"):
            ws.currency, ws.choice, ws.step = code, "demo", "done"
            services.save_params(store, replace(params, broker=""))
            wizard_save(store, ws)
    elif st.button(t("app.wizard_currency.continua"), key="wz_cur_next", type="primary", disabled=code is None):
        ws.currency = code
        ws.next()
        wizard_save(store, ws)
    wizard_nav(store, ws, key="currency")


def wizard_source(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    """XTB, misiunea 20: datele incluse (presetul livrat, implicit) sau PDF-urile tale (actualizare)."""
    import wizard

    info = wizard.preset_info(ws.profile or wizard.XTB_PROFILE)
    st.markdown(t("app.wizard_source.title"))
    labels = {"preset": t("app.wizard_source.preset", date=info.effective_from if info else None),
              "import": t("app.wizard_source.import")}
    options = list(labels)
    pick = st.radio(t("app.wizard_source.question"), options, index=options.index(ws.data_source or "preset"),
                    format_func=labels.get, key=f"wz_source_{i18n.current()}")
    if pick == "preset":
        try:
            n = len(services.load_broker(ws.profile or wizard.XTB_PROFILE, paths.brokers_dir).instruments)
        except services.BrokerError:
            n = 0
        st.caption(t("app.wizard_source.preset_help", n=n, entity=info.entity if info else "XTB"))
        age = wizard.preset_age(info)
        if age is not None:
            (st.warning if age[0] == "warn" else st.caption)(age[1])
    else:
        st.caption(t("app.wizard_source.import_help"))
    if st.button(t("app.wizard_source.continua"), key="wz_source_next", type="primary"):
        ws.data_source = pick
        st.session_state.pop("wz_summary", None)
        services.save_params(store, replace(params, broker=ws.profile or wizard.XTB_PROFILE))
        ws.next()
        wizard_save(store, ws)
    wizard_nav(store, ws, key="source")


def wizard_documents(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    import wizard

    st.markdown(t("app.wizard_documents.documentele_xtb"))
    st.info(wizard.WHERE_TO_FIND)
    profile_dir = paths.brokers_dir / (ws.profile or wizard.XTB_PROFILE)
    files = st.file_uploader(t("app.wizard_documents.trage_aici_pdf"), type=["pdf"],
                             accept_multiple_files=True, key="wz_docs")
    where_block(st, "documents", ws.profile or wizard.XTB_PROFILE)
    if files and st.button(t("app.wizard_documents.recunoaste_documentele"), key="wz_docs_go", type="primary"):
        with st.spinner(t("app.wizard_documents.citesc_prima_pagina")):
            st.session_state["wz_upload_results"] = wizard.store_uploads([(f.name, f.getvalue()) for f in files],
                                                                         profile_dir)
    for r in st.session_state.get("wz_upload_results", []):
        (st.success if r.key else st.warning)(f"{r.name}: {r.message}")
    found = wizard.documents_found(profile_dir)
    st.markdown(t("app.wizard_documents.ce_ai_incarcat"))
    for d in wizard.XTB_DOCS:
        f = found.get(d.key)
        if f is not None:
            date = t("app.wizard_documents.in_vigoare_din", valid_from=f.valid_from) if f.valid_from else ""
            st.markdown(f":green[✓] **{d.title}**{date} — {d.gives}.")
        else:
            st.markdown(t("app.wizard_documents.red_lipseste", title=d.title, if_missing=d.if_missing))
    missing = wizard.missing_documents(found)
    if found and missing:
        st.warning(t("app.wizard_documents.poti_continua_si"))
    if st.button(t("app.wizard_documents.continua_la_verificare"), key="wz_docs_next", type="primary",
                 disabled=not found):
        st.session_state.pop("wz_summary", None)
        ws.next()
        wizard_save(store, ws)
    wizard_nav(store, ws, key="documents")


def wizard_costs(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    """Alt broker: costurile din documentele brokerului tău (câmp gol = necunoscut, marcat în raport)."""
    import profile_wizard as pw
    import where_help

    st.markdown(t("app.wizard_costs.costurile_brokerului_tau"))
    if ws.profile and (paths.brokers_dir / ws.profile).is_dir():
        # misiunea 19: profilul e deja creat (ai revenit de la „Verifică”) — înainte formularul spunea doar „există
        # deja”, iar pagina nu avea „Continuă” (fundătura din M18); tabelul instrumentelor se încarcă la „Verifică”
        st.success(t("app.wizard_costs.profile_created", name=ws.profile))
        if st.button(t("app.wizard_costs.continue"), key="wz_costs_next", type="primary"):
            st.session_state.pop("wz_summary", None)
            ws.next()
            wizard_save(store, ws)
        wizard_nav(store, ws, key="costs")
        return
    st.caption(t("app.wizard_costs.completeaza_ce_gasesti"))
    with st.form("wz_costs_form"):
        display = st.text_input(t("app.wizard_costs.numele_brokerului_cum"), key="wz_c_name")
        c1, c2, c3 = st.columns(3)
        pct_fields = (("commission_shares_pct", t("app.wizard_costs.comision_la_actiuni"), c1),
                      ("commission_cfd_pct", t("app.wizard_costs.comision_la_cfd"), c2),
                      ("spread_floor_cfd_pct", t("app.wizard_costs.spread_minim_la"), c3),
                      ("fx_fee_shares_pct", t("app.wizard_costs.taxa_de_conversie"), c1),
                      ("fx_fee_cfd_pct", t("app.wizard_costs.taxa_de_conversie_2"), c2))
        values: dict[str, Any] = {}
        for field_name, label, col in pct_fields:
            v = num_input(col, label, None, min_value=0.0, max_value=5.0, step=0.01, format="%.3f", percent=True,
                          key=f"wz_c_{field_name}")
            where_block(col, where_help.PROFILE_FIELDS[field_name])
            values[field_name] = None if v is None else float(v) / 100
        values["commission_shares_min"] = num_input(c3, t("app.wizard_costs.comision_minim_la"), None,
                                                    min_value=0.0, max_value=100.0, format="%.2f",
                                                    key="wz_c_commission_shares_min")
        where_block(c3, "commission_min")
        submitted = st.form_submit_button(t("app.wizard_costs.creeaza_profilul"), type="primary")
    if submitted and not gate(prefix="wz_c_"):  # misiunea 42 (E3)
        submitted = False
    if submitted:
        slug = re.sub(r"[^a-z0-9_-]+", "_", display.strip().lower()).strip("_-")[:40] or ""
        answers = pw.ProfileAnswers(name=slug, display_name=display.strip(), account_currency=ws.currency or "EUR",
                                    source="app:wizard_costs", **values)  # misiunea 43: cod, textul la afișare
        try:
            if (paths.brokers_dir / slug).exists() and slug:
                raise ValueError(t("app.wizard_costs.exista_deja_un", slug=slug))
            services.create_broker_profile(paths, answers)
            st.session_state.pop("wz_summary", None)
            ws.profile = slug
            services.save_params(store, replace(params, broker=slug))
            ws.next()
            wizard_save(store, ws)
        except (ValueError, services.BrokerError) as exc:
            st.error(t("app.wizard_costs.profilul_nu_a", exc=exc))
    wizard_nav(store, ws, key="costs")


def wizard_instruments_csv(paths: AppPaths, ws: Any) -> None:
    """Alt broker, pasul „Verifică”: tabelul instrumentelor (opțional), încărcat lângă rezumatul care arată câte
    instrumente are profilul (misiunea 19: înainte stătea la „Costuri”, vizibil doar după „Înapoi”, fără „Continuă”).
    După încărcare rezumatul se reface (``wz_summary`` scos, rularea repornită)."""
    import wizard

    st.markdown(t("app.wizard_costs.optional_tabelul_instrum"))
    st.caption(t("app.wizard_check.csv_hint"))
    up = st.file_uploader("instruments.csv", type=["csv"], key="wz_csv")
    if up is not None and st.button(t("app.wizard_costs.incarca_tabelul"), key="wz_csv_go"):
        try:
            n = wizard.store_instruments_csv(up.getvalue(), paths.brokers_dir / ws.profile, paths.brokers_dir,
                                             ws.profile)
            st.session_state.pop("wz_summary", None)
            flash("main", "success", t("app.wizard_costs.tabel_incarcat_instrumen", n=n))
            st.rerun()
        except wizard.WizardError as exc:
            st.error(str(exc))


def show_summary(summary: Any) -> None:
    st.markdown(t("app.show_summary.profilul", display_name=summary.display_name))
    if summary.documents:
        st.table(pd.DataFrame(summary.documents, columns=[t("app.show_summary.document"),
                                                          t("app.show_summary.in_vigoare_din"),
                                                          t("app.show_summary.preluat_la")]))
    st.markdown("\n".join(f"- {x}" for x in summary.lines()))
    for d in summary.missing_docs:
        st.warning(t("app.show_summary.lipseste", title=d.title, if_missing=d.if_missing))
    if summary.swap_missing:
        st.warning(t("app.show_summary.swap_missing", n=summary.swap_missing))
    details = [*summary.missing_fields, *summary.problems]
    if details:
        with st.expander(t("app.show_summary.detalii_ale_importului", details=len(details))):
            st.markdown("\n".join(f"- {x}" for x in details))


def wizard_check(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    import wizard

    st.markdown(t("app.wizard_check.verificarea_profilului"))
    summary = st.session_state.get("wz_summary")
    if summary is not None and summary.name != ws.profile:  # rezumatul altui profil (brokerul s-a schimbat)
        summary = None
    profile_dir = paths.brokers_dir / (ws.profile or wizard.XTB_PROFILE)
    # XTB cu documente încărcate în asistent: importul; un profil existent fără ele (ex. copiat din 0.9.1): așa cum e
    if ws.choice == "xtb" and not ws.received and ws.data_source != "preset" and wizard.documents_found(profile_dir):
        label = t("app.wizard_check.importa_si_verifica") if summary is None else t("app.wizard_check.importa_din_nou")
        if st.button(label, key="wz_check_go", type="primary"):
            try:
                with st.spinner(t("app.wizard_check.citesc_documentele_xtb")):
                    summary = wizard.import_xtb(paths.brokers_dir, ws.currency or "EUR", ws.profile or "xtb")
                st.session_state["wz_summary"] = summary
                services.save_params(store, replace(params, broker=ws.profile or "xtb"))
            except wizard.WizardError as exc:
                st.error(str(exc))
                summary = None
    elif summary is None:
        try:
            summary = wizard.check_other(paths.brokers_dir, ws.profile or "")
            st.session_state["wz_summary"] = summary
        except wizard.WizardError as exc:
            st.error(str(exc))
    if summary is not None:
        show_summary(summary)
        if ws.choice == "xtb":  # misiunea 20: de unde vin datele (presetul livrat) și ce lipsește (marjele)
            try:
                lines = wizard.preset_lines(services.load_broker(ws.profile or wizard.XTB_PROFILE, paths.brokers_dir))
            except services.BrokerError:
                lines = []
            if lines:
                st.info("\n".join(f"- {x}" for x in lines))
        if ws.choice == "other" and ws.profile and (paths.brokers_dir / ws.profile).is_dir():
            wizard_instruments_csv(paths, ws)  # misiunea 19: tabelul instrumentelor, aici, lângă rezumat
        if getattr(summary, "kept", None):  # misiunea 12.4: reimportul nu atinge platform.toml
            st.caption(t("app.wizard_check.kept_sections", sections=", ".join(summary.kept)))
        try:
            overlaps = wizard.document_overlaps(profile_dir) if getattr(summary, "overlaps", None) else []
        except wizard.WizardError as exc:
            st.error(str(exc))
            overlaps = []
        if overlaps:
            st.warning(t("app.wizard_check.overlaps"))
            chosen = [o.key for o in overlaps
                      if st.checkbox(t("app.wizard_check.use_document", label=o.label, document=o.text(o.document),
                                       existing=o.text(o.existing)), key=f"wz_overlap_{o.key}")]
            if st.button(t("app.wizard_check.apply_overlaps"), key="wz_overlap_go", disabled=not chosen):
                try:
                    wizard.use_document_values(profile_dir, chosen)
                    st.rerun()
                except wizard.WizardError as exc:
                    st.error(str(exc))
            st.info(t("app.wizard_check.overlaps_pending", n=len(overlaps)))
        if st.button(t("app.wizard_check.continua_confirma_din"), key="wz_check_next", type="primary",
                     disabled=bool(overlaps)):
            ws.next()
            wizard_save(store, ws)
    wizard_nav(store, ws, key="check")


def wizard_confirm(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    import wizard

    st.markdown(t("app.wizard_confirm.confirma_din_contul"))
    if ws.received:
        st.warning(t("app.wizard_confirm.profilul_a_fost"))
    st.caption(t("app.wizard_confirm.aceste_valori_nu"))
    try:
        profile = services.load_broker(ws.profile or "", paths.brokers_dir)
    except services.BrokerError as exc:
        st.error(t("app.wizard_confirm.profilul_nu_se", exc=exc))
        wizard_nav(store, ws, key="confirm")
        return
    profile_dir = paths.brokers_dir / profile.name
    accepted = []
    table_margins = wizard.preset_has_margins(profile)
    leverage = None
    if table_margins:  # misiunea 21: levierul vine din tabelul de marje, pe instrument — nu se mai cere
        assert profile.preset is not None
        st.caption(t("app.wizard_confirm.margins_from_table", date=profile.preset.margins_effective_from,
                     n=profile.preset.margins_covered))
        try:
            old = wizard.existing_leverage(profile_dir)
        except wizard.WizardError as exc:
            st.error(str(exc))
            old = None
        if old is not None:
            st.info(t("app.wizard_confirm.leverage_kept", old=old))
            if st.checkbox(t("app.wizard_confirm.use_table_margins", old=old), key="wz_use_table_margins"):
                accepted.append("leverage_cfd")
            else:
                leverage = old
        how = None
    else:
        how = st.radio(t("app.wizard_confirm.levierul_la_cfd"), ["known", "order"], horizontal=True,
                       format_func=lambda o: t(f"app.wizard.leverage_how.{o}"), key="wz_lev_how")
    if how == "known":
        leverage = num_input(st, t("app.wizard_confirm.levier_ex_5"), None, min_value=1.0, max_value=100.0,
                             step=1.0, format="%.1f", key="wz_lev")
        where_block(st, "leverage", profile.name)
    elif how == "order":
        st.caption(t("app.wizard_confirm.in_platforma_deschide"))
        c1, c2 = st.columns(2)
        margin = num_input(c1, t("app.wizard_confirm.marja_ceruta"), None, min_value=0.0, format="%.2f",
                           key="wz_lev_margin")
        where_block(c1, "order_margin", profile.name)
        value = num_input(c2, t("app.wizard_confirm.valoarea_contractului"), None, min_value=0.0, format="%.2f",
                          key="wz_lev_value")
        where_block(c2, "order_value", profile.name)
        if margin and value:
            try:
                leverage = round(wizard.leverage_from_order(float(margin), float(value)), 2)
                st.success(t("app.wizard_confirm.levier_calculat_marja", leverage=leverage, p1=100 / leverage))
            except wizard.WizardError as exc:
                st.error(str(exc))
    levels = profile.margin_levels  # misiunea 30 (B6, I5): precompletat cu pragurile XTB văzute în xStation
    if levels is not None:
        st.caption(t("app.wizard_confirm.levels_prefill", date=levels.date,
                     open=(levels.open_restriction_level or 0) * 100, call=(levels.margin_call_level or 0) * 100,
                     stop=(levels.stop_out_level or 0) * 100))
    c1, c2 = st.columns(2)
    warning = num_input(c1, t("app.wizard_confirm.pragul_de_avertizare"),
                        None if levels is None or levels.margin_call_level is None
                        else round(levels.margin_call_level * 100), min_value=1.0, max_value=1000.0,
                        format="%.0f", percent=True, key="wz_warn")
    where_block(c1, "margin_warning", profile.name)
    closeout = num_input(c2, t("app.wizard_confirm.pragul_de_inchidere"),
                         None if levels is None or levels.stop_out_level is None
                         else round(levels.stop_out_level * 100), min_value=1.0,
                         max_value=100.0, format="%.0f", percent=True, key="wz_close")
    where_block(c2, "margin_closeout", profile.name)
    st.markdown(t("app.wizard_confirm.actiuni_reale_comisionul", profile=wizard.commission_text(profile)))
    rule = services.turnover_rule(profile, "shares")
    if rule is None:
        turnover = num_input(st, t("app.wizard_confirm.rulajul_tau_cu", account_currency=profile.account_currency),
                             None, min_value=0.0, step=100.0, format="%.0f", key="wz_turnover")
        where_block(st, "monthly_turnover", profile.name)
        answer = "amount" if turnover else "no"
    else:  # misiunea 20 (E5): Nu (implicit) / Da / Introduc suma
        answer, turnover = turnover_question(st, rule, params, key="wz_turnover", currency=profile.account_currency,
                                             broker_name=profile.display_name, help_broker=profile.name)
        turnover = {"no": 0.0, "yes": float(rule.monthly_free_turnover)}.get(answer, turnover)
    entered = wizard.AccountValues(leverage, warning, closeout, turnover, False, leverage_required=not table_margins)
    try:  # misiunea 12.4: valorile din documente lângă cele confirmate deja; o schimbare cere bifa ei
        rows = wizard.confirmation_rows(profile_dir, entered)
        kept = wizard.kept_sections(profile_dir)
    except wizard.WizardError as exc:
        st.error(str(exc))
        rows, kept = [], []
    if any(r.existing is not None for r in rows):
        st.caption(t("app.wizard_confirm.table_intro"))
        def documents_cell(r: Any) -> str:
            if table_margins and r.key == "leverage_cfd":  # misiunea 21: pe instrument, din tabelul de marje
                return t("app.wizard_confirm.per_instrument")
            return r.text(r.document) if r.document is not None else t("app.wizard_confirm.not_in_documents")

        st.table(pd.DataFrame([{t("app.wizard_confirm.col_field"): r.label,
                                t("app.wizard_confirm.col_documents"): documents_cell(r),
                                t("app.wizard_confirm.col_existing"): r.text(r.existing),
                                t("app.wizard_confirm.col_new"): r.text(r.new)} for r in rows]))
        for r in rows:
            if r.changed and r.new is not None:
                if st.checkbox(t("app.wizard_confirm.accept_change", label=r.label, old=r.text(r.existing),
                                 new=r.text(r.new)), key=f"wz_accept_{r.key}"):
                    accepted.append(r.key)
    if kept:
        st.caption(t("app.wizard_confirm.kept_sections", sections=", ".join(kept)))
    elif (profile_dir / wizard.PLATFORM_FILE).is_file():
        st.caption(t("app.wizard_confirm.backup_only"))
    checked = st.checkbox(t("app.wizard_confirm.am_verificat_aceste"), key="wz_checked")
    if st.button(t("app.wizard_confirm.confirma"), key="wz_confirm_go", type="primary") and gate(prefix="wz_"):
        values = wizard.AccountValues(leverage, warning, closeout, turnover, checked,
                                      leverage_required=not table_margins)
        try:
            wizard.write_confirmation(profile_dir, values, accepted=accepted)
            services.load_broker(profile.name, paths.brokers_dir)  # profilul + confirmarea trec verificarea
            services.save_params(store, replace(params, broker=profile.name).with_turnover(
                answer, float(turnover or 0) if answer == "amount" else None))
            ws.confirmed = date.today().isoformat()
            ws.next()
            wizard_save(store, ws)
        except (wizard.WizardError, services.BrokerError) as exc:
            st.error(str(exc))
    wizard_nav(store, ws, key="confirm")


def wizard_shortcut(store: Store, ws: Any) -> None:
    """La prima pornire reușită: scurtăturile „quant_risk” (Desktop + meniul Start), DOAR la clic (implicit nimic)."""
    if services.shortcut_target() is None or ws.shortcut_answered:
        return
    with st.container(border=True):
        st.markdown(t("app.wizard_shortcut.vrei_o_scurtatura"))
        c1, c2 = st.columns(2)
        if c1.button(t("app.wizard_shortcut.da_creeaza_scurtatura"), key="wz_lnk_yes"):
            try:
                for level, text in services.create_shortcuts():
                    flash("main", level, text)
            except OSError as exc:
                flash("main", "warning", str(exc))
            ws.shortcut_answered = True
            wizard_save(store, ws)
        if c2.button(t("app.wizard_shortcut.nu_multumesc"), key="wz_lnk_no"):
            ws.shortcut_answered = True
            wizard_save(store, ws)


def wizard_done(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any, manager: DataManager,
                configs: dict[str, InstrumentConfig]) -> None:
    import demo

    st.markdown(t("app.wizard_done.gata"))
    profile_name = ws.profile if ws.choice != "demo" else None
    if profile_name:
        try:
            st.success(t("app.wizard_done.profilul_e_pregatit")
                       + profile_status(services.load_broker(profile_name, paths.brokers_dir)))
        except services.BrokerError as exc:
            st.error(t("app.wizard_done.profilul_nu_se", exc=exc))
            profile_name = None
    first = state("analyses", {}).get(st.session_state.get("wz_first_item"))
    if profile_name and first is not None:  # misiunea 29 (E2): prima analiză, arătată aici (fără clic pe un tab)
        other = services.other_language(first)  # misiunea 41 (F1): în altă limbă — banda, nu rezultatul
        if other:
            if lang_band(first, "lang_rerun_wz_first"):
                run_one_now(store, first.item, manager, paths, services.with_speed(params, services.DEFAULT_SPEED),
                            configs)
                if state("analyses", {}).get(first.item.id) is not first:  # doar un rezultat nou; eroarea rămâne
                    st.rerun()
        else:
            st.success(t("app.wizard_done.prima_ta_analiza_aici", symbol=first.item.symbol,
                         precise_hint=services.PRECISE_HINT))
        c1, c2 = st.columns(2)
        if c1.button(t("app.wizard_done.deschide_aplicatia"), key="wz_open_app", type="primary"):
            ws.completed = True
            select_next("analysis_item", first.item.id)
            flash("main", "success", t("app.wizard_done.prima_ta_analiza", symbol=first.item.symbol,
                                       precise_hint=services.PRECISE_HINT))
            wizard_save(store, ws)
        if c2.button(t("app.wizard_done.alta_analiza"), key="wz_another"):
            st.session_state.pop("wz_first_item", None)
            st.rerun()
        wizard_shortcut(store, ws)  # misiunea 29: după prima analiză, nu înaintea ei
        if not other:
            render_analysis(first)
        return
    if not profile_name:
        wizard_shortcut(store, ws)
    key = f"wz_demo_{profile_name or 'exemplu'}"
    # misiunea 29 (C10): demo-ul pornește singur doar la „Doar demo” (îl promite); cu un profil, la cerere — înainte
    # „Confirmă” aștepta 25–50 s demo-ul, fără să spună de ce
    old = st.session_state.get(key)
    if old is not None and lang_band(old, "lang_rerun_wz_demo"):  # misiunea 41 (F1): demo-ul din nou, în limba paginii
        st.session_state.pop(key, None)
        st.session_state["wz_demo_again"] = True
    again = st.session_state.pop("wz_demo_again", False)  # consumat mereu (altfel pornea singur demo-ul unui profil)
    if key not in st.session_state and (not profile_name or again
                                        or st.button(t("app.wizard_done.demo_button"), key="wz_demo_go")):
        bar = st.progress(0.0, text=t("app.wizard_done.demo_pornesc"))
        try:
            st.session_state[key] = services.run_demo_analysis(
                paths, progress=lambda f, msg: bar.progress(min(max(f, 0.0), 1.0), text=f"Demo: {msg}"),
                broker_name=profile_name)
            if again:  # misiunea 41 (F1): rerulat din bandă — banda veche nu rămâne deasupra demo-ului nou
                bar.empty()
                st.rerun()
        except Exception as exc:  # noqa: BLE001 - demo-ul nu trebuie să oprească asistentul
            st.session_state[key] = None
            st.error(t("app.wizard_done.demo_ul_nu", text=friendly(exc).text()))
        bar.empty()
    a = st.session_state.get(key)
    if a is not None and not services.other_language(a):
        with st.expander(t("app.wizard_done.demo_pe_date")
                         + (t("app.wizard_done.cu_costurile_profilului") if profile_name else ""),
                         expanded=not profile_name):  # misiunea 14 (A13-24): „Doar demo” promite raportul
            st.warning(a.data_note or demo.DEMO_BANNER)
            render_analysis(a)
    blocked = services.account_block(store, params, paths)
    if blocked or not profile_name:
        if blocked:
            st.error(blocked)
        if st.button(t("app.wizard_done.inchide_asistentul_si"), key="wz_finish", type="primary"):
            ws.completed = True
            wizard_save(store, ws)
        return
    st.markdown(t("app.wizard_done.fa_prima_analiza"))
    with st.container(border=True):  # misiunea 29 (B1): același formular ca în „Listă”
        values = level_form("wz_f", manager, configs, submit=t("app.wizard_done.adauga_si_analizeaza"),
                            scale_for=services.scale_lookup(params, paths, configs),
                            currency_for=lambda s, k: services.item_currency(s, k, params, paths, configs))
    if values is not None:
        p = values["prepared"]
        try:
            with st.spinner(t("app.wizard_done.verific_daca_are",
                              p1=values["symbol"].strip() or t("app.common.the_symbol"))):
                item = services.add_item(store, values["symbol"], values["kind"], p.entry, p.target, p.stop, "",
                                         "now", manager=manager, entry_mode=p.mode)
        except DuplicateItemError as exc:
            st.warning(str(exc))
            return
        except (ValueError, StoreError) as exc:
            lookup_error("wz_f", values["symbol"], exc)  # misiunea 41 (F7)
            return
        except Exception as exc:  # noqa: BLE001 - rețea căzută etc.: mesaj simplu
            show_error(exc, t("app.wizard_done.adaugare_in_lista"))
            return
        run_one_now(store, item, manager, paths, services.with_speed(params, services.DEFAULT_SPEED), configs)
        if item.id not in state("analyses", {}):  # misiunea 29 (I1): încercarea refuzată nu rămâne în listă
            services.discard_failed_item(store, item.id)
        else:  # misiunea 29 (E2): rezultatul rămâne în asistent; „Deschide aplicația” închide asistentul
            st.session_state["wz_first_item"] = item.id
            st.rerun()
    if st.button(t("app.wizard_done.inchide_asistentul_fac"), key="wz_finish_later"):
        ws.completed = True
        wizard_save(store, ws)


def currency_pick(ws: Any, key: str) -> tuple[str | None, str | None]:
    """Moneda contului (radio EUR implicit + „altă monedă”) și mesajul „doar EUR” evaluat la fiecare alegere (misiunea
    29, E3: înainte apărea abia după „Continuă”). → (codul sau ``None`` dacă e invalid, mesajul de blocare)."""
    import wizard

    options = list(wizard.CURRENCIES) + [t("app.wizard_currency.alta_moneda")]
    current = ws.currency if ws.currency in wizard.CURRENCIES else (options[-1] if ws.currency else "EUR")
    pick = st.radio(t("app.wizard_currency.moneda_contului"), options, index=options.index(current), horizontal=True,
                    key=key)
    st.caption(t("app.wizard_currency.eur_only"))
    where_block(st, "account_currency", help_broker_of(ws))
    raw = st.text_input(t("app.wizard_currency.codul_monedei_3"), key=f"{key}_other") if pick == options[-1] else pick
    if not (raw or "").strip():
        return None, None
    try:
        code = wizard.check_currency(raw)
    except wizard.WizardError as exc:
        st.error(str(exc))
        return None, None
    blocked = wizard.WizardState(currency=code).blocked
    if blocked:
        st.error(blocked)
    return code, blocked


def wizard_quick(store: Store, paths: AppPaths, params: AnalysisParams, ws: Any) -> None:
    """Misiunea 29 (E2), „Început rapid”: XTB cu datele incluse, un singur ecran — moneda contului (singura
    obligatorie), capitalul (opțional, același loc ca în Setări) și valorile implicite marcate („implicit generic —
    verifică la broker” în raport): pragurile de marjă, rulajul lunii. Duce la aceeași stare validă ca „Configurare
    completă” (profilul ``xtb`` din datele incluse), doar fără confirmarea din cont."""
    import wizard

    xtb = wizard.quick_profile() == wizard.XTB_PROFILE  # misiunea 32 (B1): fără preset, profilul neutru
    info = wizard.preset_info(wizard.XTB_PROFILE) if xtb else None
    wizard_previous_data(store, paths)
    st.markdown(t("app.wizard_quick.title"))
    st.info(t("app.wizard_quick.intro", date=info.effective_from if info else None) if xtb
            else t("app.wizard_quick.intro_generic"))
    st.caption(t("app.levels.long_only"))  # misiunea 29 (I8): spus din asistent, nu abia din mesajul de eroare
    st.markdown(t("app.wizard_quick.currency" if xtb else "app.wizard_quick.currency_generic"))
    st.caption(wizard.account_note("XTB" if xtb else None))
    code, blocked = currency_pick(ws, "wz_q_cur")
    capital = num_input(st, t("app.wizard_quick.capital"), params.capital, min_value=0.0, min_exclusive=True, format="%.2f",
                        key="wz_q_capital", help=t("app.wizard_quick.capital_help", nominal=NOMINAL_CAPITAL))
    where_block(st, "capital", help_broker_of(ws))
    bad_capital = services.capital_problems(None if capital is None else float(capital))
    for msg in bad_capital:
        st.error(msg)
    if not bad_capital and (big := services.capital_warning(capital)) is not None:  # misiunea 41 (F6)
        st.warning(big)
    # misiunea 30 (B6): pragurile văzute în xStation (doar cu presetul XTB)
    levels = services.preset_margin_levels(wizard.XTB_PROFILE) if xtb else None
    warn, close = params.margin_warning_generic, params.margin_closeout_generic
    if levels is not None:
        st.markdown(t("app.wizard_quick.defaults_xtb", date=levels.date, open=(levels.open_restriction_level or 0) * 100,
                      call=(levels.margin_call_level or 0) * 100, stop=(levels.stop_out_level or 0) * 100))
        st.caption(t("app.wizard_quick.levels_xtb_help"))
    else:
        with field_expander(t("app.wizard_quick.advanced"), sid="quick_advanced"):
            c1, c2 = st.columns(2)
            warn = pct_input(c1, t("app.wizard_quick.warn"), params.margin_warning_generic, key="wz_q_warn",
                             min_pct=1.0, max_pct=1000.0, step=1.0, decimals=0, allow_none=False)
            where_block(c1, "margin_warning")
            close = pct_input(c2, t("app.wizard_quick.close"), params.margin_closeout_generic, key="wz_q_close",
                              min_pct=1.0, max_pct=100.0, step=1.0, decimals=0, allow_none=False)
            where_block(c2, "margin_closeout")
            st.caption(t("app.wizard_quick.advanced_help"))
        st.markdown(t("app.wizard_quick.defaults" if xtb else "app.wizard_quick.defaults_generic",
                      warn=(warn or 0) * 100, close=(close or 0) * 100))
    if blocked:
        if st.button(t("app.wizard_currency.continua_cu_demo"), key="wz_q_demo", type="primary"):
            ws.quick, ws.choice, ws.currency, ws.step = False, "demo", code, "done"
            services.save_params(store, replace(params, broker=""))
            wizard_save(store, ws)
    elif st.button(t("app.wizard_quick.go"), key="wz_q_go", type="primary",
                   disabled=code is None or bool(bad_capital) or not fields_ok("wz_q_capital")) and gate(prefix="wz_q_"):
        new = replace(params, broker=wizard.XTB_PROFILE, capital=float(capital) if capital else None,
                      margin_warning_generic=float(warn), margin_closeout_generic=float(close))
        try:
            new.validate()
            if not xtb:  # misiunea 32 (B1): profilul neutru, creat o singură dată (doar moneda contului)
                new = replace(new, broker=services.ensure_generic_profile(paths, code or "EUR"))
        except (ValueError, services.BrokerError) as exc:
            st.error(str(exc))
        else:
            services.save_params(store, new)
            if xtb:
                ws.choice, ws.profile, ws.currency, ws.data_source = "xtb", wizard.XTB_PROFILE, code, "preset"
            else:
                ws.choice, ws.profile, ws.currency, ws.data_source = "other", new.broker, code, None
            ws.received, ws.step = False, "done"
            wizard_save(store, ws)
    if st.button(t("app.wizard_quick.full"), key="wz_q_full"):
        ws.quick, ws.step = False, "broker"
        wizard_save(store, ws)


def wizard_page(store: Store, paths: AppPaths, params: AnalysisParams, manager: DataManager,
                configs: dict[str, InstrumentConfig]) -> None:
    """Asistentul pe toată pagina (tab-urile apar după „Gata” sau după „Închide asistentul”)."""
    ws = services.wizard_state(store)
    st.subheader(t("app.wizard_page.asistentul_de_broker"))
    if ws.choice is not None:
        wizard_bar(ws)
    pages = {"quick": wizard_quick, "broker": wizard_broker, "currency": wizard_currency, "source": wizard_source,
             "documents": wizard_documents,
             "costs": wizard_costs, "check": wizard_check, "confirm": wizard_confirm}
    if ws.step == "done":
        wizard_done(store, paths, params, ws, manager, configs)
    else:
        pages.get(ws.step, wizard_broker)(store, paths, params, ws)


def profile_age_banner(store: Store, paths: AppPaths, params: AnalysisParams) -> None:
    """Vârsta profilului: peste 30 de zile un avertisment, peste 90 unul sever, fiecare până la „Am înțeles”."""
    import wizard

    if not params.broker:
        return
    try:
        profile = services.load_broker(params.broker, paths.brokers_dir)
        ws = services.wizard_state(store)
    except (services.BrokerError, StoreError):
        return
    notice = wizard.age_notice(profile, ws.age_notices)
    if notice is None:
        return
    key, level, text = notice
    if level == "nota":  # misiunea 20: datele incluse între pragurile din preset.toml — doar o notă discretă
        st.caption(text)
        return
    # galben, nu roșu: roșul e pentru ce blochează decizia (ex. „DOAR ÎNCHIDERE”); datele vechi „înșală”
    if level == "sever":
        st.warning(t("app.profile_age_banner.date_de_cost", text=text), icon=":material/error:")
    else:
        st.warning(text, icon=":material/schedule:")
    if st.button(t("app.profile_age_banner.am_inteles"), key="age_ack"):
        ws.age_notices = [*ws.age_notices, key]
        wizard_save(store, ws)


# --------------------------------------------------------------------------- #
# Limba
# --------------------------------------------------------------------------- #
LANG_STATE = "ui_lang"


def app_language(paths: AppPaths) -> str | None:
    """Limba interfeței: aleasă în această sesiune, altfel ``QUANT_RISK_LANG``, altfel cea salvată în folderul de
    date (``language.txt``); ``None`` = încă nealeasă (ecranul de alegere)."""
    for value in (st.session_state.get(LANG_STATE), os.environ.get(i18n.LANG_ENV)):
        if value and str(value).strip():
            try:
                return i18n.check_lang(str(value))
            except i18n.LanguageError:
                continue
    return i18n.saved_language(paths.data_dir)


def set_app_language(paths: AppPaths, lang: str) -> None:
    """Schimbă limba (salvată în folderul de date: o citesc și ``START_AICI.bat`` și liniile de comandă)."""
    try:
        i18n.save_language(lang, paths.data_dir)
    except OSError as exc:  # folder de date needitabil: limba rămâne doar pentru sesiune
        logger.warning(t("app.set_app_language.limba_nu_a"), exc)
    st.session_state[LANG_STATE] = lang
    i18n.set_language(lang)


def language_page(paths: AppPaths) -> None:
    """Prima pornire: două carduri mari, fiecare în limba lui (înaintea asistentului de broker)."""
    st.markdown(f"### {t('app.language_page.title')}")
    for col, lang in zip(st.columns(2), i18n.LANGS):
        with col.container(border=True):
            st.markdown(f"## {i18n.lang_name(lang)}")
            st.markdown(i18n.tr(lang, "app.language_page.intro"))
            if st.button(i18n.tr(lang, "app.language_page.button"), key=f"lang_pick_{lang}", type="primary",
                         use_container_width=True):
                set_app_language(paths, lang)
                st.rerun()
    st.caption(t("app.language_page.later"))


def language_switch(paths: AppPaths) -> None:
    """Comutatorul din antet (mereu prezent: un element care apare / dispare deasupra tab-urilor le-ar recrea)."""
    current = i18n.current()
    picked = st.segmented_control(t("app.language_switch"), list(i18n.LANGS), default=current,
                                  format_func=i18n.lang_name, key=f"lang_switch_{current}",
                                  label_visibility="collapsed")
    if picked and picked != current:
        set_app_language(paths, picked)
        st.rerun()


def shortcut_settings() -> None:
    """Setări → scurtăturile „quant_risk” (Desktop + meniul Start): create sau scoase doar la clic. Doar pe Windows,
    când programul a pornit din pachet (``services.shortcut_target``)."""
    if services.shortcut_target() is None:
        return
    st.markdown(f"##### {t('app.shortcuts.title')}")
    now = services.shortcut_status()

    def word(place: str) -> str:  # misiunea 29 (I9): „da” doar pentru scurtătura ACESTEI instalări
        s = now.get(place)
        state = getattr(s, "state", "none")
        if state == "other":
            return t("app.shortcuts.state_other", folder=s.folder)
        return t({"this": "app.shortcuts.yes", "foreign": "app.shortcuts.state_foreign"}.get(state, "app.shortcuts.no"))

    st.caption(t("app.shortcuts.caption", desktop=word("desktop"), start=word("start")))
    replace_other = False
    if any(getattr(s, "state", "") == "other" for s in now.values()):
        replace_other = st.checkbox(t("app.shortcuts.replace_other"), key="set_lnk_replace_other")
    c1, c2, _ = st.columns(3)
    for col, label, help_key, action, key in (
            (c1, "app.shortcuts.create", "app.shortcuts.create_help",
             lambda: services.create_shortcuts(replace_other=replace_other), "set_lnk_create"),
            (c2, "app.shortcuts.remove", "app.shortcuts.remove_help", services.remove_shortcuts, "set_lnk_remove")):
        if col.button(t(label), key=key, help=t(help_key)):
            try:
                for level, text in action():
                    flash("settings", level, text)
            except OSError as exc:
                flash("settings", "warning", str(exc))
            st.rerun()


def language_settings(store: Store, paths: AppPaths, params: AnalysisParams) -> None:
    """Setări → limba interfeței și limba promptului pentru alte AI-uri (implicit: cea a interfeței)."""
    st.markdown(f"##### {t('app.settings.language_title')}")
    c1, c2 = st.columns(2)
    current = i18n.current()
    ui = c1.selectbox(t("app.settings.ui_lang"), list(i18n.LANGS), index=list(i18n.LANGS).index(current),
                      format_func=i18n.lang_name, key=f"set_ui_lang_{current}")
    if ui != current:
        set_app_language(paths, ui)
        st.rerun()
    options = ["", *i18n.LANGS]
    prompt = c2.selectbox(t("app.settings.prompt_lang"), options,
                          index=options.index(params.prompt_lang if params.prompt_lang in options else ""),
                          format_func=lambda x: t("app.settings.prompt_same") if not x else i18n.lang_name(x),
                          key="set_prompt_lang", help=t("app.settings.prompt_lang_help"))
    if prompt != params.prompt_lang:
        try:
            services.save_params(store, replace(params, prompt_lang=prompt))
            flash("settings", "success", t("app.settings.prompt_lang_saved"))
            st.rerun()
        except (ValueError, StoreError) as exc:
            st.error(str(exc))


# --------------------------------------------------------------------------- #
# Pornire
# --------------------------------------------------------------------------- #
def streamlit_texts_css() -> str:
    """Textele englezești fixe ale componentelor Streamlit 1.66 (misiunea 17, A13-41): la încărcarea fișierelor butonul
    „Upload” și „200MB per file • PDF” (verificat în Edge: acesta e DOM-ul versiunii 1.66, fără „Drag and drop”)
    înlocuite cu textele din catalog, „Press Enter to submit form” ascuns (butonul formularului spune deja ce face).
    Doar CSS: componentele nu au parametri pentru ele. „Choose options” al listelor cu selecție multiplă vine din
    ``placeholder=``."""
    def css_text(text: str) -> str:
        return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'

    drop, browse = t("app.css.drop_files"), t("app.css.browse_files")
    button = '[data-testid="stFileUploaderDropzone"] button [data-testid="stMarkdownContainer"] p'
    return (
        "<style>"
        '[data-testid="InputInstructions"]{display:none}'
        '[data-testid="stFileUploaderDropzoneInstructions"] span{font-size:0}'
        '[data-testid="stFileUploaderDropzoneInstructions"] span::before{font-size:0.875rem;content:' + css_text(drop)
        + "}"
        + button + "{font-size:0}"
        + button + "::after{font-size:0.875rem;content:" + css_text(browse) + "}"
        # misiunea 32 (A2): „Unde găsesc asta?” — mic, discret, sub câmp
        ".qr-where{font-size:0.85rem;margin:-0.4rem 0 0.6rem 0}"
        ".qr-where summary{cursor:pointer;opacity:0.75}"
        ".qr-where p{margin:0.3rem 0 0 0}"
        "</style>"
    )


def main() -> None:
    # misiunea 14 (A13-22): indicațiile din avertismente numesc câmpurile aplicației, nu opțiunile din linia de comandă
    with i18n.using_surface("app"):
        # verificarea E3: „prima rulare” hotărâtă la ÎNCEPUT — o primă rulare întreruptă (clic în timpul ei) nu face din
        # rularea clicului „prima”; valoarea respinsă deschide oricum expanderul la rularea următoare (rularea anterioară)
        first = not st.session_state.get(_LOADED)
        st.session_state[_LOADED] = True
        _main()
        if first:
            _open_rejected_at_load()


def _main() -> None:
    st.session_state[NUM_REJECTED_LAST] = dict(st.session_state.get(NUM_REJECTED_IN) or {})  # misiunea 43
    st.session_state[NUM_REJECTED_IN] = {}
    st.session_state[_OPEN_NOW] = set()
    st.session_state[_SECTION] = []
    st.session_state[NUM_REJECTED] = {}  # misiunea 42: câmpurile respinse ale acestei rulări
    try:
        datahome.apply_env()  # QUANT_RISK_HOME (START_AICI.bat): datele în folderul de date, nu lângă cod
        setup_file_log()
        base = AppPaths.resolve(sys.argv[1:])
        lang = app_language(base)  # înaintea mesajelor de pornire (setări, costuri), ca ele să fie în limba aleasă
        i18n.set_language(lang or i18n.DEFAULT_LANG)
        store = Store(base.watchlist_db)
        params, params_warning = services.load_params(store)
        paths = base.with_reports_dir(params.reports_dir)
        params, broker_note = services.with_default_broker(params, paths)
        # din pachet (folderul de date) lipsa lui instrument.toml e normală: costurile vin din asistentul de broker
        configs, config_notes = services.load_instrument_configs(paths.instrument_toml, params.broker,
                                                                 missing_note=datahome.home() is None)
        manager = get_manager(str(paths.cache_dir), str(paths.csv_dir) if paths.csv_dir else None)
        register_symbols(services.known_symbols(paths))  # jurnalul programului nu le păstrează
    except Exception as exc:  # noqa: BLE001 - la pornire: mesaj simplu, nu traceback
        st.title("quant_risk")
        show_error(exc, "pornire")
        st.stop()

    st.html(streamlit_texts_css())  # misiunea 17 (A13-41): textele fixe ale Streamlit în limba aleasă
    with broker.terms_context(params.broker, paths.brokers_dir):  # etichetele brokerului (misiunea 8.1)
        render_main(store, paths, params, lang, manager, configs, params_warning, broker_note, config_notes)


def render_main(store: Store, paths: AppPaths, params: services.AnalysisParams, lang: str | None, manager: Any,
                configs: dict[str, Any], params_warning: str | None, broker_note: str | None,
                config_notes: list[str]) -> None:
    """Pagina după pornire: alegerea limbii, asistentul de broker sau tab-urile."""
    # „Simplu / Detaliat”: „Simplu” la primele analize; decis o dată pe sesiune (nu se schimbă după fiecare analiză);
    # doar valoarea implicită: alegerea din comutator sau din Setări o înlocuiește (misiunea 26, current_view)
    st.session_state.setdefault("view_default", services.default_view(store, params))
    st.session_state.setdefault("currency_default", params.display_currency)  # misiunea 27: implicitul din Setări
    if lang is None:  # prima pornire: limba se alege înaintea asistentului de broker
        st.title("quant_risk")
        language_page(paths)
        return
    head, money, switch = st.columns([4, 3, 1], vertical_alignment="bottom")
    head.title("quant_risk")
    with money:  # misiunea 27: moneda sumelor, în meniul principal (lângă limbă)
        currency_switch()
    with switch:
        language_switch(paths)
    import version  # PILOT citit la fiecare rulare (pachetul de pilot: program/build_info.json)

    st.badge(t("app.main.versiunea", beta_label=BETA_LABEL, p1=' · PILOT' if version.PILOT else '',
               version__=__version__), icon=":material/science:",
             color="gray")
    st.caption(t("app.main.totul_ruleaza_local", disclaimer=services.DISCLAIMER))
    # Notele stau ÎNTR-UN container care există mereu: dacă ar fi elemente directe, apariția/dispariția lor (ex.
    # după salvarea instrument.toml) ar muta tab-urile în arbore, iar Streamlit le-ar recrea pe primul tab.
    wizard_active = services.wizard_needed(store)
    with st.container():
        show_flash("main")
        if analysis_job() is not None:  # analiza în curs (misiunea 15, A13-07): progresul, „Anulează”
            job_panel()
        if not wizard_active:
            profile_age_banner(store, paths, params)
            blocked = services.account_block(store, params, paths)
            if blocked:
                st.error(blocked)
        if params_warning:
            st.warning(params_warning)
        archive_note = run_archive.over_limit_message(None, services.runs_keep(store))
        if archive_note:  # misiunea 17 (A13-49): arhiva peste limită — doar anunțul, ștergerea din Setări
            st.info(archive_note)
        if broker_note:
            st.info(broker_note)
        for note in config_notes:
            st.info(note)
    if wizard_active:  # prima pornire / redeschis din Setări: asistentul pe toată pagina, tab-urile după „Gata”
        try:
            wizard_page(store, paths, params, manager, configs)
        except Exception as exc:  # noqa: BLE001 - niciun traceback în asistent
            show_error(exc, t("app.main.asistentul_de_broker"))
        st.divider()
        st.caption(services.DISCLAIMER)
        return
    pages: dict[str, Callable[[], None]] = {
        "list": lambda: page_list(store, manager, configs, paths, params),
        "analysis": lambda: page_analysis(store, manager, configs, paths, params),
        "compare": lambda: page_compare(store, manager, configs, params, paths),
        "history": lambda: page_history(store),
        "calibration": lambda: page_calibration(paths, manager),
        "settings": lambda: page_settings(store, paths, params, configs),
        "feedback": lambda: page_feedback(paths),
        "about": page_about,
    }
    labels = [t(f"app.tab.{i}") for i in TAB_IDS]
    # misiunea 30 (I4): tab-urile cu stare (cheia conține limba: etichetele se schimbă cu ea), ca un tab să poată fi
    # ales din program (după „Analizează” din „Listă” → „Analiză”); conținutul tuturor tab-urilor rulează ca înainte
    tab_key = f"main_tab_{i18n.current()}"
    wanted = st.session_state.pop(TAB_NEXT, None)
    if wanted in TAB_IDS:
        st.session_state[tab_key] = labels[TAB_IDS.index(wanted)]
    for tab, page_id, name in zip(st.tabs(labels, key=tab_key, on_change="rerun"), TAB_IDS, labels):
        with tab:
            try:
                pages[page_id]()
            except Exception as exc:  # noqa: BLE001 - nicio pagină nu arată un traceback (mesaj simplu + jurnal)
                show_error(exc, t("app.main.pagina", name=name))
    st.divider()
    st.caption(services.DISCLAIMER)


main()
