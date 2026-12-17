from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import AppSettings, default_mt5_path, load_settings, normalize_mt5_path_for_storage, save_settings
from backend.models import PlaceOrderRequest, RiskPreviewRequest
from backend.mt5_gateway import MT5Gateway, _is_terminal_process_running
from backend.risk_math import calculate_partial_close_volume, resolve_cent_account, round_lot_down
from backend.server import create_app
from backend.service import TradeBridgeService
from backend.trailing_engine import TrailingEngine
from tests.fake_gateway import FakeGateway


def _make_service(tmp_path: Path, balance: float = 10000.0):
    settings = AppSettings()
    gateway = FakeGateway(balance=balance)
    trailing = TrailingEngine(db_path=tmp_path / "test_tb.db")
    svc = TradeBridgeService(
        settings=settings,
        gateway=gateway,
        trailing_engine=trailing,
        settings_path=tmp_path / "test_settings.json",
    )
    return svc, gateway, trailing


def test_lot_rounding_and_partial_close():
    assert round_lot_down(0.159, 0.01, 100.0, 0.01) == 0.15
    assert round_lot_down(0.004, 0.01, 100.0, 0.01) == 0.01
    assert round_lot_down(0.27, 0.05, 50.0, 0.05) == 0.25

    vol, err = calculate_partial_close_volume(0.10, 50, 0.01, 0.01)
    assert err is None and vol == 0.05

    vol, err = calculate_partial_close_volume(0.03, 50, 0.01, 0.01)
    assert err is None and vol == 0.02

    vol, err = calculate_partial_close_volume(0.02, 90, 0.01, 0.01)
    assert err is None and vol == 0.01

    vol, err = calculate_partial_close_volume(0.01, 50, 0.01, 0.01)
    assert vol == 0.0 and err is not None

    vol, err = calculate_partial_close_volume(0.01, 100, 0.01, 0.01)
    assert err is None and vol == 0.01


def test_autolot_and_risk_reward_math(tmp_path: Path):
    svc, gw, _ = _make_service(tmp_path, balance=10000.0)
    gw.set_price("XAUUSD", 2650.00, 2650.25)

    prev = svc.compute_risk_preview(
        RiskPreviewRequest(
            symbol="XAUUSD",
            side="buy",
            sl_price=2645.25,
            tp_price=2660.25,
            risk_mode="percent",
            risk_value=1.0,
            auto_lot=True,
        )
    )
    assert prev.sl_valid_for_buy is True
    assert prev.sl_valid_for_sell is False
    assert prev.recommended_lots == 0.20
    assert prev.effective_lots == 0.20
    assert prev.risk_usd == 100.0
    assert prev.reward_usd == 200.0
    assert prev.rr_ratio == 2.0

    gw.set_price("BTCUSD", 92500.00, 92518.00)
    btc_prev = svc.compute_risk_preview(
        RiskPreviewRequest(
            symbol="BTCUSD",
            side="buy",
            sl_price=92018.00,
            tp_price=94018.00,
            risk_mode="usd",
            risk_value=150.0,
            auto_lot=True,
        )
    )
    assert btc_prev.recommended_lots == 0.30
    assert btc_prev.risk_usd == 150.0
    assert btc_prev.rr_ratio == 3.0


