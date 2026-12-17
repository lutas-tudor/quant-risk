"""Misiunea 8.1: numerele din tabelele aplicației în formatul limbii (ro 1.234,56 / en 1,234.56).

Tabelele rămân numerice dedesubt (sortarea pe coloană e numerică; verificat în browser): afișarea vine dintr-un
``pandas.Styler`` construit din :func:`services.column_formats` / :func:`services.format_cell`. În lista editabilă,
intrarea / ținta / stopul sunt text în formatul limbii și se citesc înapoi cu :func:`i18n.parse_number`; un text
neschimbat nu modifică nivelul (rotunjirea afișării nu ajunge în bază).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

import i18n
import services
from store import Store


def test_parse_number_reads_both_formats_and_refuses_ambiguity() -> None:
    for lang in ("ro", "en"):
        with i18n.using(lang):
            assert i18n.parse_number("") is None and i18n.parse_number("  ") is None
            assert i18n.parse_number("240") == 240.0
            assert i18n.parse_number("1.234,56") == 1234.56 and i18n.parse_number("1,234.56") == 1234.56
            assert i18n.parse_number("1.234.567") == 1234567.0 and i18n.parse_number(" 1 234,5 ") == 1234.5
            assert i18n.parse_number("+12") == 12.0 and i18n.parse_number("-3,5" if lang == "ro" else "-3.5") == -3.5
            for bad in ("abc", "1,2,3.4.5", "inf", "1e400", "--1"):
                with pytest.raises(ValueError):
                    i18n.parse_number(bad)
    with i18n.using("ro"):
        assert i18n.parse_number("240,47") == 240.47 and i18n.parse_number("240.47") == 240.47  # punctul tolerat
        with pytest.raises(ValueError, match="1.234"):
            i18n.parse_number("1.234")  # 1234 sau 1,234? — nu ghicim
    with i18n.using("en"):
        assert i18n.parse_number("240.47") == 240.47 and i18n.parse_number("240,47") == 240.47
        with pytest.raises(ValueError, match="1,234"):
            i18n.parse_number("1,234")


def test_column_formats_follow_the_column_kind() -> None:
    with i18n.using("ro"):
        frame = pd.DataFrame({
            "id": [1, 2], i18n.t("col.symbol"): ["A", "B"], i18n.t("col.prob_loss_pct"): [12.34, None],
            i18n.t("col.median_error_pp"): [1.25, -0.5], i18n.t("col.last_price"): [1234.5, 9.0],
            "n": [1200, 30], i18n.t("col.mean_pit"): [0.62, 0.5], "R": [0.1234, 1.5],
            i18n.t("col.data_age"): [3.0, np.nan],
        })
        formats = services.column_formats(frame)
        assert formats == {i18n.t("col.prob_loss_pct"): "pct", i18n.t("col.median_error_pp"): ".1f",
                           i18n.t("col.last_price"): ",.2f", "n": ",d", i18n.t("col.mean_pit"): ",.2f",
                           "R": ",.4f", i18n.t("col.data_age"): ",.0f"}


@pytest.mark.parametrize("lang, expected", [
    ("ro", ["12,3%", "0,0%", "1.234,50", "1.200", "0,1234", "1,2"]),
    ("en", ["12.3%", "0.0%", "1,234.50", "1,200", "0.1234", "1.2"]),
])
def test_format_cell_uses_the_language_separators(lang: str, expected: list[str]) -> None:
    with i18n.using(lang):
        got = [services.format_cell(12.34, "pct"), services.format_cell(-0.0, "pct"),
               services.format_cell(1234.5, ",.2f"), services.format_cell(1200, ",d"),
               services.format_cell(0.1234, ",.4f"), services.format_cell(1.25, ".1f")]
        assert got[:5] == expected[:5] and got[5] in ("1,2", "1.2", "1,3", "1.3")
        assert services.format_cell(None, "pct") == "" and services.format_cell(math.nan, ",.2f") == ""


def _store(tmp_path) -> Store:  # type: ignore[no-untyped-def]
    return Store(tmp_path / "watchlist.sqlite")


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_list_levels_are_text_in_the_language_and_unchanged_text_saves_nothing(tmp_path, lang: str) -> None:  # type: ignore[no-untyped-def]
    store = _store(tmp_path)
    item = store.add_item("VOD.L", "cfd", 1.2345, 1.4, 1.13)  # 4 zecimale: afișarea nu le taie
    with i18n.using(lang):
        numeric = pd.DataFrame([{"id": item.id, i18n.t("col.symbol"): "VOD.L", i18n.t("col.type"): "cfd",
                                 i18n.t("col.status"): "watch", i18n.t("col.entry"): 1.2345,
                                 i18n.t("col.target"): 1.4, "Stop": 1.13, i18n.t("col.thesis"): ""}])
        shown = services.list_editor_frame(numeric)
        sep = "," if lang == "ro" else "."
        assert shown.loc[0, i18n.t("col.entry")] == f"1{sep}2345" and shown.loc[0, "Stop"] == f"1{sep}13"
        assert shown.loc[0, i18n.t("col.target")] == f"1{sep}40"
        assert services.apply_list_edits(store, shown, shown.copy()) == ([], [])
        edited = shown.copy()
        edited.loc[0, i18n.t("col.target")] = f"1{sep}45"
        updated, errors = services.apply_list_edits(store, shown, edited)
        assert updated == [item.id] and errors == []
        got = store.get_item(item.id)
        assert got.target == pytest.approx(1.45) and got.entry == pytest.approx(1.2345) and got.stop == pytest.approx(1.13)
        edited.loc[0, i18n.t("col.target")] = "abc"
        updated, errors = services.apply_list_edits(store, shown, edited)
        assert updated == [] and len(errors) == 1 and "abc" in errors[0]
        edited.loc[0, i18n.t("col.target")] = shown.loc[0, i18n.t("col.target")]
        edited.loc[0, i18n.t("col.entry")] = ""  # intrarea golită = fără intrare
        updated, errors = services.apply_list_edits(store, shown, edited)
        assert errors == [] and store.get_item(item.id).entry is None


def test_list_editor_frame_keeps_empty_levels_empty(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with i18n.using("ro"):
        numeric = pd.DataFrame([{"id": 1, i18n.t("col.entry"): None, i18n.t("col.target"): 2.0, "Stop": np.nan}])
        shown = services.list_editor_frame(numeric)
        assert shown.loc[0, i18n.t("col.entry")] == "" and shown.loc[0, "Stop"] == ""
        assert shown.loc[0, i18n.t("col.target")] == "2,00"
