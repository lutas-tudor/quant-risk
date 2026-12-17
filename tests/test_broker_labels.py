"""Misiunea 8.1: etichetele brokerului în engleză (marjă, avertizare, închidere forțată, acțiuni reale).

Un profil poate da, în ``platform.toml`` (văzute în platformă) sau în ``profile.toml`` (din documente), secțiunea
``[labels.en]`` cu ``source`` și etichetele ``margin_call`` / ``stop_out`` / ``margin_level`` / ``real_shares``. Cât
profilul e activ (CLI cu ``--broker``, aplicația), termenii generici din șabloanele ENGLEZE sunt înlocuiți cu etichetele
brokerului; parametrii și româna rămân neatinse. Valorile din teste sunt fictive (profilul ``example``).
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import broker
import i18n
from broker import BrokerError

ROOT = Path(__file__).resolve().parents[1]
LABELS = {"margin_call": "Alert Zone", "stop_out": "Auto Liquidation", "margin_level": "Equity Ratio",
          "real_shares": "Cash Stocks"}  # fictive, ca să nu semene cu ale vreunui broker real
GENERIC = re.compile(r"forced close-out|margin call warning|real shares", re.I)


def _labels_toml(labels: dict[str, str] = LABELS, source: str | None = "platforma de test, 29.10.2026",
                 lang: str = "en") -> str:
    lines = [f"[labels.{lang}]"] + ([f'source = "{source}"'] if source is not None else [])
    return "\n".join(lines + [f'{k} = "{v}"' for k, v in labels.items()]) + "\n"


def _brokers(tmp_path: Path, platform: str | None = None, profile_extra: str = "") -> Path:
    root = tmp_path / "brokers"
    shutil.copytree(ROOT / "brokers" / "example", root / "example")
    if profile_extra:
        with open(root / "example" / "profile.toml", "a", encoding="utf-8") as fh:
            fh.write("\n" + profile_extra)
    if platform is not None:
        (root / "example" / "platform.toml").write_text(platform, encoding="utf-8")
    return root


# --------------------------------------------------------------------------- #
# Înlocuirea: doar în șabloanele engleze, cu majuscula păstrată
# --------------------------------------------------------------------------- #
def test_labels_replace_the_generic_english_terms_only_in_templates() -> None:
    with i18n.using("en"):
        plain = i18n.t("instrument.margin_lines.avertizarea_de_marja", p1=130, warning_price="100.00")
        assert plain.startswith("Margin call warning")
        with broker.labels_context(LABELS):
            assert i18n.t("instrument.margin_lines.avertizarea_de_marja", p1=130, warning_price="100.00") \
                .startswith("Alert Zone (equity ≤ 130% of the margin)")
            assert i18n.t("app.page_settings.compara_cu_actiuni") == "Compare with Cash Stocks (for CFDs)"
            assert i18n.t("app.page_settings.inchidere_fortata_fracti").startswith("Auto Liquidation")
            assert "CASH STOCKS" in i18n.t("shares_compare.dividend_asymmetry.actiunile_reale_nu")
            assert "the equity on which the Equity Ratio is computed" in i18n.t("instrument.margin_capital_note")
            assert "margin levels" in i18n.t("broker.profile_status.levierul_si_pragurile")  # pragurile: alt sens
            # parametrii nu se ating: doar textul programului
            assert i18n.t("analyze.main.eroare", exc="forced close-out") .endswith("forced close-out")
        assert i18n.t("instrument.margin_lines.avertizarea_de_marja", p1=130, warning_price="1") == \
            plain.replace("100.00", "1")  # după context, din nou termenii generici
    with i18n.using("ro"), broker.labels_context(LABELS):
        assert i18n.t("app.page_settings.compara_cu_actiuni") == i18n.template("app.page_settings.compara_cu_actiuni",
                                                                               "ro")


def test_no_labels_means_nothing_changes() -> None:
    with i18n.using("en"):
        before = i18n.t("app.page_settings.compara_cu_actiuni")
        with broker.labels_context(None), broker.labels_context({}):
            assert i18n.t("app.page_settings.compara_cu_actiuni") == before


# --------------------------------------------------------------------------- #
# Fișierele profilului
# --------------------------------------------------------------------------- #
def test_platform_labels_are_loaded_and_win_over_the_profile(tmp_path: Path) -> None:
    root = _brokers(tmp_path, platform=_labels_toml({"stop_out": "Auto Liquidation"}),
                    profile_extra=_labels_toml({"stop_out": "From Docs", "real_shares": "Cash Stocks"},
                                               source="document de test"))
    profile = broker.load_broker("example", root)
    assert profile.platform is None  # platform.toml doar cu etichete: fără confirmări, valid
    assert broker.load_labels("example", root) == {"stop_out": "Auto Liquidation", "real_shares": "Cash Stocks"}
    assert profile.labels["en"]["stop_out"] == "Auto Liquidation"


def test_without_labels_the_profile_has_none(tmp_path: Path) -> None:
    root = _brokers(tmp_path)
    assert broker.load_labels("example", root) == {} and broker.load_broker("example", root).labels == {}
    assert broker.load_labels("missing", root) == {} and broker.load_labels(None, root) == {}


@pytest.mark.parametrize("text, problem", [
    (_labels_toml({"margin_cal": "X"}), "margin_cal"),
    (_labels_toml(source=None), "source"),
    (_labels_toml({"stop_out": ""}), "stop_out"),
    (_labels_toml({"stop_out": "x" * 41}), "stop_out"),
    (_labels_toml(lang="fr"), "fr"),
])
def test_invalid_labels_are_refused_with_the_reason(tmp_path: Path, text: str, problem: str) -> None:
    root = _brokers(tmp_path, platform=text)
    with pytest.raises(BrokerError, match=problem):
        broker.load_broker("example", root)
    with pytest.raises(BrokerError, match=problem):
        broker.load_labels("example", root)


# --------------------------------------------------------------------------- #
# Raportul, promptul și consola (CLI cu --broker)
# --------------------------------------------------------------------------- #
def _csv(tmp_path: Path) -> float:
    d = tmp_path / "csv"
    d.mkdir()
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2018-01-02", periods=1500)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, len(idx))))
    pd.DataFrame({"Date": idx, "Open": close, "High": close, "Low": close, "Close": close}).to_csv(d / "ABC.DE.csv",
                                                                                              index=False)
    return float(close[-1])


def _analyze(tmp_path: Path, root: Path, lang: str, capsys: pytest.CaptureFixture[str],
             last: float) -> tuple[str, str, str]:
    import analyze

    out = tmp_path / f"out_{lang}_{len(list(tmp_path.iterdir()))}"
    code = analyze.main(["ABC.DE", "--csv-dir", str(tmp_path / "csv"), "--cache-dir", str(tmp_path / "cache"),
                         "--out-dir", str(out), "--paths", "300", "--horizons", "1m,3m", "--no-clipboard",
                         "--no-journal", "--no-replay", "--capital", "10000", "--instrument", "cfd",
                         "--broker", "example", "--brokers-dir", str(root), "--lang", lang, "--entry-mode", "market",
                         "--target", f"{last * 1.15:.2f}", "--stop", f"{last * 0.92:.2f}"])
    assert code == 0
    html = next(out.glob("ABC.DE_*.html")).read_text(encoding="utf-8")
    prompt = next(out.glob("*_prompt.txt")).read_text(encoding="utf-8")
    return html, prompt, capsys.readouterr().out


@pytest.mark.slow
def test_report_prompt_and_console_use_the_broker_labels_in_english(tmp_path: Path,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    last = _csv(tmp_path)
    plain_root = _brokers(tmp_path / "plain")
    html, prompt, console = _analyze(tmp_path, plain_root, "en", capsys, last)
    assert GENERIC.search(html) and GENERIC.search(prompt)  # martorul: fără etichete, termenii generici
    labelled = _brokers(tmp_path / "labelled", platform=_labels_toml())
    html, prompt, console = _analyze(tmp_path, labelled, "en", capsys, last)
    for text in (html, prompt, console):
        assert not GENERIC.search(text), GENERIC.findall(text)[:5]
    assert "Auto Liquidation" in html and "Auto Liquidation" in prompt and "Auto Liquidation" in console
    ro_html, ro_prompt, _ = _analyze(tmp_path, labelled, "ro", capsys, last)
    assert "închidere forțată" in ro_html.lower() and "Auto Liquidation" not in ro_html  # româna: neschimbată


# --------------------------------------------------------------------------- #
# Aplicația: profilul activ cu etichete
# --------------------------------------------------------------------------- #
def test_app_pages_use_the_active_profile_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("streamlit")
    from dataclasses import replace

    import services
    import test_streamlit_app as base
    from store import Store
    from test_i18n_app import run, visible_text

    env = base.env.__wrapped__(tmp_path, monkeypatch)  # type: ignore[attr-defined]
    root = _brokers(tmp_path / "b", platform=_labels_toml())
    monkeypatch.setenv("QUANT_RISK_BROKERS_DIR", str(root))
    store = Store(env["data"] / "watchlist.sqlite")
    services.save_params(store, replace(services.load_params(store)[0], broker="example"))
    text = visible_text(run("en", monkeypatch))
    assert "Compare with Cash Stocks (for CFDs)" in text and "Auto Liquidation" in text
    assert not GENERIC.search(text), GENERIC.findall(text)[:5]
    ro = visible_text(run("ro", monkeypatch))
    assert "acțiuni reale" in ro.lower() and "Cash Stocks" not in ro
