from __future__ import annotations

import re
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from typing import Literal, Tuple


def _to_decimal(val: float) -> Decimal:
    return Decimal(str(val))


def decimals_for_step(step: float) -> int:
    d = _to_decimal(step).normalize()
    exp = d.as_tuple().exponent
    return max(0, -exp) if isinstance(exp, int) else 2


def round_lot_down(raw_lots: float, vol_min: float, vol_max: float, vol_step: float) -> float:
    if raw_lots <= 0:
        return round(vol_min, decimals_for_step(vol_step))
    step = _to_decimal(vol_step if vol_step > 0 else 0.01)
    vmin = _to_decimal(vol_min if vol_min > 0 else 0.01)
    vmax = _to_decimal(vol_max if vol_max >= float(vmin) else 100.0)
    raw = _to_decimal(raw_lots)

    if raw < vmin:
        return float(vmin)
    if raw > vmax:
        raw = vmax

    steps = ((raw - vmin) / step).to_integral_value(rounding=ROUND_DOWN)
    result = vmin + steps * step
    if result > vmax:
        result = vmax
    prec = decimals_for_step(float(step))
    return float(result.quantize(Decimal(10) ** -prec))


def round_lot_nearest(raw_lots: float, vol_min: float, vol_max: float, vol_step: float) -> float:
    if raw_lots <= 0:
        return 0.0
    step = _to_decimal(vol_step if vol_step > 0 else 0.01)
    vmin = _to_decimal(vol_min if vol_min > 0 else 0.01)
    vmax = _to_decimal(vol_max if vol_max >= float(vmin) else 100.0)
    raw = _to_decimal(raw_lots)

    if raw <= vmin:
        return float(vmin)
    if raw >= vmax:
        return float(vmax)

    steps = ((raw - vmin) / step).to_integral_value(rounding=ROUND_HALF_UP)
    result = vmin + steps * step
    if result > vmax:
        result = vmax
    prec = decimals_for_step(float(step))
    return float(result.quantize(Decimal(10) ** -prec))


def calculate_partial_close_volume(
    total_volume: float,
    percent: float,
    vol_min: float,
    vol_step: float,
) -> Tuple[float, str | None]:
    """
    Compute valid broker volume to partially close from `total_volume`.
    Returns (close_volume, error_message_or_None).
    """
    if total_volume <= 0:
        return 0.0, "Position has zero volume."
    if percent >= 99.99:
        return round_lot_nearest(total_volume, vol_min, total_volume, vol_step), None

    step = _to_decimal(vol_step if vol_step > 0 else 0.01)
    vmin = _to_decimal(vol_min if vol_min > 0 else 0.01)
    tot = _to_decimal(total_volume)
    pct = _to_decimal(percent) / Decimal("100")

    if tot <= vmin:
        return 0.0, f"Position volume ({float(tot)}) is already at broker minimum ({float(vmin)}). Use 100% or full close."

    target = tot * pct
    # Round target to nearest step
    steps = (target / step).to_integral_value(rounding=ROUND_HALF_UP)
    close_dec = steps * step

    if close_dec < vmin:
        close_dec = vmin

    remainder = tot - close_dec
    if remainder < vmin:
        # Leave at least broker minimum lot open when percent < 100%
        close_dec = tot - vmin

    if close_dec < vmin or close_dec <= Decimal("0"):
        return 0.0, f"Cannot partial close {percent}% of {float(tot)} lots with min lot {float(vmin)}."

    prec = decimals_for_step(float(step))
    return float(close_dec.quantize(Decimal(10) ** -prec)), None


def round_price(price: float, digits: int) -> float:
    if price <= 0:
        return 0.0
    return round(float(price), max(0, digits))


def fallback_profit(
    side: Literal["buy", "sell"],
    volume: float,
    price_open: float,
    price_close: float,
    tick_size: float,
    tick_value: float,
    contract_size: float,
) -> float:
    if volume <= 0 or price_open <= 0 or price_close <= 0:
        return 0.0
    diff = (price_close - price_open) if side == "buy" else (price_open - price_close)
    if tick_size > 0 and tick_value > 0:
        return (diff / tick_size) * tick_value * volume
    return diff * contract_size * volume


def compute_atr(bars: list[dict], period: int = 14) -> float:
    """Compute Wilder-smoothed ATR from OHLC bar dicts [{high, low, close}, ...]."""
    if not bars or len(bars) < 2:
        return 0.0
    trs: list[float] = []
    for i in range(1, len(bars)):
        high = float(bars[i]["high"])
        low = float(bars[i]["low"])
        prev_close = float(bars[i - 1]["close"])
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
    if not trs:
        return 0.0
    if len(trs) <= period:
        return sum(trs) / len(trs)
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = ((atr * (period - 1)) + tr) / period
    return atr


def compute_swing_extreme(
    bars: list[dict],
    side: Literal["buy", "sell"],
    lookback: int = 5,
    exclude_forming: bool = True,
) -> float:
    """
    Return recent structural Swing Low (for buy) or Swing High (for sell)
    from closed bars so trailing stops sit behind market structure rather than
    inside the currently forming candle's wick noise.
    """
    if not bars:
        return 0.0
    closed = bars[:-1] if (exclude_forming and len(bars) > 2) else bars
    window = closed[-max(1, lookback) :]
    if not window:
        return 0.0
    if side == "buy":
        return min(float(b["low"]) for b in window)
    return max(float(b["high"]) for b in window)


_CENT_CURRENCY_TO_MAJOR: dict[str, str] = {
    "UTC": "USD",  # PrimeXBT MT5 Cent accounts report currency as UTC
    "USC": "USD",
    "USX": "USD",
    "CEN": "USD",
    "CENT": "USD",
    "CENTS": "USD",
    "EURC": "EUR",
    "EUC": "EUR",
    "GBPC": "GBP",
    "GBX": "GBP",
    "AUDC": "AUD",
    "CADC": "CAD",
    "CHFC": "CHF",
    "NZDC": "NZD",
    "JPYC": "JPY",
}
_CENT_SERVER_RE = re.compile(r"(?<![a-z])cent(?:\d+)?(?![a-z])", re.IGNORECASE)


def resolve_cent_account(
    raw_currency: str,
    server: str = "",
    cent_mode: Literal["auto", "force_cent", "force_standard"] = "auto",
) -> tuple[bool, float, str]:
    """
    Detect whether an MT5 account is Cent-denominated.
    Returns (is_cent_account, cent_divisor, display_currency).
    """
    cur = (raw_currency or "USD").strip().upper() or "USD"
    if cent_mode == "force_cent":
        major = _CENT_CURRENCY_TO_MAJOR.get(cur, cur)
        return True, 100.0, major
    if cent_mode == "force_standard":
        return False, 1.0, cur

    is_cent_cur = cur in _CENT_CURRENCY_TO_MAJOR or "CENT" in cur
    is_cent_srv = bool(server and _CENT_SERVER_RE.search(server))
    if is_cent_cur or is_cent_srv:
        major = _CENT_CURRENCY_TO_MAJOR.get(cur, "USD" if is_cent_cur else cur)
        return True, 100.0, major
    return False, 1.0, cur
