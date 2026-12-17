"""Misiunea 18 — blocanții găsiți pe pachetul pilot (în afara certificatelor: tests/test_m18_certs.py), fiecare
reprodus: comenzile din documente care nu mergeau, comanda din „Calibrare”, textul din Setări care ducea la costuri de
100 de ori mai mici, numele de familie rămas în pachetul de feedback.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
from pathlib import Path

import pytest

import i18n
import repo_layout
import sanitize
from i18n import t

ROOT = Path(__file__).resolve().parents[1]


def _code_blocks_and_inline(text: str) -> list[str]:
    return re.findall(r"`([^`\n]*analyze\.py[^`\n]*)`", text) + [
        line.strip() for line in text.splitlines()
        if line.strip().startswith((".venv\\Scripts\\python analyze.py", ".\\run_python.bat analyze.py"))]  # M40 (E6)


# --------------------------------------------------------------------------- #
# README: comenzile analyze.py
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", [name for name, _ in repo_layout.READMES])  # misiunea 23: după așezare
def test_readme_analyze_commands_parse_and_do_not_need_a_market_entry(name: str) -> None:
    """Defectul: „analyze.py SAP.DE --entry 200 …” era refuzată („Intrarea 200,00 diferă cu -3,…% de prețul
    pieței … alege modul explicit”), iar fără --fast rula „precis” (~2,3 GB, refuzat cu puțină memorie liberă)."""
    import analyze

    commands = _code_blocks_and_inline((ROOT / name).read_text(encoding="utf-8"))
    assert len(commands) >= 2, commands
    for cmd in commands:
        argv = shlex.split(cmd.replace("\\", "/"))
        argv = argv[argv.index("analyze.py") + 1:]
        args = analyze.build_parser().parse_args(argv)
        assert args.fast, cmd
        if args.entry is not None:
            assert args.entry_mode == "limit", cmd  # o intrare fixă nu depinde de prețul zilei
            assert args.target > args.entry > args.stop


# --------------------------------------------------------------------------- #
# docs/importator.md: urmat literal în pachet, profilul ajunge unde îl caută aplicația
# --------------------------------------------------------------------------- #
def test_importer_guide_literally_followed_in_the_package_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Defectul: „--out brokers\\numele_tau\\instruments.csv”, rulat din program\\, scria în program\\brokers, iar
    aplicația, profile_wizard.py și brokers.check folosesc data\\brokers → profilul rămânea fără instrumente."""
    import broker
    import datahome
    import profile_wizard
    from brokers.importers import generic_csv

    guide = (ROOT / "docs" / "importator.md").read_text(encoding="utf-8")
    cmd = next(line for line in guide.splitlines() if "brokers.importers.generic_csv" in line and "--out" in line)
    out = shlex.split(cmd.replace("\\", "/"))
    out = out[out.index("--out") + 1]
    assert out.startswith("../data/brokers/")
    pkg = tmp_path / "pachet"
    program = pkg / "program"
    shutil.copytree(ROOT / "samples" / "other_broker", program / "samples" / "other_broker")
    (pkg / "START_AICI.bat").write_text("rem\n", encoding="utf-8")
    (program / "app.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(program)
    monkeypatch.delenv(datahome.HOME_ENV, raising=False)
    monkeypatch.delenv("QUANT_RISK_BROKERS_DIR", raising=False)
    monkeypatch.setattr(datahome, "package_home", lambda code_dir=None: pkg / "data")
    assert profile_wizard.main(["--no-input", "--name", "numele_tau", "--account-currency", "EUR"]) == 0
    assert generic_csv.main(["samples/other_broker/specs.csv", "--mapping", "samples/other_broker/mapping.toml",
                             "--out", out.replace("numele_tau", "numele_tau")]) == 0
    profile = broker.load_broker("numele_tau", pkg / "data" / "brokers")
    assert len(profile.instruments) == 3 and not (program / "brokers").exists()


# --------------------------------------------------------------------------- #
# Setări: procente, nu fracții
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang, wrong, right", [("ro", "fracții", "procente (0,1 = 0,1%)"),
                                                ("en", "fractions", "percent (0.1 = 0.1%)")])