def test_smart_flow_trailing_lifecycle_buy(tmp_path: Path):
    svc, gw, trailing = _make_service(tmp_path, balance=10000.0)
    bars_m5 = [
        {"time": i * 300, "open": 2650.0, "high": 2651.0, "low": 2649.0, "close": 2650.0}
        for i in range(30)
    ]
    gw.set_bars("XAUUSD", "M5", bars_m5)
    gw.set_bars(
        "XAUUSD",
        "M1",
        [
            {"time": i * 60, "open": 2650.0, "high": 2650.5, "low": 2649.5, "close": 2650.0}
            for i in range(30)
        ],
    )
    gw.set_price("XAUUSD", 2650.00, 2650.25)

    res = svc._place_order_sync(
        PlaceOrderRequest(
            slot_id="xau",
            symbol="XAUUSD",
            side="buy",
            volume=0.20,
            sl_price=2645.25,
            tp_price=2680.00,
            auto_lot=False,
            auto_trail=True,
        )
    )
    assert res["ok"] is True
    ticket = res["order"]

    gw.set_price("XAUUSD", 2652.25)
    snap = svc.tick_once()
    pos = snap["positions"][0]
    assert pos["trailing"]["phase"] == "ARMING"
    assert pos["sl"] == 2645.25

    gw.set_price("XAUUSD", 2654.50)
    snap = svc.tick_once()
    pos = snap["positions"][0]
    assert pos["trailing"]["phase"] == "BREAKEVEN"
    assert pos["sl"] >= 2650.25

    rising_bars = [
        {
            "time": i * 300,
            "open": 2656.0 + i * 0.2,
            "high": 2657.0 + i * 0.2,
            "low": 2655.0 + i * 0.2,
            "close": 2656.5 + i * 0.2,
        }
        for i in range(30)
    ]
    gw.set_bars("XAUUSD", "M5", rising_bars)
    gw.set_price("XAUUSD", 2664.25)
    state = trailing._get_state(ticket)
    state["last_modify_ts"] = 0.0
    trailing._upsert_state(state)

    snap = svc.tick_once()
    pos = snap["positions"][0]
    sl_after_surge = pos["sl"]
    assert pos["trailing"]["phase"] == "FLOW_TREND"
    assert sl_after_surge > 2655.0

    gw.set_price("XAUUSD", 2661.50)
    state = trailing._get_state(ticket)
    state["last_modify_ts"] = 0.0
    trailing._upsert_state(state)
    snap = svc.tick_once()
    assert snap["positions"][0]["sl"] >= sl_after_surge

    gw.set_price("XAUUSD", 2672.75)
    state = trailing._get_state(ticket)
    state["last_modify_ts"] = 0.0
    trailing._upsert_state(state)
    snap = svc.tick_once()
    pos = snap["positions"][0]
    assert pos["trailing"]["phase"] == "RUNNER"
    assert pos["sl"] > sl_after_surge

    reloaded = TrailingEngine(db_path=tmp_path / "test_tb.db")
    persisted = reloaded._get_state(ticket)
    assert persisted is not None and persisted["enabled"] == 1


def test_api_endpoints_and_order_lifecycle(tmp_path: Path):
    svc, gw, _ = _make_service(tmp_path, balance=10000.0)
    gw.set_price("XAUUSD", 2650.00, 2650.25)
    app = create_app(service=svc)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json() == {"ok": True}

        state_resp = client.get("/api/state")
        assert state_resp.status_code == 200
        state = state_resp.json()
        assert state["account"]["balance"] == 10000.0
        assert "simulation_mode" not in state["account"]
        assert "simulation_mode" not in state["ui_settings"]

        bad_sell = client.post(
            "/api/orders/market",
            json={
                "slot_id": "xau",
                "symbol": "XAUUSD",
                "side": "sell",
                "sl_price": 2640.0,
                "tp_price": 0.0,
                "volume": 0.1,
            },
        ).json()
        assert bad_sell["ok"] is False

        buy_res = client.post(
            "/api/orders/market",
            json={
                "slot_id": "xau",
                "symbol": "XAUUSD",
                "side": "buy",
                "sl_price": 2645.25,
                "tp_price": 2665.25,
                "risk_mode": "percent",
                "risk_value": 1.0,
                "auto_lot": True,
                "auto_trail": False,
            },
        ).json()
        assert buy_res["ok"] is True
        assert buy_res["volume"] == 0.20
        ticket = buy_res["order"]

        gw.set_price("XAUUSD", 2655.25)
        pc_res = client.post(
            "/api/positions/partial-close",
            json={"slot_id": "xau", "symbol": "XAUUSD", "tickets": [ticket], "percent": 50},
        ).json()
        assert pc_res["ok"] is True
        assert client.get("/api/state").json()["positions"][0]["volume"] == 0.10

        be_res = client.post(
            "/api/positions/breakeven",
            json={"slot_id": "xau", "symbol": "XAUUSD", "tickets": [ticket]},
        ).json()
        assert be_res["ok"] is True
        assert client.get("/api/state").json()["positions"][0]["sl"] >= 2650.25

        assert client.post(
            "/api/trailing/toggle",
            json={"slot_id": "xau", "tickets": [ticket], "enabled": True},
        ).json()["ok"] is True

        assert client.post(
            "/api/positions/modify",
            json={"tickets": [ticket], "tp": 2670.0},
        ).json()["ok"] is True
        assert client.get("/api/state").json()["positions"][0]["tp"] == 2670.0

        pair = client.get("/api/pairing").json()
        assert pair["qr_data_url"].startswith("data:image/png;base64,")

        assert client.post("/api/positions/close", json={"tickets": [ticket]}).json()["ok"] is True
        assert len(client.get("/api/state").json()["positions"]) == 0

    with TestClient(app, client=("192.168.1.42", 50000)) as remote_client:
        assert remote_client.get("/api/state").status_code == 401
        assert (
            remote_client.get(
                "/api/state", headers={"X-Bridge-Token": svc.settings.api_token}
            ).status_code
            == 200
        )


