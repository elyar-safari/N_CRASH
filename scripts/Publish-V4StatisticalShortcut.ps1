param([Parameter(Mandatory)][string] $Runtime)

$ErrorActionPreference = 'Stop'
$base = 'build/v4-statistical-completion-20261205'
$previous = 'build/v4-stable-candidate-20261205'
$exe = (Resolve-Path -LiteralPath 'dist-research-v4-statistical-completion-20261205/N_CRASH_RESEARCH_STUDIO_V4/N_CRASH_RESEARCH_STUDIO_V4.exe').Path
$stage = "$base/exact-stage.txt"
if ((Get-Content -LiteralPath $stage) -ne 'Verified exact desktop acceptance and continuous 1,800-second workload') { throw 'Exact candidate acceptance is incomplete.' }
$proof = Get-Content -LiteralPath "$base/exact/package-source.json" -Raw | ConvertFrom-Json
$benchmark = Get-Content -LiteralPath "$base/continuous-workload/benchmark.json" -Raw | ConvertFrom-Json
$continuity = Get-Content -LiteralPath "$base/workload-continuity.json" -Raw | ConvertFrom-Json
$prior = Get-Content -LiteralPath "$previous/engineering-shortcut.json" -Raw | ConvertFrom-Json
function Hash-File([string] $path) { (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
if ((Hash-File $exe) -ne $proof.executable_sha256 -or $benchmark.executable_sha256 -ne $proof.executable_sha256 -or
    $continuity.executable_sha256 -ne $proof.executable_sha256 -or $continuity.max_monitor_gap_seconds -ge 60 -or
    $benchmark.seconds -lt 1800 -or $benchmark.seconds -ge 1820 -or $benchmark.gui_heartbeat_p95_ms -ge 100 -or
    (Get-AuthenticodeSignature -LiteralPath $exe).Status -ne 'NotSigned') { throw 'The exact engineering candidate fingerprint or acceptance differs.' }
$verified = Get-Content -LiteralPath "$base/exact/packaged-acceptance/statistical-verification.json" -Raw | ConvertFrom-Json
if (-not $verified.passed -or -not $verified.checks.distribution_archive_references -or
    $benchmark.integration_workload.statistical_jobs_verified -lt 1 -or
    @( $benchmark.samples | Where-Object { $_.worker_limit_status_mib -ne 512 } ).Count) { throw 'Statistical acceptance or worker enforcement evidence is incomplete.' }

@'
from pathlib import Path
from scripts.audit_v4_logging_reference import cases
previous = cases(Path('build/v4-rank-verification-20261205/regression.xml'))
current = cases(Path('build/v4-statistical-completion-20261205/regression.xml'))
assert len(previous) == 520 and previous <= current and len(current) >= 524
'@ | & $Runtime -B -
if ($LASTEXITCODE -ne 0) { throw 'The source regression did not retain all baseline tests.' }

& $Runtime -B -m scripts.verify_v4_preservation 'data/databases/capture.sqlite3' "$base/restored-capture.sqlite3" "$base/continuous-preservation.json"
if ($LASTEXITCODE -ne 0) { throw 'Capture preservation failed.' }
$pages = (Get-Content -LiteralPath "$previous/verify-pages.py" -Raw).Replace('v4-stable-candidate-20261205','v4-statistical-completion-20261205').Replace('v4-local-engineering-20261205','v4-stable-candidate-20261205').Replace('360729','361835').Replace('database-page-verification.json','continuous-database-page-verification.json')
$pages | & $Runtime -B -
if ($LASTEXITCODE -ne 0) { throw 'Restored database pages or row preservation failed.' }

$destination = $prior.shortcut
$rollback = $prior.production_shortcut
if ((Hash-File $destination) -ne $prior.shortcut_sha256 -or (Hash-File $rollback) -ne $prior.production_shortcut_sha256 -or
    (Hash-File $prior.target) -ne $prior.target_sha256 -or (Hash-File $prior.production_target) -ne $prior.production_target_sha256) {
    throw 'A previous shortcut or rollback executable changed during acceptance.'
}
$absoluteRun = (Resolve-Path -LiteralPath $base).Path
$staged = Join-Path $absoluteRun 'statistical-candidate-staged.lnk'
$savedPrior = Join-Path $absoluteRun 'previous-engineering-shortcut.lnk'
$restoredNew = Join-Path $absoluteRun 'failed-engineering-shortcut.lnk'
if ((Test-Path -LiteralPath $staged) -or (Test-Path -LiteralPath $savedPrior)) { throw 'Use a new shortcut staging directory.' }
$shell = New-Object -ComObject WScript.Shell
$candidate = $shell.CreateShortcut($staged)
$candidate.TargetPath = $exe
$candidate.WorkingDirectory = Split-Path -Parent $exe
$candidate.IconLocation = "$exe,0"
$candidate.Description = 'Unsigned N_CRASH V4 engineering candidate for user acceptance testing'
$candidate.Save()
[System.IO.File]::Replace($staged, $destination, $savedPrior)
try {
    $link = $shell.CreateShortcut($destination)
    if ($link.TargetPath -ne $exe -or $link.Arguments -ne '' -or (Hash-File $savedPrior) -ne $prior.shortcut_sha256) {
        throw 'The published engineering shortcut did not match its expected target.'
    }
    $env:N_CRASH_DATA_DIR = Join-Path $absoluteRun 'accepted-shortcut-launch-data'
    $start = Get-Date
    Start-Process -FilePath $destination
    $deadline = $start.AddSeconds(65)
    do {
        $opened = Get-Process -Name N_CRASH_RESEARCH_STUDIO_V4 -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq $exe -and $_.StartTime -ge $start.AddSeconds(-1) -and $_.MainWindowTitle -eq 'N_CRASH Research Studio V4' } |
            Select-Object -First 1
        if ($opened -and (Test-Path -LiteralPath "$env:N_CRASH_DATA_DIR/databases/capture.sqlite3")) { break }
        if ((Get-Date) -ge $deadline) { throw 'The engineering shortcut did not open the accepted executable and disposable capture.' }
        Start-Sleep -Milliseconds 350
    } while ($true)
    $null = $opened.Handle
    if (-not $opened.CloseMainWindow() -or -not $opened.WaitForExit(30000) -or $opened.ExitCode -ne 0) { throw 'Shortcut smoke did not close cleanly.' }
    if ((Hash-File $rollback) -ne $prior.production_shortcut_sha256) { throw 'Production rollback shortcut changed.' }
    [ordered]@{ shortcut=$destination; shortcut_sha256=(Hash-File $destination); target=$exe; target_sha256=(Hash-File $exe)
        previous_shortcut_sha256=(Hash-File $savedPrior); status='NotSigned'; has_arguments=($link.Arguments -ne '')
        production_shortcut=$rollback; production_shortcut_sha256=(Hash-File $rollback)
        production_target=$prior.production_target; production_target_sha256=(Hash-File $prior.production_target)
        native_window_opened=$true; closed_cleanly=$true; disposable_data=$true } |
        ConvertTo-Json | Set-Content -LiteralPath "$base/engineering-shortcut.json" -Encoding utf8NoBOM
} catch {
    [System.IO.File]::Replace($savedPrior, $destination, $restoredNew)
    throw
}
