"""datahome.py — folderul de date al utilizatorului, separat de cod (misiunea 7.4, etapa 2).

Un singur folder (variabila :data:`HOME_ENV`; ``START_AICI.bat`` îl pune la ``data/`` lângă folderul ``program/``)
ține tot ce scrie programul: profilele de broker, cache-ul de prețuri, lista și jurnalul analizelor (SQLite),
rulările, rapoartele, jurnalul programului (``logs/``, inclusiv ``install.log``), pachetele de feedback și
``instrument.toml``. Codul doar se citește: o versiune nouă dezarhivată lângă cea veche nu atinge datele, iar
:func:`find_previous` / :func:`copy_previous` aduc datele versiunii anterioare, cu confirmarea utilizatorului.

Fără :data:`HOME_ENV` (rularea din repo, testele) căile rămân cele vechi, relative la folderul curent: :func:`apply_env`
nu face nimic. Liniile de comandă rulate din pachet (``program\\``, fără ``START_AICI.bat``) găsesc folderul de date
singure (:func:`init_cli`, misiunea 14): altfel scriau în ``program\\data`` și nu vedeau profilele din ``data\\brokers``.

Folderul are o versiune de schemă (:data:`SCHEMA_FILE`, :data:`SCHEMA_VERSION`) și un registru de migrări
(:data:`MIGRATIONS`, gol deocamdată: schelet pentru schimbările viitoare de format).

Doar biblioteca standard: ``tools/installer.py`` îl importă înainte ca pachetele să fie instalate.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, MutableMapping

from i18n import data_dir as i18n_data_dir, t

HOME_ENV = "QUANT_RISK_HOME"
SCHEMA_FILE = "quant_risk_data.json"
SCHEMA_VERSION = 1
#: Variabilele de mediu pe care programul le citea deja (``services.ENV_VARS``, ``run_archive``, ``console``,
#: ``tools/review_pack``) → locul lor în folderul de date (``.`` = folderul însuși: cache/, *.sqlite).
LAYOUT: dict[str, str] = {
    "QUANT_RISK_DATA_DIR": ".",
    "QUANT_RISK_REPORTS_DIR": "reports",
    "QUANT_RISK_INSTRUMENT_TOML": "instrument.toml",
    "QUANT_RISK_BROKERS_DIR": "brokers",
    "QUANT_RISK_RUNS_DIR": "runs",
    "QUANT_RISK_LOG_DIR": "logs",
    "QUANT_RISK_FEEDBACK_DIR": "feedback",
}
#: Subfolderele create la prima folosire.
SUBDIRS = ("brokers", "cache", "logs", "reports", "runs", "feedback")
#: Migrările schemei: ``{N: funcție(folder)}`` aduce datele de la versiunea N la N + 1. Gol: schema 1 e prima.
MIGRATIONS: dict[int, Callable[[Path], None]] = {}
#: Profilele de broker care vin cu programul (nu sunt date ale utilizatorului).
SHIPPED_BROKER_DIRS = ("_template", "example", "importers", "__pycache__")


class DataHomeError(RuntimeError):
    """Folderul de date nu poate fi folosit (schemă mai nouă decât programul, migrare eșuată)."""


def home(environ: Mapping[str, str] | None = None) -> Path | None:
    """Folderul de date din :data:`HOME_ENV` (``None`` = modul vechi, căi relative la folderul curent)."""
    value = (os.environ if environ is None else environ).get(HOME_ENV, "").strip()
    return Path(value) if value else None


def data_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Folderul de date implicit al CLI-urilor și al bibliotecii: ``QUANT_RISK_DATA_DIR``, altfel :data:`HOME_ENV`,
    altfel ``data/`` relativ la folderul curent (calea de dinainte). Testele îl mută într-un director temporar."""
    return i18n_data_dir(environ)


