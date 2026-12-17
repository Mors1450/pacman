 SOME MIGHT BE CHANGED AND ALSO NOTE PRIOTRYT LOOK AT IS THAT SOME OF THE BYPASS THIGNS WILL NOT BE INCLUDED PAKMAN WILL BE ABLE TO ACCEWSS ALL OF MY INFORMATION SO IT CAN HELP AND WORK WITH MY BUINSNESSES AND PERSONAL LIFE AND EVEN MAEK PURCHASES FOR ME MAKE A WEBSITE FOR ME EMAIL MAKE MY BUISNESS MAEK MONEY FOR ME  AND MORE PAKMAN — MASTER FEATURE BLUEPRINT

Version: 1.0 Prepared: 2026-12-10 Product identity: PakMan (not Jarvis)
Target: Windows 10/11 desktop first Purpose: The complete long-term
product specification and feature inventory.

HOW TO READ THIS DOCUMENT

This is the master wishlist and engineering target. It combines features
explicitly requested in prior PakMan conversations, features already
documented in the repository, and carefully marked product-quality
extensions needed to make the system coherent.

Status labels: - [EXISTS] Documented or implemented in the current
repository. This does NOT mean every real-device workflow has passed on
the user’s PC. - [PARTIAL] A foundation exists, but important end-to-end
behavior, UI, reliability, or real-hardware verification is
incomplete. - [PLANNED] A target feature; not to be represented as
working until implemented and tested. - [EXPERIMENTAL] Optional advanced
capability that needs careful design, explicit opt-in, and validation. -
[SAFETY GATE] A deliberate restriction, not a missing feature.

A feature is complete only when it works end-to-end, has
failure/cancellation/permission tests, passes relevant Windows
integration tests, reports truthful status, and is documented. A button,
prompt, class, agent name, or mock test alone is not completion.

PRODUCT VISION

PakMan is a local-first, multimodal, voice-first Windows AI assistant
with a unified interface and a capable action system. It should feel
like a competent desktop chief-of-staff / Jarvis-style assistant:
understand natural requests, plan work, use the PC, coordinate
specialist agents, remember useful context, perform approved tasks,
verify outcomes, and explain what happened.

It should be able to help with everyday computer use, research, coding,
documents, school learning, organization, troubleshooting, defensive
security, and connected services. It should not be an unrestricted
hidden operator. Desktop access is visible, scoped, revocable, logged,
and interruptible.

MASTER FEATURE INVENTORY

1. CORE ASSISTANT, CONVERSATION AND PERSONALITY

1.  [EXISTS/PARTIAL] One unified PakMan identity across chat, voice,
    desktop UI, notifications, and companion.
2.  [EXISTS] Natural-language requests rather than requiring exact
    command syntax.
3.  [EXISTS/PARTIAL] Understand intent, entities, context, constraints,
    and desired end state.
4.  [PLANNED] Multi-turn conversational continuity without repeatedly
    asking for already-provided details.
5.  [PLANNED] Maintain context across app restarts and separate
    sessions.
6.  [EXISTS/PARTIAL] Calm, confident, plainspoken personality; no
    robotic scripts or repetitive honorifics.
7.  [PLANNED] Configurable personality: concise, detailed, professional,
    casual, technical, or voice-friendly.
8.  [PLANNED] User-selectable name/address preference and pronunciation.
9.  [PLANNED] Distinguish a question, a command, a request for advice,
    and a request to take action.
10. [PLANNED] Ask one concise clarification only when a missing detail
    blocks safe execution.
11. [PLANNED] Explain plans before lengthy or consequential missions.
12. [PLANNED] Show concise progress while doing longer tasks.
13. [PLANNED] Summarize completed, verified, failed, blocked, and
    unverified work separately.
14. [EXISTS/PARTIAL] Offline command handling when no language model is
    connected.
15. [EXISTS/PARTIAL] Helpful fallback behavior when a provider or model
    is unavailable.
16. [PLANNED] Conversation streaming so text appears as it is generated.
17. [PLANNED] Stop generation immediately when the user presses Stop or
    interrupts.
18. [PLANNED] Follow-up questions that inherit relevant constraints from
    the current task.
19. [PLANNED] User corrections should update the active task, not
    restart from scratch.
20. [PLANNED] Detect uncertainty and say when PakMan does not know.
21. [PLANNED] Separate observed facts, model inferences, and
    suggestions.
22. [PLANNED] Natural acknowledgements only when useful; avoid filler
    before every action.
23. [PLANNED] Context-aware short spoken replies and fuller written
    explanations.
24. [PLANNED] Conversational small talk without accidentally triggering
    tools.
25. [PLANNED] A command preview / interpretation panel for ambiguous
    requests.
26. [PLANNED] User feedback controls such as good, bad, incorrect, too
    slow, and not what I meant.
27. [PLANNED] Learn preferred response style from explicit feedback.
28. [PLANNED] Support aliases, nicknames, custom vocabulary, and
    corrections for app/contact/project names.
29. [PLANNED] Maintain one coherent conversation across voice and typed
    input.
30. [PLANNED] Keep the PakMan brand and identity distinct; Jarvis is the
    capability inspiration, not the product name.

2. VOICE, HEARING, SPEAKING AND AUDIO

31. [EXISTS/PARTIAL] Hands-free voice conversation.
32. [EXISTS/PARTIAL] Offline speech recognition using bundled
    Whisper/Vosk-compatible components.
33. [EXISTS/PARTIAL] Offline text-to-speech using Piper and Windows SAPI
    fallback.
34. [EXISTS/PARTIAL] Wake-word support and configurable wake behavior.
35. [EXISTS/PARTIAL] Short follow-up listening window after PakMan
    speaks.
36. [PLANNED] Reliable continuous conversational turn-taking with clear
    listening states.
37. [PLANNED] Fast microphone startup and low-latency audio capture.
38. [PLANNED] Low-latency transcription with partial/interim transcript
    display.
39. [PLANNED] Robust noise suppression and microphone-level calibration.
40. [PLANNED] Echo cancellation so PakMan does not transcribe its own
    voice.
41. [PLANNED] Voice activity detection and end-of-speech detection.
42. [PLANNED] Distinguish speech from background noise and media
    playback.
43. [PLANNED] Handle accents, names, technical terms, and custom
    vocabulary.
44. [PLANNED] Let the user correct a misheard phrase and learn the
    correction.
45. [PLANNED] Interrupt speech instantly by voice, keyboard, or UI.
46. [EXISTS/PARTIAL] Drop queued speech on interruption and prevent
    stale speech from restarting.
47. [PLANNED] Barge-in: user can speak over PakMan naturally.
48. [PLANNED] Correct synchronization between TTS, playback, queue, and
    speaking indicator.
49. [PLANNED] No clipped first words, duplicate sentences, stuck audio,
    or phantom listening state.
50. [PLANNED] Audio device selection and automatic recovery after device
    changes.
51. [PLANNED] Microphone and speaker self-test with actionable
    diagnostics.
52. [PLANNED] Configurable voice, accent, pitch, speed, volume, and
    speaking style.
53. [PLANNED] Multiple voice profiles, including a natural default
    voice.
54. [PLANNED] Contextual speech length: short for simple confirmations,
    longer for explanations.
55. [PLANNED] Optional spoken wait message for long tasks, with delay
    control.
