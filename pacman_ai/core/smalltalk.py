"""Instant small talk. "hello", "thanks", "how are you", "who are you", "good night", "tell me a joke" never need a language model:
sending them through one costs a full prompt (the persona, the rules and a dozen tool descriptions - thousands of tokens) just to say hi back,
which on a CPU is the difference between instant and twenty seconds.

Only WHOLE utterances count ("hello" yes; "hello, can you open firefox" no - that goes to the normal path). Replies vary, follow your
formality/verbosity sliders and the time of day, and never claim things Pakman can't back up. Acknowledgements like "ok" or "yes" are deliberately
NOT handled here: they are often the answer to a question Pakman just asked."""
from __future__ import annotations

import random
import re

W = r"(?:hey |hi |ok |okay |so |well |um |uh |please )*"
WAKE = r"(?:(?:hey |hi |ok |okay )?pac ?man[, ]*)?"


def _rx(p: str) -> re.Pattern:
    return re.compile(r"^" + WAKE + W + p + r"(?:[ ,]+(?:pac ?man|there|buddy|friend|mate))?[.!? ]*$", re.I)


GREET = _rx(r"(?:hello+|hi+|hey+|hiya|howdy|yo|sup|greetings|hello there|hi there|hey there)")
TIMED = _rx(r"good (morning|afternoon|evening|night)")
HOWARE = _rx(r"(?:how are you(?: doing| today| feeling)?|how(?:'s| is) it going|how(?:'s| is) everything|you (?:good|ok|okay|alright)|how do you do|what'?s up|what is up|sup|wassup|how(?:'re| are) things)")
THANKS = _rx(r"(?:thanks+(?: a lot| so much| again| pac ?man)?|thank you(?: so much| very much| again| pac ?man)?|thx|ty|cheers|much appreciated|appreciate it|nice one|many thanks)")
PRAISE = _rx(r"(?:good (?:job|work|boy)|well done|great job|nice work|nice job|you(?:'re| are) (?:the best|awesome|great|amazing|brilliant|good)|that was (?:great|perfect|awesome|brilliant)|perfect|brilliant|awesome|love it|excellent)")
BYE = _rx(r"(?:bye+|goodbye|good bye|see you(?: later| soon| tomorrow)?|see ya|later|catch you later|talk to you later|i'?m (?:off|leaving|going now)|cya|farewell)")
NIGHT = _rx(r"(?:night|nighty night|sleep well|going to (?:bed|sleep)|i'?m (?:going to|off to) (?:bed|sleep))")
WHO = _rx(r"(?:who are you|what are you|what(?:'s| is) your name|introduce yourself|tell me about yourself|what should i call you)")
THERE = _rx(r"(?:are you (?:there|here|awake|listening|alive|working|up)|you (?:there|awake|listening)|can you hear me|do you hear me|hello\?+ ?are you there|test(?:ing)?(?: one two| 1 2| 1 2 3)?|mic check|is this (?:thing )?on|are you ready)")
JOKE = _rx(r"(?:tell me (?:a|another|one more) joke|(?:got|know) any jokes|make me (?:laugh|smile)|say something funny|another one|one more joke|joke)")
CAN = _rx(r"(?:what can you do|what do you do|how can you help(?: me)?|what are your (?:abilities|skills|features|capabilities)|help me|help|what can i ask you|what can i say|show me what you can do)")
SORRY = _rx(r"(?:sorry|my bad|my mistake|apologies|oops)")
WELCOME = _rx(r"(?:you(?:'re| are) welcome|no problem|no worries|anytime|don'?t mention it)")

JOKES = [
    "I'd tell you a UDP joke, but you might not get it.",
    "There are ten kinds of people: those who understand binary, and those who don't.",
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I would tell you a joke about the cloud, but it's all over the place.",
    "A SQL query walks into a bar, sees two tables, and asks: may I join you?",
    "It works on my machine. Famous last words.",
    "Why did the developer go broke? He used up all his cache.",
    "There's no place like 127.0.0.1.",
    "Debugging: being the detective in a crime movie where you are also the murderer.",
    "I told my computer I needed a break. It said: no problem, I'll go to sleep.",
    "Real programmers count from zero. So do I; that's why my first joke is number zero.",
    "To understand recursion, you must first understand recursion.",
]


