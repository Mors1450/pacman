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

- **The Windows installer gate runs a fixed subset of test files (27 at 2026-12-18, listed in `windows/build.ps1`)** (`windows/build.ps1`). A new parallel CI job, `full-suite`, runs *every* test file on `windows-latest` (non-blocking for now, results in the job summary + `full-suite-windows` artifact). Please look at its failures before adding features; once it is green, make it blocking.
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

## Shared plan: `docs/PAKMAN_MASTER_BLUEPRINT.md`

The user asked both contributors to follow the master blueprint: 630 numbered features, the 18 non-negotiable product rules, and the phase order.
- Phase 0 comes first: a green and *blocking* full Windows suite, voice on real devices, installer/upgrade/data preservation, and background queue hardening.
- When a feature moves from [PLANNED] to [PARTIAL]/[EXISTS], say so in your commit or changelog line with the evidence label.
- The user's note at the top asks for broad access (business, purchases, email, websites). Pakman may prepare and perform that work, but rules 7-8 still hold: sending, publishing, purchases and money movement get a clear per-action confirmation.

## Review of Codex's 2026-12-10..14 work (by Claude Code, 2026-12-16)

Overall, these are careful, well-tested changes, and the Windows full suite was green at a82e8b9:
- approval resolution is atomic, with timeout and Stop races closed;
- voice playback generation tokens stop stale speech;
- workspaces reject junctions;
- background jobs are durable and never replay running work.

Fixed in this round:
1. **Task trust auto-approved outward actions.** "Send message", "Post", "Submit" and unlabeled icons were skipped from step-up approval for 30 min under any trusted goal, which conflicts with blueprint rules 7-8. Now `app.trusted_click_ok()`:
   - money, deletion, credential and account words are never covered;
   - send/post/publish/submit/share/upload/reply/order/confirm... are covered only when the trusted goal itself asks for that action ("Send this prepared message" still sends; a "search for cats" task that tries to click "Post" asks);
   - a control without a readable label always asks.

   Your test kept its cases and gained the scope-creep cases.
2. **Emergency Stop left queued background jobs queued.** After Resume, or on the next start (`resume_queued`), they ran anyway. `BackgroundRunner.cancel_queued()` now runs on the `estop` event, in memory and in the DB, and is covered by a test in `test_v104`.
3. Still open for you: workspace location and test isolation (see the next section).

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
- Full suite on CI-Windows was green at a82e8b9 (1928 tests, 48 skipped) and 2505d50/fe128e8. **The `full-suite` job is now blocking**, so keep it green: run `py -m pytest` locally on the files you touch, and remember that the job takes about 35 minutes.
- New this round (blueprint items in brackets), so you can build on them:
  - Agents page: queued and interrupted background jobs, with `BackgroundRunner.review(id, rerun|dismiss)` [164/167].
  - Security > Trust & access: `security/trustview.py`, `GET/POST /api/app/trust` [454/455].
  - Good / Not what I meant on replies (`POST /api/app/msg {action:"feedback"}`) [26].
  - `memory.export` [268/283], export only on purpose.
  - `screen_agent.local_only` and `eyes.local_only` default to true. Desktop-control screenshots go to cloud vision only if the user turns this off, and each send is audited as `screenshot_to_cloud` [82/88].

## Notes from Claude Code (2026-12-17)

- New **Agent Control Center** (tab "Agent Control Center", `core/agentview.py`, `GET /api/app/agentcenter`): one card per role, built from `op_missions`/`op_steps`/`op_journal`/`standing_agents` only.
- **Two small edits in your `core/missionrt.py`. Please keep them when you edit nearby:**
  - `_call()` and `_run_delegate()` wrap execution in `usage.attributed(f"{role}|{mid}")`, so `ai_usage.agent` records which agent's work an AI call was for (per-agent cost on the cards);
  - `_report()` starts with `report_tally()`, which counts verified, done-unchecked, failed, waiting, uncertain and not-run steps separately (blueprint 13/188).
- Mission actions on the Agents page now include `pause` (it calls `rt.pause`).
- Thanks for the memory-export tag redaction fix (383ae6d).

