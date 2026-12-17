$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Trade Bridge - Fresh Windows PC Installer (MT5 + Cloudflare)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "Install folder: $Root" -ForegroundColor DarkGray
Write-Host ""

# Guard against running from protected Windows folders (e.g. C:\Windows\System32\Trade-Bridge)
$winDirNorm = ([IO.Path]::GetFullPath($env:WINDIR)).TrimEnd("\").ToLowerInvariant()
$rootNorm = ([IO.Path]::GetFullPath($Root)).TrimEnd("\").ToLowerInvariant()
$needsRelocate = ($rootNorm.StartsWith($winDirNorm + "\") -or $rootNorm -eq $winDirNorm)
if (-not $needsRelocate) {
    $probe = Join-Path $Root ".tb_write_probe"
    try {
        [IO.File]::WriteAllText($probe, "ok")
        Remove-Item $probe -Force -ErrorAction SilentlyContinue
    } catch {
        $needsRelocate = $true
    }
}
if ($needsRelocate) {
    $desktopTarget = Join-Path ([Environment]::GetFolderPath("Desktop")) "Trade-Bridge"
    Write-Host "WARNING: '$Root' is a protected/non-writable Windows folder!" -ForegroundColor Red
    Write-Host "Copying Trade Bridge to Desktop: $desktopTarget ..." -ForegroundColor Yellow
    if (-not (Test-Path $desktopTarget)) {
        New-Item -ItemType Directory -Path $desktopTarget -Force | Out-Null
        Copy-Item -Path (Join-Path $Root "*") -Destination $desktopTarget -Recurse -Force -Exclude ".venv"
    }
    $Root = $desktopTarget
    Set-Location $Root
    Write-Host "Switched install folder to: $Root" -ForegroundColor Green
    Write-Host ""
}

function Find-PythonExe {
    $candidates = @()
    foreach ($cmdName in @("python", "python3")) {
        $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -notlike "*WindowsApps*") {
            $candidates += $cmd.Source
        }
    }
    foreach ($ver in @("Python314", "Python313", "Python312", "Python311")) {
        $candidates += "$env:LOCALAPPDATA\Programs\Python\$ver\python.exe"
        $candidates += "C:\$ver\python.exe"
        $candidates += "C:\Program Files\$ver\python.exe"
    }
    foreach ($c in $candidates | Select-Object -Unique) {
        if ($c -and (Test-Path $c)) {
            try {
                $v = & $c -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
                if ($v -and ([version]$v -ge [version]"3.11")) {
                    return $c
                }
            } catch {}
        }
    }
    return $null
}

function Find-CloudflaredExe {
    $cmd = Get-Command "cloudflared" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @(
        "C:\Program Files (x86)\cloudflared\cloudflared.exe",
        "C:\Program Files\cloudflared\cloudflared.exe"
    )) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Invoke-ElevatedCommand {
    param([string]$ScriptText)
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($ScriptText))
    $proc = Start-Process powershell -Verb RunAs -Wait -PassThru -ArgumentList "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $encoded"
    return ($proc.ExitCode -eq 0)
}

# 1. Python 3.11+ & Virtual Environment
Write-Host "[1/6] Checking Python 3.11+..." -ForegroundColor Yellow
$pyExe = Find-PythonExe
if (-not $pyExe) {
    Write-Host "  Python 3.11+ not found. Installing Python 3.12 via winget..." -ForegroundColor Cyan
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        $pyExe = Find-PythonExe
    }
    if (-not $pyExe) {
        throw "Python 3.11+ is required. Install Python from https://www.python.org/downloads/ (check 'Add to PATH') and re-run Setup-New-PC.bat."
    }
}
Write-Host "  Using Python: $pyExe" -ForegroundColor Green

$venvDir = Join-Path $Root ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"
$venvPyw = Join-Path $venvDir "Scripts\pythonw.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "  Creating virtual environment (.venv)..." -ForegroundColor Cyan
    & $pyExe -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
        throw "Failed to create Python virtual environment in $venvDir. Make sure Trade-Bridge is placed on your Desktop (not in C:\Windows\System32)."
    }
}

Write-Host "  Installing Python dependencies from requirements.txt..." -ForegroundColor Cyan
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r (Join-Path $Root "requirements.txt")

# 2. Frontend dist check
Write-Host "[2/6] Checking web UI bundle..." -ForegroundColor Yellow
$distIndex = Join-Path $Root "frontend\dist\index.html"
if (Test-Path $distIndex) {
    Write-Host "  Prebuilt frontend/dist found (no Node.js required)." -ForegroundColor Green
} else {
    Write-Host "  frontend/dist missing — building UI with npm..." -ForegroundColor Cyan
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "frontend/dist is missing and Node.js/npm is not installed."
    }
    Push-Location (Join-Path $Root "frontend")
    npm install
    npm run build
    Pop-Location
}

