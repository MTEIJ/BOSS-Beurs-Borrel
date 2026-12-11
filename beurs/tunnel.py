"""Public URL for the screens.

Pinggy (https://pinggy.io):

Runs the plain `ssh` client that ships with Windows 10+/macOS/Linux:
    ssh -p 443 -R0:127.0.0.1:<public_port> [token@]a.pinggy.io
and reads the https://....pinggy.link URL it prints. Only the read-only public
server (ticker + bar list) is tunnelled - /admin is never reachable from outside.

Free tunnels stop after 60 minutes and come back with a NEW url; we reconnect
automatically and show the current url + QR code. With a Pinggy Pro token
(PINGGY_TOKEN or pinggy.token) the url stays the same all night.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

log = logging.getLogger("beurs.tunnel")
TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


def find_exe(name: str) -> str | None:
    """Prefer the copy start.bat/start.sh downloaded into tools/, then PATH."""
    for cand in (TOOLS_DIR / f"{name}.exe", TOOLS_DIR / name):
        if cand.is_file():
            return str(cand)
    return shutil.which(name)
URL_RE = re.compile(r"https://[A-Za-z0-9.-]+\.pinggy\.(?:link|online|io)\S*")


class PinggyTunnel:
    def __init__(self, local_port: int, token: str = "", region_host: str = "a.pinggy.io"):
        self.local_port = local_port
        self.token = (token or os.environ.get("PINGGY_TOKEN", "")).strip()
        self.host = region_host
        self.url: str | None = None
        self.status = "starting"
        self.connected_at: float | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None
        self.exe_name = "ssh"

    url_re = URL_RE

    def on_line(self, line: str) -> None:
        pass

    def env(self) -> dict | None:
        return None

    def command(self) -> list[str]:
        user = f"{self.token}@" if self.token else ""
        return [
            find_exe("ssh") or "ssh", "-p", "443",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=" + os.devnull,
            "-o", "ServerAliveInterval=30",
            "-o", "ExitOnForwardFailure=yes",
            "-T",
            f"-R0:127.0.0.1:{self.local_port}",
            f"{user}{self.host}",
        ]

    def info(self) -> dict:
        return {
            "url": self.url,
            "status": self.status,
            "persistent": bool(self.token),
            "expires_in": (max(0, self.connected_at + 3600 - time.time())
                           if self.connected_at and not self.token else None),
        }

    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()

    async def _run(self):
        if not find_exe(self.exe_name):
            self.status = f"{self.exe_name} not found - install it on this laptop (see README)"
            log.error(self.status)
            return
        backoff = 2
        while True:
            self.status = "connecting"
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    *self.command(),
                    env=self.env(),
                    stdin=asyncio.subprocess.PIPE,  # keeps the session open; empty password if asked
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                async for raw in self._proc.stdout:
                    line = raw.decode(errors="replace").strip()
                    if not line:
                        continue
                    log.debug("tunnel: %s", line)
                    self.on_line(line)
                    m = self.url_re.search(line)
                    if m and (self.url is None or self.status != "online"):
                        self.url = m.group(0).rstrip(".,")
                        self.status = "online"
                        self.connected_at = time.time()
                        backoff = 2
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


class TailscaleFunnel:
    """Fixed, free URL https://<machine>.<tailnet>.ts.net via Tailscale Funnel.

    Needs the Tailscale app installed and logged in on the laptop, and Funnel
    allowed for the tailnet (Tailscale admin console - one-time setup).
    """

    def __init__(self, local_port: int):
        self.local_port = local_port
        self.url: str | None = None
        self.status = "starting"
        self._task: asyncio.Task | None = None

    def info(self) -> dict:
        return {"url": self.url, "status": self.status, "persistent": True, "expires_in": None}

    def start(self):
        self._task = asyncio.create_task(self._run())

    @staticmethod
    async def _cmd(*args: str, timeout: float = 30) -> tuple[int, str]:
        exe = shutil.which("tailscale")
        if not exe:
            raise FileNotFoundError("tailscale not found - install Tailscale on this laptop")
        p = await asyncio.create_subprocess_exec(exe, *args, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
        return p.returncode, out.decode(errors="replace")

    async def _run(self):
        try:
            code, out = await self._cmd("status", "--json")
            if code != 0:
                self.status = "Tailscale not running / not logged in"
                log.error("%s: %s", self.status, out[:200])
                return
            dns = (json.loads(out).get("Self") or {}).get("DNSName", "").rstrip(".")
            code, out = await self._cmd("funnel", "--bg", str(self.local_port))
            if code != 0:
                self.status = "Funnel failed - is Funnel enabled for your tailnet?"
                log.error("%s\n%s", self.status, out[:400])
                return
            m = re.search(r"https://[A-Za-z0-9.-]+\.ts\.net", out)
            self.url = m.group(0) if m else (f"https://{dns}" if dns else None)
            self.status = "online" if self.url else "online (url unknown - see tailscale funnel status)"
            log.warning("Public screen URL: %s/ticker", self.url)
        except Exception as e:
            self.status = f"Tailscale error: {e}"
            log.error(self.status)

    async def stop(self):
        if self._task:
            self._task.cancel()
        try:
            await self._cmd("funnel", "--https=443", "off", timeout=10)
        except Exception:
            pass


class WormholeTunnel(PinggyTunnel):
    """https://wormhole.bar - open-source ngrok alternative, free fixed subdomain
    after `wormhole login` (GitHub). Command: wormhole http <port> --subdomain NAME"""

    url_re = re.compile(r"https://[A-Za-z0-9.-]+\.wormhole\.bar\S*")

    def __init__(self, local_port: int, subdomain: str = ""):
        super().__init__(local_port)
        self.subdomain = subdomain.strip()
        self.exe_name = "wormhole"

    def command(self) -> list[str]:
        cmd = [find_exe("wormhole") or "wormhole", "http", str(self.local_port)]
        if self.subdomain:
            cmd += ["--subdomain", self.subdomain]
        return cmd

    def info(self) -> dict:
        d = super().info()
        d["persistent"] = bool(self.subdomain)
        d["expires_in"] = None
        return d


class CloudflareTunnel(PinggyTunnel):
    """Cloudflare Tunnel via `cloudflared`.

    * token + hostname (named tunnel, set up once in the Cloudflare dashboard):
        TUNNEL_TOKEN=<TOKEN> cloudflared tunnel --no-autoupdate run
      -> fixed https://<hostname>; the public hostname in the dashboard must point
         to http://localhost:<public_port>.
    * no token (quick tunnel):
        cloudflared tunnel --no-autoupdate --url http://127.0.0.1:<public_port>
      -> https://<random>.trycloudflare.com, new link on every start.
    """

    quick_re = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

    def __init__(self, local_port: int, token: str = "", hostname: str = ""):
        super().__init__(local_port)
        self.token = (token or os.environ.get("CLOUDFLARE_TUNNEL_TOKEN", "")).strip()
        self.hostname = hostname.strip().removeprefix("https://").rstrip("/")
        self.exe_name = "cloudflared"
        self.url_re = self.quick_re

    def command(self) -> list[str]:
        exe = find_exe("cloudflared") or "cloudflared"
        if self.token:
            return [exe, "tunnel", "--no-autoupdate", "run"]  # token goes via TUNNEL_TOKEN env
        return [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.local_port}"]

    def on_line(self, line: str) -> None:
        # named tunnels print no URL; they are online once a connection registers
        if self.token and "Registered tunnel connection" in line and self.status != "online":
            self.status = "connector running - checking https://%s ..." % self.hostname

    def env(self) -> dict | None:
        if not self.token:
            return None
        return {**os.environ, "TUNNEL_TOKEN": self.token}

    def start(self):
        super().start()
        if self.token and self.hostname:
            self._health = asyncio.create_task(self._check())

    async def _check(self):
        """Don't rely on log wording alone: ask the public URL itself every 20 s."""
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
                                   f"Check in Cloudflare: (1) {self.hostname.split('.', 1)[-1]} uses Cloudflare nameservers (status Active), "
                                   f"(2) the tunnel has a Published application route {self.hostname} -> HTTP localhost:{self.local_port}")
                await asyncio.sleep(20 if fails == 0 or fails >= 3 else 7)

    async def stop(self):
        if getattr(self, "_health", None):
            self._health.cancel()
        await super().stop()

    def info(self) -> dict:
        d = super().info()
        d["persistent"] = bool(self.token)
        d["expires_in"] = None
        return d


def make_tunnel(cfg):
    port = cfg.server.public_port
    if cfg.tunnel.provider == "pinggy":
        return PinggyTunnel(port, cfg.tunnel.pinggy_token, cfg.tunnel.pinggy_host)
    if cfg.tunnel.provider == "cloudflare":
        token = cfg.tunnel.cloudflare_token
        token_file = cfg.base_dir / "cloudflare_token.txt"
        if not token and not os.environ.get("CLOUDFLARE_TUNNEL_TOKEN") and token_file.exists():
            token = token_file.read_text().strip()
        return CloudflareTunnel(port, token, cfg.tunnel.cloudflare_hostname)
    if cfg.tunnel.provider == "wormhole":
        return WormholeTunnel(port, cfg.tunnel.wormhole_subdomain)
    if cfg.tunnel.provider == "tailscale":
        return TailscaleFunnel(port)
    raise ValueError(cfg.tunnel.provider)
