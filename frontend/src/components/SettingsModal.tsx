import React, { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { InstrumentPreset, TrailingConfig, UiSettings } from "../types";

interface SettingsModalProps {
  open: boolean;
  uiSettings: UiSettings;
  autoLaunchMt5: boolean;
  mt5Portable: boolean;
  onClose: () => void;
  onSave: (patch: Record<string, unknown>) => Promise<void>;
}

export const SettingsModal: React.FC<SettingsModalProps> = ({
  open,
  uiSettings,
  autoLaunchMt5,
  mt5Portable,
  onClose,
  onSave,
}) => {
  const [mt5Path, setMt5Path] = useState(uiSettings.mt5_path);
  const [remoteUrl, setRemoteUrl] = useState(uiSettings.remote_url || "https://trade.dilulabs.space");
  const [centMode, setCentMode] = useState<"auto" | "force_cent" | "force_standard">(
    uiSettings.cent_mode || "auto"
  );
  const [requireSl, setRequireSl] = useState(uiSettings.require_sl);
  const [confirmOrders, setConfirmOrders] = useState(uiSettings.confirm_orders);
  const [deviation, setDeviation] = useState(uiSettings.deviation_points);
  const [magic, setMagic] = useState(uiSettings.magic_number);
  const [autoLaunch, setAutoLaunch] = useState(autoLaunchMt5);
  const [portable, setPortable] = useState(mt5Portable);
  const [lanEnabled, setLanEnabled] = useState(uiSettings.lan_enabled);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      setMt5Path(uiSettings.mt5_path);
      setRemoteUrl(uiSettings.remote_url || "https://trade.dilulabs.space");
      setCentMode(uiSettings.cent_mode || "auto");
      setRequireSl(uiSettings.require_sl);
      setConfirmOrders(uiSettings.confirm_orders);
      setDeviation(uiSettings.deviation_points);
      setMagic(uiSettings.magic_number);
      setAutoLaunch(autoLaunchMt5);
      setPortable(mt5Portable);
      setLanEnabled(uiSettings.lan_enabled);
    }
    wasOpenRef.current = open;
  }, [open, uiSettings, autoLaunchMt5, mt5Portable]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <strong>MT5 & Execution Settings</strong>
          <button className="icon-btn" onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        <div className="field">
          <label>MetaTrader 5 Desktop Path (`terminal64.exe`)</label>
          <input
            value={mt5Path}
            onChange={(e) => setMt5Path(e.target.value)}
            placeholder="MT5 Desktop\MetaTrader 5 Executer\terminal64.exe"
          />
        </div>

        <div className="field">
          <label>Cloudflare Remote Domain URL (`dilulabs.space`)</label>
          <input
            value={remoteUrl}
            onChange={(e) => setRemoteUrl(e.target.value.trim())}
            placeholder="https://trade.dilulabs.space"
          />
        </div>

        <div className="field">
          <label>Cent Account Display & Risk Mode</label>
          <select
            value={centMode}
            onChange={(e) =>
              setCentMode(e.target.value as "auto" | "force_cent" | "force_standard")
            }
          >
            <option value="auto">Auto-detect from MT5 (USC / EURC / Cent server → $)</option>
            <option value="force_cent">Force Cent Mode (Calculate in Cents, display & risk in $)</option>
            <option value="force_standard">Force Standard Account (No ÷100 conversion)</option>
          </select>
        </div>

        <div className="field-grid">
          <div className="field">
            <label>Max Slippage Deviation (Points)</label>
            <input
              type="number"
              value={deviation}
              onChange={(e) => setDeviation(Number(e.target.value) || 30)}
            />
          </div>
          <div className="field">
            <label>Order Magic Number</label>
            <input
              type="number"
              value={magic}
              onChange={(e) => setMagic(Number(e.target.value) || 202601)}
            />
          </div>
        </div>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={autoLaunch}
            onChange={(e) => setAutoLaunch(e.target.checked)}
          />
          <span>Auto-launch MT5 terminal on app startup</span>
        </label>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={portable}
            onChange={(e) => setPortable(e.target.checked)}
          />
          <span>Launch MT5 in `/portable` mode (data stored inside MT5 folder)</span>
        </label>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={requireSl}
            onChange={(e) => setRequireSl(e.target.checked)}
          />
          <span>Require Stop Loss price before opening market order</span>
        </label>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={confirmOrders}
            onChange={(e) => setConfirmOrders(e.target.checked)}
          />
          <span>Show confirmation popup before BUY / SELL</span>
        </label>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={lanEnabled}
            onChange={(e) => setLanEnabled(e.target.checked)}
          />
          <span>Allow Android / Mobile remote control over local Wi-Fi (PIN protected)</span>
        </label>

        <button
          className="primary-btn"
          onClick={async () => {
            await onSave({
              mt5_path: mt5Path,
              remote_url: remoteUrl,
              cent_mode: centMode,
              auto_launch_mt5: autoLaunch,
              mt5_portable: portable,
              require_sl: requireSl,
              confirm_orders: confirmOrders,
              deviation_points: deviation,
              magic_number: magic,
              lan_enabled: lanEnabled,
            });
            onClose();
          }}
        >
          Save Settings
        </button>
      </div>
    </div>
  );
};

interface TrailModalProps {
  open: boolean;
  preset: InstrumentPreset | null;
  onClose: () => void;
  onSave: (slotId: string, trailing: TrailingConfig) => Promise<void>;
}

