"""Misiunea 23 (CI pe Linux, job experimental): memoria disponibilă citită ca pe Windows (MemAvailable, nu MemFree);
pe Windows nimic nu se schimbă."""

from __future__ import annotations

import sys
from pathlib import Path

import simulation


def test_memavailable_is_read_from_proc_meminfo(tmp_path: Path) -> None:
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       16000000 kB\nMemFree:          900000 kB\nMemAvailable:    6144000 kB\n",
                       encoding="ascii")
    assert simulation.meminfo_available_mb(str(meminfo)) == 6000.0  # 6.144.000 kB = 6.000 MB
    assert simulation.meminfo_available_mb(str(tmp_path / "lipsa")) is None
    meminfo.write_text("MemTotal: 1 kB\n", encoding="ascii")
    assert simulation.meminfo_available_mb(str(meminfo)) is None  # nucleu vechi: se folosește sysconf


def test_available_memory_is_positive_on_this_platform(real_available_memory_mb) -> None:  # type: ignore[no-untyped-def]
    value = real_available_memory_mb()  # misiunea 43: în teste memoria liberă e fixată (conftest), aici cea reală
    assert value is None or value > 0
    if sys.platform == "win32":
        assert value is not None  # Windows: GlobalMemoryStatusEx, neschimbat