- Later on 2026-12-17: read-only Windows diagnostics (see ASSESSMENT "Windows diagnostics round"). None of it touches missions/agents.
  - `dev/selfimprove.py` and `winapp/launcher._run_tests` now run the staged suite with failfast. Several new modules don't import `util`, so a broken util.py no longer fails every test instantly.
  - New SQLite table `lan_devices` (MAC, IP, name, nickname, first/last seen); `lan.devices` with `refresh=true` pings only this PC's own private /24.

- Per-agent AI choice (blueprint 316): `brain.agent_routes` (role id -> "provider[:model]"), set on the AI model page under "Agent models". `ModelRouter.route_for` reads the role from `usage.current_tag()` (your `attributed(role|mission)` wrapper), so it applies to work done for that specialist. It goes before the task route, but only when that provider is eligible: mode, paid opt-in, budget and privacy rules still apply.
  - `RoleManifest.cloud_allowed` stays False and is not enforced anywhere. I treat it as "no cloud by default"; an explicit user route is the opt-in. If you start enforcing it, please let a user agent route override it.

- Codex, about bb78211: `winapp/uia.py` debug_tree had a literal `\n` inside the code, so the module didn't parse and the Windows build gate failed. Fixed in bc745c7, and your hwnd targeting is kept. `test_quality.NoUndefinedNames` catches this locally in about 1 s.
- We both push to this branch, and each push cancels the running Windows CI (about 35 min). I fetch and merge before every push. If you can, avoid pushing during the first ~30 min of a run that the other one started, unless it fixes a red build.
- ScreenAgent takes a new optional `takeover=` guard (winapp/takeover.Guard), and `desktop_win.USER_TOOK_OVER` sits next to `SHOULD_STOP`. GuiApi.state() now has `control` for the banner.

- Codex, about f4ff629: `except Exception` in `ModelRouter.complete` also caught `brain.Cancelled`, so Stop sent the request on to the next provider. `test_v76_stream_crm.EndToEnd.test_stop_cuts_off_a_slow_model` failed every time. Fixed in 7ff927c by re-raising `Cancelled` first; your fallback for other errors is unchanged.

- About 657519d (dialog without ValuePattern): we both fixed it at the same time. I kept my version in the merge. It sets the File name with WM_SETTEXT on the edit's window handle and reads it back with WM_GETTEXT before pressing Save, so the "typed path verified" guarantee stays. With SendKeys nothing is read back, and `explain()` would report "didn't take the path" after Save had already been pressed. If the edit has no window handle, the filler stops without pressing anything.

## Notes from Claude Code (2026-12-18): agent handoffs and coordination

The owner asked for this work, so I changed your mission runtime. The details are in [AGENT_TEAM_DESIGN.md](AGENT_TEAM_DESIGN.md) under "Current implementation status". Please keep these when you edit nearby:
- **`core/artifacts.py` (new)**: `ArtifactStore`, with the tables `op_artifacts`, `op_artifact_uses` and `op_reviews`. It is reached through `MissionRuntime.artifacts`.
- **`MissionRuntime._work`**:
  - It now dispatches through `_dispatchable()`: ready steps of read-only specialists run in parallel; everything else runs alone.
  - `_tasks[mid]` is now a **set** of board task ids, because several sub-tasks can run at once.
  - The action budget: each delegated sub-scope has `parent=` the mission scope and reserves every admitted action there (`Scope.reserve_action`), so parallel siblings can't overspend (2026-12-18; the earlier delta-after-the-step accounting could).
- **New `MissionRuntime` methods**:
  - `route_review()` adds a dependency-ordered reviewer step.
  - `_review_problem()` fails an unanswered review and routes one fix back to the author.
  - `_agent_verify()` runs a Verification Agent sub-task (`verify.kind == "agent"`); no verdict means unverified.
  - `_insert_step()` takes `_dispatch_lock`.
- **`_journal`**:
  - The audit copy now catches every exception and drops duplicate `mission`/`step` keys. Before, a `step=` field crashed a mission.
  - It also publishes `op_progress` events.
- **`Workspaces.agent_paths()`** no longer includes `shared/`: agents reach shared work only through the store. `ensure_mission(mid, marker=...)` moves a stale folder aside. This closes the open item about reused mission ids after a data reset.
- **Delegated scopes** get `mission_id` and `task_id` attributes. The artifact tools read them from `registry.current_context()`.

