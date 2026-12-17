"""Fluxul de actualizare a datelor brokerului (etapa 5, misiunea 2): ``brokers.check``, istoricul tabelului și
CHANGELOG-ul scrise de importatori. Doar profile sintetice (``brokers/example`` copiat în ``tmp_path``)."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import pytest

from broker import InstrumentSpec, write_instruments_csv
from brokers import check
from brokers.importers import generic_csv
from brokers.importers.history import (
    CHANGELOG_FILE,
    HISTORY_DIR,
    archive,
    changelog_section,
    compare_tables,
    record_import,
    relative_change,
    write_changelog,
)

BROKERS = Path(__file__).resolve().parents[1] / "brokers"
NOW = dt.datetime(2026, 10, 21, 14, 5)


def spec(symbol: str, **kw) -> InstrumentSpec:  # type: ignore[no-untyped-def]
    base = dict(kind="cfd", currency="EUR", category="acțiuni", spread_floor_pct=0.0018,
                swap_long_daily_pct=-0.00043, swap_short_daily_pct=-0.00014)
    base.update(kw)
    return InstrumentSpec(symbol=symbol, **base)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# Istoricul și CHANGELOG-ul
# --------------------------------------------------------------------------- #
def test_archive_never_overwrites(tmp_path: Path) -> None:
    csv = tmp_path / "instruments.csv"
    assert archive(csv, NOW) is None  # nimic de arhivat
    csv.write_text("v1", encoding="utf-8")
    first = archive(csv, NOW)
    csv.write_text("v2", encoding="utf-8")
    second = archive(csv, NOW)  # același minut: alt nume, prima copie rămâne
    assert first.name == "instruments_20261021_1405.csv" and second.name == "instruments_20261021_1405_1.csv"
    assert first.read_text(encoding="utf-8") == "v1" and second.read_text(encoding="utf-8") == "v2"
    assert first.parent == tmp_path / HISTORY_DIR


def test_compare_tables_thresholds_and_close_only() -> None:
    old = [spec("A"), spec("B"), spec("C"), spec("D"), spec("E", close_only=False)]
    new = [spec("A"),  # neschimbat
           spec("B", swap_long_daily_pct=-0.0004644),  # 0,00043 × 1,08 = 0,0004644, +8%: trecut
           spec("C", swap_long_daily_pct=-0.0004472, spread_floor_pct=0.001855),  # 0,00043 × 1,04; 0,001855 / 0,0018 = +3,1%: sub prag
           spec("E", close_only=True), spec("F")]
    ch = compare_tables(old, new)
    assert ch.added == ["F (cfd)"] and ch.removed == ["D (cfd)"] and ch.close_only == ["E (cfd)"]
    assert ch.swap == ["B (cfd): long -0.04300% → -0.04644% pe zi"] and ch.markup == []
    assert relative_change(0.0, 0.0001) == float("inf") and relative_change(None, None) == 0.0
    assert compare_tables([spec("A")], [spec("A", spread_floor_pct=0.004)]).markup == ["A (cfd): +0.180% → +0.400%"]


def test_changelog_newest_first(tmp_path: Path) -> None:
    ch = compare_tables([spec("A")], [spec("A"), spec("B")])
    write_changelog(tmp_path, changelog_section(ch, "import 1", None, 2, NOW))
    write_changelog(tmp_path, changelog_section(compare_tables([], []), "import 2", tmp_path / "x.csv", 0,
                                                NOW + dt.timedelta(days=1)))
    text = (tmp_path / CHANGELOG_FILE).read_text(encoding="utf-8")
    assert text.startswith(f"# CHANGELOG — tabelul instrumentelor ({tmp_path.name})\n\n## 22.10.2026 14:05 — import 2")
    assert text.index("import 2") < text.index("import 1") and text.count("# CHANGELOG") == 1
    assert "- Adăugate (1): B (cfd)" in text and "- Șterse: niciunul" in text
    assert "nu exista un tabel anterior" in text and f"versiunea anterioară: `{HISTORY_DIR}/x.csv`" in text


def test_record_import_archives_then_writes(tmp_path: Path) -> None:
    csv = tmp_path / "instruments.csv"
    write_instruments_csv([spec("A"), spec("B")], csv)
    new = [spec("A", swap_long_daily_pct=-0.0003), spec("C", close_only=True)]
    archived, log, ch = record_import(csv, new, lambda: write_instruments_csv(new, csv), "test", NOW)
    assert archived is not None and "B" in archived.read_text(encoding="utf-8")  # vechiul tabel, intact
    assert "C" in csv.read_text(encoding="utf-8") and ch.added == ["C (cfd)"] and ch.removed == ["B (cfd)"]
    assert ch.swap and log.read_text(encoding="utf-8").count("## ") == 1


def test_generic_importer_keeps_history_and_writes_changelog(tmp_path: Path) -> None:
    out = tmp_path / "b" / "instruments.csv"
    argv = [str(BROKERS / "example" / "import_example.csv"), "--mapping", str(BROKERS / "example" / "mapping.toml"),
            "--out", str(out)]
    assert generic_csv.main(argv) == 0 and generic_csv.main(argv) == 0
    history = list((out.parent / HISTORY_DIR).glob("instruments_*.csv"))
    log = (out.parent / CHANGELOG_FILE).read_text(encoding="utf-8")
    assert len(history) == 1 and log.count("## ") == 2  # al doilea import a arhivat primul tabel
    assert "nu exista un tabel anterior" in log and "- Adăugate: niciunul" in log


# --------------------------------------------------------------------------- #
# brokers.check
# --------------------------------------------------------------------------- #
@pytest.fixture()
def profile_dir(tmp_path: Path) -> Path:
    root = tmp_path / "brokers"
    shutil.copytree(BROKERS / "example", root / "example")
    rows = [spec(f"S{i}.DE", currency="EUR") for i in range(6)]
    rows += [spec("ODD.DE", swap_long_daily_pct=-0.00086),  # ieșit din comun (dublul medianei: 2 × 0,00043)
             spec("ZERO.DE", swap_long_daily_pct=0.0, swap_short_daily_pct=0.0),
             spec("CLOSE.DE", close_only=True), spec("NOFLOOR.DE", spread_floor_pct=None)]
    write_instruments_csv(rows, root / "example" / "instruments.csv")
    return root


def test_check_reports_groups_outliers_and_flags(profile_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = check.main(["example", "--brokers-dir", str(profile_dir), "--today", "2026-10-21"])
    assert code == check.OK  # documentele sunt vechi (ianuarie), dar asta nu e o eroare de structură
    text = (profile_dir / "example" / check.CHECK_FILE).read_text(encoding="utf-8")
    assert text == capsys.readouterr().out.split("Scris în")[0].rstrip("\n") + "\n"  # consola = CHECK.md
    assert "Total: 10 (cfd: 10)." in text and "VECHI (> 90 de zile)" in text
    assert "| acțiuni | EUR | DE | 9 | -0.04300% |" in text  # 6 + ODD + CLOSE + NOFLOOR (ZERO e separat)
    assert "ODD.DE (acțiuni, EUR, DE): long -0.08600% față de mediana -0.04300%" in text
    assert "Swap 0 la long și la short (probabil instrumente neoferite sau închise): 1 — ZERO.DE" in text
    assert "„Close only” (doar închiderea pozițiilor existente): 1 — CLOSE.DE" in text
    assert "Acțiuni/ETF CFD fără minimul de spread (markup): 1 — NOFLOOR.DE" in text


def test_check_exit_code_only_for_structure_errors(profile_dir: Path, tmp_path: Path) -> None:
    assert check.main(["example", "--brokers-dir", str(profile_dir), "--max-age-days", "1"]) == check.OK
    bad = profile_dir / "example" / "instruments.csv"
    bad.write_text(bad.read_text(encoding="utf-8").replace("-0.00043,", "-0.0x,", 1), encoding="utf-8")
    assert check.main(["example", "--brokers-dir", str(profile_dir)]) == check.STRUCTURE_ERROR
    assert check.main(["lipsa", "--brokers-dir", str(profile_dir)]) == check.STRUCTURE_ERROR
