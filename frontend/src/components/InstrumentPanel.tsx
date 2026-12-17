import React, { useEffect, useMemo, useState } from "react";
import {
  Bell,
  ChevronDown,
  ChevronUp,
  Lock,
  Settings2,
  Shield,
  TrendingUp,
  X,
} from "lucide-react";
import {
  currencySign,
  estimateAutoLots,
  estimatePartialCloseLots,
  estimateProfitUsd,
  fmtRiskMoney,
  roundLotNearest,
  stepDecimals,
} from "../riskMath";
import {
  AccountInfo,
  InstrumentCardData,
  PendingOrder,
  Position,
} from "../types";

interface Props {
  slotId: string;
  card: InstrumentCardData;
  account: AccountInfo;
  positions: Position[];
  pendingOrders: PendingOrder[];
  confirmOrders: boolean;
  onPlaceOrder: (payload: {
    slot_id: string;
    symbol: string;
    side: "buy" | "sell";
    volume: number;
    sl_price: number;
    tp_price: number;
    risk_mode: "percent" | "usd";
    risk_value: number;
    auto_lot: boolean;
  }) => Promise<void>;
  onPartialClose: (
    slotId: string,
    symbol: string,
    tickets: number[],
    percent: number
  ) => Promise<void>;
  onBreakeven: (
    slotId: string,
    symbol: string,
    tickets: number[]
  ) => Promise<void>;
  onToggleTrailing: (
    slotId: string,
    tickets: number[],
    enabled: boolean
  ) => Promise<void>;
  onModifySlTp: (tickets: number[], sl?: number, tp?: number) => Promise<void>;
  onCloseTickets: (tickets: number[], symbol?: string) => Promise<void>;
  onCancelPending: (ticket: number) => Promise<void>;
  onSelectSymbol: (slotId: string, symbol: string) => Promise<void>;
  onToggleAutoTrailNew: (slotId: string, enabled: boolean) => Promise<void>;
  onOpenTrailConfig: (slotId: string) => void;
  onOpenAlertsForSymbol: (symbol: string) => void;
}

