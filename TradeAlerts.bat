@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" desktop_app.py --mode alerts
    exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw desktop_app.py --mode alerts
    exit /b 0
)
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe" "%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "C:\Python314\pythonw.exe" "C:\Python313\pythonw.exe" "C:\Python312\pythonw.exe") do (
    if exist %%P (
        start "" %%P desktop_app.py --mode alerts
        exit /b 0
    )
)
python desktop_app.py --mode alerts
if errorlevel 1 pause
