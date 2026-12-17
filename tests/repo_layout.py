"""Așezarea repo-ului văzută de teste (misiunea 23): repo-ul privat sau exportul public (``tools/make_public.py``).

Exportul public NU conține:
- presetul XTB (``brokers/adapters/xtb/preset_ro/``: valori retranscrise din documentele XTB, exclus prin decizie):
  testele care îl citesc se sar acolo cu :data:`PRESET_REASON` (:data:`needs_preset`);
- ghidul pilotului (``README.md`` românesc + ``README.en.md``): acolo ``README.md`` e pagina proiectului în engleză,
  iar ``README.ro.md`` rezumatul românesc (:data:`README_RO`, :data:`README_EN`). Invariantele comune (Windows testat,
  limitele validării, comenzile care rulează, dimensiunile instalării) se verifică pe ambele, în orice așezare.

Documentele publice noi stau în ``public/`` în repo-ul privat și la rădăcină în export (:func:`public_doc`).
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRESET_DIR = ROOT / "brokers" / "adapters" / "xtb" / "preset_ro"
#: Exportul public: README.ro.md la rădăcină și fără README.en.md (ghidul englez al pilotului).
PUBLIC_LAYOUT = (ROOT / "README.ro.md").is_file() and not (ROOT / "README.en.md").is_file()

PRESET_REASON = ("presetul XTB (brokers/adapters/xtb/preset_ro) lipsește: exportul public îl exclude "
                 "(valori retranscrise din documentele XTB)")
needs_preset = pytest.mark.skipif(not (PRESET_DIR / "profile.toml").is_file(), reason=PRESET_REASON)

#: README-ul român și cel englez după așezare.
README_RO, README_EN = ("README.ro.md", "README.md") if PUBLIC_LAYOUT else ("README.md", "README.en.md")
READMES: tuple[tuple[str, str], ...] = ((README_RO, "ro"), (README_EN, "en"))


def has_preset() -> bool:
    return (PRESET_DIR / "profile.toml").is_file()


def public_doc(name: str) -> Path:
    """Un document al repo-ului public: ``public/<name>`` în repo-ul privat, ``<name>`` în export."""
    return ROOT / "public" / name if (ROOT / "public").is_dir() else ROOT / name
