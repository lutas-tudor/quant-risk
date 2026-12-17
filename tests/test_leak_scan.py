"""Misiunea 23, etapa 1: scanerul de scurgeri (``tools/leak_scan.py``) — ce găsește, ce ignoră, ce mascheză.

Valorile „secrete” din teste sunt construite din bucăți la rulare: sursa acestui fișier e scanată și ea (exportul
public, CI-ul), deci nu are voie să conțină un token, o adresă sau un IBAN în clar.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tools import leak_scan as ls


def kinds(findings: list[ls.Finding]) -> set[str]:
    return {f.kind for f in findings}


def test_emails_are_found_masked_and_generic_ones_ignored() -> None:
    addr = "ana.pop" + "@" + "mail.ro"
    found = ls.scan_text("x.md", f"scrie la {addr} sau la test" + "@" + "example.com, noreply" + "@" + "anthropic.com")
    assert [f.kind for f in found] == ["email"]
    assert addr not in str(found[0]) and found[0].blocking


def test_user_folders_are_found_but_generic_examples_are_not() -> None:
    real = "C:" + "\\Users\\" + "Ana Pop" + "\\Documents\\x.csv"
    assert kinds(ls.scan_text("x.md", real)) == {"personal_path"}
    for generic in ("C:\\Users\\<user>\\x", "C:\\Users\\Public\\x", "/home/runner/work", "/Users/you/x"):
        assert not ls.scan_text("x.md", generic), generic


@pytest.mark.parametrize("path", [
    "/c/" + "Users/Zamfir/Documents/x",  # Git Bash
    "/mnt/c/" + "Users/Zamfir/x",  # WSL
    "c:" + "\\users\\zamfir\\x",  # litere mici
    "C:" + "\\Users\\Ștefan\\x",  # diacritice în numele utilizatorului
    "/home/" + "zamfir/proiect",
])
def test_user_folders_in_every_form_are_found(path: str) -> None:
    """Revizuirea M23: forma Git Bash / WSL, literele mici și numele cu diacritice scăpau."""
    assert kinds(ls.scan_text("x.md", f"vezi {path}")) == {"personal_path"}, path


def test_a_long_line_without_an_address_is_scanned_quickly() -> None:
    import time

    t0 = time.perf_counter()
    ls.scan_text("x.txt", "a" * 200_000)
    assert time.perf_counter() - t0 < 5  # partea locală limitată: fără timp pătratic


def test_personal_terms_match_whole_words_case_insensitively() -> None:
    found = ls.scan_text("x.md", "Scris de MARIAN, nu de marianne.", terms=["Marian"])
    assert len(found) == 1 and found[0].kind == "name_user" and "Marian" not in found[0].value


@pytest.mark.parametrize("token, kind", [
    ("AK" + "IA" + "ABCDEFGHIJKLMNOP", "aws_access_key"),
    ("gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8", "github_token"),
    ("xo" + "xb-" + "1234567890-abcdefghij", "slack_token"),
    ("sk" + "-ant-" + "abcdefghijklmnopqrstuvwx", "llm_api_key"),
    ("-----BEGIN " + "RSA PRIVATE KEY-----", "private_key"),
    ("https://" + "ana:parola123" + "@" + "host.ro/x", "url_credentials"),
    ('api_key = "' + "Zx9" + "Qw81mNb" + '"', "password_assignment"),
])
def test_known_secret_formats_are_found_and_never_printed(token: str, kind: str) -> None:
    found = [f for f in ls.scan_text("cfg.py", f"value: {token}") if f.kind == "secret"]
    assert found and found[0].detail == kind and found[0].blocking
    assert token not in str(found[0])


def test_dummy_assignments_are_not_secrets() -> None:
    for line in ('password = "<parola>"', 'token = "xxxxxx"', 'api_key = "changeme"', "password = '{secret}'"):
        assert not [f for f in ls.scan_text("a.py", line) if f.kind == "secret"], line


def test_valid_iban_card_and_phone_numbers_block_invalid_ones_do_not() -> None:
    iban = "GB82 " + "WEST 1234 5698 7654 32"  # exemplul standard (cifra de control validă)
    card = "4111 " + "1111 1111 1111"  # numărul de test Luhn
    assert ls.iban_valid(iban) and not ls.iban_valid(iban.replace("82", "83"))
    assert ls.luhn_valid(card) and not ls.luhn_valid(card[:-1] + "2")
    found = kinds(ls.scan_text("x.md", f"cont {iban}; card {card}; tel 07" + "12 345 678"))
    assert {"iban", "card_number", "phone"} <= found
    for tel in ("+40 " + "712 345 678", "(+40) " + "712345678", "021 " + "312 34 56"):
        assert "phone" in kinds(ls.scan_text("x.md", f"sună la {tel}")), tel
    # zecimalele lungi din tabelele de rezultate nu sunt carduri
    assert "card_number" not in kinds(ls.scan_text("x.csv", "0.1234567890123452,4111111111111111.5"))


def test_ip_addresses_skip_loopback_and_documentation_ranges() -> None:
    assert kinds(ls.scan_text("x.md", "server 10.0.0" + ".12")) == {"ip_address"}
    assert not ls.scan_text("x.md", "localhost 127.0.0.1, 0.0.0.0, doc 192.0.2.10, versiunea 1.2.3")
    assert not ls.scan_text("x.md", "ex. 192.0.2.10 și 198.51.100.7")


def test_high_entropy_strings_are_reviewed_and_hex_checksums_reported_separately() -> None:
    token = "q8Z" + "fT2kLm9Vx4Rb7Np" + "W3sY6uHc1Jd5Ge0"
    found = ls.scan_text("x.toml", f'key = {token}\nsha256 = "' + "ab" * 32 + '"')
    assert {"high_entropy", "checksum"} <= kinds(found)
    assert not any(f.blocking for f in found if f.kind in ("high_entropy", "checksum"))
    assert not ls.scan_text("x.py", "normalize_whitespace_in_long_identifier_names = 1")


def test_base64_images_inside_html_are_not_scanned_as_text() -> None:
    html = '<img src="data:image/png;base64,' + "iVBORw0KGgoAAAANSUhEUgAA" * 20 + '">'
    assert not ls.scan_text("r.html", html)


@pytest.mark.parametrize("path, kind", [
    ("brokers/xtb/instruments.csv", "personal_broker_data"),
    ("docs_sursa_m20/a.pdf", "broker_documents"),
    ("data/cache/AAPL.parquet", "market_data_cache"),
    ("data/journal.sqlite", "database"),
    ("instrument.toml", "personal_config"),
    ("brokers/x/platform.toml", "account_confirmation"),
    ("logs/quant_risk.log", "private_folder"),
    ("tools/debug.log", "log_file"),
    ("CLAUDE.md", "private_notes"),
    ("keys/id_rsa", "key_or_certificate"),
    (".env", "env_file"),
    ("dist/x.zip", "private_folder"),
])
def test_private_files_are_refused_by_path(path: str, kind: str) -> None:
    found = ls.scan_path(path)
    assert found and found[0].kind == kind and found[0].blocking


def test_template_files_images_and_price_tables_are_only_for_review() -> None:
    assert not ls.scan_path("brokers/_template/platform.toml")
    assert not ls.scan_path("instrument.example.toml")
    assert [f.kind for f in ls.scan_path("docs/img/app.png")] == ["image"]
    found = ls.scan_text("samples/X.csv", "Date,Open,High,Low,Close,Adj Close,Volume\n2020-01-02,1,1,1,1,1,1\n")
    assert [f.kind for f in found] == ["price_data"] and not found[0].blocking


def test_mask_never_returns_the_value() -> None:
    for value in ("abc", "abcdef", "C:" + "\\Users\\Ana Pop", "x" * 80):
        assert value not in ls.mask(value) or len(value) <= 2


def test_allowlist_needs_a_reason_and_marks_findings(tmp_path: Path) -> None:
    rule = tmp_path / "allow.toml"
    rule.write_text('[[allow]]\npath = "tests/test_x.py"\nkind = "personal_path"\nreason = "nume fictive"\n',
                    encoding="utf-8")
    allow = ls.load_allowlist(rule)
    path = "C:" + "\\Users\\" + "Ion Popescu" + "\\x"
    found = ls.apply_allowlist(ls.scan_text("tests/test_x.py", path) + ls.scan_text("other.py", path), allow)
    assert [(f.path, f.allowed, f.blocking) for f in found] == [("tests/test_x.py", "nume fictive", False),
                                                                ("other.py", "", True)]
    rule.write_text('[[allow]]\npath = "x"\nkind = "email"\nreason = " "\n', encoding="utf-8")
    with pytest.raises(ValueError):
        ls.load_allowlist(rule)


def test_tree_scan_skips_the_environment_and_reports_files(tmp_path: Path) -> None:
    root = tmp_path / "tree"  # tmp_path are și profilele copiate de conftest.py
    (root / ".venv").mkdir(parents=True)
    (root / ".venv" / "x.txt").write_text("scrie la a.b" + "@" + "mail.ro", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "a.md").write_text("contact: a.b" + "@" + "mail.ro\n", encoding="utf-8")
    (root / "x.pdf").write_bytes(b"%PDF-1.4")
    found = ls.scan_tree(root)
    assert {(f.path, f.kind) for f in found} == {("docs/a.md", "email"), ("x.pdf", "broker_documents")}


@pytest.mark.skipif(shutil.which("git") is None, reason="git lipsește")
def test_history_scan_finds_what_was_deleted_and_the_commit_identity(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    who = "Ana Pop"
    addr = "ana.pop" + "@" + "mail.ro"
    git("config", "user.name", who)
    git("config", "user.email", addr)
    (tmp_path / "a.md").write_text(f"contact {addr}\n", encoding="utf-8")
    git("add", "a.md")
    git("commit", "-q", "-m", "primul")
    (tmp_path / "a.md").write_text("fără contact\n", encoding="utf-8")
    git("commit", "-q", "-am", "al doilea")
    assert not [f for f in ls.scan_tree(tmp_path) if f.kind == "email"]
    history = ls.scan_history(tmp_path, terms=ls.personal_terms(tmp_path))
    assert any(f.kind == "email" and f.path.startswith("history:") and f.plain_path == "a.md" for f in history)
    # identitatea commit-urilor: o singură constatare „de verificat”, cu numărul lor (publică prin alegere)
    ids = [f for f in history if f.kind == "git_identity"]
    assert len(ids) == 1 and "2 commits" in ids[0].detail and not ids[0].blocking
    assert all(addr not in str(f) and who not in str(f) for f in history)


def test_public_strings_are_only_the_copyright_line_and_the_feedback_channel(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    addr = "contact.proiect" + "@" + "mail.ro"
    (root / "LICENSE").write_text("MIT License\n\nCopyright (c) 2026 Ana Pop\n", encoding="utf-8")
    (root / "about.py").write_text(f'FEEDBACK_CHANNEL = "{addr}"\n', encoding="utf-8")
    (root / "GHID.md").write_text(f"Trimite la {addr}.\nAltă adresă: b.c" + "@" + "mail.ro\n", encoding="utf-8")
    public = ls.public_strings(root)
    assert public == ["Copyright (c) 2026 Ana Pop", addr]
    found = ls.scan_tree(root, terms=["Ana"], allowed=public)
    # adresa publică dispare peste tot; cealaltă adresă rămâne; numele e permis doar în rândul de copyright
    assert [(f.path, f.kind) for f in found] == [("GHID.md", "email")]
    assert {(f.path, f.kind) for f in ls.scan_tree(root, terms=["Ana"])} >= {("LICENSE", "name_user"),
                                                                            ("about.py", "email")}


def test_office_documents_and_png_metadata_are_checked() -> None:
    import struct
    import zlib

    assert ls.scan_path("docs/costuri.xlsx")[0].kind == "office_document"

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"tEXt", b"Author\0" + b"Ana Pop") + chunk(b"IEND", b"")
    found = ls.scan_blob("docs/img/x.png", png, ["Ana"], ())
    assert {"image", "image_metadata", "name_user"} <= kinds(found)
    clean = b"\x89PNG\r\n\x1a\n" + chunk(b"IEND", b"")
    assert kinds(ls.scan_blob("docs/img/y.png", clean, ["Ana"], ())) == {"image"}


@pytest.mark.skipif(shutil.which("git") is None, reason="git lipsește")
def test_history_sees_every_path_and_the_annotated_tags(tmp_path: Path) -> None:
    """Revizuirea M23: un fișier privat cu același conținut ca altul (ex. gol) și autorul unui tag adnotat scăpau."""
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Robot")
    git("config", "user.email", "robot" + "@" + "example.com")
    (tmp_path / "gol.txt").write_text("", encoding="utf-8")
    (tmp_path / "instrument.toml").write_text("", encoding="utf-8")  # același blob ca gol.txt
    git("add", "-A")
    git("commit", "-q", "-m", "primul")
    addr = "zamfir.fictiv" + "@" + "mailfictiv.ro"
    subprocess.run(["git", "-c", "user.name=Zamfir Fictiv", "-c", f"user.email={addr}", "tag", "-a", "v1",
                    "-m", f"versiunea 1, scrisă de Zamfir ({addr})"], cwd=tmp_path, check=True, capture_output=True)
    terms = ls.personal_terms(tmp_path)
    assert "Zamfir" in terms  # autorul tag-ului devine termen personal
    history = ls.scan_history(tmp_path, terms=terms)
    assert any(f.kind == "personal_config" and f.plain_path == "instrument.toml" for f in history)
    assert any(f.path == "tag:v1" and f.kind == "email" for f in history)  # mesajul tag-ului
    assert any(f.path == "tag:v1" and f.kind == "name_user" for f in history)
    assert len([f for f in history if f.kind == "git_identity"]) == 2  # Robot (commit) + Zamfir (tag)


def test_cli_exit_code_and_json(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "ok.md").write_text("nimic\n", encoding="utf-8")
    out = tmp_path / "r.json"
    assert ls.main([str(root), "--quiet", "--no-history-terms", "--allowlist", "", "--json", str(out)]) == 0
    assert out.is_file()
    (root / "bad.md").write_text("contact a.b" + "@" + "mail.ro\n", encoding="utf-8")
    assert ls.main([str(root), "--quiet", "--no-history-terms", "--allowlist", ""]) == 1
