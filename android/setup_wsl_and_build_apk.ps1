# Автоматическая установка окружения (WSL2 + Ubuntu + SDK/NDK/Buildozer) и сборка Android APK
$ErrorActionPreference = 'Stop'
$RootDir = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

Write-Host "=== Проверка WSL2 и Ubuntu ===" -ForegroundColor Cyan
$hasUbuntu = $false
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::Unicode
    $distros = wsl.exe -l -q 2>$null
    if ($distros -and ($distros -match 'Ubuntu')) {
        $hasUbuntu = $true
    }
} catch {}

if (-not $hasUbuntu) {
    Write-Host "WSL2 с Ubuntu ещё не установлен. Запускаю установку (подтвердите окно UAC)..." -ForegroundColor Yellow
    Start-Process wsl.exe -ArgumentList '--install', '-d', 'Ubuntu' -Verb RunAs -Wait
    Write-Host "`nПосле завершения установки Ubuntu (и перезагрузки ПК, если Windows её запросит) запустите этот скрипт повторно." -ForegroundColor Green
    exit 0
}

$wslPath = ($RootDir -replace '^([A-Za-z]):', { '/mnt/' + $_.Groups[1].Value.ToLower() }) -replace '\\', '/'
Write-Host "Найден Ubuntu в WSL. Устанавливаю пакеты и запускаю сборку APK из $wslPath..." -ForegroundColor Green

$bashCmd = @"
set -euo pipefail
cd '$wslPath'
sed -i 's/\r$//' android/build_apk.sh
chmod +x android/build_apk.sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  build-essential git zip unzip curl lbzip2 xz-utils patch \
  openjdk-17-jdk python3-pip python3-venv autoconf libtool libltdl-dev \
  pkg-config zlib1g-dev libncurses-dev cmake libffi-dev libssl-dev \
  automake autopoint gettext lld
if [ ! -d "\$HOME/buildozer-venv" ]; then
  python3 -m venv "\$HOME/buildozer-venv"
fi
source "\$HOME/buildozer-venv/bin/activate"
pip install --upgrade pip
pip install "setuptools>=68,<81" "buildozer>=1.5.0" "cython>=0.29.36,<3.1"
./android/build_apk.sh
"@

wsl.exe -d Ubuntu -- bash -lc $bashCmd
Write-Host "`nГотово! Итоговый APK лежит в $RootDir\bin" -ForegroundColor Green
