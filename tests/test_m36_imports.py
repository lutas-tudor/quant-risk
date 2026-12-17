"""Misiunea 36 (E5): D3 / D4 / D5 din auditul M34 — importurile CSV acceptau fără semnal date citite greșit.

D3: ``CsvProvider`` cu ``utc=True`` muta datele cu decalaj pozitiv (``+01:00``) cu o zi înapoi: luni → duminică,
~20% bare „în weekend”, seria luată drept „pe calendar” (365 de bare pe an în loc de 252). Reparația: data LOCALĂ a
rândului (decalajul scos înaintea conversiei); datele fără fus se citesc exact ca înainte.
D4: un rând din import scris în forma Yahoo (``AAPL``) și rândul presetului (``AAPL.US``) nu se îmbinau; presetul
câștiga în index, deci valorile importului erau ignorate fără mesaj. Reparația: după potrivirea de azi (același nume),
îmbinarea după forma Yahoo.
D5: ``generic_csv.to_number`` cu zecimala „.” lua „0,05%” drept 5% (virgula ștearsă). Reparația: separatorul celălalt
e acceptat doar ca grupare corectă de mii; altfel un mesaj clar, cu rândul și coloana.
Valori și simboluri inventate.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest

import broker
import repo_layout
from brokers.importers import generic_csv
from data_manager import CsvProvider
from pipeline import periods_per_year_for

ROOT = Path(__file__).resolve().parents[1]
HEADER = "Date,Open,High,Low,Close,Adj Close,Volume"


def _write(folder: Path, name: str, dates: list[str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    rows = [HEADER] + [f"{d},10,11,9,10,10,1000" for d in dates]
    (folder / f"{name}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return folder


# --------------------------------------------------------------------------- #
# D3 — fusul orar din CSV
# --------------------------------------------------------------------------- #
def test_d3_positive_offset_keeps_the_local_date(tmp_path: Path) -> None:
    days = pd.bdate_range("2025-01-06", periods=400)
    folder = _write(tmp_path, "TZ.XX", [f"{d:%Y-%m-%d} 00:00:00+01:00" for d in days])
    df = CsvProvider(folder).fetch("TZ.XX", None, None, "1d")
    assert list(df.index) == list(days)  # luni rămâne luni
    assert int((df.index.dayofweek >= 5).sum()) == 0
    assert periods_per_year_for("TZ.XX", "1d", None, df) == 252


def test_d3_mixed_daylight_saving_offsets_and_utc(tmp_path: Path) -> None:
    days = pd.bdate_range("2025-03-24", periods=10)  # trecerea la ora de vară: +01:00 → +02:00
    texts = [f"{d:%Y-%m-%d} 00:00:00{'+01:00' if d < pd.Timestamp('2025-03-31') else '+02:00'}" for d in days]
    df = CsvProvider(_write(tmp_path / "a", "DST.XX", texts)).fetch("DST.XX", None, None, "1d")
    assert list(df.index) == list(days)
    utc = CsvProvider(_write(tmp_path / "b", "UTC.XX", [f"{d:%Y-%m-%d}T00:00:00Z" for d in days]))
    assert list(utc.fetch("UTC.XX", None, None, "1d").index) == list(days)
    neg = CsvProvider(_write(tmp_path / "c", "NY.XX", [f"{d:%Y-%m-%d} 00:00:00-05:00" for d in days]))
    assert list(neg.fetch("NY.XX", None, None, "1d").index) == list(days)


def test_d3_dates_without_a_time_zone_read_exactly_as_before(tmp_path: Path) -> None:
    """Fișierele fără fus (``samples/DEMO.DE.csv``, exporturile obișnuite): exact ce dădea citirea veche."""
    sample = ROOT / "samples"
    df = CsvProvider(sample).fetch("DEMO.DE", None, None, "1d")
    raw = pd.read_csv(sample / "DEMO.DE.csv")
    col = next(c for c in raw.columns if c.strip().lower() == "date")
    old = pd.DatetimeIndex(pd.to_datetime(raw[col], errors="coerce", utc=True).dt.tz_localize(None))
    assert list(df.index) == list(old[old.notna()])
    folder = _write(tmp_path, "NAIVE.XX", ["2025-01-06 00:00:00", "2025-01-07 00:00:00", "2025-01-08 15:30:00"])
    naive = CsvProvider(folder).fetch("NAIVE.XX", None, None, "1d")
    assert [str(d) for d in naive.index] == ["2025-01-06 00:00:00", "2025-01-07 00:00:00", "2025-01-08 15:30:00"]


def test_d3_dividend_csv_keeps_the_local_date(tmp_path: Path) -> None:
    _write(tmp_path, "DIV.XX", ["2025-01-06 00:00:00+01:00"])
    (tmp_path / "DIV.XX_dividends.csv").write_text("Date,Dividends\n2025-03-03 00:00:00+01:00,0.5\n",
                                                   encoding="utf-8")
    series = CsvProvider(tmp_path).fetch_dividends("DIV.XX")
    assert series is not None and [f"{d:%Y-%m-%d %a}" for d in series.index] == ["2025-03-03 Mon"]


# --------------------------------------------------------------------------- #
# D5 — virgula ambiguă la importul CSV generic
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text", ["0,05%", "0,5%", "1.000,5", "12,50", "0,250"])
def test_d5_a_comma_that_is_not_a_thousands_group_is_refused_with_dot_decimals(text: str) -> None:
    with pytest.raises(ValueError):
        generic_csv.to_number(text, ".")


@pytest.mark.parametrize("text", ["0.05%", "1,000.5", "0.5", "12.50.1"])
def test_d5_a_dot_that_is_not_a_thousands_group_is_refused_with_comma_decimals(text: str) -> None:
    with pytest.raises(ValueError):
        generic_csv.to_number(text, ",")


@pytest.mark.parametrize(("text", "decimal", "value"), [
    ("0.35%", ".", 0.35), ("-0.01234%", ".", -0.01234), ("1,000.5", ".", 1000.5), ("1,234,567", ".", 1234567.0),
    ("1,000", ".", 1000.0), ("45 EUR", ".", 45.0), ("0,35%", ",", 0.35), ("1 000,5", ",", 1000.5),
    ("1.000,5", ",", 1000.5), ("1.234.567", ",", 1234567.0), ("", ".", None), ("—", ",", None),
])
def test_d5_valid_numbers_are_read_as_before(text: str, decimal: str, value: float | None) -> None:
    assert generic_csv.to_number(text, decimal) == value


def test_d5_the_problem_names_the_row_the_column_and_the_separator() -> None:
    mapping = generic_csv.ColumnMapping(
        source={}, constants={"kind": "cfd"},
        columns=(generic_csv.ColumnRule("symbol", "Ticker"), generic_csv.ColumnRule("spread_floor_pct", "Spread",
                                                                                     unit="percent")))
    frame = pd.DataFrame({"Ticker": ["EXEMPLU1.XX", "EXEMPLU2.XX"], "Spread": ["0.05", "0,05"]})
    rows, problems = generic_csv.convert(frame, mapping)
    assert [r["symbol"] for r in rows] == ["EXEMPLU1.XX"]
    assert len(problems) == 1 and "3" in problems[0] and "Spread" in problems[0] and "decimal" in problems[0]


# --------------------------------------------------------------------------- #
# D4 — rândul importului în forma Yahoo față de rândul presetului
# --------------------------------------------------------------------------- #
def test_d4_import_row_in_yahoo_form_merges_with_the_preset_row() -> None:
    base = [{"symbol": "EXEMPLU4.US", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0002",
             "min_trade_value": "40"}]
    top = [{"symbol": "EXEMPLU4", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0009",
            "min_trade_value": ""}]
    rows, meta = broker.merge_instrument_rows(base, top)
    assert len(rows) == 1
    assert rows[0]["swap_long_daily_pct"] == "-0.0009" and rows[0]["min_trade_value"] == "40"
    assert meta[("EXEMPLU4", "cfd")] == ("import", ("min_trade_value",))


def test_d4_same_name_merge_and_rows_without_yahoo_form_are_unchanged() -> None:
    base = [{"symbol": "EXEMPLU5.US", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0002"},
            {"symbol": "EXGOLD", "kind": "cfd", "category": "mărfuri", "swap_long_daily_pct": "-0.0003"},
            {"symbol": "EXGOLD.US", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0004"}]
    top = [{"symbol": "EXEMPLU5.US", "kind": "cfd", "category": "acțiuni", "swap_long_daily_pct": "-0.0008"},
           {"symbol": "EXGOLD", "kind": "cfd", "category": "mărfuri", "swap_long_daily_pct": "-0.0006"}]
    rows, meta = broker.merge_instrument_rows(base, top)
    assert [(r["symbol"], r["swap_long_daily_pct"]) for r in rows] == [
        ("EXEMPLU5.US", "-0.0008"), ("EXGOLD", "-0.0006"), ("EXGOLD.US", "-0.0004")]
    assert meta[("EXGOLD.US", "cfd")] == ("preset", ())


def test_d4_lookup_uses_the_import_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    example = repo_layout.public_doc("docs/examples/preset_example")
    adapters = tmp_path / "adapters"
    preset = adapters / "exemplu" / broker.PRESET_DIRNAME
    shutil.copytree(example, preset, ignore=shutil.ignore_patterns("README.md"))
    lines = (preset / "instruments.csv").read_text(encoding="utf-8").splitlines()
    cols = lines[0].split(",")
    first = dict(zip(cols, lines[1].split(",")))
    lines.append(",".join({**first, "symbol": "EXEMPLU4.US"}.get(c, "") for c in cols))
    (preset / "instruments.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(broker, "ADAPTERS_DIR", adapters)
    monkeypatch.delenv(broker.PRESET_ENV, raising=False)
    own = tmp_path / "brokers" / "exemplu"
    own.mkdir(parents=True)
    (own / "profile.toml").write_text(
        '[profile]\nname = "exemplu"\ndisplay_name = "EXEMPLU broker (invented example)"\naccount_currency = "EUR"\n'
        'valid_from = 2026-06-01\n', encoding="utf-8")
    cells = {"symbol": "EXEMPLU4", "kind": "cfd", "currency": "EUR", "category": "acțiuni",
             "swap_long_daily_pct": "-0.0009"}
    (own / "instruments.csv").write_text(",".join(broker.INSTRUMENT_COLUMNS) + "\n"
                                         + ",".join(cells.get(c, "") for c in broker.INSTRUMENT_COLUMNS) + "\n",
                                         encoding="utf-8")
    profile = broker.load_broker("exemplu", tmp_path / "brokers")
    for symbol in ("EXEMPLU4", "EXEMPLU4.US"):
        spec = profile.lookup(symbol, "cfd")
        assert spec is not None and spec.layer == "import", symbol
        assert spec.swap_long_daily_pct == -0.0009, symbol  # valoarea importului, nu a presetului
