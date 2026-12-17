"""i18n.py — limbile programului (română / engleză): cataloagele de texte, limba curentă, numerele și datele.

* :func:`t` (``t("cheie", parametru=valoare)``) dă textul din ``locales/<limbă>.json`` cu parametrii completați.
  Șabloanele folosesc sintaxa ``str.format`` (``{x:,.2f}``, ``{p:.1%}``, ``{d:%Y-%m-%d}``); numerele și datele trec
  prin :func:`format_value`, deci separatorii și formatul datei urmează limba (ro: ``1.234,56`` și ``15.10.2026``;
  en: ``1,234.56`` și ``2026-10-15``). Calculele nu se ating: doar textul afișat.
* Limba curentă: :func:`set_language` (toată aplicația) și :func:`using` (temporar, ex. promptul în altă limbă decât
  interfața). Limba aleasă se salvează în folderul de date (:func:`save_language`, ``language.txt``: un singur cuvânt,
  ca ``START_AICI.bat`` s-o poată citi).
* Textele întoarse de :func:`t`, :func:`num`, :func:`pct` și :func:`date` țin minte cum au fost construite
  (:class:`Text`): :func:`relang` le refac în altă limbă (avertismentele calculate în timpul analizei, la promptul cerut
  în altă limbă). Un text lipit cu ``+`` sau într-un f-string devine ``str`` simplu și nu mai poate fi refăcut.

Doar biblioteca standard: ``tools/installer.py`` îl folosește înainte ca pachetele să fie instalate.
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import json
import logging
import math
import numbers
import os
import re
import string
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping

logger = logging.getLogger(__name__)

LANGS: tuple[str, ...] = ("ro", "en")
DEFAULT_LANG = "ro"
LOCALES_DIR = Path(__file__).resolve().parent / "locales"
#: Fișierul cu limba aleasă, în folderul de date (``data/`` lângă ``program/`` în pachet).
LANG_FILE = "language.txt"
#: Variabila de mediu care fixează limba (testele, liniile de comandă pornite de alte programe).
LANG_ENV = "QUANT_RISK_LANG"
#: Formatul datei și al datei cu oră, pe limbă.
DATE_FORMATS: dict[str, str] = {"ro": "%d.%m.%Y", "en": "%Y-%m-%d"}
DATETIME_FORMATS: dict[str, str] = {"ro": "%d.%m.%Y %H:%M", "en": "%Y-%m-%d %H:%M"}
MONTH_FORMATS: dict[str, str] = {"ro": "%m.%Y", "en": "%Y-%m"}
#: Specificațiile de dată din șabloane care se înlocuiesc cu formatul limbii (oricare dintre ele → formatul curent).
_DATE_SPECS = frozenset({"%Y-%m-%d", "%d.%m.%Y"})
_DATETIME_SPECS = frozenset({"%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M"})
_MONTH_SPECS = frozenset({"%Y-%m", "%m.%Y"})

_global_lang = DEFAULT_LANG
_override: contextvars.ContextVar[str | None] = contextvars.ContextVar("quant_risk_lang", default=None)
#: Înlocuiri de termeni în șabloanele unei limbi (etichetele brokerului, misiunea 8.1): ``{limbă: ((regex, eticheta), ...)}``.
_terms: contextvars.ContextVar[Mapping[str, tuple[tuple[re.Pattern[str], str], ...]]] = contextvars.ContextVar(
    "quant_risk_terms", default={})
_catalogs: dict[str, dict[str, str]] = {}
_missing_logged: set[tuple[str, str]] = set()
#: Misiunea 36 (E2): ediția programului. ``edition.toml`` (``edition = "public"``) există DOAR în exportul public
#: (``tools/make_public.py`` îl pune din ``public/``); fără el = pilotul (pachetul pentru testeri, repo-ul privat).
EDITION_FILE = Path(__file__).resolve().parent / "edition.toml"
#: Varianta de text a ediției publice: ``<cheie>__public`` în catalog (repo-ul public nu are canal pentru pachetul de
#: feedback: „deschide un issue și descrie ce ai făcut, fără pachet de feedback”).
EDITION_SUFFIX = "__public"
_edition: str | None = None  # citit o dată (:func:`edition`); testele îl fixează direct


def read_edition(path: Path) -> str:
    """``public`` dacă ``path`` spune ``edition = "public"``; altfel (lipsă, stricat, altă valoare) ``pilot``."""
    import tomllib

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "pilot"
    return "public" if data.get("edition") == "public" else "pilot"


def edition() -> str:
    """Ediția programului: ``public`` (exportul public) sau ``pilot``."""
    global _edition
    if _edition is None:
        _edition = read_edition(EDITION_FILE)
    return _edition


class LanguageError(ValueError):
    """Limbă necunoscută (alta decât :data:`LANGS`)."""


# --------------------------------------------------------------------------- #
# Limba curentă
# --------------------------------------------------------------------------- #
def check_lang(lang: str | None) -> str:
    """Codul limbii validat (``"ro"`` / ``"en"``, fără spații, litere mici)."""
    value = (lang or "").strip().lower()
    if value not in LANGS:
        raise LanguageError(t("i18n.unknown_language", lang=repr(lang), options=", ".join(LANGS)))
    return value


def current() -> str:
    """Limba în care se scriu textele acum (:func:`using` are prioritate față de :func:`set_language`)."""
    return _override.get() or _global_lang


def set_language(lang: str) -> str:
    """Limba programului (până la următorul apel); întoarce codul validat."""
    global _global_lang
    _global_lang = check_lang(lang)
    return _global_lang


@contextlib.contextmanager
def using(lang: str | None) -> Iterator[str]:
    """Temporar, altă limbă (``None`` = cea curentă), ex. ``with using("en"): prompt = ...``."""
    token = _override.set(check_lang(lang) if lang else current())
    try:
        yield current()
    finally:
        _override.reset(token)


# --------------------------------------------------------------------------- #
# Limba salvată (folderul de date)
# --------------------------------------------------------------------------- #
def data_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Folderul de date implicit: ``QUANT_RISK_DATA_DIR``, altfel ``QUANT_RISK_HOME``, altfel ``data/``."""
    env = os.environ if environ is None else environ
    for var in ("QUANT_RISK_DATA_DIR", "QUANT_RISK_HOME"):
        if env.get(var, "").strip():
            return Path(env[var].strip())
    return Path("data")


