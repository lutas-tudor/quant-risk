"""tools/review_pack.py — pachetul de feedback al unui tester: un fișier markdown pe care îl poate trimite.

Conține: versiunile (program, Python, Windows, pachete), configurația fără valori (câte profile de broker, dacă există
``instrument.toml``), antetul și avertismentele ultimelor rulări (din ``out/runs``), erorile și avertismentele din
jurnalul programului (``logs/quant_risk.log``) și șablonul de note pentru tester.

NU conține: sume (capital, rezultate în bani → „<sumă>”), căi absolute (→ „<cale>”), simbolurile din jurnal, din lista
de urmărire și din rulări (→ „<simbol>”), adrese de email. Misiunea 35 (X1): în antet, avertismente și erori, orice alt
număr (prețuri, cantități, bugete fără monedă) → „<valoare>”; rămân procentele, pp, R, ×, datele, orele, versiunea și
numărătorile cu unitate (traiectorii, bare, zile …) — ``sanitize.mask_values``. Conținutul se arată înainte de salvare.
Pachetul NU e pentru un loc public (un issue GitHub): acolo se descrie doar problema.

Rulare: ``python tools/review_pack.py`` (arată și întreabă), ``--yes`` (salvează fără întrebare), ``--print`` (doar
arată). În aplicație: Setări → „Pachet de feedback”.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import datahome  # noqa: E402 - după calea spre program
import i18n  # noqa: E402 - după calea spre program
from i18n import t  # noqa: E402

PACKAGES = ("numpy", "pandas", "scipy", "arch", "quantstats", "matplotlib", "pyarrow", "yfinance", "streamlit",
            "pdfplumber", "openpyxl")
MAX_RUNS = 5
MAX_LOG_LINES = 40
DEFAULT_OUT_DIR = Path("feedback")
FEEDBACK_ENV = "QUANT_RISK_FEEDBACK_DIR"  # folderul de date (datahome) îl pune în data/feedback


def default_out_dir() -> Path:
    """``QUANT_RISK_FEEDBACK_DIR`` dacă e setată (folderul de date), altfel ``feedback/`` în folderul curent."""
    import os

    return Path(os.environ.get(FEEDBACK_ENV) or DEFAULT_OUT_DIR)

from about import feedback_template_markdown  # noqa: E402



def __getattr__(name: str) -> object:
    """``TESTER_NOTES`` = șablonul de note A–H (același în aplicație, README și SABLON_FEEDBACK.md:
    ``about.FEEDBACK_TEMPLATE``), în limba curentă."""
    if name == "TESTER_NOTES":
        return feedback_template_markdown()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


#: Secțiunile din prompt citite în pachet (titlurile, în oricare limbă: rularea poate fi în alta decât interfața).
HEADER_KEY = "prompt.build.antet_ce_s"
ALERTS_KEY = "prompt.section_notices.avertismente_citeste_ina"


def _titles(key: str) -> tuple[str, ...]:
    """Începutul titlului unei secțiuni, în fiecare limbă („ANTET”, „HEADER” ...)."""
    return tuple(tpl[3:].split(" (")[0].strip() for tpl in i18n.all_templates(key))

from sanitize import Sanitizer, known_symbols, mask_values  # noqa: E402 - aceeași curățare ca jurnalul


def versions() -> list[str]:
    lines = []
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                             timeout=10)
        commit = rev.stdout.strip() if rev.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        commit = ""
    try:
        from simulation import MODEL_VERSION
    except Exception:  # noqa: BLE001 - pachetul trebuie generat și cu o instalare stricată
        MODEL_VERSION = "?"
    from version import VERSION_TEXT

    lines.append(t("review_pack.versions.commit_versiunea_modelel", version_text=VERSION_TEXT,
                   p1=commit or t("review_pack.versions.necunoscut_pachet_fara"), model_version=MODEL_VERSION))
    lines.append(f"Python {platform.python_version()} ({platform.architecture()[0]}), {platform.system()} "
                 f"{platform.release()} ({platform.version()})")
    pk = []
    for name in PACKAGES:
        try:
            pk.append(f"{name} {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            pk.append(t("review_pack.versions.lipsa", name=name))
    lines.append(t("review_pack.versions.pachete") + ", ".join(pk))
    return lines


def configuration(data_dir: Path, brokers_dir: Path, instrument_toml: Path) -> list[str]:
    from broker import list_brokers

    brokers = list_brokers(brokers_dir)
    real = [b for b in brokers if b != "example"]
    def exists(path: Path) -> str:
        return t("review_pack.configuration.exista" if path.is_file() else "review_pack.configuration.nu_exista")

    return [t("review_pack.configuration.profile_de_broker", real=len(real))
            + (t("review_pack.configuration.exemplul_fictiv") if "example" in brokers else ""),
            t("review_pack.configuration.instrument_toml_costuri", p1=exists(instrument_toml)),
            t("review_pack.configuration.jurnalul_analizelor", p1=exists(data_dir / "journal.sqlite"))]


def _section(text: str, title: str | tuple[str, ...]) -> list[str]:
    """Liniile unei secțiuni ``## TITLU`` din prompt (până la următorul ``## ``)."""
    lines, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].startswith(title)
            continue
        if inside and line.strip():
            lines.append(line)
    return lines


