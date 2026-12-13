# Builds dist\Pakman-Setup.exe on Windows 10/11. Double-click Build-Pakman.bat (it calls this). Needs internet once, for the downloads.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
function Step($m) { Write-Host "`n=== $m" -ForegroundColor Yellow }
function Download($url, $out) {
    Write-Host "  downloading $url"
    Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing
    if (-not (Test-Path $out) -or (Get-Item $out).Length -lt 1000) { throw "download failed: $url" }
}

# ---- where the bundled speech parts come from (change a URL here if a download ever moves)
$PiperUrl = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip"
$VoiceName = "en_US-ryan-high"
$VoiceBase = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/ryan/high"
$JarvisVoice = "en_GB-alan-medium"                     # calm British male: the default voice (the user asked for a calm British Jarvis)
$JarvisBase = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium"
$VoskUrl = "https://alphacephei.com/vosk/models/vosk-model-en-us-0.22-lgraph.zip"
$WhisperBase = "https://huggingface.co/Systran/faster-distil-whisper-small.en/resolve/main"
$WhisperModelName = "distil-small.en"

Step "Python"
# Use a Python the packaging tools support (3.10-3.13). Never "the newest one": a preview Python breaks PyInstaller/numpy/vosk wheels.
$pyexe = $null; $pyargs = @()
$launcher = (Get-Command py -ErrorAction SilentlyContinue)
if ($launcher) {
    foreach ($v in "3.12", "3.13", "3.11", "3.10") {
        & $launcher.Source "-$v" --version 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $pyexe = $launcher.Source; $pyargs = @("-$v"); break }
    }
}
if (-not $pyexe) {
    $plain = (Get-Command python -ErrorAction SilentlyContinue)
    if ($plain) {
        $ver = (& $plain.Source -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
        if ($ver -in @("3.10", "3.11", "3.12", "3.13")) { $pyexe = $plain.Source }
    }
}
if (-not $pyexe) { throw "Python 3.10-3.13 isn't installed. Install 3.12 from python.org (tick 'Add to PATH'), then run this again." }
& $pyexe @pyargs --version

Step "Build environment"
if (-not (Test-Path "$Root\.buildenv")) { & $pyexe @pyargs -m venv "$Root\.buildenv" }
$vpy = "$Root\.buildenv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip | Out-Null
& $vpy -m pip install -r "$Root\windows\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "installing the build requirements failed" }

Step "Tests"
# A failing test stops the build: nothing gets packaged from code that doesn't pass.
Push-Location "$Root\tests"
& $vpy -m compileall -q "$Root\pacman_ai"
if ($LASTEXITCODE -ne 0) { throw "A Pakman Python file does not compile (syntax error) - see the output above." }
& $vpy -X faulthandler "$Root\windows\run_tests.py" test_quality test_systems test_v89_notifications test_v80_windows test_v81_voice_evolve test_v51_voice test_v78_voice_life test_v82_voice_pipeline test_v88_profiles_and_voice_model test_v87_mic_and_speaker test_computer_agent test_agent_growth test_v87_providers test_v50_missions test_v95_win32_monitor_handles test_v103_win32_awareness_handles test_v104_approval_atomic_resolution test_v105_mission_approval_cancellation_race test_v106_agent_graph_concurrency test_v96_windows_integrity_targets test_v97_seven_role_runtime test_v98_windows_desktop_boundaries test_v99_windows_sysinfo test_v101_mission_verification_scope test_v102_agent_workspaces test_v90_operator_missions test_v92_devices test_v91_device_inventory
$testExit = $LASTEXITCODE
Pop-Location
if ($testExit -ne 0) { throw "Tests failed - not building. Fix the failures above (or send them to PacMan's author)." }

Step "Icon + program"
# CI stamps its run number into the version (4.2.0.<run>) so the in-app updater sees every new build as newer
if ($env:PM_BUILD) { Set-Content -Path "$Root\pacman_ai\_build.py" -Value "BUILD = $env:PM_BUILD" -NoNewline } else { Remove-Item "$Root\pacman_ai\_build.py" -ErrorAction SilentlyContinue }
& $vpy "$Root\windows\make_icon.py"
$Version = (& $vpy -c "import sys; sys.path.insert(0,'$Root'); import pacman_ai; print(pacman_ai.__version__)").Trim()
Write-Host "  version $Version"
Remove-Item -Recurse -Force "$Root\dist\Pakman", "$Root\build" -ErrorAction SilentlyContinue
& $vpy -m PyInstaller --noconfirm --distpath "$Root\dist" --workpath "$Root\build" "$Root\windows\pacman.spec"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$App = "$Root\dist\Pakman"
Set-Content -Path "$App\version.txt" -Value $Version -NoNewline

Step "Voice (Piper) and speech recognition (Vosk)"
$tmp = Join-Path $env:TEMP "pacman-build"; New-Item -ItemType Directory -Force $tmp | Out-Null
Download $PiperUrl "$tmp\piper.zip"
Expand-Archive "$tmp\piper.zip" -DestinationPath $tmp -Force
Copy-Item "$tmp\piper" "$App\piper" -Recurse -Force
New-Item -ItemType Directory -Force "$App\voices" | Out-Null
Download "$VoiceBase/$VoiceName.onnx" "$App\voices\$VoiceName.onnx"
Download "$VoiceBase/$VoiceName.onnx.json" "$App\voices\$VoiceName.onnx.json"
Download "$JarvisBase/$JarvisVoice.onnx" "$App\voices\$JarvisVoice.onnx"
Download "$JarvisBase/$JarvisVoice.onnx.json" "$App\voices\$JarvisVoice.onnx.json"
New-Item -ItemType Directory -Force "$App\models" | Out-Null
Download $VoskUrl "$tmp\vosk.zip"
Expand-Archive "$tmp\vosk.zip" -DestinationPath "$App\models" -Force

Step "Distilled Whisper small (more accurate offline speech recognition)"
$WhisperDir = "$App\whisper\$WhisperModelName"
New-Item -ItemType Directory -Force $WhisperDir | Out-Null
foreach ($f in "model.bin", "tokenizer.json", "vocabulary.json", "config.json") { Download "$WhisperBase/$f" "$WhisperDir\$f" }
if ((Get-Item "$WhisperDir\config.json").Length -lt 50) { throw "download failed: Whisper config.json" }
if ((Get-Item "$WhisperDir\model.bin").Length -lt 300MB) { throw "distilled Whisper model download is incomplete or is the wrong model" }
Invoke-WebRequest -Uri "$WhisperBase/preprocessor_config.json" -OutFile "$WhisperDir\preprocessor_config.json" -UseBasicParsing
if ((Get-Item "$WhisperDir\preprocessor_config.json").Length -lt 100) { throw "download failed: Whisper preprocessor config" }
New-Item -ItemType Directory -Force "$App\licenses" | Out-Null
Copy-Item "$Root\licenses\Whisper-MIT.txt" "$App\licenses\Whisper-MIT.txt" -Force

Step "Smoke test the packaged app"
function Run-Exe([string]$exe, [string[]]$exeArgs) {
    # Pakman.exe is a windowed program: PowerShell neither waits for it nor captures its output unless we ask Start-Process to.
    $o = [IO.Path]::GetTempFileName(); $e = [IO.Path]::GetTempFileName()
    $p = Start-Process $exe -ArgumentList $exeArgs -Wait -PassThru -NoNewWindow -RedirectStandardOutput $o -RedirectStandardError $e
    $text = (Get-Content $o -Raw -ErrorAction SilentlyContinue); Remove-Item $o, $e -Force -ErrorAction SilentlyContinue
    return @{ Code = $p.ExitCode; Out = ("" + $text).Trim() }
}

$vf = Join-Path $env:TEMP "pm-version.txt"; Remove-Item $vf -ErrorAction SilentlyContinue
[void](Run-Exe "$App\Pakman.exe" @("--version", "--out", $vf))
$v = if (Test-Path $vf) { (Get-Content $vf -Raw).Trim() } else { "" }
if ($v -ne $Version) { throw "packaged app reports '$v', expected '$Version'" }
$r = Run-Exe "$App\Pakman.exe" @("--pm-helper", "devices")
$dev = $r.Out
if ($r.Code -ne 0) { throw "the packaged audio helper failed to start" }
Write-Host "  audio devices seen: $dev"
$r = Run-Exe "$App\Pakman.exe" @("--pm-helper", "whisper")
Write-Host "  whisper check: $($r.Out)"
if ($r.Code -ne 0 -or $r.Out -notmatch '"ok": true') { throw "the packaged app can't run Whisper: $($r.Out)" }

Step "Installer"
function Find-Iscc {
    # Inno Setup's folder name changes between versions ("Inno Setup 6", "Inno Setup 7", ...) and winget may install per-user or per-machine.
    $roots = @(${env:ProgramFiles(x86)}, $env:ProgramFiles, "$env:LOCALAPPDATA\Programs") | Where-Object { $_ -and (Test-Path $_) }
    foreach ($r in $roots) {
        $hit = Get-ChildItem -Path $r -Directory -Filter "Inno Setup*" -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName "ISCC.exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($hit) { return $hit }
    }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($k in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall") {
        $loc = Get-ChildItem $k -ErrorAction SilentlyContinue | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DisplayName -like "Inno Setup*" -and $_.InstallLocation } | Select-Object -First 1
        if ($loc -and (Test-Path (Join-Path $loc.InstallLocation "ISCC.exe"))) { return (Join-Path $loc.InstallLocation "ISCC.exe") }
    }
    foreach ($r in $roots) {
        $hit = Get-ChildItem -Path $r -Recurse -Filter ISCC.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    return $null
}
$iscc = Find-Iscc
if (-not $iscc) {
    Write-Host "  installing Inno Setup (needed once)"
    winget install --id JRSoftware.InnoSetup -e --silent --accept-source-agreements --accept-package-agreements
    $iscc = Find-Iscc
}
if (-not $iscc) { throw "Inno Setup isn't installed. Get it from jrsoftware.org/isdl.php, then run this again." }
Write-Host "  using $iscc"
& $iscc "/DAppVersion=$Version" "$Root\windows\installer.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

$setup = "$Root\dist\Pakman-Setup.exe"
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
$size = (Get-Item $setup).Length
if ($size -lt 550000000 -or $size -gt 700000000) { throw "Installer size is $([math]::Round($size / 1000000)) MB; expected about 600 MB with the bundled offline speech model." }
Write-Host "`nDONE: $setup" -ForegroundColor Green
Write-Host "size $([math]::Round($size / 1000000)) MB; sha256 $hash"
