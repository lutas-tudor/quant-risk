"""Presetul EXEMPLU al documentației publice (``docs/examples/preset_example``; în repo-ul privat sub ``public/``):
formatul din ``docs/PRESET_SCHEMA.md``, cu valori INVENTATE pentru un broker fictiv (``exemplu``).

Exemplul se copiază într-un folder de adaptoare temporar (``<adapters>/exemplu/preset_ro/``) și se încarcă exact ca un
preset livrat (``broker.load_broker`` fără niciun import al utilizatorului). Se verifică:

- profilul se încarcă, are manifestul presetului, iar manifestul e coerent cu fișierele (cea mai nouă dată, marjele
  acoperite, pragurile de vechime);
- instrumentele se rezolvă la configurațiile cu valorile inventate, cu proveniența „preset <data documentului>”, iar un
  import peste preset înlocuiește doar ce conține;
- fiecare simbol al exemplului e marcat ca inventat (începe cu ``EXEMPLU``) și fiecare rând spune că e un exemplu;
- nimic din presetul XTB real (dacă există în acest repo; exportul public nu îl are) nu apare în exemplu: niciun
  simbol, rând de valori, regulă, titlu, fișier sursă sau adresă;
- documentul ``PRESET_SCHEMA.md`` numește fiecare coloană și cheie citită de program, iar legăturile lui duc la fișiere
  care există.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
import shutil
import tomllib
from pathlib import Path

import pytest

import broker
import i18n
import instrument
import repo_layout
import wizard

EXAMPLE = repo_layout.public_doc("docs/examples/preset_example")
SCHEMA_DOC = repo_layout.public_doc("docs/PRESET_SCHEMA.md")
NAME = "exemplu"
#: Fiecare simbol al exemplului începe cu acest marcaj (nu există o listare reală cu un astfel de simbol).
MARKER = "EXEMPLU"
PRESET_FILES = ("cfd_specs.csv", "instruments.csv", "margins.csv", "preset.toml", "profile.toml")
#: La câteva zile după datele (inventate) ale documentelor: niciun avertisment de vechime.
TODAY = dt.date(2026, 5, 10)


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def example_symbols() -> set[str]:
    """Simbolurile din toate tabelele exemplului (instrumente, marje, specificații CFD)."""
    return {row["symbol"].strip().upper() for name in PRESET_FILES if name.endswith(".csv")
            for row in read_csv(EXAMPLE / name)}


def example_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(EXAMPLE.iterdir()) if p.is_file())


def resolve(profile: broker.BrokerProfile, symbol: str, kind: str = "cfd",
            today: dt.date = TODAY) -> broker.ResolvedInstrument:
    return broker.resolve_instrument_config(symbol, profile, kind=kind, today=today)


def origins(res: broker.ResolvedInstrument) -> dict[str, str]:
    """Câmpul → eticheta provenienței (în limba activă; apelat sub ``i18n.using``)."""
    return {f.field: str(f.origin_label) for f in res.provenance if f.field}


@pytest.fixture
def adapters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Exemplul ca preset livrat al brokerului ``exemplu``, într-un folder de adaptoare temporar."""
    root = tmp_path / "adapters"
    shutil.copytree(EXAMPLE, root / NAME / broker.PRESET_DIRNAME, ignore=shutil.ignore_patterns("README.md"))
    monkeypatch.setattr(broker, "ADAPTERS_DIR", root)
    monkeypatch.delenv(broker.PRESET_ENV, raising=False)
    return root


@pytest.fixture
def brokers_dir(tmp_path: Path) -> Path:
    """Folderul profilelor utilizatorului, gol: doar presetul."""
    d = tmp_path / "brokers"
    d.mkdir()
    return d


@pytest.fixture
def profile(adapters: Path, brokers_dir: Path) -> broker.BrokerProfile:
    return broker.load_broker(NAME, brokers_dir)


