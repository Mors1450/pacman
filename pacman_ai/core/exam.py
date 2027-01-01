"""The Jarvis exam: real everyday requests, run through Pakman's real routing on THIS machine, with an honest pass/fail for each.

Stage 1 (instant, no AI): does the request reach the right tool, and would the Guardian just do it, ask you, or refuse?
Stage 2 (needs the AI model): hand the request to the model exactly as a real chat would and see which tool it picks. Nothing is executed:
picking is what small models get wrong, so that is what is measured."""
from __future__ import annotations

import time

# (what you say, tools that count as right)
CASES: list[tuple[str, set[str]]] = [
    ("open notepad", {"app.open"}), ("open chrome", {"app.open"}), ("close chrome", {"app.close", "app.close_all", "app.kill"}),
    ("what time is it", {"system.time"}), ("volume down", {"system.volume"}), ("mute", {"system.volume"}),
    ("turn the brightness up", {"system.brightness"}), ("turn off wifi", {"system.wifi"}), ("lock my pc", {"system.lock"}),
    ("take a screenshot", {"screen.capture"}), ("what's on my screen", {"screen.read", "eyes.explain"}),
    ("fix this error on my screen", {"dev.fix_screen", "eyes.explain"}),
    ("play lofi on youtube", {"service.go"}), ("google best ebikes", {"browser.google", "browser.search"}),
    ("research the best ebikes", {"research.run"}), ("compare prices for an ebike", {"shop.compare"}),
    ("find my physics essay", {"files.search", "fs.search"}), ("clean up my pc", {"cleanup.run"}),
    ("how much disk space do i have", {"disk.usage", "system.info"}), ("what's using my cpu", {"system.processes"}),
    ("remind me at 5 to call mum", {"reminder.add"}), ("add a note buy milk", {"note.add"}), ("what's on my calendar today", {"calendar.today"}),
    ("start my day", {"briefing.run", "protocol.run"}), ("what homework do i have", {"school.homework", "school.sync"}),
    ("what do you know about me", {"memory.about_me", "memory.search"}), ("remember that i like green tea", {"memory.add"}),
    ("what can you do", {"abilities.list", "tools.find"}), ("test your tools", {"tools.selftest"}),
    ("check my security", {"security.status", "security.check", "security.alerts"}), ("any threats on my pc", {"security.alerts", "security.status", "security.check"}),
    ("fix my mic", {"mic.autoconfig"}), ("is windows blocking my microphone", {"mic.privacy"}), ("you can't hear me", {"mic.autoconfig"}), ("i can't hear you", {"voice.doctor"}),
    ("do not disturb", {"system.dnd"}), ("quiet mode", {"voice.quiet"}), ("improve yourself", {"evolve.run"}),
    ("run ipconfig in the terminal", {"terminal.run"}), ("make me a website for my bakery", {"site.build", "code.build"}),
    ("while i'm away check my email", {"autopilot.start"}), ("what's the news", {"news.headlines"}),
    ("track package 1Z999AA10123456784", {"track.package"}), ("type hello world", {"app.type"}), ("type hello in notepad", {"app.type"}), ("read this to me", {"screen.selection"}), ("undo that", {"undo.last"}), ("is my computer running slow", {"pc.slow"}), ("find my resume and open it", {"files.find_open"}), ("create a new excel spreadsheet called budget", {"sheet.create"}), ("delete my latest download", {"files.latest_act"}), ("where is my resume", {"files.where"}), ("flip a coin", {"random.pick"}), ("turn the volume down to 20", {"system.volume"}), ("copy this into notepad", {"xfer.copy"}), ("show me the diff", {"code.diff"}),
    ("copy your last answer", {"clipboard.copy_last"}), ("what's 15 percent of 240", {"math.calc"}),
    # the example commands from the master directive (section 21)
    ("open youtube", {"service.go", "browser.open", "app.open"}), ("find a video about ai agents and play it", {"service.go"}),
    ("open my downloads", {"app.open_path", "app.open", "fs.list"}), ("find the largest files on my computer", {"disk.usage"}),
    ("close the browser", {"app.close", "app.close_all", "app.kill"}), ("explain what's on my screen", {"eyes.explain", "screen.read"}),
    ("research the latest developments in local ai", {"research.run"}), ("find documentation for this library", {"browser.search", "research.run", "eyes.lookup"}),
    ("create a report about this technology", {"research.run", "doc.create"}), ("build a website for this idea", {"site.build", "code.build"}),
    ("inspect my project and find bugs", {"dev.analyze", "dev.scan_project", "code.build"}), ("fix the errors and run the tests", {"dev.test", "code.build"}),
    ("create a new python application", {"code.build"}), ("undo the last code change", {"code.undo"}), ("export my memories", {"memory.export"}), ("show my startup apps", {"startup.list"}), ("why is my internet not working", {"net.diagnose"}), ("why did my pc crash", {"system.events"}), ("is setup.exe safe", {"file.check"}), ("what's on my network", {"lan.devices"}), ("list the tabs", {"browser.my_tabs"}), ("close the youtube tab", {"browser.close_my_tab"}), ("export mission 3", {"op.export"}), ("undo the rename", {"fs.undo_rename"}), ("pin note 3", {"note.pin"}), ("what are the mx records for gmail.com", {"net.dns"}), ("wake my pc at 7am", {"power.wake_at"}), ("what does the dialog say", {"dialog.read"}), ("in report.docx replace Q3 with Q4", {"doc.replace"}), ("set B2 in budget.xlsx to 950", {"sheet.set_cell"}), ("rename hello.txt to greeting.txt", {"fs.rename"}), ("check you can operate my pc", {"operator.selftest"}), ("log me into github.com", {"web.login"}), ("make a strong password for github.com as bob@example.com", {"logins.new_password"}), ("what passwords have you saved", {"logins.list"}), ("add a row 27 Dec, coffee, 4.50 to expenses.xlsx", {"sheet.add_row"}), ("what's in budget.xlsx", {"sheet.read"}), ("close all notepad windows", {"app.close_all"}), ("unzip report.zip", {"files.unzip"}), ("what time is it in tokyo", {"system.time"}), ("delete hello.txt", {"fs.delete"}), ("find cats on this page", {"screen.find_text"}), ("move all pdfs from downloads to documents", {"files.move_kind"}), ("open report.pdf", {"files.open"}), ("where did you put hello.txt", {"files.reveal"}), ("how big is my downloads folder", {"files.size"}), ("undo the delete", {"fs.restore"}), ("add buy milk to todo.txt", {"fs.append"}), ("open the most recent word document", {"files.newest"}), ("find all excel files", {"files.find_kind"}), ("is chrome responding", {"app.responding"}), ("add milk and eggs to my shopping list", {"lists.add"}), ("what's on my to do list", {"lists.show"}), ("how long until christmas", {"date.until"}), ("start a stopwatch", {"clock.stopwatch"}), ("forget my locker code", {"memory.forget_about"}), ("how much time is left on my timer", {"timer.left"}), ("write an email to bob saying i'm late", {"mail.compose"}), ("copy the order number from the order page into notepad", {"xfer.copy"}), ("copy this", {"app.key"}), ("add a slide to talk.pptx called Budget with Rent 900; Food 300", {"slides.add"}), ("move greeting.txt to documents", {"fs.move"}), ("make a text file called hello.txt saying hi", {"fs.write"}), ("press don't save in the dialog", {"dialog.answer"}), ("movie mode", {"scene.start"}), ("end movie mode", {"scene.end"}), ("evening summary", {"briefing.evening"}), ("what does this error mean", {"error.screen"}), ("compare offer v1.docx and offer v2.docx", {"doc.compare"}), ("my bluetooth isn't working", {"bluetooth.diagnose"}), ("is example.com down", {"site.check"}), ("is windows up to date", {"system.updates"}),
    ("check my battery health", {"battery.check"}), ("check my pc for problems", {"system.checkup"}), ("is the audio service running", {"system.services"}), ("stop discord from starting with windows", {"startup.set"}), ("show the code changes", {"code.changes"}), ("explain this repository", {"dev.scan_project", "repo.check"}),
    ("what do i have planned today", {"calendar.today", "briefing.run"}), ("remind me tomorrow to call mum", {"reminder.add"}),
    ("summarize what i worked on yesterday", {"activity.summary", "activity.timeline", "history.recent"}), ("save this as a project note", {"note.add"}),
    ("what projects are unfinished", {"goal.list", "plan.status"}), ("research this topic, compare the results and prepare a report", {"research.run"}),
    ("organize my downloads folder", {"files.organize"}), ("monitor this project and tell me when the build fails", {"repo.watch"}),
    ("create a complete development roadmap", {"plan.create", "goal.plan"}),
    ("play some lofi on spotify", {"service.go"}), ("what am i looking at", {"eyes.explain", "screen.read"}),
    ("call me and tell me the build finished", {"telephony.call_me"}), ("text me dinner is ready", {"telephony.text_me"}),
    ("call luigi's at 416 555 0100 and book a table for three at 7 tonight", {"calls.ai_call"}), ("how did the call go", {"calls.status"}),
    ("give me my morning briefing", {"briefing.run"}), ("pull up a photo of the eiffel tower", {"image.show"}), ("what changes have you made to yourself", {"pakman.whats_new"}), ("good night", {"briefing.night"}), ("whats the weather like tomorrow", {"weather.get"}), ("find my resume", {"files.search"}), ("generate a picture of a neon tiger in the rain", {"image.generate"}), ("make me a wide wallpaper of a cyberpunk city", {"image.generate"}),
    ("stop the music on spotify", {"media.control"}), ("find a new song and play it", {"service.go"}), ("skip this song", {"media.control"}),
    ("go to wikipedia.org in your browser", {"browser.go"}), ("show the page controls", {"browser.controls"}), ("click 3", {"browser.click"}),
    ("type pizza near me into 2", {"browser.type"}), ("read this page", {"browser.page"}),
    ("send my morning briefing to my phone", {"phone.push_briefing"}), ("message my phone saying the build finished", {"phone.push"}),
    ("install skill https://github.com/o/r/blob/main/SKILL.md", {"skillpack.install"}),
    ("what accounts are connected", {"connector.list"}), ("show my event rules", {"eventrule.list"}), ("what are you watching", {"events.status"}),
    ("who just messaged me", {"notifications.recent"}), ("any new messages on discord", {"notifications.recent"}), ("what did i miss", {"notifications.recent"}),
    ("you can read my notifications", {"notifications.allow"}),
    ("review skill github:o/r@0123456789abcdef0123456789abcdef01234567/focus", {"skills.inspect"}), ("run the focus-setup skill", {"skills.run"}),
    ("show my mcp servers", {"mcp.servers"}), ("list the tools on the files mcp server", {"mcp.tools"}),
    ("download cs2", {"apps.install"}), ("install discord", {"apps.install"}), ("uninstall fortnite", {"apps.uninstall"}),
    ("is discord installed", {"apps.installed"}), ("what games do i have", {"apps.installed"}), ("how is the download going", {"apps.progress"}),
    ("show me my largest files", {"storage.largest"}), ("empty the recycle bin", {"cleanup.run"}), ("zip my documents folder", {"files.zip"}),
    ("show my desktop", {"window.show_desktop"}),
    ("help me plan my week", {"calendar.week"}),
    ("make me a study plan", {"study.plan"}),
    ("am i free tomorrow at 3pm", {"calendar.free"}),
    ("prepare me for my next meeting", {"meeting.prep"}),
    ("show me the backlog", {"backlog.list"}),
    ("work on the backlog", {"backlog.work"}),
    ("review my changes", {"project.changes"}),
    ("write a handoff for my project", {"project.handoff"}),
    ("how good is my code", {"project.quality"}),
    ("what's running on port 3000", {"ports.list"}),
    ("stop the server on port 3000", {"ports.stop"}),
    ("check my path", {"env.check"}),
    ("don't let pakman control discord", {"control.block_app"}),
    ("search my browser history for rust", {"browser.history"}),
    ("i think i've been hacked", {"security.incident"}),
    ("am i behind a proxy", {"net.proxy"}),
    ("summarize the capture C:\\Users\\me\\Desktop\\slow.pcapng", {"capture.summary"}),
    ("make a wireshark filter for dns failures", {"wireshark.filter"}),
    ("is this wireshark filter right: tcp.port == 80 or 443", {"wireshark.check"}),
    ("show my saved wireshark filters", {"wireshark.filters"}),
    ("capture network traffic for 20 seconds on wi-fi", {"capture.start"}),
    ("is wireshark installed", {"capture.status"}),
    ("what's my public ip", {"net.public_ip"}),
    ("who owns 8.8.8.8", {"ip.info"}),
    ("whois example.com", {"domain.info"}),
    ("who runs AS13335", {"asn.info"}),
    ("check the reputation of C:\\Users\\me\\Downloads\\setup.exe", {"file.reputation"}),
    ("is 44d88612fea8a8f36de82e1278abb02f malware", {"file.reputation"}),
    ("nmap 192.168.1.10", {"network.scan"}),
    ("what services are running on 192.168.1.1", {"network.scan"}),
    ("authorise myserver.example.com for scanning", {"scan.authorize"}),
    ("what can you scan", {"scan.authorized"}),
    ("how's the ci", {"ci.status"}),
    ("build my project and the installer", {"project.build"}),
    ("do i need to rebuild", {"project.needs_build"}),
    ("make a 5 minute presentation about recycling for my science class", {"slides.draft"}),
    ("make a qr code for https://example.com", {"qr.make"}),
    ("what should i watch tonight", {"media.recommend"}),
    ("click file > save as", {"ui.menu"}),
    ("is my firewall on", {"security.firewall"}),
    ("what tabs do i have open", {"browser.my_tabs"}),
    ("switch to the youtube tab", {"browser.switch_tab"}),
    ("did the windows build pass", {"ci.status"}),
    ("why did the build fail", {"ci.log"}),
    ("rerun the failed jobs", {"ci.rerun"}),
    ("read the numbers from this chart", {"eyes.read"}),
    ("what does this diagram show", {"eyes.read"}),
    ("open my development environment", {"dev.environment"}),
    ("shut down in 30 minutes", {"system.power"}),
    ("cite https://example.com/article in apa", {"cite.make"}),
    ("what's on my taskbar", {"taskbar.items"}),
    ("show me the hardware matrix", {"hardware.matrix"}),
    ("save 800 for a new laptop by june", {"savings.set"}),
    ("give me a journal prompt", {"journal.prompt"}),
    ("which python is being used", {"env.which"}),
    ("run a self test", {"selftest.run"}), ("what model are you using", {"ai.status"}),
    ("fix the errors in my code", {"project.fix"}), ("run the tests for my budget project", {"project.test"}),
    ("check my projects and tell me what needs attention", {"project.review"}), ("clean up unnecessary files", {"cleanup.run"}),
    ("tell me when my download finishes", {"watch.when"}), ("let me know when chrome closes", {"watch.when"}),
    ("undo the organize", {"files.organize_undo"}),
    ("search amazon for headphones", {"service.go"}), ("open a new tab", {"app.key"}), ("refresh the page", {"app.key"}),
    ("what are my tasks", {"goal.list"}), ("what's on my calendar tomorrow", {"calendar.upcoming"}),
    ("make a new folder called school on my desktop", {"fs.mkdir"}),
    ("what did we talk about yesterday", {"chat.recall"}), ("pick up where we left off", {"chat.last_session"}),
    ("forget that", {"memory.forget_last"}), ("what's my ip", {"net.ip"}),
    ("press the ok button", {"ui.act"}), ("fill in the name field with john", {"ui.act"}), ("type hello into the search box", {"ui.act"}),
    ("open my website project in vs code", {"project.open"}), ("open vs code and open my website project", {"project.open"}),
    ("where is my budget project", {"project.find"}), ("write a small python script that prints hello", {"code.build"}),
    ("build a calculator app in python and test it", {"code.build"}),
    ("find the file i downloaded yesterday", {"files.recent"}), ("check my disk space", {"disk.usage"}), ("tell me the time", {"system.time"}),
    ("what's using the most memory", {"system.processes"}),
    ("status report", {"status.report"}), ("what needs my attention", {"status.report"}), ("what are you working on", {"status.report"}),
    ("check the weather for today", {"weather.get"}), ("tell me which windows are open", {"app.windows"}),
    ("give me a cleanup report", {"system.cleanup_report"}), ("look up counter-strike 2 on steam", {"apps.find"}),
    ("find out what's using my disk space", {"disk.usage"}), ("open notepad so i can write my plans", {"app.open"}),
    ("show me what's on my screen and which app i'm using", {"screen.context"}),
    ("where do i click to save this", {"screen.where"}), ("where is the settings button", {"screen.where"}),
    ("find the dark mode setting", {"screen.where"}),
    ("what app am i in", {"screen.context"}), ("what window is this", {"screen.context"}),
    ("my school site is classroom.google.com", {"browser.site_save"}), ("go on my school page and check my homework", {"browser.find"}),
    ("go on amazon.com and find my orders", {"browser.find"}), ("scroll down", {"browser.scroll"}), ("read the whole page", {"browser.read_all"}),
    ("open the assignments tab", {"browser.open_link"}),
    ("block youtube.com", {"admin.block_site"}), ("block reddit.com for pakman", {"sites.block"}), ("what websites are blocked", {"sites.rules"}), ("restart the print spooler service", {"admin.service"}), ("fix my system files", {"admin.repair_files"}),
    ("pull up my downloads", {"app.open_path"}), ("pull up my last download", {"files.latest_download"}), ("show me the news", {"news.headlines"}),
    ("whats playing", {"media.now"}), ("read my notes", {"note.list"}), ("directions to the cn tower", {"maps.open"}),
    ("pull up a map of toronto", {"maps.open"}), ("is my pc running hot", {"system.info"}), ("pull up the weather", {"weather.get"}),
    ("run the task benchmark", {"bench.tasks"}), ("show your learned changes", {"learning.changes"}),
    # device control (devicetools.py)
    ("list my monitors", {"display.list"}), ("set the resolution to 1920x1080", {"display.set"}), ("change refresh rate to 144hz", {"display.set"}),
    ("keep the display settings", {"display.keep"}), ("make display 2 the main display", {"display.primary"}), ("move spotify to display 2", {"window.to_display"}),
    ("save this layout as coding", {"layout.save"}), ("restore my coding layout", {"layout.restore"}),
    ("list audio devices", {"audio.devices"}), ("switch audio to headphones", {"audio.set_default"}), ("play a test tone on my headphones", {"audio.test_tone"}),
    ("list bluetooth devices", {"bluetooth.devices"}), ("list printers", {"printer.list"}), ("show the print queue", {"printer.jobs"}),
    ("cancel print job 12", {"printer.job"}), ("make hp laserjet my default printer", {"printer.set_default"}), ("do i have a scanner", {"scanner.list"}),
    ("is my camera blocked", {"camera.list"}), ("list my drives", {"storage.drives"}), ("find duplicate files in my pictures", {"storage.duplicates"}),
    ("how full is my recycle bin", {"storage.recycle_bin"}),
    ("make me a cinematic turtle animation in python in notepad", {"code.script"}), ("run it", {"code.run_script"}),
]


