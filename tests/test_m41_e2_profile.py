"""Misiunea 41 (E2, F2): asistentul scria în ``platform.toml`` propoziția TRADUSĂ a sursei confirmării
(„confirmat de utilizator în contul propriu (asistentul de broker)”), în limba de la confirmare → în engleză, rândul
„Profil de broker” din antet avea o propoziție în română (și invers). La fel profilul generic al „Începutului rapid”
(numele și sursa) și sursa implicită a asistentului de profil.

Acum fișierele noi primesc o valoare stabilă (``app:account_wizard`` …), iar textul se face la afișare, în limba
curentă (``broker.source_text``). Propozițiile vechi (toate versiunile din cataloage, ro și en, și sursa literală a
importatorului XTB) sunt recunoscute la citire și arătate în limba curentă; un text scris de mână rămâne cum e. Niciun
fișier existent nu e rescris.
"""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import pytest

import broker
import i18n
import profile_wizard
import wizard
from i18n import t
from wizard import AccountValues

ROOT = Path(__file__).resolve().parents[1]
OLD_RO = "confirmat de utilizator în contul propriu (asistentul de broker)"
OLD_EN = "confirmed by the user in their own account (the broker wizard)"


def _profile(tmp: Path, platform_source: str | None = None) -> Path:
    brokers = tmp / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "demo_b")
    f = brokers / "demo_b" / "profile.toml"
    raw = f.read_text(encoding="utf-8").replace('name = "example"', 'name = "demo_b"').replace("closeout_level = 0.7\n", "")
    if "[leverage]" in raw:  # levierul și pragul vin din confirmare (ca în test_m74_wizard)
        head, rest = raw.split("[leverage]", 1)
        rest_parts = rest.split("\n[", 1)
        raw = head + ("[" + rest_parts[1] if len(rest_parts) > 1 else "")
    f.write_text(raw, encoding="utf-8")
    if platform_source is not None:
        (brokers / "demo_b" / "platform.toml").write_text(
            f'[confirmed]\nsource = "{platform_source}"\ndate = 2026-10-28\nleverage_cfd = 5\n', encoding="utf-8")
    return brokers


def test_the_wizard_writes_a_stable_code_not_a_sentence(tmp_path: Path) -> None:
    brokers = _profile(tmp_path)
    for lang in ("ro", "en"):
        with i18n.using(lang):
            wizard.write_confirmation(brokers / "demo_b", AccountValues(5.0, 130.0, 50.0, 0.0, True), dt.date(2026, 10, 28))
        text = (brokers / "demo_b" / "platform.toml").read_text(encoding="utf-8")
        assert 'source = "app:account_wizard"' in text
        assert OLD_RO not in text and OLD_EN not in text


@pytest.mark.parametrize("written", [OLD_RO, OLD_EN, "app:account_wizard"])
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_old_sentences_and_the_code_are_shown_in_the_current_language(tmp_path: Path, written: str, lang: str) -> None:
    brokers = _profile(tmp_path, written)
    before = (brokers / "demo_b" / "platform.toml").read_bytes()
    with i18n.using(lang):
        prof = broker.load_broker("demo_b", brokers)
        status = str(broker.profile_status(prof))
        detail = str(prof.platform.describe())
        expected = str(t("broker.source.account_wizard"))
        full = str(t("wizard.confirm_source"))  # detaliul proveniențelor: forma veche, cu paranteze (revizuirea E2)
    other = OLD_EN if lang == "ro" else OLD_RO
    assert expected in status and full in detail
    assert other not in status and other not in detail
    assert broker._flat(other) not in status
    assert (brokers / "demo_b" / "platform.toml").read_bytes() == before  # fișierul existent nu e rescris


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_hand_written_source_is_shown_as_it_is(tmp_path: Path, lang: str) -> None:
    brokers = _profile(tmp_path, "confirmat de utilizator în xStation")
    with i18n.using(lang):
        prof = broker.load_broker("demo_b", brokers)
        assert "platform.toml — confirmat de utilizator în xStation" in str(prof.platform.describe())


def test_every_old_version_is_recognized() -> None:
    """Toate versiunile propozițiilor din cataloage (cheia ``wizard.confirm_source`` n-a avut alt text din M8; literalul
    M7.4 = textul român) și sursa literală a importatorului XTB."""
    for code, old in (("app:account_wizard", OLD_RO), ("app:account_wizard", OLD_EN),
                      ("app:profile_wizard", "introdus de tester în asistent"),
                      ("app:profile_wizard", "entered by the tester in the wizard"),
                      ("app:xtb_import", "importat din documentele oficiale XTB (vezi [[documents]])"),
                      ("app:generic_broker", "Broker generic"), ("app:generic_broker", "Generic broker")):
        for lang in ("ro", "en"):
            with i18n.using(lang):
                assert str(broker.source_text(old)) == str(broker.source_text(code)) != code, (code, old, lang)


def test_the_profile_wizard_default_source_is_a_code() -> None:
    assert profile_wizard.ProfileAnswers(name="x", account_currency="EUR").source == "app:profile_wizard"


def test_the_generic_profile_is_written_with_codes(tmp_path: Path) -> None:
    import services

    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "r", brokers_dir=tmp_path / "b",
                              instrument_toml=tmp_path / "instrument.toml")
    name = services.ensure_generic_profile(paths, "EUR")
    text = (tmp_path / "b" / name / "profile.toml").read_text(encoding="utf-8")
    assert 'display_name = "app:generic_broker"' in text and 'source = "app:quick_start"' in text
    for lang, shown in (("ro", "Broker generic"), ("en", "Generic broker")):
        with i18n.using(lang):
            assert str(broker.load_broker(name, tmp_path / "b").display_name) == shown
