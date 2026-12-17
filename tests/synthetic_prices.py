"""Prețuri sintetice pentru testele offline (un provider fals, fără rețea): nivelul de pornire după simbol, zile
lucrătoare (calendaristice la cripto), Student-t cu 5 grade de libertate. Mutat din testele presetului XTB
(misiunea 32), ca testele generice să nu depindă de fișierele private."""

from __future__ import annotations

import numpy as np
import pandas as pd


class SyntheticPrices:
    name = "fake"

    def fetch(self, symbol, start, end, interval):  # noqa: ANN001, ANN201
        rng = np.random.default_rng(abs(hash(symbol)) % 2**32)
        crypto = symbol.endswith("-USD")
        idx = pd.date_range("2019-01-01", periods=2000, freq="D") if crypto else pd.bdate_range("2019-01-01",
                                                                                                 periods=1400)
        level = {"^GDAXI": 24_000.0, "EURUSD=X": 1.15, "GC=F": 2_400.0, "BTC-USD": 60_000.0}.get(symbol, 100.0)
        close = level * np.exp(np.cumsum(rng.standard_t(5, len(idx)) * 0.01))
        df = pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                           "Adj Close": close, "Volume": 1_000_000.0}, index=idx)
        return df[(df.index >= start) if start is not None else slice(None)]
