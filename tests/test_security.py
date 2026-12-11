"""Security checks: PINs, lockout, what the public and the till can see."""
from fastapi.testclient import TestClient

from beurs.export import sales_csv
from beurs.market import make_symbols
from tests.test_app import make

ADMIN = {"X-Admin-Pin": "1234"}


def setup(tmp_path, till_pin="7777"):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    cfg.server.till_pin = till_pin
    return cfg, main, public


def test_money_figures_need_the_admin_pin(tmp_path):
    cfg, main, public = setup(tmp_path)
    with TestClient(main) as c:
        anon = c.get("/api/state").json()
        assert "pnl" not in anon and "totals" not in anon and "revenue" not in anon["drinks"][0]
        assert "pnl" in c.get("/api/state", headers=ADMIN).json()
        assert "pnl" not in c.get("/api/state", headers={"X-Admin-Pin": "7777"}).json()    # till PIN: no money figures
        assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
        r = c.get("/api/state")
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_till_pin_can_sell_but_not_administer(tmp_path):
    cfg, main, public = setup(tmp_path)
    till = {"X-Admin-Pin": "7777"}
    with TestClient(main) as c:
        bier = c.get("/api/state").json()["drinks"][0]["id"]
        q = c.post("/api/pos/quote", headers=till, json={"lines": [{"drink_id": bier, "qty": 1}]})
        assert q.status_code == 200
        for path, body in [("/api/admin/item", {"drink_id": bier, "fixed": 0}), ("/api/admin/crash", {}),
                           ("/api/admin/stop", {}), ("/api/admin/settings", {"round_seconds": 30})]:
            assert c.post(path, headers=till, json=body).status_code == 401, path
        assert c.post("/api/pos/quote", headers=ADMIN, json={"lines": [{"drink_id": bier, "qty": 1}]}).status_code == 200


def test_lockout_after_wrong_pins(tmp_path):
    cfg, main, public = setup(tmp_path)
    with TestClient(main) as c:
        codes = [c.post("/api/admin/start", headers={"X-Admin-Pin": f"{i:04d}"}).status_code for i in range(5)]
        assert codes == [401] * 5
        assert c.post("/api/admin/start", headers=ADMIN).status_code == 429      # even the right PIN waits now


def test_csv_injection_and_symbols(tmp_path):
    cfg, main, public = setup(tmp_path)
    m = main.state.market
    did = next(iter(m.drinks))
    m.drinks[did].cfg.name = "=HYPERLINK(\"http://evil\")"
    m.record_sale(did, 1)
    assert "'=HYPERLINK" in sales_csv(m) and ';=HYPERLINK' not in sales_csv(m)
    assert make_symbols(["x"], ["<b>\"BI'"]) == ["BBI"]


def test_image_proxy_only_zettle_hosts(tmp_path):
    cfg, main, public = setup(tmp_path)
    m = main.state.market
    did = next(iter(m.drinks))
    m.drinks[did].cfg.image = "https://evilzettle.com/x.jpg"
    with TestClient(main) as c:
        m = main.state.market
        did = next(iter(m.drinks))
        m.drinks[did].cfg.image = "https://evilzettle.com/x.jpg"
        assert c.get(f"/img/{did}").status_code == 404
