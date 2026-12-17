"""Misiunea 31: două avertismente trec de la „informativ” la „înșală” (reguli în ``alerts.RULES``): swap-ul necunoscut
(se folosește 0, deci costul unui CFD ținut peste noapte e subestimat) și un document expirat al brokerului; celelalte
avertismente fără regulă rămân informative (``alerts.INTENTIONAL_INFO``)."""

from __future__ import annotations

import datetime as dt

import pytest

import alerts
import i18n


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_unknown_swap_and_expired_document_mislead(lang: str) -> None:
    with i18n.using(lang):
        swap = i18n.t("broker.resolve_instrument.rata_de_finantare", name="XTB", symbol="DE40")
        expired = i18n.t("broker.resolve_instrument.expirat_valabil_pana", name="XTB", describe="Tabel",
                         valid_until=dt.date(2026, 1, 20))
        stale = i18n.t("broker.resolve_instrument.datele_de_cost", name="XTB", days=120, max_age_days=90,
                       describe="Tabel")
        assert alerts.classify(swap) == ("swap_unknown", alerts.MISLEADS)
        assert alerts.classify(expired) == ("document_expired", alerts.MISLEADS)
        assert alerts.classify(stale)[1] == alerts.INFO  # restul rămân informative
    for key in ("broker.resolve_instrument.rata_de_finantare", "broker.resolve_instrument.expirat_valabil_pana"):
        assert key not in alerts.INTENTIONAL_INFO
    assert "broker.resolve_instrument.datele_de_cost" in alerts.INTENTIONAL_INFO
