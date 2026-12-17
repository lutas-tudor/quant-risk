"""Misiunea 6, etapa 3.1: pachetul de feedback — versiuni, rulări, erori; fără sume, căi absolute sau simboluri."""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import review_pack  # noqa: E402

NOW = datetime(2026, 10, 26, 12, 0)
#: o cale absolută fictivă, compusă din bucăți (sursa testului nu trebuie să conțină una literală)
ABS = "C:" + "\\Users\\Ion\\Documente\\date"


def _setup(tmp_path: Path) -> dict[str, Path]:
    data, runs, logs = tmp_path / "data", tmp_path / "runs", tmp_path / "logs"
    data.mkdir()
    with sqlite3.connect(data / "journal.sqlite") as con:
        con.execute("CREATE TABLE analyses (symbol TEXT)")
        con.execute("INSERT INTO analyses VALUES ('ZEPH')")  # simbol din jurnal, fără sufix
    with sqlite3.connect(data / "watchlist.sqlite") as con:
        con.execute("CREATE TABLE items (symbol TEXT)")
        con.execute("INSERT INTO items VALUES ('QWX.DE')")
    run = runs / "20261025_101500_ZEPH_abcd1234"
    run.mkdir(parents=True)
    (run / "prompt.txt").write_text(
        "## AVERTISMENTE (citește înainte de cifre)\n"
        "- [înșală] A1. Capital: 25 000 EUR, risc 1%; ZEPH are dividende.\n"
        "\n## ANTET (ce s-a simulat și cu ce)\n"
        "- Instrument: CFD [date]\n- Preț de start S0: 84.67 EUR (intrare la piață) [date]\n"
        f"- Raport: {ABS}\\ZEPH.html\n- Derivă: zero [presupus]\n\n## FAPTE\n- nimic de aici\n", encoding="utf-8")
    (runs / "index.csv").write_text("timestamp,symbol\n20261025_101500,ZEPH\n", encoding="utf-8")
    logs.mkdir()
    log = logs / "quant_risk.log"
    log.write_text("2026-10-25 10:15:00 INFO x: ignorat\n"
                   f"2026-10-25 10:15:01 ERROR analyze: Nu pot descărca QWX.DE în {ABS}; scrie la ion" "@" "mail.ro\n"
                   "2026-10-25 10:15:02 WARNING services: AAPL.US: sold 1 234,50 EUR\n", encoding="utf-8")
    return {"data": data, "runs": runs, "log": log, "brokers": tmp_path / "brokers"}


def test_pack_has_versions_runs_errors_and_no_personal_data(tmp_path: Path) -> None:
    d = _setup(tmp_path)
    text = review_pack.build_pack(d["data"], d["runs"], d["log"], d["brokers"], tmp_path / "instrument.toml", NOW)
    for title in ("## Versiuni", "## Configurație", "## Ultimele rulări", "## Erori și avertismente",
                  "## Note de la tester"):
        assert title in text
    assert "versiunea modelelor" in text and "Python " in text and "Instrument: CFD" in text
    assert "Derivă: zero" in text and "nimic de aici" not in text and "ignorat" not in text
    assert "ERROR analyze: Nu pot descărca <simbol>" in text and "A1." in text
    for secret in ("ZEPH", "QWX", "AAPL", "84.67", "25 000", "1 234", "Ion", "Users", "mail.ro"):
        assert secret not in text, secret
    assert "<sumă>" in text and "<cale>" in text and "<email>" in text


def test_cli_shows_the_content_before_saving(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    d = _setup(tmp_path)
    out = tmp_path / "feedback"
    args = ["--data-dir", str(d["data"]), "--runs-dir", str(d["runs"]), "--log-file", str(d["log"]),
            "--out-dir", str(out)]
    asked: list[str] = []
    assert review_pack.main(args, read=lambda q: asked.append(q) or "n") == 0
    shown = capsys.readouterr().out
    assert "## Versiuni" in shown and asked and "Nu am salvat nimic" in shown and not out.exists()
    assert review_pack.main(args, read=lambda q: "d") == 0
    saved = list(out.glob("feedback_*.md"))
    assert len(saved) == 1 and "## Note de la tester" in saved[0].read_text(encoding="utf-8")


def test_empty_installation_still_produces_a_pack(tmp_path: Path) -> None:
    text = review_pack.build_pack(tmp_path / "nimic", tmp_path / "fara-rulari", tmp_path / "x.log",
                                  tmp_path / "b", tmp_path / "i.toml", NOW)
    assert "Nicio rulare arhivată" in text and "nu există încă" in text


def test_file_log_gets_warnings_while_the_console_keeps_its_threshold(tmp_path: Path) -> None:
    import io
    import logging

    import console

    root = logging.getLogger()
    old_level, old_handlers = root.level, list(root.handlers)
    stream = logging.StreamHandler(io.StringIO())
    root.handlers = [stream]
    root.setLevel(logging.ERROR)  # ca scan.py: în consolă doar erorile
    try:
        path = console.setup_file_log(tmp_path)
        logging.getLogger("x").warning("avertisment de test")
        assert path is not None and "WARNING x: avertisment de test" in path.read_text(encoding="utf-8")
        assert stream.stream.getvalue() == ""
        assert console.setup_file_log(tmp_path / "alt") == path  # o singură dată pe proces
    finally:
        for h in root.handlers:
            if h not in old_handlers and h is not stream:
                h.close()
        root.handlers = old_handlers
        root.setLevel(old_level)
