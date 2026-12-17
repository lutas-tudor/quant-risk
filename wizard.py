"""wizard.py — asistentul de broker din aplicație (misiunea 7.4, etapa 3): logica, fără Streamlit (testată).

Pașii (bara de pași din aplicație, :data:`FLOWS`):

* **Broker** — XTB (documentele se importă automat), alt broker (completezi costurile sau imporți un CSV) sau doar demo;
  se poate reveni oricând (Setări → Broker); fiecare broker are profilul lui în ``<folderul de date>/brokers/<nume>/``.
* **Moneda contului** — doar EUR permite analize reale (:data:`t("wizard.non_eur_message")`); altfel rămâne demo-ul.
* **Documente** (XTB) — PDF-urile încărcate sunt recunoscute după CONȚINUT (``xtb_pdf.classify``), nu după nume, și
  salvate în ``brokers/xtb/source/``; lista arată ce lipsește și ce înseamnă asta pentru cifre (:data:`XTB_DOCS`,
  efectele verificate pe importuri reale cu câte un document scos). **Costuri** (alt broker) — formularul de profil.
* **Verifică** — importatorul ``xtb_pdf`` + ``brokers.check``: rezumat (datele documentelor, instrumente, markup, baza
  swap-ului, ce lipsește), erori în limbaj simplu.
* **Confirmă din contul tău** — levierul CFD pe acțiuni, avertizarea de marjă, închiderea forțată (fără valori
  precompletate) și rulajul lunar la acțiuni reale; un calculator de levier dintr-un ordin de test; bifa „am verificat în
  contul meu”. Se scrie ``platform.toml``.
* **Gata** — demo pe profilul nou, scurtătura pe Desktop (doar cu acordul tău), prima analiză reală.

Tot aici: vârsta profilului (:func:`age_notice`, 30 / 90 de zile), exportul și importul unui profil primit de la
altcineva (:func:`export_profile`, :func:`import_profile_archive`: arhivă cu sume de control; profilul primit e marcat și
cere din nou pasul de confirmare).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math
import re
import shutil
import tomllib
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import clock
import i18n

from broker import (
    CONFIRM_SOURCE_CODE,
    INSTRUMENTS_FILE,
    PLATFORM_FILE,
    PROFILE_FILE,
    RECEIVED_FILE,
    BrokerError,
    BrokerProfile,
    load_broker,
)
from i18n import lazy_texts, num, pct, t

STATE_KEY = "broker_wizard"
XTB_PROFILE = "xtb"
#: Misiunea 32 (B1): profilul neutru creat de „Început rapid” fără presetul XTB (exportul public): doar moneda
#: contului; costurile le introduce utilizatorul (Setări → Costuri per tip, pagina „Analiză”), pragurile de marjă sunt
#: cele generice, marcate în raport „implicit generic — verifică la broker”.
GENERIC_PROFILE = "generic"
SUPPORTED_CURRENCY = "EUR"
#: Monedele propuse (altele se pot scrie); doar EUR permite analize reale.
CURRENCIES = ("EUR", "RON", "USD", "GBP", "PLN", "CZK", "HUF", "CHF")
FLOWS: dict[str, tuple[str, ...]] = {
    "xtb": ("broker", "currency", "documents", "check", "confirm", "done"),
    "other": ("broker", "currency", "costs", "check", "confirm", "done"),
    "demo": ("broker", "done"),
}
#: Misiunea 29 (E2): „Început rapid” — un ecran (moneda contului, capitalul opțional, valorile implicite marcate),
#: apoi prima analiză. Doar cu presetul XTB livrat; „Configurare completă” = fluxurile de mai sus.
QUICK_FLOW: tuple[str, ...] = ("quick", "done")
#: Vârsta profilului (zile de la preluarea documentelor): avertisment, apoi avertisment sever (o singură dată fiecare).
AGE_WARN_DAYS, AGE_SEVERE_DAYS = 30, 90
SOURCE_DIR = "source"
SOURCE_INDEX = "index.json"
#: Versiunile vechi și copiile identice ale documentelor (``source/arhiva/``, cu propriul ``index.json``): nu se șterg.
ARCHIVE_DIR = "arhiva"
#: Copia ``platform.toml`` dinaintea oricărei scrieri a asistentului (``platform.toml.bak-AAAAMMZZ``, apoi ``-2`` …).
PLATFORM_BACKUP = PLATFORM_FILE + ".bak-{date:%Y%m%d}"
#: Valorile din ``[confirmed]`` pe care le scrie pasul „Confirmă din contul tău” (celelalte chei și secțiuni rămân).
CONFIRMED_KEYS = ("leverage_cfd", "margin_warning_level", "margin_closeout_level")


class WizardError(ValueError):
    """O problemă explicată în limbaj simplu (fără traceback)."""


# --------------------------------------------------------------------------- #
# Starea asistentului
# --------------------------------------------------------------------------- #
@dataclass
class WizardState:
    step: str = "broker"
    choice: str | None = None  # xtb / other / demo
    profile: str | None = None  # folderul profilului din brokers/
    currency: str | None = None
    completed: bool = False
    received: bool = False  # profil primit de la altcineva: pasul de confirmare e obligatoriu
    confirmed: str | None = None  # data confirmării din cont (ISO)
    shortcut_answered: bool = False
    age_notices: list[str] = field(default_factory=list)  # avertismentele de vârstă deja arătate
    #: Misiunea 20 (XTB cu preset livrat): ``preset`` = datele incluse, fără PDF-uri; ``import`` = PDF-urile tale.
    data_source: str | None = None
    #: Misiunea 29 (E2): asistentul pe „Început rapid” (:data:`QUICK_FLOW`); ``False`` = configurarea completă.
    quick: bool = False

    @property
    def flow(self) -> tuple[str, ...]:
        """Pașii alegerii. Misiunea 20: la XTB cu preset livrat, după monedă vine „Datele XTB” (``source``); cu datele
        incluse, pasul documentelor dispare (se cer doar valorile din cont, la „Confirmă din contul tău”). Misiunea
        29 (C4): până alegi sursa, bara arată varianta implicită (datele incluse, fără „Documente”) — numerotarea nu
        se mai schimbă sub ochii utilizatorului; pasul apare doar dacă alegi importul PDF-urilor."""
        if self.quick:
            return QUICK_FLOW
        flow = FLOWS.get(self.choice or "", ("broker",))
        if self.choice == "xtb" and preset_available(self.profile or XTB_PROFILE):
            rest = flow[2:] if self.data_source == "import" else tuple(s for s in flow[2:] if s != "documents")
            flow = (*flow[:2], "source", *rest)
        return flow

    def position(self) -> tuple[int, int]:
        """(pasul curent, numărul de pași), de la 1."""
        flow = self.flow
        return (flow.index(self.step) + 1 if self.step in flow else 1), len(flow)

    def go(self, step: str) -> None:
        if step not in step_labels():
            raise ValueError(t("wizard.go.pas_necunoscut", step=step))
        self.step = step

    def next(self) -> None:
        flow = self.flow
        i = flow.index(self.step) if self.step in flow else 0
        self.step = flow[min(i + 1, len(flow) - 1)]

    def back(self) -> None:
        flow = self.flow
        i = flow.index(self.step) if self.step in flow else 0
        self.step = flow[max(i - 1, 0)]

    def restart(self) -> None:
        """Din Setări → Broker: asistentul de la alegerea brokerului (configurarea completă; profilele rămân)."""
        self.step, self.completed, self.quick = "broker", False, False

    @property
    def blocked(self) -> str | None:
        """Mesajul care oprește analizele reale (cont în altă monedă decât EUR), altfel ``None``. Misiunea 22: mesajul
        spune și că instrumentele în alte monede se convertesc singure (moneda aleasă e a contului)."""
        if self.currency and self.currency.upper() != SUPPORTED_CURRENCY:
            return t("wizard.non_eur_message").format(cur=self.currency.upper())
        return None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> WizardState:
        if not isinstance(raw, Mapping):
            return cls()
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        state = cls(**known)
        if state.step not in step_labels():
            state.step = "broker"
        # misiunea 23: o stare salvată cu „datele XTB incluse”, deschisă de un program fără presetul livrat (exportul
        # public, o versiune fără preset, aceleași date): sursa revine la importul PDF-urilor, pasul „Datele XTB” (care
        # nu mai există) la documente — altfel „Verifică” sărea importul și se oprea la „profilul nu există”
        if state.choice == "xtb" and not preset_available(state.profile or XTB_PROFILE):
            if state.data_source == "preset":
                state.data_source = None
            if state.step == "source":
                state.step = "documents"
        # misiunea 29: „Început rapid” fără presetul livrat → alegerea brokerului; o stare veche oprită la
        # „Documente” fără sursă aleasă = importul PDF-urilor (bara implicită nu mai are pasul „Documente”)
        if state.quick and not preset_available(XTB_PROFILE):
            state.quick, state.step = False, "broker" if state.step == "quick" else state.step
        if (state.choice == "xtb" and state.step == "documents" and state.data_source is None
                and preset_available(state.profile or XTB_PROFILE)):
            state.data_source = "import"
        return state


def preset_available(name: str | None = XTB_PROFILE) -> bool:
    """Brokerul are un preset livrat cu programul (``brokers/adapters/<nume>/preset_ro/``)."""
    from broker import preset_dir

    return preset_dir(name) is not None


def preset_info(name: str | None = XTB_PROFILE) -> Any:
    """Manifestul presetului livrat (``broker.PresetInfo``) sau ``None``."""
    from broker import load_preset_info, preset_dir

    directory = preset_dir(name)
    return load_preset_info(directory) if directory is not None else None


def preset_age(info: Any, today: dt.date | None = None) -> tuple[str, str] | None:
    """Vechimea presetului (pragurile din ``preset.toml``, nu din cod): ``("note", text)`` = notă discretă,
    ``("warn", text)`` = avertisment („verifică în xStation / importă tabelele noi”), altfel ``None``."""
    if info is None:
        return None
    today = today or clock.today()
    level = info.age_level(today)
    if level is None:
        return None
    return level, t(f"wizard.preset_age.{level}", date=info.effective_from, days=info.age_days(today))


def preset_lines(profile: BrokerProfile) -> list[str]:
    """Rândurile despre presetul livrat pentru rezumatul de la „Verifică” (gol fără preset)."""
    p = profile.preset
    if p is None:
        return []
    dates = sorted(d.valid_from for d in profile.documents.values() if d.layer == "preset" and d.valid_from)
    lines = [t("wizard.preset_lines.source", entity=p.entity or profile.display_name,
               oldest=dates[0] if dates else p.oldest_effective_from,
               newest=dates[-1] if dates else p.effective_from, extracted=p.extracted_on)]
    if profile.has_import:
        lines.append(t("wizard.preset_lines.with_import"))
    if p.has_margins:  # misiunea 21: tabelul de marje e în preset
        lines.append(t("wizard.preset_lines.margins_covered", date=p.margins_effective_from, n=p.margins_covered))
    else:
        lines.append(t("wizard.preset_lines.margins"))
    return lines


def preset_has_margins(profile: BrokerProfile) -> bool:
    """Presetul brokerului dă marjele pe instrument (misiunea 21): asistentul nu mai cere levierul."""
    return profile.preset is not None and profile.preset.has_margins


def initial_state() -> WizardState:
    """Asistentul de la început: „Început rapid” (misiunea 29, E2) — cu presetul XTB livrat pe datele XTB incluse,
    fără el (exportul public, misiunea 32) pe profilul neutru :data:`GENERIC_PROFILE`. Cardurile (XTB cu PDF-urile
    tale, alt broker, doar demo) sunt „Configurare completă”."""
    return WizardState(step="quick", quick=True)


def quick_profile() -> str:
    """Profilul pe care îl folosește „Început rapid”: XTB cu presetul livrat, altfel cel neutru (misiunea 32)."""
    return XTB_PROFILE if preset_available(XTB_PROFILE) else GENERIC_PROFILE


def load_state(store: Any) -> WizardState:
    """Starea din baza listei. O bază care nu se poate citi (``StoreError``) se propagă: fără ea asistentul nu are
    unde să-și salveze pașii, iar aplicația arată mesajul ei în pagini; o stare ilizibilă = asistentul de la început."""
    raw = store.get_setting(STATE_KEY)
    if raw is None:
        return initial_state()
    try:
        return WizardState.from_dict(raw)
    except (TypeError, ValueError):
        return initial_state()


def save_state(store: Any, state: WizardState) -> None:
    store.set_setting(STATE_KEY, state.to_dict())


def step_bar(state: WizardState) -> list[tuple[str, str]]:
    """``[(eticheta, starea), …]`` pentru bara de pași; starea e un identificator: ``done`` / ``current`` /
    ``next``."""
    flow, out = state.flow, []
    current = flow.index(state.step) if state.step in flow else 0
    for i, step in enumerate(flow):
        label = step_labels()[step]
        out.append((f"{i + 1}. {label}", "done" if i < current else ("current" if i == current else "next")))
    return out


def check_currency(code: str) -> str:
    code = (code or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", code):
        raise WizardError(t("wizard.check_currency.nu_e_un", code=code))
    return code


def account_note(broker_name: str | None = None) -> str:
    """Misiunea 22 (E1): „Moneda contului tău XTB, nu a acțiunilor pe care le analizezi. Acțiunile în USD, GBP, CHF sunt
    convertite automat.” — la pasul 2 al asistentului, în Setări → Broker și în ghid (același text). Fără nume de broker:
    „contului tău de tranzacționare”."""
    account = (t("wizard.account_note.named", name=broker_name) if broker_name
               else t("wizard.account_note.generic"))
    return t("wizard.account_note", account=account)


def broker_display_name(choice: str | None) -> str | None:
    """Numele brokerului din alegerea asistentului (doar XTB are un nume cunoscut la pasul 2)."""
    return "XTB" if choice == XTB_PROFILE else None


# --------------------------------------------------------------------------- #
# Documentele XTB
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DocSpec:
    key: str
    title: str  # titlul din document (cum îl cauți pe site-ul XTB; documentele recunoscute sunt în română)

    @property
    def gives(self) -> str:
        """Ce aduce documentul (în limba curentă)."""
        return t(f"wizard.doc.{self.key}.gives")

    @property
    def if_missing(self) -> str:
        """Ce lipsește din cifre fără el (verificat pe importuri reale cu documentul scos)."""
        return t(f"wizard.doc.{self.key}.if_missing")


#: Titlurile sunt cele ale documentelor XTB în română (așa le cauți pe site): date, nu text de interfață.
XTB_DOCS: tuple[DocSpec, ...] = (
    DocSpec("fees", "Tabelul de comisioane și taxe"),  # i18n: date
    DocSpec("stock_specs", "Tabel Specificații – Acțiuni CFD, ETF CFD"),  # i18n: date
    DocSpec("stock_swaps", "Tabela ratelor punctelor swap – Acțiuni CFD și ETF CFD"),  # i18n: date
    DocSpec("cfd_specs", "Tabel de specificații pentru CFD pe valute, mărfuri, indici și criptoactive"),  # i18n: date
    DocSpec("other_swaps",
            "Tabelul punctelor swap și finanțării peste noapte (valute, indici, mărfuri, cripto)"),  # i18n: date
)
DOC_BY_KEY = {d.key: d for d in XTB_DOCS}


@dataclass(frozen=True)
class FoundDoc:
    key: str
    file: str
    valid_from: dt.date | None
    pages: int


@dataclass(frozen=True)
class UploadResult:
    name: str
    key: str | None  # None = nerecunoscut
    message: str


def recognize_pdf(data: bytes) -> tuple[str | None, dt.date | None, int]:
    """(tipul documentului XTB după conținutul primelor pagini, data intrării în vigoare, numărul de pagini).

    Raises:
        WizardError: fișierul nu e un PDF lizibil.
    """
    import pdfplumber
    from brokers.importers.xtb_pdf import classify, document_date

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = len(pdf.pages)
            texts = [(pdf.pages[i].extract_text() or "") for i in range(min(2, pages))]
    except Exception as exc:  # noqa: BLE001 - orice PDF deteriorat / alt tip de fișier
        raise WizardError(t("wizard.recognize_pdf.fisierul_nu_e")) from exc
    kind = classify(texts[0] if texts else "")
    return kind, document_date("\n".join(texts)), pages


def _read_index(source: Path) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads((source / SOURCE_INDEX).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _free_name(folder: Path, name: str) -> Path:
    """``folder/name``, sau ``stem_2.pdf``, ``stem_3.pdf`` … dacă există deja: nimic nu se suprascrie."""
    target, n = folder / name, 1
    while target.exists():
        n += 1
        target = folder / f"{Path(name).stem}_{n}{Path(name).suffix}"
    return target


def _read_archive_index(source: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads((source / ARCHIVE_DIR / SOURCE_INDEX).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _to_archive(source: Path, file: Path, entry: Mapping[str, Any], reason: str,
                now: dt.datetime | None = None) -> Path:
    """MUTĂ ``file`` în ``source/arhiva/`` (același nume, sau cu sufix dacă e luat) și îl trece în
    ``arhiva/index.json`` cu motivul (``replaced`` = versiune nouă încărcată, ``duplicate`` = copie identică,
    ``older`` = versiune mai veche decât documentul curent). Nimic nu se șterge."""
    folder = source / ARCHIVE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = _free_name(folder, file.name)
    shutil.move(str(file), str(target))
    _record_archived(source, target, entry, reason, now)
    return target


def _record_archived(source: Path, target: Path, entry: Mapping[str, Any], reason: str,
                     now: dt.datetime | None = None) -> None:
    archive = _read_archive_index(source)
    archive.append({**{k: entry.get(k) for k in ("kind", "original", "valid_from", "pages", "sha256")},
                    "file": target.name, "reason": reason,
                    "archived_at": (now or dt.datetime.now()).isoformat(timespec="seconds")})
    _write_json(source / ARCHIVE_DIR / SOURCE_INDEX, archive)


def _current(source: Path, index: Mapping[str, Any], kind: str) -> dict[str, Any] | None:
    """Intrarea curentă a tipului ``kind`` din index, cu suma SHA-256 (calculată dacă lipsește); ``None`` dacă
    fișierul nu mai există."""
    entry = index.get(kind)
    if not isinstance(entry, Mapping) or not (source / str(entry.get("file", ""))).is_file():
        return None
    out = dict(entry)
    if not out.get("sha256"):
        out["sha256"] = _sha256_file(source / str(out["file"]))
    return out


def _date_of(entry: Mapping[str, Any] | None) -> dt.date | None:
    raw = entry.get("valid_from") if entry else None
    try:
        return dt.date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def store_uploads(uploads: Iterable[tuple[str, bytes]], profile_dir: Path,
                  now: dt.datetime | None = None) -> list[UploadResult]:
    """Salvează PDF-urile recunoscute în ``<profil>/source/`` și ține un index (tip, dată, pagini, SHA-256). Cele
    nerecunoscute nu se salvează. Dedublare după CONȚINUT (misiunea 12.4): aceeași versiune (aceeași sumă SHA-256)
    nu se copiază a doua oară — nici dacă e deja în ``source/`` sub alt nume (copiată de mână): fișierul existent
    devine documentul curent. O versiune nouă a aceluiași document mută versiunea veche în ``source/arhiva/``; una
    mai VECHE decât documentul curent (data intrării în vigoare) merge direct în arhivă, documentul curent rămâne."""
    source = Path(profile_dir) / SOURCE_DIR
    source.mkdir(parents=True, exist_ok=True)
    index = _read_index(source)
    top: dict[str, Path] = {}  # sha → fișier din source/ (calculat o dată, doar dacă e nevoie)
    archived = {e.get("sha256") for e in _read_archive_index(source)}
    out = []
    for name, data in uploads:
        try:
            kind, valid_from, pages = recognize_pdf(data)
        except WizardError as exc:
            out.append(UploadResult(name, None, str(exc)))
            continue
        if kind is None:
            out.append(UploadResult(name, None, t("wizard.store_uploads.nu_seamana_cu")))
            continue
        sha = hashlib.sha256(data).hexdigest()
        title = DOC_BY_KEY[kind].title
        date = t("wizard.store_uploads.in_vigoare_din", valid_from=valid_from) if valid_from else ""
        entry = {"kind": kind, "original": Path(name).name,
                 "valid_from": valid_from.isoformat() if valid_from else None, "pages": pages, "sha256": sha}
        current = _current(source, index, kind)
        if current is not None and current["sha256"] == sha:
            out.append(UploadResult(name, kind, t("wizard.store_uploads.same_version", title=title, date=date)))
            continue
        if not top:
            top = {_sha256_file(p): p for p in sorted(source.glob("*.pdf"))}
        cur_date = _date_of(current)
        if current is not None and valid_from is not None and cur_date is not None and valid_from < cur_date:
            if sha not in archived:  # versiunea mai veche: în arhivă (o singură dată), documentul curent rămâne
                held = top.pop(sha, None)
                if held is not None:
                    _to_archive(source, held, entry, "older", now)
                else:
                    (source / ARCHIVE_DIR).mkdir(parents=True, exist_ok=True)
                    target = _free_name(source / ARCHIVE_DIR, f"{kind}_{valid_from.isoformat()}.pdf")
                    target.write_bytes(data)
                    _record_archived(source, target, entry, "older", now)
                archived.add(sha)
            out.append(UploadResult(name, kind, t("wizard.store_uploads.older_version", title=title, date=date,
                                                  current=cur_date)))
            continue
        if current is not None:  # versiunea curentă → arhivă, înaintea celei noi
            old = source / str(current["file"])
            top.pop(current["sha256"], None)
            _to_archive(source, old, {"kind": kind, **current}, "replaced", now)
            archived.add(current["sha256"])
        held = top.get(sha)
        if held is not None:  # același conținut e deja în source/ (sub alt nume): nu se copiază a doua oară
            file = held.name
        else:
            target = _free_name(source, f"{kind}.pdf")
            target.write_bytes(data)
            top[sha] = target
            file = target.name
        index[kind] = {"file": file, "original": Path(name).name, "valid_from": entry["valid_from"],
                       "pages": pages, "sha256": sha}
        key = "wizard.store_uploads.recunoscut_new_version" if current is not None else "wizard.store_uploads.recunoscut"
        out.append(UploadResult(name, kind, t(key, title=title, date=date)))
    _write_json(source / SOURCE_INDEX, index)
    return out


# --------------------------------------------------------------------------- #
# Curățarea documentelor sursă (tools/cleanup_xtb_sources.py)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SourceMove:
    """Un PDF din ``source/`` care ar trebui mutat în ``source/arhiva/`` (sau doar semnalat, ``move=False``)."""

    file: str
    reason: str  # duplicate / older / newer / unknown
    kind: str | None
    same_as: str | None  # documentul curent cu același conținut sau de același tip
    move: bool


def plan_source_cleanup(profile_dir: Path) -> list[SourceMove]:
    """Ce PDF-uri din ``<profil>/source/`` (doar nivelul de sus; arhiva nu se atinge) NU sunt documentul curent al
    indexului: copiile identice (după SHA-256) ale unui document curent sau ale altui fișier → mutate; versiunile
    altui document recunoscut (după conținut) → mutate dacă sunt mai vechi sau din aceeași zi, doar semnalate dacă
    sunt mai noi (le încarci în asistent); nerecunoscute → doar semnalate. Fără index: doar copiile identice."""
    source = Path(profile_dir) / SOURCE_DIR
    index = _read_index(source)
    current = {k: c for k in DOC_BY_KEY if (c := _current(source, index, k)) is not None}
    by_sha = {c["sha256"]: str(c["file"]) for c in current.values()}
    in_index = set(by_sha.values())
    out = []
    for path in sorted(source.glob("*.pdf")):
        if path.name in in_index:
            continue
        sha = _sha256_file(path)
        if sha in by_sha:
            kind = next((k for k, c in current.items() if c["sha256"] == sha), None)
            out.append(SourceMove(path.name, "duplicate", kind, by_sha[sha], True))
            continue
        by_sha[sha] = path.name  # al doilea fișier cu același conținut e o copie a acestuia
        if not current:
            continue
        try:
            kind, valid_from, _ = recognize_pdf(path.read_bytes())
        except WizardError:
            kind, valid_from = None, None
        cur = current.get(kind) if kind else None
        if cur is None:
            out.append(SourceMove(path.name, "unknown", kind, None, False))
            continue
        cur_date = _date_of(cur)
        newer = valid_from is not None and cur_date is not None and valid_from > cur_date
        out.append(SourceMove(path.name, "newer" if newer else "older", kind, str(cur["file"]), not newer))
    return out


def apply_source_cleanup(profile_dir: Path, moves: Sequence[SourceMove],
                         now: dt.datetime | None = None) -> list[Path]:
    """Mută în ``source/arhiva/`` fișierele cu ``move=True`` (nu șterge nimic); întoarce noile căi."""
    source = Path(profile_dir) / SOURCE_DIR
    out = []
    for m in moves:
        path = source / m.file
        if m.move and path.is_file():
            entry = {"kind": m.kind, "original": m.file, "sha256": _sha256_file(path)}
            out.append(_to_archive(source, path, entry, m.reason, now))
    return out


def documents_found(profile_dir: Path) -> dict[str, FoundDoc]:
    """Documentele recunoscute din ``source/`` (după index; fișierele șterse între timp nu se numără)."""
    source = Path(profile_dir) / SOURCE_DIR
    out = {}
    for key, entry in _read_index(source).items():
        if key in DOC_BY_KEY and (source / str(entry.get("file", ""))).is_file():
            vf = entry.get("valid_from")
            out[key] = FoundDoc(key, str(entry["file"]), dt.date.fromisoformat(vf) if vf else None,
                                int(entry.get("pages") or 0))
    return out


def missing_documents(found: Mapping[str, FoundDoc]) -> list[DocSpec]:
    return [d for d in XTB_DOCS if d.key not in found]


# --------------------------------------------------------------------------- #
# Verificarea (import + brokers.check)
# --------------------------------------------------------------------------- #
@dataclass
class ProfileSummary:
    """Rezumatul curat al pasului „Verifică”."""

    name: str
    display_name: str
    account_currency: str
    documents: list[tuple[str, str, str]]  # (titlu, în vigoare din, preluat la)
    instruments: int
    by_category: list[tuple[str, int]]
    markup: str
    swap_basis: str
    missing_docs: list[DocSpec] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    swap_missing: int = 0  # CFD-uri pe acțiuni / ETF fără swap în documente (finanțare 0 pentru ele)
    #: Valorile confirmate de tine pe care documentele le dau acum și ele (:func:`document_overlaps`, misiunea 12.4).
    overlaps: list[Any] = field(default_factory=list)
    #: Secțiunile din ``platform.toml`` păstrate la reimport (:func:`kept_sections`).
    kept: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        cats = ", ".join(t("wizard.lines.category", category=c, n=n) for c, n in self.by_category)
        return [t("wizard.lines.instruments", n=self.instruments) + (f" ({cats})" if self.by_category else ""),
                t("wizard.lines.markup", markup=self.markup),
                t("wizard.lines.swap_basis", basis=self.swap_basis),
                t("wizard.lines.currency", currency=self.account_currency)]


#: Categoriile acțiunilor / ETF-urilor din tabelul instrumentelor (valori din fișier, nu text de interfață).
_STOCK_CATEGORIES = ("acțiuni", "etf")  # i18n: date


def summarize_profile(profile: BrokerProfile, found: Mapping[str, FoundDoc] | None = None,
                      problems: Sequence[str] = ()) -> ProfileSummary:
    """Rezumatul unui profil încărcat (XTB după import sau alt broker)."""
    from collections import Counter
    from statistics import median

    from brokers.check import missing_fields

    docs = [(d.title or d.key, i18n.date(d.valid_from) if d.valid_from else t("wizard.summary.no_date"),
             i18n.date(d.retrieved_at) if d.retrieved_at else "—") for d in profile.documents.values()]
    # misiunea 20: la datele incluse, documentele presetului nu „lipsesc” (nu se cer PDF-uri)
    specs = profile.instruments
    cats = Counter(s.category or s.kind for s in specs)
    floors = Counter(s.spread_floor_pct for s in specs if s.category in _STOCK_CATEGORIES and s.spread_floor_pct)
    markup = (t("wizard.summary.markup", pct=floors.most_common(1)[0][0] * 100, n=floors.most_common(1)[0][1])
              if floors else t("wizard.summary.markup_unknown"))
    swaps = [s.swap_long_daily_pct for s in specs if s.category in _STOCK_CATEGORIES and s.swap_long_daily_pct]
    days = profile.swap_days_per_year
    if swaps:
        m = median(swaps)
        basis = t("wizard.summary.swap_basis", days=days, daily=m * 100, yearly=m * days * 100)
    else:
        basis = t("wizard.summary.no_swaps")
    fields = [t("wizard.summary.field_missing", label=label, n=n) for label, n, _ in missing_fields(specs) if n]
    missing = missing_documents(found) if found is not None else []
    no_swap = sum(1 for s in specs if s.kind == "cfd" and s.category in _STOCK_CATEGORIES
                  and s.swap_long_daily_pct is None)
    return ProfileSummary(profile.name, profile.display_name, profile.account_currency, docs, len(specs),
                          sorted(cats.items(), key=lambda x: -x[1]), markup, basis, missing, fields, list(problems),
                          no_swap)


def import_xtb(brokers_dir: Path, currency: str = SUPPORTED_CURRENCY, name: str = XTB_PROFILE) -> ProfileSummary:
    """Importă documentele din ``<brokers_dir>/<name>/source/`` (``xtb_pdf``), scrie profilul, îl verifică
    (``load_broker`` + ``brokers.check``) și întoarce rezumatul.

    Raises:
        WizardError: niciun document, niciun rând citit sau profilul nu se poate încărca (mesaj simplu).
    """
    from brokers.check import CHECK_FILE, check
    from brokers.importers.xtb_pdf import run_import, write_import

    profile_dir = Path(brokers_dir) / name
    found = documents_found(profile_dir)
    if not found:
        raise WizardError(t("wizard.import_xtb.nu_ai_incarcat"))
    pdfs = [profile_dir / SOURCE_DIR / f.file for f in found.values()]
    try:
        result = run_import(pdfs, check_currency(currency))
    except Exception as exc:  # noqa: BLE001 - mesaj simplu, detaliile în jurnal
        raise WizardError(t("wizard.import_xtb.documentele_nu_au")) \
            from exc
    problems = list(result.problems)
    for rep in result.reports:
        if rep.parsed == 0:
            problems.append(t("wizard.import_xtb.din_nu_am", title=DOC_BY_KEY[rep.key].title))
        elif rep.unparsed:
            problems.append(t("wizard.import_xtb.randuri_necitite_lista", title=DOC_BY_KEY[rep.key].title,
                              unparsed=len(rep.unparsed)))
    if not result.specs and not any(r.key == "fees" for r in result.reports):
        raise WizardError(t("wizard.import_xtb.nu_am_putut"))
    write_import(result, profile_dir, [p.name for p in pdfs])  # platform.toml nu se atinge
    overlaps = document_overlaps(profile_dir)
    try:  # cu valori în ambele fișiere: profilul fără confirmări, până decizi (use_document_values)
        profile = load_broker(name, brokers_dir, include_platform=not overlaps)
    except BrokerError as exc:
        raise WizardError(t("wizard.import_xtb.profilul_importat_nu") + "; ".join(exc.problems[:3])) from exc
    today = clock.today()
    (profile_dir / CHECK_FILE).write_text(check(profile, today, 90), encoding="utf-8")
    summary = summarize_profile(profile, found, problems)
    summary.overlaps = overlaps
    summary.kept = kept_sections(profile_dir)
    return summary


def check_other(brokers_dir: Path, name: str) -> ProfileSummary:
    """Rezumatul unui profil de alt broker (creat la pasul „Costuri”)."""
    try:
        profile = load_broker(name, brokers_dir)
    except BrokerError as exc:
        raise WizardError(t("wizard.check_other.profilul_nu_trece") + "; ".join(exc.problems[:3])) from exc
    return summarize_profile(profile)


def store_instruments_csv(data: bytes, profile_dir: Path, brokers_dir: Path, name: str) -> int:
    """Tabelul instrumentelor pentru alt broker (formatul ``instruments.csv`` al programului; alte formate:
    ``docs/importator.md``). Se verifică întreg; la o problemă, tabelul vechi rămâne.

    Raises:
        WizardError: tabelul nu e în formatul așteptat (primele probleme, cu rândul și coloana).
    """
    target = Path(profile_dir) / INSTRUMENTS_FILE
    backup = target.read_bytes() if target.is_file() else None
    target.write_bytes(data)
    try:
        return len(load_broker(name, brokers_dir).instruments)
    except BrokerError as exc:
        if backup is None:
            target.unlink()
        else:
            target.write_bytes(backup)
        # misiunea 19: problemele cu numele fișierului, nu cu calea întreagă (care conține numele utilizatorului și se
        # repeta pe fiecare rând în mesajul din asistent)
        problems = [p.replace(str(target), INSTRUMENTS_FILE) for p in exc.problems[:3]]
        raise WizardError(t("wizard.store_instruments.tabelul_nu_e") + "; ".join(problems)) from exc


# --------------------------------------------------------------------------- #
# Confirmarea din cont
# --------------------------------------------------------------------------- #
def leverage_from_order(margin: float, contract_value: float) -> float:
    """Levierul dintr-un ordin de test: valoarea contractului / marja cerută (ex. 207,08 / 41,41 = 5,0).

    Raises:
        WizardError: valori lipsă sau imposibile.
    """
    if not margin or not contract_value or margin <= 0 or contract_value <= 0:
        raise WizardError(t("wizard.leverage_from_order.introdu_marja_ceruta"))
    if margin > contract_value:
        raise WizardError(t("wizard.leverage_from_order.marja_nu_poate"))
    return contract_value / margin


@dataclass(frozen=True)
class AccountValues:
    leverage_cfd: float | None
    warning_pct: float | None  # avertizarea de marjă, în procente (ex. 130)
    closeout_pct: float | None  # închiderea forțată, în procente (ex. 50)
    monthly_turnover: float | None  # rulajul la acțiuni reale de la începutul lunii (moneda contului)
    checked: bool
    #: Misiunea 21: ``False`` când marjele vin din tabelul de marje al presetului (levierul nu se mai cere; fără
    #: valoare, cheia ``leverage_cfd`` nu se scrie în ``platform.toml``).
    leverage_required: bool = True

    def problems(self) -> list[str]:
        out = []
        if self.leverage_cfd is None:
            if self.leverage_required:
                out.append(t("wizard.problems.levierul_la_cfd"))
        elif not 1 <= self.leverage_cfd <= 100:
            out.append(t("wizard.problems.levierul_trebuie_sa"))
        if self.warning_pct is None:
            out.append(t("wizard.problems.pragul_de_avertizare"))
        if self.closeout_pct is None:
            out.append(t("wizard.problems.pragul_de_inchidere"))
        if self.closeout_pct is not None and not 0 < self.closeout_pct <= 100:
            out.append(t("wizard.problems.pragul_de_inchidere_2"))
        if self.warning_pct is not None and self.closeout_pct is not None and self.warning_pct <= self.closeout_pct:
            out.append(t("wizard.problems.avertizarea_trebuie_sa"))
        if self.monthly_turnover is None or self.monthly_turnover < 0:
            out.append(t("wizard.problems.rulajul_de_luna"))
        if not self.checked:
            out.append(t("wizard.problems.bifeaza_am_verificat"))
        return out

    def fractions(self) -> dict[str, float | None]:
        """Valorile în unitățile din ``platform.toml`` (pragurile ca fracții: 130 → 1,3)."""
        return {"leverage_cfd": None if self.leverage_cfd is None else float(self.leverage_cfd),
                "margin_warning_level": None if self.warning_pct is None else float(self.warning_pct) / 100,
                "margin_closeout_level": None if self.closeout_pct is None else float(self.closeout_pct) / 100}


def read_platform(profile_dir: Path) -> dict[str, Any]:
    """``platform.toml`` ca date (gol dacă lipsește).

    Raises:
        WizardError: fișierul există, dar nu se poate citi (nu se scrie peste el).
    """
    path = Path(profile_dir) / PLATFORM_FILE
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise WizardError(t("wizard.platform.unreadable", file=PLATFORM_FILE, exc=exc)) from exc


def existing_leverage(profile_dir: Path) -> float | None:
    """Levierul CFD confirmat deja în ``platform.toml`` (``None`` = neconfirmat). Cu marjele din preset (misiunea 21)
    are în continuare prioritate față de tabelul de marje, până îl scoți din asistent.

    Raises:
        WizardError: ``platform.toml`` există, dar nu se poate citi.
    """
    return _float_or_none((read_platform(profile_dir).get("confirmed") or {}).get("leverage_cfd"))


def backup_platform(profile_dir: Path, today: dt.date | None = None) -> Path | None:
    """Copia ``platform.toml.bak-AAAAMMZZ`` (a doua din aceeași zi: ``…-2`` …; nimic nu se suprascrie) înaintea
    oricărei scrieri. ``None`` dacă nu există încă ``platform.toml``."""
    path = Path(profile_dir) / PLATFORM_FILE
    if not path.is_file():
        return None
    name = PLATFORM_BACKUP.format(date=today or dt.date.today())
    target, n = path.parent / name, 1
    while target.exists():
        n += 1
        target = path.parent / f"{name}-{n}"
    shutil.copy2(path, target)
    return target


@dataclass(frozen=True)
class ConfirmRow:
    """Un rând din tabelul „din documente / confirmat acum / introdus acum” al pasului „Confirmă din contul tău”."""

    key: str
    label: str
    document: float | None  # valoarea din documentele brokerului (``profile.toml``); None = nu apare
    existing: float | None  # valoarea confirmată deja (``platform.toml``)
    new: float | None  # valoarea introdusă acum

    @property
    def changed(self) -> bool:
        """O valoare confirmată deja care s-ar schimba: cere confirmare explicită."""
        return self.existing is not None and (self.new is None or not math.isclose(self.existing, self.new,
                                                                                  rel_tol=1e-9, abs_tol=1e-12))

    def text(self, value: float | None) -> str:
        if value is None:
            return "—"
        return f"{num(value, 'g')}×" if self.key == "leverage_cfd" else pct(value, 0)


def confirm_labels() -> dict[str, str]:
    return {k: t(f"wizard.confirm_field.{k}") for k in CONFIRMED_KEYS}


def confirmation_rows(profile_dir: Path, values: AccountValues) -> list[ConfirmRow]:
    """Valorile din documente (``profile.toml``) lângă cele confirmate deja (``platform.toml``) și cele introduse
    acum. Avertizarea de marjă nu apare în documentele niciunui broker (doar în platformă)."""
    head = _profile_toml(profile_dir)
    docs = {"leverage_cfd": _float_or_none((head.get("leverage") or {}).get("cfd")),
            "margin_warning_level": None,
            "margin_closeout_level": _float_or_none((head.get("profile") or {}).get("closeout_level"))}
    existing = read_platform(profile_dir).get("confirmed") or {}
    new = values.fractions()
    labels = confirm_labels()
    return [ConfirmRow(k, labels[k], docs[k], _float_or_none(existing.get(k)), new[k]) for k in CONFIRMED_KEYS]


def _float_or_none(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _profile_toml(profile_dir: Path) -> dict[str, Any]:
    try:
        with open(Path(profile_dir) / PROFILE_FILE, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def kept_sections(profile_dir: Path) -> list[str]:
    """Secțiunile din ``platform.toml`` pe care confirmarea le păstrează neatinse (ex. ``dividend_withholding_shares``
    cu țările, ``labels.en``) — afișate în asistent ca să se vadă că nu se pierd."""
    data = read_platform(profile_dir)
    out = []
    for name, value in data.items():
        if name == "confirmed" or not isinstance(value, Mapping):
            continue
        sub = [k for k, v in value.items() if isinstance(v, Mapping)]
        out.append(f"[{name}] " + ", ".join(sub) if sub and name != "labels" else
                   ", ".join(f"[{name}.{k}]" for k in sub) if sub else f"[{name}]")
    return out


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return json.dumps(str(value), ensure_ascii=False)  # șir TOML de bază (aceleași secvențe de evadare ca JSON)


def _split_sections(text: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Textul TOML: (rândurile dinaintea primei secțiuni, [(antetul secțiunii, rândurile ei)]) — pentru a păstra
    secțiunile și comentariile neatinse, exact cum le-a scris utilizatorul."""
    pre: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        m = re.match(r"\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$", line)
        if m:
            sections.append((m.group(1), [line]))
        elif sections:
            sections[-1][1].append(line)
        else:
            pre.append(line)
    return pre, sections


