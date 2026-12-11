"""Web server: TV ticker, admin panel and bar price list on the local network."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import logging
import time
from pathlib import Path

import httpx
import qrcode
import qrcode.image.svg
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, Response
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


def create_app(cfg: Config, **kw) -> FastAPI:
    """Backwards-compatible: just the main (LAN) app."""
    return create_apps(cfg, **kw)[0]


def create_apps(cfg: Config, *, zettle_client: ZettleClient | None = None, backup_dir: Path | None = None,
                tick_seconds: float = 1.0, enable_tunnel: bool | None = None) -> tuple[FastAPI, FastAPI]:
    market = Market(cfg)
    hidden_file = cfg.base_dir / "hidden_items.txt"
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
            apply_hidden(market, hidden_file)
            state["sim"] = DemoSimulator(market)
        else:
            client = zettle_client or ZettleClient(cfg.api_key(), cfg.zettle.client_id)
            bridge = ZettleBridge(cfg, market, client, backup_dir)
            items = await bridge.setup()  # raises -> server does not start, nothing was changed
            market.set_drinks(items)
            apply_hidden(market, hidden_file)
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

    app = FastAPI(title="BOSS Beurs Borrel", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.state.market = market
    app.state.runtime = state

    def require_pin(x_admin_pin: str = Header(default=""), pin: str = ""):
        if (x_admin_pin or pin) != str(cfg.server.admin_pin):
            raise HTTPException(401, "Wrong PIN")

    exports_dir = cfg.base_dir / "exports"
    image_dir = cfg.base_dir / "cache" / "images"
    image_http = httpx.AsyncClient(timeout=10, follow_redirects=True)

    async def product_image(item_id: str):
        """Product photo from Zettle, downloaded once and then served from the local cache."""
        s = market.drinks.get(item_id)
        url = s.cfg.image if s else ""
        if not url or not httpx.URL(url).host.endswith(("izettle.com", "zettle.com")):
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
    def index():
        return RedirectResponse("/ticker")

    for page in ("ticker", "admin", "bar"):
        app.add_api_route(f"/{page}", (lambda p=page: FileResponse(STATIC / f"{p}.html")), methods=["GET"])

    # ------------------------------------------------------------------ api
    def full_state(history: bool = True, include_hidden: bool = False) -> dict:
        snap = market.snapshot(include_history=history, include_hidden=include_hidden)
        snap["mode"] = cfg.mode
        snap["sync"] = status()
        snap["public"] = state["tunnel"].info() if state["tunnel"] else None
        return snap

    @app.get("/api/state")
    def get_state(history: bool = True, all: bool = False):
        return full_state(history, include_hidden=all)

    @app.post("/api/admin/visibility", dependencies=[Depends(require_pin)])
    async def visibility(body: VisibleIn):
        if body.drink_id not in market.drinks:
            raise HTTPException(404, "Unknown item")
        market.set_visible(body.drink_id, body.visible)
        save_hidden(market, hidden_file)
        await push_current()            # write mode: a hidden item goes back to its normal price
        return {"ok": True, "hidden": len(market.hidden)}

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
        apply_hidden(market, hidden_file)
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

    @public.get("/")
    def p_index():
        return RedirectResponse("/ticker")

    for page in ("ticker", "bar"):
        public.add_api_route(f"/{page}", (lambda p=page: FileResponse(STATIC / f"{p}.html")), methods=["GET"])

    public.add_api_route("/qr.svg", qr_svg, methods=["GET"])
    public.add_api_route("/img/{item_id}", product_image, methods=["GET"])

    @public.get("/api/state")
    def p_state(history: bool = True):
        return public_snapshot(full_state(history))

    return app, public
