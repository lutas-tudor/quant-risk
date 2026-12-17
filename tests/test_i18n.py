"""Misiunea 8, etapa 1: limbile română / engleză.

Cataloagele au aceleași chei și aceiași parametri; codul nu mai conține text românesc în afara cataloagelor (excepțiile
sunt date, marcate ``# i18n: date``); constantele de text nu se importă înghețate; numerele și datele au formatul
limbii; limba se salvează în folderul de date; raportul englez nu conține cuvinte românești.
"""

from __future__ import annotations

import ast
import csv
import html
import json
import re
import tomllib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import i18n
from i18n import t

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / "locales"
DIA = re.compile(r"[ăâîșțĂÂÎȘȚşţŞŢ]")
MARK = "# i18n: date"
#: Cuvinte românești de control (fără cele care pot fi și engleză sau sufixe de simbol: de, in, pe, sub, bare ...).
RO_WORDS = frozenset("""și si în cu pentru este sunt fără fara până pana după dupa din care sau foarte preț pret prețul
pretul ținta țintă tinta stopul orizont orizontul pierdere pierderea câștig castig acțiuni actiuni avertisment
avertismentul valoarea așteptată asteptata modelul modelele simulare simularea simulării simularii traiectorii
traiectorie istoricul randament randamentul randamente costuri costurile comision comisionul finanțare finantare
închidere inchidere forțată fortata marjă marja levier levierul intrare intrarea ieșire iesire zile ani luni
calculat presupus ipoteza ipoteză nicio niciun doar deci dacă daca când cand unde aici acum vezi fiecare aceeași
aceeasi același acelasi între intre față fata către catre peste decât decat lor ale nimic gata înapoi""".split())


def catalog(lang: str) -> dict[str, str]:
    return json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))


def _dev_dirs() -> tuple[str, ...]:
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import make_dist

    return make_dist.DEV_DIRS


def product_sources() -> list[Path]:
    """Sursele programului (fără teste, mediul virtual, pachete construite, profilele locale de broker și uneltele de
    dezvoltare din afara pachetului, ``make_dist.DEV_DIRS``: validarea, cu rapoartele ei doar în română)."""
    skip = (".venv", "dist", "tests", "out", "data", ".git", "build", "feedback", "logs") + _dev_dirs()
    out = []
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if rel.parts[0] in skip or rel.parts[0].startswith(".venv") or "__pycache__" in rel.parts                 or any(rel.as_posix().startswith(d + "/") for d in skip if "/" in d):
            continue  # orice mediu virtual local (ex. `.venv_m11` dintr-un worktree), nu doar `.venv`
        if rel.parts[0] == "brokers" and len(rel.parts) > 2 and rel.parts[1] not in ("importers",):
            continue  # profilele (date), nu cod
        out.append(p)
    return out


# --------------------------------------------------------------------------- #
# Cataloagele
# --------------------------------------------------------------------------- #
def test_catalogs_have_the_same_keys_and_parameters() -> None:
    ro, en = catalog("ro"), catalog("en")
    assert set(ro) == set(en), (sorted(set(ro) - set(en))[:10], sorted(set(en) - set(ro))[:10])
    different = [k for k in ro if i18n.placeholders(ro[k]) != i18n.placeholders(en[k])]
    assert not different, different[:10]
    assert all(isinstance(v, str) and v for v in ro.values()) and all(isinstance(v, str) and v for v in en.values())


def test_every_key_written_in_the_code_exists() -> None:
    keys = set(catalog("ro"))
    pattern = re.compile(r"""\b(?:_?t|tr\(\s*[a-z_"']+\s*,|all_templates|i18n\.t|i18n\.has)\(\s*["']([a-z0-9_]+(?:\.[a-z0-9_]+)+)["']""")
    missing = []
    for path in product_sources():
        for key in pattern.findall(path.read_text(encoding="utf-8")):
            if key not in keys:
                missing.append(f"{path.name}: {key}")
    assert not missing, missing[:20]


def test_english_differs_from_romanian_where_it_should() -> None:
    """O traducere uitată (textul românesc copiat în engleză) se vede după diacritice."""
    en = catalog("en")
    # numele limbii („Română”) și valorile coloanei category din instruments.csv („acțiuni”) sunt date
    allowed = {k for k in en if k.startswith(("app.language_page.", "i18n.lang_name."))}
    allowed.add("broker.parse_profile.swap_short_never")
    with_dia = [k for k, v in en.items() if DIA.search(v) and k not in allowed]
    assert not with_dia, with_dia[:20]