def write_confirmation(profile_dir: Path, values: AccountValues, today: dt.date | None = None,
                       accepted: Iterable[str] = ()) -> Path:
    """Scrie valorile confirmate în ``platform.toml`` (``[confirmed]``). Misiunea 12.4: celelalte secțiuni
    (reținerea pe dividend ``[dividend_withholding_shares]``, ``[labels.en]`` …) și cheile necunoscute pasului
    (``notes``) rămân EXACT cum erau; o valoare confirmată deja nu se schimbă fără confirmare explicită (cheia ei în
    ``accepted``, vezi :func:`confirmation_rows`); înainte de scriere, copia ``platform.toml.bak-AAAAMMZZ``.

    Raises:
        WizardError: valorile nu trec (:meth:`AccountValues.problems`), o schimbare neconfirmată, ``platform.toml``
            existent nu se poate citi sau rezultatul nu ar fi valid (atunci nu se scrie nimic).
    """
    problems = values.problems()
    if problems:
        raise WizardError(" ".join(problems))
    profile_dir = Path(profile_dir)
    today = today or clock.today()
    rows = confirmation_rows(profile_dir, values)
    pending = [r for r in rows if r.changed and r.key not in set(accepted)]
    if pending:
        raise WizardError(t("wizard.confirmation.unconfirmed_changes", fields=", ".join(
            t("wizard.confirmation.change", label=r.label, old=r.text(r.existing), new=r.text(r.new))
            for r in pending)))
    path = profile_dir / PLATFORM_FILE
    existing = read_platform(profile_dir)
    old_text = path.read_text(encoding="utf-8") if path.is_file() else ""
    pre, sections = _split_sections(old_text)
    managed = {"source", "date", *CONFIRMED_KEYS}
    extra = {k: v for k, v in (existing.get("confirmed") or {}).items() if k not in managed}
    new = values.fractions()
    # misiunea 41 (F2): o valoare stabilă, nu propoziția tradusă (textul se face la afișare: ``broker.source_text``)
    confirmed = ["[confirmed]", f"source = {_toml_value(CONFIRM_SOURCE_CODE)}", f"date = {today.isoformat()}",
                 *(f"{k} = {new[k]!r}" for k in ("leverage_cfd", "margin_closeout_level", "margin_warning_level")
                   if new[k] is not None),  # misiunea 21: fără levier (marjele din preset) = fără cheie
                 *(f"{k} = {_toml_value(v)}" for k, v in extra.items())]
    header = pre or ["# " + t("wizard.confirmation.comment1"), "# " + t("wizard.confirmation.comment2")]
    body: list[str] = []
    placed = False
    for name, lines in sections:
        if name == "confirmed":
            body += confirmed + [""]
            placed = True
        else:
            body += lines
    if not placed:
        body = confirmed + ([""] if body else []) + body
    text = "\n".join(header + body).rstrip("\n") + "\n"
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:  # nu ar trebui să se întâmple: nu se scrie un fișier stricat
        raise WizardError(t("wizard.platform.unreadable", file=PLATFORM_FILE, exc=exc)) from exc
    lost = [k for k in existing if k not in parsed]
    if lost or any(parsed.get(k) != v for k, v in existing.items() if k != "confirmed"):
        raise WizardError(t("wizard.platform.would_lose", sections=", ".join(lost) or "?"))
    backup_platform(profile_dir, today)
    profile_dir.mkdir(parents=True, exist_ok=True)  # misiunea 20: cu presetul, brokers/xtb/ poate să nu existe încă
    path.write_text(text, encoding="utf-8")
    return path