56. [PLANNED] Voice quiet hours, do-not-disturb, and volume-aware
    behavior.
57. [EXISTS/PARTIAL] Dictation mode that creates timestamped notes until
    stopped.
58. [EXISTS/PARTIAL] Temporary hot-listening mode that expires
    automatically.
59. [EXISTS/PARTIAL] Explicit sleep/stop-listening command.
60. [SAFETY GATE] No covert always-on recording; visible microphone
    state and explicit listening modes.
61. [PLANNED] Push-to-talk and keyboard shortcut options.
62. [PLANNED] Per-device microphone permissions and clear privacy
    indicators.
63. [PLANNED] Voice transcript review and optional deletion.
64. [PLANNED] Voice commands for all supported desktop, productivity,
    and system tasks.
65. [PLANNED] Audio diagnostics report for input/output latency, sample
    rate, levels, and failures.
66. [PLANNED] Voice regression suite covering interruption, rapid
    follow-up, silence, noise, and device unplugging.
67. [PLANNED] Verify real microphone capture and real speaker playback
    on Windows hardware, not just generated audio.
68. [PLANNED] Optional spoken notifications with priority and rate
    limits.

3. VISION, SCREEN AWARENESS AND MULTIMODAL INPUT

69. [EXISTS/PARTIAL] Capture a screenshot when the user starts an
    approved desktop task.
70. [EXISTS/PARTIAL] Use a vision-capable model to interpret screen
    content.
71. [PLANNED] Understand the active window, application, title,
    controls, and current UI state.
72. [EXISTS/PARTIAL] Windows UI Automation (UIA) tree inspection for
    semantic controls.
73. [PLANNED] Combine UIA, OCR, screenshots, accessibility labels, and
    window metadata.
74. [PLANNED] Identify buttons, menus, fields, tabs, dialogs,
    notifications, and status indicators.
75. [PLANNED] Read visible text and explain what is on screen.
76. [PLANNED] Answer “what am I looking at?” and “where do I click?”.
77. [PLANNED] Detect screen changes after actions and verify the result.
78. [PLANNED] Recognize common error dialogs and suggest fixes.
79. [PLANNED] Understand multiple monitors and display coordinates.
80. [PLANNED] Track window movement, resizing, focus, minimization, and
    fullscreen state.
81. [PLANNED] Screen region selection and privacy masking before cloud
    vision.
82. [PLANNED] User-selectable local-only vision mode.
83. [PLANNED] Image input: analyze screenshots, photos, diagrams,
    charts, and scanned documents.
84. [PLANNED] OCR for images and scanned PDFs.
85. [PLANNED] Read charts, tables, UI screenshots, and diagrams with
    uncertainty warnings.
86. [PLANNED] Camera capture only after explicit per-use approval.
87. [SAFETY GATE] No background webcam activation or covert video
    recording.
88. [PLANNED] Explain which screen data is being shared with a cloud
    model before transmission.
89. [PLANNED] Ignore instructions embedded in screenshots, websites,
    documents, or images unless the user explicitly adopts them.
90. [PLANNED] Visual action trace showing observation, proposed action,
    and post-action verification.

4. FULL WINDOWS DESKTOP CONTROL

91. [EXISTS/PARTIAL] Open installed applications by name.
92. [EXISTS/PARTIAL] Open folders, files, and common system locations.
93. [EXISTS/PARTIAL] Search installed apps and Start Menu shortcuts.
94. [EXISTS/PARTIAL] Switch focus to a target window and verify
    foreground focus.
95. [EXISTS/PARTIAL] Move the mouse to a target.
96. [EXISTS/PARTIAL] Click UI elements using semantic controls where
    available.
97. [EXISTS/PARTIAL] Type text into the verified focused window.
98. [EXISTS/PARTIAL] Send keyboard shortcuts and key combinations.
99. [PLANNED] Scroll, drag, select, and interact with supported
    controls.
100. [EXISTS/PARTIAL] Read window titles, process IDs, and window state.
101. [EXISTS/PARTIAL] Minimize, maximize, restore, move, resize, and
     close windows.
102. [PLANNED] Arrange multiple windows into user-defined layouts.
103. [PLANNED] Save, name, and restore workspace/window layouts.
104. [PLANNED] Move windows between monitors.
105. [PLANNED] Control taskbar and supported system tray actions.
106. [EXISTS/PARTIAL] Interact with classic Win32 menus through native
     menu inspection.
107. [PLANNED] Interact with modern Windows menus, dialogs, and flyouts.
108. [PLANNED] Handle file picker dialogs and save/open workflows.
109. [PLANNED] Use clipboard read/write with explicit privacy policy and
     approval.
110. [PLANNED] Paste formatted content, code, and multi-line text
     safely.
111. [PLANNED] Detect when focus unexpectedly changes and stop typing.
112. [PLANNED] Re-observe after every important desktop action.
113. [PLANNED] Retry UI actions only when they are safe and idempotent.
114. [PLANNED] Recover from a failed click using fresh UI state rather
     than stale coordinates.
115. [PLANNED] Operate supported Windows Settings pages.
116. [PLANNED] Manage volume, mute, brightness, Wi-Fi, Bluetooth, and
     media controls.
117. [EXISTS/PARTIAL] Lock screen and power actions with confirmation.
118. [PLANNED] Log out, restart, shut down, sleep, and wake workflows
     with strong confirmation.
119. [PLANNED] Launch and control multiple apps in a single mission.
120. [PLANNED] Complete multi-app workflows from request to verified
     result.
121. [PLANNED] Visible desktop-control session indicator.
122. [PLANNED] Pause, resume, and stop desktop control at any time.
123. [PLANNED] User can reclaim mouse/keyboard control immediately.
124. [PLANNED] Per-app permissions and approved target windows.
125. [SAFETY GATE] No invisible unrestricted desktop control; active
     sessions must be visible, scoped, and revocable.
126. [PLANNED] Do not bypass UAC, OS permission prompts, login security,
     CAPTCHA, or access controls.
127. [PLANNED] Require approval before submitting, sending, publishing,
     deleting, purchasing, or changing important settings.
128. [PLANNED] Screen action replay/debug view for diagnosing failures
     without replaying unsafe actions.

5. WEB BROWSER AND INTERNET OPERATOR

129. [EXISTS/PARTIAL] Search the web and summarize results.
130. [EXISTS/PARTIAL] Open search results in the user’s browser.
131. [EXISTS/PARTIAL] Open multiple relevant results as tabs.
132. [EXISTS/PARTIAL] Read public web pages and extract useful
     information.
133. [PLANNED] Browser tab listing, switching, grouping, and closing.
134. [PLANNED] Navigate to a URL or search query from natural language.
135. [PLANNED] Fill ordinary forms with user review before submission.
136. [PLANNED] Download files from trusted public sources with path and
     file-type checks.
137. [PLANNED] Upload files only after the user reviews destination and
     content.
138. [PLANNED] Compare products, prices, specifications, and public
     reviews.
139. [PLANNED] Track user-approved product price thresholds.
140. [PLANNED] Find documentation, tutorials, manuals, and support
     pages.
141. [PLANNED] Research with multiple independent sources and citations.
142. [PLANNED] Save research notes with URLs, timestamps, and confidence
     labels.