# 3. MetaTrader 5 Desktop setup
Write-Host "[3/6] Checking MetaTrader 5 executable..." -ForegroundColor Yellow
$bundledMt5Dir = Join-Path $Root "MT5 Desktop\MetaTrader 5 Executer"
$bundledMt5Exe = Join-Path $bundledMt5Dir "terminal64.exe"
$chosenMt5Path = $null

if (Test-Path $bundledMt5Exe) {
    Write-Host "  Found bundled MT5: $bundledMt5Exe" -ForegroundColor Green
} else {
    $commonMt5 = @(
        "C:\Program Files\MetaTrader 5\terminal64.exe",
        "D:\MetaTrader 5 Executer\terminal64.exe",
        "E:\MetaTrader 5 Executer\terminal64.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1

    Write-Host "  MT5 not yet present at: $bundledMt5Exe" -ForegroundColor DarkYellow
    Write-Host "  Choose how to set up MetaTrader 5 on this PC:" -ForegroundColor Cyan
    Write-Host "    [1] Point to an existing terminal64.exe folder on this PC"
    Write-Host "    [2] Download official MetaTrader 5 installer (mt5setup.exe)"
    Write-Host "    [3] Skip for now (configure inside Settings later)"
    $mt5Choice = Read-Host "  Select [1/2/3] (default: 2)"
    if (-not $mt5Choice) { $mt5Choice = "2" }

    if ($mt5Choice -eq "1") {
        $hint = if ($commonMt5) { " (detected: $commonMt5)" } else { "" }
        $entered = Read-Host "  Enter path to terminal64.exe or its folder$hint"
        if (-not $entered -and $commonMt5) { $entered = $commonMt5 }
        $entered = $entered.Trim('"').Trim()
        if ($entered) {
            if ((Test-Path $entered -PathType Container) -and (Test-Path (Join-Path $entered "terminal64.exe"))) {
                $entered = Join-Path $entered "terminal64.exe"
            }
            $chosenMt5Path = $entered
            Write-Host "  Configured MT5 path: $chosenMt5Path" -ForegroundColor Green
        }
    } elseif ($mt5Choice -eq "2") {
        New-Item -ItemType Directory -Path $bundledMt5Dir -Force | Out-Null
        $installer = Join-Path $env:TEMP "mt5setup.exe"
        Write-Host "  Downloading mt5setup.exe..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri "https://download.mql5.com/cdn/web/metaquotes.ltd/mt5/mt5setup.exe" -OutFile $installer
        Write-Host "  In the MT5 installer Settings, set Installation Folder to:" -ForegroundColor Green
        Write-Host "    $bundledMt5Dir" -ForegroundColor White
        Start-Process $installer -Wait
    }
}

# 4. Initialize fresh data/settings.json
Write-Host "[4/6] Configuring Trade Bridge settings (fresh PIN & Token)..." -ForegroundColor Yellow
$defaultDomain = Read-Host "  Cloudflare Remote URL (press Enter for https://trade.dilulabs.space)"
if ([string]::IsNullOrWhiteSpace($defaultDomain)) {
    $defaultDomain = "https://trade.dilulabs.space"
}
$defaultDomain = $defaultDomain.Trim().TrimEnd("/")

$initPy = @"
from backend.config import load_settings, save_settings, resolve_mt5_path
s = load_settings()
s.remote_url = r'''$defaultDomain'''
s.auto_launch_mt5 = True
s.lan_enabled = True
custom = r'''$($chosenMt5Path -replace "'", "")'''.strip()
if custom:
    s.mt5_path = resolve_mt5_path(custom, allow_missing_external=True)
save_settings(s)
print(f'PIN={s.access_pin}')
print(f'MT5={s.mt5_path}')
"@
$cfgOut = & $venvPy -c $initPy
$pinLine = ($cfgOut | Where-Object { $_ -like "PIN=*" } | Select-Object -First 1) -replace "^PIN=", ""
Write-Host "  Settings saved in data\settings.json | Pairing PIN: $pinLine" -ForegroundColor Green

# 5. Cloudflare Tunnel (cloudflared) Setup
Write-Host "[5/6] Setting up Cloudflare Tunnel (cloudflared)..." -ForegroundColor Yellow
$cfExe = Find-CloudflaredExe
if (-not $cfExe) {
    Write-Host "  Installing cloudflared..." -ForegroundColor Cyan
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id Cloudflare.cloudflared --accept-package-agreements --accept-source-agreements
        $cfExe = Find-CloudflaredExe
    }
    if (-not $cfExe) {
        $msi = Join-Path $env:TEMP "cloudflared-windows-amd64.msi"
        Invoke-WebRequest -Uri "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.msi" -OutFile $msi
        Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /qn" -Verb RunAs -Wait
        $cfExe = Find-CloudflaredExe
    }
}

