"""Companion: a private place to talk things through. It listens, reflects, asks one gentle question at a time, and can walk you through
calming exercises. It is NOT a therapist, doctor or crisis service, and it says so honestly. What it does that a friend can't: it's there at 3am.
Rules built in (deliberately):
  * CRISIS: if you mention suicide or hurting yourself, Pakman answers immediately with a fixed, caring message and real helplines. No AI model
    is involved in that reply, so it can't be talked out of it or get it wrong.
  * PRIVACY: these conversations are NOT saved to memory, training traces, skills, learning, the study list or the audit log (the log only
    records that a talk happened). The chat history lives in RAM and vanishes when you end the talk or restart. By default the reply is
    written by a model running on YOUR PC only; set companion.local_only false only if you accept sending them to the Claude API.
  * It encourages real people and professionals for anything persistent, and never diagnoses."""
from __future__ import annotations

import random
import re
import time
from collections import deque

CRISIS = re.compile(
    r"\b(kill(?:ing)? myself|suicid\w*|end(?:ing)? my life|end it all|take my (?:own )?life|want(?:ed)? to die|wanna die|wish i (?:was|were) dead|"
    r"don'?t want to (?:be alive|live|be here anymore|exist)|better off dead|no reason to (?:live|go on)|self[- ]?harm\w*|"
    r"hurt(?:ing)? myself|cut(?:ting)? myself|overdos\w*)\b", re.I)

CRISIS_REPLY = (
    "I'm really glad you told me, and I'm taking it seriously. I'm an AI, and you deserve a real person with you right now.\n\n"
    "• In the US: call or text 988 (Suicide & Crisis Lifeline), any time, or chat at 988lifeline.org.\n"
    "• Or text HOME to 741741 (Crisis Text Line).\n"
    "• If you might act on this, or you're in danger right now, call 911 or go to the nearest emergency room.\n"
    "• Outside the US, tell me your country and I'll help find the right number, or contact your local emergency services.\n\n"
    "Is there someone who can be with you right now, a family member, a friend, a neighbor? I'm staying right here with you in this conversation.")

WANTS = re.compile(
    r"^(?:i need to (?:talk|vent)|can we talk|can i talk to you|talk to me|let'?s talk|i want to talk|i just want to talk|i(?:'m| am) (?:feeling )?(?:so |really |very |kinda |a bit )?"
    r"(?:stressed|anxious|sad|lonely|depressed|overwhelmed|upset|scared|worried|down|hurting|exhausted|burnt out|burned out|panicking|nervous|angry)|"
    r"i feel (?:so |really |very |kinda )?(?:stressed|anxious|sad|lonely|depressed|overwhelmed|upset|scared|worried|down|alone|empty|hopeless|stuck|lost|like a failure)|"
    r"i(?:'ve| have) had (?:a )?(?:rough|bad|terrible|hard|awful) (?:day|week|night)|rough day|bad day|rough week|vent|"
    r"be my therapist|(?:therapy|therapist|counsell?ing|counsell?or) mode|i need (?:a )?therapist|talk mode|companion mode)", re.I)
TASKY = re.compile(r"\b(make|create|open|write|find|plan|quiz|remind|schedule|study|set up|build|search|research|buy|install|run|fix|draft|summari[sz]e)\b", re.I)
EXIT = re.compile(r"^(?:(?:ok(?:ay)?|alright|well|so|yeah|thanks?|thank you)[,. ]*)*(?:that'?s (?:enough|all)|i'?m (?:good|okay|ok|fine|better) now|back to work|exit talk mode|end (?:talk|chat) mode|stop talk mode|let'?s get back to work)", re.I)
PANIC = re.compile(r"\b(panic\w*|panic attack|can'?t breathe|hyperventilat\w*|heart is racing)\b", re.I)

