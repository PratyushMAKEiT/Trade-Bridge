from __future__ import annotations

import asyncio
import copy
import threading
import time
from pathlib import Path
from typing import Any, Literal, Optional

from backend.alerts_engine import AlertsEngine
from backend.config import (
    SETTINGS_PATH,
    AppSettings,
    TrailingConfig,
    load_settings,
    resolve_mt5_path,
    save_settings,
)
from backend.gateway_base import OrderExecutionResult, RawPosition, TradingGateway
from backend.models import (
    AccountInfoModel,
    BreakevenRequest,
    CreateAlertRequest,
    ModifySlTpRequest,
    PartialCloseRequest,
    PendingOrderModel,
    PlaceOrderRequest,
    PositionModel,
    RiskPreviewRequest,
    RiskPreviewResponse,
    SymbolSpecModel,
    TrailingStatusModel,
    TrailingToggleRequest,
    UpdateAlertRequest,
)
from backend.mt5_gateway import MT5Gateway
from backend.risk_math import (
    calculate_partial_close_volume,
    fallback_profit,
    resolve_cent_account,
    round_lot_down,
    round_lot_nearest,
    round_price,
)
from backend.trailing_engine import TrailingEngine


class TradeBridgeService:
    def __init__(
        self,
        settings: Optional[AppSettings] = None,
        gateway: Optional[TradingGateway] = None,
        trailing_engine: Optional[TrailingEngine] = None,
        alerts_engine: Optional[AlertsEngine] = None,
        settings_path: Path = SETTINGS_PATH,
    ) -> None:
        self.settings_path = settings_path
        self.settings = settings or load_settings(settings_path)
        self.trailing = trailing_engine or TrailingEngine()
        self.alerts = alerts_engine or AlertsEngine(db_path=self.trailing.db_path)

        if gateway is not None:
            self.gateway = gateway
        else:
            self.gateway = MT5Gateway(
                mt5_path=self.settings.mt5_path,
                portable=self.settings.mt5_portable,
            )

        self._resolved_symbols: dict[str, str] = {}
        self._last_snapshot: dict[str, Any] = {}
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._running = False
        self._bg_task: Optional[asyncio.Task] = None
        self._wake_event: Optional[asyncio.Event] = None
        self._action_lock = asyncio.Lock()
        self._tick_lock = threading.Lock()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._wake_event = asyncio.Event()
        if self.settings.auto_launch_mt5:
            await asyncio.to_thread(self.gateway.connect, True)
        else:
            await asyncio.to_thread(self.gateway.connect, False)
        self._bg_task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        self._running = False
        if self._bg_task:
            self._bg_task.cancel()
            try:
                await self._bg_task
            except asyncio.CancelledError:
                pass
            self._bg_task = None
        await asyncio.to_thread(self.gateway.disconnect)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=4)
        self._subscribers.add(q)
        if self._last_snapshot:
            try:
                q.put_nowait(self._last_snapshot)
            except asyncio.QueueFull:
                pass
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, snapshot: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(snapshot)
            except asyncio.QueueFull:
                pass

    async def broadcast_now(self) -> dict[str, Any]:
        """Wake the background poll loop immediately without contending on HTTP handlers."""
        if self._wake_event is not None:
            self._wake_event.set()
            return self._last_snapshot
        snapshot = await asyncio.to_thread(self.tick_once)
        self._last_snapshot = snapshot
        self._broadcast(snapshot)
        return snapshot

    async def _poll_loop(self) -> None:
        while self._running:
            try:
                snapshot = await asyncio.to_thread(self.tick_once)
                self._last_snapshot = snapshot
                self._broadcast(snapshot)
            except Exception as exc:
                self._last_snapshot = {
                    "error": str(exc),
                    "server_time": time.time(),
                }
            if self._wake_event is not None:
                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=0.22)
                except asyncio.TimeoutError:
                    pass
                self._wake_event.clear()
            else:
                await asyncio.sleep(0.22)

    def _resolve_all_slots(self) -> tuple[dict[str, str], dict[str, str]]:
        """Returns (slot_to_symbol, symbol_to_slot)."""
        slot_to_sym: dict[str, str] = {}
        sym_to_slot: dict[str, str] = {}
        for slot_id, preset in self.settings.instruments.items():
            sym = self.gateway.resolve_symbol(preset.preferred_symbol, preset.search_aliases)
            if sym:
                slot_to_sym[slot_id] = sym
                sym_to_slot[sym] = slot_id
                self._resolved_symbols[slot_id] = sym
            elif slot_id in self._resolved_symbols:
                slot_to_sym[slot_id] = self._resolved_symbols[slot_id]
                sym_to_slot[self._resolved_symbols[slot_id]] = slot_id
        return slot_to_sym, sym_to_slot

    def _get_scaled_account(self) -> tuple[AccountInfoModel, AccountInfoModel]:
        """
        Return (raw_account, display_scaled_account).
        When the broker account is Cent-denominated (e.g. USC), raw_account holds
        native cent values for exact MT5 math while display_scaled_account holds
        major-unit Dollar ($) values divided by cent_divisor (100.0).
        """
        raw = self.gateway.get_account_info()
        is_cent, divisor, disp_cur = resolve_cent_account(
            raw_currency=raw.currency,
            server=raw.server,
            cent_mode=self.settings.cent_mode,
        )
        raw_filled = raw.model_copy(
            update={
                "display_currency": disp_cur,
                "is_cent_account": is_cent,
                "cent_divisor": divisor,
                "raw_balance": round(raw.balance, 2),
            }
        )
        if not is_cent or divisor <= 1.0:
            return raw_filled, raw_filled

        scaled = raw_filled.model_copy(
            update={
                "balance": round(raw.balance / divisor, 2),
                "equity": round(raw.equity / divisor, 2),
                "margin": round(raw.margin / divisor, 2),
                "margin_free": round(raw.margin_free / divisor, 2),
                "floating_profit": round(raw.floating_profit / divisor, 2),
                "today_realized_profit": round(raw.today_realized_profit / divisor, 2),
            }
        )
        return raw_filled, scaled

    def tick_once(self) -> dict[str, Any]:
        with self._tick_lock:
            return self._tick_once_unlocked()

    def _tick_once_unlocked(self) -> dict[str, Any]:
        _raw_account, account = self._get_scaled_account()
        cent_div = account.cent_divisor if account.cent_divisor > 0 else 1.0
        slot_to_sym, sym_to_slot = self._resolve_all_slots()

        specs: dict[str, SymbolSpecModel] = {}
        instrument_cards: dict[str, dict[str, Any]] = {}

        for slot_id, preset in self.settings.instruments.items():
            sym = slot_to_sym.get(slot_id, "")
            spec = self.gateway.get_symbol_spec(sym) if (sym and account.connected) else None
            if spec:
                specs[sym] = spec
            matches: list[str] = []
            if account.connected:
                seen_syms: set[str] = set()
                for alias in preset.search_aliases:
                    q = alias[:4] if len(alias) >= 4 else alias
                    for candidate in self.gateway.list_symbols(q, tradeable_only=True):
                        if candidate not in seen_syms:
                            seen_syms.add(candidate)
                            matches.append(candidate)
            instrument_cards[slot_id] = {
                "preset": preset.model_dump(),
                "resolved_symbol": sym,
                "available_matches": matches[:40],
                "spec": spec.model_dump() if spec else None,
            }

        raw_positions: list[RawPosition] = self.gateway.get_positions() if account.connected else []
        pending_orders: list[PendingOrderModel] = (
            self.gateway.get_pending_orders() if account.connected else []
        )

        # Sort newest opened first so "last opened" is always index 0
        raw_positions.sort(key=lambda p: (p.open_timestamp, p.ticket), reverse=True)

        trail_map: dict[int, TrailingStatusModel] = {}
        if account.connected and raw_positions:
            trail_map = self.trailing.evaluate_all(
                gateway=self.gateway,
                positions=raw_positions,
                slot_by_symbol=sym_to_slot,
                specs=specs,
                settings=self.settings,
            )

        positions_out: list[dict[str, Any]] = []
        for p in raw_positions:
            spec = specs.get(p.symbol) or self.gateway.get_symbol_spec(p.symbol)
            t_status = trail_map.get(p.ticket) or TrailingStatusModel(ticket=p.ticket)

            # Calculate live risk_usd, reward_usd, and R-multiple in raw MT5 currency first,
            # then scale monetary outputs cleanly by cent_div (100 for Cent -> $)
            risk_raw = 0.0
            reward_raw = 0.0
            if spec:
                if t_status.initial_risk_dist > 0:
                    risk_price_ref = (
                        p.open_price - t_status.initial_risk_dist
                        if p.side == "buy"
                        else p.open_price + t_status.initial_risk_dist
                    )
                    calc_r = self.gateway.calc_profit(p.side, p.symbol, p.volume, p.open_price, risk_price_ref)
                    if calc_r is not None:
                        risk_raw = abs(calc_r)
                    else:
                        risk_raw = abs(
                            fallback_profit(
                                p.side,
                                p.volume,
                                p.open_price,
                                risk_price_ref,
                                spec.tick_size,
                                spec.tick_value,
                                spec.contract_size,
                            )
                        )
                if p.tp > 0:
                    calc_tp = self.gateway.calc_profit(p.side, p.symbol, p.volume, p.open_price, p.tp)
                    if calc_tp is not None:
                        reward_raw = calc_tp
                    else:
                        reward_raw = fallback_profit(
                            p.side,
                            p.volume,
                            p.open_price,
                            p.tp,
                            spec.tick_size,
                            spec.tick_value,
                            spec.contract_size,
                        )

            net_profit_raw = p.profit + p.swap + p.commission
            r_mult = t_status.r_multiple
            if r_mult == 0.0 and risk_raw > 0:
                r_mult = round(net_profit_raw / risk_raw, 2)

            pos_model = PositionModel(
                ticket=p.ticket,
                symbol=p.symbol,
                slot_id=sym_to_slot.get(p.symbol),
                side=p.side,
                volume=p.volume,
                open_price=p.open_price,
                current_price=p.current_price,
                sl=p.sl,
                tp=p.tp,
                profit=round(p.profit / cent_div, 2),
                swap=round(p.swap / cent_div, 2),
                net_profit=round(net_profit_raw / cent_div, 2),
                commission=round(p.commission / cent_div, 2),
                magic=p.magic,
                comment=p.comment,
                open_time_iso=p.open_time_iso,
                open_timestamp=p.open_timestamp,
                r_multiple=r_mult,
                risk_usd=round(risk_raw / cent_div, 2),
                reward_usd=round(reward_raw / cent_div, 2),
                trailing=t_status,
            )
            positions_out.append(pos_model.model_dump())

        all_alerts = self.alerts.list_alerts()
        watchlist = self.alerts.list_watchlist()

        if account.connected:
            self.alerts.evaluate(self.gateway, specs)
            all_alerts = self.alerts.list_alerts()
            extra_syms = set(watchlist) | {a.symbol for a in all_alerts}
            for sym in extra_syms:
                if sym and sym not in specs:
                    try:
                        sp_extra = self.gateway.get_symbol_spec(sym)
                        if sp_extra:
                            specs[sym] = sp_extra
                    except Exception:
                        pass

        snapshot = {
            "account": account.model_dump(),
            "instruments": instrument_cards,
            "positions": positions_out,
            "pending_orders": [o.model_dump() for o in pending_orders],
            "trail_events": self.trailing.get_recent_events(30),
            "alerts": [a.model_dump() for a in all_alerts],
            "alert_events": [e.model_dump() for e in self.alerts.list_events(25)],
            "alert_watchlist": watchlist,
            "watched_quotes": {
                sym: {
                    "bid": sp.bid,
                    "ask": sp.ask,
                    "digits": sp.digits,
                    "spread_points": sp.spread_points,
                }
                for sym, sp in specs.items()
            },
            "ui_settings": {
                "layout_mode": self.settings.layout_mode,
                "cent_mode": self.settings.cent_mode,
                "confirm_orders": self.settings.confirm_orders,
                "require_sl": self.settings.require_sl,
                "mt5_path": self.settings.mt5_path,
                "deviation_points": self.settings.deviation_points,
                "magic_number": self.settings.magic_number,
                "lan_enabled": self.settings.lan_enabled,
                "port": self.settings.port,
                "remote_url": self.settings.remote_url,
            },
            "server_time": time.time(),
        }
        return snapshot

    def compute_risk_preview(self, req: RiskPreviewRequest) -> RiskPreviewResponse:
        raw_account, account = self._get_scaled_account()
        cent_div = account.cent_divisor if account.cent_divisor > 0 else 1.0
        spec = self.gateway.get_symbol_spec(req.symbol)
        if spec is None:
            return RiskPreviewResponse(
                symbol=req.symbol,
                entry_price=0.0,
                recommended_lots=req.volume or 0.01,
                effective_lots=req.volume or 0.01,
                risk_usd=0.0,
                risk_percent=0.0,
                reward_usd=0.0,
                rr_ratio=0.0,
                margin_required=0.0,
                sl_valid_for_buy=False,
                sl_valid_for_sell=False,
                tp_valid_for_buy=False,
                tp_valid_for_sell=False,
                warnings=[f"Symbol {req.symbol} unavailable"],
            )

        entry = spec.ask if req.side == "buy" else spec.bid
        min_dist = spec.stops_level * spec.point
        sl = req.sl_price
        tp = req.tp_price
        warnings: list[str] = []

        sl_valid_buy = (sl == 0.0) or (sl <= spec.bid - min_dist)
        sl_valid_sell = (sl == 0.0) or (sl >= spec.ask + min_dist)
        tp_valid_buy = (tp == 0.0) or (tp >= spec.bid + min_dist)
        tp_valid_sell = (tp == 0.0) or (tp <= spec.ask - min_dist)

        sl_valid = sl_valid_buy if req.side == "buy" else sl_valid_sell
        tp_valid = tp_valid_buy if req.side == "buy" else tp_valid_sell

        if sl > 0 and not sl_valid:
            warnings.append(
                f"SL {sl} invalid for {req.side.upper()} (Bid {spec.bid} / Ask {spec.ask})"
            )
        if tp > 0 and not tp_valid:
            warnings.append(
                f"TP {tp} invalid for {req.side.upper()} (Bid {spec.bid} / Ask {spec.ask})"
            )

        # Perform internal risk sizing in native MT5 currency units (e.g. USC cents)
        # while accepting fixed risk_mode=="usd" inputs in Dollars ($).
        risk_budget_raw = (
            raw_account.balance * (req.risk_value / 100.0)
            if req.risk_mode == "percent"
            else req.risk_value * cent_div
        )

        # Compute 1-lot loss for SL in native MT5 units
        loss_1lot_raw = 0.0
        if sl > 0 and sl_valid:
            calc = self.gateway.calc_profit(req.side, req.symbol, 1.0, entry, sl)
            if calc is not None:
                loss_1lot_raw = abs(calc)
            else:
                loss_1lot_raw = abs(
                    fallback_profit(
                        req.side,
                        1.0,
                        entry,
                        sl,
                        spec.tick_size,
                        spec.tick_value_loss or spec.tick_value,
                        spec.contract_size,
                    )
                )

        if loss_1lot_raw > 0 and risk_budget_raw > 0:
            raw_lots = risk_budget_raw / loss_1lot_raw
            recommended_lots = round_lot_down(
                raw_lots, spec.volume_min, spec.volume_max, spec.volume_step
            )
            if raw_lots < spec.volume_min:
                warnings.append(
                    f"Calculated lot ({raw_lots:.4f}) below min ({spec.volume_min}); clamped to {spec.volume_min}"
                )
        else:
            recommended_lots = round_lot_nearest(
                req.volume or spec.volume_min,
                spec.volume_min,
                spec.volume_max,
                spec.volume_step,
            )

        effective_lots = (
            recommended_lots
            if (req.auto_lot and sl > 0 and sl_valid and risk_budget_raw > 0)
            else round_lot_nearest(
                req.volume or spec.volume_min,
                spec.volume_min,
                spec.volume_max,
                spec.volume_step,
            )
        )

        actual_risk_raw = 0.0
        if sl > 0 and sl_valid:
            calc_e = self.gateway.calc_profit(req.side, req.symbol, effective_lots, entry, sl)
            if calc_e is not None:
                actual_risk_raw = abs(calc_e)
            else:
                actual_risk_raw = abs(
                    fallback_profit(
                        req.side,
                        effective_lots,
                        entry,
                        sl,
                        spec.tick_size,
                        spec.tick_value_loss or spec.tick_value,
                        spec.contract_size,
                    )
                )

        reward_raw = 0.0
        if tp > 0 and tp_valid:
            calc_tp = self.gateway.calc_profit(req.side, req.symbol, effective_lots, entry, tp)
            if calc_tp is not None:
                reward_raw = max(0.0, calc_tp)
            else:
                reward_raw = max(
                    0.0,
                    fallback_profit(
                        req.side,
                        effective_lots,
                        entry,
                        tp,
                        spec.tick_size,
                        spec.tick_value,
                        spec.contract_size,
                    ),
                )

        risk_pct = (actual_risk_raw / raw_account.balance * 100.0) if raw_account.balance > 0 else 0.0
        rr = (reward_raw / actual_risk_raw) if actual_risk_raw > 0 and reward_raw > 0 else 0.0
        margin_req_raw = self.gateway.calc_margin(req.side, req.symbol, effective_lots, entry) or 0.0

        return RiskPreviewResponse(
            symbol=req.symbol,
            entry_price=entry,
            recommended_lots=recommended_lots,
            effective_lots=effective_lots,
            risk_usd=round(actual_risk_raw / cent_div, 2),
            risk_percent=round(risk_pct, 2),
            reward_usd=round(reward_raw / cent_div, 2),
            rr_ratio=round(rr, 2),
            margin_required=round(margin_req_raw / cent_div, 2),
            sl_valid_for_buy=sl_valid_buy,
            sl_valid_for_sell=sl_valid_sell,
            tp_valid_for_buy=tp_valid_buy,
            tp_valid_for_sell=tp_valid_sell,
            warnings=warnings,
        )

    async def place_order(self, req: PlaceOrderRequest) -> dict[str, Any]:
        async with self._action_lock:
            return await asyncio.to_thread(self._place_order_sync, req)

    def _place_order_sync(self, req: PlaceOrderRequest) -> dict[str, Any]:
        preset = self.settings.instruments.get(req.slot_id)
        symbol = req.symbol or self._resolved_symbols.get(req.slot_id)
        if not symbol and preset:
            symbol = self.gateway.resolve_symbol(preset.preferred_symbol, preset.search_aliases)
        if not symbol:
            return {"ok": False, "message": f"No resolved MT5 symbol for slot '{req.slot_id}'"}

        spec = self.gateway.get_symbol_spec(symbol)
        if spec is None:
            return {"ok": False, "message": f"Cannot fetch symbol info for {symbol}"}

        if self.settings.require_sl and req.sl_price <= 0:
            return {"ok": False, "message": "Stop Loss price is required (Require SL is ON)."}

        min_dist = spec.stops_level * spec.point
        if req.sl_price > 0:
            if req.side == "buy" and req.sl_price > spec.bid - min_dist:
                return {
                    "ok": False,
                    "message": f"BUY blocked: SL ({req.sl_price}) must be below Bid ({spec.bid}).",
                }
            if req.side == "sell" and req.sl_price < spec.ask + min_dist:
                return {
                    "ok": False,
                    "message": f"SELL blocked: SL ({req.sl_price}) must be above Ask ({spec.ask}).",
                }
        if req.tp_price > 0:
            if req.side == "buy" and req.tp_price < spec.bid + min_dist:
                return {
                    "ok": False,
                    "message": f"BUY blocked: TP ({req.tp_price}) must be above Bid ({spec.bid}).",
                }
            if req.side == "sell" and req.tp_price > spec.ask - min_dist:
                return {
                    "ok": False,
                    "message": f"SELL blocked: TP ({req.tp_price}) must be below Ask ({spec.ask}).",
                }

        preview = self.compute_risk_preview(
            RiskPreviewRequest(
                symbol=symbol,
                side=req.side,
                volume=req.volume or (preset.default_lots if preset else spec.volume_min),
                sl_price=req.sl_price,
                tp_price=req.tp_price,
                risk_mode=req.risk_mode,
                risk_value=req.risk_value,
                auto_lot=req.auto_lot,
            )
        )
        volume = preview.effective_lots

        before_tickets = {p.ticket for p in self.gateway.get_positions(symbol)}
        res = self.gateway.send_market_order(
            symbol=symbol,
            side=req.side,
            volume=volume,
            sl=req.sl_price,
            tp=req.tp_price,
            deviation=self.settings.deviation_points,
            magic=self.settings.magic_number,
            comment=req.comment or "TradeBridge",
        )

        if res.ok:
            auto_trail = (
                req.auto_trail
                if req.auto_trail is not None
                else (preset.auto_trail_new_trades if preset else False)
            )
            after_positions = self.gateway.get_positions(symbol)
            new_positions = [p for p in after_positions if p.ticket not in before_tickets]
            if not new_positions and res.order:
                new_positions = [p for p in after_positions if p.ticket == res.order]
            mode = preset.trailing.mode if preset else "smart_flow"
            for p in new_positions:
                self.trailing.register_new_ticket(
                    position=p,
                    slot_id=req.slot_id,
                    enabled=bool(auto_trail),
                    mode=mode,
                )

        out = res.to_dict()
        out["symbol"] = symbol
        out["side"] = req.side
        out["volume"] = res.volume or volume
        out["risk_usd"] = preview.risk_usd
        out["rr_ratio"] = preview.rr_ratio
        return out

    def _target_positions(
        self, symbol: str, tickets: list[int]
    ) -> list[RawPosition]:
        all_pos = self.gateway.get_positions(symbol) if symbol else self.gateway.get_positions()
        all_pos.sort(key=lambda p: (p.open_timestamp, p.ticket), reverse=True)
        if tickets:
            wanted = set(tickets)
            return [p for p in all_pos if p.ticket in wanted]
        # Default to last opened position on the instrument
        return all_pos[:1]

    async def partial_close(self, req: PartialCloseRequest) -> dict[str, Any]:
        async with self._action_lock:
            return await asyncio.to_thread(self._partial_close_sync, req)

    def _partial_close_sync(self, req: PartialCloseRequest) -> dict[str, Any]:
        targets = self._target_positions(req.symbol, req.tickets)
        if not targets:
            return {"ok": False, "message": f"No open positions found on {req.symbol}"}
        spec = self.gateway.get_symbol_spec(req.symbol)
        if not spec:
            return {"ok": False, "message": f"Symbol spec unavailable for {req.symbol}"}

        results: list[dict[str, Any]] = []
        any_ok = False
        errors: list[str] = []
        for p in targets:
            close_vol, err = calculate_partial_close_volume(
                p.volume, req.percent, spec.volume_min, spec.volume_step
            )
            if err:
                errors.append(f"#{p.ticket}: {err}")
                continue
            res = self.gateway.close_position(
                ticket=p.ticket,
                volume=close_vol,
                deviation=self.settings.deviation_points,
                comment=f"TB Partial {int(req.percent)}%",
            )
            if res.ok:
                any_ok = True
            else:
                errors.append(f"#{p.ticket}: {res.message}")
            results.append({"ticket": p.ticket, "closed_volume": close_vol, **res.to_dict()})

        msg = (
            f"Closed {int(req.percent)}% on {len([r for r in results if r['ok']])} position(s)"
            if any_ok
            else "; ".join(errors) or "Partial close failed"
        )
        if any_ok and errors:
            msg += f" (Skipped: {'; '.join(errors)})"
        return {"ok": any_ok, "message": msg, "results": results}

    async def move_to_breakeven(self, req: BreakevenRequest) -> dict[str, Any]:
        async with self._action_lock:
            return await asyncio.to_thread(self._breakeven_sync, req)

    def _breakeven_sync(self, req: BreakevenRequest) -> dict[str, Any]:
        targets = self._target_positions(req.symbol, req.tickets)
        if not targets:
            return {"ok": False, "message": f"No open positions on {req.symbol}"}
        spec = self.gateway.get_symbol_spec(req.symbol)
        if not spec:
            return {"ok": False, "message": f"Symbol spec unavailable for {req.symbol}"}

        preset = self.settings.instruments.get(req.slot_id)
        cfg = copy.deepcopy(preset.trailing) if preset else TrailingConfig()
        if req.extra_buffer_points is not None:
            cfg.be_buffer_points = req.extra_buffer_points

        min_dist = max(spec.stops_level * spec.point, spec.point * 2.0)
        moved = 0
        messages: list[str] = []
        for p in targets:
            be_price = self.trailing.compute_breakeven_price(p, spec, cfg)
            if p.side == "buy":
                if p.sl >= be_price and p.sl > 0:
                    messages.append(f"#{p.ticket} already at/above BE ({p.sl})")
                    continue
                if spec.bid - min_dist < be_price:
                    messages.append(
                        f"#{p.ticket} not far enough in profit (Bid {spec.bid} vs BE {be_price})"
                    )
                    continue
            else:
                if p.sl <= be_price and p.sl > 0:
                    messages.append(f"#{p.ticket} already at/below BE ({p.sl})")
                    continue
                if spec.ask + min_dist > be_price:
                    messages.append(
                        f"#{p.ticket} not far enough in profit (Ask {spec.ask} vs BE {be_price})"
                    )
                    continue

            res = self.gateway.modify_position(p.ticket, sl=be_price, tp=None)
            if res.ok:
                moved += 1
                messages.append(f"#{p.ticket} SL -> BE ({be_price})")
            else:
                messages.append(f"#{p.ticket}: {res.message}")

        return {
            "ok": moved > 0,
            "moved": moved,
            "message": "; ".join(messages) if messages else "Nothing moved",
        }

    async def modify_sl_tp(self, req: ModifySlTpRequest) -> dict[str, Any]:
        async with self._action_lock:
            return await asyncio.to_thread(self._modify_sl_tp_sync, req)

    def _modify_sl_tp_sync(self, req: ModifySlTpRequest) -> dict[str, Any]:
        if not req.tickets:
            return {"ok": False, "message": "No ticket selected"}
        ok_count = 0
        msgs: list[str] = []
        for t in req.tickets:
            res = self.gateway.modify_position(t, sl=req.sl, tp=req.tp)
            if res.ok:
                ok_count += 1
                msgs.append(f"#{t} updated")
            else:
                msgs.append(f"#{t}: {res.message}")
        return {"ok": ok_count > 0, "message": "; ".join(msgs)}

    async def close_tickets(self, tickets: list[int], symbol: str = "") -> dict[str, Any]:
        async with self._action_lock:
            return await asyncio.to_thread(self._close_tickets_sync, tickets, symbol)

    def _close_tickets_sync(self, tickets: list[int], symbol: str = "") -> dict[str, Any]:
        if not tickets:
            positions = self.gateway.get_positions(symbol)
            tickets = [p.ticket for p in positions]
        if not tickets:
            return {"ok": False, "message": "No open positions to close"}
        closed = 0
        msgs: list[str] = []
        for t in tickets:
            res = self.gateway.close_position(t, volume=None, deviation=self.settings.deviation_points)
            if res.ok:
                closed += 1
            else:
                msgs.append(f"#{t}: {res.message}")
        return {
            "ok": closed > 0,
            "closed": closed,
            "message": f"Closed {closed} position(s)" if closed else "; ".join(msgs),
        }

    async def toggle_trailing(self, req: TrailingToggleRequest) -> dict[str, Any]:
        async with self._action_lock:
            return await asyncio.to_thread(self._toggle_trailing_sync, req)

    def _toggle_trailing_sync(self, req: TrailingToggleRequest) -> dict[str, Any]:
        preset = self.settings.instruments.get(req.slot_id)
        sym = self._resolved_symbols.get(req.slot_id, "")
        targets = self._target_positions(sym, req.tickets)
        if not targets:
            return {"ok": False, "message": "No open positions to attach trailing SL"}
        mode = preset.trailing.mode if preset else "smart_flow"
        for p in targets:
            self.trailing.set_enabled(
                ticket=p.ticket,
                enabled=req.enabled,
                position=p,
                slot_id=req.slot_id,
                mode=mode,
            )
        state_word = "ON" if req.enabled else "OFF"
        return {
            "ok": True,
            "message": f"Auto Smart Trailing {state_word} for {len(targets)} trade(s)",
        }

    async def update_settings(self, patch: dict[str, Any]) -> AppSettings:
        async with self._action_lock:
            return await asyncio.to_thread(self._update_settings_sync, patch)

    def _update_settings_sync(self, patch: dict[str, Any]) -> AppSettings:
        data = self.settings.model_dump()

        for key in (
            "mt5_path",
            "auto_launch_mt5",
            "mt5_portable",
            "deviation_points",
            "magic_number",
            "confirm_orders",
            "require_sl",
            "layout_mode",
            "cent_mode",
            "lan_enabled",
            "remote_url",
        ):
            if key in patch:
                if key == "mt5_path" and isinstance(patch[key], str):
                    data[key] = resolve_mt5_path(patch[key], allow_missing_external=True)
                else:
                    data[key] = patch[key]

        if "instruments" in patch and isinstance(patch["instruments"], dict):
            for slot_id, slot_patch in patch["instruments"].items():
                if slot_id in data["instruments"] and isinstance(slot_patch, dict):
                    for sk, sv in slot_patch.items():
                        if sk == "trailing" and isinstance(sv, dict):
                            data["instruments"][slot_id]["trailing"].update(sv)
                        else:
                            data["instruments"][slot_id][sk] = sv

        new_settings = AppSettings.model_validate(data)
        old_path = self.settings.mt5_path
        old_portable = self.settings.mt5_portable
        self.settings = new_settings
        save_settings(self.settings, path=self.settings_path)

        if self.settings.mt5_path != old_path or self.settings.mt5_portable != old_portable:
            if isinstance(self.gateway, MT5Gateway):
                self.gateway.update_path(self.settings.mt5_path, self.settings.mt5_portable)
                self._resolved_symbols.clear()
                self.gateway.connect(False)

        return self.settings

    def create_alert(self, req: CreateAlertRequest) -> dict[str, Any]:
        spec = self.gateway.get_symbol_spec(req.symbol)
        if spec is None:
            return {"ok": False, "message": f"Symbol '{req.symbol}' not found in MT5"}
        self.alerts.add_watchlist(spec.name)
        alert = self.alerts.create_alert(
            symbol=spec.name,
            target_price=req.target_price,
            condition=req.condition,
            current_bid=spec.bid,
            note=req.note,
            repeat=req.repeat,
            digits=spec.digits,
        )
        return {
            "ok": True,
            "message": f"Alert set: {alert.symbol} {alert.condition.upper()} {alert.target_price}",
            "alert": alert.model_dump(),
        }

    def update_alert(self, alert_id: int, req: UpdateAlertRequest) -> dict[str, Any]:
        existing = next((a for a in self.alerts.list_alerts() if a.id == alert_id), None)
        if existing is None:
            return {"ok": False, "message": "Alert not found"}
        spec = self.gateway.get_symbol_spec(existing.symbol)
        current_bid = spec.bid if spec else existing.last_price
        digits = spec.digits if spec else 2
        updated = self.alerts.update_alert(
            alert_id=alert_id,
            target_price=req.target_price,
            condition=req.condition,
            current_bid=current_bid,
            note=req.note,
            repeat=req.repeat,
            enabled=req.enabled,
            digits=digits,
        )
        if updated is None:
            return {"ok": False, "message": "Alert not found"}
        return {
            "ok": True,
            "message": f"Updated {updated.symbol} {updated.condition.upper()} {updated.target_price}",
            "alert": updated.model_dump(),
        }

    def add_watchlist_symbol(self, symbol: str) -> dict[str, Any]:
        spec = self.gateway.get_symbol_spec(symbol)
        if spec is None:
            return {"ok": False, "message": f"Symbol '{symbol}' not found in MT5"}
        wl = self.alerts.add_watchlist(spec.name)
        return {
            "ok": True,
            "symbol": spec.name,
            "watchlist": wl,
            "message": f"Added {spec.name} to watch instruments",
        }

    def remove_watchlist_symbol(self, symbol: str) -> dict[str, Any]:
        wl = self.alerts.remove_watchlist(symbol)
        return {"ok": True, "watchlist": wl, "message": f"Removed {symbol} from watchlist"}
