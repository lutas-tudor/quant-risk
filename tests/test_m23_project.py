"""Misiunea 23, etapa 4: metadatele proiectului — ``pyproject.toml`` (dependențe cu limite care admit versiunile fixate,
fără numba, configurarea ruff) și ``docs/THIRD_PARTY.md`` (fiecare dependență directă, la versiunea fixată; misiunea 33:
și fiecare pachet fixat, cu copyleft-ul semnalat)."""

from __future__ import annotations

import re
import tomllib

import repo_layout

ROOT = repo_layout.ROOT


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pins() -> dict[str, str]:
    out = {}
    for name in ("requirements-lock.txt", "requirements-dev.txt"):
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;#]+)", line)
            if m:
                out[_norm(m.group(1))] = m.group(2)
    return out


def _required() -> list[str]:
    names = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line.split("#", 1)[0])
        if m:
            names.append(_norm(m.group(1)))
    return names


def test_pyproject_dependencies_match_the_requirements_and_admit_the_pinned_versions() -> None:
    from packaging.requirements import Requirement

    import version

    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = meta["project"]
    assert project["version"] == version.__version__ and project["license"] == "MIT"
    assert project["requires-python"] == ">=3.12" and project["license-files"] == ["LICENSE"]
    assert "authors" not in project  # numele titularului: doar în LICENSE (decizia de publicare)
    deps = {_norm(Requirement(d).name): Requirement(d) for d in project["dependencies"]}
    assert set(_required()) <= set(deps), set(_required()) - set(deps)
    assert "numba" not in deps and "numba" not in (ROOT / "requirements-lock.txt").read_text(encoding="utf-8")
    pins = _pins()
    for name, req in deps.items():
        assert req.specifier, name  # fiecare dependență are limite
        assert pins[name] in req.specifier, (name, pins[name], str(req.specifier))
    for raw in project["optional-dependencies"]["dev"]:
        req = Requirement(raw)
        assert pins[_norm(req.name)] in req.specifier, raw
    assert meta["tool"]["uv"]["package"] is False  # nu e un pachet instalabil


def test_ruff_has_the_minimal_rule_set_and_only_the_intended_exceptions() -> None:
    ruff = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]
    assert ruff["line-length"] == 120 and ruff["target-version"] == "py312"
    assert set(ruff["lint"]["select"]) == {"E4", "E7", "E9", "F"}
    assert ruff["lint"]["per-file-ignores"] == {"app.py": ["E402"], "validation/predict.py": ["E402"]}
    assert "ruff==" in (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")


def test_the_third_party_licences_list_every_direct_dependency_at_its_pinned_version() -> None:
    body = (ROOT / "docs" / "THIRD_PARTY.md").read_text(encoding="utf-8")
    pins = _pins()
    rows = {_norm(m.group(1)): m.group(2) for m in re.finditer(r"^\| ([A-Za-z0-9._-]+) \| ([^ |]+)", body, re.M)}
    for name in [*_required(), "certifi", "pytest", "pyflakes", "psutil", "ruff"]:
        assert rows.get(name) == pins[name], (name, rows.get(name), pins[name])
    assert "not installed" not in body and "not stated in the metadata" not in body  # un mediu cu toate pachetele
    assert "uv.exe" in body and "Yahoo" in body and "synthetic" in body
    # misiunea 33: tabelul complet = fiecare pachet fixat (lock + unelte), cu versiunea lui
    every = body.split("## Every pinned package", 1)[1].split("\n## ", 1)[0]
    listed = {_norm(m.group(1)): m.group(2) for m in re.finditer(r"^\| ([A-Za-z0-9._-]+) \| ([^ |]+)", every, re.M)}
    listed.pop("package", None)  # rândul de antet al tabelului
    assert listed == pins, set(listed) ^ set(pins)
    # copyleft: niciun GPL / LGPL / AGPL (o licență nouă de acest fel cere decizia autorului)
    assert "No package is under a GPL, LGPL or AGPL licence." in body
    assert not re.search(r"\| copyleft \|", every)