# --------------------------------------------------------------------------- #
# Încărcarea și manifestul
# --------------------------------------------------------------------------- #
def test_the_example_has_the_files_of_a_preset() -> None:
    assert EXAMPLE.is_dir(), EXAMPLE
    assert sorted(p.name for p in EXAMPLE.iterdir()) == sorted([*PRESET_FILES, "README.md"])


def test_the_example_loads_as_a_preset_without_any_import(adapters: Path, profile: broker.BrokerProfile) -> None:
    assert broker.preset_dir(NAME) == adapters / NAME / broker.PRESET_DIRNAME
    assert NAME in broker.preset_brokers()
    assert profile.preset is not None and profile.has_import is False
    assert profile.account_currency == "EUR" and profile.display_name.startswith(MARKER)
    rows = read_csv(EXAMPLE / "instruments.csv")
    assert [s.symbol for s in profile.instruments] == [r["symbol"] for r in rows]
    assert all(s.layer == "preset" for s in profile.instruments)
    assert {d.layer for d in profile.documents.values()} == {"preset"}
    assert profile.swap_days_per_year == instrument.SWAP_DAYS_PER_YEAR["business_triple"]


def test_without_presets_the_example_is_not_seen(adapters: Path, brokers_dir: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.PRESET_ENV, "off")
    assert broker.preset_dir(NAME) is None
    with pytest.raises(broker.BrokerError):
        broker.load_broker(NAME, brokers_dir)


def test_the_manifest_agrees_with_the_files(profile: broker.BrokerProfile) -> None:
    info = profile.preset
    assert info is not None
    manifest = tomllib.loads((EXAMPLE / "preset.toml").read_text(encoding="utf-8"))
    dates = [d.valid_from for d in profile.documents.values()]
    assert info.effective_from == max(dates) and info.oldest_effective_from == min(dates)
    assert info.entity.startswith(MARKER) and info.client_category == "retail"
    # aceleași documente în manifest și în profil (cheie, titlu, data intrării în vigoare)
    listed = {d["key"]: (d["title"], d["effective_from"]) for d in manifest["documents"]}
    assert listed == {k: (d.title, d.valid_from) for k, d in profile.documents.items()}
    # marjele: câte CFD-uri au marjă, care nu au, de când e tabelul
    cfds = [s for s in profile.instruments if s.kind == "cfd"]
    assert info.margins_covered == sum(1 for s in cfds if s.margin_pct is not None) == manifest["margins"]["covered"]
    assert manifest["margins"]["missing_symbols"] == sorted(s.symbol for s in cfds if s.margin_pct is None)
    assert info.margins_effective_from == profile.documents[broker.MARGINS_DOCUMENT].valid_from
    assert info.has_margins and info.margins_missing_status


def test_the_age_thresholds_come_from_the_manifest(profile: broker.BrokerProfile) -> None:
    info = profile.preset
    assert info is not None and info.effective_from is not None
    note, warn = info.note_after_days, info.warn_after_days
    assert (note, warn) == (45, 120)  # valorile inventate ale exemplului, nu cele ale presetului real
    day = info.effective_from
    assert info.age_level(day + dt.timedelta(days=note)) is None  # pragul însuși: încă proaspăt (strict peste)
    assert info.age_level(day + dt.timedelta(days=note + 1)) == "note"
    assert info.age_level(day + dt.timedelta(days=warn)) == "note"
    assert info.age_level(day + dt.timedelta(days=warn + 1)) == "warn"


