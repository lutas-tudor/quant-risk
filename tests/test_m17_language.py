"""Misiunea 17 (lotul C din auditul M13, `out/audit_m13/REGISTRU.md`): textele, limba și mesajele din linia de comandă.

Fiecare test reproduce constatarea din registru (numele testului începe cu ea), în română și în engleză unde e text:
retușurile cerute (0a–c), „de” după numere (A13-30), textele englezești ale Streamlit (A13-41), greșelile de limbă
(A13-42), etichetele brokerului (A13-43), profilul exemplu (A13-44), formatele (A13-45), erorile din linia de comandă
(A13-47).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

import broker
import i18n
import repo_layout
from i18n import t

ROOT = Path(__file__).resolve().parents[1]


def catalog(lang: str) -> dict[str, str]:
    return json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# 0 — retușurile de text cerute
# --------------------------------------------------------------------------- #
def test_0a_small_chances_outside_the_test_say_calibration_is_unknown() -> None:
    """Înainte: „…; acestea pot fi în realitate mai mari.” Acum textul cerut: nu știm cât de bine sunt calibrate."""
    with i18n.using("ro"):
        text = t("tail_note.plain_named", example="stopul în primele 10 zile (4 din 100)")
    assert text == ("Testul istoric nu acoperă unele șanse mici afișate, ca stopul în primele 10 zile (4 din 100); nu "
                    "știm cât de bine sunt calibrate (la orizonturi lungi, cele mici au ieșit prea mici).")
    with i18n.using("en"):
        text = t("tail_note.plain_named", example="the stop within the first 10 days (4 in 100)")
    assert "how well they are calibrated is unknown" in text and "may in reality be higher" not in text


@pytest.mark.parametrize("lang, geometry, test_said", [
    ("ro", "în test toate setup-urile aveau aceeași geometrie (stop 1,5 ATR, țintă 3 ATR), deci cifra a variat puțin; "
           "testul nu spune nimic despre setup-uri cu geometrii diferite", "n-a găsit că separă"),
    ("en", "in the test every setup had the same geometry (stop 1.5 ATR, target 3 ATR), so the figure varied little; "
           "the test says nothing about setups with different geometries", "did not find that it separates"),
])
def test_0b_target_first_test_names_its_single_geometry(lang: str, geometry: str, test_said: str) -> None:
    """Faptele promptului și „Despre și limite” spun că testul M9 a avut o singură geometrie (1,5 / 3 ATR)."""
    import target_first_note as tfn

    with i18n.using(lang):
        facts = tfn.facts_line()
        about = tfn.about_lines()[1]
    assert geometry in facts and facts.index(test_said) < facts.index(geometry)
    assert geometry[1:] in about  # în „Despre” începe propoziția (majusculă)


@pytest.mark.parametrize("key", ["breakeven_drift.breakeven_lines.cagr_ul_pretului",
                                 "history_replay.compare_with.selection_note", "backtest_universe.selection_notes.0"])
def test_0c_selection_bias_is_explained(key: str) -> None:
    assert "bias de selecție" in catalog("ro")[key] and "alegi simbolurile care au crescut deja" in catalog("ro")[key]
    assert "you pick the symbols that have already risen" in catalog("en")[key]


#: README-urile după așezare (misiunea 23): în exportul public README.md e englez și README.ro.md român.
README_RO, README_EN = repo_layout.README_RO, repo_layout.README_EN


@pytest.mark.parametrize("name, needles", [
    ("GHID_TESTER.md", ("aceeași geometrie (stop 1,5 ATR, țintă 3 ATR)", "(F5)", "raportul se scrie pe disc")),
    ("GHID_TESTER.en.md", ("the same geometry (stop 1.5 ATR, target 3 ATR)", "(F5)", "the report is saved to disk")),
    (README_RO, ("aceeași geometrie (stop 1,5 ATR, țintă 3 ATR)",)),
    (README_EN, ("the same geometry (stop 1.5 ATR, target 3 ATR)",)),
])
def test_0_guides_repeat_the_new_sentences(name: str, needles: tuple[str, ...]) -> None:
    text = re.sub(r"\s+", " ", (ROOT / name).read_text(encoding="utf-8"))
    for needle in needles:
        assert needle in text, needle


# --------------------------------------------------------------------------- #
# A13-30 — „de” după numere ≥ 20 în română, cu un singur ajutor
# --------------------------------------------------------------------------- #
#: Substantivele numărabile verificate în catalog (aceeași listă ca scriptul care a corectat cele 156 de chei).
COUNT_NOUNS = (
    "bare traiectorii ani simboluri intrări analize instrumente acțiuni randamente elemente evaluări orizonturi luni "
    "caractere diferențe puncte rânduri fișiere probleme avertismente observații predicții cfd-uri pachete unități "
    "ieșiri săptămâni trepte linii prețuri celule erori note setup-uri evenimente tranzacții scenarii poziții minute "
    "secunde ore pagini reguli documente chei teste procese rulări modele valori cazuri zile specificații swap-uri fire "
    "blocuri ferestre praguri intervale simulări cuantile perechi categorii etape etf-uri indici țări sufixe coloane "
    "cifre propoziții cuvinte octeți versiuni module șanse").split()
_NOUN = "|".join(sorted(map(re.escape, COUNT_NOUNS), key=len, reverse=True))


@pytest.mark.parametrize("value, expected", [
    (1, "1"), (19, "19"), (20, "20 de"), (21, "21 de"), (100, "100 de"), (101, "101"), (119, "119"), (120, "120 de"),
    (1000, "1.000 de"), (20_000, "20.000 de"), (2.5, "2,5"), (25.0, "25,0"), ("1.260", "1.260 de"), ("2,5", "2,5"),
])
def test_a13_30_de_rule_in_the_formatter(value: object, expected: str) -> None:
    with i18n.using("ro"):
        spec = ",d|de" if isinstance(value, int) else "|de"
        assert i18n.format_value(value, spec) == expected
    with i18n.using("en"):  # engleza nu folosește sufixul, dar nici nu strică un număr
        assert " de" not in i18n.format_value(20, ",d|de") or i18n.format_value(20, ",d|de") == "20 de"


def test_a13_30_decimals_shown_never_take_de() -> None:
    with i18n.using("ro"):
        assert i18n.format_value(25.0, ".1f|de") == "25,0"
        assert i18n.format_value(40.0, ".0f|de") == "40 de"


def test_a13_30_no_romanian_count_without_the_de_rule() -> None:
    """Înainte: „20.000 traiectorii/model”, „252 bare”, „{n} de zile” (greșit sub 20). Acum fiecare parametru urmat de un
    substantiv numărabil trece prin ``|de``, iar numerele scrise în text respectă regula."""
    bad = []
    for key, text in catalog("ro").items():
        for m in re.finditer(r"\{(\w+)(?::([^{}]*))?\}\s+(de\s+)?(" + _NOUN + r")(?![\wăâîșț-])", text, re.I):
            if m.group(1) == "cur":  # misiunea 27: codul monedei de afișare („EUR acțiuni − CFD”), nu un număr
                continue
            if not (m.group(2) or "").endswith("|de") or m.group(3):
                bad.append((key, m.group(0)))
        for m in re.finditer(r"(?<![\w.,{}])(\d{1,3}(?:\.\d{3})*)\s+(de\s+)?(" + _NOUN + r")(?![\wăâîșț-])", text, re.I):
            if i18n.needs_de(int(m.group(1).replace(".", ""))) != bool(m.group(2)):
                bad.append((key, m.group(0)))
    assert not bad, bad[:10]
    assert not [k for k, v in catalog("en").items() if "|de}" in v]


@pytest.mark.parametrize("key, params, expected", [
    ("services.speed.precis", {"n": 20_000}, "precis — 20.000 de traiectorii/model"),
    ("services.speed.rapid", {"n": 5_000}, "rapid — 5.000 de traiectorii/model"),
    ("plain.horizon.d_many", {"n": 120}, "120 de zile"),
    ("plain.horizon.d_many", {"n": 101}, "101 zile"),
    ("fx.label_with_date.de_zile_mai", {"age_days": 6}, "6 zile mai vechi"),
    ("report_builder.cards.randamente", {"int": 1260}, "1260 de randamente"),
])
def test_a13_30_examples_from_the_register(key: str, params: dict, expected: str) -> None:
    with i18n.using("ro"):
        assert expected in t(key, **params)


def test_a13_30_one_helper_for_horizons_too() -> None:
    """Regula din M12.4 (doar orizonturi, chei ``_de`` separate) e acum aceeași funcție."""
    assert not [k for k in catalog("ro") if k.startswith("plain.horizon.") and k.endswith("_de")]
    with i18n.using("ro"):
        assert i18n.horizon_words("120d") == "120 de zile" and i18n.horizon_words("119d") == "119 zile"
        assert i18n.horizon_words("0.25y") == "cam 3 luni"


# --------------------------------------------------------------------------- #
# A13-41 — textele englezești ale Streamlit
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang, drop, browse", [("ro", "Trage fișierele aici (cel mult 200 MB pe fișier)", "Încarcă"),
                                                ("en", "Drag and drop files here (limit 200 MB per file)", "Upload")])
def test_a13_41_streamlit_fixed_texts_are_replaced(lang: str, drop: str, browse: str) -> None:
    pytest.importorskip("streamlit")
    sys.path.insert(0, str(ROOT))
    import app

    with i18n.using(lang):
        css = app.streamlit_texts_css()
    assert css.startswith("<style>") and f'content:"{drop}"' in css and f'content:"{browse}"' in css
    assert '[data-testid="InputInstructions"]{display:none}' in css  # „Press Enter to submit form”
    # Streamlit 1.66 (verificat în Edge): butonul „Upload” (un <p> în buton) și „200MB per file • PDF” (un <span>)
    assert 'button [data-testid="stMarkdownContainer"] p{font-size:0}' in css
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert src.count("multiselect(") == src.count('placeholder=t("app.common.choose_options")') == 3  # „Choose options”


# --------------------------------------------------------------------------- #
# A13-42 — greșelile de limbă din registru
# --------------------------------------------------------------------------- #
def test_a13_42_register_items_are_fixed() -> None:
    ro, en = catalog("ro"), catalog("en")
    assert ro["report_builder.breakeven.h2_ce_crestere"].startswith("<h2>De ce creștere ai nevoie")
    assert ro["history_replay.replay_tables.net_median"] == "Mediana netă"
    assert not [k for k, v in {**ro, **en}.items() if "«" in v or "»" in v]
    assert not [k for k, v in ro.items() if re.search(r"\bmisiunea \d", v)]
    assert not [k for k, v in en.items() if re.search(r"\bmission \d", v)]
    assert "scan.py" not in ro["app.page_compare.aceeasi_logica_ca"] + en["app.page_compare.aceeasi_logica_ca"]
    polite = re.compile(r"\b(setați|măriți|apropiați|rulați|luați|introduceți|verificați|alegeți|folosiți)\b", re.I)
    assert not [k for k, v in ro.items() if polite.search(v)]
    assert not [k for k, v in en.items() if re.search(r"\b[Gg]ive\b", v)]
    assert not [k for k, v in en.items() if "close-only" in v.lower()]
    assert not [k for k, v in en.items() if "median of the models" in v]


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_a13_42_bariere_source_is_not_a_missing_file(lang: str) -> None:
    import tail_note

    with i18n.using(lang):
        assert tail_note.SOURCE not in tail_note.source_text() and "31" in tail_note.source_text()


@pytest.mark.parametrize("lang, falls, rises", [("ro", "scade în medie cu cel mult", "să crească în medie cu"),
                                                ("en", "falls on average by at most", "rise on average by")])
def test_a13_42_negative_breakeven_drift_is_a_fall(lang: str, falls: str, rises: str) -> None:
    """Înainte: „prețul ar trebui să crească în medie cu -0,3%/an”."""
    import breakeven_drift as bd

    def drift(rate: float) -> bd.BreakevenDrift:
        root = bd.DriftRoot.__new__(bd.DriftRoot)
        for name, value in (("horizon", "1y"), ("rate", rate), ("status", "ok"), ("monotone", True)):
            object.__setattr__(root, name, value)
        return bd.BreakevenDrift(by_model={"gbm": {"1y": root}}, horizons=["1y"], vol_annual=0.2, cagr_5y=None,
                                 cagr_10y=None)

    with i18n.using(lang):
        line = bd.breakeven_lines(drift(-0.003), "1y")[0]
        up = bd.breakeven_lines(drift(0.05), "1y")[0]
    assert falls in line and "-0" not in line.split("(")[0] and rises in up


# --------------------------------------------------------------------------- #
# A13-43 — etichetele brokerului
# --------------------------------------------------------------------------- #
def test_a13_43_xtb_labels_file_is_shipped_and_reports_what_is_missing() -> None:
    """Fișierul livrat are [labels.ro] și [labels.en]; câmpurile goale sunt etichete încă necunoscute (nu se inventează).
    Testul le raportează (avertisment), fără să pice: le completează autorul din xStation."""
    path = broker.ADAPTERS_DIR / "xtb" / broker.ADAPTER_LABELS_FILE
    text = path.read_text(encoding="utf-8")
    assert "[labels.ro]" in text and "[labels.en]" in text
    # misiunea 33: exportul public livrează varianta fără marcaje (public/brokers/adapters/xtb/labels.toml)
    expected = 0 if repo_layout.PUBLIC_LAYOUT else 5
    assert len(re.findall(r"de completat (?:de \S+ )?din xStation în engleză", text)) == expected
    broker.adapter_labels("xtb")  # valid (câmpurile goale sunt permise aici)
    missing = broker.missing_adapter_labels("xtb")
    if missing:
        warnings.warn(f"Etichete XTB necompletate în {path.name}: {', '.join(missing)}", UserWarning, stacklevel=1)
    assert set(missing) <= {f"{lang}.{k}" for lang in broker.LABEL_LANGS for k in ("source", *broker.LABEL_TERMS)}


def test_a13_43_tool_dirs_are_not_broker_profiles() -> None:
    assert "adapters" not in broker.list_brokers(ROOT / "brokers")


@pytest.mark.parametrize("lang, label", [("en", "Stocks"), ("ro", "Acțiuni XYZ")])
def test_a13_43_broker_label_keeps_the_alert_severity(lang: str, label: str) -> None:
    """Defectul: cu [labels.en] real_shares = „Stocks”, „The comparison with real shares is not shown …” devenea „…with
    Stocks…”, nu mai era recunoscut și cădea în „may mislead” în loc de „informational”."""
    import alerts

    with i18n.using(lang), broker.labels_context({"real_shares": label}, lang):
        text = t("pipeline.run_full_analysis.comparatia_cu_actiunile", committed_shares=5000.0, committed_cfd=900.0,
                 limit=1000.0, cur="EUR")
        assert label in text
        assert alerts.classify(text) == ("shares_not_payable", alerts.INFO)


def test_a13_43_adapter_labels_are_used_below_profile_and_platform(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    adapters = tmp_path / "adapters" / "example"
    adapters.mkdir(parents=True)
    (adapters / "labels.toml").write_text('[labels.en]\nsource = "test"\nstop_out = "Liquidation"\nreal_shares = ""\n'
                                          '[labels.ro]\nsource = ""\n', encoding="utf-8")
    monkeypatch.setattr(broker, "ADAPTERS_DIR", tmp_path / "adapters")
    assert broker.load_labels("example", ROOT / "brokers", "en") == {"stop_out": "Liquidation"}
    assert broker.load_labels("example", ROOT / "brokers", "ro") == {}
    assert broker.missing_adapter_labels("example") == ["ro.source", "ro.margin_call", "ro.stop_out", "ro.margin_level",
                                                        "ro.real_shares", "en.margin_call", "en.margin_level",
                                                        "en.real_shares"]
    with i18n.using("en"), broker.terms_context("example", ROOT / "brokers"):
        assert "Liquidation" in t("app.page_settings.inchidere_fortata_fracti")


# --------------------------------------------------------------------------- #
# A13-44 — profilul exemplu în ambele limbi
# --------------------------------------------------------------------------- #
def test_a13_44_example_profile_texts_are_bilingual() -> None:
    p = broker.load_broker("example", ROOT / "brokers")
    assert "EXEMPLU" in p.display_name and "EXAMPLE" in p.display_name
    names = [x.name for x in p.taxes] + [x.title for x in p.documents.values()] + [x.name for x in p.dividend_tax]
    assert names and all(" / " in n and "EXAMPLE" in n for n in names)
    notes = {s.notes for s in p.instruments if s.notes} | {s.description for s in p.instruments if s.description}
    assert notes and all("EXAMPLE" in n for n in notes)


# --------------------------------------------------------------------------- #
# A13-45 — formatele localizate
# --------------------------------------------------------------------------- #
def test_a13_45_numbers_follow_the_language() -> None:
    import controller
    import cost_checks
    import prompt_generator

    with i18n.using("ro"):
        assert cost_checks._eur(-0.001) == "+0,00 EUR" and cost_checks._r(-0.0001) == "+0,00 R"
        assert controller._pct(0.123) == "+12,3%"
        assert prompt_generator._pct(None) == "—" and prompt_generator._num(float("nan")) == "—"
        assert prompt_generator._pct(-0.00001) == "+0,00%"
        assert "10.000 EUR" in t("validation.check_capital.capitalul_trebuie_sa", capital="0", nominal=10_000.0)
    with i18n.using("en"):
        assert controller._pct(0.123) == "+12.3%" and cost_checks._eur(-1234.5) == "-1,234.50 EUR"


def test_a13_45_drift_comparison_date_is_localised() -> None:
    src = (ROOT / "drift_compare.py").read_text(encoding="utf-8")
    assert 'strftime("%Y-%m-%d %H:%M")' not in src and "i18n.datetime(comp.generated_at)" in src


# --------------------------------------------------------------------------- #
# A13-47 — mesajele de eroare din linia de comandă: o dată, cu numele opțiunii
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang, args, option", [
    ("ro", ["--instrument", "cfd", "--leverage", "0"], "--leverage"),
    ("en", ["--instrument", "cfd", "--spread-pct", "0.5"], "--spread-pct"),
    ("ro", ["--capital", "0"], "Capitalul"),
])
def test_a13_47_cli_error_once_with_the_option_name(tmp_path: Path, lang: str, args: list[str], option: str) -> None:
    env = {**os.environ, "QUANT_RISK_LOG_DIR": str(tmp_path / "logs"), "QUANT_RISK_RUNS_DIR": str(tmp_path / "runs"),
           "PYTHONIOENCODING": "utf-8", "QUANT_RISK_LANG": lang}
    cmd = [sys.executable, str(ROOT / "analyze.py"), "DEMO.DE", "--csv-dir", str(ROOT / "samples"), "--cache-dir",
           str(tmp_path / "cache"), "--out-dir", str(tmp_path / "out"), "--no-journal", "--no-clipboard",
           "--target", "120", "--stop", "80", "--lang", lang, *args]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, cwd=tmp_path, timeout=300)
    assert res.returncode == 1
    errors = [x for x in (res.stdout + res.stderr).splitlines() if x.startswith(("Eroare", "Error"))]
    assert len(errors) == 1 and option in errors[0], res.stdout + res.stderr
    assert "ERROR analyze" not in res.stdout + res.stderr
    assert not re.search(r"(?<!-)(leverage|spread_pct)", errors[0])  # numele interne ale câmpurilor
    log = (tmp_path / "logs" / "quant_risk.log").read_text(encoding="utf-8")
    assert "ERROR analyze" in log  # păstrată în jurnalul de fișier


def test_a13_47_app_names_the_settings_field() -> None:
    import instrument

    with i18n.using("ro"), i18n.using_surface("app"):
        with pytest.raises(ValueError, match="„Levier” trebuie să fie în"):
            instrument.InstrumentConfig("cfd", leverage=0)
    with i18n.using("en"), i18n.using_surface("cli"):
        with pytest.raises(ValueError, match="--leverage must be in"):
            instrument.InstrumentConfig("cfd", leverage=0)