# --------------------------------------------------------------------------- #
# Codul: fără text românesc în afara cataloagelor
# --------------------------------------------------------------------------- #
def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                out.add(id(body[0].value))
    return out


def _marked(lines: list[str], stmts: list[ast.stmt], node: ast.AST) -> bool:
    """Marcajul ``# i18n: date`` pe una din liniile instrucțiunii care conține textul (sau pe comentariile de
    deasupra ei); la un antet ``if`` / ``for`` / ``while``, doar antetul contează."""
    first, last = node.lineno, node.end_lineno
    for s in stmts:
        if isinstance(s, (ast.If, ast.For, ast.While, ast.With)) and s.body and \
                s.lineno <= node.lineno < s.body[0].lineno:
            first, last = s.lineno, s.body[0].lineno - 1
            break
    else:
        simple = [s for s in stmts if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.If,
                                                          ast.For, ast.While, ast.With, ast.Try))
                  and s.lineno <= node.lineno and node.end_lineno <= s.end_lineno]
        if simple:
            s = min(simple, key=lambda x: x.end_lineno - x.lineno)
            first, last = s.lineno, s.end_lineno
    if any(MARK in lines[i] for i in range(first - 1, last)):
        return True
    i = first - 2
    while i >= 0 and lines[i].strip().startswith("#"):
        if MARK in lines[i]:
            return True
        i -= 1
    return False


def test_no_romanian_text_in_python_sources_outside_the_catalogs() -> None:
    """Diacriticele românești apar doar în cataloage, documentație (docstring-uri, comentarii) și în datele marcate
    ``# i18n: date`` (expresii care citesc documentele XTB în română, valori din fișierele profilului)."""
    found = []
    for path in product_sources():
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        docs, lines = _docstrings(tree), src.splitlines()
        stmts = [n for n in ast.walk(tree) if isinstance(n, ast.stmt)]
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs \
                    and DIA.search(node.value) and not _marked(lines, stmts, node):
                found.append(f"{path.relative_to(ROOT)}:{node.lineno}: {node.value[:60]!r}")
    assert not found, found[:20]


def _lazy_names() -> dict[str, set[str]]:
    """Modul → numele servite de ``lazy_texts`` (constantele de text în limba de la fiecare citire)."""
    out: dict[str, set[str]] = {}
    for path in product_sources():
        src = path.read_text(encoding="utf-8")
        m = re.search(r"^__getattr__ = lazy_texts\(__name__, \{(.*?)\}\)$", src, re.S | re.M)
        if m:
            out[path.stem] = set(re.findall(r'"([A-Z][A-Z0-9_]*)"\s*:', m.group(1)))
    return out


def test_lazy_text_constants_are_never_imported_by_name() -> None:
    """``from modul import CONSTANTA`` la nivel de modul ar îngheța textul în limba de la import: în cod se scrie
    ``modul.CONSTANTA`` (un import în interiorul unei funcții citește textul la apel, deci în limba curentă). Testele
    rulează în română (``conftest.py``), deci acolo importul direct e permis."""
    lazy = _lazy_names()
    assert lazy.get("alerts") and lazy.get("services")
    bad = []
    for path in product_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module in lazy:
                frozen = {a.name for a in node.names} & lazy[node.module]
                if frozen:
                    bad.append(f"{path.relative_to(ROOT)}:{node.lineno}: from {node.module} import {sorted(frozen)}")
    assert not bad, bad


def test_lazy_constants_follow_the_language() -> None:
    import alerts
    import services

    with i18n.using("ro"):
        ro = (services.PRECISE_HINT, services.KIND_HINTS["cfd"], alerts.SEVERITY_TITLES)
    with i18n.using("en"):
        en = (services.PRECISE_HINT, services.KIND_HINTS["cfd"], alerts.SEVERITY_TITLES)
    assert ro[0] != en[0] and "precise" in en[0] and ro[1] != en[1] and ro[2] != en[2]


# --------------------------------------------------------------------------- #
# Formatarea numerelor și a datelor (doar afișarea; calculele nu se schimbă)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang, number, percent, day, month", [
    ("ro", "1.234,56", "12,3%", "15.10.2026", "10.2026"),
    ("en", "1,234.56", "12.3%", "2026-10-15", "2026-10"),
])
def test_numbers_and_dates_use_the_language_format(lang: str, number: str, percent: str, day: str,
                                                   month: str) -> None:
    import datetime as dt

    with i18n.using(lang):
        assert i18n.num(1234.56) == number and i18n.pct(0.123) == percent
        assert i18n.date(dt.date(2026, 10, 15)) == day
        assert i18n.format_value(dt.date(2026, 10, 15), "%Y-%m") == month
        assert i18n.format_value(-0.0004, ".1%") in ("-0,0%", "-0.0%")
        assert i18n.pct(-0.0001) == ("0,0%" if lang == "ro" else "0.0%")  # fără „-0,0%”


