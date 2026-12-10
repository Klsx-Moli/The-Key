<#
.SYNOPSIS
    Prepare the development environment (venv + install) without running the demo.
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
Push-Location -LiteralPath "$RepoRoot"
try {
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) {
        Fail "Python not found on PATH. Install Python 3.11+."
    }
    $ver = (& python --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) {
        Fail "Failed to query Python version (exit $LASTEXITCODE): $ver"
    }
    if ($ver -notmatch 'Python\s+(\d+)\.(\d+)' -or ([int]$Matches[1] -lt 3) -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -lt 11)) {
        Fail "Python 3.11+ required (found $ver)."
    }

    $VenvDir = Join-Path "$RepoRoot" ".venv"
    if (-not (Test-Path -LiteralPath "$VenvDir")) {
        & python -m venv "$VenvDir"
        if ($LASTEXITCODE -ne 0) {
            Fail "Failed to create .venv (exit $LASTEXITCODE)."
        }
    }

    $VenvPython = Resolve-VenvPython "$VenvDir"
    if (-not $VenvPython) {
        Fail "Virtual environment Python executable not found under $VenvDir."
    }

    & "$VenvPython" -m pip install -q -e "$RepoRoot[dev]"
    if ($LASTEXITCODE -ne 0) {
        Fail "pip install failed (exit $LASTEXITCODE)."
    }

    Write-Host "[ok] Environment ready. Run .\scripts\run-demo.ps1 or .\scripts\bootstrap-and-demo.ps1"
    exit 0
}
finally {
    Pop-Location
}
