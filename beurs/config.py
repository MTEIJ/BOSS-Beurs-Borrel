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


@dataclass
class CrashConfig:
    duration_seconds: int = 150
    auto: bool = True
    min_minutes_between: float = 25
    max_minutes_between: float = 50
    after_crash: float = 0.5


@dataclass
class MarketConfig:
    round_seconds: int = 120
    price_step: float = 0.05
    decay_minutes: float = 8
    noise: float = 0.01
    cross_effect: float = 0.35
    crash: CrashConfig = field(default_factory=CrashConfig)


@dataclass
class ZettleConfig:
    api_key_file: str = "zettle_api_key.txt"
    client_id: str = ""
    poll_seconds: float = 5
    currency: str = "EUR"


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8000
    public_port: int = 8001
    admin_pin: str = "1234"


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
    market = _build(MarketConfig, market_raw)
    market.crash = crash

    cfg = Config(
        mode=raw.get("mode", "demo"),
        server=_build(ServerConfig, raw.get("server")),
        zettle=_build(ZettleConfig, raw.get("zettle")),
        market=market,
        drinks=[_build(DrinkConfig, d) for d in raw.get("drinks") or []],
        tunnel=_build(TunnelConfig, raw.get("tunnel")),
        base_dir=path.parent.resolve(),
    )
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    if cfg.mode not in MODES:
        raise ConfigError(f"mode must be one of {MODES}, not {cfg.mode!r}")
    if not cfg.drinks:
        raise ConfigError("Add at least one drink.")
    ids = [d.id for d in cfg.drinks]
    if len(set(ids)) != len(ids):
        raise ConfigError("Drink ids must be unique.")
    if cfg.mode != "demo":
        names = [d.zettle_name for d in cfg.drinks]
        if any(not n for n in names):
            raise ConfigError("Every drink needs a zettle_name in Zettle modes.")
        if len(set(names)) != len(names):
            raise ConfigError("zettle_name must be unique per drink.")
    if cfg.tunnel.provider not in TUNNEL_PROVIDERS:
        raise ConfigError(f"tunnel.provider must be one of {TUNNEL_PROVIDERS}")
    if cfg.tunnel.provider == "cloudflare" and bool(cfg.tunnel.cloudflare_token or os.environ.get("CLOUDFLARE_TUNNEL_TOKEN")) \
            and not cfg.tunnel.cloudflare_hostname:
        raise ConfigError("tunnel.cloudflare_hostname is needed with a Cloudflare tunnel token (e.g. beurs.yourdomain.nl)")
    if cfg.server.port == cfg.server.public_port:
        raise ConfigError("server.port and server.public_port must differ")
    if cfg.market.price_step <= 0:
        raise ConfigError("market.price_step must be > 0")
    c = cfg.market.crash
    if c.min_minutes_between > c.max_minutes_between:
        raise ConfigError("crash.min_minutes_between must be <= max_minutes_between")

    for d in cfg.drinks:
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
