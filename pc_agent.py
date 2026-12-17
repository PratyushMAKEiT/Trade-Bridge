from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
AGENT_LOG_PATH = DATA_DIR / "pc_agent.log"


def _ensure_stdio() -> None:
    if sys.stdout is None or sys.stderr is None:
        mode = "w" if (AGENT_LOG_PATH.exists() and AGENT_LOG_PATH.stat().st_size > 1_000_000) else "a"
        log_file = open(AGENT_LOG_PATH, mode, encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


_ensure_stdio()

import httpx
import uvicorn
import websockets
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response

from backend.config import AppSettings, load_settings
from backend.mt5_gateway import _is_terminal_process_running

HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "content-encoding",
}


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _is_direct_local(headers: Any, client_host: Optional[str]) -> bool:
    if not client_host:
        return True
    is_loop = client_host in ("127.0.0.1", "::1", "localhost") or client_host.startswith("127.")
    if not is_loop:
        return False
    for h in ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-bridge-proxy"):
        if headers.get(h):
            return False
    return True


def _http_get_json(url: str, timeout: float = 1.5) -> Optional[dict[str, Any]]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception:
        pass
    return None


def _http_post_json(url: str, payload: dict[str, Any], timeout: float = 4.0) -> Optional[dict[str, Any]]:
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception:
        pass
    return None


class PCHostController:
    def __init__(self, settings: Optional[AppSettings] = None) -> None:
        self._settings = settings
        self._wake_lock = threading.Lock()

    def settings(self) -> AppSettings:
        return self._settings or load_settings()

    def is_mt5_running(self) -> bool:
        s = self.settings()
        return _is_terminal_process_running(s.mt5_path)

    def is_bridge_running(self) -> bool:
        s = self.settings()
        res = _http_get_json(f"http://127.0.0.1:{s.port}/api/health", timeout=2.0)
        return bool(res and res.get("ok"))

    def launch_mt5(self) -> bool:
        s = self.settings()
        if self.is_mt5_running():
            return False
        exe = Path(s.mt5_path)
        if not exe.exists():
            raise FileNotFoundError(f"MT5 executable not found: {s.mt5_path}")
        cmd = [str(exe)]
        if s.mt5_portable:
            cmd.append("/portable")
        subprocess.Popen(cmd, cwd=str(exe.parent))
        return True

    def launch_bridge_bat(self) -> bool:
        if self.is_bridge_running():
            return False
        bat = BASE_DIR / "TradeBridge.bat"
        if bat.exists():
            subprocess.Popen(
                ["cmd.exe", "/c", str(bat)],
                cwd=str(BASE_DIR),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pyw if pyw.exists() else sys.executable)
            subprocess.Popen([exe, str(BASE_DIR / "desktop_app.py")], cwd=str(BASE_DIR))
        return True

    def wake_all(self, wait_timeout: float = 16.0) -> dict[str, Any]:
        with self._wake_lock:
            s = self.settings()
            mt5_launched = False
            bridge_launched = False
            mt5_error = ""

            try:
                mt5_launched = self.launch_mt5()
            except Exception as exc:
                mt5_error = str(exc)

            if not self.is_bridge_running():
                bridge_launched = self.launch_bridge_bat()

            deadline = time.monotonic() + wait_timeout
            bridge_ready = self.is_bridge_running()
            while not bridge_ready and time.monotonic() < deadline:
                time.sleep(0.3)
                bridge_ready = self.is_bridge_running()

            mt5_connected = False
            status_message = (
                mt5_error
                or ("Waiting for Trade Bridge..." if not bridge_ready else "Starting MT5...")
            )
            if bridge_ready:
                conn_res = _http_post_json(
                    f"http://127.0.0.1:{s.port}/api/mt5/connect?launch=true",
                    {},
                    timeout=6.0,
                )
                if conn_res and conn_res.get("account"):
                    mt5_connected = bool(conn_res["account"].get("connected"))
                    status_message = str(conn_res["account"].get("status_message") or status_message)

            return {
                "ok": bridge_ready,
                "lan_ip": get_lan_ip(),
                "remote_url": s.remote_url,
                "bridge_port": s.port,
                "agent_port": s.agent_port,
                "mt5_running": self.is_mt5_running(),
                "mt5_launched": mt5_launched,
                "bridge_running": bridge_ready,
                "bridge_launched": bridge_launched,
                "mt5_connected": mt5_connected,
                "status_message": status_message,
            }


