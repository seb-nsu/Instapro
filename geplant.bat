@echo off
rem Wird bei der Anmeldung und taeglich aufgerufen: Eingang holen, Auftraege abarbeiten, beenden.
cd /d "%~dp0"
call "%~dp0umgebung.bat"
"%~dp0.venv\Scripts\instapro.exe" geplant --minuten 120 >> "%~dp0daten\geplant.log" 2>&1