export const InstrumentPanel: React.FC<Props> = ({
  slotId,
  card,
  account,
  positions,
  pendingOrders,
  confirmOrders,
  onPlaceOrder,
  onPartialClose,
  onBreakeven,
  onToggleTrailing,
  onModifySlTp,
  onCloseTickets,
  onCancelPending,
  onSelectSymbol,
  onToggleAutoTrailNew,
  onOpenTrailConfig,
  onOpenAlertsForSymbol,
}) => {
  const { preset, resolved_symbol, available_matches, spec } = card;
  const digits = spec?.digits ?? 2;
  const volMin = spec?.volume_min ?? 0.01;
  const volMax = spec?.volume_max ?? 100;
  const volStep = spec?.volume_step ?? 0.01;
  const lotDecimals = stepDecimals(volStep);
  const centDiv = account.cent_divisor && account.cent_divisor > 0 ? account.cent_divisor : 1;
  const curSym = currencySign(account.display_currency || account.currency);

  // Target scope: "selected" (defaulting to newest opened) vs "all"
  const [scope, setScope] = useState<"selected" | "all">("selected");
  const [selectedTicket, setSelectedTicket] = useState<number | null>(null);

  // Controls state matching the mockup
  const [partialPct, setPartialPct] = useState<number>(preset.default_partial_pct || 50);
  const [tpInput, setTpInput] = useState<string>("");
  const [slInput, setSlInput] = useState<string>("");
  const [riskMode, setRiskMode] = useState<"percent" | "usd">(preset.default_risk_mode || "percent");
  const [riskValue, setRiskValue] = useState<string>(String(preset.default_risk_value || 1.0));
  const [autoLot, setAutoLot] = useState<boolean>(preset.auto_lot_enabled ?? true);
  const [lotsInput, setLotsInput] = useState<string>(String(preset.default_lots || 0.01));
  const [busy, setBusy] = useState<boolean>(false);

  // Keep selectedTicket locked to newest open trade if unset or closed
  useEffect(() => {
    if (positions.length === 0) {
      setSelectedTicket(null);
      return;
    }
    if (!selectedTicket || !positions.some((p) => p.ticket === selectedTicket)) {
      setSelectedTicket(positions[0].ticket);
    }
  }, [positions, selectedTicket]);

  const activePosition = useMemo(
    () => positions.find((p) => p.ticket === selectedTicket) || positions[0] || null,
    [positions, selectedTicket]
  );

  const targetTickets = useMemo(() => {
    if (scope === "all") return positions.map((p) => p.ticket);
    return activePosition ? [activePosition.ticket] : [];
  }, [scope, positions, activePosition]);

  const parsedSl = Number(slInput) > 0 ? Number(slInput) : 0;
  const parsedTp = Number(tpInput) > 0 ? Number(tpInput) : 0;
  const parsedRisk = Math.max(0, Number(riskValue) || 0);
  const riskBudgetUsd =
    riskMode === "percent" ? (account.balance * parsedRisk) / 100 : parsedRisk;

  // Determine inferred direction from entered SL or TP for preview
  const bid = spec?.bid ?? 0;
  const ask = spec?.ask ?? 0;
  const minStopDist = (spec?.stops_level ?? 0) * (spec?.point ?? 0.01);

  const slValidBuy = parsedSl === 0 || (bid > 0 && parsedSl <= bid - minStopDist);
  const slValidSell = parsedSl === 0 || (ask > 0 && parsedSl >= ask + minStopDist);
  const tpValidBuy = parsedTp === 0 || (bid > 0 && parsedTp >= bid + minStopDist);
  const tpValidSell = parsedTp === 0 || (ask > 0 && parsedTp <= ask - minStopDist);

  // Which side is the user planning if an SL was typed?
  const inferredSide: "buy" | "sell" =
    parsedSl > 0
      ? parsedSl < bid
        ? "buy"
        : "sell"
      : parsedTp > 0
        ? parsedTp > ask
          ? "buy"
          : "sell"
        : "buy";

  // Auto-Lot synchronization whenever SL, Risk, or live price changes
  const computedAutoLots = useMemo(() => {
    if (!spec || parsedSl <= 0 || riskBudgetUsd <= 0) return null;
    const valid = inferredSide === "buy" ? slValidBuy : slValidSell;
    if (!valid) return null;
    return estimateAutoLots(inferredSide, parsedSl, riskBudgetUsd, spec, centDiv);
  }, [spec, parsedSl, riskBudgetUsd, inferredSide, slValidBuy, slValidSell, centDiv]);

  useEffect(() => {
    if (autoLot && computedAutoLots !== null) {
      setLotsInput(computedAutoLots.toFixed(lotDecimals));
    }
  }, [autoLot, computedAutoLots, lotDecimals]);

  const effectiveLots = useMemo(() => {
    const raw = Number(lotsInput);
    if (!Number.isFinite(raw) || raw <= 0) return volMin;
    return roundLotNearest(raw, volMin, volMax, volStep);
  }, [lotsInput, volMin, volMax, volStep]);

  const buyRiskUsd = useMemo(() => {
    if (!spec || parsedSl <= 0 || !slValidBuy) return 0;
    return Math.abs(estimateProfitUsd("buy", effectiveLots, ask, parsedSl, spec, centDiv));
  }, [spec, parsedSl, slValidBuy, effectiveLots, ask, centDiv]);

  const sellRiskUsd = useMemo(() => {
    if (!spec || parsedSl <= 0 || !slValidSell) return 0;
    return Math.abs(estimateProfitUsd("sell", effectiveLots, bid, parsedSl, spec, centDiv));
  }, [spec, parsedSl, slValidSell, effectiveLots, bid, centDiv]);

  const buyRewardUsd = useMemo(() => {
    if (!spec || parsedTp <= 0 || !tpValidBuy) return 0;
    return Math.max(0, estimateProfitUsd("buy", effectiveLots, ask, parsedTp, spec, centDiv));
  }, [spec, parsedTp, tpValidBuy, effectiveLots, ask, centDiv]);

  const sellRewardUsd = useMemo(() => {
    if (!spec || parsedTp <= 0 || !tpValidSell) return 0;
    return Math.max(0, estimateProfitUsd("sell", effectiveLots, bid, parsedTp, spec, centDiv));
  }, [spec, parsedTp, tpValidSell, effectiveLots, bid, centDiv]);

  const previewRiskUsd = inferredSide === "buy" ? buyRiskUsd : sellRiskUsd;
  const previewRewardUsd = inferredSide === "buy" ? buyRewardUsd : sellRewardUsd;
  const previewRr =
    previewRiskUsd > 0 && previewRewardUsd > 0 ? previewRewardUsd / previewRiskUsd : 0;
  const previewRiskPct =
    account.balance > 0 && previewRiskUsd > 0 ? (previewRiskUsd / account.balance) * 100 : 0;

  const totalNetProfit = useMemo(
    () => positions.reduce((acc, p) => acc + p.net_profit, 0),
    [positions]
  );
  const totalVolume = useMemo(
    () => positions.reduce((acc, p) => acc + p.volume, 0),
    [positions]
  );
  const buyCount = positions.filter((p) => p.side === "buy").length;
  const sellCount = positions.filter((p) => p.side === "sell").length;

  const partialClosePreview = useMemo(() => {
    if (!activePosition) return 0;
    return estimatePartialCloseLots(activePosition.volume, partialPct, spec);
  }, [activePosition, partialPct, spec]);

  const targetedPositions = useMemo(
    () => (scope === "all" ? positions : activePosition ? [activePosition] : []),
    [scope, positions, activePosition]
  );
  const anyTrailingOn = targetedPositions.some((p) => p.trailing.enabled);
  const allTrailingOn =
    targetedPositions.length > 0 && targetedPositions.every((p) => p.trailing.enabled);

  const stepLots = (dir: 1 | -1, e: React.MouseEvent) => {
    setAutoLot(false);
    const mult = e.shiftKey ? 10 : 1;
    const next = roundLotNearest(
      effectiveLots + dir * volStep * mult,
      volMin,
      volMax,
      volStep
    );
    setLotsInput(next.toFixed(lotDecimals));
  };

  const handleApplyRrRatio = (rr: number) => {
    if (!spec || parsedSl <= 0) return;
    if (parsedSl < bid) {
      const dist = ask - parsedSl;
      setTpInput((ask + dist * rr).toFixed(digits));
    } else if (parsedSl > ask) {
      const dist = parsedSl - bid;
      setTpInput((bid - dist * rr).toFixed(digits));
    }
  };

  const handleClickAutoLot = () => {
    if (!autoLot) {
      setAutoLot(true);
      if (computedAutoLots !== null) {
        setLotsInput(computedAutoLots.toFixed(lotDecimals));
      }
    } else {
      setAutoLot(false);
    }
  };

  const executeSide = async (side: "buy" | "sell") => {
    if (!resolved_symbol) return;
    if (confirmOrders) {
      const msg = `${side.toUpperCase()} ${effectiveLots.toFixed(lotDecimals)} ${resolved_symbol} @ market${
        parsedSl ? ` | SL ${parsedSl}` : ""
      }${parsedTp ? ` | TP ${parsedTp}` : ""}?`;
      if (!window.confirm(msg)) return;
    }
    setBusy(true);
    try {
      await onPlaceOrder({
        slot_id: slotId,
        symbol: resolved_symbol,
        side,
        volume: effectiveLots,
        sl_price: parsedSl,
        tp_price: parsedTp,
        risk_mode: riskMode,
        risk_value: parsedRisk,
        auto_lot: autoLot,
      });
    } finally {
      setBusy(false);
    }
  };

  const symbolOptions = useMemo(() => {
    const set = new Set<string>(available_matches || []);
    if (resolved_symbol) set.add(resolved_symbol);
    return Array.from(set);
  }, [available_matches, resolved_symbol]);

  const estMargin = spec
    ? spec.margin_per_lot > 0
      ? (effectiveLots * spec.margin_per_lot) / centDiv
      : ((effectiveLots * spec.contract_size * (ask || 1)) / Math.max(1, account.leverage || 100)) / centDiv
    : 0;

  return (
    <section className={`inst-card ${slotId}`}>
      {/* ── Instrument Header ───────────────────────────────────────── */}
      <div className="inst-header">
        <div className="inst-title-group">
          <span className="inst-title">{preset.display_name}</span>
          {symbolOptions.length > 0 ? (
            <select
              className="symbol-select"
              value={resolved_symbol}
              onChange={(e) => onSelectSymbol(slotId, e.target.value)}
              title="Select exact broker symbol in MT5"
            >
              {symbolOptions.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          ) : (
            <span className="spread-badge">Waiting MT5...</span>
          )}
        </div>

        <div className="quote-strip num">
          {spec ? (
            <>
              <span>
                Spread: <span className="spread-badge">{spec.spread_points} pts (${spec.spread_price.toFixed(digits)})</span>
              </span>
              <span>ATR(M5): {spec.atr_m5.toFixed(digits)}</span>
            </>
          ) : (
            <span>No live quote</span>
          )}
          <button
            className={`auto-new-toggle ${preset.auto_trail_new_trades ? "on" : ""}`}
            onClick={() => onToggleAutoTrailNew(slotId, !preset.auto_trail_new_trades)}
            title="Automatically arm Smart Trailing SL on every new trade opened on this pair"
          >
            <TrendingUp size={12} />
            <span>Auto-Trail New: {preset.auto_trail_new_trades ? "ON" : "OFF"}</span>
          </button>
          <button
            className="auto-new-toggle"
            onClick={() => onOpenAlertsForSymbol(resolved_symbol || preset.display_name)}
            title={`Set price alert for ${resolved_symbol || preset.display_name}`}
          >
            <Bell size={12} color="#f5b041" />
            <span>Alert</span>
          </button>
        </div>
      </div>

      {/* ── Running Trades Panel (Scrollable) ───────────────────────── */}
      <div className="positions-panel">
        <div className="positions-summary num">
          <div className="summary-stats">
            <span>
              Open: <strong>{positions.length}</strong> ({buyCount}B / {sellCount}S)
            </span>
            <span>
              Lots: <strong>{totalVolume.toFixed(lotDecimals)}</strong>
            </span>
            <span>
              P/L:{" "}
              <strong
                style={{
                  color:
                    totalNetProfit > 0
                      ? "#34d399"
                      : totalNetProfit < 0
                        ? "#f87171"
                        : "#cbd5e1",
                }}
              >
                {totalNetProfit >= 0 ? "+" : "-"}{curSym}{Math.abs(totalNetProfit).toFixed(2)}
              </strong>
            </span>
          </div>

          <div className="scope-toggle">
            <button
              className={`scope-btn ${scope === "selected" ? "active" : ""}`}
              onClick={() => setScope("selected")}
              title="Partial close, BE, and trailing apply to selected (default: last opened) trade"
            >
              Selected
            </button>
            <button
              className={`scope-btn ${scope === "all" ? "active" : ""}`}
              onClick={() => setScope("all")}
              title="Apply actions to all open trades on this instrument"
            >
              All ({positions.length})
            </button>
          </div>
        </div>

        <div className="positions-list">
          {positions.length === 0 ? (
            <div className="pos-empty">
              No running {preset.display_name} trades. Click BUY or SELL below to execute on MT5.
            </div>
          ) : (
            positions.map((pos, idx) => {
              const isSelected = scope === "all" || pos.ticket === activePosition?.ticket;
              const isPos = pos.net_profit >= 0;
              return (
                <div
                  key={pos.ticket}
                  className={`pos-row ${isSelected ? "selected" : ""}`}
                  onClick={() => {
                    setSelectedTicket(pos.ticket);
                    setScope("selected");
                  }}
                >
                  <div className="pos-row-top num">
                    <div className="pos-row-left">
                      <span className={`side-badge ${pos.side}`}>{pos.side}</span>
                      <strong>{pos.volume.toFixed(lotDecimals)}</strong>
                      <span style={{ color: "var(--text-muted)" }}>#{pos.ticket}</span>
                      {idx === 0 && <span className="last-badge">LAST</span>}
                      <span>
                        {pos.open_price.toFixed(digits)} → {pos.current_price.toFixed(digits)}
                      </span>
                      <span
                        className={`trail-pill ${pos.trailing.enabled ? "active" : ""}`}
                        title={pos.trailing.note || "Trailing status"}
                      >
                        {pos.trailing.enabled
                          ? pos.trailing.phase === "ARMING"
                            ? `ARM ${pos.trailing.progress_to_arm_pct.toFixed(0)}%`
                            : pos.trailing.phase
                          : "TRAIL OFF"}
                      </span>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                        {pos.r_multiple >= 0 ? "+" : ""}
                        {pos.r_multiple.toFixed(2)}R
                      </span>
                      <span className={`pos-pnl ${isPos ? "pos" : "neg"}`}>
                        {isPos ? "+" : "-"}{curSym}{Math.abs(pos.net_profit).toFixed(2)}
                      </span>
                      <button
                        className="close-mini-btn"
                        title={`Close #${pos.ticket} at market`}
                        onClick={(e) => {
                          e.stopPropagation();
                          onCloseTickets([pos.ticket]);
                        }}
                      >
                        <X size={12} />
                      </button>
                    </div>
                  </div>

                  <div className="pos-row-bottom num">
                    <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                      <span
                        className="clickable-level"
                        title="Click to copy SL to input box"
                        onClick={(e) => {
                          e.stopPropagation();
                          if (pos.sl > 0) setSlInput(pos.sl.toFixed(digits));
                        }}
                      >
                        SL: {pos.sl > 0 ? pos.sl.toFixed(digits) : "—"}
                      </span>
                      <span
                        className="clickable-level"
                        title="Click to copy TP to input box"
                        onClick={(e) => {
                          e.stopPropagation();
                          if (pos.tp > 0) setTpInput(pos.tp.toFixed(digits));
                        }}
                      >
                        TP: {pos.tp > 0 ? pos.tp.toFixed(digits) : "—"}
                      </span>
                      {pos.swap !== 0 && <span>Swap: {curSym}{pos.swap.toFixed(2)}</span>}
                      {pos.risk_usd > 0 && <span>Risk: {fmtRiskMoney(pos.risk_usd, curSym)}</span>}
                    </div>
                    {pos.trailing.note && (
                      <span style={{ color: "#7dd3fc" }}>{pos.trailing.note}</span>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        {pendingOrders.length > 0 && (
          <div className="pending-strip num">
            <strong style={{ color: "var(--text-secondary)" }}>
              Pending Orders ({pendingOrders.length})
            </strong>
            {pendingOrders.map((o) => (
              <div key={o.ticket} className="pending-item">
                <span>
                  #{o.ticket} {o.order_type.toUpperCase()} {o.volume} @ {o.price.toFixed(digits)}
                </span>
                <button className="close-mini-btn" onClick={() => onCancelPending(o.ticket)}>
                  Cancel
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* ── Management Row: Partial Close + SL at BE + Auto Smart Trail ── */}
      <div className="mgmt-row">
        <div className="pill-group">
          <div className="pct-stepper">
            <input
              className="pct-input num"
              type="number"
              min={1}
              max={100}
              value={partialPct}
              onChange={(e) =>
                setPartialPct(Math.max(1, Math.min(100, Number(e.target.value) || 50)))
              }
            />
            <span style={{ fontWeight: 700, fontSize: 13 }}>%</span>
            <div className="pct-arrows">
              <button
                className="arrow-btn"
                onClick={() => setPartialPct((p) => Math.min(100, p + 5))}
                title="Increase partial %"
              >
                <ChevronUp size={13} />
              </button>
              <button
                className="arrow-btn"
                onClick={() => setPartialPct((p) => Math.max(5, p - 5))}
                title="Decrease partial %"
              >
                <ChevronDown size={13} />
              </button>
            </div>
          </div>

          <button
            className="action-half-btn"
            disabled={targetTickets.length === 0}
            onClick={() =>
              onPartialClose(slotId, resolved_symbol, targetTickets, partialPct)
            }
          >
            <span>Close Partial</span>
            <span className="action-sub num">
              {activePosition
                ? scope === "all"
                  ? `${partialPct}% of ${positions.length} trades`
                  : partialClosePreview > 0
                    ? `${partialClosePreview.toFixed(lotDecimals)} / ${activePosition.volume.toFixed(lotDecimals)}`
                    : "Min lot — use 100%"
                : "No open trade"}
            </span>
          </button>
        </div>

        <div className="pill-group">
          <button
            className="action-half-btn be-btn"
            disabled={targetTickets.length === 0}
            onClick={() => onBreakeven(slotId, resolved_symbol, targetTickets)}
            title="Move Stop Loss to Net Breakeven (+buffer)"
          >
            <Lock size={14} />
            <span>SL at BE</span>
          </button>

          <button
            className={`action-half-btn ${allTrailingOn ? "trail-on" : ""}`}
            disabled={targetTickets.length === 0}
            onClick={() => onToggleTrailing(slotId, targetTickets, !anyTrailingOn)}
            title="Toggle Smart Flow Trailing SL to ride full move without premature wick-outs"
          >
            <Shield size={14} />
            <span>{anyTrailingOn ? "Smart Trail ON" : "Auto Smart Trail"}</span>
            <span className="action-sub">
              {activePosition?.trailing.enabled
                ? activePosition.trailing.phase
                : preset.trailing.mode.replace("_", " ")}
            </span>
          </button>

          <button
            className="trail-gear-btn"
            onClick={() => onOpenTrailConfig(slotId)}
            title="Configure Smart Trailing SL strategy"
          >
            <Settings2 size={15} />
          </button>
        </div>
      </div>

      {/* Quick partial close presets */}
      <div className="quick-chips-row">
        <div className="chips-group">
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Partial %:</span>
          {[25, 50, 75, 100].map((v) => (
            <button
              key={v}
              className={`chip-btn ${partialPct === v ? "active" : ""}`}
              onClick={() => setPartialPct(v)}
            >
              {v}%
            </button>
          ))}
        </div>

        <div className="chips-group">
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Quick RR TP:</span>
          {[1.5, 2, 3, 5].map((rr) => (
            <button
              key={rr}
              className="chip-btn"
              disabled={parsedSl <= 0}
              onClick={() => handleApplyRrRatio(rr)}
              title="Auto-calculate TP price from entered SL & current market price"
            >
              1:{rr}
            </button>
          ))}
        </div>
      </div>

      {/* ── TP Price & SL Price / Risk % / $ Row ─────────────────────── */}
      <div className="tpsl-row">
        <div className="price-box">
          <div className="price-box-top">
            <span className="box-label">TP Price</span>
            <button
              className="chip-btn"
              onClick={() => setTpInput("")}
              title="Clear TP"
            >
              Clear
            </button>
          </div>
          <div className="price-input-row">
            <input
              className="price-input num"
              type="number"
              step={spec?.point || 0.01}
              placeholder="Optional TP Price"
              value={tpInput}
              onChange={(e) => setTpInput(e.target.value)}
            />
            <button
              className="mini-action-btn"
              disabled={targetTickets.length === 0 || parsedTp <= 0}
              onClick={() => onModifySlTp(targetTickets, undefined, parsedTp)}
              title="Apply this TP price to selected running trade(s)"
            >
              Set Open
            </button>
          </div>
          <div className="box-meta num">
            <span>
              Reward:{" "}
              <strong style={{ color: previewRewardUsd > 0 ? "#34d399" : "var(--text-secondary)" }}>
                {previewRewardUsd > 0 ? `+${curSym}${previewRewardUsd.toFixed(2)}` : "—"}
              </strong>
            </span>
            <span>R:R {previewRr > 0 ? `1:${previewRr.toFixed(2)}` : "—"}</span>
          </div>
        </div>

        <div className="price-box">
          <div className="price-box-top">
            <span className="box-label">SL Price & Risk</span>
            <div className="risk-inline">
              <input
                className="risk-val-input num"
                type="number"
                step={riskMode === "percent" ? 0.25 : account.is_cent_account ? 1 : 10}
                min={0}
                value={riskValue}
                onChange={(e) => setRiskValue(e.target.value)}
                title="Risk budget per trade"
              />
              <button
                className="risk-mode-btn"
                onClick={() =>
                  setRiskMode((m) => (m === "percent" ? "usd" : "percent"))
                }
                title={`Toggle risk unit between % of Balance and ${curSym} (${account.display_currency || "USD"})`}
              >
                {riskMode === "percent" ? "%" : curSym}
              </button>
            </div>
          </div>
          <div className="price-input-row">
            <input
              className="price-input num"
              type="number"
              step={spec?.point || 0.01}
              placeholder="Enter SL Price"
              value={slInput}
              onChange={(e) => setSlInput(e.target.value)}
            />
            <button
              className="mini-action-btn"
              disabled={targetTickets.length === 0 || parsedSl <= 0}
              onClick={() => onModifySlTp(targetTickets, parsedSl, undefined)}
              title="Apply this SL price to selected running trade(s)"
            >
              Set Open
            </button>
          </div>
          <div className="box-meta num">
            <span>
              Risk:{" "}
              <strong style={{ color: previewRiskUsd > 0 ? "#fca5a5" : "var(--text-secondary)" }}>
                {previewRiskUsd > 0
                  ? `${curSym}${previewRiskUsd.toFixed(2)} (${previewRiskPct.toFixed(2)}%)`
                  : `Target ${curSym}${riskBudgetUsd.toFixed(2)}`}
              </strong>
            </span>
            <span>
              {parsedSl > 0 && spec
                ? `Dist: ${Math.abs((inferredSide === "buy" ? ask : bid) - parsedSl).toFixed(digits)}`
                : "Set SL for Auto-Lot"}
            </span>
          </div>
        </div>
      </div>

      {/* ── Autolot + (-) + Lots + (+) Bar ──────────────────────────── */}
      <div className="lots-bar">
        <button
          className={`autolot-btn ${autoLot ? "active" : ""}`}
          onClick={handleClickAutoLot}
          title="Automatically calculate exact lots from SL Price and % / $ risk"
        >
          Autolot
          <br />
          <span style={{ fontSize: 10 }}>{autoLot ? "AUTO ON" : "per SL"}</span>
        </button>

        <button
          className="step-circle-btn"
          onClick={(e) => stepLots(-1, e)}
          title="Decrease lot size (Shift+Click for 10x step)"
        >
          −
        </button>

        <div className="lots-pill">
          <input
            className="lots-input num"
            type="number"
            step={volStep}
            min={volMin}
            max={volMax}
            value={lotsInput}
            onChange={(e) => {
              setAutoLot(false);
              setLotsInput(e.target.value);
            }}
          />
          <span
            className="lots-sub num"
            title={
              account.is_cent_account
                ? `MT5 Cent Lots (1.00 lot = 0.01 std) • Margin displayed in ${account.display_currency || "USD"}`
                : undefined
            }
          >
            {account.is_cent_account ? "Cent Lots" : "Lots"} (min {volMin} • Margin ~{fmtRiskMoney(estMargin, curSym)})
          </span>
        </div>

        <button
          className="step-circle-btn"
          onClick={(e) => stepLots(1, e)}
          title="Increase lot size (Shift+Click for 10x step)"
        >
          +
        </button>
      </div>

      {/* ── Big BUY & SELL Execution Row ────────────────────────────── */}
      <div className="exec-row">
        <button
          className="exec-btn buy"
          disabled={busy || !spec}
          onClick={() => executeSide("buy")}
        >
          <span className="exec-btn-title">BUY</span>
          <span className="exec-btn-price num">
            {spec ? ask.toFixed(digits) : "—"}
          </span>
          {!slValidBuy && parsedSl > 0 ? (
            <span className="exec-btn-warn">SL above Bid ({parsedSl})</span>
          ) : (
            <span className="exec-btn-meta num">
              {effectiveLots.toFixed(lotDecimals)} lot
              {buyRiskUsd > 0 ? ` • -${fmtRiskMoney(buyRiskUsd, curSym)}` : ""}
              {buyRiskUsd > 0 && buyRewardUsd > 0
                ? ` • 1:${(buyRewardUsd / buyRiskUsd).toFixed(1)}R`
                : ""}
            </span>
          )}
        </button>

        <button
          className="exec-btn sell"
          disabled={busy || !spec}
          onClick={() => executeSide("sell")}
        >
          <span className="exec-btn-title">SELL</span>
          <span className="exec-btn-price num">
            {spec ? bid.toFixed(digits) : "—"}
          </span>
          {!slValidSell && parsedSl > 0 ? (
            <span className="exec-btn-warn">SL below Ask ({parsedSl})</span>
          ) : (
            <span className="exec-btn-meta num">
              {effectiveLots.toFixed(lotDecimals)} lot
              {sellRiskUsd > 0 ? ` • -${fmtRiskMoney(sellRiskUsd, curSym)}` : ""}
              {sellRiskUsd > 0 && sellRewardUsd > 0
                ? ` • 1:${(sellRewardUsd / sellRiskUsd).toFixed(1)}R`
                : ""}
            </span>
          )}
        </button>
      </div>
    </section>
  );
};
