"""Task analyzer: decides HOW hard a request is and what it needs, before any model is called.

Replaces the old "one regex + message length" classifier. It scores several independent signals (reasoning words,
multi-step wording, code, numbers/maths, number of distinct actions, questions that need tools, length, follow-ups)
and returns a TaskProfile the router, the context engine and the orchestrator all share.

Pure functions, no model calls, no I/O: fast and fully testable."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

REASONING = re.compile(r"\b(research|analy[sz]e|analysis|debug|refactor|investigate|diagnose|audit|architecture|design|"
                       r"compare|evaluate|optimi[sz]e|explain why|why (?:does|is|did|are)|trade-?offs?|pros and cons|"
                       r"prove|derive|plan|strategy|review|improve yourself|self.?improve|summari[sz]e|report)\b", re.I)
CODE = re.compile(r"\b(code|script|program|function|class|bug|error|traceback|stack ?trace|compile|regex|sql|api|"
                  r"python|javascript|bash|c\+\+|rust|html|css|json|yaml|dockerfile|git)\b|```|def \w+\(|\w+\.py\b", re.I)
MULTI = re.compile(r"\b(then|after that|afterwards|next|and also|first[, ].*(?:then|second)|step by step|"
                   r"for each|every one|all of (?:them|the)|finally|once (?:that|it)'?s done)\b", re.I)
MATH = re.compile(r"\d\s*[\^*/+\-x×÷]\s*\d|\b(solve|equation|integral|derivative|percent|average|median|probability)\b", re.I)
ACTION = re.compile(r"\b(open|close|launch|start|stop|download|install|uninstall|delete|remove|move|copy|rename|create|make|"
                    r"write|send|search|find|look up|check|run|set|schedule|remind|buy|order|click|type|play|pause|"
                    r"convert|chart|plot|translate|summari[sz]e|read|list|show|take|record|save)\b", re.I)
NEEDS_TOOLS = re.compile(r"\b(open|launch|download|install|delete|remove|move|copy|rename|create (?:a )?(?:file|folder)|"
                         r"my (?:files?|folders?|screen|disk|battery|calendar|notes|downloads)|on my (?:pc|computer|machine)|"
                         r"screenshot|click|type into|run (?:a |the )?(?:command|script)|search (?:the )?web|look up|"
                         r"remind me|schedule|volume|brightness|wifi|bluetooth|clipboard|what(?:'s| is) on my)\b", re.I)
VISION = re.compile(r"\b(screenshot|this image|this picture|this photo|on (?:my )?screen|what(?:'s| is) (?:on|in) (?:the |this )?"
                    r"(?:image|picture|photo|screen)|look at (?:the |this )?(?:screen|image|photo|picture))\b", re.I)
RISKY = re.compile(r"\b(delete|remove|wipe|format|rm\b|sudo|uninstall|kill|shutdown|reboot|overwrite|chmod|chown|"
                   r"buy|purchase|pay|transfer|send money|password|credential|api key|token)\b", re.I)
FOLLOWUP = re.compile(r"^\s*(and |also |what about|how about|do (?:it|that)|try again|same|continue|go on|that one|"
                      r"the (?:first|second|last)|why|ok(?:ay)?,? (?:now|do)|now )", re.I)
CHITCHAT = re.compile(r"^\s*(hi|hey|hello|yo|sup|thanks?|thank you|ok(?:ay)?|cool|nice|lol|good (?:morning|night|evening)|"
                      r"how are you|what'?s up|who are you|what(?:'s| is) your name)\b[\s!?.]*$", re.I)

DOMAINS = [
    ("code", CODE),
    ("math", MATH),
    ("system", re.compile(r"\b(disk|cpu|ram|memory|process|service|battery|network|wifi|bluetooth|volume|brightness|"
                          r"package|apt|systemctl|file|folder|directory|download)s?\b", re.I)),
    ("web", re.compile(r"\b(search|google|website|web ?page|news|latest|price of|weather|wikipedia|look up|online)\b", re.I)),
    ("personal", re.compile(r"\b(feel|feeling|stressed|anxious|sad|lonely|advice|relationship|therapy|vent|"
                            r"cologne|fragrance|outfit|gift)\b", re.I)),
    ("study", re.compile(r"\b(homework|assignment|essay|exam|quiz|flashcards?|study|canvas|class|lecture|teacher)\b", re.I)),
]


@dataclass
class TaskProfile:
    complexity: str = "normal"        # simple | normal | hard
    score: float = 0.0                # raw difficulty score behind `complexity`
    domain: str = "general"           # code | math | system | web | personal | study | general
    needs_tools: bool = False
    needs_vision: bool = False
    multi_step: bool = False
    risky: bool = False               # wording suggests a destructive / sensitive action
    chitchat: bool = False
    lean: bool = False                # set by the orchestrator: a plain question that gets the small prompt (and may use the small fast model)
    followup: bool = False
    actions: int = 0                  # how many distinct action verbs
    reasons: list[str] = field(default_factory=list)

    def summary(self) -> str:
        bits = [self.complexity, self.domain]
        for flag in ("needs_tools", "needs_vision", "multi_step", "risky", "followup"):
            if getattr(self, flag):
                bits.append(flag)
        return ", ".join(bits)


def analyze(text: str, has_images: bool = False, history_len: int = 0) -> TaskProfile:
    t = (text or "").strip()
    p = TaskProfile()
    if not t:
        return p
    low = t.lower()
    score = 0.0

    if CHITCHAT.match(t):
        p.chitchat = True
        p.complexity, p.reasons = "simple", ["small talk"]
        p.domain = "personal" if re.search(r"how are you|what'?s up", low) else "general"
        return p

    n = len(t)
    if n > 1500:
        score += 3; p.reasons.append("very long")
    elif n > 500:
        score += 2; p.reasons.append("long")
    elif n > 200:
        score += 1
    elif n < 60:
        score -= 1
    if "\n" in t:
        score += 0.5

    r = len(REASONING.findall(t))
    if r:
        score += min(3.0, 1.5 + 0.5 * r); p.reasons.append("needs reasoning")
    if CODE.search(t):
        score += 1.5; p.reasons.append("code")
    if MATH.search(t):
        score += 0.5
    m = len(MULTI.findall(t))
    acts = {a.lower() for a in ACTION.findall(t)}
    p.actions = len(acts)
    if m or p.actions >= 3:
        p.multi_step = True
        score += min(2.5, 1.0 + 0.5 * m + 0.4 * max(0, p.actions - 2)); p.reasons.append("multi-step")
    q = t.count("?")
    if q >= 2:
        score += 0.5 * min(q, 4)

    p.needs_tools = bool(NEEDS_TOOLS.search(t)) or (p.actions >= 1 and not r and n < 200 and bool(re.match(r"\s*(please\s+)?(open|launch|download|install|find|search|show|take|play|set|remind|list|run)\b", low)))
    p.needs_vision = has_images or bool(VISION.search(t))
    p.risky = bool(RISKY.search(t))
    p.followup = bool(FOLLOWUP.match(t)) and history_len > 0
    if p.followup and n < 80:
        score -= 0.5   # short follow-ups lean on context, not new reasoning
    if p.needs_vision:
        score += 1.0

    for name, pat in DOMAINS:
        if pat.search(t):
            p.domain = name
            break

    p.score = round(score, 2)
    p.complexity = "hard" if score >= 3.0 else ("simple" if score <= 0.0 and n < 120 else "normal")
    return p