def recent_runs(runs_dir: Path, clean: Callable[[str], str], limit: int = MAX_RUNS) -> list[str]:
    if not runs_dir.is_dir():
        return [t("review_pack.recent_runs.nicio_rulare_arhivata")]
    dirs = sorted((d for d in runs_dir.iterdir() if (d / "prompt.txt").is_file()), key=lambda d: d.name)[-limit:]
    if not dirs:
        return [t("review_pack.recent_runs.nicio_rulare_arhivata")]
    out = []
    for k, d in enumerate(reversed(dirs), start=1):
        stamp = d.name[:15]
        try:
            when = datetime.strptime(stamp, "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M")
        except ValueError:
            when = "?"
        text = (d / "prompt.txt").read_text(encoding="utf-8", errors="replace")
        out += [t("review_pack.recent_runs.rularea", k=k, when=when), t("review_pack.recent_runs.header")]
        # misiunea 35 (X1): după curățarea obișnuită, orice număr rămas (preț, cantitate) → <valoare>
        header = [mask_values(clean(x)) for x in _section(text, _titles(HEADER_KEY))]
        out += header or [t("review_pack.recent_runs.fara_antet")]
        alerts = _section(text, _titles(ALERTS_KEY))
        out += [t("review_pack.recent_runs.alerts"),
                *([mask_values(clean(x)) for x in alerts] or [t("review_pack.recent_runs.niciunul")]), ""]
    return out


def log_errors(log_file: Path, clean: Callable[[str], str], limit: int = MAX_LOG_LINES) -> list[str]:
    if not log_file.is_file():
        return [t("review_pack.log_errors.jurnalul_programului_nu")]
    lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    picked = [x for x in lines if " ERROR " in x or " WARNING " in x or " CRITICAL " in x][-limit:]
    return [f"- {mask_values(clean(x))}" for x in picked] or [t("review_pack.log_errors.nicio_eroare_sau")]


def build_pack(data_dir: Path | str = Path("data"), runs_dir: Path | str | None = None,
               log_file: Path | str | None = None, brokers_dir: Path | str | None = None,
               instrument_toml: Path | str | None = None, now: datetime | None = None) -> str:
    """Textul pachetului (deja curățat). Profilele și ``instrument.toml`` implicite = cele ale folderului de date
    (``QUANT_RISK_BROKERS_DIR`` / ``QUANT_RISK_INSTRUMENT_TOML``, puse de ``datahome.init_cli`` în pachet)."""
    import os

    from console import log_path
    from run_archive import runs_dir as default_runs_dir

    data_dir, runs = Path(data_dir), default_runs_dir(runs_dir)
    clean = Sanitizer(known_symbols(data_dir, runs))
    now = now or datetime.now()
    parts = [t("review_pack.build_pack.feedback_quant_risk", now=now), "",
             t("review_pack.build_pack.generat_de_tools"), t("review_pack.build_pack.not_public"), "",
             t("review_pack.build_pack.versiuni")]
    parts += [f"- {clean(x)}" for x in versions()]
    parts += ["", t("review_pack.build_pack.configuratie_fara_valori")]
    toml = instrument_toml or os.environ.get("QUANT_RISK_INSTRUMENT_TOML") or "instrument.toml"
    parts += [f"- {x}" for x in configuration(data_dir, Path(brokers_dir or datahome.brokers_dir()), Path(toml))]
    parts += ["", t("review_pack.build_pack.ultimele_rulari_cel", max_runs=MAX_RUNS)]
    parts += recent_runs(runs, clean)
    parts += [t("review_pack.build_pack.erori_si_avertismente"), *log_errors(Path(log_file or log_path()), clean),
              "", feedback_template_markdown()]
    return "\n".join(parts).rstrip() + "\n"


def save_pack(text: str, out_dir: Path | str | None = None, now: datetime | None = None) -> Path:
    base = Path(out_dir) if out_dir is not None else default_out_dir()
    out = base / f"feedback_{(now or datetime.now()):%Y%m%d_%H%M%S}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


def main(argv: Iterable[str] | None = None, read: Callable[[str], str] = input) -> int:
    from console import ensure_utf8_stdio

    ensure_utf8_stdio()
    argv = list(argv) if argv is not None else None
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    i18n.init_cli_argv(argv)
    p = argparse.ArgumentParser(description=t("review_pack.main.pachetul_de_feedback"))
    i18n.add_lang_arg(p)
    p.add_argument("--data-dir", default=str(datahome.data_dir()))
    p.add_argument("--runs-dir", default=None)
    p.add_argument("--log-file", default=None)
    p.add_argument("--out-dir", default=str(default_out_dir()))
    g = p.add_mutually_exclusive_group()
    g.add_argument("--yes", action="store_true", help=t("review_pack.main.salveaza_fara_sa"))
    g.add_argument("--print", dest="print_only", action="store_true", help=t("review_pack.main.doar_afiseaza_nu"))
    args = p.parse_args(argv)
    text = build_pack(args.data_dir, args.runs_dir, args.log_file)
    print(text)
    if args.print_only:
        return 0
    if not args.yes:
        answer = read(t("review_pack.main.salvez_textul_de", out_dir=args.out_dir)).strip().lower()
        if answer not in ("d", "da", "y", "yes"):
            print(t("review_pack.main.nu_am_salvat"))
            return 0
    print(t("review_pack.main.salvat", text=save_pack(text, args.out_dir)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
