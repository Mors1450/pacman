# Pakman: architecture assessment, roadmap, changelog and limitations

Evidence levels used below (nothing is called "working" without one):
- **CI-Windows**: exercised by the build on a real Windows machine (install, launch, self-test, upgrade, uninstall, full unit suite).
- **Unit**: covered by automated tests, but with test doubles for hardware or the network.
- **Unproven on your PC**: needs your microphone, speakers, GPU, or a real model to verify. Use Health > "Jarvis exam" and "Copy diagnostics".

## Architecture (what exists)
| Layer | Where | Status |
|---|---|---|
| Central brain: orchestrator, context builder, router, planner, missions, background tasks | `core/`, `intel/` | Unit. Weak point: a small local model picks tools unreliably. Mitigations added: parser hints, retry-and-verify, never-silent fallback, daily self-exam with lessons |
| Tools (about 390): files, apps, web, research, code, school, notes, mail, system, security | `tools.py`, `computer/`, `dev/` | Unit; "Test every ability" runs the safe ones on your PC |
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
- Echo cancellation, mic auto-gain, voice doctor, find-my-mic, quiet mode, dictation.
- Quieter security alerts, Windows masquerade detection, grouped scan results.
- Memory tab (view/edit/forget), abilities list, tool test grid, Jarvis exam, daily self-exam.
- Attachments (images, PDF, Word, text), Windows built-in OCR, copy buttons, chat search/save.
- Many requests at once; chit-chat is not a task; no more silent or promise-only replies.
- Crash recovery, startup repair, GPU-use health check, one-click "Fix everything".
- Installer stops running Pakman processes before upgrading.
- New tools: Do Not Disturb, bulk rename, screen recording (needs ffmpeg), package tracking, project setup, birthdays, web login (vault, always asks), website builder, screen-error fixer.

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
