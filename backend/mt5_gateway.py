from __future__ import annotations

import concurrent.futures
import datetime
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Literal, Optional

import MetaTrader5 as mt5

from backend.gateway_base import OrderExecutionResult, RawPosition, TradingGateway
from backend.models import AccountInfoModel, PendingOrderModel, SymbolSpecModel
from backend.risk_math import compute_atr, round_lot_nearest, round_price

RETCODE_MESSAGES = {
    10004: "Requote",
    10006: "Request rejected",
    10007: "Request canceled by trader",
    10008: "Order placed",
    10009: "Done",
    10010: "Partially filled",
    10011: "Request processing error",
    10012: "Request timed out",
    10013: "Invalid request",
    10014: "Invalid volume",
    10015: "Invalid price",
    10016: "Invalid stops (check distance / stops_level)",
    10017: "Trade disabled",
    10018: "Market is closed",
    10019: "Not enough money / margin",
    10020: "Prices changed",
    10021: "No quotes to process request",
    10024: "Too frequent requests",
    10025: "No changes",
    10026: "Autotrading disabled by server",
    10027: "Autotrading disabled by client terminal",
    10028: "Request locked",
    10029: "Order or position frozen",
    10030: "Invalid order filling type",
    10031: "No connection with trade server",
    10032: "Allowed only for live accounts",
    10033: "Max pending orders reached",
    10034: "Max volume limit reached",
    10035: "Incorrect or prohibited order type",
    10036: "Position already closed",
}

TF_MAP = {
    "M1": mt5.TIMEFRAME_M1,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,
}

SUCCESS_RETCODES = {10008, 10009, 10010}


def _is_terminal_process_running(target_exe: str) -> bool:
    """Check if terminal64.exe at `target_exe` (or any terminal64.exe if path query restricted) is running."""
    norm_target = os.path.normcase(os.path.abspath(target_exe)) if target_exe else ""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        pids = (wintypes.DWORD * 4096)()
        needed = wintypes.DWORD()
        if psapi.EnumProcesses(ctypes.byref(pids), ctypes.sizeof(pids), ctypes.byref(needed)):
            count = needed.value // ctypes.sizeof(wintypes.DWORD)
            buf = ctypes.create_unicode_buffer(1024)
            saw_target_name = False
            for i in range(count):
                pid = pids[i]
                if not pid:
                    continue
                h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if not h:
                    continue
                try:
                    size = wintypes.DWORD(len(buf))
                    if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        exe_path = os.path.normcase(os.path.abspath(buf.value))
                        if norm_target and exe_path == norm_target:
                            return True
                        if os.path.basename(exe_path) == "terminal64.exe":
                            saw_target_name = True
                finally:
                    kernel32.CloseHandle(h)
            if norm_target:
                return False
            return saw_target_name
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq terminal64.exe", "/FO", "CSV", "/NH"],
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=3,
        )
        return "terminal64.exe" in out.lower()
    except Exception:
        return False


