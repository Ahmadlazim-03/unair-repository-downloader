# One-time setup for running from source. For a shareable build use build-app.ps1.
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location $project
try {
    if (-not (Test-Path '.venv\Scripts\python.exe')) {
        python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Gagal membuat Python virtual environment.' }
    }
    & '.\.venv\Scripts\python.exe' -m pip install --disable-pip-version-check -q -r backend\requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Instalasi dependensi Python gagal.' }
    npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw 'Instalasi dependensi frontend gagal.' }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Build frontend gagal.' }
    Write-Host 'Instalasi selesai. Jalankan .\scripts\start-local.ps1'
} finally { Pop-Location }
