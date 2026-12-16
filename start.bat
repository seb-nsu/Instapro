@echo off
rem Instapro starten (Oberflaeche im Browser unter http://127.0.0.1:8517)
cd /d "%~dp0"
call "%~dp0umgebung.bat"
"%~dp0.venv\Scripts\instapro.exe" start
