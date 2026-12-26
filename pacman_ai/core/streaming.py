"""Streaming speech: start talking while the model is still writing.

Without this, Pakman waits for the WHOLE answer before the first word is spoken. With it, each finished sentence goes to the speaker as
soon as the model produces it - the first words come after a second or two instead of after the full generation.

Three small pieces and one coordinator:
  ThinkFilter      hides <think>...</think> reasoning (some models write it into their reply) so it is never read aloud
  FinalExtractor   when the model answers in JSON (`{"final": "..."}`), pulls the text of the "final" value out as it arrives,
                   decoding escapes - it never speaks the JSON itself, and never speaks a tool call
  SentenceSplitter turns a stream of text into whole sentences (not fooled by "Dr.", "e.g.", "3.5")
  Stream           ties them together for one request: what was already spoken, what is left, caps, cancel, "don't speak yet" rules

A sentence that was already spoken can't be unspoken, so Stream is careful: it never streams once any tool step has failed (the answer
may be corrected before you hear it), it holds back text until a sentence is complete, and it drops pending text if the model turns
out to be calling a tool."""
from __future__ import annotations

import re

ABBREV = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "e.g", "i.e", "no", "inc", "ltd", "co", "approx", "est", "fig"}
_BOUNDARY = re.compile(r"(?<=[.!?])[\"')\]]*(?:\s+)|\n+")


class SentenceSplitter:
    def __init__(self, min_chars: int = 14):
        self.min_chars = min_chars
        self.buf = ""

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out: list[str] = []
        start = 0
        for m in _BOUNDARY.finditer(self.buf):
            cand = self.buf[start:m.start()].strip()
            if not cand:
                start = m.end()
                continue
            if m.group(0).strip(" ") == "" and "\n" not in m.group(0) and cand[-1] not in ".!?\"')]":
                continue
            last = re.findall(r"[A-Za-z.]+$", cand.rstrip(".!?\"')]"))
            word = (last[0] if last else "").lower().strip(".")
            if cand[-1] == "." and (word in ABBREV or (len(word) == 1 and word.isalpha())):
                continue                                           # "Dr." / "e.g." / "J." are not the end of a sentence
            if len(cand) < self.min_chars and "\n" not in m.group(0):
                continue
            out.append(cand)
            start = m.end()
        self.buf = self.buf[start:]
        return out

    def flush(self) -> list[str]:
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []

    def drop(self) -> None:
        self.buf = ""


class ThinkFilter:
    """Removes <think>...</think> (and a dangling open <think>) from streamed text, even when the tags are split across chunks."""
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self):
        self.inside = False
        self.hold = ""

    def feed(self, text: str) -> str:
        s = self.hold + text
        self.hold = ""
        out = []
        while s:
            if self.inside:
                i = s.find(self.CLOSE)
                if i < 0:
                    self.hold = s[-(len(self.CLOSE) - 1):] if len(s) >= len(self.CLOSE) else s   # maybe a split closing tag
                    return "".join(out)
                s = s[i + len(self.CLOSE):]
                self.inside = False
                continue
            i = s.find(self.OPEN)
            if i >= 0:
                out.append(s[:i])
                s = s[i + len(self.OPEN):]
                self.inside = True
                continue
            keep = 0                                                # the tail might be the start of "<think>"
            for k in range(min(len(self.OPEN) - 1, len(s)), 0, -1):
                if self.OPEN.startswith(s[-k:]):
                    keep = k
                    break
            out.append(s[:len(s) - keep])
            self.hold = s[len(s) - keep:] if keep else ""
            break
        return "".join(out)

    def flush(self) -> str:
        h, self.hold = self.hold, ""
        return "" if self.inside else h


_FINAL_KEY = re.compile(r'"final"\s*:\s*"')
_ESC = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/", "b": "", "f": ""}


class FinalExtractor:
    """Feed the raw JSON text as it streams; get back the NEW decoded characters of the "final" string value (if there is one)."""

    def __init__(self):
        self.raw = ""
        self.pos = -1            # -1: still looking for the key, >=0: index into raw where the value text continues
        self.done = False

    @property
    def found(self) -> bool:
        return self.pos >= 0

    def feed(self, text: str) -> str:
        if self.done:
            return ""
        self.raw += text
        if self.pos < 0:
            m = _FINAL_KEY.search(self.raw)
            if not m:
                self.raw = self.raw[-40:] if len(self.raw) > 4000 else self.raw      # a tool call can be long; the key is short
                return ""
            self.raw = self.raw[m.end():]
            self.pos = 0
        out: list[str] = []
        s, i = self.raw, self.pos
        while i < len(s):
            c = s[i]
            if c == '"':
                self.done = True
                i += 1
                break
            if c == "\\":
                if i + 1 >= len(s):
                    break                                          # incomplete escape: wait for more
                n = s[i + 1]
                if n == "u":
                    if i + 6 > len(s):
                        break
                    try:
                        out.append(chr(int(s[i + 2:i + 6], 16)))
                    except ValueError:
                        pass
                    i += 6
                    continue
                out.append(_ESC.get(n, n))
                i += 2
                continue
            out.append(c)
            i += 1
        self.pos = i
        return "".join(out)