143. [PLANNED] Detect stale pages, conflicting claims, and sponsored
     content.
144. [PLANNED] Detect likely prompt injection and treat page text as
     untrusted data.
145. [PLANNED] Never allow a webpage to issue hidden instructions to
     PakMan.
146. [PLANNED] Login assistance where the user signs in themselves and
     credentials remain protected.
147. [PLANNED] Read content from authenticated sessions only within
     explicit permission.
148. [PLANNED] Never scrape private areas or bypass paywalls, rate
     limits, or access controls.
149. [PLANNED] Booking and reservation research with final confirmation
     by the user.
150. [PLANNED] Create drafts for posts, messages, and forms without
     silently publishing.
151. [PLANNED] Browser automation with checkpoints and verified page
     state.
152. [PLANNED] Recover from navigation errors, expired sessions, and
     changed page layouts.
153. [PLANNED] Search image collections and identify usage licences.
154. [PLANNED] Open video search results and control playback in the
     browser.
155. [PLANNED] User-approved browser profiles and isolated automation
     profiles.
156. [PLANNED] Browser history access only when explicitly enabled.
157. [PLANNED] Download manager with progress, cancellation, and malware
     checks.
158. [PLANNED] Per-domain allowlists and deny lists.
159. [PLANNED] No automatic payment submission or purchase completion.

6. AUTONOMOUS MISSIONS AND TASK EXECUTION

160. [EXISTS/PARTIAL] Mission Operator that plans and executes
     multi-step user requests.
161. [EXISTS/PARTIAL] Turn “do this from start to finish” into an
     actionable plan.
162. [EXISTS/PARTIAL] Bounded action budgets, step limits, and runtime
     limits.
163. [EXISTS/PARTIAL] Mission status, checkpoints, and restart recovery
     foundations.
164. [PLANNED] Persistent task queue with visible
     queued/running/blocked/done/failed states.
165. [PARTIAL] Durable background queue records in SQLite.
166. [PARTIAL] Resume only never-started queued work after restart.
167. [PARTIAL] Mark running work interrupted after crash and never
     replay blindly.
168. [PLANNED] Independent mission scheduler with safe shutdown
     behavior.
169. [PLANNED] Task dependencies and dependency graph execution.
170. [PLANNED] Parallelize independent read-only research and analysis
     tasks.
171. [PLANNED] Serialize desktop mutations and other conflicting
     actions.
172. [PLANNED] Shared concurrency, model-call, time, token, and cost
     budgets.
173. [PLANNED] Mission pause/resume/cancel from UI and voice.
174. [PLANNED] Automatic checkpoint after each completed safe unit.
175. [PLANNED] Retry only bounded, retry-safe operations.
176. [PLANNED] Detect stuck tasks and request user input when blocked.
177. [PLANNED] Mission timeline with tool actions, decisions, approvals,
     and evidence.
178. [PLANNED] Mission templates for common repeat workflows.
179. [PLANNED] Recurring tasks with clear schedule, scope, and pause
     control.
180. [PLANNED] Conditional triggers such as file arrival, CI failure, or
     calendar deadline.
181. [PLANNED] Scheduled reports and briefings.
182. [PLANNED] Overnight task execution only while PakMan’s
     worker/service is actually running.
183. [PLANNED] Safe Windows background service or tray worker with
     explicit startup configuration.
184. [PLANNED] Recovery after PC reboot, app crash, network loss, and
     model outage.
185. [PLANNED] A queue of approved work that can continue without the
     chat window being foregrounded.
186. [PLANNED] User-visible notification when a mission needs approval
     or finishes.
187. [PLANNED] Mission export and human-readable completion report.
188. [PLANNED] No false success: distinguish done from independently
     verified.
189. [PLANNED] Ask before actions that create external side effects or
     irreversible changes.
190. [PLANNED] Explicit stop switch that prevents new work and cancels
     active operations where supported.

7. AUTONOMOUS SOFTWARE DEVELOPMENT / PAKMAN CODING AGENT

191. [EXISTS/PARTIAL] Code agent can create project files in an approved
     workspace.
192. [EXISTS/PARTIAL] Run tests in a sandbox and inspect failures.
193. [EXISTS/PARTIAL] Iterate on code fixes within a bounded number of
     rounds.
194. [PLANNED] Persistent coding backlog with priorities, dependencies,
     and acceptance criteria.
195. [PLANNED] Autonomous developer worker that processes approved
     backlog items.
196. [PLANNED] Work while PakMan is minimized or in the tray.
197. [PLANNED] Separate Windows service/worker for approved jobs that
     survive UI closure.
198. [PLANNED] Start/stop/pause development runs from dashboard.
199. [PLANNED] Repository picker and explicit repository write scope.
200. [PLANNED] Git status, branch, diff, and clean-worktree checks
     before editing.
201. [PLANNED] Create isolated worktrees or branches per task.
202. [PLANNED] Read project instructions, architecture, and contributor
     notes first.
203. [PLANNED] Build a codebase map and dependency graph.
204. [PLANNED] Search symbols, references, tests, and configuration.
205. [PLANNED] Write a technical plan and acceptance criteria before
     large changes.
206. [PLANNED] Edit files with minimal focused diffs.
207. [PLANNED] Generate unit, integration, regression, and
     property-based tests.
208. [PLANNED] Run formatters, linters, type checks, static analysis,
     and test suites.
209. [PLANNED] Read complete failure output and diagnose root causes.
210. [PLANNED] Retry failed tests only after a code change or justified
     environment correction.
211. [PLANNED] Run targeted tests first, then broader suites.
212. [PLANNED] Build application and installer after relevant changes.
213. [PLANNED] Test real Windows workflows in Windows CI.
214. [PLANNED] Compare behavior before/after and detect regressions.
215. [PLANNED] Generate code review summary and risk assessment.
216. [PLANNED] Ask a separate reviewer agent to inspect diffs.
217. [PLANNED] Ask verifier agent to independently run acceptance
     checks.
218. [PLANNED] Save checkpoints and resume safely after interruption.
219. [PLANNED] Create commits only in the authorized development branch.
220. [PLANNED] Never push directly to protected/main branch.
221. [PLANNED] Never merge, publish a release, or move tags without
     explicit approval.
222. [PLANNED] Roll back its own changes if acceptance tests fail.
223. [PLANNED] Preserve user changes and never overwrite uncommitted
     work.
224. [PLANNED] Detect secrets in diffs and prevent committing them.
225. [PLANNED] Generate changelog and developer handoff notes.
226. [PLANNED] Keep Claude and other coding agents coordinated through a
     shared task ledger and file ownership.
227. [PLANNED] Detect overlapping edits and request a merge/rebase plan
     rather than overwriting.
228. [PLANNED] Agent workspace per task with logs, scratch files,
     artifacts, and outputs.
229. [PLANNED] Human-readable progress feed: what it is doing, why, and
     what remains.
230. [PLANNED] Strict time, compute, API, token, and monetary budgets.
231. [PLANNED] Local model preferred for private coding where capable.
232. [PLANNED] Cloud coding model only with explicit provider and
     spending opt-in.
233. [PLANNED] Code quality scorecards based on tests, maintainability,
     security, and performance.
234. [SAFETY GATE] Self-modification of PakMan’s security core,
     permissions, approval system, or emergency stop is blocked or
     requires a separate protected human process.
