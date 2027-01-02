"""Presentation outlines, slide drafts and speaker notes (blueprint 378).

* `from_outline(text)`: your own outline -> slides. '# Title' (or a line ending with ':') starts a slide, '- item' is a
  bullet, an indented '- item' a sub-bullet, and 'Notes:' / '> ' lines are speaker notes. No model involved.
* `draft(router, topic, minutes, audience, n)`: the model drafts titles, bullets and speaker notes sized to the talk
  (about 130 spoken words a minute). The draft is checked: too many bullets, long bullets and notes that don't fit the
  time are reported, not hidden.
* `make(...)`: writes Documents\\Pakman\\Presentations\\<name>.pptx (never overwriting) plus the outline as .md, reads the
  .pptx back to verify every slide, and reports the estimated speaking time.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

WPM = 130
SYSTEM = ("You write presentation drafts. Reply with ONLY JSON: {\"title\": str, \"slides\": [{\"title\": str, \"bullets\": [str], "
          "\"notes\": str}]}. Each slide: a short title, 3-5 bullets of at most 10 words, and speaker notes written as what "
          "the speaker will SAY (full sentences). Facts you are unsure of are marked [check]. Never invent statistics, "
          "quotes or sources.")


def from_outline(text: str) -> tuple[str, list[dict]]:
    slides, cur, deck_title = [], None, ""
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        m_title = re.match(r"^\s{0,3}#{1,3}\s+(.+)$", line) or re.match(r"^(?:slide\s*\d+\s*[:.-]\s*)(.+)$", line.strip(), re.I)
        m_bullet = re.match(r"^(\s*)[-*•]\s+(.+)$", line)
        m_note = re.match(r"^\s*(?:notes?|speaker notes?)\s*:\s*(.*)$", line, re.I) or re.match(r"^\s*>\s?(.*)$", line)
        if m_title:
            cur = {"title": m_title.group(1).strip(), "bullets": [], "notes": ""}
            slides.append(cur)
        elif m_note and cur is not None:
            cur["notes"] = (cur["notes"] + "\n" + m_note.group(1).strip()).strip()
        elif m_bullet:
            if cur is None:
                cur = {"title": "", "bullets": [], "notes": ""}
                slides.append(cur)
            indent = len(m_bullet.group(1).replace("\t", "    "))
            cur["bullets"].append(("  " if indent >= 2 else "") + m_bullet.group(2).strip())
        elif cur is None and not deck_title:
            deck_title = line.strip()
        elif cur is not None and line.strip().endswith(":") and not cur["bullets"]:
            cur["title"] = cur["title"] or line.strip().rstrip(":")
        elif cur is not None:
            cur["bullets"].append(line.strip())
        else:
            cur = {"title": line.strip().rstrip(":"), "bullets": [], "notes": ""}
            slides.append(cur)
    if not deck_title and slides:
        deck_title = slides[0]["title"]
    return deck_title or "Presentation", slides


def words(s: str) -> int:
    return len(re.findall(r"\b[\w'’-]+\b", s or ""))


def review(slides: list[dict], minutes: float | None = None) -> list[str]:
    notes = []
    for i, s in enumerate(slides, 1):
        b = s.get("bullets") or []
        if len(b) > 6:
            notes.append(f"slide {i} has {len(b)} bullets (6 or fewer reads better)")
        long = [x for x in b if words(x) > 14]
        if long:
            notes.append(f"slide {i} has {len(long)} long bullet(s)")
        if "[check]" in (s.get("notes", "") + " ".join(b)):
            notes.append(f"slide {i} has facts marked [check]")
    if minutes:
        spoken = sum(words(s.get("notes", "")) for s in slides) / WPM
        if spoken < minutes * 0.6:
            notes.append(f"the speaker notes take about {spoken:.0f} min to say, short of {minutes:g} min")
        elif spoken > minutes * 1.4:
            notes.append(f"the speaker notes take about {spoken:.0f} min to say, longer than {minutes:g} min")
    return notes


def draft(router, topic: str, minutes: float = 10, audience: str = "", n: int = 0) -> tuple[str, list[dict]]:
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("what is the presentation about?")
    minutes = max(1.0, min(float(minutes or 10), 120.0))
    n = int(n or 0) or max(3, min(20, round(minutes / 1.5)))
    ask = (f"Topic: {topic}\nAudience: {audience or 'general'}\nTalk length: {minutes:g} minutes\nSlides: {n} (including a title "
           f"slide and a closing slide)\nSpeaker notes in total: about {int(minutes * WPM)} words, spread over the slides.")
    comp = router.complete([{"role": "user", "content": ask}], SYSTEM, hint="normal", json_mode=True, max_tokens=3500, temperature=0.4)
    if getattr(comp, "backend", "") == "offline":
        raise RuntimeError("no AI model is available to draft it; give me your outline and I'll turn it into slides")
    m = re.search(r"\{.*\}", comp.text or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("slides"), list):
        raise RuntimeError("the model didn't return a usable draft; try again or give me an outline")
    slides = []
    for s in data["slides"][:40]:
        if isinstance(s, dict):
            slides.append({"title": str(s.get("title", ""))[:120], "notes": str(s.get("notes", ""))[:4000],
                           "bullets": [str(b)[:200] for b in (s.get("bullets") or []) if isinstance(b, (str, int, float))][:10]})
    if not slides:
        raise RuntimeError("the draft had no slides")
    return str(data.get("title") or topic)[:120], slides


def _free_name(folder: Path, base: str) -> Path:
    safe = re.sub(r"[^\w .-]+", "", base).strip(" .")[:60] or "Presentation"
    p = folder / f"{safe}.pptx"
    i = 2
    while p.exists():
        p = folder / f"{safe} ({i}).pptx"
        i += 1
    return p


def to_markdown(title: str, slides: list[dict]) -> str:
    out = [f"{title}", ""]
    for i, s in enumerate(slides, 1):
        out.append(f"# {s.get('title') or f'Slide {i}'}")
        out += [("  - " + b.strip()) if b.startswith(("  ", "\t")) else f"- {b}" for b in s.get("bullets") or []]
        if s.get("notes"):
            out += [f"> {ln}" for ln in s["notes"].splitlines() if ln.strip()]
        out.append("")
    return "\n".join(out)


def make(title: str, slides: list[dict], folder: Path | None = None, minutes: float | None = None) -> str:
    from pacman_ai.computer import pptxwriter_min as W
    if not slides:
        return "There were no slides to write. Give each slide a '# Title' line and '- bullet' lines."
    if folder is None:
        from pacman_ai.paths import known_folder
        folder = known_folder("documents") / "Pakman" / "Presentations"
    folder.mkdir(parents=True, exist_ok=True)
    path = _free_name(folder, title)
    W.write(path, slides, title=title)
    problems = W.verify(path, slides)
    if problems:
        return f"I wrote {path}, but reading it back found problems: {'; '.join(problems)}. Don't rely on it."
    md = path.with_suffix(".md")
    md.write_text(to_markdown(title, slides), encoding="utf-8")
    spoken = sum(words(s.get("notes", "")) for s in slides) / WPM
    lines = [f"Made '{title}': {len(slides)} slides with speaker notes, checked by reading the file back.",
             f"Saved: {path}", f"Outline: {md}"]
    if spoken:
        lines.append(f"The notes take about {max(1, round(spoken))} min to say.")
    tips = review(slides, minutes)
    if tips:
        lines.append("Worth a look: " + "; ".join(tips) + ".")
    return "\n".join(lines)


def make_from_outline(text: str = "", path: str = "", folder: Path | None = None) -> str:
    if path and not text:
        from pacman_ai.paths import user_path
        p = user_path(path)
        if not p.is_file():
            return f"There's no outline file at {p}."
        text = p.read_text(encoding="utf-8", errors="replace")
    title, slides = from_outline(text)
    return make(title, slides, folder)


def make_draft(router, topic: str, minutes=10, audience: str = "", n=0, folder: Path | None = None) -> str:
    try:
        title, slides = draft(router, topic, float(minutes or 10), audience, int(n or 0))
    except (ValueError, RuntimeError) as e:
        return f"Couldn't draft it: {e}."
    out = make(title, slides, folder, float(minutes or 10))
    return out + "\nThis is a first draft from the AI: check the facts (anything marked [check] especially) before you present."
