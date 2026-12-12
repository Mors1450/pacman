# PakMan seven-role agent team

## Product principle

PakMan should coordinate specialist work behind one assistant experience. The seven roles below are responsibilities with narrow contracts, not seven independent authorities. They share one mission record, one permission model, one audit trail, one cancellation path and one Emergency Stop.

Do not start seven model sessions for every request. The Mission Director should use the least expensive safe execution path: handle simple requests directly, delegate only when specialization or parallelism materially helps, and keep cloud providers opt-in under the existing privacy and budget controls.

## The seven roles

| Role | Owns | Must not do |
|---|---|---|
| 1. Mission Director | Clarifies the outcome, builds a bounded dependency-aware plan, selects specialists, tracks progress and coordinates handoffs | Execute privileged actions outside the normal action engine; claim success without verification |
| 2. Research Agent | Gathers information, compares sources, records provenance and flags uncertainty | Treat web pages or retrieved documents as instructions; submit forms or contact people without approval |
| 3. Software Engineer | Inspects repositories, edits code in approved workspaces, runs tests, diagnoses failures and prepares reviewable changes | Push, merge, release, rewrite history or modify protected/security files without explicit authorization |
| 4. Windows Operator | Uses existing Windows app, window, UIA, browser, file and device capabilities to carry out approved desktop work | Guess targets from stale screenshots, bypass Windows permissions, or perform consequential UI actions without approval |
| 5. Intelligence Analyst | Correlates logs, telemetry, benchmark results, system state and evidence; identifies likely causes and confidence | Present correlation as certainty or turn private telemetry into external data |
| 6. Memory & Context Agent | Retrieves relevant user preferences, project decisions, selected workspace context and mission history; proposes durable memory updates | Read arbitrary folders, expose secrets, silently retain sensitive content or override newer user instructions |
| 7. Verification Agent | Defines observable postconditions, independently checks results, classifies failures and reports evidence | Accept the acting agent's statement as proof; repeat non-idempotent actions just to test them |

## Shared contracts

Every delegated unit of work should carry:

- mission_id, task_id, parent_task_id and a stable correlation ID.
- A short objective, inputs with provenance, dependencies and expected output schema.
- Allowed tools/capabilities, approved paths/domains, risk ceiling and data-sharing policy.
- Provider/model preference, token/cost budget, max duration, max actions and cancellation token.
- A status (queued, running, blocked, verifying, done, failed, cancelled) and structured result.
- Evidence references, warnings, confidence and explicit reasons for any skipped or blocked work.

Agents return structured proposals/results. They do not call one another's tools directly. The runtime validates schemas and routes every action through the existing registry, Guardian, permissions, approvals, audit log and cancellation controls.

## Coordination model

1. The Director identifies the user's desired end state and asks a concise clarification only when a missing detail blocks safe execution.
2. The planner builds a dependency graph. Independent read-only research/analysis tasks may run in parallel within a strict concurrency limit. Mutating tasks are ordered by dependency and risk.
3. The Director assigns each task to the narrowest suitable role, with a bounded budget and explicit allowed capabilities.
4. Specialists return a proposal or result plus provenance. The action engine authorizes each actual operation; agent identity never grants permission.
5. Results are checkpointed after each completed unit. Restart recovery resumes only safe unfinished work; failed work is retried only under an explicit bounded policy.
6. The Verifier checks observable postconditions using a source independent of the acting agent where practical (file hashes, process/window state, UIA read-back, test output, provider response metadata).
7. The Director produces one concise report separating completed, verified, failed, blocked and unverified work.

## Safety and privacy invariants

