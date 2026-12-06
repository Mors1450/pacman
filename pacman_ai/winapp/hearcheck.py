""""Can you hear me?" - the guided fix for "I can't hear Pakman".

A program can't hear its own speakers, so the only reliable judge is you. Pakman says a line, you press Yes or No:
No -> it tries the next way of talking (the plain Windows voice, then the nicer voice on each of your speakers one by one),
Yes -> it keeps that and never asks again. Windows mute and a very low master volume are fixed first.
The steps are plain data (`options`) so they are tested without sound hardware."""
from __future__ import annotations

import os
import threading

SKIP = ("sound mapper", "primary sound", "stereo mix", "virtual", "cable", "voicemeeter", "steam streaming")


def options(outputs: list, piper: bool) -> list[dict]:
    """The ways to try, in order. outputs: [{"name":..., "virtual":...}] from audio.list_devices()."""
    opts = []
    if piper:
        opts.append({"label": "my normal voice on your default speakers", "windows_voice": False, "output": "auto"})
    opts.append({"label": "the Windows voice", "windows_voice": True, "output": "auto"})
    if piper:
        seen = set()
        for o in outputs or []:
            name = str(o.get("name", "")).strip()
            low = name.lower()
            if not name or o.get("virtual") or any(s in low for s in SKIP) or low in seen:
                continue
            seen.add(low)
            opts.append({"label": f"my normal voice on {name}", "windows_voice": False, "output": name})
    return opts[:8]


class HearCheck:
    def __init__(self, app, say=None, outputs_fn=None, piper_fn=None):
        self.app = app
        self.say = say or self._say
        self.outputs_fn = outputs_fn or self._outputs
        self.piper_fn = piper_fn or self._piper
        self.opts: list[dict] = []
        self.i = 0
        self.active = False
        self.message = ""
        self.lock = threading.Lock()
        self._before: tuple | None = None

    # ---------------------------------------------------------------- real-world hooks (replaced in tests)
    @staticmethod
    def _outputs() -> list:
        if os.name != "nt":
            return []
        try:
            from . import audio
            return audio.list_devices().get("outputs", [])
        except Exception:  # noqa: BLE001
            return []

    def _voices(self):
        return [v for v in (getattr(self.app, "voice", None), getattr(self.app, "_tts", None)) if v is not None]

    def _piper(self) -> bool:
        try:
            v = self.app.mouth()
            return bool(v.piper_model() and v._piper_bin())
        except Exception:  # noqa: BLE001
            return False

    def _say(self, text: str) -> None:
        v = self.app.voice if getattr(self.app, "voice", None) is not None else self.app.mouth()
        try:
            v.shut_up()
        except Exception:  # noqa: BLE001
            pass
        threading.Thread(target=v._say_now, args=(text,), daemon=True, name="pakman-hearcheck").start()

    def _fix_windows_volume(self) -> list[str]:
        done = []
        if os.name != "nt":
            return done
        try:
            from . import control_win
            if control_win.is_muted():
                control_win.set_mute(False)
                done.append("unmuted Windows")
            vol = control_win.get_volume()
            if vol is not None and vol < 25:
                control_win.set_volume(60)
                done.append("turned the Windows volume up to 60%")
        except Exception:  # noqa: BLE001
            pass
        try:                                              # Pakman itself muted / turned down in the Volume Mixer (Windows remembers that forever)
            from . import control_win
            r = control_win.app_volume(apply=True)
            if r.get("fixed"):
                done.append("found Pakman muted or turned down in the Windows Volume Mixer and turned it back up")
        except Exception:  # noqa: BLE001
            pass
        return done

    # ---------------------------------------------------------------- the steps
    def _apply(self, opt: dict) -> None:
        cfg = self.app.cfg
        cfg.set("voice.force_windows_voice", bool(opt["windows_voice"]))
        cfg.set("audio.output_device", opt["output"])
        if float(cfg.get("voice.volume", 1.0) or 1.0) < 0.8:
            cfg.set("voice.volume", 1.0)
        for v in self._voices():
            v.piper_failures = 0                          # give the nicer voice a fresh chance on the new speaker

    def _try_current(self) -> None:
        opt = self.opts[self.i]
        self._apply(opt)
        self.message = f"Testing {opt['label']} ({self.i + 1} of {len(self.opts)}). Did you hear me?"
        self.say("Testing. Can you hear me now? Press yes if you can.")

    def state(self) -> dict | None:
        if not self.active and not self.message:
            return None
        return {"active": self.active, "message": self.message, "step": self.i + 1, "of": len(self.opts)}

    def answer(self, what: str) -> dict:
        what = str(what or "").lower()
        with self.lock:
            if what == "start":
                cfg = self.app.cfg
                self._before = (cfg.get("voice.force_windows_voice", False), cfg.get("audio.output_device", "auto"))
                self.opts = options(self.outputs_fn(), self.piper_fn())
                self.i, self.active = 0, True
                fixed = self._fix_windows_volume()
                self._try_current()
                if fixed:
                    self.message = "I " + " and ".join(fixed) + ". " + self.message
                return self.state()
            if what == "dismiss":
                self.message = ""
                return {"active": False}
            if not self.active:
                return self.state() or {"active": False}
            if what == "yes":
                self.active = False
                self.app.cfg.set("voice.hear_confirmed", True)
                self.message = f"Great - I'll keep using {self.opts[self.i]['label']}."
                self.say("Great. I'll keep talking like this.")
                self._log("hear_check_ok", self.opts[self.i]["label"])
                return self.state()
            if what == "cancel":
                self.active = False
                if self._before:
                    self.app.cfg.set("voice.force_windows_voice", self._before[0])
                    self.app.cfg.set("audio.output_device", self._before[1])
                self.message = ""
                return {"active": False}
            if what == "no":
                self.i += 1
                if self.i < len(self.opts):
                    self._try_current()
                    return self.state()
                self.active = False
                self.i = len(self.opts) - 1
                self.app.cfg.set("voice.force_windows_voice", True)          # the safest choice to leave it on
                self.app.cfg.set("audio.output_device", "auto")
                self.message = ("I tried every speaker and you heard none of them. Open the Windows Volume Mixer (right-click the speaker "
                                "icon next to the clock) and check that Pakman isn't muted or turned all the way down there.")
                self._log("hear_check_failed", f"{len(self.opts)} options")
                return self.state()
            raise ValueError("answer start, yes, no, cancel or dismiss")

    def _log(self, event: str, what: str) -> None:
        try:
            self.app.audit.log(event, what=what)
        except Exception:  # noqa: BLE001
            pass
