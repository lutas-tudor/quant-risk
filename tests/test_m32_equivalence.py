"""Misiunea 32 (B2) — același motor, alte intrări: un profil cu tabel pe instrument (ca presetul unui broker) și
profilul generic FĂRĂ tabel, completat prin stratul manual cu aceleași valori pe instrument, dau ACELEAȘI cifre (fiecare
frunză numerică a rezultatului: simulare, risc, costuri, execuție, dimensionare, EV, probabilități, comparația cu
acțiunile reale). Diferă doar proveniența (rândul tabelului, suprascrierile manuale, documentele).

Date sintetice (``tests/synthetic_prices.py``), profilul fictiv ``brokers/example``. Varianta pe date reale (3
configurații de referință, codul exportului public, presetul XTB în partea privată) e în raportul misiunii 32.
"""

from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

import broker
from data_manager import DataManager, DataManagerConfig
from instrument import InstrumentConfig
from pipeline import build_configs, run_full_analysis
from shares_compare import shares_variant
from sizing import TradeLevels
from synthetic_prices import SyntheticPrices
from tools.snapshot_run import to_jsonable

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "brokers" / "example"
#: Valorile pe instrument pe care le dădea rândul tabelului → stratul manual.
MANUAL_FIELDS = ("financing_daily_rate", "swap_days_per_year", "leverage", "min_trade_value", "lot_step")
#: Proveniența și metadatele (nu rezultate): rândul tabelului, suprascrierile, documentele, textele.
META = ("/cost_sources/", "/report_inputs/cost_sources/", "/header", "/report_inputs/header", "/alerts",
        "/report_inputs/alerts", "/notices", "/report_inputs/notices", "/cost_banner", "/report_inputs/cost_banner",
        "/archive", "/run_id", "/generated")


def _profiles(tmp_path: Path) -> Path:
    root = tmp_path / "brokers"
    shutil.copytree(EXAMPLE, root / "tabel")
    gen = root / "generic"
    gen.mkdir()
    text = (EXAMPLE / "profile.toml").read_text(encoding="utf-8").replace('name = "example"', 'name = "generic"')
    # fără tabel nu există categoria instrumentului: regulile pe categorie se scriu fără ea (și fără cea a ETF-urilor)
    text = re.sub(r'\[\[dividend_tax\]\]\nname = "ETF CFD Europa.*?\n\n', "", text, flags=re.S)
    text = text.replace('categories = ["acțiuni"]\n', "")
    (gen / "profile.toml").write_text(text, encoding="utf-8")
    header = (EXAMPLE / "instruments.csv").read_text(encoding="utf-8").splitlines()[0]
    (gen / "instruments.csv").write_text(header + "\n", encoding="utf-8")
    return root


def _leaves(x, path=""):  # type: ignore[no-untyped-def]
    if isinstance(x, dict):
        for k in sorted(x):
            yield from _leaves(x[k], f"{path}/{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _leaves(v, f"{path}[{i}]")
    else:
        yield path, x


def _numbers(result) -> dict[str, float]:  # type: ignore[no-untyped-def]
    return {p: v for p, v in _leaves(to_jsonable(result))
            if isinstance(v, (int, float)) and not isinstance(v, bool) and not p.startswith(META)}


def _run(tmp_path: Path, name: str, res, manager):  # type: ignore[no-untyped-def]
    prof = broker.load_broker(name, tmp_path / "brokers")
    variant = shares_variant("SAP.DE", res.config, res, prof, {}, {})
    p = float(manager.load("SAP.DE").frame["Adj Close"].iloc[-1])
    sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=300, seed=7)
    return run_full_analysis("SAP.DE", manager, levels=TradeLevels(p, p * 1.15, p * 0.92), capital=10_000.0,
                             sim_config=sim_cfg, risk_config=risk_cfg, out_dir=tmp_path / name, copy_prompt=False,
                             sensitivity=False, replay=False, instrument=res.config, cost_sources=res,
                             shares_variant=variant, data_age=False)


def test_the_generic_profile_with_the_manual_layer_gives_the_same_figures(tmp_path: Path) -> None:
    _profiles(tmp_path)
    table = broker.resolve_instrument_config("SAP.DE", broker.load_broker("tabel", tmp_path / "brokers"), kind="cfd")
    assert table.spec is not None  # rândul tabelului
    manual = {k: getattr(table.config, k) for k in MANUAL_FIELDS if getattr(table.config, k) is not None}
    assert "financing_daily_rate" in manual  # swap-ul din rând, mutat în stratul manual
    generic = broker.resolve_instrument_config("SAP.DE", broker.load_broker("generic", tmp_path / "brokers"), manual,
                                               kind="cfd")
    assert generic.spec is None
    assert generic.config == table.config  # aceleași intrări rezolvate (alt drum)
    assert generic.margin_warning_level == table.margin_warning_level and generic.spread_floor == table.spread_floor
    manager = DataManager(DataManagerConfig(cache_dir=tmp_path / "cache"), [SyntheticPrices()])
    a = _numbers(_run(tmp_path, "tabel", table, manager))
    b = _numbers(_run(tmp_path, "generic", generic, manager))
    assert len(a) > 1000 and set(a) == set(b)
    diff = [k for k in a if not (a[k] == b[k] or (isinstance(a[k], float) and math.isnan(a[k]) and math.isnan(b[k])))]
    assert diff == [], diff[:10]


def test_the_manual_layer_is_what_the_table_row_gave() -> None:
    """Stratul manual acoperă fiecare câmp pe instrument al configurației (în afara celor care vin din regulile de cont
    ale profilului: comision, conversie, taxe, minimul de spread)."""
    on_row = {"financing_daily_rate", "swap_days_per_year", "leverage", "min_trade_value", "lot_step"}
    assert on_row == set(MANUAL_FIELDS) and on_row <= set(InstrumentConfig.__dataclass_fields__)
