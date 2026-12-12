# End-to-end check of the REAL installer on a real Windows machine: install -> shortcuts -> launch -> self-test -> upgrade (data kept) -> uninstall.
# Writes dist\e2e-results.json and exits non-zero if anything failed. Run by the GitHub workflow; you can also run it yourself after building.
param([string]$Root = (Split-Path $PSScriptRoot -Parent))
$ErrorActionPreference = "Continue"
$dist = Join-Path $Root "dist"
$setup = Join-Path $dist "Pakman-Setup.exe"
$inst = Join-Path $env:LOCALAPPDATA "Pakman-e2e"
$data = Join-Path $env:APPDATA "PacMan"
$env:PACMAN_NO_AUTODOWNLOAD = "1"      # CI has no GPU and must not start a multi-GB model download
$results = New-Object System.Collections.ArrayList
$failed = 0
function Check([string]$name, [scriptblock]$body) {
    $status = "pass"; $detail = ""
    try { $r = & $body; if ($r -is [string]) { $detail = $r } elseif ($r -eq $false) { $status = "fail" } }
    catch { $status = "fail"; $detail = $_.Exception.Message }
    if ($status -eq "fail") { $script:failed++ }
    [void]$results.Add([ordered]@{ name = $name; status = $status; detail = $detail })
    Write-Host ("[{0}] {1} {2}" -f $status.ToUpper(), $name, $detail)
}
function Run-Exe([string]$exe, [string[]]$exeArgs, [int]$timeoutSec = 300) {
    # Pakman.exe is a windowed program: PowerShell neither waits for it nor captures its output unless we ask Start-Process to.
    $o = [IO.Path]::GetTempFileName(); $e = [IO.Path]::GetTempFileName()
    $p = Start-Process $exe -ArgumentList $exeArgs -PassThru -NoNewWindow -RedirectStandardOutput $o -RedirectStandardError $e
    $timedOut = $false
    if (-not $p.WaitForExit($timeoutSec * 1000)) { $timedOut = $true; & taskkill /F /T /PID $p.Id 2>$null | Out-Null; Start-Sleep 2 }   # never let one stuck program hold the whole test
    $text = (Get-Content $o -Raw -ErrorAction SilentlyContinue); $errText = (Get-Content $e -Raw -ErrorAction SilentlyContinue)
    Remove-Item $o, $e -Force -ErrorAction SilentlyContinue
    $code = if ($timedOut) { -1 } else { $p.ExitCode }
    return @{ Code = $code; Out = ("" + $text).Trim(); Err = ("" + $errText).Trim(); TimedOut = $timedOut }
}
function Install-Pacman([string]$exe) {
    $p = Start-Process $exe -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/DIR=`"$inst`"", "/TASKS=desktopicon" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "installer exit code $($p.ExitCode)" }
}
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Pakman.lnk"
$desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "Pakman.lnk"

Check "installer file exists" { if (-not (Test-Path $setup)) { throw "missing $setup" }; "{0:N0} MB" -f ((Get-Item $setup).Length / 1MB) }

# an OLDER build of the installer, to test upgrading over an existing install
function Find-Iscc {
    $roots = @(${env:ProgramFiles(x86)}, $env:ProgramFiles, "$env:LOCALAPPDATA\Programs") | Where-Object { $_ -and (Test-Path $_) }
    foreach ($r in $roots) {
        $hit = Get-ChildItem -Path $r -Directory -Filter "Inno Setup*" -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName "ISCC.exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($hit) { return $hit }
    }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}
$iscc = Find-Iscc
$old = Join-Path $dist "Pakman-Setup-old.exe"
if ($iscc) { & $iscc "/DAppVersion=0.0.1" "/FPakman-Setup-old" (Join-Path $Root "windows\installer.iss") | Out-Null }

