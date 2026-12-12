"""Web server: TV ticker, admin panel and bar price list on the local network."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import io
import logging
import time
from pathlib import Path

import httpx
import qrcode
import qrcode.image.svg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import Config
from .export import sales_csv, save_exports, summary_csv
from .market import Market
from .sync import DemoSimulator, ZettleBridge
from .tunnel import make_tunnel
from .zettle import ZettleClient, ZettleError

log = logging.getLogger("beurs")
STATIC = Path(__file__).parent / "static"


class SaleIn(BaseModel):
    drink_id: str
    qty: float = 1


class CrashIn(BaseModel):
    seconds: float | None = None
    depth: float | None = None     # 0.15 = -15%; 1 = all the way to the floor


class ToggleIn(BaseModel):
    on: bool


class VisibleIn(BaseModel):
    drink_id: str
    visible: bool


class ItemIn(BaseModel):
    drink_id: str
    fixed: float | None = None
    clear_fixed: bool = False
    floor: float | None = None
    ceiling: float | None = None
    cost: float | None = None
    category: str | None = None


class PosLine(BaseModel):
    drink_id: str
    qty: int


class QuoteIn(BaseModel):
    lines: list[PosLine]


class CompleteIn(BaseModel):
    quote_id: str
    method: str                     # "card" or "cash"
    amount: int | None = None       # cents actually charged (card)
    zettle_reference: str = ""


class CancelIn(BaseModel):
    quote_id: str
    reason: str = ""


class SettingsIn(BaseModel):
    round_seconds: int | None = None
    crash_depth_pct: float | None = None     # 15 = -15%; 100 = to the floor
    crash_seconds: int | None = None
    guard_pct: float | None = None           # -5 = switch random crashes off 5% below original
    guard_off: bool = False


class OrderIn(BaseModel):
    ids: list[str]


SETTINGS_HEADER = """# BOSS Beurs Borrel - your own min / max / cost per item (overrides the defaults).
# Managed from /admin; you can also edit it here. Format:  name ; min ; max ; cost ; category
# Leave a value empty to use the default. Use a comma or a dot for decimals.
"""


def _num(x: str):
    x = x.strip().replace("€", "").replace(",", ".")
    return float(x) if x else None


def apply_item_settings(market: Market, path: Path) -> None:
    if not path.exists():
        return
    by_key = {_key(s.cfg): k for k, s in market.drinks.items()}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = [p.strip() for p in line.split(";")] + ["", "", "", ""]
        did = by_key.get(" ".join(parts[0].split()).casefold())
        if not did:
            continue
        try:
            market.set_limits(did, _num(parts[1]), _num(parts[2]), _num(parts[3]))
            if parts[4]:
                market.set_category(did, parts[4])
        except (ValueError, TypeError) as e:
            log.warning("item_settings.txt: %s: %s", parts[0], e)


def save_item_setting(market: Market, path: Path, did: str, defaults: dict) -> None:
    """Rewrite the line for one item; keep every other line as it was."""
    s = market.drinks[did]
    name = s.cfg.zettle_name or s.cfg.name
    d = defaults.get(did, {})
    f = lambda v, dv: "" if dv is not None and abs(v - dv) < 1e-9 else f"{v:.2f}".replace(".", ",")
    vals = [f(s.cfg.floor, d.get("floor")), f(s.cfg.ceiling, d.get("ceiling")), f(s.cfg.cost, d.get("cost")),
            "" if s.cfg.category == d.get("category", "") else s.cfg.category.replace(";", ",")]
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else SETTINGS_HEADER.rstrip("\n").split("\n")
    key = _key(s.cfg)
    lines = [l for l in lines if l.lstrip().startswith("#") or not l.strip()
             or " ".join(l.split(";")[0].split()).casefold() != key]
    if any(vals):
        while vals and not vals[-1]:
            vals.pop()
        lines.append(" ; ".join([name] + vals))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

HIDDEN_HEADER = """# BOSS Beurs Borrel - items that are NOT on the beurs (one name per line).
# They don't show on the screens and always keep their normal price.
# Managed from /admin (the switch per item); you can also edit this file by hand.
"""


def _key(d) -> str:
    return " ".join((d.zettle_name or d.name).split()).casefold()


def load_hidden(path: Path) -> set[str]:
    if not path.exists():
        return set()
    lines = path.read_text(encoding="utf-8").splitlines()
    return {" ".join(l.split()).casefold() for l in lines if l.strip() and not l.lstrip().startswith("#")}


def apply_hidden(market: Market, path: Path) -> None:
    names = load_hidden(path)
    for did, s in market.drinks.items():
        if _key(s.cfg) in names and did not in market.hidden:
            market.hidden.add(did)
            s.live = s.shown = s.previous = s.cfg.base


def save_hidden(market: Market, path: Path) -> None:
    # keep names from the file that aren't loaded right now (e.g. other category), plus the current hidden items
    keep = {n for n in load_hidden(path) if n not in {_key(s.cfg) for s in market.drinks.values()}}
    names = sorted(keep | {(s.cfg.zettle_name or s.cfg.name) for k, s in market.drinks.items() if k in market.hidden},
                   key=str.casefold)
    path.write_text(HIDDEN_HEADER + "".join(n + "\n" for n in names), encoding="utf-8")


ORDER_HEADER = """# BOSS Beurs Borrel - manual display order (one item name per line).
# Managed from /admin; items not listed here appear at the end.
"""


def _norm_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def apply_order(market: Market, path: Path) -> None:
    if not path.exists():
        return
    by_key = {_key(s.cfg): k for k, s in market.drinks.items()}
    ordered_ids: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        did = by_key.get(_norm_name(line))
        if did:
            ordered_ids.append(did)
    if ordered_ids:
        market.set_order(ordered_ids)


def save_order(market: Market, path: Path) -> None:
    current_keys = {_key(s.cfg) for s in market.drinks.values()}
    extra: list[str] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if _norm_name(line) not in current_keys:
                extra.append(line.strip())
    names = [(s.cfg.zettle_name or s.cfg.name) for s in market.drinks.values()] + extra
    path.write_text(ORDER_HEADER + "".join(n + "\n" for n in names), encoding="utf-8")


PRIVATE_FIELDS = ("revenue", "margin", "cost", "normal_revenue", "effect")


def public_snapshot(snap: dict) -> dict:
    """What the outside world may see: prices and trends, no money figures."""
    snap = dict(snap)
    snap["drinks"] = [{k: v for k, v in d.items() if k not in PRIVATE_FIELDS} for d in snap["drinks"]]
    snap.pop("totals", None)
    snap.pop("pnl", None)
    snap["events"] = [e for e in snap.get("events", []) if e["kind"] != "sale"]
    sync = snap.get("sync") or {}
    snap["sync"] = {"ok": sync.get("ok")}
    return snap


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def add_security_headers(app: FastAPI) -> None:
    @app.middleware("http")
    async def _headers(request, call_next):
        resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp


LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def via_tunnel(request) -> bool:
    """Request that came in through cloudflared (it connects from this laptop and Cloudflare adds CF-Connecting-IP)."""
    return bool(request.client and request.client.host in LOOPBACK and request.headers.get("cf-connecting-ip"))


def client_ip(request) -> str:
    if via_tunnel(request):
        return request.headers["cf-connecting-ip"]
    return request.client.host if request.client else "?"


def access_verifier(team: str, aud: str):
    """Checks the Cloudflare Access login token (Cf-Access-Jwt-Assertion) against the team's public keys."""
    if not (team and aud):
        return None
    import jwt
    team = team.strip().removeprefix("https://").split(".")[0]
    issuer = f"https://{team}.cloudflareaccess.com"
    keys = jwt.PyJWKClient(f"{issuer}/cdn-cgi/access/certs", cache_keys=True, lifespan=3600)

    def verify(token: str) -> bool:
        try:
            key = keys.get_signing_key_from_jwt(token).key
            jwt.decode(token, key, algorithms=["RS256"], audience=aud, issuer=issuer)
            return True
        except Exception as e:  # expired, wrong audience, forged, ...
            log.warning("Cloudflare Access token rejected: %s", e)
            return False
    return verify


