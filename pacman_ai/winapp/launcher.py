"""Pakman.exe entry point: double-click and it just works. No terminal, no arguments needed.

    Pakman.exe                  open the app (starts everything: AI link, voice, security, GUI)
    Pakman.exe --background     start in the tray without opening the window (what 'start with Windows' uses)
    Pakman.exe --pm-helper ...  internal: the audio recorder/player child processes
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path


def _message_box(title: str, text: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text[:1500], title, 0x10)
    except Exception:  # noqa: BLE001
        pass


def open_gui(url: str, profile_dir: str, wait: bool = False, size: str = "1280,820", pos: str = ""):
    """Show the app in its own window. Returns an object with .alive() (or None if it can't tell)."""
    for exe in _edge_candidates():
        try:
            p = subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={profile_dir}", f"--window-size={size}", *( [f"--window-position={pos}"] if pos else [] ), "--no-first-run",
                                  "--disable-features=Translate", "--autoplay-policy=no-user-gesture-required"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return p
        except OSError:
            continue
    try:
        os.startfile(url)                                  # noqa: S606 - the default browser, as a last resort
    except Exception:  # noqa: BLE001
        pass
    return None


def _edge_candidates() -> list[str]:
    out = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            out.append(os.path.join(base, r"Microsoft\Edge\Application\msedge.exe"))
            out.append(os.path.join(base, r"Google\Chrome\Application\chrome.exe"))
    return [p for p in out if os.path.isfile(p)]


class Runtime:
    """Owns the running Pakman: services, voice, server, window, tray."""

    def __init__(self, background: bool = False):
        self.background = background
        self.app = self.hud = self.gui = self.tray = None
        self.window = None
        self.hotkey = None
        self.stop = threading.Event()
        self._lock = None

    # ------------------------------------------------------------------ start
    def start(self) -> bool:
        from .. import paths
        from ..compat import patch_popen_hidden, try_lock_file
        patch_popen_hidden()
        self._lock = try_lock_file(paths.file("app.lock"))
        if self._lock is None:                             # already running: just bring its window up
            self._show_existing()
            return False
        try:                                               # a background worker from the last quit hands its jobs back
            from . import worker as _worker
            _worker.hand_over(paths.home())
        except Exception:  # noqa: BLE001
            pass
        from ..cli import make_app
        from ..interface.hud import HudServer
        from . import platform as P
        from .gui import GuiApi
        from . import selfrepair
        crashed = selfrepair.begin()
        self.app = make_app(prompt_vault=False)
        from ..computer import web as _web
        _web.BROWSER_SEARCH = self.app._browser_search          # when search engines block scripts, search in a hidden Edge window
        if crashed:
            self.app.audit.log("recovered_from_crash", note="the last run did not shut down cleanly; running the startup repair")
        for line in P.first_run(self.app.cfg):
            self.app.audit.log("first_run", note=line)
        self.app.cfg.set("hud.allow_actions", True)
        self.app.start_services(security=True, automation=True, api=False)
        self.hud = HudServer(self.app)
        self.hud.start()
        self.gui = GuiApi(self.app, self.hud, on_quit=self.quit, on_hide=self.hide)
        from .morning import Morning
        self.morning = Morning(self.gui, on_show=self.bring_up)
        self.morning.start()
        self.app.bus.subscribe(self._notify)
        threading.Thread(target=self._bring_up_ai_and_voice, daemon=True, name="pacman-startup").start()
        threading.Thread(target=self._repair, daemon=True, name="pacman-repair").start()
        from .tray import Tray
        self.tray = Tray(self.show, self.quit, lambda: self.app.guardian.emergency_stop("tray"), self._toggle_listen,
                         lambda: bool(self.app.cfg.get("voice.enabled")))
        has_tray = self.tray.start()
        self._start_hotkey()
        self._start_awareness()
        self._start_orb()
        hidden = has_tray and (self.background or bool(self.app.cfg.get("app.start_minimized", False)))
        if not hidden:                                     # no tray means no way to get a hidden window back, so it is always shown then
            self.show()
        return True

    def _repair(self) -> None:
        from . import selfrepair
        try:
            for line in selfrepair.startup_check(self.app, self.gui):
                self.app.audit.log("self_repair", note=line)
        except Exception:  # noqa: BLE001
            pass

    def _bring_up_ai_and_voice(self) -> None:
        from . import platform as P
        try:
            ok, msg = P.start_ollama(self.app.cfg)
            self.app.audit.log("ollama", ok=ok, note=msg)
            if ok:
                try:                                       # build the file index in the background (only changed files are re-read after the first time)
                    threading.Thread(target=self.app.fileindex.index_all, daemon=True, name="pacman-index").start()
                except Exception:  # noqa: BLE001
                    pass
                try:                                       # no good model for this GPU yet: fetch the right one in the background
                    self.app.audit.log("auto_brain", note=self.gui.auto_brain())
                except Exception as e:  # noqa: BLE001
                    self.app.audit.log("auto_brain", ok=False, note=str(e)[:120])
                for b in self.app.router.backends.values():
                    getattr(b, "prewarm", lambda: None)()
        except Exception as e:  # noqa: BLE001
            self.app.audit.log("ollama", ok=False, note=str(e)[:120])
        try:
            if self.app.cfg.get("voice.enabled", True):
                self.app.start_voice()
        except Exception as e:  # noqa: BLE001
            self.app.audit.log("voice_start_failed", error=str(e)[:200])

    # ------------------------------------------------------------------ window
    def url(self) -> str:
        return f"http://127.0.0.1:{self.hud.port}/app?token={self.hud.token}"

    def show(self) -> None:
        from .. import paths
        if self.window is not None and getattr(self.window, "poll", lambda: 1)() is None:
            return                                          # still open
        self.window = open_gui(self.url(), str(paths.sub("webview-profile")))
        if self.window is not None:
            threading.Thread(target=self._watch_window, daemon=True).start()

    def _watch_window(self) -> None:
        w = self.window
        w.wait()
        if self.stop.is_set():
            return
        if self.tray and self.tray.icon and self.app.cfg.get("app.close_to_tray", True):
            return                                          # keep listening in the tray
        self.quit()

    def bring_up(self) -> None:
        """Open the window if it's closed, and bring it to the front if it's behind other windows."""
        self.show()
        if os.name == "nt":
            try:
                from . import desktop_win
                time.sleep(1.5)
                desktop_win.focus("Pakman")
            except Exception:  # noqa: BLE001 - not finding the window is fine
                pass

    def hide(self) -> None:
        if self.window is not None and self.window.poll() is None:
            self.window.terminate()

    def _show_existing(self) -> None:
        from .. import paths
        from ..interface import hud
        try:
            import json
            port = int(json.loads(paths.file("config.json").read_text(encoding="utf-8")).get("hud", {}).get("port", 8765))
        except Exception:  # noqa: BLE001
            port = 8765
        open_gui(f"http://127.0.0.1:{port}/app?token={hud.load_token(create=False)}", str(paths.sub("webview-profile")))

    # ------------------------------------------------------------------ misc
    def _start_hotkey(self) -> None:
        combo = str(self.app.cfg.get("app.hotkey", "ctrl+alt+space") or "")
        if not combo:
            return
        from .hotkey import Hotkey
        self.hotkey = Hotkey(combo, self._summon, on_hold=self._hold_down, on_release=self._hold_up)   # a tap still summons
        ok = self.hotkey.start()
        self.app.audit.log("hotkey", combo=combo, ok=ok, note=self.hotkey.error)

    def _hold_down(self) -> None:
        """Held past a tap: hold-to-talk, if it's on (Voice settings; read each time, so the switch works at once)."""
        v = self.app.voice
        if v is not None and getattr(v, "listening", False) and self.app.cfg.get("voice.hold_to_talk", True):
            v.hold_start()

    def _hold_up(self) -> None:
        v = self.app.voice
        if v is not None and getattr(v, "_held", False):
            v.hold_end()

    def show_mini(self) -> None:
        """The small floating bar (bottom centre of the screen): state, live caption, a text box and a stop button."""
        from .. import paths
        if getattr(self, "mini", None) is not None and getattr(self.mini, "poll", lambda: 1)() is None:
            return
        bw, bh = 680, 150
        self.mini = open_gui(self.url().replace("/app?", "/mini?"), str(paths.sub("webview-profile")), size=f"{bw},{bh}",
                             pos=mini_position(*primary_work_area(), bw, bh))

    def _summon(self) -> None:
        """The hotkey: bring up the mini-bar (or the full window, if app.hotkey_opens is "main") and take the next thing you say without the wake word."""
        if str(self.app.cfg.get("app.hotkey_opens", "mini")) == "main":
            self.show()
        else:
            self.show_mini()
        v = self.app.voice
        if v is not None:
            try:
                v.listen_now(15.0)
                self.app.bus.publish("voice_wake")
            except Exception:  # noqa: BLE001
                pass

    def _toggle_listen(self) -> None:
        on = not bool(self.app.cfg.get("voice.enabled"))
        self.gui.voice_action({"action": "start" if on else "stop"})

    def _notify(self, ev: dict) -> None:
        if self.tray and ev.get("kind") in ("alert", "reminder", "proactive") and not (self.window and self.window.poll() is None):
            self.tray.notify(str(ev.get("message") or ev.get("text") or ""))

    def _start_awareness(self) -> None:
        """Which window you're in (WinEvent hook, titles only, in memory). Settings switch turns it off live."""
        from .awareness import Awareness
        aw = Awareness(enabled=lambda: bool(self.app.cfg.get("awareness.enabled", True)))
        ok = aw.start()
        self.app.awareness = aw
        self.app.context.front_window = aw.section
        self.app.audit.log("awareness", ok=ok, note=aw.error)

    def _start_orb(self) -> None:
        """The always-on-top status pill (mic light, what Pakman is doing, STOP). Settings > Status orb hides/shows it live."""
        from .orb import Orb

        def stop_or_resume():
            if self.app.guardian.estopped:
                self.gui.ctl.resume()
            else:
                self.gui.ctl.emergency_stop()
        self.orb = Orb(self.gui.orb_state, stop_or_resume, self.show, visible=lambda: bool(self.app.cfg.get("app.orb", True)))
        ok = self.orb.start()
        self.app.audit.log("orb", ok=ok, note=self.orb.error)

    def quit(self) -> None:
        spawn = False
        try:
            from . import worker as _worker
            spawn = bool(self.app) and _worker.should_start(self.app)
        except Exception:  # noqa: BLE001
            spawn = False
        try:
            self.close()
            if spawn:                                       # Settings: keep my scheduled jobs running after I quit
                try:
                    if self._lock is not None:
                        self._lock.close()                 # the worker must see the app as gone
                    self.app.audit.log("worker_spawned", pid=_worker.spawn())
                except Exception as e:  # noqa: BLE001
                    self.app.audit.log("worker_spawn_failed", error=str(e)[:160])
        finally:
            try:
                from . import selfrepair
                selfrepair.end()
            except Exception:  # noqa: BLE001
                pass
            os._exit(0)

    def close(self) -> None:
        """Stop everything this runtime started (voice, web server, hotkey, orb, awareness, tray, window) without exiting.
        Each part is stopped on its own, so one that is already gone can't leave the others running."""
        self.stop.set()
        app = self.app
        steps = (lambda: getattr(self, "morning", None) and self.morning.stop(),
                 lambda: app and app.voice and app.voice.stop(),
                 lambda: app and app.stop_services(),
                 lambda: self.hud and self.hud.stop(),
                 lambda: self.hotkey and self.hotkey.stop(),
                 lambda: getattr(self, "orb", None) and self.orb.stop(),
                 lambda: getattr(app, "awareness", None) and app.awareness.stop(),
                 lambda: self.tray and self.tray.stop(),
                 lambda: self.window is not None and self.window.poll() is None and self.window.terminate())
        for step in steps:
            try:
                step()
            except Exception:  # noqa: BLE001
                pass

    def run_forever(self) -> None:
        while not self.stop.is_set():
            time.sleep(0.5)


def _run_tests(stage: Path) -> int:
    """Packaged-app test runner: stage/pacman_ai (the candidate code) is put ahead of the sealed copy, then stage/tests run."""
    import unittest
    from .. import overlay
    overlay.install(stage)
    sys.path.insert(0, str(stage))
    suite = unittest.defaultTestLoader.discover(str(stage / "tests"), top_level_dir=str(stage / "tests"))
    return 0 if unittest.TextTestRunner(verbosity=1, failfast=True).run(suite).wasSuccessful() else 1


def _ensure_std() -> None:
    """The packaged app is a windowed program, so Python may start with no stdout/stderr. If the caller redirected them (a script, a pipe), use them."""
    for name, fd, mode in (("stdout", 1, "w"), ("stderr", 2, "w")):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, open(fd, mode, encoding="utf-8", closefd=False))
            except OSError:
                pass
    if sys.stdin is None:                                  # the speaker helper reads the voice audio from stdin
        try:
            sys.stdin = open(0, "r", encoding="utf-8", closefd=False)
        except OSError:
            pass