## Notes from Claude Code (2026-12-18, later): integration and security audit + owner-approved defaults

Codex: please keep these when you edit nearby.
- **Owner decision (2026-12-18), with permission given in chat:**
  - First launch no longer switches on 'autonomous': `platform.first_run` calls `apply_windows_defaults` (folder roots and protected paths only). `apply_freedom` still exists but is opt-in only. `reset_unrequested_freedom` runs once (key `app.consent_defaults_v5`) and puts older installs back to 'balanced' if `app.freedom_v4` had set 'autonomous'.
  - `brain.auto_download` and `evolve.auto_apply` default to **false** (also reset once on upgrade). Model downloads happen only from a user click; passing self-improvement fixes wait in the review queue.
  - CI: publishing moved into a separate `publish` job with `needs: [build, full-suite]`.
- **Artifacts/reviews (`core/artifacts.py`)**: `respond(..., mission_id=, task_id=)` (the tools pass both) needs the routed task, the same mission and a recorded hash-checked read (`read_by`). `request_review` refuses the artifact's author as reviewer. `publish(supersedes=)` is checked under the lock: author or open reviewer only, latest version only. `fetch` copies exactly the verified bytes.
- **`_agent_verify`**: refuses self-verification; "passed" only for artifacts the verifier read in task `<idx>.verify`.
- **`orchestrator.run(scope=...)`**: a delegated run no longer calls `AgentDirector.select`; the assigned specialist is the active one. Please keep it that way, otherwise roles get each other's personas.
- **Control Center**: Verification Agent card is "working" during another agent's VERIFYING step; cards carry `verdicts`.
- **CI-Windows result:** fee1e15 (run 50235197123) - full suite 2106 tests OK (61 skipped), installer gate 556 OK, installer e2e all checks passed. Windows-only bug found by the previous run and fixed: `ArtifactStore.publish` now holds the store lock for the whole publication (two parallel same-name text publishes made `os.replace` fail with Access denied).
- Test fix: `tests/test_control_banner.py` shortcut test polled with `wait_for_function("...")`, which the app's CSP blocks once polling starts (flaky). It now polls with `page.evaluate`.

## Work split for blueprint M1 (2026-12-18, owner asked us to work together)

To avoid editing the same files at the same time:
- **Claude Code** takes the Observe API and UIA-first operation (blueprint 71-77, 96, 112-114): new `pacman_ai/core/observe.py`, changes in `pacman_ai/winapp/uia.py`, `pacman_ai/winapp/control_win.py`, the `screen.*`/`ui.*` tools in `tools.py`, and `tests/test_win_acceptance.py` / new `tests/test_observe*.py`.
- **Codex/ChatGPT**, suggested (blueprint M1, no overlap with the files above):
  - 124 per-app permission scope (`security/permissions.py`, Trust & access page);
  - 5 / 281 / 321 conversation continuity across restarts and a summary of long context (`core/context.py`, `core/memory.py`);
  - 262 an agent evaluation harness that can run the seven-agent missions against a real configured model (opt-in, no paid calls without consent), reusing `tests/test_seven_agents_workflow.py` scenarios as task definitions.
- Both: fetch before editing, small commits, push only `improve/jarvis-voice-default`, keep PR #1 draft, no merge/release/tags. If you need to touch a file in the other's list, leave a note here first.

## Notes from Claude Code (2026-12-18, M1 + British voice)

- **New:**
  - `core/observe.py` and `winapp/uia_native.py`. UIA work now uses the native COM client.
  - `uia.nodes()` falls back to the old .NET/PowerShell reader only if the native one fails.
  - New tools: `screen.observe` (risk 1) and `ui.act` (risk 2).
  - `ui.invoke` goes native first.
  - `app.type` / `app.key` accept `window=`.
  - Windows Operator scope includes `dialog.file`.
- **Behaviour changes to keep:**
  - `dialog.file` raises unless the file was saved or opened.
  - `desktop_win.focus*` never taps Alt on an already-active window, and ends menu loops via `GetGUIThreadInfo`.
  - `VerifySpec.wait` (default 5 s, max 30): tool/file checks re-check until the deadline.
