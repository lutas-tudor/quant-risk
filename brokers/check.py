"""python -m brokers.check <broker> — verificarea datelor unui profil de broker (pentru actualizări și alți brokeri).

Scrie în consolă și în ``brokers/<broker>/CHECK.md``: numărul de instrumente (pe tip și categorie), câmpurile lipsă,
vechimea fiecărui document față de prag, swap-urile grupate pe categorie / monedă / piață cu valorile ieșite din
comun, instrumentele cu swap 0 (probabil neoferite), cele „close only” și acțiunile/ETF-urile CFD fără minimul de
spread. Codul de ieșire e diferit de 0 DOAR la erori de structură (profilul sau tabelul nu se pot încărca), nu la
date vechi sau lipsă (acelea sunt informații de verificat).
"""

from __future__ import annotations

import argparse
import datetime as dt
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Sequence

from broker import (
    DEFAULT_MAX_AGE_DAYS,
    BrokerError,
    BrokerProfile,
    InstrumentSpec,
    country_of,
    load_broker,
    source_text,
)
import datahome
from console import ensure_utf8_stdio
from i18n import t

CHECK_FILE = "CHECK.md"
#: Un swap e „ieșit din comun” dacă diferă de mediana grupului lui cu peste atât, relativ (grupuri de cel puțin
#: :data:`MIN_GROUP` instrumente cu swap nenul).
OUTLIER_REL = 0.25
MIN_GROUP = 5
#: Categoriile care au corespondent „acțiune reală” (minimul de spread = markup-ul brokerului).
STOCK_CATEGORIES = ("acțiuni", "etf")  # i18n: date (valorile coloanei category)
LIST_LIMIT = 25
#: Coduri de ieșire.
OK, STRUCTURE_ERROR = 0, 2


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:+.5f}%"


def _some(items: Sequence[str]) -> str:
    if not items:
        return "—"
    return ", ".join(items[:LIST_LIMIT]) + (f", … (+{len(items) - LIST_LIMIT})" if len(items) > LIST_LIMIT else "")


def document_rows(profile: BrokerProfile, today: dt.date, max_age_days: int) -> list[list[str]]:
    """Fiecare document: datele lui, vechimea față de data de referință și statusul (ok / vechi / expirat / fără dată)."""
    rows = []
    for doc in profile.documents.values():
        ref = doc.reference_date
        if doc.valid_until is not None and doc.valid_until < today:
            status = t("broker_check.document_rows.expirat_valabil_pana", valid_until=doc.valid_until)
        elif ref is None:
            status = t("broker_check.document_rows.fara_data")
        else:
            status = "ok" if (today - ref).days <= max_age_days else t("broker_check.document_rows.vechi_zile",
                                                                       max_age_days=max_age_days)
        rows.append([doc.key, doc.title or "—", f"{doc.valid_from:%d.%m.%Y}" if doc.valid_from else "—",
                     f"{doc.retrieved_at:%d.%m.%Y}" if doc.retrieved_at else "—",
                     "—" if ref is None else str((today - ref).days), status])
    return rows


def platform_lines(profile: BrokerProfile, today: dt.date, max_age_days: int) -> list[str]:
    """Valorile confirmate de utilizator în platformă (``platform.toml``), cu vechimea lor."""
    plat = profile.platform
    if plat is None:
        return [t("broker_check.platform_lines.niciuna_levierul_si")]
    age = (today - plat.date).days
    pairs = ((t("broker_check.platform_lines.levier_cfd"), plat.leverage_cfd),
             (t("broker_check.platform_lines.inchidere_fortata"), plat.margin_closeout_level),
             (t("broker_check.platform_lines.avertizare_de_marja"), plat.margin_warning_level))
    values = [f"{label} {value:g}" for label, value in pairs if value is not None]
    status = "ok" if age <= max_age_days else t("broker_check.platform_lines.vechi_zile_reverifica",
                                                max_age_days=max_age_days)
    days = f"{age} {'zi' if age == 1 else 'zile'}"
    # misiunea 41 (F2): sursa scrisă de asistent e un cod stabil — textul în limba curentă (``broker.source_text``)
    return [f"- {', '.join(values)} — {source_text(plat.source)}, {plat.date:%d.%m.%Y} ({days}; {status})"]


def missing_fields(specs: Sequence[InstrumentSpec]) -> list[tuple[str, int, list[str]]]:
    """Câmpurile lipsă care contează pentru costuri: ``(câmp, câte, exemple)``."""
    checks = [
        ("swap long (CFD)", lambda s: s.kind == "cfd" and s.swap_long_daily_pct is None),
        ("swap short (CFD)", lambda s: s.kind == "cfd" and s.swap_short_daily_pct is None),
        (t("broker_check.missing_fields.valoare_minima_per"), lambda s: s.min_trade_value is None),
        (t("broker_check.missing_fields.program_de_tranzactionar"), lambda s: not s.hours),
        (t("broker_check.missing_fields.taxa_de_conversie"), lambda s: s.fx_fee_pct is None),
        ("descriere", lambda s: not s.description),
    ]
    out = []
    for label, test in checks:
        hit = [s.symbol for s in specs if test(s)]
        out.append((label, len(hit), hit))
    return out


