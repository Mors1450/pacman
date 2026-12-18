"""Hands-free helpers: answer Pakman's questions out loud, and hear short progress updates while it works.

VOICE APPROVALS. When Pakman needs your OK it asks out loud ("... Say yes or no?") and the next sentence you say is the answer, no wake word.
  * "yes / okay / go ahead / do it" approves a normal-risk action; "no / cancel / stop / don't" refuses it. Anything else is NOT taken as a yes.
  * A HIGH-risk action needs the word "approve" or "confirm" ("approve it"); a plain "yes" gets "That one is high risk - say approve to allow it."
  * Silence is a no (the normal approval timeout), the emergency stop always wins, and only YOUR voice counts: other voices become guests
    and never reach this code. If a person on the phone/TV says "yes", the speaker check (voice.speaker_mode) is what protects you - without it
    this is only as safe as your room, so it asks for the stronger word on anything risky and you can turn the whole thing off (voice.approve_by_voice).
  * It only speaks the question when the microphone is actually listening; otherwise the request waits for the window / dashboard as before.

NARRATION. With `voice.narrate` on (the default on the Pakman screen), when it starts doing something that changes things it says a short
line ("Working: run a shell command."), at most one every few seconds. It reads the tool's DESCRIPTION, never the arguments, so it can't read
out a password or a path."""
from __future__ import annotations

import re
import threading
import time

from ..util import redact, short

YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|okay|ok|go ahead|do it|go for it|proceed|affirmative|that's fine|fine|please do|approve|approved|confirm|confirmed)\b", re.I)
STRONG = re.compile(r"\b(?:approve|approved|confirm|confirmed)\b", re.I)
NO = re.compile(r"^(?:no|nope|nah|cancel|stop|don't|do not|deny|denied|negative|never ?mind|abort|decline|refuse|absolutely not)\b", re.I)
HIGH = 3


def classify(text: str, level: int) -> str:
    """'yes' | 'no' | 'need_strong' | 'unclear'  -  what a spoken reply means for a request of this risk level."""
    t = (text or "").strip(" .!,?").lower()
    if not t:
        return "unclear"
    if NO.match(t):
        return "no"
    if re.search(r"\b(?:no|not|don't|never|cancel)\b", t) and not STRONG.search(t):
        return "unclear"                               # "yes but not that one" is not a yes
    if YES.match(t) or STRONG.search(t):
        if level >= HIGH and not STRONG.search(t):
            return "need_strong"
        return "yes"
    return "unclear"


class VoiceApprover:
    def __init__(self, broker, voice_fn, cfg, bus=None, audit=None):
        self.broker, self.voice_fn, self.cfg, self.bus, self.audit = broker, voice_fn, cfg, bus, audit
        self._lock = threading.Lock()
        self._asked: dict[int, float] = {}
        if bus:
            bus.subscribe(self._on_event)

    def enabled(self) -> bool:
        v = self.voice_fn()
        return bool(self.cfg.get("voice.approve_by_voice", True)) and v is not None and bool(getattr(v, "listening", False))

    def _on_event(self, ev: dict) -> None:
        if ev.get("kind") != "approval_request" or not self.enabled():
            return
        rid = ev.get("id")
        with self._lock:
            self._asked[rid] = time.time()
        what = short(redact(ev.get("summary") or ev.get("tool") or "something"), 120)
        high = int(ev.get("level") or 0) >= HIGH
        ask = (f"I need your approval: {what}. This one is high risk. Say approve, or no?" if high
               else f"I need your OK: {what}. Say yes or no?")
        try:
            self.voice_fn().speak(ask, follow=True)
        except Exception:  # noqa: BLE001 - never let a speech problem block the request
            pass

    def pending(self):
        return sorted(self.broker.pending(), key=lambda r: r.id)

    def handle(self, text: str) -> bool:
        """Called with every owner sentence. True = it was an answer to a question and has been dealt with (don't send it to the brain)."""
        if not self.cfg.get("voice.approve_by_voice", True):
            return False
        reqs = [r for r in self.pending() if r.id in self._asked]
        if not reqs:
            return False
        req = reqs[0]
        verdict = classify(text, req.level)
        v = self.voice_fn()
        if verdict == "unclear":
            if len(text.split()) <= 4:                         # a short mumble: ask again rather than act on it
                if v:
                    v.speak("Sorry - yes or no?", follow=True)
                return True
            return False                                       # a full new request: leave the approval waiting and treat it as a normal command
        if verdict == "need_strong":
            if v:
                v.speak("That one is high risk. Say approve to allow it, or no.", follow=True)
            return True
        ok = verdict == "yes"
        self.broker.resolve(req.id, ok)
        with self._lock:
            self._asked.pop(req.id, None)
        if self.audit:
            self.audit.log("voice_approval", id=req.id, tool=req.tool, approved=ok, level=req.level)
        if v:
            v.speak("Okay." if ok else "Cancelled.", follow=False)
        return True


class Narrator:
    """Short spoken progress lines while Pakman works (see the module docstring)."""

    def __init__(self, cfg, voice_fn, bus, gap: float = 6.0, now=time.time):
        self.cfg, self.voice_fn, self.gap, self.now = cfg, voice_fn, gap, now
        self._last = 0.0
        self.active = False                   # only on while hands-free voice is running
        bus.subscribe(self._on_event)

    def _on_event(self, ev: dict) -> None:
        if not self.active or ev.get("kind") != "tool_start" or not self.cfg.get("voice.narrate", True):
            return
        if int(ev.get("level") or 0) < 1:                    # reading/looking things up isn't worth interrupting for
            return
        v = self.voice_fn()
        if v is None or not getattr(v, "listening", False):
            return
        t = self.now()
        if t - self._last < self.gap:
            return
        self._last = t
        desc = re.sub(r"\s+", " ", str(ev.get("desc") or "")).strip(" .")
        words = desc.split()[:9]
        if not words:
            return
        try:
            v.speak("Working: " + " ".join(words).lower() + ".", follow=False)
        except Exception:  # noqa: BLE001
            pass


