# Start Pakman directly from the editable source tree for development and live testing.
# UI assets are served from disk with Cache-Control: no-store; refresh the window (Ctrl+R)
# to see HTML/CSS/JS edits. Python changes require a clean app restart (Ctrl+C, run again).
[CmdletBinding()]
param(
    [switch]$UseExistingData
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

if (-not $IsWindows -and $PSVersionTable.PSVersion.Major -ge 6) {
    throw "Pakman development mode is supported on Windows 10/11 only."
}
if ($env:OS -ne "Windows_NT") {
    throw "Pakman development mode is supported on Windows 10/11 only."
}

# Prefer the repository build environment, then a normal Python 3.12 install.
$Python = $null
$PythonArgs = @()
foreach ($Candidate in @(
    (Join-Path $Root ".buildenv\Scripts\python.exe"),
    (Join-Path $Root ".venv\Scripts\python.exe")
)) {
    if (Test-Path $Candidate) { $Python = $Candidate; break }
}
if (-not $Python) {
    $PyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($PyLauncher) {
        & $PyLauncher.Source -3.12 --version *> $null
        if ($LASTEXITCODE -eq 0) {
            $Python = $PyLauncher.Source
            $PythonArgs = @("-3.12")
        }
    }
}
if (-not $Python) {
    $PlainPython = Get-Command python -ErrorAction SilentlyContinue
    if ($PlainPython) {
        $Version = (& $PlainPython.Source -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
        if ($Version -eq "3.12") { $Python = $PlainPython.Source }
    }
}
if (-not $Python) {
    throw "Python 3.12 was not found. Run windows\Build-Pakman.bat once or install Python 3.12."
}

if ($UseExistingData) {
    $DataHome = Join-Path $env:APPDATA "PacMan"
    Write-Warning "Using your normal Pakman data, settings, memory and Vault. Close any installed Pakman instance first."
} else {
    $DataHome = Join-Path $env:LOCALAPPDATA "PakMan-Dev"
    Write-Host "Using isolated development data: $DataHome" -ForegroundColor Cyan
    Write-Host "Your installed Pakman data and Vault will not be touched." -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $DataHome | Out-Null
    $ConfigPath = Join-Path $DataHome "config.json"
    $Config = [pscustomobject]@{}
    if (Test-Path $ConfigPath) {
        try { $Config = Get-Content -Raw -Path $ConfigPath | ConvertFrom-Json } catch { $Config = [pscustomobject]@{} }
    }
    if (-not $Config.PSObject.Properties["hud"]) {
        $Config | Add-Member -MemberType NoteProperty -Name hud -Value ([pscustomobject]@{})
    }
    if ($Config.hud -isnot [pscustomobject]) { $Config.hud = [pscustomobject]@{} }
    $Config.hud | Add-Member -MemberType NoteProperty -Name port -Value 8876 -Force
    $Config | ConvertTo-Json -Depth 40 | Set-Content -Path $ConfigPath -Encoding UTF8
}

Write-Warning "Close the installed Pakman first. Two running desktop operators can compete for the microphone, hotkeys and screen control."

$env:PACMAN_HOME = $DataHome
$env:PYTHONPATH = $Root + $(if ($env:PYTHONPATH) { [IO.Path]::PathSeparator + $env:PYTHONPATH } else { "" })
$env:PACMAN_DEBUG = "1"
$env:PYTHONUNBUFFERED = "1"

Write-Host ""
Write-Host "Pakman SOURCE DEVELOPMENT MODE" -ForegroundColor Green
Write-Host "Python: $Python $($PythonArgs -join ' ')"
Write-Host "Repo:   $Root"
Write-Host "Data:   $DataHome"
Write-Host "Edit UI files, then press Ctrl+R in Pakman to reload them."
Write-Host "Python changes need a clean restart. Press Ctrl+C here to stop Pakman."
Write-Host "Guardian, approvals and Emergency Stop remain enabled."
Write-Host ""

& $Python @PythonArgs -m pacman_ai
$ExitCode = $LASTEXITCODE
if ($ExitCode -ne 0) {
    Write-Warning "Pakman exited with code $ExitCode. PACMAN_DEBUG=1 is enabled, so the traceback above is the useful diagnostic."
}
exit $ExitCode
