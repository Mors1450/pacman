# Getting PacMan-Setup.exe

I could not build the `.exe` where I work (a Linux machine has no Windows toolchain), so the project ships with a one-click build.
Pick ONE way:

## A. On your Windows PC (no GitHub needed)
1. Install Python 3.12 from python.org (tick **Add python.exe to PATH**) - one time.
2. Double-click `windows\Build-PacMan.bat`.
3. Wait (first time ~10 minutes: it downloads the voice, the speech model and packages everything).
4. Your installer is `dist\PacMan-Setup.exe`. Double-click it. Done.

## B. On GitHub (nothing installed on your PC)
1. Put this folder in a GitHub repository.
2. Actions tab -> **Build Windows installer** -> **Run workflow**.
3. Download `PacMan-Setup` from the finished run.

## After it's installed
* Open PacMan from the desktop shortcut. Setup is automatic: it finds your microphone, speakers, Ollama and your graphics card.
* Windows may show "Windows protected your PC" the first time, because the installer isn't code-signed (that needs a paid certificate).
  Click **More info -> Run anyway**.
* Updates: publish a new `PacMan-Setup.exe` + `latest.json` (the build makes both) somewhere with an https address, put the address of
  `latest.json` in PacMan -> Settings -> Updates. Or just run a newer PacMan-Setup.exe over the old one: your data is kept either way.
* Your data lives in `%APPDATA%\PacMan` (settings, memory, conversations, projects). Uninstalling asks before touching it.
