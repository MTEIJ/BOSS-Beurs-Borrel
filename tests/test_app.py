"""App wiring: Zettle items reach the screens, public server hides private data."""
import httpx
from fastapi.testclient import TestClient

from beurs.app import create_apps
import json

from beurs.config import default_config
from beurs.zettle import ZettleClient
from tests.test_zettle import ROOT, FakeZettle, fake_key


def make(mode="zettle-read", tmp_path=None, fake=None):
    cfg = default_config(tmp_path or ".")    # data/ (items.json, exports) goes in tmp_path
    cfg.mode = mode
    cfg.zettle.category = "Bar"
    fake = fake or FakeZettle()
    client = ZettleClient(fake_key(), http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    main, public = create_apps(cfg, zettle_client=client, backup_dir=tmp_path, enable_tunnel=False, tick_seconds=0.05)
    return cfg, fake, main, public


def saved(tmp_path, name):
    """The saved layout of one item in data/items.json."""
    items = json.loads((tmp_path / "data" / "items.json").read_text(encoding="utf-8"))["items"]
    return next(i for i in items if i["name"] == name)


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


def test_hide_items_is_saved_and_keeps_normal_price(tmp_path):
    cfg, fake, main, public = make("zettle-write", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        items = c.get("/api/state?all=true", headers={"X-Admin-Pin": "1234"}).json()["drinks"]
        wijn = next(d for d in items if d["name"] == "Wijn Rood")
        c.post("/api/admin/start", headers=pin)
        assert c.post("/api/admin/visibility", headers=pin, json={"drink_id": wijn["id"], "visible": False}).json()["ok"]
        names = [d["name"] for d in c.get("/api/state").json()["drinks"]]
        assert "Wijn Rood" not in names
        assert "Wijn Rood" in [d["name"] for d in c.get("/api/state?all=true", headers={"X-Admin-Pin": "1234"}).json()["drinks"]]
        assert "Wijn Rood" not in [d["name"] for d in TestClient(public).get("/api/state").json()["drinks"]]
        c.post("/api/admin/crash", headers=pin, json={"seconds": 30})
        assert fake.price("p2", 0) == 250                  # hidden: never discounted, not even in a crash
        assert saved(tmp_path, "Wijn Rood")["on"] is False
        c.post("/api/admin/stop", headers=pin)
    # next start: still hidden
    cfg2, fake2, main2, _ = make("zettle-read", tmp_path)
    with TestClient(main2) as c:
        assert "Wijn Rood" not in [d["name"] for d in c.get("/api/state").json()["drinks"]]


def test_free_keg_and_typed_limits(tmp_path):
    cfg, fake, main, public = make("zettle-write", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        items = {d["name"]: d for d in c.get("/api/state?all=true", headers={"X-Admin-Pin": "1234"}).json()["drinks"]}
        bier, fris = items["Bier"]["id"], items["Fris"]["id"]
        c.post("/api/admin/start", headers=pin)
        # free keg: price 0, pushed to Zettle, kept during a crash
        assert c.post("/api/admin/item", headers=pin, json={"drink_id": bier, "fixed": 0}).json()["ok"]
        assert fake.price("p1") == 0
        c.post("/api/admin/sale", headers=pin, json={"drink_id": bier, "qty": 5})
        c.post("/api/admin/crash", headers=pin, json={"seconds": 30})
        s = {d["name"]: d for d in c.get("/api/state").json()["drinks"]}
        assert s["Bier"]["price"] == 0 and s["Bier"]["fixed"] == 0
        c.post("/api/admin/item", headers=pin, json={"drink_id": bier, "clear_fixed": True})
        # typed min/max/cost, saved in data/items.json
        assert c.post("/api/admin/item", headers=pin, json={"drink_id": fris, "floor": 0.9, "ceiling": 1.2, "cost": 0.4}).json()["ok"]
        assert c.post("/api/admin/item", headers=pin, json={"drink_id": fris, "floor": 2, "ceiling": 1}).status_code == 400
        f = saved(tmp_path, "Fris")
        assert (f["min"], f["max"], f["cost"]) == (0.9, 1.2, 0.4)
        # market settings, saved in data/settings.json
        r = c.post("/api/admin/settings", headers=pin, json={"round_seconds": 60, "crash_depth_pct": 20, "crash_seconds": 45, "guard_pct": 8}).json()
        assert (r["round_seconds"], r["crash_depth_pct"], r["crash_seconds"], r["guard_pct"]) == (60, 20, 45, -8)
        c.post("/api/admin/stop", headers=pin)
    assert fake.price("p1") == 150     # restored after the free keg
    cfg2, fake2, main2, _ = make("zettle-read", tmp_path)
    with TestClient(main2) as c:
        fris2 = {d["name"]: d for d in c.get("/api/state", headers={"X-Admin-Pin": "1234"}).json()["drinks"]}["Fris"]
        assert (fris2["floor"], fris2["ceiling"], fris2["cost"]) == (0.9, 1.2, 0.4)


def test_categories_from_zettle_and_own_groups(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        items = {d["name"]: d for d in c.get("/api/state?all=true", headers={"X-Admin-Pin": "1234"}).json()["drinks"]}
        assert items["Fris"]["category"] == "Bar"                       # from Zettle
        bier = items["Bier"]["id"]
        assert c.post("/api/admin/item", headers=pin, json={"drink_id": bier, "category": "Tap"}).json()["ok"]
        assert c.post("/api/admin/category_visibility", headers=pin, json={"category": "Bar", "visible": False}).json()["ok"]
        shown = {d["name"]: d["category"] for d in c.get("/api/state").json()["drinks"]}
        assert shown == {"Bier": "Tap"}                                 # whole "Bar" category off, Bier moved to "Tap"
        assert saved(tmp_path, "Bier")["folder"] == "Tap"
    cfg2, fake2, main2, _ = make("zettle-read", tmp_path)
    with TestClient(main2) as c:                                        # remembered after a restart
        shown = {d["name"]: d["category"] for d in c.get("/api/state").json()["drinks"]}
        assert shown == {"Bier": "Tap"}


def test_till_quote_card_cash_and_cancel(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    cfg.server.till_cash = True
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        items = {d["name"]: d for d in c.get("/api/state").json()["drinks"]}
        bier, fris = items["Bier"]["id"], items["Fris"]["id"]
        c.post("/api/admin/start", headers=pin)
        assert c.post("/api/pos/quote", json={"lines": [{"drink_id": bier, "qty": 1}]}).status_code == 401
        q = c.post("/api/pos/quote", headers=pin, json={"lines": [{"drink_id": bier, "qty": 2}, {"drink_id": fris, "qty": 1}]}).json()
        assert q["total"] == 2 * 150 + 100 and q["status"] == "open"
        # card paid: booked once, even if the app reports twice
        r = c.post("/api/pos/complete", headers=pin, json={"quote_id": q["id"], "method": "card", "amount": 400, "zettle_reference": q["id"]})
        assert r.json()["ok"]
        assert c.post("/api/pos/complete", headers=pin, json={"quote_id": q["id"], "method": "card", "amount": 400}).json()["already"]
        s = {d["name"]: d for d in c.get("/api/state").json()["drinks"]}
        assert s["Bier"]["sold"] == 2 and s["Fris"]["sold"] == 1
        # cancelled card payment: nothing booked
        q2 = c.post("/api/pos/quote", headers=pin, json={"lines": [{"drink_id": bier, "qty": 5}]}).json()
        c.post("/api/pos/cancel", headers=pin, json={"quote_id": q2["id"], "reason": "cancelled"})
        assert {d["name"]: d for d in c.get("/api/state").json()["drinks"]}["Bier"]["sold"] == 2
        # cash
        q3 = c.post("/api/pos/quote", headers=pin, json={"lines": [{"drink_id": fris, "qty": 3}]}).json()
        c.post("/api/pos/complete", headers=pin, json={"quote_id": q3["id"], "method": "cash"})
        assert {d["name"]: d for d in c.get("/api/state").json()["drinks"]}["Fris"]["sold"] == 4
        recent = c.get("/api/pos/recent", headers=pin).json()["payments"]
        assert [p["method"] for p in recent] == ["cash", "card"]
        assert c.get("/api/admin/export/sales.csv?pin=1234").status_code == 401   # PIN never in the URL
        csv = c.get("/api/admin/export/sales.csv", headers=pin).text
        assert ";card;" + q["id"] in csv and ";cash;" in csv
        # hidden items can't be sold through the till
        c.post("/api/admin/visibility", headers=pin, json={"drink_id": fris, "visible": False})
        assert c.post("/api/pos/quote", headers=pin, json={"lines": [{"drink_id": fris, "qty": 1}]}).status_code == 400
        assert c.get("/pos").status_code == 200 and c.get("/bar").status_code == 404


def test_move_many_items_to_a_category(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        items = {d["name"]: d["id"] for d in c.get("/api/state").json()["drinks"]}
        wines = [items["Wijn Rood"], items["Wijn Wit"]]
        assert c.post("/api/admin/category_bulk", headers=pin, json={"ids": wines, "category": "Wijn"}).json()["items"] == 2
        cats = {d["name"]: d["category"] for d in c.get("/api/state").json()["drinks"]}
        assert cats["Wijn Rood"] == cats["Wijn Wit"] == "Wijn" and cats["Fris"] == "Bar"
        c.post("/api/admin/category_bulk", headers=pin, json={"ids": wines, "category": ""})     # back to Zettle
        assert {d["name"]: d["category"] for d in c.get("/api/state").json()["drinks"]}["Wijn Rood"] == "Bar"
        assert saved(tmp_path, "Wijn Rood")["folder"] is None


def test_item_order_is_saved_and_restored(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    admin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        ids = [d["id"] for d in c.get("/api/state").json()["drinks"]]
        new = list(reversed(ids))
        assert c.post("/api/admin/order", headers=admin, json={"ids": new}).status_code == 200
        assert [d["id"] for d in c.get("/api/state").json()["drinks"]] == new
        assert c.post("/api/admin/order", json={"ids": ids}).status_code == 401
        # guard settings still work (they were briefly broken)
        assert c.post("/api/admin/settings", headers=admin, json={"guard_pct": 8}).status_code == 200
        r = c.post("/api/admin/settings", headers=admin, json={"target": -50}).json()
        assert r["target"] == -50
        assert c.post("/api/admin/settings", headers=admin, json={"target_off": True}).json()["target"] is None
        r = c.post("/api/admin/settings", headers=admin, json={"start_time": "19.30", "end_time": "23:30", "expected_turnover": 200,
                                                               "max_lean_pct": 10, "hard_limit": -75}).json()
        assert (r["start_time"], r["end_time"], r["expected_turnover"], r["max_lean_pct"], r["hard_limit"]) == ("19:30", "23:30", 200, 10, -75)
        assert c.post("/api/admin/settings", headers=admin, json={"start_time": "25:00"}).status_code == 400
        assert c.post("/api/admin/settings", headers=admin, json={"hard_limit_off": True}).json()["hard_limit"] is None
        assert c.post("/api/admin/noise", headers=admin, json={"level": "medium"}).status_code == 200
        assert c.post("/api/admin/noise", headers=admin, json={"level": "x"}).status_code == 400
    assert (tmp_path / "data" / "items.json").exists()
    cfg2, fake2, main2, public2 = make("zettle-read", tmp_path)
    with TestClient(main2) as c:
        assert [d["id"] for d in c.get("/api/state").json()["drinks"]] == new


def test_cash_is_off_by_default(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        st = c.get("/api/state").json()
        assert st["till_cash"] is False
        bier = st["drinks"][0]["id"]
        q = c.post("/api/pos/quote", headers=pin, json={"lines": [{"drink_id": bier, "qty": 1}]}).json()
        r = c.post("/api/pos/complete", headers=pin, json={"quote_id": q["id"], "method": "cash"})
        assert r.status_code == 400 and "Cash" in r.text


def test_till_folders_follow_categories(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    with TestClient(main) as c:
        d = c.get("/api/state").json()["drinks"][0]
        assert "folder" in d and d["category"] == (d["folder"] or "Other")


def test_unclosed_beurs_puts_normal_prices_back_at_start(tmp_path):
    cfg, fake, main, public = make("zettle-write", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        c.post("/api/admin/start", headers=pin)
        c.post("/api/admin/crash", headers=pin, json={"seconds": 30})
        assert fake.price("p1") == 130
        main.state.runtime["bridge"].write = False      # simulate a crash: no restore on the way out
    assert fake.price("p1") == 130                       # beurs price left behind in Zettle
    cfg2, _, main2, _ = make("zettle-write", tmp_path, fake=fake)
    with TestClient(main2) as c:
        assert fake.price("p1") == 150                   # normal price back as soon as it starts
        s = c.get("/api/state", headers=pin).json()
        assert {d["name"]: d["base"] for d in s["drinks"]}["Bier"] == 1.5
        c.post("/api/admin/stop", headers=pin)
    assert fake.price("p1") == 150


def test_zettle_prices_can_be_switched_on_and_off_in_admin(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        assert c.get("/api/state").json()["sales"] == {"demo": False, "till": True, "zettle_prices": False}
        r = c.post("/api/admin/sales", headers=pin, json={"zettle_prices": True}).json()
        assert r["zettle_prices"] and r["till"] and not r["restart"]           # till AND Zettle app together
        assert (tmp_path / "active-beurs.json").exists()                       # backup made before anything changes
        c.post("/api/admin/start", headers=pin)
        assert c.post("/api/admin/sales", headers=pin, json={"zettle_prices": False}).status_code == 409
        c.post("/api/admin/crash", headers=pin, json={"seconds": 30})
        assert fake.price("p1") == 130                                        # pushed to Zettle
        c.post("/api/admin/stop", headers=pin)
        assert fake.price("p1") == 150
        assert c.post("/api/admin/sales", headers=pin, json={"zettle_prices": False}).json()["zettle_prices"] is False
        c.post("/api/admin/start", headers=pin)
        c.post("/api/admin/crash", headers=pin, json={"seconds": 30})
        assert fake.price("p1") == 150                                        # no longer pushed
    saved_settings = json.loads((tmp_path / "data" / "settings.json").read_text(encoding="utf-8"))
    assert saved_settings["sales"] == {"demo": False, "till": True, "zettle_prices": False}


def test_till_can_be_switched_off_but_paid_orders_still_book(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        bier = c.get("/api/state").json()["drinks"][0]["id"]
        q = c.post("/api/pos/quote", headers=pin, json={"lines": [{"drink_id": bier, "qty": 1}]}).json()
        c.post("/api/admin/sales", headers=pin, json={"till": False})
        assert c.post("/api/pos/quote", headers=pin, json={"lines": [{"drink_id": bier, "qty": 1}]}).status_code == 403
        r = c.post("/api/pos/complete", headers=pin, json={"quote_id": q["id"], "method": "card", "amount": q["total"]})
        assert r.json()["ok"]                                                 # a card payment is never lost


def test_demo_switch_restarts_the_program(tmp_path):
    restarts = []
    cfg = default_config(tmp_path)
    main, _ = create_apps(cfg, enable_tunnel=False, tick_seconds=0.05, on_restart=lambda: restarts.append(1))
    pin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        assert c.get("/api/state").json()["sales"]["demo"] is True
        r = c.post("/api/admin/sales", headers=pin, json={"demo": False})
        assert r.status_code == 400 and "API key" in r.json()["detail"]      # no Zettle key yet
        cfg.zettle.api_key = "x"
        assert c.post("/api/admin/sales", headers=pin, json={"demo": False}).json()["restart"] is True
        import time; time.sleep(0.5)
    assert restarts == [1]


def test_rename_drinks_and_folders_is_saved(tmp_path):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    admin = {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        bier = next(d for d in c.get("/api/state").json()["drinks"] if d["name"] == "Bier")
        assert c.post("/api/admin/item", headers=admin, json={"drink_id": bier["id"], "name": "Pils"}).status_code == 200
        folder = bier["folder"] or "Bier"
        if not bier["folder"]:
            c.post("/api/admin/item", headers=admin, json={"drink_id": bier["id"], "category": folder})
        assert c.post("/api/admin/folder_rename", headers=admin, json={"old": folder, "new": "Tap"}).status_code == 200
        assert c.post("/api/admin/folder_rename", headers=admin, json={"old": "Nope", "new": "X"}).status_code == 404
        d = next(d for d in c.get("/api/state").json()["drinks"] if d["id"] == bier["id"])
        assert (d["name"], d["original"], d["folder"]) == ("Pils", "Bier", "Tap")
        assert c.get("/api/admin/info", headers=admin).json()["links"]["local"].startswith("http://127.0.0.1")
    assert saved(tmp_path, "Bier")["label"] == "Pils"
    cfg2, fake2, main2, public2 = make("zettle-read", tmp_path)
    with TestClient(main2) as c:
        d = next(d for d in c.get("/api/state").json()["drinks"] if d["original"] == "Bier")
        assert (d["name"], d["folder"]) == ("Pils", "Tap")
        c.post("/api/admin/item", headers=admin, json={"drink_id": d["id"], "name": ""})   # back to the Zettle name
        assert next(x for x in c.get("/api/state").json()["drinks"] if x["id"] == d["id"])["name"] == "Bier"


def test_demo_uses_the_zettle_drinks_and_books_without_payment(tmp_path):
    cfg, fake, main, public = make("demo", tmp_path)
    cfg.sales.demo = True
    admin, till = {"X-Admin-Pin": "1234"}, {"X-Admin-Pin": "1234"}
    with TestClient(main) as c:
        s = c.get("/api/state", headers=admin).json()
        assert s["sales"]["demo"] is True and s["drinks"][0]["name"] == "Bier"     # the Zettle drinks, not the examples
        assert "Zettle drinks" in s["sync"]["message"]
        c.post("/api/admin/start", headers=admin)
        q = c.post("/api/pos/quote", headers=till, json={"lines": [{"drink_id": s["drinks"][0]["id"], "qty": 1}]}).json()
        assert c.post("/api/pos/complete", headers=till, json={"quote_id": q["id"], "method": "demo"}).json()["ok"]
    assert not fake.writes if hasattr(fake, "writes") else True
