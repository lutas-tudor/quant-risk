"""Teste pentru profilele de broker (broker.py) și costurile noi din instrument.py. Fără rețea, fără PDF-uri reale:
profilul ``brokers/example`` (date fictive) și profile sintetice scrise în ``tmp_path``."""

from __future__ import annotations

import argparse
import datetime as dt
import math
import shutil
import tomllib
from pathlib import Path

import numpy as np
import pytest

from broker import (
    UNCONFIRMED,
    BrokerError,
    load_broker,
    list_brokers,
    parse_profile,
    provenance_lines,
    provenance_table,
    resolve_instrument_config,
    toml_dumps,
    instrument_for_args,
)
from instrument import (
    EXIT_STOP,
    EXIT_TARGET,
    ExecutionPlan,
    InstrumentConfig,
    TaxCharge,
    add_instrument_args,
    breakeven_threshold,
    build_plan,
    execute_paths,
    instrument_from_args,
)
from sizing import TradeLevels

EXAMPLE = Path(__file__).resolve().parents[1] / "brokers"
TODAY = dt.date(2026, 2, 1)  # la 17 zile după retrieved_at din exemplu: date proaspete


@pytest.fixture()
def example():  # type: ignore[no-untyped-def]
    return load_broker("example", EXAMPLE)


def copy_example(tmp_path: Path) -> Path:
    root = tmp_path / "brokers"
    shutil.copytree(EXAMPLE / "example", root / "b")
    return root


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Încărcare și validare
# --------------------------------------------------------------------------- #
def test_example_profile_loads_and_symbols_are_normalized(example) -> None:  # type: ignore[no-untyped-def]
    assert example.display_name.startswith("Broker EXEMPLU") and example.account_currency == "EUR"
    assert "example" in list_brokers(EXAMPLE) and "importers" not in list_brokers(EXAMPLE)
    assert len(example.instruments) == 6 and example.swap_days_per_year == 365
    assert [s.symbol for s in example.instruments if s.close_only] == ["QRCO.DE"]  # coloana close_only (simbol inventat)
    # simbolul brokerului și forma Yahoo găsesc același rând
    assert example.lookup("AAPL.US", "cfd") is example.lookup("AAPL", "cfd") is not None
    assert example.lookup("VOD.UK", "shares") is example.lookup("VOD.L", "shares") is not None
    assert example.lookup("ENEL.IT", "cfd") is example.lookup("enel.mi", "cfd") is not None
    assert example.lookup("SAP.DE", "shares") is None and example.kinds_for("SAP.DE") == ["cfd"]


def test_missing_profile_lists_available(tmp_path: Path) -> None:
    with pytest.raises(BrokerError, match="nu există. Profile disponibile: example"):
        load_broker("xtb_lipsa", EXAMPLE)  # mesajul listează profilele existente
    with pytest.raises(BrokerError, match="nu există"):
        load_broker("x", tmp_path)


@pytest.mark.parametrize("old,new,message", [
    ("spread_floor_pct,spread_entry_pct", "spread_floor_pct,spread_typo", "coloane necunoscute ['spread_typo']"),
    ("symbol,kind,currency,", "symbol,kind,", "lipsesc coloanele obligatorii ['currency']"),
    ("SAP.DE,cfd,EUR,EXEMPLU fictiv / fictitious EXAMPLE,acțiuni,,15,0.0015", "SAP.DE,cfd,EUR,EXEMPLU fictiv / fictitious EXAMPLE,acțiuni,,15,0.25",
     "rândul 2, coloana spread_floor_pct: 0,25 e în afara intervalului plauzibil"),
    (",-0.00031,-0.00009,,08:15 - 16:45 Lu - Vi,true,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL",
     ",-0.02,-0.00009,,08:15 - 16:45 Lu - Vi,true,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL",
     "rândul 2, coloana swap_long_daily_pct: -0,02"),
    ("SAP.DE,cfd,EUR", "SAP.DE,cfd,EURO", "coloana currency: 'EURO'"),
    ("AAPL.US,cfd", "AAPL.US,bond", "coloana kind: 'bond'"),
    ("VOD.UK,shares", "SAP.DE,cfd", "SAP.DE (cfd) apare deja la rândul 2"),
    (",-0.00058,-0.00012,", ",-0.00058,0.00012,", "swap-ul short nu poate fi pozitiv"),
    ("true,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL", "poate,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL",
     "coloana shortable: 'poate'"),
    ("08:15 - 16:45 Lu - Vi,true,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL",
     "08:15 - 16:45 Lu - Vi,true,,,swap,2026-13-40,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL", "dată invalidă '2026-13-40'"),
    (",swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL", ",swapuri,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL", "'swapuri' nu e în [[documents]]"),
])
def test_instrument_table_validation_messages(tmp_path: Path, old: str, new: str, message: str) -> None:
    root = copy_example(tmp_path)
    edit(root / "b" / "instruments.csv", old, new)
    with pytest.raises(BrokerError) as err:
        load_broker("b", root)
    assert message in str(err.value), str(err.value)


