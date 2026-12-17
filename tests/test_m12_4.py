"""Misiunea 12.4: asistentul nu mai pierde confirmările, documentele sursă fără dubluri, o singură cifră pentru
break-even-ul cu finanțarea, orizonturile în zile în cuvinte.

1. La reimport (asistentul de broker), ``platform.toml`` își păstrează secțiunile (reținerea pe dividend, etichetele,
   notele); o valoare confirmată nu se schimbă fără bifa ei; înainte de orice scriere, ``platform.toml.bak-AAAAMMZZ``.
   Regresia (31.10.2026): reimportul XTB a scris ``platform.toml`` de la zero → reținerea de 30% la acțiunile din SUA
   a dispărut, iar avertizarea de marjă confirmată a fost înlocuită cu 100% fără ca valoarea veche să fie arătată.
2. Documentele sursă: aceeași versiune (SHA-256) nu se copiază a doua oară; o versiune nouă mută pe cea veche în
   ``source/arhiva/``; ``tools/cleanup_xtb_sources.py`` mută (nu șterge) dublurile existente.
3. „Cu finanțarea pe orizont” = :func:`instrument.cost_move` (toate costurile medii ale EV, cu reținerea pe dividend).
4. ``120d`` = 120 de bare la orice instrument; în text „120 de zile”, nu „0.4762y”.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

import broker
import i18n
import wizard
from analyze import parse_horizons
from i18n import HorizonLabel, t
from pipeline import build_configs, day_horizons
from test_m12_3_plain_everywhere import CFD, analysis, page_text
from test_m74_wizard import make_pdf
from sizing import TradeLevels
from wizard import AccountValues, WizardError

ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 10, 31)
PLATFORM = """# Valori de test (un platform.toml confirmat în platformă)
[confirmed]
source = "platforma (exemplu)"
date = 2026-10-09
leverage_cfd = 5.0
margin_closeout_level = 0.5
margin_warning_level = 1.3
notes = "verificat cu un ordin de test"

[dividend_withholding_shares]
US = { rate = 0.3, status = "presupus", source = "rata fără tratat (exemplu)" }
CH = { rate = 0.35, status = "neconfirmat", source = "rata standard" }

