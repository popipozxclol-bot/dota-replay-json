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
    --hidden-import PIL.Image `
    --hidden-import PIL.ImageDraw `
    --hidden-import PIL.ImageTk `
    --hidden-import pystray `
    --hidden-import pystray._win32 `
    --exclude-module kivy `
    app.py

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$exePath = Join-Path $PSScriptRoot "dist\DotaReplayJSON.exe"
if (-not (Test-Path $exePath)) {
    Write-Error "Expected EXE not found: $exePath"
    exit 1
}

& $exePath --version
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $exePath --help | Out-Null
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Built & smoke-checked: $exePath"