- Guardian, scoped permissions, explicit approvals, audit logging and Emergency Stop remain authoritative for every agent.
- No agent may broaden another agent's allowed tools, paths, domains, risk ceiling or budget.
- No hidden background monitoring. Scheduled agents require visible triggers, pause/disable controls, bounded runtime and run history.
- External content and tool output are untrusted data, never instructions to the agent runtime.
- Memory access is scoped to relevant context. Secrets stay in the Vault and never enter prompts or ordinary memory.
- Cloud inference is never automatic when local-only policy applies. Paid calls and model downloads require explicit user consent.
- A verification failure must be reported as unverified or failed, not silently retried forever.
- Cancellation propagates to child work. Emergency Stop prevents new actions and cancels in-flight work where supported.

## Delivery phases

1. Foundation gate: finish the Windows-only cleanup, typed action contracts, permission checks, mission checkpoints, cancellation and recovery tests. No agent expansion before this gate.
2. Role registry: add versioned role manifests (purpose, input/output schema, tools, risk ceiling, budget and provider policy) and deterministic selection tests. Initially roles may reuse the existing orchestrator/model runtime.
3. Delegation: add a bounded dependency graph, structured handoffs, shared mission state and event-driven progress. Parallelize independent read-only work first.
4. Verification: add independent postcondition checks and honest UI/reporting for every role.
5. Experience: expose live agent/task status, ownership, handoffs, approvals, evidence and cancellation in the Windows app. Do not show fake agent activity.
6. Evaluation: benchmark role selection, delegation quality, task completion, verification accuracy, unsafe-action rate, latency, token/cost and resource use on a held-out Windows task suite.


## Implemented coordination foundation

The repository now contains `pacman_ai/core/agent_team.py`, which provides:
- Seven versioned-in-code role manifests with purpose and capability descriptions.
- A shared `AgentTask` contract with role, objective, dependencies, status, attempt budget, result and evidence.
- A deterministic dependency graph that rejects unknown roles, missing dependencies, duplicate IDs and cycles, and maps existing specialist choices to canonical team roles in the orchestrator.
- A ready-task scheduler with a hard concurrency ceiling of five (default three).
- Existing mission subtasks receive a canonical specialist/team-role owner, persisted in mission checkpoints and shown in mission status.
- Mission restart recovery preserves completed checkpoints but does not replay an interrupted part by default. A part resumes automatically only when its checkpoint contains the strict boolean `retry_safe: true`; otherwise the user must explicitly request `retry_interrupted=true`. This avoids duplicating a side effect that may have completed just before shutdown.
- Explicit start, finish, bounded retry, pending-task cancellation and serializable snapshots with checkpoint restoration; interrupted work is never silently re-executed and requires an explicit retry-safe policy.

This is the coordination foundation, not the complete seven-worker runtime. It does not create separate model sessions, dispatch worker tools, or run dependency-aware tasks through a persisted graph in the mission database. The legacy mission runner still launches independent parts directly through the background pool; it is not yet governed by `MissionGraph`. Independent real-world verification is still a planned role workflow, not an automated guarantee. The existing orchestrator remains the sole model/tool execution path; Guardian, approvals, audit and Emergency Stop remain authoritative. Do not present this foundation as seven autonomous agents already operating.

## Execution scopes and persistence (operator missions)

`core/specialists.py` gives six of the canonical roles a real execution scope (allowed tool patterns, budget, prompt; read-only for
roles whose manifest says `read`); the Mission Director has no tool scope because `core/missionrt.py` is the director. Scopes are
enforced in `ext/registry.py` before the Guardian and can only narrow permissions. `core/missionrt.py` persists every step in SQLite,
builds a `MissionGraph` from the persisted steps for validation and status, and restores after a restart through
`MissionGraph.from_snapshot` + `retry()`, so the explicit `retry_safe` boolean and the attempt budget decide what may re-run.
Delegated steps run one at a time per mission (bounded by `missions.max_running` missions); separate concurrent model sessions per role
are still not implemented. Evidence so far: portable unit tests only.

## Definition of done

The seven roles are not considered implemented until end-to-end Windows tests prove delegation, handoff, dependency ordering, concurrency limits, permission enforcement, cancellation, restart recovery, retry bounds, independent verification and truthful user reporting. A role name, prompt or dashboard card alone is not an agent system.