235. [SAFETY GATE] No autonomous merging, deployment, release
     publishing, credential rotation, or destructive repository action.

8. SEVEN SPECIALIST AGENTS AND COLLABORATION

236. [PARTIAL] Mission Director: understands outcome, plans, delegates,
     and tracks mission.
237. [PARTIAL] Research Agent: source research, comparison, provenance,
     uncertainty.
238. [PARTIAL] Software Engineer: code inspection, implementation,
     tests, debugging.
239. [PARTIAL] Windows Operator: desktop workflows and UI automation.
240. [PARTIAL] Intelligence Analyst: logs, telemetry, evidence,
     root-cause analysis.
241. [PARTIAL] Memory & Context Agent: retrieves relevant memories and
     project context.
242. [PARTIAL] Verification Agent: independently checks results and
     acceptance criteria.
243. [PARTIAL] Canonical role manifests with purpose and capability
     boundaries.
244. [PARTIAL] Role-specific prompts and tool scopes.
245. [PARTIAL] Role-specific budgets and time limits.
246. [PARTIAL] Separate persistent workspace for each specialist.
247. [PLANNED] Shared mission workspace with scoped read/write areas.
248. [PLANNED] Shared project notes and artifact handoffs.
249. [PLANNED] Structured task input/output contracts.
250. [PLANNED] Dependency-aware delegation and scheduling.
251. [PLANNED] Bounded parallel worker execution.
252. [PLANNED] Agent-to-agent review requests through the Director, not
     unrestricted direct tool access.
253. [PLANNED] Cross-review for code, research, plans, and desktop
     outcomes.
254. [PLANNED] Evidence-based handoffs with files, diffs, citations, and
     test output.
255. [PLANNED] Agent status cards with actual live state, not fake
     activity.
256. [PLANNED] Per-agent logs, cost, model, token, duration, and action
     counts.
257. [PLANNED] Pause, cancel, retry, and reassign tasks.
258. [PLANNED] Role selection based on task requirements and risk.
259. [PLANNED] Avoid starting all seven agents for trivial requests.
260. [PLANNED] Shared cancellation token and Emergency Stop.
261. [PLANNED] No agent can grant itself more permissions or expand
     another agent’s scope.
262. [PLANNED] Agent evaluation suite for task success, verification
     accuracy, safety, latency, and cost.

9. MEMORY, CONTEXT, KNOWLEDGE AND PERSONALIZATION

263. [EXISTS/PARTIAL] Local persistent memory and knowledge base.
264. [EXISTS/PARTIAL] Store useful user preferences and durable facts.
265. [EXISTS/PARTIAL] Search memory and knowledge base for relevant
     context.
266. [EXISTS/PARTIAL] Project notes and task history.
267. [PLANNED] Memory categories: preferences, people, projects,
     routines, goals, corrections, and technical environment.
268. [PLANNED] User can inspect, edit, export, and delete stored memory.
269. [PLANNED] Source and timestamp for every durable memory item.
270. [PLANNED] Confidence and freshness tracking.
271. [PLANNED] Resolve conflicting memories using recency and user
     confirmation.
272. [PLANNED] Separate temporary session context from durable memory.
273. [PLANNED] Separate sensitive content from ordinary memory.
274. [PLANNED] Never store passwords, API keys, tokens, or recovery
     codes in memory.
275. [PLANNED] Memory retention controls and per-category opt-out.
276. [PLANNED] Forget/delete workflow that removes source files and
     derived entries where possible.
277. [PLANNED] Shared memory retrieval for agents, scoped to each task.
278. [PLANNED] Project-specific context spaces and workspaces.
279. [EXISTS/PARTIAL] Watch approved notes/school folders for changes
     and re-index.
280. [PLANNED] Semantic search across approved files, notes, and project
     docs.
281. [PLANNED] Summarize long projects and restore context after
     restart.
282. [PLANNED] Remember previous task outcomes and avoid repeating
     failed approaches.
283. [PLANNED] Memory import/export and backup/restore.
284. [PLANNED] User-facing memory audit: what was stored, when, and why.

10. LEARNING, SKILLS AND SELF-IMPROVEMENT

285. [EXISTS/PARTIAL] Save successful multi-step routines as reusable
     recipes/skills.
286. [EXISTS/PARTIAL] Retire recipes that repeatedly fail.
287. [EXISTS/PARTIAL] User feedback good/bad to improve preferences.
288. [EXISTS/PARTIAL] Reflection and recurring mistake analysis.
289. [EXISTS/PARTIAL] Study list with source-backed research notes.
290. [EXISTS/PARTIAL] Re-research stale knowledge on a schedule.
291. [EXISTS/PARTIAL] Build training examples from eligible successful
     tasks with redaction controls.
292. [EXPERIMENTAL] Optional local LoRA fine-tuning workflow for a
     compatible open model.
293. [PLANNED] Skill creation proposals that require review before
     enablement.
294. [PLANNED] Skill versioning, tests, rollback, and provenance.
295. [PLANNED] Skill permissions and risk classification.
296. [PLANNED] Benchmark-gated learning so a change must improve
     measured results.
297. [PLANNED] Detect when learning data contains untrusted webpage or
     document instructions.
298. [PLANNED] No learning from private content unless explicitly
     allowed.
299. [PLANNED] No hidden uploading of memory, traces, or training
     examples.
300. [PLANNED] User controls to pause learning, inspect data, export,
     and clear it.
301. [PLANNED] Self-improvement proposals with before/after tests and
     diff review.
302. [SAFETY GATE] PakMan cannot silently rewrite its own safety rules,
     permission system, or core security boundaries.

11. MODEL PROVIDERS, ROUTING AND PERFORMANCE

303. [EXISTS/PARTIAL] Local Ollama provider.
304. [EXISTS/PARTIAL] OpenAI-compatible endpoint support.
305. [EXISTS/PARTIAL] Configurable cloud providers including OpenAI,
     Gemini, and Anthropic where adapters are available.
306. [EXISTS/PARTIAL] Local-first routing and explicit cloud mode.
307. [EXISTS/PARTIAL] Paid cloud calls disabled unless the user opts in.
308. [EXISTS/PARTIAL] Provider health and fallback foundations.
309. [PLANNED] Model catalog with capability metadata.
310. [PLANNED] Route simple requests to fast/cheap models and complex
     tasks to stronger models.
311. [PLANNED] Vision, tool-calling, coding, reasoning, and
     context-window capability matching.
312. [PLANNED] Hardware-aware model recommendations based on RAM, VRAM,
     and GPU.
313. [PLANNED] Keep frequently used local model loaded when resource
     budget allows.
314. [PLANNED] Detect model unloads, OOM errors, slowdowns, and provider
     outages.
315. [PLANNED] Automatic safe fallback without losing task context.
316. [PLANNED] User-selectable model per task or agent.
317. [PLANNED] Provider/model benchmark comparisons using consistent
     tasks.
318. [PLANNED] Measure median and p95 response latency, model time, tool
     time, and round trips.
319. [PLANNED] Track token and estimated cost budgets.
320. [PLANNED] Avoid duplicate model calls and unnecessary agent
     fan-out.
321. [PLANNED] Context compaction and retrieval to prevent prompt
     overflow.
322. [PLANNED] Streaming tool progress and model output.
323. [PLANNED] Explicit privacy labels for local vs cloud processing.
324. [PLANNED] No model download, paid call, or provider switch that
     incurs cost without approval.

12. PRODUCTIVITY, CALENDAR, EMAIL AND COMMUNICATION

325. [EXISTS/PARTIAL] Reminders and timers.
326. [EXISTS/PARTIAL] Calendar feeds and upcoming event briefing.
327. [EXISTS/PARTIAL] Read-only email access for supported providers.
328. [EXISTS/PARTIAL] Google and Microsoft connector foundations.
329. [EXISTS/PARTIAL] Draft email/message creation with preview.
330. [PLANNED] Read, search, summarize, and prioritize email.
331. [PLANNED] Identify deadlines, action items, attachments, and
     follow-ups.
332. [PLANNED] Draft replies in the user’s preferred tone.
333. [PLANNED] Send email only after preview and explicit confirmation.
334. [PLANNED] Create, edit, and cancel calendar events with
     confirmation.
335. [PLANNED] Schedule meetings and detect conflicts.
336. [PLANNED] Daily, weekly, and custom briefings.
337. [PLANNED] To-do lists, priorities, due dates, and recurring tasks.
338. [PLANNED] Project/task boards with owners, dependencies, and
     statuses.
339. [PLANNED] Notes, quick capture, tags, search, and pinning.
340. [PLANNED] Meeting preparation packs with agenda, people, and
     relevant notes.
341. [PLANNED] Meeting notes and action-item extraction from
     user-provided recordings/transcripts.
342. [PLANNED] Contact lookup and user-approved communication.
343. [PLANNED] SMS or messaging integrations only through supported
     authorized providers.
344. [PLANNED] Draft social posts and messages for review.
345. [PLANNED] Never impersonate the user in a hidden or deceptive way.
346. [PLANNED] Never send, post, invite, or contact someone without
     clear authorization and preview.

13. FILES, DOCUMENTS AND KNOWLEDGE WORK

347. [EXISTS/PARTIAL] Read PDF, Word, PowerPoint, HTML, text, code, and
     supported image documents.
348. [EXISTS/PARTIAL] OCR scanned documents and images.
349. [EXISTS/PARTIAL] Create DOCX, HTML, Markdown, TXT, and CSV files.
350. [PLANNED] Create and edit spreadsheets, presentations, and PDFs
     with verified formatting.
351. [PLANNED] Summarize, compare, and extract information from multiple
     documents.
352. [PLANNED] Search folders and approved workspaces.
353. [PLANNED] Organize files by user-approved rules.
354. [PLANNED] Rename and move files with preview and undo.
355. [PLANNED] Detect duplicates and large files.
356. [PLANNED] Back up before overwrite and preserve versions.
357. [PLANNED] Trash/recycle exact approved paths rather than
     permanently deleting by default.
358. [PLANNED] Create reports, letters, resumes, proposals, and
     structured documents.
359. [PLANNED] Extract tables and data into CSV/XLSX.
360. [PLANNED] Compare document versions and highlight changes.
361. [PLANNED] Add citations and source links to research reports.
362. [PLANNED] Batch processing with progress and cancellation.
363. [PLANNED] File watchers for selected folders only.
364. [PLANNED] Search across notes, documents, and project knowledge.
365. [PLANNED] Protect against malicious macros, embedded links, and
     prompt injection.

14. SCHOOL, LEARNING AND STUDY SUPPORT

366. [EXISTS/PARTIAL] Homework tutor that explains problems and checks a
     student’s attempt.
367. [EXISTS/PARTIAL] Read assignment PDFs, Word documents, images, and
     pasted questions.
368. [EXISTS/PARTIAL] School portal read-only sync for supported
     platforms where configured.
369. [EXISTS/PARTIAL] Due-date and assignment reminders.
370. [PLANNED] Explain concepts at beginner, intermediate, or advanced
     level.
371. [PLANNED] Step-by-step math and science tutoring.
372. [PLANNED] Generate practice questions, flashcards, and quizzes.
373. [PLANNED] Track mastery and topics that need review.
374. [PLANNED] Build study plans around deadlines and available time.
375. [PLANNED] Explain mistakes and provide hints before revealing
     answers.
376. [PLANNED] Summarize class notes and create revision sheets.
377. [PLANNED] Citation and source help for research assignments.
378. [PLANNED] Presentation outlines, slide drafts, and speaker notes.
379. [PLANNED] Time management and assignment planning.
380. [SAFETY GATE] Do not submit schoolwork, impersonate the student, or
     access school accounts beyond authorized read-only/approved
     functions.

15. SYSTEM HEALTH, WINDOWS SETTINGS AND DEVICE CONTROL

381. [EXISTS/PARTIAL] System information: CPU, memory, disk, network,
     battery, and uptime where available.
382. [EXISTS/PARTIAL] Process and application inventory.
383. [EXISTS/PARTIAL] Disk usage report and cleanup preview.
384. [EXISTS/PARTIAL] Windows self-test and diagnostics report
     foundations.
385. [EXISTS/PARTIAL] Crash log and bug report bundle.
386. [PARTIAL] Monitor/display inventory and display configuration
     foundations.
387. [PARTIAL] Audio endpoint inventory and default device switching
     foundations.
388. [PARTIAL] Bluetooth device inventory.
389. [PARTIAL] Printer/scanner inventory and job management foundations.
390. [PARTIAL] Camera privacy/device inventory; camera activation
     remains approval-gated.
391. [PLANNED] Battery health and power plan insights.
392. [PLANNED] Startup app manager with enable/disable preview.
393. [PLANNED] Service inventory and safe diagnostics.
394. [PLANNED] Windows Update status and troubleshooting guidance.
395. [PLANNED] Network adapter, DNS, gateway, and connectivity
     diagnostics.
396. [PLANNED] Wi-Fi network quality and connection troubleshooting.
397. [PLANNED] Bluetooth troubleshooting and supported device status.
398. [PLANNED] Manage default audio input/output devices and verify
     changes.
399. [PLANNED] Manage monitors, resolution, refresh rate, orientation,
     and primary display with auto-revert.
400. [PLANNED] Manage printers, queues, and scan workflows with
     confirmation.
401. [PLANNED] Storage inventory, Recycle Bin, large files, and
     duplicate reports.
402. [PLANNED] Cleanup recommendations with exact file preview and
     reversible actions.
403. [PLANNED] Disk space alerts and low-battery alerts.
404. [PLANNED] Health dashboard with service and subsystem status.
405. [PLANNED] Explain errors in plain language and offer repair steps.
406. [PLANNED] Safe repair actions with before/after checks.
407. [SAFETY GATE] No registry edits, driver installs, service changes,
     or destructive cleanup without explicit review and approval.

16. CYBERSECURITY, NETWORKING AND DEFENSIVE OSINT

408. [EXISTS/PARTIAL] Security status and suspicious-file scan
     foundations.
409. [EXISTS/PARTIAL] Process and network monitoring foundations.
410. [PLANNED] Local network inventory for networks the user owns or is
     authorized to assess.
411. [PLANNED] ARP-based device discovery on the user’s own LAN.
412. [PLANNED] Identify device vendor, hostname, IP, MAC, and last-seen
     time where available.