class Stream:
    """One request's speech stream. `on_sentence(text)` is called for each sentence as it is ready."""

    def __init__(self, on_sentence, cancelled=None, max_chars: int = 400, min_chars: int = 14):
        self.on_sentence = on_sentence
        self.cancelled = cancelled or (lambda: False)
        self.max_chars = max_chars
        self.enabled = True                    # the orchestrator turns this off once something has gone wrong
        self.sentences: list[str] = []
        self.capped = False
        self._call_start = 0
        self._mode = "plain"
        self._split = SentenceSplitter(min_chars)
        self._think = ThinkFilter()
        self._final = FinalExtractor()
        self._tool_seen = False
        self._started, self._peek = False, ""
        self._spoken_chars = 0

    # ---- one model call
    def begin_call(self, mode: str) -> None:
        """mode: 'json' (the model writes {"final": ...} / {"tool": ...}) or 'plain' (native tool calling: text IS the answer)."""
        self._mode = mode
        self._call_start = len(self.sentences)
        self._split = SentenceSplitter(self._split.min_chars)
        self._think, self._final, self._tool_seen = ThinkFilter(), FinalExtractor(), False
        self._started, self._peek = False, ""

    def token(self, delta: str, tool_call: bool = False) -> None:
        if tool_call:
            self._tool_seen = True
            self._split.drop()
        if not delta or self._tool_seen or not self.enabled:
            return
        if self._mode == "plain" and not self._started:
            self._peek += delta
            head = self._peek.lstrip()
            if not head:
                return
            self._started = True
            delta, self._peek = self._peek, ""
            if head[0] in "{`":                                    # the model answered in Pakman's JSON protocol anyway
                self._mode = "json"
        text = self._final.feed(delta) if self._mode == "json" else self._think.feed(delta)
        for s in self._split.feed(text):
            self._emit(s)

    def partial(self) -> str:
        """The sentence being written right now, for on-screen display as the words arrive (speech still waits for whole
        sentences). Empty once a tool call starts, after a stop or the length cap, and in JSON mode until the "final"
        text itself is streaming: it is the same filtered text the sentences come from, never raw model output."""
        if not self.enabled or self._tool_seen or self.capped or self.cancelled():
            return ""
        return self._split.buf.strip()

    def commit(self) -> None:
        """The call ended and it was the final answer: say whatever is left in the buffer."""
        if self.enabled and not self._tool_seen:
            tail = self._think.flush() if self._mode == "plain" else ""
            for s in self._split.feed(tail) + self._split.flush():
                self._emit(s)

    def discard(self) -> None:
        """The call ended and it was a tool step (or something unusable): drop what hasn't been spoken yet."""
        self._split.drop()

    def _emit(self, s: str) -> None:
        s = s.strip()
        if not s or self.capped or self.cancelled():
            return
        if self._spoken_chars + len(s) > self.max_chars:
            self.capped = True                  # same cap the speaker applies to a non-streamed answer
            return
        self._spoken_chars += len(s) + 1
        self.sentences.append(s)
        self.on_sentence(s)

    # ---- after the request
    def remainder(self, answer: str) -> str | None:
        """What of the final `answer` has NOT been spoken yet. None = the streamed text doesn't line up with the answer (don't repeat it)."""
        mine = self.sentences[self._call_start:]
        if not mine:
            return answer
        pos = 0
        for s in mine:
            i = answer.find(s, pos)
            if i < 0:
                return None
            pos = i + len(s)
        return answer[pos:].strip()

    def finish(self, answer: str, speak_rest, end_turn) -> None:
        """speak_rest(text) says the unspoken tail (and reopens the listening window); end_turn() just reopens it."""
        if self.cancelled():
            return
        if not self.sentences[self._call_start:]:
            speak_rest(answer)
            return
        rest = self.remainder(answer)
        if rest and not self.capped:
            speak_rest(rest)
        else:
            end_turn()
