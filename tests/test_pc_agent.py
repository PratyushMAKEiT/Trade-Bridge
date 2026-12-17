from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import AppSettings
from pc_agent import PCHostController, UdpDiscoveryResponder, create_agent_app


def test_pc_agent_ping_auth_and_wake(tmp_path: Path):
    settings = AppSettings(
        access_pin="123456",
        api_token="tok_secret_abc",
        port=18765,
        agent_port=18766,
        discovery_port=18767,
        lan_enabled=True,
    )
    ctrl = PCHostController(settings=settings)
    calls: list[str] = []

    ctrl.is_mt5_running = lambda: "mt5" in calls  # type: ignore[method-assign]
    ctrl.is_bridge_running = lambda: "bridge" in calls  # type: ignore[method-assign]

    def fake_launch_mt5() -> bool:
        calls.append("mt5")
        return True

    def fake_launch_bridge() -> bool:
        calls.append("bridge")
        return True

    ctrl.launch_mt5 = fake_launch_mt5  # type: ignore[method-assign]
    ctrl.launch_bridge_bat = fake_launch_bridge  # type: ignore[method-assign]

    app = create_agent_app(ctrl)
    with TestClient(app, client=("192.168.1.50", 51234)) as client:
        ping = client.get("/agent/ping").json()
        assert ping["ok"] is True
        assert ping["service"] == "trade-bridge-host"
        assert ping["bridge_port"] == 18765

        # Unauthorized wake blocked
        assert client.post("/agent/wake").status_code == 401

        # Wrong PIN rejected
        assert client.post("/agent/auth", json={"pin": "000000"}).status_code == 401

        # Correct PIN exchanges for long-lived token
        auth = client.post("/agent/auth", json={"pin": "123456"})
        assert auth.status_code == 200
        tok = auth.json()["token"]
        assert tok == "tok_secret_abc"

        # Wake launches both MT5 and TradeBridge.bat
        wake = client.post("/agent/wake", headers={"X-Bridge-Token": tok})
        assert wake.status_code == 200
        body = wake.json()
        assert body["ok"] is True
        assert body["mt5_launched"] is True
        assert body["bridge_launched"] is True
        assert body["mt5_running"] is True
        assert body["bridge_running"] is True

        # When bridge is asleep, / returns Standby HTML and /api/* returns 503
        calls.clear()
        standby_html = client.get("/")
        assert standby_html.status_code == 200
        assert "Wake PC" in standby_html.text

        api_sleep = client.get("/api/state")
        assert api_sleep.status_code == 503

        # Cloudflare proxied 127.0.0.1 request MUST still authenticate /agent/wake
        with TestClient(app, client=("127.0.0.1", 51234)) as cf_client:
            assert (
                cf_client.post("/agent/wake", headers={"CF-Connecting-IP": "203.0.113.8"}).status_code
                == 401
            )
            assert (
                cf_client.post(
                    "/agent/wake",
                    headers={"CF-Connecting-IP": "203.0.113.8", "X-Bridge-Token": tok},
                ).status_code
                == 200
            )


def test_udp_discovery_responder():
    # Pick ephemeral UDP port by binding first, then closing or retrying
    sock_probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock_probe.bind(("127.0.0.1", 0))
    free_port = sock_probe.getsockname()[1]
    sock_probe.close()

    settings = AppSettings(discovery_port=free_port, port=8765, agent_port=8766, lan_enabled=True)
    ctrl = PCHostController(settings=settings)
    responder = UdpDiscoveryResponder(ctrl)
    responder.start()
    time.sleep(0.15)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client_sock:
            client_sock.settimeout(2.0)
            client_sock.sendto(b"TRADE_BRIDGE_DISCOVER", ("127.0.0.1", free_port))
            data, _ = client_sock.recvfrom(1024)
            payload = json.loads(data.decode("utf-8"))
            assert payload["service"] == "trade-bridge-host"
            assert payload["agent_port"] == 8766
            assert payload["bridge_port"] == 8765
    finally:
        responder.stop()
