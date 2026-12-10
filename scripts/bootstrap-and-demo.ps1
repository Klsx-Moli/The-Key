<#
.SYNOPSIS
    Bootstrap a clean clone of THEKEY Core Governed Run and run the canonical demo.
.DESCRIPTION
    From a clean checkout this script:
      1. Detects Python (>=3.11).
      2. Validates the version.
      3. Creates .venv if missing.
      4. Installs the package and dev dependencies.
      5. Runs core tests.
      6. Creates a run, captures the run id.
      7. Plans, approves, executes, verifies gates, verifies evidence.
      8. Displays the run path and final decision.
      9. Returns zero only if every mandatory step succeeded.
    Does NOT require admin, does NOT delete previous runs, does NOT touch the
    historical THEKEY path.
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
    # 1-2. Detect + validate Python.
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) {
        Fail "Python not found on PATH. Install Python 3.11+."
    }
    $ver = (& python --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) {
        Fail "Failed to query Python version (exit $LASTEXITCODE): $ver"
    }
    if ($ver -notmatch 'Python\s+(\d+)\.(\d+)') {
        Fail "Unexpected Python version string: $ver"
    }
    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
    if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) {
        Fail "Python 3.11+ required, found: $ver"
    }
    Write-Host "[ok] Python: $ver"

    # 3. Create .venv if missing.
    $VenvDir = Join-Path "$RepoRoot" ".venv"
    if (-not (Test-Path -LiteralPath "$VenvDir")) {
        Write-Host "[*] Creating virtual environment..."
        & python -m venv "$VenvDir"
        if ($LASTEXITCODE -ne 0) {
            Fail "Failed to create .venv (exit $LASTEXITCODE)."
        }
    }

    $VenvPython = Resolve-VenvPython "$VenvDir"
    if (-not $VenvPython) {
        Fail "Virtual environment Python executable not found under $VenvDir."
    }

    # 4. Install.
    Write-Host "[*] Installing package and dev dependencies..."
    & "$VenvPython" -m pip install -q -e "$RepoRoot[dev]"
    if ($LASTEXITCODE -ne 0) {
        Fail "pip install failed (exit $LASTEXITCODE)."
    }

    # 5. Core tests.
    Write-Host "[*] Running core tests..."
    & "$VenvPython" -m pytest -q
    if ($LASTEXITCODE -ne 0) {
        Fail "Core tests failed (exit $LASTEXITCODE)."
    }

    # 6-12. Canonical demo (bound to this repository root).
    $env:THEKEY_REPO_ROOT = "$RepoRoot"
    Write-Host "[*] Running canonical governed demo..."
    $out = & "$VenvPython" -m thekey demo 2>&1
    if ($LASTEXITCODE -ne 0) {
        Fail "Demo failed (exit $LASTEXITCODE).`n$($out -join "`n")"
    }

    # Extract run id + decision from output.
    $runId = ($out | Select-String '^run_id:\s*(.+)$' | ForEach-Object { $_.Matches.Groups[1].Value.Trim() }) | Select-Object -First 1
    $decision = ($out | Select-String '^decision:\s*(.+)$' | ForEach-Object { $_.Matches.Groups[1].Value.Trim() }) | Select-Object -First 1
    if ([string]::IsNullOrWhiteSpace($runId)) {
        Fail "Demo output did not declare a run_id."
    }

    Write-Host ""
    Write-Host "Run ID     : $runId"
    Write-Host "Decision   : $decision"
    Write-Host "Run path   : $(Join-Path "$RepoRoot" "runs\$runId")"
    Write-Host "Workspace  : $(Join-Path "$RepoRoot" "workspaces\$runId")"

    if ($decision -ne 'RELEASE_ELIGIBLE') {
        Fail "Demo did not reach RELEASE_ELIGIBLE (got $decision)."
    }

    Write-Host "[ok] Canonical demo complete and ELIGIBLE."
    exit 0
}
finally {
    $env:THEKEY_REPO_ROOT = $PrevRepoRootEnv
    Pop-Location
}
