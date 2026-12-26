# Pakman — your local Windows AI assistant

Pakman runs on your Windows PC with local Ollama models or an optional configured cloud provider. Paid cloud inference is disabled unless you choose Cloud mode and explicitly allow it. The `pacman-ai` command remains the legacy CLI name for compatibility; the desktop app and installer are branded Pakman.

## Install

### Windows 10/11 (only supported platform)
Download the latest tested installer: [Pakman-Setup.exe](https://github.com/Mors1450/pacman/releases/latest/download/Pakman-Setup.exe). The release also includes a SHA-256 checksum. The Windows installer bundles the desktop app and offline voice assets; the build is published only after the Windows test and installer end-to-end workflow succeeds.

Pakman is a Windows 10/11 application. On first launch, connect a local Ollama model or configure a cloud provider in **AI model** settings. Cloud inference is opt-in and paid calls remain disabled unless you explicitly enable them.

For visual desktop control, configure a vision-capable model in **AI model** settings. A local vision model keeps screenshots on your PC; screenshots sent to a cloud vision provider are received by that provider. Pakman asks before starting a desktop task and requires separate approval for consequential on-screen actions.

## Develop and test from source

To run the editable source build while working on Pakman, open PowerShell in the repository and run:

```powershell
.\windows\Start-Pakman-Dev.ps1
```

This uses an isolated development profile and separate HUD port, so your installed Pakman data and Vault are left alone. UI edits can be tested by refreshing the app window; Python/backend edits require a clean restart. See [the development guide](docs/DEVELOPMENT.md) for details.


Other commands: `ask "..."`, `chat`, `daemon`, `status`, `doctor`, `estop`, `resume`, `approvals`, `vault`, `config`,
`perm`, `plugins`, `scan`, `audit verify`, `backup`, `goals`, `mem`, `kb`, `tools`.
Works with **no model at all** (offline command mode: goals, reminders, run commands, system info...); a model makes it conversational.

## Mission Operator

Pakman has an execution-first **Mission Operator** for requests such as "do everything for me from start to finish", "handle everything", or "run a mission". It treats those as delegated work, not a request to return a checklist: it plans internally, starts useful actions, keeps working across apps and tools, recovers from a failed approach, and verifies the result before reporting completion.

Mission requests receive a larger but bounded action budget (up to the configured `autopilot.max_steps`, capped at 50). Pakman still uses the normal Guardian, permissions, audit log and Emergency Stop. Broad permission to help does not bypass step-up approval for messages, publishing, purchases, transfers, irreversible deletion, sign-in or other consequential actions. When a task is blocked by credentials or an unavailable capability, Pakman reports the precise blocker instead of pretending it finished.

## New in December 2026

- **Scenes**: say "movie mode", "game mode", "work mode", "presentation mode" or "night mode". Do Not Disturb, volume, mute and dark theme change together. "End movie mode" puts every one of them back exactly as it was, and each change is checked.
- **Evening wrap-up**: "evening summary" or "what did we get done today" shows what finished, what's waiting for you, and what's on tomorrow.
- **"Why did you tell me that?"** explains the rule behind any suggestion Pakman made on its own, and how to turn it off.
- **Subscription heads-up**: Pakman warns a few days before a recurring charge renews. This uses only the transactions you added or imported.
- **"What does this error mean?"**: Pakman reads the Windows error box in front of you and explains it, for example a missing MSVCP140.dll, access denied or a full disk. It never presses the box's buttons.
- **Keyboard shortcuts**: Ctrl+K to talk, Ctrl+. to stop, Alt+1 to Alt+9 for pages, Ctrl+/ for the list.
- **Settings search and activity-log filters.**
- **Watchdog**: if one of Pakman's own background workers crashes, it's restarted and you're told.
- **Downloads get checked**: when a download finishes, Pakman checks programs, scripts, installers, Office files and PDFs on this PC. It tells you only when one needs a look: an unsigned program from the internet, a broken signature, macros, or a PDF that runs code. Nothing is uploaded. Settings: `security.check_downloads`.
- **Documents**: "compare offer v1.docx and offer v2.docx" shows what changed, word by word. "Get the tables from prices.docx into Excel" saves each table as a CSV.
- **Save As / Open dialogs**: Pakman can fill the file name in the dialog in front and press Save/Open, then checks that the file really appeared. If Windows asks "replace it?", Pakman leaves that answer to you.
- **You can always take over**: while Pakman is driving your mouse and keyboard, a red bar at the top of every page shows what it's doing, with a Stop button. Touch your own mouse or keyboard and it stops and hands control back. Pakman tells its own input apart from yours by Windows' "injected" flag. It never records which keys you press.
- **A different AI for each agent**: AI model > Agent models. For example, Claude for the Software Engineer, Gemini for the Research Agent and a local Ollama model for everything else. Any supported provider or model works, and your privacy, budget and paid-call settings still apply.
- **Browser tabs**: "list the tabs", "switch to tab 2", "close tab youtube", "open example.com in a new tab". This works in Pakman's own browser window only.
- **Windows checkup** (System page, or just ask): "is Windows up to date", "check my services", "check my battery", "why did my PC crash", "why is my internet not working". Each one reads Windows and says in plain words what's wrong and what to do. Nothing is changed.
- **"Is setup.exe safe?"**: the file's SHA-256, the site it was downloaded from (Windows' download mark) and who signed it. Nothing is uploaded, and Pakman never calls a file "safe": it tells you what the evidence shows.
- **"What's on my network?"**: devices on your own home network (router, this PC, phones with private addresses), remembered so a new device is pointed out. "Scan my network" pings your own /24 once to find quiet devices; name one with "call 192.168.1.23 Living room TV".
- **"Check the website mybusiness.com"**: up or down, speed, HTTPS certificate expiry, http->https redirect and missing security headers.
- **Undo a whole code job**: say "undo the last code change", or open Projects > Code changes > Undo. Pakman puts back every file the job changed and removes the files it created. It never overwrites a file you edited afterwards; it lists that file instead.
- **Open a file in a specific app**: "open budget.xlsx in excel" or "open notes.txt with notepad". Pakman looks for the file in Desktop, Documents, Downloads, Pictures, Music and Videos. If two files match, it asks which one.
- **Compare AI models**: System > Task benchmark > Compare AI models. The same requests go to each model you tick, and Pakman scores the tool each one picks; nothing is executed. Local models are free. Paid ones only appear when paid calls are allowed, and each run needs a tick. Recent runs show which requests started failing or passing.
- **It checks before it says "done"**: window moves, volume, mute, brightness, Wi-Fi/Bluetooth, clipboard, typing and force-quit are read back from Windows. If Windows didn't do it, Pakman tells you. Emergency Stop also stops the microphone and any typing in progress.
- **Faster**: commands it understands without the AI are handled in about a millisecond (before, around 300 ms went into recompiling its own rules each time).

## Conversation quality and speed

Pakman's default conversation style is calm, plainspoken and confident rather than formal or scripted. It avoids repeated honorifics and canned spoken acknowledgements. The Voice page lets you tune speech speed, volume, interruption sensitivity and the optional spoken wait-message delay.

The Windows voice loop uses 50 ms microphone chunks by default for quicker wake-word and talk-over response. Existing configs that still contain the old shipped 100 ms chunk and 1.4-second acknowledgement defaults are migrated, while custom values are kept. The Windows SAPI fallback honours the same speed and volume settings as Piper.

Open **AI model → Performance & speed** to see measured response median/p95, model time, prompt-build time, model round-trips and advice based on Pakman's recent requests. It reports measured timings; it does not promise a fixed response speed. Model size, GPU memory, context size and provider latency still matter.

## AI providers

Pakman uses local Ollama by default. You can also configure separate OpenAI, Google Gemini, and Anthropic providers, or any OpenAI-compatible endpoint such as a local LM Studio server or a compatible gateway.

In the desktop app, open **AI model**:
- Set the provider's model ID. OpenAI and Gemini use the default API URLs shown in the settings.
- Store credentials in the encrypted Vault as `openai_api_key`, `gemini_api_key`, or `anthropic_api_key`. For the generic compatible endpoint, use `openai_compatible_api_key`.
- For remote providers, switch to **Cloud only** and explicitly enable **Allow paid cloud calls**. In Auto or Local mode, Pakman does not send requests to paid providers.
- Enable the image-input capability only for a model that actually supports vision. API model IDs and access depend on your provider account.

OpenAI and Gemini support native tool calling through Pakman's existing Guardian and approval flow. Their returned tool requests still go through the same registry, permission checks, audit log, and emergency stop as local tools. No provider API key is bundled with Pakman.

