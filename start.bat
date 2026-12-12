@echo off
REM ============================================================
REM  BOSS Beurs Borrel from source (for developers).
REM  Drafters: use BOSS-Beurs.exe from the GitHub Releases page instead.
REM  First run downloads a portable Python into data\tools (nothing is installed).
REM ============================================================
setlocal
cd /d "%~dp0"
title BOSS Beurs Borrel
set "TOOLS=%~dp0data\tools"
if not exist "%TOOLS%" mkdir "%TOOLS%"

if not exist "%TOOLS%\uv.exe" (
  echo  Downloading portable Python manager ^(one time^)...
  powershell -NoProfile -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; $ProgressPreference='SilentlyContinue'; $z=Join-Path $env:TEMP 'boss-uv.zip'; $d=Join-Path $env:TEMP 'boss-uv'; Invoke-WebRequest 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $z; if (Test-Path $d) { Remove-Item $d -Recurse -Force }; Expand-Archive $z -DestinationPath $d -Force; Get-ChildItem $d -Recurse -Filter 'uv*.exe' | Copy-Item -Destination '%TOOLS%' -Force"
)
if not exist "%TOOLS%\uv.exe" goto :failed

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
