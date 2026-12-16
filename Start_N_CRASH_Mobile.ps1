[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$crashData = if ($env:N_CRASH_DATA_DIR) { $env:N_CRASH_DATA_DIR } else { Join-Path $PSScriptRoot 'data' }
$mobileState = Join-Path $crashData 'mobile'
$mobilePython = Join-Path $PSScriptRoot 'runtime/mobile-python/python.exe'
if (!(Test-Path -LiteralPath $mobilePython)) { $mobilePython = Join-Path $mobileState 'venv/Scripts/python.exe' }
if (!(Test-Path -LiteralPath $mobilePython)) { throw 'Run Setup_N_CRASH_Mobile.ps1 first.' }
Push-Location $PSScriptRoot
try {
    & $mobilePython -m n_crash.mobile_runtime --state $mobileState start
    if ($LASTEXITCODE) { throw 'Mobile Companion did not start.' }
} finally { Pop-Location }
