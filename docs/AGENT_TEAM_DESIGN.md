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


## Current implementation status (audited 2026-12-18)

This section is the authoritative status of the agent system. The feature-level status lives in
[PAKMAN_MASTER_BLUEPRINT.md](PAKMAN_MASTER_BLUEPRINT.md) (domain "Seven-agent collaboration").

### Per-role audit

"Execution" means the role really runs work today. "Model" means which AI answers for it. "Workspace" means its folder isolation.

| Role | Execution | Model routing | Workspace / permissions | Ownership, cancel, report |
|---|---|---|---|---|
| Mission Director | `core/missionrt.py`. It persists missions and steps, plans with `propose()`, dispatches by dependency, routes reviews and fixes, and writes the final report. It has no tool scope of its own. | `propose()` uses the router | n/a | Owns every mission. Cancel and E-stop are handled here. The report keeps verified, unchecked, failed, waiting and uncertain separate. |
| Research Agent | Delegated sub-tasks run through the orchestrator under its `Scope`. **Read-only.** | Per-agent route (`brain.agent_routes`), else task routing | Own private folder only. Shared work only through the artifact store. | The step is owned by `research_agent`. Its sub-task is cancelled with the mission. |
| Software Engineer | Same runtime. It can write in its own folder plus any extra paths the mission allows. | Same | Same. Writes still pass Guardian and approvals. | Same |
| Windows Operator | Same runtime with desktop tools. The screen agent is a separate session with its own takeover guard. | Same | Same | Same. It never runs in parallel. |
| Intelligence Analyst | Same runtime. **Read-only.** | Same | Same | Same |
| Memory & Context | Same runtime. **Read-only.** It proposes memory changes and never writes memory. | Same | Same | Same |
| Verification Agent | Its scope does post-condition checks (`verify()`). With `verify: {"kind": "agent"}` it runs an independent sub-task and must return a JSON verdict. | Same | Same. Read-only. | A missing or unparseable verdict counts as **unverified**, never as passed. |

### Handoffs (`core/artifacts.py`)

- Agents work in `agents/<role>/` and cannot see each other's folders or write to `shared/`.
- An agent shares a deliverable with `artifact.publish`.
  - The store validates it: own private folder only, no traversal, no links or junctions, 50 MB cap.
  - The file opened must be the same file that was validated.
  - The store streams and hashes the bytes (SHA-256), renames atomically into `shared/artifacts/<id>/`, marks the file read-only, then records it in `op_artifacts`.
  - Each record holds: id, mission, task, agent and owner, source, destination, hash, content type, size, time, description, provenance and verification state.
  - Publishing identical bytes again returns the existing artifact.
  - `supersedes` creates a new version.
- `artifact.list` discovers deliverables. `artifact.read` and `artifact.fetch` consume them.
  - Every read is re-hashed. A changed artifact is refused and marked `tampered`.
  - Every use is recorded in `op_artifact_uses`.
  - Content is handed over inside `<untrusted_content>`.
- `review.request` creates a review in `op_reviews`. The Director turns it into a dependency-ordered step for the reviewer.
  - The reviewer must answer with `review.respond`; an unanswered review fails its step.
  - `changes_requested` without a correction sends one bounded fix step (`missions.review_fix_rounds`) back to the author.
  - No agent can review its own work: neither the requester nor the artifact's author can be the reviewer (a third agent naming the author is refused). Each artifact can be reviewed at most 3 times.
  - A verdict is accepted only from the review step the Director routed, in the same mission, and only after the reviewer read the artifact (hash-checked) in that step. The verdict's evidence names the sha256 that was read.
  - Only the author or the agent currently reviewing it can publish a new version; only the latest version can be superseded, checked under the publish lock, so versions form one chain (no forks). The old row records `superseded_by`.
  - `artifact.fetch` copies exactly the bytes it verified, through a unique temp file, and refuses links/junctions on the inbox path.
  - The requester's review question reaches the reviewer inside `<untrusted_content>`.
- The acting agent, mission and task always come from the registry call context (the Scope). They never come from model arguments.

### Coordination (`core/missionrt.py`)