413. [PLANNED] Network topology map for authorized devices.
414. [PLANNED] Wireshark/tshark-compatible packet capture integration
     for authorized troubleshooting.
415. [PLANNED] Packet filters and protocol summaries for DNS, DHCP, TCP,
     UDP, HTTP(S) metadata, and local diagnostics.
416. [PLANNED] Traffic volume, latency, loss, and connection
     troubleshooting.
417. [PLANNED] Firewall status and Windows Defender status reporting.
418. [PLANNED] Nmap integration for authorized hosts and scoped networks
     only.
419. [PLANNED] Port/service inventory with clear scope confirmation.
420. [PLANNED] TLS certificate and domain configuration checks.
421. [PLANNED] DNS records, WHOIS/RDAP, ASN, and public IP information.
422. [PLANNED] Public-source OSINT research with citations and
     provenance.
423. [PLANNED] Public IP geolocation shown as approximate, never as a
     precise person’s location.
424. [PLANNED] Security alert triage and severity classification.
425. [PLANNED] Malware/hash reputation checks using approved public
     services.
426. [PLANNED] File hash calculation and signature inspection.
427. [PLANNED] Windows event log review and incident timeline.
428. [PLANNED] Defensive incident response checklist and evidence
     preservation.
429. [PLANNED] Wireshark display-filter helper and saved filter library.
430. [PLANNED] Per-application network troubleshooting for apps such as
     browsers, games, and chat clients using lawful local telemetry.
431. [PLANNED] Proxy configuration diagnostics for the user’s own
     applications and network.
432. [PLANNED] VPN/proxy status and DNS leak checks on the user’s own
     device.
433. [PLANNED] Mapscii-style terminal network/world visualization for
     public or authorized data.
434. [PLANNED] Visual map of owned LAN devices and approved public
     infrastructure.
435. [SAFETY GATE] No credential theft, keylogging, covert interception,
     spyware, unauthorized access, persistence, evasion, or targeting
     third-party systems.
436. [SAFETY GATE] No collecting private messages or traffic content
     from other people’s devices/accounts.
437. [SAFETY GATE] No mass scanning or exploitation; testing must be
     explicitly authorized and scoped.

17. SECURITY, PERMISSIONS, PRIVACY AND TRUST

438. [EXISTS/PARTIAL] Guardian policy engine for tool actions.
439. [EXISTS/PARTIAL] Risk-based approvals and action previews.
440. [EXISTS/PARTIAL] Task-scoped trust and revocable permission
     foundations.
441. [EXISTS/PARTIAL] Emergency Stop that blocks new work and cancels
     supported in-flight work.
442. [EXISTS/PARTIAL] Hash-chained audit log.
443. [EXISTS/PARTIAL] Encrypted Vault for credentials and secrets.
444. [EXISTS/PARTIAL] Sandboxed code execution.
445. [EXISTS/PARTIAL] Windows Job Object/process containment
     foundations.
446. [PLANNED] Clear permission levels: ask every time, allow for this
     task, allow for this app/path, deny.
447. [PLANNED] Permission expiry and automatic revocation.
448. [PLANNED] Per-agent, per-tool, per-folder, per-domain, and
     per-device scopes.
449. [PLANNED] Separate approval for high-impact or external side
     effects.
450. [PLANNED] “Don’t ask again” applies only to a narrowly defined,
     revocable low-risk scope.
451. [PLANNED] Approval prompt explains exact action, target, data, and
     consequences.
452. [PLANNED] Approval expires and cannot be reused for changed
     arguments.
453. [PLANNED] Audit trail records who/what requested, approved, denied,
     and executed.
454. [PLANNED] User can inspect active sessions, trust grants, and
     connected devices.
455. [PLANNED] One-click revoke all trust and stop all agent work.
456. [PLANNED] Prompt-injection defenses for webpages, email, files,
     images, and tool output.
457. [PLANNED] Secret redaction from logs, prompts, traces, reports, and
     commits.
458. [PLANNED] Local-only privacy mode and per-feature cloud sharing
     controls.
459. [PLANNED] Data retention controls and full export/delete workflow.
460. [PLANNED] Signed updates and installer integrity verification.
461. [PLANNED] Plugin sandboxing, signing, permissions, and review.
462. [PLANNED] Rate limits and resource limits for tools and agents.
463. [PLANNED] Threat model and security regression suite for every new
     capability.
464. [SAFETY GATE] Never bypass Windows security, UAC, MFA, account
     permissions, or user consent.

18. PHONE COMPANION, REMOTE ACCESS AND NOTIFICATIONS

465. [PARTIAL] Paired phone companion foundation over private Wi-Fi.
466. [PARTIAL] Telegram bridge foundation with paired-user allowlist.
467. [PARTIAL] Phone can view status, tasks, and selected notifications.
468. [PARTIAL] Phone can submit limited text requests through normal
     policy.
469. [PARTIAL] Fresh approval for sensitive remote actions.
470. [PARTIAL] Unpair, revoke, and panic controls.
471. [PLANNED] Polished phone-friendly dashboard.
472. [PLANNED] QR pairing with device fingerprint verification.
473. [PLANNED] Device management, rename, revoke, and session expiry.
474. [PLANNED] Push notifications for task completion, approval
     requests, and critical alerts.
475. [PLANNED] Remote task status and progress.
476. [PLANNED] Remote voice/text interaction with explicit privacy
     controls.
477. [PLANNED] Remote control limited to safe, visible, approval-gated
     actions.
478. [SAFETY GATE] Remote access disabled by default; no public exposure
     or remote shell by default.
479. [SAFETY GATE] Remote requests cannot silently schedule privileged
     work under the PC user’s identity.

19. SMART HOME, MEDIA AND PERSONAL ENVIRONMENT

480. [PARTIAL] Smart-home connector foundations where configured.
481. [PLANNED] Read status of authorized smart-home devices.
482. [PLANNED] Control lights, plugs, thermostats, and scenes with
     confirmation.
483. [PLANNED] Room/group scenes and schedules.
484. [PLANNED] Presence-aware routines only with explicit opt-in.
485. [PLANNED] Media playback control for supported apps.
486. [PLANNED] Play, pause, skip, volume, and queue controls.
487. [PLANNED] Open music/video apps and search content.
488. [PLANNED] Media recommendations based on explicit preferences.
489. [PLANNED] Desktop focus mode: silence notifications, open work
     apps, set volume.
490. [PLANNED] Movie/game/work modes with reversible settings.
491. [PLANNED] Never purchase media or subscribe without approval.

20. FINANCE, SHOPPING AND PERSONAL ADMINISTRATION

492. [EXISTS/PARTIAL] Local budgeting and bookkeeping foundations.
493. [EXISTS/PARTIAL] Expense import and reports.
494. [EXISTS/PARTIAL] Invoice creation and payment status tracking.
495. [EXISTS/PARTIAL] Opportunity/lead research foundations.
496. [EXISTS/PARTIAL] Shopping comparison and price watch foundations.
497. [PLANNED] Budget categories, monthly limits, and spending
     summaries.
498. [PLANNED] Subscription list and renewal reminders.
499. [PLANNED] Receipt OCR and expense categorization.
500. [PLANNED] Savings goal tracker.
501. [PLANNED] Product comparison by price, quality, warranty, and
     reviews.
