[CmdletBinding()]
param(
    [switch]$InstallBrowsers,
    [switch]$BrowserTests,
    [switch]$Regression
)

$ErrorActionPreference = 'Stop'
$crashData = if ($env:N_CRASH_DATA_DIR) { $env:N_CRASH_DATA_DIR } else { Join-Path $PSScriptRoot 'data' }
$mobilePython = Join-Path $crashData 'mobile/venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $mobilePython)) { throw 'Run Setup_N_CRASH_Mobile.ps1 first.' }
Push-Location $PSScriptRoot
try {
    & $mobilePython -m pip install -r mobile/requirements-test.txt
    if ($LASTEXITCODE) { throw 'Mobile test dependencies failed to install.' }
    if ($InstallBrowsers) {
        & $mobilePython -m playwright install chromium webkit
        if ($LASTEXITCODE) { throw 'Playwright browsers did not install.' }
    }
    if ($BrowserTests -or $InstallBrowsers) {
        & $mobilePython -m pytest -q mobile/tests
    } else {
        & $mobilePython -m pytest -q mobile/tests/test_mobile_api.py
    }
    if ($LASTEXITCODE) { throw 'Mobile tests failed.' }
    if ($Regression) {
        if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m pytest -q tests }
        else { & python -m pytest -q tests }
        if ($LASTEXITCODE) { throw 'Desktop regression failed. Use the existing Studio test environment.' }
        & node --test tests/test_history_diff.mjs tests/test_tab_telemetry.mjs
        if ($LASTEXITCODE) { throw 'Chrome extension regression failed.' }
    }
} finally { Pop-Location }
