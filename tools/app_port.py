"""tools/app_port.py — verifică dacă portul interfeței Streamlit e deja ocupat (folosit de ``run_app.bat``).

Portul vine din ``.streamlit/config.toml`` (``[server] port``), altfel 8501 (implicitul Streamlit). Codul de ieșire:
0 = portul e LIBER (``run_app.bat`` pornește serverul), 1 = OCUPAT (probabil aplicația rulează deja: mesaj și adresa,
fără al doilea server). Rulare: ``python tools/app_port.py [--server.port N]``.
"""

from __future__ import annotations

import socket
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import i18n  # noqa: E402 - după calea spre program
from i18n import t  # noqa: E402

DEFAULT_PORT = 8501  # implicitul Streamlit
CONFIG = ROOT / ".streamlit" / "config.toml"


def configured_port(config: Path = CONFIG) -> int:
    """``[server] port`` din configurația Streamlit, altfel :data:`DEFAULT_PORT` (și la un fișier ilizibil)."""
    try:
        data = tomllib.loads(config.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return DEFAULT_PORT
    port = data.get("server", {}).get("port", DEFAULT_PORT)
    return int(port) if isinstance(port, int) and 0 < port < 65536 else DEFAULT_PORT


def port_in_use(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    """``True`` dacă ceva ascultă deja pe ``host:port`` (o conexiune TCP reușește)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


def port_from_args(argv: list[str]) -> int | None:
    """Portul cerut explicit: un număr singur (``app_port.py 8502``) sau ``--server.port N`` / ``--server.port=N`` din
    argumentele date lui ``run_app.bat``; ``None`` = cel din configurație."""
    if len(argv) == 1 and argv[0].isdigit():
        return int(argv[0])
    for i, a in enumerate(argv):
        if a == "--server.port" and i + 1 < len(argv) and argv[i + 1].isdigit():
            return int(argv[i + 1])
        if a.startswith("--server.port=") and a.split("=", 1)[1].isdigit():
            return int(a.split("=", 1)[1])
    return None


def main(argv: list[str] | None = None) -> int:
    i18n.init_cli()
    port = port_from_args(list(argv or [])) or configured_port()
    if not port_in_use(port):
        return 0
    print(t("app_port.main.portul_e_deja", port=port))
    print(t("app_port.main.open", port=port))
    print(t("app_port.main.daca_vrei_sa"))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
