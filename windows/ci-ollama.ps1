# CI only: install Ollama on a Windows runner, start it, pull one model, and PROVE it answers.
# Exits non-zero (with the reason) when any part fails - a missing model must never look like a pass.
param([Parameter(Mandatory)][string]$Model)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'        # Invoke-WebRequest's progress bar makes large downloads many times slower
function Step($m) { Write-Host ("[{0:HH:mm:ss}] {1}" -f (Get-Date), $m) }

$setup = Join-Path $env:TEMP 'OllamaSetup.exe'
Step 'downloading OllamaSetup.exe'
curl.exe -sSL --fail --retry 3 -o $setup https://ollama.com/download/OllamaSetup.exe
if ($LASTEXITCODE -ne 0) { throw "download failed (curl exit $LASTEXITCODE)" }
Step ("downloaded {0:N0} MB" -f ((Get-Item $setup).Length / 1MB))

Step 'installing (silent)'
$p = Start-Process $setup -ArgumentList '/VERYSILENT', '/NORESTART', '/SUPPRESSMSGBOXES' -PassThru
if (-not $p.WaitForExit(600000)) { $p.Kill(); throw 'installer did not finish within 10 minutes' }
$ol = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
if (-not (Test-Path $ol)) { throw "ollama.exe not found at $ol after install (installer exit $($p.ExitCode))" }

Step 'starting the server'
$up = $false
foreach ($i in 1..10) { try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2 | Out-Null; $up = $true; break } catch { Start-Sleep 1 } }
if (-not $up) { Start-Process $ol -ArgumentList 'serve' -WindowStyle Hidden }
foreach ($i in 1..60) { try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2 | Out-Null; $up = $true; break } catch { Start-Sleep 1 } }
if (-not $up) { throw 'the Ollama server did not come up on 127.0.0.1:11434' }

Step "pulling $Model"
& $ol pull $Model
if ($LASTEXITCODE -ne 0) { throw "ollama pull $Model failed (exit $LASTEXITCODE)" }

Step 'asking the model one question'
$body = @{ model = $Model; prompt = 'Reply with the single word: ready'; stream = $false; options = @{ num_predict = 8 } } | ConvertTo-Json
$r = Invoke-RestMethod http://127.0.0.1:11434/api/generate -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 300
Step ("model answered: '{0}'" -f ($r.response.Trim()))
if (-not $r.response) { throw 'the model returned an empty answer' }
