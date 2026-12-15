[CmdletBinding()]
param([Parameter(Mandatory)] [string] $EvidenceFolder)

$ErrorActionPreference = 'Stop'
$run = (Resolve-Path -LiteralPath $EvidenceFolder).Path
$package = Get-Content -LiteralPath "$run/package-verification.json" -Raw | ConvertFrom-Json
$benchmark = Get-Content -LiteralPath "$run/workload-verified/continuous-workload/benchmark.json" -Raw | ConvertFrom-Json
$before = Get-Content -LiteralPath "$run/frozen-candidate.json" -Raw | ConvertFrom-Json
$preserved = Get-Content -LiteralPath "$run/preservation.json" -Raw | ConvertFrom-Json
$runtime = Get-Content -LiteralPath "$run/final-runtime-comparison.json" -Raw | ConvertFrom-Json
$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
$shortcut = Join-Path $desktop 'N_CRASH V4.1 Engineering Candidate (Unsigned).lnk'
$rollback = Join-Path $desktop 'N_CRASH V4.1 Rollback (Pre-MCP Fix).lnk'
$receipt = Join-Path $run 'shortcut-promotion.json'

if (Test-Path -LiteralPath $receipt) {
    throw 'The promotion receipt already exists. Inspect the accepted shortcut before retrying.'
}
foreach ($gate in @('verified-desktop', 'verified-workspace', 'verified-discovery', 'mcp-memory-passed',
                    'full-supported', 'javascript', 'mobile-regressions', 'mobile-package-interoperability', 'preservation')) {
    if ((Get-Content -LiteralPath "$run/$gate-exit.txt" -Raw).Trim() -ne '0') {
        throw "The packaged release gate $gate did not pass."
    }
}
if ((Get-Content -LiteralPath "$run/workload-verified/exit.txt" -Raw).Trim() -ne '0' -or
    $benchmark.seconds -lt 1800 -or $benchmark.gui_heartbeat_p95_ms -ge 100 -or $benchmark.window_closed_early -or
    $benchmark.executable_sha256 -ne $package.executable_sha256 -or $benchmark.build.revision -ne $package.revision -or
    $benchmark.build.build_sha256 -ne $package.build_sha256 -or $benchmark.worker_errors.Count -ne 0) {
    throw 'The exact continuous workload did not meet the release gate.'
}
if ($runtime.matching_runtime_files -ne 6322 -or $runtime.matching_modules -ne 202 -or
    $runtime.exact_executable_sha256 -ne $package.executable_sha256) {
    throw 'The source and runtime consistency checks did not match.'
}
$candidate = (Resolve-Path -LiteralPath $package.executable).Path
$previous = (Resolve-Path -LiteralPath $before.shortcuts.target).Path
if ((Get-FileHash -LiteralPath $candidate).Hash -ne $package.executable_sha256 -or
    (Get-FileHash -LiteralPath $previous).Hash -ne $before.shortcuts.target_sha256) {
    throw 'An executable checksum changed.'
}
foreach ($link in $preserved.rollback_targets) {
    if ((Get-FileHash -LiteralPath $link.shortcut).Hash -ne $link.shortcut_sha256 -or
        (Get-FileHash -LiteralPath $link.target).Hash -ne $link.executable_sha256) {
        throw 'A preserved shortcut or target changed.'
    }
}
$shell = New-Object -ComObject WScript.Shell
$original = $shell.CreateShortcut($shortcut)
if ($original.TargetPath -ne $previous) { throw 'The engineering shortcut no longer points to the prior candidate.' }
$originalHash = (Get-FileHash -LiteralPath $shortcut).Hash
if (Test-Path -LiteralPath $rollback) {
    if ((Get-FileHash -LiteralPath $rollback).Hash -ne $originalHash) {
        throw 'The rollback shortcut already exists with different bytes.'
    }
} else {
    Copy-Item -LiteralPath $shortcut -Destination $rollback
}
$staged = Join-Path $desktop ('.ncrash-promote-' + [Guid]::NewGuid().ToString('N') + '.lnk')
Copy-Item -LiteralPath $shortcut -Destination $staged
$new = $shell.CreateShortcut($staged)
$new.TargetPath = $candidate
if ($new.IconLocation.StartsWith($previous + ',', [StringComparison]::OrdinalIgnoreCase)) {
    $new.IconLocation = $candidate + $new.IconLocation.Substring($previous.Length)
}
$new.Save()
if ($shell.CreateShortcut($staged).TargetPath -ne $candidate) { throw 'The staged shortcut points to the wrong target.' }
$replacementBackup = Join-Path $run 'engineering-shortcut-before-replace.lnk'
if (Test-Path -LiteralPath $replacementBackup) { throw 'The engineering replacement backup already exists.' }
[IO.File]::Replace($staged, $shortcut, $replacementBackup)
if ($shell.CreateShortcut($shortcut).TargetPath -ne $candidate -or
    $shell.CreateShortcut($rollback).TargetPath -ne $previous -or
    (Get-FileHash -LiteralPath $replacementBackup).Hash -ne $originalHash) {
    throw 'The promoted engineering or rollback shortcut could not be verified.'
}
[ordered]@{
    engineering_shortcut = $shortcut
    engineering_shortcut_sha256 = (Get-FileHash -LiteralPath $shortcut).Hash.ToLowerInvariant()
    candidate = $candidate
    candidate_sha256 = $package.executable_sha256
    rollback_shortcut = $rollback
    rollback_shortcut_sha256 = $originalHash.ToLowerInvariant()
    previous_candidate = $previous
    previous_candidate_sha256 = $before.shortcuts.target_sha256
    scope = 'Locally accepted unsigned engineering candidate'
} | ConvertTo-Json | Set-Content -LiteralPath $receipt -Encoding utf8
Get-Content -LiteralPath $receipt