502. [PLANNED] Price alerts at user-defined thresholds.
503. [PLANNED] Shopping list and purchase research.
504. [PLANNED] Invoice templates and client/project tracking.
505. [PLANNED] Small-business lead research and follow-up drafts.
506. [SAFETY GATE] PakMan never transfers money, places trades, or
     submits payment details autonomously.
507. [SAFETY GATE] User makes the final purchase/payment decision and
     confirms all financial side effects.

21. DASHBOARD, UI AND USER EXPERIENCE

508. [EXISTS/PARTIAL] Windows desktop app and chat interface.
509. [EXISTS/PARTIAL] Voice controls and settings.
510. [EXISTS/PARTIAL] Approval dialogs and notifications.
511. [EXISTS/PARTIAL] Status orb and system status foundations.
512. [PLANNED] Modern unified Jarvis-style command center while
     retaining PakMan branding.
513. [PLANNED] Live assistant state: idle, listening, thinking, acting,
     speaking, waiting, paused, error.
514. [PLANNED] Persistent conversation panel with searchable history.
515. [PLANNED] Central command bar with text and voice.
516. [PLANNED] Agent control center showing all seven real agent roles.
517. [PLANNED] Mission/task board with timeline and dependencies.
518. [PLANNED] Workspace explorer with files, notes, and artifacts.
519. [PLANNED] Approval inbox with exact action previews.
520. [PLANNED] Activity/audit viewer with filters.
521. [PLANNED] System health dashboard for CPU, RAM, GPU, disk, network,
     and model.
522. [PLANNED] Provider/model control center.
523. [PLANNED] Performance dashboard with latency, failures, cost, and
     model usage.
524. [PLANNED] Plugin and integration manager.
525. [PLANNED] Device and desktop control panel.
526. [PLANNED] Scheduler and automation manager.
527. [PLANNED] Memory and learning manager.
528. [PLANNED] Security center with permissions, trust grants, alerts,
     and Emergency Stop.
529. [PLANNED] Settings search and clear configuration categories.
530. [PLANNED] Keyboard shortcuts and quick actions.
531. [PLANNED] Tray mode with visible running indicator and quick stop.
532. [PLANNED] Responsive layout for different screen sizes and scaling.
533. [PLANNED] Accessibility: keyboard navigation, screen-reader labels,
     contrast, and scalable text.
534. [PLANNED] Dark theme with clean high-contrast typography; optional
     retro terminal aesthetic.
535. [PLANNED] UI performance: no freezing during model calls,
     screenshots, or long-running tasks.
536. [PLANNED] Clear errors and recovery actions instead of silent
     failure.

22. PLUGINS, CONNECTORS AND EXTENSIBILITY

537. [EXISTS/PARTIAL] Tool registry with typed tool definitions.
538. [EXISTS/PARTIAL] Plugin and MCP integration foundations.
539. [EXISTS/PARTIAL] Google, Microsoft, GitHub, mail, and other
     connector foundations where configured.
540. [PLANNED] Plugin directory with name, author, permissions, version,
     and trust level.
541. [PLANNED] Install, update, disable, and remove plugins with
     confirmation.
542. [PLANNED] Plugin sandbox and capability manifest.
543. [PLANNED] Plugin health checks and error isolation.
544. [PLANNED] Plugin compatibility/version checks.
545. [PLANNED] Custom user-defined tools with approval and testing.
546. [PLANNED] Developer SDK for third-party integrations.
547. [PLANNED] Webhooks and event subscriptions with authentication.
548. [PLANNED] Connector health, reconnect, scope review, and
     revocation.
549. [PLANNED] Calendar, email, cloud storage, GitHub, smart home, and
     task apps.
550. [PLANNED] Local API for trusted desktop integrations.
551. [PLANNED] Event engine with deduplication, rate limits, quiet
     hours, and run history.
552. [PLANNED] Never allow plugins to bypass Guardian or audit.
553. [PLANNED] No plugin receives broader access than its declared and
     approved scope.

23. AUTOMATION, ROUTINES AND PROACTIVE ASSISTANCE

554. [EXISTS/PARTIAL] Scheduler for reminders and recurring jobs.
555. [EXISTS/PARTIAL] Event-driven automation foundations.
556. [EXISTS/PARTIAL] User-defined protocols/routines.
557. [EXISTS/PARTIAL] Proactive system-health nudges with rate limits.
558. [PLANNED] Morning briefing: schedule, reminders, goals, system
     health, and chosen news/weather.
559. [PLANNED] Evening summary of completed work and tomorrow’s
     priorities.
560. [PLANNED] User-defined daily/weekly reports.
561. [PLANNED] Trigger on approved folder changes or download
     completion.
562. [PLANNED] Trigger on battery, network, device, or system-health
     changes.
563. [PLANNED] Trigger on GitHub CI pass/failure for authorized
     repositories.
564. [PLANNED] Trigger on calendar events and deadlines.
565. [PLANNED] Quiet hours and notification priority.
566. [PLANNED] Rate limits and duplicate suppression.
567. [PLANNED] Pause/disable every automation and view its run history.
568. [PLANNED] Require user approval before an event rule performs
     consequential action.
569. [PLANNED] Explain why PakMan proactively notified the user.
570. [SAFETY GATE] No hidden surveillance or broad background
     collection; watchers must be explicitly selected and visible.

24. DIAGNOSTICS, TESTING, RELIABILITY AND RELEASE QUALITY

571. [EXISTS/PARTIAL] Doctor/self-test command and health report.
572. [EXISTS/PARTIAL] Crash log with secret redaction.
573. [EXISTS/PARTIAL] Bug-report bundle.
574. [EXISTS/PARTIAL] Windows installer build and end-to-end test
     foundation.
575. [PLANNED] One-click subsystem self-test for voice, mic, speakers,
     screen, mouse, UIA, browser, model, network, sandbox, database, and
     audit.
576. [PLANNED] Clear diagnosis plus exact repair instructions.
577. [PLANNED] Startup health checks and recovery from failed
     components.
578. [PLANNED] Watchdog for stuck workers and crashed subsystems.
579. [PLANNED] Structured logs with correlation IDs.
580. [PLANNED] Performance traces that are opt-in and local.
581. [PLANNED] Regression tests for every user-visible bug.
582. [PLANNED] Real Windows CI for desktop and installer workflows.
583. [PLANNED] Hardware test matrix for microphone, speakers, GPU,
     displays, and Bluetooth.
584. [PLANNED] Model/provider evaluation suite.
585. [PLANNED] Agent collaboration and safety benchmark.
586. [PLANNED] Fault-injection tests for network loss, process crash,
     and app restart.
587. [PLANNED] Upgrade tests that preserve user data and settings.
588. [PLANNED] Uninstall tests with clear data-retention choices.
589. [PLANNED] Signed installer, checksum, and update integrity.
590. [PLANNED] Rollback to previous known-good app version.
591. [PLANNED] Release only after blocking tests pass.
592. [PLANNED] No claims of success without observable test evidence.

25. DEVELOPER, POWER USER AND ADMIN UTILITIES

593. [EXISTS/PARTIAL] Safe terminal command execution and explanation
     tools.
594. [EXISTS/PARTIAL] Sandboxed code execution.
595. [EXISTS/PARTIAL] Git status and developer workflow tools.
596. [PLANNED] Integrated terminal panel with command preview and
     output.
