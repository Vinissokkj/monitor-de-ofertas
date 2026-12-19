# Gera o MonitorDeOfertas.exe (PyInstaller, arquivo único) e copia para esta pasta,
# ao lado do .env / ofertas.db / ofertas.session.
#
# Uso:   .\build.ps1             (roda os testes antes)
#        .\build.ps1 -SkipTests
# Requisitos: pip install -r requirements-build.txt
param([switch]$SkipTests)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

if (-not $SkipTests) {
    Write-Host "==> Testes" -ForegroundColor Cyan
    python -m pytest tests -q
    if ($LASTEXITCODE -ne 0) { throw "Testes falharam (codigo $LASTEXITCODE). Build cancelado." }
}

Write-Host "==> PyInstaller" -ForegroundColor Cyan
# O PyInstaller escreve o log em stderr; no PowerShell 5.1 com "Stop" isso vira erro fatal.
$ErrorActionPreference = "Continue"
python -m PyInstaller MonitorDeOfertas.spec --clean --noconfirm
$pyiExit = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if ($pyiExit -ne 0) { throw "PyInstaller falhou (codigo $pyiExit)." }

$built = Join-Path $PSScriptRoot "dist\MonitorDeOfertas.exe"
$target = Join-Path $PSScriptRoot "MonitorDeOfertas.exe"
if (-not (Test-Path $built)) { throw "Nao encontrei $built" }

if (Get-Process -Name "MonitorDeOfertas" -ErrorAction SilentlyContinue) {
    throw "O Monitor de Ofertas esta aberto. Feche-o e rode novamente para copiar $built -> $target."
}
Copy-Item -Path $built -Destination $target -Force

$sizeMb = [math]::Round((Get-Item $target).Length / 1MB, 1)
Write-Host "==> OK: $target ($sizeMb MB)" -ForegroundColor Green
