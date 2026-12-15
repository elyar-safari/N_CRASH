[CmdletBinding()]
param(
    [string]$RemoteUrl,
    [string]$LanIp,
    [switch]$RotateLanCertificate,
    [string]$Database,
    [string]$NpmCli,
    [switch]$TailnetOnly,
    [switch]$UseBundledBuild
)

$ErrorActionPreference = 'Stop'
$crashData = if ($env:N_CRASH_DATA_DIR) { $env:N_CRASH_DATA_DIR } else { Join-Path $PSScriptRoot 'data' }
$mobileState = Join-Path $crashData 'mobile'
$mobilePython = Join-Path $mobileState 'venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $mobilePython)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv (Join-Path $mobileState 'venv') }
    else { & python -m venv (Join-Path $mobileState 'venv') }
    if ($LASTEXITCODE) { throw 'Could not create a Python 3.11+ environment.' }
}
& $mobilePython -m pip install -r (Join-Path $PSScriptRoot 'mobile/requirements.txt')
if ($LASTEXITCODE) { throw 'Mobile Python dependencies failed to install.' }

if ($UseBundledBuild) {
    if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'mobile/dist/sw.js'))) {
        throw 'The bundled build is missing. Remove -UseBundledBuild to build from source.'
    }
} else {
    Push-Location (Join-Path $PSScriptRoot 'mobile')
    try {
        if ($NpmCli) {
            & node $NpmCli ci --no-audit --no-fund
        } else {
            & npm.cmd ci --no-audit --no-fund
        }
        if ($LASTEXITCODE) { throw 'Mobile frontend dependencies failed to install.' }
        if ($NpmCli) {
            & node ./node_modules/typescript/bin/tsc --noEmit
            if ($LASTEXITCODE) { throw 'TypeScript failed to compile.' }
            & node ./node_modules/vite/bin/vite.js build
            if ($LASTEXITCODE) { throw 'Vite failed to build.' }
            & node ./build-worker.mjs
        } else {
            & npm.cmd run build
        }
        if ($LASTEXITCODE) { throw 'Mobile frontend build failed.' }
    } finally { Pop-Location }
}

$arguments = @('-m', 'n_crash.mobile_runtime', '--state', $mobileState, 'configure')
if ($RemoteUrl) { $arguments += @('--remote', $RemoteUrl) }
if ($TailnetOnly) { $arguments += '--tailnet-only' }
if ($LanIp) { $arguments += @('--lan-ip', $LanIp) }
if ($RotateLanCertificate) {
    if (!$LanIp) { throw 'Supply -LanIp when rotating a LAN certificate.' }
    $arguments += '--rotate-lan'
}
if ($Database) { $arguments += @('--database', $Database) }
Push-Location $PSScriptRoot
try {
    & $mobilePython @arguments
    if ($LASTEXITCODE) { throw 'Mobile endpoint setup failed.' }
} finally { Pop-Location }