@dataclass(frozen=True)
class Overlap:
    """O valoare dată acum de documentele brokerului (``profile.toml`` generat la import) pe care ai confirmat-o și tu
    în ``platform.toml``: programul nu alege singur (aceeași cheie în ambele = profil refuzat la încărcare)."""

    key: str  # leverage_cfd / margin_closeout_level / withholding:<ȚARĂ>
    label: str
    document: float
    existing: float

    def text(self, value: float) -> str:
        return f"{num(value, 'g')}×" if self.key == "leverage_cfd" else pct(value, 0)


def document_overlaps(profile_dir: Path) -> list[Overlap]:
    """Valorile din ``platform.toml`` pe care documentele importate le dau acum și ele (levierul CFD, închiderea
    forțată, reținerea pe dividend a unei țări) — afișate una lângă alta, fiecare cu decizia ta."""
    head = _profile_toml(profile_dir)
    data = read_platform(profile_dir)
    conf = data.get("confirmed") or {}
    labels = confirm_labels()
    out = []
    pairs = (("leverage_cfd", (head.get("leverage") or {}).get("cfd")),
             ("margin_closeout_level", (head.get("profile") or {}).get("closeout_level")))
    for key, doc in pairs:
        d, e = _float_or_none(doc), _float_or_none(conf.get(key))
        if d is not None and e is not None:
            out.append(Overlap(key, labels[key], d, e))
    documented = (head.get("dividends") or {}).get("shares_examples") or {}
    for country, entry in sorted((data.get("dividend_withholding_shares") or {}).items()):
        d = _float_or_none(documented.get(country) if isinstance(documented, Mapping) else None)
        e = _float_or_none(entry.get("rate") if isinstance(entry, Mapping) else None)
        if d is not None and e is not None:
            out.append(Overlap(f"withholding:{country}", t("wizard.confirm_field.withholding", country=country), d, e))
    return out


