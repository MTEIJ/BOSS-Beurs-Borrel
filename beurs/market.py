"""The price engine.

Each drink has an internal "live" price that moves continuously:
  * every unit sold pushes it up by `step`, and nudges the other drinks down a little
  * when nobody buys, it drifts back to the base price (exponential decay)
  * a bit of random noise keeps the screen alive

The price customers pay ("shown") is the live price rounded to `price_step`,
fixed for a round of `round_seconds` so the TV and the till always agree.
During a crash every drink is at its floor.
"""
from __future__ import annotations

import math
import random
import time
from collections import deque
from dataclasses import dataclass, field

from .config import Config, DrinkConfig

HISTORY_SECONDS = 3 * 3600


@dataclass
class DrinkState:
    cfg: DrinkConfig
    live: float
    shown: float
    previous: float
    sold: float = 0.0
    revenue: float = 0.0
    history: deque = field(default_factory=lambda: deque(maxlen=2000))


class Market:
    def __init__(self, cfg: Config, clock=time.time, rng: random.Random | None = None):
        self.cfg = cfg
        self.m = cfg.market
        self.clock = clock
        self.rng = rng or random.Random()
        self.drinks: dict[str, DrinkState] = {
            d.id: DrinkState(cfg=d, live=d.base, shown=d.base, previous=d.base) for d in cfg.drinks
        }
        self.running = False
        self.started_at: float | None = None
        self.last_tick: float | None = None
        self.round_started: float | None = None
        self.crash_until: float | None = None
        self.next_auto_crash: float | None = None
        self.auto_crash = self.m.crash.auto
        self.version = 0  # bumps whenever the shown prices change
        self.events: deque = deque(maxlen=50)

    # ------------------------------------------------------------------ helpers
    def _round(self, d: DrinkConfig, x: float) -> float:
        step = self.m.price_step
        x = round(round(x / step) * step, 2)
        return round(min(max(x, d.floor), d.ceiling), 2)

    def _clamp(self, d: DrinkConfig, x: float) -> float:
        return min(max(x, d.floor), d.ceiling)

    def _log(self, kind: str, text: str, now: float) -> None:
        self.events.appendleft({"t": now, "kind": kind, "text": text})

    def _schedule_auto_crash(self, now: float) -> None:
        c = self.m.crash
        self.next_auto_crash = now + self.rng.uniform(c.min_minutes_between, c.max_minutes_between) * 60

    def _set_shown(self, now: float, prices: dict[str, float]) -> bool:
        changed = False
        for did, p in prices.items():
            s = self.drinks[did]
            if abs(s.shown - p) > 1e-9:
                s.previous = s.shown
                s.shown = p
                changed = True
            s.history.append((now, s.shown))
        # trim old history
        for s in self.drinks.values():
            while s.history and s.history[0][0] < now - HISTORY_SECONDS:
                s.history.popleft()
        if changed:
            self.version += 1
        return changed

    @property
    def in_crash(self) -> bool:
        return self.crash_until is not None

    # ------------------------------------------------------------------ control
    def start(self) -> None:
        now = self.clock()
        self.running = True
        self.started_at = now
        self.last_tick = now
        self.round_started = now
        if self.auto_crash:
            self._schedule_auto_crash(now)
        self._set_shown(now, {k: self._round(s.cfg, s.live) for k, s in self.drinks.items()})
        self.version += 1
        self._log("info", "Market open", now)

    def stop(self) -> None:
        now = self.clock()
        self.running = False
        self.crash_until = None
        self.next_auto_crash = None
        for s in self.drinks.values():
            s.live = s.cfg.base
        self._set_shown(now, {k: s.cfg.base for k, s in self.drinks.items()})
        self.version += 1
        self._log("info", "Market closed - prices back to normal", now)

    def set_auto_crash(self, on: bool) -> None:
        self.auto_crash = on
        if on and self.running and not self.in_crash:
            self._schedule_auto_crash(self.clock())
        if not on:
            self.next_auto_crash = None

    def crash(self, duration: float | None = None) -> None:
        if not self.running:
            return
        now = self.clock()
        duration = duration or self.m.crash.duration_seconds
        self.crash_until = now + duration
        self.next_auto_crash = None
        self._set_shown(now, {k: s.cfg.floor for k, s in self.drinks.items()})
        self._log("crash", "MARKET CRASH!", now)

    def _end_crash(self, now: float) -> None:
        self.crash_until = None
        f = self.m.crash.after_crash
        for s in self.drinks.values():
            s.live = s.cfg.floor + f * (s.cfg.base - s.cfg.floor)
        self.round_started = now
        self._set_shown(now, {k: self._round(s.cfg, s.live) for k, s in self.drinks.items()})
        if self.auto_crash:
            self._schedule_auto_crash(now)
        self._log("info", "Crash over - trading resumes", now)

    # ------------------------------------------------------------------ demand
    def record_sale(self, drink_id: str, qty: float = 1, unit_price: float | None = None) -> None:
        s = self.drinks[drink_id]
        price = s.shown if unit_price is None else unit_price
        s.sold += qty
        s.revenue += qty * price
        if not self.running:
            return
        now = self.clock()
        if not self.in_crash:
            s.live = self._clamp(s.cfg, s.live + s.cfg.step * qty)
            others = [o for o in self.drinks.values() if o is not s]
            for o in others:
                # the "rise" is shared out over the other drinks
                drop = self.m.cross_effect * o.cfg.step * qty / len(others)
                o.live = self._clamp(o.cfg, o.live - drop)
        if qty > 0:
            self._log("sale", f"{s.cfg.name} x{qty:g} @ €{price:.2f}", now)
        if self.m.round_seconds <= 0 and not self.in_crash:
            self._set_shown(now, {k: self._round(o.cfg, o.live) for k, o in self.drinks.items()})

    # ------------------------------------------------------------------ time
    def tick(self) -> bool:
        """Advance the market. Returns True if the shown prices changed."""
        if not self.running:
            return False
        now = self.clock()
        dt = max(0.0, now - (self.last_tick or now))
        self.last_tick = now

        if self.in_crash:
            if now >= self.crash_until:
                self._end_crash(now)
                return True
            return False

        if self.auto_crash and self.next_auto_crash and now >= self.next_auto_crash:
            self.crash()
            return True

        tau = max(1.0, self.m.decay_minutes * 60)
        k = 1 - math.exp(-dt / tau)
        for s in self.drinks.values():
            s.live += (s.cfg.base - s.live) * k

        rs = self.m.round_seconds
        if rs <= 0:
            if dt > 0 and self.m.noise:
                for s in self.drinks.values():
                    s.live = self._clamp(s.cfg, s.live + self.rng.gauss(0, self.m.noise * s.cfg.base) * math.sqrt(dt / 60))
            return self._set_shown(now, {k: self._round(s.cfg, s.live) for k, s in self.drinks.items()})

        if now - self.round_started >= rs:
            self.round_started = now
            for s in self.drinks.values():
                if self.m.noise:
                    s.live = self._clamp(s.cfg, s.live + self.rng.gauss(0, self.m.noise * s.cfg.base))
            self._set_shown(now, {k: self._round(s.cfg, s.live) for k, s in self.drinks.items()})
            self.version += 1  # a new round always counts, even if nothing moved
            return True
        return False

    # ------------------------------------------------------------------ output
    def snapshot(self, include_history: bool = True) -> dict:
        now = self.clock()
        rs = self.m.round_seconds
        next_round = None
        if self.running and rs > 0 and not self.in_crash and self.round_started:
            next_round = max(0.0, self.round_started + rs - now)
        drinks = []
        for did, s in self.drinks.items():
            d = s.cfg
            item = {
                "id": did,
                "name": d.name,
                "price": s.shown,
                "previous": s.previous,
                "base": d.base,
                "floor": d.floor,
                "ceiling": d.ceiling,
                "change_pct": round((s.shown - d.base) / d.base * 100, 1),
                "trend": "up" if s.shown > s.previous + 1e-9 else "down" if s.shown < s.previous - 1e-9 else "flat",
                "sold": s.sold,
                "revenue": round(s.revenue, 2),
                "cost": d.cost,
                "margin": round(s.revenue - s.sold * d.cost, 2),
            }
            if include_history:
                item["history"] = [[round(t), p] for t, p in s.history]
            drinks.append(item)
        return {
            "now": now,
            "running": self.running,
            "version": self.version,
            "crash": self.in_crash,
            "crash_left": max(0.0, self.crash_until - now) if self.in_crash else None,
            "next_round_in": next_round,
            "round_seconds": rs,
            "auto_crash": self.auto_crash,
            "next_auto_crash_in": (self.next_auto_crash - now) if self.next_auto_crash else None,
            "drinks": drinks,
            "events": list(self.events)[:20],
            "totals": {
                "sold": sum(s.sold for s in self.drinks.values()),
                "revenue": round(sum(s.revenue for s in self.drinks.values()), 2),
                "margin": round(sum(s.revenue - s.sold * s.cfg.cost for s in self.drinks.values()), 2),
            },
        }