class SmallTalk:
    def __init__(self, cfg):
        self.cfg = cfg
        self.rng = random.Random()
        self._last: dict[str, int] = {}
        self._jokes: list[int] = []

    # ---- helpers
    def _address(self) -> str:
        return str(self.cfg.get("persona.address") or "sir")

    def _pick(self, key: str, options: list[str]) -> str:
        """A different one each time (never the same twice in a row)."""
        i = self.rng.randrange(len(options))
        if len(options) > 1 and self._last.get(key) == i:
            i = (i + 1) % len(options)
        self._last[key] = i
        return options[i]

    def _formal(self) -> int:
        try:
            return int(self.cfg.get("style.formality", 6))
        except (TypeError, ValueError):
            return 6

    def _brief(self) -> bool:
        try:
            return int(self.cfg.get("style.verbosity", 4)) <= 2
        except (TypeError, ValueError):
            return False

    def _daypart(self, now: float | None) -> str:
        import time
        h = time.localtime(now if now is not None else time.time()).tm_hour
        return "morning" if 5 <= h < 12 else "afternoon" if h < 17 else "evening" if h < 22 else "night"

    def _joke(self) -> str:
        if not self._jokes:
            self._jokes = list(range(len(JOKES)))
            self.rng.shuffle(self._jokes)
        return JOKES[self._jokes.pop()]

    # ---- the replies
    def reply(self, text: str, now: float | None = None) -> str | None:
        t = (text or "").strip()
        if not t or len(t) > 60 or not self.cfg.get("brain.smalltalk", True):
            return None
        address = self._address()
        suffix = f", {address}" if address else ""
        casual, brief = self._formal() <= 4, self._brief()
        m = TIMED.match(t)
        if m:
            part = m.group(1).lower()
            if part in ("night", "morning"):
                return None                                      # briefing intent is handled by the instant command path
            return f"Good {part}{suffix}." if brief else f"Good {part}{suffix}. What can I do?"

        if GREET.match(t):
            dp = self._daypart(now)
            hello = "Hey" if casual else "Hello"
            if brief:
                return self._pick("g1", [f"{hello}{suffix}.", f"Ready when you are{suffix}."])
            return self._pick("greet", [
                f"{hello}{suffix}. What are we doing?",
                f"Hey. What can I help with?",
                f"Ready when you are{suffix}.",
                f"Hello. Good {dp}. What's on your mind?",
            ])

        if HOWARE.match(t):
            return self._pick("how", [
                "All systems running smoothly. What's up?",
                "Running smoothly. What can I do?",
                "All good here. How are you?",
            ] if not brief else ["All systems running smoothly.", "All good here."])

        if THANKS.match(t):
            return self._pick("thx", ["Anytime.", "No problem.", "Glad it helped.", "You got it."])
        if PRAISE.match(t):
            return self._pick("praise", ["Good. What's next?", "Nice. What's next?", "Glad that worked."])
        if WELCOME.match(t):
            return self._pick("wel", ["No problem.", "Right.", "Anytime."])
        if SORRY.match(t):
            return self._pick("sorry", ["No worries.", "It's fine. What happened?", "No problem."])
        if BYE.match(t):
            return self._pick("bye", ["See you later.", f"Until next time{suffix}.", "Later."])
        if NIGHT.match(t) and not re.search(r"going to|gonna|off to|good ?night", t, re.I):
            return self._pick("night2", ["Good night.", "Sleep well."])
        if WHO.match(t):
            name = self.cfg.get("name", "Pakman")
            return (f"I'm {name}, your personal assistant on this PC. I can work with your apps, files, "
                    "browser, music, research, code and multi-step tasks.")
        if THERE.match(t):
            return self._pick("there", ["I'm here and listening.", "I'm here. Audio's coming through.", "Ready."])
        if JOKE.match(t):
            return self._joke()
        if CAN.match(t):
            from .abilities import HIGHLIGHTS
            return ("I can control apps and windows, work with files and websites, play music, research topics, "
                    "write and test code, remember useful context, and run multi-step jobs. Tell me the outcome "
                    "you want; you don't need special commands. Say \"list every ability\" for the full catalogue.")
        return None
        a, casual, brief = self._address(), self._formal() <= 2, self._brief()
        m = TIMED.match(t)
        if m:
            part = m.group(1).lower()
            if part == "night":
                return None                                      # "good night" gives tomorrow's rundown (briefing.night on the instant path)
            if part == "morning":
                return None                                      # "good morning" means "give me my briefing" (handled by the instant command path)
            return f"Good {part}, {a}." if brief else f"Good {part}, {a}. What can I do for you?"
        if GREET.match(t):
            dp = self._daypart(now)
            if brief:
                return self._pick("g1", [f"{'Hey' if casual else 'Hello'}, {a}.", f"At your service, {a}."])
            return self._pick("greet", [
                f"{'Hey' if casual else 'Hello'}, {a}. What do you need?",
                f"At your service, {a}.",
                f"{'Hey there' if casual else 'Hello'}, {a}. Good {dp}. What can I do?",
                f"Here, {a}. What's the plan?",
            ])
        if HOWARE.match(t):
            return self._pick("how", [f"Fully operational, {a}. What do you need?", f"All systems normal, {a}. And you?",
                                      f"Running smoothly, {a}. What can I do for you?"] if not brief else [f"Fully operational, {a}.", f"All good, {a}."])
        if THANKS.match(t):
            return self._pick("thx", [f"My pleasure, {a}.", f"Anytime, {a}.", "Happy to help.", f"Of course, {a}."] if not casual else ["No problem.", "Anytime.", "Happy to help.", "You got it."])
        if PRAISE.match(t):
            return self._pick("praise", [f"Glad to be of use, {a}.", "Thank you. Always a pleasure.", f"Thank you, {a}. What's next?"])
        if WELCOME.match(t):
            return self._pick("wel", ["Good.", f"Right, {a}.", "Understood."])
        if SORRY.match(t):
            return self._pick("sorry", [f"No need to apologise, {a}.", "Not a problem at all.", f"Quite all right, {a}."])
        if BYE.match(t):
            return self._pick("bye", [f"Goodbye, {a}. I'll be here.", f"Until later, {a}.", "See you soon."])
        if NIGHT.match(t) and not re.search(r"going to|gonna|off to|good ?night", t, re.I):
            return self._pick("night2", [f"Good night, {a}.", f"Sleep well, {a}. I'll keep an eye on things."])
        if WHO.match(t):
            name = self.cfg.get("name", "Pakman")
            return f"I'm {name}, {a} - your personal assistant. I run on this machine and can operate it for you: apps, files, music, messages, reminders, research and more."
        if THERE.match(t):
            return self._pick("there", [f"Right here, {a}.", f"Listening, {a}.", f"Loud and clear, {a}."])
        if JOKE.match(t):
            return self._joke()
        if CAN.match(t):
            from .abilities import HIGHLIGHTS
            return (f"Plenty, {a}. Just say it in your own words:\n" + "\n".join(f"- **{k}**: {v}" for k, v in HIGHLIGHTS)
                    + "\nSay \"list every ability\" to see all of them.")
        return None
