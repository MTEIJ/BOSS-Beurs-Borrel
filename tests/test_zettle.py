"""Zettle bridge against a fake Zettle API (no network)."""
import asyncio
import base64
import copy
import json
from pathlib import Path

import httpx
import pytest

from beurs.config import Override, load_config
from beurs.market import Market
from beurs.sync import ZettleBridge
from beurs.zettle import ZettleClient, ZettleError, client_id_from_key

ROOT = Path(__file__).resolve().parents[1]


def fake_key(client_id="cid-123"):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'none'})}.{enc({'client_id': client_id})}.sig"


def product(uuid, name, cents, category="Bar", variants=None):
    if variants is None:
        variants = [("", cents)]
    vs = []
    for i, (vname, c) in enumerate(variants):
        v = {"uuid": f"v-{uuid}-{i}", "name": vname, "sku": "x"}
        if c is not None:
            v["price"] = {"amount": c, "currencyId": "EUR"}
        vs.append(v)
    return {"uuid": uuid, "name": name, "variants": vs, "vatPercentage": "21", "etag": f"E{uuid}0",
            "category": {"uuid": f"c-{category}", "name": category} if category else None}


class FakeZettle:
    def __init__(self):
        self.products = {
            "p1": product("p1", "Bier", 150),
            "p2": product("p2", "Wijn", None, variants=[("Rood", 250), ("Wit", 240)]),
            "p3": product("p3", "Fris", 100),
            "p4": product("p4", "Tosti", None),                 # price at checkout -> skipped
            "p5": product("p5", "Statiegeld", 10),
            "m1": product("m1", "BOSS hoodie", 3000, category="Merch"),
        }
        self.untouched = copy.deepcopy(self.products["m1"])
        self.purchases = []
        self.puts = []
        self.fail_puts = False

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.url.host == "oauth.zettle.com" and path == "/token":
            assert b"jwt-bearer" in req.content and b"cid-123" in req.content
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 7200})
        assert req.headers.get("authorization") == "Bearer tok"
        if path == "/purchases/v2":
            h = req.url.params.get("lastPurchaseHash")
            start = int(h) if h else 0
            page = self.purchases[start:start + 100]
            return httpx.Response(200, json={"purchases": page, "lastPurchaseHash": str(start + len(page)) if page else h})
        if path == "/organizations/self/products/v2" and req.method == "GET":
            return httpx.Response(200, json=list(self.products.values()))
        if path.startswith("/organizations/self/products/v2/") and req.method == "PUT":
            if self.fail_puts:
                return httpx.Response(500, text="boom")
            uuid = path.rsplit("/", 1)[1]
            # like the real API: If-Match with the current etag is required
            im = req.headers.get("if-match")
            if not im:
                return httpx.Response(428, json={"errorType": "MISSING_ETAG"})
            if im.strip('"') != self.products[uuid]["etag"]:
                return httpx.Response(412, json={"errorType": "ETAG_MISMATCH"})
            body = json.loads(req.content)
            assert set(body) == {"variants"}
            self.puts.append((uuid, body))
            # JSON merge patch: arrays replaced whole; null removes a field
            self.products[uuid]["variants"] = [{k: val for k, val in v.items() if val is not None}
                                               for v in body["variants"]]
            self.products[uuid]["etag"] = f"E{uuid}{len(self.puts)}"
            return httpx.Response(204)
        return httpx.Response(404)

    def price(self, uuid, i=0):
        return (self.products[uuid]["variants"][i].get("price") or {}).get("amount")


@pytest.fixture
def setup(tmp_path):
    cfg = load_config(ROOT / "config.example.yaml")
    cfg.mode = "zettle-write"
    cfg.market.noise = 0
    cfg.market.jitter = 0
    cfg.zettle.category = "Bar"
    cfg.zettle.exclude = ["Statiegeld"]
    cfg.overrides = [Override(zettle_name="Bier", symbol="PILS", floor=1.20)]
    fake = FakeZettle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    client = ZettleClient(fake_key(), http=http)
    market = Market(cfg, drinks=[])
    bridge = ZettleBridge(cfg, market, client, tmp_path / "backups")
    return cfg, fake, market, bridge, tmp_path


def run(coro):
    return asyncio.run(coro)


def test_client_id_from_key():
    assert client_id_from_key(fake_key("abc")) == "abc"
    assert client_id_from_key("garbage") is None