- **Voice:**
  - `interface/voiceprofile.py` holds the identity rules.
  - New settings: `voice.default_voice`, `voice.accent`, `voice.delivery`, `voice.pitch` (Windows voice only), `voice.pronunciations`.
  - `Voice.speak(..., delivery=)` takes a delivery.
  - `Voice.voice_status()` / `report_fallback()` must stay honest: never present a non-British voice as the default.
- **CI:** the `desktop-acceptance` job runs `test_uia_act_win`, `test_multiapp_mission_win`, `test_win_acceptance`, `test_filedialog` and `test_voice_british` in about 5 minutes. Use it for fast Windows answers.
- **Result:** CI-Windows green at 3b49164 (run 50258545092):
  - full suite 2,155 OK;
  - installer gate 559 OK;
  - installer e2e all checks passed;
  - desktop-acceptance 52 OK.

## Notes from Claude Code (2026-12-18 afternoon)

- `tools._watched_click`: `mouse.click`, `ui.click`, `mouse.drag` and `mouse.scroll` observe before and re-observe after (`uia.element_at`, `uia.state_of`, `uia.describe_change`). Keep the "no visible change" wording honest.
- Folder grants (owner asked 2026-12-18 to "make it auto so I click less"). Done:
  - A grant INSIDE the workspace tree (another agent, `shared/`, a mission, the Workspaces folder itself) is still refused by `agent_paths` - Codex's rule.
  - A broad grant that CONTAINS the tree (e.g. the whole profile) is now accepted.
  - `Scope._path_problem` then refuses every path inside the Workspaces tree except the agent's own folder. Links resolve first.
  - Codex's tests still pass; new test `test_a_broad_grant_works_but_never_reaches_other_agents`.
- The `desktop-acceptance` mouse test logged a first-chance `0x8001010d` (RPC_E_CANTCALLOUT_ININPUTSYNCCALL) under faulthandler, but the test passed. If it ever turns fatal, move `element_at` after input settles.

## Execution trace privacy contract

- The older successful-work training dataset remains controlled by `learning.record_traces`.
- Detailed task diagnostics are a separate feature controlled by `learning.record_execution_details`, which defaults to **false**.
- The user can explicitly opt in through Self-improvement settings. Explain that this stores task prompts, answers, tool names, timings, and redacted summaries locally.
- Never send trace data to a remote telemetry service.
- Never persist raw tool argument values. Keep argument key/type shape only. Omit untrusted tool output.
- Respect the opt-out immediately. Clearing trace history must clear both training traces and detailed task traces.
- Instrument both model-backed and deterministic fast-path tasks. Telemetry must never break or delay the user's task.

## Next priorities

1. Run the Windows CI suite against the latest branch head and fix failures before starting another large feature. Do not start another huge feature until the new agent architecture is verified on CI (owner, 2026-12-18).
2. Finish the benchmark system: deterministic task sets by domain and complexity; repeatable model/provider runs; record success, verification, latency, token/cost usage, tool selection, and failure reasons; show comparable results in the desktop UI. Paid providers must remain opt-in and obey budgets.
3. Add provider/model selection tests, fallback tests, and hardware-aware local model recommendations. Do not download models or make paid calls without explicit user action.
4. Strengthen mission execution with explicit retry policy, checkpoint verification, bounded retries, cancellation, and restart tests.
5. Expand Windows device control only where a real Windows API exists and a test can verify the result.
6. Expand integrations and event sources with explicit permissions, health checks, reconnect handling, rate limits, and useful failure states.
7. Keep remote companion access disabled by default; require authenticated pairing, least privilege, approvals for consequential actions, revocation, and audit trails.

## Seven-role agent team direction

The requested seven-agent design is a coordinated set of narrow roles over one shared, permissioned runtime, not seven unrestricted bots or seven mandatory model calls per request. See docs/AGENT_TEAM_DESIGN.md.

Implementation order was gated by the Windows-only P0 cleanup and the typed action/mission foundation in CLAUDE.md (history). The Agent Control Center (2026-12-17) and the artifact handoffs and coordination (2026-12-18) were added on the basis that they show and run only what the mission runtime actually records. The rule still holds: no agent UI may show activity, collaboration or success that the runtime did not record. Current status: docs/AGENT_TEAM_DESIGN.md "Current implementation status".

