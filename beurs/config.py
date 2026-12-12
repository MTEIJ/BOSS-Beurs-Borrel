"""Load and validate config.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

MODES = ("demo", "zettle-read", "zettle-write")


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
    cross_effect: float = 1.0
    crash: CrashConfig = field(default_factory=CrashConfig)
    defaults: LimitDefaults = field(default_factory=LimitDefaults)
    guard: GuardConfig = field(default_factory=GuardConfig)


@dataclass
class ZettleConfig:
    api_key_file: str = "zettle_api_key.txt"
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
    till_pin: str = ""        # PIN for the tablet till only (no admin rights); empty = admin PIN
    till_cash: bool = False   # show a Cash button on the till (off: card only)
    # Private link for admin + till through the Cloudflare tunnel (e.g. boss-kassa.mteij.nl), for
    # networks like eduroam. Must be protected with Cloudflare Access (access_team + access_aud).
    private_hostname: str = ""
    access_team: str = ""     # <team>.cloudflareaccess.com
    access_aud: str = ""      # "Application Audience (AUD) Tag" of the Access application


TUNNEL_PROVIDERS = ("none", "cloudflare", "wormhole", "pinggy", "tailscale")


@dataclass
class TunnelConfig:
    provider: str = "none"
    cloudflare_token: str = ""
    cloudflare_hostname: str = ""
    wormhole_subdomain: str = "boss-beurs"
    pinggy_token: str = ""
    pinggy_host: str = "a.pinggy.io"


@dataclass
class Config:
    mode: str
    server: ServerConfig
    zettle: ZettleConfig
    market: MarketConfig
    drinks: list[DrinkConfig]
    overrides: list[Override] = field(default_factory=list)
    tunnel: TunnelConfig = field(default_factory=TunnelConfig)
    base_dir: Path = Path(".")
    warnings: list[str] = field(default_factory=list)

    def api_key(self) -> str:
        key = os.environ.get("ZETTLE_API_KEY", "").strip()
        if key:
            return key
        path = Path(self.zettle.api_key_file)
        if not path.is_absolute():
            path = self.base_dir / path
        if not path.exists():
            raise ConfigError(
                f"No Zettle API key: put it in {path} or set ZETTLE_API_KEY."
            )
        return path.read_text().strip()


def _build(cls, data: dict | None):
    data = dict(data or {})
    known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
    unknown = set(data) - set(known)
    if unknown:
        raise ConfigError(f"Unknown setting(s) for {cls.__name__}: {', '.join(sorted(unknown))}")
    return cls(**known)


def load_config(path: str | Path) -> Config:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"{path} not found. Copy config.example.yaml to config.yaml first.")
    raw = yaml.safe_load(path.read_text()) or {}

    market_raw = dict(raw.get("market") or {})
    crash = _build(CrashConfig, market_raw.pop("crash", None))
    defaults = _build(LimitDefaults, market_raw.pop("defaults", None))
    guard = _build(GuardConfig, market_raw.pop("guard", None))
    market = _build(MarketConfig, market_raw)
    market.crash = crash
    market.defaults = defaults
    market.guard = guard

    cfg = Config(
        mode=raw.get("mode", "demo"),
        server=_build(ServerConfig, raw.get("server")),
        zettle=_build(ZettleConfig, raw.get("zettle")),
        market=market,
        drinks=[_build(DrinkConfig, d) for d in raw.get("drinks") or []],
        overrides=[_build(Override, o) for o in raw.get("overrides") or []],
        tunnel=_build(TunnelConfig, raw.get("tunnel")),
        base_dir=path.parent.resolve(),
    )
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    if cfg.mode not in MODES:
        raise ConfigError(f"mode must be one of {MODES}, not {cfg.mode!r}")
    if cfg.tunnel.provider not in TUNNEL_PROVIDERS:
        raise ConfigError(f"tunnel.provider must be one of {TUNNEL_PROVIDERS}")
    has_cf_token = bool(cfg.tunnel.cloudflare_token or os.environ.get("CLOUDFLARE_TUNNEL_TOKEN")
                        or (cfg.base_dir / "cloudflare_token.txt").exists())
    if cfg.tunnel.provider == "cloudflare" and has_cf_token \
            and not cfg.tunnel.cloudflare_hostname:
        cfg.warnings.append("Cloudflare token found but tunnel.cloudflare_hostname is empty - set it (e.g. beurs.yourdomain.nl) so the link and QR code can be shown.")
    weak = {"", "0000", "1111", "1234", "4321", "0123", "123456", "000000"}
    if str(cfg.server.admin_pin) in weak or len(str(cfg.server.admin_pin)) < 6:
        cfg.warnings.append("Admin PIN is short or easy to guess - use at least 6 digits (server.admin_pin in config.yaml).")
    if not cfg.server.till_pin:
        cfg.warnings.append("No separate till PIN: bartenders use the admin PIN. Set server.till_pin so the tablet can't change prices.")
    elif str(cfg.server.till_pin) == str(cfg.server.admin_pin):
        cfg.warnings.append("server.till_pin is the same as the admin PIN - make them different.")
    if cfg.server.private_hostname and not (cfg.server.access_team and cfg.server.access_aud):
        cfg.warnings.append("server.private_hostname is set but Cloudflare Access is not (access_team / access_aud): "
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
    if cfg.mode == "demo" and not cfg.drinks:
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