# --------------------------------------------------------------------------- #
# Rezolvarea instrumentelor: valorile inventate și proveniența
# --------------------------------------------------------------------------- #
def test_a_share_cfd_gets_the_invented_values_with_the_preset_dates(profile: broker.BrokerProfile) -> None:
    docs = profile.documents
    with i18n.using("en"):
        res = resolve(profile, "EXEMPLU1.XX")
        got = origins(res)
    cfg = res.config
    assert cfg.spread_pct == 0.0016 and res.spread_is_floor  # minimul brokerului: o estimare, nu spread-ul real
    assert cfg.financing_daily_rate == pytest.approx(0.00043)  # swap long −0,043% pe zi: un cost
    assert cfg.leverage == pytest.approx(1 / 0.7)  # marja 70%, fără levier tipărit → 1 / marjă
    assert cfg.min_trade_value == 20.0 and cfg.swap_days_per_year == 364.0
    assert got["currency"] == f"preset {docs['stock_specs'].valid_from.isoformat()}"
    assert got["swap_long_daily_pct"] == f"preset {docs['stock_swaps'].valid_from.isoformat()}"
    assert got["margin_pct"] == f"preset {docs['margins'].valid_from.isoformat()}"
    assert got["section:commission.cfd"] == f"preset {docs['fees'].valid_from.isoformat()}"
    assert res.dividend_rule is not None and res.dividend_rule.rate == 0.22
    assert any("EXAMPLE" in w for w in res.warnings)  # coloana notes ajunge în avertismente
    assert not any("days old" in w for w in res.warnings)
    with i18n.using("ro"):
        assert origins(resolve(profile, "EXEMPLU1.XX"))["margin_pct"] == \
            f"preset {docs['margins'].valid_from:%d.%m.%Y}"


def test_the_other_example_instruments(profile: broker.BrokerProfile) -> None:
    # simbolul Yahoo găsește rândul „.US”; moneda USD ≠ contul → taxa de conversie a CFD-ului, pe rezultat
    spec = profile.lookup("EXEMPLU4", "cfd")
    assert spec is not None and spec.symbol == "EXEMPLU4.US"
    usd = resolve(profile, "EXEMPLU4.US")
    assert usd.currency == "USD" and usd.config.fx_fee_pct == 0.0085 and usd.config.fx_fee_on == "pnl"
    # „close only”, marja 100% = fără levier
    closing = resolve(profile, "EXEMPLU3.XX")
    assert closing.close_only and closing.config.full_margin
    # fără marjă în tabel: valoarea generică a programului
    with i18n.using("en"):
        no_margin = resolve(profile, "EXEMPLU2.XX")
        lev = next(f for f in no_margin.provenance if f.label == "Leverage")
    assert no_margin.config.effective_leverage == instrument.DEFAULT_LEVERAGE and lev.origin == "implicit"
    # indicele: levierul tipărit (1:8), fără minim de spread în rând (spread variabil, necunoscut)
    index = resolve(profile, "EXEMPLU5")
    assert index.config.leverage == 8.0 and index.spread_floor is None and index.dividend_rule is None
    # acțiunea reală: comisionul cu plafon lunar, pasul cantității, taxa inventată potrivită după sufix
    share = resolve(profile, "EXEMPLU6.XX", kind="shares")
    cfg = share.config
    assert (cfg.commission_threshold_eur, cfg.commission_pct_above, cfg.commission_min_above_eur) == (45000.0, 0.0011,
                                                                                                     4.0)
    assert cfg.lot_step == 1.0
    assert [(tax.name.startswith("EXAMPLE"), tax.pct, tax.side) for tax in cfg.taxes] == [(True, 0.0012, "buy")]
    # un CFD lipsă din tabel: minimul din [defaults.cfd]
    missing = resolve(profile, "EXEMPLU9.XX")
    assert missing.spec is None and missing.config.spread_pct == 0.0018


