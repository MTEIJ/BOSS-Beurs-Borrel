"""Storage: .env, data/settings.json, data/items.json and moving old setups over."""
import json

import pytest

from beurs import store
from beurs.config import ConfigError


def test_env_round_trip_keeps_extra_keys(tmp_path):
    p = tmp_path / ".env"
    store.write_env(p, {"BEURS_MODE": "demo", "ADMIN_PIN": "123456", "MY_OWN": "x y"})
    text = p.read_text(encoding="utf-8")
    assert "Keep this file private" in text and 'MY_OWN="x y"' in text
    assert store.read_env(p) == {**{k: "" for k in store.ENV_KEYS}, "BEURS_MODE": "demo", "ADMIN_PIN": "123456",
                                 "MY_OWN": "x y"}
    store.write_env(p, {"TILL_PIN": "654321"})
    assert store.read_env(p)["ADMIN_PIN"] == "123456" and store.read_env(p)["TILL_PIN"] == "654321"


def test_load_from_env_and_settings(tmp_path, monkeypatch):
    for k in store.ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(ConfigError):
        store.load(tmp_path)                        # nothing set up yet
    store.write_env(tmp_path / ".env", {"BEURS_MODE": "demo", "ADMIN_PIN": "482915", "TILL_PIN": "730264",
                                        "PUBLIC_HOSTNAME": "beurs.example.nl", "CLOUDFLARE_TUNNEL_TOKEN": "tok"})
    cfg = store.load(tmp_path)
    assert cfg.server.admin_pin == "482915" and cfg.tunnel.provider == "cloudflare"
    assert cfg.tunnel.cloudflare_hostname == "beurs.example.nl" and not cfg.warnings
    cfg.market.round_seconds = 75
    cfg.server.till_cash = True
    store.save_settings(cfg)
    s = json.loads((tmp_path / "data" / "settings.json").read_text(encoding="utf-8"))
    s["market"]["something_from_a_newer_version"] = 1      # unknown settings are ignored, not fatal
    (tmp_path / "data" / "settings.json").write_text(json.dumps(s), encoding="utf-8")
    cfg2 = store.load(tmp_path)
    assert cfg2.market.round_seconds == 75 and cfg2.server.till_cash is True


def test_old_setup_is_moved_over(tmp_path, monkeypatch):
    for k in store.ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "config.yaml").write_text("""mode: zettle-read
server: {admin_pin: "482915", till_pin: "730264", private_hostname: kassa.example.nl, access_team: t, access_aud: a}
tunnel: {provider: cloudflare, cloudflare_hostname: beurs.example.nl, wormhole_subdomain: x, pinggy_token: ""}
zettle: {api_key_file: zettle_api_key.txt, client_id: cid}
market: {round_seconds: 90}
""", encoding="utf-8")
    (tmp_path / "zettle_api_key.txt").write_text("KEY\n", encoding="utf-8")
    (tmp_path / "cloudflare_token.txt").write_text("TOKEN\n", encoding="utf-8")
    (tmp_path / "item_order.txt").write_text("# header\nBeer\nFris Glas\n", encoding="utf-8")
    (tmp_path / "hidden_items.txt").write_text("Biertoren\n", encoding="utf-8")
    (tmp_path / "item_settings.txt").write_text("Beer ; ; ; ; Tap\nFris Glas ; 0,90 ; ; ; Bar koelkast\n", encoding="utf-8")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "active-beurs.json").write_text("{}", encoding="utf-8")

    cfg = store.load(tmp_path)
    env = store.read_env(tmp_path / ".env")
    assert env["ZETTLE_API_KEY"] == "KEY" and env["CLOUDFLARE_TUNNEL_TOKEN"] == "TOKEN"
    assert cfg.mode == "zettle-read" and cfg.sales.till and not cfg.sales.zettle_prices
    assert cfg.market.round_seconds == 90 and cfg.server.private_hostname == "kassa.example.nl"
    items = json.loads((tmp_path / "data" / "items.json").read_text(encoding="utf-8"))["items"]
    assert [i["name"] for i in items] == ["Beer", "Fris Glas", "Biertoren"]
    assert items[0]["folder"] == "Tap" and items[1]["min"] == 0.9 and items[2]["on"] is False
    assert (tmp_path / "data" / "backups" / "active-beurs.json").exists()      # unfinished run still restorable
    assert not (tmp_path / "config.yaml").exists() and (tmp_path / "data" / "old-setup" / "config.yaml").exists()
    assert store.migrate(tmp_path) is False                                     # only once


def test_how_the_bar_sells_lives_in_settings(tmp_path, monkeypatch):
    for k in [*store.ENV_KEYS, "BEURS_MODE"]:
        monkeypatch.delenv(k, raising=False)
    store.write_env(tmp_path / ".env", {"ADMIN_PIN": "482915"})
    assert store.is_configured(tmp_path) and store.load(tmp_path).sales.demo      # no Zettle key: demo
    store.write_env(tmp_path / ".env", {"BEURS_MODE": "zettle-write", "ZETTLE_API_KEY": "k"})
    cfg = store.load(tmp_path)                                                     # older setup: mode in .env
    assert not cfg.sales.demo and cfg.sales.zettle_prices and cfg.sales.till
    store.update_sales(tmp_path, zettle_prices=False)                              # settings.json wins from now on
    cfg = store.load(tmp_path)
    assert cfg.sales.till and not cfg.sales.zettle_prices and cfg.mode == "zettle-read"
