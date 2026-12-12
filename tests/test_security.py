"""Security checks: PINs, lockout, what the public and the till can see."""
from fastapi.testclient import TestClient

from beurs.export import sales_csv
from beurs.market import make_symbols
from tests.test_app import make

ADMIN = {"X-Admin-Pin": "1234"}


def setup(tmp_path, till_pin="7777"):
    cfg, fake, main, public = make("zettle-read", tmp_path)
    cfg.server.till_pin = till_pin
    return cfg, main, public


def test_money_figures_need_the_admin_pin(tmp_path):
    cfg, main, public = setup(tmp_path)
    with TestClient(main) as c:
        anon = c.get("/api/state").json()
        assert "pnl" not in anon and "totals" not in anon and "revenue" not in anon["drinks"][0]
        assert "pnl" in c.get("/api/state", headers=ADMIN).json()
        assert "pnl" not in c.get("/api/state", headers={"X-Admin-Pin": "7777"}).json()    # till PIN: no money figures
        assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
        r = c.get("/api/state")
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_till_pin_can_sell_but_not_administer(tmp_path):
    cfg, main, public = setup(tmp_path)
    till = {"X-Admin-Pin": "7777"}
    with TestClient(main) as c:
        bier = c.get("/api/state").json()["drinks"][0]["id"]
        q = c.post("/api/pos/quote", headers=till, json={"lines": [{"drink_id": bier, "qty": 1}]})
        assert q.status_code == 200
        for path, body in [("/api/admin/item", {"drink_id": bier, "fixed": 0}), ("/api/admin/crash", {}),
                           ("/api/admin/stop", {}), ("/api/admin/settings", {"round_seconds": 30})]:
            assert c.post(path, headers=till, json=body).status_code == 401, path
        assert c.post("/api/pos/quote", headers=ADMIN, json={"lines": [{"drink_id": bier, "qty": 1}]}).status_code == 200


def test_lockout_after_wrong_pins(tmp_path):
    cfg, main, public = setup(tmp_path)
    with TestClient(main) as c:
        codes = [c.post("/api/admin/start", headers={"X-Admin-Pin": f"{i:04d}"}).status_code for i in range(5)]
        assert codes == [401] * 5
        assert c.post("/api/admin/start", headers=ADMIN).status_code == 429      # even the right PIN waits now


def test_csv_injection_and_symbols(tmp_path):
    cfg, main, public = setup(tmp_path)
    m = main.state.market
    did = next(iter(m.drinks))
    m.drinks[did].cfg.name = "=HYPERLINK(\"http://evil\")"
    m.record_sale(did, 1)
    assert "'=HYPERLINK" in sales_csv(m) and ';=HYPERLINK' not in sales_csv(m)
    assert make_symbols(["x"], ["<b>\"BI'"]) == ["BBI"]


def test_image_proxy_only_zettle_hosts(tmp_path):
    cfg, main, public = setup(tmp_path)
    m = main.state.market
    did = next(iter(m.drinks))
    m.drinks[did].cfg.image = "https://evilzettle.com/x.jpg"
    with TestClient(main) as c:
        m = main.state.market
        did = next(iter(m.drinks))
        m.drinks[did].cfg.image = "https://evilzettle.com/x.jpg"
        assert c.get(f"/img/{did}").status_code == 404


# ---- private link through the tunnel (eduroam): Cloudflare Access is required
TUNNEL = ("127.0.0.1", 50000)     # cloudflared connects from the laptop itself


def _keys():
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(key, aud="AUD1", team="boss", exp=3600):
    import time, jwt
    return jwt.encode({"aud": [aud], "iss": f"https://{team}.cloudflareaccess.com", "email": "bar@boss.nl",
                       "exp": int(time.time()) + exp}, key, algorithm="RS256", headers={"kid": "k1"})


def _fake_jwks(monkeypatch, key):
    import jwt

    class FakeJWK:
        def __init__(self, *a, **kw): pass
        def get_signing_key_from_jwt(self, token):
            return type("K", (), {"key": key.public_key()})()
    monkeypatch.setattr(jwt, "PyJWKClient", FakeJWK)


