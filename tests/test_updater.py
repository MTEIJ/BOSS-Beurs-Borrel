"""Self-update of the exe at start-up (no network: GitHub and the install are faked)."""
from pathlib import Path

from beurs import main, updater


def fake(monkeypatch, latest, installed=Path("C:/BOSS/BOSS-Beurs.exe")):
    started = []
    monkeypatch.setattr(updater, "can_update", lambda: True)
    monkeypatch.delenv("BOSS_JUST_UPDATED", raising=False)
    monkeypatch.delenv("BOSS_NO_UPDATE", raising=False)

    async def _latest():
        return latest

    async def _install(info, progress=None):
        return installed
    monkeypatch.setattr(updater, "latest", _latest)
    monkeypatch.setattr(updater, "install", _install)
    monkeypatch.setattr(main.subprocess, "Popen", lambda args, **kw: started.append((args, kw.get("env", {}))))
    return started


def test_newer_version_is_installed_and_started(monkeypatch):
    started = fake(monkeypatch, {"version": "2.0.99", "newer": True, "url": "x", "page": ""})
    assert main._update_at_start() is True
    args, env = started[0]
    assert args[0].endswith("BOSS-Beurs.exe") and env.get("BOSS_JUST_UPDATED") == "1"   # no update loop


def test_up_to_date_or_offline_just_starts(monkeypatch):
    assert main._update_at_start.__name__
    started = fake(monkeypatch, {"version": "2.0.1", "newer": False, "url": "x", "page": ""})
    assert main._update_at_start() is False and not started
    started = fake(monkeypatch, None)
    assert main._update_at_start() is False and not started


def test_no_check_right_after_an_update(monkeypatch):
    started = fake(monkeypatch, {"version": "2.0.99", "newer": True, "url": "x", "page": ""})
    monkeypatch.setenv("BOSS_JUST_UPDATED", "1")
    assert main._update_at_start() is False and not started


def test_build_numbers():
    assert updater.build_number("2.0.17") == 17 and updater.build_number("2.0.dev") == 0


def test_versioned_exe_names():
    assert updater.VERSIONED.match("BOSS-Beurs-2.0.16.exe").group(1) == "2.0.16"
    assert updater.VERSIONED.match("boss-beurs-2.0.16.EXE")
    assert not updater.VERSIONED.match("BOSS-Beurs.exe") and not updater.VERSIONED.match("BOSS-Beurs.old.exe")