def swap_groups(specs: Sequence[InstrumentSpec]) -> tuple[list[list[str]], list[str]]:
    """Swap-urile nenule grupate pe (categorie, monedă, piață): mediana și intervalul; plus valorile ieșite din comun."""
    groups: dict[tuple[str, str, str], list[InstrumentSpec]] = defaultdict(list)
    for s in specs:
        if s.kind != "cfd" or s.swap_long_daily_pct is None:
            continue
        if s.swap_long_daily_pct == 0 and (s.swap_short_daily_pct or 0) == 0:
            continue  # swap 0: raportat separat
        market = (country_of(s.symbol) or "—") if s.category in STOCK_CATEGORIES else "—"  # bursa: doar acțiuni/ETF
        groups[(s.category or "—", s.currency, market)].append(s)
    rows, outliers = [], []
    for (cat, cur, market), items in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        longs = [s.swap_long_daily_pct for s in items]
        shorts = [s.swap_short_daily_pct for s in items if s.swap_short_daily_pct is not None]
        med = statistics.median(longs)
        med_short = statistics.median(shorts) if shorts else None
        rows.append([cat, cur, market, str(len(items)), _pct(med), _pct(min(longs)), _pct(max(longs)), _pct(med_short)])
        if len(items) >= MIN_GROUP and med != 0:
            for s in items:
                if abs(s.swap_long_daily_pct - med) > OUTLIER_REL * abs(med):
                    outliers.append(t("broker_check.swap_groups.long_fata_de", symbol=s.symbol, cat=cat, cur=cur,
                                      market=market, swap_long_daily_pct=_pct(s.swap_long_daily_pct), med=_pct(med)))
    return rows, outliers


def check(profile: BrokerProfile, today: dt.date, max_age_days: int) -> str:
    """Textul CHECK.md (Markdown)."""
    specs = list(profile.instruments)
    lines = [t("broker_check.check.verificarea_datelor_brok", display_name=profile.display_name, name=profile.name), "",
             t("broker_check.check.generat_la_de", today=today, name=profile.name,
               account_currency=profile.account_currency, max_age_days=max_age_days), "",
             t("broker_check.check.documente"), "", t("broker_check.check.cheie_titlu_in"),
             "|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(r) + " |" for r in document_rows(profile, today, max_age_days)]
    lines += ["", t("broker_check.check.confirmari_din_platforma"), "", *platform_lines(profile, today, max_age_days)]
    by_kind = Counter(s.kind for s in specs)
    by_cat = Counter((s.kind, s.category or "—") for s in specs)
    lines += ["", t("broker_check.check.instrumente"), "", t("broker_check.check.total", specs=len(specs))
              + ", ".join(f"{k}: {n}" for k, n in sorted(by_kind.items())) + ").", "",
              t("broker_check.check.tip_categorie_instrument"), "|---|---|---|"]
    lines += [f"| {k} | {c} | {n} |" for (k, c), n in sorted(by_cat.items(), key=lambda kv: (-kv[1], kv[0]))]
    lines += ["", t("broker_check.check.campuri_lipsa"), "", t("broker_check.check.camp_instrumente_fara"),
              "|---|---|---|"]
    lines += [f"| {label} | {n} | {_some(ex)} |" for label, n, ex in missing_fields(specs)]
    rows, outliers = swap_groups(specs)
    lines += ["", t("broker_check.check.swap_uri_pe"), "",
              t("broker_check.check.valori_zilnice_cu", p1=OUTLIER_REL * 100, min_group=MIN_GROUP), "",
              t("broker_check.check.categorie_moneda_piata"),
              "|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    lines += ["", t("broker_check.check.iesite_din_comun", outliers=len(outliers), outliers2=_some(outliers))]
    zero = [s.symbol for s in specs if s.kind == "cfd" and s.swap_long_daily_pct == 0
            and (s.swap_short_daily_pct or 0) == 0]
    close_only = [s.symbol for s in specs if s.close_only]
    no_floor = [s.symbol for s in specs if s.kind == "cfd" and s.category in STOCK_CATEGORIES
                and s.spread_floor_pct is None]
    lines += ["", t("broker_check.check.de_urmarit"), "",
              t("broker_check.check.swap_0_la", zero=len(zero), zero2=_some(zero)),
              t("broker_check.check.close_only_doar", close_only=len(close_only), close_only2=_some(close_only)),
              t("broker_check.check.actiuni_etf_cfd", no_floor=len(no_floor), no_floor2=_some(no_floor))]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    ensure_utf8_stdio()
    datahome.init_cli()  # misiunea 14 (A13-20): din pachet, folderul de date al aplicației, nu program/data
    p = argparse.ArgumentParser(description=t("broker_check.main.verifica_datele_unui"))
    p.add_argument("broker", help=t("broker_check.main.numele_profilului_ex"))
    p.add_argument("--brokers-dir", default=str(datahome.brokers_dir()),
                   help=t("broker_check.main.directorul_profilelor_im"))
    p.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS,
                   help=t("broker_check.main.pragul_de_actualitate", default_max_age_days=DEFAULT_MAX_AGE_DAYS))
    p.add_argument("--today", default=None, help=t("broker_check.main.data_verificarii_aaaa"))
    args = p.parse_args(argv)
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    try:
        profile = load_broker(args.broker, args.brokers_dir)
    except BrokerError as exc:
        print(t("broker_check.main.eroare_de_structura", exc=exc), file=sys.stderr)
        return STRUCTURE_ERROR
    text = check(profile, today, args.max_age_days)
    out = Path(args.brokers_dir) / args.broker / CHECK_FILE
    out.write_text(text, encoding="utf-8")
    print(text)
    print(t("broker_check.main.scris_in", out=out))
    return OK


__all__ = ["CHECK_FILE", "OUTLIER_REL", "check", "document_rows", "main", "missing_fields", "swap_groups"]

if __name__ == "__main__":
    sys.exit(main())
