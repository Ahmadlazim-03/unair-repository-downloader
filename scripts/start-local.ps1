# Runs the app from source. The campus VPN must already be connected.
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Jalankan scripts\install.ps1 terlebih dahulu.' }
if (-not (Test-Path -LiteralPath (Join-Path $project 'dist\index.html'))) {
    Push-Location $project
    try { npm.cmd run build; if ($LASTEXITCODE -ne 0) { throw 'Build frontend gagal.' } } finally { Pop-Location }
}
& $python (Join-Path $project 'launcher.py')
