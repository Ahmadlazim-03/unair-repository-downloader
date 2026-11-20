# Builds Arsip into a Windows application and an installer friends can run.
# Needs Python 3.11+, Node 22+ and Inno Setup on THIS machine only; the people
# you share the installer with need none of them.
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location $project
try {
    $python = Join-Path $project '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Gagal membuat virtual environment.' }
    }
    & $python -m pip install --disable-pip-version-check -q -r backend\requirements.txt pyinstaller
    if ($LASTEXITCODE -ne 0) { throw 'Instalasi dependensi Python gagal.' }

    # The VPN binary is fetched here, pinned by hash, so it can be bundled.
    $vendor = Join-Path $project 'vendor'
    $wireproxy = Join-Path $vendor 'wireproxy.exe'
    if (-not (Test-Path -LiteralPath $wireproxy)) {
        Write-Host 'Mengunduh Wireproxy...'
        New-Item -ItemType Directory -Path $vendor -Force | Out-Null
        $archive = Join-Path $env:TEMP 'wireproxy_windows_amd64.tar.gz'
        Invoke-WebRequest -Uri 'https://github.com/windtf/wireproxy/releases/download/v1.1.3/wireproxy_windows_amd64.tar.gz' -OutFile $archive
        $expected = 'bce041ea9fe0f8a3351301dcbe29cdf6a523bb25cf9c62f17ebb5699a8051d0f'
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash.ToLowerInvariant()
        if ($actual -ne $expected) { throw "Checksum Wireproxy tidak cocok: $actual" }
        tar -xzf $archive -C $vendor
        Remove-Item -LiteralPath $archive -Force
    }
    if (-not (Test-Path -LiteralPath $wireproxy)) { throw 'vendor\wireproxy.exe tidak tersedia.' }

    if (-not (Test-Path -LiteralPath (Join-Path $project 'node_modules'))) {
        npm.cmd ci
        if ($LASTEXITCODE -ne 0) { throw 'Instalasi dependensi frontend gagal.' }
    }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Build frontend gagal.' }

    Remove-Item -Recurse -Force (Join-Path $project 'build'), (Join-Path $project 'release') -ErrorAction SilentlyContinue
    & $python -m PyInstaller --noconfirm --clean --onedir --name Arsip --windowed `
        --icon assets\arsip.ico `
        --add-data "dist;dist" `
        --add-data "backend/certs;backend/certs" `
        --add-data "vendor/wireproxy.exe;vendor" `
        --collect-submodules uvicorn `
        --collect-data certifi `
        --collect-all pymupdf `
        --collect-all webview `
        --collect-all clr_loader `
        --collect-all pythonnet `
        --hidden-import cryptography.hazmat.primitives.asymmetric.x25519 `
        --distpath release `
        launcher.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller gagal membangun aplikasi.' }

    $appDir = Join-Path $project 'release\Arsip'
    if (-not (Test-Path -LiteralPath (Join-Path $appDir 'Arsip.exe'))) { throw 'Arsip.exe tidak terbentuk.' }
    Copy-Item -LiteralPath (Join-Path $project 'BACA-DULU.txt') -Destination $appDir -ErrorAction SilentlyContinue

    # Installer
    # winget installs Inno Setup per-user by default, so check there too.
    $iscc = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if (-not $iscc) {
        $command = Get-Command ISCC.exe -ErrorAction SilentlyContinue
        if ($command) { $iscc = $command.Source }
    }
    if (-not $iscc) {
        Write-Warning 'Inno Setup tidak ditemukan; hanya folder aplikasi yang dibuat.'
        Write-Warning 'Pasang dengan: winget install JRSoftware.InnoSetup'
    } else {
        & $iscc (Join-Path $project 'packaging\arsip.iss')
        if ($LASTEXITCODE -ne 0) { throw 'Inno Setup gagal membuat installer.' }
    }

    Write-Host ''
    Write-Host "Aplikasi : $appDir\Arsip.exe"
    $setup = Join-Path $project 'release\Arsip-Setup.exe'
    if (Test-Path -LiteralPath $setup) {
        $size = [math]::Round((Get-Item $setup).Length / 1MB, 1)
        Write-Host "Installer: $setup ($size MB)"
        Write-Host 'Bagikan file installer itu. Teman Anda cukup menjalankannya; tidak perlu Python, Node, atau eduVPN.'
        Write-Host 'Windows SmartScreen akan menahan installer tanpa tanda tangan: More info -> Run anyway.'
    }
} finally { Pop-Location }
