"""Misiunea 12.4 în interfață (AppTest): pasul „Confirmă din contul tău” arată valorile confirmate deja lângă cele din
documente și cele introduse acum; o schimbare cere bifa ei; secțiunile din platform.toml rămân."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

import i18n  # noqa: E402
import services  # noqa: E402
import wizard  # noqa: E402
from i18n import t  # noqa: E402
from test_m12_4 import PLATFORM, profile_without_leverage  # noqa: E402
from test_m74_app import first_run, store_of  # noqa: E402,F401 - fixtura
from tests.test_streamlit_app import run_app, texts  # noqa: E402
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

first_run = first_run  # fixtura importată (pyflakes)


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_confirm_step_shows_existing_values_and_asks_for_each_change(first_run: dict[str, Path], lang: str,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANT_RISK_LANG", lang)
    d = profile_without_leverage(first_run["brokers"], "demo_b")
    (d / "platform.toml").write_text(PLATFORM, encoding="utf-8")
    ws = wizard.WizardState(step="confirm", choice="other", profile="demo_b", currency="EUR")
    services.save_wizard_state(store_of(first_run), ws)
    at = run_app()
    with i18n.using(lang):
        assert t("app.wizard_confirm.table_intro") in texts(at)
        table = at.table[-1].value
        assert t("app.wizard_confirm.col_existing") in table.columns and "130%" in list(table.iloc[:, 2])
        assert t("app.wizard_confirm.kept_sections", sections="[dividend_withholding_shares] US, CH, [labels.en]")             in texts(at)
        set_num(at, "wz_lev", 5.0)
        set_num(at, "wz_warn", 100.0)
        set_num(at, "wz_close", 50.0)
        # misiunea 20 (E5): profilul exemplu are plafon lunar → întrebarea despre rulaj, cu „Nu” implicit (= 0)
        assert at.radio(key=f"wz_turnover_answer_{lang}").value == "no"
        at.checkbox(key="wz_checked").check().run()
        accept = at.checkbox(key="wz_accept_margin_warning_level").label  # eticheta brokerului poate înlocui termenul
        assert accept.startswith(t("app.wizard_confirm.accept_change", label="", old="", new="").split()[0])
        assert "130%" in accept and "100%" in accept
        at.button(key="wz_confirm_go").click().run()
        assert any("130% → 100%" in e.value for e in at.error)
        assert (d / "platform.toml").read_text(encoding="utf-8") == PLATFORM  # nimic scris fără bifă
        at.checkbox(key="wz_accept_margin_warning_level").check().run()
        at.button(key="wz_confirm_go").click().run()
    with open(d / "platform.toml", "rb") as fh:
        data = tomllib.load(fh)
    assert data["confirmed"]["margin_warning_level"] == 1.0
    assert set(data["dividend_withholding_shares"]) == {"US", "CH"} and "labels" in data
    assert list(d.glob("platform.toml.bak-*"))
