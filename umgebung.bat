@echo off
rem Alles bleibt im Instapro-Ordner: Browser, Modelle, Werkzeuge.
set "INSTAPRO_HOME=%~dp0"
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0werkzeuge\browser"
set "HF_HOME=%~dp0werkzeuge\modelle"
set "PATH=%~dp0.venv\Scripts;%PATH%"
set "PYTHONUTF8=1"
if not exist "%~dp0daten" mkdir "%~dp0daten"
