"""Tunnel output parsing, with a fake `cloudflared` on PATH."""
import asyncio
import os
import stat
import sys

import pytest

import beurs.tunnel
from beurs.tunnel import CloudflareTunnel

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as fake cloudflared")


@pytest.fixture(autouse=True)
def no_bundled_tools(tmp_path, monkeypatch):
    # ignore a real cloudflared that start.bat downloaded into tools/
    monkeypatch.setattr(beurs.tunnel, "TOOLS_DIR", tmp_path / "no-tools")


def fake_exe(tmp_path, body):
    exe = tmp_path / "cloudflared"
    exe.write_text("#!/bin/sh\n" + body + "\nsleep 30\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return tmp_path


async def wait_online(t, seconds=5):
    for _ in range(seconds * 20):
        if t.status == "online" or t.status.startswith("connector running"):
            return
        await asyncio.sleep(0.05)


def test_quick_tunnel_url(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(fake_exe(tmp_path, 'echo "INF |  https://shy-river-1234.trycloudflare.com  |" >&2')) + os.pathsep + os.environ["PATH"])
    monkeypatch.delenv("CLOUDFLARE_TUNNEL_TOKEN", raising=False)

    async def go():
        t = CloudflareTunnel(8001)
        t.start()
        await wait_online(t)
        await t.stop()
        return t

    t = asyncio.run(go())
    assert t.info()["url"] == "https://shy-river-1234.trycloudflare.com"
    assert t.info()["persistent"] is False


def test_named_tunnel_gets_token_via_env(tmp_path, monkeypatch):
    body = '[ "$TUNNEL_TOKEN" = "secret" ] && echo "INF Registered tunnel connection connIndex=0" >&2'
    monkeypatch.setenv("PATH", str(fake_exe(tmp_path, body)) + os.pathsep + os.environ["PATH"])

    async def go():
        t = CloudflareTunnel(8001, token="secret", hostname="beurs.example.nl")
        assert "secret" not in " ".join(t.command())
        t.start()
        await wait_online(t)
        await t.stop()
        return t

    t = asyncio.run(go())
    # the connector registered; "online" only once the public URL itself answers
    assert t.info()["status"].startswith("connector running") and t.info()["persistent"] is True
