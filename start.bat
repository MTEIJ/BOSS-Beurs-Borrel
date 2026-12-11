@echo off
REM BOSS Beurs Borrel - double-click to start (Windows)
cd /d "%~dp0"
if not exist .venv (
  echo Setting up for the first time...
  py -3 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install -q -r requirements.txt
if not exist config.yaml (
  copy config.example.yaml config.yaml >nul
  echo Created config.yaml - edit it, then start again.
  notepad config.yaml
  pause
  exit /b
)
python run.py
pause
