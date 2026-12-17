import React, { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import {
  apiFetch,
  buildWsUrl,
  initTokenFromUrl,
  setStoredToken,
  UnauthorizedError,
} from "./api";
import { AlertsModal } from "./components/AlertsModal";
import { InstrumentPanel } from "./components/InstrumentPanel";
import { PairingModal } from "./components/PairingModal";
import { SettingsModal, TrailConfigModal } from "./components/SettingsModal";
import { StandaloneAlertsView } from "./components/StandaloneAlertsView";
import { TopAccountBar } from "./components/TopAccountBar";
import {
  isAlertPopupEnabled,
  isAlertRingEnabled,
  isAndroidApp,
  isLiveBarEnabled,
  isSoundEnabled,
  playSound,
  setAlertPopupEnabled,
  setAlertRingEnabled,
  setLiveBarEnabled,
  setSoundEnabled,
  SoundEventType,
  startAlertRing,
  stopAlertRing,
  unlockWebAudio,
} from "./soundEngine";
import {
  AlertEvent,
  BridgeSnapshot,
  Position,
  TrailingConfig,
  UiSettings,
} from "./types";

interface ToastMsg {
  id: number;
  ok: boolean;
  text: string;
}

export function App() {
  const [isAlertsMode] = useState<boolean>(() => {
    const params = new URLSearchParams(window.location.search);
    return (
      window.location.pathname.startsWith("/alerts") ||
      params.get("mode") === "alerts"
    );
  });
  const [snapshot, setSnapshot] = useState<BridgeSnapshot | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [needsPin, setNeedsPin] = useState(false);
  const [pinInput, setPinInput] = useState("");
  const [pinError, setPinError] = useState("");
  const [toasts, setToasts] = useState<ToastMsg[]>([]);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [pairingOpen, setPairingOpen] = useState(false);
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [alertDefaultSymbol, setAlertDefaultSymbol] = useState("XAUUSDp");
  const [trailModalSlot, setTrailModalSlot] = useState<string | null>(null);
  const [auditOpen, setAuditOpen] = useState(false);
  const [fullSettings, setFullSettings] = useState<any>(null);
  const [soundOn, setSoundOn] = useState<boolean>(() => isSoundEnabled());
  const [alertRingOn, setAlertRingOn] = useState<boolean>(() => isAlertRingEnabled());
  const [alertPopupOn, setAlertPopupOn] = useState<boolean>(() => isAlertPopupEnabled());
  const [liveBarOn, setLiveBarOn] = useState<boolean>(() => isLiveBarEnabled());
  const [activeAlertPopup, setActiveAlertPopup] = useState<AlertEvent | null>(null);

  const toastSeq = useRef(1);
  const initializedSnapRef = useRef(false);
  const lastTrailIdRef = useRef(0);
  const lastAlertEventIdRef = useRef(0);
  const prevPositionsRef = useRef<Map<number, Position>>(new Map());
  const prevConnectedRef = useRef(false);
  const lastActionSoundTsRef = useRef(0);

  const pushToast = useCallback((ok: boolean, text: string) => {
    const id = toastSeq.current++;
    setToasts((prev) => [...prev.slice(-4), { id, ok, text }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4200);
  }, []);

  const loadFullSettings = useCallback(async () => {
    try {
      const s = await apiFetch("/api/settings");
      setFullSettings(s);
    } catch {
      // handled elsewhere
    }
  }, []);

  const fetchInitialState = useCallback(async () => {
    try {
      const data = await apiFetch<BridgeSnapshot>("/api/state");
      setSnapshot(data);
      setNeedsPin(false);
      loadFullSettings();
    } catch (err) {
      if (err instanceof UnauthorizedError) {
        setNeedsPin(true);
      }
    }
  }, [loadFullSettings]);

  useEffect(() => {
    initTokenFromUrl();
    fetchInitialState();
  }, [fetchInitialState]);

  useEffect(() => {
    if (needsPin) return;
    let ws: WebSocket | null = null;
    let closedByCleanup = false;
    let retryTimer: number | undefined;

    const connectWs = () => {
      ws = new WebSocket(buildWsUrl());
      ws.onopen = () => setWsConnected(true);
      ws.onmessage = (ev) => {
        try {
          const parsed = JSON.parse(ev.data) as BridgeSnapshot;
          if (parsed && parsed.account) {
            setSnapshot(parsed);
          }
        } catch {
          // ignore malformed frames
        }
      };
      ws.onclose = (ev) => {
        setWsConnected(false);
        if (ev.code === 4401) {
          setNeedsPin(true);
          return;
        }
        if (!closedByCleanup) {
          retryTimer = window.setTimeout(connectWs, 1200);
        }
      };
    };

    connectWs();
    return () => {
      closedByCleanup = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      if (ws) ws.close();
    };
  }, [needsPin]);

  const handleAction = async (
    fn: () => Promise<{ ok?: boolean; message?: string }>,
    soundOnOk?: SoundEventType
  ) => {
    unlockWebAudio();
    try {
      const res = await fn();
      const ok = res?.ok !== false;
      if (ok && soundOnOk) {
        lastActionSoundTsRef.current = Date.now();
        playSound(soundOnOk);
      } else if (!ok) {
        playSound("order_error");
      }
      if (res && typeof res.message === "string" && res.message) {
        pushToast(ok, res.message);
      }
    } catch (err: any) {
      if (err instanceof UnauthorizedError) {
        setNeedsPin(true);
      } else {
        playSound("order_error");
        pushToast(false, err?.message || "Action failed");
      }
    }
  };

  // Automated snapshot diff sound cues (trailing steps, BE lock, external MT5 opens/closes/TP/SL)
  useEffect(() => {
    if (!snapshot) return;
    const currentMap = new Map<number, Position>();
    for (const p of snapshot.positions) {
      currentMap.set(p.ticket, p);
    }
    const maxTrailId = snapshot.trail_events.reduce((m, e) => Math.max(m, e.id), 0);
    const alertEvents = snapshot.alert_events || [];
    const maxAlertEventId = alertEvents.reduce((m, e) => Math.max(m, e.id), 0);

    if (!initializedSnapRef.current) {
      initializedSnapRef.current = true;
      lastTrailIdRef.current = maxTrailId;
      lastAlertEventIdRef.current = maxAlertEventId;
      prevPositionsRef.current = currentMap;
      prevConnectedRef.current = snapshot.account.connected;
      return;
    }

    const newAlerts = alertEvents
      .filter((e) => !e.acknowledged && e.id > lastAlertEventIdRef.current)
      .sort((a, b) => a.id - b.id);
    if (newAlerts.length > 0) {
      lastAlertEventIdRef.current = maxAlertEventId;
      const latestAlert = newAlerts[newAlerts.length - 1];
      if (alertRingOn) {
        startAlertRing(
          latestAlert.symbol,
          latestAlert.target_price,
          latestAlert.trigger_price,
          latestAlert.note
        );
      }
      if (alertPopupOn) {
        setActiveAlertPopup(latestAlert);
      } else {
        pushToast(
          true,
          `PRICE ALERT: ${latestAlert.symbol} hit ${latestAlert.trigger_price} (Target ${latestAlert.target_price})`
        );
      }
    }

    if (activeAlertPopup) {
      const matched = alertEvents.find((e) => e.id === activeAlertPopup.id);
      if (matched?.acknowledged) {
        stopAlertRing();
        setActiveAlertPopup(null);
      }
    }

    if (snapshot.account.connected && !prevConnectedRef.current) {
      playSound("connected");
    }

    if (isAlertsMode) {
      prevPositionsRef.current = currentMap;
      prevConnectedRef.current = snapshot.account.connected;
      return;
    }

    let firedTrailSound = false;
    const newTrailEvents = snapshot.trail_events
      .filter((e) => e.id > lastTrailIdRef.current)
      .sort((a, b) => a.id - b.id);

    if (newTrailEvents.length > 0) {
      lastTrailIdRef.current = maxTrailId;
      const latest = newTrailEvents[newTrailEvents.length - 1];
      firedTrailSound = true;
      playSound(latest.phase === "BREAKEVEN" ? "breakeven_locked" : "trailing_step");
      pushToast(true, `Auto Trail ${latest.symbol} #${latest.ticket}: SL → ${latest.new_sl} (${latest.phase})`);
    }

    const withinManualCooldown = Date.now() - lastActionSoundTsRef.current < 1500;
    if (!withinManualCooldown && !firedTrailSound) {
      let playedDiff = false;
      for (const p of snapshot.positions) {
        const prev = prevPositionsRef.current.get(p.ticket);
        if (!prev) {
          playSound("order_placed");
          playedDiff = true;
          break;
        }
        if (Math.abs(p.sl - prev.sl) > 1e-8 || Math.abs(p.tp - prev.tp) > 1e-8) {
          playSound("position_updated");
          playedDiff = true;
          break;
        }
      }
      if (!playedDiff) {
        for (const [ticket, prev] of prevPositionsRef.current.entries()) {
          if (!currentMap.has(ticket)) {
            playSound(prev.net_profit >= 0 ? "profit_close" : "loss_close");
            break;
          }
        }
      }
    }

    prevPositionsRef.current = currentMap;
    prevConnectedRef.current = snapshot.account.connected;
  }, [snapshot, pushToast, alertRingOn, alertPopupOn, isAlertsMode, activeAlertPopup]);

  if (needsPin) {
    return (
      <div className="modal-backdrop">
        <div className="modal-card" style={{ maxWidth: 360 }}>
          <div className="modal-header">
            <strong>Trade Bridge Remote PIN</strong>
          </div>
          <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-secondary)" }}>
            Enter the 6-digit PIN shown in Trade Bridge Desktop → Mobile QR modal.
          </p>
          <input
            className="price-input num"
            type="password"
            placeholder="6-digit PIN"
            value={pinInput}
            onChange={(e) => setPinInput(e.target.value)}
          />
          {pinError && <div style={{ color: "#f87171", fontSize: 12 }}>{pinError}</div>}
          <button
            className="primary-btn"
            onClick={async () => {
              setPinError("");
              try {
                const res = await apiFetch<{ ok: boolean; token: string }>("/api/auth/verify", {
                  method: "POST",
                  body: JSON.stringify({ pin: pinInput }),
                });
                if (res.ok) {
                  setStoredToken(res.token);
                  setNeedsPin(false);
                  fetchInitialState();
                }
              } catch (e: any) {
                setPinError(e.message || "Invalid PIN");
              }
            }}
          >
            Unlock Remote Terminal
          </button>
        </div>
      </div>
    );
  }

  if (!snapshot) {
    return (
      <div
        style={{
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          color: "var(--text-secondary)",
        }}
      >
        Connecting to Trade Bridge MT5 Executer...
      </div>
    );
  }

  const { account, instruments, positions, pending_orders, trail_events, ui_settings } =
    snapshot;
  const alerts = snapshot.alerts || [];
  const alertEvents = snapshot.alert_events || [];
  const alertWatchlist = snapshot.alert_watchlist || [];
  const watchedQuotes = snapshot.watched_quotes || {};
  const activeAlertCount = alerts.filter((a) => a.enabled).length;

  const slotIds = ["xau", "btc"].filter((k) => instruments[k]);
  const trailModalPreset = trailModalSlot ? instruments[trailModalSlot]?.preset ?? null : null;

  if (isAlertsMode) {
    return (
      <>
        <StandaloneAlertsView
          account={account}
          wsConnected={wsConnected}
          alerts={alerts}
          alertEvents={alertEvents}
          watchlist={alertWatchlist}
          watchedQuotes={watchedQuotes}
          defaultSymbol={instruments.xau?.resolved_symbol || "XAUUSD"}
          activeAlertPopup={activeAlertPopup}
          ringEnabled={alertRingOn}
          popupEnabled={alertPopupOn}
          liveBarEnabled={liveBarOn}
          isAndroid={isAndroidApp()}
          onConnectMt5={() =>
            handleAction(
              async () => {
                const r = await apiFetch("/api/mt5/connect?launch=true", { method: "POST" });
                return {
                  ok: r.ok,
                  message: r.account?.status_message || "MT5 connection refreshed",
                };
              },
              "connected"
            )
          }
          onToggleRing={() => {
            const n = !alertRingOn;
            setAlertRingEnabled(n);
            setAlertRingOn(n);
          }}
          onTogglePopup={() => {
            const n = !alertPopupOn;
            setAlertPopupEnabled(n);
            setAlertPopupOn(n);
            if (!n) setActiveAlertPopup(null);
          }}
          onToggleLiveBar={() => {
            const n = !liveBarOn;
            setLiveBarEnabled(n);
            setLiveBarOn(n);
          }}
          onDismissRinging={async (evId) => {
            stopAlertRing();
            setActiveAlertPopup(null);
            try {
              await apiFetch(`/api/alerts/events/${evId}/ack`, { method: "POST" });
            } catch {
              // ignore
            }
          }}
          onCreateAlert={(payload) =>
            handleAction(
              () =>
                apiFetch("/api/alerts", {
                  method: "POST",
                  body: JSON.stringify(payload),
                }),
              "position_updated"
            )
          }
          onUpdateAlert={(id, payload) =>
            handleAction(
              () =>
                apiFetch(`/api/alerts/${id}`, {
                  method: "PUT",
                  body: JSON.stringify(payload),
                }),
              "position_updated"
            )
          }
          onToggleAlert={(id, enabled) =>
            handleAction(
              () =>
                apiFetch(`/api/alerts/${id}/toggle`, {
                  method: "POST",
                  body: JSON.stringify({ enabled }),
                }),
              "position_updated"
            )
          }
          onDeleteAlert={(id) =>
            handleAction(
              () =>
                apiFetch(`/api/alerts/${id}`, {
                  method: "DELETE",
                }),
              "position_updated"
            )
          }
          onAddWatchSymbol={(symbol) =>
            handleAction(
              () =>
                apiFetch("/api/alerts/watchlist", {
                  method: "POST",
                  body: JSON.stringify({ symbol }),
                }),
              "position_updated"
            )
          }
          onRemoveWatchSymbol={(symbol) =>
            handleAction(
              () =>
                apiFetch(`/api/alerts/watchlist/${encodeURIComponent(symbol)}`, {
                  method: "DELETE",
                }),
              "position_updated"
            )
          }
          onTestAlert={(symStr) =>
            handleAction(() =>
              apiFetch("/api/alerts/test", {
                method: "POST",
                body: JSON.stringify({ symbol: symStr }),
              })
            )
          }
        />

        <div className="toast-stack">
          {toasts.map((t) => (
            <div key={t.id} className={`toast ${t.ok ? "ok" : "err"}`}>
              {t.text}
            </div>
          ))}
        </div>
      </>
    );
  }

  return (
    <div>
      <TopAccountBar
        account={account}
        uiSettings={ui_settings}
        wsConnected={wsConnected}
        soundOn={soundOn}
        activeAlertCount={activeAlertCount}
        ringingAlert={activeAlertPopup !== null}
        onToggleSound={() => {
          const next = !soundOn;
          setSoundEnabled(next);
          setSoundOn(next);
          if (next) {
            playSound("position_updated");
            pushToast(true, "Sound feedback enabled");
          } else {
            pushToast(true, "Sound feedback muted");
          }
        }}
        onOpenAlerts={() => {
          setAlertDefaultSymbol(instruments.xau?.resolved_symbol || "XAUUSDp");
          setAlertsOpen(true);
        }}
        onConnectMt5={() =>
          handleAction(
            async () => {
              const r = await apiFetch("/api/mt5/connect?launch=true", { method: "POST" });
              return {
                ok: r.ok,
                message: r.account?.status_message || "MT5 connection refreshed",
              };
            },
            "connected"
          )
        }
        onChangeLayout={(mode: UiSettings["layout_mode"]) =>
          handleAction(() =>
            apiFetch("/api/settings", {
              method: "POST",
              body: JSON.stringify({ layout_mode: mode }),
            })
          )
        }
        onToggleConfirm={() =>
          handleAction(() =>
            apiFetch("/api/settings", {
              method: "POST",
              body: JSON.stringify({ confirm_orders: !ui_settings.confirm_orders }),
            })
          )
        }
        onOpenPairing={() => setPairingOpen(true)}
        onOpenSettings={() => {
          loadFullSettings();
          setSettingsOpen(true);
        }}
        onCloseAll={() => {
          if (positions.length === 0) {
            pushToast(false, "No open positions to close");
            return;
          }
          if (
            !window.confirm(
              `Close ALL ${positions.length} open position(s) at market price?`
            )
          ) {
            return;
          }
          handleAction(
            () =>
              apiFetch("/api/positions/close", {
                method: "POST",
                body: JSON.stringify({ tickets: [] }),
              }),
            "profit_close"
          );
        }}
      />

      <main className="main-container">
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
              onClick={async () => {
                const evId = activeAlertPopup.id;
                stopAlertRing();
                setActiveAlertPopup(null);
                try {
                  await apiFetch(`/api/alerts/events/${evId}/ack`, { method: "POST" });
                } catch {
                  // ignore
                }
              }}
            >
              Dismiss / Stop Ring
            </button>
          </div>
        )}
        <div className={`cards-grid ${ui_settings.layout_mode}`}>
          {slotIds.map((slotId) => {
            const card = instruments[slotId];
            const sym = card.resolved_symbol;
            const slotPositions = positions.filter(
              (p) => p.slot_id === slotId || (sym && p.symbol === sym)
            );
            const slotPending = pending_orders.filter((o) => sym && o.symbol === sym);

            return (
              <InstrumentPanel
                key={slotId}
                slotId={slotId}
                card={card}
                account={account}
                positions={slotPositions}
                pendingOrders={slotPending}
                confirmOrders={ui_settings.confirm_orders}
                onPlaceOrder={(payload) =>
                  handleAction(
                    () =>
                      apiFetch("/api/orders/market", {
                        method: "POST",
                        body: JSON.stringify(payload),
                      }),
                    "order_placed"
                  )
                }
                onPartialClose={(sid, symbol, tickets, percent) =>
                  handleAction(
                    () =>
                      apiFetch("/api/positions/partial-close", {
                        method: "POST",
                        body: JSON.stringify({ slot_id: sid, symbol, tickets, percent }),
                      }),
                    "profit_close"
                  )
                }
                onBreakeven={(sid, symbol, tickets) =>
                  handleAction(
                    () =>
                      apiFetch("/api/positions/breakeven", {
                        method: "POST",
                        body: JSON.stringify({ slot_id: sid, symbol, tickets }),
                      }),
                    "breakeven_locked"
                  )
                }
                onToggleTrailing={(sid, tickets, enabled) =>
                  handleAction(
                    () =>
                      apiFetch("/api/trailing/toggle", {
                        method: "POST",
                        body: JSON.stringify({ slot_id: sid, tickets, enabled }),
                      }),
                    "position_updated"
                  )
                }
                onModifySlTp={(tickets, sl, tp) =>
                  handleAction(
                    () =>
                      apiFetch("/api/positions/modify", {
                        method: "POST",
                        body: JSON.stringify({ tickets, sl, tp }),
                      }),
                    "position_updated"
                  )
                }
                onCloseTickets={(tickets, symbol = "") =>
                  handleAction(
                    () =>
                      apiFetch("/api/positions/close", {
                        method: "POST",
                        body: JSON.stringify({ tickets, symbol }),
                      }),
                    "profit_close"
                  )
                }
                onCancelPending={(ticket) =>
                  handleAction(
                    () =>
                      apiFetch("/api/orders/cancel", {
                        method: "POST",
                        body: JSON.stringify({ ticket }),
                      }),
                    "position_updated"
                  )
                }
                onSelectSymbol={(sid, symbol) =>
                  handleAction(
                    () =>
                      apiFetch("/api/settings", {
                        method: "POST",
                        body: JSON.stringify({
                          instruments: { [sid]: { preferred_symbol: symbol } },
                        }),
                      }),
                    "position_updated"
                  )
                }
                onToggleAutoTrailNew={(sid, enabled) =>
                  handleAction(
                    async () => {
                      await apiFetch("/api/settings", {
                        method: "POST",
                        body: JSON.stringify({
                          instruments: { [sid]: { auto_trail_new_trades: enabled } },
                        }),
                      });
                      return {
                        ok: true,
                        message: `Auto-Trail New Trades ${enabled ? "ON" : "OFF"} for ${card.preset.display_name}`,
                      };
                    },
                    "position_updated"
                  )
                }
                onOpenTrailConfig={(sid) => setTrailModalSlot(sid)}
                onOpenAlertsForSymbol={(symStr) => {
                  setAlertDefaultSymbol(symStr);
                  setAlertsOpen(true);
                }}
              />
            );
          })}
        </div>

        {/* Trailing SL Audit Log Drawer */}
        <div className="audit-bar">
          <div className="audit-header" onClick={() => setAuditOpen((o) => !o)}>
            <span>Smart Trailing SL Activity Log ({trail_events.length})</span>
            {auditOpen ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
          </div>
          {auditOpen && (
            <div className="audit-list num">
              {trail_events.length === 0 ? (
                <div style={{ color: "var(--text-muted)", padding: "6px 0" }}>
                  No automated SL adjustments logged yet.
                </div>
              ) : (
                trail_events.map((ev) => (
                  <div key={ev.id} className="audit-row">
                    <span>
                      <strong>{ev.symbol}</strong> #{ev.ticket} [{ev.phase}]
                    </span>
                    <span>
                      {ev.old_sl} → <strong>{ev.new_sl}</strong> (@ {ev.market_price})
                    </span>
                    <span style={{ color: "var(--text-muted)" }}>
                      {new Date(ev.ts * 1000).toLocaleTimeString()}
                    </span>
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </main>

      <SettingsModal
        open={settingsOpen}
        uiSettings={ui_settings}
        autoLaunchMt5={Boolean(fullSettings?.auto_launch_mt5)}
        mt5Portable={Boolean(fullSettings?.mt5_portable)}
        onClose={() => setSettingsOpen(false)}
        onSave={(patch) =>
          handleAction(
            async () => {
              await apiFetch("/api/settings", {
                method: "POST",
                body: JSON.stringify(patch),
              });
              await loadFullSettings();
              return { ok: true, message: "Settings saved" };
            },
            "position_updated"
          )
        }
      />

      <TrailConfigModal
        open={trailModalSlot !== null}
        preset={trailModalPreset}
        onClose={() => setTrailModalSlot(null)}
        onSave={(sid, trailing: TrailingConfig) =>
          handleAction(
            async () => {
              await apiFetch("/api/settings", {
                method: "POST",
                body: JSON.stringify({
                  instruments: { [sid]: { trailing } },
                }),
              });
              return { ok: true, message: "Trailing strategy updated" };
            },
            "position_updated"
          )
        }
      />

      <PairingModal open={pairingOpen} onClose={() => setPairingOpen(false)} />

      <AlertsModal
        open={alertsOpen}
        defaultSymbol={alertDefaultSymbol}
        alerts={alerts}
        watchedQuotes={watchedQuotes}
        ringEnabled={alertRingOn}
        popupEnabled={alertPopupOn}
        liveBarEnabled={liveBarOn}
        isAndroid={isAndroidApp()}
        onToggleRing={() => {
          const n = !alertRingOn;
          setAlertRingEnabled(n);
          setAlertRingOn(n);
        }}
        onTogglePopup={() => {
          const n = !alertPopupOn;
          setAlertPopupEnabled(n);
          setAlertPopupOn(n);
          if (!n) setActiveAlertPopup(null);
        }}
        onToggleLiveBar={() => {
          const n = !liveBarOn;
          setLiveBarEnabled(n);
          setLiveBarOn(n);
        }}
        onCreateAlert={(payload) =>
          handleAction(
            () =>
              apiFetch("/api/alerts", {
                method: "POST",
                body: JSON.stringify(payload),
              }),
            "position_updated"
          )
        }
        onUpdateAlert={(id, payload) =>
          handleAction(
            () =>
              apiFetch(`/api/alerts/${id}`, {
                method: "PUT",
                body: JSON.stringify(payload),
              }),
            "position_updated"
          )
        }
        onToggleAlert={(id, enabled) =>
          handleAction(
            () =>
              apiFetch(`/api/alerts/${id}/toggle`, {
                method: "POST",
                body: JSON.stringify({ enabled }),
              }),
            "position_updated"
          )
        }
        onDeleteAlert={(id) =>
          handleAction(
            () =>
              apiFetch(`/api/alerts/${id}`, {
                method: "DELETE",
              }),
            "position_updated"
          )
        }
        onTestAlert={(symStr) =>
          handleAction(() =>
            apiFetch("/api/alerts/test", {
              method: "POST",
              body: JSON.stringify({ symbol: symStr }),
            })
          )
        }
        onClose={() => setAlertsOpen(false)}
      />

      <div className="toast-stack">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.ok ? "ok" : "err"}`}>
            {t.text}
          </div>
        ))}
      </div>
    </div>
  );
}

export default App;
