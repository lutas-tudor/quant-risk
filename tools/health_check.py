"""tools/health_check.py — verificarea instalării (rulată de ``install.bat``), fără rețea și fără date personale.

Importă modulele, apoi face o analiză completă pe datele SINTETICE din ``samples/DEMO.DE.csv`` (nu sunt prețuri
reale), într-un director temporar: simulări, costuri de exemplu, raport HTML, prompt. Ieșire 0 = instalarea merge.
Rulare: ``python tools/health_check.py``.
"""

from __future__ import annotations

import importlib
import py_compile
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import i18n  # noqa: E402 - după calea spre program
from i18n import t  # noqa: E402

MODULES = ("numpy", "pandas", "scipy", "arch", "quantstats", "matplotlib", "pyarrow", "yfinance", "pyperclip",
           "streamlit", "analyze", "pipeline", "simulation", "report_builder", "services", "profile_wizard")
#: Scripturi care rulează la import (interfața Streamlit): doar compilate, nu importate.
COMPILED = ("app.py",)


def main() -> int:
    from console import ensure_utf8_stdio

    i18n.init_cli()
    ensure_utf8_stdio()
    print(f"Python {sys.version.split()[0]} — {sys.executable}")
    failed = []
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - raportăm orice modul lipsă
            failed.append(f"{name}: {type(exc).__name__}: {exc}")
    for name in COMPILED:
        try:
            py_compile.compile(str(ROOT / name), doraise=True, cfile=str(Path(tempfile.gettempdir()) / "qr_app.pyc"))
        except py_compile.PyCompileError as exc:
            failed.append(f"{name}: {exc.msg}")
    if failed:
        print(t("health_check.main.module_care_nu") + "\n  ".join(failed))
        return 1
    print(t("health_check.main.modules", imported=len(MODULES), compiled=len(COMPILED)))
    from data_manager import CsvProvider, DataManager, DataManagerConfig
    from instrument import InstrumentConfig
    from pipeline import build_configs, run_full_analysis
    from sizing import TradeLevels

    samples = ROOT / "samples"
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        dm = DataManager(DataManagerConfig(cache_dir=Path(tmp) / "cache"), [CsvProvider(samples)])
        last = float(dm.load("DEMO.DE").frame["Close"].iloc[-1])
        sim_cfg, risk_cfg = build_configs(periods_per_year=252, horizons={"3m": 0.25, "1y": 1.0}, n_paths=500, seed=1)
        res = run_full_analysis("DEMO.DE", dm, levels=TradeLevels(last, last * 1.15, last * 0.93), capital=10_000.0,
                                sim_config=sim_cfg, risk_config=risk_cfg, out_dir=Path(tmp) / "reports",
                                copy_prompt=False, journal_db=None, archive=False,
                                instrument=InstrumentConfig("shares", spread_pct=0.001))
        ok = res.html_path.is_file() and res.prompt and res.execution is not None
    print(t("health_check.main.analiza_de_proba", p1="OK" if ok else t("health_check.main.esuat"),
            p2=time.perf_counter() - started))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