@pytest.mark.parametrize("old,new,message", [
    ('account_currency = "EUR"', 'account_currency = "EURO"', "account_currency"),
    ("valid_from = 2026-01-01\nretrieved_at = 2026-01-15\nsource = \"date fictive",
     "valid_from = \"ieri\"\nretrieved_at = 2026-01-15\nsource = \"date fictive", "dată invalidă 'ieri'"),
    ("pct_above = 0.0012", "pct_above = 0.2", "[commission.shares] pct_above: 0,2 e în afara"),
    ("[swap]\nconvention = \"calendar\"", "[swap]\nconvention = \"lunar\"", "convention: 'lunar'"),
    ("[swap]\nconvention = \"calendar\"", "[swap]\nconvention = \"calendar\"\ntriple_day = \"fri\"",
     "triple_day are sens doar cu convention = \"business\""),
    ("closeout_level = 0.7", "closeout_level = 50", "closeout_level: 50"),
    ("[leverage]\ncfd = 1.4", "[leverage]\ncfd = 1.4\nbond = 2.0", "tipuri necunoscute ['bond']"),
    ("name = \"Taxă EXEMPLU pe vânzare (US) / EXAMPLE sale tax (US)\"", "nume = \"x\"", "chei necunoscute ['nume']"),
    ('side = "sell"', 'side = "vinde"', "side: 'vinde'"),
    ("tiers = [[1000.0, 0.2], [10000.0, 1.0], [inf, 5.0]]", "tiers = [[10000.0, 0.2], [1000.0, 1.0]]",
     "limitele trebuie să fie crescătoare"),
    ('[[documents]]\nkey = "tarife"', '[[documents]]\nkey = "swap"', "cheia 'swap' e folosită de două ori"),
])
def test_profile_validation_messages(tmp_path: Path, old: str, new: str, message: str) -> None:
    root = copy_example(tmp_path)
    edit(root / "b" / "profile.toml", old, new)
    with pytest.raises(BrokerError) as err:
        load_broker("b", root)
    assert message in str(err.value), str(err.value)


def test_profile_without_dates_is_rejected() -> None:
    data = {"profile": {"name": "x", "account_currency": "EUR"}}
    _, problems = parse_profile(data, "x", Path("."))
    assert any("valid_from și retrieved_at" in p for p in problems)


def test_toml_dump_round_trip(example) -> None:  # type: ignore[no-untyped-def]
    data = {
        "profile": {"name": "t", "display_name": "T", "account_currency": "EUR", "valid_from": dt.date(2026, 3, 16),
                    "retrieved_at": dt.date(2026, 3, 16), "source": 'a "citat"\nși rând nou'},
        "commission": {"shares": {"pct": 0.0, "min": 0.0, "monthly_free_turnover": 50000.0, "pct_above": 0.0013,
                                  "min_above": 4.0}},
        "fx_fee": {"cfd": {"pct": 0.004, "on": "pnl"}},
        "swap": {"convention": "calendar", "short_never_positive": True},
        "taxes": [{"name": "X", "countries": ["IT"], "kinds": ["cfd"], "side": "both",
                   "tiers": [[2500.0, 0.25], [math.inf, 200.0]]}],
    }
    text = toml_dumps(data, header="antet\nrândul 2", comments={"swap": "comentariu"})
    parsed = tomllib.loads(text)
    profile, problems = parse_profile(parsed, "t", Path("."))
    assert problems == [] and parsed["profile"]["source"] == 'a "citat"\nși rând nou'
    assert profile.commission["shares"].monthly_free_turnover == 50000 and profile.fx_fee["cfd"].on == "pnl"
    assert profile.taxes[0].tiers[-1] == (math.inf, 200.0) and text.startswith("# antet")
    assert "# comentariu\n[swap]" in text