class MT5Gateway(TradingGateway):
    """
    Thread-safe wrapper over the official MetaTrader5 Python IPC API.
    All mt5.* C-API calls execute on one dedicated OS worker thread to prevent
    IPC/COM thread affinity issues and race conditions.
    """

    def __init__(self, mt5_path: str, portable: bool = False) -> None:
        self.mt5_path = mt5_path
        self.portable = portable
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="mt5-ipc"
        )
        self._initialized = False
        self._rates_cache: dict[tuple[str, str, int], tuple[float, list[dict]]] = {}
        self._symbols_cache: tuple[float, list[str]] = (0.0, [])
        self._today_pl_cache: tuple[float, float] = (0.0, 0.0)
        self._last_connect_attempt = 0.0
        self._last_error_msg = ""

    def update_path(self, mt5_path: str, portable: bool = False) -> None:
        if mt5_path != self.mt5_path or portable != self.portable:
            self.mt5_path = mt5_path
            self.portable = portable
            self.disconnect()

    def _run(self, fn: Callable[[], Any]) -> Any:
        return self._executor.submit(fn).result()

    def _ensure_init(self, launch_if_needed: bool = False) -> bool:
        if self._initialized:
            term = mt5.terminal_info()
            if term is not None:
                return True
            self._initialized = False

        now = time.monotonic()
        if not launch_if_needed and (now - self._last_connect_attempt) < 4.0:
            return False
        self._last_connect_attempt = now

        if not launch_if_needed and not _is_terminal_process_running(self.mt5_path):
            self._last_error_msg = (
                f"MT5 terminal not running ({self.mt5_path}). Click 'Launch MT5' or open terminal64.exe."
            )
            return False

        exe = Path(self.mt5_path)
        if not exe.exists():
            self._last_error_msg = f"MT5 executable not found at: {self.mt5_path}"
            return False

        kwargs: dict[str, Any] = {
            "path": str(exe),
            "timeout": 15000 if launch_if_needed else 1200,
        }
        if self.portable:
            kwargs["portable"] = True

        ok = mt5.initialize(**kwargs)
        if not ok:
            err = mt5.last_error()
            self._last_error_msg = f"MT5 initialize failed: {err}"
            self._initialized = False
            return False

        self._initialized = True
        self._last_error_msg = ""
        return True

    def connect(self, launch_if_needed: bool = False) -> AccountInfoModel:
        def _op() -> AccountInfoModel:
            self._ensure_init(launch_if_needed=launch_if_needed)
            return self._get_account_info_sync()

        return self._run(_op)

    def disconnect(self) -> None:
        def _op() -> None:
            if self._initialized:
                mt5.shutdown()
                self._initialized = False

        self._run(_op)

    def _get_today_realized_profit_sync(self) -> float:
        now_m = time.monotonic()
        if (now_m - self._today_pl_cache[0]) < 2.5:
            return self._today_pl_cache[1]
        now_dt = datetime.datetime.now()
        day_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        deals = mt5.history_deals_get(day_start, now_dt + datetime.timedelta(days=1))
        total = 0.0
        if deals:
            for d in deals:
                # type 0=buy, 1=sell; entry 0=in (fee/commission), 1=out, 2=inout, 3=out_by
                if d.type in (0, 1):
                    if d.entry in (1, 2, 3):
                        total += (
                            float(d.profit)
                            + float(d.swap)
                            + float(d.commission)
                            + float(getattr(d, "fee", 0.0))
                        )
                    elif d.entry == 0:
                        total += float(d.commission) + float(getattr(d, "fee", 0.0))
        total = round(total, 2)
        self._today_pl_cache = (now_m, total)
        return total

    def _get_account_info_sync(self) -> AccountInfoModel:
        running = _is_terminal_process_running(self.mt5_path)
        if not self._initialized:
            if running:
                self._ensure_init(launch_if_needed=False)
        if not self._initialized:
            return AccountInfoModel(
                connected=False,
                terminal_running=running,
                terminal_path=self.mt5_path,
                status_message=self._last_error_msg
                or ("MT5 process detected, attaching..." if running else "MT5 terminal is not running"),
            )

        t0 = time.perf_counter()
        term = mt5.terminal_info()
        acc = mt5.account_info()
        ping_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if term is None:
            self._initialized = False
            return AccountInfoModel(
                connected=False,
                terminal_running=_is_terminal_process_running(self.mt5_path),
                terminal_path=self.mt5_path,
                status_message="Lost IPC connection to MT5 terminal",
            )

        if acc is None:
            return AccountInfoModel(
                connected=False,
                terminal_running=True,
                terminal_path=getattr(term, "path", self.mt5_path),
                status_message="MT5 is open — log in to your broker account in MT5",
                ping_ms=ping_ms,
            )

        today_pl = self._get_today_realized_profit_sync()
        broker_connected = bool(term.connected)
        algo_ok = bool(term.trade_allowed) and not bool(getattr(term, "tradeapi_disabled", False))
        acc_trade_ok = bool(getattr(acc, "trade_allowed", True))

        if not broker_connected:
            msg = "Terminal open, waiting for broker server connection..."
        elif getattr(term, "tradeapi_disabled", False):
            msg = "External Python trading disabled in MT5 settings"
        elif not acc_trade_ok:
            msg = "Connected (Account trading disabled / investor password)"
        else:
            msg = f"Connected • {acc.server}"

        return AccountInfoModel(
            connected=broker_connected,
            terminal_running=True,
            terminal_path=os.path.join(term.path, "terminal64.exe") if getattr(term, "path", "") else self.mt5_path,
            login=int(acc.login),
            server=str(acc.server),
            name=str(acc.name),
            currency=str(acc.currency or "USD"),
            balance=round(float(acc.balance), 2),
            equity=round(float(acc.equity), 2),
            margin=round(float(acc.margin), 2),
            margin_free=round(float(acc.margin_free), 2),
            margin_level=round(float(acc.margin_level), 2),
            floating_profit=round(float(acc.profit), 2),
            today_realized_profit=today_pl,
            leverage=int(acc.leverage),
            trade_mode=int(acc.trade_mode),
            trade_allowed=acc_trade_ok and not bool(getattr(term, "tradeapi_disabled", False)),
            algo_trading_enabled=algo_ok,
            status_message=msg,
            ping_ms=ping_ms,
        )

    def get_account_info(self) -> AccountInfoModel:
        return self._run(self._get_account_info_sync)

    def _list_symbols_sync(self, search: str = "", tradeable_only: bool = False) -> list[str]:
        if not self._ensure_init(False):
            return []
        now_m = time.monotonic()
        if (now_m - self._symbols_cache[0]) > 15.0 or not self._symbols_cache[1]:
            syms = mt5.symbols_get()
            self._symbols_cache = (now_m, syms or [])
        syms = self._symbols_cache[1]
        q = search.upper() if search else ""
        names = [
            s.name
            for s in syms
            if (not tradeable_only or getattr(s, "trade_mode", 0) != mt5.SYMBOL_TRADE_MODE_DISABLED)
            and (not q or q in s.name.upper())
        ]
        return sorted(names)

    def list_symbols(self, search: str = "", tradeable_only: bool = False) -> list[str]:
        return self._run(lambda: self._list_symbols_sync(search, tradeable_only))

    def resolve_symbol(self, preferred: str, aliases: list[str]) -> Optional[str]:
        def _op() -> Optional[str]:
            if not self._ensure_init(False):
                return preferred or None
            all_syms = mt5.symbols_get()
            if not all_syms:
                return preferred or None
            by_upper = {s.name.upper(): s for s in all_syms}
            if preferred and preferred.upper() in by_upper:
                chosen = by_upper[preferred.upper()].name
                mt5.symbol_select(chosen, True)
                return chosen

            best_score = 10_000
            best_name: Optional[str] = None
            for idx, alias in enumerate(aliases):
                au = alias.upper()
                for s in all_syms:
                    su = s.name.upper()
                    if au not in su:
                        continue
                    # Prefer exact prefix, full trade mode, shorter suffix
                    score = idx * 100
                    if su == au:
                        score -= 50
                    elif su.startswith(au):
                        score -= 20
                    if getattr(s, "trade_mode", 0) != mt5.SYMBOL_TRADE_MODE_FULL:
                        score += 500
                    if getattr(s, "visible", False):
                        score -= 5
                    score += len(su)
                    if score < best_score:
                        best_score = score
                        best_name = s.name
            if best_name:
                mt5.symbol_select(best_name, True)
            return best_name

        return self._run(_op)

    def _get_rates_sync(self, symbol: str, timeframe: str, count: int = 60) -> list[dict]:
        if not symbol or not self._ensure_init(False):
            return []
        key = (symbol, timeframe.upper(), count)
        now_m = time.monotonic()
        cached = self._rates_cache.get(key)
        if cached and (now_m - cached[0]) < 1.5:
            return cached[1]
        tf = TF_MAP.get(timeframe.upper(), mt5.TIMEFRAME_M5)
        mt5.symbol_select(symbol, True)
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None:
            return []
        bars = [
            {
                "time": int(r[0]),
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
            }
            for r in rates
        ]
        self._rates_cache[key] = (now_m, bars)
        return bars

    def get_rates(self, symbol: str, timeframe: str, count: int = 60) -> list[dict]:
        return self._run(lambda: self._get_rates_sync(symbol, timeframe, count))

    def get_symbol_spec(self, symbol: str) -> Optional[SymbolSpecModel]:
        def _op() -> Optional[SymbolSpecModel]:
            if not symbol or not self._ensure_init(False):
                return None
            mt5.symbol_select(symbol, True)
            info = mt5.symbol_info(symbol)
            if info is None:
                return None
            tick = mt5.symbol_info_tick(symbol)
            bid = float(tick.bid) if tick and tick.bid else float(info.bid)
            ask = float(tick.ask) if tick and tick.ask else float(info.ask)
            point = float(info.point) if info.point else 0.01
            digits = int(info.digits)
            spread_price = round(max(0.0, ask - bid), digits)
            spread_points = int(round(spread_price / point)) if point > 0 else int(info.spread)

            atr_m1 = compute_atr(self._get_rates_sync(symbol, "M1", 30), 14)
            atr_m5 = compute_atr(self._get_rates_sync(symbol, "M5", 30), 14)
            atr_m15 = compute_atr(self._get_rates_sync(symbol, "M15", 30), 14)
            margin_1lot = mt5.order_calc_margin(mt5.ORDER_TYPE_BUY, symbol, 1.0, ask or bid)

            return SymbolSpecModel(
                name=info.name,
                description=str(getattr(info, "description", "")),
                digits=digits,
                point=point,
                spread_points=spread_points,
                spread_price=spread_price,
                bid=bid,
                ask=ask,
                tick_size=float(info.trade_tick_size) if info.trade_tick_size else point,
                tick_value=float(info.trade_tick_value) if info.trade_tick_value else 1.0,
                tick_value_loss=float(getattr(info, "trade_tick_value_loss", info.trade_tick_value)) or float(info.trade_tick_value or 1.0),
                contract_size=float(info.trade_contract_size) if info.trade_contract_size else 1.0,
                volume_min=float(info.volume_min),
                volume_max=float(info.volume_max),
                volume_step=float(info.volume_step),
                stops_level=int(info.trade_stops_level),
                freeze_level=int(getattr(info, "trade_freeze_level", 0)),
                filling_mode=int(info.filling_mode),
                trade_mode=int(info.trade_mode),
                margin_per_lot=round(float(margin_1lot), 2) if margin_1lot is not None else 0.0,
                atr_m1=round(atr_m1, digits + 1),
                atr_m5=round(atr_m5, digits + 1),
                atr_m15=round(atr_m15, digits + 1),
            )

        return self._run(_op)

    def get_positions(self, symbol: str = "") -> list[RawPosition]:
        def _op() -> list[RawPosition]:
            if not self._ensure_init(False):
                return []
            positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
            if not positions:
                return []
            out: list[RawPosition] = []
            for p in positions:
                ts = int(p.time)
                iso = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).isoformat()
                out.append(
                    RawPosition(
                        ticket=int(p.ticket),
                        symbol=str(p.symbol),
                        side="buy" if p.type == mt5.POSITION_TYPE_BUY else "sell",
                        volume=float(p.volume),
                        open_price=float(p.price_open),
                        current_price=float(p.price_current),
                        sl=float(p.sl),
                        tp=float(p.tp),
                        profit=float(p.profit),
                        swap=float(p.swap),
                        commission=0.0,
                        magic=int(p.magic),
                        comment=str(p.comment or ""),
                        open_timestamp=ts,
                        open_time_iso=iso,
                    )
                )
            return out

        return self._run(_op)

    def get_pending_orders(self, symbol: str = "") -> list[PendingOrderModel]:
        def _op() -> list[PendingOrderModel]:
            if not self._ensure_init(False):
                return []
            orders = mt5.orders_get(symbol=symbol) if symbol else mt5.orders_get()
            if not orders:
                return []
            type_names = {
                mt5.ORDER_TYPE_BUY_LIMIT: "buy_limit",
                mt5.ORDER_TYPE_SELL_LIMIT: "sell_limit",
                mt5.ORDER_TYPE_BUY_STOP: "buy_stop",
                mt5.ORDER_TYPE_SELL_STOP: "sell_stop",
                mt5.ORDER_TYPE_BUY_STOP_LIMIT: "buy_stop_limit",
                mt5.ORDER_TYPE_SELL_STOP_LIMIT: "sell_stop_limit",
            }
            out: list[PendingOrderModel] = []
            for o in orders:
                ts = int(o.time_setup)
                out.append(
                    PendingOrderModel(
                        ticket=int(o.ticket),
                        symbol=str(o.symbol),
                        order_type=type_names.get(o.type, str(o.type)),
                        volume=float(o.volume_initial),
                        price=float(o.price_open),
                        sl=float(o.sl),
                        tp=float(o.tp),
                        magic=int(o.magic),
                        comment=str(o.comment or ""),
                        time_setup_iso=datetime.datetime.fromtimestamp(
                            ts, tz=datetime.timezone.utc
                        ).isoformat(),
                    )
                )
            return out

        return self._run(_op)

    def calc_profit(
        self,
        side: Literal["buy", "sell"],
        symbol: str,
        volume: float,
        price_open: float,
        price_close: float,
    ) -> Optional[float]:
        def _op() -> Optional[float]:
            if not self._ensure_init(False):
                return None
            action = mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL
            val = mt5.order_calc_profit(action, symbol, volume, price_open, price_close)
            return float(val) if val is not None else None

        return self._run(_op)

    def calc_margin(
        self,
        side: Literal["buy", "sell"],
        symbol: str,
        volume: float,
        price: float,
    ) -> Optional[float]:
        def _op() -> Optional[float]:
            if not self._ensure_init(False):
                return None
            action = mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL
            val = mt5.order_calc_margin(action, symbol, volume, price)
            return float(val) if val is not None else None

        return self._run(_op)

    def _candidate_fillings(self, info: Any) -> list[int]:
        mode = int(getattr(info, "filling_mode", 0))
        modes: list[int] = []
        if mode & 2:
            modes.append(mt5.ORDER_FILLING_IOC)
        if mode & 1:
            modes.append(mt5.ORDER_FILLING_FOK)
        if mode & 4:
            modes.append(mt5.ORDER_FILLING_BOC)
        modes.append(mt5.ORDER_FILLING_RETURN)
        for fallback in (mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_RETURN):
            if fallback not in modes:
                modes.append(fallback)
        return modes

    def _send_with_filling_fallback(self, request: dict, info: Any) -> OrderExecutionResult:
        last_result = None
        for filling in self._candidate_fillings(info):
            request["type_filling"] = filling
            res = mt5.order_send(request)
            if res is None:
                return OrderExecutionResult(ok=False, message=f"order_send returned None: {mt5.last_error()}")
            last_result = res
            if res.retcode in SUCCESS_RETCODES:
                return OrderExecutionResult(
                    ok=True,
                    retcode=int(res.retcode),
                    message=RETCODE_MESSAGES.get(int(res.retcode), res.comment or "Done"),
                    deal=int(res.deal),
                    order=int(res.order),
                    volume=float(res.volume),
                    price=float(res.price),
                )
            if int(res.retcode) != 10030:
                break
        rc = int(last_result.retcode) if last_result else -1
        msg = RETCODE_MESSAGES.get(rc, getattr(last_result, "comment", "Order failed"))
        if last_result and getattr(last_result, "comment", "") and last_result.comment not in msg:
            msg = f"{msg} ({last_result.comment})"
        return OrderExecutionResult(ok=False, retcode=rc, message=msg)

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
        def _op() -> OrderExecutionResult:
            if not self._ensure_init(False):
                return OrderExecutionResult(ok=False, message="MT5 terminal not connected")
            mt5.symbol_select(symbol, True)
            info = mt5.symbol_info(symbol)
            tick = mt5.symbol_info_tick(symbol)
            if info is None or tick is None:
                return OrderExecutionResult(ok=False, message=f"Cannot read quote for {symbol}")

            vol = round_lot_nearest(volume, info.volume_min, info.volume_max, info.volume_step)
            price = float(tick.ask if side == "buy" else tick.bid)
            digits = int(info.digits)
            sl_r = round_price(sl, digits) if sl > 0 else 0.0
            tp_r = round_price(tp, digits) if tp > 0 else 0.0

            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": vol,
                "type": mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL,
                "price": price,
                "sl": sl_r,
                "tp": tp_r,
                "deviation": deviation,
                "magic": magic,
                "comment": comment[:31],
                "type_time": mt5.ORDER_TIME_GTC,
            }
            return self._send_with_filling_fallback(request, info)

        return self._run(_op)

    def close_position(
        self,
        ticket: int,
        volume: Optional[float] = None,
        deviation: int = 30,
        comment: str = "TradeBridge Close",
    ) -> OrderExecutionResult:
        def _op() -> OrderExecutionResult:
            if not self._ensure_init(False):
                return OrderExecutionResult(ok=False, message="MT5 terminal not connected")
            pos = mt5.positions_get(ticket=ticket)
            if not pos:
                return OrderExecutionResult(ok=False, message=f"Position #{ticket} not found")
            p = pos[0]
            info = mt5.symbol_info(p.symbol)
            tick = mt5.symbol_info_tick(p.symbol)
            if info is None or tick is None:
                return OrderExecutionResult(ok=False, message=f"No market quote for {p.symbol}")

            close_vol = float(p.volume) if volume is None else min(float(p.volume), float(volume))
            close_vol = round_lot_nearest(close_vol, info.volume_min, float(p.volume), info.volume_step)
            close_type = mt5.ORDER_TYPE_SELL if p.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY
            close_price = float(tick.bid if p.type == mt5.POSITION_TYPE_BUY else tick.ask)

            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": p.symbol,
                "volume": close_vol,
                "type": close_type,
                "position": ticket,
                "price": close_price,
                "deviation": deviation,
                "magic": int(p.magic),
                "comment": comment[:31],
                "type_time": mt5.ORDER_TIME_GTC,
            }
            return self._send_with_filling_fallback(request, info)

        return self._run(_op)

    def modify_position(
        self,
        ticket: int,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
    ) -> OrderExecutionResult:
        def _op() -> OrderExecutionResult:
            if not self._ensure_init(False):
                return OrderExecutionResult(ok=False, message="MT5 terminal not connected")
            pos = mt5.positions_get(ticket=ticket)
            if not pos:
                return OrderExecutionResult(ok=False, message=f"Position #{ticket} not found")
            p = pos[0]
            info = mt5.symbol_info(p.symbol)
            digits = int(info.digits) if info else 2
            new_sl = float(p.sl) if sl is None else (round_price(sl, digits) if sl > 0 else 0.0)
            new_tp = float(p.tp) if tp is None else (round_price(tp, digits) if tp > 0 else 0.0)

            if abs(new_sl - float(p.sl)) < 1e-10 and abs(new_tp - float(p.tp)) < 1e-10:
                return OrderExecutionResult(ok=True, retcode=10025, message="No changes")

            request = {
                "action": mt5.TRADE_ACTION_SLTP,
                "symbol": p.symbol,
                "position": ticket,
                "sl": new_sl,
                "tp": new_tp,
            }
            res = mt5.order_send(request)
            if res is None:
                return OrderExecutionResult(ok=False, message=f"Modify failed: {mt5.last_error()}")
            rc = int(res.retcode)
            if rc in SUCCESS_RETCODES or rc == 10025:
                return OrderExecutionResult(
                    ok=True,
                    retcode=rc,
                    message=RETCODE_MESSAGES.get(rc, res.comment or "Modified"),
                )
            return OrderExecutionResult(
                ok=False,
                retcode=rc,
                message=RETCODE_MESSAGES.get(rc, res.comment or "Modify failed"),
            )

        return self._run(_op)

    def cancel_pending_order(self, ticket: int) -> OrderExecutionResult:
        def _op() -> OrderExecutionResult:
            if not self._ensure_init(False):
                return OrderExecutionResult(ok=False, message="MT5 terminal not connected")
            request = {"action": mt5.TRADE_ACTION_REMOVE, "order": ticket}
            res = mt5.order_send(request)
            if res is None:
                return OrderExecutionResult(ok=False, message=f"Cancel failed: {mt5.last_error()}")
            rc = int(res.retcode)
            return OrderExecutionResult(
                ok=rc in SUCCESS_RETCODES,
                retcode=rc,
                message=RETCODE_MESSAGES.get(rc, res.comment or "Done"),
            )

        return self._run(_op)
