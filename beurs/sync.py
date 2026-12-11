"""Connects the market to Zettle (or to a simulator in demo mode).

Safety rules for zettle-write mode:
  1. Before anything is changed, the full product library is saved to
     backups/products-<time>.json, and the original prices of the beurs drinks to
     backups/active-beurs.json. If that fails, the beurs does not start.
  2. Only the products named in config.yaml (zettle_name) are ever written.
  3. If backups/active-beurs.json already exists (an earlier run was not closed
     properly), the originals in it are kept, never overwritten with beurs prices.
  4. Closing the beurs restores the originals and checks them by reading back.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .market import Market
from .zettle import ZettleClient, ZettleError

log = logging.getLogger("beurs.sync")


def _norm(name: str) -> str:
    return " ".join((name or "").replace("–", "-").replace("—", "-").split()).casefold()


def to_cents(eur: float) -> int:
    return int(round(eur * 100))


class Status:
    def __init__(self):
        self.ok = True
        self.message = "Not connected"
        self.last_poll: float | None = None
        self.last_push: float | None = None
        self.errors: list[dict] = []
        self.backup_file: str | None = None
        self.restored: bool | None = None

    def error(self, msg: str):
        log.error(msg)
        self.ok = False
        self.message = msg
        self.errors.insert(0, {"t": time.time(), "text": msg})
        del self.errors[20:]

    def good(self, msg: str):
        self.ok = True
        self.message = msg

    def as_dict(self):
        return {
            "ok": self.ok,
            "message": self.message,
            "last_poll": self.last_poll,
            "last_push": self.last_push,
            "errors": self.errors[:5],
            "backup_file": self.backup_file,
            "restored": self.restored,
        }


class ZettleBridge:
    def __init__(self, cfg: Config, market: Market, client: ZettleClient, backup_dir: Path):
        self.cfg = cfg
        self.market = market
        self.client = client
        self.write = cfg.mode == "zettle-write"
        self.backup_dir = backup_dir
        self.status = Status()
        self.products: dict[str, dict] = {}   # drink id -> {"product_uuid", "variant_uuid", "original"}
        self.pushed: dict[str, int] = {}      # drink id -> cents last written
        self.since_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        self._push_lock = asyncio.Lock()

    @property
    def active_file(self) -> Path:
        return self.backup_dir / "active-beurs.json"

    # ------------------------------------------------------------------ setup
    async def setup(self) -> None:
        """Find the beurs products in Zettle and (write mode) make the backup."""
        library = await self.client.list_products()
        by_name: dict[str, list[dict]] = {}
        for p in library:
            by_name.setdefault(_norm(p.get("name", "")), []).append(p)

        problems = []
        for d in self.cfg.drinks:
            matches = by_name.get(_norm(d.zettle_name), [])
            if len(matches) != 1:
                problems.append(f"{d.zettle_name!r}: found {len(matches)} products with that name (need exactly 1)")
                continue
            p = matches[0]
            variants = p.get("variants") or []
            if len(variants) != 1:
                problems.append(f"{d.zettle_name!r}: has {len(variants)} variants (need exactly 1)")
                continue
            v = variants[0]
            price = (v.get("price") or {}).get("amount")
            self.products[d.id] = {
                "name": p.get("name"),
                "product_uuid": p["uuid"],
                "variant_uuid": v["uuid"],
                "original": price,  # cents, or None for "price at checkout"
            }
        if problems:
            raise ZettleError("Zettle products not set up correctly:\n  " + "\n  ".join(problems))

        if not self.write:
            self.status.good(f"Connected (read-only), watching {len(self.products)} drinks")
            return

        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        full = self.backup_dir / f"products-{stamp}.json"
        full.write_text(json.dumps(library, indent=2, ensure_ascii=False))
        self.status.backup_file = str(full)

        if self.active_file.exists():
            # An earlier beurs was not closed properly: its file holds the TRUE originals.
            old = json.loads(self.active_file.read_text())
            for did, info in old.get("drinks", {}).items():
                if did in self.products and info.get("product_uuid") == self.products[did]["product_uuid"]:
                    self.products[did]["original"] = info["original"]
            self.status.errors.insert(0, {"t": time.time(), "text":
                "Previous beurs was not closed properly - using original prices from that backup."})
        self.active_file.write_text(json.dumps(
            {"created": stamp, "full_backup": full.name, "drinks": self.products}, indent=2, ensure_ascii=False))
        self.status.restored = False
        self.status.good(f"Connected, backup saved ({full.name}), managing {len(self.products)} drinks")

    # ------------------------------------------------------------------ sales
    async def poll(self) -> int:
        uuid_to_drink = {v["product_uuid"]: k for k, v in self.products.items()}
        name_to_drink = {_norm(d.zettle_name): d.id for d in self.cfg.drinks}
        purchases = await self.client.new_purchases(self.since_iso)
        n = 0
        for p in purchases:
            for line in p.lines:
                did = uuid_to_drink.get(line.get("productUuid")) or name_to_drink.get(_norm(line.get("name", "")))
                if not did:
                    continue  # not a beurs drink: ignore
                try:
                    qty = float(line.get("quantity", 1))
                except (TypeError, ValueError):
                    qty = 1.0
                unit = line.get("unitPrice")
                self.market.record_sale(did, qty, unit / 100 if isinstance(unit, (int, float)) else None)
                n += 1
        self.status.last_poll = time.time()
        return n

    # ------------------------------------------------------------------ prices
    async def push_prices(self, prices: dict[str, float]) -> None:
        if not self.write:
            return
        async with self._push_lock:
            todo = {did: to_cents(p) for did, p in prices.items()
                    if did in self.products and self.pushed.get(did) != to_cents(p)}
            if not todo:
                return
            library = {p["uuid"]: p for p in await self.client.list_products()}
            for did, cents in todo.items():
                info = self.products[did]
                product = library.get(info["product_uuid"])
                if not product:
                    raise ZettleError(f"{info['name']!r} disappeared from Zettle")
                await self.client.set_variant_price(product, info["variant_uuid"], cents, self.cfg.zettle.currency)
                self.pushed[did] = cents
            self.status.last_push = time.time()

    async def restore(self) -> bool:
        """Put the original prices back and verify. Returns True if all match."""
        if not self.write:
            return True
        async with self._push_lock:
            library = {p["uuid"]: p for p in await self.client.list_products()}
            for did, info in self.products.items():
                product = library.get(info["product_uuid"])
                if product is None:
                    continue
                orig = info["original"]
                variant = next(v for v in product["variants"] if v["uuid"] == info["variant_uuid"])
                current = (variant.get("price") or {}).get("amount")
                if current == orig:
                    continue
                if orig is None:
                    # originally "price at checkout": remove the price again (merge patch null)
                    variants = json.loads(json.dumps(product["variants"]))
                    for v in variants:
                        if v["uuid"] == info["variant_uuid"]:
                            v["price"] = None
                    r = await self.client._request(
                        "PUT", f"{self.client.products_url}/organizations/self/products/v2/{product['uuid']}",
                        json={"variants": variants})
                    if r.status_code not in (200, 204):
                        raise ZettleError(f"Restoring {info['name']!r} failed ({r.status_code})")
                else:
                    await self.client.set_variant_price(product, info["variant_uuid"], orig, self.cfg.zettle.currency)
            self.pushed.clear()

            # verify
            library = {p["uuid"]: p for p in await self.client.list_products()}
            wrong = []
            for did, info in self.products.items():
                product = library.get(info["product_uuid"])
                variant = next((v for v in (product or {}).get("variants", []) if v["uuid"] == info["variant_uuid"]), None)
                current = ((variant or {}).get("price") or {}).get("amount")
                if current != info["original"]:
                    wrong.append(f"{info['name']}: is {current}, should be {info['original']}")
            if wrong:
                self.status.error("Restore check failed: " + "; ".join(wrong))
                self.status.restored = False
                return False
            done = self.backup_dir / f"restored-{datetime.now():%Y%m%d-%H%M%S}.json"
            self.active_file.replace(done)
            self.status.restored = True
            self.status.good("All prices restored and checked")
            return True


class DemoSimulator:
    """Fake bar crowd: buys more of what's cheap, with busy and quiet spells."""

    def __init__(self, market: Market, rng: random.Random | None = None, rate_per_min: float = 12):
        self.market = market
        self.rng = rng or random.Random()
        self.rate = rate_per_min
        self.status = Status()
        self.status.good("Demo mode - simulated sales")

    def step(self, dt: float) -> None:
        if not self.market.running:
            return
        busy = 1.0 + 0.6 * __import__("math").sin(time.time() / 90)
        crash_boost = 3.0 if self.market.in_crash else 1.0
        expected = self.rate * busy * crash_boost * dt / 60
        n = int(expected) + (1 if self.rng.random() < expected % 1 else 0)
        drinks = list(self.market.drinks.values())
        for _ in range(n):
            weights = [max(0.05, (2 * s.cfg.base - s.shown) / s.cfg.base) ** 3 * (1.5 if s.cfg.id == "bier" else 1)
                       for s in drinks]
            s = self.rng.choices(drinks, weights)[0]
            self.market.record_sale(s.cfg.id, 1)
