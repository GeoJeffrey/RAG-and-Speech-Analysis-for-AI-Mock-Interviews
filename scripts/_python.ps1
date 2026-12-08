# Shared by the PowerShell scripts: the repo's virtual environment Python, created on first use.
# 'Continue': in Windows PowerShell 5.1 a native program's stderr would otherwise stop the script.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$VenvPy = Join-Path $Root '.venv\Scripts\python.exe'

function Find-BasePython {
    # Python 3.12 to 3.14: the py launcher first, then python on PATH.
    foreach ($v in '3.12', '3.13', '3.14') {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            $exe = & py "-$v" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe) { return $exe.Trim() }
        }
    }
    foreach ($name in 'python', 'python3') {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) {
            $ok = & $cmd.Source -c "import sys; print(int((3, 12) <= sys.version_info[:2] <= (3, 14)))" 2>$null
            if ($ok -eq '1') { return $cmd.Source }
        }
    }
    return $null
}

function Get-VenvPython([switch]$Create) {
    if (Test-Path $VenvPy) { return $VenvPy }
    if (-not $Create) {
        Write-Host "No Python environment yet: run scripts\setup.ps1 first." -ForegroundColor Yellow
        exit 1
    }
    $base = Find-BasePython
    if (-not $base) {
        Write-Host "Python 3.12, 3.13 or 3.14 was not found." -ForegroundColor Red
        Write-Host "  fix: winget install Python.Python.3.12   (or https://www.python.org/downloads/), then open a new terminal"
        exit 1
    }
    Write-Host "Creating .venv with $base"
    & $base -m venv (Join-Path $Root '.venv') | Out-Host
    if ($LASTEXITCODE -ne 0) { Write-Host "Could not create .venv" -ForegroundColor Red; exit 1 }
    & $VenvPy -m pip install --disable-pip-version-check -q --upgrade pip | Out-Host
    return $VenvPy
}
