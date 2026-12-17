"""Misiunea 29, etapa 1 (B1): prima analiză nu mai e refuzată fără explicație.

* regula de refuz din ``basis.resolve_start`` rămâne; mesajul din aplicație nu pomenește opțiuni de linie de comandă;
* formularul de niveluri (Listă + asistent) arată prețul de acum, are „Mod de intrare” și propune cele două variante;
* modul de intrare se păstrează pe element (baza listei, versiunea 2);
* exemplul din README trece validarea la orice preț al zilei;
* cele 4 scenarii reale ale testului cu utilizator nou (prima încercare, aceleași cifre).
"""

from __future__ import annotations

import re
import shlex
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

import basis
import i18n
import services
from analyze import build_parser, resolved_levels, validate_inputs
from errors import friendly
from i18n import t
from input_checks import check_levels
from store import SCHEMA_VERSION, Store

ROOT = Path(__file__).resolve().parents[1]
DAY = pd.Timestamp("2026-11-20")


def price(p: float) -> services.PriceNow:
    return services.PriceNow("X", p, DAY, "EUR")


# --------------------------------------------------------------------------- #
# Regula de refuz și mesajele
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_refusal_rule_stays_and_the_app_message_has_no_command_line_options(lang: str) -> None:
    with i18n.using(lang):
        with pytest.raises(basis.EntryChoiceError) as cli:  # linia de comandă: opțiunile rămân
            basis.resolve_start(200.0, 183.68)
        assert "--entry-mode" in str(cli.value)
        with i18n.using_surface("app"):
            for args in ((200.0, 183.68, None, None), (None, 183.68, None, "limit"), (190.0, 183.68, None, "limit")):
                with pytest.raises(basis.EntryChoiceError) as app:
                    basis.resolve_start(*args)
                text = str(app.value)
                assert "--" not in text and "S0" not in text, text
                shown = friendly(app.value).text()
                assert shown == text  # fără prefixul generic și fără „Detaliu”
                assert t("errors.valoare.title") not in shown
        # la cel mult 1% de piață, fără mod: tot la piață (neschimbat)
        assert basis.resolve_start(184.0, 183.68).mode == "market"


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_level_order_errors_are_plain_and_say_long_only(lang: str) -> None:
    with i18n.using(lang):
        err = basis.LevelOrderError(t("pipeline.run_full_analysis.stopul_nu_e", stop=185.0, price=183.68,
                                      mode_labels=basis.mode_label("market")))
        shown = friendly(err).text()
        assert "long" in shown and t("errors.valoare.title") not in shown and "S0" not in shown


# --------------------------------------------------------------------------- #
# Pregătirea nivelurilor (fără interfață)
# --------------------------------------------------------------------------- #
def test_market_entry_within_tolerance_is_not_stored_and_checked_against_the_price() -> None:
    p = services.prepare_levels("market", 184.0, 205.0, 175.0, price(183.68))
    assert p.ready and p.entry is None and p.mode == "market"
    p = services.prepare_levels("market", None, 205.0, 185.0, price(183.68))  # stop peste prețul de acum
    assert not p.ready and p.problems and "long" in p.problems[0]


def test_market_entry_far_from_the_price_asks_instead_of_refusing() -> None:
    above = services.prepare_levels("market", 200.0, 230.0, 185.0, price(183.68))
    assert above.choice is not None and not above.problems and not above.choice.limit_possible
    assert above.choice.gap == pytest.approx(200 / 183.68 - 1)
    below = services.prepare_levels("market", 230.0, 250.0, 220.0, price(345.80))
    assert below.choice is not None and below.choice.limit_possible
    limit = services.choose_entry(below, "limit")
    assert limit.ready and limit.mode == "limit" and limit.entry == 230.0
    market = services.choose_entry(below, "market")  # la piață: ținta 250 sub 345,80 → mesaj, nu salvare
    assert not market.ready and market.problems


def test_limit_order_needs_an_entry_below_the_price() -> None:
    assert services.prepare_levels("limit", None, 205.0, 175.0, price(183.68)).problems
    above = services.prepare_levels("limit", 190.0, 205.0, 175.0, price(183.68))
    assert above.problems and "190" in above.problems[0]
    ok = services.prepare_levels("limit", 180.0, 205.0, 175.0, price(183.68))
    assert ok.ready and ok.entry == 180.0


def test_levels_in_the_wrong_order_are_checked_before_the_question() -> None:
    p = services.prepare_levels("market", 100.0, 120.0, 105.0, price(183.68))
    assert p.problems and p.choice is None  # stopul peste intrare: mesajul long, nu întrebarea


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_choice_question_has_the_price_date_and_direction(lang: str) -> None:
    with i18n.using(lang):
        q = services.prepare_levels("market", 200.0, 230.0, 175.0, price(183.68)).choice.question()
        assert i18n.num(183.68, ",.2f") in q and "8.9" in q.replace(",", ".") and i18n.date(DAY) in q


