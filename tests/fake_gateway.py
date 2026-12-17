from __future__ import annotations

import datetime
import random
import threading
import time
from typing import Literal, Optional

from backend.gateway_base import OrderExecutionResult, RawPosition, TradingGateway
from backend.models import AccountInfoModel, PendingOrderModel, SymbolSpecModel
from backend.risk_math import compute_atr, fallback_profit, round_lot_nearest, round_price


class FakeGateway(TradingGateway):
    """Test-only in-memory broker stub used strictly by unit/API tests."""

    def __init__(
        self,
        balance: float = 10000.0,
        currency: str = "USD",
        server: str = "UnitTest-Broker",
    ) -> None:
        self._lock = threading.RLock()
        self.connected = True
        self.balance = balance
        self.currency = currency
        self.server = server
        self.today_realized_profit = 0.0
        self._next_ticket = 100001
        self._rng = random.Random(42)

        self._specs: dict[str, SymbolSpecModel] = {
            "XAUUSD": SymbolSpecModel(
                name="XAUUSD",
                description="Gold vs US Dollar",
                digits=2,
                point=0.01,
                spread_points=25,
                spread_price=0.25,
                bid=2650.00,
                ask=2650.25,
                tick_size=0.01,
                tick_value=1.0,
                tick_value_loss=1.0,
                contract_size=100.0,
                volume_min=0.01,
                volume_max=100.0,
                volume_step=0.01,
                stops_level=20,
                freeze_level=0,
                filling_mode=2,
                trade_mode=4,
            ),
            "BTCUSD": SymbolSpecModel(
                name="BTCUSD",
                description="Bitcoin vs US Dollar",
                digits=2,
                point=0.01,
                spread_points=1800,
                spread_price=18.00,
                bid=92500.00,
                ask=92518.00,
                tick_size=0.01,
                tick_value=0.01,
                tick_value_loss=0.01,
                contract_size=1.0,
                volume_min=0.01,
                volume_max=50.0,
                volume_step=0.01,
                stops_level=500,
                freeze_level=0,
                filling_mode=2,
                trade_mode=4,
            ),
        }

        self._bars: dict[tuple[str, str], list[dict]] = {
            ("XAUUSD", "M1"): self._seed_bars(2650.0, 0.9, 40, 60),
            ("XAUUSD", "M5"): self._seed_bars(2650.0, 2.2, 40, 300),
            ("XAUUSD", "M15"): self._seed_bars(2650.0, 3.8, 40, 900),
            ("BTCUSD", "M1"): self._seed_bars(92500.0, 55.0, 40, 60),
            ("BTCUSD", "M5"): self._seed_bars(92500.0, 140.0, 40, 300),
            ("BTCUSD", "M15"): self._seed_bars(92500.0, 240.0, 40, 900),
        }
        self._positions: dict[int, RawPosition] = {}
        self._pending: dict[int, PendingOrderModel] = {}

    def _seed_bars(self, center: float, range_amp: float, count: int, step_sec: int) -> list[dict]:
        now = int(time.time())
        bars: list[dict] = []
        price = center - range_amp * 2
        for i in range(count):
            t = now - (count - i) * step_sec
            delta = self._rng.uniform(-range_amp * 0.4, range_amp * 0.5)
            o = round(price, 2)
            c = round(price + delta, 2)
            h = round(max(o, c) + self._rng.uniform(0.1, range_amp * 0.6), 2)
            l = round(min(o, c) - self._rng.uniform(0.1, range_amp * 0.6), 2)
            bars.append({"time": t, "open": o, "high": h, "low": l, "close": c})
            price = c
        return bars

    def set_price(self, symbol: str, bid: float, ask: Optional[float] = None) -> None:
        with self._lock:
            spec = self._specs[symbol]
            spread = spec.spread_price if ask is None else max(0.0, ask - bid)
            spec.bid = round(bid, spec.digits)
            spec.ask = round(bid + spread, spec.digits) if ask is None else round(ask, spec.digits)
            spec.spread_price = round(spec.ask - spec.bid, spec.digits)
            spec.spread_points = int(round(spec.spread_price / spec.point))
            for tf in ("M1", "M5", "M15"):
                bars = self._bars.get((symbol, tf))
                if bars:
                    bars[-1]["close"] = spec.bid
                    bars[-1]["high"] = max(bars[-1]["high"], spec.bid)
                    bars[-1]["low"] = min(bars[-1]["low"], spec.bid)
            self._recalc_positions_locked()

    def set_bars(self, symbol: str, timeframe: str, bars: list[dict]) -> None:
        with self._lock:
            self._bars[(symbol, timeframe.upper())] = list(bars)

    def _recalc_positions_locked(self) -> None:
        to_close: list[tuple[int, float]] = []
        for ticket, p in self._positions.items():
            spec = self._specs[p.symbol]
            cur = spec.bid if p.side == "buy" else spec.ask
            p.current_price = cur
            p.profit = round(
                fallback_profit(
                    p.side, p.volume, p.open_price, cur, spec.tick_size, spec.tick_value, spec.contract_size
                ),
                2,
            )
            if p.sl > 0 and ((p.side == "buy" and cur <= p.sl) or (p.side == "sell" and cur >= p.sl)):
                to_close.append((ticket, p.sl))
            elif p.tp > 0 and ((p.side == "buy" and cur >= p.tp) or (p.side == "sell" and cur <= p.tp)):
                to_close.append((ticket, p.tp))
        for ticket, fill_price in to_close:
            p = self._positions.pop(ticket, None)
            if p:
                spec = self._specs[p.symbol]
                pnl = round(
                    fallback_profit(
                        p.side, p.volume, p.open_price, fill_price, spec.tick_size, spec.tick_value, spec.contract_size
                    ),
                    2,
                )
                self.balance = round(self.balance + pnl, 2)
                self.today_realized_profit = round(self.today_realized_profit + pnl, 2)

    def connect(self, launch_if_needed: bool = False) -> AccountInfoModel:
        self.connected = True
        return self.get_account_info()

    def disconnect(self) -> None:
        self.connected = False

    def get_account_info(self) -> AccountInfoModel:
        with self._lock:
            floating = round(sum(p.profit + p.swap for p in self._positions.values()), 2)
            used_margin = round(
                sum(
                    self.calc_margin(p.side, p.symbol, p.volume, p.open_price) or 0.0
                    for p in self._positions.values()
                ),
                2,
            )
            equity = round(self.balance + floating, 2)
            free = round(equity - used_margin, 2)
            mlevel = round((equity / used_margin) * 100.0, 2) if used_margin > 0 else 0.0
            return AccountInfoModel(
                connected=self.connected,
                terminal_running=self.connected,
                terminal_path=r"MT5 Desktop\MetaTrader 5 Executer\terminal64.exe",
                login=999001,
                server=self.server,
                name="Test",
                currency=self.currency,
                balance=self.balance,
                equity=equity,
                margin=used_margin,
                margin_free=free,
                margin_level=mlevel,
                floating_profit=floating,
                today_realized_profit=self.today_realized_profit,
                leverage=500,
                trade_mode=0,
                trade_allowed=True,
                algo_trading_enabled=True,
                status_message="Connected",
                ping_ms=0.2,
            )

    def list_symbols(self, search: str = "", tradeable_only: bool = False) -> list[str]:
        q = search.upper()
        return [s for s in sorted(self._specs.keys()) if not q or q in s]

    def resolve_symbol(self, preferred: str, aliases: list[str]) -> Optional[str]:
        if preferred and preferred in self._specs:
            return preferred
        for a in aliases:
            for s in self._specs:
                if a.upper() in s.upper():
                    return s
        return None

    def get_symbol_spec(self, symbol: str) -> Optional[SymbolSpecModel]:
        with self._lock:
            spec = self._specs.get(symbol)
            if not spec:
                return None
            copy = spec.model_copy()
            copy.margin_per_lot = round((spec.contract_size * (spec.ask or 1.0)) / 500.0, 2)
            copy.atr_m1 = round(compute_atr(self._bars[(symbol, "M1")], 14), spec.digits + 1)
            copy.atr_m5 = round(compute_atr(self._bars[(symbol, "M5")], 14), spec.digits + 1)
            copy.atr_m15 = round(compute_atr(self._bars[(symbol, "M15")], 14), spec.digits + 1)
            return copy

    def get_rates(self, symbol: str, timeframe: str, count: int = 60) -> list[dict]:
        with self._lock:
            return [dict(b) for b in self._bars.get((symbol, timeframe.upper()), [])[-count:]]

    def get_positions(self, symbol: str = "") -> list[RawPosition]:
        with self._lock:
            vals = list(self._positions.values())
            if symbol:
                vals = [p for p in vals if p.symbol == symbol]
            return [
                RawPosition(
                    ticket=p.ticket,
                    symbol=p.symbol,
                    side=p.side,
                    volume=p.volume,
                    open_price=p.open_price,
                    current_price=p.current_price,
                    sl=p.sl,
                    tp=p.tp,
                    profit=p.profit,
                    swap=p.swap,
                    commission=p.commission,
                    magic=p.magic,
                    comment=p.comment,
                    open_timestamp=p.open_timestamp,
                    open_time_iso=p.open_time_iso,
                )
                for p in vals
            ]

    def get_pending_orders(self, symbol: str = "") -> list[PendingOrderModel]:
        with self._lock:
            vals = list(self._pending.values())
            if symbol:
                vals = [o for o in vals if o.symbol == symbol]
            return vals

    def calc_profit(
        self,
        side: Literal["buy", "sell"],
        symbol: str,
        volume: float,
        price_open: float,
        price_close: float,
    ) -> Optional[float]:
        spec = self._specs.get(symbol)
        if not spec:
            return None
        return round(
            fallback_profit(
                side, volume, price_open, price_close, spec.tick_size, spec.tick_value, spec.contract_size
            ),
            2,
        )

    def calc_margin(
        self,
        side: Literal["buy", "sell"],
        symbol: str,
        volume: float,
        price: float,
    ) -> Optional[float]:
        spec = self._specs.get(symbol)
        if not spec:
            return None
        return round((volume * spec.contract_size * price) / 500.0, 2)

    def send_market_order(
        self,
        symbol: str,
        side: Literal["buy", "sell"],
        volume: float,
        sl: float = 0.0,
        tp: float = 0.0,
        deviation: int = 30,
        magic: int = 202601,
        comment: str = "TradeBridge",
    ) -> OrderExecutionResult:
        with self._lock:
            spec = self._specs.get(symbol)
            if not spec:
                return OrderExecutionResult(ok=False, retcode=10013, message=f"Unknown symbol {symbol}")
            vol = round_lot_nearest(volume, spec.volume_min, spec.volume_max, spec.volume_step)
            entry = spec.ask if side == "buy" else spec.bid
            min_dist = spec.stops_level * spec.point
            sl_r = round_price(sl, spec.digits) if sl > 0 else 0.0
            tp_r = round_price(tp, spec.digits) if tp > 0 else 0.0

            if sl_r > 0:
                if side == "buy" and sl_r > spec.bid - min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid SL for BUY")
                if side == "sell" and sl_r < spec.ask + min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid SL for SELL")
            if tp_r > 0:
                if side == "buy" and tp_r < spec.bid + min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid TP for BUY")
                if side == "sell" and tp_r > spec.ask - min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid TP for SELL")

            ticket = self._next_ticket
            self._next_ticket += 1
            now_ts = int(time.time())
            cur = spec.bid if side == "buy" else spec.ask
            pnl = round(
                fallback_profit(side, vol, entry, cur, spec.tick_size, spec.tick_value, spec.contract_size),
                2,
            )
            self._positions[ticket] = RawPosition(
                ticket=ticket,
                symbol=symbol,
                side=side,
                volume=vol,
                open_price=entry,
                current_price=cur,
                sl=sl_r,
                tp=tp_r,
                profit=pnl,
                swap=0.0,
                commission=0.0,
                magic=magic,
                comment=comment,
                open_timestamp=now_ts,
                open_time_iso=datetime.datetime.fromtimestamp(
                    now_ts, tz=datetime.timezone.utc
                ).isoformat(),
            )
            return OrderExecutionResult(
                ok=True,
                retcode=10009,
                message="Done",
                deal=ticket,
                order=ticket,
                volume=vol,
                price=entry,
            )

    def close_position(
        self,
        ticket: int,
        volume: Optional[float] = None,
        deviation: int = 30,
        comment: str = "TradeBridge Close",
    ) -> OrderExecutionResult:
        with self._lock:
            p = self._positions.get(ticket)
            if not p:
                return OrderExecutionResult(ok=False, retcode=10036, message=f"Position #{ticket} not found")
            spec = self._specs[p.symbol]
            close_vol = p.volume if volume is None else min(p.volume, volume)
            close_vol = round_lot_nearest(close_vol, spec.volume_min, p.volume, spec.volume_step)
            close_price = spec.bid if p.side == "buy" else spec.ask
            pnl = round(
                fallback_profit(
                    p.side, close_vol, p.open_price, close_price, spec.tick_size, spec.tick_value, spec.contract_size
                ),
                2,
            )
            self.balance = round(self.balance + pnl, 2)
            self.today_realized_profit = round(self.today_realized_profit + pnl, 2)
            rem = round(p.volume - close_vol, 8)
            if rem <= 1e-8:
                del self._positions[ticket]
            else:
                p.volume = round_lot_nearest(rem, spec.volume_min, p.volume, spec.volume_step)
                self._recalc_positions_locked()
            return OrderExecutionResult(
                ok=True,
                retcode=10009,
                message="Done",
                deal=ticket,
                order=ticket,
                volume=close_vol,
                price=close_price,
            )

    def modify_position(
        self,
        ticket: int,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
    ) -> OrderExecutionResult:
        with self._lock:
            p = self._positions.get(ticket)
            if not p:
                return OrderExecutionResult(ok=False, retcode=10036, message=f"Position #{ticket} not found")
            spec = self._specs[p.symbol]
            new_sl = p.sl if sl is None else (round_price(sl, spec.digits) if sl > 0 else 0.0)
            new_tp = p.tp if tp is None else (round_price(tp, spec.digits) if tp > 0 else 0.0)
            min_dist = spec.stops_level * spec.point
            if new_sl > 0:
                if p.side == "buy" and new_sl > spec.bid - min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid SL for BUY")
                if p.side == "sell" and new_sl < spec.ask + min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid SL for SELL")
            if new_tp > 0:
                if p.side == "buy" and new_tp < spec.bid + min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid TP for BUY")
                if p.side == "sell" and new_tp > spec.ask - min_dist:
                    return OrderExecutionResult(ok=False, retcode=10016, message="Invalid TP for SELL")

            if abs(new_sl - p.sl) < 1e-10 and abs(new_tp - p.tp) < 1e-10:
                return OrderExecutionResult(ok=True, retcode=10025, message="No changes")
            p.sl = new_sl
            p.tp = new_tp
            return OrderExecutionResult(ok=True, retcode=10009, message="Modified")

    def cancel_pending_order(self, ticket: int) -> OrderExecutionResult:
        with self._lock:
            if ticket in self._pending:
                del self._pending[ticket]
                return OrderExecutionResult(ok=True, retcode=10009, message="Canceled")
            return OrderExecutionResult(ok=False, retcode=10013, message="Order not found")