# --------------------------------------------------------------------------- #
# Precedența și proveniența
# --------------------------------------------------------------------------- #
def origins(res) -> dict[str, str]:  # type: ignore[no-untyped-def]
    return {f.label: f.origin for f in res.provenance}


def test_precedence_manual_over_csv_over_profile_over_generic(example) -> None:  # type: ignore[no-untyped-def]
    # csv: spread minim + swap din rând; profil: levier, închidere, comision; generic: pasul cantității
    res = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    cfg = res.config
    assert cfg.spread_pct == 0.0015 and res.spread_is_floor
    assert cfg.financing_daily_rate == pytest.approx(0.00031) and cfg.swap_days_per_year == 365
    assert cfg.leverage == 1.4 and cfg.margin_closeout_level == 0.7 and cfg.lot_size == 0.0001
    o = origins(res)
    assert (o["Spread"], o["Finanțare overnight folosită (long)"], o["Levier"], o["Pas de cantitate"]) == \
        ("minim", "csv", "profil", "implicit")  # minimul brokerului NU e prezentat ca spread real din tabel
    # manual (linia de comandă / instrument.toml) bate tot
    res = resolve_instrument_config("SAP.DE", example, {"spread_pct": 0.004, "financing_annual_rate": 0.07,
                                                        "leverage": 2.0, "fractional_shares": False},
                                    kind="cfd", override_origin={"spread_pct": "linia de comandă"}, today=TODAY)
    cfg = res.config
    assert cfg.spread_pct == 0.004 and cfg.financing_annual_rate == 0.07 and cfg.financing_daily_rate is None
    assert cfg.leverage == 2 and cfg.lot_size == 1 and not res.spread_is_floor
    o = origins(res)
    assert all(o[k] == "manual" for k in ("Spread", "Finanțare overnight folosită (long)", "Levier", "Pas de cantitate"))
    assert next(f for f in res.provenance if f.label == "Spread").detail == "linia de comandă"
    # instrument lipsă din tabel: valorile implicite ale profilului (spread minim) + avertisment
    res = resolve_instrument_config("BMW.DE", example, kind="cfd", today=TODAY)
    assert res.spec is None and res.config.spread_pct == 0.0015 and origins(res)["Spread"] == "minim"
    assert "[defaults.cfd] spread_floor_pct" in next(f.detail for f in res.provenance if f.label == "Spread")
    assert any("nu e în fișierul de specificații al brokerului din profil" in w for w in res.warnings)  # M28
    assert any("rata de finanțare (swap) pentru BMW.DE nu e cunoscută" in w for w in res.warnings)