def add_access_guard(app: FastAPI, cfg: Config) -> None:
    """Everything that arrives through the tunnel on the main app must carry a valid Cloudflare Access login."""
    app.state.verify_access = access_verifier(cfg.server.access_team, cfg.server.access_aud)

    @app.middleware("http")
    async def _access(request, call_next):
        if via_tunnel(request):
            verify = app.state.verify_access
            token = request.headers.get("cf-access-jwt-assertion", "")
            if verify is None:
                return PlainTextResponse("This private link is not protected by Cloudflare Access yet - see SECURITY.md.", 403)
            if not token or not await asyncio.to_thread(verify, token):
                return PlainTextResponse("Not logged in via Cloudflare Access.", 403)
        return await call_next(request)


def create_app(cfg: Config, **kw) -> FastAPI:
    """Backwards-compatible: just the main (LAN) app."""
    return create_apps(cfg, **kw)[0]


def create_apps(cfg: Config, *, zettle_client: ZettleClient | None = None, backup_dir: Path | None = None,
                tick_seconds: float = 1.0, enable_tunnel: bool | None = None) -> tuple[FastAPI, FastAPI]:
    market = Market(cfg)
    hidden_file = cfg.base_dir / "hidden_items.txt"
    settings_file = cfg.base_dir / "item_settings.txt"
    order_file = cfg.base_dir / "item_order.txt"
    defaults: dict = {}     # item id -> limits before manual changes (to know what was overridden)

    def remember_defaults():
        defaults.clear()
        defaults.update({k: {"floor": s.cfg.floor, "ceiling": s.cfg.ceiling, "cost": s.cfg.cost, "category": s.cfg.category}
                         for k, s in market.drinks.items()})
    state = {"bridge": None, "sim": None, "tunnel": None}
    if enable_tunnel is None:
        enable_tunnel = cfg.tunnel.provider != "none"
    backup_dir = backup_dir or (cfg.base_dir / "backups")

    async def push_current():
        bridge: ZettleBridge | None = state["bridge"]
        if bridge and bridge.write:
            try:
                await bridge.push_prices({k: s.shown for k, s in market.drinks.items()})
                bridge.status.good("Prices synced to Zettle")
            except Exception as e:  # keep the market running, show the problem in /admin
                bridge.status.error(f"Price push failed: {e}")

    async def loop():
        last_poll = 0.0
        last = time.time()
        while True:
            await asyncio.sleep(tick_seconds)
            now = time.time()
            if state["sim"]:
                state["sim"].step(now - last)
            last = now
            if market.tick():
                await push_current()
            bridge: ZettleBridge | None = state["bridge"]
            if bridge and now - last_poll >= cfg.zettle.poll_seconds:
                last_poll = now
                try:
                    await bridge.poll()
                except Exception as e:
                    bridge.status.error(f"Reading sales failed: {e}")
                else:
                    if not bridge.status.ok and "Reading sales" in bridge.status.message:
                        bridge.status.good("Connected")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if cfg.mode == "demo":
            remember_defaults()
            apply_hidden(market, hidden_file)
            apply_item_settings(market, settings_file)
            apply_order(market, order_file)
            state["sim"] = DemoSimulator(market)
        else:
            client = zettle_client or ZettleClient(cfg.api_key(), cfg.zettle.client_id)
            bridge = ZettleBridge(cfg, market, client, backup_dir)
            items = await bridge.setup()  # raises -> server does not start, nothing was changed
            market.set_drinks(items)
            remember_defaults()
            apply_hidden(market, hidden_file)
            apply_item_settings(market, settings_file)
            apply_order(market, order_file)
            state["bridge"] = bridge
        task = asyncio.create_task(loop())
        if enable_tunnel:
            state["tunnel"] = make_tunnel(cfg)
            state["tunnel"].start()
        try:
            yield
        finally:
            task.cancel()
            try:
                save_exports(market, exports_dir)   # never lose the evening's numbers
            except Exception:
                pass
            if state["tunnel"]:
                await state["tunnel"].stop()
            bridge = state["bridge"]
            if bridge and bridge.write and bridge.status.restored is False:
                log.warning("Shutting down: restoring original Zettle prices...")
                try:
                    ok = await bridge.restore()
                    log.warning("Restore %s", "OK" if ok else "FAILED - see backups/active-beurs.json")
                except Exception as e:
                    log.error("Restore failed: %s. Run again and press 'Close beurs'.", e)

    # no automatic API docs: they would list every admin endpoint to anyone on the Wi-Fi
    app = FastAPI(title="BOSS Beurs Borrel", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    add_security_headers(app)
    add_access_guard(app, cfg)
    app.state.market = market
    app.state.runtime = state

    # ---- PINs: admin (everything) and till (only the till endpoints), with lockout after wrong attempts
    failures: dict[str, list[float]] = {}
    MAX_FAILS, WINDOW, LOCK = 5, 300, 300

    def _check(request: Request, given: str, allowed: list[str]) -> None:
        ip = client_ip(request)
        now = time.time()
        recent = [t for t in failures.get(ip, []) if now - t < WINDOW]
        if len(recent) >= MAX_FAILS and now - recent[-1] < LOCK:
            raise HTTPException(429, "Too many wrong PINs - wait 5 minutes")
        if any(p and hmac.compare_digest(given.encode(), str(p).encode()) for p in allowed):
            failures.pop(ip, None)
            return
        recent.append(now)
        failures[ip] = recent
        log.warning("Wrong PIN from %s (%d in the last 5 min)", ip, len(recent))
        raise HTTPException(401, "Wrong PIN")

    def require_pin(request: Request, x_admin_pin: str = Header(default="")):
        _check(request, x_admin_pin, [cfg.server.admin_pin])

    def require_till(request: Request, x_admin_pin: str = Header(default="")):
        _check(request, x_admin_pin, [cfg.server.till_pin or cfg.server.admin_pin, cfg.server.admin_pin])

    def is_admin(request: Request) -> bool:
        given = request.headers.get("x-admin-pin", "")
        return bool(given) and hmac.compare_digest(given.encode(), str(cfg.server.admin_pin).encode())

    exports_dir = cfg.base_dir / "exports"
    image_dir = cfg.base_dir / "cache" / "images"
    image_http = httpx.AsyncClient(timeout=10, follow_redirects=True)

    async def product_image(item_id: str):
        """Product photo from Zettle, downloaded once and then served from the local cache."""
        s = market.drinks.get(item_id)
        url = s.cfg.image if s else ""
        host = httpx.URL(url).host if url else ""
        if not url or not any(host == h or host.endswith("." + h) for h in ("izettle.com", "zettle.com")):
            raise HTTPException(404, "No image")
        path = image_dir / (hashlib.sha1(url.encode()).hexdigest() + ".img")
        if not path.exists():
            try:
                r = await image_http.get(url)
                r.raise_for_status()
            except Exception:
                raise HTTPException(404, "Image not available")
            image_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(r.content)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})

    app.add_api_route("/img/{item_id}", product_image, methods=["GET"])

    def status():
        src = state["bridge"] or state["sim"]
        return src.status.as_dict() if src else {"ok": False, "message": "Starting"}

    # ------------------------------------------------------------------ pages
    @app.get("/")
    def index(request: Request):
        # the private link (boss-kassa) is for running the beurs: open the admin page there
        return RedirectResponse("/admin" if via_tunnel(request) else "/ticker")

    for page in ("ticker", "admin", "pos"):
        app.add_api_route(f"/{page}", (lambda p=page: FileResponse(STATIC / f"{p}.html")), methods=["GET"])

    # ------------------------------------------------------------------ api
    def full_state(history: bool = True, include_hidden: bool = False) -> dict:
        snap = market.snapshot(include_history=history, include_hidden=include_hidden)
        snap["mode"] = cfg.mode
        snap["till_cash"] = bool(cfg.server.till_cash)
        snap["sync"] = status()
        snap["public"] = state["tunnel"].info() if state["tunnel"] else None
        return snap

    @app.get("/api/state")
    def get_state(request: Request, history: bool = True, all: bool = False):
        # money figures and hidden items only with the admin PIN; everyone else gets the public view
        if is_admin(request):
            return full_state(history, include_hidden=all)
        return public_snapshot(full_state(history))

    @app.post("/api/admin/item", dependencies=[Depends(require_pin)])
    async def item(body: ItemIn):
        """Manual overrides per item: fixed price (e.g. 0 = free keg), min, max, cost."""
        if body.drink_id not in market.drinks:
            raise HTTPException(404, "Unknown item")
        try:
            if body.clear_fixed:
                market.set_fixed(body.drink_id, None)
            elif body.fixed is not None:
                market.set_fixed(body.drink_id, body.fixed)
            if body.floor is not None or body.ceiling is not None or body.cost is not None:
                market.set_limits(body.drink_id, body.floor, body.ceiling, body.cost)
            if body.category is not None:   # empty = back to the category from Zettle
                market.set_category(body.drink_id, body.category.strip() or defaults.get(body.drink_id, {}).get("category", ""))
            if any(v is not None for v in (body.floor, body.ceiling, body.cost, body.category)):
                save_item_setting(market, settings_file, body.drink_id, defaults)
        except ValueError as e:
            raise HTTPException(400, str(e))
        await push_current()
        return {"ok": True}

    @app.get("/api/admin/settings", dependencies=[Depends(require_pin)])
    def get_settings():
        m = cfg.market
        return {"round_seconds": m.round_seconds,
                "crash_depth_pct": 100 if m.crash.depth is None else round(m.crash.depth * 100),
                "crash_seconds": m.crash.duration_seconds,
                "guard_pct": m.guard.stop_crashes_below_pct}

    @app.post("/api/admin/settings", dependencies=[Depends(require_pin)])
    def set_settings(body: SettingsIn):
        """Change market settings while running; also written to config.yaml for next time."""
        from .setup_wizard import _set
        m, changes = cfg.market, {}
        if body.round_seconds is not None:
            if not 10 <= body.round_seconds <= 900:
                raise HTTPException(400, "Price round: 10 - 900 seconds")
            m.round_seconds = changes["round_seconds"] = body.round_seconds
        if body.crash_depth_pct is not None:
            if not 1 <= body.crash_depth_pct <= 100:
                raise HTTPException(400, "Crash depth: 1 - 100 %")
            m.crash.depth = None if body.crash_depth_pct >= 100 else body.crash_depth_pct / 100
            changes["depth"] = "null" if m.crash.depth is None else f"{m.crash.depth:.2f}"
        if body.crash_seconds is not None:
            if not 10 <= body.crash_seconds <= 900:
                raise HTTPException(400, "Crash length: 10 - 900 seconds")
            m.crash.duration_seconds = changes["duration_seconds"] = body.crash_seconds
        if body.guard_off:
            m.guard.stop_crashes_below_pct = None
            changes["stop_crashes_below_pct"] = "null"
        elif body.guard_pct is not None:
            m.guard.stop_crashes_below_pct = changes["stop_crashes_below_pct"] = -abs(body.guard_pct)
        path = cfg.base_dir / "config.yaml"
        if changes and path.exists():
            text = path.read_text(encoding="utf-8")
            for k, v in changes.items():
                try:
                    text = _set(text, k, str(v))
                except KeyError:
                    pass
            path.write_text(text, encoding="utf-8")
        return {"ok": True, **get_settings()}

    # ------------------------------------------------------------------ till (POS)
    # The Android app "BOSS Beurs Kassa" shows /pos and takes card payments with the Zettle SDK.
    # Flow: quote (prices locked) -> card payment on the reader -> complete (sales booked).
    quotes: dict[str, dict] = {}
    pos_log: list[dict] = []

    @app.post("/api/pos/quote", dependencies=[Depends(require_till)])
    def pos_quote(body: QuoteIn):
        lines = []
        for l in body.lines:
            s = market.drinks.get(l.drink_id)
            if not s or l.drink_id in market.hidden:
                raise HTTPException(400, "An item in the cart is no longer on the beurs - remove it")
            if not 1 <= l.qty <= 99:
                raise HTTPException(400, "Quantity must be 1 - 99")
            lines.append({"drink_id": l.drink_id, "name": s.cfg.name, "qty": l.qty, "price": round(s.shown, 2)})
        if not lines:
            raise HTTPException(400, "The cart is empty")
        total = sum(int(round(x["price"] * 100)) * x["qty"] for x in lines)
        now = time.time()
        for k in [k for k, q in quotes.items() if now - q["created"] > 3600]:
            quotes.pop(k, None)
        qid = time.strftime("BOSS-%Y%m%d-%H%M%S-") + hashlib.sha1(f"{now}{len(quotes)}".encode()).hexdigest()[:6]
        quotes[qid] = {"id": qid, "lines": lines, "total": total, "created": now, "status": "open"}
        return quotes[qid]

    @app.post("/api/pos/complete", dependencies=[Depends(require_till)])
    def pos_complete(body: CompleteIn):
        q = quotes.get(body.quote_id)
        if not q:
            raise HTTPException(404, "Unknown payment - it was not booked. Check the Zettle app/report.")
        if q["status"] == "completed":
            return {"ok": True, "already": True, "quote": q}      # same result sent twice: book once
        if body.method not in ("card", "cash"):
            raise HTTPException(400, "method must be card or cash")
        if body.method == "cash" and not cfg.server.till_cash:
            raise HTTPException(400, "Cash is switched off (server.till_cash in config.yaml)")
        if body.method == "card" and body.amount is not None and body.amount != q["total"]:
            log.warning("Card amount %s differs from quote total %s (%s)", body.amount, q["total"], q["id"])
        ref = body.zettle_reference or q["id"]
        for l in q["lines"]:
            market.record_sale(l["drink_id"], l["qty"], unit_price=l["price"], source=body.method, ref=ref)
        q.update(status="completed", method=body.method, completed=time.time())   # no card details kept
        pos_log.insert(0, {"t": q["completed"], "id": q["id"], "method": body.method, "total": q["total"],
                           "items": ", ".join(f'{l["qty"]}x {l["name"]}' for l in q["lines"])})
        del pos_log[50:]
        return {"ok": True, "quote": q}

    @app.post("/api/pos/cancel", dependencies=[Depends(require_till)])
    def pos_cancel(body: CancelIn):
        q = quotes.get(body.quote_id)
        if q and q["status"] == "open":
            q.update(status="cancelled", reason=body.reason[:200])
        return {"ok": True}

    @app.get("/api/pos/recent", dependencies=[Depends(require_till)])
    def pos_recent():
        return {"payments": pos_log[:15]}

    @app.post("/api/admin/category_bulk", dependencies=[Depends(require_pin)])
    def category_bulk(body: dict):
        """Put several items in one category at once (e.g. all items matching a search)."""
        ids = [i for i in body.get("ids", []) if i in market.drinks]
        cat = str(body.get("category", "")).strip()
        if not ids:
            raise HTTPException(400, "No items selected")
        for i in ids:      # empty = back to the category from Zettle
            market.set_category(i, cat or defaults.get(i, {}).get("category", ""))
            save_item_setting(market, settings_file, i, defaults)
        return {"ok": True, "items": len(ids)}

    @app.post("/api/admin/category_visibility", dependencies=[Depends(require_pin)])
    async def category_visibility(body: dict):
        """Switch a whole category on or off the beurs."""
        cat, visible = str(body.get("category", "")), bool(body.get("visible"))
        ids = [k for k, s in market.drinks.items() if (s.cfg.category or "Other") == cat]
        if not ids:
            raise HTTPException(404, "Unknown category")
        for k in ids:
            if (k in market.hidden) == visible:
                market.set_visible(k, visible)
        save_hidden(market, hidden_file)
        await push_current()
        return {"ok": True, "items": len(ids)}

    @app.post("/api/admin/visibility", dependencies=[Depends(require_pin)])
    async def visibility(body: VisibleIn):
        if body.drink_id not in market.drinks:
            raise HTTPException(404, "Unknown item")
        market.set_visible(body.drink_id, body.visible)
        save_hidden(market, hidden_file)
        await push_current()            # write mode: a hidden item goes back to its normal price
        return {"ok": True, "hidden": len(market.hidden)}

    @app.post("/api/admin/order", dependencies=[Depends(require_pin)])
    def reorder_items(body: OrderIn):
        market.set_order(body.ids)
        save_order(market, order_file)
        return {"ok": True}

    @app.get("/api/admin/info", dependencies=[Depends(require_pin)])
    def admin_info():
        bridge = state["bridge"]
        return {"mode": cfg.mode, "warnings": cfg.warnings, "sync": status(),
                "skipped": bridge.skipped if bridge else [],
                "category": cfg.zettle.category}

    @app.post("/api/admin/reload", dependencies=[Depends(require_pin)])
    async def reload_items():
        """Fetch the items again from Zettle (only while the market is closed)."""
        bridge = state["bridge"]
        if not bridge:
            raise HTTPException(400, "Demo mode: items come from config.yaml")
        if market.running:
            raise HTTPException(409, "Close the market first")
        try:
            items = await bridge.setup()
        except ZettleError as e:
            bridge.status.error(f"Reload failed: {e}")
            raise HTTPException(502, str(e))
        market.set_drinks(items)
        remember_defaults()
        apply_hidden(market, hidden_file)
        apply_item_settings(market, settings_file)
        apply_order(market, order_file)
        return {"ok": True, "items": len(items), "skipped": bridge.skipped}

    @app.post("/api/admin/start", dependencies=[Depends(require_pin)])
    async def start():
        if not market.running:
            market.start()
            await push_current()
        return {"ok": True}

    @app.get("/api/admin/export/{kind}.csv", dependencies=[Depends(require_pin)])
    def export(kind: str):
        if kind not in ("sales", "summary"):
            raise HTTPException(404)
        text = sales_csv(market) if kind == "sales" else summary_csv(market)
        name = f"beurs-{time.strftime('%Y%m%d-%H%M')}-{kind}.csv"
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/api/admin/stop", dependencies=[Depends(require_pin)])
    async def stop():
        try:
            saved = save_exports(market, exports_dir)
            if saved:
                log.warning("Saved %s", ", ".join(p.name for p in saved))
        except Exception as e:
            log.error("Could not save the CSV exports: %s", e)
        market.stop()
        bridge = state["bridge"]
        if bridge and bridge.write:
            try:
                ok = await bridge.restore()
            except ZettleError as e:
                bridge.status.error(f"Restore failed: {e}")
                ok = False
            return {"ok": ok, "restored": ok}
        return {"ok": True}

    @app.post("/api/admin/crash", dependencies=[Depends(require_pin)])
    async def crash(body: CrashIn):
        depth = -1 if body.depth is None else (None if body.depth >= 1 else body.depth)
        market.crash(body.seconds, depth)
        await push_current()
        return {"ok": True}

    @app.post("/api/admin/auto_crash", dependencies=[Depends(require_pin)])
    def auto_crash(body: ToggleIn):
        market.set_auto_crash(body.on, manual=True)
        return {"ok": True}

    @app.post("/api/admin/sale", dependencies=[Depends(require_pin)])
    def sale(body: SaleIn):
        if body.drink_id not in market.drinks:
            raise HTTPException(404, "Unknown drink")
        if cfg.mode != "demo" and state["bridge"] and body.qty > 0:
            # in Zettle modes sales come from Zettle; manual entry is for corrections only
            pass
        market.record_sale(body.drink_id, body.qty)
        return {"ok": True}

    def qr_svg():
        tunnel = state["tunnel"]
        url = tunnel.url if tunnel else None
        if not url:
            raise HTTPException(404, "No public link")
        img = qrcode.make(url.rstrip("/") + "/ticker", image_factory=qrcode.image.svg.SvgPathImage, border=1)
        buf = io.BytesIO()
        img.save(buf)
        return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    app.add_api_route("/qr.svg", qr_svg, methods=["GET"])

    # ------------------------------------------------------------------ public app
    # Separate server on public_port: read-only, safe to expose through Pinggy.
    public = FastAPI(title="BOSS Beurs Borrel (public)", docs_url=None, redoc_url=None, openapi_url=None)
    public.mount("/static", StaticFiles(directory=STATIC), name="static")
    add_security_headers(public)

    @public.get("/")
    def p_index():
        return RedirectResponse("/ticker")

    for page in ("ticker",):
        public.add_api_route(f"/{page}", (lambda p=page: FileResponse(STATIC / f"{p}.html")), methods=["GET"])

    public.add_api_route("/qr.svg", qr_svg, methods=["GET"])
    public.add_api_route("/img/{item_id}", product_image, methods=["GET"])

    @public.get("/api/state")
    def p_state(history: bool = True):
        return public_snapshot(full_state(history))

    return app, public
