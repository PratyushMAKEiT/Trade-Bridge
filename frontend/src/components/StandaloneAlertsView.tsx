import React, { useEffect, useMemo, useState } from "react";
import {
  Bell,
  BellRing,
  Check,
  Edit3,
  Plus,
  RefreshCw,
  Trash2,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { apiFetch } from "../api";
import {
  AccountInfo,
  AlertEvent,
  PriceAlert,
  WatchedQuote,
} from "../types";

interface Props {
  account: AccountInfo;
  wsConnected: boolean;
  alerts: PriceAlert[];
  alertEvents: AlertEvent[];
  watchlist: string[];
  watchedQuotes: Record<string, WatchedQuote>;
  defaultSymbol: string;
  activeAlertPopup: AlertEvent | null;
  ringEnabled: boolean;
  popupEnabled: boolean;
  liveBarEnabled: boolean;
  isAndroid: boolean;
  onConnectMt5: () => void;
  onToggleRing: () => void;
  onTogglePopup: () => void;
  onToggleLiveBar: () => void;
  onDismissRinging: (eventId: number) => void;
  onCreateAlert: (payload: {
    symbol: string;
    target_price: number;
    condition: "auto" | "above" | "below";
    note: string;
    repeat: boolean;
  }) => Promise<void>;
  onUpdateAlert: (
    id: number,
    payload: {
      target_price?: number;
      condition?: "auto" | "above" | "below";
      note?: string;
      repeat?: boolean;
      enabled?: boolean;
    }
  ) => Promise<void>;
  onToggleAlert: (id: number, enabled: boolean) => Promise<void>;
  onDeleteAlert: (id: number) => Promise<void>;
  onAddWatchSymbol: (symbol: string) => Promise<void>;
  onRemoveWatchSymbol: (symbol: string) => Promise<void>;
  onTestAlert: (symbol: string) => Promise<void>;
}

export const StandaloneAlertsView: React.FC<Props> = ({
  account,
  wsConnected,
  alerts,
  alertEvents,
  watchlist,
  watchedQuotes,
  defaultSymbol,
  activeAlertPopup,
  ringEnabled,
  popupEnabled,
  liveBarEnabled,
  isAndroid,
  onConnectMt5,
  onToggleRing,
  onTogglePopup,
  onToggleLiveBar,
  onDismissRinging,
  onCreateAlert,
  onUpdateAlert,
  onToggleAlert,
  onDeleteAlert,
  onAddWatchSymbol,
  onRemoveWatchSymbol,
  onTestAlert,
}) => {
  const [symbolQuery, setSymbolQuery] = useState(defaultSymbol || "XAUUSD");
  const [symbolSuggestions, setSymbolSuggestions] = useState<string[]>([]);
  const [targetPrice, setTargetPrice] = useState("");
  const [condition, setCondition] = useState<"auto" | "above" | "below">("auto");
  const [note, setNote] = useState("");
  const [repeat, setRepeat] = useState(false);
  // Default to "active" so only activated alerts appear right away
  const [tab, setTab] = useState<"active" | "paused" | "events">("active");

  // Inline editing state (synced vice versa with Trade Bridge)
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editPrice, setEditPrice] = useState("");
  const [editCond, setEditCond] = useState<"auto" | "above" | "below">("auto");
  const [editNote, setEditNote] = useState("");
  const [editRepeat, setEditRepeat] = useState(false);

  const searchQ = symbolQuery.trim();

  useEffect(() => {
    let active = true;
    apiFetch<{ symbols: string[] }>(`/api/symbols?q=${encodeURIComponent(searchQ)}`)
      .then((res) => {
        if (active) setSymbolSuggestions(res.symbols.slice(0, 35));
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [searchQ]);

  const activeAlerts = useMemo(() => alerts.filter((a) => a.enabled), [alerts]);
  const pausedAlerts = useMemo(() => alerts.filter((a) => !a.enabled), [alerts]);

  const quickSymbols = useMemo(() => {
    const out: string[] = [];
    const seen = new Set<string>();
    const add = (s: string) => {
      const t = s.trim();
      if (t && !seen.has(t)) {
        seen.add(t);
        out.push(t);
      }
    };
    activeAlerts.forEach((a) => add(a.symbol));
    watchlist.forEach(add);
    Object.keys(watchedQuotes).forEach(add);
    return out.slice(0, 12);
  }, [activeAlerts, watchlist, watchedQuotes]);

  const liveQ = watchedQuotes[symbolQuery];
  const visibleAlerts = tab === "active" ? activeAlerts : pausedAlerts;

  const nudgePrice = (pctDelta: number) => {
    const base = Number(targetPrice) > 0 ? Number(targetPrice) : liveQ?.bid || 0;
    if (base <= 0) return;
    const digits = liveQ?.digits ?? 2;
    setTargetPrice((base * (1 + pctDelta)).toFixed(digits));
  };

  return (
    <div>
      {/* Dedicated Alerts Topbar */}
      <header className="topbar">
        <div className="topbar-left">
          <div className="brand-pill">
            <BellRing size={17} color="#f5b041" />
            <span>TRADE ALERTS</span>
          </div>

          <button
            className={`conn-pill ${account.connected ? "ok" : "err"}`}
            onClick={onConnectMt5}
            title={account.status_message}
          >
            <span className="dot" />
            <span>
              {account.connected
                ? `MT5 Live (${account.server} • ${account.ping_ms}ms)`
                : "Connect MT5"}
            </span>
          </button>

          <span
            className="conn-pill sim"
            title={wsConnected ? "Live 5Hz sync stream active" : "Reconnecting live stream..."}
            style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
          >
            <span
              style={{
                width: 7,
                height: 7,
                borderRadius: "50%",
                background: wsConnected ? "#10b981" : "#f59e0b",
                display: "inline-block",
              }}
            />
            <span>2-Way Sync • {activeAlerts.length} Active</span>
          </span>
        </div>

        <div className="topbar-actions">
          <button
            className={`icon-btn ${ringEnabled ? "active" : ""}`}
            onClick={onToggleRing}
          >
            {ringEnabled ? <Volume2 size={14} /> : <VolumeX size={14} />}
            <span>Ring: {ringEnabled ? "ON" : "OFF"}</span>
          </button>

          <button
            className={`icon-btn ${popupEnabled ? "active" : ""}`}
            onClick={onTogglePopup}
          >
            <Bell size={14} />
            <span>Popup: {popupEnabled ? "ON" : "OFF"}</span>
          </button>

          {isAndroid && (
            <button
              className={`icon-btn ${liveBarEnabled ? "active" : ""}`}
              onClick={onToggleLiveBar}
            >
              <span>Alert Panel: {liveBarEnabled ? "ON" : "OFF"}</span>
            </button>
          )}

          <button
            className="icon-btn"
            style={{ borderColor: "var(--gold)", color: "var(--gold)" }}
            onClick={() => onTestAlert(symbolQuery || quickSymbols[0] || "XAUUSD")}
          >
            <BellRing size={14} />
            <span>Test Alert</span>
          </button>
        </div>
      </header>

      <main className="main-container" style={{ maxWidth: 860 }}>
        {activeAlertPopup && (
          <div className="alert-banner num" style={{ marginBottom: 12, borderRadius: 12 }}>
            <div>
              <strong style={{ fontSize: 15 }}>
                🔔 PRICE ALERT: {activeAlertPopup.symbol}{" "}
                {activeAlertPopup.condition === "above" ? "≥" : "≤"}{" "}
                {activeAlertPopup.target_price}
              </strong>
              <div style={{ fontSize: 12.5, opacity: 0.95 }}>
                Triggered at <strong>{activeAlertPopup.trigger_price}</strong>
                {activeAlertPopup.note ? ` • ${activeAlertPopup.note}` : ""}
              </div>
            </div>
            <button
              className="alert-dismiss-btn"
              onClick={() => onDismissRinging(activeAlertPopup.id)}
            >
              Dismiss / Stop Ring
            </button>
          </div>
        )}

        {/* 1. Activated Trade Alerts List (Front & Center — Modify / Pause / Delete) */}
        <section className="inst-card" style={{ marginBottom: 14, padding: 14, gap: 10 }}>
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 8,
            }}
          >
            <div className="scope-toggle">
              <button
                className={`scope-btn ${tab === "active" ? "active" : ""}`}
                onClick={() => setTab("active")}
              >
                Active Alerts ({activeAlerts.length})
              </button>
              <button
                className={`scope-btn ${tab === "paused" ? "active" : ""}`}
                onClick={() => setTab("paused")}
              >
                Paused ({pausedAlerts.length})
              </button>
              <button
                className={`scope-btn ${tab === "events" ? "active" : ""}`}
                onClick={() => setTab("events")}
              >
                Triggered Log ({alertEvents.length})
              </button>
            </div>
            <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
              Cross-synced with Trade Bridge
            </span>
          </div>

          {tab === "events" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {alertEvents.length === 0 ? (
                <div style={{ color: "var(--text-muted)", fontSize: 12.5, padding: 14, textAlign: "center" }}>
                  No alerts have triggered yet.
                </div>
              ) : (
                alertEvents.map((ev) => (
                  <div
                    key={ev.id}
                    className="num"
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      padding: "8px 10px",
                      borderRadius: 10,
                      background: "var(--bg-input)",
                      border: `1px solid ${ev.acknowledged ? "var(--border)" : "var(--gold)"}`,
                    }}
                  >
                    <div>
                      <div style={{ fontSize: 13, fontWeight: 700 }}>
                        <span style={{ color: "var(--gold)" }}>{ev.symbol}</span>{" "}
                        {ev.condition === "above" ? "≥" : "≤"} {ev.target_price} → Hit{" "}
                        <strong style={{ color: "#6ee7b7" }}>{ev.trigger_price}</strong>
                      </div>
                      <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                        {new Date(ev.ts * 1000).toLocaleString()}
                        {ev.note ? ` • ${ev.note}` : ""}
                      </div>
                    </div>

                    {ev.acknowledged ? (
                      <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Dismissed</span>
                    ) : (
                      <button
                        className="icon-btn active"
                        onClick={() => onDismissRinging(ev.id)}
                      >
                        <Check size={12} />
                        <span>Ack / Stop</span>
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {visibleAlerts.length === 0 ? (
                <div style={{ color: "var(--text-muted)", fontSize: 12.5, padding: 14, textAlign: "center" }}>
                  {tab === "active"
                    ? "No active price alerts right now. Create one below — it syncs live with Trade Bridge."
                    : "No paused alerts."}
                </div>
              ) : (
                visibleAlerts.map((a) => {
                  const q = watchedQuotes[a.symbol];
                  const cur = q?.bid || a.last_price;
                  const digits = q?.digits ?? 2;
                  const diff = cur > 0 ? a.target_price - cur : 0;
                  const isEditing = editingId === a.id;

                  if (isEditing) {
                    return (
                      <div
                        key={a.id}
                        style={{
                          padding: 10,
                          borderRadius: 10,
                          background: "var(--bg-panel)",
                          border: "1px solid var(--gold)",
                          display: "flex",
                          flexWrap: "wrap",
                          gap: 8,
                          alignItems: "center",
                        }}
                      >
                        <strong style={{ color: "var(--gold)", minWidth: 72 }}>{a.symbol}</strong>
                        <select
                          className="symbol-select"
                          value={editCond}
                          onChange={(e) =>
                            setEditCond(e.target.value as "auto" | "above" | "below")
                          }
                        >
                          <option value="auto">Auto</option>
                          <option value="above">≥ Above</option>
                          <option value="below">≤ Below</option>
                        </select>
                        <input
                          className="price-input num"
                          style={{ width: 120, padding: "5px 8px" }}
                          type="number"
                          step="any"
                          value={editPrice}
                          onChange={(e) => setEditPrice(e.target.value)}
                        />
                        <input
                          className="price-input"
                          style={{ flex: 1, minWidth: 140, padding: "5px 8px" }}
                          value={editNote}
                          onChange={(e) => setEditNote(e.target.value)}
                          placeholder="Note"
                        />
                        <label className="checkbox-row">
                          <input
                            type="checkbox"
                            checked={editRepeat}
                            onChange={(e) => setEditRepeat(e.target.checked)}
                          />
                          <span>Repeat</span>
                        </label>
                        <button
                          className="icon-btn active"
                          onClick={async () => {
                            const tp = Number(editPrice);
                            if (!Number.isFinite(tp) || tp <= 0) return;
                            await onUpdateAlert(a.id, {
                              target_price: tp,
                              condition: editCond,
                              note: editNote,
                              repeat: editRepeat,
                            });
                            setEditingId(null);
                          }}
                        >
                          <Check size={13} />
                          <span>Save</span>
                        </button>
                        <button className="icon-btn" onClick={() => setEditingId(null)}>
                          <X size={13} />
                        </button>
                      </div>
                    );
                  }

                  return (
                    <div
                      key={a.id}
                      className="num"
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 8,
                        padding: "9px 11px",
                        borderRadius: 10,
                        background: "var(--bg-input)",
                        border: `1px solid ${a.enabled ? "var(--border-bright)" : "var(--border)"}`,
                        opacity: a.enabled ? 1 : 0.68,
                      }}
                    >
                      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                        <div style={{ fontSize: 13.5, fontWeight: 700 }}>
                          <span style={{ color: "var(--gold)" }}>{a.symbol}</span>{" "}
                          <span>{a.condition === "above" ? "≥" : "≤"}</span>{" "}
                          <span>{a.target_price}</span>
                          {a.repeat && (
                            <span style={{ marginLeft: 6, fontSize: 10, color: "var(--cyan)" }}>
                              REPEAT
                            </span>
                          )}
                        </div>
                        <div style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                          {cur > 0 ? `Now: ${cur.toFixed(digits)} (${diff >= 0 ? "+" : ""}${diff.toFixed(digits)} away) • ` : ""}
                          {a.note ? `${a.note} • ` : ""}
                          Triggered {a.triggered_count}x
                        </div>
                      </div>

                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <button
                          className="icon-btn"
                          title="Modify alert"
                          onClick={() => {
                            setEditingId(a.id);
                            setEditPrice(String(a.target_price));
                            setEditCond((a.condition as "above" | "below") || "auto");
                            setEditNote(a.note);
                            setEditRepeat(a.repeat);
                          }}
                        >
                          <Edit3 size={12} />
                        </button>
                        <button
                          className={`icon-btn ${a.enabled ? "active" : ""}`}
                          onClick={() => onToggleAlert(a.id, !a.enabled)}
                        >
                          {a.enabled ? "ON" : "OFF"}
                        </button>
                        <button
                          className="close-mini-btn"
                          onClick={() => onDeleteAlert(a.id)}
                          title="Delete alert"
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </section>

        {/* 2. Create New Shared Alert (Any Instrument Needed) */}
        <section className="inst-card" style={{ padding: 14, gap: 10 }}>
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
            <strong style={{ fontSize: 14, color: "var(--gold)" }}>
              Create New Price Alert
            </strong>
            {liveQ && (
              <span className="num" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                {symbolQuery} Bid: <strong style={{ color: "#fff" }}>{liveQ.bid.toFixed(liveQ.digits)}</strong>{" "}
                • Ask: <strong>{liveQ.ask.toFixed(liveQ.digits)}</strong>
              </span>
            )}
          </div>

          {quickSymbols.length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
              {quickSymbols.map((sym) => {
                const q = watchedQuotes[sym];
                const activeSel = symbolQuery === sym;
                const canUnwatch = watchlist.includes(sym) && !activeAlerts.some((a) => a.symbol === sym);
                return (
                  <button
                    key={sym}
                    className={`chip-btn num ${activeSel ? "active" : ""}`}
                    style={{ display: "inline-flex", alignItems: "center", gap: 5 }}
                    onClick={() => setSymbolQuery(sym)}
                  >
                    <strong>{sym}</strong>
                    {q && <span style={{ opacity: 0.85 }}>{q.bid.toFixed(q.digits)}</span>}
                    {canUnwatch && (
                      <span
                        title={`Remove ${sym}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          onRemoveWatchSymbol(sym);
                        }}
                        style={{ marginLeft: 2, opacity: 0.7 }}
                      >
                        ×
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          )}

          <datalist id="ta-symbol-list">
            {symbolSuggestions.map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>

          <div className="field-grid">
            <div className="field">
              <label>Instrument / Symbol</label>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  list="ta-symbol-list"
                  style={{ flex: 1 }}
                  value={symbolQuery}
                  onChange={(e) => setSymbolQuery(e.target.value.trim())}
                  placeholder="XAUUSD, BTCUSDT, EURUSD..."
                />
                {symbolQuery && !watchlist.includes(symbolQuery) && (
                  <button
                    className="icon-btn"
                    title="Watch live price for this symbol"
                    onClick={() => onAddWatchSymbol(symbolQuery)}
                  >
                    + Watch
                  </button>
                )}
              </div>
            </div>

            <div className="field">
              <label>Target Price</label>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  className="num"
                  style={{ flex: 1 }}
                  type="number"
                  step="any"
                  value={targetPrice}
                  onChange={(e) => setTargetPrice(e.target.value)}
                  placeholder="Enter target price"
                />
                {liveQ && (
                  <button
                    className="icon-btn"
                    title="Fill current Bid"
                    onClick={() => setTargetPrice(liveQ.bid.toFixed(liveQ.digits))}
                  >
                    <RefreshCw size={12} />
                    <span>Bid</span>
                  </button>
                )}
              </div>
            </div>

            <div className="field">
              <label>Condition</label>
              <select
                value={condition}
                onChange={(e) =>
                  setCondition(e.target.value as "auto" | "above" | "below")
                }
              >
                <option value="auto">Auto (Above/Below live price)</option>
                <option value="above">Cross Above (&gt;= Target)</option>
                <option value="below">Cross Below (&lt;= Target)</option>
              </select>
            </div>

            <div className="field">
              <label>Setup Note</label>
              <input
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="e.g. Breakout / Key level"
              />
            </div>
          </div>

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              {liveQ && (
                <>
                  <button className="chip-btn" onClick={() => nudgePrice(-0.005)}>-0.5%</button>
                  <button className="chip-btn" onClick={() => nudgePrice(-0.002)}>-0.2%</button>
                  <button className="chip-btn" onClick={() => nudgePrice(0.002)}>+0.2%</button>
                  <button className="chip-btn" onClick={() => nudgePrice(0.005)}>+0.5%</button>
                </>
              )}
              <label className="checkbox-row" style={{ marginLeft: 4 }}>
                <input
                  type="checkbox"
                  checked={repeat}
                  onChange={(e) => setRepeat(e.target.checked)}
                />
                <span>Repeat (30s cooldown)</span>
              </label>
            </div>

            <button
              className="primary-btn"
              style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
              onClick={async () => {
                const priceNum = Number(targetPrice);
                if (!symbolQuery || !Number.isFinite(priceNum) || priceNum <= 0) return;
                await onCreateAlert({
                  symbol: symbolQuery,
                  target_price: priceNum,
                  condition,
                  note,
                  repeat,
                });
                setTargetPrice("");
                setNote("");
                setTab("active");
              }}
            >
              <Plus size={15} />
              <span>Add Price Alert</span>
            </button>
          </div>
        </section>
      </main>
    </div>
  );
};