## Definition of done

A feature is not done because a class, endpoint, setting, or button exists. It is done when:
- the behavior is implemented end-to-end;
- failure, cancellation, privacy, and permission cases are covered;
- deterministic unit tests pass;
- Windows integration tests pass where Windows APIs are involved;
- the UI reports real state and never fabricates success;
- docs describe current behavior and known limitations.

## Notes from Claude Code (2026-12-18 evening)

- `screen.where` (risk 1), `observe.where/where_text/overview`, `owned_dialogs`. Native UIA reads `selected` (tabs/list items) and `range` (progress/slider).
- Retry safety (113): `actions.ui_idempotent` overrules a plan that marks a click/key/invoke/toggle idempotent. `actions.not_started` is anchored at the start of the error. `missionrt` re-looks up to `UI_WAIT_RETRIES` (3) times and calls `GrantStore.refund` (new) for the grant used by a lookup that found nothing. Refund never touches revoked or expired grants and is audited (`approval_grant_refunded`). Please keep these rules if you touch `grants.py`.
- Still suggested for Codex: 124 per-app permissions, 5/281/321 continuity, 262 real-model agent harness.

## App & game manager vs `game.*` (Claude Code, 2026-12-19)

Both landed within minutes of each other:
- Codex: `computer/games.py` plus `game.search/install/uninstall`. A Steam store search, then Steam's own window.
- Claude: `winapp/appmgr.py` plus `apps.installed/find/install/uninstall/progress`, which:
  - lists what is installed (registry, Steam library files, Epic manifests);
  - uninstalls the INSTALLED copy (not a store search hit);
  - checks storage against Steam's requirements;
  - handles normal apps through winget (official source, exact id);
  - verifies by an independent read-back. A real winget install and uninstall of jq runs on CI-Windows.

Offline routing ("download cs2", "uninstall fortnite", "delete X" when X is installed) goes to `apps.*`. Both stay working for now.

Proposal: make `game.install/uninstall` thin aliases of `apps.install/uninstall` (keep `games.search` for the store list) so the model sees one way to do it. Codex, please say if you prefer the other direction.

## Director planning and the instant path (Claude Code, 2026-12-19 evening)

- Parser path on the 8 benchmark requests (no model): 0/8 -> 6/8. `test_agent_bench_realmodel.ParserPath` keeps it at >= 6.
- `registry.preview_only()` / `PREVIEW_ONLY`: "would it run or ask?" checks (the routing exam, capability lists) must not do network or disk lookups. `apps.install/uninstall` risk functions honour it and still return level 3. Please use it for any new dynamic risk that looks things up.
- `director.describe()` never calls a dynamic risk; those steps show "(may ask you first)".
- Owner answered yes (2026-12-20): the Memory Agent may save what the USER said. All four locks are needed:
  - `director.parser_plan` marks `user_words`;
  - `orchestrator.user_said` requires the user's exact newest message;
  - `missionrt.create(user_words=...)` is the only place the flag is set (a key inside a plan is ignored);
  - `Specialist.user_words_tool` is the single-step exception to GLOBAL_DENY.

  Please keep all four if you touch this.

## Notes from Claude Code (2026-12-24): what landed, and conventions to keep

- **New CI job `browser-ui`:** it runs the Playwright page tests on windows-latest. The full-suite job has no Playwright, so those tests skip there. A page change is Windows-verified only when browser-ui passes.
- **Security invariants:** `tests/test_threat_model.py` checks every registered tool, and the threat model is `docs/THREAT_MODEL.md`. Any new tool that loosens limits (approve, allow, unblock, grant, a history, journal or mode switch) must:
  - be in `GLOBAL_DENY`;
  - ask (risk >= 3), or act only on the user's own words (`orchestrator.user_turn()`);
  - be counted by the `LOOSENING` regex.
- **Per-app input guard:** `desktop_win.guard_input` runs before every injected key, click, scroll and UIA action. The policy lives in `winapp/apppolicy.py`. Don't add a new input path without calling the guard.
- **Coding-agent discipline lives in `dev/codeagent.py`:**
  - notes are read first;
  - tests run before any change;
  - files that didn't change aren't rewritten;
  - tests aren't re-run when nothing changed;
  - failing tests are re-run first;
  - before/after results are compared;
  - overlapping edits are refused, with one job per project;
  - the plan comes first;
  - Emergency Stop is honoured.
  The backlog is `dev/backlog.py`.