def lang_file(folder: Path | str | None = None) -> Path:
    return (Path(folder) if folder is not None else data_dir()) / LANG_FILE


def saved_language(folder: Path | str | None = None) -> str | None:
    """Limba aleasă la prima pornire (``None`` = încă nealeasă sau fișier ilizibil)."""
    try:
        return check_lang(lang_file(folder).read_text(encoding="utf-8-sig").strip())
    except (OSError, LanguageError, UnicodeDecodeError):
        return None


def save_language(lang: str, folder: Path | str | None = None) -> Path:
    """Salvează limba (un singur cuvânt, ASCII, fără BOM: ``START_AICI.bat`` îl citește cu ``set /p``)."""
    path = lang_file(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(check_lang(lang) + "\n", encoding="ascii")
    return path


def resolve_language(cli: str | None = None, folder: Path | str | None = None,
                     environ: Mapping[str, str] | None = None) -> str:
    """Limba unei linii de comandă: ``--lang``, altfel :data:`LANG_ENV`, altfel cea salvată, altfel română."""
    env = os.environ if environ is None else environ
    for value in (cli, env.get(LANG_ENV)):
        if value and value.strip():
            return check_lang(value)
    return saved_language(folder) or DEFAULT_LANG


def init_cli(cli: str | None = None, folder: Path | str | None = None) -> str:
    """Pentru ``main()`` din liniile de comandă: alege limba (:func:`resolve_language`) și o activează."""
    return set_language(resolve_language(cli, folder))


def add_lang_arg(parser: Any, prompt: bool = False) -> None:
    """Opțiunea comună ``--lang ro|en`` (argparse); cu ``prompt=True`` și ``--prompt-lang`` (limba promptului)."""
    parser.add_argument("--lang", choices=LANGS, default=None,
                        help=t("i18n.cli.lang_help", file=LANG_FILE))
    if prompt:
        parser.add_argument("--prompt-lang", choices=LANGS, default=None, help=t("i18n.cli.prompt_lang_help"))


def lang_from_argv(argv: Any) -> str | None:
    """Valoarea lui ``--lang`` din argumente, citită înainte de argparse (textele de ajutor depind de limbă)."""
    items = list(argv or [])
    for i, a in enumerate(items):
        if a == "--lang" and i + 1 < len(items):
            return items[i + 1]
        if isinstance(a, str) and a.startswith("--lang="):
            return a.split("=", 1)[1]
    return None


def init_cli_argv(argv: Any = None, folder: Path | str | None = None) -> str:
    """:func:`init_cli` cu ``--lang`` luat din ``argv`` (implicit ``sys.argv[1:]``); o limbă greșită → română aici,
    iar argparse o respinge apoi cu mesajul lui."""
    import sys

    items = sys.argv[1:] if argv is None else argv
    try:
        return init_cli(lang_from_argv(items), folder)
    except LanguageError:
        return set_language(DEFAULT_LANG)


# --------------------------------------------------------------------------- #
# Cataloagele
# --------------------------------------------------------------------------- #
def catalog(lang: str) -> dict[str, str]:
    """Catalogul unei limbi (citit o dată pe proces)."""
    lang = check_lang(lang)
    if lang not in _catalogs:
        path = LOCALES_DIR / f"{lang}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise ValueError(f"{path}: catalog must be a JSON object key -> text / catalogul trebuie sa fie un obiect JSON")
        _catalogs[lang] = data
    return _catalogs[lang]


def _lookup(lang: str, key: str) -> str | None:
    """Șablonul cheii într-o limbă, în ediția curentă (:func:`edition`); ``None`` dacă lipsește."""
    cat = catalog(lang)
    if edition() == "public" and key + EDITION_SUFFIX in cat:
        return cat[key + EDITION_SUFFIX]
    return cat.get(key)


def all_templates(key: str) -> tuple[str, ...]:
    """Șabloanele cheii în fiecare limbă (pentru recunoașterea unui mesaj scris în oricare dintre ele): întâi cel al
    ediției curente, apoi al celeilalte (un text salvat de cealaltă ediție). O limbă fără cheie nu adaugă nimic."""
    found: list[str] = []
    for lang in LANGS:
        cat = catalog(lang)
        found += [x for x in (_lookup(lang, key), cat.get(key), cat.get(key + EDITION_SUFFIX)) if x is not None]
    return tuple(dict.fromkeys(found)) or (key,)


def has(key: str, lang: str | None = None) -> bool:
    return key in catalog(lang or current())


def template(key: str, lang: str | None = None) -> str:
    """Șablonul brut; o cheie lipsă din limba cerută → cea românească (cu un avertisment în jurnal), apoi cheia. În
    ediția publică (:func:`edition`), varianta ``<cheie>__public`` dacă există."""
    lang = lang or current()
    text = _lookup(lang, key)
    if text is not None:
        return text
    if (lang, key) not in _missing_logged:
        _missing_logged.add((lang, key))
        logger.warning("i18n: key %s missing from catalog %s", key, lang)
    fallback = _lookup(DEFAULT_LANG, key)
    return key if fallback is None else fallback


# --------------------------------------------------------------------------- #
# Numere și date
# --------------------------------------------------------------------------- #
_NUMERIC_TYPES = set("bcdoxXneEfFgGn%")


def localize_number(text: str, lang: str | None = None) -> str:
    """``1,234.56`` (formatul Python) → separatorii limbii: ro ``1.234,56``, en neschimbat."""
    if (lang or current()) == "ro":
        return text.translate(_RO_SWAP)
    return text


_RO_SWAP = str.maketrans({",": ".", ".": ","})


def _is_number(value: Any) -> bool:
    return isinstance(value, numbers.Number) and not isinstance(value, bool)


#: Sufixul specificației de format care adaugă „ de” în română după un număr (misiunea 17, A13-30): ``{n:,d|de}``,
#: ``{n:|de}``. Doar șabloanele românești îl folosesc; în engleză lipsește.
DE_SPEC = "|de"


def needs_de(value: Any, lang: str | None = None) -> bool:
    """Regula românească: „de” între un număr întreg și substantiv de la 20 în sus, cu excepția celor terminate în
    01–19 („20 de zile”, „100 de zile”, „101 zile”, „119 zile”, „120 de zile”, „1.000 de traiectorii”). Un număr cu
    zecimale („2,5 zile”) sau un text care nu e număr → fără „de”. Textele deja formatate („20.000”, „1,234”) se citesc
    cu separatorii limbii curente."""
    if isinstance(value, bool):
        return False
    if isinstance(value, numbers.Number):
        x = float(value)
        if not math.isfinite(x) or not x.is_integer():
            return False
        n = abs(int(x))
    else:
        text = str(value).strip().replace("\u00a0", "").replace(" ", "")
        thousands = "." if (lang or current()) == "ro" else ","
        digits = text.lstrip("+-−").replace(thousands, "")
        if not digits.isdigit():
            return False
        n = int(digits)
    return n >= 20 and (n % 100 == 0 or n % 100 >= 20)


def format_value(value: Any, spec: str = "", lang: str | None = None) -> str:
    """Formatarea unui parametru: numerele cu separatorii limbii, datele cu formatul limbii, restul ca ``format``.
    Sufixul :data:`DE_SPEC` (``{n:,d|de}``) adaugă „ de” după număr când :func:`needs_de`."""
    lang = lang or current()
    if spec.endswith(DE_SPEC):
        shown = format_value(value, spec[: -len(DE_SPEC)], lang)
        return shown + " de" if needs_de(shown, lang) else shown  # „25,0” (zecimale afișate) → fără „de”
    if _is_number(value):
        if spec and spec[-1] not in _NUMERIC_TYPES and not spec[-1].isdigit() and spec[-1] != ",":
            return format(value, spec)
        return localize_number(format(value, spec), lang)
    if type(value) is str and is_word_horizon(value):  # „120d” venit ca text simplu (ex. --focus): tot în cuvinte
        return format(horizon_words(value), spec)
    if isinstance(value, (dt.date, dt.datetime)) or hasattr(value, "strftime"):
        if spec in _DATETIME_SPECS:
            return value.strftime(DATETIME_FORMATS[lang])
        if spec in _MONTH_SPECS:
            return value.strftime(MONTH_FORMATS[lang])
        if spec in _DATE_SPECS or (not spec and isinstance(value, dt.date) and not isinstance(value, dt.datetime)):
            return value.strftime(DATE_FORMATS[lang])
        return format(value, spec)
    return format(value, spec)


class _Formatter(string.Formatter):
    def format_field(self, value: Any, format_spec: str) -> str:
        return format_value(value, format_spec)


_FORMATTER = _Formatter()


class Text(str):
    """Un ``str`` care știe cum a fost construit (funcția și argumentele): :func:`relang` îl reface în altă limbă."""

    _redo: tuple[Callable[..., str], tuple[Any, ...], dict[str, Any]]

    def __reduce__(self) -> tuple[Any, ...]:  # pickle / copy: rămâne un Text refăcut din aceleași argumente
        fn, args, kwargs = self._redo
        return (_rebuild, (str(self), fn, args, kwargs))

    def __add__(self, other: object) -> Any:
        """``Text + str`` rămâne un :class:`Text`: concatenarea se poate reface în altă limbă (limba promptului)."""
        if isinstance(other, str):
            return concat(self, other)
        return NotImplemented

    def __radd__(self, other: object) -> Any:
        """``str + Text`` (Python îl încearcă înaintea lui ``str.__add__``, Text fiind o subclasă)."""
        if isinstance(other, str):
            return concat(other, self)
        return NotImplemented


def _rebuild(value: str, fn: Callable[..., str], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Text:
    return _text(value, fn, args, kwargs)


def _text(value: str, fn: Callable[..., str], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Text:
    out = Text(value)
    out._redo = (fn, args, kwargs)
    return out


def deferred(fn: Callable[..., str], *args: Any, **kwargs: Any) -> Text:
    """``fn(*args, **kwargs)`` acum, plus rețeta pentru :func:`relang` (``fn`` = funcție de modul, ca pickle să meargă)."""
    return _text(fn(*args, **kwargs), fn, args, kwargs)


def _render(key: str, params: dict[str, Any]) -> str:
    return _FORMATTER.vformat(_with_terms(template(key), current()), (), params)


@contextlib.contextmanager
def term_overrides(lang: str, pairs: Iterable[tuple[str, str]]) -> Iterator[None]:
    """Temporar, în șabloanele limbii ``lang``, fiecare potrivire a expresiei regulate (fără diferență de majuscule)
    devine eticheta dată — ex. termenii generici ai programului → etichetele brokerului (:mod:`broker`). Doar textul
    șablonului se schimbă, nu parametrii; o potrivire cu majusculă la început păstrează majuscula, una scrisă cu
    majuscule devine majuscule. Fără perechi = nimic."""
    compiled = tuple((re.compile(pattern, re.IGNORECASE), label) for pattern, label in pairs if label)
    current_terms = dict(_terms.get())
    if compiled:
        current_terms[check_lang(lang)] = compiled
    token = _terms.set(current_terms)
    try:
        yield
    finally:
        _terms.reset(token)


def shown_template(key: str, lang: str | None = None) -> str:
    """Șablonul așa cum apare în textele afișate: cu etichetele brokerului active (:func:`term_overrides`), fără
    parametri. Potrivirile pe text (``alerts``) îl folosesc ca să recunoască textul și cu etichetele brokerului."""
    lang = lang or current()
    return _with_terms(template(key, lang), lang)


def _with_terms(text: str, lang: str) -> str:
    for pattern, label in _terms.get().get(lang, ()):
        text = pattern.sub(lambda m, label=label: _cased(m.group(0), label), text)
    return text


#: Unde e afișat textul (misiunea 14, A13-22): ``cli`` (linia de comandă, implicit) sau ``app`` (aplicația Streamlit).
SURFACES: tuple[str, ...] = ("cli", "app")
_surface: contextvars.ContextVar[str] = contextvars.ContextVar("quant_risk_surface", default="cli")


def surface() -> str:
    """Locul curent al textelor: ``cli`` sau ``app`` (:func:`using_surface`)."""
    return _surface.get()


@contextlib.contextmanager
def using_surface(name: str) -> Iterator[str]:
    """Temporar, textele sunt pentru ``name`` (``app`` în :func:`app.render_main`): indicațiile (:func:`hint`) numesc
    câmpul din aplicație, nu opțiunea din linia de comandă."""
    if name not in SURFACES:
        raise ValueError(name)
    token = _surface.set(name)
    try:
        yield name
    finally:
        _surface.reset(token)


def hint(name: str, /, **params: Any) -> Text:
    """Indicația „cum dai ce lipsește” pentru locul curent: ``hint.<nume>.cli`` (opțiunea din linia de comandă) sau
    ``hint.<nume>.app`` (câmpul din aplicație). Rețeta păstrează cheia, deci :func:`relang` o reface în altă limbă."""
    return t(f"hint.{name}.{surface()}", **params)


def surface_text(key: str, /, **params: Any) -> Text:
    """Misiunea 29 (I6): în aplicație, varianta ``<cheie>_app`` dacă există (fără nume de fișiere, căi sau chei de
    configurare, pe care utilizatorul aplicației nu le poate folosi); în linia de comandă — sau fără variantă —
    ``<cheie>``. Ca la :func:`hint`, rețeta păstrează cheia aleasă."""
    if surface() == "app" and f"{key}_app" in catalog(current()):
        return t(f"{key}_app", **params)
    return t(key, **params)


def _cased(found: str, label: str) -> str:
    if len(found) > 1 and found.isupper():
        return label.upper()
    if found[:1].isupper() and label[:1].islower():
        return label[:1].upper() + label[1:]
    return label


def t(key: str, /, **params: Any) -> Text:
    """Textul cheii ``key`` în limba curentă, cu parametrii completați (numerele și datele după limbă)."""
    return _text(_render(key, params), t, (key,), params)


def tr(lang: str, key: str, /, **params: Any) -> Text:
    """Ca :func:`t`, într-o limbă dată."""
    with using(lang):
        return t(key, **params)


def _join(sep: str, parts: Any) -> str:
    return str(sep).join(str(p) for p in parts)


def join(sep: str, parts: Any) -> Text:
    """``sep.join(parts)`` care se poate reface în altă limbă (:func:`relang` reface fiecare parte și separatorul)."""
    items = list(parts)
    return _text(_join(sep, items), _join, (sep, items), {})


def concat(*parts: Any) -> Text:
    """``a + b + …`` care se poate reface în altă limbă (ca :func:`join` cu separator gol). Concatenările succesive
    (``x += t(...)``) se aplatizează: rețeta rămâne o listă, nu un lanț adânc."""
    flat: list[Any] = []
    for p in parts:
        redo = getattr(p, "_redo", None)
        if isinstance(p, Text) and redo is not None and redo[0] is _join and redo[1][0] == "":
            flat.extend(redo[1][1])
        else:
            flat.append(p)
    return join("", flat)


def num(value: float | int | None, spec: str = ",.2f", missing: str = "—") -> str:
    """Un număr cu separatorii limbii (``spec`` ca la ``format``); lipsă / infinit → ``missing``."""
    if value is None or (isinstance(value, float) and (value != value or value in (float("inf"), float("-inf")))):
        return missing
    return _text(format_value(value, spec), num, (value, spec, missing), {})


def pct(fraction: float | None, digits: int = 1, signed: bool = False, missing: str = "—") -> str:
    """Fracție → procent cu separatorul limbii, fără „-0,0%” (sub jumătate din ultima zecimală afișată → zero)."""
    if fraction is None or not _finite(fraction):
        return missing
    x = 0.0 if abs(fraction) < 0.5 * 10 ** -(digits + 2) else float(fraction)
    spec = f"+.{digits}f" if signed else f".{digits}f"
    return _text(format_value(x * 100, spec) + "%", pct, (fraction, digits, signed, missing), {})


_HORIZON_RE = re.compile(r"(\d+(?:\.\d+)?)([mwdy])")


def _round_half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def _count_words(n: int, unit: str, about: bool = False) -> str:
    """„120 de zile”, „3 luni”, „cam 6 luni”: „de” vine din șablon (``{n:|de}``, :func:`needs_de`)."""
    names = {"m": ("month", "months"), "w": ("week", "weeks")}
    if n == 1:
        return t(f"plain.horizon.about_{names[unit][0]}_one" if about else f"plain.horizon.{unit}_one", n=n)
    return t(f"plain.horizon.about_{names[unit][1]}" if about else f"plain.horizon.{unit}_many", n=n)


def horizon_words(label: str) -> str:
    """Eticheta unui orizont în cuvinte, în limba curentă: „1y” → „1 an”, „3m” → „3 luni”, „120d” → „120 de zile”
    (zile de tranzacționare = bare); o fracțiune („0.4762y”, „1.5m”) → „cam 6 luni” / „cam 2 luni” (luni rotunjite,
    sub o lună în săptămâni). O etichetă necunoscută rămâne ca atare."""
    m = _HORIZON_RE.fullmatch(str(label).strip().lower())
    if not m:
        return str(label)
    value, unit = float(m.group(1)), m.group(2)
    if value.is_integer():
        return _count_words(int(value), unit)
    months = value * 12 if unit == "y" else value if unit == "m" else value * 12 / 52 if unit == "w" else value / 21
    if months >= 1:
        return _count_words(max(1, _round_half_up(months)), "m", about=True)
    return _count_words(max(1, _round_half_up(months * 52 / 12)), "w", about=True)


class HorizonLabel(str):
    """Eticheta unui orizont care nu e în luni / ani întregi (``120d``, ``0.4762y``, misiunea 12.4). Ca identificator
    (cheie de dicționar, ``str()``, JSON, nume de fișier, ``--focus``) rămâne eticheta; în text (``format``, deci
    parametrii lui :func:`t` și f-string-urile) apare în cuvinte: „120 de zile”, „cam 6 luni”."""

    def __format__(self, spec: str) -> str:
        return format(horizon_words(str(self)), spec)

    def __reduce__(self) -> tuple[Any, ...]:  # pickle (procese de lucru) / copy: rămâne o etichetă de orizont
        return (HorizonLabel, (str(self),))


def is_word_horizon(label: str) -> bool:
    """Orizont în zile (``120d``) sau fracțiune (``0.4762y``): se afișează în cuvinte (:class:`HorizonLabel`)."""
    m = _HORIZON_RE.fullmatch(label)
    return bool(m) and (m.group(2) == "d" or not float(m.group(1)).is_integer())


def horizon_label(token: str) -> str:
    """``120d`` și fracțiunile (``0.4762y``) → :class:`HorizonLabel`; lunile / anii întregi rămân ``str`` (``1y`` se
    afișează ca până acum). Un parametru :func:`t` egal cu o astfel de etichetă, dat ca ``str`` simplu, apare tot în
    cuvinte (:func:`format_value`)."""
    return HorizonLabel(token) if is_word_horizon(token) else token


def date(value: Any, missing: str = "—") -> str:
    """Data în formatul limbii (ro ``15.10.2026``, en ``2026-10-15``)."""
    if value is None:
        return missing
    return _text(value.strftime(DATE_FORMATS[current()]), date, (value, missing), {})


def datetime(value: Any, missing: str = "—") -> str:
    """Data cu ora în formatul limbii."""
    if value is None:
        return missing
    return _text(value.strftime(DATETIME_FORMATS[current()]), datetime, (value, missing), {})


def _finite(x: Any) -> bool:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return False
    return f == f and f not in (float("inf"), float("-inf"))


def lang_name(lang: str) -> str:
    """Numele limbii în limba ei („Română” / „English”), la fel în ambele cataloage."""
    return template(f"i18n.lang_name.{check_lang(lang)}")


def decimal_sep(lang: str | None = None) -> str:
    return "," if (lang or current()) == "ro" else "."


_NUMBER_TEXT = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _grouped(whole: str, sep: str) -> bool:
    """Partea întreagă cu separatorul de mii ``sep``: grupe de câte 3 cifre („1.234.567”), sau fără separator."""
    return sep not in whole or re.fullmatch(r"[+-]?\d{1,3}(?:" + re.escape(sep) + r"\d{3})+", whole) is not None


def parse_number(text: str | None, lang: str | None = None) -> float | None:
    """Un număr scris de utilizator (tabelele editabile) → ``float``; gol → ``None``.

    Ambele formate sunt acceptate: cu ambii separatori, ultimul e zecimalul („1.234,56” = „1,234.56”); un separator
    repetat e de mii („1.234.567”); unul singur e zecimal („240,47” și, tolerat, „240.47”), cu o excepție: separatorul
    de mii al limbii urmat de exact 3 cifre, după o parte întreagă care poate fi o grupă de mii (1–3 cifre, fără 0 în față:
    „1.234” în română) e ambiguu (1234 sau 1,234) și e refuzat, nu ghicit; „0.825” sau „1234.567” sunt zecimale.
    """
    lang = lang or current()
    raw = "" if text is None else str(text)
    s = re.sub(r"[\s   ']", "", raw)
    if not s:
        return None
    dot, comma = s.count("."), s.count(",")
    if dot and comma:
        last = "." if s.rfind(".") > s.rfind(",") else ","
        other = "," if last == "." else "."
        if s.count(last) > 1 or not _grouped(s[:s.rfind(last)], other):  # misiunea 42: grupe de câte 3 cifre
            raise ValueError(t("i18n.parse_number.invalid", text=raw.strip()))
        s = s.replace(other, "").replace(last, ".")
    elif dot > 1 or comma > 1:
        if not _grouped(s, "." if dot else ","):  # misiunea 42: „1..5” nu mai e 15, „1.23.4” nu mai e 1234
            raise ValueError(t("i18n.parse_number.invalid", text=raw.strip()))
        s = s.replace(".", "").replace(",", "")
    elif dot or comma:
        sep = "." if dot else ","
        thousands = "." if decimal_sep(lang) == "," else ","
        # misiunea 43: ambiguu doar dacă partea întreagă POATE fi o grupă de mii (1–3 cifre, fără 0 în față); „0.825”,
        # „00.500”, „1234.567” (în română) au o singură lectură, cea zecimală
        # revizuirea E1: o parte întreagă deja grupată cu spații / apostrof („1 500.000”) poate fi și ea o grupare de mii
        spaced = re.search(r"\d[\s\u00a0\u202f\u2009']\d", raw) is not None
        m = re.fullmatch(r"([+-]?)(\d+)[.,](\d{3})", s)
        if sep == thousands and m and (spaced or re.fullmatch(r"[1-9]\d{0,2}", m.group(2))):
            whole = m.group(1) + m.group(2) + m.group(3)
            decimal = m.group(1) + m.group(2) + decimal_sep(lang) + (m.group(3).rstrip("0") or "0")
            raise ValueError(t("i18n.parse_number.ambiguous", text=raw.strip(), whole=whole, decimal=decimal))
        s = s.replace(sep, ".")
    if not _NUMBER_TEXT.fullmatch(s):
        raise ValueError(t("i18n.parse_number.invalid", text=raw.strip()))
    value = float(s)
    if not _finite(value):
        raise ValueError(t("i18n.parse_number.invalid", text=raw.strip()))
    return value


# --------------------------------------------------------------------------- #
# Refacerea în altă limbă
# --------------------------------------------------------------------------- #
def relang(value: Any, lang: str | None = None) -> Any:
    """Refă în limba ``lang`` (implicit cea curentă) un :class:`Text`, recursiv în liste, tupluri și parametri;
    orice altceva rămâne neschimbat."""
    if isinstance(value, Text):
        fn, args, kwargs = value._redo
        with using(lang):
            return fn(*(relang(a, lang) for a in args), **{k: relang(v, lang) for k, v in kwargs.items()})
    if isinstance(value, list):
        return [relang(v, lang) for v in value]
    if isinstance(value, tuple) and not hasattr(value, "_fields"):
        return tuple(relang(v, lang) for v in value)
    return value


def relang_deep(value: Any, lang: str | None = None, _seen: dict[int, Any] | None = None) -> Any:
    """Ca :func:`relang`, dar coboară și în dicționare și în dataclass-uri (rezultatele analizei: avertismente, surse,
    etichete): întoarce copii cu fiecare :class:`Text` refăcut în ``lang``; tablourile numpy, seriile pandas și
    celelalte obiecte rămân aceleași (nu se copiază). Pentru promptul cerut în altă limbă decât interfața."""
    import dataclasses

    seen = {} if _seen is None else _seen
    key = id(value)
    if key in seen:
        return seen[key]
    if isinstance(value, Text):
        out: Any = relang(value, lang)
    elif isinstance(value, str) or value is None or isinstance(value, (int, float, bool)):
        return value
    elif isinstance(value, list):
        out = [relang_deep(v, lang, seen) for v in value]
    elif isinstance(value, tuple) and not hasattr(value, "_fields"):
        items = tuple(relang_deep(v, lang, seen) for v in value)
        out = value if all(a is b for a, b in zip(items, value)) else items
    elif isinstance(value, dict):
        items_d = {k: relang_deep(v, lang, seen) for k, v in value.items()}
        out = value if all(items_d[k] is value[k] for k in value) else type(value)(items_d) \
            if type(value) is dict else items_d
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        changes = {}
        for f in dataclasses.fields(value):
            old = getattr(value, f.name, None)
            new = relang_deep(old, lang, seen)
            if new is not old:
                changes[f.name] = new
        if not changes:
            out = value
        else:
            import copy

            out = copy.copy(value)
            for name, new in changes.items():
                object.__setattr__(out, name, new)
    else:
        return value
    seen[key] = out
    return out


def lazy_texts(module: str, names: Mapping[str, str | Callable[[], Any]]) -> Callable[[str], Any]:
    """``__getattr__`` de modul (PEP 562) pentru constantele de text: ``modul.NUME`` dă textul în limba de ACUM.

    ``names``: numele constantei → cheia din catalog sau o funcție fără argumente (dicționare de etichete).
    Un ``from modul import NUME`` îngheață textul în limba de la import: în cod se scrie ``modul.NUME`` sau ``t(cheie)``
    (``tests/test_i18n.py`` verifică)."""
    def __getattr__(name: str) -> Any:
        spec = names.get(name)
        if spec is None:
            raise AttributeError(f"module {module!r} has no attribute {name!r}")
        return spec() if callable(spec) else t(spec)

    return __getattr__


def placeholders(text: str) -> set[str]:
    """Numele parametrilor unui șablon (inclusiv cei din specificația de format, ex. ``{x:.{d}f}`` → ``x``, ``d``)."""
    names: set[str] = set()
    for _, field, spec, _ in string.Formatter().parse(text):
        if field is not None:
            names.add(re.split(r"[.\[!]", field)[0])
            if spec:
                names |= placeholders(spec)
    return names


__all__ = [
    "DEFAULT_LANG", "LANGS", "LanguageError", "Text", "add_lang_arg", "catalog", "check_lang", "current",
    "HorizonLabel", "date", "datetime", "decimal_sep", "deferred", "format_value", "has", "horizon_label",
    "horizon_words", "init_cli", "lang_file", "lang_name", "localize_number", "DE_SPEC", "needs_de", "shown_template",
    "num", "pct", "placeholders", "relang", "resolve_language", "save_language", "saved_language", "set_language", "t",
    "template", "tr", "using", "SURFACES", "surface", "using_surface", "hint", "surface_text",
]
