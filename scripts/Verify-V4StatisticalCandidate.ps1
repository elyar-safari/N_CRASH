param([Parameter(Mandatory)][string] $Runtime)

$ErrorActionPreference = 'Stop'
$base = 'build/v4-statistical-completion-20261205'
$exact = "$base/exact"
$exe = 'dist-research-v4-statistical-completion-20261205/N_CRASH_RESEARCH_STUDIO_V4/N_CRASH_RESEARCH_STUDIO_V4.exe'
$stage = "$base/exact-stage.txt"
$previous = 'build/v4-stable-candidate-20261205'
$guide = 'docs/verification/v4-statistical-completion-20261205/UPDATED_USER_GUIDE.md'
$bundledGuide = Join-Path (Split-Path $exe) '_internal/guides/statistical-completion/UPDATED_USER_GUIDE.md'

function Stage([string] $name) {
    Set-Content -LiteralPath $stage -Value $name -Encoding utf8NoBOM
}

function Require-Step([string] $name) {
    if ($LASTEXITCODE -ne 0) { throw "$name failed with exit code $LASTEXITCODE." }
}

function Invoke-Desktop([string] $flag, [string] $name) {
    $env:N_CRASH_DATA_DIR = Join-Path (Get-Location) "$exact/$name-data"
    $invocation = Start-Process -FilePath (Resolve-Path -LiteralPath $exe).Path -WorkingDirectory (Get-Location).Path `
        -ArgumentList @($flag, "$exact/$name") -RedirectStandardOutput "$exact/$name-stdout.log" `
        -RedirectStandardError "$exact/$name-stderr.log" -PassThru -Wait
    if ($invocation.ExitCode -ne 0) { throw "$name desktop acceptance failed with exit code $($invocation.ExitCode)." }
}

New-Item -ItemType Directory -Path $exact -Force | Out-Null
Stage 'Comparing exact source and packaged guide'
& $Runtime -B -m scripts.audit_windows_package $exe "$exact/package-source.json" *> "$exact/package-source.log"
Require-Step 'Source comparison'
$source = Get-Content -LiteralPath "$exact/package-source.json" -Raw | ConvertFrom-Json
$identity = Get-Content -LiteralPath (Join-Path (Split-Path $exe) '_internal/build-identity.json') -Raw | ConvertFrom-Json
$absent = @($source.modules.PSObject.Properties | Where-Object {$_.Value.status -eq 'absent'} | Select-Object -ExpandProperty Name)
$expectedAbsent = @('n_crash.companion','n_crash.mobile_api','n_crash.mobile_auth','n_crash.mobile_data','n_crash.mobile_runtime','n_crash.mobile_tls')
if (@($source.modules.PSObject.Properties | Where-Object {$_.Value.status -eq 'different'}).Count -or
    @($source.bundle_only_modules).Count -or (Compare-Object -ReferenceObject $expectedAbsent -DifferenceObject $absent) -or
    $identity.revision -ne (git rev-parse HEAD)) { throw 'The packaged project modules differ from the selected revision.' }
if ((Get-FileHash -LiteralPath $guide).Hash -ne (Get-FileHash -LiteralPath $bundledGuide).Hash) { throw 'Bundled guide mismatch.' }

Stage 'Testing 15 workspaces, statistics and packaged smoke paths'
$env:N_CRASH_AUDIT_HOST_CUDA = '1'
& $Runtime -B "$previous/smoke-v4-extended-timeout.py" $exe $exact *> "$exact/packaged-smokes.log"
Require-Step 'Exact desktop and smoke acceptance'
Stage 'Testing Formula Registry, Historical Comparison and Leaderboard'
Invoke-Desktop '--audit-remaining-math' 'integration'
Stage 'Testing Native, gplearn and managed PySR'
$env:N_CRASH_AUDIT_PYSR_PROFILE = (Resolve-Path 'build/v4-local-engineering-20261205/pysr-probe/research-v4/pysr-source.json').Path
Invoke-Desktop '--audit-auto-discovery' 'discovery'
Remove-Item Env:N_CRASH_AUDIT_PYSR_PROFILE

