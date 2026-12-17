"""Constantele validării (misiunea 9), exact ca în ``PREREGISTRATION.md`` (fixat la tag-ul ``val-prereg``).

Validarea stă în afara aplicației: folosește motorul existent (``simulation``, ``pipeline``, ``levels_grid``,
``history_replay``, ``instrument``, ``level_context``, ``data_manager``) fără să-l modifice. Datele descărcate stau în
``validation/data`` și fișierele intermediare în ``validation/work`` (ambele ignorate de git).
"""

from __future__ import annotations

import sys
import zlib
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_DIR = HERE / "data"
CACHE_DIR = DATA_DIR / "cache"
WORK_DIR = HERE / "work"
OUT_DIR = HERE / "out"
UNIVERSE_CSV = HERE / "universe.csv"

# --- universul (secțiunea 3) ---
HISTORY_START = pd.Timestamp("2011-10-01")  # prima bară cel târziu la această dată
LIQUIDITY_MIN = 5_000_000.0  # mediana (volum × închidere) pe ultimul an, moneda instrumentului
MAX_GAP_DAYS = 10  # pauza maximă între două bare consecutive (zile calendaristice), după HISTORY_START
BIG_MOVE = 0.40  # |randament ajustat| peste acest prag: doar raportat

# --- evenimentele (secțiunea 4) ---
EVENT_START = pd.Timestamp("2016-11-01")
DEV_END = pd.Timestamp("2022-10-31")  # dezvoltare: intrări până la această dată; test: după
FAMILIES = ("A", "B", "C")
FAMILY_NAMES = {"A": "pseudoaleator", "B": "spargere 20 de zile", "C": "revenire sub minimul de 20 de zile"}
CHANNEL = 20
RANDOM_WAIT_MEAN = 20  # familia A: așteptarea geometrică medie (bare) după ce instrumentul e liber
MIN_SPACING = 10  # bare între două intrări ale aceleiași (instrument, familie)
VARIANTS = {"V1": (1.5, 3.0), "V2": (1.0, 2.0)}  # (stop, țintă) în multipli de ATR
REFERENCE_VARIANT = "V1"
HORIZONS = {"H60": 60, "H120": 120}
REFERENCE_HORIZON = "H120"
MIN_EVENTS = 5000

# --- predicțiile (secțiunea 5) ---
MODELS = ("gbm", "bootstrap", "garch")
DEFAULT_WINDOW = 5.0
SENSITIVITY_WINDOWS = (1.0, 3.0)
MODERATE_RATE = 0.05
#: (fereastră în ani, mod de derivă): rulările motorului pentru fiecare eveniment.
RUNS = (
    (5.0, "zero"),
    (5.0, "moderate"),
    (5.0, "historical"),
    (1.0, "zero"),
    (3.0, "zero"),
)
PATH_CHOICES = (2000, 3000, 5000)
PIT_PERCENTILES = tuple(range(5, 100, 5))  # percentilele salvate (5…95)


def seed_for(*parts: object) -> int:
    """Sămânța deterministă: CRC32 al părților (simbol, familie, dată, fereastră, derivă)."""
    return zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")) & 0x7FFFFFFF


def split_of(entry: pd.Timestamp) -> str:
    return "dev" if pd.Timestamp(entry) <= DEV_END else "test"
