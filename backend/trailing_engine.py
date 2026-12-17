from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from backend.config import STATE_DB_PATH, AppSettings, TrailingConfig
from backend.gateway_base import RawPosition, TradingGateway
from backend.models import SymbolSpecModel, TrailingStatusModel
from backend.risk_math import compute_atr, compute_swing_extreme, round_price


class TrailingEngine:
    """
    Stateful Smart Trailing SL manager.
    Persists per-ticket initial SL, peak price, and trailing state in SQLite
    and executes adaptive Chandelier + Market Structure + Breakeven ratcheting.
    """

    def __init__(self, db_path: Path = STATE_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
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
                CREATE TABLE IF NOT EXISTS position_trail_state (
                    ticket INTEGER PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    slot_id TEXT NOT NULL DEFAULT '',
                    side TEXT NOT NULL,
                    open_price REAL NOT NULL,
                    initial_sl REAL NOT NULL DEFAULT 0.0,
                    initial_risk_dist REAL NOT NULL DEFAULT 0.0,
                    peak_price REAL NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    mode TEXT NOT NULL DEFAULT 'smart_flow',
                    phase TEXT NOT NULL DEFAULT 'OFF',
                    last_sl_sent REAL NOT NULL DEFAULT 0.0,
                    last_modify_ts REAL NOT NULL DEFAULT 0.0,
                    note TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trail_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    ticket INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    old_sl REAL NOT NULL,
                    new_sl REAL NOT NULL,
                    market_price REAL NOT NULL,
                    reason TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def _get_state(self, ticket: int) -> Optional[dict]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM position_trail_state WHERE ticket = ?", (ticket,)
            ).fetchone()
            return dict(row) if row else None

    def _upsert_state(self, state: dict) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO position_trail_state (
                    ticket, symbol, slot_id, side, open_price, initial_sl,
                    initial_risk_dist, peak_price, enabled, mode, phase,
                    last_sl_sent, last_modify_ts, note
                ) VALUES (
                    :ticket, :symbol, :slot_id, :side, :open_price, :initial_sl,
                    :initial_risk_dist, :peak_price, :enabled, :mode, :phase,
                    :last_sl_sent, :last_modify_ts, :note
                )
                ON CONFLICT(ticket) DO UPDATE SET
                    symbol = excluded.symbol,
                    slot_id = excluded.slot_id,
                    side = excluded.side,
                    open_price = excluded.open_price,
                    initial_sl = excluded.initial_sl,
                    initial_risk_dist = excluded.initial_risk_dist,
                    peak_price = excluded.peak_price,
                    enabled = excluded.enabled,
                    mode = excluded.mode,
                    phase = excluded.phase,
                    last_sl_sent = excluded.last_sl_sent,
                    last_modify_ts = excluded.last_modify_ts,
                    note = excluded.note
                """,
                state,
            )
            conn.commit()

    def _log_event(
        self,
        ticket: int,
        symbol: str,
        phase: str,
        old_sl: float,
        new_sl: float,
        market_price: float,
        reason: str,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trail_events (ts, ticket, symbol, phase, old_sl, new_sl, market_price, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (time.time(), ticket, symbol, phase, old_sl, new_sl, market_price, reason),
            )
            # Keep table bounded to last 500 events
            conn.execute(
                """
                DELETE FROM trail_events WHERE id NOT IN (
                    SELECT id FROM trail_events ORDER BY id DESC LIMIT 500
                )
                """
            )
            conn.commit()

    def get_recent_events(self, limit: int = 50) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trail_events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def set_enabled(
        self,
        ticket: int,
        enabled: bool,
        position: Optional[RawPosition] = None,
        slot_id: str = "",
        mode: str = "smart_flow",
    ) -> None:
        with self._lock:
            state = self._get_state(ticket)
            if state is None and position is not None:
                risk_dist = self._infer_initial_risk(position, fallback_atr=0.0, point=0.01)
                state = {
                    "ticket": position.ticket,
                    "symbol": position.symbol,
                    "slot_id": slot_id,
                    "side": position.side,
                    "open_price": position.open_price,
                    "initial_sl": position.sl,
                    "initial_risk_dist": risk_dist,
                    "peak_price": position.current_price,
                    "enabled": 1 if enabled else 0,
                    "mode": mode,
                    "phase": "ARMING" if enabled else "OFF",
                    "last_sl_sent": 0.0,
                    "last_modify_ts": 0.0,
                    "note": "Trailing enabled" if enabled else "Disabled",
                }
            elif state is not None:
                state["enabled"] = 1 if enabled else 0
                state["mode"] = mode
                if not enabled:
                    state["phase"] = "OFF"
                    state["note"] = "Disabled"
                elif state["phase"] == "OFF":
                    state["phase"] = "ARMING"
                    state["note"] = "Armed"
            if state is not None:
                self._upsert_state(state)

    def register_new_ticket(
        self,
        position: RawPosition,
        slot_id: str,
        enabled: bool,
        mode: str,
    ) -> None:
        with self._lock:
            risk_dist = self._infer_initial_risk(position, fallback_atr=0.0, point=0.01)
            self._upsert_state(
                {
                    "ticket": position.ticket,
                    "symbol": position.symbol,
                    "slot_id": slot_id,
                    "side": position.side,
                    "open_price": position.open_price,
                    "initial_sl": position.sl,
                    "initial_risk_dist": risk_dist,
                    "peak_price": position.current_price,
                    "enabled": 1 if enabled else 0,
                    "mode": mode,
                    "phase": "ARMING" if enabled else "OFF",
                    "last_sl_sent": 0.0,
                    "last_modify_ts": 0.0,
                    "note": "Auto-trail armed" if enabled else "",
                }
            )

    def _infer_initial_risk(self, pos: RawPosition, fallback_atr: float, point: float) -> float:
        if pos.sl > 0:
            if pos.side == "buy" and pos.sl < pos.open_price:
                return pos.open_price - pos.sl
            if pos.side == "sell" and pos.sl > pos.open_price:
                return pos.sl - pos.open_price
        if fallback_atr > 0:
            return fallback_atr * 1.5
        return max(point * 100.0, pos.open_price * 0.001)

    def compute_breakeven_price(
        self,
        pos: RawPosition,
        spec: SymbolSpecModel,
        cfg: TrailingConfig,
    ) -> float:
        spread_cushion = (spec.spread_price * 0.30) if cfg.be_include_spread else 0.0
        buffer = (cfg.be_buffer_points * spec.point) + spread_cushion
        if pos.side == "buy":
            return round_price(pos.open_price + buffer, spec.digits)
        return round_price(pos.open_price - buffer, spec.digits)

    def evaluate_all(
        self,
        gateway: TradingGateway,
        positions: list[RawPosition],
        slot_by_symbol: dict[str, str],
        specs: dict[str, SymbolSpecModel],
        settings: AppSettings,
    ) -> dict[int, TrailingStatusModel]:
        """
        Evaluate every open position once, update peak tracking, and execute
        ratchet-only SL modifications where appropriate.
        Returns map {ticket: TrailingStatusModel}.
        """
        statuses: dict[int, TrailingStatusModel] = {}
        active_tickets = {p.ticket for p in positions}

        # Clean closed tickets periodically (keep state DB tidy)
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT ticket FROM position_trail_state").fetchall()
            for r in rows:
                if r["ticket"] not in active_tickets:
                    conn.execute("DELETE FROM position_trail_state WHERE ticket = ?", (r["ticket"],))
            conn.commit()

        for pos in positions:
            slot_id = slot_by_symbol.get(pos.symbol, "")
            preset = settings.instruments.get(slot_id) if slot_id else None
            cfg = preset.trailing if preset else TrailingConfig()
            auto_new = preset.auto_trail_new_trades if preset else False
            spec = specs.get(pos.symbol) or gateway.get_symbol_spec(pos.symbol)
            if spec is None:
                continue

            bars_tf = gateway.get_rates(pos.symbol, cfg.timeframe, max(35, cfg.atr_period + cfg.swing_lookback + 5))
            bars_m1 = (
                bars_tf
                if cfg.timeframe == "M1"
                else gateway.get_rates(pos.symbol, "M1", max(30, cfg.atr_period + 5))
            )
            atr_tf = compute_atr(bars_tf, cfg.atr_period) or getattr(spec, f"atr_{cfg.timeframe.lower()}", 0.0)
            atr_m1 = compute_atr(bars_m1, cfg.atr_period) or spec.atr_m1
            effective_atr = atr_tf if atr_tf > 0 else max(atr_m1, spec.point * 50.0)

            status = self._evaluate_single(
                gateway=gateway,
                pos=pos,
                slot_id=slot_id,
                spec=spec,
                cfg=cfg,
                auto_new=auto_new,
                bars_tf=bars_tf,
                atr_tf=effective_atr,
                atr_m1=atr_m1 if atr_m1 > 0 else effective_atr * 0.5,
            )
            statuses[pos.ticket] = status

        return statuses

    def _evaluate_single(
        self,
        gateway: TradingGateway,
        pos: RawPosition,
        slot_id: str,
        spec: SymbolSpecModel,
        cfg: TrailingConfig,
        auto_new: bool,
        bars_tf: list[dict],
        atr_tf: float,
        atr_m1: float,
    ) -> TrailingStatusModel:
        with self._lock:
            state = self._get_state(pos.ticket)
            if state is None:
                risk_dist = self._infer_initial_risk(pos, atr_tf, spec.point)
                state = {
                    "ticket": pos.ticket,
                    "symbol": pos.symbol,
                    "slot_id": slot_id,
                    "side": pos.side,
                    "open_price": pos.open_price,
                    "initial_sl": pos.sl,
                    "initial_risk_dist": risk_dist,
                    "peak_price": pos.current_price,
                    "enabled": 1 if auto_new else 0,
                    "mode": cfg.mode,
                    "phase": "ARMING" if auto_new else "OFF",
                    "last_sl_sent": 0.0,
                    "last_modify_ts": 0.0,
                    "note": "Auto-trail armed" if auto_new else "",
                }
            else:
                state["slot_id"] = slot_id or state["slot_id"]
                # If trailing hasn't moved SL yet and user set/updated SL on loss side, sync 1R
                if state["last_sl_sent"] == 0.0 and pos.sl > 0:
                    if (pos.side == "buy" and pos.sl < pos.open_price) or (
                        pos.side == "sell" and pos.sl > pos.open_price
                    ):
                        state["initial_sl"] = pos.sl
                        state["initial_risk_dist"] = abs(pos.open_price - pos.sl)
                elif state["initial_risk_dist"] <= 0:
                    state["initial_risk_dist"] = self._infer_initial_risk(pos, atr_tf, spec.point)

            # Update favorable peak price
            if pos.side == "buy":
                peak = max(float(state["peak_price"]), pos.current_price, pos.open_price if pos.current_price > pos.open_price else float(state["peak_price"]))
                favorable_move = pos.current_price - pos.open_price
            else:
                peak = min(float(state["peak_price"]), pos.current_price, pos.open_price if pos.current_price < pos.open_price else float(state["peak_price"]))
                favorable_move = pos.open_price - pos.current_price

            state["peak_price"] = peak
            r_dist = max(float(state["initial_risk_dist"]), spec.point * 10.0)
            r_mult = round(favorable_move / r_dist, 2)

            if not state["enabled"]:
                state["phase"] = "OFF"
                self._upsert_state(state)
                return TrailingStatusModel(
                    ticket=pos.ticket,
                    enabled=False,
                    mode=cfg.mode,
                    phase="OFF",
                    progress_to_arm_pct=min(100.0, max(0.0, round((r_mult / cfg.arm_r) * 100.0, 1))) if cfg.arm_r > 0 else 0.0,
                    r_multiple=r_mult,
                    initial_sl=float(state["initial_sl"]),
                    initial_risk_dist=round(r_dist, spec.digits + 1),
                    peak_price=round_price(peak, spec.digits),
                    candidate_sl=0.0,
                    last_sl_sent=float(state["last_sl_sent"]),
                    note="",
                )

            # Determine target phase & candidate SL
            state["mode"] = cfg.mode
            be_price = self.compute_breakeven_price(pos, spec, cfg)
            arm_dist = max(cfg.arm_r * r_dist, atr_tf * 0.65)
            progress_pct = min(100.0, max(0.0, round((favorable_move / arm_dist) * 100.0, 1))) if arm_dist > 0 else 100.0

            candidate_sl = 0.0
            phase = "ARMING"
            note = f"Waiting for +{round(arm_dist, spec.digits)} ({progress_pct:.0f}%)"

            if cfg.mode == "classic_step":
                start_dist = cfg.classic_start_points * spec.point
                trail_dist = cfg.classic_trail_points * spec.point
                step_dist = max(spec.point, cfg.classic_step_points * spec.point)
                progress_pct = min(100.0, max(0.0, round((favorable_move / max(start_dist, spec.point)) * 100.0, 1)))
                if favorable_move >= start_dist:
                    phase = "CLASSIC"
                    raw_cand = (pos.current_price - trail_dist) if pos.side == "buy" else (pos.current_price + trail_dist)
                    candidate_sl = round_price(raw_cand, spec.digits)
                    min_step = step_dist
                    note = f"Classic trail ({cfg.classic_trail_points} pts)"
                else:
                    min_step = step_dist
                    note = f"Classic arming ({progress_pct:.0f}%)"
            elif favorable_move < arm_dist:
                phase = "ARMING"
                min_step = max(spec.point * 2.0, atr_m1 * cfg.min_step_atr)
            elif cfg.mode == "swing_structure":
                min_step = max(spec.point * 2.0, atr_m1 * cfg.min_step_atr)
                swing_ext = compute_swing_extreme(bars_tf, pos.side, cfg.swing_lookback, exclude_forming=True)
                cushion = cfg.swing_cushion_atr * atr_tf
                if swing_ext > 0:
                    struct_sl = (swing_ext - cushion) if pos.side == "buy" else (swing_ext + cushion)
                else:
                    struct_sl = be_price

                if pos.side == "buy":
                    candidate_sl = round_price(max(be_price, struct_sl), spec.digits)
                else:
                    candidate_sl = round_price(min(be_price, struct_sl), spec.digits)
                phase = "STRUCTURE" if candidate_sl != be_price else "BREAKEVEN"
                note = f"{cfg.timeframe} swing ({cfg.swing_lookback}b) + {cfg.swing_cushion_atr}×ATR"
            else:
                # Flagship "smart_flow": Adaptive Chandelier Exit + Structure Wick Cushion
                min_step = max(spec.point * 2.0, atr_m1 * cfg.min_step_atr)
                swing_ext = compute_swing_extreme(bars_tf, pos.side, cfg.swing_lookback, exclude_forming=True)
                cushion = cfg.swing_cushion_atr * atr_tf

                if r_mult < 1.0:
                    phase = "BREAKEVEN"
                    candidate_sl = be_price
                    note = "BE locked — letting move breathe"
                elif r_mult < 2.2:
                    phase = "FLOW_WIDE"
                    chand = (peak - cfg.atr_mult_early * atr_tf) if pos.side == "buy" else (peak + cfg.atr_mult_early * atr_tf)
                    max_lag = (peak - (cfg.atr_mult_early + 0.6) * atr_tf) if pos.side == "buy" else (peak + (cfg.atr_mult_early + 0.6) * atr_tf)
                    if swing_ext > 0:
                        struct_sl = (swing_ext - cushion) if pos.side == "buy" else (swing_ext + cushion)
                        if pos.side == "buy":
                            raw = max(be_price, min(chand, max(struct_sl, max_lag)))
                        else:
                            raw = min(be_price, max(chand, min(struct_sl, max_lag)))
                    else:
                        raw = max(be_price, chand) if pos.side == "buy" else min(be_price, chand)
                    candidate_sl = round_price(raw, spec.digits)
                    if candidate_sl == be_price:
                        phase = "BREAKEVEN"
                        note = "BE locked — awaiting structure advance"
                    else:
                        note = f"Smart Flow ({cfg.atr_mult_early}×ATR + structure)"
                elif r_mult < 4.0:
                    phase = "FLOW_TREND"
                    chand = (peak - cfg.atr_mult_mid * atr_tf) if pos.side == "buy" else (peak + cfg.atr_mult_mid * atr_tf)
                    max_lag = (peak - (cfg.atr_mult_mid + 0.4) * atr_tf) if pos.side == "buy" else (peak + (cfg.atr_mult_mid + 0.4) * atr_tf)
                    if swing_ext > 0:
                        struct_sl = (swing_ext - cushion * 0.8) if pos.side == "buy" else (swing_ext + cushion * 0.8)
                        if pos.side == "buy":
                            raw = max(be_price, min(chand, max(struct_sl, max_lag)))
                        else:
                            raw = min(be_price, max(chand, min(struct_sl, max_lag)))
                    else:
                        raw = max(be_price, chand) if pos.side == "buy" else min(be_price, chand)
                    candidate_sl = round_price(raw, spec.digits)
                    note = f"Trend Flow ({cfg.atr_mult_mid}×ATR)"
                else:
                    phase = "RUNNER"
                    runner_atr = min(atr_tf, atr_m1 * 1.45) if atr_m1 > 0 else atr_tf
                    chand = (peak - cfg.atr_mult_runner * runner_atr) if pos.side == "buy" else (peak + cfg.atr_mult_runner * runner_atr)
                    raw = max(be_price, chand) if pos.side == "buy" else min(be_price, chand)
                    candidate_sl = round_price(raw, spec.digits)
                    note = f"Runner Lock ({cfg.atr_mult_runner}×ATR)"

            # Apply candidate SL strictly subject to Ratchet-Only, Stops-Level, and Min-Step Hysteresis
            state["phase"] = phase
            now = time.monotonic()
            if candidate_sl > 0:
                min_stop_dist = max(spec.stops_level * spec.point, spec.point * 2.0)
                if pos.side == "buy":
                    max_allowed_sl = round_price(spec.bid - min_stop_dist, spec.digits)
                    candidate_sl = min(candidate_sl, max_allowed_sl)
                    improves = (pos.sl == 0.0) or (candidate_sl > pos.sl)
                    crossed_be = (pos.sl == 0.0 or pos.sl < pos.open_price) and (candidate_sl >= be_price)
                    delta = (candidate_sl - pos.sl) if pos.sl > 0 else 1e9
                    valid_side = candidate_sl < spec.bid - spec.point
                else:
                    min_allowed_sl = round_price(spec.ask + min_stop_dist, spec.digits)
                    candidate_sl = max(candidate_sl, min_allowed_sl)
                    improves = (pos.sl == 0.0) or (candidate_sl < pos.sl)
                    crossed_be = (pos.sl == 0.0 or pos.sl > pos.open_price) and (candidate_sl <= be_price)
                    delta = (pos.sl - candidate_sl) if pos.sl > 0 else 1e9
                    valid_side = candidate_sl > spec.ask + spec.point

                cooldown_ok = (now - float(state["last_modify_ts"])) >= cfg.cooldown_sec or crossed_be
                step_ok = crossed_be or (delta >= min_step)

                if improves and valid_side and step_ok and cooldown_ok:
                    res = gateway.modify_position(pos.ticket, sl=candidate_sl, tp=None)
                    state["last_modify_ts"] = now
                    if res.ok:
                        old_sl = pos.sl
                        pos.sl = candidate_sl
                        state["last_sl_sent"] = candidate_sl
                        note = f"SL -> {candidate_sl} ({phase})"
                        self._log_event(
                            ticket=pos.ticket,
                            symbol=pos.symbol,
                            phase=phase,
                            old_sl=old_sl,
                            new_sl=candidate_sl,
                            market_price=pos.current_price,
                            reason=note,
                        )
                    else:
                        note = f"Modify deferred: {res.message}"

            state["note"] = note
            self._upsert_state(state)

            return TrailingStatusModel(
                ticket=pos.ticket,
                enabled=True,
                mode=cfg.mode,
                phase=phase,
                progress_to_arm_pct=progress_pct,
                r_multiple=r_mult,
                initial_sl=float(state["initial_sl"]),
                initial_risk_dist=round(r_dist, spec.digits + 1),
                peak_price=round_price(peak, spec.digits),
                candidate_sl=candidate_sl,
                last_sl_sent=float(state["last_sl_sent"]),
                note=note,
            )
