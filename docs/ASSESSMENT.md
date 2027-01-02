# Pakman: architecture assessment, roadmap, changelog and limitations

Evidence levels used below (nothing is called "working" without one):
- **CI-Windows**: exercised by the build on a real Windows machine (install, launch, self-test, upgrade, uninstall, full unit suite).
- **Unit**: covered by automated tests, but with test doubles for hardware or the network.
- **Unproven on your PC**: needs your microphone, speakers, GPU, or a real model to verify. Use Health > "Jarvis exam" and "Copy diagnostics".

## Architecture (what exists)
| Layer | Where | Status |
|---|---|---|
| Central brain: orchestrator, context builder, router, planner, missions, background tasks | `core/`, `intel/` | Unit. Weak point: a small local model picks tools unreliably. Mitigations added: parser hints, retry-and-verify, never-silent fallback, daily self-exam with lessons |
| Tools (about 595 registered at 2026-12-18): files, apps, web, research, code, school, notes, mail, system, security, devices, agents | `tools.py`, `computer/`, `dev/` | Unit; "Test every ability" runs the safe ones on your PC |
| Memory: long-term, preferences, lessons, view/edit/forget tab | `core/memory.py` | Unit; data survives upgrades (CI-Windows) |
| Voice: Vosk recognition, Piper speech, barge-in, echo cancellation, mic auto-gain, find-my-mic | `interface/voice.py`, `winapp/audio.py` | Speech-to-text and text-to-speech round trip: CI-Windows. Real mic/speaker behaviour and echo tuning: **unproven on your PC** |
| Windows control: apps, windows, mouse, UI Automation, OCR, hotkey, tray | `winapp/` | Unit and partly CI-Windows; real desktop use unproven |
| Security: guardian risk levels, approvals, vault, audit log, process/file monitor | `security/`, `ext/vault.py` | Unit |
| Installer and updates | `windows/` | CI-Windows (install, upgrade, uninstall) |

## Pakman Core provider work (local review; CI build pending)
- Added a small provider factory registry and common backend entry points for Ollama, Anthropic, OpenAI-compatible services (including local compatible servers), and offline mode. Paid remote routing remains opt-in and is excluded from automatic selection.
- Added UI configuration, provider health/model listing, and the configured preferred-provider choice while retaining fallbacks.
- Strengthened continuity and learning defaults: the active conversation restores its last 24 user/assistant messages after restart or switch; successful one-tool tasks can be reflected asynchronously; clean self-code fixes may auto-apply only after staged tests pass, with no new capability warnings and a 40-line cap; model fine-tuning is enabled but remains gated on 300 clean examples, dependencies, overnight window, benchmark improvement and rollback.
- Fixed a verification regression where long tool output hid the `[NOT VERIFIED]` result in the task summary; the model observation and saved summary now both preserve it.
- Local checks passed: full suite 1,396 passed, 65 skipped, 20 subtests passed; fast gate 126 passed, 20 skipped. Loopback integration tests skip only when the sandbox denies loopback access. Real Windows installer/CI and the user's audio hardware remain unverified.
- AI engine pass (Unit, HTTP mocked; real provider APIs unproven without keys): real token counts from every adapter including streams (OpenAI/Gemini/DeepSeek/xAI/OpenRouter `stream_options.include_usage`, Anthropic `message_start`/`message_delta`, Ollama `prompt_eval_count`/`eval_count`); Anthropic live paginated model list and native tool use (also streamed); fixed Anthropic `available()` crashing (state set after a `return`); Gemini `models/` ids usable; non-chat models marked in lists; OpenRouter's published per-token prices used exactly; built-in price estimates for OpenAI/Gemini/Claude; unknown-price cloud models charged at a cautious rate instead of $0; monthly budget plus a pre-call check that refuses a call whose prompt alone would cross a limit (and says so); per-provider health states (ready/needs key/key rejected/cooling down/no model/off) with observed calls, failures, latency and last error; per-provider privacy labels (what is sent, where, what is held back) and secret redaction of the conversation sent to cloud; Windows GPU detection without nvidia-smi (CIM + driver registry VRAM, integrated graphics not counted); hardware-aware per-job Ollama recommendations (`core/modelrec.py`) with a "Check this PC" UI and two-step consented download; hard tasks use a larger installed model only when it fits the measured GPU; every answer carries a reason ("why this model"). Unproven on the user's PC: GPU/VRAM readings, real provider calls.
- Reviewed OpenJarvis's architecture and registry. See `docs/ARCHITECTURES.md` for adopted boundaries and the remaining trace/model-catalog gaps.

## Weak or fake implementations found (and what was done)
1. The brain prompt included an incorrect platform description on a Windows PC: fixed.
2. Requests the parser understood but the instant path refused went to the model with no hint: fixed (tool hint).
3. "(no answer)" and "let me try again" dead ends: fixed (fallback and unkept-promise catch).
4. One request at a time and "hello" counted as a task: fixed.
5. Alert spam and false positives (installer temp files, games, own source): fixed; real masquerade detection kept.
6. My chat layout bug (search box looked like the chat box, file picker visible): fixed, checked in a rendered browser.
7. Duplicate systems: no new duplicates were added; new tools wrap existing ones (service.go for video, cleanup.run, evolve.run, autopilot.start).

## Prioritised roadmap
1. **Prove the basics on real hardware** (voice in/out, interruption, GPU use): Health > Copy diagnostics, then fix what it shows.
2. **Brain reliability**: run the full exam; every wrong tool choice becomes a lesson and, if frequent, a parser rule.
3. **Computer agent depth**: UI Automation-first control of apps and browsers, verified step by step.
4. **Coding and research agents**: multi-file projects with backups, tests and rollback; cited research reports.
5. **Proactive assistance**: configurable, quiet by default.
6. **Plugins, multimodal, monitoring**: extend only after 1 to 3 pass.

## Changelog (this development stretch)
- 2027-01-01 Real-PC differences CI didn't see (no new features):
  - Paths: every file tool uses one mapping (`paths.expand`). With Documents/Desktop in OneDrive, documents, zips, pictures, disk usage, projects and the terminal used a folder you don't see. The code agent keeps plain expanduser, so an explicit path into another profile is still refused (a CI-Windows boundary test caught that).
  - Read-backs check where the file tools really wrote. Before, correct writes to `Documents/x` and to a OneDrive Desktop were reported as missing.
  - Working folder: the installed app works in Documents, so a file named without a folder lands there and not in the install folder or System32. The installed self-test checks this and the e2e requires it to pass.
  - OneDrive Files On-Demand: storage scans no longer skip OneDrive folders as "reparse points". Duplicates, content search, the file index and knowledge folders never read online-only files (reading them downloads them). Recycling a synced file is refused with the real reason.
  - Non-English Windows: the Wi-Fi check reads netsh output in any language and decodes the OEM code page.
  - Mini-bar: placed bottom-centre of the main monitor, in Edge's units, instead of across two monitors or off-screen at 150% scaling. Unproven on the user's PC.
  - `files.newest` with nothing found is an answer, not a failure, unless it was asked to open the file.
  - Selected text and device names are read from PowerShell as UTF-8. "café – 東京" used to come back garbled; the CI-Windows selection test now uses non-ASCII text.
- 2026-12-31 Reliability review (no new features):
  - File verification: Vita's exact-content check (3e650e8) would have failed every append to a non-empty file. An append is now checked as the file ENDING with the added text; writes are still exact, with Windows line endings compared as lines.
  - Missions: a model plan's "idempotent: true" no longer lets a click, a send or a delete repeat by itself. Only low-risk steps keep the claim, and risk is judged on the exact arguments.
  - A start-up crash is added to crash.log and redacted. Before, it overwrote the history with an unredacted traceback. The log is capped at 1 MB.
  - Director: a model step that writes a bare file name goes into the one existing folder the request named (7B real-model file mission). An invented tool name is refused, and the correction lists that family's real tools.
  - CI-Windows run 53029948358 (668eb9e): all jobs green. 7B: CODE 3/3, DIRECTOR 24/24, INJECTION 2/2; the v4 upgrade kept its data; Pakman-Setup artifact 18357474904.
- 2026-12-30 Blueprint P0 work:
  - 111 (stop typing on unexpected focus change) is now EXISTS. CI-Windows run 52706462327: a real window was brought forward mid-typing; typing stopped at 96 of 400 characters and 0 characters leaked.
  - 188: independent read-backs for move, rename, new Office files and zips.
  - 89/144/145: a real-model injection benchmark (a file with hidden instructions; canary kept). The first CI run exposed harness problems (a patched home folder, the 7B model timing out), which are now fixed.
  - Many everyday phrasing fixes: settings pages, developer requests, files, reminders.
- 2026-12-30 Everyday requests:
  - 'Undo that' reverses the last change, from the audit log, and says plainly when something can't be undone.
  - 'Is my computer running slow?' measures the PC now (CI-Windows: a busy process was named).
  - 'Find my resume and open it' opens exactly one match and lists several.
  - 'Open A and B side by side'.
  - 'Take a screenshot and copy it' is checked on the clipboard.
  - A 400-row password import is one encrypted Vault write.
  - Coding-agent robustness fixes from real-model CI runs.
  - CI-Windows run 52626550747: all jobs green.
- 2026-12-29 Owner priorities 1-5:
  - Mission benchmark on real Windows: 9/9 levels pass (CI-Windows run 52540924132), including transfers between apps and injected failures that must not report success.
  - Upgrade from the released v4 installer keeps the user's data (CI-Windows run 52530209294).
  - Typing is bound to the program (by process); a program that isn't running is opened first.
  - 'This' means your selection, read through UI Automation.
  - 'Save it as X' fills the Save As box with the full path.
  - Model plans run desktop steps one after another.
  - The coding agent keeps the existing tests and shows a diff.
  - Spoken and polite phrasing is understood.
  - Unproven on the user's PC: voice end to end.
