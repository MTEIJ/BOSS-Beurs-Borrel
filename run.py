"""Start the BOSS Beurs Borrel.

    python run.py                 uses config.yaml
    python run.py my-config.yaml  uses another config file
"""
from __future__ import annotations

import asyncio
import logging
import socket
import sys
import webbrowser
from pathlib import Path

import uvicorn

from beurs.app import create_apps
from beurs.config import ConfigError, load_config
from beurs.setup_wizard import run_wizard


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


async def main(config_path: Path) -> int:
    if not config_path.exists():
        run_wizard(config_path)
    try:
        cfg = load_config(config_path)
        if cfg.mode != "demo":
            cfg.api_key()  # fail early with a clear message
    except ConfigError as e:
        print(f"\n  Config problem: {e}\n")
        return 1

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    for w in cfg.warnings:
        logging.warning(w)

    main_app, public_app = create_apps(cfg)
    s = cfg.server
    main_srv = uvicorn.Server(uvicorn.Config(main_app, host=s.host, port=s.port, log_level="warning"))
    pub_srv = uvicorn.Server(uvicorn.Config(public_app, host="127.0.0.1", port=s.public_port, log_level="warning"))
    pub_srv.install_signal_handlers = lambda: None  # main server handles Ctrl+C

    ip = lan_ip()
    print(f"""
  ==============================================
   BOSS BEURS BORREL  -  mode: {cfg.mode}
  ==============================================
   Admin (keep private)  http://{ip}:{s.port}/admin
   TV ticker (local)     http://{ip}:{s.port}/ticker
   Till (tablet app)     http://{ip}:{s.port}   <- type this address in the BOSS Beurs Kassa app
   Public link           {('shown in /admin once ' + cfg.tunnel.provider + ' is connected') if cfg.tunnel.provider != 'none' else 'off (tunnel.provider: none)'}

   Admin PIN: {s.admin_pin}   Till PIN: {s.till_pin or "(same as admin - set server.till_pin)"}
   Stop: press Ctrl+C here (in zettle-write mode this restores the original prices).
""")

    async def run_public():
        await pub_srv.serve()

    pub_task = asyncio.create_task(run_public())
    webbrowser.open(f"http://127.0.0.1:{s.port}/ticker")
    webbrowser.open(f"http://127.0.0.1:{s.port}/admin")
    try:
        await main_srv.serve()
    finally:
        pub_srv.should_exit = True
        await pub_task
    return 0


if __name__ == "__main__":
    path = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "config.yaml")
    sys.exit(asyncio.run(main(path)))
