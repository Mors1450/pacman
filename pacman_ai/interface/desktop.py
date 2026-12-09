"""The Pakman desktop window: a chat window with a microphone button, an always-visible STOP button, approval pop-ups, an optional
system-tray icon and an optional global push-to-talk hotkey.

Layout of this file (so it stays testable on a machine with no screen):
  DesktopController  - ALL the behaviour (sending, approvals, push-to-talk, emergency stop). Pure Python, unit-tested.
  Hotkey helpers     - parse "<ctrl>+<alt>+space" style strings.
  run_window()       - an optional legacy Tk view over the controller (Tk must be present in the Python install).
  start_tray()       - optional tray icon (needs `pip install pystray pillow`).
  start_hotkey()     - optional global hotkey (needs `pip install pynput`; X11 only - on Wayland bind `pacman-ai ptt` in your desktop's keyboard settings).
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

from ..security.approvals import Approver


@dataclass
class Message:
    who: str            # you | pacman | system | alert
    text: str
    ts: float = field(default_factory=time.time)


class GuiApprover(Approver):
    """Blocks the worker thread until the person answers in the window (or the timeout passes = decline)."""

    def __init__(self, controller: "DesktopController", timeout: float = 120.0):
        self.c, self.timeout = controller, timeout

    def request(self, req) -> bool:
        slot = {"req": req, "event": threading.Event(), "ok": False}
        self.c._approvals.put(slot)
        self.c._notify()
        slot["event"].wait(self.timeout)
        return bool(slot["ok"]) and slot["event"].is_set()


class DesktopController:
    def __init__(self, app, listen=None, speak=None):
        self.app = app
        self.messages: list[Message] = []
        self.busy = False
        self.listening = False
        self.listeners: list = []
        self._approvals: "queue.Queue[dict]" = queue.Queue()
        self._current: dict | None = None
        self._lock = threading.RLock()
        self.listen = listen                 # () -> str   (push-to-talk recogniser)
        self.speak = speak                   # (text) -> None
        self.approver = GuiApprover(self, float(app.cfg.get("desktop.approval_timeout", 120)))
        app.bus.subscribe(self._on_event)
        self.add("system", "Hi. Type a request, or press the microphone and speak.")

    # ---- messages
    def add(self, who: str, text: str) -> None:
        with self._lock:
            self.messages.append(Message(who, text))
            del self.messages[:-500]
        self._notify()

    def _notify(self) -> None:
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def _on_event(self, ev: dict) -> None:
        k = ev.get("kind")
        if k == "alert":
            self.add("alert", f"[{str(ev.get('sev', '')).upper()}] {ev.get('source')}: {ev.get('message')}")
        elif k == "reminder":
            self.add("alert", f"Reminder: {ev.get('text')}")
        elif k == "background_done":
            self.add("system", f"Background task finished: {ev.get('prompt')}\n{str(ev.get('result', ''))[:300]}")

    # ---- sending
    def submit(self, text: str, speak_answer: bool = False) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        with self._lock:
            if self.busy:
                self.add("system", "Still working on the last request - one moment (or press STOP).")
                return False
            self.busy = True
        self.add("you", text)
        threading.Thread(target=self._work, args=(text, speak_answer), daemon=True, name="pacman-desktop-ask").start()
        return True

    def _work(self, text: str, speak_answer: bool) -> None:
        try:
            res = self.app.ask(text, approver=self.approver, source="user")
            answer = res.answer or "I didn't come up with an answer that time. Ask again, or check that the AI engine is running."
            self.add("pacman", answer)
            if speak_answer and self.speak:
                self.speak(answer)
        except Exception as e:  # noqa: BLE001 - the window must survive any failure and say it in plain words
            from ..core.friendly import explain
            self.add("system", explain(e).text())
        finally:
            with self._lock:
                self.busy = False
            self._notify()

    # ---- push to talk
    def push_to_talk(self) -> bool:
        if self.listening:
            return False
        if not self.listen:
            self.add("system", "Voice isn't set up. Run: pacman-ai voice-setup")
            return False
        self.listening = True
        self._notify()
        threading.Thread(target=self._ptt_work, daemon=True, name="pacman-desktop-ptt").start()
        return True

    def _ptt_work(self) -> None:
        try:
            text = self.listen()
        except Exception as e:  # noqa: BLE001
            from ..core.friendly import explain
            self.add("system", explain(e).text())
            text = ""
        finally:
            self.listening = False
            self._notify()
        if text:
            self.submit(text, speak_answer=True)
        else:
            self.add("system", "I didn't catch anything.")

    # ---- approvals
    def pending_approval(self) -> dict | None:
        """The approval request the window should be showing right now (or None)."""
        with self._lock:
            if self._current and self._current["event"].is_set():
                self._current = None
            if self._current is None:
                try:
                    self._current = self._approvals.get_nowait()
                except queue.Empty:
                    return None
            req = self._current["req"]
            return {"tool": req.tool, "summary": req.summary, "level": req.level, "reason": req.reason}

    def answer_approval(self, ok: bool) -> None:
        with self._lock:
            cur = self._current
            if cur is None:
                return
            cur["ok"] = bool(ok)
            cur["event"].set()
            self._current = None

    # ---- safety
    def emergency_stop(self) -> None:
        self.app.guardian.emergency_stop("desktop window")
        self.answer_approval(False)
        while True:                                  # decline everything waiting
            try:
                slot = self._approvals.get_nowait()
            except queue.Empty:
                break
            slot["ok"] = False
            slot["event"].set()
        self.add("alert", "EMERGENCY STOP is on. Nothing will run until you press Resume.")

    def resume(self) -> None:
        self.app.guardian.resume()
        self.add("system", "Emergency stop lifted.")

    def status_line(self) -> str:
        s = []
        s.append("STOPPED" if self.app.guardian.estopped else ("listening…" if self.listening else ("thinking…" if self.busy else "ready")))
        s.append(self.app.router.active_label())
        try:
            d = self.app.focus.active()
            if d:
                s.append(self.app.focus.status().replace("Focus: ", "focus "))
        except Exception:  # noqa: BLE001
            pass
        return "  ·  ".join(s)


# ---------------------------------------------------------------------------- hotkey
_MODS = {"ctrl": "<ctrl>", "control": "<ctrl>", "alt": "<alt>", "shift": "<shift>", "super": "<cmd>", "win": "<cmd>", "cmd": "<cmd>", "meta": "<cmd>"}
_NAMED = {"space", "enter", "tab", "esc", "backspace"} | {f"f{i}" for i in range(1, 13)}


def parse_hotkey(text: str) -> str:
    """'Ctrl+Alt+Space' -> '<ctrl>+<alt>+<space>' (pynput format). Raises ValueError for anything unsafe or unusable."""
    parts = [p.strip().lower() for p in str(text or "").replace(" ", "").split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError("use at least one modifier and a key, e.g. Ctrl+Alt+Space")
    mods, key = parts[:-1], parts[-1]
    out = []
    for m in mods:
        t = m.strip("<>")
        if t not in _MODS:
            raise ValueError(f"unknown modifier '{m}' (use ctrl, alt, shift or super)")
        out.append(_MODS[t])
    k = key.strip("<>")
    if k in _NAMED:
        out.append(f"<{k}>")
    elif len(k) == 1 and k.isalnum():
        out.append(k)
    else:
        raise ValueError(f"unknown key '{key}'")
    if len(set(out)) != len(out):
        raise ValueError("repeated key in the hotkey")
    return "+".join(out)


def start_hotkey(controller: DesktopController, text: str):
    """Global push-to-talk key (needs pynput + an X11 session). Returns the listener, or a string explaining why not."""
    try:
        combo = parse_hotkey(text)
    except ValueError as e:
        return f"hotkey not set: {e}"
    try:
        from pynput import keyboard
    except ImportError:
        return "hotkey needs pynput: pip install --user --break-system-packages pynput   (or bind `pacman-ai ptt` in your desktop's keyboard shortcuts)"
    try:
        h = keyboard.GlobalHotKeys({combo: controller.push_to_talk})
        h.daemon = True
        h.start()
        return h
    except Exception as e:  # noqa: BLE001 - Wayland and some sessions refuse global key capture
        return f"couldn't capture the hotkey here ({type(e).__name__}). On Wayland, bind `pacman-ai ptt` in your desktop's keyboard shortcuts instead."


def start_tray(controller: DesktopController, show, quit_):
    """Tray icon with Show / Stop / Quit. Needs pystray + pillow; returns the icon or a string explaining why not."""
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError:
        return "no tray icon (optional): pip install --user --break-system-packages pystray pillow"
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=(255, 214, 0, 255))
    d.pieslice((4, 4, 60, 60), 20, 340, fill=(255, 214, 0, 255))
    d.polygon([(32, 32), (60, 14), (60, 50)], fill=(0, 0, 0, 0))
    menu = pystray.Menu(pystray.MenuItem("Show Pakman", lambda: show(), default=True),
                        pystray.MenuItem("EMERGENCY STOP", lambda: controller.emergency_stop()),
                        pystray.MenuItem("Resume", lambda: controller.resume()),
                        pystray.MenuItem("Quit", lambda: quit_()))
    icon = pystray.Icon("pacman", img, "Pakman", menu)
    threading.Thread(target=icon.run, daemon=True, name="pacman-tray").start()
    return icon


# ---------------------------------------------------------------------------- the Tk window
def run_window(app) -> int:
    try:
        import tkinter as tk
        from tkinter import messagebox, scrolledtext
    except ImportError:
        print("  The optional Tk window is unavailable in this Python install.\n  Opening the web dashboard instead (pacman-ai hud)...")
        from .. import cli
        return cli.cmd_hud(type("A", (), {"port": None})())

    from .voice import Voice
    voice = None
    if app.cfg.get("voice.enabled") or app.cfg.get("desktop.voice", True):
        voice = Voice(app.cfg, lambda t: None, app.bus, app.notifier)
        if not voice.check()[0]:
            voice = None
    ctl = DesktopController(app, listen=(voice.listen_once if voice else None), speak=(voice._say_now if voice else None))
    app.start_services(security=True, automation=True, api=False)

    root = tk.Tk()
    root.title("Pakman")
    root.geometry("760x560")
    root.configure(bg="#10121a")
    log = scrolledtext.ScrolledText(root, wrap="word", bg="#10121a", fg="#e8eaf2", insertbackground="#ffd600", relief="flat",
                                    font=("DejaVu Sans", 11), padx=12, pady=10, state="disabled")
    log.pack(fill="both", expand=True)
    for tag, color in (("you", "#ffd600"), ("pacman", "#8be9fd"), ("system", "#9aa0b4"), ("alert", "#ff6b6b")):
        log.tag_config(tag, foreground=color)
    bar = tk.Frame(root, bg="#10121a")
    bar.pack(fill="x", padx=10, pady=8)
    entry = tk.Entry(bar, bg="#1b1f2e", fg="#ffffff", insertbackground="#ffd600", relief="flat", font=("DejaVu Sans", 12))
    entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
    status = tk.Label(root, text="", bg="#10121a", fg="#9aa0b4", anchor="w", font=("DejaVu Sans", 9))
    status.pack(fill="x", padx=12, pady=(0, 6))

    def send(_=None):
        if ctl.submit(entry.get()):
            entry.delete(0, "end")
    tk.Button(bar, text="Send", command=send, bg="#ffd600", fg="#000000", relief="flat", padx=12).pack(side="left", padx=2)
    mic = tk.Button(bar, text="🎤", command=ctl.push_to_talk, bg="#1b1f2e", fg="#ffffff", relief="flat", padx=10)
    mic.pack(side="left", padx=2)
    tk.Button(bar, text="STOP", command=ctl.emergency_stop, bg="#d62828", fg="#ffffff", relief="flat", padx=10).pack(side="left", padx=2)
    tk.Button(bar, text="Resume", command=ctl.resume, bg="#1b1f2e", fg="#ffffff", relief="flat", padx=8).pack(side="left", padx=2)
    entry.bind("<Return>", send)
    entry.focus_set()
    shown = [0]

    def refresh():
        with ctl._lock:
            msgs = list(ctl.messages)
        if len(msgs) != shown[0]:
            log.config(state="normal")
            for m in msgs[shown[0]:]:
                label = {"you": "You", "pacman": "Pakman", "system": "·", "alert": "!"}[m.who]
                log.insert("end", f"{label}: ", m.who)
                log.insert("end", m.text + "\n\n", m.who)
            log.config(state="disabled")
            log.see("end")
            shown[0] = len(msgs)
        status.config(text=ctl.status_line())
        mic.config(bg="#d62828" if ctl.listening else "#1b1f2e")
        req = ctl.pending_approval()
        if req:
            ok = messagebox.askyesno("Pakman wants to do something",
                                     f"{req['summary']}\n\nRisk level {req['level']}: {req['reason']}\n\nAllow it?", parent=root)
            ctl.answer_approval(ok)
        root.after(250, refresh)

    def show():
        root.after(0, lambda: (root.deiconify(), root.lift()))

    def quit_():
        root.after(0, root.destroy)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    tray = start_tray(ctl, show, quit_)
    if isinstance(tray, str):
        ctl.add("system", tray)
    hk = app.cfg.get("desktop.hotkey", "Ctrl+Alt+Space")
    if hk:
        res = start_hotkey(ctl, hk)
        ctl.add("system", f"Push-to-talk hotkey: {hk}" if not isinstance(res, str) else res)
    refresh()
    try:
        root.mainloop()
    finally:
        app.stop_services()
    return 0
