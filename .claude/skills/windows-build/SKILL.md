---
name: windows-build
description: Use for installer, PyInstaller, Inno Setup and CI problems.
---

- Local: you cannot run Windows here. CI is the Windows test: `git -c push.negotiate=true push origin main`, then `gh run list/view -R Mors1450/pacman`.
- Cancel stale runs (`gh run cancel`) before watching the new one.
- Success = unit suite + build gate + Ollama CPU test + install/launch/selftest/upgrade/uninstall e2e all green, and release `v4-latest` asset `Pakman-Setup.exe` updated_at matches the commit (`target_commitish`).
- Installer must stop running Pakman (`taskkill /F /T /IM Pakman.exe`) and preserve data on upgrade.
