from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

# When launched via pythonw.exe on Windows, sys.stdout and sys.stderr are None.
# Uvicorn's logging formatter calls sys.stdout.isatty() and crashes unless streams exist.
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = DATA_DIR / "trade_bridge.log"


def _ensure_stdio() -> None:
    if sys.stdout is None or sys.stderr is None:
        # Keep log bounded on fresh start
        mode = "w" if (LOG_PATH.exists() and LOG_PATH.stat().st_size > 1_000_000) else "a"
        log_file = open(LOG_PATH, mode, encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


_ensure_stdio()

import uvicorn
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWebEngineWidgets import QWebEngineView

from backend.config import load_settings
from backend.server import create_app
from backend.service import TradeBridgeService


class EmbeddedServerThread(threading.Thread):
    def __init__(self, svc: TradeBridgeService, host: str, port: int) -> None:
        super().__init__(daemon=True, name="trade-bridge-uvicorn")
        self.svc = svc
        self.host = host
        self.port = port
        self.server: uvicorn.Server | None = None
        self.startup_error: str | None = None

    def run(self) -> None:
        try:
            app = create_app(service=self.svc)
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
        except Exception:
            self.startup_error = traceback.format_exc()
            print(self.startup_error, file=sys.stderr, flush=True)

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True


class TradeBridgeWindow(QtWidgets.QMainWindow):
    def __init__(
        self,
        url: str,
        server_thread: EmbeddedServerThread | None,
        mode: str = "bridge",
    ) -> None:
        super().__init__()
        self.url = url
        self.server_thread = server_thread
        self.always_on_top = False

        if mode == "alerts":
            self.setWindowTitle("Trade Alerts - Active Price Alerts")
            self.resize(520, 780)
        else:
            self.setWindowTitle("Trade Bridge - MT5 Executer")
            self.resize(1220, 860)
        self.setMinimumSize(410, 620)
        self.setStyleSheet("QMainWindow { background: #090d16; }")

        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Slim native desktop toolbar (Pin Always-on-Top, Snap Compact/Wide, Opacity, Browser)
        toolbar = QtWidgets.QFrame()
        toolbar.setStyleSheet(
            """
            QFrame {
                background: #0b101c;
                border-bottom: 1px solid #1e293b;
                padding: 2px 6px;
            }
            QPushButton {
                background: #161f32;
                color: #cbd5e1;
                border: 1px solid #26334d;
                border-radius: 5px;
                padding: 3px 9px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                border-color: #38bdf8;
                color: #ffffff;
            }
            QPushButton:checked {
                background: #0c4a6e;
                border-color: #38bdf8;
                color: #7dd3fc;
            }
            QLabel {
                color: #94a3b8;
                font-size: 11px;
                font-weight: 600;
            }
            """
        )
        tb_layout = QtWidgets.QHBoxLayout(toolbar)
        tb_layout.setContentsMargins(6, 3, 6, 3)
        tb_layout.setSpacing(6)

        self.pin_btn = QtWidgets.QPushButton("Pin On Top")
        self.pin_btn.setCheckable(True)
        self.pin_btn.clicked.connect(self.toggle_always_on_top)
        tb_layout.addWidget(self.pin_btn)

        if mode != "alerts":
            compact_btn = QtWidgets.QPushButton("Compact Snap")
            compact_btn.clicked.connect(lambda: self.resize(450, 880))
            tb_layout.addWidget(compact_btn)

            wide_btn = QtWidgets.QPushButton("Wide 2-Col")
            wide_btn.clicked.connect(lambda: self.resize(1220, 860))
            tb_layout.addWidget(wide_btn)

        tb_layout.addStretch()

        opacity_lbl = QtWidgets.QLabel("Opacity:")
        tb_layout.addWidget(opacity_lbl)

        opacity_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        opacity_slider.setRange(65, 100)
        opacity_slider.setValue(100)
        opacity_slider.setFixedWidth(90)
        opacity_slider.valueChanged.connect(lambda v: self.setWindowOpacity(v / 100.0))
        tb_layout.addWidget(opacity_slider)

        browser_btn = QtWidgets.QPushButton("Open in Browser")
        browser_btn.clicked.connect(lambda: webbrowser.open(self.url))
        tb_layout.addWidget(browser_btn)

        reload_btn = QtWidgets.QPushButton("Reload")
        reload_btn.clicked.connect(self.reload_page)
        tb_layout.addWidget(reload_btn)

        layout.addWidget(toolbar)

        self.web = QWebEngineView()
        self.web.page().setBackgroundColor(QtGui.QColor("#090d16"))
        self.web.load(QtCore.QUrl(self.url))
        layout.addWidget(self.web, 1)

        self.setCentralWidget(central)

    def reload_page(self) -> None:
        self.web.reload()

    def toggle_always_on_top(self, checked: bool) -> None:
        self.always_on_top = checked
        self.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, checked)
        self.show()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self.web.stop()
        self.web.setParent(None)
        self.web.deleteLater()
        if self.server_thread is not None:
            self.server_thread.stop()
        super().closeEvent(event)