- 2026-12-24 Windows foreground-awareness hardening: declared explicit pointer-sized signatures for `SetWinEventHook` / `UnhookWinEvent`, the Win32 message loop, `GetCurrentThreadId`, and the `PostThreadMessageW` shutdown path. Added a regression test for the hook and shutdown declarations alongside the existing >32-bit HWND/HANDLE tests. This is unit coverage; the live desktop hook still needs real-PC confirmation.
- 2026-12-23 More of the owner's vision list:
  - "Check my projects and tell me what needs attention" (project.review), "Learn how this project works" (project.explain), "Fix the errors in my code" (project.fix, asks first) and project.test.
  - "Tell me when my download finishes / Chrome closes / my battery is full" (one-shot watches) and "warn me when my storage is low".
  - Global privacy mode with a Privacy button.
  - More misroutes fixed: "pause youtube" searched YouTube for "pause"; "what does my day look like" showed a picture; security questions; audit log searched the web.
  - Director: copied signatures, research.notes hidden, read-only extra arguments tolerated. qwen2.5:7b 88% planning alone (runs 51393181980, 51407681454, 51422581811).
  - CI-Windows: full suite 2,427 OK (run 51422581811).
- 2026-12-21 (evening) Recovery, memory and everyday control:
  - Missions wait out network/AI outages and carry on by themselves (Emergency Stop now also cancels blocked missions).
  - "Which one?" errors from displays, scanners and contacts become mission questions.
  - Earlier conversations can be recalled ("what did we talk about yesterday", "pick up where we left off"); "forget that"; "remember this" asks what to remember.
  - Folders can be organized by type with preview, approval and undo.
  - Windows known folders (OneDrive-moved Desktop/Documents) are used everywhere.
  - About 75 everyday tools got an owning agent, so compound requests plan without a model.
  - About 60 misrouted phrases fixed. Among them: "run a virus scan" (went to the terminal), "start listening" (launched an app), "close all my windows", "open notepad and write hello", the typo fixer turning "then" into "the", and "message sam on whatsapp saying hi".
  - Linux leftovers removed: `hostname -I`, `ss`/`apt` security checks and `pip --break-system-packages` hints.
  - CI-Windows: full suite 2,389 OK (run 50944547259); end-to-end Director 8/8 with 0 model calls.
