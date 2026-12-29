# Windows-Aufgabe "Instapro Eingang": holt alle 3 Stunden nur die geteilten Links, auch wenn die Oberfläche zu ist.
# Telegram hebt Nachrichten 24 Stunden auf. Der tägliche Lauf um 12 Uhr allein kann das knapp verpassen.
# Kein Adminrecht nötig. Löschen: eingang-aufgabe.ps1 -Entfernen
param([switch]$Entfernen)
$ErrorActionPreference = "Stop"
$Name = "Instapro Eingang"

if ($Entfernen) {
    if (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false
        Write-Host "Aufgabe gelöscht."
    } else { Write-Host "Die Aufgabe gibt es nicht." }
    exit 0
}

$exe = Join-Path $PSScriptRoot ".venv\Scripts\instapro.exe"
if (-not (Test-Path $exe)) { throw "instapro.exe fehlt. Bitte zuerst installieren.bat ausführen." }

$aktion = New-ScheduledTaskAction -Execute $exe -Argument "eingang" -WorkingDirectory $PSScriptRoot
$ausloeser = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 3)
$einst = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $Name -Action $aktion -Trigger $ausloeser -Settings $einst -Force | Out-Null
Write-Host "Aufgabe angelegt: alle 3 Stunden, zum ersten Mal in 5 Minuten." -ForegroundColor Green
