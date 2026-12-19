"""Misiunea 7.1: pachetul beta final — licența MIT, canalul de feedback, „rapid” la prima analiză, niciun TODO vizibil.

Testul general (:func:`test_no_unfinished_text_visible_to_the_user`) citește tot ce vede utilizatorul: documentele din
pachet, textele aplicației (toate paginile, prima pornire, demo-ul, o analiză) și raportul / promptul / Markdown-ul
demo-ului. Eșuează la „TODO”, „DE COMPLETAT” (permis doar în ``brokers/_template``, unde e intenționat), „None”
afișat ca valoare sau un placeholder necompletat.
"""

from __future__ import annotations

import re
from html import unescape
from pathlib import Path

import pytest

import about
import repo_layout
import services
from version import BETA_LABEL, VERSION_TEXT, __version__

ROOT = Path(__file__).resolve().parents[1]

#: Documentele din pachet pe care le citește utilizatorul (testerul). Misiunea 23: în exportul public și README.ro.md,
#: CONTRIBUTING.md, SECURITY.md, CODE_OF_CONDUCT.md (lipsesc → sărite).
VISIBLE_FILES = ("README.md", "GHID_TESTER.md", "SABLON_FEEDBACK.md", "CHANGELOG.md", "CHANGELOG.en.md", "LICENSE",
                 "install.bat", "run_app.bat", "instrument.example.toml", "START_AICI.bat", "CITESTE_ma.txt",
                 "README.ro.md", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md")
#: Titularul licenței (misiunea 23): numele autorului în repo-ul privat, placeholderul în exportul public. Testele nu
#: conțin numele: îl citesc din LICENSE.
COPYRIGHT_RE = re.compile(r"^Copyright \(c\) 2026 (\S.*)$", re.M)
VISIBLE_GLOBS = ("docs/*.md", "brokers/example/*", "brokers/_template/*")
TEMPLATE_DIR = "brokers/_template/"

UNFINISHED = (
    (re.compile(r"\bTODO\b|\bTBD\b|\bFIXME\b|\bXXX\b|lorem ipsum", re.I), "TODO / TBD / FIXME"),
    (re.compile(r"DE COMPLETAT", re.I), "DE COMPLETAT"),
    (re.compile(r"(?<![\w.])None(?![\w(])"), "„None” afișat ca valoare"),
    (re.compile(r"\[(?:Numele|Nume|Your|Name|Pseudonim|Autor|Author|Insert|Introdu)[^\]]*\]", re.I),
     "placeholder între paranteze"),
    # „%{http_code}” = formatul curl din START_AICI.bat (--doctor fără Python), nu un câmp necompletat
    (re.compile(r"(?<![{$\\%])\{[A-Za-z_][A-Za-z0-9_.]*(?:![rsa])?(?::[^{}\n]*)?\}(?!\})"),
     "câmp de format necompletat ({nume})"),
)


def unfinished(text: str, where: str, allow_template: bool = False) -> list[str]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for pattern, what in UNFINISHED:
            if allow_template and what == "DE COMPLETAT":
                continue
            m = pattern.search(line)
            if m:
                out.append(f"{where}:{n}: {what}: {line.strip()[:120]}")
    return out


def _visible_files() -> list[Path]:
    files = [ROOT / f for f in VISIBLE_FILES]
    for g in VISIBLE_GLOBS:
        files += sorted(ROOT.glob(g))
    return [f for f in files if f.is_file()]


def _strip_code(html: str) -> str:
    """Textul afișat al raportului HTML: fără CSS / JS, etichete și imagini base64 (acolo nu e text pentru cititor)."""
    text = re.sub(r"<(style|script)\b.*?</\1>", "", html, flags=re.S | re.I)
    return unescape(re.sub(r"<[^>]+>", " ", text))


def _strip_markdown_code(text: str) -> str:
    """Un document Markdown fără blocurile și fragmentele de cod (`fx = None` e cod, nu o valoare afișată)."""
    text = re.sub(r"^```.*?^```", "", text, flags=re.S | re.M)
    return re.sub(r"`[^`\n]+`", "`cod`", text)


# --------------------------------------------------------------------------- #
# 1 — licența și canalul de feedback
# --------------------------------------------------------------------------- #
def test_license_is_mit_with_the_author_and_identical_everywhere() -> None:
    assert not hasattr(about, "LICENSE_TODO")
    text = about.LICENSE_TEXT
    holder = COPYRIGHT_RE.search(text)
    assert text.startswith("MIT License") and holder and holder.group(1).strip()  # un titular (numele sau placeholderul)
    assert 'THE SOFTWARE IS PROVIDED "AS IS"' in text and "[" not in text
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").strip() == text.strip()
    if not repo_layout.PUBLIC_LAYOUT:  # README-ul pilotului conține licența; cel public trimite la LICENSE
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        assert text.strip() in readme  # README = același text, cuvânt cu cuvânt


def test_feedback_channel_is_set_and_shown_in_the_tester_documents() -> None:
    # misiunea 23: adresa nu e scrisă în test (exportul public are placeholderul); aceeași valoare peste tot
    assert about.FEEDBACK_CHANNEL.strip() and about.FEEDBACK_CHANNEL == about.FEEDBACK_CHANNEL.strip()
    assert not hasattr(about, "FEEDBACK_CHANNEL_TODO")
    names = ["GHID_TESTER.md", "SABLON_FEEDBACK.md"] + ([] if repo_layout.PUBLIC_LAYOUT else ["README.md"])
    for name in names:
        assert about.FEEDBACK_CHANNEL in (ROOT / name).read_text(encoding="utf-8"), name


def test_dist_barrier_allows_only_the_published_license_line_and_channel() -> None:
    from tools import make_dist

    # numele și adresele sunt construite din bucăți: sursa acestui test pleacă și ea în pachet, prin aceeași barieră
    copyright_line = next(line for line in about.LICENSE_TEXT.splitlines() if line.startswith("Copyright"))
    holder = copyright_line.rsplit(" ", 1)[-1]
    terms = [holder, about.FEEDBACK_CHANNEL]
    public = make_dist.public_strings()
    assert copyright_line in public and about.FEEDBACK_CHANNEL in public
    assert not make_dist.scan_text("LICENSE", copyright_line, terms, public)
    assert not make_dist.scan_text("about.py", f'FEEDBACK_CHANNEL = "{about.FEEDBACK_CHANNEL}"', terms, public)
    # oriunde altundeva, numele, alte adrese și căile personale rămân refuzate
    assert make_dist.scan_text("x.md", "Scris de " + holder, terms, public)
    assert make_dist.scan_text("x.md", copyright_line + ", alt.nume" + "@" + "gmail.com", terms, public)
    assert make_dist.scan_text("x.md", "C:" + "\\Users\\" + holder + "\\Documents", terms, public)


# --------------------------------------------------------------------------- #
# 2 — prima analiză pe „rapid”, mesajul de așteptare
# --------------------------------------------------------------------------- #
def test_speed_texts_promise_measured_times_and_a_responsive_window() -> None:
    assert services.DEFAULT_SPEED == "rapid"
    assert "pentru decizii, rulează „precis” (2–3 minute)" in services.PRECISE_HINT  # ghilimele românești (M17)
    rapid = services.wait_message(services.SPEED_PATHS["rapid"])
    precise = services.wait_message(services.SPEED_PATHS["precis"])
    assert "40 de secunde" in rapid and "2–3 minute" in precise
    # misiunea 15 (A13-07): analiza rulează în fundal — mesajul nu mai promite „nu se blochează … un clic o oprește”,
    # ci spune că restul paginii se poate folosi și că „Anulează” o oprește; în firul scriptului (asistentul) spune că
    # un clic o oprește
    for msg in (rapid, precise, services.wait_message(12_345)):
        assert "nu se blochează" not in msg and "în fundal" in msg and "„Anulează” o oprește" in msg
    assert "un clic pe alt buton sau câmp o oprește" in services.wait_message(5_000, background=False)
    guide = (ROOT / "GHID_TESTER.md").read_text(encoding="utf-8")
    assert "Ctrl+C" in guide and "fereastra de comandă" in guide and "2–3 minute" in guide and "40 de secunde" in guide


# --------------------------------------------------------------------------- #
# 4 — versiunea (0.9.1 în misiunea 7.1; 0.9.2 în 7.4; 0.9.3 în 8; 0.9.4 în 8.1; 0.9.5 din misiunea 12)
# --------------------------------------------------------------------------- #
def test_version_is_0_9_5_everywhere() -> None:
    from tools import make_dist

    assert __version__ == "0.9.5" and BETA_LABEL == "Beta 0.9.5"
    assert make_dist.dist_name() == "quant_risk_beta_0.9.5"
    assert (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split("\n## ")[1].startswith("0.9.5")
    readmes = ("README.md", "README.ro.md") if repo_layout.PUBLIC_LAYOUT else ("README.md", "README.en.md")
    for name in (*readmes, "GHID_TESTER.md", "GHID_TESTER.en.md", "SABLON_FEEDBACK.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert BETA_LABEL in text.splitlines()[0], name
        assert not re.search(r"Beta 0\.9(?!\.5)|0\.9\.[01234]\b|beta_0\.9(?!\.5)", text), name


# --------------------------------------------------------------------------- #
# 3 — niciun text neterminat vizibil utilizatorului
# --------------------------------------------------------------------------- #
def test_the_unfinished_text_detector_catches_each_kind() -> None:
    assert unfinished("TODO (autor): licența", "x")
    assert unfinished("name = \"DE COMPLETAT\"", "x")
    assert not unfinished("name = \"DE COMPLETAT\"", "x", allow_template=True)
    assert unfinished("Broker: None", "x") and not unfinished("Nonexistent, NoneType()", "x")
    assert unfinished("Copyright (c) 2026 [Numele Tău sau Pseudonimul]", "x")
    assert unfinished("P(țintă) {prob:.1%}", "x") and not unfinished("{{escaped}} ${HOME}", "x")


def test_no_unfinished_text_in_the_package_documents() -> None:
    problems = []
    for f in _visible_files():
        rel = f.relative_to(ROOT).as_posix()
        text = f.read_text(encoding="utf-8")
        if f.suffix == ".md":
            text = _strip_markdown_code(text)
        problems += unfinished(text, rel, allow_template=rel.startswith(TEMPLATE_DIR))
    assert not problems, "\n".join(problems)


def test_no_unfinished_text_in_the_demo_report_prompt_and_markdown(tmp_path: Path) -> None:
    import demo
    from report_markdown import report_markdown

    res = demo.run_demo(tmp_path)
    problems = unfinished(_strip_code(res.html_path.read_text(encoding="utf-8")), "raport demo")
    problems += unfinished(res.prompt, "prompt demo")
    problems += unfinished(report_markdown(res.prompt, demo.DEMO_SYMBOL, [], "azi"), "markdown demo")
    assert not problems, "\n".join(problems)
    assert VERSION_TEXT in res.prompt


def _app_texts(at) -> list[str]:  # type: ignore[no-untyped-def]
    """Tot textul afișat de pagină (și etichetele, opțiunile, explicațiile din „?”)."""
    out: list[str] = []
    for kind in ("markdown", "caption", "info", "warning", "error", "success", "title", "header", "subheader", "text",
                 "code", "latex"):
        out += [str(e.value) for e in getattr(at, kind)]
    for kind in ("button", "checkbox", "toggle", "radio", "selectbox", "multiselect", "text_input", "number_input",
                 "text_area", "date_input", "expander", "tabs", "metric", "download_button", "slider",
                 "select_slider"):
        try:
            elements = at.get(kind)
        except Exception:  # noqa: BLE001 - tip de element absent din versiunea curentă
            continue
        for e in elements:
            for attr in ("label", "help", "placeholder"):
                value = getattr(e, attr, None)
                if isinstance(value, str):
                    out.append(value)
            for opt in getattr(e, "options", None) or []:
                out.append(str(opt))
            if kind == "metric":
                out.append(str(e.value))
    for frame in at.dataframe:
        df = frame.value
        out += [str(c) for c in df.columns]
        out += [str(v) for v in df.astype(object).to_numpy().ravel() if isinstance(v, str)]
    return out


@pytest.mark.slow
def test_no_unfinished_text_in_any_app_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from services import AnalysisParams
    from store import Store

    import demo

    for key, sub in (("DATA_DIR", "data"), ("REPORTS_DIR", "reports"), ("BROKERS_DIR", "brokers")):
        monkeypatch.setenv(f"QUANT_RISK_{key}", str(tmp_path / sub))
    monkeypatch.setenv("QUANT_RISK_INSTRUMENT_TOML", str(tmp_path / "instrument.toml"))
    monkeypatch.setenv("QUANT_RISK_CSV_DIR", str(demo.SAMPLES_DIR))
    store = Store(tmp_path / "data" / "watchlist.sqlite")
    services.save_params(store, AnalysisParams(horizons="3m,1y", focus="1y", n_paths=300, replay_step=10,
                                              view="detailed"))

    def run(at: AppTest) -> AppTest:
        at.run()
        assert not at.exception, [e.value for e in at.exception]
        return at

    def click(at: AppTest, label: str) -> AppTest:
        from test_streamlit_app import settle  # analiza și demo-ul rulează în fundal (misiunea 15, A13-07)

        next(b for b in at.button if b.label == label).click()
        return settle(run(at))

    problems: list[str] = []
    at = run(AppTest.from_file(str(ROOT / "app.py"), default_timeout=240))  # prima pornire: asistentul de broker
    seen = _app_texts(at)
    # primul ecran e „Început rapid”: cu presetul XTB din misiunea 29, iar din misiunea 32 și fără el (exportul public)
    assert "Început rapid → prima analiză" in seen  # și etichetele butoanelor
    problems += [p for t in seen for p in unfinished(t, "asistent: început rapid")]
    click(at, "Configurare completă (PDF-urile tale, valorile din cont, alt broker sau doar demo)")
    seen = _app_texts(at)
    assert "Aleg: XTB" in seen  # și etichetele butoanelor
    problems += [p for t in seen for p in unfinished(t, "asistent: broker")]
    click(at, "Aleg: XTB")
    problems += [p for t in _app_texts(at) for p in unfinished(t, "asistent: moneda")]
    click(at, "Continuă")
    if repo_layout.has_preset():  # misiunea 20: pasul „Datele XTB” există doar cu presetul (lipsește în export)
        problems += [p for t in _app_texts(at) for p in unfinished(t, "asistent: datele XTB")]
        at.radio(key="wz_source_ro").set_value("import")
        click(at, "Continuă")
    seen = _app_texts(at)
    assert any("Tabelul de comisioane și taxe" in s for s in seen)  # pasul „Documente”, cu ce lipsește
    problems += [p for t in seen for p in unfinished(t, "asistent: documente")]
    click(at, "Închide asistentul (îl redeschizi din Setări → Broker)")
    seen = _app_texts(at)
    assert any(about.NO_TELEMETRY in s for s in seen) and about.LICENSE_TEXT.strip() in [s.strip() for s in seen]  # colectarea merge
    problems += [p for t in seen for p in unfinished(t, "pagini")]
    click(at, "Deschide asistentul de broker")
    click(at, "Aleg: Doar demo")  # pasul „Gata”: demo-ul rulează
    problems += [p for t in _app_texts(at) for p in unfinished(t, "asistent: gata")]
    click(at, "Închide asistentul și deschide aplicația")
    click(at, "Rulează demo-ul")
    problems += [p for t in _app_texts(at) for p in unfinished(t, "demo")]
    services.add_item(store, demo.DEMO_SYMBOL, "cfd", None, 95.0, 80.0, "", "watch")
    at = run(AppTest.from_file(str(ROOT / "app.py"), default_timeout=240))
    radio = next(r for r in at.radio if r.label == "Precizie")
    assert radio.value == services.DEFAULT_SPEED  # prima analiză pornește pe „rapid”
    radio.set_value(None)  # „din Setări” (300 de traiectorii: testul rămâne rapid)
    click(at, "Analizează elementul ales")
    seen = _app_texts(at)
    assert "Precizie" in seen and any("rapid —" in s for s in seen)  # etichetele și opțiunile intră și ele
    assert services.PRECISE_HINT in seen and any("Ce trebuie să fie adevărat" in s for s in seen)
    problems += [p for t in seen for p in unfinished(t, "analiză")]
    assert not problems, "\n".join(sorted(set(problems)))


def test_every_tool_that_prints_survives_redirected_output() -> None:
    """Ieșirea redirecționată (``> fișier``, pipe) folosește cp1252 pe Windows: fără ``ensure_utf8_stdio`` o unealtă
    care scrie diacritice sau săgeți cade cu UnicodeEncodeError (găsit la ``smoke_streamlit.py``)."""
    missing = []
    for path in sorted((ROOT / "tools").glob("*.py")):
        source = path.read_text(encoding="utf-8")
        prints_text = any("print(" in line and not line.isascii() for line in source.splitlines())
        if prints_text and "ensure_utf8_stdio" not in source:  # app_port.py scrie intenționat doar ASCII
            missing.append(path.name)
    assert not missing, missing


def test_no_unfinished_text_in_the_installer_and_wizard_messages() -> None:
    """Misiunea 7.4, 3.9: mesajele instalatorului și ale asistentului de broker (constantele afișate)."""
    import sys

    import wizard

    sys.path.insert(0, str(ROOT / "tools"))
    import installer

    texts = [installer.FIRST_RUN_TEXT, installer.network_hint({"HTTPS_PROXY": "x"}), wizard.NON_EUR_MESSAGE.format(
        cur="RON"), wizard.WHERE_TO_FIND, wizard.CONFIRM_SOURCE, *wizard.STEP_LABELS.values(),
        *wizard.CHOICE_LABELS.values()]
    for d in wizard.XTB_DOCS:
        texts += [d.title, d.gives, d.if_missing]
    problems = [p for i, t in enumerate(texts) for p in unfinished(t, f"mesaj {i}")]
    assert not problems, problems


def test_no_line_is_repeated_in_the_tester_documents() -> None:
    """Regresie (misiunea 7.4, bariera pe pachetul final): „Trimite-le la …” apărea de două ori în SABLON_FEEDBACK.md."""
    for f in _visible_files():
        lines = [x.strip() for x in f.read_text(encoding="utf-8", errors="replace").splitlines()]
        repeated = [a for a, b in zip(lines, lines[1:]) if a and a == b and not set(a) <= set("-=`|# ")]
        assert not repeated, (f.name, repeated)