Stage 'Testing packaged TLS and recording native library versions'
$tls = Start-Process -FilePath (Resolve-Path -LiteralPath $exe).Path -WorkingDirectory (Get-Location).Path `
    -ArgumentList @('--smoke-test-tls', 'build/v4-consolidated-20261205/tls-fixture-20261205', "$exact/package-tls.json") `
    -RedirectStandardOutput "$exact/tls-stdout.log" -RedirectStandardError "$exact/tls-stderr.log" -WindowStyle Hidden -PassThru -Wait
if ($tls.ExitCode -ne 0) { throw "Packaged TLS smoke failed with exit code $($tls.ExitCode)." }
$recordSignatures = (Get-Content -LiteralPath "$previous/verify-native-signatures.ps1" -Raw).Replace('v4-stable-candidate-20261205','v4-statistical-completion-20261205')
& ([ScriptBlock]::Create($recordSignatures))

Stage 'Recording exact Authenticode status and rollback'
$prior = Get-Content -LiteralPath "$previous/engineering-shortcut.json" -Raw | ConvertFrom-Json
$hash = (Get-FileHash -LiteralPath $exe).Hash.ToLowerInvariant()
if ($hash -ne $source.executable_sha256 -or
    (Get-FileHash -LiteralPath $prior.production_shortcut).Hash.ToLowerInvariant() -ne $prior.production_shortcut_sha256 -or
    (Get-FileHash -LiteralPath $prior.production_target).Hash.ToLowerInvariant() -ne $prior.production_target_sha256 -or
    (Get-FileHash -LiteralPath $prior.target).Hash.ToLowerInvariant() -ne $prior.target_sha256) { throw 'Executable or rollback fingerprint mismatch.' }
[ordered]@{ status=(Get-AuthenticodeSignature -LiteralPath $exe).Status.ToString(); executable_sha256=$hash
    rollback_target=$prior.production_target; rollback_sha256=$prior.production_target_sha256
    user_codesigning_with_private_key=@(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert -ErrorAction SilentlyContinue | Where-Object HasPrivateKey).Count
    machine_codesigning_with_private_key=@(Get-ChildItem Cert:\LocalMachine\My -CodeSigningCert -ErrorAction SilentlyContinue | Where-Object HasPrivateKey).Count
    guide_sha256=(Get-FileHash -LiteralPath $bundledGuide).Hash.ToLowerInvariant() } |
    ConvertTo-Json | Set-Content -LiteralPath "$exact/signing-and-rollback.json" -Encoding utf8NoBOM

Stage 'Waiting for browser-enabled source regression before the timed workload'
$deadline = (Get-Date).AddMinutes(40)
do {
    if ((Test-Path "$base/regression-exit.txt")) {
        if ((Get-Content "$base/regression-exit.txt") -ne '0') { throw 'Source regression failed.' }
        break
    }
    if ((Get-Date) -ge $deadline) { throw 'Source regression timed out.' }
    Start-Sleep -Seconds 5
} while ($true)

Stage 'Running fresh 1,800-second workload on the verified executable'
$env:N_CRASH_EXPECTED_PACKAGE_SHA256 = $hash
$monitor = (Get-Content -LiteralPath "$previous/monitor-exact-workload.py" -Raw).Replace('v4-stable-candidate-20261205','v4-statistical-completion-20261205').Replace("'480'","'1800'").Replace('stress-verified-retry','continuous-workload').Replace('stress-retry-monitor','continuous-monitor').Replace('stress-retry.out','continuous.out').Replace('stress-retry.err','continuous.err').Replace('stress-retry-exit','continuous-exit').Replace('loaded-native-modules','continuous-loaded-native-modules').Replace('0x80000001','0x80000003')
$monitor | & $Runtime -B - *> "$base/exact-workload.log"
Require-Step 'Exact 30-minute workload'
& $Runtime -B -m scripts.verify_v4_workload_continuity $base
Require-Step 'Exact workload continuity'
Stage 'Verified exact desktop acceptance and continuous 1,800-second workload'
