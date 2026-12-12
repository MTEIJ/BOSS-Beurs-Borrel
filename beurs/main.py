"""Start the beurs: BOSS-Beurs.exe / python run.py. Opens admin in your normal browser.

The exe has no terminal: a BOSS icon in the system tray (next to the clock) shows it's running and
has Open admin / TV screen / Stop. From source (python run.py) the terminal does that job.
--headless: no browser, no tray.

Everything lives next to the program: .env (keys/PINs/links) and data/ (layout, settings, exports).
The first start opens the setup page; after saving it the beurs starts by itself.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, updater
from .app import add_security_headers, create_apps
from .config import ConfigError
from .setup import add_setup_routes
from .store import is_configured, load

log = logging.getLogger("beurs")
PORT = int(os.environ.get("PORT", "8000"))


def app_root() -> Path:
    """Folder of BOSS-Beurs.exe, or the repository when run from source (BOSS_HOME overrides)."""
    if os.environ.get("BOSS_HOME"):
        return Path(os.environ["BOSS_HOME"]).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def make_server(app, host: str, port: int) -> uvicorn.Server:
    # proxy_headers=False: never take the client address from X-Forwarded-For. Requests through
    # cloudflared must keep 127.0.0.1 as their address, or the app can't tell they came through the
    # tunnel (and would skip the Cloudflare Access check and the private-link start page).
    return uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning", proxy_headers=False))


class Runner:
    """Runs the servers; restarts them when the setup changes; stops cleanly (restores Zettle prices)."""

    def __init__(self, root: Path):
        self.root = root
        self.loop: asyncio.AbstractEventLoop | None = None
        self.restart = asyncio.Event()
        self.quit = False
        self.servers: list[uvicorn.Server] = []
        self.ready = threading.Event()
        self.start_page = "/admin"
        self.problem = ""
        self.failed = False
        self.respawn: Path | None = None     # start this exe after closing (self-update)
        self.done = threading.Event()

    def request_restart(self):
        if self.loop:
            self.loop.call_soon_threadsafe(self.restart.set)

    def stop(self):
        self.quit = True
        self.request_restart()

    async def run(self):
        try:
            await self._run()
        finally:
            self.done.set()

    async def _run(self):
        self.loop = asyncio.get_running_loop()
        while not self.quit:
            self.restart.clear()
            self.servers = self._build()
            tasks = [asyncio.create_task(s.serve()) for s in self.servers]
            for s in self.servers:
                s.install_signal_handlers = lambda: None
            waiter = asyncio.create_task(self.restart.wait())
            self.ready.set()
            done, _ = await asyncio.wait([waiter, *tasks], return_when=asyncio.FIRST_COMPLETED)
            for s in self.servers:
                s.should_exit = True
            await asyncio.gather(*tasks, return_exceptions=True)
            waiter.cancel()
            if not self.restart.is_set() and not self.quit:
                # a server stopped by itself (e.g. Zettle unreachable at start-up): show the setup page
                self.failed = True
                await asyncio.sleep(1)

    def _build(self) -> list[uvicorn.Server]:
        on_saved = self.request_restart
        cfg = None
        if self.failed:
            self.failed = False
            self.problem = ("The beurs could not start. Check the Zettle API key and the internet connection, "
                            "then press Save & start again.")
        elif is_configured(self.root):
            try:
                cfg = load(self.root)
                if not cfg.sales.demo:
                    cfg.api_key()
                self.problem = ""
            except ConfigError as e:
                self.problem = str(e)
                cfg = None
        if cfg is None:
            app = FastAPI(title="BOSS Beurs Borrel setup", docs_url=None, redoc_url=None, openapi_url=None)
            add_security_headers(app)
            app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
            app.add_api_route("/", lambda: RedirectResponse("/setup"), include_in_schema=False)
            add_setup_routes(app, self.root, on_saved, problem=lambda: self.problem)
            self.start_page = "/setup"
            log.warning("Not set up yet: open http://127.0.0.1:%d/setup", PORT)
            return [make_server(app, "127.0.0.1", PORT)]

        for w in cfg.warnings:
            log.warning(w)
        main_app, public_app = create_apps(cfg, on_restart=on_saved)
        add_setup_routes(main_app, self.root, on_saved)
        self._add_update_routes(main_app, cfg)
        s = cfg.server
        # with a private link, admin/till go through the tunnel: don't open port 8000 to the (shared) Wi-Fi
        host = "127.0.0.1" if s.private_hostname else s.host
        self.start_page = "/admin"
        self._print_banner(cfg)
        return [make_server(main_app, host, s.port),
                make_server(public_app, "127.0.0.1", s.public_port)]

    def _add_update_routes(self, app: FastAPI, cfg):
        def admin(x_admin_pin: str = Header(default="")):
            if not hmac.compare_digest(x_admin_pin.encode(), str(cfg.server.admin_pin).encode()):
                raise HTTPException(401, "Wrong PIN")

        @app.get("/api/admin/update", dependencies=[Depends(admin)])
        async def check_update():
            info = await updater.latest() if updater.can_update() else None
            return {"current": __version__, "can_update": updater.can_update(), "latest": info}

        @app.post("/api/admin/quit", dependencies=[Depends(admin)])
        async def quit_program():
            """Stop the whole program (Zettle prices are put back first)."""
            self.loop.call_later(0.3, self.stop)
            return {"ok": True}

        @app.post("/api/admin/update", dependencies=[Depends(admin)])
        async def do_update():
            if app.state.market.running:
                raise HTTPException(409, "Close the beurs first")
            info = await updater.latest()
            if not info or not info["newer"]:
                raise HTTPException(400, "Already the newest version")
            try:
                self.respawn = await updater.install(info)
            except Exception as e:
                raise HTTPException(502, f"Update failed: {e}")
            self.loop.call_later(0.5, self.stop)
            return {"ok": True, "version": info["version"]}

    def _print_banner(self, cfg):
        s = cfg.server
        if s.private_hostname:
            till = "https://" + s.private_hostname.removeprefix("https://").rstrip("/")
        else:
            till = f"http://{lan_ip()}:{s.port}"
        print(f"""
  =============================================
   BOSS BEURS BORREL {__version__}  -  {_selling(cfg)}
  =============================================
   Admin        http://127.0.0.1:{s.port}/admin
   TV screen    http://127.0.0.1:{s.port}/ticker
   Till (tablet app)  {till}
   Public link  {('https://' + cfg.tunnel.cloudflare_hostname) if cfg.tunnel.cloudflare_hostname else 'off'}

   Keep this window open during the borrel.
   To stop: close this window (or press Ctrl+C). Zettle prices go back to normal.
