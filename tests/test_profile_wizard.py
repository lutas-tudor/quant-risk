"""Misiunea 6, etapa 2.2: șablonul de broker (fără date reale) și asistentul care creează profilul testerului."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import pytest

import profile_wizard as pw
from broker import list_brokers, load_broker, resolve_instrument_config

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "brokers" / "_template"
TODAY = dt.date(2026, 10, 26)


def test_template_has_no_real_broker_data_and_is_not_listed_as_a_broker(tmp_path: Path) -> None:
    files = {p.name for p in TEMPLATE.iterdir()}
    assert {"profile.toml", "platform.toml", "instruments.csv"} <= files
    text = " ".join((TEMPLATE / f).read_text(encoding="utf-8") for f in ("profile.toml", "platform.toml"))
    # misiunea 32: valorile XTB nu se mai scriu nici aici; verificarea lor e tools/preset/xtb_content.py (privată)
    assert pw.TODO in text and "xtb" not in text.lower()
    assert (TEMPLATE / "instruments.csv").read_text(encoding="utf-8").count("\n") == 1  # doar antetul
    root = tmp_path / "brokers"
    shutil.copytree(TEMPLATE, root / "_template")
    assert list_brokers(root) == []  # șablonul nu e un profil (nici implicit în aplicație)


def test_wizard_creates_a_valid_profile_and_asks_only_what_is_missing(tmp_path: Path) -> None:
    root = tmp_path / "brokers"
    answers = pw.ProfileAnswers(name="brokerul_meu", account_currency="EUR")
    asked: list[str] = []
    # procentele se scriu ca procente (misiunea 14, A13-21): 50 = 50%, 0,1 = 0,1%
    replies = iter(["Brokerul meu", "5", "50", "130", "0,1", "5", "", "0.32", "0.32", "0.2"])

    def read(prompt: str) -> str:
        asked.append(prompt)
        return next(replies)

    pw.ask(answers, read=read, write=lambda _: None)
    assert not any(p.startswith("Numele profilului") or p.startswith("Moneda contului") for p in asked)  # date deja
    assert answers.commission_cfd_pct is None  # Enter gol = necunoscut, nu inventat
    path = pw.create_profile(root, answers, TODAY)
    broker = load_broker("brokerul_meu", root)
    assert path == root / "brokerul_meu" and broker.account_currency == "EUR"
    res = resolve_instrument_config("SAP.DE", broker, kind="cfd", today=TODAY)
    assert res.config.leverage == 5.0 and res.config.margin_closeout_level == 0.5 and res.margin_warning_level == 1.3
    assert res.config.spread_entry == pytest.approx(0.002)
    shares = resolve_instrument_config("SAP.DE", broker, kind="shares", today=TODAY)
    assert shares.config.commission_pct == pytest.approx(0.001) and shares.config.commission_min_eur == 5.0
    assert "commission_cfd_pct" in pw.missing(answers)
    assert pw.TODO in (root / "brokerul_meu" / "profile.toml").read_text(encoding="utf-8")


def test_wizard_refuses_bad_answers_and_never_overwrites(tmp_path: Path) -> None:
    root = tmp_path / "brokers"
    with pytest.raises(ValueError, match="numele profilului"):
        pw.create_profile(root, pw.ProfileAnswers(name="Bad Name", account_currency="EUR"), TODAY)
    with pytest.raises(ValueError, match="avertizarea de marjă"):
        pw.create_profile(root, pw.ProfileAnswers(name="ok", account_currency="EUR", closeout_level=0.5, margin_warning_level=0.4), TODAY)
    with pytest.raises(ValueError, match="moneda contului"):  # obligatorie: nu se presupune EUR
        pw.create_profile(root, pw.ProfileAnswers(name="ok"), TODAY)
    pw.create_profile(root, pw.ProfileAnswers(name="ok", account_currency="EUR"), TODAY)
    with pytest.raises(ValueError, match="există deja"):
        pw.create_profile(root, pw.ProfileAnswers(name="ok", account_currency="EUR", leverage_cfd=5.0), TODAY)


def test_wizard_cli_without_questions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "brokers"
    code = pw.main(["--brokers-dir", str(root), "--no-input", "--name", "test-cli", "--account-currency", "EUR",
                    "--leverage-cfd", "5"])
    assert code == 0 and (root / "test-cli" / "platform.toml").is_file()
    assert "Necompletat" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# 2.3 — importatorul pentru alt broker (CSV fictiv), verificat cu brokers.check
# --------------------------------------------------------------------------- #
def test_import_other_broker_csv_into_a_wizard_profile_and_check_it(tmp_path: Path) -> None:
    from brokers import check
    from brokers.importers import generic_csv

    root = tmp_path / "brokers"
    pw.create_profile(root, pw.ProfileAnswers(name="alt", account_currency="EUR", leverage_cfd=5.0, closeout_level=0.5), TODAY)
    data = ROOT / "samples" / "other_broker"  # misiunea 17: în pachet, lângă DEMO.DE.csv (docs/importator.md)
    out = root / "alt" / "instruments.csv"
    assert generic_csv.main([str(data / "specs.csv"), "--mapping", str(data / "mapping.toml"), "--out", str(out)]) == 0
    broker = load_broker("alt", root)
    assert {s.symbol for s in broker.instruments} == {"SAP.DE", "AAPL.US", "MC.PA"}
    res = resolve_instrument_config("AAPL.US", broker, kind="cfd", today=TODAY)
    assert res.config.spread_entry == pytest.approx(0.0015)  # 15 bp = minimul (markup-ul) din rândul instrumentului
    assert next(f for f in res.provenance if f.label == "Spread").origin == "minim"
    assert check.main(["alt", "--brokers-dir", str(root), "--today", TODAY.isoformat()]) == 0
    assert (root / "alt" / "CHECK.md").is_file()
