"""Where the beurs keeps its things.

    .env                  keys, PINs and links              (setup page)
    data/settings.json    how the bar sells + how the market behaves   (admin page > Settings)
    data/items.json       your items: order, on/off, folder, min/max/cost   (admin page)
    data/backups/         Zettle product backups (when prices are sent to Zettle)
    data/exports/         CSV exports of each evening
    data/cache/           product photos

Older setups (config.yaml + loose .txt files) are moved over automatically.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import shutil
from pathlib import Path

from .config import (MODES, Config, ConfigError, CrashConfig, GuardConfig, LimitDefaults, MarketConfig, SalesConfig,
                     config_from_dict, load_config)

log = logging.getLogger("beurs")

# ---------------------------------------------------------------- .env

ENV_KEYS = {   # key -> explanation written above it in .env
    "ZETTLE_API_KEY": "Zettle API key (my.zettle.com > Integrations > API keys)",
    "ADMIN_PIN": "Full control (admin page).",
    "TILL_PIN": "Bar tablet: can only sell.",
    "PUBLIC_HOSTNAME": "Public screen link, e.g. beurs.example.nl (Cloudflare route -> http://127.0.0.1:8001)",
    "CLOUDFLARE_TUNNEL_TOKEN": "Cloudflare tunnel token (Zero Trust > Networks > Tunnels)",
    "PRIVATE_HOSTNAME": "Admin + Kassa link, e.g. kassa.example.nl (route -> http://127.0.0.1:8000, behind Cloudflare Access)",
    "ACCESS_TEAM": "Cloudflare Zero Trust team name",
    "ACCESS_AUD": "Cloudflare Access application AUD tag",
    "ZETTLE_CLIENT_ID": "Only if Zettle asks for it (normally read from the API key)",
}
ENV_HEADER = ("# BOSS Beurs Borrel - keys, PINs and links. Filled in by the setup page.\n"
              "# Keep this file private: never share it, never put it on GitHub.\n")


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        values[k.strip()] = v
    return values


def write_env(path: Path, values: dict[str, str]) -> None:
    """Rewrite .env with the known keys (with a short explanation each) plus any extra keys that were there."""
    current = read_env(path)
    current.update({k: str(v) for k, v in values.items() if v is not None})
    out = [ENV_HEADER]
    for k, help_text in ENV_KEYS.items():
        out.append(f"\n# {help_text}\n{k}={_env_value(current.pop(k, ''))}\n")
    for k, v in current.items():
        out.append(f"{k}={_env_value(v)}\n")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(out), encoding="utf-8")
    tmp.replace(path)


def _env_value(v: str) -> str:
    v = str(v).replace("\n", "").replace("\r", "")
    return f'"{v}"' if (" " in v or "#" in v) else v


# ---------------------------------------------------------------- settings.json

def settings_dict(cfg: Config) -> dict:
    return {
        "sales": dataclasses.asdict(cfg.sales),
        "market": dataclasses.asdict(cfg.market),
        "till": {"cash": cfg.server.till_cash},
        "zettle": {"poll_seconds": cfg.zettle.poll_seconds, "currency": cfg.zettle.currency,
                   "category": cfg.zettle.category, "exclude": list(cfg.zettle.exclude)},
    }


def save_settings(cfg: Config) -> None:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    _write_json(cfg.data_dir / "settings.json", settings_dict(cfg))


def _known(cls, d: dict | None) -> dict:
    """Ignore settings this version doesn't know (e.g. from a newer or older version)."""
    return {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}


def _market_raw(d: dict | None) -> dict:
    d = dict(d or {})
    out = _known(MarketConfig, {k: v for k, v in d.items() if k not in ("crash", "defaults", "guard")})
    out["crash"] = _known(CrashConfig, d.get("crash"))
    out["defaults"] = _known(LimitDefaults, d.get("defaults"))
    out["guard"] = _known(GuardConfig, d.get("guard"))
    return out


# ---------------------------------------------------------------- load

def is_configured(root: Path) -> bool:
    env = read_env(Path(root) / ".env")
    return bool(env.get("ADMIN_PIN") or env.get("BEURS_MODE") or os.environ.get("BEURS_MODE"))