def test_settings_caption_matches_the_percent_fields(lang: str, wrong: str, right: str) -> None:
    """Defectul: „procentele sunt fracții (0.001 = 0,1%)” deasupra câmpurilor în procente: cine urma textul scria
    0.001 pentru 0,1% și obținea 0,001% — costuri de 100 de ori mai mici, cifre nete greșite."""
    with i18n.using(lang):
        caption = str(t("app.page_settings.se_salveaza_in", instrument_toml="x"))
    assert wrong not in caption and right in caption
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    block = src[src.index('t("app.page_settings.se_salveaza_in"'):src.index('t("app.page_settings.previzualizare_instrumen")')]
    assert block.count("pct_input(") >= 4  # spread, comision, finanțare, închidere forțată: câmpuri în procente


# --------------------------------------------------------------------------- #
# „Calibrare”: comanda afișată rulează, și cu spații în cale
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("key", ["app.page_calibration.python_backtest_py", "app.drift_comparison.python_backtest_py"])
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_calibration_command_works_with_spaces_and_the_package_python(key: str, lang: str) -> None:
    """Defectul: „python backtest.py … --db C:\\…\\qr m18 țară încercare\\…\\journal.sqlite --cache-dir …”: căile fără
    ghilimele se rupeau la spații (argparse: cod 2), iar „python” nu era Python-ul pachetului."""
    import backtest

    db = r"C:\Users\Ion Popescu\qr m18 țară încercare\data\journal.sqlite"
    cache = r"C:\Users\Ion Popescu\qr m18 țară încercare\data\cache"
    with i18n.using(lang):
        cmd = str(t(key, journal_db=db, cache_dir=cache))
    assert cmd.startswith(".\\run_python.bat backtest.py ")  # misiunea 40 (E6): lansatorul mediului
    argv = shlex.split(cmd, posix=False)
    argv = [a[1:-1] if len(a) > 1 and a[0] == a[-1] == '"' else a for a in argv[2:]]
    args = backtest.build_parser().parse_args(argv)
    assert args.db == db and args.cache_dir == cache


# --------------------------------------------------------------------------- #
# Pachetul de feedback: numele utilizatorului cu spațiu nu mai rămâne
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("line, leaked", [
    (r"ERROR analyze: BrokerError: C:\Users\Ion Popescu\Downloads\quant_risk_0.9.5\data\brokers\x\profile.toml: lipsă",
     ("Ion", "Popescu", "Downloads")),
    (r"folderul: C:\Users\Ion Popescu", ("Ion", "Popescu")),
    ("C:/Users/Maria Ionescu/AppData/Local/Temp/qr m18 țară încercare/quant_risk_0.9.5/data și restul",
     ("Maria", "Ionescu", "țară", "încercare")),
])
def test_feedback_sanitizer_hides_user_names_with_spaces(line: str, leaked: tuple[str, ...]) -> None:
    """Defectul: PATH_RE se oprea la primul spațiu: „<cale> Popescu\\Downloads\\…” în pachetul care promite „fără
    căi”."""
    cleaned = sanitize.clean(line)
    assert "<" in cleaned and not any(word in cleaned for word in leaked), cleaned


def test_the_rest_of_a_log_line_stays_readable() -> None:
    assert sanitize.clean(r"Eroare: C:\Users\Ion Popescu\x\profile.toml: lipsă câmpul name").endswith(
        "lipsă câmpul name")
    assert json.dumps(sanitize.PATH_RE.findall("prețul 12:30 / 13:45, nimic aici")) == "[]"


