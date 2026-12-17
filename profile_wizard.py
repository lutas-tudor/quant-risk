"""profile_wizard.py — asistentul care creează profilul de broker al unui tester din ``brokers/_template/``.

Șablonul are doar câmpuri goale sau marcate „DE COMPLETAT” (nicio valoare a unui broker real). Asistentul întreabă ce
lipsește — moneda contului, levierul CFD, nivelul de închidere forțată, avertizarea de marjă, tipurile de costuri
(comision la acțiuni / ETF / CFD, taxa de conversie valutară, spread-ul minim la CFD) — și scrie
``brokers/<nume>/profile.toml`` + ``platform.toml`` (valorile văzute de tester în platformă) + ``instruments.csv`` (doar
antetul), apoi verifică profilul cu ``broker.load_broker``. Un răspuns lăsat gol nu e inventat: câmpul rămâne absent
(programul folosește atunci valorile generice și o spune în raport, „neconfirmat”).

Rulare în linie de comandă: ``python profile_wizard.py`` (întrebări) sau cu argumente (``--name … --account EUR …``);
în aplicație: Setări → „Profil de broker nou (asistent)”.
"""

from __future__ import annotations

import argparse
import datetime as dt
import math
import re
import shutil
import sys
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Callable, Sequence

import datahome
import i18n
from console import ensure_utf8_stdio
from i18n import lazy_texts, t

from broker import INSTRUMENT_COLUMNS, BrokerError, load_broker

TEMPLATE_NAME = "_template"
TODO = "DE COMPLETAT"  # marcajul din brokers/_template (date, nu text de interfață)


@dataclass
class ProfileAnswers:
    """Răspunsurile testerului. ``None`` = necunoscut (nu se inventează). Procentele sunt fracții (0.005 = 0,5%)."""

    name: str = ""
    display_name: str = ""
    account_currency: str = ""
    leverage_cfd: float | None = None
    closeout_level: float | None = None
    margin_warning_level: float | None = None
    commission_shares_pct: float | None = None
    commission_shares_min: float | None = None
    commission_cfd_pct: float | None = None
    fx_fee_shares_pct: float | None = None
    fx_fee_cfd_pct: float | None = None
    spread_floor_cfd_pct: float | None = None
    source: str = "app:profile_wizard"  # misiunea 41 (F2): cod stabil; textul la afișare (``broker.source_text``)


#: Întrebările, în ordine: (câmp, limite (min, max) pentru numere sau None pentru text); textul: :func:`questions`.
QUESTION_BOUNDS: tuple[tuple[str, tuple[float, float] | None], ...] = (
    ("name", None),
    ("display_name", None),
    ("account_currency", None),
    ("leverage_cfd", (1.0, 100.0)),
    ("closeout_level", (0.0001, 1.0)),
    ("margin_warning_level", (0.0001, 10.0)),
    ("commission_shares_pct", (0.0, 0.05)),
    ("commission_shares_min", (0.0, 100.0)),
    ("commission_cfd_pct", (0.0, 0.05)),
    ("fx_fee_shares_pct", (0.0, 0.05)),
    ("fx_fee_cfd_pct", (0.0, 0.05)),
    ("spread_floor_cfd_pct", (0.0, 0.2)),
)


#: Câmpurile scrise ca procente în formulare (întrebările din linia de comandă și Setări → „Profil de broker nou”,
#: misiunea 14, A13-21: înainte fracții, în timp ce asistentul de broker cerea procente — „0,2” devenea 5% comision).
#: :class:`ProfileAnswers`, opțiunile din linia de comandă și :data:`QUESTION_BOUNDS` rămân fracții.
PERCENT_FIELDS = frozenset({"closeout_level", "margin_warning_level", "commission_shares_pct", "commission_cfd_pct",
                            "fx_fee_shares_pct", "fx_fee_cfd_pct", "spread_floor_cfd_pct"})


def from_form(field: str, value: float) -> float:
    """Valoarea scrisă în formular → valoarea din :class:`ProfileAnswers` (procent → fracție)."""
    return round(float(value) / 100, 12) if field in PERCENT_FIELDS else float(value)


def questions() -> tuple[tuple[str, str, tuple[float, float] | None], ...]:
    """Întrebările (QUESTIONS): (câmp, text în limba curentă, limite)."""
    return tuple((f, t(f"profile_wizard.q.{f}"), bounds) for f, bounds in QUESTION_BOUNDS)


NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")


def short_label(field: str) -> str:
    """Textul scurt al unei întrebări (fără explicația din paranteză), pentru listele „necompletat”."""
    return next(label for f, label, _ in questions() if f == field).split(" (")[0]


def missing(answers: ProfileAnswers) -> list[str]:
    """Câmpurile încă necompletate (ce mai întreabă asistentul)."""
    return [f for f, _ in QUESTION_BOUNDS if f != "display_name" and getattr(answers, f) in (None, "")]


def validate(answers: ProfileAnswers) -> list[str]:
    """Problemele răspunsurilor (gol = valid)."""
    out = []
    if not NAME_RE.match(answers.name or ""):
        out.append(t("profile_wizard.validate.name"))
    cur = (answers.account_currency or "").strip().upper()
    if len(cur) != 3 or not cur.isalpha():
        out.append(t("profile_wizard.validate.currency", value=repr(answers.account_currency)))
    for f, label, bounds in questions():
        v = getattr(answers, f)
        if bounds is not None and v is not None and not (math.isfinite(v) and bounds[0] <= v <= bounds[1]):
            k = 100 if f in PERCENT_FIELDS else 1  # în unitatea etichetei (procente)
            out.append(t("profile_wizard.validate.bounds", label=label, value=repr(round(v * k, 10)),
                         lo=round(bounds[0] * k, 10), hi=round(bounds[1] * k, 10)))
    if answers.closeout_level is not None and answers.margin_warning_level is not None \
            and answers.margin_warning_level <= answers.closeout_level:
        out.append(t("profile_wizard.validate.warning_above_closeout"))
    return out


def _num(v: float) -> str:
    return repr(float(v))


def render_profile(a: ProfileAnswers, today: dt.date) -> str:
    """``profile.toml``: doar valorile date; cele lipsă rămân comentarii „DE COMPLETAT”."""
    lines = ["# " + t("profile_wizard.render.header", today=today, template=TEMPLATE_NAME, todo=TODO), "",
             "[profile]", f'name = "{a.name}"', f'display_name = "{a.display_name or a.name}"',
             f'account_currency = "{a.account_currency.strip().upper()}"', f"valid_from = {today.isoformat()}",
             f"retrieved_at = {today.isoformat()}", f'source = "{a.source}"', ""]
    shares = []
    if a.commission_shares_pct is not None:
        shares.append(f"pct = {_num(a.commission_shares_pct)}")
    if a.commission_shares_min is not None:
        shares.append(f"min = {_num(a.commission_shares_min)}")
    for kind in ("shares", "etf"):
        if shares:
            lines += [f"[commission.{kind}]", *shares, ""]
        else:
            lines += [f"# [commission.{kind}]  pct = …, min = …   ({TODO})", ""]
    if a.commission_cfd_pct is not None:
        lines += ["[commission.cfd]", f"pct = {_num(a.commission_cfd_pct)}", "min = 0.0", ""]
    else:
        lines += [f"# [commission.cfd]  pct = …   ({TODO})", ""]
    fx = []
    if a.fx_fee_shares_pct is not None:
        fx += [f'shares = {{ pct = {_num(a.fx_fee_shares_pct)}, on = "value" }}',
               f'etf = {{ pct = {_num(a.fx_fee_shares_pct)}, on = "value" }}']
    if a.fx_fee_cfd_pct is not None:
        fx.append(f'cfd = {{ pct = {_num(a.fx_fee_cfd_pct)}, on = "pnl" }}')
    lines += (["[fx_fee]", *fx, ""] if fx else [f"# [fx_fee]  shares / etf / cfd = {{ pct = …, on = … }}   ({TODO})", ""])
    if a.spread_floor_cfd_pct is not None:
        lines += ["[defaults.cfd]", f"spread_floor_pct = {_num(a.spread_floor_cfd_pct)}", ""]
    else:
        lines += [f"# [defaults.cfd]  spread_floor_pct = …   ({TODO})", ""]
    lines += ["# [swap], [[documents]], [[taxes]], [[dividend_tax]], [dividends]: "
              + t("profile_wizard.render.see_example", todo=TODO)]
    return "\n".join(lines) + "\n"


