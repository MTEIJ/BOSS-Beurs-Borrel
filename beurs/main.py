"""Start BOSS Beurs: BOSS-Beurs.exe / python run.py. Opens admin in your normal browser.

The exe has no terminal: a small BOSS Beurs window shows it's running and has Admin / TV screen /
Setup / Stop; closing it asks first. From source (python run.py) the terminal does that job.
--headless: no browser, no window.

Everything lives next to the program: .env (keys/PINs/links) and data/ (layout, settings, exports).
The first start opens the setup page; after saving it the program starts by itself.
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
from .app import add_security_headers, connect_links, create_apps, lan_ip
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
        self.links: dict | None = None
        self.update_progress = {"done": 0, "total": 0, "step": ""}   # "Update now" in admin     # addresses for the window (tablet, ...)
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
        self.links = connect_links(cfg)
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
            return {"current": __version__, "can_update": updater.can_update(), "latest": info,
                    "updated_from": os.environ.get("BOSS_UPDATED_FROM")}

        @app.get("/api/admin/update/progress", dependencies=[Depends(admin)])
        def update_progress():
            return self.update_progress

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
            p = self.update_progress
            p.update(done=0, total=0, step="downloading")
            try:
                self.respawn = await updater.install(info, lambda d, t: p.update(done=d, total=t))
            except Exception as e:
                p["step"] = ""
                log.warning("Update failed: %s", e)
                raise HTTPException(502, f"Update failed: {e}")
            p["step"] = "restarting"
            log.warning("Updated to %s, restarting as %s", info["version"], self.respawn.name)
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
   Kassa (tablet)  {till}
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
        if _run_window(runner, root):         # blocks until "Stop" (or the program stops by itself)
            runner.done.wait(60)
            return _respawn(runner)
    try:
        while not runner.done.wait(0.5):
            pass
    except KeyboardInterrupt:
        print("\n  Exiting... (putting the Zettle prices back if needed)", flush=True)
        runner.stop()
        runner.done.wait(60)
    return _respawn(runner)


def _update_at_start() -> bool:
    """Exe only: a newer version on GitHub? Download it, swap and start it. Never blocks the start
    for long: offline or slow -> just start this version."""
    if not updater.can_update() or os.environ.get("BOSS_JUST_UPDATED") or os.environ.get("BOSS_NO_UPDATE"):
        return False
    st = {"version": None, "done": 0, "total": 0, "finished": False, "exe": None, "error": None}

    async def go():
        info = await asyncio.wait_for(updater.latest(), 8)
        if not info or not info["newer"]:
            return None
        st["version"] = info["version"]
        log.warning("Updating to %s ...", info["version"])
        return await asyncio.wait_for(updater.install(info, lambda d, t: st.update(done=d, total=t)), 180)

    def work():
        try:
            st["exe"] = asyncio.run(go())
        except Exception as e:
            st["error"] = str(e)
            log.warning("Update at start skipped: %s", e)
        st["finished"] = True

    t = threading.Thread(target=work, daemon=True)
    t.start()
    while not st["finished"] and not st["version"]:      # only show a window once an update is found
        t.join(0.1)
    if st["version"]:
        _update_window(st)
    t.join()
    new_exe = st["exe"]
    if not new_exe:
        return False
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if sys.stdout and sys.stdout.isatty() else 0
    subprocess.Popen([str(new_exe), *sys.argv[1:]], close_fds=True, creationflags=flags,
                     env={**os.environ, "BOSS_JUST_UPDATED": "1", "BOSS_UPDATED_FROM": __version__})
    return True


def _update_window(st: dict) -> None:
    """Small window while a new version downloads at start-up: "Updating to 2.0.18 - 45%"."""
    if not getattr(sys, "frozen", False):
        return
    try:
        import tkinter as tk
    except Exception:
        return
    win = tk.Tk()
    win.title("BOSS Beurs - updating")
    win.configure(bg="#12070a")
    win.geometry("380x150")
    win.resizable(False, False)
    tk.Label(win, text=f"Updating BOSS Beurs to {st['version']}", bg="#7b1f2d", fg="#fff",
             font=("Georgia", 13, "bold"), anchor="w", padx=16, pady=10).pack(fill="x")
    msg = tk.Label(win, text="Downloading...", bg="#12070a", fg="#f6ecee", font=("Segoe UI", 11), anchor="w")
    msg.pack(fill="x", padx=16, pady=(14, 6))
    bar = tk.Canvas(win, height=10, bg="#26121a", highlightthickness=0)
    bar.pack(fill="x", padx=16)
    fill = bar.create_rectangle(0, 0, 0, 10, fill="#2fd47a", width=0)
    tk.Label(win, text="Don't close this window: BOSS Beurs starts by itself.", bg="#12070a", fg="#b79aa1",
             font=("Segoe UI", 9), anchor="w").pack(fill="x", padx=16, pady=(8, 0))
    win.protocol("WM_DELETE_WINDOW", lambda: None)      # closing halfway would leave no program

    def poll():
        if st["finished"]:
            win.destroy()
            return
        if st["total"]:
            pct = st["done"] * 100 // st["total"]
            bar.coords(fill, 0, 0, bar.winfo_width() * pct / 100, 10)
            msg.config(text=f"Downloading... {pct}%" if pct < 100 else "Installing and restarting...")
        win.after(150, poll)

    win.after(150, poll)
    win.mainloop()


def _already_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


def _run_window(runner: Runner, root: Path) -> bool:
    """A normal program window for the exe, so it is clear the beurs is running. Closing it asks first.
    Returns False when there is no window (from source without --window, or no Tk)."""
    if not getattr(sys, "frozen", False) and "--window" not in sys.argv:
        return False
    try:
        import tkinter as tk
        from tkinter import messagebox
    except Exception as e:
        log.info("No window: %s", e)
        return False
    import json
    import urllib.request

    RED, BG, PANEL, TEXT, MUTED = "#7b1f2d", "#12070a", "#1d0c10", "#f6ecee", "#b79aa1"
    url = f"http://127.0.0.1:{PORT}"
    win = tk.Tk()
    win.title("BOSS Beurs")
    win.configure(bg=BG)
    win.geometry("440x436" if os.environ.get("BOSS_UPDATED_FROM") else "440x400")
    win.resizable(False, False)
    static = Path(__file__).parent / "static"
    try:
        win.iconphoto(True, tk.PhotoImage(file=str(static / "logo.png")))
    except Exception:
        pass

    head = tk.Frame(win, bg=RED)
    head.pack(fill="x")
    try:
        logo = tk.PhotoImage(file=str(static / "logo-white.png")).subsample(4, 4)
        tk.Label(head, image=logo, bg=RED).pack(side="left", padx=(14, 8), pady=10)
        win._logo = logo
    except Exception:
        pass
    tk.Label(head, text="Beurs", bg=RED, fg="#fff", font=("Georgia", 16, "bold")).pack(side="left")
    tk.Label(head, text=__version__, bg=RED, fg="#f1d3d9", font=("Segoe UI", 9)).pack(side="right", padx=14)
    if os.environ.get("BOSS_UPDATED_FROM"):
        tk.Label(win, text=f"Updated to {__version__} (was {os.environ['BOSS_UPDATED_FROM']})", bg="#2a2412",
                 fg="#f3c969", font=("Segoe UI", 10, "bold"), anchor="w", padx=16, pady=6).pack(fill="x")

    status = tk.Label(win, text="Running", bg=BG, fg="#2fd47a", font=("Segoe UI", 13, "bold"), anchor="w")
    status.pack(fill="x", padx=16, pady=(14, 0))
    tk.Label(win, text="Keep this window open during the borrel.", bg=BG, fg=MUTED,
             font=("Segoe UI", 10), anchor="w").pack(fill="x", padx=16, pady=(2, 10))

    def button(parent, text, cmd, bg=PANEL, fg=TEXT):
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=RED, activeforeground="#fff",
                         relief="flat", bd=0, highlightthickness=0, font=("Segoe UI", 11, "bold"), padx=12, pady=8,
                         cursor="hand2")

    tablet = tk.Frame(win, bg=BG)
    tablet.pack(fill="x", padx=16, pady=(0, 10))
    tk.Label(tablet, text="Kassa tablet", bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(side="left")
    tablet_addr = tk.StringVar(value="...")
    tk.Entry(tablet, textvariable=tablet_addr, state="readonly", readonlybackground=PANEL, fg=TEXT, relief="flat",
             font=("Segoe UI", 11, "bold"), width=30).pack(side="left", padx=(8, 0), ipady=3)
    public = {"url": None}

    grid = tk.Frame(win, bg=BG)
    grid.pack(fill="x", padx=16)
    for i, (text, path) in enumerate((("Admin", "/admin"), ("TV screen", "/ticker"), ("Setup", "/setup"))):
        button(grid, text, lambda p=path: webbrowser.open(url + p)).grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
        grid.columnconfigure(i, weight=1)
    pub_btn = button(grid, "Public link", lambda: public["url"] and webbrowser.open(public["url"] + "/ticker"))
    pub_btn.config(state="disabled")
    pub_btn.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
    button(grid, "Program folder", lambda: os.startfile(str(root)) if os.name == "nt" else None).grid(
        row=1, column=2, sticky="ew", padx=(6, 0), pady=(6, 0))
    stop_btn = button(win, "Exit BOSS Beurs", lambda: ask_stop(), bg="#5b1520")
    stop_btn.pack(fill="x", padx=16, pady=(16, 0))

    stopping = {"on": False}

    def ask_stop():
        if stopping["on"]:
            return
        if not messagebox.askyesno("Exit BOSS Beurs?",
                                   "The TV screen and the Kassa stop working.\n"
                                   "Normal prices go back into Zettle.\n\nExit BOSS Beurs?",
                                   icon="warning", default="no", parent=win):
            return
        stopping["on"] = True
        status.config(text="Exiting - putting the normal prices back...", fg="#f3c969")
        stop_btn.config(state="disabled")
        threading.Thread(target=runner.stop, daemon=True).start()

    def refresh():
        if runner.done.is_set():          # stopped (here, from admin, or for an update)
            win.destroy()
            return
        if not stopping["on"]:
            try:
                with urllib.request.urlopen(url + "/api/state?history=false", timeout=1) as r:
                    st = json.load(r)
                public["url"] = (st.get("public") or {}).get("url")
                pub_btn.config(state="normal" if public["url"] else "disabled")
                links = runner.links or {}
                tablet_addr.set(links.get("tablet") or "set a private link on the setup page")
                text = "Running - crash!" if st.get("crash") else "Running - market open" if st.get("running") else "Running - market closed"
                status.config(text=text, fg="#2fd47a")
            except Exception:
                status.config(text="Running - starting up..." if not runner.failed else "Running - see the setup page", fg="#f3c969")
        win.after(2000, refresh)

    win.protocol("WM_DELETE_WINDOW", ask_stop)
    win.after(500, refresh)
    win.mainloop()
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
        subprocess.Popen([str(runner.respawn)], close_fds=True, env={**os.environ, "BOSS_JUST_UPDATED": "1", "BOSS_UPDATED_FROM": __version__})
    return 0
