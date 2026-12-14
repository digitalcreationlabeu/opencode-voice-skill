@echo off
REM Start Voice PTT (single instance) + OpenCode Desktop
cd /d "%~dp0"
start "Voice PTT" /MIN pythonw bridge.py listen --mode ptt
start "" "%LOCALAPPDATA%\Programs\ai.opencode.desktop\OpenCode.exe"
