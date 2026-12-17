"""Misiunea 7, etapa 2: mesaje în limbaj simplu, validarea intrărilor, jurnal fără date personale, limite de timp."""

from __future__ import annotations

import io
import logging
import sqlite3
import time
import tomllib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import console
import sanitize
from broker import BrokerError
from data_manager import DataManager, DataManagerConfig, ProviderError, SymbolNotFoundError
from errors import friendly
from input_checks import check_capital, check_fraction, check_levels, check_percent

#: căi și adrese fictive, compuse din bucăți (sursa testului nu trebuie prinsă de verificarea pachetului)
ABS = "C:" + "\\Users\\Ion\\Documente\\date.csv"


# --------------------------------------------------------------------------- #
# 2.1 — mesaje în limbaj simplu
# --------------------------------------------------------------------------- #
def _toml_error() -> tomllib.TOMLDecodeError:
    try:
        tomllib.loads("a = = 1")
    except tomllib.TOMLDecodeError as exc:
        return exc
    raise AssertionError


def _caused(exc: BaseException, cause: BaseException) -> BaseException:
    exc.__cause__ = cause
    return exc


@pytest.mark.parametrize("exc, kind", [
    (_caused(ProviderError("SAP.DE: yfinance a eșuat"), ConnectionError("Failed to establish a new connection")),
     "retea"),
    (ProviderError("yahoo: Max retries exceeded with url"), "retea"),
    (SymbolNotFoundError("XYZ.DE: nu există"), "simbol"),
    (BrokerError("profile.toml", ["lipsește [profile] account_currency"]), "profil"),
    (ValueError("stop trebuie să fie sub țintă"), "valoare"),
    (_toml_error(), "configurare"),
    (PermissionError(13, "Permission denied"), "permisiuni"),
    (sqlite3.OperationalError("attempt to write a readonly database"), "permisiuni"),
    (RuntimeError("ceva"), "necunoscut"),
])
def test_every_error_becomes_a_plain_message_with_an_action(exc: BaseException, kind: str) -> None:
    f = friendly(exc)
    assert f.kind == kind
    assert f.title and f.action and "Traceback" not in f.text() and 'File "' not in f.text()


# --------------------------------------------------------------------------- #
# 2.2 — validarea intrărilor
# --------------------------------------------------------------------------- #
def test_levels_validation_messages() -> None:
    assert check_levels(100, 120, 90) == []
    [stop] = check_levels(100, 120, 105)
    assert "SUB intrare" in stop and "long" in stop
    [target] = check_levels(100, 95, 90)
    assert "PESTE intrare" in target
    assert any("peste stop" in m for m in check_levels(None, 90, 95))
    assert "prețul curent" in check_levels(None, 120, 130, price=110)[0]  # fără intrare: față de prețul curent
    assert "pozitiv" in check_levels(-1, 120, 90)[0]


def test_capital_and_percent_validation() -> None:
    assert check_capital(None) == [] and check_capital(5000) == []
    assert "mai mare decât 0" in check_capital(0)[0]
    assert check_percent(2, "Risc") == [] and check_percent(0, "Risc") == [] and check_percent(100, "Risc") == []
    assert "între 0 și 100" in check_percent(150, "Risc")[0] and check_percent(-1, "Risc")
    assert check_fraction(0.02, "Risc") == [] and "între 0 și 1" in check_fraction(2, "Risc")[0]