def dpi_aware() -> bool:
    """Make Pakman per-monitor DPI-aware before anything reads a window or UI rectangle. It used to happen on the first mouse
    call - and the old mini-bar start-up happened to make that call - so rectangles read earlier were in scaled pixels while
    clicks were in real ones. One call, at start: every coordinate in the process is a real pixel."""
    try:
        from ..computer import mouse
        mouse._u32()
        return True
    except Exception:  # noqa: BLE001 - not Windows
        return False


def primary_work_area() -> tuple[tuple[int, int, int, int], int]:
    """(left, top, right, bottom) of the MAIN monitor without the taskbar, and the DPI those numbers are in.
    It used to centre the mini-bar on the whole virtual desktop: with two monitors it sat across the seam between them."""
    import ctypes
    from ctypes import wintypes
    try:
        u = ctypes.windll.user32
        r = wintypes.RECT()
        if not u.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):       # SPI_GETWORKAREA: the primary monitor
            raise OSError("no work area")
        try:
            dpi = int(u.GetDpiForSystem())                                   # 96 for a DPI-unaware caller, real DPI otherwise
        except Exception:  # noqa: BLE001 - Windows before 10 1607
            dpi = 96
        return (r.left, r.top, r.right, r.bottom), dpi or 96
    except Exception:  # noqa: BLE001 - not on Windows / no desktop
        return (0, 0, 1920, 1040), 96


