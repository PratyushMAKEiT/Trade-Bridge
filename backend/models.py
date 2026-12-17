from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


class AccountInfoModel(BaseModel):
    connected: bool = False
    terminal_running: bool = False
    terminal_path: str = ""
    login: int = 0
    server: str = ""
    name: str = ""
    currency: str = "USD"
    display_currency: str = "USD"
    is_cent_account: bool = False
    cent_divisor: float = 1.0
    raw_balance: float = 0.0
    balance: float = 0.0
    equity: float = 0.0
    margin: float = 0.0
    margin_free: float = 0.0
    margin_level: float = 0.0
    floating_profit: float = 0.0
    today_realized_profit: float = 0.0
    leverage: int = 0
    trade_mode: int = 0  # 0=demo, 1=contest, 2=real
    trade_allowed: bool = False
    algo_trading_enabled: bool = False
    status_message: str = "Not connected"
    ping_ms: float = 0.0


class SymbolSpecModel(BaseModel):
    name: str
    description: str = ""
    digits: int = 2
    point: float = 0.01
    spread_points: int = 0
    spread_price: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    tick_size: float = 0.01
    tick_value: float = 1.0
    tick_value_loss: float = 1.0
    contract_size: float = 100.0
    volume_min: float = 0.01
    volume_max: float = 100.0
    volume_step: float = 0.01
    stops_level: int = 0
    freeze_level: int = 0
    filling_mode: int = 0
    trade_mode: int = 4
    margin_per_lot: float = 0.0
    atr_m1: float = 0.0
    atr_m5: float = 0.0
    atr_m15: float = 0.0


class TrailingStatusModel(BaseModel):
    ticket: int
    enabled: bool = False
    mode: str = "smart_flow"
    phase: str = "OFF"  # OFF, ARMING, BREAKEVEN, FLOW_WIDE, FLOW_TREND, RUNNER, STRUCTURE, CLASSIC
    progress_to_arm_pct: float = 0.0
    r_multiple: float = 0.0
    initial_sl: float = 0.0
    initial_risk_dist: float = 0.0
    peak_price: float = 0.0
    candidate_sl: float = 0.0
    last_sl_sent: float = 0.0
    note: str = ""


class PositionModel(BaseModel):
    ticket: int
    symbol: str
    slot_id: Optional[str] = None
    side: Literal["buy", "sell"]
    volume: float
    open_price: float
    current_price: float
    sl: float
    tp: float
    profit: float
    swap: float
    net_profit: float
    commission: float = 0.0
    magic: int = 0
    comment: str = ""
    open_time_iso: str = ""
    open_timestamp: int = 0
    r_multiple: float = 0.0
    risk_usd: float = 0.0
    reward_usd: float = 0.0
    trailing: TrailingStatusModel


class PendingOrderModel(BaseModel):
    ticket: int
    symbol: str
    order_type: str
    volume: float
    price: float
    sl: float
    tp: float
    magic: int = 0
    comment: str = ""
    time_setup_iso: str = ""


class PlaceOrderRequest(BaseModel):
    slot_id: str
    symbol: Optional[str] = None
    side: Literal["buy", "sell"]
    volume: Optional[float] = Field(default=None, gt=0)
    sl_price: float = Field(default=0.0, ge=0.0)
    tp_price: float = Field(default=0.0, ge=0.0)
    risk_mode: Literal["percent", "usd"] = "percent"
    risk_value: float = Field(default=1.0, ge=0.0)
    auto_lot: bool = False
    auto_trail: Optional[bool] = None
    comment: str = "TradeBridge"


class PartialCloseRequest(BaseModel):
    slot_id: str
    symbol: str
    tickets: list[int] = Field(default_factory=list)
    percent: float = Field(default=50.0, gt=0.0, le=100.0)


class BreakevenRequest(BaseModel):
    slot_id: str
    symbol: str
    tickets: list[int] = Field(default_factory=list)
    extra_buffer_points: Optional[int] = None


class ModifySlTpRequest(BaseModel):
    tickets: list[int]
    sl: Optional[float] = Field(default=None, ge=0.0)
    tp: Optional[float] = Field(default=None, ge=0.0)


class TrailingToggleRequest(BaseModel):
    slot_id: str
    tickets: list[int] = Field(default_factory=list)
    enabled: bool


class RiskPreviewRequest(BaseModel):
    symbol: str
    side: Literal["buy", "sell"] = "buy"
    volume: float = Field(default=0.01, ge=0.0)
    sl_price: float = Field(default=0.0, ge=0.0)
    tp_price: float = Field(default=0.0, ge=0.0)
    risk_mode: Literal["percent", "usd"] = "percent"
    risk_value: float = Field(default=1.0, ge=0.0)
    auto_lot: bool = True


class RiskPreviewResponse(BaseModel):
    symbol: str
    entry_price: float
    recommended_lots: float
    effective_lots: float
    risk_usd: float
    risk_percent: float
    reward_usd: float
    rr_ratio: float
    margin_required: float
    sl_valid_for_buy: bool
    sl_valid_for_sell: bool
    tp_valid_for_buy: bool
    tp_valid_for_sell: bool
    warnings: list[str] = Field(default_factory=list)


class CreateAlertRequest(BaseModel):
    symbol: str
    target_price: float = Field(gt=0)
    condition: Literal["auto", "above", "below"] = "auto"
    note: str = ""
    repeat: bool = False


class UpdateAlertRequest(BaseModel):
    target_price: Optional[float] = Field(default=None, gt=0)
    condition: Optional[Literal["auto", "above", "below"]] = None
    note: Optional[str] = None
    repeat: Optional[bool] = None
    enabled: Optional[bool] = None


class WatchlistSymbolRequest(BaseModel):
    symbol: str


class PriceAlertModel(BaseModel):
    id: int
    symbol: str
    condition: str
    target_price: float
    note: str = ""
    enabled: bool = True
    repeat: bool = False
    triggered_count: int = 0
    last_triggered_ts: float = 0.0
    last_price: float = 0.0
    created_ts: float = 0.0


class AlertEventModel(BaseModel):
    id: int
    alert_id: int
    symbol: str
    condition: str
    target_price: float
    trigger_price: float
    note: str = ""
    ts: float
    acknowledged: bool = False
