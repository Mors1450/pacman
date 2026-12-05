"""`pacman-ai jarvis`: start everything and show the face. No typing: one command (or log in and it's already there).

  * starts PacMan's services, the microphone loop and a tiny local web server (127.0.0.1 only, same token protection as the HUD),
  * opens the face full-screen in a browser kiosk window (Chrome/Chromium/Firefox, whichever you have) with its own throw-away profile,
  * speaks and listens by voice; asks for approvals out loud; says short progress lines while it works.

The pure parts here (browser command, preflight, pid file) are unit-tested; opening a real screen and microphone is not testable here."""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .. import paths

CHROMIUM_LIKE = ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge")


@dataclass
class Problem:
    blocking: bool           # True = it can't do its main job until fixed
    what: str
    fix: str

    def line(self) -> str:
        return f"{'MISSING' if self.blocking else 'tip    '} {self.what}  ->  {self.fix}"


def find_browser(cfg_value: str = "", which=shutil.which) -> tuple[str, str] | None:
    """(kind, executable) where kind is 'chromium' or 'firefox'. A path in `face.browser` wins."""
    if cfg_value:
        exe = which(cfg_value) or (cfg_value if os.path.isfile(cfg_value) else None)
        if exe:
            return ("firefox" if "firefox" in os.path.basename(exe).lower() else "chromium"), exe
    for name in CHROMIUM_LIKE:
        exe = which(name)
        if exe:
            return "chromium", exe
    exe = which("firefox") or which("firefox-esr")
    return ("firefox", exe) if exe else None


def browser_command(kind: str, exe: str, url: str, profile: str, fullscreen: bool = True, root: bool | None = None,
                    size: tuple[int, int] | None = None) -> list[str]:
    """The command line for a clean kiosk window. A temporary profile means it never touches your real browser and always opens a NEW window."""
    from ..compat import is_admin
    root = is_admin() if root is None else root
    if kind == "firefox":
        cmd = [exe, "--no-remote", "--profile", profile]
        if fullscreen:
            cmd.append("--kiosk")
        return cmd + [url]
    cmd = [exe, f"--user-data-dir={profile}", f"--app={url}", "--no-first-run", "--no-default-browser-check", "--disable-infobars",
           "--noerrdialogs", "--disable-session-crashed-bubble", "--disable-translate", "--hide-scrollbars", "--password-store=basic",
           "--disable-features=TranslateUI,Translate"]
    if fullscreen:
        cmd.append("--kiosk")
        if size:                                     # without a window manager, --kiosk alone can't fill the screen: say how big it is
            cmd += ["--window-position=0,0", f"--window-size={int(size[0])},{int(size[1])}"]
    if root:
        cmd.append("--no-sandbox")                   # Chrome refuses to start as root otherwise
    return cmd


def parse_size(text: str) -> tuple[int, int] | None:
    """Size of the screen the face should fill, from `xrandr` / `xdpyinfo` / `wlr-randr` output.

    With several monitors `xrandr` reports one huge combined "current" size, which would make the face spill across
    all of them - so the PRIMARY (else first connected) monitor's own geometry wins, then the active mode, then the total."""
    import re
    mons = re.findall(r"^(\S+) connected( primary)?\s+(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", text, re.M)
    if mons:
        pick = next((m for m in mons if m[1]), mons[0])
        return int(pick[2]), int(pick[3])
    m = re.search(r"^\s+(\d{3,5})x(\d{3,5})\b.*\*", text, re.M)                  # the mode marked with * (current)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"current\s+(\d+)\s*x\s*(\d+)", text) or re.search(r"dimensions:\s+(\d+)x(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def drm_size(root: str = "/sys/class/drm") -> tuple[int, int] | None:
    """Last resort (works on Wayland / no X tools): the first mode of the first connected output."""
    try:
        for d in sorted(os.listdir(root)):
            base = os.path.join(root, d)
            try:
                with open(os.path.join(base, "status"), encoding="utf-8") as f:
                    if f.read().strip() != "connected":
                        continue
                with open(os.path.join(base, "modes"), encoding="utf-8") as f:
                    first = f.readline().strip()
            except OSError:
                continue
            m = re.fullmatch(r"(\d+)x(\d+)", first)
            if m:
                return int(m.group(1)), int(m.group(2))
    except OSError:
        pass
    return None