def test_the_four_real_scenarios_of_the_new_user_test() -> None:
    """Prima încercare din testul cu utilizator nou (20.11.2026), cu prețurile de atunci: înainte, toate 4 refuzate
    („O valoare nu e acceptată … --entry-mode”). Acum: (b) și (d) ajung la raport din propunere; (a) și (c) primesc
    întrebarea, dar stopul lor e peste prețul de acum (un mesaj „doar long”, nu o eroare tehnică)."""
    cases = {  # simbol: (intrare, țintă, stop, prețul de atunci)
        "a SAP.DE": (200.0, 230.0, 185.0, 183.68),
        "b AAPL.US": (230.0, 250.0, 220.0, 345.80),
        "c IQQ4.DE": (50.0, 55.0, 47.0, 18.90),
        "d ^GDAXI": (24000.0, 25500.0, 23300.0, 24790.0),
    }
    reached = {}
    for name, (entry, target, stop, now) in cases.items():
        first = services.prepare_levels("market", entry, target, stop, price(now))
        assert first.choice is not None and not first.problems, name  # întrebarea, nu refuzul
        options = [services.choose_entry(first, "market")]
        if first.choice.limit_possible:
            options.append(services.choose_entry(first, "limit"))
        reached[name] = any(o.ready for o in options)
        for o in options:
            for msg in o.problems:
                assert "--" not in msg and "long" in msg, msg
    assert reached == {"a SAP.DE": False, "b AAPL.US": True, "c IQQ4.DE": False, "d ^GDAXI": True}


# --------------------------------------------------------------------------- #
# Baza listei: modul de intrare pe element (versiunea 2)
# --------------------------------------------------------------------------- #
def test_an_old_list_database_is_migrated_and_keeps_its_items(tmp_path: Path) -> None:
    path = tmp_path / "watchlist.sqlite"
    import store as store_mod

    con = sqlite3.connect(path)
    con.executescript("BEGIN;" + store_mod._MIGRATIONS[1] + "PRAGMA user_version = 1; COMMIT;")
    con.execute("""INSERT INTO items (symbol, instrument_kind, entry, target, stop, thesis, status, dedup_key,
                   created_at, updated_at) VALUES ('SAP.DE', 'shares', 200, 230, 185, '', 'now', 'k', 'x', 'x')""")
    con.commit()
    con.close()
    s = Store(path)
    (item,) = s.list_items()
    assert item.entry_mode is None and item.entry == 200.0
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2
    assert s.update_item(item.id, entry_mode="limit").entry_mode == "limit"


def test_entry_mode_is_validated_and_a_cleared_limit_entry_becomes_market(tmp_path: Path) -> None:
    s = Store(tmp_path / "w.sqlite")
    with pytest.raises(ValueError):
        s.add_item("SAP.DE", "shares", None, 230.0, 185.0, entry_mode="limit")
    with pytest.raises(ValueError):
        s.add_item("SAP.DE", "shares", 190.0, 230.0, 185.0, entry_mode="stop")
    item = s.add_item("SAP.DE", "shares", 190.0, 230.0, 185.0, entry_mode="limit")
    assert "190" in item.label
    cleared = s.update_item(item.id, entry=None)
    assert cleared.entry is None and cleared.entry_mode == "market"
    assert t("store.label.market") in cleared.label


def test_discard_failed_item_keeps_items_with_runs(tmp_path: Path) -> None:
    s = Store(tmp_path / "w.sqlite")
    a = s.add_item("SAP.DE", "shares", None, 230.0, 185.0, status="now", entry_mode="market")
    b = s.add_item("ASML.AS", "shares", None, 900.0, 700.0, status="now", entry_mode="market")
    s.record_run(b.id, None, None, {}, {})
    assert services.discard_failed_item(s, a.id) and not services.discard_failed_item(s, b.id)
    assert [i.symbol for i in s.list_items()] == ["ASML.AS"]


# --------------------------------------------------------------------------- #
# README: exemplul trece validarea la orice preț
# --------------------------------------------------------------------------- #
def _readme_files() -> list[Path]:
    names = (ROOT / "README.md", ROOT / "README.en.md", ROOT / "README.ro.md", ROOT / "public" / "README.md",
             ROOT / "public" / "README.ro.md")
    return [f for f in names if f.is_file()]


def _readme_commands() -> list[list[str]]:
    out = []
    # misiunea 33: README-urile existente în așezarea curentă (privat: pilotul + public/; export: README.md + .ro.md)
    for f in _readme_files():
        for line in f.read_text(encoding="utf-8").splitlines():
            # misiunea 40 (E6): pachetul folosește `.\run_python.bat`; README-ul public (clona) rămâne cu `.venv`
            m = re.search(r"(?:\.venv\\Scripts\\python|\.\\run_python\.bat) analyze\.py (SAP\.DE [^`]+)", line)
            if m:
                out.append(shlex.split(m.group(1)))
    return out


def test_the_readme_example_passes_validation_at_any_price() -> None:
    commands = _readme_commands()
    assert len(commands) == len(_readme_files()) >= 2  # câte un exemplu SAP.DE în fiecare README
    for argv in commands:
        args = build_parser().parse_args(argv)
        validate_inputs(args)
        assert args.entry is None and args.entry_mode is None  # la piață: nicio intrare de comparat cu prețul zilei
        for now in (12.5, 183.68, 200.0, 3456.0):
            levels = resolved_levels(args, lambda: now)
            start = basis.resolve_start(levels.entry, now, None, args.entry_mode)  # nu ridică
            assert not check_levels(start.price, levels.target, levels.stop)
            assert levels.target == pytest.approx(now * 1.12) and levels.stop == pytest.approx(now * 0.94)


def test_target_pct_and_target_cannot_be_given_together() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["SAP.DE", "--target", "200", "--target-pct", "0.1"])
    args = build_parser().parse_args(["SAP.DE", "--target-pct", "0", "--stop-pct", "0.05"])
    with pytest.raises(ValueError):
        validate_inputs(args)