- A step runs only when every step it depends on is `done`. A step whose dependency failed is skipped, not guessed.
- Ready steps of **read-only** specialists run in parallel. The limit is `missions.max_parallel_steps` (default 3, hard cap 5).
- Steps that can change the PC (Software Engineer, Windows Operator, typed tool steps) always run alone. The Memory & Context Agent is not read-only (it proposes memory), so it also runs alone.
- Every action a delegated sub-task takes is reserved on the mission's scope at the moment it happens (`Scope.parent`), so parallel siblings and the Verification Agent share one action budget and can't exceed it together.
- A delegated sub-task keeps the specialist the Director assigned. (Until 2026-12-18 the orchestrator also re-picked an "ACTIVE SPECIALIST" from the task wording, so e.g. a Windows Operator step could be told it was the Software Engineer.)
- Each delegated task's model-turn limit is the lower of the mission limit and the assigned role's own `Specialist.budget.max_steps`; a large mission budget cannot silently raise a specialist's cap. The Agent Control Center shows this per-role limit. Action and wall-clock limits remain shared at mission level.
- Independent verification (`verify.kind == "agent"`): the Verification Agent never verifies its own step; its "passed" counts only for artifacts it actually read in its verify task, otherwise the step and artifact stay `unverified`.
- Missions run concurrently up to `missions.max_running`.
- Each sub-task gets the dependencies' results and their published artifacts (id, name, publisher, size, hash prefix) as structured inputs.
- Each parallel sub-task has its own board task. Cancel and Emergency Stop cancel all of them.
- Restart recovery is unchanged:
  - Retry-safe (read-only) steps run again.
  - Non-idempotent steps become `uncertain` and wait for the user.
  - Identical re-publication does not duplicate artifacts.
  - Half-written artifact files are removed.
- Mission folders carry a `.mission` marker. A reused mission number after a data reset moves the old folder aside instead of inheriting its files.
- Progress events: `op_progress`, `op_step`, `op_artifact`, `op_mission`.

### Agent Control Center

The control center shows, per agent:
- state;
- current step, its dependencies and how long it has been running;
- configured AI and the provider/model that last answered;
- published artifacts (version, hash, verification, status incl. superseded/tampered) and consumed count;
- reviews assigned to it, and its recorded verdicts (24 h);
- for the Verification Agent: "working" while it independently checks another agent's step;
- last problem;
- last verification evidence;
- cost, tokens and duration over 24 h.

A board lists each active mission's steps with owner, state and what each step is waiting for. Everything comes from SQLite records.

### Evidence

- Unit (portable, real files):
  - `tests/test_artifacts.py`: store contract and attack paths.
  - `tests/test_agent_handoffs.py`: the real runtime with a scripted per-role model (MOCK). Covers coordinated missions, parallelism proven with a barrier, mutating steps serialized, reviews, fixes, verification verdicts, E-stop during a parallel handoff, restart after publish, and the control center including a real-browser page.
  - `tests/test_v102_agent_workspaces.py`: workspace isolation and stale-folder protection.
  - `tests/test_seven_agents_workflow.py`: all seven roles in ONE real runtime mission (Director dispatch and review routing, parallel research + analyst, memory agent consuming both, engineer writing a real file in its private folder and publishing it, routed review, operator step independently verified). Scripted per-role model (MOCK); real tools, Guardian, scopes, SQLite and files.
  - `tests/test_mission_integration_audit.py`: shared action budget across parallel agents, pause during a parallel batch, restart while verifying (work not re-run), restart mid-review, cancel during a review (late verdict refused), delegated persona, Control Center fidelity, a trivial request starting no mission.
- CI-Windows: the full suite at fee1e15 (run 50235197123, 2106 tests OK) ran all of these, including the real Windows junction tests (publishing and the fetch inbox). Earlier: 904871d.
  - The single failure was a test that wrote text with Windows line endings. It is fixed in 0fe436b.
  - Browser tests are skipped on the CI runner because it has no Playwright. They ran against a real Chromium in the development container.

### Still not done (honest limits)

- Agents are sequential model sessions inside one process.
  - Parallelism applies only to read-only roles.
  - There is no separate process or sandbox per agent, so isolation is enforced by Scope paths and the store, not by the OS.
- The quality of delegation depends on the model:
  - planning (`propose()`) is a single model call with a fallback;
  - there is no model-driven re-planning after a failed step;
  - the runtime has one bounded specialist handoff for a pure pre-action tool-scope refusal, and the Agents page explains safe next steps for failures and uncertain outcomes. Neither feature regenerates the mission plan or retries a possibly completed side effect.
- Real-model end-to-end runs (a local or cloud model doing a full multi-agent mission) have not been benchmarked. The tests use scripted models.
- Shared files are protected by the read-only attribute plus hash checks. A process running as the user can still change them, but the change is detected and the artifact is refused.

## Definition of done

The seven roles are not considered implemented until end-to-end Windows tests prove delegation, handoff, dependency ordering, concurrency limits, permission enforcement, cancellation, restart recovery, retry bounds, independent verification and truthful user reporting. A role name, prompt or dashboard card alone is not an agent system.