def screen_size(run=subprocess.run) -> tuple[int, int] | None:
    import re as _re
    for cmd in (["xrandr", "--current"], ["wlr-randr"], ["xdotool", "getdisplaygeometry"], ["xdpyinfo"]):
        try:
            r = run(cmd, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            continue
        out = r.stdout or ""
        m = _re.match(r"^\s*(\d+)\s+(\d+)\s*$", out)
        got = (int(m.group(1)), int(m.group(2))) if m else parse_size(out)
        if got and got[0] >= 640 and got[1] >= 480:
            return got
    got = drm_size()
    return got if got and got[0] >= 640 and got[1] >= 480 else None


def have_display(env=None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def preflight(app, browser=None, display=True, daemon_active: bool = False) -> list[Problem]:
    """What would stop this being a real hands-free assistant right now? Blocking problems are shown on the screen itself."""
    out: list[Problem] = []
    v = app.voice
    if v is None:
        from .voice import Voice
        v = Voice(app.cfg, lambda t: None)
    ok, why = v.check()
    if not ok:
        out.append(Problem(True, "it can't hear you: " + why, "pacman-ai voice-setup"))
    if v.engine() == "none":
        out.append(Problem(True, "it can't speak: no text-to-speech engine", "sudo apt install espeak-ng   (nicer voice: pacman-ai voice-setup)"))
    try:
        label = app.router.active_label()
    except Exception:  # noqa: BLE001
        label = "offline"
    if label == "offline":
        out.append(Problem(False, "no AI model is running, so it only understands its built-in commands (time, music, volume, files, notes...)",
                           "install Ollama, then: pacman-ai brain"))
    if browser is None:
        out.append(Problem(True, "no browser found to draw the full-screen face", "sudo apt install chromium   (or firefox)"))
    if not display:
        out.append(Problem(True, "no graphical desktop (DISPLAY is empty)", "run it from your desktop session, not a plain SSH shell"))
    if app.cfg.get("voice.open_mic") and v.speaker_mode() == "off":
        out.append(Problem(False, "open mic is on but only-my-voice is off, so anyone (or the TV) can give it orders", "pacman-ai voice-enroll, then config set voice.speaker_mode soft"))
    if daemon_active:
        out.append(Problem(False, "the background service is also running, so two copies of PacMan would both listen", "pacman-ai service uninstall   (jarvis mode replaces it)"))
    if not (shutil.which("xdotool") or os.environ.get("WAYLAND_DISPLAY")):
        out.append(Problem(False, "xdotool is missing, so it can't click/type/open windows for you", "sudo apt install xdotool wmctrl"))
    return out


def notice_for(problems: list[Problem]) -> str:
    blockers = [p for p in problems if p.blocking]
    if not blockers:
        return ""
    return "Not ready: " + blockers[0].what.split(":")[0] + ".  Run: pacman-ai setup-all"


# ---------------------------------------------------------------------------- one copy at a time
def pid_file() -> Path:
    return paths.file("jarvis.pid")


def running_pid() -> int | None:
    try:
        pid = int(pid_file().read_text(encoding="utf-8").strip())
        from ..compat import IS_WIN, pid_alive
        if IS_WIN:                                       # os.kill(pid, 0) would TERMINATE the process on Windows
            if not pid_alive(pid):
                return None
            try:                                         # a recycled process id must not look like a running PacMan
                import subprocess
                out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=8).stdout.lower()
                return pid if ("pacman" in out or "python" in out) else None
            except (OSError, subprocess.SubprocessError):
                return pid
        os.kill(pid, 0)
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"jarvis" not in f.read():
                return None
        return pid
    except (OSError, ValueError):
        return None


def claim_pid() -> bool:
    if running_pid():
        return False
    pid_file().write_text(str(os.getpid()), encoding="utf-8")
    return True


def release_pid() -> None:
    try:
        if pid_file().read_text(encoding="utf-8").strip() == str(os.getpid()):
            pid_file().unlink()
    except OSError:
        pass


def stop_running() -> str:
    pid = running_pid()
    if not pid:
        return "PacMan (jarvis mode) isn't running."
    from ..compat import kill_pid
    if os.name == "nt":
        kill_pid(pid)
    else:
        os.kill(pid, signal.SIGTERM)
    return f"Stopping PacMan (process {pid})."


# ---------------------------------------------------------------------------- keeping it alive and friendly
class Watchdog:
    """The microphone loop is a thread; if the recorder dies (a USB mic unplugged, a sound-server restart) the thread ends and PacMan goes deaf
    without a word. This restarts it - at most `max_per_hour` times - and tells the screen when it can't."""

    def __init__(self, app, max_per_hour: int = 6, now=time.time):
        self.app, self.max, self.now = app, max_per_hour, now
        self.restarts: list[float] = []
        self.expected = False

    def expect(self) -> None:
        self.expected = True

    def tick(self) -> str:
        """'ok' | 'restarted' | 'giving up' | 'off'"""
        v = self.app.voice
        if not self.expected or v is None:
            return "off"
        th = getattr(v, "_thread", None)
        if th is not None and th.is_alive():
            return "ok"
        t = self.now()
        self.restarts = [x for x in self.restarts if t - x < 3600]
        if len(self.restarts) >= self.max:
            self.app.face.notice = "Microphone stopped and won't restart. Check it, then run: pacman-ai jarvis"
            return "giving up"
        self.restarts.append(t)
        msg = self.app.start_voice()
        if "unavailable" in msg:
            self.app.face.notice = "Microphone problem. Run: pacman-ai setup-all"
            return "giving up"
        self.app.face.notice = ""
        self.app.audit.log("voice_restarted", why="the listening thread had stopped")
        return "restarted"


def todays_briefing(app, say_fn, now=time.time, hours=(4, 23)) -> bool:
    """Speak a short morning briefing the FIRST time PacMan starts each day (jarvis.briefing = false to turn off). True if it spoke."""
    if not app.cfg.get("jarvis.briefing", True):
        return False
    lt = time.localtime(now())
    today = time.strftime("%Y-%m-%d", lt)
    if app.cfg.get("jarvis.last_briefing") == today or not (hours[0] <= lt.tm_hour < hours[1]):
        return False
    try:
        from ..core import briefing
        said, _shown = briefing.build(app)
    except Exception:  # noqa: BLE001 - a briefing problem must never stop startup
        return False
    app.cfg.set("jarvis.last_briefing", today)
    text = (said if isinstance(said, str) else " ".join(said)).strip()     # build() returns the spoken text as ONE string
    if len(text) > 900:
        text = text[:900].rsplit(". ", 1)[0] + "."
    if text:
        say_fn(text)
    return bool(text)


def weekly_digest(app, say_fn, now=time.time) -> bool:
    """On the first start of the chosen weekday (default Monday), also speak the week in review. digest.weekly = false to turn off."""
    try:
        from ..core import digest
        if not digest.weekly_due(app.cfg, now()):
            return False
        spoken, _full = digest.weekly(app, now())
    except Exception:  # noqa: BLE001 - never block startup
        return False
    digest.mark_weekly(app.cfg, now())
    say_fn(spoken)
    return True


def first_run_offer(app, say_fn) -> bool:
    """Once, ever: if it doesn't know your voice yet, say how to teach it (hands-free)."""
    if app.cfg.get("jarvis.offered_enroll"):
        return False
    try:
        from ..security.voiceprint import VoicePrint
        if VoicePrint().enrolled():
            return False
    except Exception:  # noqa: BLE001
        return False
    app.cfg.set("jarvis.offered_enroll", True)
    say_fn("If you want me to obey only your voice, say: learn my voice.")
    return True


# ---------------------------------------------------------------------------- run
def run(app, open_mic: bool = False, screen: bool = True, fullscreen: bool = True, say=print, popen=subprocess.Popen) -> int:
    from .hud import HudServer
    if not claim_pid():
        say("PacMan is already running (pacman-ai jarvis --stop to stop it).")
        return 1
    stop = app.quit_event
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    hud = None
    proc = None
    profile = None
    try:
        if open_mic:
            app.cfg.set("voice.open_mic", True)
        browser = find_browser(str(app.cfg.get("face.browser", "") or "")) if screen else ("none", "")
        problems = preflight(app, browser if screen else ("none", ""), have_display() or not screen, _daemon_active())
        for p in problems:
            say("  " + p.line())
        app.face.notice = notice_for(problems)
        app.start_services(security=True, automation=True, api=False)
        app.prewarm()                                   # load the model while the screen comes up
        app.narrator.active = True
        app.announcer.active = True
        app.cfg.set("voice.enabled", True)
        started = app.start_voice()
        say("  " + started)
        hud = HudServer(app, port=None)
        try:
            hud.start()
        except OSError:
            hud = HudServer(app, port=0)
            hud.start()
        say(f"  face: {hud.face_url().split('?')[0]}")
        if app.voice and getattr(app.voice, "listening", False) is False and "unavailable" not in started:
            time.sleep(0.5)
        watchdog = Watchdog(app)
        if app.voice and app.voice.engine() != "none" and not app.face.notice:
            app.voice.speak("PacMan online.", follow=False)
            if getattr(app.voice, "listening", False) or "voice on" in started:
                watchdog.expect()
            threading.Thread(target=lambda: (todays_briefing(app, lambda t: app.voice.speak(t, follow=False)),
                                             weekly_digest(app, lambda t: app.voice.speak(t, follow=False)),
                                             first_run_offer(app, lambda t: app.voice.speak(t, follow=False))), name="greeting", daemon=True).start()
        if screen and browser and browser[0] != "none":
            profile = tempfile.mkdtemp(prefix="pacman-face-")
            import re as _re
            m = _re.match(r"^\s*(\d{3,5})\s*[x,]\s*(\d{3,5})\s*$", str(app.cfg.get("face.size", "") or ""))
            size = (int(m.group(1)), int(m.group(2))) if m else screen_size()
            cmd = browser_command(browser[0], browser[1], hud.face_url(), profile, fullscreen, size=size)
            proc = popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            say("  Close the screen with Alt+F4 (PacMan keeps listening) - or say \"quit PacMan\". Stop everything: pacman-ai jarvis --stop")
        elif screen:
            say("  (no browser, so no screen - voice only)")
        beat = 0
        while not stop.wait(1.0):
            beat += 1
            if beat % 5 == 0:
                try:
                    watchdog.tick()
                except Exception:  # noqa: BLE001
                    pass
            if proc is not None and proc.poll() is not None:
                say("  the screen was closed - still listening. (say \"quit PacMan\" to stop)")
                proc = None
        return 0
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
        if hud:
            hud.stop()
        app.stop_services()
        if profile:
            shutil.rmtree(profile, ignore_errors=True)
        release_pid()


def _daemon_active() -> bool:
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "pacman-daemon.service"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() == "active"
    except (OSError, subprocess.TimeoutExpired):
        return False
