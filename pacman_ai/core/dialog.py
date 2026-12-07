"""Conversation memory for follow-ups: "send that to him", "open it", "make it shorter", "say that again", "do it again",
"no, the other one".

Pakman keeps a small, short-lived picture of the last thing you were doing (who, which file, which app, what it said, what it did) and uses it to
  * rewrite a vague request into a precise one BEFORE it is parsed ("text him I'm late" -> "text John Smith I'm late"),
  * answer instantly where no model is needed ("say that again", "do that again"),
  * hand the model the missing context when it does need to think, and warn it off repeating something you just rejected,
  * notice when you cut it off mid-sentence, so your next words are understood as a reply to what it was saying.

It never GUESSES for risky verbs: "delete it" / "move that" / "rename it" with no clear referent get a question back, not an action.
The state expires after `dialog.ttl_minutes` (30) and is kept on this PC only."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

DESTRUCTIVE = re.compile(r"(?i)^(?:delete|remove|erase|wipe|trash|move|rename|kill|shred|format|uninstall|overwrite|archive|cancel|close)\b")
SKIP_TOOLS = ("dialog.", "diag.", "style.", "mood.", "phrases.")
PERSON_TOOLS = ("message", "crm", "contact", "contacts", "email", "invoice")
PATH_KEYS = ("path", "file", "filename", "src", "source", "dest", "folder", "directory")
REFERENCE = re.compile(r"(?i)\b(it|that|this|him|her|them|they|those|these|the other one|another one|the same|same one|there|again|the last one|that one)\b")

REPEAT = re.compile(r"(?i)^(?:(?:can you |could you |please )?(?:say|repeat) (?:that|it|this)(?: again| one more time)?|what did you (?:just )?say|come again|pardon(?: me)?|sorry,? (?:what|say that again)|one more time|"
                    r"(?:i )?didn'?t (?:catch|hear) that|say again)$")
AGAIN = re.compile(r"(?i)^(?:(?:please )?do (?:that|it|this) again|same again|once more|(?:run|try) (?:that|it) again|again|do the same(?: thing)?(?: again)?|repeat the (?:last )?(?:action|command|thing))$")
SEND_IT = re.compile(r"(?i)^(?P<verb>send|text|message|email|e-mail|whatsapp|dm|forward|share|tell)\s+(?:(?:that|it|this)\s+)(?:to\s+)?(?P<who>.+)$")
PERSON_VERB = re.compile(r"(?i)^(?P<verb>text|message|email|e-mail|whatsapp|dm|ping|tell|reply to|answer|write to|send (?:a (?:text|message|email) to))\s+(?P<pron>him|her|them)\b(?P<rest>.*)$")
FILE_VERB = re.compile(r"(?i)^(?P<verb>open|show|read|summari[sz]e|preview|print|reveal|display|launch)\s+(?:it|that|this|that file|the file|that document|the document|that folder|the folder|that one)(?:\s+(?:again|please))?$")
REWRITE = re.compile(r"(?i)^(?:(?:can you |could you |please )?(?:make|rewrite|say|put|give me|word|phrase) (?:it|that|this)(?: (?:a (?:little|bit) |much |way )?)(?P<how>.+)|(?P<verb>shorten|simplify|summari[sz]e|expand|rephrase|reword|clarify|formalize|formalise)\s+(?:it|that|this)(?P<tail>.*)|translate (?:it|that|this) (?:to|into) (?P<lang>[a-z ]+)|"
                     r"explain (?:it|that|this) (?P<how2>again|simply|better|more simply|in simple terms|like i'?m five))$")
CORRECTION = re.compile(r"(?i)^(?:no+|nope|nah|wrong|not that(?: one)?|that'?s (?:wrong|not (?:it|right|what i (?:meant|said|asked|wanted)))|that is not (?:it|right)|not what i (?:meant|said|asked|wanted)|i (?:meant|said|asked for|wanted|mean)|"
                        r"actually|i mean|the other one|another one|a different one|different one|something else|try again|try something else|wrong one|not this one|other one)\b[,.!]?\s*(?P<rest>.*)$")
POLITE_NO = re.compile(r"(?i)^(?:no+|nope|nah)\b[,.!]?\s*(?:thanks|thank you|problem|worries|need|that'?s (?:all|fine|ok|okay|enough|alright)|i'?m (?:good|fine|ok|okay|all set)|it'?s (?:fine|ok|okay|alright)|i don'?t (?:want|need)|not (?:now|today|right now))")
BARE_CORRECTION = re.compile(r"(?i)^(?:no+|nope|nah|wrong|not that(?: one)?|that'?s wrong|that'?s not (?:it|right)|not what i (?:meant|said|asked|wanted)|the other one|another one|a different one|different one|something else|try again|try something else|wrong one|not this one|other one)[.! ]*$")


@dataclass
class Resolution:
    prompt: str
    plan: dict | None = None          # run this tool straight away (no model)
    reply: str = ""                   # answer immediately with this (usually a clarifying question)
    notes: list[str] = field(default_factory=list)
    avoid: set = field(default_factory=set)      # tool+args signatures the user just rejected
    rule: str = ""


def sig(tool: str, args: dict) -> str:
    return tool + json.dumps(args or {}, sort_keys=True, default=str)


def oneline(text: str, n: int = 600) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()[:n]


class Dialog:
    def __init__(self, db, cfg, names=None, now=time.time):
        self.db, self.cfg, self.now = db, cfg, now
        self.names = names or (lambda: [])
        self.s: dict = {}
        db.script("CREATE TABLE IF NOT EXISTS dialog_state(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT, ts REAL);")
        self._load()

    # ---- persistence (so "send that to him" still works right after a restart)
    def _load(self) -> None:
        try:
            r = self.db.one("SELECT data FROM dialog_state WHERE id=1")
            self.s = json.loads(r["data"]) if r else {}
        except (ValueError, TypeError):
            self.s = {}

    def _save(self) -> None:
        try:
            self.db.run("INSERT INTO dialog_state(id,data,ts) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET data=?, ts=?",
                        (json.dumps(self.s, default=str), self.now(), json.dumps(self.s, default=str), self.now()))
        except Exception:  # noqa: BLE001 - never let bookkeeping break a request
            pass

    def enabled(self) -> bool:
        return bool(self.cfg.get("dialog.enabled", True))

    def ttl(self) -> float:
        return float(self.cfg.get("dialog.ttl_minutes", 30)) * 60

    def fresh(self, key: str = "ts") -> bool:
        ts = self.s.get(key) or 0
        return bool(ts) and self.now() - ts <= self.ttl()

    def clear(self) -> str:
        self.s = {}
        self._save()
        return "Forgot what we were just talking about."

    # ---- learning from what just happened
    def observe(self, prompt: str, answer: str, steps: list[dict], ok: bool, source: str = "user") -> None:
        if not self.enabled() or source not in ("user", "voice", "api", "phone", "desktop", "chat"):
            return
        real = [st for st in steps if not st["tool"].startswith(SKIP_TOOLS)]
        if steps and not real:
            return                                   # asking to repeat/describe must not overwrite what is being repeated
        s = self.s if self.fresh() else {}
        for st in real:
            args = st.get("args") or {}
            head = st["tool"].split(".")[0]
            if head in PERSON_TOOLS:
                for k in ("to", "who", "contact", "name", "person"):
                    if args.get(k) and not re.fullmatch(r"[\d+ ()-]{7,}", str(args[k])):
                        s["contact"] = str(args[k])[:60]
                        break
            for k in PATH_KEYS:
                if args.get(k):
                    s["path"], s["app"] = str(args[k])[:300], ""
                    break
            if st["tool"].startswith("app.") and args.get("name"):
                s["app"], s["path"] = str(args["name"])[:80], ""
            if st["tool"] == "service.go" and args.get("service"):
                s["app"] = str(args["service"])[:60]
            if args.get("query") or args.get("topic"):
                s["query"] = str(args.get("query") or args.get("topic"))[:120]
        who = self._contact_in(prompt)
        if who:
            s["contact"] = who
        s.update({"ts": self.now(), "prompt": oneline(prompt, 300), "answer": oneline(answer, 1500), "ok": bool(ok),
                  "steps": [{"tool": st["tool"], "args": st.get("args") or {}, "ok": bool(st.get("ok"))} for st in real][:6]})
        s.pop("interrupted", None)
        self.s = s
        self._save()

    def _contact_in(self, text: str) -> str:
        """The one saved contact this sentence is about ('what's john smith's number' -> 'John Smith'), if it is unambiguous."""
        try:
            names = [n for n in self.names() if n]
        except Exception:  # noqa: BLE001
            return ""
        low = (text or "").lower()
        full = [n for n in names if re.search(r"\b" + re.escape(n.lower()) + r"\b", low)]
        if len(full) == 1:
            return full[0]
        if full:
            return max(full, key=len)
        first = {}
        for n in names:
            w = n.split()[0].lower() if n.split() else ""
            if len(w) >= 3:
                first.setdefault(w, []).append(n)
        hits = [v[0] for w, v in first.items() if len(v) == 1 and re.search(r"\b" + re.escape(w) + r"\b", low)]
        return hits[0] if len(hits) == 1 else ""

    def interrupted(self, spoken: str, full: str) -> None:
        """You cut Pakman off. Remember what it had said so far, so your next words are understood as a reply to it."""
        if not self.enabled():
            return
        self.s["interrupted"] = {"ts": self.now(), "spoken": oneline(spoken, 400), "full": oneline(full, 600)}
        self._save()

    # ---- using it
    def last_answer(self) -> str:
        return self.s.get("answer", "") if self.fresh() or self.s.get("answer") else ""

    def context_note(self) -> str:
        if not self.fresh():
            return ""
        s = self.s
        bits = []
        if s.get("contact"):
            bits.append(f"the last person we dealt with: {s['contact']}")
        if s.get("path"):
            bits.append(f"the last file/folder: {s['path']}")
        if s.get("app"):
            bits.append(f"the last app/service: {s['app']}")
        if s.get("query"):
            bits.append(f"the last topic/search: {s['query']}")
        if s.get("prompt"):
            bits.append(f"the user's previous request: \"{s['prompt']}\"")
        if s.get("answer"):
            bits.append(f"your previous reply: \"{oneline(s['answer'], 300)}\"")
        if s.get("steps"):
            bits.append("your previous actions: " + "; ".join(f"{x['tool']}({oneline(json.dumps(x['args'], default=str), 80)}) -> {'ok' if x['ok'] else 'failed'}" for x in s["steps"][:3]))
        return ("CONTEXT FOR WORDS LIKE 'it', 'that', 'him', 'her', 'the other one', 'again' (use these to resolve them; if still unclear, ask): " + "; ".join(bits) + ".") if bits else ""

    def resolve(self, prompt: str) -> Resolution:
        out = Resolution(prompt)
        if not self.enabled() or not (prompt or "").strip():
            return out
        text = prompt.strip()
        low = text.rstrip(".!? ").strip()
        s = self.s if self.fresh() else {}
        intr = self.s.get("interrupted") or {}
        was_interrupted = bool(intr) and self.now() - intr.get("ts", 0) <= float(self.cfg.get("dialog.interrupt_secs", 25))

        # 0. Pakman just asked "what would you like to watch?" - a short reply that isn't a command of its own is the answer
        aw = self.awaiting() if getattr(self, "awaiting", None) else None
        if aw and aw[0] == "youtube" and self.now() - aw[1] < 45 and len(low.split()) <= 8:
            from . import offline
            if offline.intent(low) is None and not REPEAT.match(low) and not BARE_CORRECTION.match(low):
                from ..interface.understand import _clean_topic
                topic = _clean_topic(re.sub(r"(?i)^(?:a |an |some )?(?:video |videos )?(?:about|on|of|for)\s+", "", low.lower()))
                if topic:
                    out.plan, out.rule = {"tool": "service.go", "args": {"action": "play", "query": topic, "service": "youtube"}}, "awaiting-topic"
                    return out
        # 1. "say that again" - needs no model at all
        if REPEAT.match(low):
            out.plan, out.rule = {"tool": "dialog.repeat", "args": {}}, "repeat"
            return out
        # 2. "do that again"
        if AGAIN.match(low):
            real = [x for x in (s.get("steps") or []) if x.get("ok")]
            if len(real) == 1 and s.get("ok"):
                out.plan, out.rule = {"tool": real[0]["tool"], "args": real[0]["args"]}, "again"
            elif not real:
                out.reply, out.rule = "I don't have anything recent to repeat.", "again-none"
            else:
                out.prompt = f"Do the same thing again as your previous request: \"{s.get('prompt', '')}\""
                out.rule = "again-model"
                out.notes.append(self.context_note())
            return out
        # 3. "send that to him"
        m = SEND_IT.match(low)
        if m:
            who = m.group("who").strip()
            pron = who.lower() in ("him", "her", "them", "he", "she", "they")
            name = s.get("contact", "") if pron else who
            body = s.get("answer", "")
            if not name:
                out.reply, out.rule = "Who should I send it to?", "send-who"
            elif not body:
                out.reply, out.rule = "I don't have anything recent to send.", "send-what"
            else:
                verb = {"send": "message", "forward": "message", "share": "message", "tell": "message", "e-mail": "email"}.get(m.group("verb").lower(), m.group("verb").lower())
                out.prompt, out.rule = f"{verb} {name} {oneline(body, 500)}", "send-it"
            return out
        # 4. "text him I'm late"
        m = PERSON_VERB.match(low)
        if m:
            name = s.get("contact", "")
            if not name:
                out.reply, out.rule = f"Who do you mean by '{m.group('pron')}'?", "person-who"
                return out
            verb = {"tell": "message", "reply to": "message", "answer": "message", "write to": "message", "ping": "message", "e-mail": "email"}.get(m.group("verb").lower(), m.group("verb").lower())
            if verb.startswith("send"):
                verb = "message"
            rest = re.sub(r"(?i)^\s+(?:that|to say|saying)\s+", " ", m.group("rest"))
            out.prompt, out.rule = f"{verb} {name}{rest}".strip(), "person"
            return out
        # 5. "open it"
        m = FILE_VERB.match(low)
        if m:
            target = s.get("path") or s.get("app")
            if target:
                out.prompt, out.rule = f"{m.group('verb')} {target}", "file"
            else:
                out.reply, out.rule = "Open what? I don't have anything recent.", "file-what"
            return out
        # 6. "make it shorter" and friends: work on the last reply
        m = REWRITE.match(low)
        if m:
            if not s.get("answer"):
                out.reply, out.rule = "There's nothing recent to change yet.", "rewrite-none"
                return out
            how = (m.group("how") or m.group("how2") or ((m.group("verb") or "") + (m.group("tail") or "")) or ("translate to " + (m.group("lang") or "")))
            out.prompt = f"Take your previous reply and redo it this way: {oneline(how, 120)}. Previous reply: \"{oneline(s['answer'], 1200)}\". Answer with just the new version."
            out.rule = "rewrite"
            out.notes.append("This is a rewrite of your own previous reply: no tools are needed, answer directly with the new version.")
            return out
        # 7. corrections ("no, the other one", "I meant John Doe", "wrong one", "try again")
        m = CORRECTION.match(low)
        if m and POLITE_NO.match(low):
            m = None                                       # "no thanks" / "no problem" answers a question; it doesn't reject an action
        if m and (s or was_interrupted):
            rest = (m.group("rest") or "").strip()
            for st in (s.get("steps") or []):
                out.avoid.add(sig(st["tool"], st["args"]))
            out.rule = "correction"
            if BARE_CORRECTION.match(low) or not rest:
                out.prompt = text
            else:
                out.prompt = rest if re.match(r"(?i)^(?:i (?:meant|said|asked for|wanted|mean)|actually)\b", low) is None else rest
            prev = s.get("steps") or []
            what = "; ".join(f"{x['tool']}({oneline(json.dumps(x['args'], default=str), 80)})" for x in prev[:3]) or "(your previous answer)"
            out.notes.append(f"CORRECTION: the user is telling you your previous attempt was NOT what they wanted ({what}). Do NOT repeat it. "
                             f"They said: \"{text}\". If they said 'the other one' or 'something else', choose the next-best candidate from the earlier results; "
                             "if you can't tell which they mean, ask ONE short question.")
            if was_interrupted:
                out.notes.append(self._interrupt_note(intr))
            return out
        # 8. you cut it off and are now answering
        if was_interrupted:
            out.notes.append(self._interrupt_note(intr))
            out.rule = "interrupted"
        # 9. a vague destructive request with nothing to point at: ask, don't guess
        if DESTRUCTIVE.match(low) and re.search(r"(?i)\b(it|that|this|them|those|these|the other one)\s*$", low) and not (s.get("path") or s.get("app")):
            out.reply, out.rule = "Which one do you mean? Say its name so I don't touch the wrong thing.", "destructive-vague"
            return out
        if DESTRUCTIVE.match(low) and re.search(r"(?i)\b(it|that|this|them|those|these)\s*$", low):
            out.notes.append("The user used a vague word with a destructive verb. Confirm exactly what it refers to in your reply BEFORE acting, even if it seems obvious.")
        # 10. generic: a short sentence full of "it/that/him" - give the model the missing context
        if len(low.split()) <= 14 and REFERENCE.search(re.sub(r"(?i)\b(?:is|was|does|did|do|are|has|how|what|where|when|who)(?:'s)? it\b|\bit'?s\b|\bit is\b|\bwhat is that\b", " ", low)):
            ctx = self.context_note()
            if ctx:
                out.notes.append(ctx)
                out.rule = out.rule or "context"
        return out

    @staticmethod
    def _interrupt_note(intr: dict) -> str:
        return (f"INTERRUPTED: the user cut you off while you were saying: \"{intr.get('spoken') or '(just starting)'}\" "
                f"(you had planned to say: \"{oneline(intr.get('full', ''), 300)}\"). Their next words are a reply to that - answer the new thing, don't resume the old speech unless asked.")