def mini_position(work: tuple[int, int, int, int], dpi: int, bw: int, bh: int, margin: int = 16) -> str:
    """Edge's --window-position is in device-independent pixels, the work area is in the caller's pixels: at 150% scaling
    the raw numbers put the bar off the bottom-right of the screen. Bottom-centre of the main monitor, above the taskbar."""
    scale = max(1.0, float(dpi or 96) / 96.0)
    left, top, right, bottom = (int(v / scale) for v in work)
    x = left + max(0, (right - left - bw) // 2)
    y = max(top, bottom - bh - margin)
    return f"{x},{y}"


def start_in_documents(frozen: bool | None = None) -> str | None:
    """The installed app starts in whatever folder Windows picked: the install folder from the Start menu, System32 from
    'start with Windows'. A file you named without a folder ('save this as shopping.txt') then landed there - or was refused
    as a system path - and commands ran there. Like Notepad's default save place, the packaged app works in YOUR Documents
    (where Pakman also looks for your files). Dev runs keep their folder. Returns the folder it moved to, or None."""
    if not (getattr(sys, "frozen", False) if frozen is None else frozen):
        return None
    try:
        from ..paths import known_folder
        folder = known_folder("Documents")
        if not folder.is_dir():
            folder = Path.home()
        os.chdir(folder)
        return str(folder)
    except Exception:  # noqa: BLE001 - never stop Pakman starting over this
        return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _ensure_std()
    if "--pm-helper" in argv:                              # the packaged exe doubles as the audio helper
        rest = argv[argv.index("--pm-helper") + 1:]
        if rest[:1] == ["unittest"]:                       # self-improvement: run the tests against a staged copy of the code
            return _run_tests(Path.cwd())
        from . import audio
        return audio.main(rest)
    if "--pm-worker" in argv:                              # headless: your queued and scheduled jobs after you quit (winapp/worker.py)
        if getattr(sys, "frozen", False):
            try:
                from .. import overlay, paths
                overlay.install(paths.overlay_root())
            except Exception:  # noqa: BLE001
                pass
        start_in_documents()
        dpi_aware()
        from . import worker
        return worker.main()
    if getattr(sys, "frozen", False):                      # use any improved modules Pakman wrote for itself
        try:
            from .. import overlay, paths
            overlay.install(paths.overlay_root())
        except Exception:  # noqa: BLE001
            pass
    if "--selftest" in argv:
        from . import selftest
        code = selftest.run(argv[argv.index("--out") + 1] if "--out" in argv else None)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)                                    # the self-test must always end: a lingering helper thread must not keep the process alive
    if "--upgrade-check" in argv:                          # after installing over an older version: does the new one read YOUR data?
        from . import upgradecheck
        code = upgradecheck.run(argv[argv.index("--out") + 1] if "--out" in argv else None)
        sys.stdout.flush()
        os._exit(code)
    if "--version" in argv:
        from .. import __version__
        print(__version__)
        if "--out" in argv:                                # also write it to a file: the most reliable way for scripts to read it
            Path(argv[argv.index("--out") + 1]).write_text(__version__, encoding="utf-8")
        return 0
    try:                                                   # unexpected crashes (any thread) are written to crash.log in the data folder
        from .. import selftest as _st
        _st.install_crash_handlers()
    except Exception:  # noqa: BLE001
        pass
    start_in_documents()
    dpi_aware()
    try:
        rt = Runtime(background="--background" in argv)
        if rt.start():
            rt.run_forever()
        return 0
    except Exception:  # noqa: BLE001
        text = traceback.format_exc()
        try:                                             # the same crash log as every other crash: ADDED to (an earlier crash
            from ..selftest import log_crash             # stays), and REDACTED (a key in an error message never lands on disk)
            log_crash(*sys.exc_info(), "start-up")
        except Exception:  # noqa: BLE001
            pass
        from ..util import redact as _redact
        text = _redact(text)
        _message_box("Pakman couldn't start", "Pakman hit a problem while starting:\n\n" + text.splitlines()[-1] + "\n\nDetails were saved to crash.log in your Pakman data folder.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
