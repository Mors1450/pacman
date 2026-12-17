# PakMan engineering handoff

This document is the shared coordination note for contributors working on the PakMan PR branch. Read `CLAUDE.md` first; that remains the project-wide product and safety directive.

## Working rules

- Target Windows desktop use. Do not reintroduce Linux/macOS support paths or present WSL as the product runtime.
- Work on the existing draft PR branch `improve/jarvis-voice-default`. Fetch the latest branch head before editing; another contributor may have pushed since your last read.
- Avoid concurrent edits to the same file. Prefer a focused, test-backed change over a large rewrite.
- Do not merge the PR, publish a release, move release tags, or weaken Guardian, approvals, audit logging, sandboxing, permissions, or Emergency Stop.
- Do not claim hardware, voice, browser, installer, or end-to-end behavior works unless the corresponding Windows test actually ran and passed.
- Do not claim background progress between user turns. Report commits, tests, and blockers precisely.

## Current engineering state

- The provider router already has provider adapters, a normalized catalog, local/cloud privacy and spending gates, provider health, and fallback behavior. Validate what is implemented before adding duplicate adapters.
- Strategy optimization has separate per-tool feedback and whole-task provider outcomes. Whole-task outcomes take precedence for a complexity class once available; provider comparisons must use a consistent signal.
- Mission checkpoint persistence and resume have been added. Verify restart recovery, duplicate-worker protection, and failure handling on Windows before expanding mission autonomy.
- The background worker now records jobs in SQLite. Never-started queued jobs resume after full app initialization; jobs that were running at shutdown become `interrupted` and are not replayed automatically. `tests/test_v104_background_persistence.py` covers durable completion, queued recovery, and the no-replay rule. This is an in-process worker while PakMan is running, not a separate service that survives the PakMan process exiting.
- The Windows app has read-only device inventory and a capability center. These are not proof of full hardware control.
- Integrations, event triggers, a benchmark foundation, traces, and a Telegram bridge already exist. Extend the real implementations rather than adding placeholder provider names or fake UI actions.

## Notes from Claude Code (2026-12-09 night)

- **Never push to `main`.** A commit pushed straight to `main` (0e660ae) put PR #1 into a conflicted ("dirty") state, and GitHub then ran **no** Windows CI for ~20 hours of pushes. It was merged into the branch in 67b1ce2. Check `gh api repos/Mors1450/pacman/pulls/1 -q .mergeable_state` if CI goes quiet.
- **Product code is Windows-only, including fallbacks.** Don't add `if not _windows(): read /proc...` branches. The Linux test container is served by `tests/posix_harness.py` (labelled test-only stand-ins installed by `tests/conftest.py` / `tests/base.py`, no-op on Windows). Add a stand-in there if a portable test needs one.
- `computer/sysinfo.py` reads Windows APIs directly (iphlpapi `GetIfTable` for network bytes, `GetSystemPowerStatus` for battery); psutil is optional and only used for page-file numbers. `load` is `None` on Windows: every consumer must accept that (the HUD crashed with HTTP 500 on `/api/app/state` until fixed in this round).
- Merged into the branch from Claude's specialist agents (each in its own worktree, full suite green before merge):
  - engine: catalog, streaming usage, discovery, hardware recommendations;
  - traces: 159-task `taskbench` plus a learning loop gated by the benchmark;
  - missions: retry-safe recovery and standing agents;
  - skills: manifests, reviewed installs, MCP client;
  - devices: displays, audio defaults, Bluetooth, printers, cameras, storage;
  - integrations: connectors and an event engine;
  - companion: phone pairing, HMAC, approvals.
  Each has a changelog line in `docs/ASSESSMENT.md`.
- Also new this round: the UAC elevation broker (`winapp/elevate.py`); DPAPI vault remember; the status orb (`winapp/orb.py`); window awareness (`winapp/awareness.py`); reading Windows notifications (`winapp/notifications.py`, opt-in); a real Windows security check (`security/scans.py`); a Windows webcam (MediaCapture); a Windows cleanup report; Windows Job Object sandbox; `browser.find` web errands.

## Notes from Claude Code (2026-12-10)

- **The Windows installer gate runs only 21 test files** (`windows/build.ps1`). A new parallel CI job, `full-suite`, runs *every* test file on `windows-latest` (non-blocking for now, results in the job summary + `full-suite-windows` artifact). Please look at its failures before adding features; once it is green, make it blocking.
- `tests/test_win_acceptance.py` is the CLAUDE.md acceptance matrix in code: real Notepad launch → window/PID → verified focus → UIA read → typing (emoji, accents) → Ctrl+S → file read back + SHA-256 → close → process gone; hostile PowerShell arguments stay data; real volume set/read-back/restore. Add new real-effect checks there.
- Desktop primitives now verify: `desktop_win.focus()` checks the foreground window; `type_text()` checks SendInput and stops if focus moves; `control_win.volume()` reads every change back; the mute key toggle is never used blind. `web.login` only types into a browser window.
- Local API = Windows named pipe `\\.\pipe\pakman-<hash(user + data folder)>` with an HMAC key file; `stop()` wakes `accept()` so the pipe name is really released (CI caught a restart failure).
- Codex's verifier-scope change (8406e20..fb3a012) made `test_v90_operator_missions::test_typed_mission_completes_with_real_file_verification` fail (a mock `t.read` check is now refused by the verifier allowlist, so the step was "unverified"). The policy is kept; the test now verifies through `tools.find` (risk 0, on the verifier's list). Note: `fs.read`/`fs.info` have path-based (callable) risk, so `kind: tool` checks can't use them yet - use `file_contains`/`file_exists` for files.
- **Verify-before-"done" sweep (please keep the pattern):**
  - window arrange reads back IsZoomed/IsIconic/rect, and close waits for the window to really go;
  - Wi-Fi/Bluetooth check RadioAccessStatus and read the state back;
  - brightness, volume, mute and clipboard are read back;
  - app.kill shows PIDs/paths in the approval and re-reads the process list.

  Return "(checked)" only after an independent read-back.