def use_document_values(profile_dir: Path, keys: Iterable[str], today: dt.date | None = None) -> Path | None:
    """Pentru fiecare cheie aleasă (din :func:`document_overlaps`), valoarea din documente înlocuiește confirmarea
    ta: cheia (sau țara) iese din ``platform.toml``, după copia ``.bak``; restul fișierului rămâne cum era. Ce nu
    alegi rămâne neschimbat (și profilul rămâne refuzat până decizi)."""
    keys = set(keys)
    if not keys:
        return None
    profile_dir = Path(profile_dir)
    path = profile_dir / PLATFORM_FILE
    pre, sections = _split_sections(path.read_text(encoding="utf-8"))
    body: list[str] = []
    for name, lines in sections:
        if name == "confirmed":
            lines = [ln for ln in lines if not any(re.match(rf"\s*{k}\s*=", ln) for k in keys)]
        elif name.startswith("dividend_withholding_shares"):
            country = name.split(".", 1)[1].strip().strip('"') if "." in name else None
            if country and f"withholding:{country}" in keys:
                continue
            if country is None:
                lines = [lines[0]] + [ln for ln in lines[1:]
                                      if not any(re.match(rf"\s*\"?{k.split(':', 1)[1]}\"?\s*=", ln)
                                                 for k in keys if k.startswith("withholding:"))]
        body += lines
    text = "\n".join(pre + body).rstrip("\n") + "\n"
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise WizardError(t("wizard.platform.unreadable", file=PLATFORM_FILE, exc=exc)) from exc
    backup_platform(profile_dir, today)
    path.write_text(text, encoding="utf-8")
    return path


