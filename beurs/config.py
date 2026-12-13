"""Settings of the beurs: what they are, their defaults, and checks.

Where they are stored (the .env file and the data folder) is handled in store.py.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

MODES = ("demo", "zettle-read", "zettle-write")   # old setups only (BEURS_MODE in .env); now SalesConfig


class ConfigError(ValueError):
    pass


@dataclass
class DrinkConfig:
    id: str
    name: str
    base: float
    floor: float
    ceiling: float
    step: float
    zettle_name: str = ""
    cost: float = 0.0
    symbol: str = ""
    image: str = ""                # product photo URL (from Zettle)
    category: str = ""             # Zettle category, or your own group (admin / item_settings.txt)


@dataclass
class CrashConfig:
    duration_seconds: int = 90
    depth: float | None = 0.15     # crash price = original price - 15% (never below the floor); None = floor
    auto: bool = True
    min_minutes_between: float = 25
    max_minutes_between: float = 50
    restore_previous: bool = True  # after the crash, go back to the prices from before the crash
    after_crash: float = 0.5       # only if restore_previous is false: restart between floor (0) and base (1)


@dataclass
class GuardConfig:
    """Profit/loss guard: compares takings with the same drinks at the original prices."""
    stop_crashes_below_pct: float | None = -5.0   # switch random crashes off below this (None = never)
    # Target result in euros vs the original prices: -50 = the beurs may give away 50 euros tonight,
    # 20 = aim to earn 20 extra. None = off. When set, it replaces the % guard above.
    target: float | None = None
    start_time: str = "19:30"         # the evening the target is spread over (a typical Astatine borrel)
    end_time: str = "23:30"
    expected_turnover: float = 200.0  # euros at normal prices over that evening; sets how hard to steer
    max_lean: float = 0.08            # prices sit at most 8% from normal while steering
    hard_limit: float | None = None   # euros, e.g. -75: never past this (no crashes, prices lean up)


@dataclass
class LimitDefaults:
    """Used for items loaded from Zettle (no per-item settings needed)."""
    max_down: float = 0.25   # floor   = price * (1 - max_down)
    max_up: float = 0.35     # ceiling = price * (1 + max_up)
    step_pct: float = 0.03   # rise per unit sold, as share of price
    floor_at_cost: bool = True   # never go below the purchase price (Zettle cost price), not even in a crash


@dataclass
class Override:
    """Per-item tweaks for Zettle items, matched on the Zettle name."""
    zettle_name: str
    symbol: str = ""
    name: str = ""
    floor: float | None = None
    ceiling: float | None = None
    step: float | None = None
    cost: float | None = None
    hide: bool = False


@dataclass
class MarketConfig:
    round_seconds: int = 120
    price_step: float = 0.05
    decay_minutes: float = 8
    noise: float = 0.0        # random change of the pay price per round (0 = only demand moves prices)
    jitter: float = 0.0       # optional visual wiggle of the chart line (0 = lines only move after real sales)
    noise_level: str = "off"  # "Price noise" in admin: off / low / medium / high random moves every round
    cross_effect: float = 1.0
    crash: CrashConfig = field(default_factory=CrashConfig)
    defaults: LimitDefaults = field(default_factory=LimitDefaults)
    guard: GuardConfig = field(default_factory=GuardConfig)


@dataclass
class SalesConfig:
    """How the bar sells: switched on the admin page (Settings), saved in data/settings.json.

    till and zettle_prices can be on together: bartenders can use the Kassa app and the normal Zettle app.
    """
    demo: bool = False            # made-up drinks and simulated sales, no Zettle at all
    till: bool = True             # the BOSS Beurs Kassa tablet app may sell
    zettle_prices: bool = False   # push the beurs prices into Zettle, for the normal Zettle app

    @classmethod
    def from_mode(cls, mode: str) -> "SalesConfig":
        """The old three modes (demo / zettle-read / zettle-write) as options."""
        if mode not in MODES:
            raise ConfigError(f"mode must be one of {MODES}, not {mode!r}")
        return cls(demo=mode == "demo", till=True, zettle_prices=mode == "zettle-write")


@dataclass
class ZettleConfig:
    api_key: str = ""             # from .env (ZETTLE_API_KEY)
    api_key_file: str = ""        # old setups only (zettle_api_key.txt)
    client_id: str = ""
    poll_seconds: float = 5
    currency: str = "EUR"
    category: str = ""            # only products in this Zettle category; "" = whole library
    exclude: list = field(default_factory=list)   # product names to leave out


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8000
    public_port: int = 8001
    admin_pin: str = "1234"
    till_pin: str = ""        # PIN for the Kassa app only (no admin rights); empty = admin PIN
    till_cash: bool = False   # show a Cash button on the Kassa (off: card only)
    # Private link for admin + Kassa through the Cloudflare tunnel (e.g. kassa.example.nl), for
    # networks like eduroam. Must be protected with Cloudflare Access (access_team + access_aud).
    private_hostname: str = ""
    access_team: str = ""     # <team>.cloudflareaccess.com
    access_aud: str = ""      # "Application Audience (AUD) Tag" of the Access application


TUNNEL_PROVIDERS = ("none", "cloudflare")


@dataclass
class TunnelConfig:
    provider: str = "none"
    cloudflare_token: str = ""
    cloudflare_hostname: str = ""


@dataclass
class Config:
    server: ServerConfig
    zettle: ZettleConfig
    market: MarketConfig
    drinks: list[DrinkConfig]
    overrides: list[Override] = field(default_factory=list)
    tunnel: TunnelConfig = field(default_factory=TunnelConfig)
    base_dir: Path = Path(".")
    warnings: list[str] = field(default_factory=list)
    sales: SalesConfig = field(default_factory=SalesConfig)

    @property
    def mode(self) -> str:
        """Short description for logs and old code: demo, zettle-read or zettle-write."""
        if self.sales.demo:
            return "demo"
        return "zettle-write" if self.sales.zettle_prices else "zettle-read"

    @mode.setter
    def mode(self, value: str) -> None:
        self.sales = SalesConfig.from_mode(value)

    @property
    def data_dir(self) -> Path:
        """Item layout, settings, backups, exports and caches."""
        return self.base_dir / "data"

    def api_key(self) -> str:
        key = (os.environ.get("ZETTLE_API_KEY", "") or self.zettle.api_key).strip()
        if not key and self.zettle.api_key_file:
            path = Path(self.zettle.api_key_file)
            path = path if path.is_absolute() else self.base_dir / path
            key = path.read_text().strip() if path.exists() else ""
        if not key:
            raise ConfigError("No Zettle API key yet: fill it in on the setup page (or ZETTLE_API_KEY in .env).")
        return key


def _build(cls, data: dict | None):
    data = dict(data or {})
    known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
    unknown = set(data) - set(known)
    if unknown:
        raise ConfigError(f"Unknown setting(s) for {cls.__name__}: {', '.join(sorted(unknown))}")
    return cls(**known)


# Example drinks for demo mode (no Zettle needed)
DEMO_DRINKS = [
    dict(id="bier", name="Bier", base=1.50, floor=1.15, ceiling=2.00, step=0.05, cost=0.55, category="Bier"),
    dict(id="speciaal", name="Speciaalbier", base=2.50, floor=1.90, ceiling=3.35, step=0.05, cost=1.20, category="Bier"),
    dict(id="ipa", name="IPA", base=2.80, floor=2.10, ceiling=3.75, step=0.10, cost=1.35, category="Bier"),
    dict(id="radler", name="Radler 0.0", base=1.50, floor=1.15, ceiling=2.00, step=0.05, cost=0.60, category="Alcoholvrij"),
    dict(id="rood", name="Wijn Rood", base=2.20, floor=1.65, ceiling=2.95, step=0.05, cost=0.80, category="Wijn"),
    dict(id="wit", name="Wijn Wit", base=2.20, floor=1.65, ceiling=2.95, step=0.05, cost=0.80, category="Wijn"),
    dict(id="rose", name="Rosé", base=2.20, floor=1.65, ceiling=2.95, step=0.05, cost=0.80, category="Wijn"),
    dict(id="fris", name="Fris", base=1.00, floor=0.75, ceiling=1.35, step=0.05, cost=0.35, category="Alcoholvrij"),
    dict(id="ijsthee", name="Ice Tea", base=1.20, floor=0.90, ceiling=1.60, step=0.05, cost=0.40, category="Alcoholvrij"),
    dict(id="shot", name="Shotje", base=1.80, floor=1.35, ceiling=2.40, step=0.05, cost=0.60, category="Sterk"),
    dict(id="mix", name="Mixdrankje", base=3.50, floor=2.65, ceiling=4.70, step=0.10, cost=1.30, category="Sterk"),
    dict(id="bitter", name="Bitterballen", base=3.00, floor=2.25, ceiling=4.05, step=0.10, cost=1.40, category="Snacks"),
]


def config_from_dict(raw: dict, base_dir: Path) -> Config:
    """Build and check a Config from plain data (sections like the old config.yaml)."""
    raw = dict(raw or {})
    market_raw = dict(raw.get("market") or {})
    crash = _build(CrashConfig, market_raw.pop("crash", None))
    defaults = _build(LimitDefaults, market_raw.pop("defaults", None))
    guard = _build(GuardConfig, market_raw.pop("guard", None))
    market = _build(MarketConfig, market_raw)
    market.crash = crash
    market.defaults = defaults
    market.guard = guard

    if raw.get("sales") is not None:
        sales = _build(SalesConfig, raw["sales"])
    else:
        sales = SalesConfig.from_mode(raw.get("mode") or "demo")
    drinks = raw.get("drinks")
    if drinks is None and sales.demo:
        drinks = DEMO_DRINKS
    cfg = Config(
        sales=sales,
        server=_build(ServerConfig, raw.get("server")),
        zettle=_build(ZettleConfig, raw.get("zettle")),
        market=market,
        drinks=[_build(DrinkConfig, d) for d in drinks or []],
        overrides=[_build(Override, o) for o in raw.get("overrides") or []],
        tunnel=_build(TunnelConfig, raw.get("tunnel")),
        base_dir=Path(base_dir).resolve(),
    )
    validate(cfg)
    return cfg


def default_config(base_dir: Path | str = ".", **raw) -> Config:
    """All defaults (demo mode, admin PIN 1234) - for tests and as a starting point."""
    return config_from_dict(raw, Path(base_dir))


def load_config(path: str | Path) -> Config:
    """Old-style config.yaml (only used to move old setups over to .env + data/)."""
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"{path} not found.")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    tunnel = dict(raw.get("tunnel") or {})
    if tunnel.get("provider") not in (None, *TUNNEL_PROVIDERS):
        tunnel["provider"] = "none"
    raw["tunnel"] = {k: v for k, v in tunnel.items() if k in TunnelConfig.__dataclass_fields__}
    return config_from_dict(raw, path.parent)


def validate(cfg: Config) -> None:
    if cfg.tunnel.provider not in TUNNEL_PROVIDERS:
        raise ConfigError(f"tunnel.provider must be one of {TUNNEL_PROVIDERS}")
    has_cf_token = bool(cfg.tunnel.cloudflare_token or os.environ.get("CLOUDFLARE_TUNNEL_TOKEN"))
    if cfg.tunnel.provider == "cloudflare" and has_cf_token and not cfg.tunnel.cloudflare_hostname:
        cfg.warnings.append("Cloudflare token found but no public link (PUBLIC_HOSTNAME) - fill it in on the setup page so the link and QR code can be shown.")
    if not cfg.server.till_pin:
        cfg.warnings.append("No separate Kassa PIN: bartenders use the admin PIN. Set a Kassa PIN on the setup page so the tablet can't change prices.")
    if cfg.server.private_hostname and not (cfg.server.access_team and cfg.server.access_aud):
        cfg.warnings.append("A private link is set but Cloudflare Access is not (ACCESS_TEAM / ACCESS_AUD): "
                            "the private link will refuse everything until it is protected.")
    if cfg.server.port == cfg.server.public_port:
        raise ConfigError("server.port and server.public_port must differ")
    if cfg.market.price_step <= 0:
        raise ConfigError("market.price_step must be > 0")
    c = cfg.market.crash
    if c.depth is not None and not (0 < c.depth < 1):
        raise ConfigError("crash.depth must be between 0 and 1 (e.g. 0.15), or null for the floor")
    if c.min_minutes_between > c.max_minutes_between:
        raise ConfigError("crash.min_minutes_between must be <= max_minutes_between")
    if not (cfg.sales.till or cfg.sales.zettle_prices):
        cfg.warnings.append("The Kassa app is off and prices are not sent to Zettle: the Zettle app sells at its "
                            "normal prices. Switch one on under Admin > Settings > How the bar sells.")
    if cfg.sales.demo and not cfg.drinks:
        raise ConfigError("Demo mode needs a list of drinks.")
    d = cfg.market.defaults
    if not (0 <= d.max_down < 1 and d.max_up >= 0 and d.step_pct > 0):
        raise ConfigError("market.defaults: need 0 <= max_down < 1, max_up >= 0, step_pct > 0")
    if d.max_down > 0.25 + 1e-9:
        cfg.warnings.append("market.defaults.max_down is more than 25%. Check your gemeente's rules on alcohol price promotions.")
    validate_drinks(cfg, cfg.drinks)


def validate_drinks(cfg: Config, drinks: list[DrinkConfig]) -> None:
    ids = [d.id for d in drinks]
    if len(set(ids)) != len(ids):
        raise ConfigError("Drink ids must be unique.")
    for d in drinks:
        if not (0 < d.floor <= d.base <= d.ceiling):
            raise ConfigError(f"{d.name}: need 0 < floor <= base <= ceiling")
        if d.step <= 0:
            raise ConfigError(f"{d.name}: step must be > 0")
        if d.floor < 0.75 * d.base - 1e-9:
            cfg.warnings.append(
                f"{d.name}: floor is more than 25% below base. Check your gemeente's rules on alcohol price promotions."
            )
        if d.cost and d.floor < d.cost:
            cfg.warnings.append(f"{d.name}: floor (€{d.floor:.2f}) is below cost (€{d.cost:.2f}).")
