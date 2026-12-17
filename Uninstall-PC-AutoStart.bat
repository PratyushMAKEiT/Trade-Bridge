@echo off
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'TradeBridgeHost.lnk'; ^
   if (Test-Path $lnk) { Remove-Item -Force $lnk; Write-Host 'Removed Startup shortcut:' $lnk } else { Write-Host 'No Startup shortcut found.' }"
pause