def commission_text(profile: BrokerProfile, kind: str = "shares") -> str:
    rule = profile.commission.get(kind)
    return rule.describe() if rule is not None else t("wizard.commission_text.nu_e_in")


# --------------------------------------------------------------------------- #
# Vârsta profilului
# --------------------------------------------------------------------------- #
def profile_age_days(profile: BrokerProfile, today: dt.date | None = None) -> int | None:
    ref = profile.retrieved_at or profile.valid_from
    return None if ref is None else ((today or clock.today()) - ref).days


def age_notice(profile: BrokerProfile, shown: Sequence[str], today: dt.date | None = None
               ) -> tuple[str, str, str] | None:
    """``(cheia, „avertisment”/„sever”, textul)`` dacă profilul a trecut de 30 / 90 de zile și avertismentul acela nu
    a fost arătat încă (``shown``); altfel ``None``.

    Misiunea 20: doar cu datele incluse (preset, fără import) contează data documentelor presetului, cu pragurile din
    ``preset.toml``: ``„nota”`` (discretă) / ``„avertisment”``."""
    if profile.preset is not None and not profile.has_import:
        found = preset_age(profile.preset, today)
        if found is None:
            return None
        level = {"note": "nota", "warn": "avertisment"}[found[0]]
        key = f"{profile.name}:preset:{profile.preset.effective_from}:{level}"
        return None if key in shown else (key, level, found[1])
    days = profile_age_days(profile, today)
    if days is None or days <= AGE_WARN_DAYS:
        return None
    level = "sever" if days > AGE_SEVERE_DAYS else "avertisment"
    key = f"{profile.name}:{profile.retrieved_at or profile.valid_from}:{level}"
    if key in shown:
        return None
    if level == "sever":
        text = (t("wizard.age_notice.datele_de_cost", display_name=profile.display_name, days=days,
                  age_severe_days=AGE_SEVERE_DAYS))
    else:
        text = (t("wizard.age_notice.datele_de_cost_2", display_name=profile.display_name, days=days))
    return key, level, text


