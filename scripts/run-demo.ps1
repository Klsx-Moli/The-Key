<#
.SYNOPSIS
    Run the canonical governed demo end to end (assumes environment is set up).
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

function Fail([string]$Message, [int]$Code = 1) {
    [Console]::Error.WriteLine("[error] $Message")
    exit $Code
}

function Resolve-VenvPython([string]$VenvPath) {
    $winPy = Join-Path "$VenvPath" "Scripts\python.exe"
    if (Test-Path -LiteralPath "$winPy") {
        return $winPy
    }
    $posixPy = Join-Path "$VenvPath" "bin/python"
    if (Test-Path -LiteralPath "$posixPy") {
        return $posixPy
    }
    return $null
}

$RepoRoot = Split-Path -Parent "$PSScriptRoot"
$PrevRepoRootEnv = $env:THEKEY_REPO_ROOT
Push-Location -LiteralPath "$RepoRoot"
try {
    $VenvDir = Join-Path "$RepoRoot" ".venv"
    $VenvPython = Resolve-VenvPython "$VenvDir"
    if (-not $VenvPython) {
        Fail "Environment not set up. Run .\scripts\bootstrap.ps1 first."
    }

    $env:THEKEY_REPO_ROOT = "$RepoRoot"
    & "$VenvPython" -m thekey demo
    $code = $LASTEXITCODE
    if ($null -eq $code) {
        $code = 1
    }
    exit $code
}
finally {
    $env:THEKEY_REPO_ROOT = $PrevRepoRootEnv
    Pop-Location
}