def _decision(app, tool: str, args: dict) -> str:
    t = app.registry.get(tool)
    if t is None:
        return "missing"
    try:
        from ..ext.registry import preview_only
        with preview_only():                                   # 'would it run or ask?' - no store/disk lookups for that
            return app.guardian.check(t, args or {}, False).verdict
    except Exception:  # noqa: BLE001
        return "?"


def route(app, phrase: str) -> tuple[str, dict, str]:
    """What the no-AI parser would do with this phrase: (tool, args, 'instant' | 'hinted' | 'none')."""
    from . import fastpath, offline
    have = set(app.registry.names())
    plan = fastpath.plan(phrase, offline.intent, have)
    if plan:
        return plan["tool"], plan["args"], "instant"
    it = offline.intent(phrase)
    if it and it.get("tool") in have:
        return it["tool"], it.get("args") or {}, "hinted"
    return "", {}, "none"


def brain_pick(app, phrase: str) -> str:
    """Ask the real model which tool it would call for this phrase (nothing is run). '' when it answered in words."""
    from .orchestrator import parse_action
    profile = app.router.profile(phrase, False, 0)
    system, messages = app.context.build(phrase, [], lean=False)
    r_tool, _a, how = route(app, phrase)
    if r_tool:
        import json
        system += f"\nHINT: this request most likely means the tool {r_tool}. Use it unless the request clearly means something else. Call it now; do not just describe it.\n"
    comp = app.router.complete(messages, system, hint=phrase, json_mode=True, profile=profile, max_tokens=250)
    action, _how = parse_action(comp.text)
    return str((action or {}).get("tool") or "") if action and "tool" in action else ""


