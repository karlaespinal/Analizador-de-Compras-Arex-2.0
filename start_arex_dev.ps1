$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$listeners = @(Get-NetTCPConnection -LocalPort 8010 -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count -gt 0) {
    $processIds = $listeners.OwningProcess | Sort-Object -Unique
    foreach ($processId in $processIds) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $processId"
        Write-Host "El puerto 8010 ya está ocupado por PID $processId ($($process.Name))."
        Write-Host $process.CommandLine
    }
    throw 'Detén manualmente el servidor anterior desde su terminal y vuelve a iniciar este perfil. No se cerró ningún proceso.'
}

$previousGate = [Environment]::GetEnvironmentVariable('AREX_F6_LOCAL', 'Process')
$previousDotenvDisabled = [Environment]::GetEnvironmentVariable('PYTHON_DOTENV_DISABLED', 'Process')
$env:AREX_F6_LOCAL = '1'
Remove-Item Env:\PYTHON_DOTENV_DISABLED -ErrorAction SilentlyContinue
try {
    Write-Host 'AREX F6 habilitado solo para este proceso local en http://127.0.0.1:8010.'
    Write-Host 'Diagnóstico local: http://127.0.0.1:8010/api/v1/arex/f6-local'
    & py -m uvicorn app:app --host 127.0.0.1 --port 8010 --reload
    if ($LASTEXITCODE -ne 0) {
        throw "Uvicorn terminó con código $LASTEXITCODE."
    }
}
finally {
    if ($null -eq $previousGate) {
        Remove-Item Env:\AREX_F6_LOCAL -ErrorAction SilentlyContinue
    }
    else {
        $env:AREX_F6_LOCAL = $previousGate
    }
    if ($null -eq $previousDotenvDisabled) {
        Remove-Item Env:\PYTHON_DOTENV_DISABLED -ErrorAction SilentlyContinue
    }
    else {
        $env:PYTHON_DOTENV_DISABLED = $previousDotenvDisabled
    }
}