def test_sell_trailing_modes_and_ws_html(tmp_path: Path):
    svc, gw, trailing = _make_service(tmp_path, balance=10000.0)
    bars = [
        {"time": i * 300, "open": 92500.0, "high": 92550.0, "low": 92450.0, "close": 92500.0}
        for i in range(30)
    ]
    gw.set_bars("BTCUSD", "M5", bars)
    gw.set_bars(
        "BTCUSD",
        "M1",
        [
            {"time": i * 60, "open": 92500.0, "high": 92525.0, "low": 92475.0, "close": 92500.0}
            for i in range(30)
        ],
    )
    gw.set_price("BTCUSD", 92500.0, 92518.0)

    res = svc._place_order_sync(
        PlaceOrderRequest(
            slot_id="btc",
            symbol="BTCUSD",
            side="sell",
            volume=0.10,
            sl_price=93000.0,
            tp_price=89500.0,
            auto_lot=False,
            auto_trail=True,
        )
    )
    assert res["ok"] is True
    ticket = res["order"]

    gw.set_price("BTCUSD", 92032.0, 92050.0)
    snap = svc.tick_once()
    assert snap["positions"][0]["trailing"]["phase"] == "BREAKEVEN"
    sl_be = snap["positions"][0]["sl"]

    falling = [
        {
            "time": i * 300,
            "open": 92000.0 - i * 25,
            "high": 92050.0 - i * 25,
            "low": 91950.0 - i * 25,
            "close": 91980.0 - i * 25,
        }
        for i in range(30)
    ]
    gw.set_bars("BTCUSD", "M5", falling)
    gw.set_price("BTCUSD", 91182.0, 91200.0)
    state = trailing._get_state(ticket)
    state["last_modify_ts"] = 0.0
    trailing._upsert_state(state)

    snap = svc.tick_once()
    assert snap["positions"][0]["trailing"]["phase"] == "FLOW_TREND"
    sl_trend = snap["positions"][0]["sl"]
    assert sl_trend < sl_be

    svc._update_settings_sync(
        {"instruments": {"btc": {"trailing": {"mode": "swing_structure", "swing_lookback": 4}}}}
    )
    gw.set_price("BTCUSD", 91250.0, 91268.0)
    state = trailing._get_state(ticket)
    state["last_modify_ts"] = 0.0
    trailing._upsert_state(state)
    assert svc.tick_once()["positions"][0]["sl"] <= sl_trend

    svc._update_settings_sync(
        {
            "instruments": {
                "btc": {
                    "trailing": {
                        "mode": "classic_step",
                        "classic_start_points": 5000,
                        "classic_trail_points": 10000,
                        "classic_step_points": 500,
                    }
                }
            }
        }
    )
    gw.set_price("BTCUSD", 90800.0, 90818.0)
    state = trailing._get_state(ticket)
    state["last_modify_ts"] = 0.0
    trailing._upsert_state(state)
    snap = svc.tick_once()
    assert snap["positions"][0]["trailing"]["phase"] == "CLASSIC"
    assert snap["positions"][0]["sl"] <= 90920.0

    app = create_app(service=svc)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        html_resp = client.get("/")
        assert html_resp.status_code == 200
        assert "Trade Bridge" in html_resp.text
        with client.websocket_connect("/ws/stream") as ws:
            msg = ws.receive_json()
            assert "account" in msg
            assert len(msg["positions"]) == 1


