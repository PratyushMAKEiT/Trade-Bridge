from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Literal, Optional

from backend.config import STATE_DB_PATH
from backend.gateway_base import TradingGateway
from backend.models import AlertEventModel, PriceAlertModel, SymbolSpecModel
from backend.risk_math import round_price


class AlertsEngine:
    """
    Persistent price alerts store and real-time crossing evaluator.
    Supports any MT5 symbol (not just XAU/BTC) and tracks triggered events
    for ringing/popup notifications on both PC and Android.
    """

    def __init__(self, db_path: Path = STATE_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._live_prices: dict[int, float] = {}
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS price_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    condition TEXT NOT NULL,
                    target_price REAL NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    repeat INTEGER NOT NULL DEFAULT 0,
                    triggered_count INTEGER NOT NULL DEFAULT 0,
                    last_triggered_ts REAL NOT NULL DEFAULT 0.0,
                    last_price REAL NOT NULL DEFAULT 0.0,
                    created_ts REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alert_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    condition TEXT NOT NULL,
                    target_price REAL NOT NULL,
                    trigger_price REAL NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    ts REAL NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alert_watchlist (
                    symbol TEXT PRIMARY KEY,
                    added_ts REAL NOT NULL
                )
                """
            )
            conn.commit()

    def list_alerts(self) -> list[PriceAlertModel]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM price_alerts ORDER BY id DESC").fetchall()
            return [
                PriceAlertModel(
                    id=int(r["id"]),
                    symbol=str(r["symbol"]),
                    condition=str(r["condition"]),
                    target_price=float(r["target_price"]),
                    note=str(r["note"]),
                    enabled=bool(r["enabled"]),
                    repeat=bool(r["repeat"]),
                    triggered_count=int(r["triggered_count"]),
                    last_triggered_ts=float(r["last_triggered_ts"]),
                    last_price=self._live_prices.get(int(r["id"]), float(r["last_price"])),
                    created_ts=float(r["created_ts"]),
                )
                for r in rows
            ]

    def create_alert(
        self,
        symbol: str,
        target_price: float,
        condition: Literal["auto", "above", "below"] = "auto",
        current_bid: float = 0.0,
        note: str = "",
        repeat: bool = False,
        digits: int = 2,
    ) -> PriceAlertModel:
        resolved_cond = condition
        if resolved_cond == "auto":
            if current_bid > 0:
                resolved_cond = "above" if target_price >= current_bid else "below"
            else:
                resolved_cond = "above"

        rounded_target = round_price(target_price, digits)
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO price_alerts (
                    symbol, condition, target_price, note, enabled, repeat,
                    triggered_count, last_triggered_ts, last_price, created_ts
                ) VALUES (?, ?, ?, ?, 1, ?, 0, 0.0, ?, ?)
                """,
                (
                    symbol,
                    resolved_cond,
                    rounded_target,
                    note.strip(),
                    1 if repeat else 0,
                    current_bid,
                    now,
                ),
            )
            alert_id = int(cur.lastrowid)
            conn.commit()
            return PriceAlertModel(
                id=alert_id,
                symbol=symbol,
                condition=resolved_cond,
                target_price=rounded_target,
                note=note.strip(),
                enabled=True,
                repeat=repeat,
                triggered_count=0,
                last_triggered_ts=0.0,
                last_price=current_bid,
                created_ts=now,
            )

    def toggle_alert(self, alert_id: int, enabled: bool) -> bool:
        with self._lock, self._connect() as conn:
            self._live_prices.pop(alert_id, None)
            cur = conn.execute(
                "UPDATE price_alerts SET enabled = ?, last_price = 0.0 WHERE id = ?",
                (1 if enabled else 0, alert_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def update_alert(
        self,
        alert_id: int,
        target_price: Optional[float] = None,
        condition: Optional[Literal["auto", "above", "below"]] = None,
        current_bid: float = 0.0,
        note: Optional[str] = None,
        repeat: Optional[bool] = None,
        enabled: Optional[bool] = None,
        digits: int = 2,
    ) -> Optional[PriceAlertModel]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ?", (alert_id,)
            ).fetchone()
            if not row:
                return None

            new_target = (
                round_price(target_price, digits)
                if target_price is not None
                else float(row["target_price"])
            )
            req_cond = condition if condition is not None else str(row["condition"])
            if req_cond == "auto":
                if current_bid > 0:
                    new_cond = "above" if new_target >= current_bid else "below"
                else:
                    new_cond = "above"
            else:
                new_cond = req_cond

            new_note = note.strip() if note is not None else str(row["note"])
            new_repeat = bool(row["repeat"]) if repeat is None else bool(repeat)
            new_enabled = bool(row["enabled"]) if enabled is None else bool(enabled)

            conn.execute(
                """
                UPDATE price_alerts
                SET condition = ?, target_price = ?, note = ?, repeat = ?, enabled = ?
                WHERE id = ?
                """,
                (
                    new_cond,
                    new_target,
                    new_note,
                    1 if new_repeat else 0,
                    1 if new_enabled else 0,
                    alert_id,
                ),
            )
            conn.commit()
            return PriceAlertModel(
                id=int(row["id"]),
                symbol=str(row["symbol"]),
                condition=new_cond,
                target_price=new_target,
                note=new_note,
                enabled=new_enabled,
                repeat=new_repeat,
                triggered_count=int(row["triggered_count"]),
                last_triggered_ts=float(row["last_triggered_ts"]),
                last_price=float(row["last_price"]),
                created_ts=float(row["created_ts"]),
            )

    def delete_alert(self, alert_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM price_alerts WHERE id = ?", (alert_id,))
            conn.commit()
            return cur.rowcount > 0

    def list_watchlist(self) -> list[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT symbol FROM alert_watchlist ORDER BY added_ts ASC"
            ).fetchall()
            return [str(r["symbol"]) for r in rows]

    def add_watchlist(self, symbol: str) -> list[str]:
        sym = symbol.strip()
        if not sym:
            return self.list_watchlist()
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO alert_watchlist (symbol, added_ts) VALUES (?, ?)",
                (sym, now),
            )
            conn.commit()
        return self.list_watchlist()

    def remove_watchlist(self, symbol: str) -> list[str]:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM alert_watchlist WHERE symbol = ?", (symbol.strip(),))
            conn.commit()
        return self.list_watchlist()

    def list_events(self, limit: int = 30) -> list[AlertEventModel]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM alert_events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [
                AlertEventModel(
                    id=int(r["id"]),
                    alert_id=int(r["alert_id"]),
                    symbol=str(r["symbol"]),
                    condition=str(r["condition"]),
                    target_price=float(r["target_price"]),
                    trigger_price=float(r["trigger_price"]),
                    note=str(r["note"]),
                    ts=float(r["ts"]),
                    acknowledged=bool(r["acknowledged"]),
                )
                for r in rows
            ]

    def acknowledge_event(self, event_id: Optional[int] = None) -> None:
        with self._lock, self._connect() as conn:
            if event_id is None:
                conn.execute("UPDATE alert_events SET acknowledged = 1 WHERE acknowledged = 0")
            else:
                conn.execute(
                    "UPDATE alert_events SET acknowledged = 1 WHERE id = ?", (event_id,)
                )
            conn.commit()

    def trigger_test_event(self, symbol: str = "XAUUSDp", price: float = 0.0) -> AlertEventModel:
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO alert_events (
                    alert_id, symbol, condition, target_price, trigger_price, note, ts, acknowledged
                ) VALUES (0, ?, 'above', ?, ?, 'Test Price Alert Ring', ?, 0)
                """,
                (symbol, price, price, now),
            )
            ev_id = int(cur.lastrowid)
            conn.commit()
            return AlertEventModel(
                id=ev_id,
                alert_id=0,
                symbol=symbol,
                condition="above",
                target_price=price,
                trigger_price=price,
                note="Test Price Alert Ring",
                ts=now,
                acknowledged=False,
            )

    def evaluate(
        self,
        gateway: TradingGateway,
        specs_cache: dict[str, SymbolSpecModel],
    ) -> list[AlertEventModel]:
        alerts = self.list_alerts()
        now = time.time()
        fired: list[AlertEventModel] = []

        for al in alerts:
            if not al.enabled:
                continue
            spec = specs_cache.get(al.symbol)
            if spec is None:
                spec = gateway.get_symbol_spec(al.symbol)
                if spec is not None:
                    specs_cache[al.symbol] = spec
            if spec is None or spec.bid <= 0:
                continue

            cur_price = spec.bid
            hit = False
            if al.condition == "above":
                hit = cur_price >= al.target_price
            elif al.condition == "below":
                hit = cur_price <= al.target_price

            # Cooldown for repeatable alerts so a hover at target doesn't spam every 200ms
            cooldown_ok = (not al.repeat) or ((now - al.last_triggered_ts) >= 30.0)

            with self._lock:
                self._live_prices[al.id] = cur_price
                if hit and cooldown_ok:
                    with self._connect() as conn:
                        new_enabled = 1 if al.repeat else 0
                        conn.execute(
                            """
                            UPDATE price_alerts
                            SET enabled = ?, triggered_count = triggered_count + 1,
                                last_triggered_ts = ?, last_price = ?
                            WHERE id = ?
                            """,
                            (new_enabled, now, cur_price, al.id),
                        )
                        cur = conn.execute(
                            """
                            INSERT INTO alert_events (
                                alert_id, symbol, condition, target_price, trigger_price, note, ts, acknowledged
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                            """,
                            (al.id, al.symbol, al.condition, al.target_price, cur_price, al.note, now),
                        )
                        ev_id = int(cur.lastrowid)
                        conn.execute(
                            """
                            DELETE FROM alert_events WHERE id NOT IN (
                                SELECT id FROM alert_events ORDER BY id DESC LIMIT 200
                            )
                            """
                        )
                        conn.commit()
                    fired.append(
                        AlertEventModel(
                            id=ev_id,
                            alert_id=al.id,
                            symbol=al.symbol,
                            condition=al.condition,
                            target_price=al.target_price,
                            trigger_price=cur_price,
                            note=al.note,
                            ts=now,
                            acknowledged=False,
                        )
                    )

        return fired
