from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal, Optional

from backend.models import AccountInfoModel, PendingOrderModel, SymbolSpecModel


class RawPosition:
    """Lightweight normalized open position snapshot from broker or mock."""

    def __init__(
        self,
        ticket: int,
        symbol: str,
        side: Literal["buy", "sell"],
        volume: float,
        open_price: float,
        current_price: float,
        sl: float,
        tp: float,
        profit: float,
        swap: float,
        commission: float = 0.0,
        magic: int = 0,
        comment: str = "",
        open_timestamp: int = 0,
        open_time_iso: str = "",
    ) -> None:
        self.ticket = ticket
        self.symbol = symbol
        self.side = side
        self.volume = volume
        self.open_price = open_price
        self.current_price = current_price
        self.sl = sl
        self.tp = tp
        self.profit = profit
        self.swap = swap
        self.commission = commission
        self.magic = magic
        self.comment = comment
        self.open_timestamp = open_timestamp
        self.open_time_iso = open_time_iso


class OrderExecutionResult:
    def __init__(
        self,
        ok: bool,
        retcode: int = 0,
        message: str = "",
        deal: int = 0,
        order: int = 0,
        volume: float = 0.0,
        price: float = 0.0,
    ) -> None:
        self.ok = ok
        self.retcode = retcode
        self.message = message
        self.deal = deal
        self.order = order
        self.volume = volume
        self.price = price

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "retcode": self.retcode,
            "message": self.message,
            "deal": self.deal,
            "order": self.order,
            "volume": self.volume,
            "price": self.price,
        }


class TradingGateway(ABC):
    @abstractmethod
    def connect(self, launch_if_needed: bool = False) -> AccountInfoModel:
        ...

    @abstractmethod
    def disconnect(self) -> None:
        ...

    @abstractmethod
    def get_account_info(self) -> AccountInfoModel:
        ...

    @abstractmethod
    def list_symbols(self, search: str = "", tradeable_only: bool = False) -> list[str]:
        ...

    @abstractmethod
    def resolve_symbol(self, preferred: str, aliases: list[str]) -> Optional[str]:
        ...

    @abstractmethod
    def get_symbol_spec(self, symbol: str) -> Optional[SymbolSpecModel]:
        ...

    @abstractmethod
    def get_rates(self, symbol: str, timeframe: str, count: int = 60) -> list[dict]:
        ...

    @abstractmethod
    def get_positions(self, symbol: str = "") -> list[RawPosition]:
        ...

    @abstractmethod
    def get_pending_orders(self, symbol: str = "") -> list[PendingOrderModel]:
        ...

    @abstractmethod
    def calc_profit(
        self,
        side: Literal["buy", "sell"],
        symbol: str,
        volume: float,
        price_open: float,
        price_close: float,
    ) -> Optional[float]:
        ...

    @abstractmethod
    def calc_margin(
        self,
        side: Literal["buy", "sell"],
        symbol: str,
        volume: float,
        price: float,
    ) -> Optional[float]:
        ...

    @abstractmethod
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
        ...

    @abstractmethod
    def close_position(
        self,
        ticket: int,
        volume: Optional[float] = None,
        deviation: int = 30,
        comment: str = "TradeBridge Close",
    ) -> OrderExecutionResult:
        ...

    @abstractmethod
    def modify_position(
        self,
        ticket: int,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
    ) -> OrderExecutionResult:
        ...

    @abstractmethod
    def cancel_pending_order(self, ticket: int) -> OrderExecutionResult:
        ...
