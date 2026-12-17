"""Misiunea 12 (etapa 6), refăcut în 12.1: lista ordonată de candidați pentru setul de rezervă — doar criterii
structurale, fără prețuri, deterministă; ETF-urile pe același indice ca universul excluse, ponderea lor redusă."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import holdout_proposal as hp  # noqa: E402

UNIVERSE = pd.DataFrame({"symbol": ["AAPL", "GOOGL", "BMW.DE", "INGA.AS", "SPY", "GLD"], "kind": ["stock"] * 4 + ["etf"] * 2,
                         "region": ["US", "US", "EU", "EU", "US", "US"],
                         "name": ["Apple", "Alphabet", "BMW", "ING", "SPDR S&P 500", "SPDR Gold Shares"]})


def _row(symbol: str, category: str, currency: str, description: str, close_only: str = "false") -> dict:
    return {"symbol": symbol, "category": category, "currency": currency, "description": description,
            "close_only": close_only}


def _instruments() -> pd.DataFrame:
    rows = [_row(f"S{i:02d}.US", "acțiuni", "USD", f"Firma {i} Inc") for i in range(80)]
    for suffix, cur in (("DE", "EUR"), ("FR", "EUR"), ("NL", "EUR"), ("ES", "EUR"), ("IT", "EUR"), ("CH", "CHF")):
        rows += [_row(f"E{i}{suffix}.{suffix}", "acțiuni", cur, f"Companie {suffix}{i} SA") for i in range(12)]
    rows += [_row(f"F{i:02d}.US", "etf", "USD", f"Fund Theme{i} ETF") for i in range(30)]
    rows += [_row("G0.DE", "etf", "EUR", "iShares, UCITS, DIST, EUR CFD"),  # indicele nu reiese din descriere
             _row("G1.DE", "etf", "EUR", "iShares MSCI Korea UCITS ETF"),
             _row("LEV.US", "etf", "USD", "ProShares Ultra 3x Long ETF"),
             _row("SHRT.US", "etf", "USD", "ProShares Short S&P500 ETF"),
             _row("BWZ.US", "etf", "USD", "SPDR Bloomberg Short Term Intl Treasury Bd ETF"),  # scadență, nu levier
             _row("IVV.US", "etf", "USD", "iShares Core S&P 500 ETF CFD"),  # același indice ca SPY
             _row("IAU.US", "etf", "USD", "iShares Gold Trust ETF CFD"),  # aur fizic, ca GLD
             _row("GDX.US", "etf", "USD", "VanEck Gold Miners ETF"),  # minele de aur: alt indice
             _row("IBIT.US", "etf", "USD", "iShares Bitcoin Trust"),
             _row("VXX.US", "etf", "USD", "iPath S&P 500 VIX Short-Term Futures ETN"),
             _row("AAPL.US", "acțiuni", "USD", "Apple Inc"),
             _row("AAP.US", "acțiuni", "USD", "Advance Auto Parts Inc"),  # simbol vecin, altă companie
             _row("GOOG.US", "acțiuni", "USD", "Alphabet Inc Class C"),
             _row("OLD.US", "acțiuni", "USD", "Old Corp", "true"),
             _row("BABA.US", "acțiuni", "USD", "Alibaba - ADR"),
             _row("RYAAY.US", "acțiuni", "USD", "Ryanair Holdings PLC"),  # ADR după simbol (a cincea literă „Y”)
             _row("BMW.DE", "acțiuni", "EUR", "Bayerische Motoren Werke AG"),
             _row("BMW3.DE", "acțiuni", "EUR", "Bayerische Motoren Werke AG Vz"),  # altă clasă, numele nu apare
             _row("P911.DE", "acțiuni", "EUR", "Dr Ing hc F Porsche AG"),  # „Ing” ≠ „ING”
             _row("HOLD.US", "acțiuni", "USD", "Holding Co")]  # „ING” doar ca subșir
    return pd.DataFrame(rows)


def test_reasons_for_each_exclusion() -> None:
    cls = hp.classify(_instruments(), UNIVERSE).set_index("xtb_symbol")
    expected = {"AAPL.US": "universe", "GOOG.US": "same_issuer", "BMW3.DE": "same_issuer", "OLD.US": "close_only",
                "BABA.US": "adr", "RYAAY.US": "adr", "LEV.US": "levered", "SHRT.US": "levered", "IBIT.US": "crypto", "VXX.US": "futures",
                "IVV.US": "same_index", "IAU.US": "same_index", "G0.DE": "index_unknown"}
    for symbol, reason in expected.items():
        assert cls.loc[symbol, "reason"] == reason, (symbol, cls.loc[symbol, "reason"])
    for symbol in ("AAP.US", "P911.DE", "HOLD.US", "BWZ.US", "GDX.US", "G1.DE"):
        assert cls.loc[symbol, "reason"] == "", (symbol, cls.loc[symbol, "reason"])
    assert cls.loc["IVV.US", "detail"] == "SPY" and cls.loc["IAU.US", "detail"] == "GLD"


def test_ordered_list_twice_the_target_by_sha256_and_reduced_etf_weight() -> None:
    inst = _instruments()
    cls = hp.classify(inst, UNIVERSE)
    take = hp.targets(cls)
    assert sum(take.values()) == 50
    # ETF SUA: 32 rămase (30 tematice + BWZ + GDX) din 34 eligibile (IVV, IAU pe indicele universului) → 14 × 32/34 =
    # 13,2 → 13; DE: 0 (ETF-uri doar din SUA, misiunea 12.2); cele 2 locuri eliberate → acțiunile SUA și DE (resturile)
    assert take["etf US USD"] == 13 and take["etf DE EUR"] == 0
    assert take["acțiuni US USD"] == 21 and take["acțiuni DE EUR"] == 5
    assert sum(v for k, v in take.items() if k.startswith("acțiuni")) == 37
    out = hp.propose(cls, take)
    for name, g in out.groupby("stratum"):
        factor = 3 if name.split()[1] in ("NL", "ES", "IT", "CH") else 2  # misiunea 12.2: 3× la grupele mici
        assert hp.candidate_factor(name) == factor
        assert len(g) == min(factor * take[name], int(((cls.stratum == name) & (cls.reason == "")).sum()))
        assert list(g["rank"]) == list(range(1, len(g) + 1)) and g.sha256.is_monotonic_increasing
        assert all(h == hashlib.sha256(s.encode()).hexdigest() for h, s in zip(g.sha256, g.yahoo_symbol))
    assert out.yahoo_symbol.is_unique and set(out.yahoo_symbol).isdisjoint(set(UNIVERSE.symbol))
    shuffled = hp.classify(inst.sample(frac=1.0, random_state=7), UNIVERSE)
    assert hp.propose(shuffled, hp.targets(shuffled)).equals(out)  # ordinea tabelului nu contează
    assert list(out.columns) == ["stratum", "rank", "take", "xtb_symbol", "yahoo_symbol", "kind", "country",
                                 "currency", "description", "sha256"]


def test_download_rule_never_uses_returns_or_volatility() -> None:
    rule = hp.DOWNLOAD_RULE.lower()
    assert "01.10.2011" in rule and "34.887.395" in rule and "10 zile" in rule and "primii n" in rule
    assert hp.LIQUIDITY_MIN == 34_887_395.0  # minimul acțiunilor din univers (PHIA.AS, data_quality.md)
    assert "volatil" not in rule and "randament" not in rule
