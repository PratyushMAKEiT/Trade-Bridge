from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Literal, Optional
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_PATH = DATA_DIR / "settings.json"
STATE_DB_PATH = DATA_DIR / "trade_bridge.db"

RELATIVE_MT5_PATH = Path("MT5 Desktop") / "MetaTrader 5 Executer" / "terminal64.exe"
LEGACY_DEFAULT_MT5_PATHS = {
    r"d:\metatrader 5 executer\terminal64.exe",
    r"e:\metatrader 5 executer\terminal64.exe",
}


def default_mt5_path(base_dir: Path = BASE_DIR) -> str:
    """Return the default bundled MetaTrader 5 executable path relative to `base_dir`."""
    return str((base_dir / RELATIVE_MT5_PATH).resolve())


def normalize_mt5_path_for_storage(raw_path: str, base_dir: Path = BASE_DIR) -> str:
    """Store paths inside `base_dir` as relative paths so moving the folder keeps working."""
    cleaned = (raw_path or "").strip()
    if not cleaned:
        return str(RELATIVE_MT5_PATH)
    base_resolved = base_dir.resolve()
    p = Path(cleaned)
    candidate = (base_resolved / p).resolve() if not p.is_absolute() else Path(os.path.abspath(cleaned)).resolve()
    norm_base = os.path.normcase(str(base_resolved))
    norm_cand = os.path.normcase(str(candidate))
    if norm_cand == norm_base or norm_cand.startswith(norm_base + os.sep):
        return os.path.relpath(str(candidate), str(base_resolved))
    return str(candidate)


def resolve_mt5_path(
    raw_path: Optional[str],
    base_dir: Path = BASE_DIR,
    allow_missing_external: bool = False,
) -> str:
    """
    Resolve configured `mt5_path` to a concrete `terminal64.exe` path.

    Relative paths are resolved against `base_dir`. If a legacy/moved absolute
    path no longer exists while the bundled `MT5 Desktop\\MetaTrader 5 Executer\\terminal64.exe`
    exists under `base_dir`, automatically point to the bundled executable.
    """
    base_resolved = base_dir.resolve()
    bundled = (base_resolved / RELATIVE_MT5_PATH).resolve()
    cleaned = (raw_path or "").strip()
    if not cleaned:
        return str(bundled)

    p = Path(cleaned)
    if not p.is_absolute():
        candidate = (base_resolved / p).resolve()
        if candidate.is_dir() and (candidate / "terminal64.exe").exists():
            candidate = candidate / "terminal64.exe"
        if not candidate.exists() and not allow_missing_external and bundled.exists():
            return str(bundled)
        return str(candidate)

    candidate = Path(os.path.abspath(cleaned))
    if candidate.is_dir() and (candidate / "terminal64.exe").exists():
        candidate = candidate / "terminal64.exe"

    if not allow_missing_external and not candidate.exists() and bundled.exists():
        norm_cand = os.path.normcase(str(candidate))
        rel_suffix = os.path.normcase(os.sep + str(RELATIVE_MT5_PATH))
        if norm_cand in LEGACY_DEFAULT_MT5_PATHS or norm_cand.endswith(rel_suffix):
            return str(bundled)

    return str(candidate)


DEFAULT_MT5_PATH = default_mt5_path()


class TrailingConfig(BaseModel):
    mode: Literal["smart_flow", "swing_structure", "classic_step"] = "smart_flow"
    timeframe: Literal["M1", "M5", "M15"] = "M5"
    arm_r: float = Field(default=0.8, ge=0.1, le=10.0)
    be_buffer_points: int = Field(default=10, ge=0, le=5000)
    be_include_spread: bool = True
    atr_period: int = Field(default=14, ge=5, le=50)
    # Multipliers for Smart Flow Chandelier Exit: widens at early profit, tightens on runners
    atr_mult_early: float = Field(default=2.2, ge=0.5, le=6.0)
    atr_mult_mid: float = Field(default=1.6, ge=0.5, le=5.0)
    atr_mult_runner: float = Field(default=1.15, ge=0.3, le=4.0)
    swing_lookback: int = Field(default=5, ge=2, le=20)
    swing_cushion_atr: float = Field(default=0.35, ge=0.0, le=2.0)
    min_step_atr: float = Field(default=0.15, ge=0.01, le=1.0)
    cooldown_sec: float = Field(default=1.0, ge=0.2, le=30.0)
    # Classic Step mode params (in price points)
    classic_start_points: int = Field(default=300, ge=10, le=100000)
    classic_trail_points: int = Field(default=250, ge=10, le=100000)
    classic_step_points: int = Field(default=50, ge=1, le=50000)


