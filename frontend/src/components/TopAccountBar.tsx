import React from "react";
import {
  Activity,
  Bell,
  BellRing,
  Columns2,
  Power,
  QrCode,
  Rows2,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Smartphone,
  Volume2,
  VolumeX,
  Zap,
} from "lucide-react";
import { currencySign } from "../riskMath";
import { AccountInfo, UiSettings } from "../types";

interface Props {
  account: AccountInfo;
  uiSettings: UiSettings;
  wsConnected: boolean;
  soundOn: boolean;
  activeAlertCount: number;
  ringingAlert: boolean;
  onToggleSound: () => void;
  onOpenAlerts: () => void;
  onConnectMt5: () => void;
  onChangeLayout: (mode: UiSettings["layout_mode"]) => void;
  onToggleConfirm: () => void;
  onOpenPairing: () => void;
  onOpenSettings: () => void;
  onCloseAll: () => void;
}

function fmtMoney(val: number, currency = "USD"): string {
  const sign = val < 0 ? "-" : "";
  return `${sign}${Math.abs(val).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ${currency}`;
}

function fmtSigned(val: number, curSym = "$"): string {
  const prefix = val > 0 ? "+" : val < 0 ? "-" : "";
  return `${prefix}${curSym}${Math.abs(val).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export const TopAccountBar: React.FC<Props> = ({
  account,
  uiSettings,
  wsConnected,
  soundOn,
  activeAlertCount,
  ringingAlert,
  onToggleSound,
  onOpenAlerts,
  onConnectMt5,
  onChangeLayout,
  onToggleConfirm,
  onOpenPairing,
  onOpenSettings,
  onCloseAll,
}) => {
  const connClass = account.connected ? "ok" : "err";
  const dispCurrency = account.display_currency || account.currency || "USD";
  const curSym = currencySign(dispCurrency);
  const centHint = account.is_cent_account
    ? `Raw Broker Balance: ${(account.raw_balance ?? account.balance * (account.cent_divisor || 100)).toLocaleString()} ${account.currency} (÷${account.cent_divisor || 100} → ${dispCurrency})`
    : undefined;

  const nextLayout = (): UiSettings["layout_mode"] => {
    if (uiSettings.layout_mode === "side_by_side") return "stacked";
    if (uiSettings.layout_mode === "stacked") return "compact";
    return "side_by_side";
  };

  return (
    <header className="topbar">
      <div className="topbar-left">
        <div className="brand-pill">
          <Activity size={17} color="#10b981" />
          <span>TRADE BRIDGE</span>
        </div>

        <button
          className={`conn-pill ${connClass}`}
          onClick={onConnectMt5}
          title={`${account.status_message}\nPath: ${account.terminal_path || uiSettings.mt5_path}`}
        >
          <span className="dot" />
          <span>
            {account.connected
              ? `MT5 #${account.login} (${account.trade_mode === 2 ? "LIVE" : "DEMO"} • ${account.ping_ms}ms)`
              : account.terminal_running
                ? "MT5 Login Needed"
                : "Launch / Connect MT5"}
          </span>
        </button>

        {account.is_cent_account && (
          <span
            className="conn-pill sim"
            title={centHint}
          >
            <span>CENT ({account.currency} → {curSym})</span>
          </span>
        )}

        {!account.algo_trading_enabled && account.connected && (
          <span
            className="conn-pill err"
            title="Enable Algo Trading in MT5 toolbar if EAs are needed (Python API direct order_send still checks trade_allowed)"
          >
            <ShieldAlert size={13} />
            <span>MT5 Algo Off</span>
          </span>
        )}
      </div>

      <div className="account-metrics num">
        <div className="metric-item" title={centHint}>
          <span className="metric-label">Balance:</span>
          <span className="metric-val">{fmtMoney(account.balance, dispCurrency)}</span>
        </div>
        <div className="metric-item" title={centHint}>
          <span className="metric-label">Equity:</span>
          <span className="metric-val">{fmtMoney(account.equity, dispCurrency)}</span>
        </div>
        <div className="metric-item" title={centHint}>
          <span className="metric-label">Free Margin:</span>
          <span className="metric-val">{fmtMoney(account.margin_free, dispCurrency)}</span>
        </div>
        <div className="metric-item">
          <span className="metric-label">Margin:</span>
          <span className="metric-val">{curSym}{account.margin.toFixed(2)}</span>
        </div>
        <div className="metric-item">
          <span className="metric-label">Lvl:</span>
          <span className="metric-val">
            {account.margin_level > 0 ? `${account.margin_level.toFixed(0)}%` : "—"}
          </span>
        </div>
        <div className="metric-item">
          <span className="metric-label">Float:</span>
          <span
            className={`metric-val ${
              account.floating_profit > 0
                ? "pos"
                : account.floating_profit < 0
                  ? "neg"
                  : ""
            }`}
          >
            {fmtSigned(account.floating_profit, curSym)}
          </span>
        </div>
        <div className="metric-item">
          <span className="metric-label">Today:</span>
          <span
            className={`metric-val ${
              account.today_realized_profit > 0
                ? "pos"
                : account.today_realized_profit < 0
                  ? "neg"
                  : ""
            }`}
          >
            {fmtSigned(account.today_realized_profit, curSym)}
          </span>
        </div>
      </div>

      <div className="topbar-actions">
        <button
          className="icon-btn"
          onClick={() => onChangeLayout(nextLayout())}
          title="Switch screen layout (Side-by-Side / Stacked / Compact)"
        >
          {uiSettings.layout_mode === "side_by_side" ? (
            <Columns2 size={14} />
          ) : (
            <Rows2 size={14} />
          )}
          <span>
            {uiSettings.layout_mode === "side_by_side"
              ? "2-Col"
              : uiSettings.layout_mode === "stacked"
                ? "Stacked"
                : "Compact"}
          </span>
        </button>

        <button
          className={`icon-btn ${!uiSettings.confirm_orders ? "active" : ""}`}
          onClick={onToggleConfirm}
          title="Toggle instant 1-Click execution vs confirmation popup"
        >
          {uiSettings.confirm_orders ? <ShieldCheck size={14} /> : <Zap size={14} />}
          <span>{uiSettings.confirm_orders ? "Confirm" : "1-Click"}</span>
        </button>

        <button
          className={`icon-btn ${ringingAlert ? "alert-ringing-btn" : activeAlertCount > 0 ? "active" : ""}`}
          onClick={onOpenAlerts}
          title="Price Alerts across any MT5 symbol"
        >
          {ringingAlert ? <BellRing size={14} /> : <Bell size={14} />}
          <span>Alerts{activeAlertCount > 0 ? ` (${activeAlertCount})` : ""}</span>
        </button>

        <button
          className={`icon-btn ${soundOn ? "active" : ""}`}
          onClick={onToggleSound}
          title={soundOn ? "Sound feedback ON (click to mute)" : "Sound feedback muted (click to enable)"}
        >
          {soundOn ? <Volume2 size={14} /> : <VolumeX size={14} />}
        </button>

        <button className="icon-btn" onClick={onOpenPairing} title="Connect Android phone via QR">
          <Smartphone size={14} />
          <QrCode size={14} />
        </button>

        <button className="icon-btn" onClick={onOpenSettings} title="MT5 & App Settings">
          <Settings size={14} />
        </button>

        <button className="icon-btn danger" onClick={onCloseAll} title="Close all open positions">
          <Power size={14} />
          <span>Flatten</span>
        </button>

        <span
          title={wsConnected ? "Live 5Hz stream active" : "Reconnecting stream..."}
          style={{
            width: 8,
            height: 8,
            borderRadius: "50%",
            background: wsConnected ? "#10b981" : "#f59e0b",
            display: "inline-block",
            marginLeft: 2,
          }}
        />
      </div>
    </header>
  );
};
