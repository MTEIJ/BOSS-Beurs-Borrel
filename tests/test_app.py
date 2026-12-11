"""App wiring: Zettle items reach the screens, public server hides private data."""
import httpx
from fastapi.testclient import TestClient

from beurs.app import create_apps
from beurs.config import load_config
from beurs.zettle import ZettleClient
from tests.test_zettle import ROOT, FakeZettle, fake_key


def make(mode="zettle-read", tmp_path=None):
    cfg = load_config(ROOT / "config.example.yaml")
    cfg.mode = mode
    cfg.zettle.category = "Bar"
    fake = FakeZettle()
    client = ZettleClient(fake_key(), http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    main, public = create_apps(cfg, zettle_client=client, backup_dir=tmp_path, enable_tunnel=False, tick_seconds=0.05)
    return cfg, fake, main, public


def test_items_from_zettle_and_public_view(tmp_path):
    cfg, fake, main, public = make(tmp_path=tmp_path)
    with TestClient(main) as c:
        s = c.get("/api/state").json()
        assert [d["name"] for d in s["drinks"]] == ["Bier", "Wijn Rood", "Wijn Wit", "Fris", "Statiegeld"]
        assert c.post("/api/admin/start", headers={"X-Admin-Pin": "0000"}).status_code == 401
        assert c.post("/api/admin/start", headers={"X-Admin-Pin": "1234"}).json()["ok"]
        assert c.post("/api/admin/reload", headers={"X-Admin-Pin": "1234"}).status_code == 409   # market open
        p = TestClient(public).get("/api/state").json()
        assert "revenue" not in p["drinks"][0] and "totals" not in p
        assert TestClient(public).get("/admin").status_code == 404
        assert c.get("/ticker").status_code == 200


def test_write_mode_close_restores(tmp_path):
    cfg, fake, main, public = make("zettle-write", tmp_path)
    with TestClient(main) as c:
        pin = {"X-Admin-Pin": "1234"}
        c.post("/api/admin/start", headers=pin)
        c.post("/api/admin/crash", headers=pin, json={"seconds": 30})
        assert fake.price("p1") == 130            # crash price pushed to Zettle (1.50 - 15% -> 1.30)
        r = c.post("/api/admin/stop", headers=pin).json()
        assert r["restored"] is True
        assert fake.price("p1") == 150 and fake.price("p2", 1) == 240
