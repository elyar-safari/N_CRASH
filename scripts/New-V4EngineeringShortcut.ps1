param(
    [Parameter(Mandatory)][string]$Executable,
    [Parameter(Mandatory)][string]$ExpectedSha256,
    [Parameter(Mandatory)][string]$RollbackSha256,
    [Parameter(Mandatory)][string]$Receipt
)

$ErrorActionPreference = 'Stop'
$app = (Resolve-Path -LiteralPath $Executable).Path
if ((Get-FileHash -LiteralPath $app).Hash -ne $ExpectedSha256) {
    throw 'The executable does not match the verified engineering candidate.'
}
if ((Get-AuthenticodeSignature -LiteralPath $app).Status -ne 'NotSigned') {
    throw 'The executable does not have the unsigned engineering status.'
}
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$rollback = (Resolve-Path -LiteralPath (Join-Path $desktop 'N_CRASH Studio V3.lnk')).Path
if ((Get-FileHash -LiteralPath $rollback).Hash -ne $RollbackSha256) {
    throw 'The existing V3 shortcut differs from its preflight receipt.'
}
$shell = New-Object -ComObject WScript.Shell
$destination = Join-Path $desktop 'N_CRASH V4 Engineering Candidate (Unsigned).lnk'
$candidate = $shell.CreateShortcut($destination)
if (Test-Path -LiteralPath $destination) {
    if ($candidate.TargetPath -ne $app -or $candidate.Arguments -ne '') {
        throw 'The engineering shortcut already exists with a different target or arguments.'
    }
} else {
    $candidate.TargetPath = $app
    $candidate.WorkingDirectory = Split-Path -Parent $app
    $candidate.IconLocation = "$app,0"
    $candidate.Description = 'Unsigned N_CRASH V4 engineering candidate for user acceptance testing'
    $candidate.Save()
}
$saved = $shell.CreateShortcut($destination)
$original = $shell.CreateShortcut($rollback)
if ($saved.TargetPath -ne $app -or $saved.Arguments -ne '' -or $saved.Description -notmatch 'Unsigned' -or
    (Get-FileHash -LiteralPath $rollback).Hash -ne $RollbackSha256) {
    throw 'Shortcut verification failed.'
}
[ordered]@{
    shortcut = $destination
    shortcut_sha256 = (Get-FileHash -LiteralPath $destination).Hash.ToLowerInvariant()
    target = $saved.TargetPath
    target_sha256 = $ExpectedSha256.ToLowerInvariant()
    description = $saved.Description
    arguments = $saved.Arguments
    status = 'NotSigned'
    production_shortcut = $rollback
    production_shortcut_sha256 = $RollbackSha256.ToLowerInvariant()
    production_target = $original.TargetPath
    production_target_sha256 = (Get-FileHash -LiteralPath $original.TargetPath).Hash.ToLowerInvariant()
} | ConvertTo-Json | Set-Content -LiteralPath $Receipt -Encoding utf8NoBOM