Check "clean install (silent)" { if (Test-Path $data) { Remove-Item $data -Recurse -Force }; Install-Pacman $setup; Test-Path (Join-Path $inst "Pakman.exe") }
Check "Start Menu shortcut created" { Test-Path $startMenu }
Check "desktop shortcut created" { Test-Path $desktop }
Check "listed in Windows 'Installed apps'" {
    $k = Get-ChildItem "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall" -ErrorAction SilentlyContinue | Where-Object { (Get-ItemProperty $_.PSPath).DisplayName -like "Pakman*" }
    if (-not $k) { throw "no uninstall entry" }; (Get-ItemProperty $k.PSPath).DisplayVersion
}
Check "bundled voice, speech model and Piper present" {
    foreach ($p in "piper", "voices", "models") { if (-not (Test-Path (Join-Path $inst $p))) { throw "missing $p" } }; $true
}
Check "runs with no Python installed on PATH" {
    $env:PATH = ($env:PATH -split ";" | Where-Object { $_ -notmatch "Python|hostedtoolcache" }) -join ";"
    $vf = Join-Path $env:TEMP "pm-e2e-version.txt"; Remove-Item $vf -ErrorAction SilentlyContinue
    [void](Run-Exe (Join-Path $inst "Pakman.exe") @("--version", "--out", $vf)); if (-not (Test-Path $vf)) { throw "no version output" }; "reports $((Get-Content $vf -Raw).Trim())"
}
Check "REAL self-test of the installed program" {
    $out = Join-Path $dist "selftest-installed.json"
    $r = Run-Exe (Join-Path $inst "Pakman.exe") @("--selftest", "--out", $out) 420; Write-Host $r.Out
    if ($r.TimedOut) { Write-Host "  (self-test was stopped after 7 minutes; its error output and thread stacks follow)"; Write-Host $r.Err; throw "self-test timed out after 7 minutes" }
    if ($r.Code -ne 0) { throw "self-test exited with code $($r.Code): $($r.Err)" }
    if (-not (Test-Path $out)) { throw "self-test wrote no results (exit $($r.Code))" }
    $j = Get-Content $out -Raw | ConvertFrom-Json
    if ($j.partial) { throw "self-test results are incomplete; the process did not finish" }
    if ($j.failed -gt 0) {
        $bad = ($j.results | Where-Object { $_.status -eq "fail" } | ForEach-Object { "$($_.name): $($_.detail)" }) -join " | "
        throw "$($j.failed) self-test check(s) failed: $bad"
    }
    "$($j.passed) passed, $($j.skipped) skipped (no such hardware here)"
}
Check "first launch: app starts, stays running, serves its window" {
    $p = Start-Process (Join-Path $inst "Pakman.exe") -ArgumentList "--background" -PassThru
    Start-Sleep 25
    if ($p.HasExited) { throw "exited with code $($p.ExitCode); crash.log: " + (Get-Content (Join-Path $data "crash.log") -ErrorAction SilentlyContinue -Raw) }
    $port = (Get-NetTCPConnection -OwningProcess $p.Id -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).LocalPort
    if (-not $port) { throw "no listening port" }
    Test-Path (Join-Path $data "config.json") | Out-Null
    "running, listening on $port"
}
Check "settings file written in %APPDATA%\PacMan" { Test-Path (Join-Path $data "config.json") }
Get-Process Pakman -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 3

"keep-me" | Set-Content (Join-Path $data "marker.txt")
Check "upgrade over an older version keeps data" {
    if (-not (Test-Path $old)) { throw "older installer couldn't be built" }
    Install-Pacman $old; $before = (Get-ItemProperty (Get-ChildItem "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall" | Where-Object { (Get-ItemProperty $_.PSPath).DisplayName -like "Pakman*" }).PSPath).DisplayVersion
    Install-Pacman $setup
    $after = (Get-ItemProperty (Get-ChildItem "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall" | Where-Object { (Get-ItemProperty $_.PSPath).DisplayName -like "Pakman*" }).PSPath).DisplayVersion
    if ($before -eq $after) { throw "version didn't change ($before)" }
    if ((Get-Content (Join-Path $data "marker.txt") -Raw).Trim() -ne "keep-me") { throw "user data changed" }
    "$before -> $after, data intact"
}
Check "uninstall removes the program but keeps your data" {
    $u = Get-ChildItem $inst -Filter "unins*.exe" | Select-Object -First 1
    $p = Start-Process $u.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
    Start-Sleep 3
    if (Test-Path (Join-Path $inst "Pakman.exe")) { throw "program files still there" }
    if (Test-Path $startMenu) { throw "Start Menu shortcut still there" }
    if (-not (Test-Path (Join-Path $data "marker.txt"))) { throw "user data was deleted" }
    "removed; data kept in $data"
}
$summary = [ordered]@{ os = (Get-CimInstance Win32_OperatingSystem).Caption; failed = $failed; checks = $results }
$summary | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $dist "e2e-results.json")
if ($failed -gt 0) { Write-Host "E2E: $failed check(s) FAILED" -ForegroundColor Red; exit 1 }
Write-Host "E2E: all checks passed" -ForegroundColor Green
