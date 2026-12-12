"""Public link for the screens (and the private admin + Kassa link) via Cloudflare Tunnel.

`cloudflared` runs next to the app:
  * with a tunnel token (set up once in the Cloudflare dashboard):
        TUNNEL_TOKEN=<token> cloudflared tunnel --no-autoupdate run
    -> fixed links on your own domain. Routes in the dashboard:
         public  link (screens)    -> http://127.0.0.1:<public_port>
         private link (admin + Kassa) -> http://127.0.0.1:<port>   (behind Cloudflare Access)
  * without a token ("quick tunnel"):
        cloudflared tunnel --no-autoupdate --url http://127.0.0.1:<public_port>
    -> https://<random>.trycloudflare.com, a new link every start.

Low maintenance: cloudflared is downloaded automatically (Windows/Linux) into data/tools and
refreshed every few weeks, because Cloudflare stops supporting versions older than about a year.
"""
from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

log = logging.getLogger("beurs.tunnel")

# cloudflared is a console program: without this Windows opens a terminal window for it
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
TOOLS_DIR: Path | None = None          # set from the config (data/tools); tests point it elsewhere
REFRESH_DAYS = 45
DOWNLOADS = {
    ("Windows", "AMD64"): "cloudflared-windows-amd64.exe",
    ("Windows", "x86"): "cloudflared-windows-386.exe",
    ("Linux", "x86_64"): "cloudflared-linux-amd64",
    ("Linux", "aarch64"): "cloudflared-linux-arm64",
}


def _exe_name() -> str:
    return "cloudflared.exe" if os.name == "nt" else "cloudflared"


def find_exe(name: str = "cloudflared") -> str | None:
    """data/tools first, then a copy bundled in the exe, then PATH."""
    dirs = [d for d in (TOOLS_DIR, Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else None) if d]
    for d in dirs:
        for cand in (d / f"{name}.exe", d / name):
            if cand.is_file():
                return str(cand)
    return shutil.which(name)


async def ensure_cloudflared() -> str | None:
    """Download (or refresh) cloudflared into data/tools. Returns its path, or None if not possible."""
    asset = DOWNLOADS.get((platform.system(), platform.machine()))
    target = TOOLS_DIR / _exe_name() if TOOLS_DIR else None
    if target and asset:
        fresh = target.is_file() and time.time() - target.stat().st_mtime < REFRESH_DAYS * 86400
        if not fresh:
            import httpx
            url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{asset}"
            try:
                log.warning("Downloading the latest cloudflared ...")
                async with httpx.AsyncClient(timeout=120, follow_redirects=True) as http:
                    r = await http.get(url)
                    r.raise_for_status()
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_suffix(".download")
                tmp.write_bytes(r.content)
                tmp.chmod(0o755)
                tmp.replace(target)
            except Exception as e:
                log.error("Could not download cloudflared (%s) - using the copy we have, if any", e)
    return find_exe()


class CloudflareTunnel:
    quick_re = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

    def __init__(self, local_port: int, token: str = "", hostname: str = "", download: bool = False):
        self.local_port = local_port
        self.token = (token or os.environ.get("CLOUDFLARE_TUNNEL_TOKEN", "")).strip()
        self.hostname = hostname.strip().removeprefix("https://").rstrip("/")
        self.download = download
        self.url: str | None = None
        self.status = "starting"
        self.connected_at: float | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None
        self._health: asyncio.Task | None = None

    def command(self, exe: str | None = None) -> list[str]:
        exe = exe or find_exe() or "cloudflared"
        if self.token:
            return [exe, "tunnel", "--no-autoupdate", "run"]          # token goes via TUNNEL_TOKEN
        return [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.local_port}"]

    def env(self) -> dict | None:
        return {**os.environ, "TUNNEL_TOKEN": self.token} if self.token else None

    def info(self) -> dict:
        return {"url": self.url, "status": self.status, "persistent": bool(self.token), "expires_in": None}

    def start(self):
        self._task = asyncio.create_task(self._run())
        if self.token and self.hostname:
            self._health = asyncio.create_task(self._check())

    async def stop(self):
        for t in (self._task, self._health):
            if t:
                t.cancel()
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()

    async def _run(self):
        exe = await ensure_cloudflared() if self.download else find_exe()
        if not exe:
            self.status = "cloudflared not found and could not be downloaded - check the internet connection"
            log.error(self.status)
            return
        backoff = 2
        while True:
            self.status = "connecting"
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    *self.command(exe), env=self.env(), stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **NO_WINDOW)
                async for raw in self._proc.stdout:
                    line = raw.decode(errors="replace").strip()
                    if not line:
                        continue
                    log.debug("cloudflared: %s", line)
                    if self.token and "Registered tunnel connection" in line and self.status != "online":
                        # named tunnels print no URL; "online" once the public link itself answers (_check)
                        self.status = "connector running - checking https://%s ..." % self.hostname
                    m = self.quick_re.search(line)
                    if m and not self.token and self.status != "online":
                        self.url, self.status, self.connected_at, backoff = m.group(0), "online", time.time(), 2
                        log.warning("Public screen URL: %s/ticker", self.url)
                await self._proc.wait()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.error("Tunnel error: %s", e)
            self.status = "reconnecting"
            self.url = None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    async def _check(self):
        """Ask the public link itself every 20 s instead of trusting log wording."""
        import httpx
        fails = 0
        async with httpx.AsyncClient(timeout=8, follow_redirects=True) as http:
            while True:
                try:
                    r = await http.get(f"https://{self.hostname}/api/state?history=false")
                    ok = r.status_code == 200 and "drinks" in r.text
                except Exception:
                    ok = False
                fails = 0 if ok else fails + 1
                if ok:
                    self.url = f"https://{self.hostname}"
                    if self.status != "online":
                        self.connected_at = time.time()
                        log.warning("Public screen URL: %s/ticker", self.url)
                    self.status = "online"
                elif fails >= 3 and (self.status == "online" or self.status.startswith("connector running")):
                    self.url = None
                    self.status = (f"connector running, but https://{self.hostname} does not reach this app. "
                                   f"In Cloudflare, check that the tunnel has a route {self.hostname} -> "
                                   f"http://127.0.0.1:{self.local_port}")
                await asyncio.sleep(20 if fails == 0 or fails >= 3 else 7)


def make_tunnel(cfg) -> CloudflareTunnel:
    global TOOLS_DIR
    TOOLS_DIR = cfg.data_dir / "tools"
    return CloudflareTunnel(cfg.server.public_port, cfg.tunnel.cloudflare_token, cfg.tunnel.cloudflare_hostname,
                            download=True)
