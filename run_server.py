from __future__ import annotations

import argparse
import uvicorn

from backend.config import load_settings
from backend.server import create_app
from backend.service import TradeBridgeService


def main() -> None:
    parser = argparse.ArgumentParser(description="Trade Bridge Backend Server")
    parser.add_argument("--launch-mt5", action="store_true", help="Auto-launch MT5 terminal on start")
    parser.add_argument("--host", default=None, help="Host bind address override")
    parser.add_argument("--port", type=int, default=None, help="Port override")
    args = parser.parse_args()

    settings = load_settings()
    if args.launch_mt5:
        settings.auto_launch_mt5 = True
    if args.port:
        settings.port = args.port

    host = args.host or (settings.host_bind if settings.lan_enabled else "127.0.0.1")
    svc = TradeBridgeService(settings=settings)
    app = create_app(service=svc)

    uvicorn.run(app, host=host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
