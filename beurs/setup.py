"""The setup page (/setup): keys, PINs, links and mode, saved in .env.

Only usable on the beurs laptop itself (never through the tunnel). Once an admin PIN exists, changing
the setup needs that PIN.
"""
from __future__ import annotations

import hmac
import re
import secrets
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import MODES
from .store import read_env, write_env

STATIC = Path(__file__).parent / "static"
LOCAL = {"127.0.0.1", "::1", "localhost"}


class SetupIn(BaseModel):
    mode: str
    zettle_api_key: str = ""            # empty = keep the current one
    admin_pin: str
    till_pin: str
    public_hostname: str = ""
    cloudflare_tunnel_token: str = ""   # empty = keep the current one
    private_hostname: str = ""
    access_team: str = ""
    access_aud: str = ""


def new_pin() -> str:
    return f"{secrets.SystemRandom().randrange(10**6):06d}"


def _host(v: str) -> str:
    v = v.strip().removeprefix("https://").removeprefix("http://").strip("/")
    if v and not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}", v):
        raise HTTPException(400, f"'{v}' is not a web address like beurs.example.nl")
    return v


def add_setup_routes(app: FastAPI, root: Path, on_saved: Callable[[], None],
                     problem: Callable[[], str] | None = None) -> None:
    env_file = Path(root) / ".env"

    def guard(request: Request):
        if not request.client or request.client.host not in LOCAL or request.headers.get("cf-connecting-ip"):
            raise HTTPException(403, "The setup can only be changed on the beurs laptop itself.")
        pin = read_env(env_file).get("ADMIN_PIN", "")
        given = request.headers.get("x-admin-pin", "")
        if pin and not hmac.compare_digest(given.encode(), pin.encode()):
            raise HTTPException(401, "Admin PIN needed")

    @app.get("/setup")
    def setup_page():
        return FileResponse(STATIC / "setup.html")

    @app.get("/api/setup")
    def get_setup(request: Request):
        env = read_env(env_file)
        locked = bool(env.get("ADMIN_PIN"))
        if locked:
            try:
                guard(request)
            except HTTPException as e:
                return {"locked": True, "error": e.detail if e.status_code == 403 else ""}
        else:
            guard(request)
        return {
            "locked": False,
            "first_time": not env.get("BEURS_MODE"),
            "problem": problem() if problem else "",
            "mode": env.get("BEURS_MODE") or "demo",
            "has_zettle_key": bool(env.get("ZETTLE_API_KEY")),
            "admin_pin": env.get("ADMIN_PIN") or new_pin(),
            "till_pin": env.get("TILL_PIN") or new_pin(),
            "public_hostname": env.get("PUBLIC_HOSTNAME", ""),
            "has_tunnel_token": bool(env.get("CLOUDFLARE_TUNNEL_TOKEN")),
            "private_hostname": env.get("PRIVATE_HOSTNAME", ""),
            "access_team": env.get("ACCESS_TEAM", ""),
            "access_aud": env.get("ACCESS_AUD", ""),
        }

    @app.post("/api/setup")
    async def save_setup(body: SetupIn, request: Request):
        guard(request)
        env = read_env(env_file)
        if body.mode not in MODES:
            raise HTTPException(400, "Pick a mode")
        for label, pin in (("Admin PIN", body.admin_pin), ("Till PIN", body.till_pin)):
            if not re.fullmatch(r"\d{6,12}", pin.strip()):
                raise HTTPException(400, f"{label}: 6 to 12 digits")
        if body.admin_pin.strip() == body.till_pin.strip():
            raise HTTPException(400, "Admin PIN and till PIN must be different")
        key = body.zettle_api_key.strip() or env.get("ZETTLE_API_KEY", "")
        if body.mode != "demo":
            if not key:
                raise HTTPException(400, "Fill in the Zettle API key (or pick demo mode)")
            await _check_zettle(key, env.get("ZETTLE_CLIENT_ID", ""))
        private = _host(body.private_hostname)
        if private and not (body.access_team.strip() and body.access_aud.strip()):
            raise HTTPException(400, "A private link needs Cloudflare Access: fill in the team name and AUD tag")
        write_env(env_file, {
            "BEURS_MODE": body.mode,
            "ZETTLE_API_KEY": key,
            "ADMIN_PIN": body.admin_pin.strip(),
            "TILL_PIN": body.till_pin.strip(),
            "PUBLIC_HOSTNAME": _host(body.public_hostname),
            "CLOUDFLARE_TUNNEL_TOKEN": body.cloudflare_tunnel_token.strip() or env.get("CLOUDFLARE_TUNNEL_TOKEN", ""),
            "PRIVATE_HOSTNAME": private,
            "ACCESS_TEAM": body.access_team.strip().removesuffix(".cloudflareaccess.com"),
            "ACCESS_AUD": body.access_aud.strip(),
        })
        on_saved()        # restart with the new setup (zettle-write: original prices are restored first)
        return {"ok": True}


async def _check_zettle(key: str, client_id: str) -> None:
    """Log in to Zettle once, so a wrong key is caught here and not at the borrel."""
    from .zettle import ZettleClient, ZettleError
    try:
        client = ZettleClient(key, client_id)
        await client._auth_headers()
        await client.close()
    except ZettleError as e:
        raise HTTPException(400, f"Zettle doesn't accept this API key: {e}")
    except Exception as e:
        raise HTTPException(400, f"Could not reach Zettle to check the key ({e}). Check the internet connection.")
