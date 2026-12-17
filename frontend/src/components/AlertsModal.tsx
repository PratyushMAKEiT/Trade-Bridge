import React, { useEffect, useState } from "react";
import { Bell, BellRing, Check, Edit3, Plus, Trash2, Volume2, VolumeX, X } from "lucide-react";
import { apiFetch } from "../api";
import { PriceAlert, WatchedQuote } from "../types";

interface Props {
  open: boolean;
  defaultSymbol: string;
  alerts: PriceAlert[];
  watchedQuotes: Record<string, WatchedQuote>;
  ringEnabled: boolean;
  popupEnabled: boolean;
  liveBarEnabled: boolean;
  isAndroid: boolean;
  onToggleRing: () => void;
  onTogglePopup: () => void;
  onToggleLiveBar: () => void;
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
  onTestAlert: (symbol: string) => Promise<void>;
  onClose: () => void;
}

export const AlertsModal: React.FC<Props> = ({
  open,
  defaultSymbol,
  alerts,
  watchedQuotes,
  ringEnabled,
  popupEnabled,
  liveBarEnabled,
  isAndroid,
  onToggleRing,
  onTogglePopup,
  onToggleLiveBar,
  onCreateAlert,
  onUpdateAlert,
  onToggleAlert,
  onDeleteAlert,
  onTestAlert,
  onClose,
}) => {
  const [symbolQuery, setSymbolQuery] = useState(defaultSymbol || "XAUUSDp");
  const [symbolSuggestions, setSymbolSuggestions] = useState<string[]>([]);
  const [targetPrice, setTargetPrice] = useState("");
  const [condition, setCondition] = useState<"auto" | "above" | "below">("auto");
  const [note, setNote] = useState("");
  const [repeat, setRepeat] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editPrice, setEditPrice] = useState("");
  const [editNote, setEditNote] = useState("");

  useEffect(() => {
    if (open && defaultSymbol) {
      setSymbolQuery(defaultSymbol);
    }
  }, [open, defaultSymbol]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    const q = symbolQuery.trim();
    apiFetch<{ symbols: string[] }>(`/api/symbols?q=${encodeURIComponent(q)}`)
      .then((res) => {
        if (active) setSymbolSuggestions(res.symbols.slice(0, 30));
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [open, symbolQuery]);

  if (!open) return null;

  const liveQ = watchedQuotes[symbolQuery];

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 620 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <BellRing size={17} color="#f5b041" />
            <strong>Price Alerts (All MT5 Symbols)</strong>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        {/* Toggleable Notification & Alert Controls */}
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: 8,
            background: "var(--bg-panel)",
            border: "1px solid var(--border)",
            borderRadius: 10,
            padding: "8px 10px",
          }}
        >
          <button
            className={`icon-btn ${ringEnabled ? "active" : ""}`}
            onClick={onToggleRing}
          >
            {ringEnabled ? <Volume2 size={13} /> : <VolumeX size={13} />}
            <span>Alert Ring: {ringEnabled ? "ON" : "OFF"}</span>
          </button>

          <button
            className={`icon-btn ${popupEnabled ? "active" : ""}`}
            onClick={onTogglePopup}
          >
            <Bell size={13} />
            <span>Popup Alert: {popupEnabled ? "ON" : "OFF"}</span>
          </button>

          {isAndroid && (
            <button
              className={`icon-btn ${liveBarEnabled ? "active" : ""}`}
              onClick={onToggleLiveBar}
            >
              <span>Samsung Trade Bar: {liveBarEnabled ? "ON" : "OFF"}</span>
            </button>
          )}

          <button
            className="icon-btn"
            style={{ marginLeft: "auto", borderColor: "var(--gold)", color: "var(--gold)" }}
            onClick={() => onTestAlert(symbolQuery || "XAUUSDp")}
          >
            <BellRing size={13} />
            <span>Test Ring &amp; Popup</span>
          </button>
        </div>

        {/* Create Alert Form */}
        <div
          style={{
            background: "var(--bg-panel)",
            border: "1px solid var(--border)",
            borderRadius: 12,
            padding: 12,
            display: "flex",
            flexDirection: "column",
            gap: 10,
          }}
        >
          <div className="field-grid">
            <div className="field">
              <label>Symbol (type to search any MT5 symbol)</label>
              <input
                list="tb-symbol-list"
                value={symbolQuery}
                onChange={(e) => setSymbolQuery(e.target.value.trim())}
                placeholder="e.g. XAUUSDp, BTCUSDTp, EURUSDp"
              />
              <datalist id="tb-symbol-list">
                {symbolSuggestions.map((s) => (
                  <option key={s} value={s} />
                ))}
              </datalist>
            </div>

            <div className="field">
              <label>
                Target Price {liveQ ? `(Live Bid: ${liveQ.bid.toFixed(liveQ.digits)})` : ""}
              </label>
              <input
                className="num"
                type="number"
                step="any"
                value={targetPrice}
                onChange={(e) => setTargetPrice(e.target.value)}
                placeholder="Enter exact alert price"
              />
            </div>

            <div className="field">
              <label>Trigger Condition</label>
              <select
                value={condition}
                onChange={(e) =>
                  setCondition(e.target.value as "auto" | "above" | "below")
                }
              >
                <option value="auto">Auto (Cross Above or Below live price)</option>
                <option value="above">Cross Above (&gt;= Target)</option>
                <option value="below">Cross Below (&lt;= Target)</option>
              </select>
            </div>

            <div className="field">
              <label>Note / Setup Label</label>
              <input
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="e.g. Liquidity sweep / Entry zone"
              />
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={repeat}
                onChange={(e) => setRepeat(e.target.checked)}
              />
              <span>Repeat alert (30s cooldown)</span>
            </label>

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
              }}
            >
              <Plus size={15} />
              <span>Add Price Alert</span>
            </button>
          </div>
        </div>

        {/* Alerts List */}
        <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 250, overflowY: "auto" }}>
          {alerts.length === 0 ? (
            <div style={{ color: "var(--text-muted)", fontSize: 12.5, textAlign: "center", padding: 14 }}>
              No price alerts yet. Add an alert for XAU, BTC, or any MT5 symbol above.
            </div>
          ) : (
            alerts.map((a) => {
              const q = watchedQuotes[a.symbol];
              const cur = q?.bid || a.last_price;
              const digits = q?.digits ?? 2;
              return (
                <div
                  key={a.id}
                  className="num"
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    padding: "8px 10px",
                    borderRadius: 10,
                    background: "var(--bg-input)",
                    border: `1px solid ${a.enabled ? "var(--border-bright)" : "var(--border)"}`,
                    opacity: a.enabled ? 1 : 0.6,
                  }}
                >
                  <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                    <div style={{ fontSize: 13, fontWeight: 700 }}>
                      <span style={{ color: "var(--gold)" }}>{a.symbol}</span>{" "}
                      <span>{a.condition === "above" ? "≥" : "≤"}</span>{" "}
                      <span>{a.target_price}</span>
                      {a.repeat && (
                        <span style={{ marginLeft: 6, fontSize: 10, color: "var(--cyan)" }}>
                          REPEAT
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                      {cur > 0 ? `Now: ${cur.toFixed(digits)} • ` : ""}
                      {a.note ? `${a.note} • ` : ""}
                      Triggered {a.triggered_count}x
                    </div>
                  </div>

                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {editingId === a.id ? (
                      <>
                        <input
                          className="price-input num"
                          style={{ width: 92, padding: "3px 6px", fontSize: 12 }}
                          type="number"
                          step="any"
                          value={editPrice}
                          onChange={(e) => setEditPrice(e.target.value)}
                        />
                        <input
                          className="price-input"
                          style={{ width: 95, padding: "3px 6px", fontSize: 11.5 }}
                          value={editNote}
                          onChange={(e) => setEditNote(e.target.value)}
                          placeholder="Note"
                        />
                        <button
                          className="icon-btn active"
                          onClick={async () => {
                            const np = Number(editPrice);
                            if (Number.isFinite(np) && np > 0) {
                              await onUpdateAlert(a.id, { target_price: np, note: editNote });
                            }
                            setEditingId(null);
                          }}
                        >
                          <Check size={12} />
                        </button>
                        <button className="icon-btn" onClick={() => setEditingId(null)}>
                          <X size={12} />
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          className="icon-btn"
                          title="Edit target or note"
                          onClick={() => {
                            setEditingId(a.id);
                            setEditPrice(String(a.target_price));
                            setEditNote(a.note);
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
                      </>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
};
