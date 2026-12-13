"""Self-update for BOSS-Beurs.exe from the GitHub releases of this repository.

Only for the Windows exe. Checks for a newer "beurs-v2.0.<build>" release with BOSS-Beurs-2.0.<build>.exe (or the
older fixed name BOSS-Beurs.exe) attached: automatically at every start (before the beurs runs), and via "Update now"
in admin. The running exe renames itself to BOSS-Beurs.old.exe (allowed on Windows) and the new one is started.
The new file is called BOSS-Beurs-<new version>.exe (also when the old one was e.g. "BOSS-Beurs-2.0.15 (1).exe"
from a second browser download); only the plain name BOSS-Beurs.exe is kept, so shortcuts to it keep working.
"""
from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

import httpx

from . import __version__

log = logging.getLogger("beurs.updater")
REPO = os.environ.get("BOSS_UPDATE_REPO", "MTEIJ/BOSS-Beurs-Borrel")
ASSET = "BOSS-Beurs.exe"                                    # fixed name, still attached for older exes
VERSIONED = re.compile(r"^BOSS-Beurs-(\d+(?:\.\d+)*)\.exe$", re.I)   # BOSS-Beurs-2.0.15.exe
TAG = "beurs-v"


def can_update() -> bool:
    return bool(getattr(sys, "frozen", False)) and os.name == "nt"


def build_number(version: str) -> int:
    try:
        return int(version.rsplit(".", 1)[-1])
    except ValueError:
        return 0


async def latest() -> dict | None:
    """Newest desktop release, or None (offline, none yet, or not newer)."""
    try:
        async with httpx.AsyncClient(timeout=10, headers={"Accept": "application/vnd.github+json"}) as http:
            r = await http.get(f"https://api.github.com/repos/{REPO}/releases", params={"per_page": 30})
            r.raise_for_status()
    except Exception as e:
        log.info("Update check failed: %s", e)
        return None
    for rel in r.json():
        tag = rel.get("tag_name", "")
        if rel.get("draft") or rel.get("prerelease") or not tag.startswith(TAG):
            continue
        assets = rel.get("assets", [])
        asset = (next((a for a in assets if VERSIONED.match(a.get("name", ""))), None)
                 or next((a for a in assets if a.get("name") == ASSET), None))
        if not asset:
            continue
        version = tag[len(TAG):]
        return {"version": version, "newer": build_number(version) > build_number(__version__),
                "url": asset["browser_download_url"], "page": rel.get("html_url", "")}
    return None


async def install(info: dict, progress=None) -> Path:
    """Download the new exe next to the running one and swap them. Returns the path to start.
    progress(done_bytes, total_bytes) is called while downloading (total 0 = unknown)."""
    if not can_update():
        raise RuntimeError("Self-update only works in BOSS-Beurs.exe on Windows")
    exe = Path(sys.executable).resolve()
    new, old = exe.with_name("BOSS-Beurs.new.exe"), exe.with_name("BOSS-Beurs.old.exe")
    chunks: list[bytes] = []
    async with httpx.AsyncClient(timeout=300, follow_redirects=True) as http:
        async with http.stream("GET", info["url"]) as r:
            r.raise_for_status()
            host = r.url.host or ""
            if not (host == "github.com" or host.endswith(".github.com") or host.endswith(".githubusercontent.com")):
                raise RuntimeError(f"unexpected download host {host}")
            total, done = int(r.headers.get("content-length") or 0), 0
            async for chunk in r.aiter_bytes():
                chunks.append(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    content = b"".join(chunks)
    if len(content) < 5_000_000 or content[:2] != b"MZ":
        raise RuntimeError("the download does not look like the BOSS-Beurs program")
    new.write_bytes(content)
    target = exe if exe.name.lower() == ASSET.lower() else exe.with_name(f"BOSS-Beurs-{info['version']}.exe")
    if old.exists():
        old.unlink()
    exe.rename(old)
    new.rename(target)
    log.warning("Updated to %s (%s)", info["version"], target.name)
    return target


def cleanup_old() -> None:
    """Remove BOSS-Beurs.old.exe left by the previous update."""
    if can_update():
        old = Path(sys.executable).resolve().with_name("BOSS-Beurs.old.exe")
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass
