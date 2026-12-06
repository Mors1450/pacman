"""Command-line entry point:  pacman-ai [command]   (no command = open the dashboard)"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import signal
import sys
import threading
import time

from . import __version__, paths

GREEN, RED, YEL, DIM, OFF = "\033[92m", "\033[91m", "\033[93m", "\033[2m", "\033[0m"


def _ok(msg): print(f"  {GREEN}✔{OFF} {msg}")
def _bad(msg): print(f"  {RED}✘{OFF} {msg}")
def _warn(msg): print(f"  {YEL}!{OFF} {msg}")


# ---------------------------------------------------------------------------- app construction
def make_app(prompt_vault: bool = True):
    from .app import PacMan
    from .ext.vault import Vault, VaultError
    pw = os.environ.get("PACMAN_VAULT_PASSWORD")
    if pw is None and paths.file("vault.enc").exists():           # remembered in the desktop keyring (pacman-ai vault-remember): no typing
        from .ext import keyring as _kr
        pw = _kr.fetch()
    if pw is None and prompt_vault and paths.file("vault.enc").exists() and sys.stdin is not None and sys.stdin.isatty():
        for attempt in range(3):
            try:
                pw = getpass.getpass("PacMan vault password (Enter to skip): ")
            except (EOFError, KeyboardInterrupt):
                pw = None
                break
            if not pw:
                pw = None
                break
            try:
                Vault().unlock(pw)
                break
            except VaultError as e:
                print(f"  {RED}{e}{OFF}")
                pw = None
    try:
        return PacMan(vault_password=pw)
    except VaultError as e:
        print(f"vault: {e}")
        return PacMan(vault_password=None)


def daemon_running() -> bool:
    from .ext.api import client_call
    try:
        client_call("ping", timeout=1)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------- commands
def cmd_dashboard(args):
    app = make_app()
    from .interface.dashboard import Dashboard
    if app.cfg.get("voice.enabled"):
        app.start_voice()
    Dashboard(app).run()


def cmd_chat(args):
    app = make_app()
    app.start_services(security=True, automation=True, api=True)
    try:
        from .interface.chat import run_chat
        if app.cfg.get("voice.enabled"):
            print(app.start_voice())
        run_chat(app)
    finally:
        app.stop_services()


def cmd_ask(args):
    text = " ".join(args.text).strip()
    if not text:
        print("usage: pacman-ai ask <what you want>")
        return 1
    if daemon_running():
        from .ext.api import client_call
        box: dict = {}

        def work():
            try:
                box["r"] = client_call("ask", {"prompt": text})
            except Exception as e:  # noqa: BLE001
                box["e"] = e
        t = threading.Thread(target=work, daemon=True)
        t.start()
        while t.is_alive():                                   # relay approval requests from the daemon to this terminal
            try:
                for req in client_call("approvals", timeout=5):
                    print(f"\n{YEL}⚠ APPROVAL NEEDED{OFF} [{req['tool']}] {req['summary']}\n   why: {req['reason']}")
                    ans = input("   approve? [y/N] ").strip().lower()
                    client_call("approve", {"id": req["id"], "approve": ans in ("y", "yes")}, timeout=5)
            except Exception:
                pass
            t.join(0.7)
        if "e" in box:
            print(f"error: {box['e']}")
            return 1
        print(box["r"]["answer"])
        return 0 if box["r"]["ok"] else 1
    app = make_app()
    from .security.approvals import CLIApprover
    res = app.ask(text, approver=CLIApprover(app.permissions))
    print(res.answer)
    return 0 if res.ok else 1


def cmd_daemon(args):
    app = make_app(prompt_vault=args.ask_password)
    app.start_services(security=True, automation=True, api=True)
    if app.cfg.get("voice.enabled"):
        print(app.start_voice())
    app.bus.subscribe(lambda ev: print(f"[{time.strftime('%H:%M:%S')}] {ev['kind']}: {ev.get('message') or ev.get('text') or ''}", flush=True)
                      if ev["kind"] in ("alert", "reminder", "estop", "approval_request", "trigger")
                      and not (ev["kind"] == "alert" and str(ev.get("sev")) in ("low", "medium", "info")) else None)
    print(f"PacMan daemon running (security + automation + API socket {paths.file('pacman.sock')}). Ctrl-C to stop.", flush=True)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    app.stop_services()
    return 0


def cmd_approvals(args):
    from .ext.api import client_call
    print("Watching for approval requests from the PacMan daemon (Ctrl-C to stop)...")
    try:
        while True:
            for req in client_call("approvals", timeout=5):
                print(f"\n{YEL}⚠ APPROVAL NEEDED{OFF} [{req['tool']}] risk {req['level']}\n   {req['summary']}\n   why: {req['reason']}")
                ans = input("   approve? [y/N] ").strip().lower()
                client_call("approve", {"id": req["id"], "approve": ans in ("y", "yes")}, timeout=5)
            time.sleep(1)
    except (KeyboardInterrupt, ConnectionError) as e:
        print("" if isinstance(e, KeyboardInterrupt) else "no daemon running")


def cmd_estop(args):
    """Works even if PacMan isn't running: drops the flag file every PacMan process checks."""
    from .security.audit import AuditLog
    flag = paths.file("ESTOP")
    flag.write_text("emergency stop from CLI\n", encoding="utf-8")
    AuditLog().log("emergency_stop", reason="cli")
    try:
        from .ext.api import client_call
        client_call("estop", {"reason": "cli"}, timeout=3)
    except Exception:
        pass
    print(f"{RED}🛑 EMERGENCY STOP engaged.{OFF} All PacMan actions are blocked. Lift it with: pacman-ai resume")


def cmd_resume(args):
    from .security.audit import AuditLog
    try:
        paths.file("ESTOP").unlink()
    except FileNotFoundError:
        print("no emergency stop was active")
        return
    AuditLog().log("resume", via="cli")
    print(f"{GREEN}✅ resumed.{OFF} (Running PacMan processes pick this up immediately.)")


def cmd_voice_setup(args):
    from .config import Config
    from .interface import voice_setup
    if args.list:
        from .interface.voice import Voice
        have = Voice(Config(), lambda t: None).installed_voices()
        print("\n  Voices you can install (pacman-ai voice-setup --voice NAME):")
        for k, (_, base, desc) in voice_setup.VOICES.items():
            print(f"    {k:<10} {desc}{'   [installed]' if base in have else ''}")
        print(f"\n  Installed now: {', '.join(have) or 'none'}\n")
        return 0
    if args.voice:
        try:
            base = voice_setup.install_voice(args.voice)
        except ValueError as e:
            sys.exit(str(e))
        except Exception as e:  # noqa: BLE001
            sys.exit(f"download failed: {type(e).__name__}: {e}")
        cfg = Config()
        cfg.set("voice.piper_voice", base)
        print(f"  Installed and selected {base}. Try: pacman-ai say \"Good evening, sir.\"")
        return 0
    sys.exit(voice_setup.run())


def cmd_login(args):
    from .computer import webprofile
    try:
        print(webprofile.login(args.url, args.name))
    except Exception as e:  # noqa: BLE001
        sys.exit(f"login failed: {e}")


def cmd_school(args):
    from .config import Config
    from .ext.vault import Vault, VaultError
    cfg = Config()
    if args.action == "setup":
        url = input("  Your school's Canvas address (e.g. https://yourschool.instructure.com): ").strip().rstrip("/")
        if not url.startswith("https://"):
            sys.exit("  must start with https://")
        print("  In Canvas: Account -> Settings -> 'New Access Token'. Paste it below (it goes in your encrypted vault).")
        token = getpass.getpass("  Canvas access token: ").strip()
        vault = Vault()
        if not vault.exists():
            sys.exit("  create the vault first:  pacman-ai setup")
        try:
            vault.unlock(getpass.getpass("  Vault password: "))
        except VaultError as e:
            sys.exit(f"  {e}")
        vault.set("canvas_token", token)
        cfg.set("school.canvas_url", url)
        print("  saved. PacMan will now check Canvas every 3 hours and warn you about homework due soon.\n"
              "  Try:  pacman-ai ask \"what homework do I have\"")
        return
    app = make_app()
    from .intel.school import SchoolError
    try:
        print(app.school.sync() if args.action == "sync" else app.school.format_open() if args.action == "list" else app.school.grades_text())
    except SchoolError as e:
        sys.exit(str(e))


def cmd_model(args):
    from .config import Config
    from .core import mymodel
    cfg = Config()
    if args.action == "build":
        sys.exit(mymodel.build(cfg, args.base, args.adapter))
    app = make_app(prompt_vault=False)
    if args.action == "export":
        out = os.path.expanduser(args.out or "~/pacman-train.jsonl")
        info = app.traces.export(out, min_steps=1 if args.tools_only else 0)
        print(f"wrote {info['examples']} examples ({info['with_tool_use']} with tool use) to {out}")
        if info["examples"] < 100:
            print("That's still a small set - keep using PacMan; a fine-tune needs a few hundred good examples.")
    elif args.action == "clear":
        print(f"deleted {app.traces.clear()} recorded examples")
    else:
        print(mymodel.status(cfg, app.traces))


def _unlock_vault():
    from .ext.vault import Vault, VaultError
    vault = Vault()
    if not vault.exists():
        sys.exit("  create the vault first:  pacman-ai setup")
    try:
        vault.unlock(getpass.getpass("  Vault password: "))
    except VaultError as e:
        sys.exit(f"  {e}")
    return vault


def cmd_calendar(args):
    from .config import Config
    from .intel.calendar import Calendar
    from .db import Database
    cfg = Config()
    cal = Calendar(cfg, _unlock_vault() if args.link and args.link.startswith(("http", "webcal")) else None, Database())
    if args.action == "add":
        if not (args.name and args.link):
            sys.exit("usage: pacman-ai calendar add <name> <https ics link | file.ics>")
        print(cal.add_source(args.name, args.link))
    else:
        print(cal.today() if args.action == "today" else cal.upcoming(7))


def cmd_mail(args):
    from .config import Config
    cfg = Config()
    host = input("  IMAP server (e.g. imap.gmail.com, outlook.office365.com): ").strip()
    user = input("  Your email address: ").strip()
    print("  Use an APP PASSWORD (not your normal password): Google/Microsoft account -> Security -> App passwords.")
    pw = getpass.getpass("  App password: ").strip()
    vault = _unlock_vault()
    vault.set("mail_password", pw)
    cfg.set("mail.imap_host", host)
    cfg.set("mail.user", user)
    print("  saved. PacMan reads mail READ-ONLY (never sends, deletes or marks read). Try:  pacman-ai ask \"check my email\"")


