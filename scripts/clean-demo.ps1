<#
.SYNOPSIS
    Remove generated run artifacts (runs/* and workspaces/*) and the local state.
.DESCRIPTION
    Does NOT delete source, tests, docs, or the historical THEKEY path.
    Safe to re-run; previous committed work in runs/ is removed only for the
    local working tree.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent "$PSScriptRoot"
Push-Location -LiteralPath "$RepoRoot"
try {
    foreach ($dirName in @('runs', 'workspaces')) {
        $targetDir = Join-Path "$RepoRoot" $dirName
        if (Test-Path -LiteralPath "$targetDir") {
            Get-ChildItem -LiteralPath "$targetDir" -Force | ForEach-Object {
                Remove-Item -LiteralPath $_.FullName -Recurse -Force
            }
        }
    }
    $stateDir = Join-Path "$RepoRoot" ".thekey"
    if (Test-Path -LiteralPath "$stateDir") {
        Remove-Item -LiteralPath "$stateDir" -Recurse -Force
    }
    Write-Host "[ok] Cleared runs/, workspaces/, and .thekey/ local state."
    exit 0
}
finally {
    Pop-Location
}