def _sales_raw(settings: dict, env: dict) -> dict:
    """How the bar sells: data/settings.json, or (older setups) the BEURS_MODE in .env."""
    if isinstance(settings.get("sales"), dict):
        return _known(SalesConfig, settings["sales"])
    mode = env.get("BEURS_MODE") or os.environ.get("BEURS_MODE") or ""
    if mode in MODES:
        return dataclasses.asdict(SalesConfig.from_mode(mode))
    # no mode at all: demo until there is a Zettle key
    return {"demo": not env.get("ZETTLE_API_KEY")}


def update_sales(root: Path, **changes) -> None:
    """Change how the bar sells in data/settings.json (used by the setup page)."""
    data = Path(root) / "data"
    data.mkdir(parents=True, exist_ok=True)
    settings = _read_json(data / "settings.json") or {}
    settings["sales"] = {**_sales_raw(settings, read_env(Path(root) / ".env")), **changes}
    _write_json(data / "settings.json", settings)


def load(root: Path) -> Config:
    """Config from .env (+ real environment variables, which win) and data/settings.json."""
    root = Path(root)
    migrate(root)
    env = {**read_env(root / ".env"), **{k: v for k, v in os.environ.items() if k in ENV_KEYS and v}}
    settings = _read_json(root / "data" / "settings.json") or {}
    token = env.get("CLOUDFLARE_TUNNEL_TOKEN", "")
    public = env.get("PUBLIC_HOSTNAME", "")
    raw = {
        "sales": _sales_raw(settings, env),
        "server": {
            "admin_pin": env.get("ADMIN_PIN", ""),
            "till_pin": env.get("TILL_PIN", ""),
            "till_cash": bool((settings.get("till") or {}).get("cash", False)),
            "private_hostname": env.get("PRIVATE_HOSTNAME", ""),
            "access_team": env.get("ACCESS_TEAM", ""),
            "access_aud": env.get("ACCESS_AUD", ""),
            **({"port": int(env["PORT"])} if env.get("PORT") else {}),
        },
        "zettle": {**_known_zettle(settings.get("zettle")), "api_key": env.get("ZETTLE_API_KEY", ""),
                   "client_id": env.get("ZETTLE_CLIENT_ID", "")},
        "market": _market_raw(settings.get("market")),
        "tunnel": {"provider": "cloudflare" if (token or public) else "none",
                   "cloudflare_token": token, "cloudflare_hostname": public},
    }
    if not raw["server"]["admin_pin"]:
        raise ConfigError("No admin PIN yet - finish the setup page first.")
    return config_from_dict(raw, root)


def _known_zettle(d: dict | None) -> dict:
    d = dict(d or {})
    return {k: d[k] for k in ("poll_seconds", "currency", "category", "exclude") if k in d}


# ---------------------------------------------------------------- items.json

def _norm(name: str) -> str:
    return " ".join((name or "").split()).casefold()


def item_key(d) -> str:
    return _norm(d.zettle_name or d.name)


def read_items(path: Path) -> list[dict]:
    data = _read_json(path) or {}
    return [i for i in data.get("items", []) if isinstance(i, dict) and i.get("name")]


def apply_items(market, path: Path) -> None:
    """Put the saved layout on the market: order, on/off, folder, min/max/cost."""
    saved = read_items(path)
    if not saved:
        return
    by_key = {item_key(s.cfg): k for k, s in market.drinks.items()}
    order, hidden = [], set()
    for it in saved:
        did = by_key.get(_norm(it["name"]))
        if not did:
            continue          # not in Zettle (any more): kept in the file, ignored here
        order.append(did)
        if it.get("on") is False:
            hidden.add(did)
        try:
            market.set_limits(did, _num(it.get("min")), _num(it.get("max")), _num(it.get("cost")))
        except (ValueError, TypeError) as e:
            log.warning("items.json: %s: %s", it["name"], e)
        if it.get("folder") is not None:
            market.set_category(did, it["folder"])
        if it.get("label"):
            market.set_name(did, it["label"])
    for did in hidden:          # off the beurs: normal price
        if did not in market.hidden:
            market.hidden.add(did)
            st = market.drinks[did]
            st.live = st.shown = st.previous = st.cfg.base
    market.set_order(order)