STANDBY_HTML = """<!doctype html>
<html>
<head>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Trade Bridge — PC Standby</title>
<style>
  body { background:#090d16; color:#f8fafc; font-family:system-ui,sans-serif; display:flex; align-items:center; justify-content:center; min-height:100vh; margin:0; padding:16px; }
  .card { background:#111827; border:1px solid #26334d; border-radius:16px; padding:22px; max-width:380px; width:100%; }
  input { width:100%; box-sizing:border-box; padding:10px; border-radius:8px; border:1px solid #26334d; background:#0d1320; color:#fff; margin:10px 0; font-size:15px; }
  button { width:100%; padding:11px; border:none; border-radius:10px; background:#10b981; color:#fff; font-weight:700; font-size:14px; cursor:pointer; }
  p { color:#94a3b8; font-size:13px; }
</style>
</head>
<body>
  <div class="card">
    <h2 style="margin:0 0 6px 0;">Trade Bridge Host</h2>
    <p>MT5 / TradeBridge desktop is currently asleep on your PC. Enter your PIN to wake MT5 &amp; open the terminal.</p>
    <input id="pin" type="password" placeholder="6-digit PIN" />
    <button onclick="wake()">Wake PC &amp; Launch MT5</button>
    <p id="msg"></p>
  </div>
  <script>
    async function wake() {
      const m = document.getElementById('msg');
      const pin = document.getElementById('pin').value.trim();
      m.textContent = 'Authenticating...';
      const ar = await fetch('/agent/auth', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin})});
      if (!ar.ok) { m.textContent = 'Wrong PIN or rate limited'; return; }
      const {token} = await ar.json();
      localStorage.setItem('trade_bridge_token', token);
      m.textContent = 'Launching MT5 & TradeBridge.bat...';
      const wr = await fetch('/agent/wake', {method:'POST', headers:{'X-Bridge-Token': token}});
      const w = await wr.json();
      if (w.ok) {
        const dest = location.pathname === '/alerts' ? '/alerts' : '/';
        location.href = dest + '?token=' + encodeURIComponent(token);
      }
      else { m.textContent = w.status_message || 'Failed to wake PC'; }
    }
  </script>
</body>
</html>"""


