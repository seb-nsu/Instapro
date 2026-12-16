# Instapro installieren (Windows). Wird von installieren.bat aufgerufen.
# Alles landet in diesem Ordner: uv, Python 3.12, Pakete (.venv), Browser, Modelle.
# Kein Adminrecht nötig. Erneut ausführen = aktualisieren.

$ErrorActionPreference = "Stop"
$Ordner = $PSScriptRoot
Set-Location $Ordner
$Werkzeuge = Join-Path $Ordner "werkzeuge"
New-Item -ItemType Directory -Force -Path $Werkzeuge, (Join-Path $Ordner "daten") | Out-Null

$env:UV_INSTALL_DIR = $Werkzeuge
$env:UV_NO_MODIFY_PATH = "1"
$env:UV_PYTHON_INSTALL_DIR = Join-Path $Werkzeuge "python"
$env:UV_CACHE_DIR = Join-Path $Werkzeuge "cache"
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Werkzeuge "browser"
$env:HF_HOME = Join-Path $Werkzeuge "modelle"
$env:INSTAPRO_HOME = $Ordner
$env:PYTHONUTF8 = "1"

function Schritt($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }

# 1) uv
$uv = Join-Path $Werkzeuge "uv.exe"
if (-not (Test-Path $uv)) {
    Schritt "Lade uv (Paketverwaltung)"
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
}

# 2) Python 3.12 und Umgebung
Schritt "Python 3.12 und Umgebung"
& $uv python install 3.12
if (-not (Test-Path (Join-Path $Ordner ".venv"))) { & $uv venv .venv --python 3.12 }
$py = Join-Path $Ordner ".venv\Scripts\python.exe"

# 3) Pakete
Schritt "Pakete installieren (beim ersten Mal einige Minuten)"
& $uv pip install --python $py -e .
if ($LASTEXITCODE -ne 0) { throw "Pakete konnten nicht installiert werden." }

# 4) Grafikkarte: onnxruntime gegen die DirectML-Fassung tauschen (AMD/Intel/NVIDIA unter Windows)
Schritt "Texterkennung auf der Grafikkarte (DirectML)"
# Beide Pakete teilen sich den Ordner site-packages\onnxruntime: erst beide entfernen, dann DirectML neu
# hineinschreiben (--reinstall), sonst bleibt ein leerer Ordner zurück („GraphOptimizationLevel“-Fehler).
& $uv pip uninstall --python $py onnxruntime onnxruntime-directml
& $uv pip install --python $py --reinstall "onnxruntime-directml==1.24.4"
& $py -c "from onnxruntime import GraphOptimizationLevel, get_available_providers as p; print('onnxruntime:', p())"
if ($LASTEXITCODE -ne 0) { throw "onnxruntime-directml ist nicht richtig installiert." }

# 5) Spürnase (privates Repo): mit Git, falls vorhanden, sonst über das GitHub-Token
Schritt "Spürnase (Webseiten, Bio-Links, YouTube)"
$Stand = "4137c1f257ae9ea20a74846a79ece34dcfd18ee4"
$ok = $false
if (Get-Command git -ErrorAction SilentlyContinue) {
    & $uv pip install --python $py "spuernase @ git+https://github.com/seb-nsu/Spuernase@$Stand"
    $ok = ($LASTEXITCODE -eq 0)
}
if (-not $ok) {
    $token = & $py -c "from instapro import geheim; print(geheim.hole('github_token'))"
    if (-not $token) {
        $sicher = Read-Host "GitHub-Token mit Lesezugriff auf Spuernase (Enter = ueberspringen)" -AsSecureString
        $token = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
            [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sicher))
    }
    if ($token) {
        $zip = Join-Path $env:TEMP "spuernase-$Stand.zip"
        Invoke-WebRequest -Uri "https://api.github.com/repos/seb-nsu/Spuernase/zipball/$Stand" `
            -Headers @{ Authorization = "Bearer $token"; "User-Agent" = "Instapro" } -OutFile $zip
        & $uv pip install --python $py $zip
        $ok = ($LASTEXITCODE -eq 0)
        Remove-Item $zip -ErrorAction SilentlyContinue
        $env:INSTAPRO_NEUES_TOKEN = $token
        & $py -c "import os; from instapro import geheim; geheim.hole('github_token') or geheim.setze('github_token', os.environ['INSTAPRO_NEUES_TOKEN'])"
        Remove-Item Env:INSTAPRO_NEUES_TOKEN
    }
}
if (-not $ok) { Write-Host "Spürnase übersprungen. Instapro nutzt dann einen einfachen Ersatz." -ForegroundColor Yellow }

# 6) Browser für die Instagram-Anmeldung und öffentliche Posts
Schritt "Browser (Chromium) für Anmeldung und Scrapling"
& (Join-Path $Ordner ".venv\Scripts\scrapling.exe") install

# 7) Modelle vorab laden, damit der erste Lauf nicht wartet
Schritt "Modelle laden (Texterkennung, Whisper small)"
& $py -c "from instapro.analyse import ocr, audio; ocr.engine(); audio.modell('small'); print('Modelle bereit')"

# 8) Verknüpfung auf dem Desktop und automatischer Lauf
Schritt "Desktop-Verknüpfung und automatischer Lauf"
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Instapro.lnk"))
$exe = Join-Path $Ordner ".venv\Scripts\instapro.exe"
# Direkt auf das Programm, nicht auf eine .bat (Virenscanner melden Verknüpfungen auf .bat-Dateien)
$lnk.TargetPath = $exe
$lnk.Arguments = "start"
$lnk.WorkingDirectory = $Ordner
$lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,22"
$lnk.Save()

# Bei der Anmeldung: Autostart-Ordner (braucht kein Adminrecht), minimiert
$auto = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Startup")) "Instapro Eingang.lnk"))
$auto.TargetPath = $exe
$auto.Arguments = "geplant --minuten 120 --log"
$auto.WorkingDirectory = $Ordner
$auto.WindowStyle = 7
$auto.Save()

# Täglich um 12:00 (holt nach, wenn der PC aus war)
$aktion = New-ScheduledTaskAction -Execute $exe -Argument "geplant --minuten 120 --log" -WorkingDirectory $Ordner
$ausloeser = New-ScheduledTaskTrigger -Daily -At 12:00
$einst = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3)
try {
    Register-ScheduledTask -TaskName "Instapro" -Action $aktion -Trigger $ausloeser -Settings $einst -Force | Out-Null
} catch {
    Write-Host "Geplante Aufgabe nicht angelegt ($($_.Exception.Message)). Autostart reicht auch." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Fertig. Starte Instapro über die Verknüpfung auf dem Desktop." -ForegroundColor Green
Write-Host "Dann unter Einstellungen: 1. Instagram anmelden, 2. GitHub-Token, 3. Telegram-Eingang."