def render_platform(a: ProfileAnswers, today: dt.date) -> str | None:
    """``platform.toml`` cu valorile văzute în platformă (levier, închidere forțată, avertizare); ``None`` fără ele."""
    given = [(k, v) for k, v in (("leverage_cfd", a.leverage_cfd), ("margin_closeout_level", a.closeout_level),
                                 ("margin_warning_level", a.margin_warning_level)) if v is not None]
    if not given:
        return None
    return "\n".join(["# " + t("profile_wizard.render.platform_header"), "[confirmed]",
                      f'source = "{a.source}"', f"date = {today.isoformat()}",
                      *[f"{k} = {_num(v)}" for k, v in given]]) + "\n"


def create_profile(brokers_dir: Path | str, answers: ProfileAnswers, today: dt.date | None = None) -> Path:
    """Creează ``brokers_dir/<nume>/`` și verifică profilul cu ``load_broker``.

    Raises:
        ValueError: răspunsuri invalide sau profilul există deja (nu se suprascrie nimic).
        BrokerError: profilul scris nu trece verificarea (directorul e șters).
    """
    problems = validate(answers)
    if problems:
        raise ValueError("; ".join(problems))
    today = today or dt.date.today()
    root = Path(brokers_dir)
    target = root / answers.name
    if target.exists():
        raise ValueError(t("profile_wizard.create.exists", name=repr(answers.name), root=root))
    target.mkdir(parents=True)
    try:
        (target / "profile.toml").write_text(render_profile(answers, today), encoding="utf-8")
        platform = render_platform(answers, today)
        if platform:
            (target / "platform.toml").write_text(platform, encoding="utf-8")
        (target / "instruments.csv").write_text(",".join(INSTRUMENT_COLUMNS) + "\n", encoding="utf-8")
        load_broker(answers.name, root)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target


def ask(answers: ProfileAnswers, read: Callable[[str], str] = input, write: Callable[[str], None] = print
        ) -> ProfileAnswers:
    """Întreabă doar ce lipsește (Enter gol = necunoscut, nu se inventează)."""
    for f, label, bounds in questions():
        if getattr(answers, f) not in (None, ""):
            continue
        while True:
            hint = t("profile_wizard.ask.enter_unknown") if bounds else ""
            raw = read(f"{label}{hint}: ").strip().replace(",", ".")
            if bounds is None:
                raw = raw.upper() if f == "account_currency" else raw
                if raw or f == "display_name":
                    setattr(answers, f, raw)
                    break
                write("  " + t("profile_wizard.ask.required"))
                continue
            if not raw:
                break
            try:
                setattr(answers, f, from_form(f, float(raw)))
                break
            except ValueError:
                write("  " + t("profile_wizard.ask.number"))
    return answers


def main(argv: Sequence[str] | None = None) -> int:
    # misiunea 18 (blocant): ca la celelalte linii de comandă — cu ieșirea redirecționată (cp1252), calea profilului cu
    # „ă / ș / ț” (folderul pachetului) oprea programul cu UnicodeEncodeError după ce profilul era deja scris
    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    i18n.init_cli_argv(argv)
    p = argparse.ArgumentParser(description=t("profile_wizard.main.description"))
    i18n.add_lang_arg(p)
    p.add_argument("--brokers-dir", default=str(datahome.brokers_dir()))
    p.add_argument("--no-input", action="store_true", help=t("profile_wizard.main.no_input"))
    for f in fields(ProfileAnswers):
        p.add_argument("--" + f.name.replace("_", "-"), dest=f.name, default=None,
                       type=float if f.type in ("float | None",) else str)
    args = p.parse_args(argv)
    a = ProfileAnswers(**{f.name: getattr(args, f.name) for f in fields(ProfileAnswers)
                          if getattr(args, f.name) is not None})
    if not args.no_input:
        ask(a)
    try:
        path = create_profile(args.brokers_dir, a)
    except (ValueError, BrokerError) as exc:
        print(t("profile_wizard.main.not_created", exc=exc), file=sys.stderr)
        return 1
    print(t("profile_wizard.main.created", path=path, name=a.name,
            missing=", ".join(short_label(f) for f in missing(a)) or t("profile_wizard.main.nothing")))
    return 0


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {"QUESTIONS": questions})


if __name__ == "__main__":
    sys.exit(main())