def create_agent_app(controller: Optional[PCHostController] = None) -> FastAPI:
    ctrl = controller or PCHostController()
    proxy_client = httpx.AsyncClient(
        timeout=httpx.Timeout(25.0, connect=4.0),
        limits=httpx.Limits(max_keepalive_connections=32, max_connections=64),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            await proxy_client.aclose()

    app = FastAPI(title="Trade Bridge PC Host & Cloudflare Gateway", version="2.0.0", lifespan=lifespan)
    failed_auth: dict[str, list[float]] = defaultdict(list)

    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _client_key(request: Request) -> str:
        return str(
            request.headers.get("cf-connecting-ip")
            or request.headers.get("x-forwarded-for")
            or (request.client.host if request.client else "unknown")
        )

    def verify_token(
        request: Request,
        x_bridge_token: Optional[str] = Header(default=None),
        token: Optional[str] = Query(default=None),
    ) -> AppSettings:
        s = ctrl.settings()
        client_host = request.client.host if request.client else "127.0.0.1"
        if _is_direct_local(request.headers, client_host):
            return s
        if not s.lan_enabled:
            raise HTTPException(status_code=403, detail="Remote access is disabled")
        supplied = x_bridge_token or token or ""
        if supplied not in (s.api_token, s.access_pin):
            raise HTTPException(status_code=401, detail="Invalid PIN or token")
        return s

    @app.get("/agent/ping")
    def agent_ping() -> dict[str, Any]:
        s = ctrl.settings()
        return {
            "ok": True,
            "service": "trade-bridge-host",
            "pc_name": socket.gethostname(),
            "lan_ip": get_lan_ip(),
            "remote_url": s.remote_url,
            "agent_port": s.agent_port,
            "bridge_port": s.port,
            "mt5_running": ctrl.is_mt5_running(),
            "bridge_running": ctrl.is_bridge_running(),
        }

    @app.post("/agent/auth")
    def agent_auth(request: Request, payload: dict[str, str]) -> dict[str, Any]:
        s = ctrl.settings()
        if not s.lan_enabled:
            raise HTTPException(status_code=403, detail="Remote access is disabled")

        key = _client_key(request)
        now = time.monotonic()
        recent = [ts for ts in failed_auth[key] if now - ts < 60.0]
        failed_auth[key] = recent
        if len(recent) >= 6:
            raise HTTPException(status_code=429, detail="Too many failed PIN attempts. Wait 60 seconds.")

        pin = payload.get("pin", "").strip()
        if pin not in (s.access_pin, s.api_token):
            failed_auth[key].append(now)
            raise HTTPException(status_code=401, detail="Wrong PIN")

        failed_auth.pop(key, None)
        return {
            "ok": True,
            "token": s.api_token,
            "bridge_port": s.port,
            "agent_port": s.agent_port,
            "lan_ip": get_lan_ip(),
            "remote_url": s.remote_url,
            "pc_name": socket.gethostname(),
        }

    @app.post("/agent/wake", dependencies=[Depends(verify_token)])
    def agent_wake() -> dict[str, Any]:
        return ctrl.wake_all()

    # ── WebSocket Reverse Proxy (/ws/stream -> 127.0.0.1:8765/ws/stream) ─────
    @app.websocket("/ws/stream")
    async def proxy_ws_stream(websocket: WebSocket, token: Optional[str] = Query(default=None)):
        s = ctrl.settings()
        if not _is_direct_local(websocket.headers, websocket.client.host if websocket.client else None):
            if not s.lan_enabled or (token or "") not in (s.api_token, s.access_pin):
                await websocket.close(code=4401)
                return

        if not ctrl.is_bridge_running():
            await websocket.close(code=1013)
            return

        await websocket.accept()
        q_str = f"?token={token}" if token else ""
        upstream_url = f"ws://127.0.0.1:{s.port}/ws/stream{q_str}"
        try:
            async with websockets.connect(
                upstream_url,
                additional_headers={"x-bridge-proxy": "1"},
                open_timeout=5,
                ping_interval=15,
                ping_timeout=15,
            ) as upstream:

                async def client_to_upstream() -> None:
                    try:
                        while True:
                            msg = await websocket.receive_text()
                            await upstream.send(msg)
                    except (WebSocketDisconnect, Exception):
                        pass

                async def upstream_to_client() -> None:
                    try:
                        async for msg in upstream:
                            if isinstance(msg, str):
                                await websocket.send_text(msg)
                            else:
                                await websocket.send_bytes(msg)
                    except (WebSocketDisconnect, Exception):
                        pass

                t_c2u = asyncio.create_task(client_to_upstream())
                t_u2c = asyncio.create_task(upstream_to_client())
                done, pending = await asyncio.wait(
                    [t_c2u, t_u2c],
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pending:
                    p.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
        except Exception:
            try:
                await websocket.close()
            except Exception:
                pass

    # ── HTTP Reverse Proxy (/, /assets/*, /api/* -> 127.0.0.1:8765) ──────────
    @app.api_route("/{full_path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def proxy_http(request: Request, full_path: str) -> Response:
        s = ctrl.settings()
        target_url = f"http://127.0.0.1:{s.port}/{full_path}"
        if request.url.query:
            target_url += f"?{request.url.query}"

        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in HOP_HEADERS and k.lower() != "accept-encoding"
        }
        headers["x-bridge-proxy"] = "1"
        body = await request.body()

        try:
            upstream_resp = await proxy_client.request(
                method=request.method,
                url=target_url,
                headers=headers,
                content=body,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            if full_path.startswith("api/"):
                return JSONResponse(
                    {"ok": False, "detail": "Trade Bridge is asleep on PC. Wake PC first."},
                    status_code=503,
                )
            return HTMLResponse(STANDBY_HTML, status_code=200)

        resp_headers = {
            k: v
            for k, v in upstream_resp.headers.items()
            if k.lower() not in HOP_HEADERS
        }
        return Response(
            content=upstream_resp.content,
            status_code=upstream_resp.status_code,
            headers=resp_headers,
            media_type=upstream_resp.headers.get("content-type"),
        )

    return app


class UdpDiscoveryResponder(threading.Thread):
    def __init__(self, ctrl: PCHostController) -> None:
        super().__init__(daemon=True, name="tb-udp-discovery")
        self.ctrl = ctrl
        self._stop_event = threading.Event()
        self._sock: Optional[socket.socket] = None

    def run(self) -> None:
        s = self.ctrl.settings()
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("0.0.0.0", s.discovery_port))
            sock.settimeout(1.0)
            self._sock = sock
            while not self._stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(1024)
                except socket.timeout:
                    continue
                except OSError:
                    break
                msg = data.decode("utf-8", errors="ignore").strip()
                if msg == "TRADE_BRIDGE_DISCOVER":
                    cur = self.ctrl.settings()
                    if not cur.lan_enabled:
                        continue
                    reply = json.dumps(
                        {
                            "service": "trade-bridge-host",
                            "pc_name": socket.gethostname(),
                            "ip": get_lan_ip(),
                            "remote_url": cur.remote_url,
                            "agent_port": cur.agent_port,
                            "bridge_port": cur.port,
                        }
                    ).encode("utf-8")
                    sock.sendto(reply, addr)
        except Exception:
            print(traceback.format_exc(), file=sys.stderr, flush=True)
        finally:
            if self._sock:
                try:
                    self._sock.close()
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass


class AgentServerThread(threading.Thread):
    def __init__(self, ctrl: PCHostController, host: str, port: int) -> None:
        super().__init__(daemon=True, name="tb-agent-http")
        self.ctrl = ctrl
        self.host = host
        self.port = port
        self.server: Optional[uvicorn.Server] = None

    def run(self) -> None:
        app = create_agent_app(self.ctrl)
        config = uvicorn.Config(
            app=app,
            host=self.host,
            port=self.port,
            log_level="warning",
            use_colors=False,
            log_config=None,
            timeout_graceful_shutdown=1,
        )
        self.server = uvicorn.Server(config)
        self.server.run()

    def stop(self) -> None:
        if self.server:
            self.server.should_exit = True


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Trade Bridge PC Host Wake & Cloudflare Gateway")
    parser.add_argument("--headless", action="store_true", help="Run without system tray icon")
    args = parser.parse_args()

    os.chdir(BASE_DIR)
    settings = load_settings()
    if _port_in_use(settings.agent_port):
        sys.exit(0)

    ctrl = PCHostController()
    udp = UdpDiscoveryResponder(ctrl)
    udp.start()

    http_thread = AgentServerThread(
        ctrl=ctrl,
        host=settings.host_bind if settings.lan_enabled else "127.0.0.1",
        port=settings.agent_port,
    )
    http_thread.start()

    if args.headless:
        try:
            while http_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            udp.stop()
            http_thread.stop()
        return

    from PyQt6 import QtCore, QtGui, QtWidgets

    qt_app = QtWidgets.QApplication(sys.argv)
    qt_app.setQuitOnLastWindowClosed(False)

    pm = QtGui.QPixmap(64, 64)
    pm.fill(QtGui.QColor("#090d16"))
    painter = QtGui.QPainter(pm)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setPen(QtGui.QPen(QtGui.QColor("#10b981"), 6))
    painter.drawPolyline(
        [
            QtCore.QPoint(12, 46),
            QtCore.QPoint(26, 28),
            QtCore.QPoint(36, 36),
            QtCore.QPoint(52, 16),
        ]
    )
    painter.setBrush(QtGui.QBrush(QtGui.QColor("#f5b041")))
    painter.setPen(QtGui.QPen(QtGui.QColor("#f5b041"), 1))
    painter.drawEllipse(QtCore.QPoint(52, 16), 5, 5)
    painter.end()

    tray = QtWidgets.QSystemTrayIcon(QtGui.QIcon(pm), qt_app)
    tray.setToolTip(f"Trade Bridge Host ({get_lan_ip()}:{settings.agent_port})")

    menu = QtWidgets.QMenu()
    wake_action = menu.addAction("Launch Trade Bridge + MT5 Now")
    wake_action.triggered.connect(lambda: threading.Thread(target=ctrl.wake_all, daemon=True).start())

    def show_info() -> None:
        cur = ctrl.settings()
        QtWidgets.QMessageBox.information(
            None,
            "Trade Bridge Android & Cloudflare Host",
            f"PC LAN IP: {get_lan_ip()}\n"
            f"Gateway / Wake Port: {cur.agent_port}\n"
            f"Desktop Bridge Port: {cur.port}\n"
            f"Cloudflare Domain: {cur.remote_url}\n"
            f"Pairing PIN: {cur.access_pin}\n\n"
            f"Cloudflare Tunnel Target: http://127.0.0.1:{cur.agent_port}\n"
            f"MT5 Path: {cur.mt5_path}",
        )

    info_action = menu.addAction("Show Pairing PIN, IP & Domain")
    info_action.triggered.connect(show_info)
    menu.addSeparator()

    def quit_agent() -> None:
        udp.stop()
        http_thread.stop()
        tray.hide()
        qt_app.quit()

    exit_action = menu.addAction("Exit Host Agent")
    exit_action.triggered.connect(quit_agent)

    tray.setContextMenu(menu)
    tray.show()
    qt_app.exec()


if __name__ == "__main__":
    main()
