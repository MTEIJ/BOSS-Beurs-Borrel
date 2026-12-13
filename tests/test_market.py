import random
from pathlib import Path

import pytest

from beurs.config import ConfigError, config_from_dict, default_config
from beurs.market import Market

ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def cfg(tmp_path):
    return default_config(tmp_path)


def make(cfg, **market):
    market.setdefault("jitter", 0)
    for k, v in market.items():
        setattr(cfg.market, k, v)
    clock = Clock()
    m = Market(cfg, clock=clock, rng=random.Random(1))
    return m, clock


def test_default_config_is_valid(cfg):
    assert cfg.mode == "demo" and len(cfg.drinks) == 12
    # only the reminders to set proper PINs (the default is 1234)
    assert all("PIN" in w for w in cfg.warnings)


def test_bad_config(tmp_path):
    with pytest.raises(ConfigError):
        config_from_dict({"drinks": [dict(id="a", name="A", base=1, floor=2, ceiling=3, step=.1)]}, tmp_path)


def test_demand_raises_price_within_limits(cfg):
    m, clock = make(cfg, round_seconds=0, noise=0)
    m.start()
    for _ in range(100):
        m.record_sale("bier")
    bier = m.drinks["bier"]
    assert bier.shown == bier.cfg.ceiling
    # other drinks went down, but never below their floor
    for s in m.drinks.values():
        assert s.cfg.floor <= s.shown <= s.cfg.ceiling
    assert m.drinks["rood"].shown < m.drinks["rood"].cfg.base


def test_decay_back_to_base(cfg):
    m, clock = make(cfg, round_seconds=0, noise=0)
    m.start()
    for _ in range(6):
        m.record_sale("bier")
    assert m.drinks["bier"].shown > 1.5
    for _ in range(60):
        clock.t += 60
        m.tick()
    assert m.drinks["bier"].shown == pytest.approx(1.5)


def test_prices_fixed_during_round(cfg):
    m, clock = make(cfg, round_seconds=120, noise=0)
    m.start()
    for _ in range(5):
        m.record_sale("bier")
    assert m.drinks["bier"].shown == 1.5          # same round: unchanged
    clock.t += 60
    assert m.tick() is False
    clock.t += 61
    assert m.tick() is True                       # new round
    assert m.drinks["bier"].shown > 1.5
    assert m.drinks["bier"].shown % 0.05 == pytest.approx(0, abs=1e-6) or \
        round(m.drinks["bier"].shown / 0.05) * 0.05 == pytest.approx(m.drinks["bier"].shown)


def test_crash_depth_and_restore(cfg):
    m, clock = make(cfg, round_seconds=120, noise=0)
    m.start()
    for _ in range(4):
        m.record_sale("bier")                   # bier up before the crash
    clock.t += 121; m.tick()
    before = {k: s.shown for k, s in m.drinks.items()}
    v = m.version
    m.crash(60)                                 # default: -15% of the original price
    assert m.in_crash and m.version > v
    assert m.drinks["bier"].shown == 1.30      # 1.50 - 15% = 1.275 -> 1.30 (above floor 1.15)
    assert all(s.shown == max(s.cfg.floor, m._round(s.cfg, s.cfg.base * .85)) for s in m.drinks.values())
    clock.t += 61
    assert m.tick() is True and not m.in_crash
    assert {k: s.shown for k, s in m.drinks.items()} == before   # back to the pre-crash prices


def test_crash_to_floor_and_old_recovery(cfg):
    m, clock = make(cfg, round_seconds=120, noise=0)
    cfg.market.crash.restore_previous = False
    m.start()
    m.crash(60, depth=None)
    assert all(s.shown == s.cfg.floor for s in m.drinks.values())
    clock.t += 61
    m.tick()
    for s in m.drinks.values():
        assert s.cfg.floor <= s.shown < s.cfg.base


def test_auto_crash_happens(cfg):
    m, clock = make(cfg, round_seconds=120, noise=0)
    cfg.market.crash.auto = True
    m.auto_crash = True
    m.start()
    clock.t += cfg.market.crash.max_minutes_between * 60 + 1
    m.tick()
    assert m.in_crash


def test_stop_resets(cfg):
    m, clock = make(cfg, round_seconds=0, noise=0)
    m.start()
    m.record_sale("bier", 10)
    m.stop()
    assert all(s.shown == s.cfg.base for s in m.drinks.values())
    snap = m.snapshot()
    assert snap["totals"]["sold"] == 10


def test_pnl_vs_original_prices(cfg):
    m, clock = make(cfg, round_seconds=120, noise=0)
    m.start()
    m.record_sale("bier", 2, unit_price=1.80)   # 2 x 1.80 vs normal 1.50
    m.crash(60, depth=None)
    m.record_sale("fris", 4)                    # crash to floor: 4 x 0.75 vs normal 1.00
    p = m.pnl()
    assert p["revenue"] == pytest.approx(3.60 + 3.00)
    assert p["normal_revenue"] == pytest.approx(3.00 + 4.00)
    assert p["effect"] == pytest.approx(-0.40)
    assert p["crash_discount"] == pytest.approx(1.00)
    assert p["cost"] == pytest.approx(2 * 0.55 + 4 * 0.35)
    assert m.snapshot()["pnl"]["effect_pct"] == pytest.approx(-0.40 / 7 * 100, abs=0.01)