def test_real_mt5_terminal_live_read_only(tmp_path: Path):
    """
    Verify live real-mode integration against bundled MT5 Desktop\\MetaTrader 5 Executer\\terminal64.exe
    (read-only checks: process matching, account info, symbol resolution, ATR, risk preview, FastAPI + WS).
    """
    mt5_exe = default_mt5_path()
    assert _is_terminal_process_running(r"Z:\NonExistent\terminal64.exe") is False

    gw = MT5Gateway(mt5_path=mt5_exe)
    acc = gw.connect(launch_if_needed=False)
    assert acc.terminal_path != ""

    if acc.connected:
        svc = TradeBridgeService(
            settings=AppSettings(mt5_path=mt5_exe),
            gateway=gw,
            trailing_engine=TrailingEngine(db_path=tmp_path / "live_ro.db"),
            settings_path=tmp_path / "live_ro_settings.json",
        )
        app = create_app(service=svc)
        with TestClient(app, client=("127.0.0.1", 50000)) as client:
            snap = client.get("/api/state").json()
            assert snap["account"]["connected"] is True
            assert snap["account"]["balance"] >= 0
            xau = snap["instruments"]["xau"]
            btc = snap["instruments"]["btc"]
            assert xau["resolved_symbol"] != ""
            assert btc["resolved_symbol"] != ""
            assert xau["spec"]["bid"] > 0
            assert btc["spec"]["bid"] > 0
            assert xau["spec"]["margin_per_lot"] > 0
            assert btc["spec"]["margin_per_lot"] > 0
            # Conversion-only BTCUSD should be excluded from tradeable matches
            assert all(m != "BTCUSD" for m in btc["available_matches"])

            prev = client.post(
                "/api/risk/preview",
                json={
                    "symbol": btc["resolved_symbol"],
                    "side": "buy",
                    "sl_price": btc["spec"]["bid"] - 500.0,
                    "tp_price": btc["spec"]["ask"] + 1000.0,
                    "risk_mode": "percent",
                    "risk_value": 1.0,
                    "auto_lot": True,
                },
            ).json()
            assert prev["effective_lots"] >= btc["spec"]["volume_min"]
            assert prev["rr_ratio"] > 0

            with client.websocket_connect("/ws/stream") as ws:
                ws_snap = ws.receive_json()
                assert ws_snap["account"]["login"] == snap["account"]["login"]
    else:
        gw.disconnect()


def test_price_alerts_and_cloudflare_proxy_security(tmp_path: Path):
    svc, gw, _ = _make_service(tmp_path, balance=10000.0)
    gw.set_price("XAUUSD", 2650.00, 2650.25)
    gw.set_price("BTCUSD", 92500.00, 92518.00)
    app = create_app(service=svc)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        # 1. Create an 'auto' alert above current XAU price (2655.00) and one below BTC price (92000.00)
        r1 = client.post(
            "/api/alerts",
            json={"symbol": "XAUUSD", "target_price": 2655.0, "condition": "auto", "note": "Breakout"},
        ).json()
        assert r1["ok"] is True
        assert r1["alert"]["condition"] == "above"
        a1 = r1["alert"]["id"]

        r2 = client.post(
            "/api/alerts",
            json={"symbol": "BTCUSD", "target_price": 92000.0, "condition": "auto", "repeat": True},
        ).json()
        assert r2["ok"] is True
        assert r2["alert"]["condition"] == "below"

        # Before crossing: 0 events
        assert len(client.get("/api/alerts").json()["events"]) == 0

        # Cross XAU >= 2655.00 -> fires alert_event and disables one-shot alert
        gw.set_price("XAUUSD", 2655.40, 2655.65)
        snap = svc.tick_once()
        assert len(snap["alert_events"]) == 1
        ev = snap["alert_events"][0]
        assert ev["symbol"] == "XAUUSD"
        assert ev["trigger_price"] == 2655.40
        assert ev["acknowledged"] is False
        assert snap["alerts"][1]["id"] == a1 or any(a["id"] == a1 and not a["enabled"] for a in snap["alerts"])

        # Acknowledge stops ringing state
        client.post(f"/api/alerts/events/{ev['id']}/ack")
        assert client.get("/api/alerts").json()["events"][0]["acknowledged"] is True

        # Cross BTC <= 92000.00 -> repeatable alert stays enabled
        gw.set_price("BTCUSD", 91950.0, 91968.0)
        snap2 = svc.tick_once()
        btc_alert = [a for a in snap2["alerts"] if a["symbol"] == "BTCUSD"][0]
        assert btc_alert["triggered_count"] == 1
        assert btc_alert["enabled"] is True

        # Toggle & delete
        assert client.post(f"/api/alerts/{a1}/toggle", json={"enabled": True}).json()["ok"] is True
        assert client.delete(f"/api/alerts/{a1}").json()["ok"] is True

        # Test Alert trigger endpoint
        test_ev = client.post("/api/alerts/test", json={"symbol": "XAUUSD"}).json()
        assert test_ev["ok"] is True
        assert test_ev["event"]["symbol"] == "XAUUSD"

        # 2. Cloudflare Proxy Security: even if client_host == 127.0.0.1, CF headers MUST require token!
        cf_unauth = client.get(
            "/api/state",
            headers={"CF-Connecting-IP": "203.0.113.99", "CF-Ray": "89abc"},
        )
        assert cf_unauth.status_code == 401

        proxy_unauth = client.get("/api/state", headers={"X-Bridge-Proxy": "1"})
        assert proxy_unauth.status_code == 401

        cf_auth = client.get(
            "/api/state",
            headers={
                "CF-Connecting-IP": "203.0.113.99",
                "X-Bridge-Token": svc.settings.api_token,
            },
        )
        assert cf_auth.status_code == 200

        # 3. Brute-force PIN lockout after 6 failed attempts
        for _ in range(6):
            r_bad = client.post(
                "/api/auth/verify",
                json={"pin": "000000"},
                headers={"CF-Connecting-IP": "198.51.100.44"},
            )
            assert r_bad.status_code == 401
        r_locked = client.post(
            "/api/auth/verify",
            json={"pin": svc.settings.access_pin},
            headers={"CF-Connecting-IP": "198.51.100.44"},
        )
        assert r_locked.status_code == 429