if ($cfExe) {
    Write-Host "  cloudflared installed at: $cfExe" -ForegroundColor Green
    $cfSvc = Get-Service "Cloudflared" -ErrorAction SilentlyContinue
    if ($cfSvc -and $cfSvc.Status -eq "Running") {
        Write-Host "  Cloudflared Windows service is already installed and running." -ForegroundColor Green
    } else {
        Write-Host ""
        Write-Host "  To enable anywhere access via Cloudflare Tunnel:" -ForegroundColor Cyan
        Write-Host "    1. Open Cloudflare Zero Trust -> Networks -> Tunnels -> Create/Configure Tunnel"
        Write-Host "    2. Add Public Hostname: HTTP -> 127.0.0.1:8766 (e.g. trade.dilulabs.space)"
        Write-Host "    3. Copy the connector token (or paste below; leave blank to configure later)"
        $cfToken = Read-Host "  Paste Cloudflare Tunnel token (or Enter to skip)"
        $cfToken = ($cfToken -replace '^.*--token\s+', '').Trim()
        if ($cfToken) {
            Write-Host "  Installing & starting Cloudflared service (UAC prompt may appear)..." -ForegroundColor Cyan
            $okCf = Invoke-ElevatedCommand -ScriptText "& `"$cfExe`" service install $cfToken; Start-Service Cloudflared -ErrorAction SilentlyContinue"
            if ($okCf) {
                Write-Host "  Cloudflared service installed and started!" -ForegroundColor Green
            } else {
                Write-Host "  Warning: Could not register Cloudflared service automatically. Run as Admin:" -ForegroundColor Red
                Write-Host "    `"$cfExe`" service install <YOUR_TOKEN>" -ForegroundColor White
            }
        } else {
            Write-Host "  Skipped Cloudflare token install (LAN Wi-Fi still works immediately)." -ForegroundColor DarkGray
        }
    }
} else {
    Write-Host "  Warning: cloudflared not found. Install manually from Cloudflare Zero Trust dashboard." -ForegroundColor Red
}

# 6. Firewall Rules, Windows Login Auto-Start & Shortcuts
Write-Host "[6/6] Adding Firewall Rules, Auto-Start & Desktop Shortcuts..." -ForegroundColor Yellow
$addFw = Read-Host "  Allow LAN Wi-Fi ports 8765-8767 in Windows Firewall (UAC prompt)? [Y/n]"
if (-not $addFw -or $addFw.Trim().ToLower() -ne "n") {
    $fwScript = @"
netsh advfirewall firewall delete rule name="Trade Bridge TCP 8765-8766" >`$null 2>&1
netsh advfirewall firewall delete rule name="Trade Bridge UDP 8767" >`$null 2>&1
netsh advfirewall firewall add rule name="Trade Bridge TCP 8765-8766" dir=in action=allow protocol=TCP localport=8765,8766 profile=any
netsh advfirewall firewall add rule name="Trade Bridge UDP 8767" dir=in action=allow protocol=UDP localport=8767 profile=any
"@
    Invoke-ElevatedCommand -ScriptText $fwScript | Out-Null
}

# Startup shortcut -> TradeBridgeHost.lnk
$startupDir = [Environment]::GetFolderPath("Startup")
$ws = New-Object -ComObject WScript.Shell
$scHost = $ws.CreateShortcut((Join-Path $startupDir "TradeBridgeHost.lnk"))
$scHost.TargetPath = $venvPyw
$scHost.Arguments = "pc_agent.py"
$scHost.WorkingDirectory = $Root
$scHost.Description = "Trade Bridge Android Wake & Cloudflare Host Agent"
$scHost.Save()

# Desktop shortcuts -> Trade Bridge & Trade Alerts
$desktopDir = [Environment]::GetFolderPath("Desktop")
foreach ($entry in @(
    @{ Name = "Trade Bridge.lnk"; Args = "desktop_app.py"; Desc = "Trade Bridge MT5 Executer" },
    @{ Name = "Trade Alerts.lnk"; Args = "desktop_app.py --mode alerts"; Desc = "Trade Alerts Active Price Alerts" }
)) {
    $sc = $ws.CreateShortcut((Join-Path $desktopDir $entry.Name))
    $sc.TargetPath = $venvPyw
    $sc.Arguments = $entry.Args
    $sc.WorkingDirectory = $Root
    $sc.Description = $entry.Desc
    $sc.Save()
}

# Start host agent now
Start-Process -FilePath $venvPyw -ArgumentList "pc_agent.py" -WorkingDirectory $Root

$lanIp = (& $venvPy -c "from pc_agent import get_lan_ip; print(get_lan_ip())").Trim()
Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Setup Complete!" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Desktop Launchers : Desktop -> 'Trade Bridge' & 'Trade Alerts'"
Write-Host "  Auto-Start Agent  : Running on port 8766 (auto-starts on Windows login)"
Write-Host "  LAN Wi-Fi IP      : $lanIp"
Write-Host "  Cloudflare URL    : $defaultDomain"
Write-Host "  New PC 6-Digit PIN: $pinLine  (use this in TradeBridge-Android.apk & TradeAlerts-Android.apk)"
Write-Host "  Android APKs      : TradeBridge-Android.apk & TradeAlerts-Android.apk"
Write-Host ""
Write-Host "Next: Log into your MT5 broker account once inside MT5 Desktop, then click 'Trade Bridge'!" -ForegroundColor Cyan
