"""Misiunea 12 (etapa 6), refăcut în 12.1: lista ORDONATĂ de candidați pentru un set de rezervă — doar lista, nicio dată
de preț, niciun calcul pe ele.

Din tabelul instrumentelor brokerului (``brokers/xtb/instruments.csv``, doar citit) ia instrumentele care NU sunt în
``validation/universe.csv``, după criteriile STRUCTURALE ale universului validării (``PREREGISTRATION.md``, secțiunea 3):
acțiuni pe bursa de origine (SUA, Germania, Franța, Țările de Jos, Spania, Italia, Elveția) și ETF-uri (SUA, Germania),
în moneda bursei. Pe fiecare grupă, 2× câte trebuie (3× la grupele mici, :func:`candidate_factor`), în ordinea SHA-256 a simbolului Yahoo
(deterministă, independentă de preț, de popularitate sau de rezultatele validării). La descărcare se iau primii N din
fiecare grupă care trec filtrele universului (:data:`DOWNLOAD_RULE`); nicio alegere după randamente sau volatilitate.

Excluse: simbolurile universului; același emitent (nume ca cuvânt întreg, altă clasă de acțiuni); „doar închidere”;
ADR-urile (universul are doar companii pe bursa lor); ETF-urile cu levier / inverse, pe cripto, pe ACELAȘI indice ca un
ETF din univers (:data:`SAME_INDEX`, cuvinte-cheie din descriere) sau al căror indice nu reiese din descriere. Ponderea
ETF-urilor scade în proporția ETF-urilor rămase după excluderea pe indice (:func:`targets`); locurile eliberate trec la
acțiuni, proporțional cu grupele lor.

Rulare: ``python validation/holdout_proposal.py [--instruments …] [--universe …] [--out out/m12_holdout_propunere.csv]
[--excluded out/m12_holdout_excluse.csv]``. Lista nu intră în pachetul pentru testeri (``validation/`` e scos de
``tools/make_dist.py``; ``out/`` e ignorat de git).
"""

from __future__ import annotations

import argparse
import hashlib
import math
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

#: Grupele: (categoria din tabel, sufixul XTB, moneda, câte ar fi la compoziția universului scalată la 50). Universul:
#: 72 de acțiuni (42 SUA; 30 UE = DE 10, FR 6, NL 4, CH 4, ES 3, IT 3) și 32 de ETF-uri (30 SUA, 2 DE).
STRATA = (
    ("acțiuni", "US", "USD", 20),
    ("acțiuni", "DE", "EUR", 4),
    ("acțiuni", "FR", "EUR", 3),
    ("acțiuni", "NL", "EUR", 2),
    ("acțiuni", "ES", "EUR", 2),
    ("acțiuni", "IT", "EUR", 2),
    ("acțiuni", "CH", "CHF", 2),
    ("etf", "US", "USD", 14),
    ("etf", "DE", "EUR", 1),
)
COUNTRY = {"US": "SUA", "DE": "Germania", "FR": "Franța", "NL": "Țările de Jos", "ES": "Spania", "IT": "Italia",
           "CH": "Elveția"}
#: Câți candidați pe loc: 2×, iar 3× la grupele mici (misiunea 12.2: titlurile listate după 2011 cad la filtrul de istoric).
CANDIDATE_FACTOR = 2
SMALL_GROUP_FACTOR = 3
SMALL_GROUPS = ("NL", "ES", "IT", "CH")
#: Misiunea 12.2: ETF-uri doar din SUA (cele germane: 32 din 51 nu își spun indicele în descriere — limită notată).
ETF_COUNTRIES = ("US",)
#: Misiunea 12.2: pragul de lichiditate = minimul real al acțiunilor din univers (PHIA.AS, mediana volum × închidere pe
#: ultimul an, ``validation/out/data_quality.md``), aceeași unitate ca filtrul universului (moneda bursei).
LIQUIDITY_MIN = 34_887_395.0
#: Regula de la descărcare (scrisă și în criterii): filtrele universului (``validation/vconfig.py``), cu pragul de
#: lichiditate al acțiunilor din univers.
DOWNLOAD_RULE = (
    "în fiecare grupă, în ordinea din listă: se iau primii N care trec filtrele — prima bară cel târziu la 01.10.2011; "
    "mediana (volum × închidere) pe ultimul an ≥ 34.887.395 în moneda bursei (minimul acțiunilor din universul "
    "validării); nicio pauză > 10 zile calendaristice după 01.10.2011; date valide (niciun salt de ×20 într-o zi, "
    "adică eroare de unitate sau split neajustat); cu mai puțini de N în listă, grupa rămâne mai mică (nimic din afara "
    "listei)")