def test_an_import_on_top_of_the_example_replaces_only_what_it_contains(adapters: Path, brokers_dir: Path) -> None:
    own = brokers_dir / NAME
    own.mkdir()
    (own / "profile.toml").write_text(
        '[profile]\nname = "exemplu"\ndisplay_name = "EXEMPLU broker (invented example)"\naccount_currency = "EUR"\n'
        'valid_from = 2026-06-01\n\n[[documents]]\nkey = "stock_swaps"\n'
        'title = "EXAMPLE share and ETF CFD swap table, newer version (invented)"\n'
        'valid_from = 2026-06-01\nretrieved_at = 2026-06-02\nsource = "example-share-swaps-v2.pdf"\n',
        encoding="utf-8")
    cells = {"symbol": "EXEMPLU1.XX", "kind": "cfd", "currency": "EUR", "swap_long_daily_pct": "-0.0003",
             "source": "stock_swaps"}
    (own / "instruments.csv").write_text(",".join(broker.INSTRUMENT_COLUMNS) + "\n"
                                         + ",".join(cells.get(c, "") for c in broker.INSTRUMENT_COLUMNS) + "\n",
                                         encoding="utf-8")
    profile = broker.load_broker(NAME, brokers_dir)
    assert profile.has_import and profile.preset is not None
    assert profile.documents["stock_swaps"].layer == "import" and profile.documents["fees"].layer == "preset"
    spec = profile.lookup("EXEMPLU1.XX", "cfd")
    assert spec is not None and spec.layer == "import"
    assert spec.swap_long_daily_pct == -0.0003  # celula din import
    assert spec.swap_short_daily_pct == -0.00014 and spec.margin_pct == 0.7  # celulele goale: din preset
    assert "min_trade_value" in spec.preset_fields and "swap_long_daily_pct" not in spec.preset_fields
    with i18n.using("en"):
        got = origins(resolve(profile, "EXEMPLU1.XX", today=dt.date(2026, 6, 10)))
    assert got["swap_long_daily_pct"] == "imported"
    assert got["min_trade_value"] == f"preset {profile.documents['stock_specs'].valid_from.isoformat()}"
    assert profile.commission["shares"].monthly_free_turnover == 45000.0  # regula presetului rămâne
    assert profile.lookup("EXEMPLU2.XX", "cfd").layer == "preset"  # type: ignore[union-attr]


# --------------------------------------------------------------------------- #
# Exemplul e inventat și nu copiază presetul real
# --------------------------------------------------------------------------- #
def test_every_example_symbol_and_row_is_marked_as_invented() -> None:
    symbols = example_symbols()
    assert symbols and all(s.startswith(MARKER) for s in symbols), symbols
    for row in read_csv(EXAMPLE / "instruments.csv"):
        assert "EXAMPLE" in row["description"] and row["notes"].startswith("EXAMPLE:"), row["symbol"]
    for name in ("profile.toml", "preset.toml"):
        first = (EXAMPLE / name).read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("# EXAMPLE"), name
    profile = tomllib.loads((EXAMPLE / "profile.toml").read_text(encoding="utf-8"))
    assert all("EXAMPLE" in d["title"] for d in profile["documents"])
    assert "invented" in (EXAMPLE / "README.md").read_text(encoding="utf-8").lower()


def test_the_example_names_no_real_broker_or_real_document() -> None:
    text = example_text()
    assert "xtb" not in text.lower()
    for doc in wizard.XTB_DOCS:  # titlurile documentelor XTB pe care le recunoaște asistentul
        assert doc.title.lower() not in text.lower(), doc.key
    assert not re.search(r"https?://", text)  # nicio adresă: source_url gol în exemplu


