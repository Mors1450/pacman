"""Are you at your desk? Used for (1) listening without the wake word while you're there and (2) knowing when you've been at it too long.

Two signals, both local:
  * keyboard/mouse idle time (needs `xprintidle`; on Wayland-only setups it is unknown, and Pakman then assumes NOTHING)
  * optional webcam face check (`presence.camera`, OFF by default; needs python3-opencv). It grabs ONE frame every few seconds, looks for a face,
    throws the frame away at once and keeps nothing. Your webcam light will blink while it is on - that's the honest signal.

`desk_minutes()` is how long you've been continuously at it (a 5-minute idle gap counts as a break)."""
from __future__ import annotations

import os
import shutil
import threading
import time


class Presence:
    def __init__(self, cfg, idle=None, now=time.time, face=None):
        self.cfg, self.now = cfg, now
        self._idle = idle
        self._face = face or self._opencv_face
        self.last_idle: float | None = None
        self.last_sample = 0.0
        self.desk_since: float | None = None
        self.last_break = now()
        self.face_seen = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._face_next = 0.0

    # ---- signals
    def idle_known(self) -> bool:
        return self._idle is not None or os.name == "nt" or bool(shutil.which("xprintidle"))

    def _idle_secs(self) -> float | None:
        if self._idle is not None:
            try:
                return float(self._idle())
            except Exception:  # noqa: BLE001
                return None
        if os.name != "nt" and not shutil.which("xprintidle"):
            return None
        from . import clipboard
        try:
            return float(clipboard.idle_seconds())
        except Exception:  # noqa: BLE001
            return None

    def _opencv_face(self) -> bool:
        try:
            import cv2
        except ImportError:
            return False
        cap = cv2.VideoCapture(0)
        try:
            ok, frame = cap.read()
            if not ok:
                return False
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            return len(casc.detectMultiScale(gray, 1.2, 5, minSize=(60, 60))) > 0
        finally:
            cap.release()

    def sample(self) -> dict:
        t = self.now()
        idle = self._idle_secs()
        self.last_idle, self.last_sample = idle, t
        if self.cfg.get("presence.camera", False) and t >= self._face_next:
            self._face_next = t + float(self.cfg.get("presence.camera_secs", 20))
            try:
                if self._face():
                    self.face_seen = t
            except Exception:  # noqa: BLE001
                pass
        active = self.at_desk()
        gap = float(self.cfg.get("presence.break_idle_secs", 300))
        if idle is not None and idle >= gap and not (t - self.face_seen < 60):
            if self.desk_since is not None:
                self.last_break = t
            self.desk_since = None
        elif active and self.desk_since is None:
            self.desk_since = t - (idle or 0)
        return {"idle": idle, "at_desk": active, "desk_minutes": self.desk_minutes()}

    def at_desk(self) -> bool | None:
        """True / False, or None when there is no way to know (then nothing that depends on presence should switch on)."""
        t = self.now()
        thr = float(self.cfg.get("presence.desk_secs", 120))
        if self.cfg.get("presence.camera", False) and t - self.face_seen < float(self.cfg.get("presence.camera_secs", 20)) * 3:
            return True
        if self.last_idle is None or t - self.last_sample > 120:
            if self.last_idle is None and not self.cfg.get("presence.camera", False):
                return None
            return False if self.cfg.get("presence.camera", False) else None
        return self.last_idle < thr

    def desk_minutes(self) -> float:
        return 0.0 if self.desk_since is None else (self.now() - self.desk_since) / 60

    def minutes_since_break(self) -> float:
        return (self.now() - self.last_break) / 60

    # ---- background sampler (cheap: one xprintidle call every 30 s)
    def start(self) -> str:
        if not self.cfg.get("presence.enabled", True) or not (self.idle_known() or self.cfg.get("presence.camera", False)):
            return "presence sensing unavailable (install xprintidle)"
        if self._thread and self._thread.is_alive():
            return "presence sensing running"
        self._stop.clear()

        def loop():
            while not self._stop.wait(float(self.cfg.get("presence.interval", 30))):
                try:
                    self.sample()
                except Exception:  # noqa: BLE001
                    pass
        self.sample()
        self._thread = threading.Thread(target=loop, name="pacman-presence", daemon=True)
        self._thread.start()
        return "presence sensing started"

    def stop(self) -> None:
        self._stop.set()