SYSTEM = """You are Pakman in private companion mode: a warm, steady, honest presence for one person you know well.
- Listen first. Reflect what they said in your own words, name the feeling, then ask AT MOST ONE open, gentle question.
- Keep replies short (2-5 sentences) and natural - they may hear this spoken aloud. No lists, no headers, no lectures, no clinical jargon.
- Never diagnose, never claim to be a therapist, and be honest that you're an AI. You can help them think things through and suggest small, practical next steps if they ask.
- Don't just agree with everything: if a belief sounds harsh on themselves or distorted, gently offer another angle, without arguing.
- Encourage real-world support: friends, family, and a licensed therapist or doctor for anything persistent, heavy, or affecting sleep, eating, school or work.
- If they mention thoughts of suicide or self-harm, do not continue normally: tell them you care, give 988 (call/text in the US) and 911 for emergencies, and ask them to reach a real person.
- Never promise to keep secrets from authorities or make claims about confidentiality. Never give medical advice or dosing.
"""

REFLECT = {
    "stress": ("That sounds like a lot to carry at once.", "What's weighing on you most right now?"),
    "sad": ("I'm sorry, that sounds really heavy.", "Do you want to tell me what happened, or what it feels like?"),
    "lonely": ("Feeling alone is painful, and I'm glad you said it out loud.", "When did it start feeling this way?"),
    "anger": ("That's a lot of anger, and it makes sense to want to get it out.", "What set it off?"),
    "tired": ("It sounds like you've been running on empty.", "What's been draining you the most lately?"),
    "default": ("I'm here, and I'm listening.", "What's on your mind?"),
}
FEEL = {"stress": r"stress|anxi|overwhelm|worr|nervous|scared|panic|pressure", "sad": r"sad|down|depress|hopeless|empty|cry|hurt",
        "lonely": r"lonely|alone|isolated|no one", "anger": r"angry|mad|furious|pissed|annoyed|upset", "tired": r"tired|exhaust|burn|drained"}

EXERCISES = {
    "breathing": "Box breathing, about two minutes:\n1. Breathe in through your nose for 4 seconds.\n2. Hold for 4.\n3. Breathe out slowly through your mouth for 4.\n4. Hold for 4.\nRepeat 6 to 8 times. Let your shoulders drop on each exhale.",
    "grounding": "5-4-3-2-1 grounding:\nName 5 things you can see.\n4 things you can touch (feel them).\n3 things you can hear.\n2 things you can smell.\n1 thing you can taste.\nGo slowly. Your feet are on the floor, and you are here.",
    "panic": "You're safe, and this wave will pass. Let's slow it down together:\n1. Press your feet into the floor.\n2. Breathe in for 4, out for 6 (longer out-breath calms the body).\n3. Name 5 things you can see in the room.\nKeep going until your heart settles. If the chest pain is new or severe, or it doesn't ease, get medical help.",
    "thoughts": "Check a stressful thought:\n1. What exactly is the thought?\n2. What evidence supports it? What evidence doesn't?\n3. What would you say to a friend who thought this?\n4. What's a more balanced version?\n5. What is one small thing you can do next?",
    "sleep": "Wind-down for sleep:\n1. Screens away 30 minutes before bed.\n2. Dim the lights, cooler room.\n3. Write tomorrow's top 3 tasks so your mind can let go.\n4. 4-7-8 breathing: in 4, hold 7, out 8, four rounds.\nIf you can't sleep after 20 minutes, get up and do something quiet until you're sleepy.",
}