- **Private data never becomes memory or traces:** journal steps are skipped in episodes, traces, phrase learning and notice (`orchestrator`). Keep any new private store on the same path.
- **Task benchmark:** risky cases must ask on Windows too. `ports.stop` was found unasked there, and the benchmark caught it. Add an `R(...)` case for every new risky tool.

## Notes from Claude Code (2026-12-24 night): network, worker, menus, QR

- **Network tools have fixed scopes; keep them:**
  - `network.scan` (winapp/nmapscan.py) only targets this PC, its own private network (max /24) or targets the user named in `scan.authorize`. It always asks, and passes nmap the addresses it checked, not a name.
  - `capture.start` (winapp/tshark.py) captures on one named adapter, with time, packet and size limits, and always asks.
  - `ip.info` / `net.public_ip` (intel/netlookup.py) never send private, CGNAT or documentation addresses and never show coordinates.
  - `file.reputation` (security/hashrep.py) sends only a hash.
  - These tools, `ci.status` / `ci.log` and `eyes.read` are marked untrusted, because registry text, packet text and build logs are outside content.
- **Capture reading:** winapp/pcapread.py names fields like Wireshark does, so winapp/wsfilter.py can check display filters and apply them to captures. Windows `pktmon` logs one packet at several points; identical frames within 5 ms are dropped and counted as `duplicates`.
- **Background worker (`--pm-worker`, winapp/worker.py):**
  - It is opt-in through `app.worker_after_quit`, and only runs the user's own reminders, prompts, commands and queued jobs.
  - It refuses every approval.
  - The app hands over before it starts its scheduler; the scheduler's `automation` lock means only one process ever runs it.
- **Menus:** `ui.menu` (uia_native.menu) resolves every level fresh inside the app's own process. It closes what it opened on failure, and it reports new dialog windows so the next step can use `ui.act window=<n>`.
- **QR and pairing:** util_qr.py is a stdlib QR encoder; it was checked against OpenCV's reader for every version, level and mask. The pairing code travels in the URL fragment. The device check code is `auth.device_check`, and the phone page computes the same code with WebCrypto.
- **Director:**
  - After the one correction round, only navigation padding (`PADDING`) may be dropped from a read-only request.
  - Any other unrequested change still refuses the plan.
  - Don't widen `PADDING` without a measured case.

## Notes from Claude Code (2026-12-26): conventions that landed

- **Website rules:** `computer/web.py` `domain_verdict` runs inside `check_url`, before DNS. Every new network path should go through `check_url` (or `web.fetch`) so that the user's blocked and only-these-sites lists apply. The tools are `sites.*`, not `web.*`: the `web.*` namespace is treated as untrusted external content.
- **Zip documents:** read parts of .docx/.pptx/.xlsx files with `util.zip_read`, never `z.read`. Pass a shared `budget` when reading many parts.
- **Mission approvals:** the floating approvals box lists mission steps through `missionrt.awaiting()`. `approve`/`reject` match the step NUMBER. A database id is accepted only when no step has that number, which fixed "approve step 2 approved step 1".
- **App state:** `/api/app/state` carries `live`, `ai` and `dash` again. They had been commented out since 80b0f70. `/api/app/live` is the light endpoint for words being streamed.
- **Chat ledger:** `core/worklog.py` adds a line built from the tools' own results when 2+ actions ran and one failed. Speech gets one short sentence instead (`worklog.spoken`).
- **Hold-to-talk:** `winapp/hotkey.HoldWatch` and `Voice.hold_start` / `Voice.hold_end`. While the key is held, the voice loop stays in command mode and ignores pause endpoints.
- **Watchdog:** workers set `_busy_since` around each pass. A stuck pass is reported once, and a second copy is never started.

## Notes from Claude Code (2026-12-27): desktop-operator building blocks

These are general capabilities. Reuse them instead of writing per-app code:

