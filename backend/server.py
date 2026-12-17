from __future__ import annotations

import base64
import io
import socket
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import qrcode
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import BASE_DIR
from backend.models import (
    BreakevenRequest,
    CreateAlertRequest,
    ModifySlTpRequest,
    PartialCloseRequest,
    PlaceOrderRequest,
    RiskPreviewRequest,
    TrailingToggleRequest,
    UpdateAlertRequest,
    WatchlistSymbolRequest,
)
from backend.service import TradeBridgeService

FRONTEND_DIST = BASE_DIR / "frontend" / "dist"


def _get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _is_loopback(host: Optional[str]) -> bool:
    if not host:
        return True
    return host in ("127.0.0.1", "::1", "localhost") or host.startswith("127.")


def _is_direct_local(headers: Any, client_host: Optional[str]) -> bool:
    if not _is_loopback(client_host):
        return False
    # Requests routed via Cloudflare Tunnel or pc_agent reverse proxy carry proxy headers
    # and MUST always authenticate with PIN/token.
    for h in ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-bridge-proxy"):
        if headers.get(h):
            return False
    return True


def create_app(service: Optional[TradeBridgeService] = None) -> FastAPI:
    svc = service or TradeBridgeService()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await svc.start()
        try:
            yield
        finally:
            await svc.stop()

    app = FastAPI(title="Trade Bridge MT5 Executer", version="1.0.0", lifespan=lifespan)
    app.state.service = svc

    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    failed_auth_attempts: dict[str, list[float]] = defaultdict(list)

    def _client_key(headers: Any, client_host: Optional[str]) -> str:
        return str(headers.get("cf-connecting-ip") or headers.get("x-forwarded-for") or client_host or "unknown")

    async def verify_access(
        request: Request,
        x_bridge_token: Optional[str] = Header(default=None),
        token: Optional[str] = Query(default=None),
    ) -> None:
        client_host = request.client.host if request.client else "127.0.0.1"
        if _is_direct_local(request.headers, client_host):
            return
        if not svc.settings.lan_enabled:
            raise HTTPException(status_code=403, detail="Remote access is disabled")
        supplied = x_bridge_token or token or ""
        if supplied not in (svc.settings.api_token, svc.settings.access_pin):
            raise HTTPException(status_code=401, detail="Invalid access PIN or token")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @app.post("/api/auth/verify")
    async def auth_verify(request: Request, payload: dict[str, str]) -> dict[str, Any]:
        key = _client_key(request.headers, request.client.host if request.client else None)
        now = time.monotonic()
        recent = [ts for ts in failed_auth_attempts[key] if now - ts < 60.0]
        failed_auth_attempts[key] = recent
        if len(recent) >= 6:
            raise HTTPException(status_code=429, detail="Too many failed PIN attempts. Wait 60 seconds.")

        pin_or_token = payload.get("pin", "").strip()
        if pin_or_token in (svc.settings.access_pin, svc.settings.api_token):
            failed_auth_attempts.pop(key, None)
            return {"ok": True, "token": svc.settings.api_token}
        failed_auth_attempts[key].append(now)
        raise HTTPException(status_code=401, detail="Wrong PIN")

    @app.get("/api/pairing", dependencies=[Depends(verify_access)])
    async def pairing_info(request: Request) -> dict[str, Any]:
        lan_ip = _get_lan_ip()
        port = svc.settings.port
        url = f"http://{lan_ip}:{port}/?token={svc.settings.api_token}"
        remote_base = svc.settings.remote_url.rstrip("/")
        remote_pair_url = f"{remote_base}/?token={svc.settings.api_token}" if remote_base else url
        img = qrcode.make(remote_pair_url if remote_base else url)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return {
            "url": url,
            "remote_url": remote_base,
            "remote_pairing_url": remote_pair_url,
            "lan_ip": lan_ip,
            "port": port,
            "agent_port": svc.settings.agent_port,
            "discovery_port": svc.settings.discovery_port,
            "pin": svc.settings.access_pin,
            "token": svc.settings.api_token,
            "qr_data_url": f"data:image/png;base64,{b64}",
        }

    @app.get("/api/state", dependencies=[Depends(verify_access)])
    async def get_state() -> dict[str, Any]:
        return svc.tick_once()

    @app.post("/api/mt5/connect", dependencies=[Depends(verify_access)])
    async def connect_mt5(launch: bool = True) -> dict[str, Any]:
        acc = svc.gateway.connect(launch_if_needed=launch)
        return {"ok": acc.connected or acc.terminal_running, "account": acc.model_dump()}

    @app.get("/api/symbols", dependencies=[Depends(verify_access)])
    async def search_symbols(q: str = "") -> dict[str, Any]:
        return {"symbols": svc.gateway.list_symbols(q)[:100]}

    @app.post("/api/risk/preview", dependencies=[Depends(verify_access)])
    async def risk_preview(req: RiskPreviewRequest) -> dict[str, Any]:
        return svc.compute_risk_preview(req).model_dump()

    @app.post("/api/orders/market", dependencies=[Depends(verify_access)])
    async def place_market_order(req: PlaceOrderRequest) -> dict[str, Any]:
        return await svc.place_order(req)

    @app.post("/api/positions/partial-close", dependencies=[Depends(verify_access)])
    async def partial_close(req: PartialCloseRequest) -> dict[str, Any]:
        return await svc.partial_close(req)

    @app.post("/api/positions/breakeven", dependencies=[Depends(verify_access)])
    async def move_breakeven(req: BreakevenRequest) -> dict[str, Any]:
        return await svc.move_to_breakeven(req)

    @app.post("/api/positions/modify", dependencies=[Depends(verify_access)])
    async def modify_position(req: ModifySlTpRequest) -> dict[str, Any]:
        return await svc.modify_sl_tp(req)

    @app.post("/api/positions/close", dependencies=[Depends(verify_access)])
    async def close_positions(payload: dict[str, Any]) -> dict[str, Any]:
        tickets = [int(t) for t in payload.get("tickets", [])]
        symbol = str(payload.get("symbol", ""))
        return await svc.close_tickets(tickets=tickets, symbol=symbol)

    @app.post("/api/orders/cancel", dependencies=[Depends(verify_access)])
    async def cancel_pending(payload: dict[str, Any]) -> dict[str, Any]:
        ticket = int(payload["ticket"])
        res = svc.gateway.cancel_pending_order(ticket)
        return res.to_dict()

    @app.post("/api/trailing/toggle", dependencies=[Depends(verify_access)])
    async def toggle_trailing(req: TrailingToggleRequest) -> dict[str, Any]:
        return await svc.toggle_trailing(req)

    @app.get("/api/settings", dependencies=[Depends(verify_access)])
    async def get_settings() -> dict[str, Any]:
        return svc.settings.model_dump()

    @app.post("/api/settings", dependencies=[Depends(verify_access)])
    async def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
        updated = await svc.update_settings(patch)
        return {"ok": True, "settings": updated.model_dump()}

    # ── Price Alerts ──────────────────────────────────────────────────────────
    @app.get("/api/alerts", dependencies=[Depends(verify_access)])
    async def list_alerts() -> dict[str, Any]:
        return {
            "alerts": [a.model_dump() for a in svc.alerts.list_alerts()],
            "events": [e.model_dump() for e in svc.alerts.list_events(25)],
            "watchlist": svc.alerts.list_watchlist(),
        }

    @app.post("/api/alerts", dependencies=[Depends(verify_access)])
    async def create_alert(req: CreateAlertRequest) -> dict[str, Any]:
        res = svc.create_alert(req)
        await svc.broadcast_now()
        return res

    @app.put("/api/alerts/{alert_id}", dependencies=[Depends(verify_access)])
    async def update_alert(alert_id: int, req: UpdateAlertRequest) -> dict[str, Any]:
        res = svc.update_alert(alert_id, req)
        await svc.broadcast_now()
        return res

    @app.post("/api/alerts/{alert_id}/toggle", dependencies=[Depends(verify_access)])
    async def toggle_alert(alert_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(payload.get("enabled", True))
        ok = svc.alerts.toggle_alert(alert_id, enabled)
        await svc.broadcast_now()
        return {"ok": ok, "message": f"Alert {'enabled' if enabled else 'paused'}" if ok else "Alert not found"}

    @app.delete("/api/alerts/{alert_id}", dependencies=[Depends(verify_access)])
    async def delete_alert(alert_id: int) -> dict[str, Any]:
        ok = svc.alerts.delete_alert(alert_id)
        await svc.broadcast_now()
        return {"ok": ok, "message": "Alert deleted" if ok else "Alert not found"}

    @app.post("/api/alerts/watchlist", dependencies=[Depends(verify_access)])
    async def add_alert_watchlist(req: WatchlistSymbolRequest) -> dict[str, Any]:
        res = svc.add_watchlist_symbol(req.symbol)
        await svc.broadcast_now()
        return res

    @app.delete("/api/alerts/watchlist/{symbol}", dependencies=[Depends(verify_access)])
    async def remove_alert_watchlist(symbol: str) -> dict[str, Any]:
        res = svc.remove_watchlist_symbol(symbol)
        await svc.broadcast_now()
        return res

    @app.post("/api/alerts/events/{event_id}/ack", dependencies=[Depends(verify_access)])
    async def acknowledge_alert_event(event_id: int) -> dict[str, Any]:
        svc.alerts.acknowledge_event(None if event_id <= 0 else event_id)
        await svc.broadcast_now()
        return {"ok": True}

    @app.post("/api/alerts/test", dependencies=[Depends(verify_access)])
    async def test_alert_ring(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        sym = str((payload or {}).get("symbol", "XAUUSD"))
        spec = svc.gateway.get_symbol_spec(sym)
        price = spec.bid if spec else 0.0
        ev = svc.alerts.trigger_test_event(symbol=sym, price=price)
        await svc.broadcast_now()
        return {"ok": True, "event": ev.model_dump(), "message": f"Triggered test ring for {sym}"}

    @app.websocket("/ws/stream")
    async def ws_stream(websocket: WebSocket, token: Optional[str] = Query(default=None)):
        client_host = websocket.client.host if websocket.client else "127.0.0.1"
        if not _is_direct_local(websocket.headers, client_host):
            if not svc.settings.lan_enabled or (token or "") not in (
                svc.settings.api_token,
                svc.settings.access_pin,
            ):
                await websocket.close(code=4401)
                return

        await websocket.accept()
        q = svc.subscribe()
        try:
            while True:
                snapshot = await q.get()
                await websocket.send_json(snapshot)
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            svc.unsubscribe(q)

    # Serve built frontend assets (PWA + Desktop UI)
    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            @app.middleware("http")
            async def cache_control_header(request: Request, call_next):
                response = await call_next(request)
                p = request.url.path
                if p.startswith("/assets/"):
                    response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
                elif p == "/" or p == "/alerts" or p.endswith(".html"):
                    response.headers.setdefault("Cache-Control", "no-cache, must-revalidate")
                return response

            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path.startswith("ws/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            target = FRONTEND_DIST / full_path
            if full_path and target.exists() and target.is_file():
                return FileResponse(str(target))
            index_file = FRONTEND_DIST / "index.html"
            if index_file.exists():
                return FileResponse(str(index_file), headers={"Cache-Control": "no-cache, must-revalidate"})
            return JSONResponse({"detail": "Frontend not built yet"}, status_code=404)

    return app


app = create_app()
