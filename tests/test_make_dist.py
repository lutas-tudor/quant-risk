"""Misiunea 6, etapa 2.5: pachetul pentru testeri nu conține date personale sau date de broker reale."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import make_dist  # noqa: E402


def test_scan_finds_emails_home_paths_and_names() -> None:
    # date fictive compuse din bucăți: sursa testului nu trebuie să fie prinsă de verificarea repo-ului
    text = ("cale C:\\" + "Users\\Ana Pop\\Documents\\x și /ho" + "me/ana/date\n"
            "scrie la ana.pop" + "@" + "mail.ro; exemplu fictiv test" + "@example.com\n"
            "Ana a rulat; banana nu e un nume\n"
            "C:\\Users\\Public e generic")
    found = make_dist.scan_text("f.md", text, ["Ana"])
    kinds = [(f.line, f.kind) for f in found]
    assert (1, "personal_path") in kinds and kinds.count((1, "personal_path")) == 2
    assert (2, "email") in kinds and not any("example.com" in f.text for f in found)
    assert (3, "name_user") in kinds and kinds.count((3, "name_user")) == 1  # „banana” nu se numără
    assert not any(f.line == 4 for f in found)


def test_broker_data_outside_template_and_example_is_refused() -> None:
    files = {"brokers/xtb/instruments.csv": b"x", "brokers/_template/profile.toml": b"[profile]",
             "brokers/example/profile.toml": b"x", "brokers/importers/xtb_pdf.py": b"x", "brokers/check.py": b"x",
             "PROGRESS.md": b"Ana", "README.md": b"ok"}
    keep, findings, removed = make_dist.check(files, ["Ana"])
    assert "brokers/xtb/instruments.csv" not in keep and any(f.kind == "broker" for f in findings)
    assert "PROGRESS.md" not in keep and any("fișier de dezvoltare" in r for r in removed)  # scos, nu scanat
    assert {"brokers/_template/profile.toml", "brokers/example/profile.toml", "brokers/importers/xtb_pdf.py",
            "brokers/check.py", "README.md"} <= set(keep)


def test_pdfs_are_refused_and_the_xtb_preset_ships() -> None:
    """Misiunea 20: presetul XTB (valorile retranscrise) pleacă în pachet; niciun PDF — nici documentele XTB din
    ``docs_sursa_m20/``, nici altele; unealta care face presetul rămâne de dezvoltare."""
    files = {"docs_sursa_m20/document.pdf": b"%PDF-1.7", "docs/manual.PDF": b"%PDF-1.4",
             "brokers/adapters/xtb/preset_ro/profile.toml": b"[profile]",
             "brokers/adapters/xtb/preset_ro/instruments.csv": b"symbol", "tools/preset/extract.py": b"x"}
    keep, findings, removed = make_dist.check(files, [])
    assert sorted(f.path for f in findings if f.kind == "pdf") == ["docs/manual.PDF", "docs_sursa_m20/document.pdf"]
    assert set(keep) == {"brokers/adapters/xtb/preset_ro/profile.toml", "brokers/adapters/xtb/preset_ro/instruments.csv"}
    assert any(r.startswith("tools/preset/extract.py") for r in removed)


@pytest.mark.skipif(shutil.which("git") is None or not (make_dist.ROOT / ".git").exists(),
                    reason="git lipsește sau folderul nu e un repo (pachetul unui tester)")
def test_the_committed_repo_has_no_personal_data() -> None:
    keep, findings, _ = make_dist.check(make_dist.archive_files("HEAD"), make_dist.personal_terms())
    assert "README.md" in keep and "install.bat" in keep
    assert not findings, "\n".join(map(str, findings))


# --------------------------------------------------------------------------- #
# Misiunea 7, 4.4: numele beta, testele lente scoase, zip-ul scris verificat din nou
# --------------------------------------------------------------------------- #
def test_tests_and_dev_tools_stay_out_of_the_package() -> None:
    """Misiunea 17 (A13-35): testele (unele citesc fișiere din afara pachetului sau cer pytest), suita rapidă,
    cerințele de dezvoltare și uneltele de dezvoltare nu pleacă la testeri; exemplele de date rămân."""
    for path in ("tests/test_i18n.py", "tests/data/plain/cfd_stop_ro.txt", "pytest.ini", "run_fast_tests.bat",
                 "requirements-dev.txt", "tools/bench.py", "tools/make_dist.py", "tools/snapshot_run.py"):
        assert make_dist.allowed_path(path) is not None and make_dist.allowed_path(path)[0] == "dev", path
    for path in ("tools/installer.py", "tools/health_check.py", "tools/review_pack.py", "tools/prune_runs.py",
                 "samples/DEMO.DE.csv", "samples/other_broker/mapping.toml", "brokers/adapters/xtb/labels.toml",
                 "requirements-lock.txt", "app.py"):
        assert make_dist.allowed_path(path) is None, path
    assert not hasattr(make_dist, "without_slow_tests") and not hasattr(make_dist, "strip_slow_tests")


def test_beta_name_and_written_zip_is_checked_again(tmp_path: Path) -> None:
    import zipfile

    assert make_dist.dist_name() == "quant_risk_beta_0.9.5"
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("quant_risk/README.md", "ok")
        z.writestr("quant_risk/brokers/xtb/instruments.csv", "real")
        z.writestr("quant_risk/notes.md", "cale C:\\" + "Users\\Ana\\x")
    found = make_dist.verify_zip(bad, [])
    assert any(f.kind == "broker" for f in found) and any(f.kind == "personal_path" for f in found)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_validation_folder_stays_out_and_broker_data_is_refused_in_every_language(lang: str) -> None:
    """Misiunea 9: ``validation/`` nu pleacă la testeri; datele unui broker real fac pachetul să fie REFUZAT și în
    engleză (înainte, refuzul se recunoștea după textul românesc „REFUZAT”)."""
    import i18n

    files = {"README.md": b"ok", "validation/PREREGISTRATION.md": b"x", "validation/run_smoke.py": b"x",
             "brokers/xtb/profile.toml": b"x", "brokers/example/profile.toml": b"x"}
    with i18n.using(lang):
        keep, findings, removed = make_dist.check(files, [])
    assert set(keep) == {"README.md", "brokers/example/profile.toml"}
    assert [(f.path, f.kind) for f in findings] == [("brokers/xtb/profile.toml", "broker")]
    assert sum(r.startswith("validation/") for r in removed) == 2
