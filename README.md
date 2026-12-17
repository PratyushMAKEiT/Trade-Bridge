# Trade Bridge — MT5 Execution, Trade Alerts, Android Samsung Live Panel & Cloudflare Hosting

Fast dual-instrument execution cockpit for **XAU/USD** and **BTC/USD** connected to MetaTrader 5 (`MT5 Desktop\MetaTrader 5 Executer\terminal64.exe` inside the Trade Bridge folder), with **PC Desktop mode**, **Native Android Apps (`TradeBridge-Android.apk` & `TradeAlerts-Android.apk`)** working both on Wi-Fi and anywhere via **`dilulabs.space` (Cloudflare Tunnel)**, **2-Way Synced Price Alerts on any MT5 symbol**, **Samsung Notification Shade Live Trade Panel**, **Auto-Lot Risk/Reward**, **Cent Account Detection**, and **Smart Flow Adaptive Trailing SL**.

## Fresh Install on a New Windows PC (1-Click Setup)

1. Open Command Prompt (normal user folder, not `System32`) and clone onto your Desktop:
   ```bat
   cd /d "%USERPROFILE%\Desktop"
   git clone https://github.com/PratyushMAKEiT/Trade-Bridge.git
   cd Trade-Bridge
   ```
2. Double-click **[Setup-New-PC.bat](Setup-New-PC.bat)** — it automatically:
   - Installs/verifies **Python 3.11+**, creates `.venv`, and installs all dependencies from [requirements.txt](requirements.txt).
   - Uses the prebuilt [frontend/dist](frontend/dist/index.html) bundle (no Node.js required on the trading PC).
   - Checks for `MT5 Desktop\MetaTrader 5 Executer\terminal64.exe` (or lets you point to an existing MT5 install / download official MetaTrader 5).
   - Generates a fresh `data/settings.json` with a new random 6-digit Pairing PIN & API token.
   - Installs **`cloudflared`** and configures your **Cloudflare Tunnel** Windows service (`HTTP -> 127.0.0.1:8766`).
   - Adds Windows Firewall rules (`TCP 8765, 8766`, `UDP 8767`), enables Windows login auto-start, and creates Desktop shortcuts for **Trade Bridge** & **Trade Alerts**.

> [!TIP]
> Because `data/settings.json` stores `MT5 Desktop\MetaTrader 5 Executer\terminal64.exe` as a portable relative path inside the repository root, moving the entire `Trade Bridge` folder to another drive or directory later keeps working automatically. Re-run [Install-PC-AutoStart.bat](Install-PC-AutoStart.bat) if you move the folder so the Windows Startup shortcut points to the new path.

## Quick Start (Windows PC)

- Double-click **[TradeBridge.bat](TradeBridge.bat)** to launch the full desktop trading terminal (`desktop_app.py`).
- Double-click **[TradeAlerts.bat](TradeAlerts.bat)** to launch the standalone Active Price Alerts window (`desktop_app.py --mode alerts`).
- Run **[Start-PC-Host-Agent.bat](Start-PC-Host-Agent.bat)** (or **[Install-PC-AutoStart.bat](Install-PC-AutoStart.bat)** for Windows startup auto-run) to keep the tray wake & Cloudflare proxy agent live (`port 8766`).

## Cloudflare Tunnel Setup (`dilulabs.space` — Works Everywhere)

1. Open **Cloudflare Zero Trust → Networks → Tunnels → Your Tunnel**.
2. Under **Public Hostname → Add a public hostname**:
   - **Subdomain**: `trade`
   - **Domain**: `dilulabs.space` (full URL: `https://trade.dilulabs.space`)
   - **Service Type**: `HTTP`
   - **URL**: `127.0.0.1:8766`
3. When installing on a new PC, copy the tunnel connector token into [Setup-New-PC.bat](Setup-New-PC.bat) (or run `cloudflared service install <TOKEN>` in an Administrator terminal).
4. Open **Trade Bridge** or **Trade Alerts** on Android: both apps try home Wi-Fi (~1ms) first and seamlessly route through `https://trade.dilulabs.space` on mobile data or external Wi-Fi. All proxied requests enforce your PIN/Token (`CF-Connecting-IP` / `X-Bridge-Proxy`).

## Android Apps (`TradeBridge-Android.apk` & `TradeAlerts-Android.apk`)

- **[TradeBridge-Android.apk](TradeBridge-Android.apk)** (`com.tradebridge.mt5`): Full trading terminal + Samsung Live Trade Notification Pane (balance/equity/free margin in `$` even on Cent accounts, live floating P/L, open trade breakdown) + background wake of PC & MT5.
- **[TradeAlerts-Android.apk](TradeAlerts-Android.apk)** (`com.tradebridge.alerts`): Dedicated standalone Price Alerts monitor — 2-way synced with Trade Bridge, Samsung Notification Pane showing all watched instruments & target distances, loud `STREAM_ALARM` silent/vibrate-bypass ring, and modern **Appear On Top** popup overlay even when the app is closed.