def cmd_phone(args):
    """Phone bridge: setup help, pairing code, or run in the foreground."""
    app = make_app(prompt_vault=True)
    ph = app.phone
    if args.action == "setup":
        print("""
  Control PacMan from your phone (Telegram):
   1. In Telegram, message @BotFather, send /newbot, and follow the steps. Copy the bot token it gives you.
   2. Store it here:   pacman-ai vault set telegram_bot_token      (or set PACMAN_TELEGRAM_TOKEN)
   3. Pair your phone: pacman-ai phone pair   (shows a one-time code), then send  /pair CODE  to your bot.
   4. Start it:        pacman-ai phone run    (or set phone.enabled to true to start it with PacMan)
  Telegram chats are not end-to-end encrypted: don't send passwords. /stop on your phone halts everything.
""")
        return 0
    if not ph.configured():
        print("  No bot token yet. Run: pacman-ai phone setup")
        return 1
    if args.action == "pair":
        print(f"\n  Pairing code: {ph.new_pair_code()}   (valid 10 minutes)\n  On your phone, send your bot:  /pair <code>\n  Keep `pacman-ai phone run` running while you pair.\n")
        return 0
    if args.action == "status":
        print(f"  paired chats: {len(ph.chats())}   allow_high: {app.cfg.get('phone.allow_high', False)}")
        return 0
    app.start_services(security=True, automation=True, api=False)
    ph.start()
    print("  Phone bridge running. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    app.stop_services()
    return 0


def cmd_bench(args):
    """Score PacMan on a fixed set of real tasks; optionally compare every installed local model."""
    app = make_app(prompt_vault=False)
    app.guardian.permissions  # noqa: B018 (touch: make sure permissions are loaded)
    b = app.bench
    if args.history:
        print(b.history_text(20))
        return 0
    if args.compare and len(args.compare) == 2:
        print(b.compare(*args.compare))
        return 0
    say = lambda t: print(f"  ... {t}", end="\r", flush=True)   # noqa: E731
    if args.models:
        print("\n  Testing every installed local model (a few minutes each)...\n")
        try:
            res = b.compare_models(quick=not args.full, progress=lambda m: print(f"  model {m}"))
        except RuntimeError as e:
            print(f"  {e}")
            return 1
        print("\n" + b.render_models(res))
        return 0
    print("\n  Running the benchmark (real tasks in a temp folder; nothing of yours is touched)...\n")
    s = b.run(label=args.label, quick=not args.full, progress=say)
    print(" " * 50, end="\r")
    print(b.render(s))
    reg = b.latest_regressions()
    if reg:
        print(f"\n  WARNING: compared with the previous run, these got WORSE: {reg[0]}")
    return 0 if s["score"] >= 50 else 1


def cmd_hud(args):
    """Serve the local web dashboard on 127.0.0.1 until Ctrl+C."""
    from .interface.hud import HudServer
    app = make_app(prompt_vault=False)
    app.start_services(security=True, automation=True, api=False)
    hud = HudServer(app, port=args.port)
    port = hud.start()
    print(f"\n  PacMan HUD running (this computer only, port {port}).")
    print(f"  Open this link in your browser:\n\n    {hud.url()}\n")
    print("  Mode: " + ("can approve and ask (hud.allow_actions is on)" if hud.actions else "READ-ONLY (turn on hud.allow_actions to approve things from the page)"))
    print("  Ctrl+C to stop.\n")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    hud.stop()
    app.stop_services()
    return 0


def cmd_setup_all(args):
    """One command: install the tools, voice, AI model, autostart... (asks before changing anything unless --yes)."""
    from .config import Config
    from .core import setup_all
    return setup_all.run(Config(), args_yes=args.yes, check=args.check, skip=args.skip, keyring=args.keyring, vision=args.vision)


def cmd_vault_remember(args):
    from .ext import keyring as kr
    if args.forget:
        print("  " + ("forgotten - the vault will stay locked unless you set it up again" if kr.clear() else "nothing to forget (or no keyring tool)"))
        return 0
    ok, msg = kr.remember_interactive()
    print(f"  {GREEN if ok else RED}{msg}{OFF}")
    return 0 if ok else 1


def cmd_jarvis(args):
    """The full-screen, hands-free PacMan: green triangle on black, talks and listens, no typing."""
    from .interface import jarvis
    from .dev import service
    if args.stop:
        print("  " + jarvis.stop_running())
        return 0
    if args.autostart or args.no_autostart:
        for ln in (service.install_jarvis_autostart() if args.autostart else service.remove_jarvis_autostart()):
            print("  " + ln)
        return 0
    app = make_app(prompt_vault=False)
    cfg_full = args.windowed is False and bool(app.cfg.get("face.fullscreen", True))
    return jarvis.run(app, open_mic=args.open_mic, screen=not args.no_screen, fullscreen=cfg_full, say=lambda t: print(t, flush=True))


def cmd_window(args):
    """The desktop window (chat, mic button, STOP, tray, hotkey)."""
    from .interface.desktop import run_window
    return run_window(make_app())


def cmd_shell_hook(args):
    """Install/uninstall/print the shell hook that lets PacMan see failed commands."""
    from .computer import termwatch as tw
    shell = args.shell or tw.detect_shell()
    try:
        if args.uninstall:
            print("  " + tw.uninstall_hook(shell))
        elif args.install:
            print("  " + tw.install_hook(shell))
            print("  It records the command, its exit code and folder (never the output; secrets masked), privately, on this PC.")
            print("  Ask 'why did that fail' any time. For automatic notices:  pacman-ai config set termwatch.enabled true")
        else:
            print(tw.HOOKS[shell])
    except ValueError as e:
        print(f"  {RED}{e}{OFF}")
        return 1


def cmd_run(args):
    """Run a command; if it fails, explain why (reads its error output too). Usage: pacman-ai run -- make build"""
    from .computer import termwatch as tw
    argv = [a for a in args.command if a != "--"] if args.command and args.command[0] == "--" else args.command
    if not argv:
        print("  usage: pacman-ai run -- <command> [args]")
        return 2
    code, d = tw.run_command(argv)
    if d:
        print(f"\n  {YEL}PacMan:{OFF} " + d.text().replace("\n", "\n  "))
        print("  (for more: pacman-ai explain)")
    return code


def cmd_explain(args):
    """Explain the last failed command (adds a local-model suggestion if you have one)."""
    from .computer import termwatch as tw
    app = make_app(prompt_vault=False)
    print("  " + tw.explain_last(app.termlog, app.router).replace("\n", "\n  "))
    app.stop_services()


def cmd_voice_enroll(args):
    """Teach PacMan the sound of your voice (six sentences) so it can ignore other voices."""
    import shutil
    import subprocess
    from .interface.voice import Voice
    from .security.voiceprint import ENROLL_SENTENCES, VoicePrint, capture_pcm
    vp = VoicePrint()
    if args.clear:
        print("  " + ("Voiceprint deleted." if vp.clear() else "There was no voiceprint."))
        return 0
    from .config import Config
    cfg = Config()
    v = Voice(cfg, lambda t: None)

    def record(max_secs):
        p = subprocess.Popen(v._recorder(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            return capture_pcm(lambda: p.stdout.read(3200), max_secs)
        finally:
            p.kill()
    if not (shutil.which("arecord") or shutil.which("parecord")):
        print(f"  {RED}no way to record audio:{OFF} sudo apt install alsa-utils")
        return 1
    if args.test:
        if not vp.enrolled():
            print("  No voiceprint yet. Run: pacman-ai voice-enroll")
            return 1
        print("  Say any sentence...")
        verdict = vp.verify(record(8), float(cfg.get("voice.speaker_strictness", 1.0)))
        print("  " + ("Too little speech to judge - speak a full sentence." if verdict is None else "That voice " + verdict.text()))
        return 0
    print("  I'll ask you to read 6 sentences, one at a time, in your normal voice and distance from the microphone.")
    print("  Only numbers describing your voice are saved (never the audio), privately on this PC.\n")
    samples = []
    for i, sentence in enumerate(ENROLL_SENTENCES, 1):
        input(f"  [{i}/6] Press Enter, then read aloud:\n        {YEL}{sentence}{OFF}\n")
        pcm = record(10)
        print(f"        {'heard ' + format(len(pcm) / 32000, '.1f') + 's of speech' if pcm else 'heard nothing'}")
        samples.append(pcm)
    try:
        rep = vp.enroll(samples)
    except ValueError as e:
        print(f"\n  {RED}{e}{OFF}")
        return 1
    print(f"\n  {GREEN}Done.{OFF} Used {rep.used} sentences (limit {rep.threshold:.2f}, your natural variation {rep.spread:.2f}).")
    for w in rep.warnings:
        print(f"  {YEL}note:{OFF} {w}")
    print("  Turn it on:   pacman-ai config set voice.speaker_mode soft     (others become limited guests)")
    print("            or: pacman-ai config set voice.speaker_mode strict   (others are ignored)")
    print("  Check it:     pacman-ai voice-enroll --test      Pickier/looser: voice.speaker_strictness (1.0 default)")
    print("  Honest note: this is a convenience filter. A recording of your voice can fool it; don't rely on it to protect anything.")
    return 0


def cmd_speed(args):
    """Measure how quickly PacMan answers: an instant command, a simple chat and a tool request, then say where the time goes."""
    app = make_app()
    app.prewarm()
    import time as _t
    print("Timing a few requests (the first may include loading the model)...")
    for q in ("what time is it", "say hello in five words", "what files are in my home folder"):
        t0 = _t.time()
        r = app.orchestrator.run(q, source="user")
        print(f"  {_t.time() - t0:6.1f}s  [{r.backend or 'model'}]  {q}")
    print(app.orchestrator.latency.text())
    return 0


def cmd_hardware(args):
    """Check whether the AI model fits this PC (RAM, VRAM, CPU) and suggest one that does."""
    app = make_app()
    print(app.registry.call("hardware.check", {}).output)
    return 0


def cmd_audit_self(args):
    """Read-only self-audit: ranked list of what is weak or missing."""
    app = make_app()
    print(app.registry.call("audit.self", {}).output)
    return 0


def cmd_voice_tune(args):
    """Calibrate the microphone: measure the room's noise and your voice, then set how loud counts as speech."""
    import shutil
    import subprocess
    from .config import Config
    from .interface.voice import Voice
    from .interface.voicetune import CHUNK, chunk_peaks, pauses, recommend, silence_secs_for
    if not (shutil.which("arecord") or shutil.which("parecord")):
        print(f"  {RED}no way to record audio:{OFF} sudo apt install alsa-utils")
        return 1
    cfg = Config()
    v = Voice(cfg, lambda t: None)

    def record(secs):
        p = subprocess.Popen(v._recorder(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        buf = bytearray()
        try:
            while len(buf) < secs * 32000:
                d = p.stdout.read(CHUNK)
                if not d:
                    break
                buf += d
        finally:
            p.kill()
        return chunk_peaks(bytes(buf))
    input("  Step 1/2: stay QUIET for 4 seconds (let the room be as noisy as it normally is). Press Enter to start. ")
    quiet = record(4)
    input("  Step 2/2: press Enter, then talk normally for 8 seconds (say anything - read this out loud if you like). ")
    speech = record(8)
    r = recommend(quiet, speech)
    print(f"\n  room noise level {r['noise']:.0f}, your voice {r['voice']:.0f}")
    for p in r["problems"]:
        print(f"  {YEL}note:{OFF} {p}")
    if r["speech_peak"] is None:
        return 1
    sil = silence_secs_for(pauses(speech, r["speech_peak"]), float(cfg.get("voice.silence_secs", 1.2)))
    print(f"  {GREEN}Setting{OFF} voice.speech_peak = {r['speech_peak']}  (was {cfg.get('voice.speech_peak', 1500)}),  voice.silence_secs = {sil}")
    if not args.dry_run:
        cfg.set("voice.speech_peak", r["speech_peak"])
        cfg.set("voice.silence_secs", sil)
    return 0


def cmd_ptt(args):
    """Push-to-talk once: listen for one request, answer it out loud. Bind this to a key in your desktop's keyboard settings."""
    from .interface.voice import Voice
    app = make_app(prompt_vault=False)
    v = Voice(app.cfg, lambda t: None, app.bus, app.notifier)
    ok, why = v.check()
    if not ok:
        print(f"  {RED}voice isn't ready:{OFF} {why}")
        return 1
    v._chime()
    text = v.listen_once()
    if not text:
        print("  (heard nothing)")
        return 0
    print(f"  you: {text}")
    res = app.ask(text, source="voice")
    print(f"  pacman: {res.answer}")
    v._say_now(res.answer)
    app.stop_services()


def cmd_think(args):
    """Show how PacMan would approach a request: analysis, which brain, which tools. Makes no model call."""
    from .core.analyzer import analyze
    from .core.brain import OllamaBackend
    from .core import models as M
    from .config import Config
    cfg = Config()
    text = " ".join(args.text) or "research the best linux distros and compare them step by step"
    p = analyze(text)
    print(f"\n  Request : {text[:100]}\n  Analysis: {p.summary()}  (score {p.score})")
    if p.reasons:
        print("  Because : " + ", ".join(p.reasons))
    ob = OllamaBackend(cfg)
    installed = ob._models()
    if installed:
        print("\n  Installed local models:")
        for m in installed:
            i = M.profile(m)
            caps = [c for c, on in (("vision", i.vision), ("native tools", i.tools), ("coder", i.coder), ("reasoning", i.reasoning),
                                    ("embeddings only", i.embedding)) if on]
            print(f"    {m:28} tier {i.tier}  {', '.join(caps) or 'general'}")
        pick = M.choose(installed, p.complexity, p.domain, p.needs_vision, cfg.get("brain.ollama_model"))
        print(f"\n  Local model for this request: {pick or 'none suitable'}")
    else:
        print("\n  No local models found (is Ollama running? `pacman-ai brain` sets it up).")
    print(f"  Brain mode: {cfg.get('brain.mode', 'auto')}   native tool calling: {'on' if cfg.get('brain.native_tools', True) else 'off'}\n")
    return 0


def cmd_selftest(args):
    from . import selftest
    app = make_app(prompt_vault=False)
    print("\n  Testing every part of PacMan on this machine (this takes about 20 seconds)...\n")
    results = selftest.run(app, say=lambda r: print(f"  ... {r['name']}", end="\r", flush=True), hardware=not args.no_hardware)
    print(" " * 60, end="\r")
    out = selftest.render(results)
    print(out)
    paths.file("selftest.txt").write_text(out, encoding="utf-8")
    return 1 if any(r["status"] == "fail" for r in results) else 0


def cmd_bugreport(args):
    from . import selftest
    app = make_app(prompt_vault=False)
    print("  wrote", selftest.bugreport(app, args.out), "\n  (secrets are redacted - paste its contents to the developer)")


def cmd_brain(args):
    from .config import Config
    from .core import brain_setup
    sys.exit(brain_setup.run(Config()))


def cmd_voice_test(args):
    from .interface.voice import Voice
    app = make_app(prompt_vault=False)
    v = Voice(app.cfg, lambda t: None)
    print("  Say a normal sentence in 6 seconds (like: 'pac man what is the weather')...")
    try:
        text, peak = v.hear_test(6)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"  voice test failed: {e}")
    print(f"  heard: '{text or '(nothing)'}'   loudest level: {peak}")
    if peak < 300:
        print("  -> very quiet: raise the microphone volume (alsamixer / pavucontrol) or move closer.")
    elif peak > 30000:
        print("  -> clipping: lower the microphone volume so it doesn't distort.")
    elif not text:
        print("  -> it heard sound but understood nothing: try a bigger Vosk model (pacman-ai voice-setup) and a quieter room.")
    else:
        print("  -> if that matches what you said, listening is working. Wrong words? use a bigger Vosk model.")


def cmd_say(args):
    from .config import Config
    from .interface.voice import Voice
    v = Voice(Config(), lambda t: None)
    print(f"(voice engine: {v.engine()})")
    if v.engine() == "none":
        sys.exit("no text-to-speech engine: sudo apt install espeak-ng   (or run: pacman-ai voice-setup)")
    text = " ".join(args.text) or "Good evening. All systems are online."
    from .interface.voice import clean_for_speech, split_sentences
    for sentence in split_sentences(clean_for_speech(text)):
        v._say_now(sentence)


def cmd_briefing(args):
    from .core import briefing
    app = make_app(prompt_vault=False)
    spoken, full = briefing.build(app)
    print("\n" + full + "\n")
    if args.speak:
        from .interface.voice import Voice
        v = Voice(app.cfg, lambda t: None)
        for sent in __import__("pacman_ai.interface.voice", fromlist=["x"]).split_sentences(spoken):
            v._say_now(sent)


def cmd_status(args):
    app = make_app(prompt_vault=False)
    print(json.dumps(app.status_dict(), indent=2, default=str))


def cmd_doctor(args):
    print(f"\nPacMan v{__version__} - system check\n")
    py = sys.version_info
    (_ok if py >= (3, 10) else _bad)(f"Python {py.major}.{py.minor}.{py.micro}" + ("" if py >= (3, 10) else " (need 3.10+)"))
    for mod, hint in (("cryptography", "sudo apt install python3-cryptography  (needed for the vault)"),
                      ("psutil", "optional: sudo apt install python3-psutil"), ("vosk", "optional, for voice: pip install --user vosk"),
                      ("tkinter", "optional, for the desktop window: sudo apt install python3-tk"),
                      ("pystray", "optional, tray icon: pip install --user --break-system-packages pystray pillow"),
                      ("pynput", "optional, global push-to-talk hotkey: pip install --user --break-system-packages pynput")):
        try:
            __import__(mod)
            _ok(f"python module {mod}")
        except ImportError:
            (_bad if mod == "cryptography" else _warn)(f"python module {mod} missing - {hint}")
    print("\nSystem tools:")
    tools = [("bwrap", "sandbox isolation", "sudo apt install bubblewrap", True), ("xdotool", "keyboard/mouse control (X11)", "sudo apt install xdotool", False),
             ("wmctrl", "window list/focus/close", "sudo apt install wmctrl", False), ("scrot", "screenshots (or grim/maim/gnome-screenshot)", "sudo apt install scrot", False),
             ("xclip", "clipboard (or wl-clipboard)", "sudo apt install xclip", False), ("notify-send", "desktop notifications", "sudo apt install libnotify-bin", False),
             ("espeak-ng", "spoken replies", "sudo apt install espeak-ng", False), ("arecord", "microphone for voice", "sudo apt install alsa-utils", False),
             ("tesseract", "OCR fallback for vision", "sudo apt install tesseract-ocr", False), ("clamscan", "deep malware scans", "sudo apt install clamav", False),
             ("playerctl", "music control", "sudo apt install playerctl", False), ("git", "git integration", "sudo apt install git", False),
             ("pactl", "volume control", "sudo apt install pulseaudio-utils", False), ("pdftotext", "search inside PDFs", "sudo apt install poppler-utils", False),
             ("openscad", "export 3D designs to STL", "sudo apt install openscad", False)]
    for exe, what, hint, important in tools:
        if shutil.which(exe) or (exe == "scrot" and any(shutil.which(t) for t in ("grim", "maim", "gnome-screenshot", "spectacle"))) \
                or (exe == "xclip" and shutil.which("wl-copy")):
            _ok(f"{exe:12} {what}")
        else:
            (_bad if important else _warn)(f"{exe:12} {what} - {hint}")
    from .dev.sandbox import Sandbox
    sb = Sandbox()
    (_ok if sb.mode in ("bwrap", "firejail") else _warn)(f"sandbox mode: {sb.describe()}")
    print("\nAI brain:")
    from .config import Config
    cfg = Config()
    from .core.brain import OllamaBackend
    ol = OllamaBackend(cfg)
    models = ol._models()
    if models:
        _ok(f"Ollama running with: {', '.join(models[:5])}")
    else:
        _warn(f"Ollama not reachable at {cfg.get('brain.ollama_url')} - install: https://ollama.com  then `ollama pull {cfg.get('brain.ollama_model')}`")
    if os.environ.get("ANTHROPIC_API_KEY"):
        _ok("ANTHROPIC_API_KEY set in the environment")
    elif paths.file("vault.enc").exists():
        _ok("vault exists (API key is read from it after you unlock it)")
    else:
        _warn("no API key/vault yet - run `pacman-ai setup` to add one (optional if you use Ollama)")
    print("\nPacMan home:")
    home = paths.home()
    mode = oct(home.stat().st_mode & 0o777)
    (_ok if (home.stat().st_mode & 0o077) == 0 else _bad)(f"{home} permissions {mode}")
    from .security.audit import AuditLog
    ok, n, msg = AuditLog().verify()
    (_ok if ok else _bad)(f"audit trail: {msg} ({n} entries)")
    print("\nVoice:")
    from .interface.voice import Voice
    v = Voice(cfg, lambda t: None)
    vok, why = v.check()
    (_ok if vok else _warn)("voice input ready" if vok else f"voice input not set up: {why}")
    eng = v.engine()
    (_ok if eng == "piper" else _warn)("voice output: natural Piper voice" if eng == "piper" else
        f"voice output: {eng} (robotic) - run `pacman-ai voice-setup` for a natural voice" if eng != "none" else "voice output: none (sudo apt install espeak-ng)")
    print()


def cmd_setup(args):
    from .config import Config
    from .ext.vault import Vault, VaultError
    cfg = Config()
    print("\n  PacMan setup\n  " + "-" * 40)
    name = input(f"  What should I call you? [{cfg.get('user_name') or 'skip'}] ").strip()
    if name:
        cfg.set("user_name", name)
    vault = Vault()
    if not vault.exists():
        if input("  Create an encrypted vault for API keys/credentials? [Y/n] ").strip().lower() != "n":
            while True:
                p1, p2 = getpass.getpass("  Choose a master password (8+ chars): "), getpass.getpass("  Repeat it: ")
                if p1 != p2:
                    print("  passwords differ, try again")
                    continue
                try:
                    vault.init(p1)
                    print(f"  {GREEN}vault created{OFF}")
                    break
                except VaultError as e:
                    print(f"  {e}")
    else:
        for _ in range(3):
            try:
                vault.unlock(getpass.getpass("  Vault password: "))
                break
            except VaultError as e:
                print(f"  {e}")
    if not vault.locked:
        key = getpass.getpass("  Anthropic API key for Claude (Enter to skip - you can use Ollama instead): ").strip()
        if key:
            vault.set(cfg.get("brain.anthropic_key_name"), key)
            print(f"  {GREEN}key stored in the vault{OFF}")
    print("\n  How much should PacMan do without asking?")
    print("    1) cautious   - asks before anything except reading")
    print("    2) balanced   - acts freely on safe things, asks for system changes (recommended)")
    print("    3) autonomous - also runs medium-risk commands; high-risk ALWAYS asks")
    pick = input("  Choose [2]: ").strip() or "2"
    cfg.set("security.autonomy", {"1": "cautious", "2": "balanced", "3": "autonomous"}.get(pick, "balanced"))
    from .app import PacMan
    app = PacMan(vault_password=None)
    print(f"  integrity baseline: {app.filescan.integrity_baseline()} critical files recorded")
    for p in app.plugins.discover():
        if p["builtin"] and not p["enabled"]:
            print("  " + app.plugins.enable(p["name"]))
    a = input("  What should I call you when I speak to you? [sir] ").strip()
    cfg.set("persona.address", a or "sir")
    if input("  Set up a local AI brain (Ollama) now? [Y/n] ").strip().lower() != "n":
        from .core import brain_setup
        if brain_setup.run(cfg) == 0 and input("  Build your own named model 'pacman' on top of it (local, no API key)? [Y/n] ").strip().lower() != "n":
            from .core import mymodel
            mymodel.build(cfg)
    if input("  Set up voice (speech + a natural voice)? [y/N] ").strip().lower() == "y":
        from .interface import voice_setup
        voice_setup.run()
    print(f"\n  {GREEN}Done.{OFF} Run `pacman-ai doctor` to see what else to install, then `pacman-ai` to launch.\n")


def cmd_vault(args):
    from .ext.vault import Vault, VaultError
    v = Vault()
    try:
        if args.action == "init":
            p1, p2 = getpass.getpass("new master password: "), getpass.getpass("repeat: ")
            if p1 != p2:
                return print("passwords differ") or 1
            v.init(p1)
            return print("vault created")
        if not v.exists():
            return print("no vault yet - run: pacman-ai vault init") or 1
        v.unlock(getpass.getpass("vault password: "))
        if args.action == "list":
            print("\n".join(v.names()) or "(empty)")
        elif args.action == "set":
            v.set(args.name, args.value or getpass.getpass(f"value for {args.name}: "))
            print("stored")
        elif args.action == "get":
            print(v.get(args.name) if sys.stdout.isatty() else "refusing to print a secret to a non-terminal")
        elif args.action == "delete":
            print("deleted" if v.delete(args.name) else "no such secret")
    except VaultError as e:
        print(f"vault: {e}")
        return 1


def cmd_config(args):
    from .config import Config
    cfg = Config()
    if args.action == "show":
        print(json.dumps(cfg.data, indent=2))
    elif args.action == "get":
        print(json.dumps(cfg.get(args.key), indent=2))
    else:
        print(json.dumps(cfg.set(args.key, args.value)))


def cmd_perm(args):
    from .config import Config
    from .security.permissions import Permissions
    p = Permissions(Config())
    if args.action == "list":
        print("\n".join(f"{k:24} {v}" for k, v in p.all().items()) or "no overrides (using autonomy level defaults)")
    elif args.action == "set":
        p.set(args.pattern, args.policy)
        print(f"{args.pattern} -> {args.policy}")
    else:
        p.unset(args.pattern)
        print("removed")


def cmd_plugins(args):
    app = make_app(prompt_vault=False)
    if args.action == "list":
        print(app.plugins.describe())
    elif args.action == "enable":
        print(app.plugins.enable(args.name))
    else:
        print(app.plugins.disable(args.name))


def cmd_scan(args):
    app = make_app(prompt_vault=False)
    out = app.registry.call("security.scan_files" if args.kind == "files" else "security.scan", {}, __import__("pacman_ai.ext.registry", fromlist=["CallContext"]).CallContext())
    print(out.output)


def cmd_audit(args):
    from .security.audit import AuditLog
    a = AuditLog()
    if args.action == "verify":
        ok, n, msg = a.verify()
        print(f"{'OK' if ok else 'FAILED'}: {msg} ({n} entries)")
        return 0 if ok else 2
    for e in a.tail(args.n):
        print(f"{time.strftime('%m-%d %H:%M:%S', time.localtime(e['ts']))} {e['kind']:18} {json.dumps(e['data'])[:140]}")


def cmd_backup(args):
    app = make_app(prompt_vault=False)
    if args.action == "create":
        print(f"created {app.backups.snapshot(args.name or 'manual')}")
    elif args.action == "list":
        for s in app.backups.list():
            print(f"{s['name']}  {s['size'] // 1024}KB")
    else:
        print(app.backups.restore(args.name, args.what))


def cmd_goals(args):
    app = make_app(prompt_vault=False)
    if args.action == "add":
        print(f"goal #{app.goals.add(' '.join(args.text))}")
    elif args.action == "done":
        print("done" if app.goals.done(int(args.text[0])) else "no such goal")
    else:
        print(app.goals.summary(50) or "no active goals")


def cmd_mem(args):
    app = make_app(prompt_vault=False)
    if args.action == "add":
        print(f"remembered #{app.memory.add(' '.join(args.text))}")
    else:
        for m in app.memory.search(' '.join(args.text), 10):
            print(f"#{m['id']} ({m['kind']}) {m['text']}")


def cmd_kb(args):
    app = make_app(prompt_vault=False)
    if args.action == "ingest":
        print(app.kb.ingest(args.arg))
    else:
        for h in app.kb.search(args.arg, 5):
            print(f"[{h['source']}]\n  {h['snippet']}")


def cmd_tools(args):
    app = make_app(prompt_vault=False)
    print(app.registry.describe() if not args.query else app.registry.find(args.query))


def cmd_service(args):
    from .dev import service
    if args.action == "install":
        lines = service.install(window=args.window, boot=args.boot)
    elif args.action == "uninstall":
        lines = service.uninstall()
    else:
        st = service.status()
        lines = [f"{k}: {v}" for k, v in st.items()]
    for ln in lines:
        print("  " + ln)


def cmd_update(args):
    from .dev.updater import UpdateError, Updater
    from .security.hardening import Integrity

    def rebaseline():
        Integrity().baseline()
    up = Updater(on_done=rebaseline)
    try:
        if args.rollback is not None:
            up.rollback(args.rollback or None)
            rebaseline()
        elif args.list:
            for p in up.list_points():
                print(f"  {p['name']}  v{p['version']}")
        elif args.zip:
            up.apply(args.zip, allow_downgrade=args.allow_downgrade)
        else:
            print("usage: pacman-ai update <pacman-v2.zip>   |   --rollback [name]   |   --list")
            return 2
    except UpdateError as e:
        print(f"  {RED}{e}{OFF}")
        return 1


def cmd_export(args):
    from .dev import fullbackup
    pw = args.password
    if args.ask_password:
        pw = getpass.getpass("backup password: ")
    out, m = fullbackup.export(args.out, pw, args.voices)
    print(f"  wrote {out}  ({len(m['files'])} files, {m['bytes'] // 1024} KB{', encrypted' if m['encrypted'] else ''})")
    for s in m["skipped"]:
        _warn(f"skipped {s}")
    if not m["encrypted"]:
        _warn("not password-protected (your vault is still encrypted inside). Add --password to protect the whole file.")


def cmd_import(args):
    from .dev import fullbackup
    pw = getpass.getpass("backup password: ") if args.ask_password else args.password
    try:
        if args.inspect:
            print(json.dumps(fullbackup.inspect(args.file, pw), indent=2))
            return 0
        res = fullbackup.restore(args.file, pw, dry_run=args.dry_run, running=daemon_running(), force=args.force)
    except fullbackup.BackupError as e:
        print(f"  {RED}{e}{OFF}")
        return 1
    if args.dry_run:
        print(f"  backup is valid: {res['files']} files from v{res['from_version']} (nothing changed)")
    else:
        print(f"  restored {res['files']} files. Your previous data was saved to {res['undo_point']}. Restart PacMan.")


def cmd_security(args):
    from .security import hardening
    app = make_app(prompt_vault=False)
    sp = app.securitypass
    if args.baseline:
        r = sp.integrity.baseline()
        print(f"  fingerprinted {r['files']} PacMan files")
        return 0
    if args.accept:
        print(f"  accepted {sp.code.accept_all()} known code findings")
        return 0
    print("\n  Checking PacMan's own security...\n")
    findings = sp.run(deps=not args.offline)
    print(hardening.render(findings, show_info=args.all))
    return 1 if any(f["severity"] == "high" for f in findings) else 0


# ---------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pacman-ai", description="PacMan v2 - your private Jarvis-style assistant")
    p.add_argument("--version", action="version", version=f"PacMan {__version__}")
    sub = p.add_subparsers(dest="cmd")
    sv = sub.add_parser("service", help="start PacMan automatically at login (and restart it if it crashes)")
    sv.add_argument("action", choices=["install", "uninstall", "status"], nargs="?", default="status")
    sv.add_argument("--window", action="store_true", help="also open the PacMan window at login")
    sv.add_argument("--boot", action="store_true", help="start at boot, before you log in (loginctl linger)")
    sv.set_defaults(fn=cmd_service)
    up = sub.add_parser("update", help="install a new PacMan zip safely (tests it first, rolls back if it breaks)")
    up.add_argument("zip", nargs="?")
    up.add_argument("--rollback", nargs="?", const="", default=None, metavar="NAME", help="go back to the version before the last update")
    up.add_argument("--list", action="store_true", help="list rollback points")
    up.add_argument("--allow-downgrade", action="store_true")
    up.set_defaults(fn=cmd_update)
    ex = sub.add_parser("export", help="back up EVERYTHING (memory, settings, cards, vault...) into one file")
    ex.add_argument("--out")
    ex.add_argument("--password", default=None)
    ex.add_argument("--ask-password", action="store_true")
    ex.add_argument("--voices", action="store_true", help="include downloaded voices (large)")
    ex.set_defaults(fn=cmd_export)
    im = sub.add_parser("import", help="restore an export file (e.g. on a new PC)")
    im.add_argument("file")
    im.add_argument("--password", default=None)
    im.add_argument("--ask-password", action="store_true")
    im.add_argument("--dry-run", action="store_true", help="only check the file")
    im.add_argument("--inspect", action="store_true")
    im.add_argument("--force", action="store_true", help="restore even if the background service is running")
    im.set_defaults(fn=cmd_import)
    se = sub.add_parser("security", help="check PacMan's own security: files, code, dependencies, settings")
    se.add_argument("--baseline", action="store_true", help="record the current files as the trusted version")
    se.add_argument("--accept", action="store_true", help="mark current code findings as known and acceptable")
    se.add_argument("--offline", action="store_true", help="skip the online vulnerability lookup")
    se.add_argument("--all", action="store_true", help="show passing checks too")
    se.set_defaults(fn=cmd_security)
    sub.add_parser("dashboard", help="live HUD (default)").set_defaults(fn=cmd_dashboard)
    sub.add_parser("chat", help="plain terminal chat").set_defaults(fn=cmd_chat)
    a = sub.add_parser("ask", help="ask one thing and exit")
    a.add_argument("text", nargs="*")
    a.set_defaults(fn=cmd_ask)
    d = sub.add_parser("daemon", help="run in the background: security, automation, API socket")
    d.add_argument("--ask-password", action="store_true", help="prompt for the vault password at start")
    d.set_defaults(fn=cmd_daemon)
    sub.add_parser("approvals", help="answer approval requests from a running daemon").set_defaults(fn=cmd_approvals)
    sub.add_parser("estop", help="EMERGENCY STOP").set_defaults(fn=cmd_estop)
    sub.add_parser("resume", help="lift the emergency stop").set_defaults(fn=cmd_resume)
    sub.add_parser("voice-test", help="record 6 seconds and show what PacMan understood (tune your mic)").set_defaults(fn=cmd_voice_test)
    vs = sub.add_parser("voice-setup", help="install voice: speech recognition + a natural voice")
    vs.add_argument("--list", action="store_true", help="list voices you can install")
    vs.add_argument("--voice", help="install and switch to this voice (alan, northern, lessac, ryan)")
    vs.set_defaults(fn=cmd_voice_setup)
    lg = sub.add_parser("login", help="sign in to a website once, so PacMan can read it later (school portal etc.)")
    lg.add_argument("name", help="profile name, e.g. school")
    lg.add_argument("url")
    lg.set_defaults(fn=cmd_login)
    sc2 = sub.add_parser("school", help="homework and grades")
    sc2.add_argument("action", choices=["setup", "sync", "list", "grades"])
    sc2.set_defaults(fn=cmd_school)
    mo = sub.add_parser("model", help="your own model: build 'pacman', export training data, fine-tune")
    mo.add_argument("action", choices=["status", "build", "export", "clear"])
    mo.add_argument("--base", help="base model for build, e.g. qwen2.5:14b")
    mo.add_argument("--adapter", help="path to your fine-tuned GGUF LoRA adapter")
    mo.add_argument("--out", help="export path")
    mo.add_argument("--tools-only", action="store_true")
    mo.set_defaults(fn=cmd_model)
    ca = sub.add_parser("calendar", help="connect/read calendars (.ics)")
    ca.add_argument("action", choices=["add", "today", "week"])
    ca.add_argument("name", nargs="?")
    ca.add_argument("link", nargs="?")
    ca.set_defaults(fn=cmd_calendar)
    sub.add_parser("mail", help="connect your email (read-only)").set_defaults(fn=cmd_mail)
    st = sub.add_parser("selftest", help="actively test every ability on this PC and say how to fix what's broken")
    st.add_argument("--no-hardware", action="store_true", help="skip screen/mic/speaker checks")
    st.set_defaults(fn=cmd_selftest)
    br2 = sub.add_parser("bugreport", help="write a redacted diagnostics file to send to the developer")
    br2.add_argument("--out")
    br2.set_defaults(fn=cmd_bugreport)
    sub.add_parser("brain", help="set up the AI brain (Ollama model) for this machine").set_defaults(fn=cmd_brain)
    ph = sub.add_parser("phone", help="control PacMan from your phone through your own Telegram bot")
    ph.add_argument("action", choices=["setup", "pair", "run", "status"], nargs="?", default="setup")
    ph.set_defaults(fn=cmd_phone)
    bn = sub.add_parser("bench", help="score how well PacMan does on a fixed set of real tasks (and compare models/versions)")
    bn.add_argument("--full", action="store_true", help="include the slower memory tasks")
    bn.add_argument("--models", action="store_true", help="test every installed local model and rank them")
    bn.add_argument("--history", action="store_true", help="show past runs")
    bn.add_argument("--compare", nargs=2, metavar=("OLD", "NEW"), help="compare two labelled runs")
    bn.add_argument("--label", default="", help="name for this run (default: date and time)")
    bn.set_defaults(fn=cmd_bench)
    hd = sub.add_parser("hud", help="open the local web dashboard (127.0.0.1 only, token protected)")
    hd.add_argument("--port", type=int, default=None)
    hd.set_defaults(fn=cmd_hud)
    sa = sub.add_parser("setup-all", help="one command: install tools, voice, AI model, autostart (asks before changing anything)")
    sa.add_argument("--yes", action="store_true", help="don't ask, just do it")
    sa.add_argument("--check", action="store_true", help="only report what's missing; change nothing")
    sa.add_argument("--skip", action="append", default=[], choices=["tools", "voice", "brain", "daemon", "autostart", "keyring", "integrity"])
    sa.add_argument("--keyring", action="store_true", help="also remember the vault password in your desktop keyring (no typing at login)")
    sa.add_argument("--vision", action="store_true", help="also download a small vision model (screen/object understanding)")
    sa.set_defaults(fn=cmd_setup_all)
    vr = sub.add_parser("vault-remember", help="remember the vault password in your desktop keyring so it unlocks by itself")
    vr.add_argument("--forget", action="store_true", help="remove it from the keyring")
    vr.set_defaults(fn=cmd_vault_remember)
    jv = sub.add_parser("jarvis", help="the full-screen hands-free PacMan (no typing): talks, listens, shows the green triangle")
    jv.add_argument("--open-mic", action="store_true", help="no wake word: always listening (use with only-my-voice)")
    jv.add_argument("--no-screen", action="store_true", help="voice only, don't open the full-screen face")
    jv.add_argument("--windowed", action="store_true", help="a normal window instead of full screen")
    jv.add_argument("--autostart", action="store_true", help="open it automatically when you log in")
    jv.add_argument("--no-autostart", action="store_true", help="stop opening it at login")
    jv.add_argument("--stop", action="store_true", help="stop a running PacMan")
    jv.set_defaults(fn=cmd_jarvis)
    sub.add_parser("window", help="desktop window with mic button, STOP button, tray icon and push-to-talk hotkey").set_defaults(fn=cmd_window)
    sh = sub.add_parser("shell-hook", help="let PacMan see failed commands in your terminal (bash/zsh/fish)")
    sh.add_argument("shell", nargs="?", choices=["bash", "zsh", "fish"])
    sh.add_argument("--install", action="store_true", help="add it to your shell startup file")
    sh.add_argument("--uninstall", action="store_true", help="remove it")
    sh.set_defaults(fn=cmd_shell_hook)
    ru = sub.add_parser("run", help="run a command and explain it in plain words if it fails")
    ru.add_argument("command", nargs=argparse.REMAINDER)
    ru.set_defaults(fn=cmd_run)
    sub.add_parser("explain", help="explain why the last failed command failed").set_defaults(fn=cmd_explain)
    ve = sub.add_parser("voice-enroll", help="teach PacMan your voice so it can ignore other voices")
    ve.add_argument("--test", action="store_true", help="check whether a spoken sentence sounds like you")
    ve.add_argument("--clear", action="store_true", help="delete the voiceprint")
    ve.set_defaults(fn=cmd_voice_enroll)
    sub.add_parser("speed", help="time a few requests and show where the time goes (and how to make it faster)").set_defaults(fn=cmd_speed)
    sub.add_parser("hardware", help="will your AI model run well on this PC? (RAM / VRAM / CPU check, suggests a model)").set_defaults(fn=cmd_hardware)
    sub.add_parser("self-audit", help="read-only check of what is weak or missing in PacMan, ranked").set_defaults(fn=cmd_audit_self)
    vt = sub.add_parser("voice-tune", help="calibrate the microphone (how loud counts as speech) for your room")
    vt.add_argument("--dry-run", action="store_true", help="measure and show, don't change settings")
    vt.set_defaults(fn=cmd_voice_tune)
    sub.add_parser("ptt", help="push-to-talk once: speak one request, hear the answer (bind this to a key)").set_defaults(fn=cmd_ptt)
    th = sub.add_parser("think", help="show how PacMan would approach a request (analysis, model, no model call)")
    th.add_argument("text", nargs="*")
    th.set_defaults(fn=cmd_think)
    sy = sub.add_parser("say", help="speak text aloud (tests your voice)")
    sy.add_argument("text", nargs="*")
    sy.set_defaults(fn=cmd_say)
    br = sub.add_parser("briefing", help="today's briefing")
    br.add_argument("--speak", action="store_true")
    br.set_defaults(fn=cmd_briefing)
    sub.add_parser("status", help="status as JSON").set_defaults(fn=cmd_status)
    sub.add_parser("doctor", help="check dependencies and setup").set_defaults(fn=cmd_doctor)
    sub.add_parser("setup", help="first-run wizard").set_defaults(fn=cmd_setup)
    v = sub.add_parser("vault", help="encrypted credential vault")
    v.add_argument("action", choices=["init", "set", "get", "list", "delete"])
    v.add_argument("name", nargs="?")
    v.add_argument("value", nargs="?")
    v.set_defaults(fn=cmd_vault)
    c = sub.add_parser("config", help="view/change settings")
    c.add_argument("action", choices=["show", "get", "set"])
    c.add_argument("key", nargs="?")
    c.add_argument("value", nargs="?")
    c.set_defaults(fn=cmd_config)
    pm = sub.add_parser("perm", help="per-tool permission policies")
    pm.add_argument("action", choices=["list", "set", "unset"])
    pm.add_argument("pattern", nargs="?")
    pm.add_argument("policy", nargs="?", choices=["allow", "ask", "deny"])
    pm.set_defaults(fn=cmd_perm)
    pl = sub.add_parser("plugins", help="manage plugins")
    pl.add_argument("action", choices=["list", "enable", "disable"])
    pl.add_argument("name", nargs="?")
    pl.set_defaults(fn=cmd_plugins)
    sc = sub.add_parser("scan", help="security scans")
    sc.add_argument("kind", choices=["quick", "files"], nargs="?", default="quick")
    sc.set_defaults(fn=cmd_scan)
    au = sub.add_parser("audit", help="audit trail")
    au.add_argument("action", choices=["verify", "tail"])
    au.add_argument("-n", type=int, default=20)
    au.set_defaults(fn=cmd_audit)
    bk = sub.add_parser("backup", help="snapshots and rollback")
    bk.add_argument("action", choices=["create", "list", "restore"])
    bk.add_argument("name", nargs="?")
    bk.add_argument("--what", default="code", choices=["code", "config", "data", "all"])
    bk.set_defaults(fn=cmd_backup)
    go = sub.add_parser("goals", help="goals")
    go.add_argument("action", choices=["list", "add", "done"], nargs="?", default="list")
    go.add_argument("text", nargs="*")
    go.set_defaults(fn=cmd_goals)
    me = sub.add_parser("mem", help="memory")
    me.add_argument("action", choices=["add", "search"])
    me.add_argument("text", nargs="+")
    me.set_defaults(fn=cmd_mem)
    kb = sub.add_parser("kb", help="knowledge base")
    kb.add_argument("action", choices=["ingest", "search"])
    kb.add_argument("arg")
    kb.set_defaults(fn=cmd_kb)
    tl = sub.add_parser("tools", help="list tools")
    tl.add_argument("query", nargs="?")
    tl.set_defaults(fn=cmd_tools)
    return p


def main(argv: list[str] | None = None) -> int:
    from . import selftest
    selftest.install_crash_handlers()                 # unexpected crashes are written to ~/.pacman/crash.log
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "fn", None):
        from .interface.jarvis import have_display
        from .config import Config
        if have_display() and Config().get("ui.default", "face") == "face":
            args.stop = args.autostart = args.no_autostart = args.open_mic = args.no_screen = args.windowed = False
            args.fn = cmd_jarvis                          # just run it: full-screen, hands-free
        else:
            args.fn = cmd_dashboard if (sys.stdin.isatty() and sys.stdout.isatty()) else cmd_chat
    try:
        return args.fn(args) or 0
    except KeyboardInterrupt:
        print()
        return 130
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 - last line of defence: plain words instead of a traceback
        from .core.friendly import explain
        selftest.log_crash(type(e), e, e.__traceback__, "cli")
        if os.environ.get("PACMAN_DEBUG"):
            raise
        print(f"\n  {RED}{explain(e, args.cmd or 'running').text()}{OFF}\n  (details saved to {selftest.crash_log()}; set PACMAN_DEBUG=1 to see the full error)")
        return 1
