param([string]$YandexConfig)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonCmd = $env:PF_PYTHON
if (-not $pythonCmd) { $pythonCmd = Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $pythonCmd)) { throw 'Задайте PF_PYTHON как путь к окружению с requirements.txt.' }
if ($env:PF_CONTEST_OPT_IN -ne '1') { throw 'Требуется явный локальный PF_CONTEST_OPT_IN=1 после подтверждения конкурсного доступа.' }
$tokenPath = Join-Path $PSScriptRoot '.secrets\mcp-token.xml'
$env:PF_CONTEST_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Import-Clixml -LiteralPath $tokenPath)).Password
$env:PF_MODE = 'contest_local'
try {
    if ($YandexConfig) {
        $values = @{}
        foreach ($line in [IO.File]::ReadLines($YandexConfig)) {
            if ($line -match '^\s*(YANDEX_API_KEY|YANDEX_MODEL_URI|YANDEX_MODEL)\s*=\s*(.*?)\s*$') {
                $name = $Matches[1]
                $value = $Matches[2].Trim()
                if ($value.Length -gt 1 -and (($value[0] -eq [char]34 -and $value[$value.Length-1] -eq [char]34) -or ($value[0] -eq [char]39 -and $value[$value.Length-1] -eq [char]39))) { $value = $value.Substring(1,$value.Length-2) }
                if ($value) { $values[$name] = $value }
            }
        }
        if ($values['YANDEX_API_KEY']) { $env:YANDEX_API_KEY = $values['YANDEX_API_KEY'] }
        if ($values['YANDEX_MODEL_URI']) { $env:YANDEX_MODEL_URI = $values['YANDEX_MODEL_URI'] }
        elseif ($values['YANDEX_MODEL']) { $env:YANDEX_MODEL_URI = $values['YANDEX_MODEL'] }
        $values.Clear()
        Remove-Variable value,line -ErrorAction SilentlyContinue
    }
    & $pythonCmd -m streamlit run app.py --server.headless true --server.address 127.0.0.1 --server.port 8512 --browser.gatherUsageStats false
    $resultCode = $LASTEXITCODE
} finally {
    Remove-Item Env:PF_CONTEST_MCP_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:PF_MODE -ErrorAction SilentlyContinue
    if ($YandexConfig) {
        Remove-Item Env:YANDEX_API_KEY -ErrorAction SilentlyContinue
        Remove-Item Env:YANDEX_MODEL_URI -ErrorAction SilentlyContinue
    }
}
exit $resultCode
