"""Find text in the window you're using ("find cats on this page", "is there a Submit button on screen?").

Reads the window's UI Automation tree - the same text a screen reader gets: names and values of controls, page text in
browsers and Office - and counts where the words appear. Read-only; password fields are never read. Text that exists
only as pixels (pictures, canvas, some games) isn't in the tree; the reply says so instead of claiming it's absent.
When you typed the request in Pakman, it looks at the window you were using behind Pakman."""
from __future__ import annotations

import re

ROLE_WORDS = {"button": {"Button", "SplitButton"}, "link": {"Hyperlink"}, "field": {"Edit", "ComboBox"}, "box": {"Edit", "ComboBox", "CheckBox"},
              "checkbox": {"CheckBox"}, "check box": {"CheckBox"}, "tab": {"TabItem"}, "menu": {"MenuItem", "Menu"},
              "menu item": {"MenuItem"}, "heading": {"Text", "Header"}}


def find(text: str, hwnd: int | None = None, elements=None, window=None, title_of=None) -> dict:
    want = re.sub(r"\s+", " ", str(text or "")).strip().strip("'\"")
    if not want:
        raise ValueError("say what to look for")
    if len(want) > 200:
        raise ValueError("that's too long to search for - use a few words")
    types = None
    m = re.match(r"^(.+?)\s+(check box|menu item|button|link|field|box|checkbox|tab|menu|heading)$", want, re.I)
    if m:                                                   # 'a Submit button' = a Button named Submit
        want, types = m.group(1).strip(), ROLE_WORDS[m.group(2).lower()]
    if hwnd is None:
        from ..core.observe import user_window
        hwnd = (window or user_window)()
    if not hwnd:
        raise RuntimeError("there's no window to look in")
    from . import uia
    els = (elements or uia.elements)(int(hwnd), 1000)
    title = (title_of(hwnd) if title_of else str((els.get("window") or {}).get("title") or ""))
    low, hits = want.lower(), []
    for e in els.get("elements", []):
        if e.get("password") or (types and e.get("type") not in types):
            continue
        for key in ("name", "value"):
            v = str(e.get(key) or "")
            if low in v.lower():
                i = v.lower().index(low)
                a, b = max(0, i - 40), min(len(v), i + len(want) + 40)
                hits.append({"type": e.get("type", ""), "where": ("…" if a else "") + v[a:b].replace("\n", " ") + ("…" if b < len(v) else ""),
                             "count": v.lower().count(low)})
                break
    return {"text": want + (f" ({'/'.join(sorted(types))})" if types else ""), "window": title, "hwnd": int(hwnd), "matches": sum(h["count"] for h in hits), "hits": hits,
            "scanned": len(els.get("elements", []))}


def page_text(max_chars: int = 8000, hwnd: int | None = None, elements=None, window=None) -> dict:
    """The readable text of the page/document in the window you're using (UI Automation names and values in order; password
    boxes skipped, repeats dropped). {'window', 'text', 'pieces'}; text-only-as-pixels pages come back short or empty."""
    if hwnd is None:
        from ..core.observe import user_window
        hwnd = (window or user_window)()
    if not hwnd:
        raise RuntimeError("there's no window to read")
    from . import uia
    els = (elements or uia.elements)(int(hwnd), 3000)
    items = els.get("elements", [])
    first_doc = next((i for i, e in enumerate(items) if e.get("type") == "Document"), None)
    if first_doc is not None:                               # a browser/editor: the page, not its address bar and toolbars
        items = items[first_doc:]
    out, seen, total = [], set(), 0
    for e in items:
        if e.get("password") or e.get("type") in ("Button", "MenuItem", "TabItem", "ScrollBar", "Thumb", "TitleBar", "ToolBar", "MenuBar"):
            continue
        for key in ("name", "value"):
            v = _INVISIBLE.sub("", str(e.get(key) or "")).strip()
            if len(v) < 2 or v in seen:
                continue
            seen.add(v)
            out.append(v)
            total += len(v) + 1
            break
        if total >= max_chars:
            break
    return {"window": str((els.get("window") or {}).get("title") or ""), "text": "\n".join(out)[:max_chars], "pieces": len(out)}


_INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")   # Edge puts a zero-width space in its own title


def describe(r: dict) -> str:
    where = f"'{_INVISIBLE.sub('', r['window'])}'" if r["window"] else "the window"
    if not r["matches"]:
        return (f"I don't see \"{r['text']}\" in {where} (I read {r['scanned']} controls' text through UI Automation; text "
                "that's only in a picture wouldn't show up there - say 'read my screen' to use OCR).")
    lines = [f"Found \"{r['text']}\" {r['matches']} time{'s' if r['matches'] != 1 else ''} in {where}:"]
    for h in r["hits"][:6]:
        lines.append(f"  - {h['type'] or 'text'}: {_INVISIBLE.sub('', h['where'])}")
    if len(r["hits"]) > 6:
        lines.append(f"  (+{len(r['hits']) - 6} more places)")
    return "\n".join(lines)