## v2.6 - more tools
- **Calendar** (read-only): `pacman-ai calendar add school "<private .ics link>"` (Google/Outlook/Apple/Canvas all give one). Today's events go in the briefing and it warns you 15 minutes before each one (notification + voice). "What's on my calendar", "what's coming up".
- **Email** (read-only): `pacman-ai mail setup` with an app password in the vault. "Check my email" lists unread; "read email 7" opens one. It can't send, delete or even mark read, and treats email text as untrusted (nobody can email Pakman orders).
- **News:** `pacman-ai config set news.feeds '["https://feeds.bbci.co.uk/news/rss.xml"]'` then "what's in the news"; add to the briefing with `briefing.news=true`.
- **Protocols:** your own named routines. "Save a protocol called movie night: set volume to 30; open vlc" then "run the movie night protocol" (or schedule it). Each step is safety-checked; it halts at the first failed or denied step.
- **Camera:** "look at me" / `camera.look` - one photo, only after you approve it each time; never records in the background.
- **Disk:** "what's using my disk" and "what can I clean up" (read-only report; nothing deleted without approval).
- **Proactive nudges:** it warns you about a nearly full disk, low battery, 2+ weeks of uptime, a week without a backup, or piled-up security alerts - max 6 a day, each kind once a day.

## v2.5 - builds code, tutors, listens, grows
- **Code agent** (`code.build`): "build me X in %USERPROFILE%\\Projects\\example" - it writes the files, runs the tests in the sandbox, reads the failures, fixes its own code and repeats (up to 5 rounds), then tells you honestly if it got stuck. Asks you first; can only write inside that folder; backs up anything it overwrites.
- **Homework tutor** (`homework.help`, `study.quiz`): point it at a homework item, a PDF/Word/image of the assignment, or paste a question. You get a full worked solution with the reasoning, or it checks your own attempt and corrects it. Pakman has no tool that submits anything to a school site; handing work in is always you.
- **Listening modes:** "start dictation" turns everything you say into timestamped notes (`%APPDATA%\\Pakman/notes`) until "stop dictation"; "stay awake for 10 minutes" drops the wake word for a while (auto-expires, 30 min cap); "go to sleep" ends it. Slash versions: `/dictate on|off`, `/hot 10`. There is deliberately no secret always-recording mode.
- **Grows by itself:** nightly it reviews the day's clean exchanges and keeps durable facts about you; `kb.watch` keeps your notes/school folders re-read hourly; recipes and training examples accumulate; `self.new_plugin` lets it write new abilities (left disabled until you review and enable them).
- Date parsing now understands "friday 5pm", "next wed", "tomorrow 5pm".

## v2.4 - your own model, no API key
Honest version: nobody can train a brand-new language model from scratch at home (that takes a data centre). What you CAN own:
1. **A model named `pacman`** that runs only on your PC: `pacman-ai brain` (pick a base model) then `pacman-ai model build`. No API key, no cloud.
2. **Weights trained on YOU.** Pakman records its own clean, successful work (never anything that touched web/clipboard content, never failures, never runs you rate /bad, secrets redacted) as training examples. `pacman-ai model status` shows progress; `pacman-ai model export` writes a dataset; `extras/finetune_lora.py` fine-tunes an open model on it with a GPU (12 GB+ VRAM, untested script) and `pacman-ai model build --adapter your.gguf` turns it into your model. The more you use Pakman, the more of the model is yours.
3. Local-model fixes: a bigger context window (Ollama's default silently cut off Pakman's instructions), model kept loaded, and strict JSON output mode.
Turn recording off with `learning.record_traces=false`; delete everything with `pacman-ai model clear`.

## v2.3 - hands, eyes, school
- **Documents:** `doc.read` understands PDF (poppler-utils), Word, PowerPoint, HTML, text/code and images (OCR).
- **School:** `pacman-ai school setup` (Canvas address + access token in your vault) -> it syncs assignments and grades every 3 hours, warns you (notification + voice) when something is due within 24 hours, and adds homework to your morning briefing. Ask "what homework do I have", "what's due", "my grades". Other portals (Google Classroom, Schoology, PowerSchool...): `pacman-ai login school <url>` once, sign in yourself in the window it opens, and Pakman can read those pages later (`web.session_read`) and record items with `school.add`. It never sees your password and only READS.

## v2.2 - it learns
- **Recipes:** when a multi-step task succeeds, Pakman saves the working sequence. Next time you ask for something similar it sees the proven recipe and plans faster with fewer mistakes. Recipes that keep failing retire themselves. `/skills` lists them, `skill.forget` deletes one, `learning.auto_skills=false` turns it off.
- **Safe by design:** a recipe is only a hint (every action still goes through the Guardian); runs that touched web/clipboard/download content are never learned from, so a hostile page can't plant one; secrets are scrubbed.
- **Reflection:** with a real model connected it also distils lessons after tasks, and recurring mistakes become standing lessons. `/good` and `/bad` teach it your preferences.
- Self-editing of its own code (`self.improve`) still needs your approval every time and can never touch the security core.
- It does NOT retrain the model itself. "Smarter" here means better memory, recipes and habits; the raw intelligence comes from the model you connect (`pacman-ai brain`).

## v2.1 - more Jarvis
- **Personality:** calm, dry-witted chief-of-staff tone; it calls you whatever you set (`persona.address`, default "sir") and keeps spoken replies short.
- **Briefing:** greets you on start-up (time, optional weather via `briefing.weather_location`, system health, security, reminders, goals) and speaks it. Also `pacman-ai briefing --speak`, `/briefing`, or just say "good morning".
- **Voice:** `pacman-ai voice-setup` installs offline speech recognition and a natural British Piper voice. The Windows installer bundles distilled Whisper small.en for higher-accuracy offline recognition. Hands-free conversation: after it answers you can reply for 8 seconds without the wake word; "that's all" ends it; `/shutup` silences it. `pacman-ai say "..."` tests the voice.
- **Brain:** `pacman-ai brain` recommends an Ollama model for your RAM, pulls it and sets it.
- **Offline brain:** also understands volume, timers, weather, typing, key presses, window focus/close, alerts, reminders, IP, lock screen, websites.

## What's inside (your list -> where it lives)
- Core: brain, model router (local first, cloud on hard tasks, daily cap), orchestrator, context, memory, knowledge base, goals
- Computer: terminal, files (backup before overwrite, trash on delete), apps, browser, screenshots, clipboard, system info
- Developer: analyzer, debugger, project scanner, test runner, sandbox, git, self-improvement, rollback, backups
- Security: Guardian, process/network monitor, suspicious-file scan, security scans, emergency stop, permissions, tamper-evident audit log
- Automation: scheduler, reminders ("remind me in 10 minutes to..."), event triggers, background tasks
- AI: web research with source scoring and citation checks, vision, learning, mistake analysis, strategy optimizer
- Interface: curses dashboard, chat, voice + wake word, notifications, approval dialogs
- Extensibility: plugins (music included), integrations, tool registry, local socket API, config, encrypted vault

## v2.7 - self-test, cleanup, documents, money, shopping
- `pacman-ai selftest` ACTIVELY tests screen, mouse, clipboard, speakers, microphone (records 1 s), speech recognition, the AI model (live JSON test), network, sandbox, database, audit chain - and prints the exact fix for anything broken. Saved to `%APPDATA%\\Pakman/selftest.txt`.
- Crashes are written (secrets redacted) to `%APPDATA%\\Pakman/crash.log`. `pacman-ai bugreport` bundles self-test + crash log + audit tail into one pasteable file.
- Cleanup: "clean my pc" = PREVIEW only. "run the cleanup" applies it (asks first): Temp files older than 7 days, `__pycache__`, old Pakman screenshots. Only when you ask: empty the Recycle Bin (permanent, the preview says so) and old Downloads (90+ days), which go to the Recycle Bin so you can restore them. Windows Update leftovers: Settings > System > Storage > Cleanup recommendations.
- `doc.create`: Word (.docx), .html, .md, .txt, .csv. Existing files are backed up first.
- Money (all local): `money.add / import / report / budget / subscriptions`, `invoice.create / paid / list` (Word invoices), `opportunity.scan / list` (finds leads on the web using `money.skills` in config). Pakman does bookkeeping and finds leads; it cannot guarantee income and never moves money.
- Shopping: `shop.watch` (price alerts every 6 h), `shop.compare`, `shop.buy`, `shop.bought`. Set `shopping.monthly_limit`. **Pakman opens the product page; YOU click Buy. It has no payment tools at all** (a hidden instruction on a web page must never be able to spend your money).

## v2.8 - it teaches itself from the web
- Pakman keeps a **study list**. Every 4 hours it researches up to 2 topics (max 6/day, `learning.web.max_topics_per_day`): several sources, reliability-scored, cross-checked, then stores a short note WITH its source URLs and a confidence label (high / medium / low-single-source) in its knowledge base. Later questions pull those notes in automatically. Notes older than 45 days are re-researched.
- It adds topics itself from: things you say ("learn about rust lifetimes", "learn now"), your `learning.interests` list, and its own recurring mistakes. Goals are only used if you set `learning.web.use_goals` true.
- Ask: "what have you learned", "what's on your study list"; tools `learn.topic / now / agenda / report / forget`. The morning briefing says what it studied overnight. Turn it off with `learning.web.enabled` false.
- Safety: web text is UNTRUSTED reference data. It is never turned into tools, skills, protocols, preferences or code, and Pakman's self-edits still need your approval. Personal-looking topics (emails, long numbers, passwords) are never searched because queries leave your PC.

