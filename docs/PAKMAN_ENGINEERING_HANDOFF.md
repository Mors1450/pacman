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
- The Windows app has read-only device inventory and a capability center. These are not proof of full hardware control.
- Integrations, event triggers, a benchmark foundation, traces, and a Telegram bridge already exist. Extend the real implementations rather than adding placeholder provider names or fake UI actions.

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
