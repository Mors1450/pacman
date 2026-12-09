# Getting PacMan-Setup.exe

PakMan is a Windows 10/11 application. Build and package it with the Windows PowerShell build script or the Windows GitHub Actions workflow.
Pick ONE way:

## A. On your Windows PC (no GitHub needed)
1. Install Python 3.12 from python.org (tick **Add python.exe to PATH**) - one time.
2. Double-click `windows\Build-PacMan.bat`.
3. Wait (first time: it downloads the voice, the distilled Whisper small English model, and packages everything). The installer is about 600 MB because it includes offline speech recognition.
4. Your installer is `dist\PacMan-Setup.exe`. Double-click it. Done.

## B. On GitHub (nothing installed on your PC)
1. Put this folder in a GitHub repository.
2. Actions tab -> **Build Windows installer** -> **Run workflow**.
3. Download `PacMan-Setup` from the finished run.

## After it's installed
* Open Pakman from the desktop shortcut. Setup is automatic: it finds your microphone, speakers, Ollama and your graphics card. Settings > AI model lets you choose Everyday, Research, or Code Builder agent profiles.
* Windows may show "Windows protected your PC" the first time, because the installer isn't code-signed (that needs a paid certificate).
  Click **More info -> Run anyway**.
* Updates: publish a new `PacMan-Setup.exe` + `latest.json` (the build makes both) somewhere with an https address, put the address of
  `latest.json` in PacMan -> Settings -> Updates. Or just run a newer PacMan-Setup.exe over the old one: your data is kept either way.
* Your data lives in `%APPDATA%\PacMan` (settings, memory, conversations, projects). Uninstalling asks before touching it.

The Windows installer bundles Systran's distilled Whisper small English model for offline speech recognition. Audio tests simulate hardware in CI; use **Voice & audio > Run the full audio check** on the target PC to test its real microphone and speakers. See [third-party model and inspiration notices](docs/OPEN_SOURCE_AND_MODEL_NOTICES.md).