[labels.en]
source = "xStation, meniul în engleză"
margin_call = "Margin Call"
"""


def profile_without_leverage(brokers: Path, name: str = "demo_b") -> Path:
    """Profilul exemplu fără levier / închidere în ``profile.toml`` (le dă ``platform.toml``), ca la XTB."""
    shutil.copytree(ROOT / "brokers" / "example", brokers / name)
    path = brokers / name / "profile.toml"
    raw = path.read_text(encoding="utf-8").replace("closeout_level = 0.7\n", "").replace(
        'name = "example"', f'name = "{name}"')
    if "[leverage]" in raw:
        head, rest = raw.split("[leverage]", 1)
        rest = rest.split("\n[", 1)
        raw = head + ("[" + rest[1] if len(rest) > 1 else "")
    path.write_text(raw, encoding="utf-8")
    return brokers / name


def with_platform(brokers: Path) -> Path:
    d = profile_without_leverage(brokers)
    (d / "platform.toml").write_text(PLATFORM, encoding="utf-8")
    broker.load_broker(d.name, brokers)  # pornim de la un profil valid
    return d


def sections(path: Path) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


# --------------------------------------------------------------------------- #
# 1. platform.toml
# --------------------------------------------------------------------------- #
def test_reconfirming_keeps_every_other_section_and_makes_a_backup(tmp_path: Path) -> None:
    d = with_platform(tmp_path)
    before = sections(d / "platform.toml")
    wizard.write_confirmation(d, AccountValues(5.0, 130.0, 50.0, 0.0, True), TODAY)  # aceleași valori: fără bife
    after = sections(d / "platform.toml")
    for name in ("dividend_withholding_shares", "labels"):
        assert after[name] == before[name]
    assert after["confirmed"]["notes"] == "verificat cu un ordin de test"  # cheie necunoscută pasului: păstrată
    assert after["confirmed"]["date"] == TODAY and after["confirmed"]["margin_warning_level"] == 1.3
    backup = d / "platform.toml.bak-20261031"
    assert backup.read_text(encoding="utf-8") == PLATFORM  # copia = fișierul dinaintea scrierii
    prof = broker.load_broker(d.name, tmp_path)
    assert prof.platform.dividend_withholding_shares["US"].rate == 0.3
    assert prof.labels["en"]["margin_call"] == "Margin Call"
    wizard.write_confirmation(d, AccountValues(5.0, 130.0, 50.0, 0.0, True), TODAY)
    assert (d / "platform.toml.bak-20261031-2").is_file() and backup.read_text(encoding="utf-8") == PLATFORM


def test_a_changed_confirmed_value_needs_its_own_tick(tmp_path: Path) -> None:
    d = with_platform(tmp_path)
    values = AccountValues(5.0, 100.0, 50.0, 0.0, True)  # avertizarea confirmată → 100% (ca la reimportul din 31.10)
    rows = {r.key: r for r in wizard.confirmation_rows(d, values)}
    assert rows["margin_warning_level"].changed and not rows["leverage_cfd"].changed
    assert (rows["margin_warning_level"].existing, rows["margin_warning_level"].new) == (1.3, 1.0)
    assert rows["margin_warning_level"].document is None  # nu apare în documente
    with pytest.raises(WizardError, match="130% → 100%"):
        wizard.write_confirmation(d, values, TODAY)
    assert (d / "platform.toml").read_text(encoding="utf-8") == PLATFORM  # nimic scris
    assert not list(d.glob("platform.toml.bak-*"))  # nici copia: nu s-a scris nimic
    wizard.write_confirmation(d, values, TODAY, accepted=["margin_warning_level"])
    after = sections(d / "platform.toml")
    assert after["confirmed"]["margin_warning_level"] == 1.0
    assert after["dividend_withholding_shares"]["US"]["rate"] == 0.3


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_change_message_names_old_and_new_values(tmp_path: Path, lang: str) -> None:
    d = with_platform(tmp_path)
    with i18n.using(lang):
        label = t("wizard.confirm_field.leverage_cfd")
        with pytest.raises(WizardError) as err:
            wizard.write_confirmation(d, AccountValues(4.0, 130.0, 50.0, 0.0, True), TODAY)
    assert label in str(err.value) and "5× → 4×" in str(err.value)


def test_first_confirmation_still_writes_a_fresh_file(tmp_path: Path) -> None:
    d = profile_without_leverage(tmp_path)
    wizard.write_confirmation(d, AccountValues(5.0, 130.0, 50.0, 0.0, True), TODAY)
    assert sections(d / "platform.toml")["confirmed"]["leverage_cfd"] == 5.0
    assert not list(d.glob("platform.toml.bak-*"))  # nu exista nimic de copiat
    assert broker.load_broker(d.name, tmp_path).platform.margin_closeout_level == 0.5


def test_an_unreadable_platform_file_is_not_overwritten(tmp_path: Path) -> None:
    d = profile_without_leverage(tmp_path)
    (d / "platform.toml").write_text("[confirmed\nstricat", encoding="utf-8")
    with pytest.raises(WizardError):
        wizard.write_confirmation(d, AccountValues(5.0, 130.0, 50.0, 0.0, True), TODAY)
    assert (d / "platform.toml").read_text(encoding="utf-8") == "[confirmed\nstricat"


def test_a_reimport_does_not_lose_the_existing_sections(tmp_path: Path) -> None:
    """Reimportul (``write_import`` rescrie ``profile.toml`` și tabelul) + confirmarea din nou: secțiunile rămân."""
    from brokers.importers.xtb_pdf import GENERATED_MARKER

    d = with_platform(tmp_path)
    raw = (d / "profile.toml").read_text(encoding="utf-8")
    (d / "profile.toml").write_text(f"# {GENERATED_MARKER}\n" + raw.replace("2026", "2026", 1), encoding="utf-8")
    before = (d / "platform.toml").read_bytes()
    assert wizard.document_overlaps(d) == []
    assert wizard.kept_sections(d) == ["[dividend_withholding_shares] US, CH", "[labels.en]"]
    assert (d / "platform.toml").read_bytes() == before  # reimportul nu atinge platform.toml
    wizard.write_confirmation(d, AccountValues(5.0, 130.0, 50.0, 0.0, True), TODAY)
    after = sections(d / "platform.toml")
    assert set(after) == {"confirmed", "dividend_withholding_shares", "labels"}
    assert after["dividend_withholding_shares"] == tomllib.loads(PLATFORM)["dividend_withholding_shares"]


def test_values_that_the_documents_now_give_are_shown_side_by_side_and_decided_one_by_one(tmp_path: Path) -> None:
    d = with_platform(tmp_path)
    profile = d / "profile.toml"
    text = profile.read_text(encoding="utf-8")
    assert "shares_examples = { DE = 0.26 }" in text
    profile.write_text(text.replace("[profile]\n", "[profile]\ncloseout_level = 0.3\n", 1).replace(
        "shares_examples = { DE = 0.26 }", "shares_examples = { DE = 0.26, CH = 0.25 }"), encoding="utf-8")
    overlaps = {o.key: o for o in wizard.document_overlaps(d)}
    assert set(overlaps) == {"margin_closeout_level", "withholding:CH"}
    assert (overlaps["margin_closeout_level"].document, overlaps["margin_closeout_level"].existing) == (0.3, 0.5)
    with pytest.raises(broker.BrokerError):  # regula veche: aceeași valoare în ambele fișiere = profil refuzat
        broker.load_broker(d.name, tmp_path)
    assert broker.load_broker(d.name, tmp_path, include_platform=False).platform is None
    wizard.use_document_values(d, ["withholding:CH"], TODAY)  # doar țara aleasă
    left = sections(d / "platform.toml")
    assert set(left["dividend_withholding_shares"]) == {"US"} and left["confirmed"]["margin_closeout_level"] == 0.5
    assert (d / "platform.toml.bak-20261031").read_text(encoding="utf-8") == PLATFORM
    assert [o.key for o in wizard.document_overlaps(d)] == ["margin_closeout_level"]
    wizard.use_document_values(d, ["margin_closeout_level"], TODAY)
    prof = broker.load_broker(d.name, tmp_path)
    assert prof.closeout_level == 0.3 and prof.platform.margin_warning_level == 1.3 and prof.platform.leverage_cfd == 5
    assert prof.labels["en"]["margin_call"] == "Margin Call"


def test_replacing_a_profile_from_an_archive_keeps_the_old_folder_and_your_confirmations(tmp_path: Path) -> None:
    brokers = tmp_path / "brokers"
    d = with_platform(brokers)
    (d / "source").mkdir()
    (d / "source" / "fees.pdf").write_bytes(b"%PDF documentul meu")
    data = wizard.export_profile(d)
    name = wizard.import_profile_archive(data, brokers, replace_existing=True, today=TODAY)
    kept = [p for p in brokers.iterdir() if p.name.startswith("_replaced_demo_b_")]
    assert len(kept) == 1 and (kept[0] / "source" / "fees.pdf").is_file()  # nimic șters
    assert (kept[0] / "platform.toml").read_text(encoding="utf-8") == PLATFORM
    prof = broker.load_broker(name, brokers)
    assert prof.received and prof.platform.dividend_withholding_shares["US"].rate == 0.3
    assert name in broker.list_brokers(brokers) and kept[0].name not in broker.list_brokers(brokers)


# --------------------------------------------------------------------------- #
# 2. Documentele sursă
# --------------------------------------------------------------------------- #
FEES_V1 = "TABELUL DE COMISIOANE SI TAXE\nIn vigoare din 13.07.2026"
FEES_V2 = "TABELUL DE COMISIOANE SI TAXE\nIn vigoare din 17.08.2026"
FEES_V0 = "TABELUL DE COMISIOANE SI TAXE\nIn vigoare din 04.05.2026"


def pdfs(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.glob("*.pdf"))


def hashes(folder: Path) -> set[str]:
    return {hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*.pdf")}


def test_the_same_version_is_not_copied_twice(tmp_path: Path) -> None:
    v1 = make_pdf(FEES_V1)
    res = wizard.store_uploads([("tabel.pdf", v1), ("tabel (1).pdf", v1)], tmp_path)
    assert [r.key for r in res] == ["fees", "fees"]
    assert res[1].message == t("wizard.store_uploads.same_version", title=wizard.DOC_BY_KEY["fees"].title,
                               date=t("wizard.store_uploads.in_vigoare_din", valid_from=dt.date(2026, 7, 13)))
    again = wizard.store_uploads([("descarcat-din-nou.pdf", v1)], tmp_path)
    assert again[0].key == "fees" and pdfs(tmp_path / "source") == ["fees.pdf"]
    assert not (tmp_path / "source" / wizard.ARCHIVE_DIR).exists()


def test_a_copy_already_in_source_under_another_name_is_reused_not_duplicated(tmp_path: Path) -> None:
    """Cazul din 31.10.2026: PDF-urile puse de mână în ``source/`` (import din linia de comandă), apoi încărcate în
    asistent → 10 fișiere în loc de 5."""
    v1 = make_pdf(FEES_V1)
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "comisioane_brokerului.pdf").write_bytes(v1)
    wizard.store_uploads([("comisioane_brokerului.pdf", v1)], tmp_path)
    assert pdfs(tmp_path / "source") == ["comisioane_brokerului.pdf"]
    assert wizard.documents_found(tmp_path)["fees"].file == "comisioane_brokerului.pdf"


def test_a_new_version_moves_the_old_one_to_the_archive(tmp_path: Path) -> None:
    v1, v2 = make_pdf(FEES_V1), make_pdf(FEES_V2)
    wizard.store_uploads([("v1.pdf", v1)], tmp_path)
    res = wizard.store_uploads([("v2.pdf", v2)], tmp_path, now=dt.datetime(2026, 8, 18, 9, 0))
    assert "arhiva" in res[0].message
    source = tmp_path / "source"
    assert pdfs(source) == ["fees.pdf"] and (source / "fees.pdf").read_bytes() == v2
    assert pdfs(source / "arhiva") == ["fees.pdf"] and (source / "arhiva" / "fees.pdf").read_bytes() == v1
    archive = wizard._read_archive_index(source)
    assert archive[0]["reason"] == "replaced" and archive[0]["valid_from"] == "2026-07-13"
    assert wizard.documents_found(tmp_path)["fees"].valid_from == dt.date(2026, 8, 17)
    old = wizard.store_uploads([("v0.pdf", make_pdf(FEES_V0))], tmp_path)  # mai veche decât cea curentă
    assert old[0].key == "fees" and (source / "fees.pdf").read_bytes() == v2
    assert len(pdfs(source / "arhiva")) == 2 and pdfs(source) == ["fees.pdf"]
    wizard.store_uploads([("v1-iar.pdf", v1)], tmp_path)  # deja în arhivă: nu se copiază a doua oară
    assert len(pdfs(source / "arhiva")) == 2


def test_cleanup_moves_duplicates_and_old_versions_never_deletes(tmp_path: Path) -> None:
    v1, v2, v0 = make_pdf(FEES_V1), make_pdf(FEES_V2), make_pdf(FEES_V0)
    wizard.store_uploads([("v1.pdf", v1)], tmp_path)
    source = tmp_path / "source"
    (source / "tabelul-de-comisioane.pdf").write_bytes(v1)  # copie identică
    (source / "copie (2).pdf").write_bytes(v1)
    (source / "vechi.pdf").write_bytes(v0)  # versiune mai veche
    (source / "nou.pdf").write_bytes(v2)  # versiune mai nouă: rămâne, doar semnalată
    (source / "factura.pdf").write_bytes(make_pdf("Factura de energie electrica"))
    before = hashes(tmp_path)
    plan = {m.file: m for m in wizard.plan_source_cleanup(tmp_path)}
    assert {f: (m.reason, m.move) for f, m in plan.items()} == {
        "copie (2).pdf": ("duplicate", True), "tabelul-de-comisioane.pdf": ("duplicate", True),
        "vechi.pdf": ("older", True), "nou.pdf": ("newer", False), "factura.pdf": ("unknown", False)}
    assert pdfs(source) == sorted(["fees.pdf", "tabelul-de-comisioane.pdf", "copie (2).pdf", "vechi.pdf", "nou.pdf",
                                   "factura.pdf"])  # planul nu mută nimic
    moved = wizard.apply_source_cleanup(tmp_path, list(plan.values()))
    assert len(moved) == 3 and pdfs(source) == ["factura.pdf", "fees.pdf", "nou.pdf"]
    assert hashes(tmp_path) == before  # nimic șters
    assert {e["reason"] for e in wizard._read_archive_index(source)} == {"duplicate", "older"}
    assert wizard.plan_source_cleanup(tmp_path)[0].reason in ("newer", "unknown")
    assert not any(m.move for m in wizard.plan_source_cleanup(tmp_path))


def test_cleanup_tool_is_a_dry_run_by_default(tmp_path: Path) -> None:
    v1 = make_pdf(FEES_V1)
    wizard.store_uploads([("v1.pdf", v1)], tmp_path)
    (tmp_path / "source" / "dublura.pdf").write_bytes(v1)
    tool = ROOT / "tools" / "cleanup_xtb_sources.py"
    env_run = dict(capture_output=True, text=True, encoding="utf-8", timeout=180)
    r = subprocess.run([sys.executable, str(tool), "--profile-dir", str(tmp_path), "--lang", "ro"], **env_run)
    assert r.returncode == 0 and "Ar muta: dublura.pdf" in r.stdout and "--apply" in r.stdout
    assert (tmp_path / "source" / "dublura.pdf").is_file()
    r = subprocess.run([sys.executable, str(tool), "--profile-dir", str(tmp_path), "--apply", "--lang", "en"],
                       **env_run)
    assert r.returncode == 0 and "Moved: dublura.pdf" in r.stdout
    assert (tmp_path / "source" / "arhiva" / "dublura.pdf").is_file()
    assert not (tmp_path / "source" / "dublura.pdf").exists()


# --------------------------------------------------------------------------- #
# 3. Break-even cu finanțarea = toate costurile medii (aceeași funcție)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_break_even_with_financing_is_the_cost_move_one_figure(tmp_path: Path, lang: str) -> None:
    res = analysis(tmp_path, lang, TradeLevels(), CFD)
    ex = res.execution
    assert ex.break_even_by_horizon == {h: ex.cost_move(h) for h in ("3m", "1y")}
    text = " ".join(page_text(res).split())
    with i18n.using(lang):
        head = t("instrument.position_lines.cu_finantarea_pe").strip()
        assert text.count(head) == 1
        for key in ("instrument.position_lines.cu_finantarea_fara_div", "instrument.position_lines.cost_move"):
            assert not i18n.has(key)
        assert {"ro": "reținerea pe dividend", "en": "dividend withholding"}[lang] in head


# --------------------------------------------------------------------------- #
# 4. Orizonturi în zile
# --------------------------------------------------------------------------- #
def test_day_horizons_are_exact_bars_for_any_instrument() -> None:
    h = parse_horizons("1m,120d,1y")
    assert isinstance(next(k for k in h if k == "120d"), HorizonLabel) and not isinstance(next(iter(h)), HorizonLabel)
    for ppy in (252, 365):
        sim_cfg, _ = build_configs(periods_per_year=ppy, horizons=h, n_paths=100)
        assert sim_cfg.horizon_steps()["120d"] == 120
    assert day_horizons({"120d": 0.5, "1y": 1.0}, 365) == {"120d": 120 / 365, "1y": 1.0}
    for bad in ("120.5d", "0d", "12x"):
        with pytest.raises(ValueError):
            parse_horizons(bad)


@pytest.mark.parametrize("lang,words", [("ro", ["120 de zile", "1 zi", "101 zile", "cam 6 luni", "24 de luni"]),
                                        ("en", ["120 days", "1 day", "101 days", "about 6 months", "24 months"])])
def test_horizon_words(lang: str, words: list[str]) -> None:
    with i18n.using(lang):
        assert [i18n.horizon_words(x) for x in ("120d", "1d", "101d", "0.4762y", "24m")] == words
        assert f"{HorizonLabel('120d')}" == words[0] and str(HorizonLabel("120d")) == "120d"
        assert t("target_first_note.plain", n=3, horizon="120d") == t("target_first_note.plain", n=3, horizon=words[0])
        assert i18n.horizon_words("1y") == t("plain.horizon.y_one", n=1)  # lunile / anii întregi: neschimbați


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a_day_horizon_reads_in_words_in_the_summary_and_the_report(tmp_path: Path, lang: str) -> None:
    from pipeline import run_full_analysis
    from data_manager import DataManager, DataManagerConfig
    from test_m12_3_plain_everywhere import Provider

    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [Provider()])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons=parse_horizons("3m,120d"), n_paths=300, seed=4)
    with i18n.using(lang):
        res = run_full_analysis("X.DE", manager, sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / lang,
                                copy_prompt=False, replay=False, sensitivity=False,
                                levels=TradeLevels(stop=290.0), instrument=CFD)  # focus: ultimul orizont
        words = i18n.horizon_words("120d")
    assert any(words in s for s in res.plain_summary.sentences)
    text = " ".join(page_text(res).split())
    assert words in text and "0.4762y" not in text
    import re

    prose = [m.group(0) for m in re.finditer(r"\b(?:la|at|pe|over|până la|up to) 120d\b", text)]
    assert prose == []  # în fraze: în cuvinte (în coloanele tabelelor rămâne codul, lângă „3m”)
    assert ", 120d" not in text and "120d," not in text  # nici în listele de orizonturi din fraze


def test_horizon_labels_survive_pickle_and_json() -> None:
    import json
    import pickle

    h = HorizonLabel("120d")
    assert isinstance(pickle.loads(pickle.dumps(h)), HorizonLabel) and json.dumps({h: 1}) == '{"120d": 1}'
    assert {"120d": 1}[h] == 1


def test_archive_export_still_has_no_platform_file(tmp_path: Path) -> None:
    d = with_platform(tmp_path)
    with zipfile.ZipFile(io.BytesIO(wizard.export_profile(d))) as z:
        assert "platform.toml" not in z.namelist()
