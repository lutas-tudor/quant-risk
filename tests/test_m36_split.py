"""Misiunea 36 (E6): D2 din auditul M34 — un split rămas neajustat în cache.

Cache-ul incremental detectează o ajustare retroactivă doar pe barele suprapuse; dacă sursa ajustează un split după
câteva bare noi, barele vechi rămân neajustate în cache, iar ``data_quality`` semnala doar salturile de peste ×3
(un split 2:1 trecea). Fără nicio cerere de rețea: din datele din cache, o bară cu raportul prețului ≈ 1/k (sau k,
split invers) pentru k = 2 sau 3, cu volumul mutat în sensul splitului (median pe 20 de bare după / înainte ≥ √k) când
volumul e informativ. Avertismentul („înșală”) spune ce să faci (reîmprospătează datele) și că o mișcare reală poate
arăta la fel. Cache-ul NU se repară tăcut; cifrele nu se schimbă. Serii sintetice.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

import data_quality
import i18n
from alerts import MISLEADS, classify

YEARS = 5.0


def series(event: float | None = None, at: int = 300, volume_after: float = 1.0, constant_volume: bool = False,
           n: int = 500) -> pd.DataFrame:
    """O serie zilnică liniștită (±1%); ``event`` = raportul prețului în bara ``at`` (0,5 = split 2:1 neajustat sau o
    scădere reală de 50%), ``volume_after`` = volumul de după față de cel de dinainte."""
    idx = pd.bdate_range("2024-01-02", periods=n)
    rng = np.random.default_rng(3)
    r = rng.normal(0, 0.01, n)
    close = 100 * np.exp(np.cumsum(r))
    if event is not None:
        close[at:] *= event / math.exp(r[at])  # bara ``at`` are exact raportul ``event`` față de cea anterioară
    vol = np.full(n, 1e6) if constant_volume else 1e6 * np.exp(rng.normal(0, 0.2, n))
    if event is not None and not constant_volume:
        vol[at:] *= volume_after
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                         "Adj Close": close, "Volume": vol}, index=idx)


def _split_notices(frame: pd.DataFrame) -> list[str]:
    split_start = str(i18n.t("alerts.match.data_split")).split("\\")[0]
    return [n for n in data_quality.quality_notices("TST.XX", frame, YEARS) if n.startswith(split_start)]


def test_unadjusted_2_for_1_split_is_flagged_as_misleading() -> None:
    frame = series(event=0.5, volume_after=2.0)
    found = data_quality.split_suspects(frame, YEARS)
    assert [(d, round(k, 3)) for d, k, _ in found] == [(frame.index[300], 0.5)]
    notes = _split_notices(frame)
    assert len(notes) == 1 and classify(notes[0])[:2] == ("data_split", MISLEADS)
    assert "--refresh" in notes[0]  # ce să faci, în linia de comandă


def test_reverse_split_and_3_for_1_split_are_flagged() -> None:
    assert data_quality.split_suspects(series(event=2.0, volume_after=0.5), YEARS)
    assert data_quality.split_suspects(series(event=1 / 3, volume_after=3.0), YEARS)


def test_a_10_for_1_split_stays_a_single_jump_warning() -> None:
    frame = series(event=0.1, volume_after=10.0)
    notes = data_quality.quality_notices("TST.XX", frame, YEARS)
    assert any(n.startswith(str(i18n.t("alerts.match.data_jump"))) for n in notes)
    assert not _split_notices(frame)  # deja „Date suspecte” (salt peste ×3): nu se dublează


def test_a_real_crash_without_a_volume_shift_is_not_a_split() -> None:
    assert not data_quality.split_suspects(series(event=0.5, volume_after=1.0), YEARS)
    assert not data_quality.split_suspects(series(event=0.52, volume_after=1.1), YEARS)


def test_a_correctly_adjusted_series_and_other_moves_are_not_flagged() -> None:
    assert not data_quality.split_suspects(series(), YEARS)
    assert not data_quality.split_suspects(series(event=0.6, volume_after=2.0), YEARS)  # −40%: nu e un raport de split


def test_without_informative_volume_the_price_alone_decides_and_the_message_says_so() -> None:
    frame = series(event=0.5, constant_volume=True)
    found = data_quality.split_suspects(frame, YEARS)
    assert len(found) == 1 and found[0][2] is None  # volumul nu spune nimic
    note = _split_notices(frame)[0]
    assert "mișcare reală" in note  # falsul pozitiv e explicat


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_the_app_hint_names_the_button_not_the_cache_files(lang: str) -> None:
    """Misiunea 37 (E4): butonul „Re-descarcă datele”; înainte indicația numea fișierele de șters din cache."""
    with i18n.using(lang), i18n.using_surface("app"):
        note = _split_notices(series(event=0.5, volume_after=2.0))[0]
    assert ("Re-descarcă datele" if lang == "ro" else "Download the data again") in note
    assert "TST.XX__" not in note