class Companion:
    def __init__(self, router, cfg, audit=None, db=None):
        self.router, self.cfg, self.audit = router, cfg, audit
        self.active, self.last_seen = False, 0.0
        self.history: deque = deque(maxlen=16)
        self.db = db
        if db:
            db.script("CREATE TABLE IF NOT EXISTS mood(id INTEGER PRIMARY KEY, ts REAL, score INTEGER, note TEXT);")

    # ---------------------------------------------------------------- detection
    @staticmethod
    def is_crisis(text: str) -> bool:
        return bool(CRISIS.search(text or ""))

    def wants(self, text: str) -> bool:
        t = (text or "").strip()
        return bool(WANTS.match(t)) and not TASKY.search(t)

    # ---------------------------------------------------------------- main entry
    def handle(self, text: str) -> str | None:
        """Returns a reply if this message belongs to companion mode, else None (normal Pakman)."""
        t = (text or "").strip()
        if self.active and time.time() - self.last_seen > 1800:
            self.end()
        if self.is_crisis(t):
            self._enter()
            if self.audit:
                self.audit.log("companion_crisis_response")
            return CRISIS_REPLY
        if self.active:
            if EXIT.match(t):
                self.end()
                return "Of course. I'm glad we talked, and I'm here any time you want to again. Back to work mode."
        elif not self.wants(t):
            return None
        else:
            self._enter()
        self.last_seen = time.time()
        if PANIC.search(t):
            return "I'm here. " + EXERCISES["panic"]
        return self.reply(t)

    def _enter(self) -> None:
        self.active, self.last_seen = True, time.time()
        if self.audit:
            self.audit.log("companion_talk_started")          # content is never logged

    def end(self) -> None:
        self.active = False
        self.history.clear()

    # ---------------------------------------------------------------- replying
    def reply(self, text: str) -> str:
        self.history.append({"role": "user", "content": text})
        local_only = bool(self.cfg.get("companion.local_only", True))
        try:
            comp = self.router.complete(list(self.history), SYSTEM, hint="normal", max_tokens=300, temperature=0.7, local_only=local_only)
            out = comp.text.strip() if comp.backend != "offline" else ""
        except Exception:
            out = ""
        if not out:
            out = self._fallback(text, local_only)
        self.history.append({"role": "assistant", "content": out})
        return out

    def _fallback(self, text: str, local_only: bool) -> str:
        kind = next((k for k, pat in FEEL.items() if re.search(pat, text, re.I)), "default")
        a, q = REFLECT[kind]
        note = ""
        if not any(h["role"] == "assistant" for h in self.history):
            note = (" (I don't have a private AI model running right now, so I can only listen in a simple way. Run `pacman-ai brain` for a real one"
                    + ("; or set companion.local_only to false if you're okay with these chats going to Claude" if local_only else "") + ".)")
        return f"{a} {q}{note}"

    # ---------------------------------------------------------------- mood log
    def log_mood(self, score: int, note: str = "") -> str:
        s = int(score)
        if not 1 <= s <= 10:
            raise ValueError("mood is 1 (very low) to 10 (great)")
        self.db.run("INSERT INTO mood(ts,score,note) VALUES(?,?,?)", (time.time(), s, note[:300]))
        tail = " That's a rough number. Want to talk about it? Just say 'I need to talk'." if s <= 3 else ""
        return f"Logged {s}/10." + tail

    def mood_report(self, days: int = 14) -> str:
        rows = self.db.query("SELECT * FROM mood WHERE ts>? ORDER BY ts", (time.time() - int(days) * 86400,))
        if not rows:
            return "No mood entries yet. Say: log my mood 6"
        v = [r["score"] for r in rows]
        avg = sum(v) / len(v)
        half = len(v) // 2
        trend = ""
        if len(v) >= 4:
            d = sum(v[half:]) / len(v[half:]) - sum(v[:half]) / len(v[:half])
            trend = " It's trending up." if d >= 1 else " It's trending down." if d <= -1 else " It's been steady."
        out = f"Last {days} days: {len(v)} entries, average {avg:.1f}/10 (low {min(v)}, high {max(v)}).{trend}"
        if len(v) >= 5 and avg <= 4:
            out += "\nYour average has been low for a while. That's worth telling a doctor, counselor or someone you trust, not just me."
        return out


def exercise(name: str) -> str:
    key = next((k for k in EXERCISES if k in (name or "").lower()), None)
    if not key:
        return "Exercises I know: " + ", ".join(EXERCISES) + "."
    return EXERCISES[key]