def test_cent_account_detection_and_dollar_conversion(tmp_path: Path):
    # 1. Auto-detection helper checks (without false-matching words like "Central")
    assert resolve_cent_account("UTC", "PXBTTrading-1", "auto") == (True, 100.0, "USD")
    assert resolve_cent_account("USC", "PrimeXBT-Real", "auto") == (True, 100.0, "USD")
    assert resolve_cent_account("EURC", "PrimeXBT-Real", "auto") == (True, 100.0, "EUR")
    assert resolve_cent_account("USD", "PrimeXBT-Cent01", "auto") == (True, 100.0, "USD")
    assert resolve_cent_account("USD", "Central-Broker", "auto") == (False, 1.0, "USD")
    assert resolve_cent_account("USD", "PrimeXBT-Real", "force_cent") == (True, 100.0, "USD")
    assert resolve_cent_account("USC", "PrimeXBT-Cent", "force_standard") == (False, 1.0, "USC")

    # 2. Simulate PrimeXBT Cent account: 10,000 USC (= $100 USD) & 1 oz Cent Gold contract
    settings = AppSettings()
    gw = FakeGateway(balance=10000.0, currency="USC", server="PrimeXBT-Cent01")
    gw._specs["XAUUSD.c"] = gw._specs.pop("XAUUSD").model_copy(
        update={
            "name": "XAUUSD.c",
            "contract_size": 1.0,
            "tick_value": 1.0,  # 1 cent (0.01 USD) per 0.01 price move on 1 cent-lot (= 1 oz)
            "tick_value_loss": 1.0,
        }
    )
    for tf in ("M1", "M5", "M15"):
        gw._bars[("XAUUSD.c", tf)] = gw._bars.pop(("XAUUSD", tf))
    gw.set_price("XAUUSD.c", 2650.00, 2650.25)

    trailing = TrailingEngine(db_path=tmp_path / "cent_tb.db")
    svc = TradeBridgeService(
        settings=settings,
        gateway=gw,
        trailing_engine=trailing,
        settings_path=tmp_path / "cent_settings.json",
    )

    # Snapshot displays Dollars ($) while MT5 holds 10,000 USC internally
    snap0 = svc.tick_once()
    assert snap0["account"]["is_cent_account"] is True
    assert snap0["account"]["cent_divisor"] == 100.0
    assert snap0["account"]["currency"] == "USC"
    assert snap0["account"]["display_currency"] == "USD"
    assert snap0["account"]["raw_balance"] == 10000.0
    assert snap0["account"]["balance"] == 100.00
    assert snap0["instruments"]["xau"]["resolved_symbol"] == "XAUUSD.c"

    # % Risk mode: 2% of $100 (= $2.00 / 200 USC), SL = $5.00 away -> 200 / 500 = 0.40 cent-lots
    prev_pct = svc.compute_risk_preview(
        RiskPreviewRequest(
            symbol="XAUUSD.c",
            side="buy",
            sl_price=2645.25,
            tp_price=2660.25,
            risk_mode="percent",
            risk_value=2.0,
            auto_lot=True,
        )
    )
    assert prev_pct.recommended_lots == 0.40
    assert prev_pct.risk_usd == 2.00
    assert prev_pct.reward_usd == 4.00
    assert prev_pct.rr_ratio == 2.00

    # Fixed $ Risk mode: user enters $5.00 USD -> backend computes against 500 USC -> 1.00 cent-lot
    res = svc._place_order_sync(
        PlaceOrderRequest(
            slot_id="xau",
            symbol="XAUUSD.c",
            side="buy",
            sl_price=2645.25,
            tp_price=2660.25,
            risk_mode="usd",
            risk_value=5.0,
            auto_lot=True,
        )
    )
    assert res["ok"] is True
    assert res["volume"] == 1.00
    assert res["risk_usd"] == 5.00

    # Move Gold +$3.00 above entry -> raw MT5 profit is +300 USC, snapshot shows +$3.00 USD
    gw.set_price("XAUUSD.c", 2653.25, 2653.50)
    snap1 = svc.tick_once()
    assert snap1["account"]["floating_profit"] == 3.00
    assert snap1["account"]["equity"] == 103.00
    assert snap1["positions"][0]["net_profit"] == 3.00
    assert snap1["positions"][0]["risk_usd"] == 5.00
    assert snap1["positions"][0]["reward_usd"] == 10.00
    assert snap1["positions"][0]["r_multiple"] == 0.6

    # Manual override to force_standard via /api/settings stops ÷100 scaling cleanly
    app = create_app(svc)
    with TestClient(app) as client:
        hdrs = {"X-Bridge-Token": svc.settings.api_token}
        r_upd = client.post("/api/settings", json={"cent_mode": "force_standard"}, headers=hdrs)
        assert r_upd.status_code == 200
        st_raw = client.get("/api/state", headers=hdrs).json()
        assert st_raw["account"]["is_cent_account"] is False
        assert st_raw["account"]["cent_divisor"] == 1.0
        assert st_raw["account"]["balance"] == 10000.0


