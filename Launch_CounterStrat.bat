@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [CounterStrat] First-time setup: creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [CounterStrat] ERROR: Python 3.11+ was not found on PATH.
        pause
        exit /b 1
    )
    echo [CounterStrat] Installing dependencies from requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [CounterStrat] ERROR: Dependency installation failed.
        pause
        exit /b 1
    )
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" main.py
) else (
    start "" ".venv\Scripts\python.exe" main.py
)
exit /b 0
