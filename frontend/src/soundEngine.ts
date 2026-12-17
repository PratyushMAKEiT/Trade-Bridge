export type SoundEventType =
  | "connected"
  | "order_placed"
  | "order_error"
  | "position_updated"
  | "breakeven_locked"
  | "trailing_step"
  | "profit_close"
  | "loss_close";

interface AndroidBridgeApi {
  playSound?: (eventType: string) => void;
  startAlertRing?: (symbol: string, target: number, trigger: number, note: string) => void;
  stopAlertRing?: () => void;
  setNotificationPrefs?: (
    liveBar: boolean,
    alertRing: boolean,
    alertPopup: boolean,
    tradeSound: boolean
  ) => void;
  vibrate?: (ms: number) => void;
  openSetup?: () => void;
  reconnectWake?: () => void;
}

declare global {
  interface Window {
    AndroidBridge?: AndroidBridgeApi;
  }
}

const SOUND_ENABLED_KEY = "trade_bridge_sound_enabled";
const ALERT_RING_KEY = "trade_bridge_alert_ring_enabled";
const ALERT_POPUP_KEY = "trade_bridge_alert_popup_enabled";
const LIVE_BAR_KEY = "trade_bridge_live_bar_enabled";

let audioCtx: AudioContext | null = null;
let soundEnabled = localStorage.getItem(SOUND_ENABLED_KEY) !== "false";
let alertRingEnabled = localStorage.getItem(ALERT_RING_KEY) !== "false";
let alertPopupEnabled = localStorage.getItem(ALERT_POPUP_KEY) !== "false";
let liveBarEnabled = localStorage.getItem(LIVE_BAR_KEY) !== "false";

let ringIntervalId: number | null = null;
let ringCycles = 0;

export function isSoundEnabled(): boolean {
  return soundEnabled;
}

export function isAlertRingEnabled(): boolean {
  return alertRingEnabled;
}

export function isAlertPopupEnabled(): boolean {
  return alertPopupEnabled;
}

export function isLiveBarEnabled(): boolean {
  return liveBarEnabled;
}

function syncAndroidPrefs(): void {
  try {
    window.AndroidBridge?.setNotificationPrefs?.(
      liveBarEnabled,
      alertRingEnabled,
      alertPopupEnabled,
      soundEnabled
    );
  } catch {
    // ignore
  }
}

export function setSoundEnabled(enabled: boolean): void {
  soundEnabled = enabled;
  localStorage.setItem(SOUND_ENABLED_KEY, enabled ? "true" : "false");
  if (enabled) unlockWebAudio();
  syncAndroidPrefs();
}

export function setAlertRingEnabled(enabled: boolean): void {
  alertRingEnabled = enabled;
  localStorage.setItem(ALERT_RING_KEY, enabled ? "true" : "false");
  if (!enabled) stopAlertRing();
  syncAndroidPrefs();
}

export function setAlertPopupEnabled(enabled: boolean): void {
  alertPopupEnabled = enabled;
  localStorage.setItem(ALERT_POPUP_KEY, enabled ? "true" : "false");
  syncAndroidPrefs();
}

export function setLiveBarEnabled(enabled: boolean): void {
  liveBarEnabled = enabled;
  localStorage.setItem(LIVE_BAR_KEY, enabled ? "true" : "false");
  syncAndroidPrefs();
}

export function isAndroidApp(): boolean {
  return Boolean(window.AndroidBridge && typeof window.AndroidBridge.playSound === "function");
}

