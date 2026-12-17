@echo off
cd /d "%~dp0"
echo Installing Trade Bridge Host Agent to Windows Startup...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$root = '%~dp0'.TrimEnd('\'); ^
   $startup = [Environment]::GetFolderPath('Startup'); ^
   $lnk = Join-Path $startup 'TradeBridgeHost.lnk'; ^
   $venvPyw = Join-Path $root '.venv\Scripts\pythonw.exe'; ^
   $pyw = if (Test-Path $venvPyw) { $venvPyw } else { (Get-Command pythonw -ErrorAction SilentlyContinue).Source }; ^
   if (-not $pyw) { ^
     $pyw = @('Python314','Python313','Python312','Python311') | ForEach-Object { \"C:\$_\pythonw.exe\", \"$env:LOCALAPPDATA\Programs\Python\$_\pythonw.exe\" } | Where-Object { Test-Path $_ } | Select-Object -First 1 ^
   }; ^
   if (-not $pyw) { throw 'pythonw.exe not found. Run Setup-New-PC.bat first.' }; ^
   $ws = New-Object -ComObject WScript.Shell; ^
   $sc = $ws.CreateShortcut($lnk); ^
   $sc.TargetPath = $pyw; ^
   $sc.Arguments = 'pc_agent.py'; ^
   $sc.WorkingDirectory = $root; ^
   $sc.Description = 'Trade Bridge Android Wake & Discovery Agent'; ^
   $sc.Save(); ^
   Write-Host 'Created Startup shortcut:' $lnk '->' $pyw"

echo Starting Host Agent now...
call Start-PC-Host-Agent.bat
echo Done! Trade Bridge Host Agent will start automatically when you sign into Windows.
pause