# --------------------------------------------------------------------------- #
# Profil primit de la altcineva (pilot)
# --------------------------------------------------------------------------- #
ARCHIVE_FORMAT = "quant_risk-profil-broker"
ARCHIVE_MANIFEST = "quant_risk_profile.json"
#: Fișierele care pot călători într-o arhivă de profil (fără platform.toml: valorile din cont sunt ale fiecăruia;
#: fără PDF-urile brokerului).
ARCHIVE_FILES = (PROFILE_FILE, INSTRUMENTS_FILE)
MAX_ARCHIVE_FILE = 20 * 1024 * 1024
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")


def export_profile(profile_dir: Path, today: dt.date | None = None) -> bytes:
    """Arhiva unui profil pentru alt tester: ``profile.toml`` + ``instruments.csv`` + manifestul cu sume SHA-256.
    Fără ``platform.toml`` (levierul și pragurile tale), fără PDF-uri, fără istoric."""
    from version import __version__

    profile_dir = Path(profile_dir)
    files = {n: (profile_dir / n).read_bytes() for n in ARCHIVE_FILES if (profile_dir / n).is_file()}
    if PROFILE_FILE not in files:
        raise WizardError(t("wizard.export_profile.profilul_din_nu", name=profile_dir.name,
                            profile_file=PROFILE_FILE))
    manifest = {"format": ARCHIVE_FORMAT, "schema": 1, "name": profile_dir.name, "program": __version__,
                "exported": (today or dt.date.today()).isoformat(),
                "files": {n: hashlib.sha256(d).hexdigest() for n, d in files.items()}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(ARCHIVE_MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


def import_profile_archive(data: bytes, brokers_dir: Path, replace_existing: bool = False,
                           today: dt.date | None = None) -> str:
    """Importă o arhivă de profil (:func:`export_profile`): verifică structura și sumele, scrie profilul cu semnul
    „primit de la altcineva” (``received.json``) și îl verifică. Întoarce numele profilului.

    Raises:
        WizardError: arhivă invalidă (structură, sume, nume, profil existent) sau profilul nu trece verificarea.
    """
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise WizardError(t("wizard.import_profile.fisierul_nu_e")) from exc
    with z:
        names = z.namelist()
        if ARCHIVE_MANIFEST not in names:
            raise WizardError(t("wizard.import_profile.arhiva_nu_are"))
        extra = [n for n in names if n not in (ARCHIVE_MANIFEST, *ARCHIVE_FILES)]
        if extra:
            raise WizardError(t("wizard.import_profile.arhiva_contine_fisiere") + ", ".join(extra[:5]) + ".")
        for info in z.infolist():
            if info.file_size > MAX_ARCHIVE_FILE:
                raise WizardError(t("wizard.import_profile.e_prea_mare", filename=info.filename))
        try:
            manifest = json.loads(z.read(ARCHIVE_MANIFEST).decode("utf-8"))
        except ValueError as exc:
            raise WizardError(t("wizard.import_profile.manifestul_arhivei_nu")) from exc
        if not isinstance(manifest, dict) or manifest.get("format") != ARCHIVE_FORMAT:
            raise WizardError(t("wizard.import_profile.arhiva_nu_e"))
        name = str(manifest.get("name", ""))
        if not NAME_RE.match(name):
            raise WizardError(t("wizard.import_profile.numele_profilului_din", name=name))
        sums = manifest.get("files") or {}
        if set(sums) != {n for n in names if n != ARCHIVE_MANIFEST} or PROFILE_FILE not in sums:
            raise WizardError(t("wizard.import_profile.lista_fisierelor_din"))
        files = {}
        for n, expected in sums.items():
            content = z.read(n)
            if hashlib.sha256(content).hexdigest() != expected:
                raise WizardError(t("wizard.import_profile.suma_de_control", n=n))
            files[n] = content
    target = Path(brokers_dir) / name
    if target.exists() and not replace_existing:
        raise WizardError(t("wizard.import_profile.exista_deja_un", name=name))
    staging = Path(brokers_dir) / f"_import_{name}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for n, content in files.items():
        (staging / n).write_bytes(content)
    received = {"received": True, "date": (today or dt.date.today()).isoformat(),
                "exported": manifest.get("exported"), "program": manifest.get("program")}
    (staging / RECEIVED_FILE).write_text(json.dumps(received, indent=2) + "\n", encoding="utf-8")
    try:
        load_broker(staging.name, brokers_dir)
    except BrokerError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise WizardError(t("wizard.import_profile.profilul_din_arhiva") + "; ".join(exc.problems[:3])) from exc
    if target.exists():  # misiunea 12.4: profilul vechi nu se șterge (confirmările tale, documentele, istoricul)
        kept = Path(brokers_dir) / f"_replaced_{name}_{dt.datetime.now():%Y%m%d_%H%M%S}"
        target.rename(kept)
        if (kept / PLATFORM_FILE).is_file():  # confirmările tale trec în profilul nou (le revezi la „Confirmă”)
            shutil.copy2(kept / PLATFORM_FILE, staging / PLATFORM_FILE)
            try:
                load_broker(staging.name, brokers_dir)
            except BrokerError:  # nu se potrivesc cu profilul primit: rămân doar în copia veche
                (staging / PLATFORM_FILE).unlink()
    staging.rename(target)
    return name


def step_labels() -> dict:
    """STEP_LABELS (în limba curentă)."""
    return {
        'quick': t("wizard.step_labels.quick"),
        'broker': t("wizard.step_labels.broker"),
        'currency': t("wizard.step_labels.currency"),
        'source': t("wizard.step_labels.source"),
        'documents': t("wizard.step_labels.documents"),
        'costs': t("wizard.step_labels.costs"),
        'check': t("wizard.step_labels.check"),
        'confirm': t("wizard.step_labels.confirm"),
        'done': t("wizard.step_labels.done"),
    }


def choice_labels() -> dict:
    """CHOICE_LABELS (în limba curentă)."""
    return {
        'xtb': t("wizard.choice_labels.xtb"),
        'other': t("wizard.choice_labels.other"),
        'demo': t("wizard.choice_labels.demo"),
    }


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "NON_EUR_MESSAGE": "wizard.non_eur_message",
    "STEP_LABELS": step_labels,
    "CHOICE_LABELS": choice_labels,
    # CONFIRM_SOURCE: Textul sursei confirmării (misiunea 41: în ``platform.toml`` se scrie codul ``app:account_wizard``)
    "CONFIRM_SOURCE": "wizard.confirm_source",
    # WHERE_TO_FIND: Unde găsești documentele (în fișierele locale nu există adresele oficiale: nu se inventează)
    "WHERE_TO_FIND": "wizard.where_to_find",
})


__all__ = ["AccountValues", "age_notice", "AGE_SEVERE_DAYS", "AGE_WARN_DAYS", "check_other", "choice_labels",
           "CURRENCIES", "DOC_BY_KEY", "documents_found", "export_profile", "FLOWS", "import_profile_archive",
           "import_xtb", "leverage_from_order", "load_state", "missing_documents", "profile_age_days",
           "ProfileSummary", "recognize_pdf", "save_state", "step_bar", "step_labels", "store_instruments_csv",
           "store_uploads", "summarize_profile", "WizardError", "WizardState", "write_confirmation", "XTB_DOCS",
           "ARCHIVE_DIR", "ConfirmRow", "Overlap", "SourceMove", "apply_source_cleanup", "backup_platform",
           "confirmation_rows", "document_overlaps", "kept_sections", "plan_source_cleanup", "read_platform",
           "use_document_values", "existing_leverage", "preset_has_margins"]