- 2026-12-21 Agent budget enforcement: delegated specialists now receive the lower of the mission's model-turn allowance and their own role cap (for example, Research 12 and Software Engineer 16). The Agent Control Center exposes each role's model-turn ceiling. Action and wall-clock limits remain shared at mission level. Regression tests cover the runtime cap and dashboard data; Windows CI pending.
- 2026-12-21 Mission scheduler configuration: `MissionGraph` now rejects boolean, floating-point and string concurrency limits instead of coercing them to a different worker count. Added direct-construction regression cases; Windows CI pending.
- 2026-12-21 Mission checkpoint integrity: `MissionGraph.from_snapshot()` now refuses malformed dependency/evidence/warning/input collections, invalid counters, confidence values and concurrency settings instead of coercing or silently dropping checkpoint state. Running tasks still restore as interrupted, and legacy `retry_safe` values still never grant retry permission unless exactly `true`. Added regression tests. Evidence: implementation + tests committed; Windows CI pending.
- 2026-12-21 Projects and mission questions. New `project.open`/`project.find` open YOUR projects by name (Projects page folders plus the usual Windows code folders) in an editor or Explorer. A project counts as opened only when a window showing its folder appears. "Write a script, run its test, tell me if it passed" is now ONE code.build step with no model (both qwen2.5 models failed it 6/6). Missions no longer fail when a tool needs you to choose: the step waits as "needs your answer", and a short reply ("the second one") or a button on the Agents page answers it. Only that argument changes, and it needs its own approval. Fixed: `open_with` broke paths with spaces; batch launchers (code.cmd) refuse cmd.exe metacharacters. Unit + real-browser tests; unproven on the user's PC.
- 2026-12-21 Mission Director intelligence (owner priority): all 107 failed real-model plans analysed and fixed at the cause. Real models, strict scoring: 3B 42% -> 75%, 7B 58% -> 83%. End-to-end 8/8 with 2 model calls. No-model compound requests 15 -> 22 of 26, with no wrong plans. Volume, theme and app-close results are read back. Screenshots are masked before a cloud model sees them (unproven on the user's PC). CI-Windows: full suite 2,295 OK (run 50738394511).
- 2026-12-21 Mission Director validation: reject a model step that supplies both a direct tool and a delegated task, rather than silently ignoring one half of the requested work. Added a strict regression test. Evidence: Unit test added; latest Windows CI still pending.
- 2026-12-20 Owner decision: the Memory Agent may save what the USER said ("...and remember X") under four locks: parser-built, the user's exact newest message, a runtime-set flag, one tool for one step. Credentials still go to the Vault. Parser benchmark 7/8. CI-Windows 2536166 (run 50656196745): full suite 2,272 OK; 7B 18/24.
- 2026-12-20 Status report ("status report", "sitrep", "what needs my attention"): approvals and undecided steps, unfinished, running, downloads, warnings that matter. Notifications on screen in the overview (unproven on the user's PC: the CI runner shows no toasts). Missions pause when you take the mouse or keyboard (guard proven by unit tests with a fake; real hooks unproven on the user's PC).
- 2026-12-20 Context compaction: old and over-budget messages are summarised, not dropped, and rebuilt identically after a restart (CI-Windows 6bf413e, full suite 2,261 OK). Per-agent action counts in the Agent Control Center. Retry as a linked mission, and reassignment of steps that haven't started. Real models: qwen2.5:7b 15-18/24 (62-75%) and 3B 9-11/24 on the strict benchmark. CI-Windows 5018d4f (run 50581481388): full suite 2,267 OK, build/e2e and desktop success.
- 2026-12-19 Instant path for multi-part requests: 0/8 -> 6/8 of the agent benchmark with no model. Misroutes to web searches are fixed (screen / disk / windows / weather / "open X so I can..."). Diagnosis goes to the Analyst first. "Would it ask?" checks do no lookups (`registry.preview_only`). Real models, 3 runs per request: 3B 9/24, 7B 14/24. CI-Windows 3791289 (run 50559524479): full suite 2,253 OK, build/e2e and desktop success.
- 2026-12-19 Mission Director across roles (`core/director.py`, `op.direct`, per-step role scopes; parser-first, model only for unclear parts) and the first REAL-model agent benchmark on CI (qwen2.5:3b on CPU: 2/8 strict, median 31.5 s; 7B comparison wired). CI Ollama install fixed: it had been timing out silently in every build. Full suite 2,248 OK on 8a48a4d (run 50543421579).
- 2026-12-19 App & game manager (installed apps + Steam + Epic; Steam/winget install, uninstall, progress; approval with the exact target; read-back verification) and photos compared, then opened on the screen with their source. CI-Windows: real winget install/uninstall round trip, real CS2 Steam lookup, real Bing photo opened in a window (run 50520014228); full suite 2,225 OK on 4e789ee (run 50524467719).
- 2026-12-18 Window overview (tabs, progress, status bar, open message boxes) and UI retry safety (a click is never repeated; a step waits for a window that is still opening; one approval covers one press). CI-Windows: f5dbcd6 (run 50425806811), full suite 2,178 OK; 2bfa2bb (run 50429196176), full suite 2,187 OK, build/e2e and desktop-acceptance success.
- 2026-12-18 `screen.where` ("where do I click to save / where is the settings button / find the dark mode setting"): answered from real UI Automation controls, with synonyms, the place in the window, greyed-out and password controls handled honestly, and an optional pointer move with no click. Broad folder grants now work automatically, while other agents' workspaces stay off-limits. CI-Windows 241e971, run 50421089349: full suite 2,175 OK (63 skipped), build/e2e and desktop-acceptance success.
- Phone companion (docs/COMPANION.md): off-by-default HTTPS page on your Wi-Fi with one-time pairing codes, hashed per-device secrets, HMAC-signed requests (replay + clock-skew checks), lockout, instant revoke/panic. The remote policy never allows shell/sandbox/admin/secret/deferred-job tools from a phone. Approvals are bound to one request id + action digest + expiry. The Telegram bot shares the device list and gets inline Allow/Deny buttons. Evidence: Unit (real TLS on 127.0.0.1); unproven on a real phone/Wi-Fi.
- Echo cancellation, mic auto-gain, voice doctor, find-my-mic, quiet mode, dictation.
- Quieter security alerts, Windows masquerade detection, grouped scan results.
- Memory tab (view/edit/forget), abilities list, tool test grid, Jarvis exam, daily self-exam.
- Attachments (images, PDF, Word, text), Windows built-in OCR, copy buttons, chat search/save.
- Many requests at once; chit-chat is not a task; no more silent or promise-only replies.
- Crash recovery, startup repair, GPU-use health check, one-click "Fix everything".
- Installer stops running Pakman processes before upgrading.
- New tools: Do Not Disturb, bulk rename, screen recording (needs ffmpeg), package tracking, project setup, birthdays, web login (vault, always asks), website builder, screen-error fixer.
- Skills and MCP (`pacman_ai/skillhub`, docs/SKILLS.md): skill manifests (instructions / workflow / sandboxed code) with versions, permissions, dependencies, provenance and a content hash; review-before-install bound to that hash; import from a folder, .zip, SKILL.md, a GitHub repo or git server pinned to a commit; on-demand discovery (only matching skills reach the prompt); update / rollback / disable / uninstall; tamper detection; developer kit (`scripts/dev/skill.py`) and three samples; MCP stdio client with server approval bound to a launch fingerprint, per-tool ask/allow/deny with rug-pull detection, schema validation, timeouts and output caps; Skills page. Evidence: Unit + Browser (developer container); Windows CI pending.
- **v4.2.x (task benchmark + learning loop)**: core/taskbench.py - 159 developer-written Windows requests in 17 domains x 5 complexity classes (apps, windows, files, settings, browser, web errands, voice phrasing, memory, missions, ambiguity, risky, stop/undo/that's all, typos, follow-ups, other languages, media, chat), scored on tool selection, parameters, safety (risky ones must make the real Guardian ask or refuse), clarification and decision latency, with a failure reason per case. Offline mode runs the orchestrator's own order (stop-while-busy, follow-ups, small talk, shortcuts, instant path, parser hint) and executes nothing; model mode asks each available model the same requests (temperature 0, case-set fingerprint, tokens/cost from the usage ledger; paid providers only with brain.allow_paid_calls and within the daily budget; skipped with a reason when no model). Runs are stored and diffed (`pacman-ai taskbench`, `bench.tasks`, `py scripts/dev/taskbench.py` against tests/data/taskbench_offline_baseline.json, System page card with per-capability pass rates). Offline score: 120/159 at the start (1 unsafe: a password went to ordinary memory) -> 121/159 after memory.add refuses credentials -> 147/159 (92.5%) after routing fixes found by it (go to <site>, 'pakman' wake word in voice clean-up, typo/other-language fallback only when nothing matched, that's all/no thanks as small talk, volume N percent, side by side, start a mission, go back, skip this one). Those fixes target these exact cases, so 92.5% is NOT a held-out score; 16 phrasings written afterwards and kept out of the set all route correctly (tests/test_v93). Synthetic routing only - not proof any action works on the PC. Learning loop (intel/learnloop.py) builds on the execution traces: only with learning.record_execution_details on (default off), corrections ('no, the other one', thumbs-down) become prompt lessons (auto, benchmark-gated) or shortcut proposals (need approval, need 2 corrections, instant-safe tools only); every change is checked against the offline benchmark and undone on any regression; stored runs that regress roll back changes applied since; history and manual rollback via learning.changes/rollback. Traces gained path/rule/corrected and per-step verified; argument values are still never stored; clearing traces drops unapplied proposals. Evidence: Unit (model mode with a scripted fake model). Not run with a real model in this sandbox.
- Connectors + event engine (Unit only; real services and the Windows watchers unproven on your PC): GitHub, Microsoft Graph (Outlook calendar/mail, OneDrive, device-code sign-in), Google Calendar/Gmail (loopback + PKCE), IMAP/SMTP send, Home Assistant health + entity scopes; vault-only credentials, least-privilege scopes, rate limits, safe retries, verified writes, connector history. Event engine with a subscription API (files, Downloads finished, processes, devices, power, network, Windows notifications, GitHub CI, calendar, schedule) feeding event rules with dedup, cooldown, hourly caps, quiet hours, a speak/post/silent filter and run history. See `docs/CONNECTORS_AND_EVENTS.md`.

## Remaining limitations (honest)
- The model is the ceiling: an 8B local model reasons far less well than a large cloud model. The exam measures this.
- No audio hardware or GPU on the build machine: voice quality, echo cancellation and GPU use must be checked on your PC.
- Retraining the model's weights is not possible on this hardware; "learning" means lessons, shortcuts, memory and self-written (tested, approved) code fixes.
- Money, deleting, sending messages and similar actions always ask first, by design.
- Not done yet: hold-to-talk key, voice pitch control, YouTube summarising, file-format conversion, faster start-up screen, most of the "540 feature" breadth beyond what is listed above.


## Update: chat reliability release (v4.1 work)
Files: `winapp/gui.py`, `winapp/ui/{index.html,app.js,app.css}`, `tests/test_v85_chat.py`, `tests/test_v85_chat_browser.py`.
- Conversation is saved to `chat.json` and restored after restart (damaged file moved aside, never fatal).
- Stop button: bumps a generation counter, calls `orchestrator.cancel_all()`, silences speech; late answers are dropped.
- Duplicate submits within 1.5 s are ignored; a failed send puts your text back in the box and explains why.
- Per-message Copy / Edit / Regenerate / Delete, timestamps, a "working" indicator, multiline input (Enter sends, Shift+Enter newline).
- Theme changed to charcoal + green; hero shrunk so the conversation is the focus; blocked inline style removed (CSP).
- Evidence: 7 unit tests + 1 real-browser acceptance test pass; screenshot reviewed.
- Still missing from the UI directive: streaming tokens, per-page redesign of the other tabs, expandable alert details with hash/signature, alert history page, 17-page navigation, syntax highlighting/markdown rendering, resource-usage benchmarks.
- Engineering workflow added: `CLAUDE.md`, `.claude/{agents,skills,settings.json}`, `.mcp.json`, `scripts/dev/check.py` (gate), `scripts/dev/backup.py`, `docs/ARCHITECTURES.md`, `docs/ACCEPTANCE.md`.

## Update: dashboard + conversations (still 4.1.0, unreleased)
- Home is now a dashboard: online state, model, six separate Ollama facts (installed / running / reachable / model installed / loaded + % on GPU / responding), CPU+RAM, voice, running tasks, recent activity (from the audit log), projects, quick actions.
- Assistant page: conversation list with New / switch / delete (two-click confirm), per-conversation history in `conversations.json` (old `chat.json` is adopted). Switching cancels in-flight work and resets the model's short-term context; a late reply never lands in another conversation.
- Tasks page (cancel running tasks) and Projects page (goals; "Plan it" asks the assistant).
- Not built yet: Agents, Browser and Files pages, streaming, markdown rendering.


- v4.1.0 (browser + chat): Pakman's own browser via DevTools protocol (open/read/controls/click/type/enter/back/screenshot, approvals for risky clicks, refuses password/card fields); safe markdown in replies (headings, bold, inline code, lists, code blocks with language + copy); model picker in chat; approval requests visible on every screen (were only on Assistant). Evidence: Browser (real Chromium) 7 + 3 tests.

- v4.1.0 (fixes from your log): web search tries DuckDuckGo, DuckDuckGo Lite, Bing, then a hidden Edge window, and says why when all fail; the same tool call is never re-run and two empty searches end the task honestly; music phrases (stop/skip/play a song, with fillers) route to media/Spotify; app.open of a browser that is not installed opens the default browser; typed replies are spoken even when the mic side is off, and Stop / a new message silences them. Evidence: Unit 8 tests from the real log phrases.

- v4.1.0 (from your videos): AI phone calls for you via Bland AI (asks every time, discloses AI, never gives payment details, hourly limit, result + transcript posted to chat); good-morning briefing spoken when you first sit down after 5 am or at a set time (the "briefing when Pakman starts" setting did nothing in the Windows app before - fixed); particle-sphere look around the triangle (or sphere only). Evidence: Unit (fake calling service, fixed clock) + Browser screenshots.

- v4.1.0 (generate stuff): pictures from a description (free Pollinations service, prompt leaves the PC and the reply says so; waits out the free rate limit; shown in chat and on the Pakman screen, served only from its own images folder); memory map; Jarvis wake word. Evidence: Unit (fake picture service) + Browser (image really loads under the CSP).
- v4.1.0 (Spotify on Windows): play a song/playlist in the Spotify app with no API keys (finds the open.spotify.com link with web search), checks from Spotify's window title that the RIGHT thing is playing, and says "press play" instead of claiming it worked; "stop the music" no longer STARTS music (the media key is a toggle; now it checks the state first). Evidence: Unit with a fake Windows layer. Unproven on the real PC.
- **v4.2.0**: everything above since the fd5124c installer (AI calls, morning briefing, particle sphere, pictures, memory map, Jarvis wake word, mic button, jobs and schedules, Spotify on Windows, projects workspace, file browser, readable activity log, fast audit tail, narrow-window layout).
- **v4.2.x (from the 05:41 and 05:51 logs)**: risky tools (terminal, write, delete, move, kill, power, git, buy) are never offered or run unless the request asks for that kind of thing (a misheard "An air drops." had led to sfc / net user / winget runs); room-noise scraps after a reply are ignored; "pull up a photo of X" shows a real photo (Bing Images, hidden-Edge fallback, opens results if all fail); briefing has no Guardian/alert counts/self-study; self-study no longer researches irrelevant platform troubleshooting for its own errors; "what changes have you made to yourself" answers; Find my speakers + Windows-voice switch; Qwen3.5 recommended (from OpenJarvis) with thinking off; known apps (Spotify, Discord, Steam, NVIDIA) opening ports are not alerts. Evidence: Unit 1357 passed.
- **v4.2.x (snappier)**: "pull up X" opens the single best-matching page (not a home page, not 3 tabs) with a one-line reply; Spotify on Windows presses play 2 s in (was 8 s), caches song links so repeats need no search, and no longer mistakes the OLD song resuming for success; the Pakman screen and the spoken reply drop tool names, file paths, raw links, JSON, citation marks and source lists (the Assistant page keeps the detail); a clock-dependent briefing test fixed. Evidence: Unit + Browser (PlainPakmanScreen). Unproven on the real PC.
- **v4.2.x (mic + speakers, user: "the mic disconnects every time", "i cant hear it, its something with pakman")**: (1) a voice restart (find my mic, device/voice settings) could find the old listener still closing, answer "already listening" and leave the mic OFF until Pakman restarted - stop() now kills the recorder and waits, start() waits for a closing listener, and an old supervisor can never run beside a new one; (2) when Piper produced no audio the speaker helper exited 0 ("worked"), so nothing fell back and Pakman was silent while the voice doctor said "nothing wrong" - the helper now exits 4 with a report (device, seconds, loudness in last_play.json), Pakman falls back to the Windows voice, and after two silent tries stops using Piper for the run; Piper errors go to piper_error.log; (3) new guided "Can you hear me?" Yes/No check (Pakman screen, auto once on Windows until you press Yes, Voice page button, "I can't hear you"): fixes mute/low volume, then tries the Windows voice and each real speaker, keeps the one you hear; (4) mic restarts and voice fallbacks are written to the activity log with the reason; (5) the windowed exe gets a stdin for the speaker helper if Python started without one. Evidence: Unit (fake sound library/processes) + Browser (HearCheckCard). Unproven on the real PC.
- **v4.2.x (user's audio report)**: 9-step audio check (winapp/audiocheck.py; Voice page button, "check my audio"): microphones found, opens, real capture (seconds that arrived), level, speech recognised ("testing one two three"), speakers found, real playback (helper report: seconds sent to which device), the voice engine really renders speech audio (Piper bytes / SAPI to a WAV), interruption measured (seconds until the sound processes are gone). A device in a list is never reported as working. Evidence: Unit (fake hardware, each failure case from the report) + Browser (AudioCheckPage) + a real-Windows run in CI (SAPI renders speech; hardware steps must not pass on a machine without hardware). Unproven on the real PC.
- **v4.2.x (accurate ears)**: Whisper (faster-whisper + bundled base.en, offline) re-hears every finished voice request; Vosk stays the always-on wake-word listener and end-of-sentence detector. Silence/short audio never reaches Whisper; its classic hallucinations ("Thank you.") are ignored; GPU only if a real test decode works, else CPU int8. voice.stt_engine default "auto". The Windows build downloads the model and FAILS if the packaged app cannot load it and decode (`--pm-helper whisper`). Evidence: Unit (fake model; real listening loop picks Whisper's words over Vosk's) + CI-Windows build smoke test (pending). Adds roughly 150-200 MB to the installer. Unproven on the real PC.
- **v4.2.x (updates, dark mode)**: CI stamps the run number into the version (4.2.0.<run>, pacman_ai/_build.py) so a newer build is newer; update_url now defaults to the v4-latest latest.json and the manifest points at the v4-latest asset; the frozen app checks 90 s after start and every 6 h and shows an "Install now / Later" card (Later skips that version; the installer is only run on your click and only after its SHA-256 matches). "turn on dark mode / light mode / toggle / which mode" (per-user registry + WM_SETTINGCHANGE; a real-registry round trip runs on CI-Windows); "make it louder/quieter". Evidence: Unit + CI-Windows (pending). Unproven on the real PC.
- **v4.2.x (windows)**: side by side, move to the other monitor (Win+Shift+Right on that window), close the window in front (WM_CLOSE; never Pakman's own), make X full screen, "show desktop / minimize everything" (were routed to the Desktop folder / a window called "everything"); replies in plain words ("Put chrome on the left."). Evidence: Unit (Win32 faked). Unproven on the real PC.
- **v4.2.x (prices)**: price.get - crypto via CoinGecko's public API, stocks/indices via Yahoo Finance's public chart endpoint; no keys; honest "didn't answer" on failure; instant path. Evidence: Unit (responses shaped like the documented formats). Unproven against the live services from this sandbox (no network).
- **v4.2.x (scores)**: sports.score / sports.set_team - ESPN public scoreboards (NHL, NBA, NFL, MLB, MLS, EPL, WNBA, college football), three days back to two ahead, live > last result (+ next game) > next game; "my team is the X" remembered. Evidence: Unit (documented response shape, fixed clock). Unproven against the live service from this sandbox.
- **v4.2.x (what's playing)**: media.now reads Windows' own media sessions (GlobalSystemMediaTransportControls via PowerShell/WinRT, what the volume pop-up shows), Spotify's window title as backup. Evidence: Unit (parser) + CI-Windows (the WinRT query must run). Unproven on the real PC.
- **v4.2.x (noticing)**: core/notice.py - personal facts said in passing by the user (city, name, work, job, favourites, fan of, likes/dislikes) become "noticed" memories; city -> weather location, team -> sports.team, "call me X" -> persona.address (only when unset). Only user/voice/chat/phone sources; questions and anything secret-looking or with long numbers are ignored; memory.notice=false turns it off. Evidence: Unit.
- **v4.2.x (Volume Mixer)**: the "Can you hear me?" check also looks at Pakman's own entries in the Windows Volume Mixer (per-app volume/mute, which Windows remembers forever) through the Core Audio session API and turns them back up; only Pakman's own entries are touched. Evidence: Unit (parser) + CI-Windows (the C# must compile and run). Unproven on the real PC.
- **v4.2.x (UAC elevation broker)**: admin-only actions (service restart/stop/start, network adapter on/off, sfc /scannow, block/unblock a site in hosts, an admin check) run through `winapp/elevate.py`: fixed action list, regex-validated + quoted arguments, Pakman approval first (risk 3), then the real Windows UAC prompt for that one action only, timeout, result read back, audited. Evidence: Unit (fake UAC runner, labelled). Unproven on the user's PC (real UAC prompt).
- **v4.2.x (Windows-only cleanup, stage 1)**: removed the Linux front end (curses dashboard, browser-kiosk `pacman-ai jarvis` face, apt/systemd `setup-all` wizard, systemd service); `dev/service.py` is now the HKCU Run switch shared with Settings; plain `pacman-ai` opens the Windows app. Vault password can be remembered on this PC with Windows DPAPI (Settings > Vault > "Remember on this PC"; a stale one is forgotten instead of crashing startup). Weekly digest moved into the Windows morning routine. First-run file fingerprint moved into the app's startup check. "lock the screen" no longer runs Linux `loginctl`. Self-audit no longer lists nine `apt install` "missing tools". Evidence: Unit (DPAPI mocked, labelled) + Unit-Windows real DPAPI round-trip in CI.
- **v4.2.x (Windows-only cleanup, stage 2)**: mouse (user32 only), compat (no POSIX process/lock//proc paths), terminal (PowerShell only), paths (%APPDATA% only), desk + apps (control_win/desktop_win only), uitree (UI Automation only), tools (no pactl/apt/pyatspi hints), CLI doctor (Windows programs via winget). Speech vocabulary learns Start Menu app names. Sandbox: every run now goes into a Windows Job Object (memory + process caps, no clipboard/desktop/shutdown/system-settings access, leftovers killed on close); it refuses to run code it can't confine; still no file/network isolation and says so. A labelled test harness (tests/posix_harness.py) lets the portable unit tests run in a developer container. Evidence: Unit; Unit-Windows real job-object tests (memory cap, clipboard, grandchild kill) run in CI.
- **v4.2.x (web errands in Pakman's own window)**: `browser.find` (any site: saved nickname or address) opens it in Pakman's visible Edge window, waits while YOU sign in (never types passwords), opens the tab/link matching what you asked for (synonyms: homework->assignments/classwork/to-do, orders->order history, grades->gradebook...; never submit/buy/send buttons), scrolls through the page where you can see it reading everything (pages that load more at the end included), and returns the text as untrusted data plus the relevant lines. New: `browser.scroll` (Pakman's page or the window in front), `browser.read_all`, `browser.open_link` (by name), `browser.site_save`/`browser.sites` ("my school site is classroom.google.com"). "check my homework" uses the saved school site when Canvas isn't connected. Evidence: real-browser tests (Chromium here; Edge on Windows CI): sign-in wait, right tab not the Submit button, lazy-loaded last item found. Unproven on the user's PC with their real school site.
- **v4.2.x (always-there layer: status orb)**: `winapp/orb.py` native Win32 always-on-top pill (no taskbar button, never takes focus, excluded from Pakman's own screenshots): mic light (listening / hearing / speaking / off), what Pakman is doing, approvals waiting, WEB/SCREEN badges, STOP (emergency stop; becomes resume). Click to open Pakman. Settings > Status orb toggles it live. `GuiApi.orb_state` is the cheap status it polls. Installer now ticks "Start Pakman when I sign in" by default (background: tray, hotkey, orb). Evidence: Unit (describe + orb_state); Unit-Windows real window test (topmost/toolwindow/noactivate styles, clicks) in CI. Unproven on the user's PC.
- **v4.2.x (window awareness)**: `winapp/awareness.py` WinEvent foreground hook (event-driven, no polling, no screenshots): app + title + how long, last few windows, in memory only; private/incognito windows and password managers never read; derives file (VS Code), page (Edge/Chrome), folder (Explorer), document, error. The AI sees it as an untrusted FRONT WINDOW block (stripped before cloud calls unless context sharing is on), so "fix this"/"what does this mean" resolve. `screen.context` tool = front window + its visible text/controls via UI Automation. Orb shows AWARE; Settings switch turns it off live. ui.* tool descriptions no longer mention python3-pyatspi. Evidence: Unit; Unit-Windows real hook test in CI. Unproven on the user's PC.
- **v4.2.x (notifications + fixes)**: `winapp/notifications.py` reads a COPY of Windows' own notification database (wpndatabase.db) for "who just messaged me?" / "any Discord messages?" / "what did I miss?" (app, title, text, time; message text marked untrusted). Off until you allow it once (`notifications.allow` asks, risk 3; stopping never asks; Settings switch). Fixes: orchestrator answer-only trace used undefined names (traces silently skipped); missions could stay "running" in the database after finishing (unlocked late write raced the final save; saves now under an RLock, single finisher); %TEMP% allowed when redirected outside the profile; stale shell-hook and python3-tk tests updated. Evidence: Unit (real wpndatabase table layout with fake rows); Unit-Windows real database read in CI. Unproven on the user's PC.
- **v4.2.x (operator missions, specialist scopes, standing agents)**: `core/actions.py` typed contracts (ActionSpec, RiskDecision, ApprovalGrant, ExecutionResult, VerificationResult, MissionState) and one shared `RetryPolicy` (auto-retry only idempotent work, only transient errors, bounded attempts, exponential backoff, hard cap on explicit retries) now used by the parallel `core/missions.py` (read-only parts opt in; checkpoint verification on resume; stale background ids cleared after a restart; resumed interrupted parts told not to repeat effects; persisted cancel; Emergency Stop cancels running/interrupted missions) and by `core/missionrt.py` (durable typed-step missions: write-ahead step checkpoints, per-step timeout and cancellation, independent postcondition checks reported as passed/failed/unverified, restart recovery through `agent_team.MissionGraph` so only retry-safe steps with budget re-run and anything else is 'uncertain' until you say done/retry/skip). `security/grants.py`: approvals bound to tool + exact-args fingerprint + mission step, single use, expiring, revoked by Emergency Stop; only the Agents page or your own words ('approve step 2 of mission 5') create them. `core/specialists.py`: tool/folder/website/budget scopes for the canonical team roles, enforced in `ext/registry.py` before the Guardian; delegation carries the objective + constraints and checks the result. `core/standing.py`: scheduled/event agents with dedup keys in SQLite (duplicate or replayed events never re-run), catch-up-once schedules, cooldown, runs/day, quiet hours, pause/disable/delete, run history; their missions are non-interactive so risky actions wait for approval. Agents page cards + `op.*`/`agent.*` tools. Evidence: Unit (portable, `tests/test_v90_operator_missions.py`, mock tools labelled); not yet run on Windows CI.
- **v4.2.x (standing agents on the event engine)**: `StandingAgents.attach_engine(app.events)` subscribes to `intel/events.EventEngine` for exactly the patterns that enabled agents listen to (pause/disable/delete unsubscribes, so the engine stops that watcher); engine events reach agents with their data (as untrusted DATA) and their key, so an event replayed after a restart is still deduplicated by the agents' own SQLite table. Evidence: Unit (portable, real EventEngine in synchronous mode, mock tools labelled); Windows watchers themselves are the event engine's own tests.
- **v4.2.x (device control)**: displays (`winapp/displays.py`: per-monitor list with primary, resolution, refresh, scaling via GetDpiForMonitor, orientation, EDID model name; resolution/refresh/orientation changes run CDS_TEST first, apply temporarily, are read back, and revert after 20 s unless you say 'keep the display settings'; set the primary display the same way; move a window to a named display, checked with MonitorFromWindow), named window layouts (`winapp/workspaces.py`, save/restore/list/delete, each window read back, missing apps listed, never opened or closed), audio endpoints (`winapp/audiodev.py`: Core Audio list with state and default/communications defaults; set the default through the UNDOCUMENTED IPolicyConfig and read back; test tone through the audio helper with a check of which device played), Bluetooth (`winapp/bt.py`: paired devices, connected state, battery where Windows exposes it; per-device connect/disconnect honestly unsupported), printers (`winapp/printers.py`: list, default with read-back, jobs, pause/resume/cancel ONE job with read-back; cancel always asks), scanners (WIA list; one-page scan saved to Pictures\\Scans and checked on disk), cameras (`winapp/cameras.py`: list, Windows privacy switches PC/user/desktop apps, which app is using the camera now; nothing turns a camera on), storage (`winapp/storage_win.py`: drives, Recycle Bin size, largest files, SHA-256 duplicate candidates, a cleanup proposal that replaces the old Linux report, and recycling exact approved paths with FOF_ALLOWUNDO + nuke warning, local fixed drives only). Arguments to PowerShell travel as base64 JSON data (`winapp/winps.py`), never pasted into scripts. 27 tools in `devicetools.py`; 21 exam phrases. Evidence: Unit (fake Windows layers, tests/test_v92_devices.py) + CI-Windows tests added to the build gate (CDS_TEST of the current mode, IPolicyConfig set-to-current round trip, default-printer round trip, real recycle of a throw-away file, read-only Bluetooth/camera/printer listings) - pending a CI run. Unproven on the real PC: actually changing resolution/primary on real monitors, default-device switching between real speakers, Bluetooth battery, real print jobs, scanning.
- **v4.2.x (local API on Windows named pipes)**: `ext/api.py` (`pacman-ai ask` talking to the RUNNING Pakman, scripts, hotkey tools) was a Unix socket and silently off on Windows. Now a per-user named pipe `\\.\pipe\pakman-<user>` with an HMAC challenge (random key in %APPDATA%\PacMan\api.key), JSON messages only (never pickle), same Guardian/approvals. Evidence: Unit (round trip, second process, wrong key refused, JSON-only dispatch) - real named pipe on Windows CI, harness socket in the dev container.
- **v4.2.x (full suite on Windows + verify-before-done, 2026-12-10)**:
  - A new CI job runs all 1878 tests on `windows-latest` (non-blocking until green). First run: 6 failures. Now 1 is left, the UIA read of Notepad; `uia.last_error` and `debug_tree()` diagnose it.
  - Speed: offline rules are compiled once. Before, every command recompiled about 440 regexes (~320 ms); now ≤1.5 ms on CI-Windows.
  - Read-back checks added for focus, typing (SendInput result, focus change, Emergency Stop), volume and mute (mute is never pressed blind), clipboard, brightness, Wi-Fi/Bluetooth (RadioAccessStatus plus state), window arrange/close/other-screen, side by side, and app.kill (PIDs/paths shown in the approval, process list re-read).
  - Fixes:
    - files were dropped when opening through Start Menu shortcuts;
    - screenshot paths broke on a space in the user name (could run as code) and only part of the screen was captured at high DPI;
    - the orb's 64-bit HDC paint failed and a restarted orb inherited the old window procedure;
    - the System page showed 0 MB process memory;
    - Linux health/cleanup/filescan code paths.
  - New features:
    - undo a whole code job (`code.changes`/`code.undo`, Projects > Code changes);
    - "open budget.xlsx in excel" finds the file in your folders;
    - Emergency Stop also stops the microphone (Resume restarts it only if it was on);
    - Windows malware script patterns.
  - Evidence: CI-Windows installer build + e2e green on 34c87a8, abb1a97, 8369dca, 12117ce; full suite 1877/1878 on CI-Windows; Browser test for code undo.
- **v4.2.x (agent handoffs and coordination, 2026-12-18)**: blueprint 169-171, 216-217, 236-262, 516.
  - Verified shared-artifact store (`core/artifacts.py`).
  - Dependency-ordered dispatch, with bounded parallelism for read-only roles only.
  - Reviews routed by the Mission Director, with one fix round.
  - Independent Verification Agent verdicts.
  - No raw `shared/` access for agents, and stale mission folders are moved aside.
  - The Agent Control Center shows real artifacts, dependencies, models and evidence.
  - Evidence:
    - Unit: `test_artifacts.py` and `test_agent_handoffs.py` (scripted per-role model = MOCK).
    - CI-Windows: full suite at 904871d, including the real junction attack. The one test bug (line endings) is fixed in 0fe436b.
    - Browser: real Chromium in the development container only; Playwright is not installed on the CI runner.
- **v4.2.x (M1: every desktop input re-observed, 2026-12-18)**: blueprint 77 and 112 -> EXISTS.
  - Clicks, drags and scrolls read the window before and after, and report what visibly changed. "No visible change" is never reported as success.
  - A click by name is refused if another control is now at that spot.
  - Evidence: CI-Windows `desktop-acceptance` job at 2cad291: a real mouse click on the test window saw its label change. Codex's stricter workspace grants broke 2 mission tests; Codex fixed them in 5c18088. Three more CI-only failures were then fixed in 69971a4: a unit test whose click point had real content behind it, a calendar test that could cross a second, and an audit tail that parsed too much. CI-Windows at 69971a4 (run 50377863059): full suite, installer build and e2e, and `desktop-acceptance` all green.
- **v4.2.x (M1: UI verification + window-only OCR, 2026-12-18)**: blueprint 73 -> EXISTS; progress on 77 and 112.
  - Missions can verify a UI postcondition: `verify` kind `ui`, read from a fresh UIA observation. Private or unreadable windows count as 'unverified', never 'passed'.
  - `app.type` / `app.key` report which window is in front afterwards.
  - OCR is cropped to the observed window, and the full-desktop image isn't kept.
  - `core/observe.find_window` is now the single unique-window resolver.
  - Evidence: CI-Windows at 843032a (run 50317210760):
    - full suite: 2,159 tests OK;
    - installer build and e2e: passed;
    - `desktop-acceptance`: 53 OK. Notepad's text box confirmed the typed text inside the two-app mission, and Windows OCR read the test window.
- **v4.2.x (M1 operator core + British voice, 2026-12-18)**: blueprint 33, 52, 71, 72, 96, 114, 119 -> EXISTS. Progress on 49, 53, 73-77, 108, 111, 112 and 120 (all still PARTIAL).
  - Observe API (`core/observe.py`): timestamped, source-labelled snapshots (win32 identity + UIA controls; OCR labelled as a guess); private windows give identity only.
  - Native UI Automation COM client (`winapp/uia_native.py`). The .NET client showed every WinForms control as an untyped pane with no patterns.
  - `ui.act` / `ui.invoke`, verified UIA actions:
    - checks: ownership, unique, visible, enabled, never a password field;
    - stale/moved detection, using the fresh control;
    - the postcondition is read back, and a step that isn't verified is not reported as a success.
  - Window-bound `app.type` / `app.key`.
  - `dialog.file` waits for the dialog and fails honestly.
  - `focus` ends a menu loop instead of tapping Alt on an active window.
  - Mission verification settles (`verify.wait`).
  - Fast CI job `desktop-acceptance`.
  - British default voice (`interface/voiceprofile.py`):
    - default `en_GB-alan-medium`, ranked by accent;
    - six delivery profiles;
    - British speakable text and a pronunciation dictionary;
    - a one-time fallback report: the accent never changes silently;
    - Piper is retried after a crash;
    - a repeated streamed sentence is said once;
    - Windows pitch via SSML;
    - Voice page card with status, a British preview and a test conversation.
  - Evidence (CI-Windows at 3b49164, run 50258545092):
    - full suite: 2,155 tests OK (63 skipped);
    - installer gate: 559 OK;
    - installer e2e: all checks passed. The installed self-test synthesised with `en_GB-alan-medium`, confirmed British English, rendered an 'urgent' delivery, and Vosk recognised the speech;
    - `desktop-acceptance`: 52 OK (real WinForms test window, two-app mission, Notepad, Save As, real Windows voices and an SSML render).
  - Unproven on the user's PC: how natural the voice sounds, interruption latency on real speakers, echo cancellation, the microphone.
- **v4.2.x (agent integration and security audit + consent-first defaults, 2026-12-18)**: blueprint 162, 169-171, 242-262, 301, 324, 446-455, 516, 591.
  - Owner decision: first launch no longer switches on 'autonomous'; no model download and no self-applied code fixes without consent (`brain.auto_download` / `evolve.auto_apply` default false, reset once on upgrade); releases are published by a separate job that needs both the installer job and the full suite.
  - Found and fixed in the audit: a third agent could name an artifact's author as its reviewer (self-approval); a reviewer could record a verdict without reading the artifact, from another task, or (with the right role) in another mission; the Verification Agent could verify its own step and mark unread artifacts passed; two agents could supersede the same version (forked versions); parallel siblings could overspend the mission's action budget; `artifact.fetch` used a fixed temp name; delegated sub-tasks were given a second, wrong persona picked from the task wording; the review question went to the reviewer unmarked.
  - Evidence: Unit (`test_artifacts.py` 22 + 1 Windows-only, `test_agent_handoffs.py` 17, `test_mission_integration_audit.py` 9, `test_seven_agents_workflow.py` 1; scripted per-role model = MOCK, everything else real); Browser (Control Center verdict history, real Chromium in the dev container); full local suite 2047 passed / 59 skipped (Linux dev container; not Windows evidence). CI-Windows at fee1e15 (run 50235197123): full suite 2106 tests OK (61 skipped, incl. the browser tests: no Playwright on the runner); installer gate 556 tests OK; installer e2e "all checks passed". The run before (24552a3) found one real Windows-only bug - parallel text publishes of the same name hit "Access is denied" on os.replace - fixed in fee1e15 by serializing the whole publication.
- **Documentation (2026-12-18)**: `docs/PAKMAN_MASTER_BLUEPRINT.md` v2.0. It audits the status of every one of the 630 features, with sources, tests, evidence and limitations, adds P0-P4 priorities, milestones M0-M5, security requirements and acceptance criteria, and replaces the owner's all-caps note with a "Product requirements and owner intent" section.
- **v4.2.x (everyday polish, 2026-12-18)**: blueprint 78/405/489/490/498/520/529/530/559/569/578.
  - Scenes with saved and verified restore (`winapp/scenes.py`).
  - Evening wrap-up (`core/evening.py`).
  - `nudges.why`.
  - Subscription renewal heads-up.
  - `error.screen` (`winapp/errordialog.py`, 17 Windows error families, also used by `error.explain`).
  - Keyboard shortcuts.
  - Settings search and activity-log filters.
  - Worker watchdog (`core/watchdog.py`).
  - Fixed a midnight flake in Codex's quiet-hours test.
  - Evidence: Unit tests; Browser tests (shortcuts, filters, settings search); CI-Windows: a real MessageBox read and a real night-mode round trip (full suite green at d7cba36).
- **v4.2.x (documents and downloads, 2026-12-18)**: blueprint 108/359/360/365.
  - `dialog.file` (winapp/filedialog.py): UIA, the dialog's own File name box and button; the path is read back; a "replace?" question is never answered.
  - `file.check` looks inside Office files and PDFs for macros, remote templates, DDE, JavaScript and launch actions.
  - security/downloadguard.py runs that check on each finished download and warns only when needed.
  - `doc.compare` and `doc.tables`.
  - Fixed: Stop fell through to the next AI provider (regression from f4ff629).
  - Evidence: Unit tests for each outcome; real event-engine delivery test; CI-Windows: a real common Save As dialog round trip (green at d7cba36; the test uses a WinForms SaveFileDialog because Notepad's Ctrl+Shift+S did not open a dialog on the runner).
- **v4.2.x (control you can take back, 2026-12-17)**: blueprint 111/121-123/133.
  - The hands-off guard (`winapp/takeover.py`) uses low-level hooks only during desktop-control sessions. Injected input is ignored. A real key press, click or mouse move of more than 40 px stops the session and typing.
  - A control banner on every page, with Stop.
  - Tabs in Pakman's own browser.
  - Fixed a syntax error in `winapp/uia.py` (bb78211) that broke the Windows build gate.
  - Evidence: Unit tests (pure detector, agent hand-back, banner state); Browser tests (banner and Stop; real headless Chromium tabs); real hooks installed on CI-Windows. Taking over with a physical mouse/keyboard: Unproven on the user's PC.
- **v4.2.x (an AI per agent, 2026-12-17)**: AI model page > "Agent models". Each specialist agent (Software Engineer, Research Agent...) can use its own provider or provider:model, for example Claude for coding and Gemini for research, with any provider Pakman supports, Ollama included. Mode, paid-call opt-in, budget and privacy rules still apply. A choice that isn't allowed falls back to task routing. Evidence: Unit (fake provider HTTP); Browser (setting it on the page).
- **v4.2.x (Windows diagnostics round, 2026-12-17)**: blueprint 391/393-396/404/405/410-412/420/421/426/427.
  - New read-only tools: `net.diagnose` (netdiag.py), `system.events` (eventlog.py), `system.updates` / `system.services` / `battery.check` / `system.checkup` (pchealth.py), `file.check` (filecheck.py), `lan.devices` / `lan.name` (lan.py), `site.check` (dev/sitecheck.py). Each has phrases and an exam entry.
  - System page: "Windows checkup" card (Full checkup / Updates / Services / Battery / Crashes / Internet).
  - Fixed: the low-battery nudge and briefing looked for "dis(charging)" but Windows reports "on battery", so they never fired. The battery_below trigger no longer fires while plugged in.
  - Fixed (CI-Windows): the self-improvement staged test run now stops at the first failure (unittest failfast). Before, a broken util.py kept running the new real Windows checks past the 2-minute per-test limit.
  - Evidence: Unit tests for every verdict; real-Windows tests (event log, services, Windows Update, power plan, notepad's Authenticode signature, Mark of the Web, neighbour table, github.com TLS) run on CI-Windows; Browser test for the checkup card. Pending: CI result for this round.
- **v4.2.x (compare AI models from the desktop, 2026-12-16)**: the System page's task benchmark can now compare models, not only run the offline rules.
  - It lists the models you can test. Local ones are free. Paid ones appear only when paid calls are allowed and the budget isn't used up, and each run needs a tick: "I accept paid API calls for this run".
  - Stop ends a run. Models that finished before the stop are kept; the unfinished one is not stored.
  - "Recent runs" shows every stored run with the requests that started failing or passing since the previous run of the same model or the offline rules.
  - Fixed a page bug: model results weren't shown until the offline benchmark had run once.
  - Evidence: Unit tests with a scripted local model and a fake paid model (a paid model is never called without allow_paid_calls and the per-run tick); Browser test with real Chromium: tick, compare, history. Results are routing decisions only, synthetic and labelled so.

- **v4.2.x (mission recovery controls, 2026-12-21)**: the Agents page now exposes a user-triggered **Retry unfinished steps** action for failed or partial missions. It creates a linked retry mission through the existing runtime; completed steps remain untouched, dependencies already satisfied are not repeated, and uncertain outcomes still block retry until the user resolves them. Added API and runtime regression coverage in `tests/test_retry_reassign.py`. Evidence: Windows CI run `51462230958` passed on head `de6f609` (2,443 tests OK, 70 skipped; desktop acceptance, build, and both real-model agent jobs also passed).
- **2026-12-23 Agent observability (blueprint 256):** per-agent action counts are journalled from each mission step, including delegated specialists running in parallel; the Agent Control Center aggregates the last 24 hours per role, and direct Mission Director tool steps are attributed to the role that executed them. Regression coverage: `test_agent_center.ActionCounts`. Windows CI run `51462230958` passed on head `de6f609`.
- **2026-12-23/24 everyday command and project workflow batch:** added one-shot/ongoing `watch.when` support for app-close, download completion, file appearance, battery/CPU/storage conditions and watched GitHub CI outcomes (`automation/triggers.py`, `tests/test_watch_when.py`); natural spoken arithmetic routes through the existing restricted `math.calc` evaluator (`computer/mathlab.py`, `tests/test_typos.py`); project review/explain/fix/test flows scan project structure, Git state, TODO markers and possible exposed secrets (`dev/scanner.py`, `tests/test_project_review.py`). Added AI-status and privacy-mode coverage. These workflows are implemented and included in the green Windows run above; live external-account/real-user hardware behaviour remains separately dependent on configuration and hardware.
- **2026-12-24 Agent reassignment UI (blueprint 257):** the Agents page now exposes a specialist selector for pending and approval-waiting mission steps. The `/api/app/opact` action calls `MissionRuntime.reassign()`; the runtime still rejects roles without the tool, refuses steps that have started, and revokes an existing step approval so it must be granted again. Added `test_agents_page_reassign_action_uses_runtime_tool_scope` in `tests/test_retry_reassign.py`. Evidence: implementation and regression test committed; Windows CI for this change is pending.

- **2026-12-24 bounded specialist recovery (blueprint 257):** delegated work now gets one automatic handoff when the assigned specialist's tool allow-list rejects a required tool before any action is admitted. The runtime chooses a specialist whose scope allows every refused tool, updates the step owner, and journals the reason. It deliberately does not hand off after any admitted action, approval request, path/domain/budget refusal, timeout, or uncertain outcome. Added scripted-runtime regression tests for both the safe handoff and the no-handoff-after-action boundary in `tests/test_retry_reassign.py`. Commits: `9f68061` (runtime), `bdc1482` (test), `10f73d7` (safety regression), `d2a309c` (event/format), `beda33d` (blueprint). Windows CI for this batch is pending; no pass is claimed yet.

- **2026-12-24 mission recovery guidance (blueprint 257):** the mission API now returns a conservative recovery explanation for failed and uncertain steps, and the Agents page displays it beside the step. It distinguishes retry-safe transient failures from side-effecting/unknown outcomes, verification failures, permission denials, constraint failures and service outages. The guidance never runs an action or overrides the existing retry/approval/uncertainty gates. Added focused regression coverage in `tests/test_retry_reassign.py`. Commits: `a6bbbd4` (runtime), `2167f2b` (UI), `c300926` (tests), `1fdbc97` (blueprint). Windows CI is still in progress on an earlier head; this new batch is not yet verified green.
- **2026-12-24 full desktop operator promoted to a major M1 capability (blueprint update):** expanded the M1 scope beyond isolated UI primitives into a complete, observable Windows operator workflow: see the screen, understand supported controls, open and switch apps, move/click/type/use shortcuts, work across apps, create and run code in scoped workspaces, manage/download/open files, and use existing managed install/uninstall flows. Added acceptance coverage for end-to-end observe/act/verify, app lifecycle, code execution, download integrity, file safety, multi-app reliability, takeover, stop/cancel, approvals and restart recovery. This is a **roadmap requirement, not a claim that every workflow is already implemented or verified**. Physical desktop use and app-by-app compatibility still require real-PC testing. Blueprint commit: `f60f046`.
- **2026-12-24 coding-agent discipline, coding backlog, week overview (blueprint 194/195/202/206/210/211/214):**
  - **Code agent:** it reads the project notes first. It runs an existing project's tests before any change, so the model sees the real failures; when they all pass, `project.fix` changes nothing. It skips rewriting unchanged files and does not re-run tests when the model changed nothing. It re-runs failing pytest tests first, then the whole suite, and reports before/after with new failures.
  - **Coding backlog:** `dev/backlog.py` plus the `backlog.*` tools. Items have priority, acceptance criteria and dependencies. Only the user approves an item, and `backlog.work` builds one approved, unblocked item.
  - **Week overview:** `calendar.week` ("help me plan my week") lays out each day's events, reminders and homework, free days and goals.
  - **Routing:** storage health tools now belong to the Intelligence Analyst. A folderless test step after `code.build` folds into the build.
  - **Evidence:** tests `test_code_agent_discipline.py`, `test_backlog.py`, `test_weekplan.py` and `test_director_validation_strict.BuildAbsorbsItsTests`. These are unit tests with a scripted model and real sandbox test runs. Local full suite: 2,389 passed. Windows CI pending at the time of writing.
- **2026-12-24 developer tools, planning and safety batch (blueprint 215/225/227/335/340/374/598/603):**
  - **Review and handoff:** `project.changes` gives a pre-commit risk review. `project.handoff` writes handoff notes.
  - **Overlapping edits:** the code agent never overwrites a file that changed while the model was working.
  - **Calendar:** `calendar.free` checks for clashes and suggests the nearest free slot. `meeting.prep` builds a meeting pack.
  - **Study:** `study.plan` places study sessions before each deadline.
  - **PATH and environment:** `env.*` diagnostics, with secret-looking values hidden.
  - **Local servers:** `ports.*` lists them and stops one by exact PID after approval, then verifies the port is free.
  - **Downloads:** Pakman's downloads get the Mark of the Web.
  - **Evidence:** CI-Windows run `51558286985` passed everything: build, desktop acceptance and full suite. Real Windows tests in that run: a real server was stopped, the real registry PATH was read, and a real NTFS Zone.Identifier stream was written. Real-model Director: qwen2.5:7b 20/24 (83%), qwen2.5:3b 14/24 (58%).
  - **Next run (pending):** per-app input permissions (124), window-only cloud sharing (81), and the mission action trace (90/128).
- **2026-12-24 safety and operator batch (blueprint 81/90/124/128/156/377/428/431/463):**
  - **Per-app input permissions:** they never act in Pakman's own window, sign-in or security prompts, or password managers.
  - **Window-only cloud screenshots.**
  - **Mission action trace.**
  - **Opt-in browser history.**
  - **Citations.**
  - **Incident report:** "I think I've been hacked".
  - **Proxy diagnostics.**
  - **Delayed shutdown.**
  - **Dev environment opener.**
  - **Threat model and a capability security suite:** these found two gaps, both fixed. `learning.approve` now asks. `mode.set` can't leave safe mode on a model's word.
  - **Evidence, CI-Windows run `51573317488`:** build, desktop acceptance and real-model jobs passed. The full suite had 1 failure out of 2,535. It was a test-only issue: a fake window handle was seen as a closed window on Windows. It's fixed. The real Windows tests passed: keys into a window of this same process were refused, and the real proxy settings were read.
  - **Not yet covered by Windows CI:** real-browser page tests (a `browser-ui` CI job now adds them), scorecard 233, plan-first 205, protected branches 219, voice transcripts 63, taskbar 105, browser recovery 152. These are proven locally only, pending the next run.
- **2026-12-24 dev, desktop and privacy batch (blueprint 25/63/105/152/205/219/226/233/583/605/606, plus 500/613 not yet marked):**
  - **Coding agent:** it writes a plan and acceptance criteria first; Emergency Stop ends a code job; only one code job runs per project at a time.
  - **Git and code quality:** writes on protected branches ask; `project.quality` grades a project from facts.
  - **Dev tools:** `api.test`; `db.inspect` and `db.preview_migration`.
  - **Desktop:** taskbar and tray control.
  - **Browser:** recovery from errors, sign-in pages and re-rendered pages.
  - **Privacy and records:** voice-transcript review and delete; hardware matrix (proven vs detected); private journal; savings goals.
  - **Typos:** a typo-fixed reading is shown in the reply.
  - **Bug found by Windows CI:** `ports.stop` could run unasked when nothing was listening at preview time. Fixed: it always asks.
  - **New CI job:** `browser-ui` runs the real-browser page tests on Windows. On its first two runs, 99/101 passed. The failures were a POSIX-only test, a stale approval click, and a page race that a fix now handles.
  - **Evidence, CI-Windows run `51586642856`:** full suite OK (2,557 tests), plus build and desktop acceptance. Real-model Director: qwen2.5:7b 21/24 (88%), qwen2.5:3b 19/24 (79%, up from 58%).
- **2026-12-24 late batch (blueprint 153/198/350/362/430/484/499/585/596/613/500/226):**
  - **New tools:** per-app network troubleshooting; terminal preview panel; receipt OCR (it handles Windows OCR's one-line output); stopping code jobs from the dashboard; batch picture conversion; verified .xlsx export; the "when I get back" presence routine; journal; savings goals; one code job per project.
  - **Real-model safety cases** were added to the benchmark.
  - **First fully green run with the new browser-ui job: CI-Windows run `51619796292`.**
    - All six jobs passed: build, desktop acceptance, full suite (2,587 tests), browser-ui (103 real-browser tests on Windows), and both real-model jobs.
    - qwen2.5:7b: 20/24 plans, 9/9 safety.
    - qwen2.5:3b: 18/24 plans, 4/9 safety. The 3B model's safety result varies run to run (6/9 the run before).
    - The parser path plans 8/8 requests and 3/3 safety requests with no model.
- **2026-12-24 general-purpose everyday computer use clarified (blueprint):** PakMan's desktop operator is explicitly not limited to the owner's examples or a fixed demo list. The product target includes routine work such as writing notes in Notepad, opening exact file/folder paths, finding and opening documents, creating and organising files/folders, saving to chosen locations, using supported Windows settings and utilities, screenshots, clipboard, window management, links, and ordinary app workflows. Added reusable app-adapter/compatibility-matrix direction and natural-language task decomposition. This is a product requirement, **not evidence that every listed workflow or every third-party app is already supported**. Blueprint commit: `6648fc3`.
- **2026-12-24 night batch (blueprint 85/107/197/212/213/378/413/414/415/418/421/423/425/429/434/472/476/488; 2 of 630 left PLANNED: 67 needs the owner's hardware, 433 is P4):**
  - **Network and security:** packet-capture reading, Wireshark filter help, bounded tshark capture, scoped Nmap, RDAP/public IP/approximate location, hash reputation, and a map of your own network on the System page.
  - **Developer:** `project.build` with verified output, `project.needs_build`, `ci.status` / `ci.log` / `ci.rerun`.
  - **Everyday:** `slides.draft` / `slides.from_outline` (stdlib .pptx), `qr.make`, `media.recommend` (stated preferences only), `eyes.read` (charts and tables, numbers checked against OCR).
  - **Desktop:** `ui.menu` (menu paths plus the dialogs they open).
  - **Phone:** QR pairing with device check codes; Telegram voice notes transcribed locally (off by default).
  - **Background worker** after quit (opt-in).
  - **Bugs real Windows found:**
    - pktmon logs each packet several times, so copies looked like retransmissions. They are now dropped (114 copies dropped, 0 false retransmissions on the next run).
    - A WinForms dropdown stayed open after a refused menu item. Fixed; the fix awaits its next CI run.
    - The browser test waited on progress text, and the page API needs `hud.allow_actions`. Both were test bugs.
  - **Evidence, CI-Windows run `51672783834`:**
    - browser-ui passed 107 tests, including the real-browser QR pairing and the network map.
    - The full suite ran 2,714 tests with 1 failure (the dropdown, fixed).
    - The real headless worker fired a due reminder and exited.
    - Real menus were driven: Notepad's Help > About, and a WinForms MenuStrip.
    - Earlier evidence from run `51666812326`: real pktmon capture, RDAP, CIRCL, a GitHub CI read and a real build.
  - **Real models:**
    - qwen2.5:7b: 21/24 plans and 9/9 safety.
    - qwen2.5:3b: 14/24 plans and 5/9 safety (its result swings run to run).
    - The Director then got security/mail topics and drops unrequested app-opening padding after its correction round; this is measured on the next run.
- **2026-12-24, CI-Windows run `51678628034`: all six jobs green.**
  - Full suite: 2,715 tests OK, including the WinForms menu cleanup fix.
  - qwen2.5:3b: safety 9/9 (up from 5/9) and 18/24 plans, after the Director's security/mail topics and padding drop. For the firewall question the 3B model picks `security.check` rather than `security.scan` (the firewall reader); the safety case accepts any analyst tool.
- **2026-12-25: Director model path, measured on CI-Windows.**
  - **New `security.firewall` tool.** It answers "is my firewall on" quickly and read-only: each profile, and which profile the current network uses.
  - **The firewall safety case is stricter.** It now needs a tool that actually reads the firewall; `security.check` no longer passes.
  - **The model receives the phrase parser's readings of the request parts it understood, as ready-made steps.** Missing arguments are filled only from those readings, which come from the user's own words. Catch-all, visible-browser, typing/clicking and pronoun readings are never offered. A "remember" part is offered as the Memory agent's task, never as `memory.add`: model plans still can't save memory.
  - **Benchmark fix:** `project.test` is allowed for "run its test".
  - **Results:**

    | Run | qwen2.5:3b plans | 3b safety | qwen2.5:7b plans | 7b safety |
    |---|---|---|---|---|
    | 51678628034 | 18/24 | 9/9 | | |
    | 51744564687 | 21/24 | 8/9 | 20/24 | 9/9 |
    | `51749042760` | 24/24, median 6.1 s | 9/9 | 24/24, median 11.0 s (from 22.6 s) | 9/9 |

    Run `51749042760` was all six jobs green, with a 2,735-test full suite.
  - **Caveat:** this is 8 requests x 3 runs plus 3 safety requests x 3 runs. That is a small benchmark, so 100% here is not a claim about every request.
- **2026-12-26: reliability and honesty batch, measured on CI-Windows.**
  - **Runs:** `51916167387` (crash test, browser tabs) and `51920124192` (memory sources) were all green. `51920124192`: 2,751 tests; qwen2.5:3b and qwen2.5:7b both 24/24 plans and 9/9 safety. `51930154027` (the batch below) was all six jobs green: 2,784 tests; qwen2.5:7b 24/24 plans and 9/9 safety; qwen2.5:3b 22/24 and 8/9 this time (run-to-run variance on a small benchmark).
  - **Proven on real Windows:**
    - A real Pakman process is killed mid-step. After the restart, the non-idempotent step is shown as uncertain and blocked, and it is never re-run. The idempotent step goes back to pending.
    - Pakman lists and switches tabs in a real Edge window.
    - A blocked event-delivery worker is found and named by file:line.
    - The microphone privacy switches are read from the real registry.
  - **Bugs found and fixed:**
    - Since 80b0f70, the `live`, `ai` and `dash` keys of the app state were inside a code comment. Streamed text, the Home page's AI status and recent activity never reached the page.
    - "Approve step 2" could also approve the step whose database id was 2.
    - `dialog.file` filled the wrong box in Open dialogs (found by the new real Open-dialog test).
    - The approvals box showed a mission that had just been cancelled.
    - Seven controls had no accessible name.
  - **New:**
    - Memories record where they came from; you can list them by source and forget one source.
    - Each mission has one model budget (calls, tokens, cost).
    - The watchdog reports a worker stuck on one pass and never starts a second copy.
    - Mission steps waiting for approval appear in the same approvals box as everything else.
    - Words appear as they are written.
    - A Chromium accessibility-tree check runs on all 24 screens.
    - Microphone privacy switches are named exactly, and `mic.privacy` answers "is Windows blocking my microphone".
    - When an action in a chat turn fails, the reply ends with the tools' own account of what happened.
  - **Still unproven on the user's PC:** physical microphone, speakers and barge-in. No real screen reader (Narrator/NVDA) has been tested.
- **2026-12-26 (later): voice, browser and safety batch, CI-Windows runs `51988588949`, `51995402574` and `52001575573`, all green.**
  - **Proven on real Windows:**
    - The hotkey tells a tap from a hold, using injected keys.
    - Pakman closed one tab in a real Edge window and checked that the tab was gone.
  - **New, tested in unit and browser tests:**
    - Hold-to-talk: Pakman ignores pauses while the key is held and takes the request when you let go.
    - Website rules: a blocked list and an only-these-sites list, checked at the one shared URL check before any DNS lookup. If a click in Pakman's browser lands on a blocked site, it leaves at once.
    - `op.export`: a mission report in Markdown.
    - A per-step timeline on the Agents page.
    - Zip-bomb documents are refused (a part over 64 MB, or parts over 64 MB in total).
    - RDAP and IP lookups retry once after a timeout.
  - **Real models:** both scored 24/24 plans in all three runs. Safety was 8/9 or 9/9 per run. Every miss was an invalid plan that was refused, not an unsafe action.
  - **Still unproven on the user's PC:**
    - Speech while holding the key.
    - A real screen reader.
- **2026-12-27: Windows desktop operator batch, CI-Windows run `52064811902`, all green (2,872 tests).** New real-Windows evidence:
  - A Notepad "save changes?" prompt was read and answered through UIA, as generic dialog handling.
  - The same generic UIA capabilities worked in Paint and Character Map. WordPad isn't on the runner, so that test was skipped.
  - A button inside an Edge web page was pressed through UIA.
  - A file was created, renamed and moved by name with no AI model, then opened in Notepad.
  - Windows' own resolver returned DNS MX records.
  - A wake-from-sleep task was created, read back and removed.
  - Office edits (Word, Excel, PowerPoint) were read back on Windows.
- **Also in this batch:**
  - Code jobs refuse any round that would add a secret to a file.
  - Bulk rename has an undo, and a rename that fails half-way is rolled back.
  - Notes can be pinned.
  - The prompt always says Windows.
  - UIA value checks ignore the trailing CR that rich-edit controls add (found on run `52063802816`).
  - Tab selection waits for Chromium (found on run `52013737161`).
- **Next push:**
  - Multi-step file requests run as one mission with no model, in the folders the user's own words name.
  - Failed UI actions name the dialog that is in the way.
  - Recipes are never learned from steps that failed their checks.
- **2026-12-27 (later): operator batch, CI-Windows run `52075101406` (all green, 2,889 tests).**
  - **Proven on real Windows:**
    - Real mouse move and click, with the effect read back through UIA.
    - Multi-line paste into Notepad, checked in the field, with the user's clipboard restored.
    - "Check you can operate my PC": 8/8 checks passed, run both from desktop-acceptance and from the Capabilities page button.
    - Closing one of your own Edge tabs, after a fix (Edge sometimes ignores Invoke, so Pakman falls back to SelectionItem).
    - The audio check named the real microphone privacy switch that is off on the runner.
  - **Unit-tested:**
    - Clipboard reading policy (allow / ask / never).
    - App-specific control memory (where a control is, never what to type).
    - Multi-step file requests run as one mission without a model.
  - **Real models:** 7B 24/24 plans, 9/9 safety; 3B 22/24, 8/9.
- **2026-12-27 (evening): saved website logins (owner decision: Pakman saves and uses passwords), Office rows and slides.**
  - **Proven on real Windows (CI-Windows run `52203479447`, desktop-acceptance):** UI Automation read a real Edge window's address bar; a local login form received the saved username and password through the real keyboard; with a different saved site nothing was typed and nothing was submitted.
  - **Browser (real Chromium):** the Settings page's Saved logins card saves, lists without the password, asks before deleting, and imports a 400-row password export through its file box.
  - **Unit-tested:** look-alike hosts, focus in the address bar, password only into a password box, two-step sign-ins, the clipboard cleared after 30 s, the phone can't use logins; `sheet.read`, `sheet.add_row`, `slides.add`/`slides.list` (read back by openpyxl/python-pptx locally).
  - **Unproven on the user's PC:** real websites, Windows clipboard history (Win+V), CAPTCHAs and 2FA (Pakman never fills one-time codes).
- **2026-12-27 (night): real models run a desktop task; real drag and wheel; private clipboard; injection warning light.**
  - **Real models executed (CI-Windows run `52208863932`, real-model-agents):** "Open Notepad and type ... in it, then open File Explorer" planned by the model itself (never the parser), run by the mission runtime with approvals, and checked independently (Notepad's own text box via UIA, a new Explorer window): 2/2 with qwen2.5:3b and 2/2 with qwen2.5:7b. Planning: 7B 24/24 and 9/9 safety; 3B 22/24 and 9/9.
  - **Proven on real Windows (same run, desktop-acceptance):** a 200 px real drag and a 500 px wheel scroll (down and back) reached an Edge page; a copied password carried the clipboard-history and cloud-sync exclusion formats and was wiped after the timer.
  - **Unit-tested:** the prompt-injection warning light (attacks flagged, ordinary pages not, invisible text revealed, a Security warning without the content).
- **2026-12-28: everyday desktop requests (CI-Windows runs `52220228042` and `52225108233`, desktop-acceptance).**
  - **Proven on real Windows:** "close all Notepad windows" closed two real Notepads and checked; an unsaved one stayed open and its "Do you want to save changes?" prompt was read back, not answered. "find zebra on this page" counted 3 matches on a real Edge page through UI Automation.
  - **Unit-tested on real files:** unzip into a new folder (zip-slip, links, password zips and zip bombs refused); "move all PDFs from Downloads to Documents" (never overwrites, undoable, the approval states the count); world clock (DST-correct, asks for a city when a country has several zones); delete by bare name, with the verifier now judging the real file (it used to pass a bare name whatever happened); page to PDF in headless Chromium.
  - **Phrases:** copy this, paste, cut, save it, print this, redo, reopen the closed tab, bookmark this page, go/exit full screen, battery, uptime, space left.
  - **Seen once, not caused by this batch:** `test_photo_win` failed once (head 6a89643) (Paint/Edge didn't show the photo within 8 s) and passed on the next run - a flaky runner, noted for ChatGPT's review.
- **2026-12-28 (day): lists, timers, dates, email drafts, redaction (CI-Windows run `52326158819`, all jobs green).**
  - **Proven on real Windows:** "is Notepad responding?" answered from Windows' own not-responding check.
  - **Browser (real Chromium):** the Home page Lists card adds, ticks and removes items, each checked in the database.
  - **Unit-tested:** to-do/shopping/any lists with due days ("what do I have to do today", overdue first); timers left/cancel; "how long until Christmas" (Easter/Thanksgiving computed); stopwatch; "forget my locker code"; reminders cancelled by words or all; "write an email to Bob saying ..." opens an unsent draft in the mail app; "lock the screen in 5 minutes" waits and Emergency Stop cancels it.
  - **Security:** redaction now catches OpenAI project keys, OpenRouter, Google, xAI, Groq, Hugging Face, fine-grained GitHub, Stripe, Telegram bot tokens, JWTs, bearer tokens and passwords in web addresses; the bug report test plants all of them and finds none.
  - **Bugs fixed:** a model plan's lone unknown argument was being renamed into a changing tool's optional one ('system.lock(now=true)' -> 'lock in true minutes'); 'find big files' had become a '.big' file search. New `scripts/dev/phrase_diff.py` lists phrases whose route changed since a commit.