class InstrumentPreset(BaseModel):
    slot_id: str  # "xau" or "btc"
    display_name: str  # "XAU/USD", "BTC/USD"
    preferred_symbol: str = ""
    search_aliases: list[str] = Field(default_factory=list)
    default_lots: float = 0.01
    default_risk_mode: Literal["percent", "usd"] = "percent"
    default_risk_value: float = 1.0
    default_partial_pct: int = 50
    auto_lot_enabled: bool = True
    auto_trail_new_trades: bool = False
    trailing: TrailingConfig = Field(default_factory=TrailingConfig)


class AppSettings(BaseModel):
    mt5_path: str = Field(default_factory=default_mt5_path)
    auto_launch_mt5: bool = False
    mt5_portable: bool = False
    deviation_points: int = 30
    magic_number: int = 202601
    confirm_orders: bool = False
    require_sl: bool = False
    layout_mode: Literal["side_by_side", "stacked", "compact"] = "side_by_side"
    cent_mode: Literal["auto", "force_cent", "force_standard"] = "auto"
    lan_enabled: bool = True
    host_bind: str = "0.0.0.0"
    port: int = 8765
    agent_port: int = 8766
    discovery_port: int = 8767
    remote_url: str = "https://trade.dilulabs.space"
    access_pin: str = Field(default_factory=lambda: f"{secrets.randbelow(900000) + 100000}")
    api_token: str = Field(default_factory=lambda: secrets.token_urlsafe(24))
    instruments: dict[str, InstrumentPreset] = Field(
        default_factory=lambda: {
            "xau": InstrumentPreset(
                slot_id="xau",
                display_name="XAU/USD",
                preferred_symbol="",
                search_aliases=["XAUUSD", "GOLD", "XAU"],
                default_lots=0.01,
                default_risk_mode="percent",
                default_risk_value=1.0,
                default_partial_pct=50,
                auto_lot_enabled=True,
                auto_trail_new_trades=False,
                trailing=TrailingConfig(
                    mode="smart_flow",
                    timeframe="M5",
                    arm_r=0.8,
                    be_buffer_points=15,
                    atr_mult_early=2.2,
                    atr_mult_mid=1.6,
                    atr_mult_runner=1.15,
                    swing_lookback=5,
                    swing_cushion_atr=0.35,
                    min_step_atr=0.15,
                    classic_start_points=300,
                    classic_trail_points=250,
                    classic_step_points=50,
                ),
            ),
            "btc": InstrumentPreset(
                slot_id="btc",
                display_name="BTC/USD",
                preferred_symbol="",
                search_aliases=["BTCUSD", "BTCUSDT", "BITCOIN", "BTC"],
                default_lots=0.01,
                default_risk_mode="percent",
                default_risk_value=1.0,
                default_partial_pct=50,
                auto_lot_enabled=True,
                auto_trail_new_trades=False,
                trailing=TrailingConfig(
                    mode="smart_flow",
                    timeframe="M5",
                    arm_r=0.8,
                    be_buffer_points=50,
                    atr_mult_early=2.3,
                    atr_mult_mid=1.7,
                    atr_mult_runner=1.2,
                    swing_lookback=5,
                    swing_cushion_atr=0.40,
                    min_step_atr=0.15,
                    classic_start_points=15000,
                    classic_trail_points=12000,
                    classic_step_points=2000,
                ),
            ),
        }
    )


def load_settings(path: Path = SETTINGS_PATH, base_dir: Path = BASE_DIR) -> AppSettings:
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw_mt5 = raw.get("mt5_path")
            resolved_mt5 = resolve_mt5_path(
                raw_mt5 if isinstance(raw_mt5, str) else None,
                base_dir=base_dir,
            )
            raw["mt5_path"] = resolved_mt5
            settings = AppSettings.model_validate(raw)
            stored_mt5 = normalize_mt5_path_for_storage(settings.mt5_path, base_dir=base_dir)
            if raw_mt5 != stored_mt5:
                save_settings(settings, path=path, base_dir=base_dir)
            return settings
        except Exception:
            pass
    settings = AppSettings(mt5_path=default_mt5_path(base_dir))
    save_settings(settings, path=path, base_dir=base_dir)
    return settings


def save_settings(settings: AppSettings, path: Path = SETTINGS_PATH, base_dir: Path = BASE_DIR) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = settings.model_dump()
    data["mt5_path"] = normalize_mt5_path_for_storage(settings.mt5_path, base_dir=base_dir)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