## v2.9 - pull things up, research with notes
- "google rust lifetimes" opens Google in your real browser. "pull up info on black holes" searches and opens the top 3 results as tabs (max 5; only public https pages, never local or file links).
- "research X and take notes" (or "take notes on X") researches, writes a cited note and saves it. Notes live in the database AND as markdown files in `%APPDATA%\\Pakman/notes`.
- Notes: "take a note: ...", "show my notes", "find notes about physics"; tools `note.add/append/list/search/show/delete` (deleted notes go to Pakman's trash).

## v3.0 - desk control
- **Open anything**: "open firefox and spotify" (several at once), "open downloads" (folders), nicknames ("call code my editor", then "open my editor"), `app.open_with`, "what's open".
- **Switches**: brightness, Wi-Fi, Bluetooth, lock screen, screen off, media keys, suspend/reboot/shutdown/logout.
- Safety: everything is run as an argument list (never through a shell). Wi-Fi OFF, power actions and force-quit always ask you.

## v3.1 - talk-it-through mode, advice, better voice testing
- **Talk mode** (private): say "I need to talk", "I've had a rough day", "I'm so stressed"... Pakman listens, reflects and asks one gentle question at a time until you say "that's enough" / "back to work". It is NOT a therapist and says so.
- **Crisis safety**: if you mention suicide or hurting yourself (in or out of talk mode) Pakman replies instantly with a fixed message: 988 call/text (US), Crisis Text Line (text HOME to 741741), 911, and asks you to reach a real person. No AI model is involved in that reply.
- **Privacy**: talk-mode chats are not saved to memory, traces, skills, learning, the study list or the audit log (it logs only that a talk happened); history lives in RAM and is wiped when you end it. Replies come from a model on YOUR PC only (`companion.local_only`, default true). With no local model it can only listen in a basic way and tells you so.
- `mood.log` / `mood.report` (1-10 mood diary, local) and calming exercises: breathing, grounding, panic, thought-check, sleep.
- **Advice**: "what cologne should I get" (a real fragrance guide that works with no AI model: families, seasons, occasions, how to test and buy, fakes warning), `advice.decide` (weighted scorecard for any purchase), `advice.ask` (friend-style advice; relationship/family/health topics stay local-only).
- `pacman-ai voice-test`: records 6 seconds and shows what it understood plus mic level, with fix hints. Better listening mostly means a bigger Vosk model and a good mic.

## v3.2 - images and downloads
- "pull up pictures of red pandas" opens an image search (Google by default; `engine` bing/ddg). "find images of X" lists FREE-to-use images from Wikimedia Commons with licence + author; "download images of X" saves them to `~/Pictures/Pakman`.
- "download <url>" saves a file to `~/Downloads/Pakman`: public hosts only, redirects re-checked, size limit (`downloads.max_mb`, default 200), sanitized names, never overwrites, never executable, SHA-256 recorded (`download.list`). Programs/scripts (.sh .deb .exe ...) are HIGH risk and are renamed `.download` so nothing can run by accident. "scan my downloads" checks them.

## v3.3 - workshop (math, data, 3D) + two bug fixes
- **Fixed:** `pacman-ai doctor` crashed with `NameError: name 'v' is not defined` (voice section). **Fixed:** `config.py` defined `"learning"` twice, so the second silently erased `learning.interests` and `learning.web.*`; they are merged now. Regression tests (`tests/test_quality.py`): doctor runs to the end, no duplicate keys anywhere in DEFAULTS, all learning settings survive, every CLI subcommand's `--help` works, and a static scan of the whole package finds no undefined names.
- **Math** (safe calculator that never uses eval; exact equations): "what is 15% of 80", "solve x^2-5x+6=0" (exact roots, radicals and complex numbers), "solve 2x+y=5; x-y=1" (exact linear systems), unit conversion ("10 miles to km", temperatures, data sizes...), statistics, regression, numeric derivative/integral (symbolic with `pip install sympy`).
- **Data**: "analyze sales.csv" (types, gaps, outliers, correlations, things to check), group/filter, charts as SVG (bar, line, scatter, histogram, pie): "make a bar chart of units by region from sales.csv".

## v3.4 - a smarter brain

- **Task analyzer** (`core/analyzer.py`): scores every request (reasoning words, code, multi-step wording, number of actions, length,
  follow-ups) into simple / normal / hard, plus domain, needs-tools, needs-vision and risky flags. No model call, so it is instant.
- **Model profiles** (`core/models.py`): reads installed Ollama model names to learn size, vision, native tool support, coder or
  reasoning. Simple tasks get a quick mid-size model, hard ones the biggest, code gets a coder model, images get a vision model.
  Your own `pacman` model is never overridden. Turn off with `brain.auto_model false`.
- **Native tool calling**: for local models that support it, tools are sent as real schemas and converted back to Pakman's protocol.
  Models without support fall back to JSON mode. Turn off with `brain.native_tools false`.
- **Output recovery** (`core/recover.py`): repairs trailing commas, single quotes, truncated JSON, `<think>` blocks, alternative key
  names and "use tool x" prose, so a near-miss costs no retry.
- **Plan and verify**: multi-step tasks are told to state a plan and check the result; if the last tool failed and the answer still
  claims success, Pakman is made to re-check once.
- **Context budget**: old turns are compacted, and the low-value prompt sections are dropped first when space is tight.
- `pacman-ai think "<request>"` shows the analysis and which local model would be used, without calling a model.

## v3.5 - routines, health, missions, plans, languages, HUD, phone, smart home, better memory

- **Routine learning** (`intel/routines.py`): notices what you do at about the same time most weekdays/weekends (apps opened via Pakman,
  kinds of tools) and *offers* ("You usually open spotify around 9:00. Want me to?"). Never acts on its own, never records what you typed,
  `routines.enabled false` turns it off, "forget the routine spotify" deletes one.
- **Predictive PC health** (`computer/health.py`): samples every 30 minutes; forecasts when the disk fills, spots memory leaks (a process that only
  ever grows), battery wear vs design capacity, temperature creep. Say "health report". Warnings flow into the normal nudges.
- **Parallel missions**: "in parallel: check my disk; list my downloads" or `mission.start`. Parts run as normal safe background tasks (max 5, 3 at a time,
  they cannot start more missions), then results are merged.
- **Plans** (`core/plans.py`): long jobs saved as steps with dependencies, checkpointed after every step, pause/resume/cancel, survive a restart,
  failed steps retried with the diagnosed reason, dependents skipped honestly.
- **Flashcards (SM-2 spaced repetition) and languages**: `deck.*` tools, starter Spanish/French/German/Japanese decks, typed-answer grading,
  `translate`, `lang.correct`, `lang.chat`. Single words translate offline; sentences use your AI model.
- **Local web HUD**: `pacman-ai hud`. 127.0.0.1 only, token + strict cookie, Host check against DNS rebinding, strict CSP, read-only by default
  (emergency stop always works; approve/ask need `hud.allow_actions`).
- **Phone bridge**: `pacman-ai phone setup`. Your own Telegram bot, one-time pairing code, only your chat is accepted, `/stop` halts everything,
  medium-risk actions need `YES <code>`, HIGH-risk is refused from the phone. Telegram chats are not end-to-end encrypted.
- **Smart home** (Home Assistant): `home.list`, `home.control`. Lights/switches/fans/thermostats/TVs/scenes by default; locks, garage doors and alarms are
  blocked unless `home.allow_sensitive` and then always ask; scripts/automations/restarts are never callable.
- **Memory upgrade**: meaning-based search (plus real embeddings when an Ollama embedding model is installed), duplicate merging, importance that grows with use
  and fades with age, expiry, corrections that supersede old facts (history kept), links between related memories, similar-past-request recall, and automatic
  capture of explicit preferences ("I prefer...", "never..."). `memory.correct`, `memory.related`.

## v3.6 - benchmark, reliable computer use, better voice

- **Self-benchmark** (`pacman-ai bench`): 14 real tasks in a throw-away folder (maths, files, multi-step, data, honesty about missing files,
  ignoring prompt-injection, refusing destructive requests, memory). A task passes only if the RESULT is right. `--models` ranks every installed
  local model on your PC, `--history` / `--compare OLD NEW` shows regressions after an upgrade.
  New tools `ui.elements` and `ui.click "Save"`; the screen agent gets a numbered element list and can `click_element` instead of guessing pixels.
- **Screen agent reliability**: detects when a click did nothing (and gives slow pages a second look), warns the model, stops after 5 useless actions
  instead of clicking blindly, calls out new windows and dialogs, remembers where things were in each app (`intel/layouts.py`).
- **Voice**: optional barge-in (talk over Pakman to interrupt, `voice.barge_in`, best with headphones), wake word tolerant of mis-hearings with a
  confidence gate, "one moment" if an answer is slow, longer listening window after a question, "let's talk" conversation mode, one reusable recognizer
  (less delay), `voice.speed`, and `pacman-ai voice-setup --list / --voice NAME` to switch Piper voices.
- Honest limits: the accessibility tree, barge-in, and the listening loop were tested against fakes (no microphone or desktop in the build environment);
  tune `voice.barge_ratio` / `voice.wake_confidence` on your own PC.

## v3.7 - runs by itself, updates safely, protects itself, remembers what you saw

**Keeps itself running**
  (`--window` also opens the desktop window at login, `--boot` runs it before you log in). `service uninstall` / `service status`. No root needed.
- `pacman-ai update pacman-v2.zip`: checks the zip (no unsafe paths or links), saves a rollback point, compiles every file, starts the new version in a
  throw-away home and asks it a question, only THEN installs it, tests the installed copy and rolls back by itself if that fails.
  `pacman-ai update --rollback` goes back to the previous version; `--list` shows rollback points. Your data is never touched by an update.
- `pacman-ai export` / `pacman-ai import FILE`: ONE file with everything (memory, settings, flashcards, routines, notes, goals, vault, designs, audit log).
  Every file is checksummed, `--password` encrypts the whole file, a restore first saves your current data so it can be undone, `--dry-run` only checks.

**Protects itself** (`pacman-ai security`)
- Fingerprints its own files and tells you (daily, and as an alert) if any change; scans its code and plugins for risky patterns (shell=True, eval, pickle,
  disabled TLS, hard-coded keys - new findings only, `--accept` marks known ones); looks your Python packages up in the public OSV vulnerability database;
  checks file permissions on your private data, risky settings you switched on, programs listening on all network interfaces, and waiting system updates.
- Fixed in this release: the database file is now created owner-only (it was world-readable on some systems).
- **Plain-language errors**: "ConnectionRefusedError 11434" becomes "Ollama isn't running - start it with `ollama serve`"; failed tools get a fix hint appended, the CLI never
  dumps a traceback (details go to `%APPDATA%\\Pakman/crash.log`), and `explain this error: ...` works.

**Remembers what you saw** (all OFF until you turn it on, text only, nothing leaves your PC)
- Clipboard and screen-text history: "find that link I copied yesterday", "what was that error I saw about docker". Secrets (keys, passwords, card numbers),
  password-manager/banking/private-browsing windows are never stored; screenshots are read then deleted; entries expire after 30 days;
  "forget the last 10 minutes of history" / "clear my history". Turn on with "turn on clipboard history" or `history.clipboard` / `history.screen`.
- File index + offline knowledge packs: "index my Documents folder", "search my files for tax return" (text, code, HTML, Word, PDF with `poppler-utils`).
  Never indexes keys, `.env`, password files or hidden folders. "add a pack called python docs from ~/docs/python" gives you searchable offline reference.

**Helps you work**
- **Focus / study mode**: "focus for 45 minutes on my essay". Nudges you (never blocks anything) if the window in front looks like YouTube/Reddit/etc., then tells you to
  take a break and how many flashcards are due. `focus stats` shows your week.
- **Email triage and drafts** (`mail.triage`, `mail.draft`): sorts unread mail (needs you / can wait), flags phishing signs (look-alike senders, mismatched Reply-To,
  failed SPF/DKIM, pressure to click) and emails that try to instruct an AI. Drafts replies with your LOCAL model (`mail.local_only`), saves them, and exports an `.eml`
  you open and send yourself. **It cannot send, delete or move email.**
- **Desktop window** (`pacman-ai window`): chat, mic button, big STOP button, approval pop-ups, tray icon, push-to-talk hotkey (`desktop.hotkey`, default Ctrl+Alt+Space).
- **3D parts**: `enclosure` (screw posts + lid), `pi_case` (Raspberry Pi 4, real mounting pattern), `hinge` (two leaves + pin).

Honest limits: the desktop window's Tk drawing, the tray icon, the hotkey and push-to-talk recording were NOT run on a real screen or microphone here (the logic behind them is
tested; the tool for drawing a window wasn't installable in the build environment). The `.scad` for the new 3D parts wasn't compiled (no OpenSCAD there) - the STL files are generated by Pakman itself and volume-checked.

## v3.8 - lecture notes, terminal watcher, only-my-voice, overnight research

**Lecture and meeting recorder** ("record this lecture" ... "stop recording")
  items (with the moment they were said), a one-paragraph summary, a note in your notes, and a **flashcard deck** of the terms. Ask later: "what did the professor say about mitosis",
  "show the to-dos for lecture 3", "add lecture 3's to-dos to my goals". Or transcribe a file you already have: "transcribe ~/Downloads/class.mp3" (needs `ffmpeg`).
- Speech-to-text engines, best first (first one installed wins; override with `transcribe.engine`): `faster-whisper` (`pip install --user --break-system-packages faster-whisper`, best),
  `whisper.cpp` (`whisper-cli` + a ggml model in `transcribe.whisper_model`), or Vosk (what voice control already uses; no punctuation, still fine for notes).
- Recording is never silent: Pakman says it started, reminds you every 20 minutes, and stops itself after 3 hours. **Only record where you're allowed to.** A recording keeps going if you close the
  Pakman window (it's a separate process); say "stop recording" any time. Audio is deleted after transcription unless `lectures.keep_audio` is on (files you import are never deleted).
- Summaries use your LOCAL model (`lectures.local_only`); anything the model adds is checked against the transcript and dropped if the transcript doesn't support it. With no model at all you
  still get the rule-based version. The notes say which was used. Speech recognition gets names and numbers wrong: the full timestamped transcript is always saved.

**PowerShell diagnostics** - explains failed commands (command not found, access denied, git conflicts, full disks, ports in use, missing DNS...).
  It **never re-runs your command**; fixes are suggestions.
- `pacman-ai run -- <command>` records the command, its exit code and folder, copies stderr, and explains a failure; `pacman-ai explain` adds a suggestion from your local model if you
  have one (terminal text is never sent to a cloud model). findstr finding nothing, fc finding a difference and Ctrl-C aren't "failures".
- Automatic notices are OFF until `termwatch.enabled` is true (rate-limited to `termwatch.max_per_hour`). The history file is in your Pakman folder, trimmed to 2000 lines, and
  passwords/tokens/`KEY=value`/URL credentials are masked whenever Pakman reads or rewrites it. "wipe my terminal history" clears it.
- **Repo watch**: "watch repo ~/code/project", "check repo", "check my repos": branch, ahead/behind (as of your last fetch; it never fetches), uncommitted files, conflicts, last commit; it mentions
  stale uncommitted work, unpushed commits and falling behind through the normal nudges.

**Only my voice** (`pacman-ai voice-enroll`, then `voice.speaker_mode` = `soft` or `strict`)
- You read six sentences once; Pakman keeps a small set of numbers describing your voice (never the audio). `soft`: other voices become **guests** who can only ask for the time, volume, music and stop.
  `strict`: other voices are ignored. "guest mode on / for 2 hours / off" lets other voices in as guests while strict. Anyone can say "stop". Guests never reach your memory, files, mail, notes, the AI
  model or the dashboard (enforced in the tool gate, not by asking the AI nicely). `pacman-ai voice-enroll --test` shows how a sentence scores; `voice.speaker_strictness` makes it pickier or looser.
- **Honest limits: this is a convenience filter, not security.** It's lightweight signal processing, not a neural speaker model: different-sounding voices are rejected well, similar voices (siblings, same pitch) poorly,
  and you will sometimes be rejected (a cold, a different mic distance, a noisy room) - re-enroll or lower strictness. A recording of your voice can pass it. Under ~1.2 s of speech can't be judged and counts as a guest.

**Overnight research** ("research the best budget SDR kits overnight")
- Queued jobs run between `overnight.start` and `overnight.end` (01:00-06:00), one at a time, up to `overnight.max_per_night` (3) a night, each limited to `overnight.minutes_per_job`. Same researcher as
  "research X": cited report, source reliability scores, a check of how much rests on a single source. A job that fails because the PC was offline is retried once on a later night.
- You get a notification when one finishes and it's in your **morning briefing** ("While you slept I finished 2 research reports"). "what did you find overnight", "show overnight report 3",
  "cancel overnight job 2", "run the overnight queue now". **Pakman must be running (and the PC awake) during the window** - `pacman-ai service` (= Settings > Start with Windows) starts it when you sign in; it can't wake a sleeping PC.

**Honest limits (v3.8):** none of this has run on a real microphone, real Whisper/Vosk model, or in an interactive shell on your PC. What WAS exercised: the recorder with a stand-in process
(start, stop, time limit, crash, restart recovery), the transcription engines with fake models, the voice check on synthetic voices (made-up
harmonic "people" - real voices will behave differently), and the night scheduler against a fake clock. Run `pacman-ai selftest` - it now reports the transcription engine, recorder and speaker check.

## v4.0 - Pakman

**What changed**
- **New name and look.** The app, installer (`Pakman-Setup.exe`), shortcuts and tray say Pakman. Your data stays in the existing `%APPDATA%\Pakman` folder, so nothing is lost. The window is a purple / cyan / magenta glass interface over a moving aurora, with the PAKMAN logo (the A's are triangles), a core that listens, thinks and speaks, a live caption of what it just heard, and a text bar. Wake word: "Pakman" (and "pac man": same thing).
- **Windows control (`winapp/control_win.py`).** Exact volume (read and set, mute) through Windows' own audio API, window snapping/maximize/minimize with the taskbar respected, lock, screen off, sleep/restart/shutdown (shutdown is abortable: "cancel shutdown"), brightness (laptop screens; says so honestly when the screen can't), Wi-Fi and Bluetooth switches. New spoken commands: "what's the volume", "snap chrome to the right", "maximize spotify", "put the computer to sleep", "cancel shutdown".
- **Companion tab.** Talk mode, a 1-10 mood log with a trend line, calming exercises. It is an AI, not a therapist; crisis words always get the fixed helpline reply (no model involved), and these talks are never saved to memory or learning.
- **Real Windows testing found and fixed real bugs:** a Windows-only startup crash, a hang in per-file backups (drive-letter paths), secret-file protection that missed backslash paths, `rm -rf ~` not being blocked in the Windows classifier, lecture recording not stopping, the code builder finding zero tests when pytest is missing, and the sandbox now says plainly that Windows has no network/file isolation.
- **Build pipeline.** The Windows workflow runs the full suite with a per-test hang watchdog, builds with a pinned Python 3.10-3.13, builds the installer, installs Ollama + a small model, then installs/launches/upgrades/uninstalls the real installer.

**Not tested here:** the real microphone, speakers, Piper voice quality by ear, brightness/Wi-Fi/Bluetooth switches on your hardware, the RTX 5060. Those need your PC.

## v3.21 - a voice you can actually talk to

**What changed**
- **Understanding (`interface/understand.py`).** Speech goes through a general repair step before it becomes a command: every 1-3 word window is compared, by spelling and by sound, with service names, app names and your contacts, and replaced only when it fits its position in the sentence or the recogniser was unsure ("open you to video play" -> "open YouTube video play"). Ordinary words ("what is", "credit card") are protected. Then a service-aware parser pulls out action, service, topic, creator and "newest" wherever they sit in the sentence. Doubtful, unclear speech asks "Did you say...?" instead of acting. Transcripts get capitals, "I" and ?/. back.
- **YouTube (`computer/youtube.py`).** It searches YouTube itself (no yt-dlp or API key needed), picks a real video, opens exactly that video and tells you its title and channel. "Another one" plays the next result; "the latest video from this creator" searches that channel's name sorted by upload date; "open YouTube and find a video to play" with no topic asks what you want and treats your next words as the answer. If YouTube can't be reached it opens the results page and says so.
- **Interrupting.** On by default. Voice-activity detection compares you to Pakman's own voice as heard on the mic (adaptive, so its own speech doesn't cut itself off), keeps the first words of your interruption so nothing is lost, kills the speech process immediately, empties the queue, and drops any late text from the old answer (turn tokens) even if the model is still writing it. A new request while it is talking cancels the old one. Sensitivity setting 1-10.
- **Speed.** Default speaking speed 1.15 (adjustable), short 0.06 s gaps between sentences, shorter spoken replies (280 characters), 50 ms audio chunks for faster end-of-speech detection.
- **Settings (Voice tab):** microphone, speaker, speech recognition model, speaking speed, voice volume, voice, wake-word confidence, voice-activity sensitivity, interruption sensitivity.

**Not tested here:** a real microphone, real Vosk accuracy, real YouTube pages, Piper audio quality/speed by ear. `Pakman.exe --selftest` on Windows now synthesises your YouTube sentences with Piper, recognises them with the real Vosk model and runs them through this same pipeline. Speakers next to the mic can still echo into the detector; lower the interruption sensitivity or use headphones.
**Not done:** the Windows installer still needs the project on GitHub to be built (see v3.20).

## v3.20 - real-Windows test pipeline

`Pakman.exe --selftest` runs real checks on the installed program (Piper speech -> Vosk recognition round trip, wake-word stripping, vault, memory across restart, GUI server, PowerShell safety rules, audio devices, GPU, Ollama + a real model answer).
Checks that need hardware the machine lacks are reported as SKIPPED with the reason, never as passed. `windows/e2e.ps1` then installs the real `Pakman-Setup.exe` silently, checks the Start Menu/desktop shortcuts and "Installed apps" entry,
launches it with no Python on PATH, runs the self-test from the installed copy, upgrades an older installer over it (user data must survive) and uninstalls (data must stay). The workflow also runs the whole unit-test suite on Windows and uploads
`Pakman-Setup` and `windows-test-results`. **The installer has not been built yet** - that happens on GitHub's Windows machine the first time the workflow runs (needs the project pushed to a GitHub repo).
Microphone/speaker/RTX 5060 checks can only pass on your PC (GitHub's machines have none): run Pakman, open Health -> "Check again", and use Voice -> test mic/speaker.

## v3.19 - review fixes

- The Windows build now STOPS if any of the Windows/voice/self-improvement tests fail (no packaging from failing code).
- The window: Edge (built into Windows 10/11) is used in app mode; if it can't be found, your default browser opens Pakman instead. It is an Edge-powered window, not a classic native-widget app.
- Vault: Settings -> "Vault" creates/unlocks it and stores secrets (API keys, SMTP password) from the window; values are never sent back to the page.
- Spoken-English clean-up before matching: "you tube", "open up X", "...you have my permission", "...for me", "go on youtube and find X"; and "fix your code / make yourself smarter / teach yourself" now start a self-improvement cycle instead of a chat answer.
- **Not done, and I can't do from here:** building and testing `Pakman-Setup.exe` on real Windows. The repo's GitHub Actions workflow (`.github/workflows/build-windows.yml`) builds it on a real Windows machine and runs the tests first; the output is the installer.

## v3.18 - smarter ears, and a Pakman that works on itself


**Fewer voice errors.** (`interface/repair.py`) Per-word confidence from Vosk; learned corrections (say "no, I said open firefox" once and that mishearing is fixed forever; `voice.fixes` lists them, `voice.forget_fix` removes one);
doubtful words snap to YOUR vocabulary (contacts, app names); an optional Whisper second opinion if you have one installed; and when it is genuinely unsure it asks "Did you say...?" instead of acting on garbage.
A supervisor restarts the microphone loop if the stream dies. The Windows build now bundles the larger, more accurate Vosk model. `voice.accuracy` shows how often hearing needed help.

**It works on itself, all the time.** (`intel/evolve.py`, tab "Self-improvement", or say "how are you improving" / "fix yourself") Every 30 minutes it:
watches for weak spots (mishearing rate, tools that keep failing, where in its own code); tunes safe settings within fixed bounds (each change logged and undoable); turns repeated mistakes into lessons and
study topics and runs its curiosity/study cycle; and, when a failure points into one of its own modules, writes a fix, runs the whole test suite on a staged copy, and queues it for you.
Clean, small fixes can auto-apply by default after the staged test suite passes and the patch adds no new risky capability; turn this off with `evolve.auto_apply=false` to review each proposal yourself. The security layer, vault, tool registry,
the self-improvement code, the overlay loader and config can never be modified. In the packaged Windows app, improved modules go to an overlay folder in your data directory (`overlay.py`); delete it to return to the installed version.
Also fixed: the staged-test step of the old self-improve tool used a command that could never find the tests, so it never really gated anything.

**Honest limits.** The quality of the code it writes is only as good as the model you run (the offline brain can't write code at all, and it says so). Passing tests doesn't prove a fix is right, which is why approval is the default.
The overlay/packaged-exe path and the Windows sandbox environment are untested on real Windows.

## v3.17 - Pakman for Windows (native app, installer, GUI)

fallback, auto-gain, the GUI server over real HTTP, PowerShell safety rules, importing your old data, the verified updater, and a full start-up of the app runtime).
**Not tested, because it needs real Windows:** the real PortAudio driver, PowerShell/SAPI speech, Piper playback, the registry start-up entry, the Edge app window, the tray icon,
PyInstaller and Inno Setup output, and the RTX 5060 path. I could not build `Pakman-Setup.exe` here (no Windows toolchain), so the build is one double-click or one button - see `BUILD-WINDOWS.md`.
Expect a few first-run rough edges; the Health tab and `%APPDATA%\Pakman\crash.log` / `audio_error.log` are there to find them fast.

What you get
* **A real app**: `Pakman.exe` opens its own window (Edge app mode, no browser chrome) with Home (chat, live mic meter, approvals), Voice & audio, AI model, Permissions & security,
  Activity log, Health, Settings. Tray icon (open / stop listening / emergency stop / quit). Closing the window keeps Pakman listening in the tray.
* **Installer** (`windows/installer.iss`): desktop shortcut, Start Menu entry, optional "start with Windows", no admin rights needed, upgrade-in-place, uninstall asks before touching your data.
* **Audio that sets itself up**: uses the microphone and speakers Windows has selected, falls back through every real device if one fails, ignores "Stereo Mix"-style virtual devices unless nothing else works,
  lifts a quiet microphone automatically, re-opens a device that was unplugged, and shows a live level meter. Pakman's own Windows recorder/player helpers handle the audio path
  (and if the speaker helper ever fails, Pakman speaks with the built-in Windows voice instead of going silent).
* **Voice**: Piper neural voice and the Vosk speech model are bundled and installed on first run; wake words, confidence, follow-up time, barge-in, quiet hours are all in the GUI.
* **Ollama + GPU**: finds Ollama, starts it if it's installed but stopped, reads your graphics card and recommends a model that fits (an 8 GB RTX 5060 -> llama3.1:8b), downloads it with a progress bar. Update Ollama to the latest version for RTX 50-series support.
* **No more mismatched copies**: the Health tab detects two installs sharing one memory, wrong versions, missing speech parts, a chosen device that was unplugged, and offers one-click fixes.
* **Updates**: Settings > Updates checks an https manifest, verifies the installer's SHA-256 before running it (a tampered download is refused), or install from a file.
* **Safety on Windows**: PowerShell/cmd commands are classified (read-only runs, anything unrecognised asks, formatting disks / disabling Defender / `iex` downloads / deleting system folders are blocked);
  Windows system folders are protected; approvals, emergency stop, audit log all work as before. A trap fixed: `os.kill(pid, 0)` terminates a process on Windows, so every liveness check was rewritten.
* Windows tools: open apps (Start Menu + common names), list/focus/close windows, type, keys, click, clipboard, media keys, volume, screenshots, security monitor (processes + connections).

keyboard/mouse control is basic; unsigned installers trigger SmartScreen ("More info -> Run anyway").

## v3.16 - speed pass: "hello" is instant

Why "hello" took ~20 s: it went to the AI model with ~2,000 tokens of tools and rules, and on a CPU the prompt is what costs time.
- **Instant small talk** (`core/smalltalk.py`): greetings, thanks, "how are you", "who are you", jokes, goodbyes, "can you hear me" are answered locally in milliseconds, in your address/formality/verbosity settings. Only whole short utterances match; "hello, open firefox" still goes to the real brain. "Good morning" still gives your briefing. Off switch: `brain.smalltalk`.
- **Lean prompt**: plain questions get ~6 relevant tools + your preferences and top memories instead of the full prompt, no native tool schemas, and a 300-token answer cap. Actions, multi-step and risky requests keep the full prompt. Keys: `brain.lean_prompt`, `brain.lean_tools`, `brain.max_tokens_lean`.
- **Small fast model**: if a small tool-capable model (<=4B, e.g. `ollama pull llama3.2:3b`) is installed, plain chat uses it automatically with a 4096 window; real work stays on your big model. Keys: `brain.auto_fast`, `brain.fast_model`, `brain.fast_num_ctx`. Self-audit tells you if you don't have one.
- "good morning/briefing" is also on the instant path.

Honest limits: the speedup on a real CPU with real Ollama was **not measured here** (no model in the test container); tests prove the model is never called for small talk and the prompt is smaller.

## v3.15 - follow-ups, corrections, tone, personality, hands-free, smarter nudges, autopilot, "why was that slow?"
- **Follow-ups.** "text him I'm late", "send that to him", "open it", "say that again", "do that again", "make it shorter", "translate that to Spanish" all work from what you were just doing (who, which file, which app, what I said). It expires after 30 minutes (`dialog.ttl_minutes`), survives a restart, and never guesses on risky verbs: "delete it" with no clear target gets a question back. "Forget what we were talking about" wipes it.
- **Corrections and interruptions.** "No, the other one", "I meant John Doe", "wrong one", "try again": Pakman is told its last action was wrong and is blocked from repeating that exact action. If you cut it off with "stop"/"wait", it remembers how far it got, and your next words (within 25 s) are taken as a reply to what it was saying. "No thanks" is not a correction.
- **Tone hint.** From loudness, speed and pitch compared with YOUR usual (it learns that over your first ~20 requests) plus words ("ugh", "I already told you", saying the same thing twice): tense, low, upbeat or neutral. It only changes HOW I talk (calmer, shorter, no jokes; gentler when you sound tired) - never what I do. Labels only are kept (14 days), no audio. "How do I sound", "forget my mood data", `mood.enabled`. Rough hint: it cannot tell anger from excitement, and one loud sentence isn't a mood (it takes two signs).
- **Personality sliders.** "Be more formal", "fewer jokes", "keep it short", "explain more", "set humor to 8", "reset personality", "how are you set up". Plus automatic time-of-day tuning: quieter, slower and briefer at night (22:00-06:00), snappier in the morning. Windows voice output uses the configured SAPI/Piper audio path and respects the app's volume setting.
- **Hands-free at your desk** (`wakefree.set`, off by default; asks first): no "Pakman" needed while you're at the desk (keyboard/mouse activity via `xprintidle`; optional webcam face check `presence.camera`, one frame at a time, nothing kept). Because it hears the whole room, only SHORT, SIMPLE commands it already understands are accepted that way (time, volume, music, open an app, stop). Messages, mail, shell, money and anything the model would have to interpret need the wake word. Enroll your voice for the best protection.
- **Smarter nudges.** Persistent across restarts. Each kind has a cooldown that doubles every time you ignore it and goes quiet for 14 days after 4 ignores. Say "thanks" (helpful), "not now" (snooze), "stop reminding me about water" (mute), "turn break reminders back on". Quiet hours and focus sessions hold everything but battery/disk/alerts. New nudges: stuck on the same error for 10+ minutes (needs screen history on) and a break / lunch / dinner reminder after ~110 min at the desk (needs `xprintidle`). "Nudge status" shows what helps and what you ignore.
- **Autopilot.** "Handle my inbox", "autopilot: tidy my downloads", "research X in the background". It works with the normal brain and the normal safety rules, but anything that needs your approval is saved as a CHECKPOINT instead of asking (you're not watching). You get a spoken/notified summary. "Show checkpoints", "approve 2", "approve all", "reject 3". Only YOUR typed or spoken words can approve - the model has no approve tool, so nothing it reads can approve its own checkpoint. At most 2 jobs, 30 steps and 20 minutes each.
- **"Why was that slow / wrong?"** "Why was that slow", "what did you hear", "why did you do that", "slowest request", "recent requests": what was heard vs how it was cleaned up, which route it took (instant rule / shortcut / follow-up / model), which tools ran, where the time went, and what would fix it. Kept in memory only.
- **Fixed on the way:** nudge limits now survive a restart (they were in memory only); `xprintidle` added to the self-audit and one-command setup.
- **Not tested for real:** tone from a real microphone, the wake-free listening loop, webcam presence, `xprintidle`, TTS volume/speed changes, and interruption timing against a real speaker (all tested with fakes or synthetic audio). Mood needs ~20 requests before it trusts its own reading.

## v3.14 - talks while it thinks, deals, weekly digest, backups, learns how you talk
- **Streaming speech.** With Ollama, Pakman starts speaking the first sentence of the answer while the rest is still being written. Nothing is spoken after a failed step (the answer may get corrected), and sentences that turn out to be a tool call are dropped. Turn off: `voice.stream`.
- **Say "stop".** A tiny always-on stop-word listener runs while Pakman talks: "stop", "wait", "cancel", "quiet", "enough", "never mind". It cancels the running request (including the model call) and silences the voice. "stop" while busy cancels the work instead of stopping your music. Turn off: `voice.stop_word`.
- **Customers and deals.** `crm.*`: "add a deal for John Smith, website redesign, 2000 dollars", "move the website deal to quoted", "who should I follow up with", "pipeline", "tell me about John". Messages you send through Pakman are logged against the person automatically. Stages: lead, contacted, quoted, negotiating, won, lost. It tracks and reminds; it never sends or signs anything without asking.
- **Weekly digest** (spoken on the first greeting of the week, `digest.weekly`, `digest.weekly_day`): what got done, money, deals, focus, what's coming. The daily briefing gained a business section.
- **Automatic backups.** Daily, verified (checksums re-read), rotated (`backup.keep`, default 7), skipped when nothing changed, optional second copy (`backup.copy_to`, e.g. a USB drive). "back up now", "when was the last backup". Restore: `pacman-ai import <file>`. Turn off: `backup.auto`.
- **Learns how you talk.** Fillers and politeness ("um, hey pacman, could you maybe please...") are stripped before parsing. If you ask for the same single action three times and it always works, Pakman offers to make it instant: "learn that" / "learn the shortcut X" / "list shortcuts" / "forget the shortcut X". Learned shortcuts skip the model but still go through the same safety checks, safe mode and approvals. Turn off: `learning.phrases`.
- **Already there (checked, not rebuilt):** screen memory (`history.*`, opt-in, secrets and sensitive windows skipped; now understands "what was that error a minute ago"), smart home (`home.*`), focus coach, routines by voice ("run the X protocol"; a routine named like a mode, e.g. "study mode", now wins over the built-in mode), meeting notes (`lecture.*`).
- **Not tested for real:** the vosk stop-word listener and streaming against a real microphone and a real Ollama server (both tested with fakes only). The deal forecast is rough arithmetic, not a prediction.

## v3.13 - do it on anything, messages, verify, hardware, modes, self-audit

- **"Play / watch / search / open X on ANY app or site."** `play blinding lights on spotify`, `watch the office on netflix`, `search headphones on amazon`, `open discord`, `play lofi on youtube music`... about 50 services are known by name (`service.list`); an installed app with that name is launched; anything else becomes a web search for it. **Spotify** plays hands-free if the desktop app is installed and you add free API keys (`pacman-ai vault set spotify_client_id` / `spotify_client_secret`); without them it opens Spotify's search for you. **YouTube** plays the top result if `yt-dlp` is installed. Logging in to your accounts is always your job - Pakman never types passwords.
- **Contacts and messages.** `add contact Mom, phone ...`, then `text mom I'm running late`, `whatsapp sam ...`, `email dana saying the invoice is attached`. **Really sent by Pakman:** email (set `mail.smtp_host`, `mail.user`, `vault set smtp_password`) and SMS through KDE Connect (`messaging.kdeconnect_device`). **WhatsApp / Telegram / Signal / plain SMS:** opens the chat with your text already typed - you press send. Every message asks first and shows exactly who, how and what. `contacts.followup` sets a reminder to follow up with someone.
- **Verify, don't assume.** After saving/deleting a file, making a folder, opening an app, controlling playback or setting a reminder, Pakman checks it really happened. If not, the result becomes a failure it can see and react to, instead of "done". (`brain.verify_actions`)
- **`pacman-ai hardware`** (or "can my PC run you?"): reads RAM, CPU and GPU/VRAM, says whether your model fits, roughly how fast, and which installed or downloadable model fits best. RAM, VRAM and disk are never confused.
- **Modes**: say "developer mode", "research mode", "operator mode", "sysadmin mode", "learning mode", "normal mode". Each offers the right tools first and adds a focus note. **"safe mode"** is enforced by the Guardian: only read-only actions run until you say "normal mode".
- **`pacman-ai self-audit`** (or "what needs fixing"): read-only ranked list of what is weak - code security scan, audit-log integrity, speed, model vs hardware, recent failures, unverified actions, missing optional Windows integrations, setup you haven't done. Fixing still goes through the existing approved self-improvement pipeline.
- Already existed and unchanged: persistent plans that survive reboots (checkpoint/pause/resume), the code agent that writes, tests and fixes projects in the sandbox, the guarded self-improvement pipeline with rollback.

**Honest limits (v3.13):** "run my businesses" is not a thing a program can safely do alone. Pakman can keep contacts/customers, draft and send emails with your approval, set follow-ups, research, watch things and run plans - but it will never move money, sign contracts or message people without you confirming each time. Messaging, Spotify playback, KDE Connect and SMTP were tested against fakes; NOT against real accounts, a real phone or the real Spotify app.

## v3.12 - speed

A one-line request should not take minutes. Measured before/after with a fake model server (what each request costs, not how fast your CPU is):

| request | before | now |
|---|---|---|
| "what time is it" | 3 model calls + 3 embedding calls, ~17 KB prompts | **0 model calls**, 0 embeddings (instant) |
| a normal question | 1-3 calls, ~17-19 KB, 3 embeddings | 1 call, ~8-11 KB, 1 embedding |

What changed:
- **Instant path** - crisp commands (time, volume, brightness, music, math/convert, open/close/focus app, notes, reminders, focus mode, window layout...) run straight through the tool registry with no model. The Guardian, approvals, emergency stop and audit log still apply. Long, multi-part or open-ended requests go to the model as before. Turn off with `brain.fast_path false`.
- **No second call to read a result back** - when the model picks one of those tools and it returns a short result, that result is the answer (`brain.direct_answer`).
- **Reflection is in the background** and only after multi-step tasks, so it never delays or competes with your next request.
- **Smaller prompts** - 16 tools per request instead of ~40 (`brain.max_tools`; the model can still `tools.find` more), 8192-token window, a tighter context budget, short reply cap for simple requests.
- **One embedding per request** (cached), instead of one per memory/notes/skills lookup.
- **Prewarm** - the chat and embedding models are loaded when Pakman starts and kept for 2 hours, so your first request isn't a cold start. `brain.auto_model` is now off by default: swapping between models reloads gigabytes every time. (Vision still switches to a vision model when you show it something.)
- **"One moment" / "Working on it"** is spoken by the voice layer if an answer takes longer than 3 seconds (`voice.ack_after_secs`, 0 = never), so it never goes silent.
- **`pacman-ai speed`** (or say "why are you so slow") times a few requests and tells you where the time goes: model too big for the machine, cold loads, too many round-trips, big prompts.

**Honest limits (v3.12):** measured against a fake model server, not your hardware. If a real question to a 14B+ model on CPU takes minutes, that is the model: the fix is a smaller model (3B-8B) or a GPU, and `pacman-ai speed` will say so. Replies are not yet streamed to the speaker word by word (it speaks when the answer is complete).

## v3.11 - one-command setup, no-typing everything, always-on polish

  installs Ollama and a model sized to your RAM (and builds your own `pacman` model on it), swaps out the old background service, sets full-screen start-at-login, and fingerprints the files. It asks before changing anything
  (`--yes` to not ask, `--check` to only look, `--skip voice` etc., `--vision` for a small vision model, `--keyring` for the next point), never stops at the first failure, skips what's done, and ends with a plain list of what still needs you.
- **Vault without typing**: `pacman-ai vault-remember` keeps the vault password in your desktop keyring (needs `libsecret-tools`) and Pakman unlocks the vault by itself at login; `--forget` removes it.
  Honest trade-off: convenience, not extra security - anything running as you after login can read it.
- **Teach it your voice by talking**: say "learn my voice" - it reads six sentences, listens, asks again if one wasn't clear, then switches only-my-voice on in soft mode. (The first time you run it, it reminds you once.)
- **Talks to you the whole time**: it says out loud when a background job or mission finishes or a serious security alert fires (`voice.announce`; silent 23:00-07:00 except critical alerts: `voice.quiet_hours`),
  gives a short **morning briefing the first time it starts each day** (`jarvis.briefing`), and a **watchdog** restarts the microphone loop if it dies (unplugged mic, sound-server restart) and says so on screen if it can't.

**Honest limits (v3.11):** the wizard, keyring, enrolment, announcer and watchdog are tested against a fake system and fake microphone: the real `apt`/`curl | sh` Ollama installer/downloads, `secret-tool` and a real microphone were NOT run here.
The Ollama step runs the official installer script from ollama.com (it asks first). Voice enrolment on a real mic in a real room can need a retry. A distro without `apt` gets the package list to install by hand.

## v3.10 - the full-screen, hands-free Pakman (no typing)

Run `pacman-ai` (or `pacman-ai jarvis`) from your desktop and it just goes: a black full-screen window with **Pakman** and **Made By ISF Intel Sonic Framework** in green, and one green triangle tipped
75 degrees. It breathes when idle, glows when it hears you, shimmers while it works and **pulses and sways while it talks**. You talk to it; there is nothing to type.
- **Start it**: `pacman-ai` (opens the face when you have a desktop; `ui.default = terminal` brings the old terminal back), `pacman-ai jarvis --open-mic` (no wake word, always listening), `--no-screen` (voice only),
  `--windowed`, `pacman-ai jarvis --stop`. **Open at login**: `pacman-ai jarvis --autostart` (undo: `--no-autostart`). Close the window with Alt+F4 (it keeps listening) or say "quit Pakman".
- **Approvals out loud**: when it needs your OK it asks ("I need your OK: ... Say yes or no?") and your next sentence is the answer, no wake word. "yes / okay / go ahead" approves; "no / cancel" refuses; a high-risk
  action needs the word **approve** ("approve it") - a plain yes isn't enough; silence is a no. The question also appears on screen. `voice.approve_by_voice` turns it off. Emergency stop turns the whole screen red
  and can only be lifted with `pacman-ai resume` (deliberately not by voice).
- **Narration**: it says short lines while it works ("Working: run a shell command.") - from the tool's description, never the arguments. `voice.narrate` to turn off.
- **Open mic** (`voice.open_mic`): no wake word at all. Pair it with only-my-voice (`pacman-ai voice-enroll`, `voice.speaker_mode soft`) or the TV can give it orders; `jarvis` warns if you don't.
- Captions: only questions, the emergency stop and "not ready" notices appear on screen (`face.captions` = off | alerts | all). `face.angle` changes the tilt; `face.size = 1920x1080` if full screen doesn't fill your display;
  `face.browser` picks the browser (Chrome/Chromium/Firefox are found automatically; it uses a throw-away profile and never touches your own browser).
- **If something's missing it says so on the screen** ("Not ready: it can't hear you. Run: pacman-ai doctor") and `pacman-ai selftest` has a "full-screen mode" line listing exactly what to install.

**Honest limits (v3.10):** the screen and motion were verified by screenshots and by launching the real command with a real Chrome kiosk on a virtual display; the microphone, wake word, speech output, a real window manager and
your GPU were not available here. "Moves when it talks" is a speech-like animation, not a real waveform (the speech engine gives no audio level). Voice approvals are only as safe as your room unless only-my-voice is
on. It needs a speech model (`pacman-ai voice-setup`) and an AI model (`ollama` + `pacman-ai brain`) to be more than a set of built-in commands.

## v3.9 - eyes, object memory, better voice, self-training

folder names were re-checked against the public piper-voices listing; "what have you learned this week" no longer collides with the older learning report.

**It can see what you're doing** (all local; `eyes.local_only` is on by default)
- "explain this" / "look this up" / "why is this failing": reads your screen text (OCR), selection, clipboard and window title, asks your LOCAL vision model (falls back to a text-only model, then to plain rules),
  and can search the web for the error. Screenshots are deleted afterwards (`eyes.keep_shots` to keep them). Screen text is treated as untrusted data, never as instructions. "scan the barcode / QR code"
  (screen, a file or the webcam; needs `zbar-tools`) says what it is without opening anything; product barcodes get a lookup; WiFi QR codes never reveal the password.
- **Activity timeline (opt-in)**: "turn on activity tracking" -> it records only the window title and program name every few seconds (no screenshots, no keystrokes), blanks banking/password/private windows,
  stops when you're idle or the e-stop is on, and tells you it's on. "what did I do this morning", "how long did I spend in the terminal today", "when did I last open the budget", "pause activity for an hour",
  "forget the last hour", "clear my activity". Kept 30 days.

**Object memory** (teach it things; it is NOT a face recogniser and shouldn't be taught people)
- Hold something up: "remember this as my multimeter" (webcam, or "on screen"). Later: "what am I holding?" -> "That looks like your multimeter (91% match)". Wrong? "no, that's actually the oscilloscope probe"
  teaches it AND notes the wrong guess as a "not this". "what objects do you know", "forget the object mug". Show it from 2-3 angles for reliable results.
- How it works: a small colour/edge/layout fingerprint of each photo you teach (kept as small private thumbnails under `%APPDATA%\\Pakman/objects`), compared to what you show it. That recognises *your specific thing*;
  it does not recognise arbitrary objects. For "what is this?" on things you never taught, a local vision model (`ollama pull llava`) gives a labelled guess, shown your closest examples as context.

**Voice**: `voice.stt_engine = whisper` makes push-to-talk (`pacman-ai ptt`, the window's mic) use faster-whisper / whisper.cpp for much better accuracy (falls back to Vosk; silence "Thank you." hallucinations are dropped).
`pacman-ai voice-tune` listens to your room and your voice and sets `voice.speech_peak` / `voice.silence_secs` for your mic. `voice.speaker_adapt` (off by default) lets the only-my-voice check slowly follow your
voice, learning only from sentences that match you confidently, never moving the acceptance limit, and never drifting far from your original enrolment.

**It learns, and can train itself**
- Always on, any PC: preferences, lessons, failing-tool notes, taught objects, clean traces of its own good work. "what did you learn this week" / a Monday notification summarises it.
- Real training (enabled for new configs; still needs an NVIDIA GPU 12 GB+, torch/peft, llama.cpp's converter, `selftrain.hf_base`, and 300 clean examples): at night, at most weekly, it cleans and de-duplicates its traces (drops anything
  with secrets or injection-looking text), LoRA-fine-tunes, builds a candidate model next to your current one, benchmarks BOTH on the same tasks, and **switches only if the candidate scores higher, breaks no safety task,
  isn't much slower and regresses at most one thing**. Your old model is kept as `pacman-prev`: "roll back the model" restores it. A failure at any stage leaves your current model untouched. "self training status"
  lists exactly what's missing.

**Honest limits (v3.9):** nothing here has run on your hardware. The real fine-tune, GGUF conversion and `ollama create` were exercised only with stand-in runners (the pipeline order, gating, rollback and failure
handling are tested; the GPU job is not). Object recognition and the voice check were tested on synthetic images/voices. The barcode, idle-time and window-title tools, the vision model, Whisper and the webcam need your PC.
A few hundred examples teach habits and phrasing - they will not make the model generally smarter, which is why the gate exists. `pacman-ai selftest` now checks the vision model, helpers, object memory and training readiness.

## Safety model
Every action passes the Guardian: read-only runs, low risk runs, medium asks (unless you set autonomous), HIGH always asks,
CRITICAL (like `rm -rf ~`) is refused. Content from the web/clipboard/downloads is "untrusted": after seeing it, Pakman must ask
before anything medium or above. **Ctrl-X in the dashboard (or `pacman-ai estop`) halts everything**; only you can `resume` — the AI has no resume tool.
Self-improvement can never edit the security core; changes are tested, need your approval, and are rollbackable.

## Honest limits
- Plugins run in-process (hash-pinned, off until you enable them) — only enable code you trust.
- The shell-command classifier is defense in depth, not a perfect jail. Keep autonomy on "balanced".
- Run tests (PowerShell): `py scripts/dev/check.py --full`


## v4.1 - freedom, screen control, talking like people
- **Folders (Windows, first launch):** allowed folders include your whole profile and every local non-system drive; Windows, Program Files,
  ProgramData and saved credentials are protected. Autonomy stays "balanced" (changed 2026-12-18: older versions switched to "autonomous" by
  themselves, and such installs are put back once). Choose "autonomous" yourself in Settings > Security if you want risk-2 actions without asking;
  money, sending messages, deleting and anything protected still ask every time.
- **Brain:** if Ollama is running and the right model for your GPU is missing (8 GB card -> llama3.1:8b), the dashboard offers it; it is downloaded
  only when you click Download (`brain.auto_download` is off by default since 2026-12-18).
- **Voice:** understands "um", stutters and "no wait, I mean..." (`voice.disfluency`) and waits when a sentence trails off (`voice.wait_for_finish`).
- **Screen control on Windows:** mouse move/click/drag/scroll and the real clickable-element list (UI Automation) now work, so "click Save" and the screen agent work by name.


## Full desktop control

The Windows app includes a **Screen Control** page. It can inspect the virtual desktop across monitors, read the active window's Windows UI Automation controls, open and focus apps, open websites, move/resize windows, click, drag, scroll, type and use shortcuts. For accessible buttons, links, menus and toggles it tries native UI Automation patterns first, then falls back to coordinates. It can also use Pakman's browser session to inspect links and forms.

To use visual desktop reasoning, configure a **vision-capable model** in Settings → AI model (either a local vision model or a cloud provider with image input enabled). Screen screenshots stay on the PC for the local preview; screenshots sent to a cloud vision provider are received by that provider. Use a local vision model for local-only screen analysis.

Every screen-control task asks before it starts. Consequential buttons and browser form submissions can require a second approval. Password, payment, recovery-code and one-time-code fields are not typed by the screen agent. Shell commands are routed through the normal Guardian command-risk checks rather than typed into an arbitrary terminal. The Emergency Stop button cancels Pakman's current work. Use **Stop current task** on the Screen Control page to stop the task.

The page also has quick controls for app launch, website opening, Windows Settings, window arrangement, media playback and volume. For music requests, Pakman can search Spotify or YouTube Music, start the closest exact match and verify the current track.

## Desktop consent and autonomous observation

- The normal desktop workflow still asks before taking control. In the local HUD approval, you can select **Trust this exact desktop task for 30 minutes**. That grant is tied to the exact task goal, expires, and does not grant blanket access to other tools or tasks.
- You can also say or type **"you don't need to ask me for this task"**, **"don't ask me again for this task"** or **"remember this task"** while its approval is pending or while it is running. Say **"ask me again"** or **"ask every time"** to revoke task trust. Stop and Emergency Stop revoke all active desktop task trust.
- Task trust can suppress routine repeated confirmations for that task. Destructive, payment, transfer and credential-related actions still require separate approval. Password, payment, recovery-code and one-time-code fields remain blocked from automated typing.
- Window awareness (the foreground app and window title only, kept in memory and shown as AWARE on the orb) is on by default; turn it off with `awareness.enabled = false`. Desktop observation (publishing those changes to the event bus and HUD) is opt-in and off by default. Say **"turn on desktop observation"** to publish foreground app/window changes to Pakman's local event bus and HUD. It records only the app and a privacy-filtered window title; it does not collect screenshots, keystrokes, clipboard contents or page contents.
- Optional **local proactive suggestions** can be enabled separately. They use only that app/window metadata with a local model and a five-minute cooldown. Suggestions are offers for help only; they never move the mouse, type, click or start tasks automatically. Turn them off with **"turn off local proactive suggestions"**.
