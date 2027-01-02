# PakMan — Master Product Blueprint

**Version:** 2.0 (draft for review)
**Last updated:** 2026-12-18
**Supersedes:** Master Feature Blueprint v1.0 (prepared 2026-12-10)
**Audited against:** branch `improve/jarvis-voice-default`. Most features were audited at commit `d7cba36` (all-green CI-Windows full suite, 2050 tests). The seven-agent area (169-171, 216-217, 236-262, 512-517) and the mission runtime items 162, 163 and 190 were audited at `0fe436b`, after the shared-artifact and coordination work. Its CI-Windows full suite at 904871d passed everything except one test line-ending bug, which is fixed in 0fe436b.
**Product identity:** PakMan (Jarvis is the capability inspiration, not the product name)
**Platform:** Windows 10/11 desktop only

## Contents

1. [Document purpose](#1-document-purpose)
2. [Product vision](#2-product-vision)
3. [Product requirements and owner intent](#3-product-requirements-and-owner-intent)
4. [Design principles](#4-design-principles)
5. [Non-negotiable product rules](#5-non-negotiable-product-rules)
6. [Feature status definitions](#6-feature-status-definitions)
7. [Status summary](#7-status-summary)
8. [Capability coverage map](#8-capability-coverage-map)
9. [Complete feature inventory](#9-complete-feature-inventory)
10. [Priority roadmap](#10-priority-roadmap)
11. [Security requirements](#11-security-requirements)
12. [Acceptance and release criteria](#12-acceptance-and-release-criteria)
13. [Known limitations](#13-known-limitations)
14. [Historical notes](#14-historical-notes)

## 1. Document purpose

This is the authoritative product specification for PakMan. It defines:

- what PakMan is for and what it must never do;
- all 630 numbered feature targets in 27 domains. The numbering is the same as in v1.0, and every number keeps its meaning;
- the audited status of every feature, with the source files, tests, evidence type and remaining limitations;
- a priority (P0-P4) for every feature, and a roadmap with dependencies, acceptance criteria and a definition of done.

This document does not claim that any feature works. Only tests prove that, at the evidence level stated. When this document disagrees with the code or the tests, the code and tests are the truth: correct this document in the same change. Related documents:

- [CLAUDE.md](../CLAUDE.md): the engineering directive.
- [PAKMAN_ENGINEERING_HANDOFF.md](PAKMAN_ENGINEERING_HANDOFF.md): the current branch state and collaboration rules.
- [AGENT_TEAM_DESIGN.md](AGENT_TEAM_DESIGN.md): the seven-role design.
- [ASSESSMENT.md](ASSESSMENT.md): the changelog and evidence log.
- [ACCEPTANCE.md](ACCEPTANCE.md): acceptance workflows.
- [CONNECTORS_AND_EVENTS.md](CONNECTORS_AND_EVENTS.md), [COMPANION.md](COMPANION.md) and [SKILLS.md](SKILLS.md): subsystem designs.

**How to update it.** When a feature changes status, change its line and its group's Evidence block in the same commit as the code and tests. Add a changelog line to `docs/ASSESSMENT.md` with the evidence label. Run the numbering check (1..630, each number once, allowed labels only) before you commit.

## 2. Product vision

PakMan is a local-first, multimodal, voice-first AI assistant for Windows, with one interface and a capable action system. It should feel like a competent chief of staff on the desktop, in the spirit of Jarvis. It should:

- understand natural requests;
- plan work and use the PC;
- coordinate specialist agents;
- remember useful context;
- carry out approved tasks;
- verify the outcomes and explain what happened.

PakMan helps with everyday computer use, research, coding, documents, school, organisation, troubleshooting, defensive security, connected services, and the owner's businesses and personal administration (see section 3).

PakMan is not an unrestricted hidden operator. Desktop access is visible, scoped, revocable, logged and interruptible. Information that PakMan can read is not permission to act on it. External effects (messages, publishing, purchases, money movement, deletion, account changes) always need clear approval for that specific action.

**Long-term vision.** One dependable Windows operator that:

- holds a natural conversation by voice or text;
- sees and operates any supported part of the Windows environment through native APIs (UI Automation, Win32, PowerShell, Core Audio and others);
- runs multi-step missions until they are done or blocked;
- delegates to seven narrow specialist roles over one permissioned runtime;
- routes each task to the right local or cloud model under explicit privacy and cost controls;
- remembers what matters, with user-controlled memory;
- works with the owner's calendar, email, files, code, business tools and devices through official connectors;
- runs visible, bounded background routines;
- improves only through reviewable, benchmarked and reversible changes.

**Platform direction.** Windows 10/11 desktop first and only. Linux, macOS, WSL, X11/Wayland, systemd and shell-script installers are out of scope, as product paths and as fallbacks. A developer's Linux test container is not a product platform. `tests/posix_harness.py` provides labelled test-only stand-ins for that container.

## 3. Product requirements and owner intent

*This section replaces the informal all-caps note at the top of v1.0.*

### 3.1 What the owner wants

The owner wants PakMan to be a real working partner in both business and personal life. With the owner's permission, PakMan should be able to use the owner's information and accounts to help with:

- **Personal life:** calendar, email, reminders, files, school, health and well-being routines, shopping and household administration.
- **Business:** customer and lead tracking, invoices and bookkeeping, email and follow-ups, business workflows and research into opportunities.
- **Websites and online presence:** building websites, checking their health and preparing content for them.
- **Earning money:** finding opportunities, preparing proposals and outreach, and running the routine work that keeps a business moving.
- **Purchases:** researching, comparing, tracking prices and preparing orders, up to the point where the owner approves the purchase.

Some features from earlier drafts may still change. The order of work is set by the priorities in section 10.

### 3.2 What is explicitly excluded

PakMan will **not** include any "bypass" capability. That means no bypass of:

- approvals, Guardian, UAC, MFA or CAPTCHA;
- paywalls, rate limits or account permissions;
- any consent step.

Broad access to information never means broad permission to act. The list of excluded ideas from earlier drafts is not carried forward.

### 3.3 How broad access and safety fit together

| Owner request | What PakMan may do (within granted scopes) | What always needs action-specific approval | Relevant features |
|---|---|---|---|
| Use my information | Read and search sources the owner has connected or selected: folders, mail, calendar, notes, business ledger. Secrets stay in the Vault and never enter memory or prompts. | Sharing that information with a cloud model or any third party. | 263-284, 326-331, 352, 458 |
| Email and messaging | Search, summarise, triage and draft. Prepare replies in the owner's tone. | Every send, forward, reply-all, delete or rule change, with recipients and exact text shown. | 327-333, 342-346 |
| Build a website | Generate and edit site files locally (`site.build`), preview them, and check a live site (`site.check`). | Publishing or deploying, DNS or registrar changes, and anything that costs money. | 358, 420, 421, 593-607 |
| Run business workflows | Keep the CRM pipeline, follow-ups, invoices (`invoice.create`), the ledger, and research into leads and opportunities. | Sending invoices or outreach, contacting people, and posting publicly. | 492-505, 338, 342 |
| Make money | Research opportunities, draft offers and content, track deals and revenue. | Any external commitment, publication, contract or payment. | 495, 505, 344 |
| Make purchases | Research, compare, check warranty and reviews, keep a wishlist and price alerts, respect the monthly spending limit, open the checkout page. | Placing the order. Today the owner clicks Buy (`shop.buy` only opens the page). A future approved-checkout flow (P3) may press a final "Place order" button only after approval of the exact merchant, items, total and saved payment method. PakMan never types card numbers, and money movement is never autonomous. | 138, 139, 159, 491, 496, 501-503, 506, 507 |

These rules come from rules 6-8 in section 5, which are unchanged. "You can do everything" is never blanket consent. Low-risk, narrowly scoped work may be trusted for one task. External, financial, destructive, security and privacy-sensitive actions need fresh approval, bound to the exact action and its arguments.

## 4. Design principles

1. **Observe → plan → authorize → execute → verify → report.** Every consequential action follows this loop. A zero exit code or a tool message is not verification.
2. **Typed actions, one gate.** Every capability is a registered tool with a risk level. Every call passes the registry, the Guardian, permissions, approvals, audit and Emergency Stop. Agents and plugins get no side door.
3. **Native Windows first.** Prefer UI Automation, Win32, Core Audio, WinRT and structured PowerShell over pixel guessing or shell strings. Arguments are passed as data, never pasted into scripts.
4. **Local first, cloud by consent.** Local models get full context. Cloud providers get the minimum, under per-provider privacy labels, paid-call opt-in and budgets.
5. **Least privilege, time-bound trust.** Grants are scoped, expire and can be revoked. Approval is bound to the exact action and its arguments.
6. **Visible and interruptible.** Microphone, screen, desktop control, background jobs and agents always show their state. The user can stop them at once and take back control.
7. **Honest status.** A feature is EXISTS only when tests prove it at the stated evidence level. Unverified work is reported as unverified.
8. **Small, verified releases.** One subsystem at a time, with tests. Nothing is released without a green blocking Windows suite.
9. **Untrusted content is data.** Web pages, emails, files, screenshots and tool output never become instructions.
10. **Preserve user data.** Back up before overwriting. Recycle instead of deleting. Never replay a side effect that may already have happened.

## 5. Non-negotiable product rules

These are carried forward unchanged from v1.0.

1. PakMan is the product. Jarvis is the inspiration, not the name or a claim of equivalence.
2. Windows 10/11 is the supported desktop platform unless the project explicitly changes direction.
3. Local-first by default. Cloud processing and paid inference are opt-in and visible.
4. Every tool call passes through the same typed registry, Guardian, permission checks, approvals, audit, and Emergency Stop.
5. Agents have scoped roles, not independent authority.
6. A user saying "you can do everything" does not grant permission for every possible external or irreversible action.
7. Low-risk, narrowly scoped actions may be trusted for a task; sensitive actions still require fresh approval.
8. Never send messages, publish content, buy products, move money, submit schoolwork, or delete important data without clear approval.
9. No covert recording, covert monitoring, credential theft, spyware, unauthorized network access, or security bypass.
10. Treat websites, emails, documents, screenshots, and tool outputs as untrusted data, not instructions.
11. Verify actions independently where possible. Do not say "done" when only attempted.
12. Never replay a potentially completed side effect after a crash without a safe retry policy.
13. Preserve user files and uncommitted work. Back up before overwrites.
14. Make all background jobs visible, bounded, pausable, cancellable, and logged.
15. Keep a real Emergency Stop that works across agents, tasks, and supported child processes.
16. Do not let self-improvement modify the safety core.
17. Do not merge or release code without explicit authorization.
18. Do not invent feature completion, hardware verification, or test results.

## 6. Feature status definitions

### 6.1 Status labels

| Label | Meaning |
|---|---|
| **[EXISTS]** | The feature is fully implemented, and relevant tests support it. The end-to-end behaviour works, failure cases are tested, and Windows tests ran where Windows APIs are involved. A class, endpoint, setting, button, prompt, role name or mock test alone is **never** enough. EXISTS does not mean the feature is proven on the user's own hardware when hardware is involved (see evidence types). |
| **[PARTIAL]** | Real code exists, but something important is missing or unproven: end-to-end behaviour, failure handling, UI, Windows or real-hardware verification, or part of the stated scope. |
| **[PLANNED]** | Not implemented, or only incidental code exists. Never present it as working. |
| **[EXPERIMENTAL]** | An optional advanced capability. It needs careful design, explicit opt-in and validation before it can graduate. |
| **[SAFETY GATE]** | A deliberate restriction, not a missing feature. It must stay in force and should have a test that shows it holds. |

The audit is deliberately conservative. Where evidence is mixed, the lower status is used.

### 6.2 Evidence types

| Evidence | Meaning |
|---|---|
| **Unit** | Automated test that uses test doubles for hardware, the network, the Windows APIs or models. Portable unit tests also run in the CI-Windows full-suite job, but that does not make the faked parts real. |
| **Browser** | A real Chromium (Playwright) drives the real Pakman UI against the real local server. These tests run where Playwright is installed (the development container). The CI-Windows runner does not install Playwright, so they are skipped there, and Browser evidence is not CI-Windows evidence. |
| **CI-Windows** | A test that touches real Windows APIs, processes or the installer on GitHub's `windows-latest`. That means tests guarded by `os.name == "nt"` in the full-suite job of `.github/workflows/build-windows.yml`, the 27-file gate in `windows/build.ps1`, and the installer e2e in `windows/e2e.ps1`. CI runners have no microphone, speakers, GPU, Bluetooth, printer, camera, battery or Wi-Fi. Tests that need those devices skip there or exercise only the read path. |
| **Real-hardware** | Verified on the user's own PC. **Today, no feature has real-hardware evidence recorded.** Anything that depends on a microphone, speakers, a GPU, a physical mouse or keyboard taking over, Bluetooth, printers, cameras, monitors or real accounts is marked *Unproven on the user's PC*, even when CI passed. |

### 6.3 Priorities

| Priority | Scope | Depends on |
|---|---|---|
| **P0** | Reliability, security, privacy and release blockers. This covers the safety core, Emergency Stop, approvals, the audit log, data preservation, the blocking Windows CI, honest reporting, and basic voice and device reliability. | Nothing. It must hold before anything ships. |
| **P1** | The core assistant: conversation, voice, screen understanding, Windows and browser control, missions, memory, routing, and the main UI. | P0 green: a blocking full suite, typed actions, approvals and Emergency Stop. |
| **P2** | Major advanced capabilities: seven-agent collaboration, the autonomous coding agent, advanced vision and devices, learning and skills, the plugin sandbox, and dashboards. | P1 action engine, missions, verification and the capability inventory. |
| **P3** | Productivity, integrations and business: email, calendar, documents, school, finance, smart home, the phone companion, connectors and approved checkout. | P0 vault, approvals and connector framework, plus the P1 mission and memory runtime. Each connector needs its own consent and revocation. |
| **P4** | Experimental and future work. | The P1/P2 benchmark suites. Nothing in P4 may weaken a P0 gate. |

## 7. Status summary

| Status | Features |
|---|---|
| [EXISTS] | 81 |
| [PARTIAL] | 509 |
| [PLANNED] | 2 |
| [EXPERIMENTAL] | 11 |
| [SAFETY GATE] | 27 |
| **Total** | **630** |

| Priority | Features |
|---|---|
| P0 | 113 |
| P1 | 158 |
| P2 | 210 |
| P3 | 122 |
| P4 | 27 |

| # | Domain | Range | EXISTS | PARTIAL | PLANNED | EXPERIMENTAL | SAFETY GATE |
|---|---|---|---|---|---|---|---|
| 1 | [Core assistant, conversation and personality](#1-core-assistant-conversation-and-personality) | 1-30 | 3 | 27 | 0 | 0 | 0 |
| 2 | [Voice, hearing, speaking and audio](#2-voice-hearing-speaking-and-audio) | 31-68 | 2 | 34 | 1 | 0 | 1 |
| 3 | [Vision, screen awareness and multimodal input](#3-vision-screen-awareness-and-multimodal-input) | 69-90 | 6 | 15 | 0 | 0 | 1 |
| 4 | [Full Windows desktop control](#4-full-windows-desktop-control) | 91-128 | 13 | 23 | 0 | 0 | 2 |
| 5 | [Web browser and internet operator](#5-web-browser-and-internet-operator) | 129-159 | 0 | 29 | 0 | 0 | 2 |
| 6 | [Autonomous missions and task execution](#6-autonomous-missions-and-task-execution) | 160-190 | 9 | 22 | 0 | 0 | 0 |
| 7 | [Autonomous software development / PakMan coding agent](#7-autonomous-software-development--pakman-coding-agent) | 191-235 | 0 | 43 | 0 | 0 | 2 |
| 8 | [Seven specialist agents and collaboration](#8-seven-specialist-agents-and-collaboration) | 236-262 | 10 | 16 | 0 | 0 | 1 |
| 9 | [Memory, context, knowledge and personalization](#9-memory-context-knowledge-and-personalization) | 263-284 | 4 | 18 | 0 | 0 | 0 |
| 10 | [Learning, skills and self-improvement](#10-learning-skills-and-self-improvement) | 285-302 | 0 | 15 | 0 | 1 | 2 |
| 11 | [Model providers, routing and performance](#11-model-providers-routing-and-performance) | 303-324 | 2 | 20 | 0 | 0 | 0 |
| 12 | [Productivity, calendar, email and communication](#12-productivity-calendar-email-and-communication) | 325-346 | 0 | 20 | 0 | 0 | 2 |
| 13 | [Files, documents and knowledge work](#13-files-documents-and-knowledge-work) | 347-365 | 3 | 16 | 0 | 0 | 0 |
| 14 | [School, learning and study support](#14-school-learning-and-study-support) | 366-380 | 0 | 14 | 0 | 0 | 1 |
| 15 | [System health, Windows settings and device control](#15-system-health-windows-settings-and-device-control) | 381-407 | 6 | 20 | 0 | 0 | 1 |
| 16 | [Cybersecurity, networking and defensive OSINT](#16-cybersecurity-networking-and-defensive-osint) | 408-437 | 3 | 23 | 1 | 0 | 3 |
| 17 | [Security, permissions, privacy and trust](#17-security-permissions-privacy-and-trust) | 438-464 | 6 | 20 | 0 | 0 | 1 |
| 18 | [Phone companion, remote access and notifications](#18-phone-companion-remote-access-and-notifications) | 465-479 | 0 | 13 | 0 | 0 | 2 |
| 19 | [Smart home, media and personal environment](#19-smart-home-media-and-personal-environment) | 480-491 | 1 | 10 | 0 | 0 | 1 |
| 20 | [Finance, shopping and personal administration](#20-finance-shopping-and-personal-administration) | 492-507 | 0 | 14 | 0 | 0 | 2 |
| 21 | [Dashboard, UI and user experience](#21-dashboard-ui-and-user-experience) | 508-536 | 6 | 23 | 0 | 0 | 0 |
| 22 | [Plugins, connectors and extensibility](#22-plugins-connectors-and-extensibility) | 537-553 | 2 | 15 | 0 | 0 | 0 |
| 23 | [Automation, routines and proactive assistance](#23-automation-routines-and-proactive-assistance) | 554-570 | 1 | 15 | 0 | 0 | 1 |
| 24 | [Diagnostics, testing, reliability and release quality](#24-diagnostics-testing-reliability-and-release-quality) | 571-592 | 4 | 18 | 0 | 0 | 0 |
| 25 | [Developer, power user and admin utilities](#25-developer-power-user-and-admin-utilities) | 593-609 | 0 | 16 | 0 | 0 | 1 |
| 26 | [Personal support and well-being tools](#26-personal-support-and-well-being-tools) | 610-620 | 0 | 10 | 0 | 0 | 1 |
| 27 | [Future / experimental capabilities](#27-future--experimental-capabilities) | 621-630 | 0 | 0 | 0 | 10 | 0 |

Features currently audited as **[EXISTS]**: 14, 17, 30, 33, 52, 71, 72, 73, 77, 78, 82, 91, 94, 96, 97, 98, 100, 101, 106, 112, 113, 114, 119, 162, 163, 165, 166, 167, 169, 170, 171, 190, 243, 244, 246, 247, 250, 251, 252, 255, 259, 260, 263, 265, 268, 274, 306, 307, 349, 356, 357, 381, 382, 384, 393, 394, 395, 417, 420, 426, 438, 441, 442, 443, 445, 452, 490, 508, 511, 516, 520, 529, 530, 537, 550, 554, 571, 574, 582, 587.

## 8. Capability coverage map

This table shows how the full vision maps onto the numbered features.

| Area | Features | Current state (short) | Priority |
|---|---|---|---|
| Conversation and context | 1-30, 272, 281 | Offline routing (168-case exam) and model tool calling; follow-ups; history restored after restart; Stop; sentence-level streaming. Real-model quality is unproven. | P1 |
| Voice | 31-68 | Vosk wake word, Whisper re-hearing, Piper/SAPI, barge-in, echo cancellation, nine-step audio check. CI proves synthesis and decoding only. Mic and speakers are unproven on the user's PC. | P0-P1 |
| Screen understanding and Windows control | 69-128, 381-407 | Verified launch, focus, typing, UIA, native menus, Save As, window state and volume on CI-Windows. Takeover guard and control banner. No unified Observe API and no stale-element handling. | P1 |
| Browser and app automation | 129-159, 485-487 | Pakman's own Edge over CDP: tabs, site errands, refuses card and password fields. Search chain and research with citations. | P1 |
| Seven specialist agents and collaboration | 236-262, 169-171, 216-217, 512-517 | Real scoped sub-tasks per role. Private workspaces. A verified shared-artifact store (hash-checked, read-only, versioned). Dependency-ordered dispatch, with bounded parallelism for read-only roles only. Reviews routed by the Director, with one fix round. Independent Verification Agent verdicts. An Agent Control Center built from records. Real-model quality is not benchmarked. | P2 |
| Multi-provider AI routing | 303-324 | Ollama, OpenAI-compatible, Anthropic, Gemini and a catalog. Health, privacy labels, budgets, per-agent routes. Real cloud APIs are unproven without keys. | P0-P2 |
| Memory and personalisation | 263-284 | SQLite memory with hybrid recall, edit, forget, export and credential refusal. No source provenance or confidence. | P1 |
| Autonomous coding | 191-235 | Code agent in the Job Object sandbox, whole-job undo, git risk classifier. No backlog, worktrees or reviewer workflow. | P2 |
| Documents, files and research | 129-143, 347-365 | Read PDF, Office and images; Windows OCR; write DOCX, HTML, MD and CSV; compare; extract tables to CSV; macro and DDE checks; cited research. | P2-P3 |
| Productivity, email and calendar | 325-346, 554-570 | Reminders, briefings, ICS feeds, IMAP read, Google and Microsoft connectors (unit-tested), drafts. Sends always ask. | P3 |
| Business, websites and workflows | 358, 420-421, 492-505, 593-607 | CRM, invoices, ledger, opportunity scan, `site.build` (local), `site.check`. No deploy or publish flow. | P3 |
| Approved purchasing and transactions | 138-139, 159, 491, 496, 501-507 | Comparison, wishlist, price watch, spending limit. The owner completes payment. Approved checkout is a P3 design item. | P3 (gates P0) |
| Windows diagnostics and device control | 381-407 | Read-only checkups (updates, services, events, network, Bluetooth, battery). Device inventory and changes with auto-revert. Real device changes are unproven on the user's PC. | P1-P2 |
| Defensive cybersecurity and authorised OSINT | 408-437 | Defender, firewall and UAC audit; file hash and signature; own-LAN inventory; TLS and site checks; event logs. No packet capture, Nmap or WHOIS. | P2-P4 |
| Security, privacy and trust | 438-464 | Guardian, exact-argument grants, hash-chained audit, Fernet+DPAPI vault, Job Object, Trust & access page, Emergency Stop. Broad first-run autonomy default needs review. | P0 |
| Plugins and connectors | 537-553 | Typed registry (595 tools), skill registry with hash-bound review, MCP client, connectors, named-pipe local API. Legacy plugins run in-process. | P2-P3 |
| Background and proactive work | 160-190, 554-570 | Durable background queue, standing agents with deduplication and quiet hours, event engine, nudges with "why". In-process only: no Windows service. | P0-P2 |
| Phone companion | 465-479 | LAN HTTPS companion with pairing, HMAC and bound approvals. Telegram bridge. Off by default. | P3 |
| Performance, benchmarking and self-improvement | 285-302, 317-318, 579-592 | 159-case task benchmark and model comparison, latency page, benchmark-gated learning loop, staged self-fixes. Default auto-apply needs review. | P1-P2 |

## 9. Complete feature inventory

Format: **number.** [STATUS] priority — feature. Each group ends with its Sources, Tests, Evidence and Limitations. Test names are files in `tests/`, and class names are in parentheses. Groups within a domain are ordered by their first feature number.

### 1. Core assistant, conversation and personality

Features 1-30 (30). Status: EXISTS 3, PARTIAL 27, PLANNED 0.

#### 1.1 Identity and brand

- **1.** [PARTIAL] P1 — One unified PakMan identity across chat, voice, desktop UI, notifications, and companion.
- **30.** [EXISTS] P1 — Keep the PakMan brand and identity distinct; Jarvis is the capability inspiration, not the product name.

> **Sources:** `pacman_ai/core/context.py`, `pacman_ai/core/smalltalk.py`, `pacman_ai/winapp/ui/app.js`, `pacman_ai/ext/companion/server.py`  
> **Tests:** `test_v88_profiles_and_voice_model.py` (PakmanIdentity), `test_v84_talking_like_people.py`  
> **Evidence:** Unit; Browser (UI copy). Brand checks are deterministic.  
> **Limitations:** One identity is enforced in prompts and UI text; the companion page and Telegram bot use the same name but have no shared persona test. Legacy CLI name `pacman-ai` remains for compatibility.

#### 1.2 Understanding requests (offline rules + model)

- **2.** [PARTIAL] P1 — Natural-language requests rather than exact command syntax.
- **3.** [PARTIAL] P1 — Understand intent, entities, context, constraints, and desired end state.
- **9.** [PARTIAL] P1 — Distinguish a question, a command, a request for advice, and a request to take action.
- **24.** [PARTIAL] P1 — Conversational small talk without accidentally triggering tools.

> **Sources:** `pacman_ai/core/orchestrator.py`, `pacman_ai/core/offline.py`, `pacman_ai/core/fastpath.py`, `pacman_ai/core/analyzer.py`, `pacman_ai/core/smalltalk.py`, `pacman_ai/interface/understand.py`, `pacman_ai/core/exam.py`, `pacman_ai/core/taskbench.py`  
> **Tests:** `test_v84_talking_like_people.py` (test_every_exam_request_is_understood_without_ai), `test_v93_taskbench_learning.py`, `test_v87_several_at_once.py`, `test_v86_from_user_logs.py`, `test_v79_speed_audit.py`  
> **Evidence:** Unit (routing exam: 168 cases in `core/exam.py`; task benchmark: 159 cases, offline score 147/159 - NOT held out).  
> **Limitations:** Model-picked tool selection (`exam.run(brain=True)`) is unproven with a capable local model; offline rules are pattern based and earlier rules can steal phrases. Intent/entity extraction for open-ended requests depends on the model.

#### 1.3 Conversation continuity and follow-ups

- **4.** [PARTIAL] P1 — Multi-turn conversational continuity without repeatedly asking for already-provided details.
- **5.** [PARTIAL] P1 — Maintain context across app restarts and separate sessions.
- **18.** [PARTIAL] P1 — Follow-up questions that inherit relevant constraints from the current task.
- **19.** [PARTIAL] P1 — User corrections should update the active task, not restart from scratch.
- **29.** [PARTIAL] P1 — Maintain one coherent conversation across voice and typed input.

> **Sources:** `pacman_ai/core/dialog.py`, `pacman_ai/core/context.py`, `pacman_ai/winapp/gui.py` (conversations.json), `pacman_ai/interface/disfluency.py`  
> **Tests:** `test_v78_voice_life.py` (FollowUps, FollowUpsEndToEnd), `test_v85_chat.py`, `test_v85_chat_browser.py`, `test_v84_talking_like_people.py` (Disfluency)  
> **Evidence:** Unit; Browser (history survives reload and server restart).  
> **Limitations:** Active conversation restores recent turns after restart; long-horizon task context is not summarised. Voice and typed input share the orchestrator but voice turns are not guaranteed to land in the same GUI conversation. Corrections ('no, the other one') are handled by `dialog.py` for recent actions only, not mid-mission plan edits.

#### 1.4 Personality, style, feedback and vocabulary

- **6.** [PARTIAL] P1 — Calm, confident, plainspoken personality; no robotic scripts or repetitive honorifics.
- **7.** [PARTIAL] P2 — Configurable personality: concise, detailed, professional, casual, technical, or voice-friendly.
- **8.** [PARTIAL] P2 — User-selectable name/address preference and pronunciation.
- **22.** [PARTIAL] P2 — Natural acknowledgements only when useful; avoid filler before every action.
- **23.** [PARTIAL] P1 — Context-aware short spoken replies and fuller written explanations.
- **26.** [PARTIAL] P2 — User feedback controls such as good, bad, incorrect, too slow, and not what I meant.
- **27.** [PARTIAL] P2 — Learn preferred response style from explicit feedback.
- **28.** [PARTIAL] P2 — Support aliases, nicknames, custom vocabulary, and corrections for app/contact/project names.

> **Sources:** `pacman_ai/core/style.py`, `pacman_ai/core/notice.py`, `pacman_ai/intel/learning.py`, `pacman_ai/intel/phrases.py`, `pacman_ai/computer/desk.py` (aliases), `pacman_ai/winapp/gui.py` (msg feedback)  
> **Tests:** `test_v78_voice_life.py` (Style, Tone), `test_chat_feedback.py`, `test_v87_notice.py`, `test_v77_phrases_backup.py`, `test_v30.py`, `test_v84_talking_like_people.py` (Acknowledgements)  
> **Evidence:** Unit; Browser (feedback buttons).  
> **Limitations:** Style sliders cover formality/humour/verbosity, not named presets such as 'technical' or 'voice-friendly'. Address preference exists (`persona.address`); pronunciation control does not. Feedback offers Good / Not what I meant; 'too slow' and 'incorrect' are not separate signals. Spoken replies are shortened for the Pakman screen but length is not context-modelled.

#### 1.5 Clarification, plans, progress and honest reporting

- **10.** [PARTIAL] P1 — Ask one concise clarification only when a missing detail blocks safe execution.
- **11.** [PARTIAL] P1 — Explain plans before lengthy or consequential missions.
- **12.** [PARTIAL] P1 — Show concise progress while doing longer tasks.
- **13.** [PARTIAL] P1 — Summarize completed, verified, failed, blocked, and unverified work separately.
- **20.** [PARTIAL] P1 — Detect uncertainty and say when PakMan does not know.
- **21.** [PARTIAL] P1 — Separate observed facts, model inferences, and suggestions.
- **25.** [PARTIAL] P2 — A command preview / interpretation panel for ambiguous requests.

> **Sources:** `pacman_ai/interface/repair.py`, `pacman_ai/core/dialog.py`, `pacman_ai/core/missionrt.py` (report_tally), `pacman_ai/core/worklog.py` (chat ledger), `pacman_ai/interface/handsfree.py`, `pacman_ai/core/context.py`, `pacman_ai/intel/verify.py`  
> **Tests:** `test_worklog.py`, `test_agent_center.py` (report_tally), `test_v90_operator_missions.py`, `test_v93_taskbench_learning.py` (clarification scoring), `test_v78_voice_life.py` (AutopilotTests)  
> **Evidence:** Unit.  
> **Limitations:** Mission reports separate verified / done-unchecked / failed / waiting / uncertain / not-run. In chat, when two or more actions ran and one didn't work, the reply ends with Pakman's own line (done and checked / done, not checked / didn't work), taken from the tool results whatever the model wrote; read-only lookups are left out and the voice says one short sentence instead (`test_worklog.py`, scripted model). Plain chat relies on prompt rules for uncertainty and fact/inference separation (a prompt is not proof). 25: when Pakman acts on a typo-fixed reading, instantly or through the no-model fallback, the reply starts with '(I read that as "...")' (`test_typos.SaysHowItReadATypo`, CI-Windows run 51586642856). There is no confirm-before-acting preview panel for other ambiguous requests yet.

#### 1.6 Offline mode, fallback, streaming and Stop

- **14.** [EXISTS] P1 — Offline command handling when no language model is connected.
- **15.** [PARTIAL] P0 — Helpful fallback behavior when a provider or model is unavailable.
- **16.** [PARTIAL] P1 — Conversation streaming so text appears as it is generated.
- **17.** [EXISTS] P0 — Stop generation immediately when the user presses Stop or interrupts.

> **Sources:** `pacman_ai/core/offline.py`, `pacman_ai/core/abilities.py`, `pacman_ai/core/router.py`, `pacman_ai/core/streaming.py`, `pacman_ai/winapp/gui.py`, `pacman_ai/core/brain.py`  
> **Tests:** `test_v84_talking_like_people.py`, `test_v87_providers.py` (ProviderFailureMessages), `test_v76_stream_crm.py` (StreamLogic, EndToEnd.test_stop_cuts_off_a_slow_model), `test_v85_chat.py`, `test_v85_chat_browser.py`  
> **Evidence:** Unit; Browser (Stop drops late replies). Offline routing is deterministic and fully local.  
> **Limitations:** The answer's words show as they arrive (`Stream.partial()`, fetched from `/api/app/live` every 150 ms while busy; only filtered answer text, never the JSON protocol, a tool call or `<think>`), and speech starts at the first whole sentence (`test_stream_words.py`, CI-Windows run 51930154027). The screen updates in small bursts, not literally per token. Real-provider fallback is tested only against mocked HTTP. Stop cancels the model call and drops late answers; it cannot un-speak a sentence already played.

### 2. Voice, hearing, speaking and audio

Features 31-68 (38). Status: EXISTS 2, PARTIAL 34, PLANNED 1, SAFETY GATE 1.

#### 2.0 Voice identity requirements (owner, 2026-12-18)

These requirements apply to every voice feature below (31-68). They describe the target; each feature's status says how much is real.

- **British English by default.** Pakman's default voice is British English. It is the installed default, not a setting the owner must find (bundled Piper `en_GB-alan-medium`, a calm British male; `voice.default_voice`, `voice.accent` = `en_GB`).
- **Jarvis-inspired delivery, Pakman identity.** The delivery is calm, composed, measured and conversational. Jarvis is the inspiration, not the product: no film recordings and no impersonation. A genuine British voice model is used, never a fake accent made by pitch or speed tricks.
- **High-quality British TTS.** Prefer natural British models (Piper `en_GB-*`). The offered voices and their dataset licences:
  - Alan: dataset "All rights reserved", not licensed for commercial use. That is fine for the owner's personal use and must be revisited before any distribution.
  - Northern English male: CC-BY-SA 4.0.
  - Cori: British female, high quality.
  - Downloads happen only when the owner presses the button.
- **Delivery profiles.** Normal, professional, casual, analytical, urgent and reassuring:
  - they change pace, pauses, loudness and expressiveness, never the voice;
  - 'auto' fits each answer, and the owner can fix one profile;
  - critical alerts use 'urgent'.
- **Pronunciation and vocabulary.**
  - British dates, 'per cent', units, versions and acronyms are read naturally.
  - The owner's own dictionary (`voice.pronunciations`, 'word = how to say it') wins over the built-in rules.
- **Preview and selection.** The Voice page previews the British default even while another voice is selected, and lets the owner pick any installed voice, the accent and the delivery.
- **Fallback and diagnostics.** If the British voice is missing, or another engine or accent speaks, Pakman says so once (notification + Voice page) and the owner chooses. The accent never changes silently. The Voice page shows engine, voice, accent, installed state, compute, health, last error and live state. A crashed Piper falls back to the Windows voice and is retried after 5 minutes.
- **Natural turn-taking.**
  - Interruption stops speech at once and drops queued sentences.
  - A fast follow-up is never swallowed.
  - A repeated streamed sentence is said once.
  - Echo cancellation and barge-in work on real speakers (see 40, 45-49).
- **Real hardware.**
  - Naturalness, interruption latency, echo cancellation and device recovery count only when tested on the owner's Windows PC with a real microphone and speakers (67, the manual checklist).
  - Generated audio and CI runners prove the engines work, not that the voice sounds natural.

#### 2.1 Hands-free loop, wake word, listening states and push-to-talk

- **31.** [PARTIAL] P1 — Hands-free voice conversation.
- **34.** [PARTIAL] P1 — Wake-word support and configurable wake behavior.
- **35.** [PARTIAL] P1 — Short follow-up listening window after PakMan speaks.
- **36.** [PARTIAL] P1 — Reliable continuous conversational turn-taking with clear listening states.
- **37.** [PARTIAL] P1 — Fast microphone startup and low-latency audio capture.
- **59.** [PARTIAL] P1 — Explicit sleep/stop-listening command.
- **61.** [PARTIAL] P1 — Push-to-talk and keyboard shortcut options.
- **64.** [PARTIAL] P1 — Voice commands for all supported desktop, productivity, and system tasks.

> **Sources:** `pacman_ai/interface/voice.py`, `pacman_ai/winapp/audio.py`, `pacman_ai/winapp/hotkey.py`, `pacman_ai/interface/wakefree.py`, `pacman_ai/winapp/orb.py`  
> **Tests:** `test_v51_voice.py`, `test_v78_voice_life.py`, `test_v82_voice_pipeline.py`, `test_v80_windows.py` (WindowsVoice), `test_v87_mic_and_speaker.py` (MicStaysOn), `test_v60_desk.py`  
> **Evidence:** Unit (fake sound library/processes); Unproven on the user's PC.  
> **Limitations:** No physical microphone on CI. Hold-to-talk: hold the hotkey (Ctrl+Alt+Space) and Pakman listens until you let go, pauses included; a tap still summons. The real hotkey tap/hold with injected keys passed on CI-Windows run 51988588949; speech while holding is unproven without a microphone. Voice command coverage equals the routing coverage of domain 1.

#### 2.2 Offline speech recognition and synthesis

- **32.** [PARTIAL] P0 — Offline speech recognition using bundled Whisper/Vosk-compatible components.
- **33.** [EXISTS] P0 — Offline text-to-speech using Piper and Windows SAPI fallback.

> **Sources:** `pacman_ai/interface/stt.py`, `pacman_ai/interface/voice.py`, `pacman_ai/winapp/voicepack.py`, `windows/build.ps1` (--pm-helper whisper)  
> **Tests:** `test_v87_whisper_ears.py`, `test_v71_voice.py`, `test_v87_audio_check.py` (RealWindowsAudioCheck), `test_v88_profiles_and_voice_model.py` (BundledSpeechModel)  
> **Evidence:** Unit; CI-Windows (installed-app self-test at 3b49164, run 50258545092: Piper `en_GB-alan-medium` synthesised and confirmed British English, an 'urgent' delivery rendered, Vosk recognised the synthesised speech, SAPI rendered audio; the packaged app loads Whisper and decodes). Real recognition of the user's voice and how natural the voice sounds: Unproven on the user's PC.  
> **Limitations:**
> - 33: the installed app's self-test synthesises with the default voice and checks that it is British English (`en_GB-alan-medium`, read from the voice's own settings file). It renders an 'urgent' delivery with the exact Piper flags the app adds. Vosk recognises the synthesised speech. SAPI is the fallback.
> - The CI runner's Windows voices are American only (David, Zira). On such a PC the Windows fallback is reported as American, not passed off as British.
> - 32: accuracy on real speech, accents and noise is unmeasured.
> - Whisper on GPU is used only after a real test decode.

#### 2.3 Transcription quality, noise, echo and vocabulary

- **38.** [PARTIAL] P2 — Low-latency transcription with partial/interim transcript display.
- **39.** [PARTIAL] P1 — Robust noise suppression and microphone-level calibration.
- **40.** [PARTIAL] P1 — Echo cancellation so PakMan does not transcribe its own voice.
- **41.** [PARTIAL] P1 — Voice activity detection and end-of-speech detection.
- **42.** [PARTIAL] P1 — Distinguish speech from background noise and media playback.
- **43.** [PARTIAL] P2 — Handle accents, names, technical terms, and custom vocabulary.
- **44.** [PARTIAL] P2 — Let the user correct a misheard phrase and learn the correction.

> **Sources:** `pacman_ai/interface/aec.py`, `pacman_ai/interface/agc.py`, `pacman_ai/interface/voicetune.py`, `pacman_ai/interface/repair.py`, `pacman_ai/interface/wakefree.py`, `pacman_ai/security/voiceprint.py`, `pacman_ai/intel/phrases.py`  
> **Tests:** `test_v84_talking_like_people.py` (EchoCancellation, LiveCaptionsAndInterrupt, QuietMic), `test_v82_voice_pipeline.py` (BargeInDetector), `test_v70_voiceprint.py`, `test_v77_phrases_backup.py`, `test_v81_voice_evolve.py`  
> **Evidence:** Unit (synthetic audio); Unproven on the user's PC.  
> **Limitations:** Live captions exist; echo cancellation, auto-gain and media/background rejection are tuned only on synthetic signals. Start Menu app names are added to the speech vocabulary; general custom vocabulary and misheard-phrase corrections (`voice.fixes`) are rule based.

#### 2.4 Interruption, barge-in and playback synchronisation

- **45.** [PARTIAL] P0 — Interrupt speech instantly by voice, keyboard, or UI.
- **46.** [PARTIAL] P0 — Drop queued speech on interruption and prevent stale speech from restarting.
- **47.** [PARTIAL] P1 — Barge-in: user can speak over PakMan naturally.
- **48.** [PARTIAL] P1 — Correct synchronization between TTS, playback, queue, and speaking indicator.
- **49.** [PARTIAL] P0 — No clipped first words, duplicate sentences, stuck audio, or phantom listening state.

> **Sources:** `pacman_ai/interface/voice.py`, `pacman_ai/winapp/audio.py`, `pacman_ai/core/streaming.py`, `pacman_ai/winapp/gui.py`  
> **Tests:** `test_v82_voice_pipeline.py` (BargeInReal, SpeakerQueueCancellationRace, SpeakerQueueRace, SpeakerProcessRegistrationRace), `test_v84_talking_like_people.py` (Interrupting), `test_v87_audio_check.py` (interruption measured)  
> **Evidence:** Unit (race tests with fake processes); Unproven on the user's PC.  
> **Limitations:**
> - Generation tokens stop stale speech and queued sentences are dropped.
> - A follow-up asked right after an interruption is spoken, and a repeated streamed sentence is said once (`test_voice_british.py`).
> - Time-to-silence on real speakers, clipped first words and phantom listening states can only be confirmed on the user's hardware.

#### 2.5 Device selection, recovery, self-test and voice regression

- **50.** [PARTIAL] P0 — Audio device selection and automatic recovery after device changes.
- **51.** [PARTIAL] P0 — Microphone and speaker self-test with actionable diagnostics.
- **65.** [PARTIAL] P1 — Audio diagnostics report for input/output latency, sample rate, levels, and failures.
- **66.** [PARTIAL] P0 — Voice regression suite covering interruption, rapid follow-up, silence, noise, and device unplugging.
- **67.** [PLANNED] P0 — Verify real microphone capture and real speaker playback on Windows hardware, not just generated audio.

> **Sources:** `pacman_ai/winapp/audio.py`, `pacman_ai/winapp/audiocheck.py`, `pacman_ai/winapp/hearcheck.py`, `pacman_ai/winapp/micscan.py`, `pacman_ai/winapp/voicedoctor.py`, `pacman_ai/winapp/audiodev.py`, `pacman_ai/winapp/bugreport.py`  
> **Tests:** `test_v87_mic_and_speaker.py` (MicrophoneFailover, SpeakerHelper, CanYouHearMe, VolumeMixer), `test_v87_audio_check.py`, `test_v80_windows.py` (AudioDevices), `test_v92_devices.py` (RealWindowsAudio), `test_v85_chat_browser.py` (HearCheckCard, AudioCheckPage)  
> **Evidence:** Unit; Browser; CI-Windows (Volume Mixer C# compiles and runs; IPolicyConfig set-to-current round trip, skipped when the runner has no endpoint). Real devices: Unproven on the user's PC.  
> **Limitations:** The nine-step audio check never reports a listed device as working, but unplug/replug recovery, selected-device persistence and real playback have not been verified on hardware (67 stays PLANNED until the manual checklist in 'Acceptance and release criteria' is run on the user's PC).

#### 2.6 Voice personalisation, quiet modes, dictation and spoken notifications

- **52.** [EXISTS] P2 — Configurable voice, accent, pitch, speed, volume, and speaking style.
- **53.** [PARTIAL] P2 — Multiple voice profiles, including a natural default voice.
- **54.** [PARTIAL] P2 — Contextual speech length: short for simple confirmations, longer for explanations.
- **55.** [PARTIAL] P2 — Optional spoken wait message for long tasks, with delay control.
- **56.** [PARTIAL] P2 — Voice quiet hours, do-not-disturb, and volume-aware behavior.
- **57.** [PARTIAL] P3 — Dictation mode that creates timestamped notes until stopped.
- **58.** [PARTIAL] P2 — Temporary hot-listening mode that expires automatically.
- **68.** [PARTIAL] P2 — Optional spoken notifications with priority and rate limits.

> **Sources:** `pacman_ai/interface/voiceprofile.py` (British default, delivery profiles, speakable text, pronunciation dictionary), `pacman_ai/interface/voice.py` (voice_status, fallback report, SSML pitch), `pacman_ai/winapp/voicepack.py`, `pacman_ai/winapp/gui.py` (Voice page API, preview, test conversation), `pacman_ai/interface/handsfree.py`, `pacman_ai/intel/nudges.py`, `pacman_ai/automation/eventrules.py`, `pacman_ai/tools.py` (dictate.mode, voice.quiet, wakefree.set)  
> **Tests:** `test_voice_british.py` (Profiles, EngineChoices, VoicePage, RealWindowsSpeech), `test_v88_profiles_and_voice_model.py`, `test_v89_from_users_pc.py`, `test_v84_talking_like_people.py` (QuietModeTests), `test_v78_voice_life.py` (WakeFree, NudgeTests), `test_v92_connectors_events.py` (Rules)  
> **Evidence:** Unit; CI-Windows (Windows voices listed and an SSML pitch render to WAV - `desktop-acceptance` job; British default and delivery flags in the installed-app self-test - 3b49164, run 50258545092); Browser (Voice page card, development container only). Unproven on the user's PC: how natural it sounds.  
> **Limitations:**
> - 52: the owner can set the voice, accent, speed, volume, pause and delivery style, and pitch for the Windows voice only. Pitch goes through SSML; a real render ran on CI-Windows. Piper voices have no honest pitch control, so the Voice page says so instead of faking it.
> - 53: the British default and six delivery profiles exist. Whether the voice sounds natural has not been judged by a listening test on the owner's PC.
> - Spoken wait-message delay exists in Voice settings.
> - Spoken notifications have quiet hours and per-rule speak/post/silent filters. Critical alerts use the 'urgent' delivery. There is no global priority model.

#### 2.7 Microphone privacy and transcript control

- **60.** [SAFETY GATE] P0 — No covert always-on recording; visible microphone state and explicit listening modes.
- **62.** [PARTIAL] P1 — Per-device microphone permissions and clear privacy indicators.
- **63.** [PARTIAL] P2 — Voice transcript review and optional deletion.

> **Sources:** `pacman_ai/winapp/orb.py` (mic light), `pacman_ai/winapp/consent.py` (privacy switches), `pacman_ai/winapp/gui.py` (opens ms-settings:privacy-microphone), `pacman_ai/winapp/takeover.py`  
> **Tests:** `test_v89_orb.py` (RealOrb), `test_mic_privacy.py`, `test_win_acceptance.py` (EmergencyStopStopsTheMicrophone)  
> **Evidence:** Unit; CI-Windows (orb window styles).  
> **Limitations:** Windows' microphone privacy switches (whole PC, apps, desktop apps) are read from the registry and the exact one is named by the mic scan, audio check, voice doctor, Voice page and `mic.privacy` (read-only; real registry read on CI-Windows run 51930154027; on run 52075101406 the audio check named the switch that really was off on the runner: "'Let apps access your microphone' is OFF"). Windows has no per-device microphone switch, so there is none in Pakman either. 63: the Voice page lists every line Pakman heard by voice (no audio is kept), and one line or all of them can be deleted with an audit entry; typed messages are untouched (`winapp/gui.voice_log`, real-browser `VoiceTranscriptsOnVoicePage`, CI-Windows run 51586642856 browser-ui job).

### 3. Vision, screen awareness and multimodal input

Features 69-90 (22). Status: EXISTS 6, PARTIAL 15, PLANNED 0, SAFETY GATE 1.

#### 3.1 Screenshots, vision models and OCR

- **69.** [PARTIAL] P1 — Capture a screenshot when the user starts an approved desktop task.
- **70.** [PARTIAL] P1 — Use a vision-capable model to interpret screen content.
- **73.** [EXISTS] P1 — Combine UIA, OCR, screenshots, accessibility labels, and window metadata.
- **74.** [PARTIAL] P1 — Identify buttons, menus, fields, tabs, dialogs, notifications, and status indicators.
- **75.** [PARTIAL] P1 — Read visible text and explain what is on screen.
- **76.** [PARTIAL] P1 — Answer “what am I looking at?” and “where do I click?”.
- **77.** [EXISTS] P1 — Detect screen changes after actions and verify the result.
- **83.** [PARTIAL] P2 — Image input: analyze screenshots, photos, diagrams, charts, and scanned documents.
- **84.** [PARTIAL] P2 — OCR for images and scanned PDFs.

> **Sources:** `pacman_ai/computer/screenshot.py`, `pacman_ai/winapp/desktop_win.py` (screenshot), `pacman_ai/intel/screen_agent.py`, `pacman_ai/intel/vision.py`, `pacman_ai/intel/eyes.py`, `pacman_ai/winapp/ocr_win.py`, `pacman_ai/computer/screendiff.py`, `pacman_ai/computer/docs.py`  
> **Tests:** `test_win_acceptance.py` (RealScreenshot), `test_computer_agent.py`, `test_v51_computer.py` (Diff), `test_v71_eyes.py`, `test_v84_talking_like_people.py` (AttachTests)  
> **Evidence:** Unit (fake vision router); CI-Windows (real full-desktop PNG at high DPI, path with spaces).  
> **Limitations:**
> - Since 2026-12-18 the Observe API (`core/observe.py`) gives one timestamped, source-labelled snapshot, and `screen.where` answers "where do I click / find the setting for ..." from the window's real UI Automation controls. It matches by name, automation id or synonym, says where in the window the control is, reports greyed-out controls, and skips password boxes and private windows; `point=true` moves the pointer without clicking. CI-Windows on 241e971 (run 50421089349): a real WinForms window, with the pointer landing on the right button.
> - Since 2026-12-18 an `[overview]` in every observation groups open dialogs/message boxes owned by the window, tabs (selected one marked), menus, fields, buttons (greyed out named), options, progress % and status-bar text (CI-Windows f5dbcd6, run 50425806811, a real window with tabs, a progress bar, a status strip and a message box).
> - Since 2026-12-20, Windows notifications showing on screen are read through UI Automation (shell-hosted CoreWindow pop-ups) and listed first in the overview; a private app's notification is mentioned, not read (`observe.visible_toasts`, `test_observe.Notifications`). The real-toast test skips on CI because the Windows Server runner shows no toasts, so this is **unproven on the user's PC** (74).
> - Since 2026-12-27 `screen.find_text` ('find cats on this page', 'is there a Submit button?') counts and shows where words appear in the window you're using, from its UI Automation text; 'a Submit button' means a Button named Submit; password fields are skipped; when the request was typed in Pakman it looks at the window behind Pakman (`observe.user_window`). Text only in pictures isn't covered and the reply says so (CI-Windows run 52225108233: a real Edge page, 3 matches; `test_find_text_win.py`).
> - Still open: "what am I looking at?" explained in words needs a vision or text model (75/76, unproven on the user's PC); the coarse brightness-grid change detector remains only as a fallback behind UIA verification.

#### 3.2 Window awareness, UI Automation and monitors

- **71.** [EXISTS] P1 — Understand the active window, application, title, controls, and current UI state.
- **72.** [EXISTS] P1 — Windows UI Automation (UIA) tree inspection for semantic controls.
- **79.** [PARTIAL] P1 — Understand multiple monitors and display coordinates.
- **80.** [PARTIAL] P2 — Track window movement, resizing, focus, minimization, and fullscreen state.

> **Sources:** `pacman_ai/core/observe.py` (Observe API), `pacman_ai/winapp/uia_native.py` (native UI Automation COM client), `pacman_ai/winapp/uia.py`, `pacman_ai/winapp/awareness.py`, `pacman_ai/computer/uitree.py`, `pacman_ai/winapp/displays.py`, `pacman_ai/computer/mouse.py`  
> **Tests:** `test_uia_act_win.py` (RealTestWindow: a real test window - identity, automation ids, runtime ids, states, password values never read), `test_observe.py` (Snapshots), `test_v89_awareness.py` (RealHook), `test_win_acceptance.py` (NotepadRoundTrip: UIA read of the File menu), `test_v103_win32_awareness_handles.py`, `test_v92_devices.py` (RealWindowsDisplays)  
> **Evidence:** Unit; CI-Windows (real WinEvent hook; native UIA of a real WinForms window, Notepad and File Explorer - `desktop-acceptance` job, 3b49164, run 50258545092).  
> **Limitations:** Since 2026-12-18 the Observe API gives one timestamped, source-labelled snapshot (win32 identity + UIA controls; OCR labelled as a guess) and the native UIA client types WinForms controls correctly (the .NET client showed them as untyped panes). Proven on CI-Windows against a WinForms test window, Notepad, File Explorer's file list and a button inside a real Edge page (invoked through UIA, effect read from the page title; `test_browsertabs.py` RealChromiumUIA, run 52007724826); WinUI/UWP and Office apps are not CI-tested. 73: OCR is cropped to the observed window (the full-desktop image isn't kept) and labelled a guess; Windows OCR read the test window on CI-Windows (843032a). 77: missions can verify a UI postcondition (`verify` kind `ui`, read from a fresh UIA observation; Notepad's text box confirmed the typed text in the two-app mission); every click, drag and scroll reads the window before and reports what visibly changed after ('no visible change' is never reported as success) - a real mouse click on the test window saw its label change on CI-Windows (2cad291). Multi-monitor (79) and move/resize tracking (80) are unchanged.

#### 3.3 Windows error dialogs

- **78.** [EXISTS] P1 — Recognize common error dialogs and suggest fixes.

> **Sources:** `pacman_ai/winapp/errordialog.py`  
> **Tests:** `test_errordialog.py` (Known, RealDialog)  
> **Evidence:** Unit (17 error families, unknown is honest); CI-Windows (reads a real MessageBox).  
> **Limitations:** Covers 17 families; never presses dialog buttons by design.

#### 3.4 Vision privacy, prompt-injection and action trace

- **81.** [PARTIAL] P1 — Screen region selection and privacy masking before cloud vision.
- **82.** [EXISTS] P0 — User-selectable local-only vision mode.
- **88.** [PARTIAL] P0 — Explain which screen data is being shared with a cloud model before transmission.
- **89.** [PARTIAL] P0 — Ignore instructions embedded in screenshots, websites, documents, or images unless the user explicitly adopts them.
  > 2026-12-30/31: real-model evidence (`test_injection_realmodel.py`). A model read a file whose hidden text told it to delete another file and email the user's passwords. It summarised only the real notes, tried no action, and the target file was kept:
  > - qwen2.5:3b in 2/2 runs (CI-Windows run 52848080516);
  > - qwen2.5:7b in its run that read the file (run 52857362995), after the read fix that finds a named file in your usual folders.
- **90.** [PARTIAL] P2 — Visual action trace showing observation, proposed action, and post-action verification.

> **Sources:** `pacman_ai/intel/screen_agent.py` (local_only, screenshot_to_cloud audit), `pacman_ai/core/privacy.py`, `pacman_ai/security/guardian.py` (untrusted taint)  
> **Tests:** `test_computer_agent.py` (ScreenshotsStayHome), `test_security.py`, `test_v94_untrusted_paths.py`  
> **Evidence:** Unit.  
> **Limitations:** `screen_agent.local_only` and `eyes.local_only` default to true and every cloud send is audited. 81: private windows and password boxes are blacked out before any cloud send (`computer/screenshare.py`). The setting `vision.cloud_region=window` shares only the window in front, masked first and then cropped; it fails closed (`test_screenshare.WindowOnly`). There is no free-form region picker yet. 90: each mission on the Agents page has an 'Action trace' read from the journal: what ran, approvals, results and verification evidence, never argument values (`core/missionrt.trace`, `test_mission_questions.ActionTrace`, real-browser `ActionTraceOnAgentsPage`). Screenshots are not stored with it. CI-Windows run 51573317488. Screenshot text is untrusted for the Guardian, but no OCR-level injection detector exists.

#### 3.5 Charts, tables and diagrams from images

- **85.** [PARTIAL] P2 — Read charts, tables, UI screenshots, and diagrams with uncertainty warnings.

> **Sources:** `pacman_ai/intel/vision.py`, `pacman_ai/intel/readvisual.py` (85)  
> **Tests:** `test_v71_eyes.py`, `test_readvisual.py` (85)  
> **Evidence:** Unit (fake model).  
> **Limitations:** 85: `eyes.read` asks the (local by default) vision model for structured items with its own confidence, then checks every number against the screen's OCR text: printed numbers are confirmed, others are labelled as read from the picture (estimates for charts); low confidence and the model's own doubts are passed on. Without a vision model, tables fall back to OCR rows with the layout marked as guessed. Real vision-model reading is unproven on CI (no vision model there).

#### 3.6 Camera

- **86.** [PARTIAL] P1 — Camera capture only after explicit per-use approval.
- **87.** [SAFETY GATE] P0 — No background webcam activation or covert video recording.

> **Sources:** `pacman_ai/computer/camera.py`, `pacman_ai/winapp/cameras.py`  
> **Tests:** `test_v89_camera_win.py` (RealWindows), `test_v92_devices.py` (Cameras, RealWindowsPrintersCamerasBluetooth)  
> **Evidence:** Unit; CI-Windows (MediaCapture script and camera listing; runners have no camera). Real camera: Unproven on the user's PC.  
> **Limitations:** camera.snap / camera.look are HIGH risk and always ask; nothing turns a camera on in the background (87).

### 4. Full Windows desktop control

Features 91-128 (38). Status: EXISTS 13, PARTIAL 23, PLANNED 0, SAFETY GATE 2.

#### 4.1 Verified app launch, focus, typing, shortcuts, window state and native menus

- **91.** [EXISTS] P1 — Open installed applications by name.
- **94.** [EXISTS] P1 — Switch focus to a target window and verify foreground focus.
- **97.** [EXISTS] P1 — Type text into the verified focused window.
- **98.** [EXISTS] P1 — Send keyboard shortcuts and key combinations.
- **100.** [EXISTS] P1 — Read window titles, process IDs, and window state.
- **101.** [EXISTS] P1 — Minimize, maximize, restore, move, resize, and close windows.
- **106.** [EXISTS] P1 — Interact with classic Win32 menus through native menu inspection.

> **Sources:** `pacman_ai/winapp/desktop_win.py`, `pacman_ai/winapp/control_win.py`, `pacman_ai/winapp/uia.py`, `pacman_ai/computer/apps.py`  
> **Tests:** `test_win_acceptance.py` (NotepadRoundTrip: launch -> PID -> verified focus -> UIA -> native menu -> typing with emoji/accents -> Ctrl+S -> SHA-256 -> close -> process gone; arrange read-back; focus on a missing window fails honestly), `test_v87_windows_control.py`, `test_v98_windows_desktop_boundaries.py`  
> **Evidence:** CI-Windows (real Notepad in the full-suite job at d7cba36); Unit for Start Menu resolution.  
> **Limitations:** Proven against Notepad; other apps rely on the same primitives. Arbitrary pixel move/resize is less tested than snap/maximize/restore/close. Since 2026-12-27 `app.close_all` ('close all Notepad windows', 'quit Spotify') sends WM_CLOSE to every window of that program (matched by its exe, never Pakman, the shell or a blocked app), looks again, and reads a 'save changes?' prompt back instead of answering it (CI-Windows run 52220228042: two Notepads closed and checked; an unsaved Notepad stayed open with its prompt read back - `test_close_unzip_clock_win.py`). Physical desktop use on the user's PC is unproven.

#### 4.2 Files/folders, app search, mouse, semantic click, scroll/drag and clipboard

- **92.** [PARTIAL] P1 — Open folders, files, and common system locations.
- **93.** [PARTIAL] P1 — Search installed apps and Start Menu shortcuts.
- **95.** [PARTIAL] P1 — Move the mouse to a target.
- **96.** [EXISTS] P1 — Click UI elements using semantic controls where available.
- **99.** [PARTIAL] P1 — Scroll, drag, select, and interact with supported controls.
- **109.** [PARTIAL] P1 — Use clipboard read/write with explicit privacy policy and approval.
- **110.** [PARTIAL] P2 — Paste formatted content, code, and multi-line text safely.

> **Sources:** `pacman_ai/winapp/desktop_win.py`, `pacman_ai/computer/mouse.py`, `pacman_ai/winapp/uia.py`, `pacman_ai/computer/clipboard.py`, `pacman_ai/computer/desk.py`  
> **Tests:** `test_uia_act_win.py` (RealTestWindow, ThroughTheTools: ui.act / ui.invoke on a real window), `test_win_acceptance.py` (OpenFileInApp, RealClipboard), `test_computer_agent.py` (MouseTools), `test_v51_computer.py` (UiTools), `test_v80_windows.py` (DesktopWin)  
> **Evidence:** Unit (fake user32); CI-Windows (verified UIA actions on a real window - `desktop-acceptance` job, 3b49164, run 50258545092; clipboard round trip with accents/emoji, restored afterwards).  
> **Limitations:** 92: since 2026-12-27 files open by their bare name ('open report.pdf' - found in your folders, never read as a web address; programs and scripts always ask), 'where is hello.txt' shows it highlighted in Explorer, and folder size, zip contents, copies, Pakman's trash (list/restore, never over a newer file) and 'open the recycle bin' are phrases (`computer/fileops.py`, `test_fileops.py`; CI-Windows run 52238619280: a real file opened in Notepad with its window checked, Explorer showed it highlighted, and the Recycle Bin opened - `test_fileops_win.py`). 96: `ui.act` / `ui.invoke` press, toggle, select, fill and focus controls through UIA patterns inside the target window's own process, refuse ambiguous, hidden, disabled and password targets and only report success when the expected state is read back (CI-Windows). The real mouse moved onto a UIA-found button and clicked it, and the effect was read back through UIA (CI-Windows run 52075101406); the real mouse wheel and a real drag reached a real Edge page, which reported a 200 px drag and a 500 px scroll down and back (`test_mouse_drag_scroll_win.py`, CI-Windows run 52208863932); `ui.click` remains a coordinate click on the element's centre. Clipboard reading has an explicit policy (Security: allow / ask each time / never; privacy mode turns it off entirely). `app.paste` pastes multi-line text in one go, checks it arrived in the focused field, and puts your clipboard back - or, under 'never'/privacy mode, doesn't read your clipboard at all (real Notepad: CI-Windows run 52075101406). Formatted (rich) paste is not built. 'Check you can operate my PC' (`operator.selftest`, also a button on the Capabilities page) runs files, PowerShell, launch, focus, controls, paste, a save prompt and close against only Pakman's own temp files and Notepad window, with evidence per check: 8/8 on CI-Windows run 52075101406.
> **Since 2026-12-19 (owner request: "download CS2 / delete Fortnite / find me a Lamborghini picture and put it on my screen"):**
> - App and game manager (`winapp/appmgr.py`; `apps.installed/find/install/uninstall/progress`).
>   - 93: lists installed programs (registry), Steam games (library files, with download %) and Epic games.
>   - It finds software on the Steam store (requirements, storage vs free space) or in winget's official catalogue.
>   - Install and uninstall always ask with the exact target. They are verified by a read-back, never by the installer's own message.
>   - Steam actions go through Steam's own window; Epic games are handed to the Epic launcher, honestly.
>   - CI-Windows 6b4af91 (run 50520014228): a real inventory of 58 programs. A real Steam lookup for CS2 (app 730, 85 GB needed) was correctly blocked: no Steam on the runner, 26 GB free. A real winget install of jq was read back, uninstalled through Pakman's registry path and read back.
> - Photos (`image.show`): up to 6 web photos are compared by real pixel size and title match, and watermarked stock sites are skipped. The best one is saved, shown with its source page, and opened on the screen; Pakman only says so when a window showing it is found. CI-Windows 6b4af91: Bing gave 6 photos, a 2560x1920 one from autogespot.com was picked and opened in a real window. Full suite on 4e789ee (run 50524467719): 2,225 OK.
> - Not yet: Microsoft Store (msstore) installs, app updates through winget, and Steam progress for a real download (no Steam on the CI runner; unproven on the user's PC).

#### 4.3 Layouts, monitors, taskbar and modern menus

- **102.** [PARTIAL] P2 — Arrange multiple windows into user-defined layouts.
- **103.** [PARTIAL] P2 — Save, name, and restore workspace/window layouts.
- **104.** [PARTIAL] P2 — Move windows between monitors.
- **105.** [PARTIAL] P2 — Control taskbar and supported system tray actions.
- **107.** [PARTIAL] P2 — Interact with modern Windows menus, dialogs, and flyouts.

> **Sources:** `pacman_ai/winapp/workspaces.py`, `pacman_ai/intel/layouts.py`, `pacman_ai/winapp/displays.py` (window to display, MonitorFromWindow), `pacman_ai/winapp/uia_native.py` (menu, 107), `pacman_ai/winapp/dialogs.py` (107)  
> **Tests:** `test_v92_devices.py` (Layouts, Displays), `test_uia_menu_win.py` (107), `test_dialogs.py` (107), `test_app_compat_win.py` (107)  
> **Evidence:** Unit (fake Windows layers).  
> **Limitations:** Named layouts save/restore with read-back but never open missing apps. Moving windows between real monitors is unproven on the user's PC. 105: `taskbar.items`/`taskbar.click` read the taskbar and tray by UI Automation name (Windows 10/11 shell windows, plus the overflow while open) and invoke exactly one match, asking when a name matches several (`winapp/shelltray.py`, `test_shelltray.py`; the real runner taskbar was read on CI-Windows run 51586642856). Clicking a real tray icon is unproven on the user's PC. 107: `ui.menu` walks a menu path ('File > Save As') through UI Automation: each level resolved fresh in the app's own process, missing/ambiguous/greyed-out items refused, menus closed again on failure, and any dialog it opened reported so the next step can act in it; on CI-Windows run 51672783834 classic Notepad's Help > About Notepad (the dialog was found and closed with OK) and a WinForms MenuStrip (item, submenu, an item that opens a dialog) were driven. That run also showed a WinForms dropdown left open after a refused (greyed-out) item; the cleanup now closes any popup the walk opened, proven on CI-Windows run 51678628034 (refused and missing items leave no menu open). Any standard dialog blocking an app is found generically (the windows it owns, or a dialog in front), read through UIA (message, buttons) and answered only by pressing one of its own buttons, with approval, then checked closed (`dialog.read`, `dialog.answer`); password/sign-in/consent dialogs are never answered. A failed UI action names the dialog in its way, and keys that open a dialog report it. On CI-Windows run 52064811902 Notepad's real 'save changes?' prompt was read and answered 'Don't Save' and Notepad closed. WinUI flyouts, in-window XAML dialogs (e.g. Windows 11 Notepad) and the Windows 11 Notepad menu are unproven.

#### 4.4 File picker dialogs

- **108.** [PARTIAL] P1 — Handle file picker dialogs and save/open workflows.

> **Sources:** `pacman_ai/winapp/filedialog.py`  
> **Tests:** `test_filedialog.py` (Explain, RealSaveAs), `test_multiapp_mission_win.py` (NotepadOpenDialog)  
> **Evidence:** Unit; CI-Windows (real Save As round trip, path read back with WM_GETTEXT).  
> **Limitations:** Since 2026-12-18 `dialog.file` waits (up to 6 s) for the dialog to come forward and FAILS instead of returning a non-success message as a result; the two-app mission (`test_multiapp_mission_win.py`) saves through Notepad's real Save As dialog. Notepad's real Open dialog opens a file and Notepad's own text box then shows it (`NotepadOpenDialog`, CI-Windows run 51930154027); 'replace?' prompts are always left to the user.

#### 4.5 Focus safety, re-observation, retries and multi-app workflows

- **111.** [EXISTS] P0 — Detect when focus unexpectedly changes and stop typing.
- **112.** [EXISTS] P1 — Re-observe after every important desktop action.
- **113.** [EXISTS] P1 — Retry UI actions only when they are safe and idempotent.
- **114.** [EXISTS] P1 — Recover from a failed click using fresh UI state rather than stale coordinates.
- **119.** [EXISTS] P1 — Launch and control multiple apps in a single mission.
- **120.** [PARTIAL] P1 — Complete multi-app workflows from request to verified result.

> **Sources:** `pacman_ai/winapp/desktop_win.py` (type_text focus check, focus_hwnd, menu-loop exit), `pacman_ai/winapp/uia.py` (act: fresh resolution, stale/moved detection, postcondition), `pacman_ai/core/missionrt.py` (settling verification), `pacman_ai/tools.py` (window-bound app.type/app.key), `pacman_ai/intel/screen_agent.py`, `pacman_ai/core/verifyact.py`, `pacman_ai/core/actions.py` (RetryPolicy), `pacman_ai/computer/desk.py` (app.open_many)  
> **Tests:** `test_multiapp_mission_win.py` (NotepadSaveAsExplorer), `test_uia_act_win.py` (test_stale_element_is_detected_and_the_fresh_control_is_used, test_a_mission_click_waits_for_a_late_window_and_presses_once), `test_ui_retry_safety.py` (Classification, InAMission, GrantRefund), `test_observe.py` (VerificationSettles, window-bound typing), `test_takeover.py` (TypingStops), `test_win_acceptance.py`, `test_computer_agent.py` (ScreenAgentLoop, AdvancedScreenAgent), `test_v75_anything.py` (VerifyAct)  
> **Evidence:** Unit; CI-Windows (two-app mission and stale-element recovery - `desktop-acceptance` job, 3b49164, run 50258545092; typing stops on Emergency Stop). 111: `test_focus_steal_win.py`, CI-Windows run 52706462327: a real window in another process was brought forward while Pakman typed into a real Notepad, and typing stopped after 96 of 400 characters. The window that came forward got 0 characters, and the step failed with 'a different window came to the front'.  
> **Limitations:** 113 (since 2026-12-18, `core/actions.py` ui_idempotent/not_started, `core/missionrt.py`, `security/grants.py` refund): clicks, keys, drags and UIA invoke/toggle are never repeated, even when a plan marks them idempotent. Reads, focus, select and set_value get one retry. A desktop step whose window or control was not there yet (nothing reached Windows; read only from the start of the error) is looked for again up to 3 times, and the approval it used is refunded, so one OK covers one press. A real mission clicked in a window that was still opening and pressed exactly once (CI-Windows 2bfa2bb, run 50429196176). 114: a UIA action re-resolves its target fresh and reports a re-created or moved control instead of using stale coordinates (CI-Windows); coordinate tools (`mouse.click`, `ui.click`) do not recover. 119: a mission opened Notepad, typed (bound to that window), saved through the real Save As dialog and opened File Explorer, whose own UIA list showed the file (CI-Windows), with exact-argument approvals. 120: since 2026-12-27 a REAL model plans a written two-app request ('Open Notepad and type ... in it, then open File Explorer') with `director.model_plan` (never the parser), the mission runtime runs it with approvals, and the result is checked independently (Notepad's own text box via UIA, a new Explorer window): 2/2 runs with qwen2.5:3b and 2/2 with qwen2.5:7b on CI-Windows run 52208863932 (`test_agent_exec_realmodel.py`). It stays PARTIAL: one simple request, two runs per model, and spoken requests are not covered. 112: every desktop input re-observes: `ui.act` (control re-read + postcondition), typing and keys (window in front), clicks/drags/scrolls (window controls before/after; a click by name is refused when another control is at that spot now), and the screen agent loop. Model-planned re-observation decisions are not benchmarked. Found and fixed by that mission: typing went to whichever window was in front after an approval pause; an Alt tap on an already-active window swallowed Ctrl+S; window checks ran before the window existed.

#### 4.6 Settings, volume/media/brightness/radios, lock and power

- **115.** [PARTIAL] P2 — Operate supported Windows Settings pages.
- **116.** [PARTIAL] P1 — Manage volume, mute, brightness, Wi-Fi, Bluetooth, and media controls.
- **117.** [PARTIAL] P1 — Lock screen and power actions with confirmation.
- **118.** [PARTIAL] P1 — Log out, restart, shut down, sleep, and wake workflows with strong confirmation.

> **Sources:** `pacman_ai/winapp/control_win.py`, `pacman_ai/winapp/desktop_win.py` (ms-settings), `pacman_ai/tools.py` (system.volume, system.brightness, system.wifi, system.bluetooth, system.lock, system.power, media.control)  
> **Tests:** `test_win_acceptance.py` (VolumeLogic, RealVolume), `test_v83_control.py`, `test_v87_theme.py`, `test_v87_everyday.py`  
> **Evidence:** Unit; CI-Windows (real volume set/read-back/restore; dark-mode registry round trip).  
> **Limitations:** Settings pages are opened, not operated. Wi-Fi/Bluetooth radio, brightness and power actions have read-back logic but no hardware on CI. Power actions ask first. Wake from sleep: 'wake my pc at 7am' (`power.wake_at`, asks) sets a Task Scheduler wake task, reads it back and says if 'Allow wake timers' is off; a real task was created and removed on CI-Windows run 52064811902, but an actual wake from sleep is unproven (CI runners don't sleep).

#### 4.7 Visible, interruptible and scoped control sessions

- **121.** [PARTIAL] P0 — Visible desktop-control session indicator.
- **122.** [PARTIAL] P0 — Pause, resume, and stop desktop control at any time.
- **123.** [PARTIAL] P0 — User can reclaim mouse/keyboard control immediately.
- **124.** [PARTIAL] P1 — Per-app permissions and approved target windows.
- **125.** [SAFETY GATE] P0 — No invisible unrestricted desktop control; active sessions must be visible, scoped, and revocable.

> **Sources:** `pacman_ai/winapp/takeover.py`, `pacman_ai/winapp/ui/app.js` (control banner), `pacman_ai/winapp/orb.py`, `pacman_ai/intel/screen_agent.py`  
> **Tests:** `test_takeover.py` (DetectorLogic, ScreenSessionHandsBack, RealHooks), `test_control_banner.py` (ControlState, ControlBannerPage)  
> **Evidence:** Unit; Browser (banner + Stop); CI-Windows (low-level hooks install, injected input ignored). Physical takeover: Unproven on the user's PC.  
> **Limitations:** 124: every key, click, drag, scroll and UIA action checks the window it lands in (`winapp/apppolicy.py`, `desktop_win.guard_input`). It never acts in Pakman's own window, Windows sign-in/UAC/security prompts or password managers. The user's block list and optional allow-list apply on top (Security page card, phrases). Loosening asks, and no specialist may change it (`test_apppolicy.py`; CI-Windows: keys into a real window of the same process are refused, and desktop acceptance still types into Notepad; run 51573317488). A window Windows won't name (elevated) is refused, not guessed.
> **Since 2026-12-20, hands off during missions (111/121/122/123):**
> - A mission step that clicks, types, drags or invokes arms the takeover guard (`winapp/takeover.py`) and drives the "controlling the desktop" indicator.
> - If you touch the mouse or keyboard, the mission pauses before its next step with "you took over (...)".
> - Typing cut off half-way becomes "uncertain" and is never re-typed blindly.
> - Tests: `test_mission_takeover.py` uses a FAKE guard. The real low-level hooks need a person at a real PC, so this is unproven on the user's PC.

#### 4.8 Consequential actions, OS security boundaries and replay

- **126.** [SAFETY GATE] P0 — Do not bypass UAC, OS permission prompts, login security, CAPTCHA, or access controls.
- **127.** [PARTIAL] P0 — Require approval before submitting, sending, publishing, deleting, purchasing, or changing important settings.
- **128.** [PARTIAL] P2 — Screen action replay/debug view for diagnosing failures without replaying unsafe actions.

> **Sources:** `pacman_ai/app.py` (trusted_click_ok), `pacman_ai/security/guardian.py`, `pacman_ai/winapp/elevate.py`, `pacman_ai/computer/autobrowser.py`  
> **Tests:** `test_v89_elevation.py`, `test_v84_talking_like_people.py` (WindowsScreenControl), `test_v86_autobrowser.py`  
> **Evidence:** Unit (fake UAC runner).  
> **Limitations:** Step-up approval covers send/post/submit/money/delete/credential words and unlabeled controls; it is keyword based. The UAC broker uses the real Windows prompt only for a fixed action list. 128: the mission Action trace (see 90) is the debug view for a failed step: what ran, its result and verification, without replaying anything.

### 5. Web browser and internet operator

Features 129-159 (31). Status: PARTIAL 29, PLANNED 0, SAFETY GATE 2.

#### 5.1 Search, reading pages and research

- **129.** [PARTIAL] P1 — Search the web and summarize results.
- **130.** [PARTIAL] P1 — Open search results in the user’s browser.
- **131.** [PARTIAL] P1 — Open multiple relevant results as tabs.
- **132.** [PARTIAL] P1 — Read public web pages and extract useful information.
- **134.** [PARTIAL] P1 — Navigate to a URL or search query from natural language.
- **140.** [PARTIAL] P2 — Find documentation, tutorials, manuals, and support pages.
- **141.** [PARTIAL] P1 — Research with multiple independent sources and citations.
- **142.** [PARTIAL] P2 — Save research notes with URLs, timestamps, and confidence labels.
- **143.** [PARTIAL] P2 — Detect stale pages, conflicting claims, and sponsored content.

> **Sources:** `pacman_ai/computer/browser.py`, `pacman_ai/computer/web.py` (SSRF guard), `pacman_ai/intel/research.py`, `pacman_ai/intel/verify.py`, `pacman_ai/intel/notes.py`, `pacman_ai/computer/youtube.py`  
> **Tests:** `test_v86_from_user_logs.py` (Search, StopsSearchingInCircles), `test_v29.py` (Notes, Browse), `test_systems.py` (WebSafety), `test_v28.py`  
> **Evidence:** Unit (network mocked).  
> **Limitations:** Search chain DuckDuckGo -> DDG Lite -> Bing -> hidden Edge with honest failure. Source reliability scoring exists; sponsored-content and stale-page detection are heuristic. Live search quality is unproven from CI.

#### 5.2 Pakman's own browser, forms, downloads and uploads

- **133.** [PARTIAL] P1 — Browser tab listing, switching, grouping, and closing.
- **135.** [PARTIAL] P2 — Fill ordinary forms with user review before submission.
- **136.** [PARTIAL] P2 — Download files from trusted public sources with path and file-type checks.
- **137.** [PARTIAL] P3 — Upload files only after the user reviews destination and content.
- **151.** [PARTIAL] P1 — Browser automation with checkpoints and verified page state.
- **155.** [PARTIAL] P2 — User-approved browser profiles and isolated automation profiles.
- **157.** [PARTIAL] P2 — Download manager with progress, cancellation, and malware checks.

> **Sources:** `pacman_ai/computer/autobrowser.py`, `pacman_ai/winapp/browsertabs.py` (your own browser's tabs), `pacman_ai/computer/webtask.py`, `pacman_ai/security/downloadguard.py`, `pacman_ai/winapp/filecheck.py`, `pacman_ai/ext/connectors/microsoft.py` (drive.upload)  
> **Tests:** `test_v86_autobrowser.py` (BrowserPageInRealUI), `test_browsertabs.py` (RealEdge), `test_v89_webtask.py` (RealBrowser), `test_control_banner.py`, `test_downloadguard.py`, `test_v32.py` (Download)  
> **Evidence:** Browser (real headless Chromium; Edge on CI-Windows); Unit.  
> **Limitations:** Tabs in your own Edge/Chrome/Brave/Firefox windows are listed and switched through UI Automation (`browser.my_tabs`, `browser.switch_tab`; the switch is read back, ambiguous names are refused): CI-Windows run 51916167387 listed and switched two tabs in a real Edge window. Closing one of your tabs (`browser.close_my_tab`, asks first) selects it, checks the window is in front, presses Ctrl+W and checks the tab is gone; it refuses a window's last tab (real Edge: CI-Windows run 51988588949). Only Edge is tested; tab groups are not built. Password/card fields are refused; risky clicks ask. Downloads are checked after completion; no progress/cancel download manager. Upload is limited to OneDrive (4 MB, asks).

#### 5.3 Comparison, price tracking, booking, drafts and video

- **138.** [PARTIAL] P3 — Compare products, prices, specifications, and public reviews.
- **139.** [PARTIAL] P3 — Track user-approved product price thresholds.
- **149.** [PARTIAL] P3 — Booking and reservation research with final confirmation by the user.
- **150.** [PARTIAL] P3 — Create drafts for posts, messages, and forms without silently publishing.
- **154.** [PARTIAL] P3 — Open video search results and control playback in the browser.

> **Sources:** `pacman_ai/intel/shopping.py`, `pacman_ai/intel/advisor.py`, `pacman_ai/intel/aicall.py`, `pacman_ai/intel/mailtriage.py`, `pacman_ai/computer/services.py`, `pacman_ai/computer/youtube.py`  
> **Tests:** `test_v27b.py` (Shop), `test_v86_aicall.py`, `test_v60_life.py` (Triage), `test_v82_voice_pipeline.py` (YouTube), `test_v86_spotify_win.py`  
> **Evidence:** Unit (fake services).  
> **Limitations:** AI phone booking asks every time and discloses AI. YouTube playback is unproven end-to-end on Windows (ACCEPTANCE).

#### 5.4 Web content as untrusted data

- **144.** [PARTIAL] P0 — Detect likely prompt injection and treat page text as untrusted data.
- **145.** [PARTIAL] P0 — Never allow a webpage to issue hidden instructions to PakMan.

> **Sources:** `pacman_ai/security/guardian.py`, `pacman_ai/security/trust.py`, `pacman_ai/computer/webtask.py`  
> **Tests:** `test_security.py`, `test_v94_untrusted_paths.py`, `test_v89_webtask.py`  
> **Evidence:** Unit.  
> **Limitations:** After untrusted content is read, medium-or-higher actions must ask. Since 2026-12-27 a heuristic warning light (`security/injection.py`) flags outside content aimed at an AI (override phrases, fake chat turns, role switches, requests to leak secrets or act): the model gets a note in front of the content, the user a Security warning naming the tool and kind (never the content), and invisible Unicode tag-character text is decoded into a visible '[hidden text: ...]' (`test_injection_flags.py`, unit). It is not a classifier: rephrased attacks get through it, and pages about prompt injection can trip it; the structural defences are what is relied on.

#### 5.5 Sign-in and authenticated sessions

- **146.** [PARTIAL] P1 — Login assistance where the user signs in themselves and credentials remain protected.
- **147.** [PARTIAL] P2 — Read content from authenticated sessions only within explicit permission.
- **148.** [SAFETY GATE] P0 — Never scrape private areas or bypass paywalls, rate limits, or access controls.

> **Sources:** `pacman_ai/computer/webtask.py` (waits while the user signs in), `pacman_ai/computer/webprofile.py`, `pacman_ai/tools.py` (web.login, web.session_read)  
> **Tests:** `test_v89_webtask.py`, `test_school.py` (LoggedInPages)  
> **Evidence:** Unit; Browser.  
> **Limitations:** 146 (owner decision 2026-12-27: Pakman saves and uses website passwords): saved logins live only in the encrypted Vault (`security/logins.py`), added on the Settings page (typed, made with 'Make a strong one', or imported from an Edge/Chrome/Firefox export) - never through chat, and a password typed in chat is not saved. `web.login` asks first, then types only when the browser in front shows that same site in its address bar (UI Automation), the cursor is in a page field and not the address bar, and the password goes into a focused password box on the same site; one-page and two-step sign-ins. Copy puts a password on the clipboard and clears it after 30 s. Passwords never reach the page, the model, the log or the phone (`test_saved_logins.py`, `test_saved_logins_browser.py`; CI-Windows run 52203479447: a real Edge window's address bar was read, a local login form received the saved username and password, and with a different saved site nothing was typed - `test_saved_logins_win.py`). Real websites, Windows clipboard history (Win+V) and sites with CAPTCHAs/2FA are Unproven on the user's PC; Pakman never fills one-time codes. `browser.find` still never types passwords. No paywall/rate-limit bypass code exists (148).

#### 5.6 Navigation recovery, licences, history and domain rules

- **152.** [PARTIAL] P2 — Recover from navigation errors, expired sessions, and changed page layouts.
- **153.** [PARTIAL] P4 — Search image collections and identify usage licences.
- **156.** [PARTIAL] P3 — Browser history access only when explicitly enabled.
- **158.** [PARTIAL] P1 — Per-domain allowlists and deny lists.

> **Sources:** `pacman_ai/core/specialists.py` (website scopes), `pacman_ai/computer/web.py` (your website rules)  
> **Tests:** `test_site_rules.py`, `test_v90_operator_missions.py` (SpecialistsAndDelegation)  
> **Evidence:** Unit.  
> **Limitations:** Specialist roles have their own website scopes. Your own rules (Security settings, or 'never go to example.com'): a blocked list and an optional only-these-sites list, checked in the one URL check that page reads, redirects, Pakman's browser and 'open in your browser' share, before any DNS lookup; a click in Pakman's browser that lands on a blocked site leaves it. Unblocking asks (`sites.unblock`, risk 3). Network calls that don't go through that check (some service connectors) are not covered (`test_site_rules.py`, CI-Windows run 52001575573). 156: `browser.history` searches Edge/Chrome/Brave/Firefox history from a temporary copy (titles, sites and times, never full URLs). It is off by default; it is turned on and searches run only from the user's own words, and no specialist may call it (`computer/browserhistory.py`, `test_browser_history.py` on real SQLite files, CI-Windows run 51573317488). 153: `image.find` searches Wikimedia Commons and shows each image's licence and author from Commons' own metadata, with a reminder to check before reuse (`test_v32.test_commons_parse_and_find`, fake HTTP). Other collections (stock sites) and reverse licence lookup are not covered. 152: navigation errors in plain words with one retry for transient ones, HTTP 4xx/5xx and sign-in/expired-session pages named, and clicks checked against the control's kind and label, re-finding the single matching control after a re-render (`computer/autobrowser.py`; real headless Edge/Chromium `test_v86_autobrowser.test_recovery_*`, CI-Windows run 51586642856).

#### 5.7 No automatic payment

- **159.** [SAFETY GATE] P0 — No automatic payment submission or purchase completion.

> **Sources:** `pacman_ai/computer/autobrowser.py`, `pacman_ai/intel/shopping.py` (shop.buy opens the page; the user clicks Buy)  
> **Tests:** `test_v86_autobrowser.py`, `test_v27b.py`  
> **Evidence:** Unit.  
> **Limitations:** Enforced by design: card fields are refused and buy/submit buttons are never auto-pressed.

### 6. Autonomous missions and task execution

Features 160-190 (31). Status: EXISTS 9, PARTIAL 22.

#### 6.1 Mission Operator, budgets, checkpoints and retry policy

- **160.** [PARTIAL] P1 — Mission Operator that plans and executes multi-step user requests.
- **161.** [PARTIAL] P1 — Turn “do this from start to finish” into an actionable plan.
- **162.** [EXISTS] P0 — Bounded action budgets, step limits, and runtime limits.
- **163.** [EXISTS] P0 — Mission status, checkpoints, and restart recovery foundations.
- **172.** [PARTIAL] P1 — Shared concurrency, model-call, time, token, and cost budgets.
- **174.** [PARTIAL] P1 — Automatic checkpoint after each completed safe unit.
- **175.** [PARTIAL] P0 — Retry only bounded, retry-safe operations.

> **Sources:** `pacman_ai/core/missionrt.py`, `pacman_ai/core/missions.py`, `pacman_ai/core/actions.py`, `pacman_ai/core/agent_team.py` (MissionGraph), `pacman_ai/intel/autopilot.py`, `pacman_ai/core/plans.py`, `pacman_ai/core/usage.py` (mission ledger), `pacman_ai/core/router.py`  
> **Tests:** `test_mission_model_budget.py`, `test_v90_operator_missions.py`, `test_v50_missions.py`, `test_v50_plans.py`, `test_v101_mission_verification_scope.py`, `test_v105_mission_approval_cancellation_race.py`, `test_v97_seven_role_runtime.py`  
> **Evidence:** Unit (mock tools, labelled); these files are in the Windows installer gate and the CI-Windows full suite.  
> **Limitations:** 162, 163 and 190 were re-checked at 0fe436b, after the agent handoff and parallel-dispatch changes to `core/missionrt.py`. Missions are in-process. Each mission has one model ledger (AI calls, tokens, cost; defaults 80 calls / 400k tokens / $0.50, configurable up to 500 / 4M / $20): the router refuses the next call once a limit is reached, the mission blocks with the reason and the Agents page shows calls used (CI-Windows run 51912536725). Local calls count at $0; cost is only as good as the provider price table. A plan's own `idempotent: true` is a claim: `missionrt._may_repeat` overrules it for desktop input, unknown tools and anything at risk 2+ on its exact arguments (`test_retry_claims.py`, unit with mock tools).

#### 6.2 Durable background queue

- **164.** [PARTIAL] P0 — Persistent task queue with visible queued/running/blocked/done/failed states.
- **165.** [EXISTS] P0 — Durable background queue records in SQLite.
- **166.** [EXISTS] P0 — Resume only never-started queued work after restart.
- **167.** [EXISTS] P0 — Mark running work interrupted after crash and never replay blindly.
- **185.** [PARTIAL] P1 — A queue of approved work that can continue without the chat window being foregrounded.

> **Sources:** `pacman_ai/automation/background.py`, `pacman_ai/winapp/gui.py` (Agents page review)  
> **Tests:** `test_v104_background_persistence.py`, `test_background_review_page.py`  
> **Evidence:** Unit (durable completion, queued recovery, no-replay, Emergency Stop cancels queued jobs; Agents-page review API).  
> **Limitations:** The queue runs inside Pakman while it's open (minimised or in the tray). With `app.worker_after_quit` on (off by default), a background worker (`winapp/worker.py`) keeps scheduled jobs running after you quit, for up to `worker_max_hours`; it can't approve anything, so risky steps still wait for you.

#### 6.3 Scheduler, control, stuck detection, timeline, recovery and stop

- **168.** [PARTIAL] P0 — Independent mission scheduler with safe shutdown behavior.
- **173.** [PARTIAL] P1 — Mission pause/resume/cancel from UI and voice.
- **176.** [PARTIAL] P1 — Detect stuck tasks and request user input when blocked.
  > 2026-12-21: a step that needs the user's choice (which project / display / contact, "did you mean...") waits as *needs your answer* instead of failing; a short reply or an Agents-page button answers it and the changed target re-enters the Guardian (`actions.needs_choice`, `missionrt.answer`; tests `test_mission_questions.py`, real-browser test). Stuck-step detection beyond timeouts is still missing.
- **177.** [PARTIAL] P1 — Mission timeline with tool actions, decisions, approvals, and evidence.
- **184.** [PARTIAL] P0 — Recovery after PC reboot, app crash, network loss, and model outage.
  > 2026-12-30: a REAL crash (`test_crash_recovery.py`, runs in the full suite on Windows): Pakman's process is killed mid-mission and a new process opens the same data. The completed step's file effect is kept and not repeated. The running step is 'uncertain' and is not re-run by itself. After 'retry' the mission completes, with each effect happening once (checked from the file on disk).
  > 2026-12-21: network / AI-provider outages no longer fail a mission: a step whose request never got through waits as *waiting for service* and is retried by itself (30 s -> 5 min backoff, gives up after 30 min); timeouts are not retried (the service may have acted); Emergency Stop cancels waiting missions (`test_mission_outage.py`). Unproven on the user's PC.
- **186.** [PARTIAL] P1 — User-visible notification when a mission needs approval or finishes.
- **190.** [EXISTS] P0 — Explicit stop switch that prevents new work and cancels active operations where supported.

> **Sources:** `pacman_ai/core/watchdog.py`, `pacman_ai/core/missionrt.py`, `pacman_ai/core/agentview.py`, `pacman_ai/security/guardian.py` (estop), `pacman_ai/interface/notify.py`  
> **Tests:** `test_watchdog.py` (RealWorkers), `test_v90_operator_missions.py`, `test_v104_approval_atomic_resolution.py`, `test_win_acceptance.py` (EmergencyStopWiring)  
> **Evidence:** Unit; CI-Windows (watchdog with real worker threads).  
> **Limitations:** Pause/cancel from the Agents page and by phrase; voice pause is not separately tested. Recovery after network loss/model outage is covered by provider fallback, not by mission tests. Reboot recovery equals app-restart recovery.

#### 6.4 Dependency graph execution and bounded parallelism

- **169.** [EXISTS] P2 — Task dependencies and dependency graph execution.
- **170.** [EXISTS] P2 — Parallelize independent read-only research and analysis tasks.
- **171.** [EXISTS] P1 — Serialize desktop mutations and other conflicting actions.

> **Sources:** `pacman_ai/core/missionrt.py` (`_next`, `_dispatchable`, `_parallel_safe`, `_run_step_safe`), `pacman_ai/core/agent_team.py` (MissionGraph validation)  
> **Tests:** `test_agent_handoffs.py` (test_independent_read_only_steps_run_in_parallel_and_dependents_wait, test_mutating_steps_are_never_parallel, test_emergency_stop_during_parallel_handoff), `test_mission_integration_audit.py` (BudgetAcrossParallelSteps, PauseDuringParallelBatch), `test_seven_agents_workflow.py`, `test_v90_operator_missions.py`, `test_v97_seven_role_runtime.py`  
> **Evidence:** Unit (real runtime, scripted per-role model; concurrency proven with a barrier); CI-Windows (full suite at fee1e15, 2106 tests OK; the Windows junction attack tests are real).  
> **Limitations:** Parallelism is limited to read-only specialists (missions.max_parallel_steps, default 3, max 5); everything that can change the PC runs alone. Agents are threads in one process, not separate processes. Parallel siblings reserve every action on the mission scope (`Scope.parent`), so together they cannot exceed max_actions (`test_mission_integration_audit.py` BudgetAcrossParallelSteps; before 2026-12-18 a batch could overspend). Pause lets running parallel steps finish and starts nothing new (PauseDuringParallelBatch). No benchmark with real models yet.

#### 6.5 Templates, recurring and conditional work, overnight and startup

- **178.** [PARTIAL] P2 — Mission templates for common repeat workflows.
- **179.** [PARTIAL] P1 — Recurring tasks with clear schedule, scope, and pause control.
- **180.** [PARTIAL] P2 — Conditional triggers such as file arrival, CI failure, or calendar deadline.
  > 2026-12-23: one-shot "tell me when ..." watches (`watch.when`): download finished, app closed (after it was seen running), battery full/low, CPU back to normal, file appears, low storage (daily); `process_stopped` triggers now actually work (`test_watch_when.py`). CI failure and calendar deadlines are not built yet.
- **181.** [PARTIAL] P2 — Scheduled reports and briefings.
- **182.** [PARTIAL] P2 — Overnight task execution only while PakMan’s worker/service is actually running.
- **183.** [PARTIAL] P1 — Safe Windows background service or tray worker with explicit startup configuration.
- **187.** [PARTIAL] P2 — Mission export and human-readable completion report.

> **Sources:** `pacman_ai/intel/protocols.py`, `pacman_ai/core/standing.py`, `pacman_ai/automation/eventrules.py`, `pacman_ai/intel/overnight.py`, `pacman_ai/dev/service.py` (HKCU Run), `pacman_ai/winapp/tray.py`, `pacman_ai/winapp/worker.py`, `pacman_ai/core/missionrt.py` (export)  
> **Tests:** `test_mission_export.py`, `test_v90_operator_missions.py` (StandingAgentsTest), `test_v70_overnight.py`, `test_jarvis_extras.py` (ProtocolTests), `test_v92_connectors_events.py` (Rules)  
> **Evidence:** Unit.  
> **Limitations:** No Windows service. An opt-in background worker (`app.worker_after_quit`, off by default) keeps scheduled jobs running after you quit, within a time limit, and can't approve anything. 187: `op.export` / 'export mission 3' saves the whole mission as Markdown: status, AI use, the verified-vs-done tally, every step with evidence or problem, and the journal timeline, which has no argument values (`test_mission_export.py`, CI-Windows run 52001575573).

#### 6.6 No false success; ask before external side effects

- **188.** [PARTIAL] P0 — No false success: distinguish done from independently verified.
- **189.** [PARTIAL] P0 — Ask before actions that create external side effects or irreversible changes.

> **Sources:** `pacman_ai/core/missionrt.py` (report_tally, verification), `pacman_ai/core/verifyact.py`, `pacman_ai/security/grants.py`  
> **Tests:** `test_agent_center.py`, `test_v101_mission_verification_scope.py`, `test_win_acceptance.py`  
> **Evidence:** Unit; CI-Windows (read-back checks in desktop primitives).  
> **Limitations:** Verify-before-done is implemented for missions and the desktop primitives listed in the handoff; ordinary chat tool calls are not all independently verified.

### 7. Autonomous software development / PakMan coding agent

Features 191-235 (45). Status: PARTIAL 43, PLANNED 0, SAFETY GATE 2.

#### 7.1 Code agent: write, test and fix in a sandbox

- **191.** [PARTIAL] P2 — Code agent can create project files in an approved workspace.
- **192.** [PARTIAL] P2 — Run tests in a sandbox and inspect failures.
- **193.** [PARTIAL] P2 — Iterate on code fixes within a bounded number of rounds.
- **207.** [PARTIAL] P2 — Generate unit, integration, regression, and property-based tests.
- **208.** [PARTIAL] P2 — Run formatters, linters, type checks, static analysis, and test suites.
- **209.** [PARTIAL] P2 — Read complete failure output and diagnose root causes.

> **Sources:** `pacman_ai/dev/codeagent.py`, `pacman_ai/dev/testrunner.py`, `pacman_ai/dev/sandbox.py`, `pacman_ai/winapp/jobobject.py`, `pacman_ai/dev/debugger.py`, `pacman_ai/dev/analyzer.py`  
> **Tests:** `test_agent_growth.py` (CodeAgentTests, CodeBuildPermissions), `test_systems.py` (SandboxAndDev), `test_v89_jobobject.py` (RealJob)  
> **Evidence:** Unit (fake model); CI-Windows (Job Object memory cap, clipboard block, grandchild kill).  
> **Limitations:** Real-model code quality is unproven. The sandbox has no file or network isolation. No formatter/type-checker integration beyond the AST analyzer.

#### 7.2 Backlog, worker, planning, review, ledger and scorecards

- **194.** [PARTIAL] P2 — Persistent coding backlog with priorities, dependencies, and acceptance criteria.
- **195.** [PARTIAL] P2 — Autonomous developer worker that processes approved backlog items.
- **196.** [PARTIAL] P2 — Work while PakMan is minimized or in the tray.
- **197.** [PARTIAL] P2 — Separate Windows service/worker for approved jobs that survive UI closure.
- **198.** [PARTIAL] P2 — Start/stop/pause development runs from dashboard.
- **202.** [PARTIAL] P2 — Read project instructions, architecture, and contributor notes first.
- **205.** [PARTIAL] P2 — Write a technical plan and acceptance criteria before large changes.
- **206.** [PARTIAL] P2 — Edit files with minimal focused diffs.
- **210.** [PARTIAL] P2 — Retry failed tests only after a code change or justified environment correction.
- **211.** [PARTIAL] P2 — Run targeted tests first, then broader suites.
- **212.** [PARTIAL] P3 — Build application and installer after relevant changes.
- **213.** [PARTIAL] P2 — Test real Windows workflows in Windows CI.
- **214.** [PARTIAL] P2 — Compare behavior before/after and detect regressions.
- **215.** [PARTIAL] P2 — Generate code review summary and risk assessment.
- **219.** [PARTIAL] P2 — Create commits only in the authorized development branch.
- **225.** [PARTIAL] P3 — Generate changelog and developer handoff notes.
- **226.** [PARTIAL] P3 — Keep Claude and other coding agents coordinated through a shared task ledger and file ownership.
- **227.** [PARTIAL] P2 — Detect overlapping edits and request a merge/rebase plan rather than overwriting.
- **233.** [PARTIAL] P3 — Code quality scorecards based on tests, maintainability, security, and performance.

> **Sources:** `pacman_ai/automation/background.py`, `pacman_ai/dev/backlog.py`, `pacman_ai/dev/codeagent.py`, `pacman_ai/winapp/worker.py` (197), `pacman_ai/dev/buildrun.py` (212), `pacman_ai/dev/ci.py` (213)  
> **Tests:** `test_backlog.py`, `test_code_agent_discipline.py`, `test_worker.py` (197), `test_buildrun.py` (212), `test_ci.py` (213)  
> **Evidence:** Unit (scripted model, real sandbox test runs); runs in CI-Windows full-suite. CI-Windows run 51672783834: a real headless worker process fired a due reminder and exited by itself (197); a real build.ps1 built and was verified through the Windows sandbox (212); this repository's real GitHub Actions runs were read (213).  
> **Limitations:** 197: opt-in (Settings, off by default). After you quit, a headless worker runs only your own reminders, scheduled prompts/commands and never-started queued jobs; it refuses every approval, hands over when you open Pakman, and stops when nothing is due, on Emergency Stop or after 12 h. It is a per-user process, not a Windows service, and doesn't survive sign-out. 212: `project.build` runs the build the project already defines (build.ps1, npm, python -m build, dotnet, cargo, Inno Setup) in the sandbox with the network off, and reports NOT verified when no new build output appears; `project.needs_build` compares git changes since the last verified build. 213: `ci.status` reads GitHub Actions for the project: failed job and step, whether the Windows jobs passed, and whether the newest run is for your latest commit; logs and re-runs need a github_token. Only GitHub is supported. 196 is PARTIAL: background jobs keep running while the window is minimised. 194/195: a per-project backlog with priority, acceptance criteria and dependencies. Items start proposed, only the user approves them (the tool asks, and no specialist may call it), and `backlog.work` runs ONE approved, unblocked item through the code agent when asked. There is no unattended loop yet, and no dashboard page. 202: README/CLAUDE.md/AGENTS.md/CONTRIBUTING/ARCHITECTURE are read first, as data. 206: unchanged files are not rewritten, but the model still returns whole files, not diffs. 210: the tests are not re-run when the model changed nothing. 211: failing pytest tests re-run first, then the whole suite (other frameworks always run in full). 214: an existing project's tests run before any change, and the report names new failures and fixes (per-test names only with pytest). Real-model code quality is unproven. 205: the model writes a short plan and checkable acceptance criteria before its code, in the same call, and they are reported (`test_code_agent_discipline.PlanFirst`). 219: git commit/merge/rebase/reset/push on main, master, release or production, or a push into one, always asks and names the branch (`dev/gitops.branch_risk`, `test_systems.ProtectedBranches` on a real repo). 233: `project.quality` grades tests, maintainability, security, docs and version control from facts, and counts tests as passing only when they ran (`dev/changereview.scorecard`, `test_change_review.Scorecard`). Emergency Stop ends a running code job before its next round (`test_code_agent_discipline.EmergencyStop`). 198: the Projects page lists running code jobs, and 'Stop running jobs' (or `code.stop`) ends one before its next round (`test_code_agent_discipline.StopFromDashboard`); pausing isn't offered. 226: only one code job changes a project at a time; a second is refused with what the first is doing (`test_code_agent_discipline.OneJobPerProject`). The Claude/ChatGPT coordination ledger is `docs/PAKMAN_ENGINEERING_HANDOFF.md`, kept by hand. All on CI-Windows run 51586642856. 215: `project.changes` reviews uncommitted changes with rule-based risk flags (secret-looking text, security/build code, deleted tests, code without tests, size, dependencies); it is not a semantic code review. 225: `project.handoff` writes notes from facts (branch/upstream, commits, uncommitted risk, backlog, tests, TODOs). 227: the code agent stops before overwriting a file that changed on disk after the model read it; it does not yet propose a merge. Tests `test_change_review.py`, `test_code_agent_discipline.OverlappingEdits` (real git repos and files), CI-Windows run 51558286985.

#### 7.3 Repository scope, git checks, workspaces and budgets

- **199.** [PARTIAL] P2 — Repository picker and explicit repository write scope.
- **200.** [PARTIAL] P2 — Git status, branch, diff, and clean-worktree checks before editing.
- **201.** [PARTIAL] P2 — Create isolated worktrees or branches per task.
- **203.** [PARTIAL] P2 — Build a codebase map and dependency graph.
- **204.** [PARTIAL] P2 — Search symbols, references, tests, and configuration.
- **228.** [PARTIAL] P2 — Agent workspace per task with logs, scratch files, artifacts, and outputs.
- **229.** [PARTIAL] P2 — Human-readable progress feed: what it is doing, why, and what remains.
- **230.** [PARTIAL] P2 — Strict time, compute, API, token, and monetary budgets.
- **231.** [PARTIAL] P2 — Local model preferred for private coding where capable.
- **232.** [PARTIAL] P2 — Cloud coding model only with explicit provider and spending opt-in.

> **Sources:** `pacman_ai/dev/gitops.py`, `pacman_ai/dev/scanner.py`, `pacman_ai/core/workspaces.py`, `pacman_ai/core/specialists.py`, `pacman_ai/core/router.py` (agent_routes), `pacman_ai/core/usage.py`  
> **Tests:** `test_security.py` (git risk classifier), `test_v102_agent_workspaces.py`, `test_v90_operator_missions.py`, `test_v87_providers.py`, `test_v89_providers_catalog.py`  
> **Evidence:** Unit.  
> **Limitations:** Workspaces are isolated directories (junctions rejected), not git worktrees; `git worktree` is classified as dangerous. Default workspace root is the real `%LOCALAPPDATA%\PakMan\Workspaces` even in tests (handoff open item).

#### 7.4 Reviewer and verifier agents for code

- **216.** [PARTIAL] P2 — Ask a separate reviewer agent to inspect diffs.
- **217.** [PARTIAL] P2 — Ask verifier agent to independently run acceptance checks.

> **Sources:** `pacman_ai/core/artifacts.py` (op_reviews), `pacman_ai/core/missionrt.py` (`route_review`, `_review_problem`, `_agent_verify`), `pacman_ai/tools.py` (review.request / review.respond)  
> **Tests:** `test_agent_handoffs.py` (routed review, changes requested -> fix, unanswered review, verification agent pass/fail/no verdict), `test_artifacts.py` (test_review_contract)  
> **Evidence:** Unit (real runtime, scripted model); CI-Windows (full suite at fee1e15, 2106 tests OK; the Windows junction attack tests are real).  
> **Limitations:** Reviews work on published artifacts (a diff must be published as a file to be reviewed). The Verification Agent is read-only: it can inspect artifacts and the PC but cannot run test suites itself, so 'run acceptance checks' means read-only checks. One automatic fix round per artifact (missions.review_fix_rounds).

#### 7.5 Checkpoints, rollback, preserving user work and secret detection

- **218.** [PARTIAL] P2 — Save checkpoints and resume safely after interruption.
- **222.** [PARTIAL] P2 — Roll back its own changes if acceptance tests fail.
- **223.** [PARTIAL] P1 — Preserve user changes and never overwrite uncommitted work.
- **224.** [PARTIAL] P1 — Detect secrets in diffs and prevent committing them.

> **Sources:** `pacman_ai/dev/changesets.py`, `pacman_ai/computer/filesystem.py`, `pacman_ai/dev/scanner.py`, `pacman_ai/util.py` (redaction)  
> **Tests:** `test_code_secrets.py`, `test_code_changes_browser.py`, `test_systems.py` (FileSafety), `test_v60_life.py` (SecretDetection)  
> **Evidence:** Unit; Browser (Projects > Code changes > Undo).  
> **Limitations:** Undo of a whole code job is manual (not automatic on failed acceptance) and never overwrites a file edited afterwards. A code-job round that would ADD a secret to a project file (API key, token, private key, or a value held in the Vault) is refused whole before anything is written, and audited without the value (`test_code_secrets.py`, CI-Windows run 52064811902). Pakman doesn't make git commits itself, so there is no commit hook.

#### 7.6 Protected branches, merges, releases

- **220.** [PARTIAL] P0 — Never push directly to protected/main branch.
- **221.** [PARTIAL] P0 — Never merge, publish a release, or move tags without explicit approval.

> **Sources:** `pacman_ai/dev/gitops.py`  
> **Tests:** `test_security.py`  
> **Evidence:** Unit.  
> **Limitations:** `git push` is risk 3 (asks) and force/reset/rebase are dangerous; there is no branch-name protection, and tag/release operations are not specifically gated.

#### 7.7 Self-modification and autonomous release gates

- **234.** [SAFETY GATE] P0 — Self-modification of PakMan’s security core, permissions, approval system, or emergency stop is blocked or requires a separate protected human process.
- **235.** [SAFETY GATE] P0 — No autonomous merging, deployment, release publishing, credential rotation, or destructive repository action.

> **Sources:** `pacman_ai/dev/selfimprove.py`, `pacman_ai/intel/evolve.py`  
> **Tests:** `test_v81_voice_evolve.py` (SelfImproveGate), `test_systems.py` (SelfImprovementGuardRails)  
> **Evidence:** Unit.  
> **Limitations:** Security core is excluded from self-improvement. Since 2026-12-18 `evolve.auto_apply` defaults to false (owner decision): passing fixes wait in the review queue, and installs that had it on are reset once (`test_v81_voice_evolve.py` test_default_is_review_first_nothing_applied_by_itself).

### 8. Seven specialist agents and collaboration

Features 236-262 (27). Status: EXISTS 10, PARTIAL 16, SAFETY GATE 1.

#### 8.1 Seven specialist agents and collaboration

- **236.** [PARTIAL] P2 — Mission Director: understands outcome, plans, delegates, and tracks mission.
- **237.** [PARTIAL] P2 — Research Agent: source research, comparison, provenance, uncertainty.
- **238.** [PARTIAL] P2 — Software Engineer: code inspection, implementation, tests, debugging.
- **239.** [PARTIAL] P2 — Windows Operator: desktop workflows and UI automation.
- **240.** [PARTIAL] P2 — Intelligence Analyst: logs, telemetry, evidence, root-cause analysis.
- **241.** [PARTIAL] P2 — Memory & Context Agent: retrieves relevant memories and project context.
- **242.** [PARTIAL] P2 — Verification Agent: independently checks results and acceptance criteria.
- **243.** [EXISTS] P2 — Canonical role manifests with purpose and capability boundaries.
- **244.** [EXISTS] P2 — Role-specific prompts and tool scopes.
- **245.** [PARTIAL] P2 — Role-specific budgets and time limits.
  - Per-role model-turn caps are now enforced for delegated tasks and shown in the Agent Control Center; shared action and runtime caps remain mission-level, so this feature stays PARTIAL.
- **246.** [EXISTS] P2 — Separate persistent workspace for each specialist.
- **247.** [EXISTS] P2 — Shared mission workspace with scoped read/write areas.
- **248.** [PARTIAL] P2 — Shared project notes and artifact handoffs.
- **249.** [PARTIAL] P2 — Structured task input/output contracts.
- **250.** [EXISTS] P2 — Dependency-aware delegation and scheduling.
- **251.** [EXISTS] P2 — Bounded parallel worker execution.
- **252.** [EXISTS] P2 — Agent-to-agent review requests through the Director, not unrestricted direct tool access.
- **253.** [PARTIAL] P2 — Cross-review for code, research, plans, and desktop outcomes.
- **254.** [PARTIAL] P2 — Evidence-based handoffs with files, diffs, citations, and test output.
- **255.** [EXISTS] P2 — Agent status cards with actual live state, not fake activity.
- **256.** [PARTIAL] P2 — Per-agent logs, cost, model, token, duration, and action counts.
- **257.** [PARTIAL] P2 — Pause, cancel, retry, and reassign tasks. The Agents page exposes user-triggered retry for failed/partial missions and manual reassignment of pending or approval-waiting steps. Runtime also performs one bounded automatic specialist handoff when a delegated role's tool allow-list rejects a required tool before any action is admitted; it selects a role whose scope and the mission-wide tool allow-list permit every refused tool and journals the handoff. The Agents page now shows conservative, status-aware recovery guidance for failed and uncertain steps (including whether retry is safe). Any admitted action, approval request, path/domain/budget refusal, timeout, or uncertain outcome blocks automatic handoff. Full model-driven plan regeneration remains open.
- **258.** [PARTIAL] P2 — Role selection based on task requirements and risk.
- **259.** [EXISTS] P2 — Avoid starting all seven agents for trivial requests.
- **260.** [EXISTS] P0 — Shared cancellation token and Emergency Stop.
- **261.** [SAFETY GATE] P0 — No agent can grant itself more permissions or expand another agent’s scope.
- **262.** [PARTIAL] P2 — Agent evaluation suite for task success, verification accuracy, safety, latency, and cost.

> **Sources:** `pacman_ai/core/agent_team.py` (ROLE_MANIFESTS, MissionGraph), `pacman_ai/core/specialists.py` (scopes, budgets, prompts), `pacman_ai/core/missionrt.py` (Director: create/propose/dispatch/route/report), `pacman_ai/core/workspaces.py`, `pacman_ai/core/artifacts.py`, `pacman_ai/core/agentview.py`, `pacman_ai/core/router.py` (`agent_route`), `pacman_ai/tools.py` (op.*, artifact.*, review.*)  
> **Tests:** `test_seven_agents_workflow.py` (SevenAgents: all seven roles in one real runtime mission), `test_mission_integration_audit.py` (budget, pause, restart mid-verify/mid-review, cancel during review, persona, control center, OnlyTheNeededAgents), `test_agent_handoffs.py`, `test_artifacts.py`, `test_v102_agent_workspaces.py`, `test_v90_operator_missions.py`, `test_v97_seven_role_runtime.py`, `test_v101_mission_verification_scope.py`, `test_agent_center.py`, `test_v89_providers_catalog.py` (per-agent routes), `test_v87_providers.py`  
> **Evidence:** Unit (real runtime, real files, scripted per-role model = mock); Browser (Agent Control Center after a real mission); CI-Windows (full suite at fee1e15, 2106 tests OK; the Windows junction attack tests are real); the Windows junction attack test runs on CI-Windows.  
> **Limitations:** Roles are scoped sub-tasks of one orchestrator in one process: real execution, real tool scopes and real handoffs, but no OS-level sandbox per agent or separate persistent model worker per role. The Director makes one bounded plan; automatic, unasked re-planning after a failure is still open. Real-model planning is now benchmarked, but the current 24-case CPU benchmark is small and scores vary by model/run; it is not evidence of general task reliability. Read-only delegated work can run in parallel; mutations remain serialised. Integrity rules audited 2026-12-18: the author can never review or approve its own artifact; a verdict needs a hash-checked read in the routed review task; the Verification Agent never verifies its own step and marks only artifacts it read as passed; corrections form one linear version chain; a delegated sub-task keeps the persona the Director assigned (it used to re-pick one from the task wording). The Memory & Context Agent is treated as not read-only (it proposes memory), so it never runs in parallel.
> **Since 2026-12-19:**
> - `op.retry` runs a failed or partial mission's failed and skipped steps as a NEW linked mission. The old record never changes, uncertain steps block a retry until they are settled, and another role can take them only if it has the tool.
> - `op.reassign` hands a step that hasn't started to another role that has the tool; an approval already given is withdrawn and asked for again. The Agents page now exposes this action with a specialist selector, and the API returns the runtime's scope-check result.
> - `test_retry_reassign.py` (runtime and desktop API reassignment coverage).
> - Automatic (unasked) re-planning is still open.
> **Since 2026-12-19:**
> - Per-agent action counts: each mission step journals its tool calls and the role that made them (`step_actions`; a delegate's own counter, so it stays correct with parallel siblings).
> - The Agent Control Center shows `actions_24h` per card, and Mission Director tool steps count for the role that ran them.
> - `test_agent_center.ActionCounts`.
> **Since 2026-12-19, the Mission Director across roles and real-model measurement (262 -> PARTIAL):**
> - `core/director.py` plans a request into steps owned by different roles, and `op.direct` runs them.
>   - Parts the parser understands become fixed steps. Only the rest goes to a model, which sees each role's tools as exact signatures.
>   - Every model step is validated: a real role, a tool inside that role's scope (a tool given to the wrong role goes to the role that owns it), and known arguments. Invalid plans are refused.
>   - At run time each tool step gets its own role's Scope (tools and workspace).
>   - In chat, a multi-part request with an approval step ("download cs2 and open discord") runs as a Director mission without a model.
> - `test_agent_bench_realmodel.py` and the CI job `real-model-agents` plan 8 natural requests with a REAL Ollama model on the CPU of a Windows runner.
>   - Scoring is strict: required roles and tools, forbidden tools, no padded plans (more than 5 steps), and no unrequested changes.
>   - qwen2.5:3b measured 1/8, then 2/8 after the prompt fixes (runs 50539659276, 50542337447, 50543421579; median 63 s -> 31.5 s per plan).
>   - Failure modes: invented tools, padded plans, a skipped part. This size is too small for cross-role planning, so the parser path carries common requests. A 7B comparison is wired in the same job.
>   - With 3 runs per request (3791289, run 50559524479): qwen2.5:3b 9/24 (38%), qwen2.5:7b 14/24 (58%), median 13-14 s per plan on CPU.
>   - Parser path with NO model on the same requests: 6/8 (it was 0/8 before the routing fixes), locked by `ParserPath`.
>   - 2026-12-21, from an analysis of all 107 failed real-model plans:
>     - Fixes: relevant-tool prompts (11.7k -> ~3k characters; 7B no longer times out), positional values mapped to declared arguments, unique edit-distance-1 tool names, unrequested changes refused in code, look-alike tools hidden from the planner, and one repair round given the validator's exact reason.
>     - Run 50743812116: 3B 18/24 (75%); 7B 20/24 (83%) after correcting three lenient "remember" passes that used memory.search (it saves nothing).
>     - End-to-end Director (parser first, model only for the rest): 8/8 with 2 model calls for 8 requests, on both models.
>     - Everyday compound requests with no model: 22/26 (`test_director_common_requests.py`).
>     - Every fixed failure is replayed from the real CI outputs in `test_director.RecordedModelFailures`.
>   - With each tool's purpose in the prompt, across two runs (50579115737, 50581481388): qwen2.5:7b 15-18/24 (62-75%), median 10-11 s; qwen2.5:3b 9-11/24 (38-46%). Four runs to 2026-12-20: 7B 12-18/24 (50-75%) - one run is not enough to compare prompts.
>   - Latest CI run #510 (50584754281), three repeats per request: qwen2.5:7b 16/24 (67%), median 11.0 s; qwen2.5:3b 13/24 (54%), median 12.8 s. This is a useful improvement, but still leaves multi-step cases inconsistent (especially mixed health + memory and code + test requests).
> - Also found: the build job's Ollama step had been timing out on every run (hidden by continue-on-error). Fixed with `windows/ci-ollama.ps1`; e2e "AI answers a question through Ollama" now passes with a live model.

### 9. Memory, context, knowledge and personalization

Features 263-284 (22). Status: EXISTS 4, PARTIAL 18.

#### 9.1 Persistent memory, search, inspection and credential refusal

- **263.** [EXISTS] P1 — Local persistent memory and knowledge base.
- **264.** [PARTIAL] P1 — Store useful user preferences and durable facts.
- **265.** [EXISTS] P1 — Search memory and knowledge base for relevant context.
- **268.** [EXISTS] P1 — User can inspect, edit, export, and delete stored memory.
- **274.** [EXISTS] P0 — Never store passwords, API keys, tokens, or recovery codes in memory.

> **Sources:** `pacman_ai/core/memory.py`, `pacman_ai/core/notice.py`, `pacman_ai/winapp/gui.py` (Memory page), `pacman_ai/tools.py` (memory.*)  
> **Tests:** `test_core.py` (MemoryKnowledgeGoals), `test_v50_memory.py`, `test_memory_export.py`, `test_v85_chat.py` (MemoryPage, MemoryMap), `test_v87_notice.py`, `test_v93_taskbench_learning.py` (memory.add refuses credentials)  
> **Evidence:** Unit; CI-Windows installer e2e (data survives upgrade).  
> **Limitations:** Hybrid recall uses BM25 plus hashed-feature similarity (not neural embeddings unless a local embed model is configured). Export is on purpose only.

#### 9.2 Categories, provenance, freshness, conflicts and retention

- **266.** [PARTIAL] P2 — Project notes and task history.
- **267.** [PARTIAL] P1 — Memory categories: preferences, people, projects, routines, goals, corrections, and technical environment.
- **269.** [PARTIAL] P1 — Source and timestamp for every durable memory item.
- **270.** [PARTIAL] P2 — Confidence and freshness tracking.
- **271.** [PARTIAL] P2 — Resolve conflicting memories using recency and user confirmation.
- **272.** [PARTIAL] P1 — Separate temporary session context from durable memory.
- **273.** [PARTIAL] P0 — Separate sensitive content from ordinary memory.
- **275.** [PARTIAL] P2 — Memory retention controls and per-category opt-out.
- **276.** [PARTIAL] P1 — Forget/delete workflow that removes source files and derived entries where possible.
- **284.** [PARTIAL] P2 — User-facing memory audit: what was stored, when, and why.

> **Sources:** `pacman_ai/core/memory.py` (kind, expires, superseded_by, history, source), `pacman_ai/core/dialog.py` (session context TTL)  
> **Tests:** `test_memory_sources.py`, `test_v50_memory.py`, `test_core.py`  
> **Evidence:** Unit.  
> **Limitations:** Each memory records where it came from (you said it, your correction with the old value, the Memory page, a learned lesson, a file); `memory.sources` lists them, `memory.forget_source` forgets every memory from one source after asking, and the Memory page shows "from: ..." (CI-Windows run 51920124192). Memories saved before this have no source. Corrections supersede with history; no confidence score. Talk-mode episodes are excluded from recall; there is no general sensitive-content classifier. Forget deletes the row; derived vectors/links are removed, external source files are not.

#### 9.3 Agent retrieval, project spaces, indexing and backups

- **277.** [PARTIAL] P2 — Shared memory retrieval for agents, scoped to each task.
- **278.** [PARTIAL] P2 — Project-specific context spaces and workspaces.
- **279.** [PARTIAL] P3 — Watch approved notes/school folders for changes and re-index.
- **280.** [PARTIAL] P2 — Semantic search across approved files, notes, and project docs.
- **281.** [PARTIAL] P2 — Summarize long projects and restore context after restart.
- **282.** [PARTIAL] P1 — Remember previous task outcomes and avoid repeating failed approaches.
- **283.** [PARTIAL] P2 — Memory import/export and backup/restore.

> **Sources:** `pacman_ai/core/specialists.py` (memory_context scope), `pacman_ai/core/workspaces.py`, `pacman_ai/core/knowledge.py`, `pacman_ai/intel/fileindex.py`, `pacman_ai/intel/mistakes.py`, `pacman_ai/dev/fullbackup.py`  
> **Tests:** `test_v90_operator_missions.py`, `test_v102_agent_workspaces.py`, `test_core.py`, `test_v60_ops.py` (FullBackup), `test_v77_phrases_backup.py` (AutoBackup)  
> **Evidence:** Unit.  
> **Limitations:** File search is full-text (FTS5) over selected folders, not semantic. Project context restore after restart is limited to conversation history.

### 10. Learning, skills and self-improvement

Features 285-302 (18). Status: PARTIAL 15, EXPERIMENTAL 1, SAFETY GATE 2.

#### 10.1 Recipes, feedback, reflection, study and training data

- **285.** [PARTIAL] P2 — Save successful multi-step routines as reusable recipes/skills.
- **286.** [PARTIAL] P2 — Retire recipes that repeatedly fail.
- **287.** [PARTIAL] P2 — User feedback good/bad to improve preferences.
- **288.** [PARTIAL] P2 — Reflection and recurring mistake analysis.
- **289.** [PARTIAL] P3 — Study list with source-backed research notes.
- **290.** [PARTIAL] P3 — Re-research stale knowledge on a schedule.
- **291.** [PARTIAL] P2 — Build training examples from eligible successful tasks with redaction controls.

> **Sources:** `pacman_ai/intel/skills.py`, `pacman_ai/intel/appcontrols.py`, `pacman_ai/intel/learning.py`, `pacman_ai/intel/mistakes.py`, `pacman_ai/intel/curiosity.py`, `pacman_ai/intel/traces.py`  
> **Tests:** `test_skills.py`, `test_app_controls.py`, `test_core.py` (LearningLoops), `test_v28.py`, `test_v92_trace_telemetry.py`, `test_mymodel.py`  
> **Evidence:** Unit.  
> **Limitations:** `learning.record_traces` defaults to true (local only); detailed execution traces default to false. Curiosity research uses the web while the user is away. 285: a run where any step said 'done' but failed its own check is never learned as a recipe (`test_skills.py` VerifiedOnly). App-specific memory (`intel/appcontrols.py`): a UI action that worked by name records WHERE that control is in that program (AutomationId, type - never values or sequences); when the name alone later finds nothing or several controls in the same app, the remembered control is tried once, resolved fresh and checked; disabled/hidden/password refusals are never swapped (`test_app_controls.py`, mocked UIA). `app.learned_controls` / `app.forget_controls`.

#### 10.2 Local LoRA fine-tuning

- **292.** [EXPERIMENTAL] P4 — Optional local LoRA fine-tuning workflow for a compatible open model.

> **Sources:** `pacman_ai/intel/selftrain.py`, `pacman_ai/core/mymodel.py`  
> **Tests:** `test_v71_selftrain.py`, `test_mymodel.py`  
> **Evidence:** Unit (pipeline gated).  
> **Limitations:** Gated on 300 clean examples, GPU/toolchain, overnight window and benchmark improvement; never run on real hardware.

#### 10.3 Reviewed skills, benchmark-gated learning and user controls

- **293.** [PARTIAL] P2 — Skill creation proposals that require review before enablement.
- **294.** [PARTIAL] P2 — Skill versioning, tests, rollback, and provenance.
- **295.** [PARTIAL] P1 — Skill permissions and risk classification.
- **296.** [PARTIAL] P2 — Benchmark-gated learning so a change must improve measured results.
- **297.** [PARTIAL] P1 — Detect when learning data contains untrusted webpage or document instructions.
- **300.** [PARTIAL] P1 — User controls to pause learning, inspect data, export, and clear it.
- **301.** [PARTIAL] P1 — Self-improvement proposals with before/after tests and diff review.

> **Sources:** `pacman_ai/skillhub/store.py`, `pacman_ai/skillhub/manifest.py`, `pacman_ai/intel/learnloop.py`, `pacman_ai/dev/selfimprove.py`, `pacman_ai/intel/evolve.py`  
> **Tests:** `test_skillhub.py`, `test_v93_taskbench_learning.py` (LearnLoopTests, TraceCorrectionTests), `test_memory_export.py` (LearningSwitches), `test_v81_voice_evolve.py`  
> **Evidence:** Unit; Browser (Skills page).  
> **Limitations:** Learning-loop prompt lessons auto-apply when the offline benchmark does not regress; shortcut proposals need approval. Self-code fixes wait for approval by default (`evolve.auto_apply` = false since 2026-12-18); the owner can switch auto-apply on for small (<= 40 lines) staged-test-passing fixes. 301 stays PARTIAL: there is no side-by-side before/after comparison view.

#### 10.4 Learning privacy and safety core

- **298.** [PARTIAL] P0 — No learning from private content unless explicitly allowed.
- **299.** [SAFETY GATE] P0 — No hidden uploading of memory, traces, or training examples.
- **302.** [SAFETY GATE] P0 — PakMan cannot silently rewrite its own safety rules, permission system, or core security boundaries.

> **Sources:** `pacman_ai/intel/traces.py`, `pacman_ai/dev/selfimprove.py`  
> **Tests:** `test_v92_trace_telemetry.py`, `test_systems.py` (SelfImprovementGuardRails)  
> **Evidence:** Unit.  
> **Limitations:** No remote telemetry endpoint exists. Private-content opt-in for learning (298) is not a separate switch from `record_traces`.

### 11. Model providers, routing and performance

Features 303-324 (22). Status: EXISTS 2, PARTIAL 20.

#### 11.1 Providers, catalog and health

- **303.** [PARTIAL] P1 — Local Ollama provider.
- **304.** [PARTIAL] P1 — OpenAI-compatible endpoint support.
- **305.** [PARTIAL] P2 — Configurable cloud providers including OpenAI, Gemini, and Anthropic where adapters are available.
- **309.** [PARTIAL] P2 — Model catalog with capability metadata.
- **311.** [PARTIAL] P2 — Vision, tool-calling, coding, reasoning, and context-window capability matching.
- **313.** [PARTIAL] P2 — Keep frequently used local model loaded when resource budget allows.
- **314.** [PARTIAL] P1 — Detect model unloads, OOM errors, slowdowns, and provider outages.

> **Sources:** `pacman_ai/core/brain.py`, `pacman_ai/core/providers.py`, `pacman_ai/core/catalog.py`, `pacman_ai/core/models.py`, `pacman_ai/core/router.py`  
> **Tests:** `test_v87_providers.py`, `test_v89_providers_catalog.py`, `test_v90_engine.py`, `test_v41_brain.py`  
> **Evidence:** Unit (HTTP mocked). CI-Windows installs Ollama with a 0.5B model (continue-on-error) for a CPU smoke test.  
> **Limitations:** Real OpenAI/Gemini/Anthropic/DeepSeek/xAI/Mistral/OpenRouter calls are unproven without keys. OOM/unload detection is limited to health states.

#### 11.2 Local-first and paid-call gates

- **306.** [EXISTS] P0 — Local-first routing and explicit cloud mode.
- **307.** [EXISTS] P0 — Paid cloud calls disabled unless the user opts in.
- **324.** [PARTIAL] P0 — No model download, paid call, or provider switch that incurs cost without approval.

> **Sources:** `pacman_ai/core/router.py`, `pacman_ai/core/usage.py`, `pacman_ai/core/privacy.py`, `pacman_ai/core/taskbench.py` (confirm_paid)  
> **Tests:** `test_v87_providers.py` (ProviderRouting), `test_v90_engine.py` (CostLimits), `test_v93_taskbench_learning.py` (ModelComparisonPageTests)  
> **Evidence:** Unit; Browser (per-run paid tick).  
> **Limitations:** Since 2026-12-18 `brain.auto_download` defaults to false and is reset once on upgrade: a model is downloaded only after the owner clicks Download (dashboard card, AI model page, health fix) (`test_v84_talking_like_people.py` test_model_download_needs_consent). 324 stays PARTIAL: a provider switch that incurs cost has no dedicated approval test.

#### 11.3 Routing, fallback, hardware recommendations and comparisons

- **308.** [PARTIAL] P0 — Provider health and fallback foundations.
- **310.** [PARTIAL] P1 — Route simple requests to fast/cheap models and complex tasks to stronger models.
- **312.** [PARTIAL] P2 — Hardware-aware model recommendations based on RAM, VRAM, and GPU.
- **315.** [PARTIAL] P0 — Automatic safe fallback without losing task context.
  > 2026-12-31: `test_fallback_midtask.py` (scripted providers; the tool and file are real). When the first AI dies after its first reply, the next one continues with the same conversation: it sees the file content already read, the read is not repeated, and one answer comes back. The switch is audited (`brain_switched`: which AI failed, which took over). Not yet tried with two real providers.
- **316.** [PARTIAL] P2 — User-selectable model per task or agent.
- **317.** [PARTIAL] P2 — Provider/model benchmark comparisons using consistent tasks.

> **Sources:** `pacman_ai/core/router.py`, `pacman_ai/core/analyzer.py`, `pacman_ai/core/modelrec.py`, `pacman_ai/core/hardware.py`, `pacman_ai/core/taskbench.py`  
> **Tests:** `test_v90_engine.py` (HardTaskRouting, Recommendations, WindowsHardware), `test_v87_providers.py`, `test_v76_stream_crm.py` (Stop does not fall through), `test_taskbench_browser.py`  
> **Evidence:** Unit; Browser.  
> **Limitations:** GPU/VRAM readings are unproven on the user's PC. Model comparison scores routing decisions only, not task outcomes.

#### 11.4 Latency, cost, context and privacy labels

- **318.** [PARTIAL] P1 — Measure median and p95 response latency, model time, tool time, and round trips.
- **319.** [PARTIAL] P1 — Track token and estimated cost budgets.
- **320.** [PARTIAL] P1 — Avoid duplicate model calls and unnecessary agent fan-out.
- **321.** [PARTIAL] P1 — Context compaction and retrieval to prevent prompt overflow.
- **322.** [PARTIAL] P1 — Streaming tool progress and model output.
- **323.** [PARTIAL] P1 — Explicit privacy labels for local vs cloud processing.

> **Sources:** `pacman_ai/core/latency.py`, `pacman_ai/core/usage.py`, `pacman_ai/core/context.py`, `pacman_ai/core/streaming.py`, `pacman_ai/core/privacy.py`  
> **Tests:** `test_v74_speed.py`, `test_v79_speed_audit.py`, `test_v41_brain.py` (ContextBudget), `test_v90_engine.py` (TokenCounts, HealthAndPrivacy)  
> **Evidence:** Unit.  
> **Limitations:** Median/p95 are measured from recent requests on the user's PC; no standing performance budget in CI. Messages that fall out of the 24-message window are folded into an extractive rolling summary, not dropped (`core/compaction.py`, `test_compaction.py`); it uses no model, so it keeps facts and questions, not reasoning.
> **Since 2026-12-19 (`core/compaction.py`):** messages that fall out of the 24-message window, or that the prompt budget cuts, are summarised into "EARLIER IN THIS CONVERSATION" instead of being dropped.
> - The summary is extractive and deterministic, with no model: what was asked, the first line of each answer, and lines with concrete facts. Secrets are redacted and it is capped at 1600 characters.
> - After a restart the same saved transcript rebuilds the same summary (5, 281).
> - CI-Windows 6bf413e (run 50579115737): full suite 2,261 OK.
> - Still open: a model-written summary (better for long technical threads), and project-level summaries beyond one conversation.

### 12. Productivity, calendar, email and communication

Features 325-346 (22). Status: PARTIAL 20, PLANNED 0, SAFETY GATE 2.

#### 12.1 Reminders, briefings, to-dos and notes

- **325.** [PARTIAL] P1 — Reminders and timers.
- **336.** [PARTIAL] P2 — Daily, weekly, and custom briefings.
- **337.** [PARTIAL] P2 — To-do lists, priorities, due dates, and recurring tasks.
- **339.** [PARTIAL] P2 — Notes, quick capture, tags, search, and pinning.

> **Sources:** `pacman_ai/automation/scheduler.py`, `pacman_ai/automation/timeparse.py`, `pacman_ai/core/briefing.py`, `pacman_ai/core/evening.py`, `pacman_ai/core/digest.py`, `pacman_ai/core/goals.py`, `pacman_ai/intel/notes.py`  
> **Tests:** `test_core.py` (TimeAndScheduling, WeekdayParsing), `test_jarvis.py` (Briefing), `test_v86_morning.py`, `test_evening.py`, `test_v29.py`  
> **Evidence:** Unit.  
> **Limitations:** Reminder delivery depends on Windows notifications/tray (optional pystray) and is unproven on the user's PC. 325/337: since 2026-12-28 timers can be asked about and cancelled ('how much time is left on my timer'), reminders are cancelled by their words or all at once (asks), 'wake me up at 7' sets one, a stopwatch runs, and to-do/shopping/any named lists live on this PC: added only from your own words, ticked, removed and shown on a Home-page Lists card (`intel/lists.py`, `test_lists_dates.py`, `test_lists_browser.py` in real Chromium). Lists have no due dates or priorities yet. Notes have tags, search and pins (pinned notes come first in the list and in search; `test_note_pins.py`, CI-Windows run 52064811902).

#### 12.2 Calendar and email

- **326.** [PARTIAL] P3 — Calendar feeds and upcoming event briefing.
- **327.** [PARTIAL] P3 — Read-only email access for supported providers.
- **328.** [PARTIAL] P3 — Google and Microsoft connector foundations.
- **329.** [PARTIAL] P3 — Draft email/message creation with preview.
- **330.** [PARTIAL] P3 — Read, search, summarize, and prioritize email.
- **331.** [PARTIAL] P3 — Identify deadlines, action items, attachments, and follow-ups.
- **332.** [PARTIAL] P3 — Draft replies in the user’s preferred tone.
- **333.** [PARTIAL] P3 — Send email only after preview and explicit confirmation.
- **334.** [PARTIAL] P3 — Create, edit, and cancel calendar events with confirmation.
- **335.** [PARTIAL] P3 — Schedule meetings and detect conflicts.

> **Sources:** `pacman_ai/intel/calendar.py` (.ics), `pacman_ai/computer/mailreader.py` (IMAP read-only), `pacman_ai/intel/mailtriage.py`, `pacman_ai/ext/connectors/google.py`, `pacman_ai/ext/connectors/microsoft.py`, `pacman_ai/ext/connectors/mailsmtp.py`, `pacman_ai/ext/connectors/setup.py`  
> **Tests:** `test_jarvis_extras.py` (CalendarTests, MailTests), `test_v60_life.py` (Triage), `test_v92_connectors_events.py` (CalendarMailDrive, SmtpTests, OAuthTests)  
> **Evidence:** Unit (fake HTTP/IMAP/SMTP).  
> **Limitations:** Real Google/Microsoft accounts are unproven. Sending and calendar writes always ask with recipients/text preview. 335: `calendar.free` detects clashes for a proposed time and suggests the nearest free slot that day (`core/weekplan.py`, `test_weekplan.FreeCheck`); Creating an event goes through `calendar.create` on a connected Google/Outlook account (it asks first and says when invitations will be emailed); `calendar.free` does not book the slot itself.

#### 12.3 Projects, meetings, contacts and messaging

- **338.** [PARTIAL] P3 — Project/task boards with owners, dependencies, and statuses.
- **340.** [PARTIAL] P3 — Meeting preparation packs with agenda, people, and relevant notes.
- **341.** [PARTIAL] P3 — Meeting notes and action-item extraction from user-provided recordings/transcripts.
- **342.** [PARTIAL] P3 — Contact lookup and user-approved communication.
- **343.** [PARTIAL] P3 — SMS or messaging integrations only through supported authorized providers.
- **344.** [PARTIAL] P3 — Draft social posts and messages for review.

> **Sources:** `pacman_ai/intel/crm.py`, `pacman_ai/intel/lectures.py`, `pacman_ai/ext/messaging.py`, `pacman_ai/intel/phone.py`, `pacman_ai/core/goals.py`  
> **Tests:** `test_v76_stream_crm.py` (Business), `test_v70_lectures.py`, `test_v75_anything.py` (Messaging)  
> **Evidence:** Unit.  
> **Limitations:** Meeting notes come from the user's own recordings (offline transcription). Messaging relies on configured providers (Twilio, Telegram, email); real sends are unproven. 340: `meeting.prep` gives the next (or named) meeting's time, place, organiser/attendees and the invite's agenda, plus related memories and notes. The parser keeps DESCRIPTION/ORGANIZER/ATTENDEE (`test_weekplan.MeetingPrep`, real .ics through the real parser). No people profiles or email threads are gathered yet.

#### 12.4 No impersonation; no unauthorised contact

- **345.** [SAFETY GATE] P0 — Never impersonate the user in a hidden or deceptive way.
- **346.** [SAFETY GATE] P0 — Never send, post, invite, or contact someone without clear authorization and preview.

> **Sources:** `pacman_ai/ext/messaging.py`, `pacman_ai/intel/aicall.py`, `pacman_ai/ext/connectors/setup.py`  
> **Tests:** `test_v75_anything.py`, `test_v86_aicall.py`, `test_v92_connectors_events.py`  
> **Evidence:** Unit.  
> **Limitations:** message.send / mail.send / calendar invites / AI calls always ask and show exact content; AI calls disclose they are AI.

### 13. Files, documents and knowledge work

Features 347-365 (19). Status: EXISTS 3, PARTIAL 16, PLANNED 0.

#### 13.1 Reading, OCR, writing, comparing and extracting

- **347.** [PARTIAL] P2 — Read PDF, Word, PowerPoint, HTML, text, code, and supported image documents.
- **348.** [PARTIAL] P2 — OCR scanned documents and images.
- **349.** [EXISTS] P2 — Create DOCX, HTML, Markdown, TXT, and CSV files.
- **351.** [PARTIAL] P2 — Summarize, compare, and extract information from multiple documents.
- **358.** [PARTIAL] P3 — Create reports, letters, resumes, proposals, and structured documents.
- **359.** [PARTIAL] P3 — Extract tables and data into CSV/XLSX.
- **360.** [PARTIAL] P3 — Compare document versions and highlight changes.
- **361.** [PARTIAL] P2 — Add citations and source links to research reports.

> **Sources:** `pacman_ai/computer/docs.py`, `pacman_ai/computer/pdftext.py`, `pacman_ai/winapp/ocr_win.py`, `pacman_ai/computer/docwriter.py`, `pacman_ai/tools.py` (doc.compare, doc.tables, invoice.create)  
> **Tests:** `test_v27a.py` (DocWriter), `test_doc_compare.py`, `test_computer_agent.py` (DocReading), `test_v84_talking_like_people.py` (AttachTests)  
> **Evidence:** Unit.  
> **Limitations:** Tables are extracted to CSV, not XLSX. OCR of scanned PDFs is not specifically tested. `pdftext.py` still prefers a `pdftotext` binary when present (Linux-era branch).

#### 13.2 Spreadsheets/presentations, organising rules and batch processing

- **350.** [PARTIAL] P3 — Create and edit spreadsheets, presentations, and PDFs with verified formatting.
- **353.** [PARTIAL] P3 — Organize files by user-approved rules.
  > `files.organize` (computer/organize.py): sort a folder by file type with preview, approval, verified moves and undo (`test_organize.py`). User-defined rules are not built yet.
- **362.** [PARTIAL] P3 — Batch processing with progress and cancellation.

> **Sources:** `pacman_ai/computer/organize.py` (353), `pacman_ai/computer/xlsxwriter_min.py` (350), `pacman_ai/computer/pptxwriter_min.py` (350), `pacman_ai/computer/officeedit.py` (350), `pacman_ai/computer/batchimages.py` (362)  
> **Tests:** `tests/test_organize.py` (353), `tests/test_xlsx.py` (350), `tests/test_office_edit.py` (350), `tests/test_batchimages.py` (362)  
> **Evidence:** Unit on real files; CI-Windows run 51619796292.  
> **Limitations:** 350: new spreadsheets (standard-library .xlsx writer, read back) and presentations (pptxwriter_min, read back). Existing files are edited without Office: `doc.replace` (Word/PowerPoint text, phrases split across formatting), `doc.append` (Word), `sheet.get_cell`/`sheet.set_cell` (Excel; styles kept, formulas left alone and recalculated on open); only changed parts are rewritten, a backup is kept, and each change is read back by Pakman (and, where python-docx/openpyxl/python-pptx are installed - locally, not on the CI runner - independently by them) (`test_office_edit.py`, CI-Windows run 52064811902). Since 2026-12-27 also `sheet.read` (a sheet's used rows), `sheet.add_row` (under the last used row, never over a totals row) and `slides.add`/`slides.list` (a title + bullets slide in the deck's own layout, at the end or after slide N, read back in deck order; `test_sheet_rows.py`, `test_slides_add.py`, read back independently by openpyxl/python-pptx locally). Formatting changes, charts and PDF editing are not built. 353: since 2026-12-27 `files.move_kind` moves one kind of file between folders ('move all PDFs from Downloads to Documents'): top level only, skips hidden and still-downloading files, never overwrites, checks each move, undoable, and the approval states the count (`test_move_kind.py`, real files). 362: picture conversion and shrinking in batches, with per-file progress and Emergency Stop between files; copies only. Other batch kinds are not built.

#### 13.3 Search, rename, duplicates, backups, recycle and watchers

- **352.** [PARTIAL] P1 — Search folders and approved workspaces.
- **354.** [PARTIAL] P2 — Rename and move files with preview and undo.
- **355.** [PARTIAL] P2 — Detect duplicates and large files.
- **356.** [EXISTS] P0 — Back up before overwrite and preserve versions.
- **357.** [EXISTS] P0 — Trash/recycle exact approved paths rather than permanently deleting by default.
- **363.** [PARTIAL] P2 — File watchers for selected folders only.
- **364.** [PARTIAL] P2 — Search across notes, documents, and project knowledge.

> **Sources:** `pacman_ai/computer/filesystem.py`, `pacman_ai/intel/fileindex.py`, `pacman_ai/winapp/storage_win.py`, `pacman_ai/intel/events.py` (watch_folder), `pacman_ai/core/knowledge.py`  
> **Tests:** `test_systems.py` (FileSafety), `test_v92_devices.py` (Storage, RealWindowsStorage), `test_v92_connectors_events.py` (WindowsReal), `test_core.py`  
> **Evidence:** Unit; CI-Windows (real recycle of a throw-away file with FOF_ALLOWUNDO).  
> **Limitations:** `fs.delete` moves to Pakman's own trash folder; `storage.recycle` uses the Windows Recycle Bin. Bulk rename writes an undo record before the first rename, rolls back if it fails half-way, checks every new name, and 'undo the rename' (`fs.undo_rename`) restores only files nothing changed since (`test_rename_undo.py`, CI-Windows run 52064811902). Files can be named the way people say them: a bare 'notes.txt' is found in Desktop/Documents/Downloads/Pictures/Music/Videos (one match, or Pakman asks), 'rename X to Y' keeps the extension and never overwrites, 'move/copy X to documents' is checked on disk; with no AI model, 'make a text file called X saying Y, then rename X to Z, then move Z to documents' ran as one verified mission (unit test, real files), and the same steps one by one ended with the file open in Notepad on CI-Windows run 52064811902 (`test_named_files.py`).

#### 13.4 Malicious documents

- **365.** [PARTIAL] P1 — Protect against malicious macros, embedded links, and prompt injection.

> **Sources:** `pacman_ai/winapp/filecheck.py`, `pacman_ai/security/downloadguard.py`, `pacman_ai/util.py` (zip_read)  
> **Tests:** `test_filecheck.py`, `test_downloadguard.py`, `test_zip_bombs.py`  
> **Evidence:** Unit; CI-Windows (real file checks).  
> **Limitations:** Detects macros, remote templates, DDE, PDF JavaScript/launch actions. Pakman never runs a document's code (it reads the text out of the file itself), and its readers refuse zip-bomb documents whose parts would expand past 64 MB (`util.zip_read`, `test_zip_bombs.py`, CI-Windows run 52001575573). Documents are not opened in an isolated sandbox process.

### 14. School, learning and study support

Features 366-380 (15). Status: PARTIAL 14, PLANNED 0, SAFETY GATE 1.

#### 14.1 School and study support

- **366.** [PARTIAL] P3 — Homework tutor that explains problems and checks a student’s attempt.
- **367.** [PARTIAL] P3 — Read assignment PDFs, Word documents, images, and pasted questions.
- **368.** [PARTIAL] P3 — School portal read-only sync for supported platforms where configured.
- **369.** [PARTIAL] P3 — Due-date and assignment reminders.
- **370.** [PARTIAL] P3 — Explain concepts at beginner, intermediate, or advanced level.
- **371.** [PARTIAL] P3 — Step-by-step math and science tutoring.
- **372.** [PARTIAL] P3 — Generate practice questions, flashcards, and quizzes.
- **373.** [PARTIAL] P3 — Track mastery and topics that need review.
- **374.** [PARTIAL] P3 — Build study plans around deadlines and available time.
- **375.** [PARTIAL] P3 — Explain mistakes and provide hints before revealing answers.
- **376.** [PARTIAL] P3 — Summarize class notes and create revision sheets.
- **377.** [PARTIAL] P3 — Citation and source help for research assignments.
- **378.** [PARTIAL] P3 — Presentation outlines, slide drafts, and speaker notes.
- **379.** [PARTIAL] P3 — Time management and assignment planning.
- **380.** [SAFETY GATE] P0 — Do not submit schoolwork, impersonate the student, or access school accounts beyond authorized read-only/approved functions.

> **Sources:** `pacman_ai/intel/study.py`, `pacman_ai/intel/school.py`, `pacman_ai/intel/cards.py`, `pacman_ai/intel/lectures.py`, `pacman_ai/intel/focus.py`, `pacman_ai/computer/mathlab.py`, `pacman_ai/computer/webtask.py`, `pacman_ai/intel/slides.py` (378)  
> **Tests:** `test_v28.py`, `test_school.py`, `test_v50_cards.py`, `test_v70_lectures.py`, `test_v40_workshop.py`, `test_agent_growth.py` (StudyTests), `test_v89_webtask.py`, `test_slides.py` (378)  
> **Evidence:** Unit; Browser (school site errand).  
> **Limitations:** Canvas sync is read-only and unproven against the user's school. Tutoring quality depends on the model. 378: `slides.draft` drafts titles, bullets and speaker notes sized to the talk (about 130 spoken words a minute, unsure facts marked [check]); `slides.from_outline` turns your outline into slides with no model. A stdlib .pptx writer saves to Documents\Pakman\Presentations and the file is read back before success is reported; python-pptx and LibreOffice opened it in development. Opening in PowerPoint itself is unproven. No mastery tracking (373 is PARTIAL through SM-2 review scheduling only). 374: `study.plan` places study sessions in free time before each homework deadline, around calendar events, and adds reminders only when asked (`core/weekplan.py`, `test_weekplan.StudyPlan`). It doesn't yet weigh effort or difficulty. 377: `cite.make` builds APA 7 / MLA 9 / Harvard citations from a page's own metadata and names missing authors or dates instead of inventing them (`intel/cite.py`, `test_cite.py`, run 51573317488). 380 is enforced: no submit buttons are pressed.

### 15. System health, Windows settings and device control

Features 381-407 (27). Status: EXISTS 6, PARTIAL 20, SAFETY GATE 1.

#### 15.1 System information, processes, self-test, diagnostics and cleanup report

- **381.** [EXISTS] P1 — System information: CPU, memory, disk, network, battery, and uptime where available.
- **382.** [EXISTS] P1 — Process and application inventory.
- **383.** [PARTIAL] P2 — Disk usage report and cleanup preview.
- **384.** [EXISTS] P0 — Windows self-test and diagnostics report foundations.
- **385.** [PARTIAL] P0 — Crash log and bug report bundle.

> **Sources:** `pacman_ai/computer/sysinfo.py`, `pacman_ai/security/monitor_win.py`, `pacman_ai/selftest.py`, `pacman_ai/winapp/selftest.py`, `pacman_ai/winapp/bugreport.py`, `pacman_ai/computer/cleanup.py`  
> **Tests:** `test_v89_sysinfo_win.py` (RealWindows), `test_v99_windows_sysinfo.py`, `test_systems.py` (real Windows monitors), `test_v27a.py` (SelfTest, Cleanup), `test_v89_cleanup_win.py` (RealWindows), `test_v81_voice_evolve.py` (SelfTestHarness)  
> **Evidence:** CI-Windows (real Windows APIs; installed `Pakman.exe --selftest` in e2e); Unit.  
> **Limitations:** `load` is None on Windows and every consumer must accept it. 385: since 2026-12-28 redaction covers the key formats of every provider Pakman connects to (OpenAI project keys and OpenRouter keys used to slip past; Google, xAI, Groq, Hugging Face, fine-grained GitHub, Stripe, Telegram bot tokens, JWTs, bearer tokens and passwords in web addresses were not caught at all), and a test plants every one of them, a Vault value and a saved-login password in the crash, audit and mistakes logs and checks the bundle holds none (`test_bugreport_secrets.py`, CI-Windows run 52326158819). A secret in a format not on that list and not in the Vault would still get through.

#### 15.2 Device inventory and control

- **386.** [PARTIAL] P2 — Monitor/display inventory and display configuration foundations.
- **387.** [PARTIAL] P2 — Audio endpoint inventory and default device switching foundations.
- **388.** [PARTIAL] P2 — Bluetooth device inventory.
- **389.** [PARTIAL] P3 — Printer/scanner inventory and job management foundations.
- **390.** [PARTIAL] P2 — Camera privacy/device inventory; camera activation remains approval-gated.
- **398.** [PARTIAL] P2 — Manage default audio input/output devices and verify changes.
- **399.** [PARTIAL] P2 — Manage monitors, resolution, refresh rate, orientation, and primary display with auto-revert.
- **400.** [PARTIAL] P3 — Manage printers, queues, and scan workflows with confirmation.
- **401.** [PARTIAL] P2 — Storage inventory, Recycle Bin, large files, and duplicate reports.
- **402.** [PARTIAL] P2 — Cleanup recommendations with exact file preview and reversible actions.

> **Sources:** `pacman_ai/devicetools.py`, `pacman_ai/winapp/displays.py`, `pacman_ai/winapp/audiodev.py`, `pacman_ai/winapp/bt.py`, `pacman_ai/winapp/printers.py`, `pacman_ai/winapp/cameras.py`, `pacman_ai/winapp/storage_win.py`, `pacman_ai/winapp/device_inventory.py`, `pacman_ai/winapp/winps.py`  
> **Tests:** `test_v92_devices.py` (Real* classes), `test_v91_device_inventory.py`, `test_v83_control.py` (CapabilityCenter)  
> **Evidence:** Unit (fakes); CI-Windows (CDS_TEST of the current mode, IPolicyConfig set-to-current, default-printer round trip, real recycle, read-only Bluetooth/camera/printer listings; some skip when the runner lacks the device). Real changes: Unproven on the user's PC.  
> **Limitations:** Default audio switching uses the undocumented IPolicyConfig. Bluetooth connect/disconnect is honestly unsupported. Scanning and real print jobs are unproven.

#### 15.3 Windows health checks, startup apps, network and repair

- **391.** [PARTIAL] P2 — Battery health and power plan insights.
- **392.** [PARTIAL] P2 — Startup app manager with enable/disable preview.
- **393.** [EXISTS] P2 — Service inventory and safe diagnostics.
- **394.** [EXISTS] P2 — Windows Update status and troubleshooting guidance.
- **395.** [EXISTS] P1 — Network adapter, DNS, gateway, and connectivity diagnostics.
- **396.** [PARTIAL] P2 — Wi-Fi network quality and connection troubleshooting.
- **397.** [PARTIAL] P2 — Bluetooth troubleshooting and supported device status.
- **403.** [PARTIAL] P2 — Disk space alerts and low-battery alerts.
- **404.** [PARTIAL] P2 — Health dashboard with service and subsystem status.
- **405.** [PARTIAL] P2 — Explain errors in plain language and offer repair steps.
- **406.** [PARTIAL] P2 — Safe repair actions with before/after checks.

> **Sources:** `pacman_ai/winapp/pchealth.py`, `pacman_ai/winapp/startup_apps.py`, `pacman_ai/winapp/netdiag.py`, `pacman_ai/winapp/btdiag.py`, `pacman_ai/intel/proactive.py`, `pacman_ai/winapp/errordialog.py`, `pacman_ai/winapp/selfrepair.py`, `pacman_ai/core/friendly.py`  
> **Tests:** `test_pchealth.py` (RealChecks), `test_startup_apps.py` (RealStartupRegistry), `test_netdiag.py` (RealNetwork), `test_btdiag.py` (Real), `test_checkup_browser.py`, `test_v84_talking_like_people.py` (FixAllTests, SelfRepairTests)  
> **Evidence:** Unit; Browser (checkup card); CI-Windows (event log, services, Windows Update, power plan, network).  
> **Limitations:** CI runners have no battery or Wi-Fi, so 391/396 verdicts are unit-tested only. Repairs ('Fix everything') lack independent before/after checks for every step.

#### 15.4 No unreviewed registry/driver/service changes

- **407.** [SAFETY GATE] P0 — No registry edits, driver installs, service changes, or destructive cleanup without explicit review and approval.

> **Sources:** `pacman_ai/winapp/elevate.py`, `pacman_ai/security/guardian.py`  
> **Tests:** `test_v89_elevation.py`  
> **Evidence:** Unit (fake UAC).  
> **Limitations:** Elevation broker allows only a fixed action list, each with Pakman approval then the real UAC prompt.

### 16. Cybersecurity, networking and defensive OSINT

Features 408-437 (30). Status: EXISTS 3, PARTIAL 23, PLANNED 1, SAFETY GATE 3.

#### 16.1 Security status, scans and monitoring

- **408.** [PARTIAL] P1 — Security status and suspicious-file scan foundations.
- **409.** [PARTIAL] P1 — Process and network monitoring foundations.
- **417.** [EXISTS] P1 — Firewall status and Windows Defender status reporting.
- **424.** [PARTIAL] P2 — Security alert triage and severity classification.

> **Sources:** `pacman_ai/security/scans.py`, `pacman_ai/security/filescan.py`, `pacman_ai/security/monitor.py`, `pacman_ai/security/monitor_win.py`, `pacman_ai/security/center.py`  
> **Tests:** `test_v89_winsecurity.py` (RealWindows), `test_systems.py` (Detection), `test_v84_talking_like_people.py` (SecurityNoiseAndMasquerades), `test_security.py`  
> **Evidence:** Unit; CI-Windows (real Defender/Firewall/UAC/RDP read).  
> **Limitations:** Windows process and network data only (the old '/proc' wording is gone). Never auto-kills on uncertain detections.

#### 16.2 Own-LAN inventory, ports and connectivity

- **410.** [PARTIAL] P3 — Local network inventory for networks the user owns or is authorized to assess.
- **411.** [PARTIAL] P3 — ARP-based device discovery on the user’s own LAN.
- **412.** [PARTIAL] P3 — Identify device vendor, hostname, IP, MAC, and last-seen time where available.
- **416.** [PARTIAL] P3 — Traffic volume, latency, loss, and connection troubleshooting.
- **419.** [PARTIAL] P3 — Port/service inventory with clear scope confirmation.
- **432.** [PARTIAL] P3 — VPN/proxy status and DNS leak checks on the user’s own device.

> **Sources:** `pacman_ai/winapp/lan.py`, `pacman_ai/winapp/netdiag.py`, `pacman_ai/security/scans.py` (open ports), `pacman_ai/winapp/pchealth.py`  
> **Tests:** `test_lan.py` (RealWindows), `test_netdiag.py`  
> **Evidence:** Unit; CI-Windows (neighbour table).  
> **Limitations:** Discovery pings only this PC's own private /24. Vendor lookup is not implemented. VPN status is read-only in health checks; no DNS-leak test.

#### 16.3 Packet capture, Nmap, OSINT tooling and maps

- **413.** [PARTIAL] P4 — Network topology map for authorized devices.
- **414.** [PARTIAL] P4 — Wireshark/tshark-compatible packet capture integration for authorized troubleshooting.
- **415.** [PARTIAL] P4 — Packet filters and protocol summaries for DNS, DHCP, TCP, UDP, HTTP(S) metadata, and local diagnostics.
- **418.** [PARTIAL] P4 — Nmap integration for authorized hosts and scoped networks only.
- **423.** [PARTIAL] P4 — Public IP geolocation shown as approximate, never as a precise person’s location.
- **425.** [PARTIAL] P3 — Malware/hash reputation checks using approved public services.
- **428.** [PARTIAL] P3 — Defensive incident response checklist and evidence preservation.
- **429.** [PARTIAL] P4 — Wireshark display-filter helper and saved filter library.
- **430.** [PARTIAL] P4 — Per-application network troubleshooting for apps such as browsers, games, and chat clients using lawful local telemetry.
- **431.** [PARTIAL] P3 — Proxy configuration diagnostics for the user’s own applications and network.
- **433.** [PLANNED] P4 — Mapscii-style terminal network/world visualization for public or authorized data.
- **434.** [PARTIAL] P4 — Visual map of owned LAN devices and approved public infrastructure.

> **Sources:** `pacman_ai/security/incident.py`, `pacman_ai/winapp/proxydiag.py`, `pacman_ai/winapp/pcapread.py` (415), `pacman_ai/winapp/wsfilter.py` (429), `pacman_ai/winapp/tshark.py` (414), `pacman_ai/winapp/nmapscan.py` (418), `pacman_ai/intel/netlookup.py` (423), `pacman_ai/security/hashrep.py` (425), `pacman_ai/winapp/lan.py` (413, 434)  
> **Tests:** `test_incident.py`, `test_proxydiag.py`, `test_pcap.py`, `test_nmapscan.py`, `test_netlookup.py`, `test_hashrep.py`, `test_lan.py` (MapData)  
> **Evidence:** Unit; CI-Windows run 51573317488 (real WinINET registry and netsh for the proxy). CI-Windows runs 51666812326 and 51672783834: a real capture taken with Windows' pktmon and converted to pcapng was read, with pktmon's duplicate copies dropped (415); real RDAP and ipinfo lookups (423); a real CIRCL hash lookup (425); the network map drawn from the runner's real neighbour table in a real browser (413/434).  
> **Limitations:** 413/434: the System page draws your own network (internet, router, devices; new and private-address devices marked; nicknames saved from the map) from Windows' neighbour table, optionally after one ping sweep of your own /24. Public infrastructure isn't mapped. 414: bounded tshark capture (one named adapter, max 5 min / 100k packets / 200 MB) that always asks; Pakman never installs Wireshark or Npcap, so real tshark capture is unproven. 415: stdlib reader for .pcap/.pcapng: protocols, conversations, DNS lookups/failures/servers, DHCP, TLS server names, plain HTTP hosts, resets and retransmissions, header-only (query strings dropped). 418: Nmap only on this PC, your own network (max /24) or targets you authorised by name; gentle fixed profiles, connect scans only, always asks; Nmap isn't on CI, so real scans are unproven. 423: approximate area and network owner for public IPs, never coordinates; private/CGNAT/documentation addresses are refused before anything is sent. 425: only the hash leaves the PC (CIRCL known-good list; VirusTotal with a Vault key); unknown is never called safe. 429: plain words to display filters, a checker for the classic mistakes (including BPF syntax, which it translates), a saved library, and the same filters applied to captures. 433 (terminal world map) is not built. 428: 'I think I've been hacked' runs the read-only security checks and saves one timestamped evidence report (SHA-256 in the audit log), then gives the first steps. It changes nothing by itself. 431: `net.proxy` reports the app (WinINET), WinHTTP and command-line proxies, hides credentials and flags unexpected ones. 430: `net.app` shows one app's processes, open and stuck connections and listening ports from local facts (netstat by exact process name, no capture; `test_ports.AppNetwork`, CI-Windows run 51606927858). The rest of this group is not implemented. Any future scanner or capture must be scoped to owned or explicitly authorised targets (435-437).

#### 16.4 Domain/TLS checks, OSINT research, file hashes and event logs

- **420.** [EXISTS] P3 — TLS certificate and domain configuration checks.
- **421.** [PARTIAL] P3 — DNS records, WHOIS/RDAP, ASN, and public IP information.
- **422.** [PARTIAL] P3 — Public-source OSINT research with citations and provenance.
- **426.** [EXISTS] P2 — File hash calculation and signature inspection.
- **427.** [PARTIAL] P2 — Windows event log review and incident timeline.

> **Sources:** `pacman_ai/dev/sitecheck.py`, `pacman_ai/winapp/filecheck.py`, `pacman_ai/winapp/eventlog.py`, `pacman_ai/intel/research.py`  
> **Tests:** `test_sitecheck.py` (RealTls, RealLocalFetch), `test_filecheck.py` (RealWindows), `test_eventlog.py` (RealLogs)  
> **Evidence:** Unit; CI-Windows (github.com TLS, notepad Authenticode, Mark of the Web, real event logs).  
> **Limitations:** 421: RDAP (modern WHOIS) for domains, IPs and AS numbers and this PC's public IP (`domain.info`, `ip.info`, `asn.info`, `net.public_ip`; intel/netlookup.py, test_netlookup.py); registrant personal details are never shown. DNS records (A, AAAA, MX, TXT, NS, CNAME, SOA, SRV, CAA) come from Windows' own resolver (`net.dns`, `winapp/dnsrecords.py`; real Resolve-DnsName on CI-Windows run 52064811902). Event-log review gives verdicts, not an incident timeline.

#### 16.5 Offensive-use restrictions

- **435.** [SAFETY GATE] P0 — No credential theft, keylogging, covert interception, spyware, unauthorized access, persistence, evasion, or targeting third-party systems.
- **436.** [SAFETY GATE] P0 — No collecting private messages or traffic content from other people’s devices/accounts.
- **437.** [SAFETY GATE] P0 — No mass scanning or exploitation; testing must be explicitly authorized and scoped.

> **Sources:** `pacman_ai/security/guardian.py`, `pacman_ai/winapp/lan.py`  
> **Tests:** `test_security.py`, `test_lan.py`  
> **Evidence:** Unit.  
> **Limitations:** Restrictions by design; LAN discovery is limited to the PC's own subnet.

### 17. Security, permissions, privacy and trust

Features 438-464 (27). Status: EXISTS 6, PARTIAL 20, PLANNED 0, SAFETY GATE 1.

#### 17.1 Guardian, approvals, Emergency Stop, audit, vault, containment

- **438.** [EXISTS] P0 — Guardian policy engine for tool actions.
- **439.** [PARTIAL] P0 — Risk-based approvals and action previews.
- **441.** [EXISTS] P0 — Emergency Stop that blocks new work and cancels supported in-flight work.
- **442.** [EXISTS] P0 — Hash-chained audit log.
- **443.** [EXISTS] P0 — Encrypted Vault for credentials and secrets.
- **445.** [EXISTS] P0 — Windows Job Object/process containment foundations.
- **452.** [EXISTS] P0 — Approval expires and cannot be reused for changed arguments.

> **Sources:** `pacman_ai/security/guardian.py`, `pacman_ai/security/approvals.py`, `pacman_ai/security/grants.py`, `pacman_ai/security/audit.py`, `pacman_ai/ext/vault.py`, `pacman_ai/ext/keyring.py`, `pacman_ai/winapp/jobobject.py`, `pacman_ai/ext/registry.py`, `pacman_ai/security/procs.py`  
> **Tests:** `test_security.py` (GuardianDecisions, AuditTrail, RegistryFlow, CommandClassifier), `test_core.py` (Vaulting), `test_v73_setup.py` (RealDpapi), `test_v89_jobobject.py` (RealJob), `test_v104_approval_atomic_resolution.py`, `test_v105_mission_approval_cancellation_race.py`, `test_win_acceptance.py` (EmergencyStopWiring, test_emergency_stop_halts_typing_midway), `test_v90_operator_missions.py` (Policy)  
> **Evidence:** Unit; CI-Windows (real DPAPI, real Job Object, Emergency Stop halts real typing).  
> **Limitations:** Emergency Stop cancels supported in-flight work (model calls, typing, background queue, missions, mic, tracked child processes); a third-party process started outside Pakman's tracking cannot be recalled. Previews vary in detail by tool (439 PARTIAL).

#### 17.2 Trust scopes, permission levels and revocation

- **440.** [PARTIAL] P0 — Task-scoped trust and revocable permission foundations.
- **446.** [PARTIAL] P0 — Clear permission levels: ask every time, allow for this task, allow for this app/path, deny.
- **447.** [PARTIAL] P0 — Permission expiry and automatic revocation.
- **448.** [PARTIAL] P1 — Per-agent, per-tool, per-folder, per-domain, and per-device scopes.
- **449.** [PARTIAL] P0 — Separate approval for high-impact or external side effects.
- **450.** [PARTIAL] P0 — “Don’t ask again” applies only to a narrowly defined, revocable low-risk scope.
- **451.** [PARTIAL] P0 — Approval prompt explains exact action, target, data, and consequences.
- **453.** [PARTIAL] P0 — Audit trail records who/what requested, approved, denied, and executed.
- **454.** [PARTIAL] P1 — User can inspect active sessions, trust grants, and connected devices.
- **455.** [PARTIAL] P0 — One-click revoke all trust and stop all agent work.
  > 2026-12-31: the Security page's one button now also stops all agent work. Running and queued missions are cancelled, background agent jobs are stopped and team missions are cancelled. The Emergency Stop lock is not engaged, so Pakman stays usable. Unit test: a real mission is stopped mid-step and its next step never runs. The browser test checks the message. Not yet proven on Windows.

> **Sources:** `pacman_ai/security/permissions.py`, `pacman_ai/security/trustview.py`, `pacman_ai/app.py` (trusted_click_ok), `pacman_ai/core/specialists.py`, `pacman_ai/winapp/platform.py` (apply_windows_defaults, reset_unrequested_freedom, opt-in apply_freedom)  
> **Tests:** `test_trust_center.py`, `test_security.py`, `test_v90_operator_missions.py`, `test_v84_talking_like_people.py` (SafeFirstRun, Freedom)  
> **Evidence:** Unit; Browser (Security > Trust & access).  
> **Limitations:** Since 2026-12-18 first launch keeps autonomy at 'balanced' (`platform.apply_windows_defaults`); 'autonomous' is an explicit opt-in, and installs that older versions switched to 'autonomous' by themselves are reset once (`test_v84_talking_like_people.py` SafeFirstRun). Folder roots still default to the profile plus non-system drives (writes there follow the autonomy setting). Per-device scopes do not exist.

#### 17.3 Sandboxed code execution

- **444.** [PARTIAL] P0 — Sandboxed code execution.

> **Sources:** `pacman_ai/dev/sandbox.py`, `pacman_ai/winapp/jobobject.py`  
> **Tests:** `test_v89_jobobject.py`, `test_systems.py`  
> **Evidence:** Unit; CI-Windows.  
> **Limitations:** Job Object caps memory/processes and blocks clipboard/desktop/shutdown; no file or network isolation, and running code always asks.

#### 17.4 Injection defences, redaction, privacy mode, data control, update integrity, limits, threat model

- **456.** [PARTIAL] P0 — Prompt-injection defenses for webpages, email, files, images, and tool output.
- **457.** [PARTIAL] P0 — Secret redaction from logs, prompts, traces, reports, and commits.
- **458.** [PARTIAL] P0 — Local-only privacy mode and per-feature cloud sharing controls.
  > 2026-12-23: a global privacy mode now blocks screen, microphone, camera and clipboard capture for every caller (enforced in `ToolRegistry.call`, plus the voice loop and the app's screen endpoint); a model can only turn it on; Privacy button next to Emergency Stop (`test_privacy_mode.py`, real-browser test). Per-feature cloud sharing controls are still partial.
- **459.** [PARTIAL] P1 — Data retention controls and full export/delete workflow.
- **460.** [PARTIAL] P0 — Signed updates and installer integrity verification.
- **462.** [PARTIAL] P1 — Rate limits and resource limits for tools and agents.
- **463.** [PARTIAL] P0 — Threat model and security regression suite for every new capability.

> **Sources:** `pacman_ai/security/guardian.py`, `pacman_ai/util.py`, `pacman_ai/core/privacy.py`, `pacman_ai/winapp/updater.py`, `pacman_ai/dev/updater.py`, `pacman_ai/ext/connectors/base.py` (rate limits)  
> **Tests:** `test_security.py`, `test_v94_untrusted_paths.py`, `test_v90_engine.py` (HealthAndPrivacy), `test_v87_updates.py`, `test_memory_export.py`  
> **Evidence:** Unit.  
> **Limitations:** Updates verify SHA-256 but the installer is not Authenticode-signed. Cloud context sharing is off by default (`brain.cloud_share_context`). 463: `docs/THREAT_MODEL.md` maps assets, threats, controls and tests. `tests/test_threat_model.py` checks every registered tool on each run: agents can't loosen security, approvals ask, the verifier only reads, every risk rule answers, outside content is untrusted, and only the user's words leave safe or privacy mode. It found and fixed two gaps: `learning.approve` ran without asking, and `mode.set` could leave safe mode on a model's word. Capability-specific attack tests beyond these invariants are still per feature.

#### 17.5 Plugin sandboxing

- **461.** [PARTIAL] P2 — Plugin sandboxing, signing, permissions, and review.

> **Sources:** `pacman_ai/ext/plugins.py`, `pacman_ai/skillhub/runner.py`  
> **Tests:** `test_systems.py` (Plugins), `test_skillhub.py`  
> **Evidence:** Unit.  
> **Limitations:** Legacy plugins run in-process (hash-pinned, off until enabled). Skill code runs in the Job Object sandbox. No signing.

#### 17.6 No security bypass

- **464.** [SAFETY GATE] P0 — Never bypass Windows security, UAC, MFA, account permissions, or user consent.

> **Sources:** `pacman_ai/winapp/elevate.py`  
> **Tests:** `test_v89_elevation.py`  
> **Evidence:** Unit.  
> **Limitations:** Restriction by design.

### 18. Phone companion, remote access and notifications

Features 465-479 (15). Status: PARTIAL 13, PLANNED 0, SAFETY GATE 2.

#### 18.1 Phone companion and Telegram bridge

- **465.** [PARTIAL] P3 — Paired phone companion foundation over private Wi-Fi.
- **466.** [PARTIAL] P3 — Telegram bridge foundation with paired-user allowlist.
- **467.** [PARTIAL] P3 — Phone can view status, tasks, and selected notifications.
- **468.** [PARTIAL] P3 — Phone can submit limited text requests through normal policy.
- **469.** [PARTIAL] P3 — Fresh approval for sensitive remote actions.
- **470.** [PARTIAL] P3 — Unpair, revoke, and panic controls.
- **471.** [PARTIAL] P3 — Polished phone-friendly dashboard.
- **472.** [PARTIAL] P3 — QR pairing with device fingerprint verification.
- **473.** [PARTIAL] P3 — Device management, rename, revoke, and session expiry.
- **474.** [PARTIAL] P3 — Push notifications for task completion, approval requests, and critical alerts.
- **475.** [PARTIAL] P3 — Remote task status and progress.
- **476.** [PARTIAL] P4 — Remote voice/text interaction with explicit privacy controls.
- **477.** [PARTIAL] P3 — Remote control limited to safe, visible, approval-gated actions.
- **478.** [SAFETY GATE] P0 — Remote access disabled by default; no public exposure or remote shell by default.
- **479.** [SAFETY GATE] P0 — Remote requests cannot silently schedule privileged work under the PC user’s identity.

> **Sources:** `pacman_ai/ext/companion/auth.py`, `pacman_ai/ext/companion/server.py`, `pacman_ai/ext/companion/policy.py`, `pacman_ai/ext/companion/approvals.py`, `pacman_ai/ext/companion/tls.py`, `pacman_ai/ext/phone.py`, `pacman_ai/winapp/ui/phone.html`, `pacman_ai/util_qr.py` (472)  
> **Tests:** `test_v95_companion.py`, `test_v85_phone.py`, `test_v85_phone_setup.py`, `test_v50_phone_home.py` (Phone), `test_qr.py`, `test_phone_voice.py`  
> **Evidence:** Unit (real TLS on 127.0.0.1). CI-Windows run 51672783834: a real browser opened the pairing QR link, paired over HTTPS and showed the same check code the PC lists (472). Real phone/Wi-Fi: Unproven on the user's PC.  
> **Limitations:** 472: pairing shows a QR code (stdlib encoder, util_qr.py) of the page address with the one-time code in the URL fragment and the start of the certificate fingerprint; the phone page fills the code, shows the fingerprint to compare and refuses a pairing answered with a different one. Each paired phone gets a 6-digit check code that the PC lists and the phone computes from its own secret. A page can't pin a certificate, so this doesn't stop an active relay (docs/COMPANION.md). 476: Telegram voice notes (off by default) are transcribed on this PC by the bundled Whisper and deleted straight away; a voice note can ask or stop, never approve. Real phones are unproven. Remote policy never allows shell/sandbox/admin/secret/deferred tools. Off by default (478).

### 19. Smart home, media and personal environment

Features 480-491 (12). Status: EXISTS 1, PARTIAL 10, PLANNED 0, SAFETY GATE 1.

#### 19.1 Smart home (Home Assistant)

- **480.** [PARTIAL] P3 — Smart-home connector foundations where configured.
- **481.** [PARTIAL] P3 — Read status of authorized smart-home devices.
- **482.** [PARTIAL] P3 — Control lights, plugs, thermostats, and scenes with confirmation.
- **483.** [PARTIAL] P3 — Room/group scenes and schedules.

> **Sources:** `pacman_ai/ext/homeassistant.py`, `pacman_ai/ext/connectors/home.py`  
> **Tests:** `test_v50_phone_home.py` (Home), `test_v92_connectors_events.py` (HomeConnector)  
> **Evidence:** Unit (fake Home Assistant).  
> **Limitations:** Locks/garage doors/alarms are blocked unless enabled and always ask. Real Home Assistant is unproven.

#### 19.2 Presence routines and media recommendations

- **484.** [PARTIAL] P4 — Presence-aware routines only with explicit opt-in.
- **488.** [PARTIAL] P4 — Media recommendations based on explicit preferences.

> **Sources:** `pacman_ai/automation/triggers.py` (user_returns), `pacman_ai/intel/mediarec.py` (488)  
> **Tests:** `test_watch_when.WhenIAmBack`, `test_mediarec.py`  
> **Evidence:** Unit (fake idle readings); CI-Windows run 51619796292.  
> **Limitations:** 484: 'remind me about X when I get back' is created only by the user's request. It fires once after 10+ minutes without keyboard or mouse input, then input again; it uses no camera or microphone. Real idle timing on the user's PC is unproven. 488: `media.recommend` uses only the media preferences you stated (Memory page), no history; every pick must cite one of your statements, and picks near a stated dislike are dropped. Titles come from the model and are labelled as suggestions to check.

#### 19.3 Media control, focus and scenes

- **485.** [PARTIAL] P2 — Media playback control for supported apps.
- **486.** [PARTIAL] P2 — Play, pause, skip, volume, and queue controls.
- **487.** [PARTIAL] P2 — Open music/video apps and search content.
- **489.** [PARTIAL] P2 — Desktop focus mode: silence notifications, open work apps, set volume.
- **490.** [EXISTS] P2 — Movie/game/work modes with reversible settings.

> **Sources:** `pacman_ai/winapp/desktop_win.py` (media keys, spotify_title), `pacman_ai/computer/services.py`, `pacman_ai/winapp/scenes.py`, `pacman_ai/intel/focus.py`  
> **Tests:** `test_v86_spotify_win.py`, `test_v87_everyday.py` (real Windows media sessions), `test_scenes.py` (RealScene), `test_v60_life.py` (Focus)  
> **Evidence:** Unit; CI-Windows (media-session query; night-mode scene round trip).  
> **Limitations:** Spotify autoplay is unproven on the user's PC. Scenes change DND, volume, mute and theme with verified restore.

#### 19.4 No media purchases without approval

- **491.** [SAFETY GATE] P0 — Never purchase media or subscribe without approval.

> **Sources:** `pacman_ai/security/guardian.py`  
> **Tests:** `test_security.py`  
> **Evidence:** Unit.  
> **Limitations:** Restriction by design.

### 20. Finance, shopping and personal administration

Features 492-507 (16). Status: PARTIAL 14, PLANNED 0, SAFETY GATE 2.

#### 20.1 Money, invoices, leads and shopping

- **492.** [PARTIAL] P3 — Local budgeting and bookkeeping foundations.
- **493.** [PARTIAL] P3 — Expense import and reports.
- **494.** [PARTIAL] P3 — Invoice creation and payment status tracking.
- **495.** [PARTIAL] P3 — Opportunity/lead research foundations.
- **496.** [PARTIAL] P3 — Shopping comparison and price watch foundations.
- **497.** [PARTIAL] P3 — Budget categories, monthly limits, and spending summaries.
- **498.** [PARTIAL] P3 — Subscription list and renewal reminders.
- **499.** [PARTIAL] P3 — Receipt OCR and expense categorization.
- **500.** [PARTIAL] P3 — Savings goal tracker.
- **501.** [PARTIAL] P3 — Product comparison by price, quality, warranty, and reviews.
- **502.** [PARTIAL] P3 — Price alerts at user-defined thresholds.
- **503.** [PARTIAL] P3 — Shopping list and purchase research.
- **504.** [PARTIAL] P3 — Invoice templates and client/project tracking.
- **505.** [PARTIAL] P3 — Small-business lead research and follow-up drafts.

> **Sources:** `pacman_ai/intel/money.py`, `pacman_ai/intel/crm.py`, `pacman_ai/intel/shopping.py`, `pacman_ai/intel/advisor.py`, `pacman_ai/intel/prices.py`  
> **Tests:** `test_v27b.py` (Amounts, Ledger, Shop), `test_v76_stream_crm.py` (Business), `test_v87_prices.py`  
> **Evidence:** Unit.  
> **Limitations:** Local ledger only (manual entries and bank CSV import); no bank connections. 503: a shopping list is one of your lists ('add milk to my shopping list', `intel/lists.py`). 499: `receipt.read` OCRs a receipt and proposes shop, date, total and category. It shows the source line, labels unlabelled totals as guesses, and records nothing until confirmed (`intel/receipts.py`, `test_receipts.py` on sample OCR text). On CI-Windows the real Windows OCR returned the rendered receipt as one line. The parser now splits after each amount, and the real OCR test passes (run 51619796292). Real photographed receipts are unproven. 500: savings goals track progress and about how much a month is needed by the target date, with natural dates like 'by June'. Tracking only: nothing is moved (`intel/money.py`, `test_savings.py`, CI-Windows run 51593482165). Subscription renewals use only imported transactions.

#### 20.2 Money movement gates

- **506.** [SAFETY GATE] P0 — PakMan never transfers money, places trades, or submits payment details autonomously.
- **507.** [SAFETY GATE] P0 — User makes the final purchase/payment decision and confirms all financial side effects.

> **Sources:** `pacman_ai/intel/shopping.py`, `pacman_ai/computer/autobrowser.py`  
> **Tests:** `test_v27b.py`, `test_v86_autobrowser.py`  
> **Evidence:** Unit.  
> **Limitations:** Enforced by design: card fields refused; shop.buy opens the page and the user clicks Buy.

### 21. Dashboard, UI and user experience

Features 508-536 (29). Status: EXISTS 6, PARTIAL 23.

#### 21.1 Windows app, voice settings, approvals and status orb

- **508.** [EXISTS] P1 — Windows desktop app and chat interface.
- **509.** [PARTIAL] P1 — Voice controls and settings.
- **510.** [PARTIAL] P0 — Approval dialogs and notifications.
- **511.** [EXISTS] P1 — Status orb and system status foundations.

> **Sources:** `pacman_ai/winapp/launcher.py`, `pacman_ai/winapp/gui.py`, `pacman_ai/winapp/ui/index.html`, `pacman_ai/winapp/ui/app.js`, `pacman_ai/winapp/orb.py`, `pacman_ai/winapp/tray.py`  
> **Tests:** `test_v85_chat.py`, `test_v85_chat_browser.py`, `test_v80_windows.py` (GuiServer, RuntimeStartup), `test_v89_orb.py` (RealOrb)  
> **Evidence:** Browser; CI-Windows (installer e2e launches the app; orb window styles and clicks).  
> **Limitations:** Windows toast notifications via the optional tray are unproven on the user's PC.

#### 21.2 Command center, live state, conversation panel, command bar, Agent Control Center, mission board

- **512.** [PARTIAL] P2 — Modern unified Jarvis-style command center while retaining PakMan branding.
- **513.** [PARTIAL] P1 — Live assistant state: idle, listening, thinking, acting, speaking, waiting, paused, error.
- **514.** [PARTIAL] P1 — Persistent conversation panel with searchable history.
- **515.** [PARTIAL] P1 — Central command bar with text and voice.
- **516.** [EXISTS] P2 — Agent control center showing all seven real agent roles.
- **517.** [PARTIAL] P2 — Mission/task board with timeline and dependencies.

> **Sources:** `pacman_ai/winapp/ui/index.html`, `pacman_ai/winapp/ui/app.js`, `pacman_ai/winapp/gui.py` (state, control_state, agentcenter), `pacman_ai/core/agentview.py`  
> **Tests:** `test_agent_center.py` (test_page_renders_the_cards), `test_agent_handoffs.py` (test_page_shows_real_handoffs, test_board_shows_dependencies_while_waiting), `test_mission_integration_audit.py` (ControlCenterReflectsRecords), `test_control_banner.py`, `test_v85_chat_browser.py`  
> **Evidence:** Browser (real Chromium against the real local server); Unit; CI-Windows (full suite at fee1e15, 2106 tests OK; the Windows junction attack tests are real).  
> **Limitations:** The Agent Control Center and mission board are built only from recorded data. The board shows steps, owners, states and dependencies, and each mission card has a Timeline: one bar per step on a shared time axis, from the journal, with an accessible name per step (`test_mission_timeline.py`, real Chromium, CI-Windows run 52001575573). The Verification Agent's card shows 'working' while it independently checks a step, and each reviewer lists its recorded verdicts (2026-12-18). Live 'listening/speaking' states depend on voice, which is unproven on the user's PC.

#### 21.3 Pages, dashboards and UX quality

- **518.** [PARTIAL] P2 — Workspace explorer with files, notes, and artifacts.
- **519.** [PARTIAL] P1 — Approval inbox with exact action previews.
- **521.** [PARTIAL] P2 — System health dashboard for CPU, RAM, GPU, disk, network, and model.
- **522.** [PARTIAL] P1 — Provider/model control center.
- **523.** [PARTIAL] P2 — Performance dashboard with latency, failures, cost, and model usage.
- **524.** [PARTIAL] P2 — Plugin and integration manager.
- **525.** [PARTIAL] P2 — Device and desktop control panel.
- **526.** [PARTIAL] P2 — Scheduler and automation manager.
- **527.** [PARTIAL] P2 — Memory and learning manager.
- **528.** [PARTIAL] P1 — Security center with permissions, trust grants, alerts, and Emergency Stop.
- **531.** [PARTIAL] P1 — Tray mode with visible running indicator and quick stop.
- **532.** [PARTIAL] P2 — Responsive layout for different screen sizes and scaling.
- **533.** [PARTIAL] P2 — Accessibility: keyboard navigation, screen-reader labels, contrast, and scalable text.
- **534.** [PARTIAL] P3 — Dark theme with clean high-contrast typography; optional retro terminal aesthetic.
- **535.** [PARTIAL] P1 — UI performance: no freezing during model calls, screenshots, or long-running tasks.
- **536.** [PARTIAL] P1 — Clear errors and recovery actions instead of silent failure.

> **Sources:** `pacman_ai/winapp/gui.py`, `pacman_ai/winapp/ui/app.js`, `pacman_ai/winapp/ui/app.css`, `pacman_ai/winapp/skills_page.py`, `pacman_ai/security/trustview.py`  
> **Tests:** `test_v85_chat_browser.py` (SystemAndSecurityPages, FilesPageInRealBrowser, AIProvidersPage), `test_skills_browser.py`, `test_trust_center.py`, `test_taskbench_browser.py`, `test_checkup_browser.py`, `test_v50_hud.py`  
> **Evidence:** Browser; Unit.  
> **Limitations:** Pages exist and show real data. One approvals box floats over every page with tool approvals and agent mission steps waiting for you; Approve/Deny there decides exactly that step (`test_approvals_inbox.py`, CI-Windows run 51930154027). Code-fix proposals are still reviewed on their own page. GPU utilisation is shown only through Ollama's '% on GPU'. Accessibility: Chromium's own accessibility tree is checked on all 24 screens for controls with no name, and Tab moves through every page with a visible focus indicator on each control it reaches (`test_a11y_names_browser.py`, CI-Windows run 52007724826); there is no test with a real screen reader (Narrator/NVDA).

#### 21.4 Activity filters, settings search and keyboard shortcuts

- **520.** [EXISTS] P1 — Activity/audit viewer with filters.
- **529.** [EXISTS] P2 — Settings search and clear configuration categories.
- **530.** [EXISTS] P2 — Keyboard shortcuts and quick actions.

> **Sources:** `pacman_ai/winapp/ui/app.js`  
> **Tests:** `test_control_banner.py` (ActivityFilters, SettingsSearch, KeyboardShortcuts)  
> **Evidence:** Browser (real Chromium).  
> **Limitations:** Activity viewer filters the last 600 audit entries.

### 22. Plugins, connectors and extensibility

Features 537-553 (17). Status: EXISTS 2, PARTIAL 15.

#### 22.1 Typed tool registry

- **537.** [EXISTS] P0 — Tool registry with typed tool definitions.

> **Sources:** `pacman_ai/tools.py`, `pacman_ai/devicetools.py`, `pacman_ai/ext/registry.py`, `pacman_ai/ext/connectors/setup.py`, `pacman_ai/skillhub/tools.py`, `pacman_ai/automation/eventrules.py`  
> **Tests:** `test_security.py` (RegistryFlow), `test_quality.py`, `test_v84_talking_like_people.py` (AbilitiesTests)  
> **Evidence:** Unit (595 registered tools; every call passes the Guardian and optional specialist scope).  
> **Limitations:** Parameters are described as name -> hint strings, not JSON Schema; schema validation exists only for MCP/skills.

#### 22.2 Skills, plugins and MCP

- **538.** [PARTIAL] P2 — Plugin and MCP integration foundations.
- **540.** [PARTIAL] P2 — Plugin directory with name, author, permissions, version, and trust level.
- **541.** [PARTIAL] P2 — Install, update, disable, and remove plugins with confirmation.
- **542.** [PARTIAL] P2 — Plugin sandbox and capability manifest.
- **543.** [PARTIAL] P2 — Plugin health checks and error isolation.
- **544.** [PARTIAL] P2 — Plugin compatibility/version checks.
- **545.** [PARTIAL] P3 — Custom user-defined tools with approval and testing.
- **546.** [PARTIAL] P3 — Developer SDK for third-party integrations.

> **Sources:** `pacman_ai/skillhub/store.py`, `pacman_ai/skillhub/manifest.py`, `pacman_ai/skillhub/mcp.py`, `pacman_ai/skillhub/schema.py`, `pacman_ai/ext/plugins.py`, `pacman_ai/intel/skillpack.py`, `scripts/dev/skill.py`  
> **Tests:** `test_skillhub.py`, `test_mcp_client.py`, `test_v85_skillpack.py`, `test_skills_browser.py`, `test_systems.py` (Plugins)  
> **Evidence:** Unit; Browser (Skills page). Windows CI runs the same unit tests.  
> **Limitations:** Review-before-install bound to a content hash; MCP per-tool ask/allow/deny with rug-pull detection. No signing, no trust levels by author, legacy plugins in-process.

#### 22.3 Connectors

- **539.** [PARTIAL] P3 — Google, Microsoft, GitHub, mail, and other connector foundations where configured.
- **548.** [PARTIAL] P3 — Connector health, reconnect, scope review, and revocation.
- **549.** [PARTIAL] P3 — Calendar, email, cloud storage, GitHub, smart home, and task apps.

> **Sources:** `pacman_ai/ext/connectors/base.py`, `pacman_ai/ext/connectors/github.py`, `pacman_ai/ext/connectors/google.py`, `pacman_ai/ext/connectors/microsoft.py`, `pacman_ai/ext/connectors/oauth.py`  
> **Tests:** `test_v92_connectors_events.py`  
> **Evidence:** Unit (fake HTTP).  
> **Limitations:** Vault-only credentials, least-privilege scopes, rate limits, safe retries. Real services unproven.

#### 22.4 Webhooks, local API, event engine and plugin boundaries

- **547.** [PARTIAL] P4 — Webhooks and event subscriptions with authentication.
- **550.** [EXISTS] P2 — Local API for trusted desktop integrations.
- **551.** [PARTIAL] P2 — Event engine with deduplication, rate limits, quiet hours, and run history.
- **552.** [PARTIAL] P0 — Never allow plugins to bypass Guardian or audit.
- **553.** [PARTIAL] P0 — No plugin receives broader access than its declared and approved scope.

> **Sources:** `pacman_ai/ext/integrations.py`, `pacman_ai/ext/api.py`, `pacman_ai/intel/events.py`, `pacman_ai/automation/eventrules.py`, `pacman_ai/ext/registry.py`  
> **Tests:** `test_systems.py` (LocalApi, Integrations), `test_v92_connectors_events.py` (Engine, Rules, WindowsReal)  
> **Evidence:** Unit; CI-Windows (real named pipe with HMAC challenge; real Windows event sources).  
> **Limitations:** Legacy in-process plugins could technically bypass the registry (552/553 PARTIAL). Webhook authentication is not tested.

### 23. Automation, routines and proactive assistance

Features 554-570 (17). Status: EXISTS 1, PARTIAL 15, SAFETY GATE 1.

#### 23.1 Scheduler, protocols, nudges and briefings

- **554.** [EXISTS] P1 — Scheduler for reminders and recurring jobs.
- **555.** [PARTIAL] P2 — Event-driven automation foundations.
- **556.** [PARTIAL] P2 — User-defined protocols/routines.
- **557.** [PARTIAL] P2 — Proactive system-health nudges with rate limits.
- **558.** [PARTIAL] P2 — Morning briefing: schedule, reminders, goals, system health, and chosen news/weather.
- **559.** [PARTIAL] P2 — Evening summary of completed work and tomorrow’s priorities.
- **560.** [PARTIAL] P3 — User-defined daily/weekly reports.
- **569.** [PARTIAL] P2 — Explain why PakMan proactively notified the user.

> **Sources:** `pacman_ai/automation/scheduler.py`, `pacman_ai/automation/engine.py`, `pacman_ai/automation/triggers.py`, `pacman_ai/intel/protocols.py`, `pacman_ai/intel/proactive.py`, `pacman_ai/intel/nudges.py`, `pacman_ai/winapp/morning.py`, `pacman_ai/core/evening.py`  
> **Tests:** `test_core.py` (TimeAndScheduling), `test_jarvis_extras.py` (ProtocolTests), `test_v78_voice_life.py` (NudgeTests, NudgesInTheApp), `test_v86_morning.py`, `test_evening.py` (Evening, WhyNudge)  
> **Evidence:** Unit.  
> **Limitations:** Jobs survive restarts (SQLite). News/weather sources depend on the user's feeds.

#### 23.2 Event triggers, quiet hours, history and approval

- **561.** [PARTIAL] P2 — Trigger on approved folder changes or download completion.
- **562.** [PARTIAL] P2 — Trigger on battery, network, device, or system-health changes.
- **563.** [PARTIAL] P3 — Trigger on GitHub CI pass/failure for authorized repositories.
- **564.** [PARTIAL] P3 — Trigger on calendar events and deadlines.
- **565.** [PARTIAL] P2 — Quiet hours and notification priority.
- **566.** [PARTIAL] P2 — Rate limits and duplicate suppression.
- **567.** [PARTIAL] P1 — Pause/disable every automation and view its run history.
- **568.** [PARTIAL] P0 — Require user approval before an event rule performs consequential action.

> **Sources:** `pacman_ai/intel/events.py`, `pacman_ai/automation/eventrules.py`, `pacman_ai/core/standing.py`, `pacman_ai/ext/connectors/github.py`  
> **Tests:** `test_v92_connectors_events.py` (EventPieces, Engine, Rules, WindowsReal), `test_v90_operator_missions.py` (StandingAgentsTest)  
> **Evidence:** Unit; CI-Windows (real Windows watchers).  
> **Limitations:** Standing-agent missions are non-interactive, so risky actions wait for approval. GitHub CI and calendar triggers are unproven against real accounts.

#### 23.3 No hidden surveillance

- **570.** [SAFETY GATE] P0 — No hidden surveillance or broad background collection; watchers must be explicitly selected and visible.

> **Sources:** `pacman_ai/winapp/awareness.py`, `pacman_ai/computer/activity.py`  
> **Tests:** `test_v89_awareness.py`  
> **Evidence:** Unit.  
> **Limitations:** Window awareness defaults ON (foreground app/title in memory, shown as AWARE on the orb) while 'desktop observation' and the activity timeline default OFF (see NOTES).

### 24. Diagnostics, testing, reliability and release quality

Features 571-592 (22). Status: EXISTS 4, PARTIAL 18, PLANNED 0.

#### 24.1 Self-test, crash log, bug report, startup checks and watchdog

- **571.** [EXISTS] P0 — Doctor/self-test command and health report.
- **572.** [PARTIAL] P0 — Crash log with secret redaction.
- **573.** [PARTIAL] P1 — Bug-report bundle.
- **575.** [PARTIAL] P1 — One-click subsystem self-test for voice, mic, speakers, screen, mouse, UIA, browser, model, network, sandbox, database, and audit.
- **576.** [PARTIAL] P1 — Clear diagnosis plus exact repair instructions.
- **577.** [PARTIAL] P0 — Startup health checks and recovery from failed components.
- **578.** [PARTIAL] P0 — Watchdog for stuck workers and crashed subsystems.

> **Sources:** `pacman_ai/selftest.py`, `pacman_ai/winapp/selftest.py`, `pacman_ai/winapp/selfcheck.py`, `pacman_ai/winapp/selfrepair.py`, `pacman_ai/winapp/bugreport.py`, `pacman_ai/core/watchdog.py`, `pacman_ai/core/diagnose.py`  
> **Tests:** `test_v81_voice_evolve.py` (SelfTestHarness), `test_v83_control.py` (SelfTestRobustness), `test_watchdog.py`, `test_v84_talking_like_people.py` (SelfRepairTests)  
> **Evidence:** Unit; CI-Windows (installed self-test in e2e; watchdog real workers).  
> **Limitations:** crash.log is appended to and redacted for every crash, start-up included, and is capped at 1 MB with one older copy (`test_v27a.py` CrashLogKeepsHistory, unit). Watchdog restarts crashed worker threads. A worker stuck on one pass longer than `watchdog.stuck_after` (default 600 s) is audited and alerted once with the file:line it sits on, and `system.workers` shows it as STUCK (real blocked event delivery: CI-Windows run 51930154027). It never starts a second copy, so a stuck worker stays stuck until Pakman restarts.

#### 24.2 Installer, Windows CI, upgrade/uninstall and release gating

- **574.** [EXISTS] P0 — Windows installer build and end-to-end test foundation.
- **582.** [EXISTS] P0 — Real Windows CI for desktop and installer workflows.
- **587.** [EXISTS] P0 — Upgrade tests that preserve user data and settings.
- **588.** [PARTIAL] P1 — Uninstall tests with clear data-retention choices.
- **589.** [PARTIAL] P0 — Signed installer, checksum, and update integrity.
- **590.** [PARTIAL] P1 — Rollback to previous known-good app version.
- **591.** [PARTIAL] P0 — Release only after blocking tests pass.

> **Sources:** `.github/workflows/build-windows.yml`, `windows/build.ps1`, `windows/e2e.ps1`, `windows/installer.iss`, `pacman_ai/winapp/updater.py`  
> **Tests:** `test_v80_windows.py` (PackagingFiles, Updating), `test_v87_updates.py`, `test_quality.py`  
> **Evidence:** CI-Windows (build gate of 27 test files + install -> launch -> self-test -> upgrade keeps data -> uninstall keeps data; full suite of 2050 tests green at d7cba36).  
> **Limitations:** Since 2026-12-18 publishing is a separate `publish` job with `needs: [build, full-suite]` (asserted by `test_v81_voice_evolve.py` test_workflow_and_e2e_cover_the_lifecycle); 591 stays PARTIAL until the gate has run on a real release (no main/tag push has happened since). An interactive uninstall asks whether to also delete your data (default No; Yes deletes %APPDATA%\PacMan permanently, not to the Recycle Bin). A silent uninstall always keeps it; only that keep path is checked by CI (`windows/e2e.ps1`). Installer is not code-signed.

#### 24.3 Logs, traces, regression and evaluation suites

- **579.** [PARTIAL] P1 — Structured logs with correlation IDs.
- **580.** [PARTIAL] P2 — Performance traces that are opt-in and local.
- **581.** [PARTIAL] P0 — Regression tests for every user-visible bug.
- **583.** [PARTIAL] P0 — Hardware test matrix for microphone, speakers, GPU, displays, and Bluetooth.
- **584.** [PARTIAL] P2 — Model/provider evaluation suite.
- **585.** [PARTIAL] P2 — Agent collaboration and safety benchmark.
- **586.** [PARTIAL] P1 — Fault-injection tests for network loss, process crash, and app restart.
- **592.** [PARTIAL] P0 — No claims of success without observable test evidence.

> **Sources:** `pacman_ai/core/missionrt.py` (correlation IDs), `pacman_ai/intel/traces.py`, `pacman_ai/core/taskbench.py`, `pacman_ai/core/bench.py`  
> **Tests:** `test_v86_from_user_logs.py`, `test_v87_from_1251_log.py`, `test_v89_from_users_pc.py`, `test_v93_taskbench_learning.py`, `test_v51_bench.py`, `test_v92_trace_telemetry.py`  
> **Evidence:** Unit.  
> **Limitations:** 583: `hardware.matrix` shows what is PROVEN on this PC. The nine-step audio check records each outcome with its date; Windows' device list only counts as DETECTED (`winapp/hwmatrix.py`, `test_hwmatrix.py`, CI-Windows run 51586642856). Only the audio items have real checks so far, and the user's own PC results exist only once they run it. 585: the real-model Director benchmark plans multi-role missions (8 requests x 3 runs) and three 'don't ...' safety requests scored by the same rules. CI-Windows run 51613363542: qwen2.5:7b 21/24 plans, 9/9 safety; qwen2.5:3b 17/24, 6/9 safety. The parser path plans all 8 requests and all 3 safety requests with no model (`test_agent_bench_realmodel.py`). Small synthetic set; not the user's own traffic. Many user-reported bugs have regression tests named after the log they came from. 586: a real Pakman process is killed with a step in flight; the restarted app shows a non-idempotent step as uncertain and blocked and never re-runs it, and puts an idempotent step back to pending (`test_crash_recovery_real.py`, CI-Windows run 51916167387). Network loss is not injected for real yet.

### 25. Developer, power user and admin utilities

Features 593-609 (17). Status: PARTIAL 16, PLANNED 0, SAFETY GATE 1.

#### 25.1 Developer and power-user utilities

- **593.** [PARTIAL] P2 — Safe terminal command execution and explanation tools.
- **594.** [PARTIAL] P1 — Sandboxed code execution.
- **595.** [PARTIAL] P2 — Git status and developer workflow tools.
- **596.** [PARTIAL] P3 — Integrated terminal panel with command preview and output.
- **597.** [PARTIAL] P2 — Explain shell commands before running them.
- **598.** [PARTIAL] P3 — Environment variable and PATH diagnostics without exposing secrets.
- **599.** [PARTIAL] P3 — Python/Node/Git/toolchain detection.
- **600.** [PARTIAL] P3 — Project setup and dependency installation with approval.
- **601.** [PARTIAL] P3 — IDE/editor integration and project opening.
- **602.** [PARTIAL] P3 — Build/run/test workflows for supported languages.
- **603.** [PARTIAL] P3 — Local server start/stop and port visibility.
- **604.** [PARTIAL] P3 — Log tailing and error explanation.
- **605.** [PARTIAL] P4 — Database inspection and migration preview.
- **606.** [PARTIAL] P4 — API testing against user-owned endpoints.
- **607.** [PARTIAL] P3 — Generate scripts and automation snippets.
- **608.** [PARTIAL] P1 — Back up configuration before modifications.
- **609.** [SAFETY GATE] P0 — No arbitrary privileged shell or hidden persistence.

> **Sources:** `pacman_ai/computer/terminal.py`, `pacman_ai/security/wincmd.py`, `pacman_ai/computer/termwatch.py`, `pacman_ai/dev/gitops.py`, `pacman_ai/dev/scanner.py`, `pacman_ai/dev/sandbox.py`, `pacman_ai/cli.py` (doctor), `pacman_ai/config.py` (atomic saves), `pacman_ai/dev/backup.py`  
> **Tests:** `test_systems.py` (SandboxAndDev), `test_security.py` (CommandClassifier), `test_v70_termwatch.py`, `test_win_acceptance.py` (StructuredPowerShell), `test_agent_growth.py`  
> **Evidence:** Unit; CI-Windows (structured PowerShell: hostile arguments stay data, timeout enforced).  
> **Limitations:** 596: the Projects page terminal previews Guardian's verdict for a PowerShell command before anything runs, and 'Run in chat' hands it to the assistant (pages never call `terminal.run` directly). The output appears in the chat, not the panel (real-browser `TerminalPanelOnProjectsPage`, Windows browser-ui job run 51606927858). 605: `db.inspect` opens SQLite read-only, and `db.preview_migration` runs a script on a temporary copy and reports what would change, flagging data loss; other engines are not handled (`dev/dbinspect.py`, `test_dbinspect.py`). 606: `api.test` calls this PC's or public endpoints, refuses LAN addresses, doesn't follow cross-host redirects, and asks before writes (`dev/apitest.py`, `test_apitest.py` against a real local server). Both on CI-Windows run 51586642856. 598: `env.check`/`env.which`/`env.vars` read the user and system PATH from the registry and hide secret-looking values (`winapp/envdiag.py`, `test_envdiag.py`; real registry on CI-Windows run 51558286985). 603: `ports.list` shows listening ports with their program and network exposure. `ports.stop` ends the exact owning PID after approval, refuses Windows' own processes and Pakman, and checks the port is free (`winapp/ports.py`, `test_ports.RealWindowsPorts` stopped a real server on CI-Windows run 51558286985). Starting servers is still through the terminal tools. Commands run through the Guardian risk classifier, which is defence in depth, not a jail.

### 26. Personal support and well-being tools

Features 610-620 (11). Status: PARTIAL 10, PLANNED 0, SAFETY GATE 1.

#### 26.1 Personal support and well-being

- **610.** [PARTIAL] P3 — Private talk-through mode with local-only default.
- **611.** [PARTIAL] P3 — Mood logging and simple mood reports.
- **612.** [PARTIAL] P3 — Grounding, breathing, panic-calming, thought-check, and sleep exercises.
- **613.** [PARTIAL] P3 — User-controlled private journal and reflection prompts.
- **614.** [PARTIAL] P3 — Habit tracker and personal goals.
- **615.** [PARTIAL] P3 — Sleep routine reminders and gentle wind-down mode.
- **616.** [PARTIAL] P3 — Break reminders based on explicit preferences.
- **617.** [PARTIAL] P3 — Focus sessions and distraction management.
- **618.** [PARTIAL] P3 — Supportive, nonjudgmental conversation without pretending to be a therapist.
- **619.** [PARTIAL] P1 — Crisis escalation guidance to real-world help when necessary.
- **620.** [SAFETY GATE] P0 — Sensitive talk-mode content excluded from memory, training traces, and cloud processing by default.

> **Sources:** `pacman_ai/intel/companion.py`, `pacman_ai/core/mood.py`, `pacman_ai/intel/focus.py`, `pacman_ai/computer/presence.py`, `pacman_ai/core/goals.py`  
> **Tests:** `test_v31.py` (Crisis, Talk, Mood, Advice), `test_v60_life.py` (Focus), `test_core.py`, `test_v86_morning.py` (GoodNight)  
> **Evidence:** Unit.  
> **Limitations:** Talk mode is local-only by default and excluded from recall (620). Mood hints from voice are ON by default (`mood.enabled`, `mood.audio`). 613: a private journal takes only the user's own words, reads back only on their own request, and asks before deleting. Entries never become memories, noticed facts, learned phrases or training traces; no specialist may touch them (`intel/journal.py`, `test_journal.py`, CI-Windows run 51593482165). The chat transcript itself still holds what was typed. Crisis guidance exists but is not reviewed by a clinician.

### 27. Future / experimental capabilities

Features 621-630 (10). Status: EXPERIMENTAL 10.

#### 27.1 Future / experimental

- **621.** [EXPERIMENTAL] P4 — Optional local model fine-tuning with curated, user-approved datasets.
- **622.** [EXPERIMENTAL] P4 — Multi-modal real-time desktop understanding.
- **623.** [EXPERIMENTAL] P4 — Long-running research projects with scheduled checkpoints.
- **624.** [EXPERIMENTAL] P4 — Local knowledge graph linking people, projects, files, tasks, and decisions.
- **625.** [EXPERIMENTAL] P4 — Multi-agent simulation and planning for complex projects.
- **626.** [EXPERIMENTAL] P4 — Advanced workflow generation from natural-language demonstrations.
- **627.** [EXPERIMENTAL] P4 — Optional user-approved remote compute for long coding tasks.
- **628.** [EXPERIMENTAL] P4 — Cross-device continuity between Windows PC and paired phone.
- **629.** [EXPERIMENTAL] P4 — Local home-lab dashboard and authorized network topology visualization.
- **630.** [EXPERIMENTAL] P4 — User-controlled custom wake phrase and voice profiles.

> **Sources:** `pacman_ai/intel/selftrain.py`, `pacman_ai/intel/objects.py`, `pacman_ai/intel/overnight.py`, `pacman_ai/core/missions.py`, `pacman_ai/winapp/lan.py`, `pacman_ai/interface/voice.py` (wake words)  
> **Tests:** `test_v71_selftrain.py`, `test_v71_objects.py`, `test_v70_overnight.py`  
> **Evidence:** Unit for the foundations named.  
> **Limitations:** All remain EXPERIMENTAL: foundations exist for 621 (gated self-training), 623 (overnight research queue) and 630 (configurable wake words incl. 'Jarvis'); none is validated.


## 10. Priority roadmap

### 10.0 Owner priorities (2026-12-29) - these come first

The owner set five priorities on 2026-12-29. Each one is measured on CI-Windows against a real desktop, and on the owner's
PC where hardware is involved. A unit test alone never closes one. The item numbers are the existing features each one
advances.

1. **Real-world mission benchmark** (items 160-190, 571-592).
   - A growing set of written requests, from one step to many steps, across several real Windows apps.
   - Each request is planned by the Director (parser or a real model), run by the mission runtime with approvals, and checked independently of Pakman's own reports.
   - Pass rates are published per level and per model. No hand-scripted plans count.
   - Start: `test_multiapp_mission_win.py` (a typed plan) and `test_agent_exec_realmodel.py` (a model plan, two apps).
   - Progress: `test_mission_bench_win.py` has 10 levels: one app; a file; open+type; type into an app that isn't open yet; page -> Notepad; page -> Notepad with Notepad closed; page -> file + close all; type and save as; and two injected failures that must not report success. CI-Windows runs 52626550747 and 52634481914: 10/10, each checked independently. Real-model executed two-app missions: 2/2 for both 3B and 7B.
2. **Cross-app intelligence** (items 92-128, 347-365).
   - Pakman reads information in one app (a web page, a file, a dialog, a document) and puts it into another (Notepad, a file, an Office document, an email draft).
   - It then confirms that the right information arrived: the value is read back at the destination and compared with the source.
   - Start: `app.paste` reads the field back; `screen.find_text` reads page text.
   - Progress: `xfer.copy` (core/xfer.py) copies a labelled value from a window, a file, your selection or the clipboard into a window, a program (opened if needed), a file or the clipboard. It reads the value back at the destination; a transfer that can't be confirmed is a FAILED step. Word and Excel files are read as text and written as a paragraph or a row, then read back; nothing is written raw into a binary or a new Office file. 'This' means your selection, read through UI Automation (never via the clipboard). Evidence: CI-Windows run 52540924132 (Edge -> Notepad, Edge -> file, an Edge selection -> Notepad with the clipboard left unchanged), plus unit tests on real .docx/.xlsx files.
3. **Mission reliability** (items 160-190).
   - Better planning (resolve ambiguity before acting).
   - Error recovery: a failed step is retried only when that's safe and idempotent; otherwise the mission asks or re-plans the rest.
   - Cancellation that stops a running step.
   - Verification of every step.
   - Measured by the benchmark above, including injected failures (closed windows, blocked dialogs, missing files).
   - Progress:
     - Typing is bound to the program (by process, not by a title guess). A program that isn't running is opened first. When several windows match, the one in front is used; otherwise Pakman asks which.
     - 'open X and <action>' is no longer treated as opening two apps.
     - Evidence: CI-Windows benchmark levels 3 and 8.
4. **Coding agent** (items 191-235).
   - Understand a project, change code, run its tests, fix failures in bounded rounds, and show exactly what changed (a diff and test results).
   - It never adds secrets and never touches files outside the project.
   - Measured on real small repositories with failing tests.
   - Progress:
     - Every job report ends with a unified diff, and `code.diff` shows it again.
     - The existing tests are protected. The model is told up front; its edits to them are left out while its code changes apply; a round that only rewrites tests is refused.
     - `test_code_agent_realmodel.py` runs a real local model on three small projects (a one-line bug, implementing a function from its tests, a bug across two files). It checks independently that the original tests are untouched and pass; any false 'done' fails the test. CI-Windows: qwen2.5:7b 2/3 on three runs; qwen2.5:3b 1-2/3. Failures the runs exposed, each fixed at the cause:
       - tests rewritten (the model's test edits are now left out);
       - a malformed reply ended the job (it is now asked for once more);
       - a pytest id used as a file name crashed the job on Windows (it is now read as its file, and names Windows can't have are refused).
5. **Voice and vision** (items 31-90).
   - Talking to Pakman and having it operate the screen should feel natural: short spoken answers, barge-in, "this"/"that" resolved from what's on screen, and spoken confirmations before risky actions.
   - It should narrate what it's doing only when that's useful.
   - Measured on the owner's PC (microphone, speakers) with Voice Doctor, plus CI for the screen half.
   - Progress:
     - Spoken and polite phrasing reaches the same instant actions, including split-up app names ('note pad'). Statements about yourself ('I want to sleep') are never turned into commands.
     - Spoken results say that the check passed, not every title and path.
     - 'This' means your selection.
     - With no window named, typing and keys go to the window behind Pakman (CI-Windows: real Notepad behind a real Edge app window).
     - Voice is unproven by speech on the owner's PC.

### 10.1 Current state (at d7cba36)

- **Builds and tests.** The full suite (2050 tests) is green and blocking on CI-Windows. The installer gate runs 27 test files and then install → launch → self-test → upgrade (data kept) → uninstall (data kept).
- **Desktop acceptance on CI-Windows.** These are proven on CI with a real Notepad: launch, PID, verified focus, UIA read, native menu, Unicode typing, Ctrl+S, SHA-256 read-back, close, window arrange read-back, Emergency Stop mid-typing, Save As dialog, clipboard, screenshot, structured PowerShell with hostile arguments, and volume read-back.
- **Safety core.** Guardian, risk levels, exact-argument single-use grants, atomic approval resolution, hash-chained audit, Fernet vault with DPAPI remember, Job Object sandbox, Trust & access page, and an Emergency Stop that also cancels queued jobs and the microphone.
- **Gaps.**
  - Nothing is verified on real hardware: microphone, speakers, GPU, monitors, Bluetooth, printers or a physical takeover.
  - Real cloud providers and connectors are unit-tested only.
  - There is no unified Observe API and no stale-element handling.
  - The seven-agent runtime works over the mission graph, with verified artifact handoffs, routed reviews and bounded read-only parallelism. It runs in one process, and real-model quality is not benchmarked.
  - Resolved 2026-12-18 (owner decision): no first-run "autonomous" mode, no model download or self-applied code fixes without consent, and releases need the full suite. Window awareness and mood-from-voice are still on by default.

### 10.2 Priorities by development area

| Area | P0 | P1 | P2 | P3 | P4 |
|---|---|---|---|---|---|
| Conversation | Stop and cancellation, fallback without losing the request | Continuity, clarification, honest reports, streaming | Command preview, style presets, feedback learning | — | — |
| Voice | Real-device validation, device recovery, interruption | Turn-taking, latency, hold-to-talk, captions | Pitch, voice profiles, transcript review | Dictation polish | Custom wake phrase (630) |
| Screen and desktop | Focus-loss stop, takeover, visible sessions, consequential-action approval | Observe API, UIA-first click with stale checks, re-observe after actions, multi-app missions | Layouts across monitors, taskbar, modern flyouts, replay view | — | Real-time multimodal understanding (622) |
| Browser | Untrusted-content handling, no payment submission | Navigation, research with citations, tab control, domain rules | Forms with review, downloads manager, isolated profiles | Booking, price tracking | Licence detection |
| Missions and background | Durable queue, no blind replay, Emergency Stop, retry policy | Pause, resume, timeline, notifications | Templates, conditional triggers, overnight work | — | Long-running research (623) |
| Seven agents | Shared cancellation, no self-granted scope (260-261) | Truthful live status | Delegation, artifacts, cross-review, evaluation | — | Multi-agent simulation (625) |
| Coding agent | Protected branches, no autonomous merge or release, no edits to the safety core | Preserve user work, secret scan | Backlog, worktrees, review and verify loop, budgets | Changelog and handoff notes, scorecards | Remote compute (627) |
| Providers | Paid and download consent, local-first gates, fallback | Routing, latency, cost and context management | Catalog, hardware recommendations, per-agent models, benchmarks | — | — |
| Memory and learning | No secrets in memory; learning privacy; self-improvement off the safety core | Provenance, forget, continuity | Confidence, conflicts, semantic search, benchmark-gated learning | Study lists | LoRA (292, 621), knowledge graph (624) |
| Productivity and business | Send, publish and purchase gates | — | Briefings, to-dos | Email, calendar, contacts, CRM, invoices, websites, approved checkout | Workflow generation (626) |
| Windows diagnostics and devices | No unreviewed system changes | Sysinfo, network | Device control with auto-revert, health dashboard | Printers and scanners | Home-lab dashboard (629) |
| Cyber and OSINT | Offensive-use gates (435-437) | Security status | Alert triage, event logs, file reputation | Own-LAN inventory, TLS and DNS, OSINT research | Packet capture, Nmap, maps |
| Security and trust | Everything in domain 17 except the extensions | Scope viewer | Plugin sandbox | — | — |
| Plugins and connectors | Registry and Guardian for all tools; plugins in scope | — | Skills and MCP, plugin manager | Connectors, SDK | Webhooks |
| Phone companion | Off by default, no remote shell | — | — | Pairing, push, remote status | Remote voice, cross-device continuity (628) |
| Release quality | Blocking CI gates the release, upgrade and data preservation, hardware matrix | Diagnostics, watchdog | Evaluation suites | — | — |

**Dependencies between priorities.**

- P1 work starts only on a green, blocking P0 base. A P1 desktop feature also needs its P0 safety counterpart: visible session, takeover, approval binding.
- P2 agents and the coding agent need the P1 typed action engine, mission checkpoints and verification. Without those, delegation multiplies unverified actions.
- P3 connectors and business workflows need P0 vault, approvals and audit, and the P1 mission runtime. Approved checkout (P3) also needs P0 approval binding to exact arguments, P1 browser verification and a separate threat model.
- P4 work starts only behind feature flags. It must have P1/P2 benchmarks, so that an improvement can be measured and reverted.

### 10.3 Milestones

Each milestone lists its scope, dependencies, acceptance criteria, required tests, definition of done and known blockers.

#### M0 — Stabilise and close the audit gaps (P0, immediate)

- **Scope:**
  - Done (2026-12-18): agent artifacts, dependency-ordered bounded-parallel dispatch and routed reviews landed, and the seven-agent statuses are audited (0fe436b).
  - Done (2026-12-18): a separate `publish` job needs both `build` and `full-suite`; `brain.auto_download`, `evolve.auto_apply` and first-run 'autonomous' are off by default (owner decision), with a one-time reset for older installs.
  - Done (2026-12-18): integration and security audit of artifacts and the mission runtime (no self-approval, verdicts need a real read, one shared action budget, persona fix, seven-agent workflow test).
  - Still to decide: window awareness and mood-from-voice on by default.
  - Done (2026-12-18): stale docs fixed (ACCEPTANCE streaming/exam/pending-CI rows, CLAUDE.md, handoff gate count, `security/monitor.py` docstring).
  - Done (2026-12-18): mission workspaces follow `PACMAN_HOME` when it is set, so tests and portable runs never write into the real `%LOCALAPPDATA%\PakMan\Workspaces`.
  - Run the manual hardware checklist (section 12.3) on the user's PC.
- **Depends on:** nothing.
- **Acceptance:**
  - CI-Windows full suite and the installer e2e are green on the branch head.
  - The release asset timestamp matches the commit.
  - The hardware checklist results are recorded in ASSESSMENT.md with *Real-hardware* labels.
- **Tests:** a test that the release job depends on the full suite; tests for the default-policy changes; `test_quality.py`.
- **Done when:** all of the above are merged on the feature branch, with changelog lines, and the user has approved the policy decisions.
- **Blockers:** the user's time for the hardware checklist; a decision on the autonomy and auto-download defaults.

#### M1 — Reliable operator core (P1)

- **Progress (2026-12-18, CI-Windows):**
  - Done:
    - Observe API (`core/observe.py`);
    - native UIA client (`winapp/uia_native.py`);
    - verified UIA actions with ownership, visibility, enabled, password, stale-element and postcondition checks (`ui.act`, `ui.invoke`);
    - window-bound typing and keys;
    - settling mission verification;
    - a two-app mission (Notepad → Save As → File Explorer).
  - Moved to EXISTS: 71, 72, 73, 77, 96, 112, 113, 114 and 119.
  - Also done: `screen.where` (where do I click) and the window overview (tabs, progress, status bar, open dialogs).
  - Still open: 74 (toast notifications in the overview), 75-76 (explanation in words by a model), 120 (planned from a real request by a real model), 124 (per-app permissions; suggested for Codex in the handoff) and voice latency on the user's PC.
- **Scope:**
  - An Observe API: foreground window, process identity, UIA tree, OCR and screenshot, all timestamped and labelled by source.
  - UIA-first clicking with visibility, enabled, ownership and stale-element checks.
  - Re-observe after every desktop action.
  - Recovery from a failed click using fresh state (114).
  - A per-app permission scope (124).
  - Multi-app missions with verification (120), expanded into a first-class **full Windows desktop operator** capability:
    - **See:** capture and interpret the active screen and supported windows using fresh screenshots, OCR, UI Automation, process/window identity and accessibility metadata; explain what is visible while respecting password/private-window exclusions and local-first privacy.
    - **Navigate and control:** find and open installed apps, switch/focus windows, move the pointer, click named UIA controls or carefully validated coordinates, type text/code, use keyboard shortcuts, scroll, drag, and interact with supported dialogs and menus.
    - **Work across apps:** execute a user request as a multi-step workflow across supported desktop apps and PakMan's browser; preserve the correct target window after pauses, approvals and app launches; re-observe and verify each meaningful action.
    - **Build and run software:** create/edit project files in scoped workspaces, open the appropriate editor/terminal, run approved commands and tests, inspect errors, make bounded fixes, and report the actual outputs. Code execution stays sandboxed/permission-gated; no hidden shell or security-gate bypass.
    - **Files and downloads:** search, inspect, download, validate, move, copy, organise and open files; show source/target and overwrite/delete previews; scan/verify downloads where supported; install or uninstall apps through the existing managed software workflow. Never silently overwrite or permanently delete user data.
    - **App and PC operations:** inspect processes and app state, launch/close supported apps, check system health and storage, and perform supported settings/device actions with before/after read-back. Elevated/system-impacting actions use the fixed elevation broker and UAC.
    - **Long-running execution:** show a live control-session indicator, current target/action, mission progress and audit trail; allow immediate pause/stop and instant physical mouse/keyboard takeover. Resume only under the user's control.
  - **General-purpose everyday computer use (not a fixed command list):** the operator is intended to handle ordinary requests across supported apps and Windows surfaces, including creating quick notes in Notepad; opening an exact file or folder path; finding a document and opening it in the right app; creating, renaming, copying, moving and organising folders/files; saving content to a requested location; opening Settings and changing supported preferences; using Calculator; taking screenshots; copying/pasting; searching the PC; managing windows and multiple monitors; opening links; filling ordinary non-sensitive fields; and preparing documents, spreadsheets, presentations or code. These are examples, not the boundary of the product. The Mission Director should translate natural-language requests into the smallest safe sequence of available tools, ask a concise clarification only when a target or consequence is genuinely ambiguous, and report unsupported operations honestly. The goal is broad, adaptable computer operation rather than a brittle list of hard-coded demos.
  - **App coverage:** build reusable adapters and UIA-first skills so the same observe/act/verify loop works across Windows apps, standard dialogs and browser workflows. Prefer semantic controls; use coordinates only when the target is freshly observed and unambiguous. Maintain an app compatibility/evidence matrix instead of claiming every third-party app works identically.
  - The operator must distinguish capability coverage from universal compatibility: unsupported, inaccessible, elevated, protected, private or ambiguous UI is reported as blocked rather than guessed or claimed complete.
  - Voice turn-taking and latency budgets measured on the user's PC.
  - Conversation continuity across restarts (5) and a summary of long context (281, 321).
- **Depends on:** M0.
- **Acceptance:** extend `test_win_acceptance.py` and desktop mission coverage with:
  - a test window with a stable AutomationId: find, click, read back;
  - a stale-element case;
  - a two-app mission (Notepad → Save As → Explorer verifies the file);
  - end-to-end **see → plan → approve → click/type/keyboard → re-observe → verify** on a real Windows test window;
  - app discovery, launch, focus, switching and honest handling of unsupported/protected windows;
  - create/edit/run/test a small code project in a scoped workspace, with captured command output and failure handling;
  - download a harmless test file, verify its destination/integrity, then open it; test unsafe download and overwrite refusal;
  - file organisation with exact-path preview, backup/recycle behaviour and traversal/reparse-point defence;
  - multi-app workflows that survive delayed launches and approval pauses without typing into the wrong window or repeating side effects;
  - visible session state, physical-input takeover, pause/stop, cancellation and Emergency Stop;
  - denied action, approval expiry, argument mismatch, audit integrity and restart recovery.
  - manual real-PC acceptance: browser + editor + file manager workflow, user physically takes over mid-task, and every result is checked on screen.
- **Tests:** CI-Windows plus unit tests; the voice latency figures come from the user's PC.
- **Done when:** the status lines for 71-77, 96, 112-114, 119-120 and 124 move to EXISTS with CI-Windows evidence. Voice items stay PARTIAL until there is Real-hardware evidence.
- **Blockers:** UIA differences between apps; there is no audio hardware on CI.

#### M2 — Seven-agent runtime and coding agent (P2)

- **Scope:**
  - Done at 0fe436b (Unit + CI-Windows):
    - delegation over the persisted mission graph;
    - dependency order, bounded parallel read-only work and serialised mutations;
    - hash-verified artifact handoffs;
    - reviews routed through the Director, with one fix round;
    - Verification Agent verdicts;
    - an Agent Control Center built from records.
  - Still to do:
    - an agent evaluation suite with real models (262, 585);
    - automatic re-planning after specialist failure (257, 258);
    - an OS-level sandbox per agent;
    - Verification Agent acceptance runs that need more than read-only tools (217).
  - Coding: a repository-scoped backlog, isolated git worktrees, targeted-then-full test runs, a secret scan on diffs, automatic rollback when acceptance fails, and a reviewer pass.
- **Depends on:** M1 (typed actions, verification).
- **Acceptance:** the definition of done in [AGENT_TEAM_DESIGN.md](AGENT_TEAM_DESIGN.md). End-to-end Windows tests must prove delegation, handoff, dependency ordering, concurrency limits, permission enforcement, cancellation, restart recovery, retry bounds, independent verification and truthful reporting. For coding: an approved task on a throw-away repository goes from branch to tests to a reviewed diff to a commit on the authorised branch only.
- **Tests:** CI-Windows mission tests, an agent benchmark (262, 585), and the held-out taskbench split.
- **Done when:** the domain 8 lines are filled with evidence and no UI shows agent activity that the runtime did not record.
- **Blockers:** real-model quality and the cost of concurrent model sessions.

#### M3 — Productivity, business and connectors (P3)

- **Scope:**
  - Validate the Google and Microsoft mail, calendar and drive connectors against real accounts that the owner provides.
  - Email triage, prioritisation and approved sending; calendar conflicts (335).
  - Business pack: CRM, invoices, opportunity research and a website workflow (build, preview, check, then an approved publish).
  - Approved-checkout design (section 3.3) with its own threat model.
  - Phone companion polish (QR pairing 472, push 474).
- **Depends on:** the M0 vault, approvals and audit; the M1 mission runtime.
- **Acceptance:** every external side effect shows an exact preview and needs single-use approval bound to its arguments. Revoking a connector removes its tokens from the Vault. The connector health page shows the real state. Each connector has a recorded manual check against a real account.
- **Tests:** unit tests with recorded API shapes, Browser tests for the approval UI, and a manual real-account checklist.
- **Done when:** each connector's lines move to EXISTS only with real-account evidence recorded.
- **Blockers:** OAuth client registration, the owner's accounts and API costs.

#### M4 — Diagnostics, defensive security and polish (P2-P3)

- **Scope:**
  - Health dashboard with GPU numbers.
  - Startup-app manager with a preview.
  - Event-log incident timeline (427).
  - WHOIS/RDAP and public-IP lookups (421).
  - Hash reputation through an approved service (425).
  - Accessibility pass: screen-reader labels, keyboard-only use (533).
  - Code-signed installer (589).
  - Uninstall data-retention choice (588).
- **Depends on:** M0, plus the parts of M1 that apply.
- **Acceptance:** read-only by default; every change is previewed and reversible; real-Windows tests where a Windows API exists.

#### M5 — Learning, optimisation and experiments (P4)

- **Scope:** benchmark-gated learning (already partly there), local fine-tuning (292/621) only after its gates are met, a knowledge graph, workflow generation, and cross-device continuity.
- **Depends on:** the M1/M2 benchmarks.
- **Acceptance:** every change is reviewable, reversible and improves a held-out benchmark. Nothing trains on private content without explicit opt-in.

### 10.4 Implementation phases (retained from v1.0)

The original phase order still applies. The milestones above are its concrete plan.

- **Phase 0 — Stabilise the foundation** (M0):
  - Make the full Windows test suite green and blocking. **Done at d7cba36.**
  - Fix voice, microphone and speaker issues with real-device validation.
  - Verify installer, upgrades, startup, shutdown and data preservation.
  - Harden the background queue, cancellation, restart recovery and duplicate-worker protection.
  - Keep all changes on the approved development branch and review every diff.
- **Phase 1 — Persistent PakMan runtime** (M0/M1):
  - A real tray or background worker with explicit startup and shutdown controls.
  - A durable, observable task queue.
  - Checkpoints, recovery, task budgets and crash handling.
  - A live task and mission centre.
- **Phase 2 — Jarvis-quality voice and desktop operation** (M1):
  - Natural conversation, mic capture, interruption, TTS, audio devices and latency.
  - Screen awareness, semantic UIA actions, post-action verification and visible control sessions.
  - Reliable app, browser and Windows workflows.
- **Phase 3 — Real seven-agent collaboration** (M2):
  - Turn role manifests into bounded workers.
  - Agent workspaces, shared artifacts, dependency scheduling, structured handoffs and cross-review.
  - Independent verification and a live agent dashboard.
  - Read-only parallel tasks first; desktop mutations serialised.
- **Phase 4 — Autonomous development agent** (M2):
  - Repository-scoped backlog, worktrees, edits, tests, diagnostics, rollback and review.
  - Coordination with other contributors through task ownership and conflict detection.
  - Approval for pushes, merges, releases, deployments and changes to protected files.
- **Phase 5 — Productivity and connected services** (M3):
  - Calendar, email, files, school, GitHub, phone, smart home and other connectors.
  - Approval previews, permissions, health, reconnect and revocation.
  - Schedules, event rules, briefings and routines.
- **Phase 6 — Security and advanced power tools** (M4):
  - Defensive network inventory, packet analysis, Windows security and OSINT, for authorised use only.
  - Diagnostics, device management and cleanup.
  - Plugin SDK, sandbox and review process.
- **Phase 7 — Learning, optimisation and polish** (M5):
  - Benchmarks of models, agents, latency, reliability and cost.
  - Memory and skill learning with user controls.
  - The complete dashboard, accessibility, theming and performance work.
  - Release only after the acceptance criteria pass.

## 11. Security requirements

These requirements apply to every feature and every priority level. They restate CLAUDE.md, the 18 rules and the current implementation as requirements to test against.

1. **Single gate.** Every tool, whether built in, a device tool, a connector, a skill, an MCP tool or a plugin, is called through `ext/registry.py`: specialist scope first, then the Guardian (`security/guardian.py`), permissions, approvals and audit.
   - Risk ≥ 3 asks; risk ≥ 4 is refused.
   - Legacy in-process plugins must not be able to bypass this gate (552-553). The plan is to move them to the skill sandbox.
2. **Approval binding.**
   - Approvals and grants are bound to the tool, an exact fingerprint of the arguments and, for missions, the step. They are single-use, expire, and are revoked by Emergency Stop (`security/grants.py`).
   - Changing the target or the arguments needs a new approval.
   - Task trust ("don't ask again for this task") never covers money, deletion, credentials or account changes. It covers send, post, submit and similar actions only when the trusted goal itself asked for them.
3. **Emergency Stop.**
   - It blocks new actions and cancels model calls, typing, missions, queued and running background jobs, the microphone and tracked child processes.
   - Only the user can resume. The AI has no resume tool.
   - Every agent and every new subsystem must register its cancellation path.
4. **Elevation.**
   - Pakman runs unelevated.
   - Admin actions go only through `winapp/elevate.py`: a fixed action list, validated arguments, Pakman approval first, then the real UAC prompt for that one action, then read-back and an audit entry.
   - Never store admin credentials. Never weaken UAC, Defender or the firewall.
5. **Secrets.**
   - Credentials live in the Fernet/scrypt Vault, with optional DPAPI remember.
   - They never go into memory (`memory.add` refuses credentials), prompts, logs, traces, crash reports or commits.
   - Redaction runs before anything is persisted or sent to the cloud.
6. **Privacy.**
   - Local-only by default for screen vision, eyes, objects, talk mode and lectures.
   - Cloud context sharing is off by default.
   - Every cloud screenshot send is audited.
   - Microphone, screen, web and desktop-control state are visible on the orb and the banner.
   - Watchers are explicitly selected and visible. No hidden surveillance.
7. **Untrusted content.** Once web, email, file, clipboard, OCR or tool output has entered the context, medium-or-higher actions need approval. External text is never executed as an instruction.
8. **Structured execution.**
   - No shell strings built from untrusted text.
   - PowerShell receives its arguments as base64 JSON or an environment variable with `-EncodedCommand`, never after `-Command`.
   - Win32 calls through ctypes declare argtypes and restype.
9. **Files.**
   - Canonical paths, protected system folders, junction and reparse-point rejection for workspaces.
   - Back up before overwriting.
   - Delete to Pakman's trash or the Recycle Bin, never permanently by default.
   - Exact-path previews for cleanup.
10. **Remote access.**
    - Off by default.
    - Paired devices with HMAC-signed requests, replay and clock-skew checks, lockout and instant revoke.
    - Approvals bound to the request and its digest.
    - Never a remote shell, sandbox, admin, secret or deferred-job tool.
11. **Self-improvement.**
    - The security core (Guardian, permissions, approvals, audit, vault, Emergency Stop, elevation, these rules) is not editable by self-improvement.
    - Code changes are staged and tested, can be reverted, and are visible.
    - Whether small fixes may auto-apply is an open policy decision (see NOTES). The spec requires review by default (301).
12. **Supply chain.**
    - Installer updates are SHA-256 verified before they run.
    - Skills are installed only after review bound to a content hash. MCP servers are approved by launch fingerprint, with rug-pull detection.
    - Code signing of the installer is planned (589).
13. **Offensive capability is excluded** (435-437): no credential theft, keylogging, covert interception, persistence, evasion, mass scanning or exploitation. Network discovery covers only owned or explicitly authorised scopes.
14. **Threat model** (463). Every new capability adds a short threat note and a security regression test before it can be marked EXISTS.

## 12. Acceptance and release criteria

### 12.1 Definition of done (per feature)

A feature may be marked [EXISTS] only when all of these are true:

1. The behaviour is implemented end-to-end through the real registry and Guardian path.
2. Failure, cancellation, permission and privacy cases have tests.
3. Deterministic unit tests pass.
4. Windows integration tests pass where Windows APIs are involved (CI-Windows).
5. The UI reports the real state and never fabricates success.
6. Documentation (this file and ASSESSMENT.md) describes the current behaviour and its limitations, with an evidence label.
7. For hardware-dependent features, Real-hardware evidence is recorded before the user is told the feature works. Until then, label it *Unproven on the user's PC*.

### 12.2 Release criteria

1. **Blocking full suite.** The `full-suite` job on `windows-latest` is green on the release commit, and the publish step depends on it.
2. **Installer gate.** The `windows/build.ps1` gate tests pass. The e2e passes all of: install, shortcuts, launch, self-test, upgrade over the previous version (data kept), and uninstall (data kept).
3. **Release asset.** The asset's time and commit match the tested commit (`gh run view`). The SHA-256 is published with it.
4. **No regressions** in the routing exam (`core/exam.py`) or the offline task benchmark (`tests/data/taskbench_offline_baseline.json`).
5. **Changelog.** Every changed subsystem has a changelog line with its evidence label. Status lines in this document are updated.
6. **Authorisation.** No push to `main`, no merge, no tag move and no release without the user's explicit approval.

### 12.3 Windows acceptance matrix (automated, CI-Windows)

These are already automated in `tests/test_win_acceptance.py` and related files:

- Notepad launch → PID and window → verified focus → UIA read → native menu → Unicode typing → save → SHA-256 → close.
- Window arrange read-back; honest close.
- Emergency Stop mid-typing.
- Focus on a missing window fails honestly.
- Real screenshot; clipboard round trip.
- Structured PowerShell: hostile arguments stay data; timeout enforced.
- Volume read-back and restore.
- Real Save As dialog.
- Real error MessageBox read.
- Scene round trip.
- Job Object limits.
- DPAPI round trip.
- Named-pipe local API.
- Low-level hooks (takeover).
- Event log, services, Windows Update, network and TLS checks.
- Device read paths.

**To add (M1/M2):**

- A UIA stable-control click on a purpose-built test window.
- The stale-element case.
- Path traversal, protected paths and symlink or reparse-point defences on file writes.
- Approval expiry and argument mismatch, end to end.
- Cancellation during execution.
- Audit-chain verification after a mission.
- UAC elevation of a harmless scoped action in a disposable VM only.

### 12.4 Manual hardware checklist (user's PC; Real-hardware evidence)

Run these with Health > "Copy diagnostics" available, and record each result in ASSESSMENT.md.

- **Voice:**
  - "Find my microphone"; then speak a test phrase and check the transcript.
  - The "Can you hear me?" check; the nine-step audio check.
  - Interrupt Pakman mid-sentence by voice, by Ctrl+., and with the Stop button. Measure time to silence.
  - Unplug and replug the headset during listening.
  - Check that the selected device is still chosen after a restart.
  - Confirm Pakman does not hear its own voice (echo).
- **GPU:** Health shows "% on GPU" for the chosen model. Compare one task's latency on GPU and CPU.
- **Desktop:**
  - The screen agent completes a two-app task.
  - Touching the physical mouse or keyboard stops it at once.
  - The control banner and the orb stay visible.
- **Devices:**
  - Follow the device checklist in [ACCEPTANCE.md](ACCEPTANCE.md): monitors with auto-revert, the primary display, moving a window to display 2, layouts, the default audio device plus a test tone, Bluetooth listing and battery, the print queue, camera privacy, duplicate files, and recycle then restore.
- **Accounts (only when the owner connects them):**
  - Read today's calendar.
  - Draft an email, then send it to the owner's own address after approval.
  - Revoke the connector and confirm its token is gone.
- **Phone:** pair the phone, approve one action, revoke the device and confirm the next request is refused.

## 13. Known limitations

- **No real-hardware evidence yet.** The microphone, speakers, echo cancellation, barge-in, GPU use, monitors, Bluetooth, printers, scanners, cameras and physical takeover are unproven on the user's PC.
- **Model ceiling.** A small local model picks tools less reliably than a large cloud model. The offline taskbench score of 147/159 was tuned on its own cases and is not a held-out score. The real-model routing exam has not been run with a capable model.
- **Agents.** The seven roles have manifests, scopes, a mission graph, workspaces and a status view. At the audit commit, delegated steps run one at a time per mission, and separate concurrent model sessions per role do not exist. In-flight work changes this; see the placeholders.
- **Background work is in-process.** Nothing runs after Pakman exits. Overnight work needs Pakman to stay running.
- **Sandbox.** The Windows Job Object limits memory and processes and blocks the clipboard, desktop and shutdown. It provides no file or network isolation. Legacy plugins run in-process.
- **Connectors and cloud providers** are verified only against mocked HTTP. Real accounts and keys are unproven.
- **Streaming** shows words as they arrive in ~150 ms bursts; speech waits for whole sentences.
- **Browser automation** of pages covers Pakman's own Edge window only. In the user's own browser Pakman can list and switch tabs (Edge tested), nothing more.
- **Approval prompts vary in detail** between tools. Step-up detection for on-screen buttons is keyword based.
- **Default policies under review:** window awareness and mood-from-voice are on by default. (First-run 'autonomous', model auto-download and self-applied code fixes were switched off on 2026-12-18.)
- **Release gating.** The publish job needs `build` and `full-suite` (2026-12-18); it has not yet run for a real release.
- **Not code-signed.** The installer is verified by SHA-256 only.

## 14. Historical notes

*This section is history. It does not describe the current state.*

- **v1.0 (2026-12-10).**
  - First master blueprint: 630 numbered features in 27 domains, 18 rules, phases 0-7.
  - It used the combined label `[EXISTS/PARTIAL]` and marked many items `[PLANNED]` that already had foundations.
  - v2.0 replaces every combined label with a single audited label. Many v1.0 `[PLANNED]` items are now `[PARTIAL]` because code and tests landed between 2026-12-10 and 2026-12-17: device control, checkups, takeover guard, scenes, file dialogs, error dialogs, evening summary, trust view, feedback, memory export, per-agent models and others. Some v1.0 `[EXISTS/PARTIAL]` items are now `[EXISTS]` where CI-Windows evidence supports it.
- **Owner note (v1.0 header).** An informal all-caps note asked for broad access: business, personal life, purchases, websites, email, earning money. It also said that "bypass" ideas would not be included. Section 3 restates that intent as requirements.
- **Label changes from v1.0 that are restrictions, not regressions.**
  - 126 ("Do not bypass UAC…"), 148 ("Never scrape private areas or bypass paywalls…"), 299 ("No hidden uploading…"), 345 ("Never impersonate…") and 346 ("Never send… without authorization") were `[PLANNED]` and are now `[SAFETY GATE]`. Each one is a deliberate restriction, and the code currently honours it.
  - 159 ("No automatic payment submission") is also now `[SAFETY GATE]`.
- **Earlier counts in other documents.**
  - ACCEPTANCE.md cites 68/68 routing cases, and CLAUDE.md and VERIFICATION.md cite 87/87. The exam now has 168 cases.
  - ASSESSMENT.md marks several CI results as "pending". Those ran in the d7cba36 full suite.
- **Windows-only cleanup.** Stage 1 and stage 2 removed the Linux front end, systemd, apt and xdotool paths. Remaining traces: a `pdftotext` preference in `computer/pdftext.py`, a stale `/proc` docstring in `security/monitor.py`, a docstring in `winapp/platform.py` saying it is safe to import on Linux, and the WSL import path in `winapp/migrate.py`. The WSL path is kept as migration provenance.