@repo_layout.needs_preset
def test_nothing_from_the_real_xtb_preset_is_in_the_example() -> None:
    real = repo_layout.PRESET_DIR
    # simbolurile (și forma lor Yahoo) din toate tabelele presetului real
    real_keys = {key for name in ("instruments.csv", "margins.csv", "cfd_specs.csv")
                 for row in read_csv(real / name) for key in broker.symbol_keys(row["symbol"])}
    ours = {key for s in example_symbols() for key in broker.symbol_keys(s)}
    assert not ours & real_keys, sorted(ours & real_keys)
    # niciun rând de valori copiat (minimul de spread, swap-urile, valoarea minimă, marja)
    cols = ("spread_floor_pct", "swap_long_daily_pct", "swap_short_daily_pct", "min_trade_value", "margin_pct")

    def values(row: dict[str, str]) -> tuple[float | None, ...]:
        return tuple(float(row[c]) if row.get(c) else None for c in cols)

    real_rows = {values(r) for r in read_csv(real / "instruments.csv")}
    assert not [r["symbol"] for r in read_csv(EXAMPLE / "instruments.csv") if values(r) in real_rows]
    # nicio regulă de cost identică (comisionul cu plafon, conversia, minimul implicit)
    mine = tomllib.loads((EXAMPLE / "profile.toml").read_text(encoding="utf-8"))
    theirs = tomllib.loads((real / "profile.toml").read_text(encoding="utf-8"))
    for kind in ("shares", "etf"):
        keys = ("monthly_free_turnover", "pct_above", "min_above")
        assert [mine["commission"][kind].get(k) for k in keys] != \
            [theirs.get("commission", {}).get(kind, {}).get(k) for k in keys], kind
    for kind in ("cfd", "shares", "etf"):
        assert mine["fx_fee"][kind]["pct"] != theirs.get("fx_fee", {}).get(kind, {}).get("pct"), kind
    assert mine["defaults"]["cfd"]["spread_floor_pct"] != theirs.get("defaults", {}).get("cfd", {}).get(
        "spread_floor_pct")
    # nicio taxă locală (aceeași parte, același procent) și nicio reținere pe dividende cu rata presetului real
    real_taxes = {(tax.get("side", "buy"), tax.get("pct", 0.0)) for tax in theirs.get("taxes", [])}
    assert not [tax["name"] for tax in mine.get("taxes", [])
                if (tax.get("side", "buy"), tax.get("pct", 0.0)) in real_taxes]
    real_rates = {rule.get("rate") for rule in theirs.get("dividend_tax", [])}
    assert not [rule["name"] for rule in mine.get("dividend_tax", []) if rule.get("rate") in real_rates]
    # niciun titlu, fișier sursă, adresă, sumă de control sau entitate a documentelor reale
    manifest = tomllib.loads((real / "preset.toml").read_text(encoding="utf-8"))
    strings = {str(d.get(k) or "") for d in theirs.get("documents", []) for k in ("title", "source", "source_url")}
    strings |= {str(d.get(k) or "") for d in manifest.get("documents", []) for k in ("file", "sha256", "title")}
    strings |= {str(manifest.get("preset", {}).get("entity") or "")}
    text = example_text()
    assert not [s for s in strings if len(s) >= 6 and s in text]


# --------------------------------------------------------------------------- #
# Documentul formatului
# --------------------------------------------------------------------------- #
def test_the_schema_document_names_every_column_and_key_the_program_reads() -> None:
    doc = SCHEMA_DOC.read_text(encoding="utf-8")
    keys = [*broker.INSTRUMENT_COLUMNS, *broker._PROFILE_KEYS, *broker._PROFILE_HEAD, *broker._COMMISSION_KEYS,
            *broker._DEFAULT_KEYS, *broker._DEFAULT_ONLY_KEYS, *broker._TAX_KEYS, *broker._DOC_KEYS,
            *broker._DIVIDEND_KEYS, "convention", "triple_day", "short_never_positive", "on",
            # preset.toml: ce citește broker.load_preset_info
            "entity", "client_category", "effective_from", "oldest_effective_from", "extracted_on",
            "note_after_days", "warn_after_days", "status", "covered", "missing_status"]
    missing = sorted({k for k in keys if f"`{k}`" not in doc})
    assert not missing, missing
    for name in PRESET_FILES:
        assert f"`{name}`" in doc, name
    assert broker.PRESET_DIRNAME in doc and broker.PRESET_ENV in doc


def test_the_schema_document_links_only_to_files_that_exist() -> None:
    doc = SCHEMA_DOC.read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", doc)
    assert links
    for link in links:
        assert not re.match(r"[a-z]+://", link) and not link.startswith("/"), link
        target = Path("docs", link)  # calea în exportul public (documentul e în docs/)
        parts: list[str] = []
        for part in target.parts:
            if part == "..":
                parts.pop()
            else:
                parts.append(part)
        rel = "/".join(parts)
        assert repo_layout.public_doc(rel).exists() or (repo_layout.ROOT / rel).exists(), link
