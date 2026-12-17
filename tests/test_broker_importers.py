"""Teste pentru importatori (brokers/importers): XTB pe text/tabele SINTETICE care imită formatul PDF-urilor (fără
PDF-uri reale, fără rețea) și importatorul generic cu ``mapping.toml``."""

from __future__ import annotations

import datetime as dt
import math
import tomllib
from pathlib import Path

import pandas as pd
import pytest

from broker import CLOSE_ONLY_PREFIX, load_broker, parse_profile, resolve_instrument_config, toml_dumps
from brokers.importers import generic_csv, xtb_pdf
from brokers.importers.xtb_pdf import (
    DocumentReport,
    build_profile,
    build_specs,
    classify,
    document_date,
    number,
    parse_cfd_specs,
    parse_fees,
    parse_other_swaps,
    parse_stock_specs,
    parse_stock_swaps,
    short_rule_categories,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "brokers" / "example"

# --------------------------------------------------------------------------- #
# Mini-documente SINTETICE: structura textului extras de pdfplumber din PDF-urile XTB (frazele pe care le caută
# parserul), cu valori și date INVENTATE (misiunea 32: nicio valoare din documentele XTB în testele exportate)
# --------------------------------------------------------------------------- #
SPECS_P1 = """Tabel Specificații - Acțiuni CFD, ETF CFD - activ din 01.03.2026
Cuprins
Acțiuni CFD pagina 1
ETF CFD pagina 2
Acțiuni CFD
Instrument Taxă inclusă în conversia valutară a Program de Zile de
Descriere Monedă Valoarea minimă a tranzacției Comision minim Comision (% din valoarea tranzacției) Markup inclus în Spread
SAP.DE SAP SE EUR 15 EUR 0 0 0.15% 0.32% 08:15 - 16:45 Lu - Vi
AAPL.US Apple Inc USD 15.0 USD 0 0 0.15% 0.32% 14:45 - 21:15 Lu - Vi
QRCLS.US* CLOSE ONLY / Inventat Close Inc CFD USD 15 USD 0 0 0.15% 0.32% 14:45 - 21:15 Lu - Vi
QRWIR.DE* CLOSE ONLY / Inventat Wire AG CFD EUR 15 EUR 0 0 0.15% 0.32% - Lu - Vi
QRENL.IT Inventat Energia SpA EUR 0 EUR 0 0 0.15% 0.32% 08:15 - 16:45 Lu - Vi
QRBNK.IT* Inventat Banca SpA EUR 0 EUR 0 0 0.15% 0.32% 08:15 - 16:45 Lu - Vi
BAD.DE Rând stricat fără coloane
"""
SPECS_P2 = """ETF-uri CFD
Instrument Taxă inclusă în conversia valutară a Program de Zile de
SPY.US SPDR S&P 500 ETF (Dist, USD) CFD USD 15 USD 0 0 0.15% 0.32% 14:45 - 21:15 Lu - Vi
SAP.DE SAP SE duplicat EUR 15 EUR 0 0 0.15% 0.32% 08:15 - 16:45 Lu - Vi
4. Instrumentele Financiare marcate cu un asterisc sunt cotate în mod close only.
"""
STOCK_SWAPS = """Tabela ratelor punctelor swap pe instrumente derivate Acțiuni CFD și
ETF CFD
În vigoare din
02.03.2026
2. Pentru pozițiile SHORT pe instrumente Acțiuni CFD și ETF CFD, valoarea Costurilor de finanțare nu poate fi pozitivă.
Insturment Poziție Long Poziție Short
SAP.DE -0.06456% -0.01034% Da
AAPL.US -0.04111% -0.00888% Da
SPY.US -0.04111% -0.00888% Nu
ORPH.US -0.04111% -0.00888% Da
QRENL.IT 0.00000% 0.00000% Nu
STRICAT.DE -0.0x% -0.01034% Da
"""
OTHER_SWAPS = """TABELUL PUNCTELOR SWAP ȘI FINANȚĂRII PESTE NOAPTE
În vigoare din 02.03.2026
Poziție SHORT Poziție LONG
-0.002468% -0.001357%
Tabela ratelor punctelor swap
INSTRUMENTE Poziție LONG Poziție SHORT
EURUSD -0.003111% -0.000777%
CADMXN -0.031222% 0.001333%
HUF 1 Week Deposit pentru HUF, Marja: 3.70%, bază: 360
3.4 Pentru pozițiile SHORT pe instrumentele de tip CFD, valoarea Costurilor de finanțare nu poate fi pozitivă.
10 000 × 10 × 0.5 × -0.001111% × 1.10 = -0.61 USD
Tabelul ratelor punctelor swap pe instrumente derivate CFD pe Indici
INSTRUMENTE Poziție LONG Poziție SHORT
QRX500 -0.009111% -0.001444%
QRX40 -0.027111% -0.001222%
XX99 -0.02% x%
Tabelul ratelor punctelor swap pe instrumente derivate CFD pe Mărfuri
QRMETAL -0.015111% -0.005111%
Tabela ratelor punctelor swap pe instrumente derivate CFD pe Criptoactive
QRCOIN -0.041111% -0.011111%
"""
HEADER9 = ["Instrument\nCFD", "Instrument\nsuport", "Valoarea\nnominală", "PIP", "Pas", "Min", "Pas lot", "Ore", "Spread"]
CFD_PAGES = [
    ("Tabel de Specificații pentru contracte CFD pe valute, mărfuri, indici,\nși criptoactive – din 05.02.2026\n"
     "CFD-uri pe valute", [[HEADER9, ["EURUSD", "EURUSD", "EUR 100 000", "0.0001", "0.00001", "0.01", "0.01",
                                      "24 h de Luni 01:00\nam până Vineri", "Variabil"]]]),
    ("CFD-uri pe indici", [[HEADER9, ["QRX500", "Index\ninventat 500", "Nivelul\nInstrumentului *\nUSD 15", "1", "0.1",
                                      "0.01", "0.01", "01:40 am – 10:45 pm", "Variabil"],
                            ["QRX40", "Index inventat", "Nivelul Instrumentului fără monedă", "1", "1", "0.01",
                             "0.01", "7:45 - 21:30", "Variabil"],
                            ["Notă: (*) vezi mai jos", None, None, None, None, None, None, None, None]]]),
    ("CFD-uri pe criptoactive", [[HEADER9, ["QRTOK.24H7*", "acțiuni tokenizate", "Nivelul Instrumentului * USD 7",
                                            "0.01", "0.5", "0.5", "0.5", "24 h", "Variabil"]],
                                 [["QRX2000", "0.01", "0.01"]]]),
]
FEES = """TABELUL DE COMISIOANE ȘI TAXE
În vigoare din 03.03.2026
1.GENERAL
Taxă fixă legată de valoarea noțională a tranzacției, în conformitate cu tabelul de mai
jos7):
Valoarea tranzacției Taxe
0-1,999 EUR 0,20 EUR
2,000- 3,999 EUR 0,40 EUR
Comision dedus din rulajul pentru următoarele
instrumente CFD: QRIT40
4,000- 7,999 EUR 0,80 EUR
peste 8,000 EUR 4 EUR
1) Numai dacă două dintre aceste condiții sunt îndeplinite simultan
2.INSTRUMENTELE PIEȚEI ORGANIZATE (OMI
Comision valabil până în momentul atingerii rulajului Comision aplicabil pentru fiecare tranzacție realizată după
de 50000 EUR în interiorul unei luni, cumulativ pe depășirea plafonului de rulaj de 50000 EUR în interiorul unei
0%, minim 0 EUR 0.12%, minim 6 EUR 0.32%
Comisioane și taxe impuse de autoritățile locale
Franța Taxa pe Tranzacții Financiare din Franța (FTT) 0,35% din valoarea acțiunilor cumpărate 2)
Spania Taxa pe Tranzacții Financiare din Spania 0,15% din valoareaacțiunilor cumpărate 3)
SUA Taxa Sec (Sec Fee) 0.00191 % din valoarea titlurilor de valoare
vândute
Marea Britanie Taxă de Timbru (Stamp Duty Reserve Tax
pentru 0,9% din valoarea de cumpărare a tranzacției
acțiunile companiilor cu sediul în Irlanda) 0,45% din valoarea de cumpărare a tranzacției
Taxă de Timbru (Stamp Duty Reserve Tax 1,2 GBP pe tranzacție dacă valoarea totală a
pentru acțiunile companiilor cu sediul în afara tranzacției relevante este mai mare de 8
Irlandei) 000 GBP 4)
Italia Taxa pe Tranzacții Financiare din Italia (FTT) 0,12% din valoarea acțiunilor cumpărate 5)
2) Taxa FTT se aplică achizițiilor nete de acțiuni ale companiilor cu o capitalizare de piață mai mare de 1 miliard de euro
5) Taxa nu se aplică achizițiilor nete de acțiuni ale companiilor cu o capitalizare mai mică decât 500 milioane EUR
Impozite reținute la sursă
plătitorul de impozit este obligat să aplice cea
mai mare rată impozitare prevăzută de reglementările locale (de exemplu, 22% pentru acțiunile listate în Cehia, 20% pentru acțiunile listate în Portugalia). Excepție de
la cele de mai sus pot face acțiunile listate în SUA, pentru care Clientul are posibilitatea completării formularului W-8BEN.
3. TABELUL DE COMISIOANE ȘI TAXE PENTRU
Acțiuni CFD US 0,00% din valoarea tranzacției, minim 0 USD* 0.15% 18.00% 0.32% 5
Acțiuni CFD Italia 0.15% 16.00%
Valoarea tranzacției Taxă
0-2,000 EUR 0,20 EUR
2,000- 4,000 EUR 0,40 EUR
4,000- 8,000 EUR 0,80 EUR
peste 8,000 EUR 4 EUR
Acțiuni CFD Elveția 0,00% din valoarea tranzacției, minim 0 EUR* 0.15% 22.00% 0.32% 5
"""


# --------------------------------------------------------------------------- #
# XTB: funcțiile de parsare
# --------------------------------------------------------------------------- #
def test_number_and_dates() -> None:
    assert [number(x) for x in ("0.35%", "0,4%", "45.0 EUR", "100 000", "2,500", "0,25", "-0.01234", "1,000,000")] == \
        [0.35, 0.4, 45.0, 100000.0, 2500.0, 0.25, -0.01234, 1e6]
    with pytest.raises(ValueError):
        number("x%")
    assert document_date(SPECS_P1) == dt.date(2026, 3, 1) and document_date(STOCK_SWAPS) == dt.date(2026, 3, 2)
    assert document_date(CFD_PAGES[0][0]) == dt.date(2026, 2, 5) and document_date("fără dată") is None
    assert [classify(t) for t in (SPECS_P1, CFD_PAGES[0][0], STOCK_SWAPS, OTHER_SWAPS, FEES, "altceva")] == \
        ["stock_specs", "cfd_specs", "stock_swaps", "other_swaps", "fees", None]


def test_stock_specs_rows_sections_close_only_and_unparsed() -> None:
    rows, unparsed = parse_stock_specs([SPECS_P1, SPECS_P2])
    assert list(rows) == ["SAP.DE", "AAPL.US", "QRCLS.US", "QRWIR.DE", "QRENL.IT", "QRBNK.IT", "SPY.US"]
    sap = rows["SAP.DE"]
    assert (sap["currency"], sap["min_trade_value"], sap["spread_floor_pct"], sap["fx_fee_pct"]) == ("EUR", 15, 0.0015, 0.0032)
    assert sap["hours"] == "08:15 - 16:45 Lu - Vi" and sap["category"] == "acțiuni"
    assert rows["SPY.US"]["category"] == "etf" and rows["QRCLS.US"]["close_only"] and rows["QRWIR.DE"]["hours"] == ""
    assert rows["QRENL.IT"]["min_trade_value"] == 0
    # asteriscul singur (fără „CLOSE ONLY” în descriere) = close only (nota 4 a specificațiilor XTB); simbolul fără „*”
    assert rows["QRBNK.IT"]["close_only"] is True and "CLOSE ONLY" not in rows["QRBNK.IT"]["description"]
    assert rows["SAP.DE"]["close_only"] is False and rows["QRENL.IT"]["close_only"] is False
    assert any("BAD.DE Rând stricat" in u and u.startswith("pagina 1") for u in unparsed)
    assert any("SAP.DE apare de două ori" in u for u in unparsed) and len(unparsed) == 2


def test_stock_and_other_swaps() -> None:
    swaps, bad = parse_stock_swaps([STOCK_SWAPS])
    assert swaps["SAP.DE"] == pytest.approx((-0.0006456, -0.0001034, True))  # −0,06456% / −0,01034% din tabel
    assert swaps["SPY.US"][2] is False and len(swaps) == 5 and len(bad) == 1 and "STRICAT.DE" in bad[0]
    other, bad = parse_other_swaps([OTHER_SWAPS])
    assert other["EURUSD"][:2] == pytest.approx((-0.00003111, -0.00000777)) and other["EURUSD"][2] == "valute"
    assert other["CADMXN"][1] > 0  # forex: short poate fi credit
    assert other["QRX500"][2] == "indici" and other["QRMETAL"][2] == "mărfuri" and other["QRCOIN"][2] == "criptoactive"
    assert bad == ["pagina 1: XX99 -0.02% x%"]  # rata de bază („Marja: 3.70%”) și exemplul de calcul nu sunt rânduri
    assert short_rule_categories(STOCK_SWAPS, OTHER_SWAPS) == ["acțiuni", "etf", "indici", "mărfuri"]
    assert short_rule_categories("", "") == []


def test_cfd_spec_tables() -> None:
    rows, unparsed, notes = parse_cfd_specs(CFD_PAGES)
    assert rows["EURUSD"]["currency"] == "USD" and rows["EURUSD"]["category"] == "valute"  # moneda cotată a perechii
    assert rows["QRX500"]["currency"] == "USD" and rows["QRX500"]["category"] == "indici"
    assert rows["QRX500"]["hours"] == "01:40 am – 10:45 pm"
    assert rows["QRTOK.24H7"]["category"] == "criptoactive" and "marcat cu *" in rows["QRTOK.24H7"]["spread_note"]
    assert "QRX40" not in rows and any("QRX40: moneda nu apare" in u for u in unparsed)
    assert any("Notă" in u for u in unparsed) and notes == [
        "1 tabele cu alt format (nu cele 9 coloane ale specificațiilor) nu au fost interpretate"]


def test_fees_rules_and_missing() -> None:
    frag, found, missing = parse_fees(FEES)
    assert frag["commission"]["shares"] == {"pct": 0.0, "min": 0.0, "monthly_free_turnover": 50000.0,
                                            "pct_above": 0.0012, "min_above": 6.0, "document": "fees"}
    assert frag["commission"]["cfd"] == {"pct": 0.0, "min": 0.0, "document": "fees"}
    assert frag["defaults"]["cfd"] == {"spread_floor_pct": pytest.approx(0.0015)}
    assert frag["fx_fee"]["cfd"]["on"] == "pnl" and frag["fx_fee"]["shares"] == {"pct": 0.0032, "on": "value",
                                                                                 "document": "fees"}
    taxes = {t["name"]: t for t in frag["taxes"]}
    assert taxes["FTT Franța"]["pct"] == pytest.approx(0.0035) and "1 mld" in taxes["FTT Franța"]["condition"]
    assert taxes["FTT Spania"]["pct"] == pytest.approx(0.0015)
    assert taxes["FTT Italia"]["pct"] == pytest.approx(0.0012) and "500 mil" in taxes["FTT Italia"]["condition"]
    assert taxes["Taxa SEC (SUA)"]["side"] == "sell" and taxes["Taxa SEC (SUA)"]["pct"] == pytest.approx(0.0000191)
    assert taxes["Taxa de timbru (Marea Britanie)"]["pct"] == pytest.approx(0.0045)
    assert "Irlanda plătesc 0.9%" in taxes["Taxa de timbru (Marea Britanie)"]["condition"]
    assert (taxes["Taxa PTM (Marea Britanie)"]["fixed"], taxes["Taxa PTM (Marea Britanie)"]["above"]) == (1.2, 8000.0)
    assert taxes["FTT Italia (CFD pe acțiuni)"]["tiers"] == [[2000.0, 0.2], [4000.0, 0.4], [8000.0, 0.8],
                                                             [math.inf, 4.0]]
    # secțiunea 1: aceeași taxă pe trepte pentru CFD-ul QRIT40 („0-1,999 / 2,000-3,999” → limitele 2 000, 4 000, …)
    ita = taxes["FTT Italia (CFD QRIT40)"]
    assert ita["suffixes"] == ["QRIT40"] and ita["kinds"] == ["cfd"] and ita["side"] == "both"
    assert ita["tiers"] == [[2000.0, 0.2], [4000.0, 0.4], [8000.0, 0.8], [math.inf, 4.0]]
    # taxa pe echivalentul dividendelor la CFD long, pe piață (coloana de după markup), și acțiunile reale (OMI)
    divs = {d["name"]: d for d in frag["dividend_tax"]}
    assert list(divs) == ["Acțiuni CFD US", "Acțiuni CFD Italia", "Acțiuni CFD Elveția"]
    assert (divs["Acțiuni CFD US"]["countries"], divs["Acțiuni CFD US"]["rate"]) == (["US"], pytest.approx(0.18))  # 18,00% din tabel
    assert divs["Acțiuni CFD Italia"]["rate"] == pytest.approx(0.16) and divs["Acțiuni CFD Elveția"]["countries"] == ["CH"]
    shares = frag["dividends"]
    assert shares["shares_examples"] == {"CZ": pytest.approx(0.22), "PT": pytest.approx(0.20)}
    assert "cea mai mare rată" in shares["shares_note"] and "W-8BEN" in shares["shares_note"]
    assert missing == [] and len(found) == 12
    _, found, missing = parse_fees("Tabel gol\nÎn vigoare din 01.01.2026")
    assert found == [] and "taxa SEC (SUA)" in missing and len(missing) == 12


def assemble(tmp_path: Path):  # type: ignore[no-untyped-def]
    stock, _ = parse_stock_specs([SPECS_P1, SPECS_P2])
    swaps, _ = parse_stock_swaps([STOCK_SWAPS])
    cfd, _, _ = parse_cfd_specs(CFD_PAGES)
    other, _ = parse_other_swaps([OTHER_SWAPS])
    cats = short_rule_categories(STOCK_SWAPS, OTHER_SWAPS)
    specs, problems = build_specs(stock, swaps, cfd, other, cats)
    fees, _, _ = parse_fees(FEES)
    reports = [DocumentReport(k, f"{k}.pdf", 1, dt.date(2026, 3, 9), dt.date(2026, 3, 10))
               for k in ("stock_specs", "stock_swaps", "cfd_specs", "other_swaps", "fees")]
    profile = build_profile(fees, reports, "EUR", cats, dt.date(2026, 3, 10))
    return specs, problems, profile


def test_build_specs_merges_swaps_and_reports_gaps(tmp_path: Path) -> None:
    specs, problems, _ = assemble(tmp_path)
    by = {s.symbol: s for s in specs}
    assert by["SAP.DE"].swap_long_daily_pct == pytest.approx(-0.0006456) and by["SAP.DE"].shortable is True
    assert by["SAP.DE"].source == "stock_specs;stock_swaps"
    assert by["QRCLS.US"].swap_long_daily_pct is None and by["QRCLS.US"].close_only is True
    assert "close only" not in by["QRCLS.US"].notes  # în coloana close_only, nu în note
    assert by["QRBNK.IT"].close_only is True and by["SAP.DE"].close_only is False
    assert by["EURUSD"].close_only is None  # specificațiile CFD (valute, indici) nu au marcajul
    assert by["QRENL.IT"].notes == "swap 0 în tabelul XTB"
    assert by["EURUSD"].source == "cfd_specs;other_swaps" and "volum în loturi" in by["EURUSD"].notes
    assert any("fără swap" in p and "QRCLS.US" in p for p in problems)
    assert any("ORPH.US" in p and "lipsesc din specificații" in p for p in problems)
    assert any("QRMETAL" in p and "QRCOIN" in p for p in problems)  # swap fără specificație CFD
    assert not any("aceeași cheie" in p for p in problems)  # misiunea 31: nicio dublură falsă


def test_end_to_end_profile_loads_and_resolves(tmp_path: Path) -> None:
    from broker import write_instruments_csv

    specs, _, profile = assemble(tmp_path)
    text = toml_dumps(profile, header=xtb_pdf.GENERATED_MARKER)
    parsed, problems = parse_profile(tomllib.loads(text), "xtb", tmp_path)
    assert problems == [] and parsed.short_swap_never_positive == ("acțiuni", "etf", "indici", "mărfuri")
    root = tmp_path / "brokers"
    (root / "xtb").mkdir(parents=True)
    (root / "xtb" / "profile.toml").write_text(text, encoding="utf-8")
    write_instruments_csv(specs, root / "xtb" / "instruments.csv")
    broker = load_broker("xtb", root)
    res = resolve_instrument_config("AAPL", broker, kind="cfd", today=dt.date(2026, 3, 15))
    cfg = res.config
    assert cfg.financing_daily_rate == pytest.approx(0.0004111) and cfg.spread_pct == pytest.approx(0.0015)
    assert (cfg.fx_fee_pct, cfg.fx_base, cfg.min_trade_value) == (0.0032, "pnl", 15)
    assert res.spread_is_floor and not any("zile (prag" in w for w in res.warnings)
    it = resolve_instrument_config("QRENL.MI", broker, kind="cfd", today=dt.date(2026, 3, 15)).config
    assert it.taxes and it.taxes[0].amount(3000) == 0.4
    sh = resolve_instrument_config("VOD.L", broker, kind="shares", today=dt.date(2026, 3, 15)).config
    assert {t.name for t in sh.taxes} == {"Taxa de timbru (Marea Britanie)", "Taxa PTM (Marea Britanie)"}
    assert sh.commission_threshold_eur == 50000 and sh.fx_fee_pct == 0.0032
    # „close only” trece prin CSV (coloana close_only) și devine primul avertisment al rezolvării
    isp = resolve_instrument_config("QRBNK.MI", broker, kind="cfd", today=dt.date(2026, 3, 15))
    assert isp.close_only and isp.warnings[0].startswith(CLOSE_ONLY_PREFIX)
    assert "nu se pot deschide poziții noi la XTB pentru QRBNK.MI" in isp.warnings[0]
    assert isp.short_notes[0] == "DOAR ÎNCHIDERE (close only)"
    assert not resolve_instrument_config("AAPL", broker, kind="cfd", today=dt.date(2026, 3, 15)).close_only
    # taxa pe trepte din secțiunea 1 se aplică doar simbolului QRIT40, nu acțiunilor italiene (acelea au regula lor)
    assert {t.name for t in it.taxes} == {"FTT Italia (CFD pe acțiuni)"}


def test_main_writes_files_and_keeps_handwritten_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    pages = {
        "specs.pdf": ([SPECS_P1, SPECS_P2], [[], []]),
        "cfd.pdf": ([p[0] for p in CFD_PAGES], [p[1] for p in CFD_PAGES]),
        "swaps_actiuni.pdf": ([STOCK_SWAPS], [[]]),
        "swaps.pdf": ([OTHER_SWAPS], [[]]),
        "fees.pdf": ([FEES], [[]]),
        "altceva.pdf": (["Un document oarecare"], [[]]),
    }
    for name in pages:
        (tmp_path / name).write_bytes(b"%PDF-sintetic")

    def fake_read(path: Path, with_tables: bool = False):  # type: ignore[no-untyped-def]
        texts, tables = pages[Path(path).name]
        return texts, tables, ["pagina 9: textul nu a putut fi extras (test)"] if Path(path).name == "fees.pdf" else []

    monkeypatch.setattr(xtb_pdf, "read_pdf", fake_read)
    out = tmp_path / "xtb"
    argv = ["--specs", str(tmp_path / "specs.pdf"), str(tmp_path / "cfd.pdf"), "--swaps",
            str(tmp_path / "swaps_actiuni.pdf"), str(tmp_path / "swaps.pdf"), "--fees", str(tmp_path / "fees.pdf"),
            str(tmp_path / "altceva.pdf"), str(tmp_path / "lipsa.pdf"), "--out", str(out)]
    assert xtb_pdf.main(argv) == 0
    report = (out / "import_report.txt").read_text(encoding="utf-8")
    assert "specs.pdf (stock_specs, 2 pagini, în vigoare din 01.03.2026): 7 rânduri/reguli citite, neparsate: 2" in report
    assert "NEPARSAT pagina 9: textul nu a putut fi extras (test)" in report
    assert "altceva.pdf: tip de document necunoscut" in report
    assert "lipsa.pdf: nu poate fi citit" in report  # fișier lipsă: raportat, importul continuă
    loaded = load_broker("xtb", tmp_path)
    assert {"SAP.DE", "EURUSD", "QRX500"} <= {s.symbol for s in loaded.instruments}
    # al doilea import nu suprascrie un profil scris de mână
    (out / "profile.toml").write_text((out / "profile.toml").read_text(encoding="utf-8").replace(
        xtb_pdf.GENERATED_MARKER, "scris de mână"), encoding="utf-8")
    assert xtb_pdf.main(argv) == 0
    assert (out / "profile.imported.toml").is_file() and "scris de mână" in (out / "profile.toml").read_text("utf-8")
    # al doilea import a arhivat tabelul vechi (istoricul nu se șterge) și a scris CHANGELOG-ul (cel mai nou primul)
    assert len(list((out / "history").glob("instruments_*.csv"))) == 1
    log = (out / "CHANGELOG.md").read_text(encoding="utf-8")
    assert log.count("## ") == 2 and "- Adăugate: niciunul" in log.split("## ")[1]
    assert "instrumente →" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# Importatorul generic
# --------------------------------------------------------------------------- #
def test_generic_import_of_the_documented_example() -> None:
    mapping = generic_csv.load_mapping(EXAMPLE / "mapping.toml")
    specs, problems = generic_csv.import_file(EXAMPLE / "import_example.csv", mapping)
    assert problems == [] and [s.symbol for s in specs] == ["SAP.DE", "AAPL.US", "MC.FR"]
    sap = specs[0]
    assert (sap.kind, sap.currency, sap.min_trade_value, sap.category, sap.source) == ("cfd", "EUR", 15, "acțiuni", "swap")
    assert sap.spread_floor_pct == pytest.approx(0.0015) and sap.swap_long_daily_pct == pytest.approx(-0.00031)
    assert specs[2].shortable is False


def write_mapping(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "mapping.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_generic_units_scale_suffix_and_row_errors(tmp_path: Path) -> None:
    src = tmp_path / "x.csv"
    src.write_text("Sym,Cur,Spread bp,Swap cost\nSAP,EUR,30,0.02\nBMW,EUR,abc,0.02\nRWE,EUR,30,5\n,,,\n",
                   encoding="utf-8")
    mapping = generic_csv.load_mapping(write_mapping(tmp_path, """
[constants]
kind = "cfd"
[columns]
symbol = "Sym"
currency = "Cur"
symbol_suffix = ".DE"
spread_floor_pct = { column = "Spread bp", unit = "bp" }
swap_long_daily_pct = { column = "Swap cost", unit = "percent", scale = -1 }
"""))
    specs, problems = generic_csv.import_file(src, mapping)
    assert [s.symbol for s in specs] == ["SAP.DE"]
    assert specs[0].spread_floor_pct == pytest.approx(0.003) and specs[0].swap_long_daily_pct == pytest.approx(-0.0002)
    assert any("rândul 3, coloana 'Swap cost'" in p or "rândul 3, coloana 'Spread bp'" in p for p in problems)
    assert any(p.startswith("x.csv rândul 4, coloana swap_long_daily_pct: -0,05") for p in problems), problems


@pytest.mark.parametrize("text,message", [
    ('[columns]\nsymbol = "A"\ncurrency = "B"', "câmpuri obligatorii nemapate: ['kind']"),
    ('[constants]\nkind = "cfd"\n[columns]\nsymbol = "A"\ncurrency = "B"\nspread = "C"', "câmpul standard 'spread'"),
    ('[constants]\nkind = "cfd"\n[columns]\nsymbol = "A"\ncurrency = "B"\n'
     'spread_floor_pct = { column = "C", unit = "promile" }', "unitatea 'promile'"),
    ('[sursa]\n[constants]\nkind = "cfd"\n[columns]\nsymbol = "A"\ncurrency = "B"', "secțiuni necunoscute ['sursa']"),
])
def test_generic_mapping_validation(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(generic_csv.MappingError, match=message.replace("[", r"\[").replace("]", r"\]")):
        generic_csv.load_mapping(write_mapping(tmp_path, text))


def test_generic_missing_source_column_and_excel_and_merge(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mapping = generic_csv.load_mapping(write_mapping(tmp_path, """
[constants]
kind = "shares"
[columns]
symbol = "Simbol"
currency = "Monedă"
lot_size = "Lot"
"""))
    csv_src = tmp_path / "s.csv"
    csv_src.write_text("Simbol,Valuta\nSAP.DE,EUR\n", encoding="utf-8")
    with pytest.raises(generic_csv.MappingError, match="coloane lipsă în fișierul-sursă"):
        generic_csv.import_file(csv_src, mapping)
    pytest.importorskip("openpyxl")
    xlsx = tmp_path / "s.xlsx"
    pd.DataFrame({"Simbol": ["SAP.DE", "VOD.UK"], "Monedă": ["EUR", "GBP"], "Lot": ["1", "1"]}).to_excel(xlsx, index=False)
    out = tmp_path / "instruments.csv"
    out.write_text((EXAMPLE / "instruments.csv").read_text(encoding="utf-8"), encoding="utf-8")
    argv = [str(xlsx), "--mapping", str(tmp_path / "mapping.toml"), "--out", str(out), "--merge"]
    assert generic_csv.main(argv) == 0
    from broker import read_instruments_csv, parse_instruments
    rows, cols = read_instruments_csv(out)
    specs, errs = parse_instruments(rows, cols)
    assert errs == [] and len(specs) == 7  # 6 din exemplu − VOD.UK (înlocuit) + VOD.UK și SAP.DE (shares)
    assert [s.kind for s in specs if s.symbol == "VOD.UK"] == ["shares"]
    assert "7 instrumente scrise" in capsys.readouterr().out
    assert generic_csv.main([str(xlsx), "--mapping", str(tmp_path / "lipsa.toml"), "--out", str(out)]) == 1