def test_user_spreads_from_csv_and_stress_spread_at_stop(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("EXSA.DE", example, kind="cfd", today=TODAY)
    cfg = res.config
    assert (cfg.spread_entry, cfg.spread_exit, cfg.spread_stress) == (0.002, 0.002, 0.004)
    assert not res.spread_is_floor and not any("MINIMUL" in w for w in res.warnings)
    plan, _ = build_plan(cfg, 100.0, TradeLevels(100, 120, 90), 252, capital=10_000, units=10.0)
    ratio = np.array([[0.95, 0.85], [1.1, 1.25]])  # prima: stop la a doua închidere; a doua: țintă
    out = execute_paths(ratio, plan, {"H": 2})["H"]
    assert list(out["exit_code"]) == [EXIT_STOP, EXIT_TARGET]
    entry = 1000 * (1 + 0.001)
    assert out["pnl"][0] == pytest.approx(1000 * 0.85 * (1 - 0.002) - entry - out["financing"][0])
    assert out["pnl"][1] == pytest.approx(1000 * 1.25 * (1 - 0.001) - entry - out["financing"][1])
    th = breakeven_threshold(plan)
    assert th.loss_eur == pytest.approx(-(1000 * 0.9 * (1 - 0.002) - entry))  # pierderea planificată: spread de stres


def test_spread_floor_is_labelled_minimum_and_missing_spread_warns(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("AAPL.US", example, kind="cfd", today=TODAY)
    assert any("MINIMUL brokerului 0,15%" in w and "estimare optimistă" in w for w in res.warnings)
    spread = next(f for f in res.provenance if f.label == "Spread")
    assert (spread.value, spread.origin_label) == ("0,15%", "estimat: minimul brokerului (optimist)")
    assert "nu spread-ul real" in spread.note and res.spread_floor == 0.0015 and not res.spread_below_floor
    res = resolve_instrument_config("AIR.PA", example, kind="shares", today=TODAY)
    assert res.config.spread_pct == 0 and any("nu e cunoscut (nici minim)" in w for w in res.warnings)


def test_fx_fee_only_when_currencies_differ(example) -> None:  # type: ignore[no-untyped-def]
    usd = resolve_instrument_config("AAPL", example, kind="cfd", today=TODAY).config
    eur = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY).config
    gbp = resolve_instrument_config("VOD.L", example, kind="shares", today=TODAY).config
    assert (usd.fx_fee_pct, usd.fx_base) == (0.0035, "pnl") and eur.fx_fee_pct is None
    assert (gbp.fx_fee_pct, gbp.fx_base, gbp.price_scale, gbp.lot_size) == (0.0035, "value", 0.01, 1)
    forced = resolve_instrument_config("SAP.DE", example, {"fx_fee_pct": 0.01}, kind="cfd", today=TODAY).config
    assert forced.fx_fee_pct == 0.01  # valoarea manuală se aplică oricum


def test_local_taxes_by_country_and_kind(example) -> None:  # type: ignore[no-untyped-def]
    fr = resolve_instrument_config("AIR.PA", example, kind="shares", today=TODAY)
    us = resolve_instrument_config("AAPL.US", example, kind="shares", today=TODAY)
    it = resolve_instrument_config("ENEL.MI", example, kind="cfd", today=TODAY)
    assert [t.name for t in fr.config.taxes] == ["Taxă EXEMPLU pe cumpărare (FR) / EXAMPLE purchase tax (FR)"]
    assert [t.side for t in us.config.taxes] == ["sell"] and it.config.taxes[0].side == "both"
    assert resolve_instrument_config("AIR.PA", example, kind="cfd", today=TODAY).config.taxes == ()
    assert "condiție neverificată" in next(f.value for f in fr.provenance if f.label == "Taxă locală")


def test_staleness_expiry_and_threshold(example, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    fresh = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    assert not any("zile (prag" in w for w in fresh.warnings)
    old = resolve_instrument_config("SAP.DE", example, kind="cfd", today=dt.date(2026, 10, 20))
    stale = [w for w in old.warnings if "zile (prag 90)" in w]
    assert len(stale) == 2 and all("278 de zile" in w for w in stale)  # „de”: misiunea 17
    loose = resolve_instrument_config("SAP.DE", example, kind="cfd", today=dt.date(2026, 10, 20), max_age_days=400)
    assert not any("zile (prag" in w for w in loose.warnings)
    root = copy_example(tmp_path)
    edit(root / "b" / "profile.toml", 'key = "swap"\ntitle = "Tabel de swap-uri EXEMPLU / EXAMPLE swap table"',
         'key = "swap"\ntitle = "Tabel de swap-uri EXEMPLU / EXAMPLE swap table"\nvalid_until = 2026-01-20')
    res = resolve_instrument_config("SAP.DE", load_broker("b", root), kind="cfd", today=TODAY)
    assert any("EXPIRAT" in w and "20.01.2026" in w for w in res.warnings)
    assert res.data_date == dt.date(2026, 1, 15)


def test_row_dates_override_document_dates(tmp_path: Path) -> None:
    root = copy_example(tmp_path)
    edit(root / "b" / "instruments.csv", "true,,,swap,,,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL",
         "true,,,swap,,2025-01-01,EXEMPLU: valori fictive / EXAMPLE: fictitious values\nAAPL")
    res = resolve_instrument_config("SAP.DE", load_broker("b", root), kind="cfd", today=TODAY)
    assert any("SAP.DE" in w and "zile (prag 90)" in w for w in res.warnings)


def test_provenance_text_lists_broker_date_and_disclaimer(example) -> None:  # type: ignore[no-untyped-def]
    res = resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY)
    lines = provenance_lines(res)
    assert lines[0].startswith("Broker: Broker EXEMPLU / EXAMPLE broker (date fictive / fictitious data) (profilul 'example', cont în EUR)")
    assert "Data datelor de cost: 15.01.2026" in lines[1] and "Nu constituie recomandare." in lines[-1]
    head, rows = provenance_table(res)
    assert head == ["Cost / specificație", "Valoare", "Proveniență", "Sursa", "Observații"]
    assert ["Levier", "1,4", "profilul brokerului", "[leverage]", ""] in rows


# --------------------------------------------------------------------------- #
# Mecanica nouă din instrument.py
# --------------------------------------------------------------------------- #
def gbm(n: int = 400, steps: int = 252, seed: int = 2) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.exp(np.cumsum(rng.normal(0, 0.015, (n, steps)), axis=1))


def run(cfg: InstrumentConfig, ratio: np.ndarray | None = None, ppy: int = 252):  # type: ignore[no-untyped-def]
    plan = ExecutionPlan(cfg, capital=10_000.0, units=100.0, spot=100.0, target_ratio=1.2, stop_ratio=0.9,
                         periods_per_year=ppy)
    return plan, execute_paths(gbm() if ratio is None else ratio, plan, {"3m": 63, "1y": 252})


def test_daily_swap_equals_annual_rate_on_calendar() -> None:
    annual = InstrumentConfig("cfd", spread_pct=0.002, financing_annual_rate=0.0915)  # rată inventată
    daily = InstrumentConfig("cfd", spread_pct=0.002, financing_daily_rate=0.0915 / 365, swap_days_per_year=365)
    (pa, a), (pd_, d) = run(annual), run(daily)
    assert pa.daily_financing == pytest.approx(pd_.daily_financing, rel=1e-12)
    for h in a:
        np.testing.assert_allclose(a[h]["pnl"], d[h]["pnl"], rtol=1e-12, atol=1e-9)
        assert np.array_equal(a[h]["exit_code"], d[h]["exit_code"])
    # zile lucrătoare fără swap triplu: 260 de zile taxate pe an; credit (rată negativă) crește P&L-ul
    biz = InstrumentConfig("cfd", financing_daily_rate=0.0002, swap_days_per_year=260)
    assert ExecutionPlan(biz, 1e4, 1, 100, None, None, 252).daily_financing == pytest.approx(0.0002 * 260 / 252)
    credit = InstrumentConfig("cfd", financing_daily_rate=-0.0001)
    _, c = run(credit)
    _, z = run(InstrumentConfig("cfd"))
    assert (c["1y"]["pnl"] >= z["1y"]["pnl"] - 1e-9).all() and (c["1y"]["financing"] < 0).any()
    with pytest.raises(ValueError, match="fie anual"):
        InstrumentConfig("cfd", financing_annual_rate=0.07, financing_daily_rate=0.0002)
    with pytest.raises(ValueError, match="ZILNICĂ"):
        InstrumentConfig("cfd", financing_daily_rate=0.02345)
    with pytest.raises(ValueError, match="doar la CFD"):
        InstrumentConfig("shares", financing_daily_rate=0.0002)


def test_commission_monthly_threshold_matches_broker_example() -> None:
    # valori inventate (plafon 50 000, 0,13%, minim 4); exemplul brokerului real e într-un test privat (misiunea 44)
    cfg = InstrumentConfig("shares", commission_pct=0.0, commission_min_eur=0.0, commission_threshold_eur=50_000,
                           commission_pct_above=0.0013, commission_min_above_eur=4.0)
    assert cfg.commission(7_500, prior=45_000) == pytest.approx(4.0)  # 2 500 × 0,13% = 3,25 < minimul 4
    assert cfg.commission(50_000, prior=45_000) == pytest.approx(45_000 * 0.0013)
    assert cfg.commission(7_500, prior=0) == 0 and cfg.commission(7_500, prior=200_000) == pytest.approx(9.75)  # 7 500 × 0,13%
    np.testing.assert_allclose(cfg.commission(np.array([1_000.0, 10_000.0]), prior=49_000), [0.0, 11.7])  # 9 000 × 0,13%
    # ieșirea folosește rulajul de după intrare
    over = InstrumentConfig("shares", commission_threshold_eur=50_000, commission_pct_above=0.0013,
                            commission_min_above_eur=4.0, monthly_turnover_eur=45_000)
    plan = ExecutionPlan(over, 20_000, 100, 100.0, None, None, 252)  # intrare 10 000 → 5 000 peste plafon
    assert plan.entry_commission == pytest.approx(6.5)  # 5 000 × 0,13%
    out = execute_paths(np.ones((1, 3)), plan, {"H": 3})["H"]
    assert out["pnl"][0] == pytest.approx(-6.5 - 13.0)  # ieșirea 10 000 complet peste plafon → 10 000 × 0,13% = 13


def test_tax_charges_sides_tiers_and_threshold() -> None:
    tiers = TaxCharge("trepte", "both", tiers=((2500.0, 0.25), (5000.0, 0.5), (math.inf, 1.0)))
    assert [tiers.amount(v) for v in (0, 2499.99, 2500, 4999, 1e9)] == [0.25, 0.25, 0.5, 0.5, 1.0]
    ptm = TaxCharge("PTM", "both", fixed=1.5, above=10_000)
    np.testing.assert_allclose(ptm.amount(np.array([10_000.0, 10_000.01])), [0.0, 1.5])
    buy = TaxCharge("FTT", "buy", pct=0.004)
    sell = TaxCharge("SEC", "sell", pct=0.0000191)
    cfg = InstrumentConfig("shares", taxes=(buy, sell))
    plan = ExecutionPlan(cfg, 20_000, 100, 100.0, None, None, 252)
    assert plan.entry_tax == pytest.approx(40.0) and plan.entry_cost == pytest.approx(40.0)
    out = execute_paths(np.full((1, 2), 1.1), plan, {"H": 2})["H"]
    assert out["pnl"][0] == pytest.approx(11_000 - 10_000 - 40.0 - 11_000 * 0.0000191)
    with pytest.raises(ValueError, match="side"):
        TaxCharge("x", "sometimes")
    with pytest.raises(ValueError, match="pct"):
        TaxCharge("x", pct=0.4)


def test_fx_fee_on_pnl_and_on_value() -> None:
    on_pnl = InstrumentConfig("cfd", fx_fee_pct=0.004)
    on_value = InstrumentConfig("shares", fx_fee_pct=0.004)
    assert (on_pnl.fx_base, on_value.fx_base) == ("pnl", "value")
    up, down = np.full((1, 2), 1.1), np.full((1, 2), 0.9)
    p1 = ExecutionPlan(on_pnl, 20_000, 100, 100.0, None, None, 252)
    assert execute_paths(up, p1, {"H": 2})["H"]["pnl"][0] == pytest.approx(1_000 * (1 - 0.004))
    assert execute_paths(down, p1, {"H": 2})["H"]["pnl"][0] == pytest.approx(-1_000 * (1 + 0.004))
    p2 = ExecutionPlan(on_value, 20_000, 100, 100.0, None, None, 252)
    assert execute_paths(up, p2, {"H": 2})["H"]["pnl"][0] == pytest.approx(1_000 - 0.004 * (10_000 + 11_000))
    assert p2.pnl_at(1.1) == pytest.approx(1_000 - 0.004 * 21_000)


def test_min_trade_value_and_lot_step_in_sizing() -> None:
    cfg = InstrumentConfig("cfd", lot_step=0.01, min_trade_value=35.0)
    plan, warnings = build_plan(cfg, 10.0, TradeLevels(10, 12, 9.99), 252, capital=100, risk_fraction=0.0001)
    assert plan is not None and abs(plan.units / 0.01 - round(plan.units / 0.01)) < 1e-9
    assert any("sub valoarea minimă per tranzacție" in w for w in warnings)


def test_new_fields_unset_leave_results_identical() -> None:
    """Regresie: o configurație fără câmpurile noi dă exact rezultatele vechii formule (finanțare anuală pe calendar)."""
    cfg = InstrumentConfig("cfd", spread_pct=0.001, financing_annual_rate=0.07, commission_pct=0.001,
                           commission_min_eur=1.0)
    plan, out = run(cfg)
    s2 = 0.0005
    entry_value = 10_000 * (1 + s2)
    ratio = gbm()
    for h, steps in {"3m": 63, "1y": 252}.items():
        o = out[h]
        col = o["bars_held"] - 1
        exit_value = 10_000 * o["exit_ratio"] * (1 - s2)
        overnight = np.cumsum(np.hstack([np.ones((ratio.shape[0], 1)), ratio[:, :-1]]), axis=1)
        fin = 0.07 / 365 * (365 / 252) * 10_000 * overnight[np.arange(len(col)), col]
        expected = exit_value - entry_value - max(entry_value * 0.001, 1.0) - np.maximum(exit_value * 0.001, 1.0) - fin
        np.testing.assert_allclose(o["pnl"], expected, rtol=0, atol=1e-9)


# --------------------------------------------------------------------------- #
# Linia de comandă
# --------------------------------------------------------------------------- #
def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    add_instrument_args(p)
    return p.parse_args(argv)


def test_without_broker_cli_is_unchanged(tmp_path: Path) -> None:
    args = parse(["--instrument", "cfd", "--spread-pct", "0.001", "--financing-rate", "0.07",
                  "--instrument-config", str(tmp_path / "lipsa.toml")])
    with pytest.raises(ValueError):  # fișierul dat explicit trebuie să existe (comportamentul de dinainte)
        instrument_from_args(args)
    args = parse(["--instrument", "cfd", "--spread-pct", "0.001", "--financing-rate", "0.07"])
    cfg, notices, res = instrument_for_args(args, "SAP.DE")
    assert res is None and (cfg, notices) == instrument_from_args(args)


def test_cli_broker_with_manual_override(tmp_path: Path) -> None:
    args = parse(["--instrument", "cfd", "--broker", "example", "--brokers-dir", str(EXAMPLE), "--spread-pct", "0.003",
                  "--broker-max-age-days", "100000"])
    cfg, notices, res = instrument_for_args(args, "SAP.DE", today=TODAY)
    assert res is not None and cfg.spread_pct == 0.003 and cfg.financing_daily_rate == pytest.approx(0.00031)
    assert next(f for f in res.provenance if f.label == "Spread").detail == "linia de comandă"
    toml = tmp_path / "instrument.toml"
    toml.write_text("[cfd]\nleverage = 2.0\n", encoding="utf-8")
    args = parse(["--instrument", "cfd", "--broker", "example", "--brokers-dir", str(EXAMPLE),
                  "--instrument-config", str(toml)])
    cfg, _, res = instrument_for_args(args, "SAP.DE", today=TODAY)
    # misiunea 18: numele fișierului, nu calea absolută (proveniența ajunge în prompt și în raport)
    assert cfg.leverage == 2 and next(f for f in res.provenance if f.label == "Levier").detail == toml.name
    with pytest.raises(BrokerError):
        instrument_for_args(parse(["--broker", "nu_exista", "--brokers-dir", str(EXAMPLE)]), "SAP.DE")


def test_leverage_and_closeout_not_in_documents_are_marked_unconfirmed(tmp_path: Path, example) -> None:  # type: ignore[no-untyped-def]
    root = copy_example(tmp_path)
    edit(root / "b" / "profile.toml", "closeout_level = 0.7\n\n[leverage]\ncfd = 1.4\n", "\n")  # documentele brokerului nu le dau
    broker = load_broker("b", root)

    def rows(res):  # type: ignore[no-untyped-def]
        return {f.label: f for f in res.provenance}

    generic = rows(resolve_instrument_config("SAP.DE", broker, kind="cfd", today=TODAY))
    # misiunea 29: închiderea forțată generică are originea „generic” („implicit generic — verifică la broker”)
    for label, origin in (("Levier", "implicit"), ("Închidere forțată (equity / marjă)", "generic")):
        assert generic[label].origin == origin and generic[label].note.startswith(UNCONFIRMED)
    manual = rows(resolve_instrument_config("SAP.DE", broker, {"leverage": 5.0}, kind="cfd", today=TODAY,
                                            override_origin={"leverage": "instrument.toml"}))
    assert manual["Levier"].origin == "manual" and manual["Levier"].note == UNCONFIRMED
    # profilul example le dă ([leverage], closeout_level): fără observație
    given = rows(resolve_instrument_config("SAP.DE", example, kind="cfd", today=TODAY))
    assert given["Levier"].origin == "profil" and given["Levier"].note == ""