def test_templates_format_numbers_in_the_language_of_the_text() -> None:
    with i18n.using("ro"):
        ro = t("store.label.level", name="intrare", value=20000)
    with i18n.using("en"):
        en = t("store.label.level", name="entry", value=20000)
    assert ro == "intrare 20.000,00" and en == "entry 20,000.00"


def test_a_text_can_be_rendered_again_in_the_other_language() -> None:
    with i18n.using("ro"):
        text = i18n.concat(t("app.drift.zero"), " · ", t("app.drift.historical"))
    assert text == "zero (preț mediu constant) · istorică"
    assert i18n.relang(text, "en") == "zero (constant average price) · historical"


# --------------------------------------------------------------------------- #
# Limba aleasă: folderul de date, --lang, variabila de mediu
# --------------------------------------------------------------------------- #
def test_language_is_saved_in_the_data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    assert i18n.saved_language(tmp_path) is None
    assert i18n.resolve_language(None, tmp_path) == "ro"  # nealeasă: română
    i18n.save_language("en", tmp_path)
    assert (tmp_path / "language.txt").read_bytes().strip() == b"en"  # ASCII, citit și de START_AICI.bat
    assert i18n.saved_language(tmp_path) == "en" and i18n.resolve_language(None, tmp_path) == "en"
    assert i18n.resolve_language("ro", tmp_path) == "ro"  # --lang are prioritate
    monkeypatch.setenv(i18n.LANG_ENV, "ro")
    assert i18n.resolve_language(None, tmp_path) == "ro"
    with pytest.raises(i18n.LanguageError):
        i18n.save_language("fr", tmp_path)


def test_cli_lang_option_changes_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    import analyze

    with pytest.raises(SystemExit):
        analyze.main(["--lang", "en", "--help"])
    assert "Multi-model simulation report" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        analyze.main(["--lang", "ro", "--help"])
    assert "Raport de simulări" in capsys.readouterr().out or "simulări" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# Raportul englez: fără cuvinte românești (în afara datelor din fișierele profilului)
# --------------------------------------------------------------------------- #
def profile_strings(brokers: Path) -> list[str]:
    """Textele care vin din fișierele profilului (nume de taxe, note, descrieri): date ale brokerului, nu interfață."""
    out: set[str] = set()

    def walk(x: object) -> None:
        if isinstance(x, str):
            out.add(x)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    for prof in [*brokers.glob("*/profile.toml"), *brokers.glob("*/platform.toml")]:  # și sursele scrise de tine
        walk(tomllib.loads(prof.read_text(encoding="utf-8")))
    for table in brokers.glob("*/instruments.csv"):
        with table.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                walk(list(row.values()))
    return sorted((s for s in out if len(s) >= 3), key=len, reverse=True)


def romanian_lines(text: str, data: list[str] = ()) -> list[str]:
    if "<html" in text[:200].lower():
        text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S)
        text = re.sub(r'src="data:[^"]*"', " ", text)
        text = html.unescape(re.sub(r"<[^>]+>", "\n", text))
    for s in [*data, "START_AICI", "CITESTE_ma", "SABLON_FEEDBACK", "GHID_TESTER"]:  # nume de fișiere
        text = text.replace(s, " ")
    hits = []
    for line in text.splitlines():
        words = {w.lower() for w in re.findall(r"[A-Za-zăâîșțĂÂÎȘȚşţ]+", line)}
        if DIA.search(line) or words & RO_WORDS:
            hits.append(line.strip()[:140])
    return hits


class SyntheticProvider:
    """Prețuri sintetice cu High/Low (fără rețea), aceleași la fiecare cerere."""

    name = "synthetic"

    def fetch(self, symbol: str, interval: str, start=None, end=None) -> pd.DataFrame:  # noqa: ANN001
        rng = np.random.default_rng(sum(map(ord, symbol)))
        idx = pd.bdate_range("2017-01-02", periods=2300)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.013, len(idx))))
        high, low = close * (1 + rng.uniform(0, 0.01, len(idx))), close * (1 - rng.uniform(0, 0.01, len(idx)))
        df = pd.DataFrame({"Open": close, "High": high, "Low": low, "Close": close, "Adj Close": close,
                           "Volume": 1e6}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]


