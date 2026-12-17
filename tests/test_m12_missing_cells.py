"""Misiunea 12, etapa 4: în tabelele aplicației o celulă lipsă se afișează „—”, nu „None” (Streamlit 1.66 scrie „None”
în orice celulă nulă, oricare ar fi formatul). Doar copia afișată se schimbă; datele, coloanele editabile ale listei și
salvarea lor rămân neatinse. Verificat și în browser (Edge, server Streamlit real): lista și „Istoric”."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

import i18n
import services
from i18n import t


def _frame() -> pd.DataFrame:
    with i18n.using("ro"):
        return pd.DataFrame({
            "id": [1, 2],
            t("col.symbol"): ["SAP.DE", "ASML.AS"],
            t("col.last_price"): [143.29, np.nan],  # numeric, o lipsă
            "P(pierdere) %": [54.3, 49.8],  # numeric, fără lipsă
            "Break-even %": [None, None],  # fără nicio valoare: tip „object”
            "Note": ["x", None],  # text doar de citit
            t("col.thesis"): [None, "teza"],  # editabilă: neatinsă
            t("col.entry"): ["", "101,5"],  # editabilă (text)
        })


def test_display_copy_has_no_null_cells_except_in_editable_columns() -> None:
    with i18n.using("ro"):
        frame = _frame()
        before = frame.copy()
        shown, formats = services.display_frame(frame)
        assert frame.equals(before)  # datele nu se schimbă
        price, be, note = t("col.last_price"), "Break-even %", "Note"
        assert shown[price].iloc[1] == services.MISSING_SENTINEL and shown[price].dtype == float  # sortare numerică
        assert shown[be].tolist() == [services.MISSING_SENTINEL] * 2 and be in formats
        assert shown[note].tolist() == ["x", services.MISSING_TEXT]
        assert pd.isna(shown[t("col.thesis")].iloc[0]) and shown[t("col.entry")].tolist() == ["", "101,5"]
        assert shown[t("col.thesis")].equals(frame[t("col.thesis")])  # editabilă: exact aceeași
        assert shown["P(pierdere) %"].equals(frame["P(pierdere) %"])
        texts = [services.format_display(v, formats[price]) for v in shown[price]]
        assert texts == [i18n.num(143.29, ",.2f"), "—"]
        readonly = shown.drop(columns=list(services.editable_list_columns()), errors="ignore")
        html = readonly.style.format({c: (lambda v, s=s: services.format_display(v, s))
                                      for c, s in formats.items() if c in readonly}).to_html()
        assert "—" in html and "inf" not in html.lower() and "nan" not in html.lower() and "None" not in html


def test_format_display_and_the_unchanged_format_cell() -> None:
    assert services.format_display(None, ",.2f") == services.format_display(math.nan, "pct") == "—"
    assert services.format_display(services.MISSING_SENTINEL, ",d") == "—"
    with i18n.using("ro"):
        assert services.format_display(12.34, "pct") == services.format_cell(12.34, "pct") == "12,3%"
    assert services.format_cell(None, "pct") == ""  # funcția veche rămâne aceeași (folosită și în alte locuri)


def test_saving_the_list_ignores_the_display_copy(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Tabelul editabil primește copia afișată: salvarea compară doar coloanele editabile, deci „—” / −inf din
    coloanele doar de citit nu produc nicio modificare."""
    from store import Store

    store = Store(tmp_path / "w.sqlite")
    item = services.add_item(store, "SAP.DE", "shares", None, 120.0, 90.0, "", "watch")
    with i18n.using("ro"):
        frame = services.list_editor_frame(services.list_frame([item], _NoData(), {}))
        frame[t("col.last_price")] = np.nan  # fără date în cache
        shown, _ = services.display_frame(frame)
        updated, errors = services.apply_list_edits(store, frame, shown)
    assert updated == [] and errors == []


class _NoData:
    """``DataManager`` fără nimic în cache (prețul și vârsta lipsesc)."""

    def peek(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        return None
