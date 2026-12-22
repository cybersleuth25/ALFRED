@echo off
:: Starts the JARVIS app with Windows, minimised in the taskbar (the same as start_alfred.vbs).
cd /d "%~dp0"
start "" "venv\Scripts\pythonw.exe" jarvis_app.py --minimised