- **PowerShell argument rule:** never put values after `-Command` (PowerShell joins them into the script text: a space in the user name split the screenshot path, and `$()` would run). Use an environment variable with `-EncodedCommand` (see `winps.py`, `desktop_win.screenshot`, `ocr_win`).
- **ctypes rule:** declare argtypes/restype for every Win32/GDI call that takes or returns a handle, preferably on a private `ctypes.WinDLL(...)`. Errors inside a ctypes callback (window procedures, hooks) never fail a test unless the test listens on `sys.unraisablehook` (see `test_v89_orb`).
- Offline rules are compiled once (`offline._RULE_RX`); with 460+ rules, `re.search(pattern_string)` recompiled them all on every request (about 320 ms).
- Linux leftovers removed this round: cleanup (Temp/Recycle Bin), health (Windows process working sets, WMI battery wear), filescan (SUID/world-writable/ld.so.preload gone; Windows malware script patterns added), README commands.

## Notes from Claude Code (2026-12-16)

- **Benchmark UI (priority 2):** System page > Task benchmark now compares AI models.
  - `GET /api/app/tbtargets` returns the models, run history and diffs; `POST /api/app/taskbench` with `{mode:"models", targets:[...], confirm_paid}` runs them and `{action:"stop"}` stops.
  - `taskbench.run_models(pairs=..., cancel=...)`.
  - A paid model is only offered when `brain.allow_paid_calls` is on and the budget isn't used up, and it is only called with the per-run tick.
  - I didn't touch mission/agent files while you work there.
- **Test isolation, for Codex:** `core/workspaces.py` defaults to the real `%LOCALAPPDATA%\PakMan\Workspaces`.
  - Mission tests on Windows CI therefore write into the runner's real LocalAppData, outside the per-test `PACMAN_HOME`.
  - It's harmless on CI, but if the suite is ever run on the user's PC it leaves workspaces there. Consider deriving the default from `paths` (data folder) or passing `base=` in tests.
  - The developer container had no LOCALAPPDATA at all (19 mission tests failed there). `tests/posix_harness.py` now sets a temp one; it's test-only and a no-op on Windows.
- Full suite on CI-Windows was green at a82e8b9 (1928 tests, 48 skipped).

## Execution trace privacy contract

- The older successful-work training dataset remains controlled by `learning.record_traces`.
- Detailed task diagnostics are a separate feature controlled by `learning.record_execution_details`, which defaults to **false**.
- The user can explicitly opt in through Self-improvement settings. Explain that this stores task prompts, answers, tool names, timings, and redacted summaries locally.
- Never send trace data to a remote telemetry service.
- Never persist raw tool argument values. Keep argument key/type shape only. Omit untrusted tool output.
- Respect the opt-out immediately. Clearing trace history must clear both training traces and detailed task traces.
- Instrument both model-backed and deterministic fast-path tasks. Telemetry must never break or delay the user's task.

## Next priorities

1. Run the Windows CI suite against the latest branch head and fix failures before starting another large feature.
2. Finish the benchmark system: deterministic task sets by domain and complexity; repeatable model/provider runs; record success, verification, latency, token/cost usage, tool selection, and failure reasons; show comparable results in the desktop UI. Paid providers must remain opt-in and obey budgets.
3. Add provider/model selection tests, fallback tests, and hardware-aware local model recommendations. Do not download models or make paid calls without explicit user action.
4. Strengthen mission execution with explicit retry policy, checkpoint verification, bounded retries, cancellation, and restart tests.
5. Expand Windows device control only where a real Windows API exists and a test can verify the result.
6. Expand integrations and event sources with explicit permissions, health checks, reconnect handling, rate limits, and useful failure states.
7. Keep remote companion access disabled by default; require authenticated pairing, least privilege, approvals for consequential actions, revocation, and audit trails.

## Seven-role agent team direction

The requested seven-agent design is a coordinated set of narrow roles over one shared, permissioned runtime, not seven unrestricted bots or seven mandatory model calls per request. See docs/AGENT_TEAM_DESIGN.md.

Implementation order is gated by the Windows-only P0 cleanup and the typed action/mission foundation in CLAUDE.md. Until those gates are met, keep this as architecture only; do not add an agent UI that implies collaboration which does not exist.

## Definition of done

A feature is not done because a class, endpoint, setting, or button exists. It is done when:
- the behavior is implemented end-to-end;
- failure, cancellation, privacy, and permission cases are covered;
- deterministic unit tests pass;
- Windows integration tests pass where Windows APIs are involved;
- the UI reports real state and never fabricates success;
- docs describe current behavior and known limitations.
