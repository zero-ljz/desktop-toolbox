@echo off
setlocal
cd /d "%~dp0"
uv run --locked --group build python scripts\build_portable.py
exit /b %errorlevel%
