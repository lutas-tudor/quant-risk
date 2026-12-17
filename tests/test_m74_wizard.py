"""Misiunea 7.4, etapa 3: asistentul de broker (logica din wizard.py, fără Streamlit)."""

from __future__ import annotations

import datetime as dt
import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest

import broker
import wizard
from wizard import AccountValues, WizardError, WizardState

ROOT = Path(__file__).resolve().parents[1]


def make_pdf(text: str) -> bytes:
    """Un PDF de o pagină cu textul dat (matplotlib, fonturi TrueType: pdfplumber citește textul)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with matplotlib.rc_context({"pdf.fonttype": 42}):
        fig = plt.figure(figsize=(8, 3))
        for i, line in enumerate(text.splitlines()):
            fig.text(0.05, 0.9 - i * 0.12, line, fontsize=10)
        buf = io.BytesIO()
        fig.savefig(buf, format="pdf")
        plt.close(fig)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# Starea și pașii
# --------------------------------------------------------------------------- #
def test_each_choice_has_its_own_steps_and_the_bar_shows_where_you_are(monkeypatch: pytest.MonkeyPatch) -> None:
    # misiunea 20: cu presetul livrat, XTB are pasul „Datele XTB”; aici fluxul de dinainte (fără preset)
    monkeypatch.setenv("QUANT_RISK_PRESETS", "off")
    s = WizardState(choice="xtb")
    assert s.flow == ("broker", "currency", "documents", "check", "confirm", "done")
    s.next()
    s.next()
    assert s.step == "documents" and s.position() == (3, 6)
    assert [state for _, state in wizard.step_bar(s)] == ["done", "done", "current", "next", "next", "next"]
    s.back()
    assert s.step == "currency"
    assert WizardState(choice="other").flow[2] == "costs" and WizardState(choice="demo").flow == ("broker", "done")


def test_state_survives_storage_and_ignores_garbage() -> None:
    s = WizardState(step="confirm", choice="xtb", profile="xtb", currency="EUR", received=True)
    assert WizardState.from_dict(json.loads(json.dumps(s.to_dict()))) == s
    assert WizardState.from_dict({"step": "nu-exista", "x": 1}).step == "broker"
    assert WizardState.from_dict(None) == WizardState()


def test_a_non_eur_account_blocks_real_analyses_with_a_clear_message() -> None:
    assert WizardState(currency="EUR").blocked is None and WizardState().blocked is None
    msg = WizardState(currency="ron").blocked
    assert msg and "RON" in msg and "doar conturi în EUR" in msg and "cifrele ar fi greșite" in msg and "demo" in msg
    with pytest.raises(WizardError):
        wizard.check_currency("euro")


# --------------------------------------------------------------------------- #
# Documentele: recunoscute după conținut, nu după nume
# --------------------------------------------------------------------------- #
def test_documents_are_recognized_by_content_not_by_name(tmp_path: Path) -> None:
    fees = make_pdf("TABELUL DE COMISIOANE SI TAXE\nIn vigoare din 13.07.2026")
    swaps = make_pdf("Tabela ratelor punctelor swap pe instrumente derivate Actiuni CFD si ETF CFD\n"
                     "In vigoare din 06.07.2026")
    other = make_pdf("Factura de energie electrica\nluna octombrie")
    results = wizard.store_uploads([("scan001.pdf", fees), ("tabel.pdf", swaps), ("factura.pdf", other),
                                    ("nu-e-pdf.pdf", b"text simplu")], tmp_path / "xtb")
    by_name = {r.name: r for r in results}
    assert by_name["scan001.pdf"].key == "fees" and "13.07.2026" in by_name["scan001.pdf"].message
    assert by_name["tabel.pdf"].key == "stock_swaps"
    assert by_name["factura.pdf"].key is None and by_name["nu-e-pdf.pdf"].key is None
    found = wizard.documents_found(tmp_path / "xtb")
    assert set(found) == {"fees", "stock_swaps"} and found["fees"].valid_from == dt.date(2026, 7, 13)
    assert (tmp_path / "xtb" / "source" / "fees.pdf").is_file()
    missing = [d.key for d in wizard.missing_documents(found)]
    assert missing == ["stock_specs", "cfd_specs", "other_swaps"]


def test_every_document_says_what_the_figures_lose_without_it() -> None:
    assert [d.key for d in wizard.XTB_DOCS] == ["fees", "stock_specs", "stock_swaps", "cfd_specs", "other_swaps"]
    from brokers.importers.xtb_pdf import DOC_TITLES

    assert {d.key for d in wizard.XTB_DOCS} == set(DOC_TITLES)
    swap = wizard.DOC_BY_KEY["stock_swaps"].if_missing
    assert "finanțare" in swap and "0" in swap and "optimiste" in swap
    for d in wizard.XTB_DOCS:
        assert d.if_missing.startswith("Fără el") and d.gives
    assert "http" not in wizard.WHERE_TO_FIND  # adresele oficiale nu sunt în fișierele locale: nu se inventează


# --------------------------------------------------------------------------- #
# Confirmarea din cont
# --------------------------------------------------------------------------- #
def test_leverage_calculator_from_a_test_order() -> None:
    assert wizard.leverage_from_order(41.41, 207.08) == pytest.approx(5.0, abs=0.01)
    for bad in ((0, 100), (None, 100), (200, 100)):
        with pytest.raises(WizardError):
            wizard.leverage_from_order(*bad)  # type: ignore[arg-type]


def test_confirmation_needs_every_value_and_the_check_box(tmp_path: Path) -> None:
    empty = AccountValues(None, None, None, None, False)
    assert len(empty.problems()) == 5
    assert AccountValues(5, 50, 70, 0, True).problems() == [
        "Avertizarea trebuie să fie peste pragul de închidere forțată (ex. 100% și 50%)."]
    with pytest.raises(WizardError, match="Bifează"):
        wizard.write_confirmation(tmp_path, AccountValues(5, 130, 50, 0, False))


def test_the_confirmation_is_written_loaded_and_shown_in_every_report_header(tmp_path: Path) -> None:
    brokers = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", brokers / "demo_b")
    text = (brokers / "demo_b" / "profile.toml").read_text(encoding="utf-8")
    (brokers / "demo_b" / "profile.toml").write_text(  # fără levier / închidere în profil: le dă confirmarea
        text.replace("closeout_level = 0.7\n", "").replace('name = "example"', 'name = "demo_b"'),
        encoding="utf-8")
    raw = (brokers / "demo_b" / "profile.toml").read_text(encoding="utf-8")
    if "[leverage]" in raw:
        head, rest = raw.split("[leverage]", 1)
        rest = rest.split("\n[", 1)
        (brokers / "demo_b" / "profile.toml").write_text(head + ("[" + rest[1] if len(rest) > 1 else ""),
                                                         encoding="utf-8")
    before = broker.profile_status(broker.load_broker("demo_b", brokers))
    assert "NECONFIRMATE" in before
    wizard.write_confirmation(brokers / "demo_b", AccountValues(5.0, 130.0, 50.0, 0.0, True), dt.date(2026, 10, 28))
    prof = broker.load_broker("demo_b", brokers)
    assert prof.platform is not None and prof.platform.leverage_cfd == 5.0
    assert prof.platform.margin_closeout_level == 0.5 and prof.platform.margin_warning_level == 1.3
    status = broker.profile_status(prof)
    # misiunea 29 (C7): sursa fără paranteze proprii (starea o pune deja între paranteze)
    assert "confirmate la 28.10.2026" in status and broker._flat(wizard.CONFIRM_SOURCE) in status
    assert "((" not in status and "))" not in status
    res = broker.resolve_instrument_config("SAP.DE", prof, kind="cfd")
    assert res.profile_status == status

    from run_header import header_items

    class Sim:  # doar ce citește antetul
        class config:
            drift_mode, calibration_years, n_paths, seed, periods_per_year = "zero", 5, 1000, 1, 252
        calibration = {"n_returns": 100, "vol_annual": 0.2}
        models: dict = {}
        spot = 100.0

    items = header_items(Sim(), None, res.config, None, res)
    assert any(i.label == "Profil de broker" and i.value == status for i in items)


# --------------------------------------------------------------------------- #
# Vârsta profilului: o singură dată peste 30 de zile, mai sever peste 90
# --------------------------------------------------------------------------- #
def test_profile_age_warns_once_after_30_days_and_more_severely_after_90() -> None:
    prof = broker.load_broker("example", ROOT / "brokers")
    ref = prof.retrieved_at or prof.valid_from
    assert wizard.age_notice(prof, [], ref + dt.timedelta(days=30)) is None
    key, level, text = wizard.age_notice(prof, [], ref + dt.timedelta(days=45))  # type: ignore[misc]
    assert level == "avertisment" and "45 de zile" in text
    assert wizard.age_notice(prof, [key], ref + dt.timedelta(days=45)) is None  # deja arătat
    key2, level2, text2 = wizard.age_notice(prof, [key], ref + dt.timedelta(days=100))  # type: ignore[misc]
    assert level2 == "sever" and key2 != key and "înainte de decizii" in text2


# --------------------------------------------------------------------------- #
# Profil primit de la altcineva
# --------------------------------------------------------------------------- #
def test_a_profile_travels_without_account_values_and_arrives_marked_received(tmp_path: Path) -> None:
    src = tmp_path / "eu" / "example"
    shutil.copytree(ROOT / "brokers" / "example", src)
    (src / "platform.toml").write_text('[confirmed]\nsource = "x"\ndate = 2026-10-01\nmargin_warning_level = 0.9\n',
                                       encoding="utf-8")
    data = wizard.export_profile(src)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert set(z.namelist()) == {"quant_risk_profile.json", "profile.toml", "instruments.csv"}
    other = tmp_path / "altcineva" / "brokers"
    other.mkdir(parents=True)
    name = wizard.import_profile_archive(data, other, today=dt.date(2026, 10, 28))
    prof = broker.load_broker(name, other)
    assert prof.received and prof.platform is None
    assert "primite de la altcineva" in broker.profile_status(prof)
    with pytest.raises(WizardError, match="Există deja"):
        wizard.import_profile_archive(data, other)
    assert wizard.import_profile_archive(data, other, replace_existing=True) == name


def test_tampered_or_foreign_archives_are_refused(tmp_path: Path) -> None:
    data = wizard.export_profile(ROOT / "brokers" / "example")

    def rebuild(change) -> bytes:
        src = zipfile.ZipFile(io.BytesIO(data))
        files = {n: src.read(n) for n in src.namelist()}
        change(files)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n, d in files.items():
                z.writestr(n, d)
        return buf.getvalue()

    cases = {
        "Suma de control": rebuild(lambda f: f.__setitem__("instruments.csv", f["instruments.csv"] + b"\n")),
        "neașteptate": rebuild(lambda f: f.__setitem__("platform.toml", b"[confirmed]")),
        "manifestul": rebuild(lambda f: f.pop("quant_risk_profile.json")),
        "nu e o arhivă": b"nu e zip",
    }
    for message, archive in cases.items():
        with pytest.raises(WizardError, match=message):
            wizard.import_profile_archive(archive, tmp_path / "b")
    assert not any((tmp_path / "b").glob("*")) if (tmp_path / "b").exists() else True


def test_a_bad_instruments_table_is_refused_and_the_old_one_kept(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "brokers" / "example", tmp_path / "example")
    old = (tmp_path / "example" / "instruments.csv").read_bytes()
    with pytest.raises(WizardError, match="formatul"):
        wizard.store_instruments_csv(b"symbol;kind\nSAP.DE;nu-exista\n", tmp_path / "example", tmp_path, "example")
    assert (tmp_path / "example" / "instruments.csv").read_bytes() == old
    assert wizard.store_instruments_csv(old, tmp_path / "example", tmp_path, "example") > 0