def test_guard_switches_off_random_crashes(cfg):
    m, clock = make(cfg, round_seconds=120, noise=0)
    cfg.market.guard.stop_crashes_below_pct = -5
    m.auto_crash = True
    m.start()
    m.crash(300, depth=None)
    for _ in range(80):
        m.record_sale("bier")                   # 80 x 1.15 vs 1.50 = -23%
    assert m.guard_tripped and not m.auto_crash
    m.set_auto_crash(True, manual=True)         # admin overrides
    m.record_sale("bier")
    assert m.auto_crash and not m.guard_tripped


def test_no_sales_no_price_changes(cfg):
    """The chart may wiggle, but the price you pay only moves because of sales."""
    m, clock = make(cfg, round_seconds=60, jitter=0.05)
    m.start()
    start = {k: s.shown for k, s in m.drinks.items()}
    wiggled = False
    for _ in range(30 * 60):
        clock.t += 1
        m.tick()
        wiggled |= any(abs(m.indicative(s) - s.shown) > 0.01 for s in m.drinks.values())
    assert {k: s.shown for k, s in m.drinks.items()} == start
    assert wiggled


def test_csv_exports(cfg, tmp_path):
    from beurs.export import sales_csv, save_exports, summary_csv
    m, clock = make(cfg, round_seconds=120)
    m.start()
    m.record_sale("bier", 2, unit_price=1.80)
    m.crash(60)
    m.record_sale("fris", 1)
    sales = sales_csv(m)
    assert sales.startswith("﻿Time;Symbol;Item;Qty;Price paid") and "Bier;2;1,80;1,50;0,60" in sales
    assert ";yes;manual" in sales
    summary = summary_csv(m)
    assert "TOTAL" in summary and "Fris" in summary
    files = save_exports(m, tmp_path)
    assert len(files) == 2 and all(f.exists() for f in files)


def test_target_steers_prices_and_crashes(cfg):
    """A loss budget pulls prices below normal while there is budget left; once spent, no more random crashes."""
    m, clock = make(cfg, round_seconds=120, noise=0, decay_minutes=1)
    cfg.market.guard.target = -50
    m.start()
    assert m.target_room() == pytest.approx(50)
    for _ in range(40):
        clock.t += 15
        m.tick()
    bier = m.drinks["bier"]
    assert bier.live < bier.cfg.base                      # budget left: drifts below the normal price
    # spend the budget: sell during a deep crash
    m.crash(600, depth=None)
    while m.target_room() > 0:
        m.record_sale("bier")
    clock.t += 601
    m.tick()                                              # crash over
    m.auto_crash = True
    m.next_auto_crash = clock.t + 1
    for _ in range(40):
        clock.t += 15
        m.tick()
    assert not m.in_crash                                 # target reached: random crash skipped
    assert bier.live > bier.cfg.base                      # and prices lean up to win some back
    assert m.pnl()["target"] == -50 and m.pnl()["target_room"] <= 0


def test_noise_levels(cfg):
    m, clock = make(cfg, round_seconds=60, noise=0)
    m.start()
    m.set_noise("high")
    assert m.noise_amounts() == (0.06, 0.02) and m.snapshot()["noise_level"] == "high"
    before = {k: s.live for k, s in m.drinks.items()}
    clock.t += 61
    m.tick()
    assert any(abs(s.live - before[k]) > 1e-9 for k, s in m.drinks.items())
    m.set_noise("off")
    assert m.noise_amounts() == (0, 0)
    with pytest.raises(ValueError):
        m.set_noise("loud")


def test_plan_spreads_target_over_the_evening(cfg):
    from datetime import datetime
    m, clock = make(cfg)
    g = cfg.market.guard
    g.target, g.start_time, g.end_time = -40, "19:30", "23:30"
    at = lambda h, mi: datetime(2026, 3, 6, h, mi).timestamp()
    assert m.plan_share(at(18, 0)) == 0
    assert m.plan_share(at(21, 30)) == pytest.approx(0.5)
    assert m.plan_share(at(23, 45)) == 1
    g.start_time, g.end_time = "22:00", "02:00"           # past midnight
    assert m.plan_share(at(0, 0)) == pytest.approx(0.5)


def test_hard_limit_pushes_back_and_blocks_crashes(cfg):
    m, clock = make(cfg)
    g = cfg.market.guard
    g.target, g.hard_limit, g.max_lean = -50, -75, 0.08
    m.start()
    assert m.bias() < 0 and not m.near_limit()
    m.record_sale("bier", qty=100, unit_price=m.drinks["bier"].cfg.base - 0.7)   # 70 given away
    assert m.near_limit()
    assert m.bias() == pytest.approx(0.08)                  # leans back up
    ok, why = m.random_crash_allowed()
    assert not ok and why == "Hard limit near"