def cache_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Cache-ul de prețuri implicit (``--cache-dir``, ``DataManagerConfig``): ``<folderul de date>/cache``."""
    return data_dir(environ) / "cache"


def journal_db(environ: Mapping[str, str] | None = None) -> Path:
    """Jurnalul analizelor implicit (``--journal-db`` / ``--db``): ``<folderul de date>/journal.sqlite``."""
    return data_dir(environ) / "journal.sqlite"


def apply_env(environ: MutableMapping[str, str] | None = None, create: bool = True) -> Path | None:
    """Cu :data:`HOME_ENV` setat, pune variabilele din :data:`LAYOUT` spre folderul de date (doar pe cele nesetate:
    o variabilă dată explicit are prioritate) și pregătește folderul (:func:`ensure`). Fără el, nimic."""
    env = os.environ if environ is None else environ
    base = home(env)
    if base is None:
        return None
    base = base.resolve()
    for var, rel in LAYOUT.items():
        if not env.get(var):
            env[var] = str(base if rel == "." else base / rel)
    if create:
        ensure(base)
    return base


def package_home(code_dir: Path | None = None) -> Path | None:
    """Folderul de date al pachetului pentru testeri: ``<pachet>/data`` când codul e în ``<pachet>/program`` lângă
    ``START_AICI.bat`` (așezarea din ``tools/make_dist.py``); altfel ``None`` (repo, teste)."""
    code = (code_dir or Path(__file__).resolve().parent).resolve()
    if code.name == "program" and (code.parent / "START_AICI.bat").is_file():
        return code.parent / "data"
    return None


def init_cli(environ: MutableMapping[str, str] | None = None, code_dir: Path | None = None) -> Path | None:
    """La începutul fiecărei linii de comandă: în pachet, fără :data:`HOME_ENV`, folderul de date e cel al aplicației
    (:func:`package_home`) — aceleași profile, același cache, jurnal și aceleași rulări ca aplicația; apoi
    :func:`apply_env` fără să creeze nimic. În repo / teste (fără așezarea de pachet) nu face nimic."""
    env = os.environ if environ is None else environ
    if home(env) is None and (pkg := package_home(code_dir)) is not None:
        env[HOME_ENV] = str(pkg)
    return apply_env(env, create=False)


def brokers_dir() -> Path:
    """Profilele de broker implicite ale liniilor de comandă: ``QUANT_RISK_BROKERS_DIR``, altfel ``brokers/``."""
    return Path(os.environ.get("QUANT_RISK_BROKERS_DIR") or "brokers")


def reports_dir() -> Path:
    """Rapoartele implicite: ``QUANT_RISK_REPORTS_DIR``, altfel ``reports/``."""
    return Path(os.environ.get("QUANT_RISK_REPORTS_DIR") or "reports")


def read_schema(base: Path) -> int:
    """Versiunea schemei din :data:`SCHEMA_FILE` (0 = fișier lipsă: folder nou sau date dinainte de 0.9.2)."""
    try:
        data = json.loads((Path(base) / SCHEMA_FILE).read_text(encoding="utf-8"))
        return int(data.get("schema", 0))
    except (OSError, ValueError, AttributeError):
        return 0


def write_schema(base: Path, version: int = SCHEMA_VERSION) -> None:
    from version import __version__

    data = {"schema": version, "program": __version__, "updated": dt.datetime.now().isoformat(timespec="seconds")}
    (Path(base) / SCHEMA_FILE).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def migrate(base: Path, migrations: Mapping[int, Callable[[Path], None]] | None = None,
            target: int = SCHEMA_VERSION) -> list[int]:
    """Aplică migrările de la schema curentă până la ``target``; întoarce versiunile migrate.

    Raises:
        DataHomeError: datele sunt dintr-o versiune mai nouă a programului sau lipsește o migrare.
    """
    steps = MIGRATIONS if migrations is None else migrations
    current = max(read_schema(base), 1)  # 0 (fără fișier) = prima schemă: nimic de migrat
    if current > target:
        raise DataHomeError(t("datahome.migrate.datele_din_sunt", name=base.name, current=current, target=target))
    done = []
    while current < target:
        if current not in steps:
            raise DataHomeError(t("datahome.migrate.lipseste_migrarea_datelo", current=current, p1=current + 1))
        steps[current](Path(base))
        current += 1
        write_schema(base, current)
        done.append(current)
    return done


def ensure(base: Path) -> Path:
    """Creează folderul de date și subfolderele, scrie schema (la prima folosire) și aplică migrările."""
    base = Path(base)
    for sub in SUBDIRS:
        (base / sub).mkdir(parents=True, exist_ok=True)
    if read_schema(base) == 0:
        write_schema(base)
    else:
        migrate(base)
    return base


# --------------------------------------------------------------------------- #
# Datele versiunii anterioare
# --------------------------------------------------------------------------- #
#: Ce se copiază din formatul VECHI (0.9.0–0.9.1: datele lângă cod) → locul din folderul de date.
#: Al treilea element = eticheta (``item_label``: textul în limba curentă).
LEGACY_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("data/watchlist.sqlite", "watchlist.sqlite", "watchlist"),
    ("data/journal.sqlite", "journal.sqlite", "journal"),
    ("data/cache", "cache", "cache"),
    ("out/runs", "runs", "runs"),
    ("reports", "reports", "reports"),
    ("feedback", "feedback", "feedback"),
    ("instrument.toml", "instrument.toml", "instrument"),
)


def item_label(key: str) -> str:
    """„lista și setările”, „jurnalul analizelor” … în limba curentă."""
    return t(f"datahome.item.{key}")
#: Ce se copiază dintr-un folder de date (0.9.2+): totul, în afară de jurnalele programului, profilul browserului
#: ferestrei de aplicație (``browser``: cache-ul Edge / Chrome, refăcut la prima pornire) și starea pornirii curente
#: (``run``: PID-urile serverului, care nu au sens în altă versiune) — misiunea 25.
SKIP_IN_HOME = ("logs", "browser", "run")


@dataclass(frozen=True)
class PreviousData:
    """Datele unei versiuni anterioare găsite lângă versiunea curentă."""

    folder: Path  # folderul versiunii (cel cu START_AICI.bat sau, în formatul vechi, cu app.py)
    source: Path  # de unde se copiază (folderul de date sau, în formatul vechi, folderul codului)
    layout: str  # "date" (0.9.2+) sau "vechi" (0.9.0–0.9.1)
    version: str  # versiunea programului de acolo ("?" dacă nu se poate citi)
    contents: tuple[str, ...]  # ce s-ar copia, pe înțelesul utilizatorului

    def label(self) -> str:
        return t("datahome.label.versiunea_din_folderul", version=self.version, name=self.folder.name)


def _version_of(code_dir: Path) -> str:
    try:
        m = re.search(r'__version__\s*=\s*"([^"]+)"', (code_dir / "version.py").read_text(encoding="utf-8"))
        return m.group(1) if m else "?"
    except OSError:
        return "?"


def _broker_profiles(brokers: Path) -> list[str]:
    if not brokers.is_dir():
        return []
    return sorted(d.name for d in brokers.iterdir() if d.is_dir() and d.name not in SHIPPED_BROKER_DIRS
                  and not d.name.startswith("_") and (d / "profile.toml").is_file())


def _has_runs(runs: Path) -> bool:
    return runs.is_dir() and any(runs.iterdir())


def describe_home(base: Path) -> tuple[str, ...]:
    """Ce conține un folder de date (gol = nimic de copiat)."""
    out = []
    profiles = _broker_profiles(base / "brokers")
    if profiles:
        out.append(t("datahome.broker_profiles", profiles=", ".join(profiles)))
    for name, key in (("watchlist.sqlite", "watchlist"), ("journal.sqlite", "journal")):
        if (base / name).is_file():
            out.append(item_label(key))
    for name in ("cache", "runs", "reports", "feedback"):
        if _has_runs(base / name):
            out.append(item_label(name))
    if (base / "instrument.toml").is_file():
        out.append(item_label("instrument"))
    return tuple(out)


def describe_legacy(code_dir: Path) -> tuple[str, ...]:
    """Ce conține o instalare în formatul vechi (datele lângă cod)."""
    out = []
    profiles = _broker_profiles(code_dir / "brokers")
    if profiles:
        out.append(t("datahome.broker_profiles", profiles=", ".join(profiles)))
    for rel, _, key in LEGACY_ITEMS:
        p = code_dir / rel
        if p.is_file() or _has_runs(p):
            out.append(item_label(key))
    return tuple(out)


def _inspect(folder: Path) -> PreviousData | None:
    data, program = folder / "data", folder / "program"
    if (data / SCHEMA_FILE).is_file():
        contents = describe_home(data)
        version = _version_of(program) if program.is_dir() else "?"
        return PreviousData(folder, data, "date", version, contents) if contents else None
    if (folder / "app.py").is_file() and (folder / "version.py").is_file():
        contents = describe_legacy(folder)
        return PreviousData(folder, folder, "vechi", _version_of(folder), contents) if contents else None
    return None


def find_previous(app_root: Path, max_results: int = 5) -> list[PreviousData]:
    """Versiunile anterioare cu date, lângă folderul curent (``app_root`` = folderul cu ``START_AICI.bat``).

    Caută în folderele vecine și cu un nivel mai jos (Windows „Extrage tot” pune arhiva într-un folder cu numele ei:
    ``Descărcări/quant_risk_beta_0.9.1/quant_risk/``). Doar folderele al căror nume începe cu „quant_risk”; cele
    mai noi primele."""
    app_root = Path(app_root).resolve()
    seen: set[Path] = set()
    found: list[PreviousData] = []

    def candidates(parent: Path) -> list[Path]:
        try:
            return [d for d in parent.iterdir() if d.is_dir() and d.name.lower().startswith("quant_risk")]
        except OSError:
            return []

    groups = [candidates(app_root.parent)]
    if app_root.parent.name.lower().startswith("quant_risk"):
        groups.append(candidates(app_root.parent.parent))
    for group in groups:
        for d in group:
            for folder in [d, *candidates(d)]:
                folder = folder.resolve()
                if folder == app_root or folder in seen or folder == app_root.parent:
                    continue
                seen.add(folder)
                prev = _inspect(folder)
                if prev is not None:
                    found.append(prev)
    found.sort(key=lambda p: (p.source / ("watchlist.sqlite" if p.layout == "date" else "data/watchlist.sqlite"))
               .stat().st_mtime if (p.source / ("watchlist.sqlite" if p.layout == "date" else
                                                "data/watchlist.sqlite")).is_file() else 0.0, reverse=True)
    return found[:max_results]


def _copy(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    elif src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def copy_previous(prev: PreviousData, target: Path, confirmed: bool) -> list[str]:
    """Copiază datele versiunii anterioare în folderul de date ``target`` (fișierele existente cu același nume sunt
    înlocuite; sursa nu se schimbă). Întoarce ce s-a copiat.

    Raises:
        ValueError: fără confirmare, sau sursa e chiar folderul țintă.
    """
    if not confirmed:
        raise ValueError(t("datahome.copy_previous.copierea_datelor_cere"))
    target = Path(target)
    if prev.source.resolve() == target.resolve():
        raise ValueError(t("datahome.copy_previous.sursa_si_destinatia"))
    target.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    if prev.layout == "date":
        for item in sorted(prev.source.iterdir()):
            if item.name in SKIP_IN_HOME or item.name == SCHEMA_FILE:
                continue
            _copy(item, target / item.name)
            copied.append(item.name)
    else:
        for rel, dest, _ in LEGACY_ITEMS:
            src = prev.source / rel
            if src.exists():
                _copy(src, target / dest)
                copied.append(dest)
        for name in _broker_profiles(prev.source / "brokers"):
            _copy(prev.source / "brokers" / name, target / "brokers" / name)
            copied.append(f"brokers/{name}")
    ensure(target)
    return copied


__all__ = [
    "DataHomeError", "HOME_ENV", "LAYOUT", "MIGRATIONS", "PreviousData", "SCHEMA_FILE", "SCHEMA_VERSION",
    "brokers_dir", "init_cli", "package_home", "reports_dir",
    "apply_env", "copy_previous", "describe_home", "ensure", "find_previous", "home", "migrate", "read_schema",
    "write_schema",
]