# --------------------------------------------------------------------------- #
# 2.3 — jurnalul programului fără sume, simboluri din jurnal sau căi absolute
# --------------------------------------------------------------------------- #
def test_log_file_has_no_amounts_symbols_or_paths(tmp_path: Path) -> None:
    root = logging.getLogger()
    old_level, old_handlers = root.level, list(root.handlers)
    root.handlers = [logging.StreamHandler(io.StringIO())]
    try:
        sanitize.register_symbols(["ZEPHX"])  # un simbol din jurnal, fără sufix
        path = console.setup_file_log(tmp_path)
        log = logging.getLogger("services")
        log.warning("analiza elementului ZEPHX: capital 25 000 EUR, sold 1 234,50 EUR, fișier %s", ABS)
        log.error("SAP.DE: yfinance a eșuat; scrie la ion" + "@" + "mail.ro")
        try:
            raise ValueError(f"nu pot citi {ABS} pentru ZEPHX la prețul 84.67 EUR")
        except ValueError:
            log.exception("eroare neașteptată")
        text = path.read_text(encoding="utf-8")
    finally:
        for h in root.handlers:
            h.close()
        root.handlers = old_handlers
        root.setLevel(old_level)
    for secret in ("ZEPHX", "SAP.DE", "25 000", "1 234", "84.67", "Ion", "Documente", "mail.ro", "Users"):
        assert secret not in text, secret
    assert "<simbol>" in text and "<sumă>" in text and "<cale>" in text and "Traceback" in text


# --------------------------------------------------------------------------- #
# 2.4 — limite de timp pentru descărcări
# --------------------------------------------------------------------------- #
class SlowProvider:
    name = "lent"

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.calls = 0

    def fetch(self, symbol, start, end, interval):  # type: ignore[no-untyped-def]
        self.calls += 1
        if self.calls > 1:
            time.sleep(self.delay)
        idx = pd.bdate_range("2023-01-02", periods=300)
        c = 100 * np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, len(idx))))
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Adj Close": c, "Volume": 1e6}, index=idx)
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def test_a_slow_source_is_cut_off_and_the_cache_is_used(tmp_path: Path) -> None:
    provider = SlowProvider(delay=10.0)
    cfg = DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=0.5, max_age_hours=0)
    dm = DataManager(cfg, [provider])
    first = dm.load("X")  # prima descărcare: rapidă
    started = time.perf_counter()
    again = dm.load("X")  # cache expirat → actualizare; sursa „blocată” e oprită după 0,5 s, se folosește cache-ul
    assert time.perf_counter() - started < 9  # sub cele 10 s ale sursei lente (marjă pentru un calculator încărcat)
    assert len(again.frame) == len(first.frame) and again.warning and "0,5 s" in again.warning


def test_a_slow_source_without_cache_gives_a_clear_error(tmp_path: Path) -> None:
    provider = SlowProvider(delay=10.0)
    provider.calls = 1  # deja „lent” de la prima cerere
    dm = DataManager(DataManagerConfig(cache_dir=tmp_path / "c", fetch_deadline_seconds=0.5), [provider])
    started = time.perf_counter()
    with pytest.raises(ProviderError, match="nu a răspuns în 0.5 s"):
        dm.load("X")
    assert time.perf_counter() - started < 9  # sub cele 10 s ale sursei lente
    assert friendly(ProviderError("lent: nu a răspuns în 0.5 s")).kind == "retea"


def test_cli_rejects_wrong_inputs_with_clear_messages(capsys: pytest.CaptureFixture[str]) -> None:
    import analyze

    cases = [
        (["--entry", "100", "--target", "95", "--stop", "90"], "PESTE intrare"),
        (["--entry", "100", "--target", "120", "--stop", "105"], "SUB intrare"),
        (["--entry", "100", "--target", "120", "--stop", "90", "--capital", "0"], "mai mare decât 0"),
        (["--entry", "100", "--target", "120", "--stop", "90", "--allocation-pct", "150"], "între 0 și 1"),
        (["--entry", "100", "--target", "120", "--stop", "90", "--risk", "5"], "între 0 și 1"),
    ]
    for extra, expected in cases:
        assert analyze.main(["SAP.DE", "--no-journal", "--no-clipboard", *extra]) == 1
        err = capsys.readouterr().err
        assert expected in err and "Traceback" not in err, (extra, err)


def test_registered_symbols_do_not_hide_ordinary_words() -> None:
    clean = sanitize.Sanitizer(["TEST.US", "TEST", "SAP"])
    assert clean("avertisment de test pentru sapă") == "avertisment de test pentru sapă"
    assert clean("TEST.US și SAP au eșuat") == "<simbol> și <simbol> au eșuat"
