# Frogger 1 — Windows Auto-Installer
# Usage: irm https://raw.githubusercontent.com/FroggerGR/Frogger01/main/scripts/install.ps1 | iex
$ErrorActionPreference = "Stop"

$Repo = "FroggerGR/Frogger01"
$ApiUrl = "https://api.github.com/repos/$Repo/releases"

Write-Host "Checking latest Frogger 1 release..." -ForegroundColor Cyan
$releases = Invoke-RestMethod -Uri $ApiUrl -Headers @{ "User-Agent" = "Frogger-Installer" }
$release = $releases | Select-Object -First 1

$asset = $null
if ($release -and $release.assets) {
    $asset = $release.assets | Where-Object { $_.name -match "setup\.exe$|\.msi$" } | Select-Object -First 1
}

if ($asset) {
    $outPath = Join-Path $env:TEMP $asset.name
    Write-Host "Downloading $($asset.name)..." -ForegroundColor Green
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $outPath
    Write-Host "Launching Frogger 1 installer..." -ForegroundColor Green
    Start-Process -FilePath $outPath -Wait
    Write-Host "Frogger 1 installation complete!" -ForegroundColor Cyan
    exit 0
}

# Fallback: install Python desktop package directly if release assets are still building
Write-Host "Prebuilt installer not found yet; installing Frogger 1 Desktop via Python..." -ForegroundColor Yellow
$installDir = Join-Path $env:LOCALAPPDATA "Frogger\app"
New-Item -ItemType Directory -Force -Path $installDir | Out-Null

$venvPy = Join-Path $installDir ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    python -m venv (Join-Path $installDir ".venv")
}
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install "git+https://github.com/$Repo.git#subdirectory=backend[lan]"

Write-Host "Frogger 1 installed! Starting..." -ForegroundColor Green
& (Join-Path $installDir ".venv\Scripts\frogger-desktop.exe") --desktop-mode