def english_runs() -> list[tuple[str, list[str]]]:
    """Șase setup-uri ca rulările de referință: CFD / acțiuni / ETF, cu și fără stop, monedă străină, ordin limită."""
    return [
        ("cfd_stop", ["SAP.DE", "--instrument", "cfd", "--target", "+20", "--stop", "-8", "--capital", "10000"]),
        ("shares_stop", ["SAP.DE", "--instrument", "shares", "--target", "+20", "--stop", "-8", "--capital", "10000"]),
        ("cfd_no_stop", ["SAP.DE", "--instrument", "cfd", "--target", "+20", "--notional", "5000",
                         "--capital", "10000"]),
        ("etf_close", ["EXSA.DE", "--instrument", "etf", "--target", "+15", "--stop", "-6", "--capital", "10000",
                       "--levels-mode", "close"]),
        ("cfd_usd", ["AAPL.US", "--instrument", "cfd", "--target", "+20", "--stop", "-8", "--capital", "10000",
                     "--fx-rate", "0.9"]),
        ("cfd_limit", ["SAP.DE", "--instrument", "cfd", "--target", "+20", "--stop", "-10", "--capital", "10000",
                       "--entry-mode", "limit", "--entry", "-3"]),
    ]


def run_english(name: str, argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                lang: str = "en") -> tuple[str, str]:
    import analyze
    from data_manager import DataManager, DataManagerConfig

    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SyntheticProvider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    last = float(manager.load(argv[0]).frame["Adj Close"].iloc[-1])
    args = [argv[0]]
    for a in argv[1:]:  # „+20” / „-8” = procente față de ultimul preț
        args.append(f"{last * (1 + float(a) / 100):.2f}" if re.fullmatch(r"[+-]\d+", a) else a)
    out = tmp_path / name
    assert analyze.main([*args, "--broker", "example", "--brokers-dir", str(ROOT / "brokers"), "--paths", "300",
                         "--horizons", "3m,1y", "--replay-step", "20", "--out-dir", str(out), "--no-clipboard",
                         "--no-journal", "--lang", lang]) == 0
    html_text = next(out.glob("*.html")).read_text(encoding="utf-8")
    prompt = next(out.glob("*_prompt.txt")).read_text(encoding="utf-8")
    return html_text, prompt


def test_english_report_has_no_romanian_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    name, argv = english_runs()[0]
    report, prompt = run_english(name, argv, tmp_path, monkeypatch)
    data = profile_strings(ROOT / "brokers")
    assert not romanian_lines(report, data), romanian_lines(report, data)[:15]
    assert not romanian_lines(prompt, data), romanian_lines(prompt, data)[:15]
    assert "not financial advice" in prompt.lower()


@pytest.mark.slow
@pytest.mark.parametrize("name, argv", english_runs()[1:])
def test_english_reports_on_six_setups_have_no_romanian_words(name: str, argv: list[str], tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    report, prompt = run_english(name, argv, tmp_path, monkeypatch)
    data = profile_strings(ROOT / "brokers")
    assert not romanian_lines(report, data), romanian_lines(report, data)[:15]
    assert not romanian_lines(prompt, data), romanian_lines(prompt, data)[:15]


def test_prompt_language_can_differ_from_the_interface(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Interfața în română, promptul în engleză (aceleași cifre: doar textul diferă)."""
    import analyze
    from data_manager import DataManager, DataManagerConfig

    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SyntheticProvider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    last = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    assert analyze.main(["SAP.DE", "--instrument", "shares", "--target", f"{last * 1.2:.2f}", "--stop",
                         f"{last * 0.92:.2f}", "--capital", "10000", "--paths", "300", "--horizons", "1y",
                         "--no-replay", "--no-sensitivity", "--out-dir", str(tmp_path / "o"), "--no-clipboard",
                         "--no-journal", "--lang", "ro", "--prompt-lang", "en"]) == 0
    report = next((tmp_path / "o").glob("*.html")).read_text(encoding="utf-8")
    prompt = next((tmp_path / "o").glob("*_prompt.txt")).read_text(encoding="utf-8")
    assert 'lang="ro"' in report or "Ce trebuie să fie adevărat" in report
    assert not romanian_lines(prompt), romanian_lines(prompt)[:10]


# --------------------------------------------------------------------------- #
# Calculele nu depind de limbă (regresie: un format „al limbii” folosit într-un calcul intern)
# --------------------------------------------------------------------------- #
def numeric_leaves(obj: object, prefix: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(numeric_leaves(v, f"{prefix}/{k}"))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(numeric_leaves(v, f"{prefix}[{i}]"))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out[prefix] = obj
    return out


def test_every_figure_is_the_same_in_both_languages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Aceeași analiză CFD (lot fracționar, profil de broker, comparația cu acțiunile, rejucare) în română și în
    engleză: fiecare valoare numerică a rezultatului e identică bit cu bit."""
    import sys

    import analyze
    from data_manager import DataManager, DataManagerConfig

    sys.path.insert(0, str(ROOT / "tools"))
    from snapshot_run import to_jsonable

    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SyntheticProvider()])
    monkeypatch.setattr(analyze, "build_data_manager", lambda *a, **k: manager)
    captured: dict[str, object] = {}
    original = analyze.run

    def keep(args: object, out: object = print) -> object:
        captured["result"] = original(args, out)
        return captured["result"]

    monkeypatch.setattr(analyze, "run", keep)
    last = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    figures = {}
    for lang in ("ro", "en"):
        assert analyze.main(["SAP.DE", "--instrument", "cfd", "--target", f"{last * 1.2:.2f}", "--stop",
                             f"{last * 0.92:.2f}", "--capital", "10000", "--broker", "example", "--brokers-dir",
                             str(ROOT / "brokers"), "--compare-shares", "--paths", "300", "--horizons", "3m,1y",
                             "--replay-step", "20", "--out-dir", str(tmp_path / lang), "--no-clipboard",
                             "--no-journal", "--lang", lang]) == 0
        figures[lang] = numeric_leaves(to_jsonable(captured["result"]))
    ro, en = figures["ro"], figures["en"]
    assert set(ro) == set(en)
    different = [k for k in ro if ro[k] != en[k] and not (ro[k] != ro[k] and en[k] != en[k])]  # NaN = NaN
    assert not different, [(k, ro[k], en[k]) for k in different[:10]]
    assert any(k.endswith("/units") and ro[k] % 1 for k in ro), "lotul fracționar al CFD-ului s-a pierdut"