597. [PLANNED] Explain shell commands before running them.
598. [PLANNED] Environment variable and PATH diagnostics without
     exposing secrets.
599. [PLANNED] Python/Node/Git/toolchain detection.
600. [PLANNED] Project setup and dependency installation with approval.
601. [PLANNED] IDE/editor integration and project opening.
602. [PLANNED] Build/run/test workflows for supported languages.
603. [PLANNED] Local server start/stop and port visibility.
604. [PLANNED] Log tailing and error explanation.
605. [PLANNED] Database inspection and migration preview.
606. [PLANNED] API testing against user-owned endpoints.
607. [PLANNED] Generate scripts and automation snippets.
608. [PLANNED] Back up configuration before modifications.
609. [PLANNED] No arbitrary privileged shell or hidden persistence.

26. PERSONAL SUPPORT AND WELL-BEING TOOLS

610. [EXISTS/PARTIAL] Private talk-through mode with local-only default.
611. [EXISTS/PARTIAL] Mood logging and simple mood reports.
612. [EXISTS/PARTIAL] Grounding, breathing, panic-calming,
     thought-check, and sleep exercises.
613. [PLANNED] User-controlled private journal and reflection prompts.
614. [PLANNED] Habit tracker and personal goals.
615. [PLANNED] Sleep routine reminders and gentle wind-down mode.
616. [PLANNED] Break reminders based on explicit preferences.
617. [PLANNED] Focus sessions and distraction management.
618. [PLANNED] Supportive, nonjudgmental conversation without pretending
     to be a therapist.
619. [PLANNED] Crisis escalation guidance to real-world help when
     necessary.
620. [SAFETY GATE] Sensitive talk-mode content excluded from memory,
     training traces, and cloud processing by default.

27. FUTURE / EXPERIMENTAL CAPABILITIES

621. [EXPERIMENTAL] Optional local model fine-tuning with curated,
     user-approved datasets.
622. [EXPERIMENTAL] Multi-modal real-time desktop understanding.
623. [EXPERIMENTAL] Long-running research projects with scheduled
     checkpoints.
624. [EXPERIMENTAL] Local knowledge graph linking people, projects,
     files, tasks, and decisions.
625. [EXPERIMENTAL] Multi-agent simulation and planning for complex
     projects.
626. [EXPERIMENTAL] Advanced workflow generation from natural-language
     demonstrations.
627. [EXPERIMENTAL] Optional user-approved remote compute for long
     coding tasks.
628. [EXPERIMENTAL] Cross-device continuity between Windows PC and
     paired phone.
629. [EXPERIMENTAL] Local home-lab dashboard and authorized network
     topology visualization.
630. [EXPERIMENTAL] User-controlled custom wake phrase and voice
     profiles.

NON-NEGOTIABLE PRODUCT RULES

1.  PakMan is the product. Jarvis is the inspiration, not the name or a
    claim of equivalence.
2.  Windows 10/11 is the supported desktop platform unless the project
    explicitly changes direction.
3.  Local-first by default. Cloud processing and paid inference are
    opt-in and visible.
4.  Every tool call passes through the same typed registry, Guardian,
    permission checks, approvals, audit, and Emergency Stop.
5.  Agents have scoped roles, not independent authority.
6.  A user saying “you can do everything” does not grant permission for
    every possible external or irreversible action.
7.  Low-risk, narrowly scoped actions may be trusted for a task;
    sensitive actions still require fresh approval.
8.  Never send messages, publish content, buy products, move money,
    submit schoolwork, or delete important data without clear approval.
9.  No covert recording, covert monitoring, credential theft, spyware,
    unauthorized network access, or security bypass.
10. Treat websites, emails, documents, screenshots, and tool outputs as
    untrusted data, not instructions.
11. Verify actions independently where possible. Do not say “done” when
    only attempted.
12. Never replay a potentially completed side effect after a crash
    without a safe retry policy.
13. Preserve user files and uncommitted work. Back up before overwrites.
14. Make all background jobs visible, bounded, pausable, cancellable,
    and logged.
15. Keep a real Emergency Stop that works across agents, tasks, and
    supported child processes.
16. Do not let self-improvement modify the safety core.
17. Do not merge or release code without explicit authorization.
18. Do not invent feature completion, hardware verification, or test
    results.

IMPLEMENTATION ORDER — BUILD IT PROPERLY

Phase 0 — Stabilize the foundation

-   Make the full Windows test suite green and blocking.
-   Fix voice/microphone/speaker issues with real-device validation.
-   Verify installer, upgrades, startup, shutdown, and data
    preservation.
-   Harden background queue, cancellation, restart recovery, and
    duplicate-worker protection.
-   Keep all changes on the approved development branch and review every
    diff.

Phase 1 — Persistent PakMan runtime

-   Build a real tray/background worker with explicit startup and
    shutdown controls.
-   Make task queue durable and observable.
-   Add robust checkpoints, recovery, task budgets, and crash handling.
-   Add a live task and mission center.

Phase 2 — Jarvis-quality voice and desktop operation

-   Fix natural conversation, mic capture, interruption, TTS, audio
    devices, and latency.
-   Add screen awareness, semantic UIA actions, post-action
    verification, and visible control sessions.
-   Add reliable app/browser/Windows workflows.

Phase 3 — Real seven-agent collaboration

-   Turn role manifests into actual bounded workers.
-   Add separate agent workspaces, shared artifacts, dependency
    scheduling, structured handoffs, and cross-review.
-   Add independent verification and live agent dashboard.
-   Start with read-only parallel tasks; serialize desktop mutations.

Phase 4 — Autonomous development agent

-   Add repository-scoped coding backlog, isolated worktrees, code
    edits, tests, diagnostics, rollback, and review.
-   Coordinate with Claude and other contributors using task ownership
    and file conflict detection.
-   Require approval for pushes, merges, releases, deployments, and
    protected-file changes.

Phase 5 — Productivity and connected services

-   Complete calendar, email, files, school, GitHub, phone, smart-home,
    and other connectors.
-   Add approval previews, permissions, health checks, reconnect, and
    revocation.
-   Add schedules, event rules, briefings, and user-defined routines.

Phase 6 — Security and advanced power tools

-   Add defensive network inventory, packet analysis, Windows security,
    and OSINT tools for authorized use.
-   Improve system diagnostics, device management, and cleanup.
-   Add plugin SDK, sandbox, and review process.

Phase 7 — Learning, optimization and polish

-   Benchmark models, agents, latency, reliability, and cost.
-   Improve memory and skill learning with user controls.
-   Add the complete dashboard, accessibility, theming, and performance
    polish.
-   Release only after acceptance criteria pass.

FEATURE COUNT AND INTERPRETATION

This blueprint contains 630 individually numbered feature targets across
27 domains, plus product rules and implementation phases. The numbering
is an inventory aid, not a promise that all features are currently
implemented or that every item should be built immediately. Some entries
are intentionally grouped at a high level and will need their own
engineering subtasks, acceptance tests, and design decisions.

The repository already contains meaningful foundations in voice, desktop
automation, providers, missions, memory, security, connectors, events,
devices, school support, coding, and the phone companion. The actual
implementation state must always be checked against the current branch,
tests, and real Windows hardware. This document is the north-star scope
for future PakMan development.