""", flush=True)


def _selling(cfg) -> str:
    if cfg.sales.demo:
        return "demo"
    ways = (["tablet till"] if cfg.sales.till else []) + (["Zettle app (prices pushed)"] if cfg.sales.zettle_prices else [])
    return " + ".join(ways) or "Zettle app (normal prices)"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # no console (e.g. started without one): give print() and uvicorn's log formatter somewhere harmless to write
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    root = app_root()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        from logging.handlers import RotatingFileHandler
        (root / "data").mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(root / "data" / "beurs.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S",
                        handlers=handlers)
    updater.cleanup_old()
    headless = "--headless" in argv
    if not headless and _already_running():
        webbrowser.open(f"http://127.0.0.1:{PORT}/admin")      # double-clicked twice: just open it
        return 0
    if not headless and _update_at_start():
        return 0                                               # the new version has been started
    runner = Runner(root)
    if os.name == "nt":
        _stop_on_console_close(runner)
    thread = threading.Thread(target=lambda: asyncio.run(runner.run()), daemon=True)
    thread.start()
    runner.ready.wait(30)
    if not headless:
        webbrowser.open(f"http://127.0.0.1:{PORT}{runner.start_page}")
        if _run_tray(runner, root):           # blocks until "Stop" (or the program stops by itself)
            runner.done.wait(60)
            return _respawn(runner)
    try:
        while not runner.done.wait(0.5):
            pass
    except KeyboardInterrupt:
        print("\n  Stopping... (putting the Zettle prices back if needed)", flush=True)
        runner.stop()
        runner.done.wait(60)
    return _respawn(runner)


def _update_at_start() -> bool:
    """Exe only: a newer version on GitHub? Download it, swap and start it. Never blocks the start
    for long: offline or slow -> just start this version."""
    if not updater.can_update() or os.environ.get("BOSS_JUST_UPDATED") or os.environ.get("BOSS_NO_UPDATE"):
        return False

    async def go():
        info = await asyncio.wait_for(updater.latest(), 8)
        if not info or not info["newer"]:
            return None
        log.warning("Updating to %s ...", info["version"])
        return await asyncio.wait_for(updater.install(info), 180)

    try:
        new_exe = asyncio.run(go())
    except Exception as e:
        log.warning("Update at start skipped: %s", e)
        return False
    if not new_exe:
        return False
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if sys.stdout and sys.stdout.isatty() else 0
    subprocess.Popen([str(new_exe), *sys.argv[1:]], close_fds=True, creationflags=flags,
                     env={**os.environ, "BOSS_JUST_UPDATED": "1"})
    return True


def _already_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


def _run_tray(runner: Runner, root: Path) -> bool:
    """System-tray icon for the exe (no terminal). Returns False when there's no tray (e.g. from source)."""
    if not getattr(sys, "frozen", False) and "--tray" not in sys.argv:
        return False
    try:
        import pystray
        from PIL import Image
    except Exception as e:
        log.info("No tray icon: %s", e)
        return False
    logo = Image.open(Path(__file__).parent / "static" / "logo.png").convert("RGBA")
    side = max(logo.size)
    icon_img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    icon_img.paste(logo, ((side - logo.width) // 2, (side - logo.height) // 2))
    url = f"http://127.0.0.1:{PORT}"

    def open_page(path):
        return lambda icon, item: webbrowser.open(url + path)

    def stop(icon, item):
        icon.notify("Stopping - putting the normal prices back…", "BOSS Beurs")
        runner.stop()
        runner.done.wait(60)
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open admin", open_page("/admin"), default=True),
        pystray.MenuItem("TV screen", open_page("/ticker")),
        pystray.MenuItem("Setup", open_page("/setup")),
        pystray.MenuItem("Program folder", lambda icon, item: os.startfile(str(root)) if os.name == "nt" else None),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Stop BOSS Beurs", stop),
    )
    icon = pystray.Icon("boss-beurs", icon_img, f"BOSS Beurs Borrel {__version__}", menu)

    def started(icon):
        icon.visible = True
        try:
            icon.notify("Running - admin is open in your browser. Stop it here, next to the clock.", "BOSS Beurs")
        except Exception:
            pass
        # the program can also stop by itself (admin "Stop program", self-update): close the icon then
        threading.Thread(target=lambda: (runner.done.wait(), icon.stop()), daemon=True).start()

    icon.run(setup=started)
    return True


def _stop_on_console_close(runner: Runner) -> None:
    """Closing the black window: stop cleanly (Windows gives us a few seconds)."""
    try:
        import ctypes
        from ctypes import wintypes

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
        def handler(event):
            if event in (0, 1):            # Ctrl+C / Ctrl+Break: handled by KeyboardInterrupt
                return False
            runner.stop()                  # window closed, logoff or shutdown
            runner.done.wait(4.5)
            return True

        runner._console_handler = handler  # keep a reference
        ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)
    except Exception as e:
        log.info("No console close handler: %s", e)


def _respawn(runner: Runner) -> int:
    if runner.respawn:
        subprocess.Popen([str(runner.respawn)], close_fds=True, env={**os.environ, "BOSS_JUST_UPDATED": "1"})
    return 0
