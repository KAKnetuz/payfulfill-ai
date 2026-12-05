$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonCmd = $env:PF_PYTHON
if (-not $pythonCmd) { $pythonCmd = Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $pythonCmd)) {
    throw 'Создайте локальное окружение и установите requirements.txt по README, либо запустите streamlit через существующий Python.'
}
& $pythonCmd -m streamlit run app.py --server.headless true --server.address 127.0.0.1 --server.port 8511 --browser.gatherUsageStats false
exit $LASTEXITCODE
