"""Misiunea 32 (A2 / A3) — „Unde găsesc asta?”: fiecare câmp cu o valoare din contul sau platforma brokerului are
ajutorul lui (RO / EN), un marcaj al autorului nu ajunge niciodată pe ecran, fraza de final spune ce face chiar
raportul cu valoarea lipsă, iar paginile aplicației (AppTest) arată ajutorul la toate câmpurile din inventar."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

import broker
import i18n
import where_help
from instrument import InstrumentConfig
from i18n import t

ROOT = Path(__file__).resolve().parents[1]
FIELD_RE = re.compile(r'data-field="([a-z_]+)"')
#: Marcajul autorului, fără nume în sursa testului (make_dist refuză numele în fișierele pachetului).
MARKER = re.compile(r"TODO_[A-Z]+_xStation_cale")


# --------------------------------------------------------------------------- #
# registrul și textele
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("lang", ["ro", "en"])
def test_every_field_has_a_generic_text_and_a_closing_sentence(lang: str) -> None:
    catalog = json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    assert len(where_help.FIELDS) == 23
    for field in where_help.FIELDS:
        assert catalog.get(f"where.{field}", "").strip(), field
    for variant in where_help.MISSING_VARIANTS:
        assert catalog.get(f"where.missing.{variant}", "").strip(), variant
    with i18n.using(lang):
        for field in where_help.FIELDS:
            parts = where_help.paragraphs(field)
            assert len(parts) == 2 and all(p.strip() for p in parts), field
            assert not any(MARKER.search(p) or "TODO" in p for p in parts)
            assert where_help.cli_text(field).count("%%") == where_help.cli_text(field).count("%") // 2


def test_every_registered_field_is_shown_by_the_app() -> None:
    """Fiecare id din registru apare într-un apel ``where_block`` din app.py (direct sau prin ``PROFILE_FIELDS``)."""
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    used = set(re.findall(r'where_block\([^,]+, "([a-z_]+)"', src))
    if "where_help.PROFILE_FIELDS[field_name]" in src:
        used |= set(where_help.PROFILE_FIELDS.values())
    assert used == set(where_help.FIELDS), (set(where_help.FIELDS) - used, used - set(where_help.FIELDS))
    assert set(where_help.PROFILE_FIELDS.values()) <= set(where_help.FIELDS)


def test_the_html_block_is_collapsible_and_escaped(tmp_path: Path) -> None:
    (tmp_path / "zz").mkdir()
    (tmp_path / "zz" / "help.toml").write_text(
        'display_name = "ZZ <b>"\n[where.ro]\nspread = "Cotații > Detalii & spread"\n', encoding="utf-8")
    with i18n.using("ro"):
        block = where_help.html_block("spread", "zz", adapters_dir=tmp_path)
    assert block.startswith('<details class="qr-where" data-field="spread"><summary>Unde găsesc asta?</summary>')
    assert "La ZZ &lt;b&gt;: Cotații &gt; Detalii &amp; spread" in block and "<b>" not in block


# --------------------------------------------------------------------------- #
# textul brokerului: doar în adaptor, marcajul nu se arată niciodată
# --------------------------------------------------------------------------- #
def test_a_marker_shows_only_the_generic_text_and_a_written_path_is_added(tmp_path: Path) -> None:
    root = tmp_path / "adapters"
    (root / "bb").mkdir(parents=True)
    marker = "TODO_" + "AUTOR" + "_xStation_cale_spread"  # forma marcajului, fără nume
    (root / "bb" / "help.toml").write_text(
        f'display_name = "BB"\n[where.ro]\nspread = "{marker}"\nswap = "Instrument → Specificații → Swap long"\n'
        f'[where.en]\nswap = ""\n', encoding="utf-8")
    first_mtime = (root / "bb" / "help.toml").stat().st_mtime_ns
    with i18n.using("ro"):
        assert where_help.broker_text("spread", "bb", adapters_dir=root) is None
        assert where_help.paragraphs("spread", "bb", adapters_dir=root) == where_help.paragraphs("spread")
        swap = where_help.paragraphs("swap", "bb", adapters_dir=root)
        assert swap[1] == "La BB: Instrument → Specificații → Swap long" and len(swap) == 3
    with i18n.using("en"):
        assert where_help.paragraphs("swap", "bb", adapters_dir=root) == where_help.paragraphs("swap")  # gol
    assert where_help.pending_markers("bb", adapters_dir=root) == [("en", "swap"), ("ro", "spread")]
    (root / "bb" / "help.toml").write_text("[where.ro\nstricat", encoding="utf-8")
    # două scrieri în același tick de ceas dau același mtime; cache-ul _read e pe (cale, mtime)
    t = first_mtime + 2_000_000_000
    os.utime(root / "bb" / "help.toml", ns=(t, t))
    assert where_help.paragraphs("swap", "bb", adapters_dir=root) == where_help.paragraphs("swap")  # fără eroare


def test_the_shipped_xtb_help_has_only_known_fields_and_no_marker_reaches_the_text() -> None:
    """``brokers/adapters/xtb/help.toml``: doar câmpuri din registru, în ambele limbi; câte marcaje mai sunt de scris
    (lista întrebărilor pentru autor, din raportul misiunii) — oricâte, textul afișat nu conține niciunul."""
    if where_help.broker_file("xtb") is None:
        pytest.skip("brokers/adapters/xtb/help.toml lipsește: exportul public îl exclude (textele autorului)")
    assert where_help.unknown_keys("xtb") == []
    data = where_help._broker_data("xtb")
    assert set(data["where"]) == {"ro", "en"} and set(data["where"]["ro"]) == set(data["where"]["en"])
    pending = where_help.pending_markers("xtb")
    assert len(pending) <= 2 * len(data["where"]["ro"])
    for lang in ("ro", "en"):
        with i18n.using(lang):
            for field in where_help.FIELDS:
                assert not MARKER.search(where_help.html_block(field, "xtb")), field


def test_the_marker_is_an_exact_package_exception() -> None:
    """make_dist: marcajele din help.toml sunt excepții exacte (ca marcajul din ghid); alt text cu numele nu e."""
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import make_dist

    # misiunea 33: un help.toml cu un marcaj compus aici (cel livrat poate fi complet sau, în export, lipsă)
    marker = "TODO_" + "AUTOR" + "_xStation_cale_spread"
    files = {"brokers/adapters/xtb/help.toml": f'[where.ro]\nspread = "{marker}"\n'.encode()}
    public = make_dist.public_strings(files)
    markers = [p for p in public if p.startswith("TODO_") and "_xStation_cale_" in p]
    assert markers == [marker] and all(make_dist.HELP_MARKER_RE.fullmatch(m) for m in markers)
    shipped = ROOT / "brokers/adapters/xtb/help.toml"
    if shipped.is_file():  # pilotul: marcajele rămase (oricâte) sunt toate excepții exacte
        left = [p for p in make_dist.public_strings({"brokers/adapters/xtb/help.toml": shipped.read_bytes()})
                if p.startswith("TODO_") and "_xStation_cale_" in p]
        assert all(make_dist.HELP_MARKER_RE.fullmatch(m) for m in left)


# --------------------------------------------------------------------------- #
# fraza de final = ce face raportul (aceleași etichete)
# --------------------------------------------------------------------------- #
def _bare_profile(tmp_path: Path) -> broker.BrokerProfile:
    d = tmp_path / "goal"
    d.mkdir()
    (d / "profile.toml").write_text('[profile]\nname = "goal"\ndisplay_name = "Gol"\naccount_currency = "EUR"\n'
                                    'valid_from = 2026-11-01\nretrieved_at = 2026-11-01\nsource = "test"\n',
                                    encoding="utf-8")
    return broker.load_broker("goal", tmp_path)


def test_the_closing_sentences_match_the_report_labels(tmp_path: Path) -> None:
    """„implicit generic — verifică la broker” doar unde raportul chiar o scrie (pragurile de marjă din aplicație);
    spread-ul gol = „0 (necunoscut)”, levierul gol = „implicit generic” — aceleași etichete ca în proveniență."""
    profile = _bare_profile(tmp_path)
    with i18n.using("ro"):
        res = broker.resolve_instrument_config("SAP.DE", profile, {}, kind="cfd",
                                               generic={"margin_warning_level": 1.0, "margin_closeout_level": 0.5})
        by = {f.label: f for f in res.provenance}
        origins = {f.origin for f in res.provenance}
        assert "generic" in origins
        generic_rows = [f for f in res.provenance if f.origin == "generic"]
        assert generic_rows and all(f.origin_label == t("broker.origin_labels.generic") for f in generic_rows)
        assert t("broker.origin_labels.generic") in where_help.missing_text("margin_warning")
        assert t("broker.origin_labels.generic") in where_help.missing_text("margin_closeout")
        spread = by["Spread"]
        assert spread.value == t("broker.resolve_instrument.0_necunoscut")
        assert spread.value in where_help.missing_text("spread")
        lev = next(f for f in res.provenance if f.origin == "implicit" and f.value == "5")
        assert lev.origin_label in where_help.missing_text("leverage")
        assert t("broker.origin_labels.generic") not in where_help.missing_text("spread")
        assert InstrumentConfig("cfd").spread_pct == 0.0


def test_the_cli_help_ends_with_the_same_generic_text() -> None:
    import analyze

    with i18n.using("ro"):
        helps = {a.dest: a.help for a in analyze.build_parser()._actions}
        for dest, field in (("spread_pct", "spread"), ("fx_fee", "fx_fee"), ("capital", "capital"),
                            ("fx_rate", "fx_rate"), ("bid", "bid_ask"), ("monthly_turnover", "monthly_turnover")):
            assert helps[dest].endswith(where_help.cli_text(field)), dest
        analyze.build_parser().format_help()  # „%” dublat: --help nu crapă


# --------------------------------------------------------------------------- #
# AppTest: paginile arată ajutorul la toate câmpurile din inventar, fără marcaje
# --------------------------------------------------------------------------- #
st = pytest.importorskip("streamlit")

import services  # noqa: E402
import simulation  # noqa: E402
import test_m74_app  # noqa: E402
import test_streamlit_app  # noqa: E402
from test_streamlit_app import FAST, click, run_app, texts, use_example_brokers  # noqa: E402

env = test_streamlit_app.env
first_run = test_m74_app.first_run


@pytest.fixture(autouse=True)
def light(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(services.SPEED_PATHS, "rapid", FAST.n_paths)
    monkeypatch.setattr(simulation, "available_memory_mb", lambda: 4000.0)


def shown(at) -> set[str]:  # type: ignore[no-untyped-def]
    """Câmpurile cu „Unde găsesc asta?” în pagină (blocul e în arbore: AppTest vede conținutul pliat)."""
    found = set()
    for m in at.markdown:
        found |= set(FIELD_RE.findall(str(m.value)))
    body = texts(at)
    assert not MARKER.search(body) and "TODO_" not in body
    return found


def test_settings_and_analysis_show_the_help(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    use_example_brokers(env, monkeypatch)
    store = test_streamlit_app.Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, services.AnalysisParams(**{**FAST.to_dict(), "broker": "example",
                                                           "compare_shares": True}))
    store.add_item("AAPL.US", "cfd", 300.0, 360.0, 280.0, "", "now", "limit")
    at = run_app()
    got = shown(at)
    settings = {"spread", "commission_pct", "commission_min", "commission_fixed", "lot_step", "leverage", "financing",
                "margin_closeout", "ter", "capital", "margin_warning", "monthly_turnover", "account_currency",
                "fx_fee", "spread_floor", "symbol"}
    analysis = {"swap", "fx_rate", "bid_ask", "shares_spread"}
    assert settings | analysis <= got, (settings | analysis) - got
    with i18n.using("ro"):
        assert any(t("where.title") in str(m.value) and "<details" in str(m.value) for m in at.markdown)


def test_the_wizard_shows_the_help(first_run: dict[str, Path]) -> None:
    """Asistentul XTB: „Început rapid” (moneda, capitalul) și pasul documentelor (importul PDF-urilor)."""
    from repo_layout import has_preset

    if not has_preset():
        pytest.skip("fără presetul XTB: „Început rapid” XTB și pasul sursei nu există")
    at = run_app()
    assert {"account_currency", "capital"} <= shown(at)
    at = test_m74_app.full_setup(at)
    click(at, "Aleg: XTB")
    click(at, "Continuă")  # EUR
    at.radio(key="wz_source_ro").set_value("import").run()
    click(at, "Continuă")
    assert "documents" in shown(at)


def test_the_other_broker_wizard_shows_the_help(first_run: dict[str, Path]) -> None:
    """„Alt broker”: moneda, costurile, levierul cunoscut sau dintr-un ordin de test, pragurile, rulajul."""
    got: set[str] = set()
    at = click(test_m74_app.full_setup(run_app()), "Aleg: Alt broker")
    got |= shown(at)  # moneda
    click(at, "Continuă")
    got |= shown(at)  # costurile
    assert {"commission_pct", "commission_min", "spread_floor", "fx_fee"} <= got
    at.text_input(key="wz_c_name").set_value("Brokerul Meu")
    click(at, "Creează profilul")
    click(at, "Continuă: confirmă din contul tău")
    got |= shown(at)  # levierul cunoscut, pragurile, rulajul
    at.radio(key="wz_lev_how").set_value("order").run()
    got |= shown(at)
    assert {"leverage", "order_margin", "order_value", "margin_warning", "margin_closeout", "monthly_turnover",
            "account_currency"} <= got
