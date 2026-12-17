"""Misiunea 35, E4 (A3 din auditul M34): „Setări → Salvează costurile” rescria ``instrument.toml`` doar din câmpurile
paginii: dispăreau ``fx_fee_pct``, ``financing_daily_rate``, ``lot_step``, ``commission_threshold_eur``,
``monthly_turnover_eur``, ``min_trade_value`` … (cifrele nete deveneau optimiste), fără nicio copie. Acum câmpurile
paginii se îmbină peste fișierul citit, cheile pe care pagina nu le arată rămân, fișierul vechi e copiat în
``instrument.toml.bak-AAAAMMZZ`` înainte de scriere, iar mesajul spune ce s-a salvat.

Valori INVENTATE (cel mult 2 cifre semnificative), într-un folder temporar; ``instrument.toml`` al utilizatorului nu e
atins (``conftest.py`` îl izolează)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from instrument import InstrumentConfig
import tests.test_streamlit_app as app_tests
from tests.test_streamlit_app import click, run_app
from num_fields import set_num  # noqa: E402  (misiunea 42: câmpurile numerice sunt text)

pytest.importorskip("streamlit")
env = app_tests.env  # fixtura: directoarele aplicației în tmp_path

#: Un fișier cu chei pe care pagina NU le arată (și câteva pe care le arată), valori inventate.
FULL = {
    "cfd": {"spread_pct": 0.002, "leverage": 5.0, "margin_closeout_level": 0.5, "financing_daily_rate": 0.0002,
            "swap_days_per_year": 365.0, "spread_entry_pct": 0.003, "spread_exit_pct": 0.003,
            "spread_stress_pct": 0.006, "fx_fee_pct": 0.0032, "fx_fee_on": "pnl", "lot_step": 0.01,
            "min_trade_value": 25.0},
    "shares": {"spread_pct": 0.001, "commission_pct": 0.0, "commission_min_eur": 0.0,
               "commission_threshold_eur": 50000.0, "commission_pct_above": 0.0013, "commission_min_above_eur": 5.0,
               "monthly_turnover_eur": 1000.0, "fx_fee_pct": 0.0027, "fx_fee_on": "value", "fractional_shares": True,
               "lot_step": 0.001, "min_trade_value": 10.0},
    "etf": {"commission_fixed_eur": 1.0, "ter_annual": 0.002, "fx_fee_pct": 0.0029, "fx_fee_on": "value"},
}
NOT_ON_PAGE = {"financing_daily_rate", "swap_days_per_year", "spread_entry_pct", "spread_exit_pct", "spread_stress_pct",
               "fx_fee_pct", "fx_fee_on", "lot_step", "min_trade_value", "commission_threshold_eur",
               "commission_pct_above", "commission_min_above_eur", "monthly_turnover_eur"}


def _toml(sections: dict) -> str:
    def value(v: object) -> str:
        return ("true" if v else "false") if isinstance(v, bool) else f'"{v}"' if isinstance(v, str) else repr(v)
    return "\n".join(f"[{k}]\n" + "\n".join(f"{key} = {value(v)}" for key, v in sec.items()) + "\n"
                     for k, sec in sections.items())


def _write_full(path: Path) -> str:
    for kind, section in FULL.items():  # fișierul de test e valid
        InstrumentConfig(kind=kind, **section)
    text = "# comentariul utilizatorului\n" + _toml(FULL)
    path.write_text(text, encoding="utf-8")
    return text


def _save(at) -> None:  # type: ignore[no-untyped-def]
    at.checkbox(key="set_confirm").check()
    at.run()
    click(at, "Salvează costurile")


def _same(saved: dict, expected: dict) -> list[str]:
    diff = []
    for kind, section in expected.items():
        for key, value in section.items():
            got = saved.get(kind, {}).get(key)
            ok = got == pytest.approx(value) if isinstance(value, float) else got == value
            if not ok:
                diff.append(f"[{kind}] {key}: {value!r} → {got!r}")
    return diff


def test_saving_without_changes_keeps_every_key(env: dict[str, Path]) -> None:
    original = _write_full(env["toml"])
    at = run_app()
    _save(at)
    saved = tomllib.loads(env["toml"].read_text(encoding="utf-8"))
    assert not _same(saved, FULL), _same(saved, FULL)
    backups = sorted(env["toml"].parent.glob("instrument.toml.bak-*"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == original  # copia, cu comentariul
    message = " ".join(s.value for s in at.success)
    assert backups[0].name in message and "financing_daily_rate" in message and "lot_step" in message


def test_changing_one_field_keeps_all_the_others(env: dict[str, Path]) -> None:
    _write_full(env["toml"])
    at = run_app()
    set_num(at, "set_shares_spread", 0.2)  # procente: 0,2% = 0.002
    _save(at)
    saved = tomllib.loads(env["toml"].read_text(encoding="utf-8"))
    expected = {k: dict(v) for k, v in FULL.items()}
    expected["shares"]["spread_pct"] = 0.002
    assert not _same(saved, expected), _same(saved, expected)
    for kind in FULL:
        assert NOT_ON_PAGE & set(FULL[kind]) <= set(saved[kind])


def test_two_saves_on_the_same_day_keep_both_copies(env: dict[str, Path]) -> None:
    _write_full(env["toml"])
    at = run_app()
    _save(at)
    _save(at)
    names = sorted(p.name for p in env["toml"].parent.glob("instrument.toml.bak-*"))
    assert len(names) == 2 and names[1].endswith("-2")


# --------------------------------------------------------------------------- #
# serviciul: copia, fișierul invalid, cheile păstrate (fără interfață)
# --------------------------------------------------------------------------- #
def test_the_service_copies_before_writing_and_reports_kept_keys(tmp_path: Path) -> None:
    import datetime as dt

    import services

    path = tmp_path / "instrument.toml"
    configs = {k: InstrumentConfig(kind=k, **v) for k, v in FULL.items()}
    first = services.save_instrument_configs(path, configs, overwrite=False, today=dt.date(2026, 11, 23))
    assert first.backup is None and not first.previous_invalid  # nu exista: nimic de copiat
    path.write_text("[cfd]\nnu_exista = 1\n", encoding="utf-8")  # o cheie necunoscută: fișier invalid
    second = services.save_instrument_configs(path, configs, overwrite=True, today=dt.date(2026, 11, 23))
    assert second.backup is not None and second.backup.name == "instrument.toml.bak-20261123"
    assert second.backup.read_text(encoding="utf-8") == "[cfd]\nnu_exista = 1\n"
    assert second.previous_invalid == "file"  # o cheie necunoscută: tot fișierul e respins la citire
    third = services.save_instrument_configs(path, configs, overwrite=True, today=dt.date(2026, 11, 23))
    assert third.backup.name == "instrument.toml.bak-20261123-2" and not third.previous_invalid
    kept = services.kept_keys(configs, {"cfd": ("spread_pct", "leverage", "margin_closeout_level"), "shares": (),
                                        "etf": ("commission_fixed_eur", "ter_annual")})
    assert set(kept["cfd"]) == NOT_ON_PAGE & set(FULL["cfd"])
    assert set(kept["etf"]) == {"fx_fee_pct", "fx_fee_on"} and set(kept["shares"]) == set(FULL["shares"])


def test_the_leak_scan_flags_the_backup_copies() -> None:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import leak_scan

    rule = dict(leak_scan.RISKY_PATHS)["personal_config"]
    for name in ("instrument.toml", "instrument.toml.bak", "instrument.toml.bak-20261123", "x/instrument.toml.bak-20261123-2"):
        assert rule.search(name), name
    assert not rule.search("instrument.example.toml")
