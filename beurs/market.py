"""The price engine.

Each drink has an internal "live" price that moves continuously:
  * every unit sold pushes it up by `step`, and nudges the other drinks down a little
  * when nobody buys, it drifts back to the base price (exponential decay)
  * nothing else: the price you pay only moves because of sales, decay and crashes
  * the chart line ("indicative") adds a small visual wiggle so the screen looks alive;
    that wiggle never ends up in the price you pay

The price customers pay ("shown") is the live price rounded to `price_step`,
fixed for a round of `round_seconds` so the TV and the Kassa always agree.
During a crash every drink is at its floor.
"""
from __future__ import annotations

import math
import random
import re
import time
from collections import deque
from datetime import datetime, timedelta
from dataclasses import dataclass, field

from .config import Config, DrinkConfig

HISTORY_SECONDS = 3 * 3600
SAMPLE_SECONDS = 5          # how often the live price is recorded for the charts
CHART_SECONDS = 60 * 60     # charts show the last hour
CHART_POINTS = 180


LIMIT_MARGIN = 10.0       # euros before the hard limit: random crashes stop, prices lean up
PLAN_SLACK = 5.0          # euros ahead of the plan before random crashes pause
# "Price noise" in admin: (random move per round, chart wiggle between rounds) as a share of the price
NOISE_LEVELS = {"low": (0.015, 0.005), "medium": (0.03, 0.01), "high": (0.06, 0.02)}

def make_symbols(names: list[str], given: list[str] | None = None) -> list[str]:
    """Stock-style tickers: 'Heineken' -> HEIN, 'Radler 0.0' -> RADL, unique."""
    given = given or [""] * len(names)
    out, used = [], set(s.upper() for s in given if s)
    for name, g in zip(names, given):
        g = re.sub(r"[^A-Z0-9]", "", (g or "").upper())[:6]
        if g:
            out.append(g)
            continue
        words = re.findall(r"[A-Za-z]+", name) or ["X"]
        words = [w for w in words if w.lower() not in ("beurs", "de", "het", "van")] or words
        base = (words[0][:4] if len(words) == 1 else (words[0][:3] + words[1][0])).upper()
        cand, i = base, 2
        while cand in used:
            cand = f"{base[:3]}{i}"
            i += 1
        used.add(cand)
        out.append(cand)
    return out