def candidate_factor(stratum: str) -> int:
    """Câți candidați pe loc în grupă (:data:`SMALL_GROUP_FACTOR` la :data:`SMALL_GROUPS`)."""
    return SMALL_GROUP_FACTOR if stratum.split()[1] in SMALL_GROUPS else CANDIDATE_FACTOR
#: ETF-urile cu levier, inverse sau „short”: altă structură decât ETF-urile simple ale universului.
LEVERED = re.compile(r"\b(?:\d(?:\.\d)?x|ultra\w*|inverse|leveraged|bear|bull)\b"
                     r"|\bshort\b(?![\s-]*(?:term|duration|maturity|treasury|dated))", re.I)  # „Short Term” = scadență
#: ETN / ETF pe contracte futures (VIX etc.): altă structură decât ETF-urile pe titluri sau metal fizic ale universului.
FUTURES = re.compile(r"\b(?:vix|futures)\b", re.I)
#: ETF-urile pe cripto: clasă de active absentă din univers.
CRYPTO = re.compile(r"\b(?:bitcoin|ether|ethereum|crypto\w*|solana|xrp|blockchain)\b", re.I)
#: ADR / ADS: compania nu e pe bursa ei (universul are doar listări de origine).
ADR = re.compile(r"\b(?:ADR|ADS)\b|depositary", re.I)
#: Convenția Nasdaq: a cincea literă „Y” = ADR (ex. RYAAY, nemarcat în descrierea brokerului).
ADR_SYMBOL = re.compile(r"^[A-Z]{4}Y$")
#: Indicele fiecărui ETF din univers → cuvintele-cheie din descriere care îl numesc (fără diacritice, nesensibil la
#: majuscule). Variantele pe același indice (creștere / valoare / ponderare egală / sector din S&P 500) sunt excluse și
#: ele: expunerea se suprapune cu cea a universului.
SAME_INDEX = {
    "SPY": r"s&p\s?500", "QQQ": r"nasdaq[\s-]?100", "IWM": r"russell\s?2000", "DIA": r"dow jones industrial",
    "MDY": r"s&p\s?mid\s?cap\s?400|midcap\s?400", "EFA": r"\beafe\b",
    "EEM": r"msci\s(?:emerging markets|em\b)", "VWO": r"ftse\s(?:all-world\s)?emerging",
    "VTI": r"total\s(?:us\s|u\.s\.\s)?(?:stock\s)?market", "VEA": r"ftse\sdeveloped",
    "TLT": r"20\+\s?(?:year|yr)","IEF": r"7-10\s(?:year|yr)\s?treasury",
    "SHY": r"1-3\s(?:year|yr)\s?treasury", "LQD": r"investment grade corporate|iboxx\s?\$?\s?(?:liquid\s)?investment",
    "HYG": r"high yield corporate|iboxx\s?\$?\s?(?:liquid\s)?high yield",
    "AGG": r"aggreg\w*|aggreagte|total bond market", "GLD": r"\bgold\b(?!.*\bmin(?:ers?|ing)?\b)",
    "SLV": r"\bsilver\b(?!.*\bmin(?:ers?|ing)?\b)", "XLE…XLB": r"select sector",
    "VNQ": r"vanguard real estate|msci us (?:imi )?real estate", "EWJ": r"msci japan(?! small)",
    "EWZ": r"msci brazil", "EUNL.DE": r"msci\sw(?:orl)?d\b", "EXS1.DE": r"\bdax\b",
}
#: Cuvintele care NU spun indicele (emitentul, forma juridică, distribuția, moneda): dacă descrierea are doar astfel de
#: cuvinte (ex. „iShares, UCITS, DIST, EUR CFD”), indicele nu se poate verifica → exclus.
BOILERPLATE = re.compile(
    r"\b(?:ishares|amundi|vaneck|spdr|xtrackers|ii|lyxor|vanguard|invesco|wisdomtree|l&g|ucits|etf|etc|etn|cfd|fund|"
    r"trust|shares|index|acc|dist|accumulating|distributing|usd|eur|gbp|gbp|chf|a|c|d|plc|core)\b|[(),.\-/&]", re.I)