# --------------------------------------------------------------------------- #
# Etapa 3: documentele în ambele limbi
# --------------------------------------------------------------------------- #
def test_documents_exist_in_both_languages_and_say_which_windows() -> None:
    import about
    import repo_layout

    # misiunea 23: în exportul public README.md e în engleză și README.ro.md în română (ghidul pilotului lipsește)
    public = repo_layout.PUBLIC_LAYOUT
    ro_name, en_name = ("README.ro.md", "README.md") if public else ("README.md", "README.en.md")
    for name in (ro_name, en_name, "GHID_TESTER.md", "GHID_TESTER.en.md", "locales/glosar.md",
                 "docs/de_verificat_en.md"):
        assert (ROOT / name).is_file(), name
    readme_en = (ROOT / en_name).read_text(encoding="utf-8")
    sablon = (ROOT / "SABLON_FEEDBACK.md").read_text(encoding="utf-8")
    with i18n.using("en"):  # șablonul A–H englez = cel din aplicație
        for k, text in about.feedback_template():
            assert f"- {k}. {text}:" in sablon and (public or f"- {k}. {text}:" in readme_en)
    readme_ro = (ROOT / ro_name).read_text(encoding="utf-8")
    assert "Windows 10 și 11" in readme_ro and "Windows 10 and 11" in readme_en
    if not public:  # README-ul englez al pilotului conține licența; cel public trimite la LICENSE
        assert about.LICENSE_TEXT.strip() in readme_en
    readme_lines = (ROOT / "CITESTE_ma.txt").read_text(encoding="utf-8-sig").splitlines()
    assert any(x.startswith("PORNIRE:") for x in readme_lines) and any(x.startswith("START:") for x in readme_lines)
    assert all(not DIA.search(x) for x in readme_lines[readme_lines.index(""):])  # partea engleză, după rândul gol
    for guide in ("GHID_TESTER.md", "GHID_TESTER.en.md"):
        text = (ROOT / guide).read_text(encoding="utf-8")
        assert "Windows 10" in text and "11" in text and text.count("\n") < 80, guide


def test_every_tool_script_imports_when_started_from_another_folder(tmp_path: Path) -> None:
    """Ca `START_AICI.bat` (`python program/tools/installer.py`): folderul programului NU e în `sys.path`, doar folderul
    scriptului. Regresie (misiunea 8, instalarea curată): `import i18n` înaintea adăugării căii spre program."""
    import subprocess
    import sys

    for script in sorted((ROOT / "tools").glob("*.py")):
        code = ("import runpy, sys; sys.path[:] = [p for p in sys.path if p not in ('', {root!r})]; "
                "sys.path.insert(0, {tools!r}); runpy.run_path({script!r}, run_name='import_check')").format(
                    root=str(ROOT), tools=str(script.parent), script=str(script))
        r = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, (script.name, r.stderr[-600:])
