"""Web server: TV ticker, admin panel and bar price list on the local network."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
import io

import qrcode
import qrcode.image.svg
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import Config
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


class ToggleIn(BaseModel):
    on: bool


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
            state["sim"] = DemoSimulator(market)
        else:
            client = zettle_client or ZettleClient(cfg.api_key(), cfg.zettle.client_id)
            bridge = ZettleBridge(cfg, market, client, backup_dir)
            items = await bridge.setup()  # raises -> server does not start, nothing was changed
            market.set_drinks(items)
            state["bridge"] = bridge
        task = asyncio.create_task(loop())
        if enable_tunnel:
            state["tunnel"] = make_tunnel(cfg)
            state["tunnel"].start()
        try:
            yield
        finally:
            task.cancel()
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

    def require_pin(x_admin_pin: str = Header(default="")):
        if x_admin_pin != str(cfg.server.admin_pin):
            raise HTTPException(401, "Wrong PIN")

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
    def full_state(history: bool = True) -> dict:
        snap = market.snapshot(include_history=history)
        snap["mode"] = cfg.mode
        snap["sync"] = status()
        snap["public"] = state["tunnel"].info() if state["tunnel"] else None
        return snap

    @app.get("/api/state")
    def get_state(history: bool = True):
        return full_state(history)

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
        return {"ok": True, "items": len(items), "skipped": bridge.skipped}

    @app.post("/api/admin/start", dependencies=[Depends(require_pin)])
    async def start():
        if not market.running:
            market.start()
            await push_current()
        return {"ok": True}

    @app.post("/api/admin/stop", dependencies=[Depends(require_pin)])
    async def stop():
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
        market.crash(body.seconds)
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

    @public.get("/api/state")
    def p_state(history: bool = True):
        return public_snapshot(full_state(history))

    return app, public
