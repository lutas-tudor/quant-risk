"""clock.py — „azi” pentru verificările care depind de dată (misiunea 17, A13-38).

Vârsta documentelor de cost (``broker``, „Pe scurt”, asistentul), vârsta prețurilor (``data_quality``) și vârsta
cotației din listă se calculează față de :func:`today`: data calculatorului, sau ``QUANT_RISK_TODAY`` (AAAA-LL-ZZ)
când e dată — rulări reproductibile (rulările de referință, testele: ``tests/conftest.py`` fixează o zi, ca rezultatele
să nu se schimbe singure după 30 sau 90 de zile). Valoarea ``off`` (sau una invalidă) = data calculatorului; oprirea
verificării vârstei prețurilor e în ``data_quality`` (``off`` sau ``QUANT_RISK_DATA_AGE=off``). Doar stdlib.
"""

from __future__ import annotations

import datetime as dt
import os

TODAY_ENV = "QUANT_RISK_TODAY"


def today() -> dt.date:
    """Ziua de azi: ``QUANT_RISK_TODAY`` (AAAA-LL-ZZ) dacă e dată și validă, altfel data calculatorului."""
    raw = os.environ.get(TODAY_ENV, "").strip()
    if raw and raw.lower() != "off":
        try:
            return dt.date.fromisoformat(raw)
        except ValueError:
            pass
    return dt.date.today()


__all__ = ["TODAY_ENV", "today"]
