# Pakman v4.2.0 — final verification answers (with evidence)

Evidence levels: **CI-Windows** = ran on GitHub's real Windows machine (install, launch, self-test, upgrade, uninstall, full unit suite) ·
**Browser-Windows** = real Chromium driving the real Pakman server on Windows · **Unit-Windows** = automated tests on the Windows runner (hardware/network replaced by labelled fakes) ·
**Unproven on your PC** = needs your microphone, speakers, GPU, accounts.

| Question | Answer | Evidence |
|---|---|---|
| Did you actually modify the existing application? | Yes. Same repo, same app; nothing removed. | `git log` on Mors1450/pacman (commits e8765c3 … 0d10188). |
| Which files changed? | Mainly `pacman_ai/winapp/{gui.py,morning.py,ui/*}`, `pacman_ai/computer/{autobrowser.py,web.py,services.py,browser.py}`, `pacman_ai/intel/{aicall.py,imagegen.py}`, `pacman_ai/core/{offline.py,orchestrator.py,memory.py,abilities.py,smalltalk.py,exam.py,brain.py}`, `pacman_ai/security/audit.py`, `pacman_ai/winapp/desktop_win.py`, `pacman_ai/automation/scheduler.py`, tests `tests/test_v85_*`, `tests/test_v86_*`, CI workflow. | `git diff --stat e8765c3..HEAD` |
| Does the UI look visibly different? | Yes: black Pakman screen with the cyan/magenta triangle inside a particle sphere, suggestion buttons, mic / look / attach buttons; rebuilt pages (Home, Assistant, Agents, Projects, Files, Browser, Memory + map, System, Security, Phone, Settings). | Browser screenshots in the session; browser tests `test_v85_chat_browser.py`, `test_v86_autobrowser.py`. |
| Does chat actually send and receive messages? | Yes, through the real UI. | Browser: send via Enter, follow-up, reload, server restart, Shift+Enter, failed send keeps text, conversations new/switch/delete. Real model answers need Ollama: CI-Windows "AI answers a question through Ollama" (small CPU model). |
| Does Ollama connect? | Yes on CI (CPU, small model). On your PC: shown honestly as six separate facts on Home / System. | CI-Windows self-test; Unit `ai_status`. GPU (RTX 5060) use: **unproven on your PC**. |
| Does voice input work? | Speech recognition round trip works on CI (synthesised speech -> Vosk -> command). Your microphone: **unproven**. | CI-Windows self-test "speech recognition (Vosk) understands synthesised speech", "voice pipeline". |
| Does speech playback work? | Windows voice and Piper synthesise on CI; typed replies are now spoken even when the mic side is off (that was why you heard nothing). Your speakers: **unproven**. | CI-Windows "spoken responses"; Unit `SpeaksTypedReplies`. |
| Can speech be interrupted? | By code: talking over it (barge-in with echo cancellation), saying "stop"/"Jarvis", the Stop button, typing a new message. On your mic/speakers: **unproven**. | Unit `StopWatch`, `SpeaksTypedReplies`; real-hardware test not possible on CI (no audio devices). |
| Do agents execute actual tools? | Yes: every action goes through the tool registry and the Guardian; jobs run in the background and post real results. | Unit `JobsAndSchedules`; Browser: scheduling asks for approval and appears in the list. |
| Does browser automation work? | Yes: Pakman drives Edge/Chrome over the DevTools protocol (open, read, list controls, click, type, Enter, back, screenshot); risky clicks ask first; password/card fields refused. | **CI-Windows: real Edge** (`test_v86_autobrowser` ran on the Windows runner); Browser: approval box blocks "Buy now". |
| Does file management work? | Yes: Files page browses folders, renames, copies, moves, makes folders, deletes to Pakman's trash (asks first). | Browser `FilesPageInRealBrowser`; Unit `FilesBrowser`. |
| Does memory persist after restarting? | Yes. | Unit `MemoryPage` (fresh app on the same data folder); CI-Windows self-test "memory persists across restart". |
| Does the Windows application run independently of Python? | Yes. | CI-Windows "runs with no Python installed on PATH". |
| Was the Windows installer actually built? | Yes, per build; see the release text for the commit it came from. | GitHub Actions run + release `v4-latest` (body names the commit). |
| Was the installer actually tested? | Yes: install, shortcuts, installed-apps entry, launch, self-test, upgrade over an older version, uninstall keeps data. | CI-Windows e2e (`windows/e2e.ps1`). |
| Were existing user files and memory preserved? | Yes on upgrade/uninstall in CI. | CI-Windows "upgrade over an older version keeps data", "uninstall removes the program but keeps your data". |

## Not possible / not done (honest)
- Calls on **your own** phone number, or answering calls: impossible from a PC app. Alternatives built: free Telegram bot (Phone page) and AI calls to businesses via Bland AI (your key, ~9¢/min).
- Real microphone, speakers, echo cancellation, barge-in and GPU use: only your PC can prove them. Use System > "Copy diagnostics" and send it.
- Spotify autoplay: verified against a fake Windows layer; real Spotify behaviour unproven.
- The local 8B model chooses tools less reliably than a big cloud model; the instant router (every case in `core/exam.py`, 168 at 2026-12-18) covers common requests without it.