@dataclass
class DrinkState:
    cfg: DrinkConfig
    live: float
    shown: float
    previous: float
    sold: float = 0.0
    revenue: float = 0.0
    wiggle: float = 0.0             # visual only (chart line), never in the pay price
    fixed: float | None = None      # manual fixed price (e.g. 0 for a free keg); None = market price
    normal_revenue: float = 0.0     # same units at the original price
    cost_total: float = 0.0
    crash_discount: float = 0.0     # given away during crashes vs original price
    symbol: str = ""
    high: float = 0.0
    low: float = 0.0
    history: deque = field(default_factory=lambda: deque(maxlen=2000))   # (t, shown) at each change
    ticks: deque = field(default_factory=lambda: deque(maxlen=HISTORY_SECONDS // SAMPLE_SECONDS))  # (t, live)


class Market:
    def __init__(self, cfg: Config, clock=time.time, rng: random.Random | None = None,
                 drinks: list[DrinkConfig] | None = None):
        self.cfg = cfg
        self.m = cfg.market
        self.clock = clock
        self.rng = rng or random.Random()
        self.drinks: dict[str, DrinkState] = {}
        self.index_ticks: deque = deque(maxlen=HISTORY_SECONDS // SAMPLE_SECONDS)
        self.last_sample = 0.0
        self.set_drinks(cfg.drinks if drinks is None else drinks)
        self.running = False
        self.started_at: float | None = None
        self.last_tick: float | None = None
        self.round_started: float | None = None
        self.crash_until: float | None = None
        self.next_auto_crash: float | None = None
        self.auto_crash = self.m.crash.auto
        self.version = 0  # bumps whenever the shown prices change
        self.events: deque = deque(maxlen=50)
        self.pnl_ticks: deque = deque(maxlen=HISTORY_SECONDS // 30)   # (t, revenue - normal revenue)
        self.last_pnl_sample = 0.0
        self.guard_tripped = False
        self.guard_override = False
        self.pre_crash: dict[str, float] = {}
        self.crash_depth: float | None = None
        self.sales: list[dict] = []     # every sale, for the CSV export

    def set_drinks(self, drinks: list[DrinkConfig]) -> None:
        """(Re)load the items, e.g. from the Zettle product library. Only while closed."""
        if getattr(self, "running", False):
            raise RuntimeError("Close the market before changing the items")
        for d in drinks:               # the original name stays the key for the saved layout, even after a rename
            if not d.zettle_name:
                d.zettle_name = d.name
        symbols = make_symbols([d.name for d in drinks], [d.symbol for d in drinks])
        self.drinks = {
            d.id: DrinkState(cfg=d, live=d.base, shown=d.base, previous=d.base, symbol=sym, high=d.base, low=d.base)
            for d, sym in zip(drinks, symbols)
        }
        self.index_ticks.clear()
        self.hidden = set()

    def set_order(self, drink_ids: list[str]) -> None:
        """Reorder items according to `drink_ids` (unknown ids ignored; unlisted items stay at the end)."""
        seen = set()
        ordered: dict[str, DrinkState] = {}
        for did in drink_ids:
            if did in self.drinks and did not in seen:
                ordered[did] = self.drinks[did]
                seen.add(did)
        for did, state in self.drinks.items():
            if did not in seen:
                ordered[did] = state
        self.drinks = ordered

    # ------------------------------------------------------------------ helpers
    def _round(self, d: DrinkConfig, x: float) -> float:
        step = self.m.price_step
        x = round(math.floor(x / step + 0.5 + 1e-9) * step, 2)   # half up, immune to float noise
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
            if did in self.hidden:
                p = s.cfg.base          # hidden items never move
            elif s.fixed is not None:
                p = s.fixed             # manual fixed price wins, also in a crash
            if abs(s.shown - p) > 1e-9:
                s.previous = s.shown
                s.shown = p
                changed = True
            if self.running:
                s.high = max(s.high, p)
                s.low = min(s.low, p)
            s.history.append((now, s.shown))
        # trim old history
        for s in self.drinks.values():
            while s.history and s.history[0][0] < now - HISTORY_SECONDS:
                s.history.popleft()
        if changed:
            self.version += 1
        return changed

    # ------------------------------------------------------------------ hidden items
    def visible(self) -> list[DrinkState]:
        return [s for k, s in self.drinks.items() if k not in self.hidden]

    def set_visible(self, drink_id: str, visible: bool) -> None:
        """Hidden items leave the screens and stay at their original price."""
        s = self.drinks[drink_id]
        if visible:
            self.hidden.discard(drink_id)
        else:
            self.hidden.add(drink_id)
            s.live, s.wiggle = s.cfg.base, 0.0
        self._set_shown(self.clock(), {drink_id: s.cfg.base if not visible else self._round(s.cfg, s.live)})
        self.version += 1
        self._log("info", f"{s.cfg.name} {'back on' if visible else 'taken off'} the beurs", self.clock())

    def trading(self) -> list[DrinkState]:
        """Items whose price the market moves (on the beurs and no fixed price)."""
        return [s for s in self.visible() if s.fixed is None]

    def set_fixed(self, drink_id: str, price: float | None) -> None:
        s = self.drinks[drink_id]
        if price is not None and price < 0:
            raise ValueError("Price can't be negative")
        s.fixed = None if price is None else round(price, 2)
        if price is None:
            s.live = s.cfg.base if drink_id in self.hidden else s.live
        self._set_shown(self.clock(), {drink_id: s.fixed if s.fixed is not None else
                                       (self.crash_price(s.cfg, self.crash_depth) if self.in_crash else self._round(s.cfg, s.live))})
        self.version += 1
        self._log("info", f"{s.cfg.name}: " + (f"fixed price €{s.fixed:.2f}" if s.fixed is not None else "back to market price"), self.clock())

    def set_name(self, drink_id: str, name: str) -> None:
        """Name on the beurs (TV, Kassa, admin). Empty = back to the original (Zettle) name."""
        d = self.drinks[drink_id].cfg
        clean = " ".join("".join(ch for ch in (name or "") if ch.isprintable()).split())[:40]
        d.name = clean or d.zettle_name or d.name
        self.version += 1

    def rename_folder(self, old: str, new: str) -> int:
        clean = " ".join("".join(ch for ch in (new or "") if ch.isprintable()).split())[:40]
        if not clean:
            raise ValueError("A folder needs a name")
        n = 0
        for s in self.drinks.values():
            if s.cfg.category == old:
                s.cfg.category = clean
                n += 1
        self.version += 1
        return n

    def set_category(self, drink_id: str, category: str) -> None:
        clean = "".join(ch for ch in (category or "") if ch.isprintable())
        self.drinks[drink_id].cfg.category = " ".join(clean.split())[:40]
        self.version += 1

    def set_limits(self, drink_id: str, floor: float | None = None, ceiling: float | None = None,
                   cost: float | None = None) -> None:
        s = self.drinks[drink_id]
        f = s.cfg.floor if floor is None else round(floor, 2)
        c = s.cfg.ceiling if ceiling is None else round(ceiling, 2)
        if f < 0 or c <= 0 or f > c:
            raise ValueError("Need 0 <= min <= max")
        if cost is not None and cost < 0:
            raise ValueError("Cost can't be negative")
        s.cfg.floor, s.cfg.ceiling = f, c
        if cost is not None:
            s.cfg.cost = round(cost, 2)
        s.live = self._clamp(s.cfg, s.live)
        if s.fixed is None and drink_id not in self.hidden and not self.in_crash:
            self._set_shown(self.clock(), {drink_id: self._round(s.cfg, s.live)})
            self.version += 1

    def _index(self, attr: str) -> float:
        vis = self.trading()
        if not vis:
            return 1000.0
        return 1000 * sum(getattr(s, attr) / s.cfg.base for s in vis) / len(vis)

    def _sample(self, now: float, force: bool = False) -> None:
        if not force and now - self.last_sample < SAMPLE_SECONDS:
            return
        self.last_sample = now
        for s in self.drinks.values():
            s.ticks.append((now, s.shown if self.in_crash else self.indicative(s)))
        self.index_ticks.append((now, self._index("shown") if self.in_crash else self._index_indicative()))

    def indicative(self, s: DrinkState) -> float:
        """Where the price is heading (pay price follows it at the next round) + visual wiggle."""
        if s.fixed is not None:
            return s.fixed
        if s.cfg.id in self.hidden:
            return s.cfg.base
        return self._clamp(s.cfg, s.live + s.wiggle)

    def _index_indicative(self) -> float:
        vis = self.trading()
        if not vis:
            return 1000.0
        return 1000 * sum(self.indicative(s) / s.cfg.base for s in vis) / len(vis)

    @property
    def in_crash(self) -> bool:
        return self.crash_until is not None

    # ------------------------------------------------------------------ control
    def start(self) -> None:
        now = self.clock()
        self.running = True
        for s in self.drinks.values():
            s.high = s.low = s.shown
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

    def set_auto_crash(self, on: bool, manual: bool = False) -> None:
        self.auto_crash = on
        if on and manual and self.guard_tripped:
            self.guard_override = True   # admin switched crashes back on: respect that
            self.guard_tripped = False
        if on and self.running and not self.in_crash:
            self._schedule_auto_crash(self.clock())
        if not on:
            self.next_auto_crash = None

    def crash_price(self, d: DrinkConfig, depth: float | None) -> float:
        if depth is None:
            return d.floor
        return self._round(d, max(d.floor, d.base * (1 - depth)))

    def crash(self, duration: float | None = None, depth: float | None = -1) -> None:
        """depth: share below the original price (0.15 = -15%); None = floor; -1 = config default."""
        if not self.running:
            return
        now = self.clock()
        duration = duration or self.m.crash.duration_seconds
        depth = self.m.crash.depth if depth == -1 else depth
        if not self.in_crash:
            self.pre_crash = {k: s.live for k, s in self.drinks.items()}
        self.crash_depth = depth
        self.crash_until = now + duration
        self.next_auto_crash = None
        self._set_shown(now, {k: self.crash_price(s.cfg, depth) for k, s in self.drinks.items()})
        self._sample(now, force=True)
        label = f" -{depth * 100:.0f}%" if depth is not None else ""
        self._log("crash", f"MARKET CRASH!{label}", now)

    def _end_crash(self, now: float) -> None:
        self.crash_until = None
        f = self.m.crash.after_crash
        for k, s in self.drinks.items():
            if self.m.crash.restore_previous and k in self.pre_crash:
                s.live = self.pre_crash[k]
            else:
                s.live = s.cfg.floor + f * (s.cfg.base - s.cfg.floor)
        self.pre_crash = {}
        self.round_started = now
        self._set_shown(now, {k: self._round(s.cfg, s.live) for k, s in self.drinks.items()})
        if self.auto_crash:
            self._schedule_auto_crash(now)
        self._log("info", "Crash over - trading resumes", now)

    # ------------------------------------------------------------------ demand
    def record_sale(self, drink_id: str, qty: float = 1, unit_price: float | None = None, source: str = "manual",
                    ref: str = "") -> None:
        s = self.drinks[drink_id]
        price = s.shown if unit_price is None else unit_price
        s.sold += qty
        s.revenue += qty * price
        s.normal_revenue += qty * s.cfg.base
        s.cost_total += qty * s.cfg.cost
        if self.in_crash:
            s.crash_discount += qty * (s.cfg.base - price)
        now = self.clock()
        self.sales.append({"t": now, "id": drink_id, "symbol": s.symbol, "name": s.cfg.name, "qty": qty,
                           "price": round(price, 2), "original": s.cfg.base, "cost": s.cfg.cost,
                           "crash": self.in_crash, "source": source, "ref": ref})
        if not self.running:
            return
        self._check_guard(now)
        if not self.in_crash and drink_id not in self.hidden and s.fixed is None:
            s.live = self._clamp(s.cfg, s.live + s.cfg.step * qty)
            others = [o for o in self.trading() if o is not s]
            for o in others:
                # the "rise" is shared out over the other drinks
                drop = self.m.cross_effect * o.cfg.step * qty / len(others)
                o.live = self._clamp(o.cfg, o.live - drop)
        self._sample(now, force=True)
        if qty > 0:
            self._log("sale", f"{s.cfg.name} x{qty:g} @ €{price:.2f}", now)
        if self.m.round_seconds <= 0 and not self.in_crash:
            self._set_shown(now, {k: self._round(o.cfg, o.live) for k, o in self.drinks.items()})

    # ------------------------------------------------------------------ profit / loss
    def pnl(self) -> dict:
        """Takings compared with selling exactly the same drinks at their original prices."""
        rev = sum(s.revenue for s in self.drinks.values())
        normal = sum(s.normal_revenue for s in self.drinks.values())
        cost = sum(s.cost_total for s in self.drinks.values())
        sold = sum(s.sold for s in self.drinks.values())
        with_cost = sum(s.sold for s in self.drinks.values() if s.cfg.cost > 0)
        effect = rev - normal
        return {
            "revenue": round(rev, 2),
            "normal_revenue": round(normal, 2),
            "effect": round(effect, 2),                       # + = beurs earned more than normal prices
            "effect_pct": round(effect / normal * 100, 2) if normal else 0.0,
            "cost": round(cost, 2),
            "profit": round(rev - cost, 2),
            "normal_profit": round(normal - cost, 2),
            "crash_discount": round(sum(s.crash_discount for s in self.drinks.values()), 2),
            "avg_paid": round(rev / sold, 2) if sold else 0.0,
            "avg_normal": round(normal / sold, 2) if sold else 0.0,
            "cost_coverage_pct": round(with_cost / sold * 100) if sold else 100,
            "guard_pct": self.m.guard.stop_crashes_below_pct,
            "guard_tripped": self.guard_tripped,
            "target": self.m.guard.target,
            "target_room": None if self.target_room() is None else round(self.target_room(), 2),
            "plan": None if self.plan() is None else round(self.plan(), 2),
            "hard_limit": self.m.guard.hard_limit,
            "near_limit": self.near_limit(),
        }

    def target_room(self) -> float | None:
        """Euros left before the target result is reached (negative = past it). None = no target."""
        t = self.m.guard.target
        if t is None:
            return None
        return sum(s.revenue - s.normal_revenue for s in self.drinks.values()) - t

    def effect(self) -> float:
        """Takings minus the same drinks at normal prices (+ = earned, - = given away)."""
        return sum(s.revenue - s.normal_revenue for s in self.drinks.values())

    def plan_share(self, now: float | None = None) -> float:
        """How far into the planned evening we are (0 before the start, 1 after the end)."""
        g = self.m.guard
        try:
            t = datetime.fromtimestamp(self.clock() if now is None else now)
            sh, sm = (int(x) for x in g.start_time.split(":"))
            eh, em = (int(x) for x in g.end_time.split(":"))
        except (ValueError, OSError):
            return 1.0
        start = t.replace(hour=sh, minute=sm, second=0, microsecond=0)
        end = t.replace(hour=eh, minute=em, second=0, microsecond=0)
        if end <= start:                         # e.g. 21:00 - 02:00
            end += timedelta(days=1)
            if t < start and t + timedelta(days=1) < end:
                start -= timedelta(days=1)
                end -= timedelta(days=1)
        if t <= start:
            return 0.0
        if t >= end:
            return 1.0
        return (t - start) / (end - start)

    def plan(self) -> float | None:
        """Where the result should be by now if the target is spread evenly over the evening."""
        t = self.m.guard.target
        return None if t is None else t * self.plan_share()

    def near_limit(self) -> bool:
        lim = self.m.guard.hard_limit
        if lim is None:
            return False
        e = self.effect()
        return e <= lim + LIMIT_MARGIN if lim < 0 else e >= lim - LIMIT_MARGIN

    def bias(self) -> float:
        """Where prices drift to, relative to the original price.

        Feed-forward: the lean that gives the target over the expected turnover (-50 on 200 = -25%, capped).
        Feedback: behind plan -> lean harder, ahead -> softer. Near the hard limit: lean the other way.
        Never more than max_lean either way."""
        g = self.m.guard
        cap = max(0.0, min(0.5, g.max_lean))
        if self.near_limit():
            return cap if g.hard_limit < 0 else -cap
        if g.target is None:
            return 0.0
        turnover = max(20.0, g.expected_turnover or 200.0)
        base = g.target / turnover
        if self.plan_share() >= 1.0:
            base = 0.0                           # evening over: only correct what is left
        error = self.effect() - self.plan()      # + = earned more than planned (for a loss: not given away enough)
        lean = base - error / (turnover * 0.25)
        return max(-cap, min(cap, lean))

    def random_crash_allowed(self) -> tuple[bool, str]:
        if self.near_limit():
            return False, "Hard limit near"
        room = self.target_room()
        if room is None:
            return True, ""
        if room <= 0:
            return False, "Target reached"
        if self.effect() - self.plan() < -PLAN_SLACK:
            return False, "Ahead of plan"
        return True, ""

    def noise_amounts(self) -> tuple[float, float]:
        """(per-round price noise, chart wiggle) as a share of the price."""
        return NOISE_LEVELS.get(self.m.noise_level, (self.m.noise, self.m.jitter))

    def set_noise(self, level: str) -> None:
        if level not in NOISE_LEVELS and level != "off":
            raise ValueError(f"Unknown noise level: {level}")
        self.m.noise_level = level
        if level == "off":
            for s in self.drinks.values():
                s.wiggle = 0.0

    def _check_guard(self, now: float) -> None:
        g = self.m.guard.stop_crashes_below_pct
        if self.m.guard.target is not None:
            return                       # the target steers instead (see bias / tick)
        if g is None or not self.auto_crash or self.guard_override:
            return
        p = self.pnl()
        if p["normal_revenue"] >= 50 and p["effect_pct"] < g:   # wait for a meaningful amount of sales
            self.set_auto_crash(False)
            self.guard_tripped = True
            self._log("info", f"Profit guard: {p['effect_pct']:.1f}% vs original prices - random crashes switched off", now)

    def _sample_pnl(self, now: float) -> None:
        if now - self.last_pnl_sample >= 30:
            self.last_pnl_sample = now
            self.pnl_ticks.append((now, round(sum(s.revenue - s.normal_revenue for s in self.drinks.values()), 2)))

    # ------------------------------------------------------------------ time
    def tick(self) -> bool:
        """Advance the market. Returns True if the shown prices changed."""
        if not self.running:
            return False
        now = self.clock()
        dt = max(0.0, now - (self.last_tick or now))
        self.last_tick = now
        self._sample_pnl(now)

        if self.in_crash:
            if now >= self.crash_until:
                self._end_crash(now)
                self._sample(now, force=True)
                return True
            self._sample(now)
            return False

        if self.auto_crash and self.next_auto_crash and now >= self.next_auto_crash:
            ok, why = self.random_crash_allowed()
            if not ok:                              # target reached / ahead of plan / near the limit: try later
                self._schedule_auto_crash(now)
                self._log("info", f"{why} - random crash skipped", now)
            else:
                self.crash()
                return True

        noise, jitter = self.noise_amounts()
        bias = self.bias()
        tau = max(1.0, self.m.decay_minutes * 60)
        k = 1 - math.exp(-dt / tau)
        for s in self.drinks.values():
            anchor = self._clamp(s.cfg, s.cfg.base * (1 + bias))
            s.live += (anchor - s.live) * k
            if jitter and dt > 0:   # visual wiggle, pulled back to 0 within ~2 minutes
                s.wiggle = s.wiggle * math.exp(-dt / 120) + self.rng.gauss(0, jitter * s.cfg.base) * math.sqrt(dt / 60)
        self._sample(now)

        rs = self.m.round_seconds
        if rs <= 0:
            if dt > 0 and noise:
                for s in self.drinks.values():
                    s.live = self._clamp(s.cfg, s.live + self.rng.gauss(0, noise * s.cfg.base) * math.sqrt(dt / 60))
            return self._set_shown(now, {k: self._round(s.cfg, s.live) for k, s in self.drinks.items()})

        if now - self.round_started >= rs:
            self.round_started = now
            for s in self.drinks.values():
                if noise and s.fixed is None:
                    s.live = self._clamp(s.cfg, s.live + self.rng.gauss(0, noise * s.cfg.base))
            self._set_shown(now, {k: self._round(s.cfg, s.live) for k, s in self.drinks.items()})
            self.version += 1  # a new round always counts, even if nothing moved
            return True
        return False

    # ------------------------------------------------------------------ output
    def snapshot(self, include_history: bool = True, include_hidden: bool = False) -> dict:
        now = self.clock()
        rs = self.m.round_seconds
        next_round = None
        if self.running and rs > 0 and not self.in_crash and self.round_started:
            next_round = max(0.0, self.round_started + rs - now)
        drinks = []
        for did, s in self.drinks.items():
            if did in self.hidden and not include_hidden:
                continue
            d = s.cfg
            item = {
                "id": did,
                "symbol": s.symbol,
                "name": d.name,
                "original": d.zettle_name or d.name,
                "price": s.shown,
                "indicative": round(s.shown if self.in_crash else self.indicative(s), 2),
                "image": f"/img/{did}" if d.image else None,
                "hidden": did in self.hidden,
                "fixed": s.fixed,
                "category": d.category or "Other",
                "folder": d.category,          # till folder; empty = loose tile on the home screen
                "high": s.high,
                "low": s.low,
                "previous": s.previous,
                "base": d.base,
                "floor": d.floor,
                "ceiling": d.ceiling,
                "change_pct": round((s.shown - d.base) / d.base * 100, 1),
                "trend": "up" if s.shown > s.previous + 1e-9 else "down" if s.shown < s.previous - 1e-9 else "flat",
                "sold": s.sold,
                "revenue": round(s.revenue, 2),
                "cost": d.cost,
                "margin": round(s.revenue - s.cost_total, 2),
                "normal_revenue": round(s.normal_revenue, 2),
                "effect": round(s.revenue - s.normal_revenue, 2),
            }
            if include_history:
                item["history"] = self._chart(s.ticks, now)
            drinks.append(item)
        index = {
            "value": round(self._index("shown"), 1),
            "indicative": round(self._index("shown") if self.in_crash else self._index_indicative(), 1),
            "change_pct": round(self._index("shown") / 10 - 100, 2),
        }
        if include_history:
            index["history"] = self._chart(self.index_ticks, now, digits=1)
        return {
            "now": now,
            "index": index,
            "running": self.running,
            "version": self.version,
            "crash": self.in_crash,
            "crash_left": max(0.0, self.crash_until - now) if self.in_crash else None,
            "crash_depth": self.crash_depth if self.in_crash else None,
            "next_round_in": next_round,
            "round_seconds": rs,
            "auto_crash": self.auto_crash,
            "noise_level": self.m.noise_level,
            "next_auto_crash_in": (self.next_auto_crash - now) if self.next_auto_crash else None,
            "drinks": drinks,
            "events": list(self.events)[:20],
            "pnl": {**self.pnl(), **({"history": [[round(t), v] for t, v in self.pnl_ticks]} if include_history else {})},
            "totals": {
                "sold": sum(s.sold for s in self.drinks.values()),
                "revenue": round(sum(s.revenue for s in self.drinks.values()), 2),
                "margin": round(sum(s.revenue - s.sold * s.cfg.cost for s in self.drinks.values()), 2),
            },
        }

    @staticmethod
    def _chart(ticks, now: float, digits: int = 2) -> list:
        pts = [(t, p) for t, p in ticks if t >= now - CHART_SECONDS]
        if len(pts) > CHART_POINTS:
            step = len(pts) / CHART_POINTS
            pts = [pts[int(i * step)] for i in range(CHART_POINTS)] + [pts[-1]]
        return [[round(t), round(p, digits)] for t, p in pts]
