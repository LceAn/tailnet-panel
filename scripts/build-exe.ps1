# Build a single-file Windows executable with PyInstaller.
#   powershell -ExecutionPolicy Bypass -File scripts/build-exe.ps1
# The result is dist\tailnet-panel.exe, no Python required on the target machine.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

python -m pip install --upgrade pyinstaller | Out-Null

python -m PyInstaller `
  --noconfirm --clean --onefile `
  --name tailnet-panel `
  --add-data "tailnet_panel/web;tailnet_panel/web" `
  --hidden-import tailnet_panel.demo `
  --console `
  scripts/pyinstaller_entry.py

if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$exe = Join-Path $root "dist\tailnet-panel.exe"
if (-not (Test-Path $exe)) { throw "expected $exe" }

Write-Host ""
Write-Host "built: $exe" -ForegroundColor Green
Write-Host "smoke test:"
& $exe --demo --check
