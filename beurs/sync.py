"""Connects the market to Zettle (or to a simulator in demo mode).

Safety rules when the beurs prices are sent to Zettle (Settings > "Update prices in Zettle"):
  1. Before anything is changed, the full product library is saved to
     backups/products-<time>.json, and the original prices of the beurs drinks to
     backups/active-beurs.json. If that fails, the beurs does not start.
  2. Only the items shown on the beurs (zettle.category / exclude) are ever written.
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

import math

from .config import Config, ConfigError, DrinkConfig, validate_drinks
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
        self.write = cfg.sales.zettle_prices
        self.backup_dir = backup_dir
        self.status = Status()
        self.products: dict[str, dict] = {}   # item id -> {"product_uuid", "variant_uuid", "original", "name"}
        self.drinks: list[DrinkConfig] = []
        self.skipped: list[str] = []
        self.pushed: dict[str, int] = {}      # drink id -> cents last written
        self.since_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        self._push_lock = asyncio.Lock()

    @property
    def active_file(self) -> Path:
        return self.backup_dir / "active-beurs.json"

    # ------------------------------------------------------------------ setup
    def _limits(self, base: float) -> tuple[float, float, float]:
        d, step = self.cfg.market.defaults, self.cfg.market.price_step
        floor = max(step, math.ceil(round(base * (1 - d.max_down) / step, 6)) * step)
        ceiling = math.floor(round(base * (1 + d.max_up) / step, 6)) * step
        floor, ceiling = round(min(floor, base), 2), round(max(ceiling, base), 2)
        rise = max(step, round(base * d.step_pct / step) * step)
        return floor, ceiling, round(rise, 2)

    def build_catalogue(self, library: list[dict], originals: dict | None = None) -> tuple[list[DrinkConfig], list[str]]:
        """Turn the Zettle product library into beurs items.

        Every variant with a fixed price becomes one item. `originals` (variant uuid -> cents)
        replaces the current Zettle price, used when an earlier beurs was not closed properly.
        """
        z = self.cfg.zettle
        cat = _norm(z.category)
        excluded = {_norm(x) for x in z.exclude}
        overrides = {_norm(o.zettle_name): o for o in self.cfg.overrides}
        items, skipped = [], []
        self.products = {}
        for p in library:
            pname = (p.get("name") or "").strip()
            pcat = _norm(((p.get("category") or {}).get("name")) or "")
            if cat and pcat != cat:
                continue
            if _norm(pname) in excluded:
                continue
            variants = p.get("variants") or []
            pcat_name = (((p.get("category") or {}).get("name")) or "").strip()
            pres = p.get("presentation") or {}
            image = pres.get("imageUrl") or ""
            keys = p.get("imageLookupKeys") or []
            if not image and keys:
                image = f"https://image.izettle.com/productimage/L/{keys[0]}"
            for v in variants:
                vimg = ((v.get("presentation") or {}).get("imageUrl")) or image
                vname = (v.get("name") or "").strip()
                name = pname if len(variants) == 1 or not vname else f"{pname} {vname}"
                o = overrides.get(_norm(name)) or overrides.get(_norm(pname))
                if o and o.hide:
                    continue
                cents = (v.get("price") or {}).get("amount")
                if originals and v.get("uuid") in originals:
                    cents = originals[v["uuid"]]
                if not isinstance(cents, (int, float)) or cents <= 0:
                    skipped.append(name)
                    continue
                base = cents / 100
                floor, ceiling, step = self._limits(base)
                cost = ((v.get("costPrice") or {}).get("amount") or 0) / 100
                if self.cfg.market.defaults.floor_at_cost and cost > floor:
                    step_ = self.cfg.market.price_step
                    floor = min(base, round(math.ceil(round(cost / step_, 6)) * step_, 2))
                if o:
                    floor = o.floor if o.floor is not None else floor
                    ceiling = o.ceiling if o.ceiling is not None else ceiling
                    step = o.step if o.step is not None else step
                    cost = o.cost if o.cost is not None else cost
                did = v["uuid"]
                items.append(DrinkConfig(
                    id=did, name=(o.name if o and o.name else name), base=base, floor=floor, ceiling=ceiling,
                    step=step, zettle_name=name, cost=cost, symbol=(o.symbol if o else ""), image=vimg,
                    category=pcat_name,
                ))
                self.products[did] = {
                    "name": name,
                    "product_uuid": p["uuid"],
                    "variant_uuid": v["uuid"],
                    "original": int(cents),
                }
        return items, skipped

    async def setup(self) -> list[DrinkConfig]:
        """Load the items from Zettle and (when prices go to Zettle) make the backup. Returns the items."""
        library = await self.client.list_products()

        originals = None
        if self.write and self.active_file.exists():
            old = json.loads(self.active_file.read_text())
            originals = {info["variant_uuid"]: info["original"] for info in old.get("drinks", {}).values()
                         if info.get("original") is not None}

        items, skipped = self.build_catalogue(library, originals)
        if not items:
            where = f"category {self.cfg.zettle.category!r}" if self.cfg.zettle.category else "the product library"
            raise ZettleError(f"No products with a fixed price found in {where}.")
        try:
            validate_drinks(self.cfg, items)
        except ConfigError as e:
            raise ZettleError(str(e)) from e
        self.drinks = items
        self.skipped = skipped
        note = f" ({len(skipped)} without fixed price skipped)" if skipped else ""

        if not self.write:
            self.status.good(f"Connected to Zettle, {len(items)} items loaded{note}")
            return items

        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        full = self.backup_dir / f"products-{stamp}.json"
        full.write_text(json.dumps(library, indent=2, ensure_ascii=False))
        self.status.backup_file = str(full)
        self.leftover = bool(originals) and not getattr(self, "_setup_done", False)
        if self.leftover:
            self.status.errors.insert(0, {"t": time.time(), "text":
                "Previous beurs was not closed properly - the original prices are put back now."})
        self.active_file.write_text(json.dumps(
            {"created": stamp, "full_backup": full.name, "drinks": self.products}, indent=2, ensure_ascii=False))
        self.status.restored = False
        self._setup_done = True
        self.status.good(f"Connected, backup saved ({full.name}), {len(items)} items loaded{note}")
        return items

    # ------------------------------------------------------------------ sales
    async def poll(self) -> int:
        per_product: dict[str, list[str]] = {}
        for k, v in self.products.items():
            per_product.setdefault(v["product_uuid"], []).append(k)
        purchases = await self.client.new_purchases(self.since_iso)
        n = 0
        for p in purchases:
            for line in p.lines:
                did = line.get("variantUuid") if line.get("variantUuid") in self.products else None
                if not did:
                    same = per_product.get(line.get("productUuid"), [])
                    did = same[0] if len(same) == 1 else None
                if not did:
                    continue  # not a beurs drink: ignore
                try:
                    qty = float(line.get("quantity", 1))
                except (TypeError, ValueError):
                    qty = 1.0
                unit = line.get("unitPrice")
                self.market.record_sale(did, qty, unit / 100 if isinstance(unit, (int, float)) else None, source="zettle")
                n += 1
        self.status.last_poll = time.time()
        return n

    # ------------------------------------------------------------------ prices
    async def _write_group(self, library: dict, changes: dict[str, int | None]) -> None:
        """changes: drink id -> cents (None = remove price). One PUT per product."""
        by_product: dict[str, dict[str, int | None]] = {}
        for did, cents in changes.items():
            info = self.products[did]
            by_product.setdefault(info["product_uuid"], {})[info["variant_uuid"]] = cents
        for puuid, vchanges in by_product.items():
            product = library.get(puuid)
            if not product:
                raise ZettleError(f"Product {puuid} disappeared from Zettle")
            await self.client.set_variant_prices(product, vchanges, self.cfg.zettle.currency)

    async def push_prices(self, prices: dict[str, float]) -> None:
        if not self.write:
            return
        async with self._push_lock:
            todo = {did: to_cents(p) for did, p in prices.items()
                    if did in self.products and self.pushed.get(did) != to_cents(p)}
            if not todo:
                return
            library = {p["uuid"]: p for p in await self.client.list_products()}
            await self._write_group(library, todo)
            self.pushed.update(todo)
            self.status.last_push = time.time()

    async def restore(self, keep_active: bool = False) -> bool:
        """Put the original prices back and verify. Returns True if all match.
        keep_active: keep the crash-safety file (used at start-up, when the beurs keeps running)."""
        if not self.write:
            return True
        async with self._push_lock:
            def current(library, info):
                product = library.get(info["product_uuid"]) or {}
                v = next((v for v in product.get("variants", []) if v["uuid"] == info["variant_uuid"]), None)
                return ((v or {}).get("price") or {}).get("amount")

            library = {p["uuid"]: p for p in await self.client.list_products()}
            todo = {did: info["original"] for did, info in self.products.items()
                    if info["product_uuid"] in library and current(library, info) != info["original"]}
            if todo:
                await self._write_group(library, todo)
            self.pushed.clear()

            library = {p["uuid"]: p for p in await self.client.list_products()}
            wrong = [f"{info['name']}: is {current(library, info)}, should be {info['original']}"
                     for info in self.products.values() if current(library, info) != info["original"]]
            if wrong:
                self.status.error("Restore check failed: " + "; ".join(wrong[:5]))
                self.status.restored = False
                return False
            if self.active_file.exists() and not keep_active:
                self.active_file.replace(self.backup_dir / f"restored-{datetime.now():%Y%m%d-%H%M%S}.json")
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
        self.status.good("Demo - simulated sales, no Zettle")

    def step(self, dt: float) -> None:
        if not self.market.running:
            return
        busy = 1.0 + 0.6 * __import__("math").sin(time.time() / 90)
        crash_boost = 3.0 if self.market.in_crash else 1.0
        expected = self.rate * busy * crash_boost * dt / 60
        n = int(expected) + (1 if self.rng.random() < expected % 1 else 0)
        drinks = self.market.visible()           # only what is switched on in admin
        if not drinks:
            return
        for _ in range(n):
            weights = [max(0.05, (2 * s.cfg.base - s.shown) / s.cfg.base) ** 3 * (1.5 if s is drinks[0] else 1)
                       for s in drinks]
            s = self.rng.choices(drinks, weights)[0]
            self.market.record_sale(s.cfg.id, 1)
