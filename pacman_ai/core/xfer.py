"""Cross-app transfer: take a piece of information from one place and put it in another, then PROVE it arrived
("copy the order number from the order page into Notepad", "put the total from invoice.txt into notes.txt").

Source: a window (its UI Automation text - web pages, apps, dialogs), a file, or the clipboard. With a label ('order
number') the value next to it is taken: 'Order number: 48213' -> '48213', or the text of the next control when the label
stands alone. Without a label: the window's main text box, the whole file, or the clipboard.
Destination: a window (pasted into its focused text box, which is read back), or a file (added as a line and read back).
The report shows the value, where it came from (with the source text it was read from) and the check at the destination.
Nothing is guessed: no or several matching windows/labels/values -> it says so and does nothing."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


class XferError(Exception):
    pass


@dataclass
class Picked:
    value: str
    where: str
    evidence: str
    candidates: list = field(default_factory=list)


_SEP = r"\s*(?:[:#=\-–]|is|was|of)?\s*"


def _value_after(label: str, text: str) -> str | None:
    m = re.search(re.escape(label) + _SEP + r"(.+)", text, re.I)
    if not m:
        return None
    v = m.group(1).strip().strip(" .;,")
    v = re.split(r"\s{2,}|\s+\|\s+|\t", v)[0].strip()
    return v or None


def pick_from_texts(texts: list[str], label: str) -> Picked:
    """texts in reading order. Raises XferError when the label is missing or gives different values."""
    lab = re.sub(r"\s+", " ", str(label or "").strip().lower()).removeprefix("the ")
    if not lab:
        raise XferError("say what to copy (e.g. 'the order number')")
    found: list[tuple[str, str]] = []
    for i, t in enumerate(texts):
        t = str(t or "")
        if lab not in t.lower():
            continue
        v = _value_after(lab, t)
        if v is None:                                     # the label alone ('Order number'), the value is the next text
            nxt = next((str(x).strip() for x in texts[i + 1:i + 4] if str(x or "").strip()), "")
            v = nxt or None
        if v:
            found.append((v, t.strip()[:120]))
    values = list(dict.fromkeys(v for v, _ in found))
    if not values:
        raise XferError(f"I can't see '{label}' there")
    if len(values) > 1:
        raise XferError(f"'{label}' appears with different values: " + ", ".join(f"'{v}'" for v in values[:5]) + " - say which")
    return Picked(values[0], "", found[0][1], values)


def window_by_title(words: str, windows) -> tuple[int, str]:
    w = str(words or "").strip().lower()
    hits = [(h, t) for h, t in windows() if w and w in t.lower()]
    if not hits:
        raise XferError(f"no open window matches '{words}'")
    if len(hits) > 1:
        same = {t for _h, t in hits}
        if len(same) > 1:
            raise XferError(f"several windows match '{words}': " + ", ".join(f"'{t}'" for t in list(same)[:5]) + " - say which")
    return hits[0]


def read_source(source: str, label: str, *, windows=None, elements=None, read_file=None, clip_get=None, selection_get=None) -> Picked:
    kind, _, target = str(source or "").partition(":")
    kind = kind.strip().lower()
    if kind == "window":
        h, title = window_by_title(target, windows)
        els = elements(h)
        texts = [str(e.get("value") or e.get("name") or "") for e in els if not e.get("password")]
        if label:
            p = pick_from_texts(texts, label)
        else:
            box = next((e for e in els if e.get("type") in ("Edit", "Document") and str(e.get("value") or "").strip()
                        and not e.get("password")), None)
            if box is None:
                raise XferError(f"'{title}' has no text box with text in it - say what to copy from it")
            p = Picked(str(box["value"]), "", "its text box")
        p.where = f"'{title}'"
        return p
    if kind == "file":
        path, text = read_file(target.strip())
        if label:
            p = pick_from_texts(text.splitlines(), label)
        else:
            p = Picked(text.rstrip("\r\n"), "", "the whole file")
        p.where = str(path)
        return p
    if kind == "selection":                                  # what you've highlighted in the window you're working in
        text = (selection_get or (lambda: ""))()
        if not str(text or "").strip():
            raise XferError("nothing is selected in the window you're working in - highlight the text first")
        p = pick_from_texts(str(text).splitlines(), label) if label else Picked(str(text).strip("\r\n"), "", "your selection")
        p.where = "your selection"
        return p
    if kind == "clipboard":
        t = clip_get()
        if not str(t or "").strip():
            raise XferError("the clipboard is empty")
        p = pick_from_texts(str(t).splitlines(), label) if label else Picked(str(t), "", "the clipboard")
        p.where = "the clipboard"
        return p
    raise XferError("the source must be 'window:<title words>', 'file:<name>' or 'clipboard'")


def deliver(dest: str, value: str, *, to_window=None, to_file=None, to_clip=None) -> str:
    kind, _, target = str(dest or "").partition(":")
    kind = kind.strip().lower()
    if kind == "window":
        return to_window(value, target.strip())
    if kind == "file":
        return to_file(target.strip(), value)
    if kind == "clipboard" and to_clip is not None:
        return to_clip(value)
    raise XferError("the destination must be 'window:<title words>', 'file:<name>' or 'clipboard'")


def transfer(source: str, label: str, dest: str, **io) -> str:
    p = read_source(source, label, windows=io.get("windows"), elements=io.get("elements"), read_file=io.get("read_file"),
                    clip_get=io.get("clip_get"), selection_get=io.get("selection_get"))
    if len(p.value) > 20000:
        raise XferError("that's more than 20,000 characters - copy a smaller part")
    if str(dest).strip().lower() == "clipboard" and str(source).strip().lower() == "clipboard":
        raise XferError("that's already on the clipboard")
    got = deliver(dest, p.value, to_window=io.get("to_window"), to_file=io.get("to_file"), to_clip=io.get("to_clip"))
    what = f"the {label}" if label else "the text"
    shown = p.value if len(p.value) <= 80 else p.value[:77] + "..."
    return f"Copied {what} '{shown}' from {p.where} (read from: \"{p.evidence}\") to {dest.partition(':')[2] or dest}. {got}"
