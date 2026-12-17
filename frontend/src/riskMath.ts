import { SymbolSpec } from "./types";

export function stepDecimals(step: number): number {
  if (!step || step <= 0) return 2;
  const s = step.toString();
  if (s.includes("e-")) {
    const exp = Number(s.split("e-")[1]);
    return Number.isFinite(exp) ? exp : 2;
  }
  const idx = s.indexOf(".");
  return idx >= 0 ? s.length - idx - 1 : 0;
}

export function roundLotDown(raw: number, min: number, max: number, step: number): number {
  const safeMin = min > 0 ? min : 0.01;
  const safeStep = step > 0 ? step : 0.01;
  const safeMax = max >= safeMin ? max : 100;
  if (!Number.isFinite(raw) || raw <= safeMin) return safeMin;
  const clamped = Math.min(raw, safeMax);
  const steps = Math.floor((clamped - safeMin + 1e-12) / safeStep);
  const dec = stepDecimals(safeStep);
  return Number((safeMin + steps * safeStep).toFixed(dec));
}

export function roundLotNearest(raw: number, min: number, max: number, step: number): number {
  const safeMin = min > 0 ? min : 0.01;
  const safeStep = step > 0 ? step : 0.01;
  const safeMax = max >= safeMin ? max : 100;
  if (!Number.isFinite(raw) || raw <= safeMin) return safeMin;
  const clamped = Math.min(raw, safeMax);
  const steps = Math.round((clamped - safeMin) / safeStep);
  const dec = stepDecimals(safeStep);
  return Number((safeMin + steps * safeStep).toFixed(dec));
}

export function currencySign(displayCurrency?: string): string {
  const c = (displayCurrency || "USD").toUpperCase();
  if (c === "EUR" || c === "EURC") return "€";
  if (c === "GBP" || c === "GBPC") return "£";
  return "$";
}

export function fmtRiskMoney(val: number, signChar = "$"): string {
  const absVal = Math.abs(val);
  return `${signChar}${absVal < 100 ? absVal.toFixed(2) : absVal.toFixed(0)}`;
}

export function estimateProfitUsd(
  side: "buy" | "sell",
  volume: number,
  openPrice: number,
  targetPrice: number,
  spec: SymbolSpec,
  centDivisor = 1
): number {
  if (!spec || volume <= 0 || openPrice <= 0 || targetPrice <= 0) return 0;
  const div = centDivisor > 0 ? centDivisor : 1;
  const diff = side === "buy" ? targetPrice - openPrice : openPrice - targetPrice;
  if (spec.tick_size > 0 && spec.tick_value > 0) {
    return (((diff / spec.tick_size) * spec.tick_value * volume) / div);
  }
  return (diff * spec.contract_size * volume) / div;
}

export function estimateAutoLots(
  side: "buy" | "sell",
  slPrice: number,
  riskBudgetUsd: number,
  spec: SymbolSpec,
  centDivisor = 1
): number {
  if (!spec || slPrice <= 0 || riskBudgetUsd <= 0) return spec?.volume_min || 0.01;
  const div = centDivisor > 0 ? centDivisor : 1;
  const entry = side === "buy" ? spec.ask : spec.bid;
  const minDist = spec.stops_level * spec.point;
  const valid = side === "buy" ? slPrice <= spec.bid - minDist : slPrice >= spec.ask + minDist;
  if (!valid) return spec.volume_min;
  const tickVal = spec.tick_value_loss > 0 ? spec.tick_value_loss : spec.tick_value;
  const diff = Math.abs(entry - slPrice);
  const lossPerLotRaw =
    spec.tick_size > 0 && tickVal > 0
      ? (diff / spec.tick_size) * tickVal
      : diff * spec.contract_size;
  const lossPerLotUsd = lossPerLotRaw / div;
  if (lossPerLotUsd <= 0) return spec.volume_min;
  return roundLotDown(riskBudgetUsd / lossPerLotUsd, spec.volume_min, spec.volume_max, spec.volume_step);
}

export function estimatePartialCloseLots(totalVol: number, pct: number, spec: SymbolSpec | null): number {
  if (!totalVol || totalVol <= 0) return 0;
  if (pct >= 99.99) return totalVol;
  const min = spec?.volume_min || 0.01;
  const step = spec?.volume_step || 0.01;
  if (totalVol <= min) return 0;
  let close = Math.round((totalVol * (pct / 100)) / step) * step;
  if (close < min) close = min;
  if (totalVol - close < min) close = totalVol - min;
  if (close < min || close <= 0) return 0;
  return Number(close.toFixed(stepDecimals(step)));
}