class VoiceEnroller:
    """Teaches Pakman your voice by talking you through it - no keyboard. It says each sentence, listens, checks it was clear enough, asks again if not.
    (The terminal version is `pacman-ai voice-enroll`; this is the same voiceprint, only collected by voice.)  Afterwards the only-my-voice check is
    switched on in 'soft' mode (other voices become limited guests) unless you had already chosen a mode."""

    def __init__(self, speak, record, voiceprint, cfg, sentences=None, audit=None):
        self.speak, self.record, self.vp, self.cfg, self.audit = speak, record, voiceprint, cfg, audit
        if sentences is None:
            from ..security.voiceprint import ENROLL_SENTENCES
            sentences = ENROLL_SENTENCES
        self.sentences = list(sentences)
        self.running = False

    def run(self) -> str:
        from ..security.voiceprint import MIN_ENROLL, features
        if self.running:
            return "Already learning your voice."
        self.running = True
        try:
            self.speak(f"Let's teach me your voice. I'll read {len(self.sentences)} sentences, one at a time. "
                       "Say each one in your normal voice, at your normal distance from the microphone.")
            got: list[bytes] = []
            for i, sent in enumerate(self.sentences, 1):
                for attempt in (1, 2):
                    self.speak(f"Sentence {i} of {len(self.sentences)}. Please say: {sent}" if attempt == 1 else "I didn't catch that clearly. Once more please: " + sent)
                    pcm = self.record()
                    if pcm and features(pcm) is not None:
                        got.append(pcm)
                        break
                else:
                    continue
            if len(got) < MIN_ENROLL:
                msg = (f"I only got {len(got)} clear sentences and need {MIN_ENROLL}. Check the microphone is close and try again: say 'learn my voice'.")
                self.speak(msg)
                return msg
            try:
                rep = self.vp.enroll(got)
            except ValueError as e:
                self.speak(str(e))
                return str(e)
            mode = str(self.cfg.get("voice.speaker_mode", "off")).lower()
            extra = ""
            if mode not in ("soft", "strict"):
                self.cfg.set("voice.speaker_mode", "soft")
                extra = " I'm now only taking full orders from your voice. Other voices can ask for the time, volume, music and stop."
            if self.audit:
                self.audit.log("voice_enrolled", sentences=rep.used)
            msg = f"Done. I learned your voice from {rep.used} sentences.{extra}"
            if rep.warnings:
                msg += " Note: " + rep.warnings[0]
            self.speak(msg)
            return msg
        finally:
            self.running = False


def in_quiet_hours(spec: str, now_struct) -> bool:
    """spec like '23:00-07:00' (crosses midnight fine); '' or junk = never quiet."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", spec or "")
    if not m:
        return False
    a, b = int(m.group(1)) * 60 + int(m.group(2)), int(m.group(3)) * 60 + int(m.group(4))
    cur = now_struct.tm_hour * 60 + now_struct.tm_min
    return (a <= cur < b) if a <= b else (cur >= a or cur < b)


class Announcer:
    """Says out loud what you'd otherwise only see as a notification: a background job or mission finished, a serious security alert.
    Quiet hours (`voice.quiet_hours`, default 23:00-07:00) silence everything except CRITICAL alerts; a gap and an hourly cap stop it chattering.
    Only active while hands-free voice is running, and only when the microphone loop is running."""

    def __init__(self, cfg, voice_fn, bus, now=time.time, gap: float = 8.0):
        self.cfg, self.voice_fn, self.now, self.gap = cfg, voice_fn, now, gap
        self.active = False
        self._last = 0.0
        self._stamps: list[float] = []
        bus.subscribe(self._on_event)

    def _line(self, ev: dict) -> tuple[str, bool] | None:
        k = ev.get("kind")
        addr = self.cfg.get("persona.address") or "sir"
        if k == "background_done":
            what = short(redact(str(ev.get("prompt") or "your task")), 60)
            return (f"{addr}, the background job {what} is done." if ev.get("status") == "done" else f"{addr}, the background job {what} failed."), False
        if k == "mission_done":
            return f"{addr}, the mission {short(redact(str(ev.get('goal') or '')), 60)} finished: {ev.get('status')}.", False
        if k == "alert" and str(ev.get("sev")) in ("high", "critical"):
            return f"Security alert: {short(redact(str(ev.get('message') or '')), 100)}", str(ev.get("sev")) == "critical"
        return None

    def _on_event(self, ev: dict) -> None:
        if not self.active or not self.cfg.get("voice.announce", True):
            return
        got = self._line(ev)
        v = self.voice_fn()
        if not got or v is None or not getattr(v, "listening", False):
            return
        text, critical = got
        t = self.now()
        if not critical:
            if in_quiet_hours(str(self.cfg.get("voice.quiet_hours", "23:00-07:00")), time.localtime(t)):
                return
            self._stamps = [s for s in self._stamps if t - s < 3600]
            if t - self._last < self.gap or len(self._stamps) >= int(self.cfg.get("voice.announce_per_hour", 12)):
                return
        self._last = t
        self._stamps.append(t)
        try:
            try:
                v.speak(text, follow=False, delivery="urgent" if critical else "")     # a critical alert is said concisely and directly
            except TypeError:                                                          # an older/simple speaker without delivery support
                v.speak(text, follow=False)
        except Exception:  # noqa: BLE001
            pass
