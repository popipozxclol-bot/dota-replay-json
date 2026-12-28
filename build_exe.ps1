$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    $py = "python"
}

& $py -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --console `
    --name "DotaReplayJSON" `
    --add-data "dota_json\data;dota_json\data" `
    --collect-all gem `
    --collect-all zstandard `
    --collect-all orjson `
    --collect-all certifi `
    --hidden-import tkinter `
    --hidden-import tkinter.ttk `
    --hidden-import tkinter.filedialog `
    --hidden-import tkinter.messagebox `
    --exclude-module kivy `
    app.py

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Write-Host "Built: $(Join-Path $PSScriptRoot 'dist\DotaReplayJSON.exe')"