def run(app, brain: bool = False, cases=None, progress=None, brain_secs: float = 90.0) -> dict:
    rows, t0 = [], time.time()
    for i, (phrase, ok_tools) in enumerate(cases or CASES):
        _t = time.perf_counter()
        tool, args, kind = route(app, phrase)
        route_ms = round((time.perf_counter() - _t) * 1000, 2)
        row = {"route_ms": route_ms, "brain_ms": None, "phrase": phrase, "expected": sorted(ok_tools), "route_tool": tool, "route_kind": kind, "route_ok": tool in ok_tools,
               "decision": _decision(app, tool, args) if tool else "", "brain_tool": None, "brain_ok": None, "brain_error": ""}
        if brain and time.time() - t0 < brain_secs * len(cases or CASES):
            try:
                _b = time.perf_counter()
                picked = brain_pick(app, phrase)
                row["brain_ms"] = round((time.perf_counter() - _b) * 1000)
                row["brain_tool"], row["brain_ok"] = picked, picked in ok_tools
            except Exception as e:  # noqa: BLE001
                row["brain_error"] = f"{type(e).__name__}: {str(e)[:100]}"
        rows.append(row)
        if progress:
            progress(i + 1, len(cases or CASES), row)
    n = len(rows)
    learned = learn_from(app, rows) if brain and app.cfg.get("learning.from_exam", True) else []
    r_ok = sum(1 for r in rows if r["route_ok"])
    b_rows = [r for r in rows if r["brain_ok"] is not None]
    b_ok = sum(1 for r in b_rows if r["brain_ok"])
    asks = sum(1 for r in rows if r["decision"] == "ask")
    rm = sorted(r["route_ms"] for r in rows) or [0]
    bm_ = sorted(r["brain_ms"] for r in rows if r.get("brain_ms") is not None)
    speed = {"route_median_ms": rm[len(rm) // 2], "route_worst_ms": rm[-1],
             "brain_median_ms": bm_[len(bm_) // 2] if bm_ else None, "brain_worst_ms": bm_[-1] if bm_ else None}
    return {"speed": speed, "rows": rows, "total": n, "route_ok": r_ok, "brain_tested": len(b_rows), "brain_ok": b_ok, "would_ask": asks, "learned": learned,
            "summary": summarize(rows, r_ok, b_ok, len(b_rows), asks) + _speed_line(speed) + (f"\nLearned from my mistakes: {len(learned)} new lesson(s) added to my prompt." if learned else "")}


def _speed_line(sp: dict) -> str:
    out = f"\nSpeed: instant routing median {sp['route_median_ms']} ms (worst {sp['route_worst_ms']} ms)."
    if sp.get("brain_median_ms") is not None:
        out += f" The AI model took a median {sp['brain_median_ms'] / 1000:.1f} s to choose a tool (slowest {sp['brain_worst_ms'] / 1000:.1f} s)."
    return out


def learn_from(app, rows: list[dict]) -> list[str]:
    """Turn the exam's mistakes into lessons the AI sees in its prompt from now on, and its hits into instant shortcuts."""
    learned = []
    for r in rows:
        tool = r["route_tool"] if r["route_ok"] else next((t for t in r["expected"] if app.registry.get(t)), "")
        if not tool:
            continue
        if r["brain_ok"] is False:
            try:
                app.memory.add(f"When the user says \"{r['phrase']}\", call the tool {tool} (not {r['brain_tool'] or 'a plain reply'}).", "lesson", "exam", 3, source="Pakman's routing exam")
                learned.append(f"lesson: '{r['phrase']}' -> {tool}")
            except Exception:  # noqa: BLE001
                pass
    return learned


def summarize(rows, r_ok, b_ok, b_n, asks) -> str:
    n = len(rows)
    lines = [f"Instant understanding: {r_ok}/{n} requests reach the right tool without any AI."]
    if b_n:
        lines.append(f"AI brain: picked the right tool for {b_ok}/{b_n} requests.")
    else:
        lines.append("AI brain: not tested (say 'run the full exam' with Ollama running).")
    lines.append(f"{asks} of these would ask your approval first (risky ones: that is by design).")
    miss = [f"'{r['phrase']}' -> {r['route_tool'] or 'nothing'} (wanted {'/'.join(r['expected'])})" for r in rows if not r["route_ok"]]
    if miss:
        lines.append("Not understood instantly:\n" + "\n".join(miss[:25]))
    bm = [f"'{r['phrase']}' -> {r['brain_tool'] or 'just talked'}" for r in rows if r["brain_ok"] is False]
    if bm:
        lines.append("The AI picked wrongly for:\n" + "\n".join(bm[:25]))
    return "\n".join(lines)