def _order(symbol: str) -> str:
    """SHA-256 al simbolului Yahoo (ordinea în grupă)."""
    return hashlib.sha256(str(symbol).encode("utf-8")).hexdigest()


def _first_word(description: str) -> str:
    return (re.findall(r"[\w&-]+", str(description).lower()) or [""])[0]


def _class_of(symbol: str, description: str, universe: dict[str, str]) -> str | None:
    """Altă clasă de acțiuni a unui emitent din univers (BMW / BMW3, GOOG / GOOGL): aceeași bursă, rădăcinile (de cel
    puțin 3 caractere) diferă printr-un singur caracter final ȘI descrierile încep cu același cuvânt (``universe`` =
    ``{simbol Yahoo: descrierea lui}``); fără al doilea criteriu AAP / AAPL sau ASM / ASML ar fi „aceeași companie”."""
    root, _, suffix = str(symbol).partition(".")
    first = _first_word(description)
    for u, u_desc in universe.items():
        u_root, _, u_suffix = u.partition(".")
        if suffix == u_suffix and min(len(root), len(u_root)) >= 3 and root != u_root and (
                root[:-1] == u_root or u_root[:-1] == root) and first and first == _first_word(u_desc):
            return u
    return None


def same_index(description: str) -> str | None:
    """ETF-ul din univers al cărui indice e numit în descriere (``None`` = niciunul)."""
    text = str(description)
    for etf, pattern in SAME_INDEX.items():
        if re.search(pattern, text, re.I):
            return etf
    return None


def index_unknown(description: str) -> bool:
    """Descrierea nu spune ce urmărește ETF-ul (doar emitentul, forma, distribuția, moneda)."""
    return not re.sub(r"\s+", "", BOILERPLATE.sub(" ", str(description)))


def classify(instruments: pd.DataFrame, universe: pd.DataFrame) -> pd.DataFrame:
    """Fiecare instrument din grupe, cu motivul excluderii (``reason`` gol = candidat) și ordinea lui."""
    from data_manager import to_yahoo_symbol

    x = instruments.copy()
    x["suffix"] = x.symbol.str.extract(r"\.([A-Z0-9]+)$")[0]
    x["yahoo"] = x.symbol.map(to_yahoo_symbol)
    in_universe = set(universe.symbol)
    # descrierea fiecărui instrument din univers: din tabelul brokerului, altfel numele din universe.csv
    known = dict(zip(x.yahoo, x.description.astype(str)))
    u_desc = {s: known.get(s, n) for s, n in zip(universe.symbol, universe.name.astype(str))}
    # același emitent: numele din univers ca CUVÂNT întreg din descriere, cu majusculele lui (pe subșir, „ING” ar scoate
    # orice „Holding”; fără majuscule, „Dr Ing hc F Porsche”)
    same_issuer = re.compile(r"\b(?:" + "|".join(re.escape(n) for n in universe.name.astype(str)) + r")\b")
    rows = []
    for category, suffix, currency, _ in STRATA:
        g = x[(x.category == category) & (x.suffix == suffix) & (x.currency == currency)]
        for r in g.itertuples():
            desc = str(r.description)
            reason, detail = "", ""
            if r.yahoo in in_universe:
                reason = "universe"
            elif same_issuer.search(desc) or _class_of(r.yahoo, desc, u_desc):
                reason = "same_issuer"
                found = same_issuer.search(desc)
                detail = found[0] if found else f"clasă: {_class_of(r.yahoo, desc, u_desc)}"
            elif str(r.close_only).lower() == "true":
                reason = "close_only"
            elif category == "acțiuni" and (  # i18n: date (categoria din instruments.csv)
                    ADR.search(desc) or (suffix == "US" and ADR_SYMBOL.match(str(r.yahoo)))):
                reason = "adr"
            elif category == "etf" and FUTURES.search(desc):
                reason = "futures"
            elif category == "etf" and LEVERED.search(desc):
                reason = "levered"
            elif category == "etf" and CRYPTO.search(desc):
                reason = "crypto"
            elif category == "etf" and same_index(desc):
                reason, detail = "same_index", same_index(desc) or ""
            elif category == "etf" and index_unknown(desc):
                reason = "index_unknown"
            rows.append({"stratum": f"{category} {suffix} {currency}", "xtb_symbol": r.symbol, "yahoo_symbol": r.yahoo,
                         "kind": "stock" if category == "acțiuni" else "etf",  # i18n: date
                         "country": COUNTRY.get(suffix, suffix), "currency": currency, "description": desc,
                         "reason": reason, "detail": detail, "sha256": _order(r.yahoo)})
    out = pd.DataFrame(rows)
    dup = (out.reason == "") & out.duplicated(["stratum", "yahoo_symbol"])
    out.loc[dup, "reason"] = "duplicate"
    return out


