export interface TrailingConfig {
  mode: "smart_flow" | "swing_structure" | "classic_step";
  timeframe: "M1" | "M5" | "M15";
  arm_r: number;
  be_buffer_points: number;
  be_include_spread: boolean;
  atr_period: number;
  atr_mult_early: number;
  atr_mult_mid: number;
  atr_mult_runner: number;
  swing_lookback: number;
  swing_cushion_atr: number;
  min_step_atr: number;
  cooldown_sec: number;
  classic_start_points: number;
  classic_trail_points: number;
  classic_step_points: number;
}

export interface InstrumentPreset {
  slot_id: string;
  display_name: string;
  preferred_symbol: string;
  search_aliases: string[];
  default_lots: number;
  default_risk_mode: "percent" | "usd";
  default_risk_value: number;
  default_partial_pct: number;
  auto_lot_enabled: boolean;
  auto_trail_new_trades: boolean;
  trailing: TrailingConfig;
}

export interface AccountInfo {
  connected: boolean;
  terminal_running: boolean;
  terminal_path: string;
  login: number;
  server: string;
  name: string;
  currency: string;
  display_currency?: string;
  is_cent_account?: boolean;
  cent_divisor?: number;
  raw_balance?: number;
  balance: number;
  equity: number;
  margin: number;
  margin_free: number;
  margin_level: number;
  floating_profit: number;
  today_realized_profit: number;
  leverage: number;
  trade_mode: number;
  trade_allowed: boolean;
  algo_trading_enabled: boolean;
  status_message: string;
  ping_ms: number;
}

export interface SymbolSpec {
  name: string;
  description: string;
  digits: number;
  point: number;
  spread_points: number;
  spread_price: number;
  bid: number;
  ask: number;
  tick_size: number;
  tick_value: number;
  tick_value_loss: number;
  contract_size: number;
  volume_min: number;
  volume_max: number;
  volume_step: number;
  stops_level: number;
  freeze_level: number;
  filling_mode: number;
  trade_mode: number;
  margin_per_lot: number;
  atr_m1: number;
  atr_m5: number;
  atr_m15: number;
}

export interface InstrumentCardData {
  preset: InstrumentPreset;
  resolved_symbol: string;
  available_matches: string[];
  spec: SymbolSpec | null;
}

export interface TrailingStatus {
  ticket: number;
  enabled: boolean;
  mode: string;
  phase: string;
  progress_to_arm_pct: number;
  r_multiple: number;
  initial_sl: number;
  initial_risk_dist: number;
  peak_price: number;
  candidate_sl: number;
  last_sl_sent: number;
  note: string;
}

export interface Position {
  ticket: number;
  symbol: string;
  slot_id: string | null;
  side: "buy" | "sell";
  volume: number;
  open_price: number;
  current_price: number;
  sl: number;
  tp: number;
  profit: number;
  swap: number;
  net_profit: number;
  commission: number;
  magic: number;
  comment: string;
  open_time_iso: string;
  open_timestamp: number;
  r_multiple: number;
  risk_usd: number;
  reward_usd: number;
  trailing: TrailingStatus;
}

export interface PendingOrder {
  ticket: number;
  symbol: string;
  order_type: string;
  volume: number;
  price: number;
  sl: number;
  tp: number;
  magic: number;
  comment: string;
  time_setup_iso: string;
}

export interface TrailEvent {
  id: number;
  ts: number;
  ticket: number;
  symbol: string;
  phase: string;
  old_sl: number;
  new_sl: number;
  market_price: number;
  reason: string;
}

export interface UiSettings {
  layout_mode: "side_by_side" | "stacked" | "compact";
  cent_mode?: "auto" | "force_cent" | "force_standard";
  confirm_orders: boolean;
  require_sl: boolean;
  mt5_path: string;
  deviation_points: number;
  magic_number: number;
  lan_enabled: boolean;
  port: number;
  remote_url?: string;
}

export interface PriceAlert {
  id: number;
  symbol: string;
  condition: "above" | "below" | string;
  target_price: number;
  note: string;
  enabled: boolean;
  repeat: boolean;
  triggered_count: number;
  last_triggered_ts: number;
  last_price: number;
  created_ts: number;
}

export interface AlertEvent {
  id: number;
  alert_id: number;
  symbol: string;
  condition: string;
  target_price: number;
  trigger_price: number;
  note: string;
  ts: number;
  acknowledged: boolean;
}

export interface WatchedQuote {
  bid: number;
  ask: number;
  digits: number;
  spread_points?: number;
}

export interface BridgeSnapshot {
  account: AccountInfo;
  instruments: Record<string, InstrumentCardData>;
  positions: Position[];
  pending_orders: PendingOrder[];
  trail_events: TrailEvent[];
  alerts?: PriceAlert[];
  alert_events?: AlertEvent[];
  alert_watchlist?: string[];
  watched_quotes?: Record<string, WatchedQuote>;
  ui_settings: UiSettings;
  server_time: number;
}

export interface PairingInfo {
  url: string;
  remote_url?: string;
  remote_pairing_url?: string;
  lan_ip: string;
  port: number;
  agent_port?: number;
  discovery_port?: number;
  pin: string;
  token?: string;
  qr_data_url: string;
}
