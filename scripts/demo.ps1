<# .SYNOPSIS
    THEKEY 0.2.0 — definitive demo bootstrap for Windows 11.
.DESCRIPTION
    From a clean clone this script:
      1. Locates the repository root reliably (parent of this script's folder).
      2. Detects a compatible Python (>=3.11) on PATH; fails clearly if missing.
      3. Creates .venv at the repo root if missing, reuses it otherwise.
      4. Installs the project with `pip install -e .` (editable, no dev extras).
      5. Executes `python -m thekey demo`.
      6. Returns the real exit code from the demo.
    It is idempotent, does NOT require administrator privileges, and NEVER
    calls Set-ExecutionPolicy. It works from a clean clone located in a
    Windows path that contains spaces or bracket characters.
.NOTES
    Author: THEKEY Core Contributors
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

# 1. Locate repo root (parent of the folder containing this script).
$RepoRoot = Split-Path -Parent "$PSScriptRoot"
$PrevRepoRootEnv = $env:THEKEY_REPO_ROOT
Push-Location -LiteralPath "$RepoRoot"
try {
    # 2. Detect + validate Python.
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) {
        Fail "Python not found on PATH. Install Python 3.11+ and add it to PATH, then re-run."
    }
    $verStr = (& python --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) {
        Fail "Failed to query Python version (exit $LASTEXITCODE): $verStr"
    }
    if ($verStr -notmatch 'Python\s+(\d+)\.(\d+)') {
        Fail "Unexpected Python version string: $verStr"
    }
    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
    if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) {
        Fail "Python 3.11+ required, found: $verStr"
    }
    Write-Host "[ok] Python: $verStr"

    # 3. Create or reuse .venv.
    $VenvDir = Join-Path "$RepoRoot" ".venv"
    if (-not (Test-Path -LiteralPath "$VenvDir")) {
        Write-Host "[*] Creating virtual environment in .venv ..."
        & python -m venv "$VenvDir"
        if ($LASTEXITCODE -ne 0) {
            Fail "Failed to create .venv (exit $LASTEXITCODE)."
        }
    }
    else {
        Write-Host "[*] Reusing existing .venv"
    }

    $VenvPython = Resolve-VenvPython "$VenvDir"
    if (-not $VenvPython) {
        Fail "Virtual environment Python executable not found under $VenvDir."
    }

    # 4. Install the project (editable). No dev extras per contract.
    Write-Host "[*] Installing project with 'pip install -e .' ..."
    & "$VenvPython" -m pip install -q -e "$RepoRoot"
    if ($LASTEXITCODE -ne 0) {
        Fail "pip install -e . failed (exit $LASTEXITCODE)."
    }

    # 4b. Force run-time state to resolve to THIS clone so the demo is
    # isolated and reproducible from a clean checkout (path may contain
    # spaces). THEKEY_REPO_ROOT is honored by src/thekey/config.py.
    $env:THEKEY_REPO_ROOT = "$RepoRoot"

    # 5. Run the canonical demo and propagate the real exit code.
    Write-Host "[*] Running 'python -m thekey demo' ..."
    & "$VenvPython" -m thekey demo
    $demoExit = $LASTEXITCODE
    if ($null -eq $demoExit) {
        $demoExit = 1
    }
    exit $demoExit
}
finally {
    $env:THEKEY_REPO_ROOT = $PrevRepoRootEnv
    Pop-Location
}
