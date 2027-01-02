# Pakman development mode

Use the source tree as the running application while you work on it. This avoids rebuilding and reinstalling the Windows installer for every test.

## Start

From the repository root in PowerShell:

```powershell
.\windows\Start-Pakman-Dev.ps1
```

The script:
- runs Pakman from the editable Python source tree (prefers `.buildenv`, then `.venv`, then Python 3.12);
- enables full tracebacks with `PACMAN_DEBUG=1`;
- uses isolated data under `%LOCALAPPDATA%\PakMan-Dev`, including a separate HUD port (8876);
- leaves the installed Pakman data, memory, settings and Vault untouched.

To deliberately use the normal installed Pakman data instead:

```powershell
.\windows\Start-Pakman-Dev.ps1 -UseExistingData
```

Close any installed Pakman instance before using `-UseExistingData`. Never run two Pakman processes against the same data directory.

## Working while Pakman is open

- **HTML/CSS/JavaScript:** edit files under `pacman_ai/winapp/ui/`, then press **Ctrl+R** in the Pakman window. The local server serves these assets from the source tree and sends `Cache-Control: no-store`, so the refreshed page reads the current files.
- **Python/backend:** Python modules are loaded into the running process. After editing backend code, stop the dev process with **Ctrl+C** in the PowerShell window and start the script again. Do not kill it while a mission or file operation is in progress; stop the mission first and let Pakman shut down cleanly.
- **Tests:** run focused tests in a second PowerShell window while Pakman stays open. For example:

```powershell
.\.buildenv\Scripts\python.exe -m pytest tests\test_director.py -q
py scripts\dev\check.py
```

Use the same Python environment as the running app. Do not run destructive tests against the normal user data directory.

## Safety and limits

This is source-driven development, not unrestricted hot-reload. It does not monkey-patch live Python modules or restart Pakman automatically. UI edits can be refreshed while the app is open; backend edits require a controlled restart. Guardian, the approval broker, audit log and Emergency Stop are not disabled in development mode.

Close the installed Pakman before starting the dev copy. Even with separate data folders, two desktop operators can compete for the microphone, global hotkeys and screen control. The isolated development profile may need its own Ollama/provider configuration and model selection. It does not automatically copy secrets from the normal Vault.
