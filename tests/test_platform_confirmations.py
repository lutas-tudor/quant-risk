"""Valorile confirmate de utilizator în platforma brokerului (``platform.toml``; misiunea 3, etapa 3): levierul CFD,
nivelul de închidere forțată și avertizarea de marjă apar „confirmat în platformă” (nu „neconfirmat în documente”),
precedența rămâne manual > tabel > minim > profil/platformă > implicit, iar cifrele nu se schimbă (5:1 și 50% sunt și
valorile generice ale programului). Profil sintetic în ``tmp_path`` (nicio regulă de broker reală în teste)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from broker import (ORIGIN_LABELS, PLATFORM_FILE, UNCONFIRMED, BrokerError, FieldSource, ResolvedInstrument,
                    load_broker, provenance_table, resolve_instrument_config)

PROFILE = """
[profile]
name = "mini"
display_name = "Mini"
account_currency = "EUR"
valid_from = 2026-03-02
retrieved_at = 2026-03-20
source = "test"

[commission.cfd]
pct = 0.0
min = 0.0

[commission.shares]
pct = 0.001
min = 1.0
"""
PLATFORM = """
[confirmed]
source = "confirmat de utilizator în platformă (exemplu)"
date = 2026-04-14
leverage_cfd = 5.0
margin_closeout_level = 0.5
margin_warning_level = 0.7
notes = "exemplu inventat: verificat cu un ordin de test"
"""
TODAY = dt.date(2026, 4, 15)
CLOSEOUT = "Închidere forțată (equity / marjă)"
WARNING = "Avertizare de marjă (equity / marjă)"


def make(root: Path, platform: str | None = PLATFORM, profile: str = PROFILE) -> Path:
    directory = root / "mini"
    directory.mkdir(parents=True)
    (directory / "profile.toml").write_text(profile, encoding="utf-8")
    if platform is not None:
        (directory / PLATFORM_FILE).write_text(platform, encoding="utf-8")
    return root


def resolve(root: Path, kind: str = "cfd", manual: dict | None = None, today: dt.date = TODAY) -> ResolvedInstrument:
    return resolve_instrument_config("SAP.DE", load_broker("mini", root), manual, kind=kind,
                                     override_origin={k: "--cli" for k in manual or {}}, today=today)


def rows(res: ResolvedInstrument) -> dict[str, FieldSource]:
    return {f.label: f for f in res.provenance}


def test_platform_values_are_used_and_shown_as_confirmed(tmp_path: Path) -> None:
    res = resolve(make(tmp_path))
    r = rows(res)
    assert (r["Levier"].value, r["Levier"].origin, r["Levier"].note) == ("5", "platforma", "")
    assert r["Levier"].origin_label == ORIGIN_LABELS["platforma"] == "confirmat în platformă"
    assert (r[CLOSEOUT].value, r[CLOSEOUT].origin) == ("0,5", "platforma")
    assert (r[WARNING].value, r[WARNING].origin) == ("0,7", "platforma") and "nu închide" in r[WARNING].note
    assert r["Levier"].detail == "platform.toml — confirmat de utilizator în platformă (exemplu), 14.04.2026"
    assert res.config.leverage == 5.0 and res.config.margin_closeout_level == 0.5 and res.margin_warning_level == 0.7
    assert not any(UNCONFIRMED in f.note for f in res.provenance)
    table = provenance_table(res)[1]
    assert ["Levier", "5", "confirmat în platformă", r["Levier"].detail, ""] in table


def test_without_platform_file_the_values_stay_unconfirmed(tmp_path: Path) -> None:
    r = rows(resolve(make(tmp_path, platform=None)))
    assert r["Levier"].origin == "implicit" and UNCONFIRMED in r["Levier"].note
    assert WARNING not in r


def test_manual_override_keeps_precedence(tmp_path: Path) -> None:
    res = resolve(make(tmp_path), manual={"leverage": 2.0})
    r = rows(res)
    assert (r["Levier"].origin, r["Levier"].value, r["Levier"].note) == ("manual", "2", "")  # confirmat → fără notă
    assert res.config.leverage == 2.0 and r[CLOSEOUT].origin == "platforma"


def test_numbers_identical_to_the_generic_values(tmp_path: Path) -> None:
    with_platform = resolve(make(tmp_path / "a")).config
    generic = resolve(make(tmp_path / "b", platform=None)).config
    assert with_platform.effective_leverage == generic.effective_leverage == 5.0
    assert with_platform.closeout_level == generic.closeout_level == 0.5


def test_margin_rows_only_for_cfd(tmp_path: Path) -> None:
    res = resolve(make(tmp_path), kind="shares")
    assert not {"Levier", CLOSEOUT, WARNING} & set(rows(res)) and res.margin_warning_level is None


def test_old_confirmation_asks_for_a_recheck(tmp_path: Path) -> None:
    res = resolve(make(tmp_path), today=dt.date(2027, 3, 1))
    assert any("valorile confirmate în platformă" in w and "reverifică-le" in w for w in res.warnings)
    assert not any("reverifică-le" in w for w in resolve(make(tmp_path / "x")).warnings)


@pytest.mark.parametrize("text, message", [
    ("[altceva]\nx = 1\n", "lipsește secțiunea \\[confirmed\\]"),
    ('[confirmed]\ndate = 2026-04-14\nleverage_cfd = 5.0\n', "source"),
    ('[confirmed]\nsource = "x"\nleverage_cfd = 5.0\n', "lipsește data"),
    ('[confirmed]\nsource = "x"\ndate = 2026-04-14\nlevier = 5.0\n', "chei necunoscute"),
    ('[confirmed]\nsource = "x"\ndate = 2026-04-14\n', "nicio valoare confirmată"),
    ('[confirmed]\nsource = "x"\ndate = 2026-04-14\nleverage_cfd = 500.0\n', "leverage_cfd"),
    ('[confirmed]\nsource = "x"\ndate = 2026-04-14\nmargin_closeout_level = 0.5\nmargin_warning_level = 0.4\n',
     "trebuie să fie peste"),
])
def test_invalid_platform_files_are_refused(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(BrokerError, match=message):
        load_broker("mini", make(tmp_path, platform=text))


def test_value_given_twice_is_refused(tmp_path: Path) -> None:
    profile = PROFILE + "\n[leverage]\ncfd = 5.0\n"
    with pytest.raises(BrokerError, match="într-un singur loc"):
        load_broker("mini", make(tmp_path, profile=profile))
    profile = PROFILE.replace('source = "test"', 'source = "test"\ncloseout_level = 0.5')
    with pytest.raises(BrokerError, match="într-un singur loc"):
        load_broker("mini", make(tmp_path / "b", profile=profile))


def test_broker_check_lists_the_confirmations_and_their_age(tmp_path: Path) -> None:
    from brokers.check import platform_lines

    broker = load_broker("mini", make(tmp_path))
    assert platform_lines(broker, TODAY, 90) == [
        "- levier CFD 5, închidere forțată 0.5, avertizare de marjă 0.7 — confirmat de utilizator în platformă "
        "(exemplu), 14.04.2026 (1 zi; ok)"]
    assert "VECHI" in platform_lines(broker, dt.date(2027, 3, 1), 90)[0]
    assert platform_lines(load_broker("mini", make(tmp_path / "b", platform=None)), TODAY, 90)[0].startswith("Niciuna")
