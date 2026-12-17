"""tools/smoke_streamlit.py — test de fum cu server Streamlit REAL (nu AppTest).

Pornește ``app.py`` headless pe un port liber, verifică ``/_stcore/health`` și pagina principală (HTTP 200), apoi
oprește serverul și verifică că procesul nu mai rulează și că portul s-a eliberat. Directoarele aplicației sunt
temporare (variabilele ``QUANT_RISK_*``): datele, rapoartele și ``instrument.toml`` ale utilizatorului nu sunt atinse.

Utilizare::

    python tools/smoke_streamlit.py            # cod de ieșire 0 = trecut
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import i18n  # noqa: E402 - după calea spre program
from i18n import t  # noqa: E402
STARTUP_SECONDS = 120


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http_get(url: str, timeout: float = 5.0) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - adresă locală
        return resp.status, resp.read(2000).decode("utf-8", errors="replace")


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


RELEASE_SECONDS = 15


def wait_port_closed(port: int, seconds: float = RELEASE_SECONDS) -> float | None:
    """Câte secunde a durat eliberarea portului (``None`` = încă ocupat după ``seconds``).

    Pe Windows ``python.exe`` din venv e un lansator, iar serverul rulează într-un proces-copil oprit imediat DUPĂ
    lansator: portul se poate elibera cu puțin după ``proc.wait()``, deci o singură verificare imediată poate da un
    fals „ocupat” (văzut la 21.10.2026: portul era liber câteva momente mai târziu, fără niciun proces rămas). Timpul
    întors e începutul sondei care a găsit portul liber: pe Windows o conectare refuzată durează ~1 s, care nu se
    numără.
    """
    start = time.monotonic()
    while True:
        probe = time.monotonic()
        if not port_open(port):
            return probe - start
        if probe - start > seconds:
            return None
        time.sleep(0.25)


def main() -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from console import ensure_utf8_stdio

    i18n.init_cli()

    ensure_utf8_stdio()  # „→” și diacriticele cad cu cp1252 când ieșirea e redirecționată
    port = free_port()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        env = {**os.environ, "QUANT_RISK_DATA_DIR": str(base / "data"), "QUANT_RISK_REPORTS_DIR": str(base / "reports"),
               "QUANT_RISK_INSTRUMENT_TOML": str(base / "instrument.toml"), "PYTHONIOENCODING": "utf-8"}
        log = base / "streamlit.log"
        cmd = [sys.executable, "-m", "streamlit", "run", str(ROOT / "app.py"), "--server.headless", "true",
               "--server.port", str(port), "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false"]
        with open(log, "w", encoding="utf-8") as out:
            proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
            health: tuple[int, str] | None = None
            page: tuple[int, str] | None = None
            try:
                deadline = time.monotonic() + STARTUP_SECONDS
                while time.monotonic() < deadline and proc.poll() is None:
                    try:
                        health = http_get(f"http://127.0.0.1:{port}/_stcore/health")
                        break
                    except (urllib.error.URLError, ConnectionError, TimeoutError):
                        time.sleep(0.5)
                if health is not None:
                    page = http_get(f"http://127.0.0.1:{port}/")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=30)
        stopped = proc.poll() is not None
        waited = wait_port_closed(port)
        released = waited is not None
        health_text = f"{health[0]} ({health[1].strip()})" if health else t("smoke.main.fara_raspuns")
        page_text = str(page[0]) if page else t("smoke.main.fara_raspuns")
        release_text = (t("smoke.main.da_dupa_s", waited=waited) if released else t("smoke.main.nu_inca_ocupat",
                                                                       release_seconds=RELEASE_SECONDS))
        print(t("smoke.main.port_stcore_health", port=port, health_text=health_text, page_text=page_text,
                p1=t("installer.doctor_lines.yes" if stopped else "smoke.main.no"), release_text=release_text))
        ok = bool(health and health[0] == 200 and page and page[0] == 200 and stopped and released)
        if not ok:
            print(log.read_text(encoding="utf-8", errors="replace")[-3000:])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