export function unlockWebAudio(): void {
  try {
    const Ctx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    if (!audioCtx) {
      audioCtx = new Ctx();
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
  } catch {
    // ignore
  }
}

function scheduleTone(
  ctx: AudioContext,
  freq: number,
  startOffset: number,
  duration: number,
  gainPeak = 0.14,
  wave: OscillatorType = "triangle"
): void {
  const start = ctx.currentTime + startOffset;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = wave;
  osc.frequency.setValueAtTime(freq, start);

  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(gainPeak, start + 0.012);
  gain.gain.exponentialRampToValueAtTime(0.0001, start + duration);

  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start(start);
  osc.stop(start + duration + 0.02);
}

function playWebAudio(event: SoundEventType): void {
  unlockWebAudio();
  if (!audioCtx || audioCtx.state === "suspended") return;
  switch (event) {
    case "connected":
      scheduleTone(audioCtx, 587.33, 0.0, 0.09, 0.11, "sine");
      scheduleTone(audioCtx, 880.0, 0.08, 0.16, 0.13, "triangle");
      break;
    case "order_placed":
      scheduleTone(audioCtx, 523.25, 0.0, 0.07, 0.13, "triangle");
      scheduleTone(audioCtx, 659.25, 0.06, 0.07, 0.14, "triangle");
      scheduleTone(audioCtx, 783.99, 0.12, 0.14, 0.16, "triangle");
      break;
    case "order_error":
      scheduleTone(audioCtx, 220.0, 0.0, 0.11, 0.16, "sawtooth");
      scheduleTone(audioCtx, 164.81, 0.11, 0.15, 0.16, "sawtooth");
      break;
    case "position_updated":
      scheduleTone(audioCtx, 880.0, 0.0, 0.08, 0.11, "sine");
      break;
    case "breakeven_locked":
      scheduleTone(audioCtx, 698.46, 0.0, 0.08, 0.13, "triangle");
      scheduleTone(audioCtx, 880.0, 0.07, 0.14, 0.15, "triangle");
      break;
    case "trailing_step":
      scheduleTone(audioCtx, 659.25, 0.0, 0.06, 0.09, "sine");
      scheduleTone(audioCtx, 987.77, 0.05, 0.12, 0.11, "sine");
      break;
    case "profit_close":
      scheduleTone(audioCtx, 783.99, 0.0, 0.08, 0.14, "triangle");
      scheduleTone(audioCtx, 1046.5, 0.07, 0.18, 0.16, "triangle");
      break;
    case "loss_close":
      scheduleTone(audioCtx, 329.63, 0.0, 0.1, 0.11, "sine");
      scheduleTone(audioCtx, 261.63, 0.09, 0.14, 0.11, "sine");
      break;
  }
}

export function playSound(event: SoundEventType): void {
  if (!soundEnabled) return;
  if (window.AndroidBridge && typeof window.AndroidBridge.playSound === "function") {
    try {
      window.AndroidBridge.playSound(event);
      return;
    } catch {
      // fallback
    }
  }
  playWebAudio(event);
}

function playSingleAlertRingBell(): void {
  unlockWebAudio();
  if (!audioCtx || audioCtx.state === "suspended") return;
  scheduleTone(audioCtx, 1046.5, 0.0, 0.14, 0.22, "triangle");
  scheduleTone(audioCtx, 1318.5, 0.12, 0.14, 0.22, "triangle");
  scheduleTone(audioCtx, 1046.5, 0.28, 0.14, 0.22, "triangle");
  scheduleTone(audioCtx, 1567.98, 0.40, 0.25, 0.25, "triangle");
}

export function startAlertRing(
  symbol: string,
  targetPrice: number,
  triggerPrice: number,
  note: string
): void {
  if (!alertRingEnabled) return;
  if (window.AndroidBridge && typeof window.AndroidBridge.startAlertRing === "function") {
    try {
      window.AndroidBridge.startAlertRing(symbol, targetPrice, triggerPrice, note);
      return;
    } catch {
      // fallback
    }
  }
  stopAlertRing();
  ringCycles = 0;
  playSingleAlertRingBell();
  ringIntervalId = window.setInterval(() => {
    ringCycles += 1;
    if (ringCycles >= 15) {
      stopAlertRing();
      return;
    }
    playSingleAlertRingBell();
  }, 1350);
}

export function stopAlertRing(): void {
  if (ringIntervalId !== null) {
    window.clearInterval(ringIntervalId);
    ringIntervalId = null;
  }
  try {
    window.AndroidBridge?.stopAlertRing?.();
  } catch {
    // ignore
  }
}