def _health_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=0.8) as resp:
            return resp.status == 200
    except Exception:
        return False


def _find_free_port(preferred: int) -> int:
    for port in (preferred, *range(preferred + 1, preferred + 20)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return preferred


def _wait_for_server(
    url: str,
    server_thread: EmbeddedServerThread | None = None,
    timeout_sec: float = 20.0,
) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if server_thread is not None and server_thread.startup_error:
            return False
        if _health_ok(url):
            return True
        time.sleep(0.15)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Trade Bridge Desktop Application")
    parser.add_argument("--no-auto-launch", action="store_true", help="Do not auto-launch MT5 on startup")
    parser.add_argument(
        "--mode",
        choices=("bridge", "alerts"),
        default="bridge",
        help="Window view mode: full trading bridge or standalone price alerts",
    )
    args = parser.parse_args()

    os.chdir(BASE_DIR)
    qt_app = QtWidgets.QApplication(sys.argv)

    try:
        settings = load_settings()
        if args.no_auto_launch:
            settings.auto_launch_mt5 = False

        preferred_url = f"http://127.0.0.1:{settings.port}"
        server_thread: EmbeddedServerThread | None = None

        # If Trade Bridge server is already alive on preferred port, attach UI to it;
        # otherwise start our embedded server on preferred port (or next free port).
        if _health_ok(preferred_url):
            local_url = preferred_url
        else:
            port = _find_free_port(settings.port)
            host = settings.host_bind if settings.lan_enabled else "127.0.0.1"
            svc = TradeBridgeService(settings=settings)
            server_thread = EmbeddedServerThread(svc=svc, host=host, port=port)
            server_thread.start()
            local_url = f"http://127.0.0.1:{port}"
            if not _wait_for_server(local_url, server_thread=server_thread, timeout_sec=20.0):
                detail = server_thread.startup_error or f"Timed out waiting for {local_url}"
                QtWidgets.QMessageBox.critical(
                    None,
                    "Trade Bridge Startup Error",
                    f"Backend server failed to start.\n\nLog: {LOG_PATH}\n\n{detail[:900]}",
                )
                sys.exit(1)

        window_url = f"{local_url}/alerts" if args.mode == "alerts" else local_url
        win = TradeBridgeWindow(url=window_url, server_thread=server_thread, mode=args.mode)
        win.show()
        win.raise_()
        win.activateWindow()
        exit_code = qt_app.exec()
        if server_thread is not None:
            server_thread.stop()
        sys.exit(exit_code)
    except Exception:
        err = traceback.format_exc()
        print(err, file=sys.stderr, flush=True)
        QtWidgets.QMessageBox.critical(
            None,
            "Trade Bridge Error",
            f"Unexpected startup error.\n\nLog: {LOG_PATH}\n\n{err[:900]}",
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
