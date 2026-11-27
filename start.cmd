@echo off
setlocal
cd /d "%~dp0"
uv run --locked python -m desktop_toolbox %*
if errorlevel 1 pause
