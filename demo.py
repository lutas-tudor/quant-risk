"""demo.py — modul demo: un raport complet pe date de PROBĂ incluse în program, fără rețea (misiunea 7, 1.3).

Prețurile din ``samples/DEMO.DE.csv`` sunt SINTETICE (generate determinist, nu de pe bursă). Setup-ul e un CFD cu
costuri exemplu (spread 0,2%, levier 5, finanțare 6% pe an), cu țintă +12% și stop −6% față de ultima închidere,
pe contul exemplu de 10 000 EUR. Rezultatul e marcat „DATE DE PROBĂ” sus în raport și în prompt și nu intră în jurnal
sau în istoricul rulărilor. Datele sunt citite doar prin ``CsvProvider`` (niciun apel la Yahoo).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Callable

from data_manager import CsvProvider, DataManager, DataManagerConfig
from instrument import NOMINAL_CAPITAL, InstrumentConfig
from pipeline import AnalysisResult, build_configs, run_full_analysis
from prompt_generator import PromptConfig
from sizing import TradeLevels
from i18n import lazy_texts, t

ROOT = Path(__file__).resolve().parent
SAMPLES_DIR = ROOT / "samples"
DEMO_SYMBOL = "DEMO.DE"
DEMO_TARGET, DEMO_STOP = 0.12, 0.06
DEMO_PATHS = 2000
DEMO_INSTRUMENT = InstrumentConfig("cfd", spread_pct=0.002, leverage=5.0, financing_annual_rate=0.06,
                                   margin_closeout_level=0.5)


#: Simbolul al cărui rând de costuri îl folosește demo-ul pe profilul utilizatorului (CFD pe o acțiune germană).
PROFILE_COST_SYMBOL = "SAP.DE"


def profile_banner(broker_label: str, cost_symbol: str, in_table: bool) -> str:
    """Banda demo-ului pe profilul utilizatorului (asistentul de broker, pasul „Gata”)."""
    where = (t("demo.profile_banner.randul_cfd_din", cost_symbol=cost_symbol) if in_table else
             t("demo.profile_banner.valorile_profilului_pent", cost_symbol=cost_symbol))
    return (t("demo.profile_banner.date_de_proba", broker_label=broker_label, where=where))


def is_sample(symbol: str, csv_dir: Path | str | None) -> bool:
    """``DEMO.DE`` citit din ``samples/`` (comanda de probă din README): prețuri sintetice cu date fixe → fără
    verificarea vârstei, cu nota „date de probă” (misiunea 19)."""
    if csv_dir is None or symbol.strip().upper() != DEMO_SYMBOL:
        return False
    try:
        return Path(csv_dir).resolve() == SAMPLES_DIR.resolve()
    except OSError:
        return False


def run_demo(out_dir: Path | str, n_paths: int = DEMO_PATHS,
             progress: Callable[[float, str], None] | None = None, instrument: InstrumentConfig | None = None,
             cost_sources: object | None = None, banner: str | None = None) -> AnalysisResult:
    """Analiza demo, cu raportul și promptul scrise în ``out_dir`` (cache-ul de date: un director temporar).
    ``instrument`` / ``cost_sources`` / ``banner``: demo-ul pe profilul de broker al utilizatorului (implicit:
    costurile exemplu din :data:`DEMO_INSTRUMENT`)."""
    with tempfile.TemporaryDirectory(prefix="qr_demo_") as tmp:
        manager = DataManager(DataManagerConfig(cache_dir=Path(tmp) / "cache"), [CsvProvider(SAMPLES_DIR)])
        last = float(manager.load(DEMO_SYMBOL).frame["Close"].iloc[-1])
        sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"1m": 1 / 12, "3m": 0.25, "6m": 0.5,
                                                                          "1y": 1.0},
                                          n_paths=n_paths, seed=42)
        return run_full_analysis(
            DEMO_SYMBOL, manager, levels=TradeLevels(last, last * (1 + DEMO_TARGET), last * (1 - DEMO_STOP)),
            capital=NOMINAL_CAPITAL, sim_config=sim_cfg, risk_config=risk_cfg,
            prompt_config=PromptConfig(focus_horizon="1y"), out_dir=out_dir, copy_prompt=False, journal_db=None,
            archive=False, instrument=instrument or DEMO_INSTRUMENT, replay=True, sensitivity=True,
            progress=progress, data_note=banner or t("demo.demo_banner"), cost_sources=cost_sources,
            view="simple",  # demo-ul e o primă privire: „Pe scurt” întâi (comutatorul arată restul)
            data_age=False,  # misiunea 19: datele sintetice au date fixe — fără „date vechi / expirate”, banda le marchează
        )


#: Constantele de text, în limba curentă la fiecare citire (vezi ``i18n.lazy_texts``).
__getattr__ = lazy_texts(__name__, {
    "DEMO_BANNER": "demo.demo_banner",
})


__all__ = ["DEMO_SYMBOL", "is_sample", "profile_banner", "PROFILE_COST_SYMBOL", "run_demo", "SAMPLES_DIR"]