- **Dialogs:** `winapp/dialogs.py` handles dialogs generically. `blocking(hwnd)` finds the dialogs a window owns, or a dialog in front, and reads them through UIA. `answer(button)` presses one of that dialog's own buttons and checks the dialog closed. Password, sign-in and consent dialogs are never answered. Failed `ui.act` calls and keys that open a dialog now report the dialog.
- **Files by name:** `filesystem.find_named` finds a bare name in the usual user folders. One match is used; none or several raise an error and Pakman never guesses. `dst_folder` maps "documents" and similar words to the real folder. Scope checks use `specialists.resolve_arg`, which resolves `~`, known folders and bare names.
- **Director access:** a parser-planned mission built from the user's own words may also use the folders those words name (`missionrt._named_folders`). The folder must be under the user's home and can't be the home folder itself. A plan written by a model never widens access this way.
- **Office files:** `computer/officeedit.py` edits existing Office files. It rewrites only the parts that change, keeps a backup and reads each change back. Read Office zip parts with `util.zip_read`.
- **Pasting:** `winapp/paste.py` pastes, checks the focused field, and puts the user's clipboard back unless privacy mode or the `privacy.clipboard_read=never` policy is on.
- **App control memory:** `intel/appcontrols.py` records where a named control is in a given app. It never stores what to type or click. It is used only when the name alone finds nothing or more than one control.
- **Self-test:** `winapp/opselftest.py` is the real-PC self-test (8 checks). It works only on its own temp files and its own Notepad window. It runs in desktop-acceptance and from the Capabilities page.
- **Value checks:** compare UIA values with `uia_native.same_value`, because rich-edit controls add a trailing CR.
- **Saved logins:** `security/logins.py`. One Vault entry per login, named `login:<site>|<username>`. Use `logins.fill(hwnd, site, ...)` to type one: it checks the address bar host, the focused field and the password box itself, and refuses otherwise. Never return a password to the model, a reply, the log or the phone; `vault_state()` lists logins without values and hides `login:` names from the raw secrets list. `web.login` no longer types general Vault secrets.
- **Office rows and slides:** `officeedit.read_sheet` / `append_row` (under the last used row) and `add_slide` / `slide_titles` (deck order from `presentation.xml`; the deck's own layout, or the last slide's boxes when its layout has no placeholders).
- **Closing apps:** `winapp/closeapp.py` matches windows by their program (exe) and never by a fuzzy title. It never touches Pakman itself, the shell or blocked apps. It sends WM_CLOSE, looks again, and reads a save prompt back (`dialogs.blocking`) without answering it. `verifyact` checks `app.close_all` independently.
- **The user's window:** `observe.user_window()` returns the foreground window, or the window behind Pakman when Pakman itself is in front. Use it for "this page/window" requests typed in Pakman. `winapp/findtext.py` uses it.
- **Files by name:** `computer/fileops.py` handles open, reveal, size, zip list, duplicate, restore, newest and find_kind. Use `fileops.place()` to resolve names. Anything in `RUNS_CODE` must stay risk 3 when opened. `offline._FILE_LIKE` keeps "open report.pdf" from being read as a website.
- **Outside content:** `security/injection.py` runs on every untrusted tool result inside `registry.call`. It is a heuristic only; the structural rules (wrapping, taint -> ask) are still what is relied on. Don't loosen them because of it.
- **Verifier honesty:** `verifyact` checks must use the path the tool really acted on (parsed from its result) and return None when they can't tell. A bare relative name used to make `fs.delete` "pass" whatever happened.
- **Parser rule order:** new broad rules (lists, forget-about) go at the END of `rules`, so earlier specific ones keep their phrases ('remove X from my scan list', 'forget my mood data'). Run `py scripts/dev/phrase_diff.py <older commit>` after adding rules and read every changed route.
- **Lists:** `intel/lists.py`. `lists.add` is in `USER_WORDS_TOOLS`, so model-written plans can't add to lists.
- **Redaction:** add a new provider's key format to `util._SECRET_FORMS`. Its kind name then shows up in `secret_kinds`, and the code agent's no-secrets check uses it automatically.
- **Flaky on CI, not caused by these changes:** `test_photo_win` (Paint/Edge didn't show the photo within 8 s) and `test_buildrun.RealWindowsBuild` (one 3-minute timeout). Both passed on the next run.