def test_tunnel_requests_need_cloudflare_access(tmp_path, monkeypatch):
    from beurs.app import access_verifier
    good, evil = _keys(), _keys()
    _fake_jwks(monkeypatch, good)
    cfg, main, public = setup(tmp_path)
    via = {"CF-Connecting-IP": "203.0.113.9"}
    with TestClient(main, client=TUNNEL) as c:
        # not configured yet: everything through the tunnel is refused, local use still works
        assert c.get("/admin", headers=via).status_code == 403
        assert c.get("/api/state", headers=ADMIN).status_code == 200
        main.state.verify_access = access_verifier("boss", "AUD1")
        assert c.get("/api/state", headers=via).status_code == 403                                   # no login
        assert c.get("/api/state", headers={**via, "Cf-Access-Jwt-Assertion": _token(evil)}).status_code == 403  # forged
        assert c.get("/api/state", headers={**via, "Cf-Access-Jwt-Assertion": _token(good, aud="X")}).status_code == 403
        assert c.get("/api/state", headers={**via, "Cf-Access-Jwt-Assertion": _token(good, exp=-60)}).status_code == 403
        ok = {**via, "Cf-Access-Jwt-Assertion": _token(good)}
        assert c.get("/api/state", headers=ok).status_code == 200
        assert c.get("/api/state", headers={**ok, **ADMIN}).json().get("pnl") is not None


def test_lockout_is_per_real_visitor_behind_the_tunnel(tmp_path, monkeypatch):
    from beurs.app import access_verifier
    key = _keys()
    _fake_jwks(monkeypatch, key)
    cfg, main, public = setup(tmp_path)
    main.state.verify_access = access_verifier("boss", "AUD1")
    tok = _token(key)
    a = {"CF-Connecting-IP": "203.0.113.1", "Cf-Access-Jwt-Assertion": tok}
    b = {"CF-Connecting-IP": "203.0.113.2", "Cf-Access-Jwt-Assertion": tok}
    with TestClient(main, client=TUNNEL) as c:
        for i in range(6):
            last = c.post("/api/admin/start", headers={**a, "X-Admin-Pin": f"00{i}"}).status_code
        assert last == 429
        assert c.post("/api/pos/quote", headers={**b, "X-Admin-Pin": "7777"}, json={"lines": []}).status_code != 429


def test_private_link_root_opens_admin(tmp_path, monkeypatch):
    from beurs.app import access_verifier
    key = _keys()
    _fake_jwks(monkeypatch, key)
    cfg, main, public = setup(tmp_path)
    main.state.verify_access = access_verifier("boss", "AUD1")
    hdr = {"CF-Connecting-IP": "203.0.113.5", "Cf-Access-Jwt-Assertion": _token(key)}
    with TestClient(main, client=TUNNEL) as c:
        assert c.get("/", headers=hdr, follow_redirects=False).headers["location"] == "/admin"
    with TestClient(main) as c:
        assert c.get("/", follow_redirects=False).headers["location"] == "/ticker"


def test_real_server_does_not_trust_forwarded_addresses(tmp_path):
    """Through cloudflared the request comes from 127.0.0.1 with X-Forwarded-For set: it must
    still count as 'through the tunnel' (so Cloudflare Access is required)."""
    import socket, threading, time, httpx
    from beurs.main import make_server
    cfg, main, public = setup(tmp_path)
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0)); port = sk.getsockname()[1]
    srv = make_server(main, "127.0.0.1", port)
    srv.install_signal_handlers = lambda: None
    t = threading.Thread(target=srv.run, daemon=True); t.start()
    for _ in range(100):
        if srv.started: break
        time.sleep(0.05)
    try:
        hdr = {"X-Forwarded-For": "203.0.113.7", "CF-Connecting-IP": "203.0.113.7"}
        r = httpx.get(f"http://127.0.0.1:{port}/admin", headers=hdr)
        assert r.status_code == 403            # Access not configured -> refused, not served
        assert httpx.get(f"http://127.0.0.1:{port}/admin").status_code == 200   # on the laptop itself: fine
    finally:
        srv.should_exit = True; t.join(5)