def test_catalogue_from_zettle(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        items = await bridge.setup()
        market.set_drinks(items)
        return items

    items = run(go())
    names = [d.name for d in items]
    assert names == ["Bier", "Wijn Rood", "Wijn Wit", "Fris"]       # category + exclude + no-price skipped
    assert bridge.skipped == ["Tosti"]
    bier = items[0]
    assert (bier.base, bier.floor, bier.symbol) == (1.5, 1.20, "PILS")  # override
    assert bier.ceiling == pytest.approx(2.0)                         # 1.50 * 1.35 -> 2.02 -> 2.00
    fris = items[3]
    assert fris.floor == pytest.approx(0.75) and fris.ceiling == pytest.approx(1.35)
    snap = market.snapshot()
    assert [d["symbol"] for d in snap["drinks"]] == ["PILS", "WIJR", "WIJW", "FRIS"]


def test_backup_push_restore(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        items = await bridge.setup()
        market.set_drinks(items)
        backups = list((tmp / "backups").glob("products-*.json"))
        assert len(backups) == 1 and len(json.loads(backups[0].read_text())) == 6
        assert (tmp / "backups" / "active-beurs.json").exists()

        ids = {d.name: d.id for d in items}
        market.start()
        prices = {k: s.shown for k, s in market.drinks.items()}
        prices[ids["Bier"]] = 1.85
        prices[ids["Wijn Rood"]] = 2.10
        prices[ids["Wijn Wit"]] = 2.20
        await bridge.push_prices(prices)
        assert fake.price("p1") == 185 and fake.price("p2", 0) == 210 and fake.price("p2", 1) == 220
        assert [u for u, _ in fake.puts].count("p2") == 1      # both wine variants in one PUT
        n = len(fake.puts)
        await bridge.push_prices(prices)                       # unchanged -> nothing sent
        assert len(fake.puts) == n
        assert all(u not in ("m1", "p4", "p5") for u, _ in fake.puts)
        assert fake.products["p1"]["variants"][0]["sku"] == "x"

        assert await bridge.restore() is True
        assert (fake.price("p1"), fake.price("p2", 0), fake.price("p2", 1)) == (150, 250, 240)
        assert fake.products["m1"] == fake.untouched
        assert not (tmp / "backups" / "active-beurs.json").exists()

    run(go())


def test_unclosed_previous_run_keeps_true_originals(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        items = await bridge.setup()
        bier = next(d.id for d in items if d.name == "Bier")
        await bridge.push_prices({bier: 1.95})
        # laptop dies; new run starts while Zettle still has the beurs price
        bridge2 = ZettleBridge(cfg, market, bridge.client, tmp / "backups")
        items2 = await bridge2.setup()
        assert next(d for d in items2 if d.name == "Bier").base == 1.5   # not 1.95
        assert bridge2.products[bier]["original"] == 150
        assert await bridge2.restore() is True
        assert fake.price("p1") == 150

    run(go())


def test_empty_category_refuses_to_start(setup):
    cfg, fake, market, bridge, tmp = setup
    cfg.zettle.category = "Does not exist"

    async def go():
        with pytest.raises(ZettleError, match="No products"):
            await bridge.setup()
        assert not (tmp / "backups").exists()

    run(go())


def test_poll_counts_variants(setup):
    cfg, fake, market, bridge, tmp = setup
    fake.purchases = [
        {"purchaseUUID1": "a", "products": [
            {"productUuid": "p1", "variantUuid": "v-p1-0", "name": "Bier", "quantity": "2", "unitPrice": 165},
            {"productUuid": "m1", "variantUuid": "v-m1-0", "name": "BOSS hoodie", "quantity": "1", "unitPrice": 3000}]},
        {"purchaseUUID1": "b", "products": [
            {"productUuid": "p2", "variantUuid": "v-p2-1", "name": "Wijn", "quantity": "1", "unitPrice": 240}]},
    ]

    async def go():
        market.set_drinks(await bridge.setup())
        market.start()
        assert await bridge.poll() == 2
        assert market.drinks["v-p1-0"].sold == 2 and market.drinks["v-p1-0"].revenue == pytest.approx(3.30)
        assert market.drinks["v-p2-1"].sold == 1 and market.drinks["v-p2-0"].sold == 0
        assert await bridge.poll() == 0
        fake.purchases.append({"purchaseUUID1": "c", "products": [
            {"productUuid": "p1", "variantUuid": "v-p1-0", "name": "Bier", "quantity": "1", "unitPrice": 170}]})
        assert await bridge.poll() == 1
        assert market.drinks["v-p1-0"].sold == 3

    run(go())


def test_stale_etag_is_retried(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        items = await bridge.setup()
        product = dict(fake.products["p1"])
        fake.products["p1"]["etag"] = "changed-by-someone-else"
        await bridge.client.set_variant_prices(product, {"v-p1-0": 175}, "EUR")
        assert fake.price("p1") == 175

    run(go())


def test_failed_push_is_reported_not_fatal(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        items = await bridge.setup()
        fake.fail_puts = True
        with pytest.raises(ZettleError):
            await bridge.push_prices({items[0].id: 1.9})
        fake.fail_puts = False
        assert await bridge.restore() is True

    run(go())


def test_floor_never_below_cost(setup):
    cfg, fake, market, bridge, tmp = setup
    fake.products["p3"]["variants"][0]["costPrice"] = {"amount": 90, "currencyId": "EUR"}

    async def go():
        items = await bridge.setup()
        fris = next(d for d in items if d.name == "Fris")
        assert fris.floor == 0.90 and fris.cost == 0.90
        cfg.market.defaults.floor_at_cost = False
        items = await bridge.setup()
        assert next(d for d in items if d.name == "Fris").floor == 0.75

    run(go())