def test_shared_alerts_watchlist_edit_and_sync(tmp_path: Path):
    svc, gw, _ = _make_service(tmp_path, balance=5000.0)
    # Add a third non-slot symbol (EURUSD) to test custom instrument watchlisting
    gw._specs["EURUSD"] = gw._specs["XAUUSD"].model_copy(
        update={
            "name": "EURUSD",
            "description": "Euro vs US Dollar",
            "digits": 5,
            "point": 0.00001,
            "spread_points": 12,
            "spread_price": 0.00012,
            "bid": 1.08500,
            "ask": 1.08512,
            "tick_size": 0.00001,
        }
    )
    gw._bars[("EURUSD", "M1")] = list(gw._bars[("XAUUSD", "M1")])
    gw._bars[("EURUSD", "M5")] = list(gw._bars[("XAUUSD", "M5")])
    gw._bars[("EURUSD", "M15")] = list(gw._bars[("XAUUSD", "M15")])

    app = create_app(svc)
    with TestClient(app) as client:
        hdrs = {"X-Bridge-Token": svc.settings.api_token}

        # 1. Watchlist add -> EURUSD live quotes stream in shared snapshot
        rw = client.post("/api/alerts/watchlist", json={"symbol": "EURUSD"}, headers=hdrs).json()
        assert rw["ok"] is True
        assert "EURUSD" in rw["watchlist"]

        st = client.get("/api/state", headers=hdrs).json()
        assert "EURUSD" in st["alert_watchlist"]
        assert "EURUSD" in st["watched_quotes"]
        assert st["watched_quotes"]["EURUSD"]["digits"] == 5
        assert st["watched_quotes"]["EURUSD"]["spread_points"] == 12

        # 2. Create alert in Standalone Alerts -> visible in Trade Bridge & vice versa
        cr = client.post(
            "/api/alerts",
            json={
                "symbol": "EURUSD",
                "target_price": 1.09000,
                "condition": "auto",
                "note": "Resistance zone",
                "repeat": False,
            },
            headers=hdrs,
        ).json()
        assert cr["ok"] is True
        al_id = cr["alert"]["id"]
        assert cr["alert"]["condition"] == "above"

        # 3. Edit alert in-place -> updates target, auto-recomputes condition if crossed below bid
        up = client.put(
            f"/api/alerts/{al_id}",
            json={
                "target_price": 1.08000,
                "condition": "auto",
                "note": "Support zone",
                "repeat": True,
            },
            headers=hdrs,
        ).json()
        assert up["ok"] is True
        assert up["alert"]["target_price"] == 1.08
        assert up["alert"]["condition"] == "below"
        assert up["alert"]["note"] == "Support zone"
        assert up["alert"]["repeat"] is True

        # Paused alert symbol still streams in watched_quotes
        client.post(f"/api/alerts/{al_id}/toggle", json={"enabled": False}, headers=hdrs)
        st_paused = client.get("/api/state", headers=hdrs).json()
        assert st_paused["alerts"][0]["enabled"] is False
        assert "EURUSD" in st_paused["watched_quotes"]

        # Re-enable, cross EURUSD <= 1.08000, then verify ack sync clears everywhere
        client.post(f"/api/alerts/{al_id}/toggle", json={"enabled": True}, headers=hdrs)
        gw.set_price("EURUSD", 1.07990, 1.08002)
        snap_hit = client.get("/api/state", headers=hdrs).json()
        ev = snap_hit["alert_events"][0]
        assert ev["symbol"] == "EURUSD"
        assert ev["acknowledged"] is False

        client.post(f"/api/alerts/events/{ev['id']}/ack", headers=hdrs)
        snap_acked = client.get("/api/state", headers=hdrs).json()
        assert snap_acked["alert_events"][0]["acknowledged"] is True

        # Remove watchlist symbol
        rm = client.delete("/api/alerts/watchlist/EURUSD", headers=hdrs).json()
        assert rm["ok"] is True
        assert "EURUSD" not in rm["watchlist"]