def save_items(market, path: Path, defaults: dict) -> None:
    """Write the current layout. Values equal to the default are stored as null (= follow Zettle)."""
    def val(v, dv):
        return None if dv is not None and abs(v - dv) < 1e-9 else round(v, 2)
    current = []
    names = set()
    for did, s in market.drinks.items():
        d = defaults.get(did, {})
        name = s.cfg.zettle_name or s.cfg.name
        names.add(_norm(name))
        current.append({
            "name": name,
            "label": None if s.cfg.name == name else s.cfg.name,     # renamed on the beurs
            "on": did not in market.hidden,
            "folder": None if "category" in d and s.cfg.category == d["category"] else s.cfg.category,
            "min": val(s.cfg.floor, d.get("floor")),
            "max": val(s.cfg.ceiling, d.get("ceiling")),
            "cost": val(s.cfg.cost, d.get("cost")),
        })
    # keep items that are not in Zettle right now (e.g. removed for the summer) at the end
    current += [it for it in read_items(path) if _norm(it["name"]) not in names]
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_json(path, {"about": "BOSS Beurs Borrel item layout - edit it on the admin page. "
                                "label/folder/min/max/cost null = as in Zettle.", "items": current})


def _num(x):
    if x is None or x == "":
        return None
    return float(str(x).replace(",", "."))


# ---------------------------------------------------------------- moving old setups over

OLD_FILES = ["config.yaml", "zettle_api_key.txt", "cloudflare_token.txt", "hidden_items.txt",
             "item_settings.txt", "item_order.txt"]


def migrate(root: Path) -> bool:
    """config.yaml + loose .txt files -> .env + data/. Old files go to data/old-setup/. Runs once."""
    root = Path(root)
    if (root / ".env").exists() or not (root / "config.yaml").exists():
        _move_dirs(root)
        return False
    old = load_config(root / "config.yaml")
    key_file = root / (old.zettle.api_key_file or "zettle_api_key.txt")
    token_file = root / "cloudflare_token.txt"
    write_env(root / ".env", {
        "ZETTLE_API_KEY": key_file.read_text(encoding="utf-8").strip() if key_file.exists() else "",
        "ADMIN_PIN": old.server.admin_pin,
        "TILL_PIN": old.server.till_pin,
        "PUBLIC_HOSTNAME": old.tunnel.cloudflare_hostname,
        "CLOUDFLARE_TUNNEL_TOKEN": (old.tunnel.cloudflare_token
                                    or (token_file.read_text(encoding="utf-8").strip() if token_file.exists() else "")),
        "PRIVATE_HOSTNAME": old.server.private_hostname,
        "ACCESS_TEAM": old.server.access_team,
        "ACCESS_AUD": old.server.access_aud,
        "ZETTLE_CLIENT_ID": old.zettle.client_id,
    })
    _move_dirs(root)
    data = root / "data"
    save_settings(old)

    # item layout: order first, then everything else that had a setting
    items: dict[str, dict] = {}
    def entry(name):
        return items.setdefault(_norm(name), {"name": name.strip(), "on": True, "folder": None,
                                              "min": None, "max": None, "cost": None})
    for line in _lines(root / "item_order.txt"):
        entry(line)
    for line in _lines(root / "hidden_items.txt"):
        entry(line)["on"] = False
    for line in _lines(root / "item_settings.txt"):
        parts = [p.strip() for p in line.split(";")] + ["", "", "", ""]
        e = entry(parts[0])
        e["min"], e["max"], e["cost"] = (_num(parts[1]), _num(parts[2]), _num(parts[3]))
        e["folder"] = parts[4] or None          # empty = as in Zettle
    _write_json(data / "items.json", {"about": "BOSS Beurs Borrel item layout - edit it on the admin page. "
                                               "folder/min/max/cost null = as in Zettle.",
                                      "items": list(items.values())})
    keep = data / "old-setup"
    keep.mkdir(parents=True, exist_ok=True)
    for name in OLD_FILES:
        if (root / name).exists():
            shutil.move(str(root / name), str(keep / name))
    log.warning("Moved the old setup to .env + data/ (old files kept in data/old-setup/).")
    return True


def _move_dirs(root: Path) -> None:
    """backups/ exports/ cache/ from older versions -> data/."""
    for name in ("backups", "exports", "cache"):
        src, dst = root / name, root / "data" / name
        if src.is_dir() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))


def _lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.lstrip().startswith("#")]


# ---------------------------------------------------------------- json helpers

def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path.name} is damaged ({e}). Fix or delete it; a fresh one is made from the admin page.")


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
