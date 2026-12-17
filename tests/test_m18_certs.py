"""Misiunea 18 — blocantul găsit pe pachetul pilot: cu „ț / ș / ă” în calea programului, nicio descărcare Yahoo.

curl_cffi (yfinance) dă lui libcurl calea certificatelor (``certifi.where()``) codată în codul ANSI al procesului
(cp1252): „ț” nu se poate coda → setarea CAINFO eșuează, yfinance răspunde „possibly delisted” și aplicația spune că
simbolul nu există. ``certs.ensure_ca_bundle`` pune în ``SSL_CERT_FILE`` o cale codabilă a aceluiași fișier.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import certs

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="defectul și corecția privesc doar Windows")

PEM = b"-----BEGIN CERTIFICATE-----\nMIIBfake\n-----END CERTIFICATE-----\n"


@pytest.fixture
def bad_certifi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Un certifi „instalat” într-un folder cu „ț”, codul procesului cp1252, nicio variabilă de certificate."""
    import certifi

    folder = tmp_path / "qr țară încercare" / "certifi"
    folder.mkdir(parents=True)
    pem = folder / "cacert.pem"
    pem.write_bytes(PEM)
    monkeypatch.setattr(certifi, "where", lambda: str(pem))
    monkeypatch.setattr(certs.locale, "getpreferredencoding", lambda do_setlocale=True: "cp1252")
    for var in certs.CERT_ENV_VARS:
        monkeypatch.setenv(var, "")  # monkeypatch reține starea inițială: SSL_CERT_FILE pus de test se șterge la final
        monkeypatch.delenv(var)
    return pem


def test_the_defect_the_certifi_path_with_t_comma_cannot_be_encoded(bad_certifi: Path) -> None:
    """Exact ce face curl_cffi pe Windows: ``value.encode(locale.getpreferredencoding(False), errors="strict")``."""
    with pytest.raises(UnicodeEncodeError):
        str(bad_certifi).encode("cp1252", errors="strict")
    assert not certs.encodable(str(bad_certifi))


def test_a_copy_in_an_ascii_folder_is_used_when_there_is_no_short_path(bad_certifi: Path, tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    ascii_dir = tmp_path / "ascii_dir"
    monkeypatch.setattr(certs, "short_path", lambda p: None)  # 8.3 dezactivat pe volum
    monkeypatch.setattr(certs, "copy_dirs", lambda: [ascii_dir])
    chosen = certs.ensure_ca_bundle()
    assert chosen is not None and os.environ["SSL_CERT_FILE"] == chosen
    assert certs.encodable(chosen, "cp1252") and Path(chosen).read_bytes() == PEM
    assert Path(chosen).parent == ascii_dir


def test_the_short_path_is_preferred_and_nothing_is_copied(bad_certifi: Path, tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    copied = tmp_path / "nu_trebuie"
    monkeypatch.setattr(certs, "copy_dirs", lambda: [copied])
    short = certs.short_path(str(bad_certifi))
    if not short or not certs.encodable(short, "cp1252"):
        pytest.skip("numele scurte 8.3 nu există pe acest volum")
    assert certs.ensure_ca_bundle() == short and os.environ["SSL_CERT_FILE"] == short
    assert not copied.exists()


def test_curl_cffi_takes_the_encodable_path(bad_certifi: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """curl_cffi citește întâi SSL_CERT_FILE (``_default_cacert``); calea primită se codează fără eroare."""
    curl = pytest.importorskip("curl_cffi.curl")
    monkeypatch.setattr(certs, "short_path", lambda p: None)
    monkeypatch.setattr(certs, "copy_dirs", lambda: [tmp_path / "ascii_dir"])
    monkeypatch.setattr(curl, "DEFAULT_CACERT", curl.DEFAULT_CACERT)  # restaurat după test
    chosen = certs.ensure_ca_bundle()
    assert curl._default_cacert() == chosen and curl.DEFAULT_CACERT == chosen
    chosen.encode("cp1252", errors="strict")


def test_utf8_mode_also_gets_an_ascii_path(bad_certifi: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Revizuirea M18: cu ``PYTHONUTF8=1`` calea cu „ț” se codează (UTF-8), deci verificarea „se poate coda” nu făcea
    nimic, iar libcurl tot nu putea deschide fișierul (curl 77) → nicio descărcare. Criteriul e acum „e ASCII”."""
    monkeypatch.setattr(certs.locale, "getpreferredencoding", lambda do_setlocale=True: "utf-8")
    monkeypatch.setattr(certs, "short_path", lambda p: None)
    monkeypatch.setattr(certs, "copy_dirs", lambda: [tmp_path / "ascii_dir"])
    assert certs.encodable(str(bad_certifi))  # în modul UTF-8 calea „se poate coda”…
    chosen = certs.ensure_ca_bundle()
    assert chosen is not None and chosen.isascii() and os.environ["SSL_CERT_FILE"] == chosen  # …dar primește una ASCII


def test_nothing_changes_for_a_plain_path_or_a_user_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import certifi

    pem = tmp_path / "plain" / "cacert.pem"
    pem.parent.mkdir()
    pem.write_bytes(PEM)
    monkeypatch.setattr(certifi, "where", lambda: str(pem))
    for var in certs.CERT_ENV_VARS:
        monkeypatch.setenv(var, "")  # monkeypatch reține starea inițială: SSL_CERT_FILE pus de test se șterge la final
        monkeypatch.delenv(var)
    assert certs.ensure_ca_bundle() is None and "SSL_CERT_FILE" not in os.environ
    monkeypatch.setattr(certifi, "where", lambda: str(tmp_path / "ț" / "cacert.pem"))
    monkeypatch.setenv("CURL_CA_BUNDLE", str(pem))  # setat de utilizator (ex. proxy de firmă): rămâne
    assert certs.ensure_ca_bundle() is None and "SSL_CERT_FILE" not in os.environ


def test_data_manager_applies_it_before_yfinance() -> None:
    src = (Path(__file__).resolve().parents[1] / "data_manager.py").read_text(encoding="utf-8")
    assert src.index("certs.ensure_ca_bundle()") < src.index("import yfinance")