def test_mt5_path_portability_on_folder_move(tmp_path: Path):
    base_v1 = tmp_path / "location_a" / "Trade Bridge"
    exe_v1 = base_v1 / "MT5 Desktop" / "MetaTrader 5 Executer" / "terminal64.exe"
    exe_v1.parent.mkdir(parents=True, exist_ok=True)
    exe_v1.write_bytes(b"")

    settings_file = tmp_path / "settings.json"
    save_settings(AppSettings(mt5_path=str(exe_v1)), path=settings_file, base_dir=base_v1)

    # Stored on disk as a relative path so moving the entire folder resolves cleanly
    import json

    raw_saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert raw_saved["mt5_path"] == r"MT5 Desktop\MetaTrader 5 Executer\terminal64.exe"
    assert load_settings(path=settings_file, base_dir=base_v1).mt5_path == str(exe_v1.resolve())

    # Simulate moving the entire Trade Bridge folder to a brand new drive/directory
    base_v2 = tmp_path / "moved_drive" / "Trade Bridge"
    exe_v2 = base_v2 / "MT5 Desktop" / "MetaTrader 5 Executer" / "terminal64.exe"
    exe_v2.parent.mkdir(parents=True, exist_ok=True)
    exe_v2.write_bytes(b"")

    loaded_v2 = load_settings(path=settings_file, base_dir=base_v2)
    assert loaded_v2.mt5_path == str(exe_v2.resolve())

    # Legacy D:\ path automatically migrates to the bundled relative executable when missing
    legacy_file = tmp_path / "legacy_settings.json"
    legacy_file.write_text(json.dumps({"mt5_path": r"D:\MetaTrader 5 Executer\terminal64.exe"}), encoding="utf-8")
    migrated = load_settings(path=legacy_file, base_dir=base_v2)
    assert migrated.mt5_path == str(exe_v2.resolve())
    assert json.loads(legacy_file.read_text(encoding="utf-8"))["mt5_path"] == normalize_mt5_path_for_storage(
        str(exe_v2.resolve()), base_dir=base_v2
    )

