"""Misiunea 31: un CFD pe marfă și o acțiune cu aceeași formă Yahoo.

Înainte, importatorul, încărcarea profilului și indexul de căutare țineau numele brokerului și forma Yahoo în aceleași
chei: un CFD pe marfă (categoria „mărfuri”) avea cheia numelui lui, iar o acțiune cu sufixul bursei avea aceeași formă
Yahoo → CFD-ul cădea din preset ca „dublură”. Acum cele două stau separat (``broker.SymbolKeys``): un CFD pe
indice / valută / marfă / cripto nu are formă Yahoo automată, deci CFD-ul intră în preset, e legat de contractul
futures (cu avertismentul de bază), iar numele tastat rămâne simbolul Yahoo (acțiunea), cu o notă „pentru marfă
folosește simbolul futures”. Pentru toate celelalte rânduri căutarea dă exact același rând ca înainte.

Aici: partea generică (cheile, importatorul cu valori inventate, textele de cantitate). Partea care verifică
presetul XTB e în ``test_xtb_m31_gold.py`` (privat, misiunea 32).
"""

from __future__ import annotations

import pytest

import broker
import i18n
import symbol_links
from brokers.importers import xtb_pdf


@pytest.fixture(autouse=True)
def _fresh_links():
    symbol_links.clear_cache()
    yield
    symbol_links.clear_cache()


# --------------------------------------------------------------------------- #
# Cheile: numele brokerului și forma Yahoo, separat
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("first, second", [(("QRGLD.US", "acțiuni"), ("QRGLD", "mărfuri")),
                                           (("QRGLD", "mărfuri"), ("QRGLD.US", "acțiuni"))])
def test_a_commodity_name_may_be_the_yahoo_form_of_a_share(first: tuple[str, str], second: tuple[str, str]) -> None:
    keys = broker.SymbolKeys()
    keys.add(first[0], "cfd", first[1], first[0])
    assert keys.clash(second[0], "cfd", second[1]) is None


@pytest.mark.parametrize("a, b, key", [
    (("AAPL.US", "acțiuni"), ("AAPL", "acțiuni"), "AAPL"),  # numele unei acțiuni = forma Yahoo a alteia: dublură
    (("AAPL", "acțiuni"), ("AAPL.US", "acțiuni"), "AAPL"),
    (("SAP.DE", "acțiuni"), ("SAP.DE", "etf"), "SAP.DE"),
    (("QRGLD", "mărfuri"), ("QRGLD", "mărfuri"), "QRGLD"),  # același nume: dublură, la orice categorie
    (("VOD.UK", "acțiuni"), ("VOD.L", "acțiuni"), "VOD.L"),  # aceeași formă Yahoo
])
def test_real_duplicates_are_still_duplicates(a: tuple[str, str], b: tuple[str, str], key: str) -> None:
    keys = broker.SymbolKeys()
    keys.add(a[0], "cfd", a[1], a[0])
    assert keys.clash(b[0], "cfd", b[1]) == (a[0], key)
    assert keys.clash(b[0], "shares", b[1]) is None  # alt tip: nu e dublură (ca înainte)


def test_the_table_loader_keeps_the_commodity_and_still_rejects_a_real_duplicate() -> None:
    columns = ["symbol", "kind", "currency", "category"]
    ok, problems = broker.parse_instruments([
        {"symbol": "QRGLD.US", "kind": "cfd", "currency": "USD", "category": "acțiuni"},
        {"symbol": "QRGLD", "kind": "cfd", "currency": "USD", "category": "mărfuri"},
    ], columns)
    assert not problems and [s.symbol for s in ok] == ["QRGLD.US", "QRGLD"]
    _, problems = broker.parse_instruments([
        {"symbol": "AAPL.US", "kind": "cfd", "currency": "USD", "category": "acțiuni"},
        {"symbol": "AAPL", "kind": "cfd", "currency": "USD", "category": "acțiuni"},
    ], columns)
    assert len(problems) == 1 and "AAPL" in problems[0]


def test_the_xtb_importer_keeps_a_commodity_cfd_next_to_a_share_with_the_same_yahoo_form() -> None:
    # rânduri inventate (simboluri, ore, minim, procente, valoarea lotului), aceeași formă ca tabelele brokerului;
    # perechea reală din preset e în test_xtb_m31_gold.py (privat)
    stock = {"QRGLD.US": {"currency": "USD", "min_trade_value": 35.0, "commission_min": 0.0, "commission_pct": 0.0,
                          "spread_floor_pct": 0.0018, "fx_fee_pct": 0.0032, "hours": "09:10 - 16:40 Lu - Vi",
                          "description": "CLOSE ONLY / QR Gold Mining Corp CFD (inventat)", "category": "acțiuni",
                          "close_only": True}}
    cfd = {"QRGLD": {"currency": "USD", "description": "Metal inventat", "category": "mărfuri",
                     "hours": "02:30 am - 09:30 pm", "nominal": "Nivelul Instrumentului * USD 40", "spread_note": ""}}
    specs, problems = xtb_pdf.build_specs(stock, {"QRGLD.US": (-0.0005111, -7.11e-05, True)}, cfd,
                                          {"QRGLD": (-0.0007111, -0.0000911, "")})
    assert sorted(s.symbol for s in specs) == ["QRGLD", "QRGLD.US"]
    assert not any("aceeași cheie" in p for p in problems)


# --------------------------------------------------------------------------- #
# Textele de cantitate (găsite pe analiza reală a aurului): pasul de o unitate nu e „1 unități” și nici „acțiuni”
# --------------------------------------------------------------------------- #
def test_one_unit_is_singular_and_units_take_de() -> None:
    from sizing import PositionSizing

    def q(shares: float, lot: float, share_units: bool) -> str:
        return PositionSizing(shares, 1.0, 0.1, 1.0, 0.01, False, lot_size=lot, share_units=share_units).quantity_text

    with i18n.using("ro"):
        # pași de lot inventați (un lot = 40 de unități)
        assert broker._lots_text(0.025, 1.0, 40.0) == "0,025 loturi = 1 unitate (un lot = 40 × prețul)"
        assert broker._lots_text(0.005, 0.2, 40.0).startswith("0,005 loturi = 0,2 unități")
        assert [q(3, 1, True), q(3, 1, False), q(1, 1, False), q(20, 1, False), q(2000, 1000, False)] == \
            ["3 acțiuni", "3 unități", "1 unitate", "20 de unități", "2.000 de unități"]
        assert q(0.0121, 0.0001, True) == "0,0121 unități"  # zecimalele afișate: fără „de”, ca înainte
    with i18n.using("en"):
        assert broker._lots_text(0.025, 1.0, 40.0) == "0.025 lots = 1 unit (one lot = 40 × the price)"
        assert [q(1, 1, False), q(20, 1, False)] == ["1 unit", "20 units"]