# --------------------------------------------------------------------------- #
# profile_wizard.py: ieșirea redirecționată, calea cu diacritice
# --------------------------------------------------------------------------- #
def test_profile_wizard_survives_redirected_output_with_diacritics_in_the_path(tmp_path: Path) -> None:
    """Defectul (pachetul final, folderul „verificare pilot ăîșț”): „profile_wizard.py --no-input --name numele_tau
    --account-currency EUR” cu ieșirea redirecționată scria profilul, apoi se oprea cu UnicodeEncodeError (cp1252) la
    mesajul cu calea lui. PYTHONIOENCODING=cp1252 reproduce condiția pe orice sistem."""
    import os
    import subprocess
    import sys

    brokers = tmp_path / "pachet ăîșț" / "data" / "brokers"
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    env.pop("PYTHONUTF8", None)
    r = subprocess.run([sys.executable, str(ROOT / "profile_wizard.py"), "--no-input", "--name", "numele_tau",
                        "--account-currency", "EUR", "--brokers-dir", str(brokers), "--lang", "ro"],
                       capture_output=True, env=env, timeout=180)
    out = r.stdout.decode("utf-8") + r.stderr.decode("utf-8", errors="replace")
    assert r.returncode == 0, out
    assert (brokers / "numele_tau" / "profile.toml").is_file() and "ăîșț" in out and "Traceback" not in out


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_cfd_missing_from_the_instrument_table_puts_no_local_path_in_the_prompt(
        lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul (pachetul pilot, CFD ASML.AS lipsă din tabelul unui profil): „… nu e în tabelul instrumentelor
    (C:\\Users\\<nume>\\…\\instruments.csv)” — calea absolută, cu numele utilizatorului Windows, în prompt (lipit într-un
    AI din cloud), raport și Markdown. M14 (A13-18) corectase doar cazul vecin (profilul fără tabel pentru tip)."""
    from test_m14_audit_a import run

    brokers = tmp_path_factory.mktemp(f"m18_brokers_{lang}")
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    r = run("m18_cfd_not_in_table", lang, tmp_path_factory, ["ASML.AS", "--instrument", "cfd", "--target", "+12",
                                                             "--stop", "-7", "--capital", "10000", "--broker", "example"],
            brokers=brokers)
    # avertismentul există; din misiunea 28 fără nicio cale („fișierul de specificații al brokerului din profil”)
    phrase = {"ro": "nu e în fișierul de specificații al brokerului din profil",
              "en": "is not in the broker's specification file in the profile"}[lang]
    assert phrase in r.prompt and phrase in r.text
    assert "brokers/example/instruments.csv" not in r.prompt and "brokers/example/instruments.csv" not in r.text
    for page in (r.prompt, r.text):
        assert str(brokers) not in page and str(brokers).replace("\\", "/") not in page
        assert not sanitize.PATH_RE.findall(page), sanitize.PATH_RE.findall(page)[:3]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_shares_comparison_of_a_cfd_without_stop_and_with_equal_costs(lang: str) -> None:
    """Defectul (pachetul pilot, CFD ASML.AS fără stop, profil fără costuri): „Aceeași cantitate (1,444), deci același
    risc la stop”, „Pierderea planificată la stop … CFD 0,00 EUR, acțiuni reale 0,00 EUR” (o cifră pentru un stop care
    nu există, în raport și în prompt), „La preț constant, acțiunile reale sunt mai ieftine încă de la intrare: … 0,00
    EUR … față de 0,00 EUR” și „CFD-ul are deja EV net mai mare (+0,00 EUR acțiuni − CFD)” lângă „la egalitate”."""
    from types import SimpleNamespace

    from instrument import ExecutionPlan, InstrumentConfig
    from shares_compare import SharesVariant, build_comparison, comparison_lines, free_capital_rates
    from test_market_spread import _row

    def plan(kind: str) -> ExecutionPlan:
        return ExecutionPlan(InstrumentConfig(kind), capital=10_000, units=2, spot=1_000.0, target_ratio=1.12,
                             stop_ratio=None, periods_per_year=252)

    class Rep:  # ExecutionReport minimal, ca în test_shares_compare.test_constant_price_crossing
        def __init__(self, p: ExecutionPlan) -> None:
            self.plan, self.planned_loss_at_stop, self.break_even_pct, self.break_even_by_horizon = p, None, 0.0, {}

        def median_over_models(self, h: str, attr: str) -> None:
            return None

    sim = type("S", (), {"config": type("C", (), {"periods_per_year": 252, "horizon_steps": lambda self: {"1y": 252}})(),
                         "horizon_labels": ["1y"]})()
    shares = plan("shares")
    cmp = build_comparison(Rep(plan("cfd")), Rep(shares), sim, SharesVariant(shares.instrument, "t", "t"), focus="1y")
    with i18n.using(lang):
        text = " ".join(map(str, comparison_lines(cmp)))
        no_loss = str(t("shares_compare.comparison_lines.fara_stop_break_even", break_even_shares="",
                        break_even_cfd="")).split(".")[0]
        same = str(t("shares_compare.crossing_text.la_pret_constant_egal", fixed="")).split(":")[0]
    for wrong in ("același risc la stop", "same risk at the stop", "Pierderea planificată la stop",
                  "Planned loss at the stop", "mai ieftine încă de la intrare", "cheaper from the entry"):
        assert wrong not in text, wrong
    assert no_loss in text and same in text
    report = SimpleNamespace(median_over_models=lambda h, attr: 126.0)
    assert free_capital_rates([_row("1y", 5.0, 5.0)], report, 1_500.0, 300.0, 252) == ()  # egalitate: fără „deja”


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_manual_costs_from_instrument_toml_put_no_local_path_in_the_prompt(
        lang: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Defectul (pachetul final): cu un profil de broker și costuri salvate în Setări (= ``instrument.toml``),
    bannerul „Override-uri manuale active: levier 5 (C:\\Users\\<nume>\\…\\instrument.toml)” — primul rând al
    promptului și al raportului; în aplicație proveniența „C:\\…\\instrument.toml (pagina Setări)”."""
    import services
    from instrument import InstrumentConfig
    from test_m14_audit_a import run

    folder = tmp_path_factory.mktemp(f"Ion_Popescu_{lang}")
    toml = folder / "instrument.toml"
    toml.write_text("[cfd]\nspread_pct = 0.002\nleverage = 5\n", encoding="utf-8")
    brokers = tmp_path_factory.mktemp(f"m18_toml_brokers_{lang}")
    shutil.copytree(ROOT / "brokers" / "example", brokers / "example")
    r = run("m18_toml_override", lang, tmp_path_factory, ["SAP.DE", "--instrument", "cfd", "--target", "+12", "--stop",
                                                          "-7", "--capital", "10000", "--broker", "example",
                                                          "--instrument-config", str(toml)], brokers=brokers)
    assert "instrument.toml" in r.prompt.splitlines()[0]
    for page in (r.prompt, r.text):
        assert "Ion_Popescu" not in page and not sanitize.PATH_RE.findall(page), sanitize.PATH_RE.findall(page)[:3]
    paths = services.AppPaths(data_dir=folder / "data", reports_dir=folder / "rep", instrument_toml=toml)
    _, origin = services.broker_overrides(InstrumentConfig("cfd", spread_pct=0.002), services.AnalysisParams(), paths)
    assert origin and all("Ion_Popescu" not in v and "instrument.toml" in v for v in origin.values()), origin


def test_calibration_reports_show_no_local_path(tmp_path: Path) -> None:
    """Defectul (pachetul final, comanda din „Calibrare”): raportul HTML de backtest scria „Generat … ·
    C:\\Users\\<nume>\\…\\data\\journal.sqlite” și „Jurnal: C:\\Users\\<nume>\\…” — numele utilizatorului Windows într-un
    raport de trimis; la fel raportul comparării derivelor."""
    import pandas as pd

    import drift_compare
    import journal
    from drift_compare import DriftComparison
    from test_journal import HIST, _journal_with, manager, series

    folder = tmp_path / "Ion Popescu ăîșț"
    folder.mkdir()
    db = _journal_with(folder, "flat", [HIST - 1, HIST + 4])
    rep = journal.evaluate(db, lambda interval: manager(folder, {"TEST.US": series("flat")}))
    comp = DriftComparison(str(db), 0, [], [], [], ["zero", "historical"], ["3m"], [], [], 0, 0, [],
                           {"A": (pd.Timestamp("2016-01-31"), pd.Timestamp("2017-03-31"), 0.25)})
    for page in (journal.build_evaluation_html(rep), journal.format_report(rep), drift_compare.build_drift_html(comp)):
        assert "Popescu" not in page and str(tmp_path) not in page and db.name in page
        assert not sanitize.PATH_RE.findall(page), sanitize.PATH_RE.findall(page)[:3]


@pytest.mark.slow
def test_two_items_with_the_same_symbol_keep_their_own_report_and_prompt(tmp_path: Path) -> None:
    """Defectul (pachetul pilot, două elemente SAP.DE cu alt stop, analizate în aceeași zi): ``reports/SAP.DE_<dată>``
    e „ultima rulare” pentru simbol și dată, iar aplicația îl folosea ca raportul elementului — #2 arăta (iframe) și
    descărca raportul și promptul lui #1; „Ultimul raport salvat” și „Istoric” la fel."""
    from data_manager import DataManager, DataManagerConfig
    from instrument import InstrumentConfig
    from store import Store
    from test_services import FAST, FakeProvider

    import services

    paths = services.AppPaths(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                              instrument_toml=tmp_path / "instrument.toml")
    manager = DataManager(DataManagerConfig(cache_dir=paths.cache_dir), [FakeProvider()])
    store = Store(paths.watchlist_db)
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    first = store.add_item("SAP.DE", "shares", p, p * 1.2, p * 0.9, "", "now")
    second = store.add_item("SAP.DE", "shares", p, p * 1.3, p * 0.85, "", "now")
    a1 = services.analyze_item(store, first, manager, paths, FAST, InstrumentConfig("shares"))
    a2 = services.analyze_item(store, second, manager, paths, FAST, InstrumentConfig("shares"))
    assert a1.result.html_path == a2.result.html_path  # reports/ rămâne „ultima rulare” (analyze.py, scanarea)
    assert a1.html_path != a2.html_path and a1.prompt_path != a2.prompt_path
    assert a1.prompt_path.read_text(encoding="utf-8").strip() == a1.prompt.strip() != a2.prompt.strip()
    assert a1.html_path.read_bytes() != a2.html_path.read_bytes()
    assert store.get_item(first.id).last_report_path == str(a1.html_path)
    assert store.get_item(first.id).last_prompt_path == str(a1.prompt_path)
    assert [r.report_path for r in store.list_runs(first.id)] == [str(a1.html_path)]
    for path in (a1.html_path, a1.prompt_path):
        name = services.download_name(path)
        assert "SAP.DE" in name and name not in ("report.html", "prompt.txt"), name
    assert services.download_name(a1.prompt_path).endswith("_prompt.txt")
    # revizuirea M18: copia rulării ștearsă (arhiva tăiată la limită) → „nu mai există”, nu raportul lui #2 din reports/
    shutil.rmtree(a1.result.archive.directory)
    assert not a1.html_path.exists() and a1.html_path != a1.result.html_path


def test_every_shipped_command_line_tool_sets_utf8_output() -> None:
    """Toate liniile de comandă din pachet pornesc cu ``console.ensure_utf8_stdio()`` (altfel: aceeași eroare la orice
    text cu „ă / ș / ț” când ieșirea e redirecționată). Excepții: uneltele de dezvoltare (nu pleacă) și app_port.py,
    ale cărui mesaje sunt ASCII (consola .bat)."""
    from tools import make_dist

    exempt = {"tools/app_port.py"}
    missing = []
    for path in sorted([*ROOT.glob("*.py"), *ROOT.glob("tools/*.py"), *ROOT.glob("brokers/*.py"),
                        *ROOT.glob("brokers/importers/*.py")]):
        rel = path.relative_to(ROOT).as_posix()
        src = path.read_text(encoding="utf-8")
        if rel in make_dist.DEV_ONLY or rel in exempt or rel == "app.py" or not re.search(
                r"""__name__\s*==\s*["']__main__["']""", src):
            continue
        if "ensure_utf8_stdio()" not in src:
            missing.append(rel)
    assert not missing, missing
