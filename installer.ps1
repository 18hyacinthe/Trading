# Installe tout ce dont le robot a besoin dans l'environnement .venv
# Lancement : clic droit > "Exécuter avec PowerShell", ou dans un terminal :
#   powershell -ExecutionPolicy Bypass -File .\installer.ps1

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $py)) {
    Write-Host "Création de l'environnement Python 3.11..." -ForegroundColor Cyan
    py -3.11 -m venv (Join-Path $root ".venv")
}

Write-Host "`n[1/4] PyTorch (version CPU)..." -ForegroundColor Cyan
& $py -m pip install --upgrade pip
& $py -m pip install torch --index-url https://download.pytorch.org/whl/cpu

Write-Host "`n[2/4] TradingAgents..." -ForegroundColor Cyan
& $py -m pip install -e (Join-Path $root "TradingAgents")

Write-Host "`n[3/4] EXAONE Forecast..." -ForegroundColor Cyan
& $py -m pip install "exaone-forecast[finance] @ git+https://github.com/LGAI-Research/EXAONE-Forecast.git"

Write-Host "`n[4/4] Alpaca..." -ForegroundColor Cyan
& $py -m pip install alpaca-py

Write-Host "`nVérification..." -ForegroundColor Cyan
& $py -c "import torch, tradingagents, alpaca, exaone_forecast.finance as m; print('OK  torch', torch.__version__, '| tradingagents', tradingagents.__version__, '| exaone', m.VERSION)"

Write-Host "`nInstallation terminée." -ForegroundColor Green