def targets(cls: pd.DataFrame) -> dict[str, int]:
    """Câte se iau pe grupă: ETF-urile = ținta × (rămase după excluderea pe indice / eligibile înainte de ea), rotunjit,
    și doar din :data:`ETF_COUNTRIES`; locurile eliberate trec la acțiuni proporțional cu ținta lor (resturile cele mai
    mari), deci totalul rămâne 50."""
    base = {f"{c} {s} {m}": n for c, s, m, n in STRATA}
    out = dict(base)
    freed = 0
    for name in base:
        if name.startswith("etf"):
            g = cls[cls.stratum == name]
            eligible = int(g.reason.isin(["", "same_index", "index_unknown"]).sum())
            kept = int((g.reason == "").sum())
            country = name.split()[1]
            out[name] = (math.floor(base[name] * kept / eligible + 0.5)  # de la jumătate în sus
                         if eligible and country in ETF_COUNTRIES else 0)
            freed += base[name] - out[name]
    stocks = [n for n in base if not n.startswith("etf")]
    total = sum(base[n] for n in stocks)
    shares = {n: freed * base[n] / total for n in stocks}
    extra = {n: int(shares[n]) for n in stocks}
    for n in sorted(stocks, key=lambda n: (-(shares[n] - extra[n]), -base[n]))[:freed - sum(extra.values())]:
        extra[n] += 1
    for n in stocks:
        out[n] = base[n] + extra[n]
    return out


def propose(cls: pd.DataFrame, take: dict[str, int]) -> pd.DataFrame:
    """Lista ordonată: pe grupă, candidații (fără motiv de excludere) în ordinea SHA-256, primii
    :func:`candidate_factor` × N."""
    parts = []
    for name, n in take.items():
        g = cls[(cls.stratum == name) & (cls.reason == "")].sort_values("sha256").head(candidate_factor(name) * n)
        parts.append(g.assign(take=n, rank=range(1, len(g) + 1)))
    out = pd.concat(parts, ignore_index=True)
    return out[["stratum", "rank", "take", "xtb_symbol", "yahoo_symbol", "kind", "country", "currency", "description",
                "sha256"]]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--instruments", type=Path, default=ROOT / "brokers" / "xtb" / "instruments.csv")
    p.add_argument("--universe", type=Path, default=HERE / "universe.csv")
    p.add_argument("--out", type=Path, default=ROOT / "out" / "m12_holdout_propunere.csv")
    p.add_argument("--excluded", type=Path, default=ROOT / "out" / "m12_holdout_excluse.csv")
    args = p.parse_args(argv)
    cls = classify(pd.read_csv(args.instruments), pd.read_csv(args.universe))
    take = targets(cls)
    out = propose(cls, take)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(args.out, index=False, encoding="utf-8", lineterminator="\n")
    excluded = cls[cls.reason.isin(["same_index", "index_unknown", "crypto", "futures", "levered", "adr",
                                    "same_issuer"])]
    excluded.drop(columns=["sha256"]).to_csv(args.excluded, index=False, encoding="utf-8", lineterminator="\n")
    print(f"{len(out)} candidați → {args.out}; {len(excluded)} excluse (cu motiv) → {args.excluded}")
    summary = cls.pivot_table(index="stratum", columns="reason", values="xtb_symbol", aggfunc="count", fill_value=0)
    summary["take"] = pd.Series(take)
    summary["listed"] = out.groupby("stratum").size()
    print(summary.to_string())
    print(f"total de luat: {sum(take.values())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
