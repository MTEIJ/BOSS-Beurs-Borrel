@echo off
REM ============================================================
REM  BOSS Beurs Borrel - double-click to start (Windows)
REM  First run: downloads a portable Python + cloudflared into
REM  the tools folder (nothing is installed on the PC), then
REM  asks a few setup questions. After that it just starts.
REM ============================================================
setlocal
cd /d "%~dp0"
title BOSS Beurs Borrel
set "TOOLS=%~dp0tools"
if not exist "%TOOLS%" mkdir "%TOOLS%"

if not exist "%TOOLS%\uv.exe" (
  echo  Downloading portable Python manager ^(one time^)...
  powershell -NoProfile -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; $ProgressPreference='SilentlyContinue'; $z=Join-Path $env:TEMP 'boss-uv.zip'; $d=Join-Path $env:TEMP 'boss-uv'; Invoke-WebRequest 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $z; if (Test-Path $d) { Remove-Item $d -Recurse -Force }; Expand-Archive $z -DestinationPath $d -Force; Get-ChildItem $d -Recurse -Filter 'uv*.exe' | Copy-Item -Destination '%TOOLS%' -Force"
)
if not exist "%TOOLS%\uv.exe" goto :failed

if not exist "%TOOLS%\cloudflared.exe" (
  echo  Downloading cloudflared for the public link ^(one time^)...
  powershell -NoProfile -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' -OutFile '%TOOLS%\cloudflared.exe'"
)
if not exist "%TOOLS%\cloudflared.exe" echo  cloudflared download failed - the screens will only work on the local Wi-Fi.

REM keep Python and all packages inside the project folder
set "UV_PYTHON_INSTALL_DIR=%TOOLS%\python"
set "UV_CACHE_DIR=%TOOLS%\cache"
set "UV_PYTHON_PREFERENCE=only-managed"
echo  Starting... (the very first time this also downloads Python, about a minute)
"%TOOLS%\uv.exe" run --quiet --python 3.12 --with-requirements requirements.txt run.py
echo.
pause
exit /b

:failed
echo.
echo  Download failed. Check the internet connection and try again.
pause