export const TrailConfigModal: React.FC<TrailModalProps> = ({
  open,
  preset,
  onClose,
  onSave,
}) => {
  const [cfg, setCfg] = useState<TrailingConfig | null>(null);
  const wasOpenSlotRef = useRef<string | null>(null);

  useEffect(() => {
    const slotKey = open && preset ? preset.slot_id : null;
    if (slotKey && slotKey !== wasOpenSlotRef.current && preset) {
      setCfg({ ...preset.trailing });
    }
    wasOpenSlotRef.current = slotKey;
  }, [open, preset]);

  if (!open || !preset || !cfg) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <strong>Auto Smart Trailing SL — {preset.display_name}</strong>
          <button className="icon-btn" onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        <p style={{ margin: 0, fontSize: 12, color: "var(--text-secondary)" }}>
          <strong>Smart Flow</strong> gives entry wicks breathing room, locks net breakeven at Arm R,
          then rides trends behind ATR Chandelier + closed-bar Swing Structure so pullbacks do not stop you out early.
        </p>

        <div className="field-grid">
          <div className="field">
            <label>Trailing Strategy</label>
            <select
              value={cfg.mode}
              onChange={(e) =>
                setCfg({
                  ...cfg,
                  mode: e.target.value as TrailingConfig["mode"],
                })
              }
            >
              <option value="smart_flow">Smart Flow (ATR Chandelier + Structure)</option>
              <option value="swing_structure">Swing Structure (Fractal Support/Res)</option>
              <option value="classic_step">Classic Points Step Trail</option>
            </select>
          </div>

          <div className="field">
            <label>Structure / ATR Timeframe</label>
            <select
              value={cfg.timeframe}
              onChange={(e) =>
                setCfg({
                  ...cfg,
                  timeframe: e.target.value as TrailingConfig["timeframe"],
                })
              }
            >
              <option value="M1">M1 (Fast Scalp)</option>
              <option value="M5">M5 (Balanced Trend — Recommended)</option>
              <option value="M15">M15 (Swing Runner)</option>
            </select>
          </div>

          <div className="field">
            <label>Arm & Lock BE at (R-Multiple)</label>
            <input
              type="number"
              step={0.1}
              value={cfg.arm_r}
              onChange={(e) => setCfg({ ...cfg, arm_r: Number(e.target.value) || 0.8 })}
            />
          </div>

          <div className="field">
            <label>BE Extra Buffer (Points)</label>
            <input
              type="number"
              value={cfg.be_buffer_points}
              onChange={(e) =>
                setCfg({ ...cfg, be_buffer_points: Number(e.target.value) || 0 })
              }
            />
          </div>
        </div>

        {cfg.mode === "smart_flow" && (
          <div className="field-grid">
            <div className="field">
              <label>Early Flow Cushion (×ATR, 1–2.2R)</label>
              <input
                type="number"
                step={0.1}
                value={cfg.atr_mult_early}
                onChange={(e) =>
                  setCfg({ ...cfg, atr_mult_early: Number(e.target.value) || 2.2 })
                }
              />
            </div>
            <div className="field">
              <label>Trend Flow Cushion (×ATR, 2.2–4R)</label>
              <input
                type="number"
                step={0.1}
                value={cfg.atr_mult_mid}
                onChange={(e) =>
                  setCfg({ ...cfg, atr_mult_mid: Number(e.target.value) || 1.6 })
                }
              />
            </div>
            <div className="field">
              <label>Runner Lock (×ATR, 4R+)</label>
              <input
                type="number"
                step={0.05}
                value={cfg.atr_mult_runner}
                onChange={(e) =>
                  setCfg({ ...cfg, atr_mult_runner: Number(e.target.value) || 1.15 })
                }
              />
            </div>
            <div className="field">
              <label>Swing Wick Buffer (×ATR)</label>
              <input
                type="number"
                step={0.05}
                value={cfg.swing_cushion_atr}
                onChange={(e) =>
                  setCfg({ ...cfg, swing_cushion_atr: Number(e.target.value) || 0.35 })
                }
              />
            </div>
          </div>
        )}

        {cfg.mode === "swing_structure" && (
          <div className="field-grid">
            <div className="field">
              <label>Closed Bars Swing Lookback</label>
              <input
                type="number"
                value={cfg.swing_lookback}
                onChange={(e) =>
                  setCfg({ ...cfg, swing_lookback: Number(e.target.value) || 5 })
                }
              />
            </div>
            <div className="field">
              <label>Swing Wick Cushion (×ATR)</label>
              <input
                type="number"
                step={0.05}
                value={cfg.swing_cushion_atr}
                onChange={(e) =>
                  setCfg({ ...cfg, swing_cushion_atr: Number(e.target.value) || 0.35 })
                }
              />
            </div>
          </div>
        )}

        {cfg.mode === "classic_step" && (
          <div className="field-grid">
            <div className="field">
              <label>Start Trailing (Points)</label>
              <input
                type="number"
                value={cfg.classic_start_points}
                onChange={(e) =>
                  setCfg({
                    ...cfg,
                    classic_start_points: Number(e.target.value) || 300,
                  })
                }
              />
            </div>
            <div className="field">
              <label>Trail Distance (Points)</label>
              <input
                type="number"
                value={cfg.classic_trail_points}
                onChange={(e) =>
                  setCfg({
                    ...cfg,
                    classic_trail_points: Number(e.target.value) || 250,
                  })
                }
              />
            </div>
            <div className="field">
              <label>Step Size (Points)</label>
              <input
                type="number"
                value={cfg.classic_step_points}
                onChange={(e) =>
                  setCfg({
                    ...cfg,
                    classic_step_points: Number(e.target.value) || 50,
                  })
                }
              />
            </div>
          </div>
        )}

        <button
          className="primary-btn"
          onClick={async () => {
            await onSave(preset.slot_id, cfg);
            onClose();
          }}
        >
          Save {preset.display_name} Trailing Strategy
        </button>
      </div>
    </div>
  );
};
