"""Zettle bridge against a fake Zettle API (no network)."""
import asyncio
import base64
import copy
import json
from pathlib import Path

import httpx
import pytest

from beurs.config import load_config
from beurs.market import Market
from beurs.sync import ZettleBridge
from beurs.zettle import ZettleClient, ZettleError, client_id_from_key

ROOT = Path(__file__).resolve().parents[1]


def fake_key(client_id="cid-123"):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'none'})}.{enc({'client_id': client_id})}.sig"


def product(uuid, name, cents):
    v = {"uuid": f"v-{uuid}", "name": "", "sku": "x", "price": {"amount": cents, "currencyId": "EUR"} if cents is not None else None}
    if cents is None:
        del v["price"]
    return {"uuid": uuid, "name": name, "variants": [v], "vatPercentage": "21"}


class FakeZettle:
    def __init__(self):
        self.products = {
            "p1": product("p1", "Beurs - Bier", 150),
            "p2": product("p2", "Beurs - Speciaalbier", 250),
            "p3": product("p3", "Beurs - Wijn", 200),
            "p4": product("p4", "Beurs - Fris", None),        # price at checkout
            "p5": product("p5", "Beurs - Radler", 150),
            "n1": product("n1", "Bier", 180),                # normal product: must never change
        }
        self.untouched = copy.deepcopy(self.products["n1"])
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
            body = json.loads(req.content)
            self.puts.append((uuid, body))
            # JSON merge patch: arrays replaced whole; null removes a field
            new_variants = []
            for v in body["variants"]:
                v = {k: val for k, val in v.items() if val is not None}
                new_variants.append(v)
            self.products[uuid]["variants"] = new_variants
            return httpx.Response(204)
        return httpx.Response(404)

    def price(self, uuid):
        return (self.products[uuid]["variants"][0].get("price") or {}).get("amount")


@pytest.fixture
def setup(tmp_path):
    cfg = load_config(ROOT / "config.example.yaml")
    cfg.mode = "zettle-write"
    cfg.market.noise = 0
    fake = FakeZettle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    client = ZettleClient(fake_key(), http=http)
    market = Market(cfg)
    bridge = ZettleBridge(cfg, market, client, tmp_path / "backups")
    return cfg, fake, market, bridge, tmp_path


def run(coro):
    return asyncio.run(coro)


def test_client_id_from_key():
    assert client_id_from_key(fake_key("abc")) == "abc"
    assert client_id_from_key("garbage") is None


def test_backup_push_restore(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        await bridge.setup()
        backups = list((tmp / "backups").glob("products-*.json"))
        assert len(backups) == 1 and len(json.loads(backups[0].read_text())) == 6
        assert (tmp / "backups" / "active-beurs.json").exists()

        market.start()
        prices = {k: s.shown for k, s in market.drinks.items()}
        prices["bier"] = 1.85
        prices["fris"] = 0.80
        await bridge.push_prices(prices)
        assert fake.price("p1") == 185 and fake.price("p4") == 80
        # unchanged prices are not re-sent
        n = len(fake.puts)
        await bridge.push_prices(prices)
        assert len(fake.puts) == n
        # the normal product was never written
        assert all(u != "n1" for u, _ in fake.puts)
        # other variant fields survive the update
        assert fake.products["p1"]["variants"][0]["sku"] == "x"

        assert await bridge.restore() is True
        assert fake.price("p1") == 150 and fake.price("p4") is None and fake.price("p3") == 200
        assert fake.products["n1"] == fake.untouched
        assert not (tmp / "backups" / "active-beurs.json").exists()
        assert list((tmp / "backups").glob("restored-*.json"))

    run(go())


def test_unclosed_previous_run_keeps_true_originals(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        await bridge.setup()
        await bridge.push_prices({"bier": 1.95})
        # crash! laptop dies, new run starts while Zettle still has the beurs price
        bridge2 = ZettleBridge(cfg, market, bridge.client, tmp / "backups")
        await bridge2.setup()
        assert bridge2.products["bier"]["original"] == 150   # not 195
        assert await bridge2.restore() is True
        assert fake.price("p1") == 150

    run(go())


def test_missing_product_refuses_to_start(setup):
    cfg, fake, market, bridge, tmp = setup
    del fake.products["p3"]

    async def go():
        with pytest.raises(ZettleError, match="Wijn"):
            await bridge.setup()
        assert not (tmp / "backups").exists()   # nothing written, nothing changed

    run(go())


def test_poll_counts_only_beurs_drinks(setup):
    cfg, fake, market, bridge, tmp = setup
    fake.purchases = [
        {"purchaseUUID1": "a", "products": [
            {"productUuid": "p1", "name": "Beurs - Bier", "quantity": "2", "unitPrice": 165},
            {"productUuid": "n1", "name": "Bier", "quantity": "5", "unitPrice": 180}]},
        {"purchaseUUID1": "b", "products": [
            {"productUuid": "p3", "name": "Beurs - Wijn", "quantity": "1", "unitPrice": 200}]},
    ]

    async def go():
        await bridge.setup()
        market.start()
        assert await bridge.poll() == 2
        assert market.drinks["bier"].sold == 2 and market.drinks["bier"].revenue == pytest.approx(3.30)
        assert market.drinks["wijn"].sold == 1
        # nothing new -> nothing counted twice
        assert await bridge.poll() == 0
        fake.purchases.append({"purchaseUUID1": "c", "products": [
            {"productUuid": "p1", "name": "Beurs - Bier", "quantity": "1", "unitPrice": 170}]})
        assert await bridge.poll() == 1
        assert market.drinks["bier"].sold == 3

    run(go())


def test_failed_push_is_reported_not_fatal(setup):
    cfg, fake, market, bridge, tmp = setup

    async def go():
        await bridge.setup()
        fake.fail_puts = True
        with pytest.raises(ZettleError):
            await bridge.push_prices({"bier": 1.9})
        fake.fail_puts = False
        assert await bridge.restore() is True

    run(go())
